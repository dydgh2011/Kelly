import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import type { AddressInfo } from 'node:net';
import { createApi } from './api.js';
import { GoogleConnection } from './connection.js';
import { openDatabase } from './db.js';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { jsonLinesLogger } from './filelog.js';
import { GoogleError, parseClientFile, SCOPES, type CalendarApi, type CalendarEvent, type EventInput, type GoogleAccount } from './google.js';
import { Jobs } from './jobs.js';
import { NotifyError, type NotifyEvent } from './notify.js';
import { movedTiming, occurrences, Planner, PlannerError, type Block } from './planner.js';
import { planChecks } from './checks.js';
import { reflow, type FlowItem } from './reflow.js';
import { DEFAULT_SETTINGS, draftDay, draftMinutes, freeIntervals, morningMinutes, reminderLead, shareFor } from './schedule.js';
import { addDays, daysBetween, localParts, toInstant } from './time.js';

const TZ = 'America/Toronto';
const silent = { info: () => {}, warn: () => {} };

/** In-memory Google calendar. */
class FakeCalendar implements CalendarApi {
  events = new Map<string, CalendarEvent>();
  private static n = 0;
  constructor(readonly summary = 'Kelly') {}
  add(summary: string, date: string, start: string, end: string, extra: Partial<CalendarEvent> = {}): string {
    const id = `ev${++FakeCalendar.n}`;
    this.events.set(id, {
      id,
      status: 'confirmed',
      summary,
      start: toInstant(date, start, TZ).toISOString(),
      end: toInstant(date, end, TZ).toISOString(),
      allDay: false,
      date: null,
      endDate: null,
      location: null,
      description: null,
      transparent: false,
      declined: false,
      category: null,
      recurrence: null,
      recurringEventId: null,
      plannerBlockId: null,
      deadlineTodoId: null,
      examSourceId: null,
      importedFrom: null,
      ...extra,
    });
    return id;
  }
  private fromInput(i: EventInput): Partial<CalendarEvent> {
    const t = i.timing;
    const timing =
      t.kind === 'timed'
        ? { start: toInstant(t.date, t.start, TZ).toISOString(), end: toInstant(t.endDate ?? t.date, t.end, TZ).toISOString(), allDay: false, date: null, endDate: null }
        : { start: null, end: null, allDay: true, date: t.date, endDate: t.endDate };
    return {
      summary: i.summary,
      ...timing,
      location: i.location ?? null,
      description: i.description ?? null,
      category: i.category,
      ...(i.recurrence !== undefined ? { recurrence: i.recurrence } : {}),
      plannerBlockId: i.blockId ?? null,
      deadlineTodoId: i.deadlineTodoId ?? null,
      examSourceId: i.examSourceId ?? null,
      importedFrom: i.importedFrom ?? null,
    };
  }
  async listEvents(timeMin: string, timeMax: string) {
    const lo = Date.parse(timeMin);
    const hi = Date.parse(timeMax);
    return [...this.events.values()].filter((e) =>
      e.allDay ? Date.parse(`${e.date}T12:00:00Z`) < hi && Date.parse(`${e.endDate}T00:00:00Z`) > lo : Date.parse(e.start!) < hi && Date.parse(e.end!) > lo,
    );
  }
  async getEvent(id: string) {
    return this.events.get(id) ?? null;
  }
  async insertEvent(i: EventInput) {
    const generated = this.add(i.summary, '2000-01-01', '00:00', '01:00');
    const id = i.id ?? generated;
    const event = this.events.get(generated)!;
    this.events.delete(generated);
    this.events.set(id, { ...event, ...this.fromInput(i), id });
    return id;
  }
  async patchEvent(id: string, i: EventInput) {
    Object.assign(this.events.get(id)!, this.fromInput(i));
  }
  async deleteEvent(id: string) {
    this.events.delete(id);
  }
}

/** In-memory Google account: a calendar list; the planner may create calendars. */
class FakeAccount implements GoogleAccount {
  calendars = new Map<string, FakeCalendar>();
  managed = new FakeCalendar('Kelly');
  created = 0;
  source(name: string): FakeCalendar {
    const c = new FakeCalendar(name);
    this.calendars.set(`src-${name}`, c);
    return c;
  }
  async calendarList() {
    return [...this.calendars.entries()].map(([id, c]) => ({ id, summary: c.summary, primary: false, accessRole: 'owner' }));
  }
  async createCalendar(summary: string) {
    this.created++;
    const id = `managed-${this.created}`;
    // The first managed calendar is the object tests already hold; later ones are new.
    if (this.created > 1) this.managed = new FakeCalendar(summary);
    this.calendars.set(id, this.managed);
    return id;
  }
  calendar(id: string) {
    const c = this.calendars.get(id);
    if (!c) throw new Error(`no calendar ${id}`);
    return c;
  }
  async listSeries(id: string, timeMin: string, timeMax: string) {
    const c = this.calendars.get(id)!;
    return [...c.events.values()].filter((e) => e.recurrence || (e.allDay ? true : Date.parse(e.start!) < Date.parse(timeMax) && Date.parse(e.end!) > Date.parse(timeMin)));
  }
}

/** Saturday 2026-11-21 10:00 Toronto. */
const SAT_10 = toInstant('2026-11-21', '10:00', TZ).getTime();

function setup(now = SAT_10, connected = true) {
  const db = openDatabase(':memory:');
  const account = new FakeAccount();
  let clock = now;
  const google = new GoogleConnection(db, null, 'http://127.0.0.1:8720/oauth/callback', TZ, fetch, () => clock, connected ? account : null);
  const planner = new Planner(db, google, TZ, () => clock);
  const sent: NotifyEvent[] = [];
  const notify = async (e: NotifyEvent) => {
    sent.push(e);
    return 'delivered' as const;
  };
  const jobs = new Jobs(db, planner, notify, silent, () => clock);
  return {
    db,
    account,
    /** The managed calendar (created on first use). */
    get cal() {
      return account.managed;
    },
    planner,
    sent,
    jobs,
    setClock: (t: number) => (clock = t),
  };
}


describe('Learning planner drafts', () => {
  const key = 'assignment:52d53d26-d51b-4d35-b505-49e3863feb35';
  const date = '2026-11-22';
  const draftBody = {
    date, period: 'day',
    items: [
      { date, title: 'Solve one problem', start: '18:00', end: '19:00', task: { key, priority: 1, estimateMinutes: 90, deadline: date } },
      { date, title: 'Solve one problem', start: '23:30', end: '24:00', task: { key, priority: 1, estimateMinutes: 90, deadline: date } },
    ],
  };

  it('only exposes scoped planner calls and waits for the existing approval before writing a todo or calendar block', async () => {
    const { db, planner, account, cal } = setup();
    const learning = { 'X-Planner-Key': 'learning-fixture' };
    const hermes = { 'X-Planner-Key': 'broker-fixture' };
    const keys = [{ name: 'hermes-broker', key: hermes['X-Planner-Key'] }, { name: 'learning', key: learning['X-Planner-Key'] }];
    const server = createApi(planner, async () => 'delivered', keys, silent);
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    const post = (path: string, headers: Record<string, string>, body: object) => fetch(base + path, {
      method: 'POST', headers: { ...headers, 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    try {
      const unavailable = await fetch(base + `/learning/availability?date=${date}`, { headers: learning });
      assert.equal(unavailable.status, 200);
      assert.deepEqual(await unavailable.json(), { timeZone: TZ, calendarConnected: false, reserved: [], days: [{ date, busy: [] }] });
      assert.equal(account.created, 0, 'reading availability cannot create a Google calendar');
      await planner.cal(); // normal owner use creates the managed calendar
      cal.add('private appointment', date, '12:00', '13:00');
      cal.add('free slot', date, '14:00', '15:00', { transparent: true });
      const availability = await fetch(base + `/learning/availability?date=${date}`, { headers: learning });
      assert.deepEqual(await availability.json(), {
        timeZone: TZ, calendarConnected: true, reserved: [], days: [{ date, busy: [{ start: 720, end: 780 }] }],
      });
      assert.equal((await post('/learning/proposals', hermes, draftBody)).status, 403);
      assert.equal((await post('/todos', learning, {})).status, 403);
      const response = await post('/learning/proposals', learning, draftBody);
      const { proposal } = await response.json() as { proposal: { code: string; items: Array<{ todo?: unknown }> } };
      assert.equal(response.status, 200);
      assert.deepEqual(proposal.items[0].todo, { title: 'Solve one problem', estimateMinutes: 90, deadline: date });
      const retry = await post('/learning/proposals', learning, draftBody);
      assert.equal((await retry.json() as { proposal: { code: string } }).proposal.code, proposal.code);
      assert.equal(planner.proposals().length, 1);
      assert.equal(planner.listTodos().length, 0);
      assert.equal(cal.events.size, 2);
      assert.equal((await post(`/proposals/${proposal.code}/apply`, learning, {})).status, 403);

      const approve = await post(`/proposals/${proposal.code}/apply`, hermes, {});
      assert.equal(approve.status, 200);
      const todo = planner.listTodos()[0];
      assert.equal(planner.listTodos().length, 1);
      assert.equal(todo.deadline, date);
      const day = await planner.day(date);
      assert.deepEqual(day.blocks.map((b) => [b.start, b.end, b.todoId]), [['18:00', '19:00', todo.id], ['23:30', '24:00', todo.id]]);
      assert.equal([...cal.events.values()].find((e) => e.plannerBlockId === day.blocks[1].id)?.end, toInstant('2026-11-23', '00:00', TZ).toISOString());
      assert.deepEqual((await planner.learningAvailability(date, 1)).reserved, [{ key, minutes: 90 }]);
      assert.equal((await post(`/proposals/${proposal.code}/apply`, hermes, {})).status, 400);
      assert.equal(cal.events.size, 4, 'reapplying cannot duplicate calendar events');
      assert.equal(planner.listTodos().length, 1);
    } finally {
      await new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
      db.close();
    }
  });

  it('recovers a calendar write before a failed response and refuses a newly busy slot', async () => {
    const { db, planner, cal } = setup();
    try {
      await planner.cal();
      const proposed = planner.createLearningProposal(draftBody);
      const originalInsert = cal.insertEvent.bind(cal);
      let loseResponse = true;
      cal.insertEvent = async (event) => {
        const id = await originalInsert(event);
        if (loseResponse) {
          loseResponse = false;
          throw new Error('simulated interrupted write response');
        }
        return id;
      };
      await assert.rejects(planner.applyProposal(proposed.code, { items: [1] }, 'hermes'), /interrupted/);
      assert.equal(cal.events.size, 1);
      assert.equal(planner.listTodos().length, 0);
      await planner.applyProposal(proposed.code, { items: [1] }, 'hermes');
      assert.equal(cal.events.size, 1);
      assert.equal(planner.listTodos().length, 1);

      cal.add('new appointment', date, '23:40', '23:55');
      await assert.rejects(planner.applyProposal(proposed.code, { items: [2] }, 'hermes'), (error: unknown) => error instanceof PlannerError && error.code === 'plan_conflict');
      assert.equal(cal.events.size, 2);
      assert.equal(planner.proposal(proposed.code).items[1].applied, false);
    } finally {
      db.close();
    }
  });
});

describe('proposal checks', () => {
  const s = {
    ...DEFAULT_SETTINGS,
    lastBus: { weekday: '01:22', saturday: '22:00', sunday: '21:40' },
    places: [
      { name: 'Home', match: ['home'] },
      { name: 'Lakeside', match: ['Lakeside', 'Library', 'Main Gym'] },
      { name: 'Northgate', match: ['Northgate', 'Room AA'] },
    ],
    travel: [{ from: 'Home', to: 'Lakeside', minutes: 40 }, { from: 'Home', to: 'Northgate', minutes: 90 }, { from: 'Northgate', to: 'Lakeside', minutes: 40 }],
  };
  const item = (title: string, date: string, start: string, end: string, location: string | null = null) => ({ title, date, start, end, location });

  it('passes a day that keeps sleep, travel and the exam', () => {
    const items = [item('Wake up', '2026-11-26', '06:00', '07:00', 'Home'), item('S1', '2026-11-26', '13:10', '14:25', 'Lakeside Library'), item('Shower', '2026-11-26', '20:30', '21:30', 'Home')];
    const existing = [{ ...item('ART147H5 PRA0101', '2026-11-26', '09:00', '12:00', 'Northgate Main'), category: 'class' }];
    assert.deepEqual(planChecks(items, existing, [], { ...s, protectedEvents: [...s.protectedEvents, 'ART147'] }), []);
  });

  it('flags what the prose draft got wrong: study over an exam, short travel, late bus, sleep, missing deadline', () => {
    const items = [
      item('CSC301 review', '2026-12-10', '18:00', '19:00', 'Lakeside Library'),
      item('Leave home', '2026-12-01', '07:30', '08:00', 'Home'),
      item('S10', '2026-12-05', '21:30', '22:30', 'Lakeside Library'),
      item('LeetCode', '2026-12-05', '23:10', '23:40', 'Home'),
    ];
    const existing = [
      { ...item('STA301H5 Final Exam', '2026-12-10', '17:00', '20:00', 'Main Gym A/B'), category: 'class' },
      { ...item('ART147H5 PRA0101', '2026-12-01', '09:00', '12:00', 'Northgate Main'), category: 'class' },
      { ...item('MAT301 LEC', '2026-12-10', '11:00', '12:00', 'Room 345'), category: 'class' },
    ];
    const w = planChecks(items, existing, [{ title: 'MAT301 Weekly HW & PCRA', deadline: '2026-12-08' }], { ...s, protectedEvents: [...s.protectedEvents, 'ART147'] });
    assert.ok(w.some((x) => x.includes('overlaps "STA301H5 Final Exam" (17:00-20:00), which must be kept')), w.join('\n'));
    assert.ok(w.some((x) => x.includes('travel needs 90 min but there are only 60')), w.join('\n'));
    assert.ok(w.some((x) => x.includes('after the last bus (22:00)')), w.join('\n'));
    assert.ok(w.some((x) => x.includes('sleep time')), w.join('\n'));
    assert.ok(w.some((x) => x.includes('MAT301 Weekly HW & PCRA')), w.join('\n'));
    assert.ok(!w.some((x) => x.includes('MAT301 LEC')), 'unattended classes are ignored');
  });

  it('returns the checks with a proposal and validates the settings', async () => {
    const { cal, planner } = setup();
    cal.add('CSC302H5 Final Exam', '2026-12-16', '09:00', '12:00', { category: 'class' });
    const p = planner.createProposal({ title: 'Exam day', items: [{ title: 'Study', date: '2026-12-16', start: '10:00', end: '11:00', category: 'study' }] }, 'hermes');
    const view = await planner.checkedProposal(p.code);
    assert.ok(view.warnings.some((w) => w.includes('CSC302H5 Final Exam')), view.warnings.join('\n'));
    assert.throws(() => planner.updateSettings({ travel: [{ from: 'Home', to: 'Lakeside' }] }, 'hermes'), /minutes/);
    const saved = planner.updateSettings({ lastBus: { weekday: '01:22', saturday: '22:00', sunday: '21:40' }, protectedEvents: ['Exam', 'ART147'] }, 'hermes');
    assert.deepEqual(saved.protectedEvents, ['Exam', 'ART147']);
  });
});

describe('reminders', () => {
  it('reminds short events 5 minutes before and longer ones 15 minutes before', () => {
    const at = (h: string) => `2026-11-25T${h}:00-05:00`;
    assert.equal(reminderLead(DEFAULT_SETTINGS, at('19:00'), at('20:00')), 5);
    assert.equal(reminderLead(DEFAULT_SETTINGS, at('19:00'), at('20:30')), 15);
    assert.equal(reminderLead(DEFAULT_SETTINGS, at('19:00'), null), 15);
    assert.equal(reminderLead({ ...DEFAULT_SETTINGS, shortEventMinutes: 0 }, at('19:00'), at('19:30')), 15);
  });
});

describe('time', () => {
  it('converts Toronto wall-clock times across DST', () => {
    assert.equal(toInstant('2026-11-21', '23:00', TZ).toISOString(), '2026-11-22T04:00:00.000Z'); // EST
    assert.equal(toInstant('2026-07-01', '23:00', TZ).toISOString(), '2026-07-02T03:00:00.000Z'); // EDT
    assert.deepEqual(localParts(new Date('2026-11-22T04:30:00Z'), TZ), { date: '2026-11-21', time: '23:30', weekday: 6, minutes: 1410 });
    assert.equal(addDays('2026-12-31', 1), '2027-01-01');
    // months of different lengths (was off by one: 11-25 -> 12-01 counted 7)
    assert.equal(daysBetween('2026-11-25', '2026-12-01'), 6);
    assert.equal(daysBetween('2026-11-21', '2026-12-10'), 19);
    assert.equal(daysBetween('2026-02-27', '2026-03-01'), 2);
  });
});

describe('schedule', () => {
  it('works around busy time with breaks', () => {
    const free = freeIntervals({ start: 420, end: 1350 }, [{ start: 600, end: 720 }], 10);
    assert.deepEqual(free, [{ start: 420, end: 590 }, { start: 730, end: 1350 }]);
  });

  it('spreads deadline work over the days left and puts overdue work first', () => {
    const t = { id: 'a', title: 'A', priority: 2, remaining: 300, deadline: '2026-11-25', earliest: null, createdAt: '' };
    assert.equal(shareFor(t, '2026-11-21', DEFAULT_SETTINGS), 60); // 300 / 5 days
    assert.equal(shareFor(t, '2026-11-25', DEFAULT_SETTINGS), 300);
    const draft = draftDay('2026-11-22', { ...DEFAULT_SETTINGS, dayStart: '09:00', dayEnd: '12:00' }, [], [
      { id: 'late', title: 'Undated', priority: 1, remaining: 60, deadline: null, earliest: null, createdAt: '1' },
      { id: 'due', title: 'Due today', priority: 3, remaining: 120, deadline: '2026-11-22', earliest: null, createdAt: '2' },
    ]);
    assert.deepEqual(draft.blocks.map((b) => [b.title, b.start, b.end]), [
      ['Due today', 540, 630],
      ['Due today', 640, 670],
      ['Undated', 680, 720],
    ]);
    assert.deepEqual(draft.unscheduled, []);
  });

  it('does not plan work whose deadline has passed', () => {
    const t = { id: 'a', title: 'A', priority: 2, remaining: 120, deadline: '2026-11-26', earliest: null, createdAt: '' };
    assert.equal(shareFor(t, '2026-11-26', DEFAULT_SETTINGS), 120);
    assert.equal(shareFor(t, '2026-11-27', DEFAULT_SETTINGS), 0);
  });

  it('plans nothing before notBefore (redrafting today)', () => {
    const draft = draftDay('2026-11-27', DEFAULT_SETTINGS, [], [
      { id: 'due', title: 'Due', priority: 1, remaining: 60, deadline: '2026-11-27', earliest: null, createdAt: '' },
    ], 0, 15 * 60 + 2);
    // 15:05 is the earliest; the free time is shared out (at most 60 minutes before the block, 2026-11-26)
    assert.deepEqual(draft.blocks.map((b) => [b.start, b.end]), [[965, 1025]]);
  });

  it('reports deadline work that does not fit', () => {
    const draft = draftDay('2026-11-22', { ...DEFAULT_SETTINGS, dayStart: '09:00', dayEnd: '10:00' }, [], [
      { id: 'due', title: 'Due', priority: 1, remaining: 180, deadline: '2026-11-22', earliest: null, createdAt: '' },
    ]);
    assert.equal(draft.unscheduled[0].minutes, 120);
  });
});

describe('Planner', () => {
  it('drafts around calendar events, confirms into the calendar and follows changes made there', async () => {
    const { cal, planner } = setup();
    cal.add('Lecture', '2026-11-22', '09:00', '11:00');
    const todo = planner.addTodo({ title: 'Algorithms homework', estimateMinutes: 120, deadline: '2026-11-22' }, 'hermes');
    const [day] = await planner.generate('2026-11-22', 1, 'hermes');
    assert.equal(day.status, 'draft');
    assert.deepEqual(day.events.map((e) => [e.title, e.start, e.end]), [['Lecture', '09:00', '11:00']]);
    // largest free gap first (11:10-22:30), spread inside it (2026-11-26: no longer stacked from 07:00)
    assert.deepEqual(day.blocks.map((b) => [b.start, b.end]), [['12:10', '13:40'], ['14:50', '15:20']]);
    assert.ok(day.blocks.every((b) => b.todoId === todo.id && !b.inCalendar));

    const [confirmed] = await planner.confirm(['2026-11-22'], 'hermes');
    assert.equal(confirmed.status, 'confirmed');
    assert.ok(confirmed.blocks.every((b) => b.inCalendar && !b.pending));
    const ours = [...cal.events.values()].filter((e) => e.plannerBlockId);
    assert.equal(ours.length, 2);

    // The owner moves one event and deletes the other in Google Calendar.
    const [first, second] = ours;
    first.start = toInstant('2026-11-22', '13:00', TZ).toISOString();
    first.end = toInstant('2026-11-22', '14:30', TZ).toISOString();
    cal.events.delete(second.id);
    const after = await planner.day('2026-11-22');
    assert.deepEqual(after.blocks.map((b) => [b.start, b.end]), [['13:00', '14:30']]);
    assert.ok(planner.changes().some((c) => c.actor === 'calendar' && c.action === 'remove'));
  });

  it('keeps manual edits on regeneration, reopens a confirmed plan and syncs only the difference', async () => {
    const { cal, planner } = setup();
    planner.addTodo({ title: 'Workout', estimateMinutes: 60 }, 'hermes');
    const [day] = await planner.generate('2026-11-22', 1, 'hermes');
    await planner.confirm(['2026-11-22'], 'hermes');
    const moved = await planner.updateBlock(day.blocks[0].id, { start: '18:00' }, 'hermes');
    assert.deepEqual([moved.start, moved.end, moved.origin, moved.pending], ['18:00', '19:00', 'manual', true]);
    const reopened = await planner.day('2026-11-22');
    assert.equal(reopened.status, 'draft');
    assert.equal(reopened.pendingChanges, true);
    const regenerated = (await planner.generate('2026-11-22', 1, 'hermes'))[0];
    assert.deepEqual(regenerated.blocks.map((b) => b.start), ['18:00'], 'manual block kept, nothing re-planned for the same todo');
    await planner.confirm(['2026-11-22'], 'hermes');
    const event = [...cal.events.values()].find((e) => e.plannerBlockId)!;
    assert.equal(event.start, toInstant('2026-11-22', '18:00', TZ).toISOString());
    assert.equal(cal.events.size, 1);
  });

  it('refuses to confirm overlapping plans or without a calendar, and validates input', async () => {
    const { cal, planner } = setup();
    planner.addBlock({ date: '2026-11-22', start: '10:00', end: '11:00', title: 'Reading' }, 'hermes');
    cal.add('Doctor', '2026-11-22', '10:30', '11:30');
    await assert.rejects(planner.confirm(['2026-11-22'], 'hermes'), (e: PlannerError) => e.code === 'plan_conflict' && /Doctor|calendar event/.test(e.message));
    assert.throws(() => planner.addTodo({ title: 'x', estimateMinutes: 0 }, 'hermes'), /estimateMinutes/);
    assert.throws(() => planner.addTodo({ title: 'x', estimateMinutes: 30, deadline: '2026-02-30' }, 'hermes'), /deadline/);
    assert.throws(() => planner.addBlock({ date: '2026-11-20', start: '10:00', end: '11:00', title: 'past' }, 'hermes'), /past/);
    assert.throws(() => planner.updateSettings({ dayStart: '23:00', dayEnd: '07:00' }, 'hermes'), /before/);
    assert.throws(() => planner.updateSettings({ secret: 1 }, 'hermes'), /Unexpected/);

    const offline = setup(SAT_10, false).planner;
    offline.addBlock({ date: '2026-11-22', start: '10:00', end: '11:00', title: 'Reading' }, 'hermes');
    await assert.rejects(offline.confirm(['2026-11-22'], 'hermes'), (e: PlannerError) => e.code === 'calendar_not_connected');
  });

  it('logs every change with its actor and details', () => {
    const { planner } = setup();
    const t = planner.addTodo({ title: 'Report', estimateMinutes: 90, deadline: '2026-11-30' }, 'hermes');
    planner.updateTodo(t.id, { deadline: '2026-12-02' }, 'hermes');
    planner.progressTodo(t.id, 90, false, 'hermes');
    const [progress, update, create] = planner.changes(3);
    assert.equal(create.action, 'create');
    assert.deepEqual((update.detail as any).changes.deadline, { from: '2026-11-30', to: '2026-12-02' });
    // reaching the estimate is not "finished" (2026-11-26): only done=true completes
    assert.equal(progress.action, 'progress');
    assert.equal(planner.listTodos('open').length, 1);
    planner.progressTodo(t.id, undefined, true, 'hermes');
    assert.equal(planner.changes(1)[0].action, 'complete');
    assert.equal(planner.listTodos('open').length, 0);
  });
});

describe('Managed calendar', () => {
  it('creates the "Kelly" calendar once, writes plan blocks there with their category, and recreates it if deleted', async () => {
    const { account, planner } = setup();
    account.source('Personal').add('Event of another calendar', '2026-11-22', '09:00', '10:00');
    const todo = planner.addTodo({ title: 'CSC303 review', estimateMinutes: 60, kind: 'study' }, 'hermes');
    const [day] = await planner.generate('2026-11-22', 1, 'hermes');
    assert.equal(account.created, 1);
    assert.deepEqual(day.events, [], 'other calendars are not read for planning');
    assert.equal(day.blocks[0].category, 'study');
    await planner.confirm(['2026-11-22'], 'hermes');
    const written = [...account.managed.events.values()];
    assert.equal(written.length, 1);
    assert.equal(written[0].category, 'study');
    assert.equal(written[0].plannerBlockId, day.blocks[0].id);
    assert.equal(planner.managedCalendar().name, 'Kelly');

    // The owner deletes the calendar in Google: a new one is made and the block is written again on confirm.
    account.calendars.delete('managed-1');
    (planner as any).verified = null;
    const again = await planner.day('2026-11-22');
    assert.equal(account.created, 2);
    assert.equal(again.blocks[0].inCalendar, false);
    assert.ok(planner.changes().some((c) => c.entity === 'calendar' && (c.detail as any).reason.includes('missing')));
    assert.equal(todo.kind, 'study');
  });

  it('adds fixed events (one-off and repeating) that plans work around; plan blocks and deadlines are not editable as events', async () => {
    const { cal, planner } = setup();
    const lecture = await planner.addEvent({ title: 'CSC303 lecture', date: '2026-11-23', start: '10:00', end: '11:00', category: 'class', repeat: 'weekly', repeatDays: ['MO', 'WE'], until: '2026-12-09', location: 'BA 1160' }, 'hermes');
    const stored = cal.events.get(lecture.id)!;
    assert.deepEqual(stored.recurrence, ['RRULE:FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20261210T045959Z']);
    assert.equal(stored.category, 'class');
    await planner.addEvent({ title: 'Birthday', date: '2026-12-01', allDay: true, category: 'birthday', repeat: 'yearly' }, 'hermes');
    planner.addTodo({ title: 'Homework', estimateMinutes: 240, deadline: '2026-11-23' }, 'hermes');
    const [day] = await planner.generate('2026-11-23', 1, 'hermes');
    assert.ok(day.blocks.every((b) => b.end <= '09:50' || b.start >= '11:10'), 'blocks keep clear of the lecture');
    assert.equal(day.events.find((e) => e.title === 'CSC303 lecture')?.category, 'class');

    await planner.updateEvent(lecture.id, { start: '21:00', scope: 'series' }, 'hermes');
    assert.equal(localParts(new Date(cal.events.get(lecture.id)!.start!), TZ).time, '21:00');
    assert.deepEqual(cal.events.get(lecture.id)!.recurrence, stored.recurrence, 'the series keeps its rule');
    await assert.rejects(planner.updateEvent(lecture.id, { date: '2026-11-24', scope: 'series' }, 'hermes'), /series cannot move/);
    await assert.rejects(planner.addEvent({ title: 'x', date: '2026-11-23', start: '10:00', end: '11:00', category: 'deadline' }, 'hermes'), /category/);
    await assert.rejects(planner.addEvent({ title: 'x', date: '2026-11-23', start: '10:00', end: '11:00', category: 'class', repeat: 'weekly', repeatDays: ['XX'] }, 'hermes'), /repeatDays/);

    await planner.confirm(['2026-11-23'], 'hermes');
    const blockEvent = [...cal.events.values()].find((e) => e.plannerBlockId)!;
    await assert.rejects(planner.removeEvent(blockEvent.id, {}, 'hermes'), /plan block/);
    await planner.removeEvent(lecture.id, { scope: 'series' }, 'hermes');
    assert.ok(!cal.events.has(lecture.id));
  });

  it('reports what a new or moved event overlaps; dryRun writes nothing; replace removes only one-off items', async () => {
    const { cal, planner } = setup();

    const travel = await planner.addEvent({ title: 'Travel Northgate → Lakeside', date: '2026-12-01', start: '12:00', end: '12:40', category: 'routine' }, 'hermes');
    const lunch = await planner.addEvent({ title: 'Lunch', date: '2026-12-01', start: '12:40', end: '13:10', category: 'routine' }, 'hermes');
    const a3 = await planner.addEvent({ title: 'A3', date: '2026-12-01', start: '13:10', end: '14:25', category: 'task', location: 'Lakeside Library', notes: 'depends on the team' }, 'hermes');
    const lecture = await planner.addEvent({ title: 'STA301 lecture', date: '2026-12-01', start: '15:00', end: '17:00', category: 'class', repeat: 'weekly', repeatDays: ['TU'], until: '2026-12-08' }, 'hermes');
    const block = planner.addBlock({ date: '2026-12-01', start: '14:30', end: '15:30', title: 'S10' }, 'hermes');
    const before = cal.events.size;

    const preview = await planner.addEvent({ title: 'HW#4', date: '2026-12-01', start: '12:00', end: '15:30', category: 'study', dryRun: true }, 'hermes');
    assert.equal(preview.dryRun, true);
    assert.equal(cal.events.size, before, 'a dry run writes nothing');
    assert.deepEqual(preview.overlaps.map((o) => [o.title, o.replaceable]),
      [['Travel Northgate → Lakeside', false], ['Lunch', true], ['A3', true], ['S10', true], ['STA301 lecture', false]]);

    const added = await planner.addEvent({ title: 'HW#4', date: '2026-12-01', start: '13:10', end: '15:30', category: 'study', replace: true }, 'hermes');
    assert.deepEqual(added.replaced.map((o) => o.title), ['A3', 'S10']);
    assert.ok(!cal.events.has(a3.id) && cal.events.has(lunch.id) && cal.events.has(travel.id));
    assert.ok([...cal.events.values()].some((e) => e.recurringEventId === lecture.id || e.id === lecture.id), 'classes are never removed');
    assert.equal((await planner.day('2026-12-01')).blocks.find((b) => b.id === block.id), undefined);
    // the removal keeps everything needed to put it back, and why
    const removed = planner.changes().find((c) => c.action === 'remove' && c.entityId === a3.id)!;
    assert.equal((removed.detail as any).location, 'Lakeside Library');
    assert.equal((removed.detail as any).notes, 'depends on the team');
    assert.match((removed.detail as any).reason, /replaced by event/);

    // moving an event: overlaps of the new time, the event itself never counts
    const moved = await planner.updateEvent(added.id, { start: '12:30', dryRun: true }, 'hermes');
    assert.deepEqual(moved.overlaps.map((o) => o.title), ['Travel Northgate → Lakeside', 'Lunch']);
    assert.equal(localParts(new Date(cal.events.get(added.id)!.start!), TZ).time, '13:10', 'dry run: not moved');
    await assert.rejects(planner.addEvent({ title: 'x', date: '2026-12-01', start: '10:00', end: '11:00', category: 'study', replace: 'yes' }, 'hermes'), /replace/);
  });

  it('keeps one all-day exam-day marker per exam or quiz, adopting a matching one and following the exam', async () => {
    const { cal, planner, jobs } = setup();
    await planner.day('2026-11-21');
    const sta = cal.add('STA301H5 Final Exam', '2026-12-10', '17:00', '20:00', { category: 'class' });
    const quiz = cal.add('MAT301 Quiz 7', '2026-11-30', '09:00', '09:30', { category: 'class' });
    cal.add('STA301 past exam 1 (timed)', '2026-12-05', '09:00', '10:15', { category: 'study' });
    cal.add('Travel → Lakeside (leave 1 h before the exam)', '2026-12-16', '08:00', '08:40', { category: 'routine' });
    // added by hand earlier with the same title: adopted, not duplicated
    const manual = await planner.addEvent({ title: 'Exam (this day): STA301 final 17:00–20:00', date: '2026-12-10', allDay: true, category: 'class' }, 'hermes');

    await jobs.tick();
    const markers = () => [...cal.events.values()].filter((e) => e.examSourceId);
    assert.deepEqual(markers().map((e) => [e.summary, e.date]).sort(), [
      ['Exam (this day): MAT301 quiz 7 09:00–09:30', '2026-11-30'],
      ['Exam (this day): STA301 final 17:00–20:00', '2026-12-10'],
    ]);
    assert.equal(cal.events.get(manual.id)!.examSourceId, sta, 'the hand-made marker is adopted');
    assert.equal(await planner.syncExamMarkers(), 0, 'nothing to do the second time');
    await assert.rejects(planner.updateEvent(manual.id, { title: 'x' }, 'hermes'), /exam-day marker/);

    // the exam moves: the marker follows; the quiz is removed: its marker goes
    await planner.updateEvent(sta, { date: '2026-12-11', start: '09:00', end: '12:00' }, 'hermes');
    await planner.removeEvent(quiz, {}, 'hermes');
    await planner.syncExamMarkers();
    assert.deepEqual(markers().map((e) => [e.summary, e.date]), [['Exam (this day): STA301 final 09:00–12:00', '2026-12-11']]);
    assert.ok(planner.changes().some((c) => c.entity === 'exam_marker' && c.action === 'remove'));
    assert.ok(planner.changes().some((c) => c.entity === 'exam_marker' && c.action === 'adopt'));
  });

  it('keeps an all-day deadline marker per open todo in sync', async () => {
    const { cal, planner } = setup();
    const t = planner.addTodo({ title: 'Report', estimateMinutes: 60, deadline: '2026-11-27' }, 'hermes');
    assert.equal(await planner.syncDeadlines(), 1);
    assert.equal(await planner.syncDeadlines(), 0, 'nothing to do when unchanged');
    const marker = () => [...cal.events.values()].find((e) => e.deadlineTodoId === t.id);
    assert.deepEqual([marker()!.summary, marker()!.date, marker()!.category, marker()!.allDay], ['Due (by this day): Report', '2026-11-27', 'deadline', true]);
    planner.updateTodo(t.id, { deadline: '2026-11-30' }, 'hermes');
    await planner.syncDeadlines();
    assert.equal(marker()!.date, '2026-11-30');
    const day = await planner.day('2026-11-30');
    assert.equal(day.events[0].deadline, true);
    await assert.rejects(planner.updateEvent(marker()!.id, { title: 'x' }, 'hermes'), /deadline marker/);
    planner.progressTodo(t.id, undefined, true, 'hermes');
    await planner.syncDeadlines();
    assert.equal(marker(), undefined, 'done: the marker goes away');
  });

  it('keeps the old calendars as reference only: synced, searchable, never written to the Kelly calendar', async () => {
    const { account, cal, planner } = setup();
    const classes = account.source('Classes');
    classes.add('CSC303 LEC0101', '2026-09-08', '10:00', '11:00', { recurrence: ['RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20261210T045959Z'] });
    classes.add('\tOffice hours ', '2026-11-25', '15:00', '16:00');
    const routine = account.source('Rountine');
    routine.add('Gym', '2026-09-22', '19:00', '21:00', { recurrence: ['RRULE:FREQ=WEEKLY;BYDAY=TH,TU,WE'] });

    await assert.rejects(planner.referenceSync({ calendars: ['Nope'] }, 'hermes'), /No calendar named "Nope"/);
    const sync = await planner.referenceSync({ calendars: ['classes', 'Rountine'] }, 'hermes');
    assert.deepEqual(sync.calendars, [{ name: 'Classes', events: 2, repeating: 1 }, { name: 'Rountine', events: 1, repeating: 1 }]);
    assert.equal(cal.events.size, 0, 'nothing is written to the Kelly calendar');
    await planner.referenceSync({ calendars: ['Classes'] }, 'hermes'); // re-sync updates, no duplicates

    const all = planner.referenceSearch({});
    assert.equal(all.total, 3);
    assert.deepEqual(
      all.items.map((i) => [i.calendar, i.title, i.when, i.hint]),
      [
        ['Classes', 'CSC303 LEC0101', 'every Tue·Thu 10:00–11:00 (from 9/8(Tue), until 12/9)', 'class'],
        ['Classes', 'Office hours', '11/25(Wed) 15:00–16:00', 'class'],
        ['Rountine', 'Gym', 'every Tue·Wed·Thu 19:00–21:00 (from 9/22(Tue))', 'routine'],
      ],
    );
    assert.deepEqual(planner.referenceSearch({ text: 'gym' }).items.map((i) => i.title), ['Gym']);
    assert.deepEqual(planner.referenceSearch({ repeating: false }).items.map((i) => i.title), ['Office hours']);
    assert.deepEqual(planner.referenceSearch({ from: '2026-12-15' }).items.map((i) => i.title), ['Gym'], 'ended series and past events drop out');
    assert.ok(!(await planner.calendars()).some((c) => c.name === 'Kelly'), 'the managed calendar is not a reference source');
  });

  it('builds proposals the owner picks from, edits them, and writes only what is applied', async () => {
    const { cal, planner } = setup();
    const a = planner.createProposal(
      {
        title: 'Routine A: mornings',
        items: [
          { title: 'Gym', date: '2026-11-23', start: '07:00', end: '08:00', category: 'routine', repeat: 'weekly', repeatDays: ['MO', 'WE', 'FR'] },
          { title: 'Breakfast', date: '2026-11-23', start: '07:30', end: '08:00', category: 'routine', repeat: 'daily' },
          { title: 'Rent', date: '2026-11-21', allDay: true, category: 'personal', repeat: 'monthly' },
        ],
      },
      'hermes',
    );
    assert.equal(a.code, 'A');
    assert.deepEqual(a.items.map((i) => [i.n, i.when]), [
      [1, 'every Mon·Wed·Fri 07:00–08:00 (from 11/23(Mon))'],
      [2, 'every day 07:30–08:00 (from 11/23(Mon))'],
      [3, 'every month on day 21 all day (from 11/21(Sat))'],
    ]);
    assert.equal(a.warnings.length, 1, 'Gym and Breakfast overlap');
    assert.throws(() => planner.createProposal({ title: 'x', items: [{ title: 'y', date: '2026-11-23', start: '07:00', end: '08:00', category: 'deadline' }] }, 'hermes'), /items\[1\]: category/);
    const b = planner.createProposal({ title: 'Routine B: evenings', items: [{ title: 'Gym', date: '2026-11-24', start: '19:00', end: '20:30', category: 'routine', repeat: 'weekly', repeatDays: ['TU', 'TH'] }] }, 'hermes');
    assert.equal(b.code, 'B');

    // "A, but gym at 6, no breakfast, and add weekend groceries"
    const edited = planner.editProposal(
      'A',
      { update: [{ n: 1, start: '06:00', end: '07:00' }], remove: [2], add: [{ title: 'Groceries', date: '2026-11-28', start: '10:00', end: '11:00', category: 'personal', repeat: 'weekly', interval: 2 }] },
      'hermes',
    );
    assert.deepEqual(edited.items.map((i) => [i.n, i.title, i.when]), [
      [1, 'Gym', 'every Mon·Wed·Fri 06:00–07:00 (from 11/23(Mon))'],
      [3, 'Rent', 'every month on day 21 all day (from 11/21(Sat))'],
      [4, 'Groceries', 'every 2 weeks Sat 10:00–11:00 (from 11/28(Sat))'],
    ]);
    assert.deepEqual(edited.warnings, []);
    assert.equal(cal.events.size, 0, 'drafts are not in the calendar');

    const applied = await planner.applyProposal('A', { items: [1, 4] }, 'hermes');
    assert.deepEqual(applied.written.map((w) => w.n), [1, 4]);
    assert.equal(applied.status, 'draft', 'item 3 is still open');
    assert.equal(cal.events.size, 2);
    assert.deepEqual([...cal.events.values()].map((e) => e.recurrence), [['RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR'], ['RRULE:FREQ=WEEKLY;BYDAY=SA;INTERVAL=2']]);
    assert.throws(() => planner.editProposal('A', { update: [{ n: 1, start: '05:00', end: '06:00' }] }, 'hermes'), /already in the calendar/);
    assert.equal((await planner.applyProposal('A', {}, 'hermes')).status, 'applied');
    assert.deepEqual(planner.discardProposal('B', 'hermes'), { code: 'B', status: 'discarded' });
    assert.deepEqual(planner.proposals().map((p) => p.code), []);
    assert.deepEqual(planner.proposals('all').map((p) => [p.code, p.status]), [['A', 'applied'], ['B', 'discarded']]);
  });

  it('repeats beyond weekly: every N days/weeks/months/years, nth weekday of the month, until or a count', async () => {
    const { cal, planner } = setup();
    const add = async (body: Record<string, unknown>) => {
      const e = await planner.addEvent({ title: 't', date: '2026-11-24', start: '10:00', end: '11:00', category: 'personal', ...body }, 'hermes');
      return [cal.events.get(e.id)!.recurrence?.[0], e.when];
    };
    assert.deepEqual(await add({ repeat: 'daily', interval: 3, count: 10 }), ['RRULE:FREQ=DAILY;INTERVAL=3;COUNT=10', 'every 3 days 10:00–11:00 (from 11/24(Tue), 10 times)']);
    assert.deepEqual(await add({ repeat: 'weekly', interval: 3, repeatDays: ['TU'] }), ['RRULE:FREQ=WEEKLY;BYDAY=TU;INTERVAL=3', 'every 3 weeks Tue 10:00–11:00 (from 11/24(Tue))']);
    assert.deepEqual(await add({ repeat: 'monthly', monthlyBy: 'weekday' }), ['RRULE:FREQ=MONTHLY;BYDAY=-1TU', 'every month last Tue 10:00–11:00 (from 11/24(Tue))']);
    assert.deepEqual(await add({ date: '2026-11-10', repeat: 'monthly', monthlyBy: 'weekday', interval: 2, until: '2027-06-30' }), [
      'RRULE:FREQ=MONTHLY;BYDAY=2TU;INTERVAL=2;UNTIL=20270701T035959Z',
      'every 2 months 2nd Tue 10:00–11:00 (from 11/10(Tue), until 2027/6/30)',
    ]);
    assert.deepEqual(await add({ repeat: 'yearly', interval: 4 }), ['RRULE:FREQ=YEARLY;INTERVAL=4', 'every 4 years 11/24 10:00–11:00 (from 11/24(Tue))']);
    await assert.rejects(planner.addEvent({ title: 't', date: '2026-11-24', start: '10:00', end: '11:00', category: 'personal', repeat: 'daily', until: '2026-12-01', count: 3 }, 'hermes'), /until or count/);
    await assert.rejects(planner.addEvent({ title: 't', date: '2026-11-24', start: '10:00', end: '11:00', category: 'personal', interval: 2 }, 'hermes'), /only go with a repeat/);

    // Change how a series repeats: the whole rule is given again.
    const gym = await planner.addEvent({ title: 'Gym', date: '2026-11-24', start: '19:00', end: '20:00', category: 'routine', repeat: 'weekly' }, 'hermes');
    await planner.updateEvent(gym.id, { scope: 'series', repeat: 'weekly', repeatDays: ['TU', 'TH'], until: '2027-04-30' }, 'hermes');
    assert.deepEqual(cal.events.get(gym.id)!.recurrence, ['RRULE:FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20270501T035959Z']);
    await assert.rejects(planner.updateEvent(gym.id, { scope: 'series', until: '2027-05-30' }, 'hermes'), /whole rule/);
  });
});

describe('Jobs', () => {
  it('posts tomorrow at 22:30 (30 min before sleep), the week on Sunday and today at 06:00 (sleep end), each once', async () => {
    const { planner, sent, jobs, setClock } = setup(toInstant('2026-11-21', '22:29', TZ).getTime());
    planner.addTodo({ title: 'Algorithms homework', estimateMinutes: 60, deadline: '2026-11-23' }, 'hermes');
    await jobs.tick();
    assert.equal(sent.filter((e) => e.type === 'plan').length, 0);

    setClock(toInstant('2026-11-21', '22:30', TZ).getTime()); // Saturday
    await jobs.tick();
    setClock(toInstant('2026-11-21', '23:00', TZ).getTime()); // the old time: not again
    await jobs.tick();
    const proposals = sent.filter((e) => e.type === 'plan');
    assert.equal(proposals.length, 1);
    assert.equal(proposals[0].type === 'plan' && proposals[0].plan.kind, 'proposal');
    assert.equal(proposals[0].type === 'plan' && proposals[0].plan.days[0].date, '2026-11-22');

    setClock(toInstant('2026-11-22', '05:30', TZ).getTime());
    await jobs.tick();
    assert.equal(sent.filter((e) => e.type === 'plan').length, 1, 'not inside the sleep window any more');
    setClock(toInstant('2026-11-22', '06:00', TZ).getTime());
    await jobs.tick();
    const today = sent.at(-1)!;
    assert.ok(today.type === 'plan' && today.plan.kind === 'today' && today.plan.days[0].date === '2026-11-22');
    assert.deepEqual(today.type === 'plan' && today.plan.remind, { minutes: 15, shortMinutes: 5, shortEventMinutes: 60, scope: 'all', bundleMinutes: 30, quiet: DEFAULT_SETTINGS.quietEvents });
    setClock(toInstant('2026-11-22', '06:30', TZ).getTime());
    await jobs.tick();
    assert.equal(sent.filter((e) => e.type === 'plan').length, 2, 'once a day');

    setClock(toInstant('2026-11-22', '23:05', TZ).getTime()); // Sunday
    await jobs.tick();
    const week = sent.at(-1)!;
    assert.ok(week.type === 'plan' && week.plan.kind === 'week');
    assert.deepEqual(week.type === 'plan' && week.plan.days.map((d) => d.date), Array.from({ length: 7 }, (_, i) => addDays('2026-11-23', i)));
  });

  it('skips the morning message for a completely empty day', async () => {
    const { sent, jobs } = setup(toInstant('2026-11-22', '06:00', TZ).getTime());
    await jobs.tick();
    assert.equal(sent.filter((e) => e.type === 'plan').length, 0);
  });

  it('reminds 5 minutes before a short event and not earlier', async () => {
    const { cal, sent, jobs, setClock } = setup(toInstant('2026-11-22', '18:50', TZ).getTime());
    cal.add('CSC301 assignment overview', '2026-11-22', '19:00', '20:00');
    await jobs.tick();
    assert.equal(sent.filter((e) => e.type === 'reminder').length, 0, '10 minutes before: not yet');
    setClock(toInstant('2026-11-22', '18:55', TZ).getTime());
    await jobs.tick();
    const reminders = sent.filter((e) => e.type === 'reminder');
    assert.equal(reminders.length, 1);
    assert.ok(reminders[0].type === 'reminder' && reminders[0].reminder.minutesBefore === 5);
  });

  it('reminds 15 minutes before each longer event, once', async () => {
    const { cal, sent, jobs, setClock } = setup(toInstant('2026-11-22', '08:40', TZ).getTime());
    cal.add('Lecture', '2026-11-22', '09:00', '10:30', { location: 'BA 1160' });
    cal.add('All day', '2026-11-22', '00:00', '23:59', { allDay: true, start: null, end: null });
    await jobs.tick();
    assert.equal(sent.filter((e) => e.type === 'reminder').length, 0, '20 minutes before: not yet');
    setClock(toInstant('2026-11-22', '08:45', TZ).getTime());
    await jobs.tick();
    await jobs.tick();
    const reminders = sent.filter((e) => e.type === 'reminder');
    assert.equal(reminders.length, 1);
    assert.ok(reminders[0].type === 'reminder' && reminders[0].reminder.title === 'Lecture' && reminders[0].reminder.minutesBefore === 15);
  });
});

describe('API', () => {
  it('requires the client key and maps planner errors to status codes', async () => {
    const { planner } = setup();
    const server = createApi(planner, async () => 'delivered', [{ name: 'hermes-broker', key: 'k'.repeat(40) }], silent);
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    const headers = { 'X-Planner-Key': 'k'.repeat(40), 'Content-Type': 'application/json' };
    try {
      assert.equal((await fetch(`${base}/todos`)).status, 401);
      const created = await fetch(`${base}/todos`, { method: 'POST', headers, body: JSON.stringify({ title: 'Groceries', estimateMinutes: 30 }) });
      assert.equal(created.status, 200);
      assert.equal(((await created.json()) as any).todo.title, 'Groceries');
      const bad = await fetch(`${base}/todos`, { method: 'POST', headers, body: JSON.stringify({ title: 'Groceries', estimateMinutes: 30, owner: 'x' }) });
      assert.equal(bad.status, 400);
      assert.equal((await fetch(`${base}/blocks/00000000-0000-4000-8000-000000000000/remove`, { method: 'POST', headers })).status, 404);
      assert.equal((await fetch(`${base}/day?date=2026-13-01`, { headers })).status, 400);
      assert.equal((await fetch(`${base}/nope`, { headers })).status, 404);
      const log = (await (await fetch(`${base}/changes?limit=5`, { headers })).json()) as any;
      assert.equal(log.changes[0].actor, 'hermes');
    } finally {
      server.close();
    }
  });
});

describe('Google OAuth', () => {
  it('accepts only Desktop app client files with Google endpoints', () => {
    const file = (installed: object) => JSON.stringify({ installed });
    const ok = parseClientFile(file({ client_id: '123-abc.apps.googleusercontent.com', client_secret: 'GOCSPX-secret-xyz', token_uri: 'https://oauth2.googleapis.com/token' }));
    assert.equal(ok.tokenUri, 'https://oauth2.googleapis.com/token');
    assert.throws(() => parseClientFile(JSON.stringify({ web: {} })), /Desktop app/);
    assert.throws(() => parseClientFile(file({ client_id: '123-abc.apps.googleusercontent.com', client_secret: 'GOCSPX-secret-xyz', token_uri: 'https://evil.example/token' })), /token_uri/);
  });

  it('treats a token with older permissions as "connect again"', () => {
    const db = openDatabase(':memory:');
    db.prepare("INSERT INTO google_auth (id, refresh_token, scope, connected_at) VALUES (1, 'rt', 'https://www.googleapis.com/auth/calendar.events', 'x')").run();
    const conn = new GoogleConnection(db, { clientId: 'a.apps.googleusercontent.com', clientSecret: 'secret-123456', tokenUri: 'https://oauth2.googleapis.com/token' }, 'http://127.0.0.1:8720/oauth/callback', TZ);
    assert.deepEqual([conn.status().connected, conn.status().missingPermissions], [false, true]);
    assert.equal(conn.account(), null);
  });

  it('starts a PKCE sign-in and completes it once, storing the refresh token only in the DB', async () => {
    const db = openDatabase(':memory:');
    const client = { clientId: '123-abc.apps.googleusercontent.com', clientSecret: 'GOCSPX-secret-xyz', tokenUri: 'https://oauth2.googleapis.com/token' };
    const calls: Array<{ url: string; body: string }> = [];
    const fakeFetch = (async (url: string, init: RequestInit) => {
      calls.push({ url, body: String(init.body) });
      return new Response(JSON.stringify({ access_token: 'at', expires_in: 3600, refresh_token: 'rt', scope: SCOPES.join(' ') }), { status: 200 });
    }) as unknown as typeof fetch;
    const conn = new GoogleConnection(db, client, 'http://127.0.0.1:8720/oauth/callback', TZ, fakeFetch);
    const { authUrl } = conn.start();
    const params = new URL(authUrl).searchParams;
    assert.equal(params.get('code_challenge_method'), 'S256');
    assert.equal(params.get('scope'), SCOPES.join(' '));
    assert.ok(!params.get('scope')!.includes('auth/calendar '), 'never full calendar access');
    assert.equal(params.get('redirect_uri'), 'http://127.0.0.1:8720/oauth/callback');
    await conn.finish(params.get('state')!, '4/0Abc-code');
    assert.match(calls[0].body, /code_verifier=/);
    assert.equal(conn.status().connected, true);
    await assert.rejects(conn.finish(params.get('state')!, '4/0Abc-code'), /expired or was already used/);
    assert.ok(!JSON.stringify(conn.status()).includes('rt'));
  });
});

describe('Draft fixes (2026-11-26 review)', () => {
  it('redrafting today keeps the blocks that already started and plans only after now', async () => {
    const { planner, setClock } = setup(toInstant('2026-11-27', '06:00', TZ).getTime());
    const todo = planner.addTodo({ title: 'Homework', estimateMinutes: 240, deadline: '2026-11-27' }, 'hermes');
    const [morning] = await planner.generate('2026-11-27', 1, 'hermes');
    assert.equal(morning.blocks[0].start, '08:00'); // spread: not stacked from dayStart (2026-11-26)
    setClock(toInstant('2026-11-27', '15:02', TZ).getTime());
    const [day] = await planner.generate('2026-11-27', 1, 'hermes');
    const before = day.blocks.filter((b) => b.start < '15:02');
    const after = day.blocks.filter((b) => b.start >= '15:02');
    // the morning blocks stay as they were (a record of the plan), new ones start at 15:05 or later
    assert.deepEqual(before.map((b) => b.start), morning.blocks.map((b) => b.start));
    assert.ok(after.length > 0 && after.every((b) => b.start >= '15:05'));
    // past time is not counted as done: all 240 minutes are planned again after now
    assert.equal(after.reduce((s, b) => s + toMin(b.end) - toMin(b.start), 0), 240);
    assert.equal(after[0].todoId, todo.id);
  });

  it('an overdue todo is not planned again; the day view lists it as overdue', async () => {
    const { planner } = setup(toInstant('2026-11-27', '00:30', TZ).getTime());
    const t = planner.addTodo({ title: 'Art Technical Test', estimateMinutes: 120, deadline: '2026-11-26' }, 'hermes');
    const [day] = await planner.generate('2026-11-27', 1, 'hermes');
    assert.deepEqual(day.blocks, []);
    assert.deepEqual(day.unscheduled, []);
    assert.deepEqual(day.overdue, [{ todoId: t.id, title: 'Art Technical Test', deadline: '2026-11-26', minutes: 120 }]);
    // past days do not list it
    assert.deepEqual((await planner.day('2026-11-25')).overdue, []);
  });

  it('the 23:00 and 05:00 messages carry overdue todos (only when there are some)', async () => {
    const { planner, jobs, sent, setClock } = setup(toInstant('2026-11-27', '23:00', TZ).getTime());
    planner.addTodo({ title: 'Report', estimateMinutes: 60, deadline: '2026-11-30' }, 'hermes');
    planner.addTodo({ title: 'Art Technical Test', estimateMinutes: 120, deadline: '2026-11-27' }, 'hermes');
    await jobs.tick();
    const proposal = sent.find((e) => e.type === 'plan' && e.plan.kind === 'proposal');
    assert.ok(proposal && proposal.type === 'plan');
    assert.deepEqual(proposal.plan.days[0].overdue, [{ title: 'Art Technical Test', deadline: '2026-11-27', minutes: 120 }]);
    setClock(toInstant('2026-11-28', '06:00', TZ).getTime());
    await jobs.tick();
    const today = sent.find((e) => e.type === 'plan' && e.plan.kind === 'today');
    assert.ok(today && today.type === 'plan' && today.plan.days[0].overdue?.length === 1);
    // a day with nothing overdue sends no overdue field (older notifiers reject unknown fields)
    const { planner: p2 } = setup(toInstant('2026-11-27', '10:00', TZ).getTime());
    const { planDay } = await import('./notify.js');
    assert.equal('overdue' in planDay(await p2.day('2026-11-28')), false);
  });

  it('a finished or dropped todo leaves the plan from now on; manual blocks and past blocks stay', async () => {
    const { planner, cal, setClock, jobs, db } = setup(toInstant('2026-11-27', '06:00', TZ).getTime());
    const a = planner.addTodo({ title: 'Long report', estimateMinutes: 600, deadline: '2026-11-30' }, 'hermes');
    const b = planner.addTodo({ title: 'Long reading', estimateMinutes: 300, deadline: '2026-11-30' }, 'hermes');
    await planner.generate('2026-11-27', 4, 'hermes');
    await planner.confirm(['2026-11-28'], 'hermes');
    const manual = planner.addBlock({ date: '2026-11-29', start: '20:00', end: '21:00', todoId: a.id }, 'hermes');
    setClock(toInstant('2026-11-27', '12:00', TZ).getTime());
    const todayBefore = (await planner.day('2026-11-27')).blocks.filter((x) => x.todoId === a.id);

    const done = planner.progressTodo(a.id, undefined, true, 'hermes');
    assert.equal(done.status, 'done');
    assert.ok(done.droppedBlocks!.length > 0);
    assert.ok(done.droppedBlocks!.some((x) => x.date === '2026-11-28' && x.inCalendar));
    const left = async (d: string) => (await planner.day(d)).blocks.filter((x) => x.todoId === a.id);
    // today: only blocks that started before noon remain
    assert.deepEqual((await left('2026-11-27')).map((x) => x.start), todayBefore.filter((x) => x.start < '12:00').map((x) => x.start));
    assert.deepEqual(await left('2026-11-28'), []);
    assert.deepEqual((await left('2026-11-29')).map((x) => x.id), [manual.id]);
    // the confirmed day is a draft again; confirming deletes the calendar events of the dropped blocks
    const day28 = await planner.day('2026-11-28');
    assert.equal(day28.pendingChanges, true);
    await planner.confirm(['2026-11-28'], 'hermes');
    assert.ok(![...cal.events.values()].some((e) => e.summary === 'Long report' && e.start!.startsWith('2026-11-28')));
    // archiving via todo_update does the same; the jobs tick cleans up anything left behind
    const archived = planner.updateTodo(b.id, { status: 'archived' }, 'hermes');
    assert.ok(archived.droppedBlocks!.length > 0);
    db.prepare("UPDATE todos SET status = 'open' WHERE id = ?").run(b.id);
    await planner.generate('2026-11-30', 1, 'hermes');
    db.prepare("UPDATE todos SET status = 'done' WHERE id = ?").run(b.id);
    await jobs.tick();
    assert.deepEqual((await planner.day('2026-11-30')).blocks.filter((x) => x.todoId === b.id), []);
    const log = planner.changes(200).filter((c) => c.action === 'remove' && c.entity === 'block');
    assert.ok(log.some((c) => (c.detail as { reason: string }).reason === 'todo done'));
  });
});

describe('Review fixes 2 (2026-11-26)', () => {
  const at = (d: string, t: string) => toInstant(d, t, TZ).getTime();

  it('final-exam days: no automatic draft and no draft message; Kelly can still generate; the morning shows the calendar', async () => {
    const { planner, cal, jobs, sent, setClock } = setup(at('2026-12-09', '12:00'));
    cal.add('STA301H5 Final Exam', '2026-12-10', '17:00', '20:00', { category: 'class' });
    cal.add('Arrive and wait for the STA301 exam', '2026-12-10', '16:30', '17:00', { category: 'routine' });
    planner.addTodo({ title: 'CSC302 review', estimateMinutes: 600, deadline: '2026-12-15', kind: 'study' }, 'hermes');
    // Kelly's own generate (the owner asked) still plans the exam day
    const [asked] = await planner.generate('2026-12-10', 1, 'hermes');
    assert.ok(asked.blocks.length > 0 && !asked.noAutoDraft);

    setClock(at('2026-12-09', '22:30'));
    await jobs.tick();
    assert.equal(sent.filter((e) => e.type === 'plan').length, 0, 'no draft message for the exam day');
    assert.deepEqual((await planner.day('2026-12-10')).blocks, [], 'drafted auto blocks left the draft');
    const skip = planner.changes(50).find((c) => c.entity === 'plan' && c.action === 'skip')!;
    assert.equal((skip.detail as any).exam, 'STA301H5 Final Exam');
    assert.ok((skip.detail as any).removedDraftBlocks.length > 0, 'what left the draft is recorded');
    assert.ok(planner.changes(50).some((c) => c.entity === 'job' && c.action === 'skip'));

    setClock(at('2026-12-10', '06:00'));
    await jobs.tick();
    const morning = sent.find((e) => e.type === 'plan' && e.plan.kind === 'today');
    assert.ok(morning && morning.type === 'plan');
    assert.deepEqual(morning.plan.days[0].blocks, []);
    assert.ok(morning.plan.days[0].events.some((e) => e.title === 'STA301H5 Final Exam'));

    // the Sunday week draft: the exam day just has no auto blocks
    setClock(at('2026-12-13', '22:30'));
    cal.add('CSC302H5 Final Exam', '2026-12-16', '09:00', '12:00', { category: 'class' });
    await jobs.tick();
    const week = sent.find((e) => e.type === 'plan' && e.plan.kind === 'week');
    assert.ok(week && week.type === 'plan');
    assert.deepEqual(week.plan.days.find((d) => d.date === '2026-12-16')!.blocks, []);
    assert.ok(week.plan.days.find((d) => d.date === '2026-12-14')!.blocks.length > 0);

    // the words are a setting; [] turns it off; a quiz or a study session about a final is not a final
    assert.throws(() => planner.updateSettings({ noDraftExamWords: 'final' }, 'hermes'), /noDraftExamWords/);
    assert.deepEqual(planner.updateSettings({ noDraftExamWords: [] }, 'hermes').noDraftExamWords, []);
    assert.equal(await planner.finalExamOn('2026-12-16'), null);
    planner.updateSettings({ noDraftExamWords: ['final'] }, 'hermes');
    cal.add('CSC302 Final Exam Prep', '2026-12-15', '09:00', '12:00', { category: 'study' });
    assert.equal(await planner.finalExamOn('2026-12-15'), null);
    assert.equal(await planner.finalExamOn('2026-12-16'), 'CSC302H5 Final Exam');
  });

  it('reminders: quiet events get none, close events come in one message, each event once', async () => {
    const { cal, sent, jobs, setClock } = setup(at('2026-11-22', '11:50'));
    cal.add('Lunch (meal prep)', '2026-11-22', '12:00', '12:30');
    cal.add('S3 · STA301 continuous variables', '2026-11-22', '12:00', '12:45', { location: 'Lakeside Library' });
    cal.add('LeetCode problem', '2026-11-22', '12:20', '12:50');
    cal.add('CSC301 lecture', '2026-11-22', '13:00', '14:00');
    for (const t of ['11:55', '12:15', '12:45', '12:55', '12:58']) {
      setClock(at('2026-11-22', t));
      await jobs.tick();
    }
    const reminders = sent.filter((e) => e.type === 'reminder').map((e) => (e.type === 'reminder' ? e.reminder : null)!);
    assert.deepEqual(reminders.map((r) => [r.title, r.minutesBefore, (r.also ?? []).map((x) => x.title)]), [
      ['S3 · STA301 continuous variables', 5, ['LeetCode problem']],
      ['CSC301 lecture', 5, []],
    ]);
    assert.equal('also' in reminders[1], false, 'no also field when alone (older notifiers reject unknown fields)');
  });

  it('the evening draft time is a setting; the morning follows sleepEnd', () => {
    const { planner } = setup();
    assert.equal(draftMinutes(DEFAULT_SETTINGS), 22 * 60 + 30);
    assert.equal(draftMinutes({ ...DEFAULT_SETTINGS, sleepStart: '23:30' }), 23 * 60);
    assert.equal(draftMinutes({ ...DEFAULT_SETTINGS, sleepStart: '01:00' }), 23 * 60, 'after midnight: 23:00');
    assert.equal(draftMinutes({ ...DEFAULT_SETTINGS, draftAt: '21:00' }), 21 * 60);
    assert.equal(morningMinutes(DEFAULT_SETTINGS), 6 * 60);
    assert.throws(() => planner.updateSettings({ draftAt: '12:00' }, 'hermes'), /draftAt/);
    assert.equal(planner.updateSettings({ draftAt: '21:30', bundleMinutes: 0, quietEvents: ['Lunch'] }, 'hermes').draftAt, '21:30');
    assert.equal(planner.updateSettings({ draftAt: null }, 'hermes').draftAt, null);
    assert.throws(() => planner.updateSettings({ bundleMinutes: 500 }, 'hermes'), /bundleMinutes/);
  });

  it('records what really happened, never overwritten; todo progress follows; pace by course and category', async () => {
    const { planner, cal, setClock, db } = setup(at('2026-11-27', '10:00'));
    const todo = planner.addTodo({ title: 'S3 · STA301 continuous variables', estimateMinutes: 300, deadline: '2026-11-30', kind: 'study' }, 'hermes');
    const block = planner.addBlock({ date: '2026-11-27', start: '13:00', end: '14:15', todoId: todo.id }, 'hermes');
    const tomorrow = planner.addBlock({ date: '2026-11-28', start: '13:00', end: '14:00', title: 'Work tomorrow' }, 'hermes');
    const c2 = cal.add('C2 · CSC301 W08 MVC', '2026-11-27', '15:00', '16:15', { category: 'study' });
    const leet = cal.add('LeetCode problem', '2026-11-27', '17:00', '17:30', { category: 'routine' });
    setClock(at('2026-11-27', '20:00'));

    const late = await planner.addReport({ blockId: block.id, status: 'late', actualEnd: '14:45', note: 'the problems were hard' }, 'hermes');
    assert.deepEqual([late.report.minutes, late.report.plannedMinutes, late.report.course, late.todo!.doneMinutes, late.todo!.status], [105, 75, 'STA301', 105, 'open']);
    const fixed = await planner.addReport({ corrects: late.report.id, status: 'late', minutes: 90, actualEnd: '14:30' }, 'hermes');
    assert.equal(fixed.todo!.doneMinutes, 90, 'a correction adds only the difference');
    await planner.addReport({ eventId: c2, status: 'partial', minutes: 75, percent: 50 }, 'hermes');
    await planner.addReport({ eventId: leet, status: 'skipped', note: 'tired' }, 'hermes');
    await planner.addReport({ title: 'Walk', date: '2026-11-27', status: 'done', minutes: 30 }, 'hermes');
    await assert.rejects(planner.addReport({ blockId: tomorrow.id, status: 'done' }, 'hermes'), /not come yet/);
    await assert.rejects(planner.addReport({ blockId: block.id, status: 'partial' }, 'hermes'), /how long/);
    await assert.rejects(planner.addReport({ blockId: block.id, status: 'finished' }, 'hermes'), /status/);

    assert.equal((db.prepare('SELECT COUNT(*) AS n FROM reports').get() as { n: number }).n, 5, 'corrections are new rows');
    const day = await planner.day('2026-11-27');
    assert.deepEqual(day.blocks.find((b) => b.id === block.id)!.reported, { reportId: fixed.report.id, status: 'late', minutes: 90, actualStart: null, actualEnd: '14:30' });
    assert.equal(day.events.find((e) => e.id === leet)!.reported!.status, 'skipped');
    assert.ok(planner.reports('2026-11-27', '2026-11-27').find((r) => r.id === late.report.id)!.correctedLater);

    const pace = planner.pace(7);
    const course = (k: string) => pace.byCourse.find((g) => g.key === k)!;
    assert.deepEqual([course('STA301').plannedMinutes, course('STA301').actualMinutes, course('STA301').ratio, course('STA301').endDelayMinutes], [75, 90, 1.2, 15]);
    assert.deepEqual([course('CSC301').plannedMinutes, course('CSC301').actualMinutes, course('CSC301').ratio], [38, 75, 2]);
    assert.equal(pace.byCategory.find((g) => g.key === 'routine')!.skipped, 1);
    assert.equal(pace.overall.reports, 4, 'the corrected report counts once');
    assert.ok(planner.changes(30).some((c) => c.entity === 'report' && c.action === 'create'));
    assert.ok(planner.changes(30).some((c) => c.entity === 'todo' && c.action === 'progress' && (c.detail as any).reason.startsWith('report #')));
  });

  it('a repeating event is checked on every occurrence in the horizon and names the dates', async () => {
    const { planner, cal } = setup();
    cal.add('CSC301H5 Final Exam', '2026-12-11', '17:00', '20:00', { category: 'class' });
    const weekly = await planner.addEvent({ title: 'Friday meetup', date: '2026-11-27', start: '17:00', end: '18:00', category: 'personal', repeat: 'weekly', dryRun: true }, 'hermes');
    assert.deepEqual(weekly.overlaps.map((o) => [o.date, o.title, o.replaceable]), [['2026-12-11', 'CSC301H5 Final Exam', false]]);
    const twice = await planner.addEvent({ title: 'Friday meetup', date: '2026-11-27', start: '17:00', end: '18:00', category: 'personal', repeat: 'weekly', count: 2, dryRun: true }, 'hermes');
    assert.deepEqual(twice.overlaps, []);
    assert.deepEqual(occurrences(['RRULE:FREQ=WEEKLY;BYDAY=TU,TH;INTERVAL=2'], '2026-11-24', '2026-11-24', '2026-12-10', TZ), ['2026-11-24', '2026-11-26', '2026-12-08', '2026-12-10']);
    assert.deepEqual(occurrences(['RRULE:FREQ=MONTHLY;BYDAY=-1TU'], '2026-11-24', '2026-11-24', '2027-01-31', TZ), ['2026-11-24', '2026-12-29', '2027-01-26']);
    assert.deepEqual(occurrences(['RRULE:FREQ=DAILY;INTERVAL=3;COUNT=3'], '2026-11-20', '2026-11-22', '2026-12-31', TZ), ['2026-11-23', '2026-11-26']);
    assert.deepEqual(occurrences(['RRULE:FREQ=WEEKLY;BYDAY=FR;UNTIL=20261205T045959Z'], '2026-11-27', '2026-11-21', '2026-12-31', TZ), ['2026-11-27', '2026-12-04']);
  });

  it('a one-off proposal item overlapping a weekly one is flagged', () => {
    const { planner } = setup();
    const p = planner.createProposal({ title: 't', items: [
      { title: 'Monday class', date: '2026-11-23', start: '10:00', end: '11:00', category: 'class', repeat: 'weekly' },
      { title: 'Dentist', date: '2026-11-30', start: '10:30', end: '11:30', category: 'personal' },
      { title: 'Tuesday meeting', date: '2026-11-24', start: '10:30', end: '11:30', category: 'personal' },
    ] }, 'hermes');
    assert.equal(p.warnings.length, 1, p.warnings.join('\n'));
    assert.match(p.warnings[0], /Monday class.*Dentist.*11\/30/);
  });

  it('drafts no crumbs and spreads blocks over the free gaps', () => {
    const s = DEFAULT_SETTINGS;
    const tiny = draftDay('2026-11-29', s, [], [{ id: 'sub', title: 'CSC301 A3 Submission', priority: 1, remaining: 5, deadline: '2026-11-29', earliest: null, createdAt: '' }]);
    assert.deepEqual(tiny.blocks, []);
    assert.deepEqual(tiny.tooSmall, [{ todoId: 'sub', title: 'CSC301 A3 Submission', minutes: 5 }]);
    const split = draftDay('2026-11-29', s, [], [{ id: 'a', title: 'A', priority: 1, remaining: 100, deadline: '2026-11-29', earliest: null, createdAt: '' }]);
    assert.deepEqual(split.blocks.map((b) => b.end - b.start), [75, 25], 'not 90 + a 10-minute crumb');
    const busy = [{ start: 9 * 60, end: 17 * 60 }];
    const two = draftDay('2026-11-29', s, busy, [
      { id: 'a', title: 'A', priority: 1, remaining: 60, deadline: '2026-11-29', earliest: null, createdAt: '1' },
      { id: 'b', title: 'B', priority: 1, remaining: 60, deadline: '2026-11-29', earliest: null, createdAt: '2' },
    ]);
    // the evening gap (17:10-22:30) is larger than the morning one (07:00-08:50); blocks spaced out inside it
    assert.deepEqual(two.blocks.map((b) => [b.title, b.start, b.end]), [['A', 1090, 1150], ['B', 1220, 1280]]);
    for (const b of [...split.blocks, ...two.blocks]) assert.ok(b.end - b.start >= s.minBlockMinutes);
  });

  it('moving an overnight event by its start keeps its length across midnight', async () => {
    const { planner, cal } = setup();
    const e = await planner.addEvent({ title: 'Night work', date: '2026-11-22', start: '22:00', end: '01:00', endDate: '2026-11-23', category: 'task' }, 'hermes');
    await planner.updateEvent(e.id, { start: '23:00' }, 'hermes');
    const moved = cal.events.get(e.id)!;
    assert.equal(moved.end, toInstant('2026-11-23', '02:00', TZ).toISOString());
    const t = { kind: 'timed' as const, date: '2026-11-22', start: '22:00', end: '01:00', endDate: '2026-11-23' };
    assert.deepEqual(movedTiming(t, { start: '20:00' }), { kind: 'timed', date: '2026-11-22', start: '20:00', end: '23:00' });
    assert.deepEqual(movedTiming(t, { date: '2026-11-25' }), { ...t, date: '2026-11-25', endDate: '2026-11-26' });
    assert.deepEqual(movedTiming(t, { end: '00:30' }), { ...t, end: '00:30' });
    assert.throws(() => movedTiming({ kind: 'timed', date: '2026-11-22', start: '10:00', end: '11:00' }, { end: '09:00' }), /before end/);
    assert.deepEqual(movedTiming({ kind: 'timed', date: '2026-11-22', start: '10:00', end: '11:00' }, { start: '23:30' }), { kind: 'timed', date: '2026-11-22', start: '23:30', end: '00:30', endDate: '2026-11-23' });
  });

  it('block_update reports overlaps; dryRun moves nothing', async () => {
    const { planner, cal } = setup();
    const b = planner.addBlock({ date: '2026-11-22', start: '10:00', end: '11:00', title: 'Reading' }, 'hermes');
    cal.add('Doctor', '2026-11-22', '12:00', '13:00');
    const preview = await planner.updateBlock(b.id, { start: '12:30', dryRun: true }, 'hermes');
    assert.deepEqual([preview.dryRun, preview.start, preview.end, preview.overlaps.map((o) => o.title)], [true, '12:30', '13:30', ['Doctor']]);
    assert.equal((await planner.day('2026-11-22')).blocks[0].start, '10:00');
    const moved = await planner.updateBlock(b.id, { start: '12:30' }, 'hermes');
    assert.deepEqual([moved.start, moved.overlaps.length], ['12:30', 1]);
    assert.deepEqual((await planner.updateBlock(b.id, { title: 'Book' }, 'hermes')).overlaps, [], 'a rename checks nothing');
  });

  it('refuses a time in the past unless allowPast', async () => {
    const { planner, cal } = setup(); // Saturday 2026-11-21 10:00
    const ev = (over: Record<string, unknown>) => ({ title: 'x', date: '2026-11-21', start: '12:00', end: '13:00', category: 'personal', ...over });
    await assert.rejects(planner.addEvent(ev({ date: '2026-11-20' }), 'hermes'), (e: PlannerError) => e.code === 'past_time' && /allowPast/.test(e.message));
    await assert.rejects(planner.addEvent(ev({ start: '09:00', end: '09:30' }), 'hermes'), /already passed/);
    await assert.rejects(planner.addEvent(ev({ start: '09:00', end: '09:30', dryRun: true }), 'hermes'), /already passed/, 'the preview says so too');
    assert.ok((await planner.addEvent(ev({ start: '09:50', end: '10:30' }), 'hermes')).id, '10 minutes ago counts as now');
    const logged = await planner.addEvent(ev({ date: '2026-11-20', allowPast: true }), 'hermes');
    assert.ok(cal.events.has(logged.id));
    await assert.rejects(planner.addEvent(ev({ date: '2026-11-01', repeat: 'weekly', until: '2026-11-15' }), 'hermes'), /series ends/);
    assert.ok((await planner.addEvent(ev({ date: '2026-11-02', repeat: 'weekly' }), 'hermes')).id, 'a running series may start in the past');
    assert.throws(() => planner.addBlock({ date: '2026-11-21', start: '08:00', end: '09:00', title: 'b' }, 'hermes'), /already passed/);
    assert.ok(planner.addBlock({ date: '2026-11-21', start: '08:00', end: '09:00', title: 'b', allowPast: true }, 'hermes').id);
    const later = await planner.addEvent(ev({ date: '2026-11-23' }), 'hermes');
    await assert.rejects(planner.updateEvent(later.id, { date: '2026-11-19' }, 'hermes'), /in the past/);
    await planner.updateEvent(later.id, { title: 'New name' }, 'hermes');
  });

  it('records failures: a partly written confirm says what went in and continues on retry; job and notifier failures', async () => {
    const { planner, cal, jobs, setClock } = setup();
    planner.addBlock({ date: '2026-11-22', start: '10:00', end: '11:00', title: 'A' }, 'hermes');
    planner.addBlock({ date: '2026-11-22', start: '12:00', end: '13:00', title: 'B' }, 'hermes');
    await planner.cal();
    const insert = cal.insertEvent.bind(cal);
    let calls = 0;
    cal.insertEvent = async (i) => {
      if (++calls === 2) throw new GoogleError(503, 'Google Calendar POST failed: Backend Error');
      return insert(i);
    };
    await assert.rejects(planner.confirm(['2026-11-22'], 'hermes'), (e: PlannerError) =>
      e.code === 'calendar_partial' && /added 10:00-11:00 A/.test(e.message) && /add 12:00-13:00 B/.test(e.message));
    const fail = planner.changes(5).find((c) => c.action === 'fail')!;
    assert.deepEqual([fail.entity, (fail.detail as any).stage, (fail.detail as any).status, (fail.detail as any).written], ['plan', 'confirm', 503, ['added 10:00-11:00 A']]);
    await planner.confirm(['2026-11-22'], 'hermes');
    assert.equal([...cal.events.values()].filter((e) => e.plannerBlockId).length, 2, 'the retry continued, nothing doubled');

    // a failing job is recorded once per error (not every tick), and its recovery too
    const sync = planner.syncDeadlines.bind(planner);
    planner.syncDeadlines = async () => { throw new GoogleError(500, 'Google Calendar PATCH failed: boom'); };
    await jobs.tick();
    setClock(SAT_10 + 30_000);
    await jobs.tick();
    assert.equal(planner.changes(50).filter((c) => c.action === 'fail' && c.entityId === 'deadlines').length, 1);
    planner.syncDeadlines = sync;
    await jobs.tick();
    assert.ok(planner.changes(5).some((c) => c.action === 'recover' && c.entityId === 'deadlines'));

    // an event write that fails is recorded with its stage
    cal.insertEvent = async () => { throw new GoogleError(403, 'Google Calendar POST failed: Forbidden'); };
    await assert.rejects(planner.addEvent({ title: 'Dentist', date: '2026-11-24', start: '15:00', end: '16:00', category: 'personal' }, 'hermes'));
    assert.equal((planner.changes(1)[0].detail as any).stage, 'event_add');
  });

  it('a notifier that rejects a message is recorded (not retried)', async () => {
    const db = openDatabase(':memory:');
    const account = new FakeAccount();
    const clock = toInstant('2026-11-22', '06:00', TZ).getTime();
    const google = new GoogleConnection(db, null, 'http://127.0.0.1:8720/oauth/callback', TZ, fetch, () => clock, account);
    const planner = new Planner(db, google, TZ, () => clock);
    account.managed.add('Lecture', '2026-11-22', '09:00', '10:00');
    const jobs = new Jobs(db, planner, async () => { throw new NotifyError(400, 'Notifier answered 400: Unexpected plan fields: remind'); }, silent, () => clock);
    await jobs.tick();
    const fail = planner.changes(10).find((c) => c.action === 'fail')!;
    assert.deepEqual([fail.entity, fail.entityId, (fail.detail as any).status], ['notify', 'plan:today:2026-11-22', 400]);
  });

  it('agenda: exams, deadlines and overdue todos ahead, sorted', async () => {
    const { planner, cal } = setup();
    cal.add('STA301H5 Final Exam', '2026-12-10', '17:00', '20:00', { category: 'class' });
    cal.add('MAT301 Quiz 7', '2026-11-30', '09:00', '09:30', { category: 'class' });
    cal.add('STA301 past exam 1 (timed)', '2026-12-05', '09:00', '10:15', { category: 'study' });
    cal.add('CSC302H5 Final Exam', '2027-01-30', '09:00', '12:00', { category: 'class' });
    planner.addTodo({ title: 'HW#4', estimateMinutes: 120, deadline: '2026-12-01' }, 'hermes');
    planner.addTodo({ title: 'Art Technical Test', estimateMinutes: 120, deadline: '2026-11-20' }, 'hermes');
    await planner.syncExamMarkers();
    const a = await planner.agenda();
    assert.deepEqual(a.items.map((i) => [i.kind, i.date, i.label ?? i.title]), [
      ['overdue', '2026-11-20', 'Art Technical Test'],
      ['exam', '2026-11-30', 'MAT301 quiz 7 09:00–09:30'],
      ['deadline', '2026-12-01', 'HW#4'],
      ['exam', '2026-12-10', 'STA301 final 17:00–20:00'],
    ]);
    assert.equal(a.items[3].daysLeft, 19);
    assert.equal((await planner.agenda(90)).items.at(-1)!.title, 'CSC302H5 Final Exam');
  });

  it('todo_schedule: preview with overlaps, then just that block in the calendar, linked to the todo', async () => {
    const { planner, cal } = setup();
    const todo = planner.addTodo({ title: 'CSC301 A3', estimateMinutes: 120, deadline: '2026-11-25', kind: 'study' }, 'hermes');
    cal.add('Doctor', '2026-11-22', '14:00', '15:00');
    const preview = await planner.scheduleTodo(todo.id, { date: '2026-11-22', start: '14:30', end: '15:30', dryRun: true }, 'hermes');
    assert.deepEqual([preview.dryRun, preview.overlaps.map((o) => o.title), cal.events.size], [true, ['Doctor'], 1]);
    const done = await planner.scheduleTodo(todo.id, { date: '2026-11-22', start: '16:00', end: '17:00' }, 'hermes');
    const block = done.block as Block;
    assert.deepEqual([block.todoId, block.inCalendar, block.pending, block.category], [todo.id, true, false, 'study']);
    assert.equal([...cal.events.values()].find((e) => e.plannerBlockId === block.id)!.summary, 'CSC301 A3');
    // a redraft keeps it and plans the rest around it
    const [day] = await planner.generate('2026-11-22', 1, 'hermes');
    assert.ok(day.blocks.some((b) => b.id === block.id));
    planner.progressTodo(todo.id, undefined, true, 'hermes');
    await assert.rejects(planner.scheduleTodo(todo.id, { date: '2026-11-23', start: '10:00', end: '11:00' }, 'hermes'), /only open todos/);
  });

  it('warns when an exam or quiz sitting is added as a todo', () => {
    const { planner } = setup();
    assert.match(planner.addTodo({ title: 'Art Technical Test', estimateMinutes: 120, deadline: '2026-11-26' }, 'hermes').warnings![0], /event_add/);
    assert.equal(planner.addTodo({ title: 'STA301 final exam prep', estimateMinutes: 600 }, 'hermes').warnings, undefined);
    assert.equal(planner.addTodo({ title: 'Groceries', estimateMinutes: 30 }, 'hermes').warnings, undefined);
  });

  it('writes logs to an append-only JSON-lines file per day', () => {
    const dir = mkdtempSync(join(tmpdir(), 'planner-log-'));
    const out: string[] = [];
    let now = new Date('2026-11-26T10:00:00Z');
    const log = jsonLinesLogger(join(dir, 'logs'), 'planner', () => now, (l) => out.push(l));
    log.info('request', { status: 200 });
    log.warn('Job failed', { job: 'x' });
    now = new Date('2026-11-27T00:00:01Z');
    log.info('next day');
    const first = readFileSync(join(dir, 'logs', 'planner-2026-11-26.jsonl'), 'utf8').trim().split('\n').map((l) => JSON.parse(l));
    assert.deepEqual(first.map((l) => [l.level, l.msg]), [['info', 'request'], ['warn', 'Job failed']]);
    assert.equal(readFileSync(join(dir, 'logs', 'planner-2026-11-27.jsonl'), 'utf8').trim().split('\n').length, 1);
    assert.equal(out.length, 3, 'stdout too');
    // a log file that cannot be written does not stop anything; said once
    writeFileSync(join(dir, 'blocked'), 'x');
    const broken = jsonLinesLogger(join(dir, 'blocked', 'logs'), 'planner', () => now, (l) => out.push(l));
    broken.info('a');
    broken.info('b');
    assert.equal(out.filter((l) => l.includes('Cannot write the log file')).length, 1);
  });
});

describe('Incident 2026-11-26 08:26 (arrival-time reminder → invented 21:00, dinner replaced)', () => {
  /** Thursday 2026-11-26 08:26 Toronto: a full day with classes and trips. */
  const THU_0826 = toInstant('2026-11-26', '08:26', TZ).getTime();
  function realDay(cal: FakeCalendar) {
    const D = '2026-11-26';
    cal.add('Wake up & breakfast', D, '06:00', '07:00', { location: 'Home', category: 'routine' });
    cal.add('Travel → Northgate Main · News', D, '07:30', '09:00', { category: 'routine' });
    cal.add('ART147H5 PRA0101 (Thu)', D, '09:00', '12:00', { location: 'Room AA02', category: 'class' });
    cal.add('Travel Northgate → Lakeside', D, '12:00', '12:40', { category: 'routine' });
    cal.add('Workout: push', D, '17:40', '19:50', { location: 'Lakeside Gym', category: 'routine' });
    cal.add('Travel → Home (bus 10)', D, '19:50', '20:30', { category: 'routine' });
    const shower = cal.add('Shower & dinner', D, '20:30', '21:30', { location: 'Home', category: 'routine', description: 'Shower 30 min + dinner' });
    cal.add('MAT301 mini (interactive)', D, '21:30', '22:00', { location: 'Home', category: 'study' });
    return shower;
  }

  it('resolve_time computes "arrive home" from the calendar (20:30), never a guess', async () => {
    const { planner, cal } = setup(THU_0826);
    realDay(cal);
    const home = await planner.resolveTime({ date: '2026-11-26', anchor: 'arrive_home' });
    assert.deepEqual([home.time, home.basis, home.source?.title], ['20:30', 'travel', 'Travel → Home (bus 10)']);
    const leave = await planner.resolveTime({ date: '2026-11-26', anchor: 'leave_home' });
    assert.deepEqual([leave.time, leave.source?.title], ['07:30', 'Travel → Northgate Main · News']);
    assert.equal((await planner.resolveTime({ date: '2026-11-26', anchor: 'after', event: 'workout' })).time, '19:50');
    const before = await planner.resolveTime({ date: '2026-11-26', anchor: 'before', event: 'MAT301', offset: -10 });
    assert.deepEqual([before.time, before.baseTime, before.offsetMinutes], ['21:20', '21:30', -10]);
    assert.equal((await planner.resolveTime({ date: '2026-11-26', anchor: 'now', offset: 30 })).time, '08:56');
    assert.equal((await planner.resolveTime({ date: '2026-11-26', anchor: 'after' })).source?.title, 'Travel → Northgate Main · News', 'the item going on now (08:26)');
    // several items match: ask, do not pick
    await assert.rejects(planner.resolveTime({ date: '2026-11-26', anchor: 'after', event: 'travel' }), (e: PlannerError) => e.code === 'ambiguous' && /19:50-20:30 Travel → Home/.test(e.message));
    await assert.rejects(planner.resolveTime({ date: '2026-11-26', anchor: 'after', event: 'no such item' }), (e: PlannerError) => e.code === 'not_found');
    await assert.rejects(planner.resolveTime({ date: '2026-11-27', anchor: 'arrive_home' }), (e: PlannerError) => e.code === 'not_found' && /Ask the owner/.test(e.message));
    await assert.rejects(planner.resolveTime({ date: '2026-11-27', anchor: 'now' }), /only for today/);
    await assert.rejects(planner.resolveTime({ date: '2026-11-26', anchor: 'home' }), /anchor must be one of/);
    await assert.rejects(planner.resolveTime({ date: '2026-11-26', anchor: 'arrive_home', offset: 9999 }), /offset/);
  });

  it('resolve_time falls back to locations when there is no travel event; "Homework" is not home', async () => {
    const { planner, cal } = setup(THU_0826);
    cal.add('Homework', '2026-11-28', '09:00', '11:00', { location: 'Lakeside Library' });
    cal.add('Dinner', '2026-11-28', '18:00', '19:00', { location: 'Home' });
    const r = await planner.resolveTime({ date: '2026-11-28', anchor: 'arrive_home' });
    assert.deepEqual([r.time, r.basis, r.source?.title], ['18:00', 'location', 'Dinner']);
    await assert.rejects(planner.resolveTime({ date: '2026-11-28', anchor: 'leave_home' }), (e: PlannerError) => e.code === 'not_found');
    const { planner: offline } = setup(THU_0826, false);
    await assert.rejects(offline.resolveTime({ date: '2026-11-26', anchor: 'arrive_home' }), (e: PlannerError) => e.code === 'calendar_not_connected');
  });

  it('remind_at: one message at the exact time (anchor or given), alone, once; late ones say so; cancel keeps the record', async () => {
    const { planner, cal, sent, jobs, setClock, db } = setup(THU_0826);
    realDay(cal);
    cal.add('Snack', '2026-11-26', '20:30', '20:40', { category: 'routine' }); // would be bundled / quiet as a calendar event
    await planner.updateSettings({ quietEvents: ['Shower', 'Snack'] }, 'hermes');
    const alarm = await planner.addAlarm({ date: '2026-11-26', anchor: 'arrive_home', text: 'Put the handle on the bag' }, 'hermes');
    assert.deepEqual([alarm.time, alarm.status, alarm.anchor?.source?.title], ['20:30', 'pending', 'Travel → Home (bus 10)']);
    assert.equal((await planner.addAlarm({ date: '2026-11-26', time: '20:30', text: 'Put the handle on the bag' }, 'hermes')).duplicate, true, 'a retried call adds nothing');
    assert.equal(cal.events.size, 9, 'no calendar event');
    await assert.rejects(planner.addAlarm({ date: '2026-11-26', time: '07:00', text: 'x' }, 'hermes'), (e: PlannerError) => e.code === 'past_time');
    await assert.rejects(planner.addAlarm({ date: '2026-11-26', time: '21:00', anchor: 'arrive_home', text: 'x' }, 'hermes'), /either time/);
    await assert.rejects(planner.addAlarm({ date: '2026-11-26', time: '21:00' }, 'hermes'), /text/);

    setClock(toInstant('2026-11-26', '20:29', TZ).getTime());
    await jobs.alarms();
    assert.equal(sent.filter((e) => e.type === 'alarm').length, 0, 'not before its time');
    setClock(toInstant('2026-11-26', '20:30', TZ).getTime() + 20_000);
    await jobs.tick();
    await jobs.tick();
    const alarms = sent.filter((e) => e.type === 'alarm');
    assert.equal(alarms.length, 1, 'once');
    assert.ok(alarms[0].type === 'alarm');
    assert.deepEqual(alarms[0].alarm, { text: 'Put the handle on the bag', date: '2026-11-26', time: '20:30', at: toInstant('2026-11-26', '20:30', TZ).toISOString() });
    assert.equal(planner.alarms('all')[0].status, 'sent');

    // the planner was down at 21:45: sent when it runs again, marked late
    const missed = await planner.addAlarm({ date: '2026-11-26', time: '21:45', text: 'Water the plants' }, 'hermes');
    setClock(toInstant('2026-11-26', '22:02', TZ).getTime());
    await jobs.tick();
    const late = sent.filter((e) => e.type === 'alarm').at(-1)!;
    assert.ok(late.type === 'alarm' && late.alarm.lateMinutes === 17 && late.key !== alarms[0].key);
    assert.equal(planner.alarms('all').find((a) => a.id === missed.id)!.lateMinutes, 17);

    // cancel: only pending; the row stays
    const later = await planner.addAlarm({ date: '2026-11-27', time: '08:00', text: 'Lunch box' }, 'hermes');
    assert.equal(planner.alarms().length, 1);
    assert.equal(planner.cancelAlarm(later.id, { reason: 'cancelled by the owner' }, 'hermes').status, 'cancelled');
    assert.throws(() => planner.cancelAlarm(later.id, {}, 'hermes'), /only a pending/);
    assert.equal((db.prepare('SELECT COUNT(*) AS n FROM alarms').get() as { n: number }).n, 3, 'never deleted');
    const log = planner.changes(50).filter((c) => c.entity === 'alarm').map((c) => c.action);
    assert.deepEqual(log.sort(), ['cancel', 'create', 'create', 'create', 'send', 'send']);
  });

  it('remind_at: a notifier that rejects the message marks it failed (recorded), other errors retry', async () => {
    const { planner, db, setClock } = setup(THU_0826);
    let mode: 'down' | 'reject' = 'down';
    const failing = new Jobs(db, planner, async () => {
      throw mode === 'down' ? new NotifyError(0, 'Notifier unreachable') : new NotifyError(400, 'type must be one of plan, reminder');
    }, silent, () => THU_0826 + 10 * 60_000);
    await planner.addAlarm({ date: '2026-11-26', time: '08:30', text: 'Leave now' }, 'hermes');
    setClock(THU_0826 + 10 * 60_000);
    await failing.tick();
    assert.equal(planner.alarms()[0].status, 'pending', 'unreachable: retried next tick');
    mode = 'reject';
    await failing.tick();
    assert.equal(planner.alarms('all')[0].status, 'failed');
    assert.ok(planner.changes(10).some((c) => c.entity === 'alarm' && c.action === 'fail'));
  });

  it('replace returns the change id of each removal; restore puts the event back exactly, once', async () => {
    const { planner, cal } = setup(THU_0826);
    const showerId = realDay(cal);
    const added = await planner.addEvent({ title: 'Put the handle on the bag', date: '2026-11-26', start: '21:00', end: '21:05', category: 'personal', replace: true }, 'hermes');
    assert.equal(added.replaced[0].title, 'Shower & dinner');
    const changeId = added.replaced[0].changeId!;
    assert.ok(Number.isInteger(changeId));
    assert.ok(!cal.events.has(showerId));
    const removal = planner.changes(5).find((c) => c.id === changeId)!;
    assert.deepEqual([removal.action, removal.entityId], ['remove', showerId]);

    const preview = await planner.restore(changeId, { dryRun: true }, 'hermes');
    assert.deepEqual([preview.dryRun, preview.title, preview.overlaps.map((o) => o.title)], [true, 'Shower & dinner', ['Put the handle on the bag']]);
    const size = cal.events.size;
    const restored = await planner.restore(changeId, {}, 'hermes');
    assert.equal(cal.events.size, size + 1);
    const back = cal.events.get(restored.id!)!;
    assert.deepEqual([back.summary, back.location, back.description, back.category, localParts(new Date(back.start!), TZ).time, localParts(new Date(back.end!), TZ).time],
      ['Shower & dinner', 'Home', 'Shower 30 min + dinner', 'routine', '20:30', '21:30']);
    const log = planner.changes(3).find((c) => c.action === 'restore')!;
    assert.deepEqual([(log.detail as any).sourceChange, (log.detail as any).sourceEventId], [changeId, showerId]);
    await assert.rejects(planner.restore(changeId, {}, 'hermes'), (e: PlannerError) => e.code === 'already_restored');
    await assert.rejects(planner.restore(log.id, {}, 'hermes'), /only a removed event or plan block/);
    await assert.rejects(planner.restore(99999, {}, 'hermes'), (e: PlannerError) => e.status === 404);
  });

  it('restore puts a removed plan block back into the draft', async () => {
    const { planner } = setup(THU_0826);
    const block = planner.addBlock({ date: '2026-11-27', start: '10:00', end: '11:00', title: 'S10' }, 'hermes');
    planner.removeBlock(block.id, 'hermes', 'replaced by event x');
    const removal = planner.changes(1)[0];
    const out = await planner.restore(removal.id, {}, 'hermes');
    assert.equal(out.entity, 'block');
    const day = await planner.day('2026-11-27');
    assert.deepEqual(day.blocks.map((b) => [b.id, b.start, b.end, b.title]), [[block.id, '10:00', '11:00', 'S10']]);
    await assert.rejects(planner.restore(removal.id, {}, 'hermes'), /already restored/);
  });

  it('API: resolve, alarms and restore routes', async () => {
    const { planner, cal } = setup(THU_0826);
    realDay(cal);
    const server = createApi(planner, async () => 'delivered', [{ name: 'hermes-broker', key: 'k'.repeat(40) }], silent);
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    const headers = { 'X-Planner-Key': 'k'.repeat(40), 'Content-Type': 'application/json' };
    const post = (path: string, body: unknown = {}) => fetch(`${base}${path}`, { method: 'POST', headers, body: JSON.stringify(body) });
    try {
      const r = (await (await fetch(`${base}/time/resolve?date=2026-11-26&anchor=arrive_home`, { headers })).json()) as any;
      assert.equal(r.time, '20:30');
      assert.equal((await fetch(`${base}/time/resolve?date=2026-11-26&anchor=before&event=${encodeURIComponent('shower')}&offset=-5`, { headers }).then((x) => x.json()) as any).time, '20:25');
      assert.equal((await fetch(`${base}/time/resolve?date=2026-11-26&anchor=after&event=${encodeURIComponent('travel')}`, { headers })).status, 409);
      assert.equal((await fetch(`${base}/time/resolve?date=2026-11-26&anchor=x`, { headers })).status, 400);
      const created = await post('/alarms', { date: '2026-11-26', anchor: 'arrive_home', text: 'Bag' });
      assert.equal(created.status, 200);
      const alarm = ((await created.json()) as any).alarm;
      assert.equal(((await (await fetch(`${base}/alarms`, { headers })).json()) as any).alarms.length, 1);
      assert.equal((await post(`/alarms/${alarm.id}/cancel`, { reason: 'x' })).status, 200);
      assert.equal((await post('/alarms', { date: '2026-11-26', time: '21:00', text: 'x', extra: 1 })).status, 400);
      const ev = await planner.addEvent({ title: 'x', date: '2026-11-27', start: '10:00', end: '11:00', category: 'personal' }, 'hermes');
      await planner.removeEvent(ev.id, {}, 'hermes');
      const removal = planner.changes(1)[0];
      const restore = await post(`/changes/${removal.id}/restore`, { dryRun: true });
      assert.equal(restore.status, 200);
      assert.equal(((await restore.json()) as any).restored.dryRun, true);
      assert.equal((await post(`/changes/${removal.id}/restore`)).status, 200);
      assert.equal((await post(`/changes/${removal.id}/restore`)).status, 409);
    } finally {
      server.close();
    }
  });
});

function toMin(t: string): number {
  return Number(t.slice(0, 2)) * 60 + Number(t.slice(3, 5));
}

describe('Reality changed (2026-11-26)', () => {
  /** Thursday 2026-11-26 13:57 Toronto (18:57 UTC): "the trip back from Northgate takes 50 minutes, not 40". */
  const THU_1357 = toInstant('2026-11-26', '13:57', TZ).getTime();
  const D = '2026-11-26';
  const LIVE = {
    homePlace: 'Home',
    places: [{ name: 'Home', match: ['home'] }, { name: 'Lakeside', match: ['Lakeside', 'Library', 'Main Gym'] }, { name: 'Northgate', match: ['Northgate', 'Room AA'] }],
    travel: [{ from: 'Home', to: 'Lakeside', minutes: 40 }, { from: 'Home', to: 'Northgate', minutes: 90 }, { from: 'Northgate', to: 'Lakeside', minutes: 40 }],
    protectedEvents: ['exam', 'test', 'midterm', 'ART147'],
    lastBus: { weekday: '01:22', saturday: '22:00', sunday: '21:40' },
  };
  /** The owner's real 2026-11-26 from the final-exam plan (Hermes state.db message 1031), title -> id. */
  function realDay(cal: FakeCalendar): Record<string, string> {
    const ids: Record<string, string> = {};
    const add = (title: string, start: string, end: string, extra: Partial<CalendarEvent>) => (ids[title] = cal.add(title, D, start, end, extra));
    cal.add('Due (by this day): Art Technical Test', D, '00:00', '00:00', { allDay: true, date: D, endDate: '2026-11-27', start: null, end: null, category: 'deadline', deadlineTodoId: 't1' });
    add('Wake up & breakfast', '06:00', '07:00', { location: 'Home', category: 'routine' });
    add('LeetCode problem (home)', '07:00', '07:30', { location: 'Home', category: 'task' });
    add('Travel → Northgate Main · News', '07:30', '09:00', { category: 'routine' });
    add('ART147H5 PRA0101 (Thu)', '09:00', '12:00', { location: 'Room AA02', category: 'class', recurringEventId: 'fasseries' });
    add('Travel Northgate → Lakeside', '12:00', '12:40', { category: 'routine' });
    add('Lunch (meal prep)', '12:40', '13:10', { category: 'routine' });
    add('S1 · STA301 diagnostic 1: ch. 1, 3', '13:10', '14:25', { location: 'Lakeside Library', category: 'study' });
    add('STA301H5 LEC0101 (Thu)', '14:00', '15:00', { location: 'Room 150', category: 'class', recurringEventId: 'staseries' });
    add('Mail: check + 2 replies', '14:25', '14:55', { category: 'task' });
    add('C1 · CSC301 diagnostic', '14:55', '16:10', { location: 'Lakeside Library', category: 'study' });
    add('Snack (yogurt)', '16:10', '16:25', { category: 'routine' });
    add('T1 · CSC302 diagnostic', '16:25', '17:40', { location: 'Lakeside Library', category: 'study' });
    add('Workout: push', '17:40', '19:50', { location: 'Lakeside Gym', category: 'routine' });
    add('Travel → Home (bus 10)', '19:50', '20:30', { category: 'routine' });
    add('Shower & dinner', '20:30', '21:30', { location: 'Home', category: 'routine' });
    add('MAT301 mini (interactive)', '21:30', '22:00', { location: 'Home', category: 'study' });
    add('Journal + daily report', '22:00', '22:15', { location: 'Home', category: 'personal' });
    return ids;
  }
  const times = (cal: FakeCalendar, id: string) => {
    const e = cal.events.get(id)!;
    return `${localParts(new Date(e.start!), TZ).time}-${localParts(new Date(e.end!), TZ).time}`;
  };
  async function ready(now = THU_1357) {
    const t = setup(now);
    await t.planner.cal();
    t.planner.updateSettings(LIVE, 'system');
    return { ...t, ids: realDay(t.cal) };
  }

  it("failure 1: Kelly's one-item travel list with invented names merges into the table; unknown names are refused", async () => {
    const { planner } = await ready();
    const s = planner.updateSettings({ travel: [{ from: 'Northgate Main Campus', to: 'Lakeside Campus', minutes: 50 }] }, 'hermes');
    assert.deepEqual(s.travel, [{ from: 'Home', to: 'Lakeside', minutes: 40 }, { from: 'Home', to: 'Northgate', minutes: 90 }, { from: 'Northgate', to: 'Lakeside', minutes: 50 }]);
    const log = planner.changes(1)[0];
    assert.equal((log.detail as any).merged, true);
    assert.equal((log.detail as any).before.travel.length, 3, 'before -> after of the whole list is logged');
    assert.throws(() => planner.updateSettings({ travel: [{ from: 'Riverton', to: 'Lakeside', minutes: 30 }] }, 'hermes'),
      (e: PlannerError) => e.code === 'unknown_place' && /Known places: Home, Lakeside, Northgate/.test(e.message));
    assert.equal(planner.settings().travel.length, 3, 'nothing changed by the refused call');
    // a place merges by name; operators (system) still replace the list
    assert.equal(planner.updateSettings({ places: [{ name: 'Lakeside', match: ['Deerfield'] }] }, 'hermes').places.find((p) => p.name === 'Lakeside')!.match.at(-1), 'Deerfield');
    assert.equal(planner.updateSettings({ travel: [{ from: 'Home', to: 'Lakeside', minutes: 40 }] }, 'system').travel.length, 1);
  });

  it('"it takes 50 minutes, fix today and later": travel_set + apply changes the trips and moves what follows, one batch; undo puts all back', async () => {
    const { planner, cal, ids } = await ready();
    const later = cal.add('Travel Northgate → Lakeside', '2026-11-30', '12:00', '12:40', { category: 'routine' });
    const laterLunch = cal.add('Lunch', '2026-11-30', '12:40', '13:10', { category: 'routine' });
    const out = await planner.travelSet({ from: 'Northgate Main Campus', to: 'Lakeside Campus', minutes: 50, apply: true }, 'hermes');
    assert.deepEqual([out.from, out.to, out.before, out.settingsChanged], ['Northgate', 'Lakeside', 40, true]);
    assert.deepEqual(out.affected.map((c) => `${c.date} ${c.from.start}-${c.from.end}->${c.to.end}`), ['2026-11-26 12:00-12:40->12:50', '2026-11-30 12:00-12:40->12:50']);
    const expected: Record<string, string> = {
      'Travel Northgate → Lakeside': '12:00-12:50', 'Lunch (meal prep)': '12:40-13:10' /* already over: kept */, 'S1 · STA301 diagnostic 1: ch. 1, 3': '13:10-14:35' /* in progress */,
      'STA301H5 LEC0101 (Thu)': '14:00-15:00', 'Mail: check + 2 replies': '14:35-15:05', 'C1 · CSC301 diagnostic': '15:05-16:20',
      'Snack (yogurt)': '16:20-16:35', 'T1 · CSC302 diagnostic': '16:35-17:50', 'Workout: push': '17:50-20:00', 'Travel → Home (bus 10)': '20:00-20:40',
      'Shower & dinner': '20:40-21:40', 'MAT301 mini (interactive)': '21:40-22:10', 'Journal + daily report': '22:10-22:25',
      'ART147H5 PRA0101 (Thu)': '09:00-12:00', 'Travel → Northgate Main · News': '07:30-09:00',
    };
    for (const [title, want] of Object.entries(expected)) assert.equal(times(cal, ids[title]), want, title);
    assert.equal(times(cal, later), '12:00-12:50');
    assert.equal(times(cal, laterLunch), '12:50-13:20');
    const applied = out.applied!;
    assert.deepEqual(applied.kept.map((k) => k.title), ['Lunch (meal prep)']);
    assert.equal(applied.changes.find((c) => c.title.startsWith('S1'))!.how, 'extended');
    assert.equal(planner.settings().travel.find((t) => t.from === 'Northgate')!.minutes, 50);
    // every change is in change_log with the same batch, plus the summary row
    const batch = out.batch!;
    const rows = planner.changes(60).filter((c) => (c.detail as any).batch === batch || c.entityId === batch);
    assert.equal(rows.filter((r) => r.entity === 'event' && r.action === 'update').length, applied.changes.length);
    assert.ok(rows.some((r) => r.entity === 'settings'));
    assert.ok(rows.some((r) => r.entity === 'batch' && r.action === 'travel_apply'));
    const one = rows.find((r) => r.entityId === ids['Workout: push'])!.detail as any;
    assert.deepEqual([one.before.timing.start, one.after.timing.start, one.via], ['17:40', '17:50', 'travel_apply']);

    // "undo that": the latest batch goes back as it was, settings included; a second undo of it does nothing
    const undone = await planner.undo({}, 'hermes');
    assert.equal(undone.target, `batch ${batch} (latest)`);
    assert.equal(undone.skipped.length, 0, JSON.stringify(undone.skipped));
    for (const [title, want] of [['Workout: push', '17:40-19:50'], ['Travel Northgate → Lakeside', '12:00-12:40'], ['S1 · STA301 diagnostic 1: ch. 1, 3', '13:10-14:25']]) assert.equal(times(cal, ids[title]), want, title);
    assert.equal(times(cal, laterLunch), '12:40-13:10');
    assert.equal(planner.settings().travel.find((t) => t.from === 'Northgate')!.minutes, 40);
    const again = await planner.undo({ batch }, 'hermes');
    assert.equal(again.undone.length, 0);
    assert.ok(again.skipped.every((x) => /already undone/.test(x.reason)));
    assert.ok(planner.changes(100).filter((c) => c.action === 'undo').length > 10, 'every undo step is logged');
  });

  it('failure 2: block_update args on a calendar EVENT id work as item_update, and the rest of the day follows', async () => {
    const { planner, cal, ids } = await ready();
    const out = await planner.updateItem(ids['Travel Northgate → Lakeside'], { date: D, start: '12:00', end: '12:50' }, 'hermes');
    assert.equal(out.kind, 'event');
    assert.equal(out.changes[0].how, 'changed');
    assert.equal(times(cal, ids['C1 · CSC301 diagnostic']), '15:05-16:20');
    // a plan block id works the same way
    const block = planner.addBlock({ date: '2026-11-27', start: '10:00', end: '11:00', title: 'S2 review', category: 'study' }, 'hermes');
    const next = planner.addBlock({ date: '2026-11-27', start: '11:00', end: '12:00', title: 'S3 review', category: 'study' }, 'hermes');
    const moved = await planner.updateItem(block.id, { extendMinutes: 15 }, 'hermes');
    assert.deepEqual(moved.changes.map((c) => `${c.title} ${c.to.start}-${c.to.end} ${c.how}`), ['S2 review 10:00-11:15 changed', 'S3 review 11:15-12:15 moved']);
    assert.equal((await planner.day('2026-11-27')).blocks.find((b) => b.id === next.id)!.start, '11:15');
    // ids that are neither: a clear 404, never a guess
    await assert.rejects(planner.updateItem('nosuchid123', { end: '12:00' }, 'hermes'), (e: PlannerError) => e.status === 404 && /Call day/.test(e.message));
  });

  it('"my lunch is 30 minutes, apply it": retime every lunch ahead, then reflow each day; past and fixed ones are left', async () => {
    const { planner, cal, ids } = await ready();
    const fri = cal.add('Lunch', '2026-11-27', '12:00', '13:00', { category: 'routine' });
    const friStudy = cal.add('Study', '2026-11-27', '13:00', '14:00', { category: 'study' });
    const sat = cal.add('Lunch (meal prep)', '2026-11-28', '12:00', '12:20', { category: 'routine' });
    const satNext = cal.add('Walk', '2026-11-28', '12:20', '13:00', { category: 'personal' });
    const out = await planner.retimeMatching({ words: ['lunch'], minutes: 30 }, 'hermes');
    assert.equal(times(cal, fri), '12:00-12:30');
    assert.equal(times(cal, friStudy), '13:00-14:00', 'a shorter lunch pulls nothing earlier');
    assert.equal(times(cal, sat), '12:00-12:30');
    assert.equal(times(cal, satNext), '12:30-13:10', 'a longer lunch moves what follows');
    assert.equal(times(cal, ids['Lunch (meal prep)']), '12:40-13:10', "today's lunch is over");
    assert.ok(out.skipped.some((x) => x.date === D && x.reason === 'started'));
    assert.ok(out.batch);
    assert.equal(out.changes.length, 3);
    const dry = await planner.retimeMatching({ words: ['lunch'], minutes: 45, dryRun: true }, 'hermes');
    assert.equal(dry.dryRun, true);
    assert.equal(times(cal, fri), '12:00-12:30', 'dry run writes nothing');
  });

  it('never past sleepStart, around protected events, and "70 minutes late from 9" from a point in time', async () => {
    const { planner, cal } = await ready(toInstant('2026-11-27', '08:00', TZ).getTime());
    const F = '2026-11-28';
    const a = cal.add('Review A', F, '13:00', '14:00', { category: 'study' });
    const b = cal.add('Review B', F, '14:00', '15:00', { category: 'study' });
    cal.add('STA301 Final Exam', F, '15:00', '17:00', { category: 'class' });
    const late = cal.add('Tidy up', F, '22:30', '23:00', { category: 'routine' });
    const lateStudy = cal.add('Mistake notes', F, '21:30', '22:30', { category: 'study' });
    const r = await planner.updateItem(a, { extendMinutes: 30 }, 'hermes');
    assert.equal(times(cal, b), '14:30-15:00', 'study is shortened to end at the exam (not moved over it)');
    assert.equal(r.changes.find((c) => c.title === 'Review B')!.how, 'shrunk');
    const view = await planner.reflowDay({ date: F, at: '21:00', extendMinutes: 70 }, 'hermes');
    assert.equal(times(cal, lateStudy), '22:10-23:00', 'shrunk to sleepStart 23:00');
    assert.equal(times(cal, late), '22:30-23:00', 'a routine that would pass 23:00 stays and is reported');
    assert.deepEqual(view.notFitted.map((n) => n.title), ['Tidy up']);
    await assert.rejects(planner.reflowDay({ date: '2026-11-20', at: '10:00', extendMinutes: 10 }, 'hermes'), (e: PlannerError) => e.code === 'past_time');
  });

  it('notes keep their line breaks (up to 4000 characters), titles stay one line', async () => {
    const { planner, cal } = await ready();
    const ev = await planner.addEvent({ title: 'Session\nprep', date: '2026-11-27', start: '10:00', end: '11:00', category: 'personal', notes: '1. open\r\n2. paste\u0007\r3. run   \n' }, 'hermes');
    assert.equal(cal.events.get(ev.id)!.description, '1. open\n2. paste\n3. run');
    assert.equal(cal.events.get(ev.id)!.summary, 'Session prep');
    await planner.updateEvent(ev.id, { notes: 'a\n'.repeat(1999) + 'b' }, 'hermes');
    assert.equal(cal.events.get(ev.id)!.description!.split('\n').length, 2000);
    await assert.rejects(planner.updateEvent(ev.id, { notes: 'x'.repeat(4001) }, 'hermes'), /longer than 4000/);
    const todo = planner.addTodo({ title: 't', estimateMinutes: 30, notes: 'a\r\nb' }, 'hermes');
    assert.equal(todo.notes, 'a\nb');
  });

  it('API: item, reflow, retime, travel and undo routes', async () => {
    const { planner, ids } = await ready();
    const server = createApi(planner, async () => 'delivered', [{ name: 'hermes-broker', key: 'k'.repeat(40) }], silent);
    await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
    const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    const headers = { 'X-Planner-Key': 'k'.repeat(40), 'Content-Type': 'application/json' };
    const post = (path: string, body: unknown = {}) => fetch(`${base}${path}`, { method: 'POST', headers, body: JSON.stringify(body) });
    try {
      const item = await post(`/items/${ids['Travel Northgate → Lakeside']}/update`, { minutes: 50, dryRun: true });
      assert.equal(item.status, 200);
      assert.equal(((await item.json()) as any).changes.length, 11);
      assert.equal((await post('/reflow', { date: D, itemId: ids['Workout: push'], extendMinutes: 10, dryRun: true })).status, 200);
      assert.equal((await post('/items/retime', { words: ['lunch'], minutes: 30, dryRun: true })).status, 200);
      const travel = await post('/travel', { from: 'Northgate', to: 'Lakeside', minutes: 50 });
      assert.equal(travel.status, 200);
      assert.equal(((await travel.json()) as any).affected.length, 1);
      assert.equal((await post('/travel', { from: 'Mars', to: 'Lakeside', minutes: 50 })).status, 400);
      assert.equal((await post('/travel/apply', { from: 'Northgate', to: 'Lakeside' })).status, 200);
      const undo = await post('/changes/undo', {});
      assert.equal(undo.status, 200);
      assert.ok(((await undo.json()) as any).undone.length >= 1);
      assert.equal((await post('/reflow', { date: D, extra: 1 })).status, 400);
    } finally {
      server.close();
    }
  });
});

describe('reflow (pure)', () => {
  const item = (key: string, start: number, end: number, extra: Partial<FlowItem> = {}): FlowItem => ({ key, title: key, start, end, fixed: null, obstacle: false, shrinkable: false, ...extra });
  it('a gap absorbs the delay; parallel items stay; nothing is pulled earlier', () => {
    const items = [item('a', 600, 660), item('b', 660, 720), item('gap', 760, 800), item('par', 610, 640)];
    const r = reflow(items, { key: 'a', start: 600, end: 700 }, { limit: 1380, minBlock: 25, now: null });
    assert.deepEqual(r.moves.map((m) => [m.key, m.to.start, m.to.end]), [['a', 600, 700], ['b', 700, 760]]);
    const shorter = reflow(items, { key: 'a', start: 600, end: 630 }, { limit: 1380, minBlock: 25, now: null });
    assert.deepEqual(shorter.moves.map((m) => m.key), ['a']);
  });
  it('fixed items never move; a moved one jumps over an obstacle it cannot shrink before', () => {
    const items = [item('a', 600, 660), item('meal', 660, 690), item('exam', 690, 750, { fixed: 'exam', obstacle: true }), item('class', 700, 760, { fixed: 'class' })];
    const r = reflow(items, { key: 'a', start: 600, end: 680 }, { limit: 1380, minBlock: 25, now: null });
    assert.deepEqual(r.moves.map((m) => [m.key, m.to.start, m.to.end]), [['a', 600, 680], ['meal', 750, 780]]);
  });
});

describe('Bulk changes run once and one at a time (2026-11-26 travel incident)', () => {
  it('a repeated request waits for the first run; different requests never interleave', async () => {
    const { BulkRunner } = await import('./api.js');
    const runner = new BulkRunner();
    const log: string[] = [];
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    let runs = 0;
    const slow = async () => { runs++; log.push('a:start'); await gate; log.push('a:end'); return { changes: ['x'] }; };
    const key = 'a'.repeat(32);
    const first = runner.run({ requestKey: key }, slow);
    const retry = runner.run({ requestKey: key }, slow); // the client timed out and sent it again
    const other = runner.run({ requestKey: 'b'.repeat(32) }, async () => { log.push('b'); return 1; });
    await new Promise((r) => setTimeout(r, 10));
    assert.deepEqual(log, ['a:start']); // b waits for a
    release();
    assert.deepEqual(await first, { changes: ['x'] });
    assert.deepEqual(await retry, { changes: ['x'] });
    await other;
    assert.equal(runs, 1);
    assert.deepEqual(log, ['a:start', 'a:end', 'b']);
    const body: Record<string, unknown> = { requestKey: key, date: '2026-12-01' };
    await runner.run(body, () => 0);
    assert.equal('requestKey' in body, false); // removed before the route checks its fields
  });
});
