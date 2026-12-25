import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { formatAlarm, formatCalendar, formatPlan, formatReminder, parseAlarm, parseCalendar, parsePlan, parseReminder } from './plan-format.js';

const USER = '123456789012345678';
const day = (over: Record<string, unknown> = {}) => ({
  date: '2026-11-23',
  weekday: 'Mon',
  status: 'draft',
  blocks: [{ start: '07:00', end: '08:30', title: 'Algorithms homework' }],
  events: [
    { start: '09:00', end: '11:00', title: 'CSC303 lecture', allDay: false },
    { start: null, end: null, title: 'Holiday', allDay: true },
  ],
  unscheduled: [],
  ...over,
});

describe('plan messages', () => {
  it('tomorrow: calendar events and blocks in time order, how to change and confirm', () => {
    const text = formatPlan(parsePlan({ kind: 'proposal', days: [day()], calendarConnected: true, todayBlocks: [{ start: '10:00', end: '11:00', title: 'Workout' }] }), USER);
    assert.ok(text.startsWith(`<@${USER}> **📝 Draft plan for tomorrow, Mon 11/23**`), text);
    const lines = text.split('\n');
    assert.deepEqual(lines.slice(1, 4), ['📅 All day Holiday', '• 07:00–08:30 Algorithms homework ✏️', '📅 09:00–11:00 CSC303 lecture']);
    const coloured = formatPlan(parsePlan({ kind: 'today', calendarConnected: true, days: [day({
      blocks: [{ start: '07:00', end: '08:30', title: 'Review', category: 'study' }],
      events: [{ start: '09:00', end: '11:00', title: 'Lecture', allDay: false, category: 'class' }, { start: null, end: null, title: 'Due: report', allDay: true, category: 'deadline' }],
    })] }), null);
    assert.deepEqual(coloured.split(String.fromCharCode(10)).slice(1, 4), ['🔴 All day Due' + String.fromCharCode(92) + ': report', '🩵 07:00–08:30 Review ✏️', '🔵 09:00–11:00 Lecture']);
    assert.throws(() => parsePlan({ kind: 'today', calendarConnected: true, days: [day({ blocks: [{ start: '07:00', end: '08:00', title: 'x', category: 'evil' }] })] }), /category/);
    assert.match(text, /Planned work: 1 h 30 min/);
    assert.match(text, /Planned for today: Workout/);
    assert.match(text, /@Kelly confirm tomorrow's plan/);
    assert.doesNotMatch(text, /not connected/);
  });

  it('today and week variants; unscheduled work is flagged', () => {
    const today = formatPlan(parsePlan({ kind: 'today', days: [day({ status: 'confirmed', unscheduled: [{ title: 'Report', minutes: 90 }] })], calendarConnected: false }), USER);
    assert.match(today, /☀️ Plan for today, Mon 11\/23\*\*\n/);
    assert.match(today, /No time left for: Report 1 h 30 min/);
    assert.match(today, /connect my calendar/);
    const days = Array.from({ length: 7 }, (_, i) => day({ date: `2026-11-${23 + i}`, weekday: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][i] }));
    const week = formatPlan(parsePlan({ kind: 'week', days, calendarConnected: true }), USER);
    assert.match(week, /next week, Mon 11\/23–Sun 11\/29/);
    assert.ok(week.length <= 2000);
  });

  it('weekday names from the planner, nothing else', () => {
    const names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
    const days = names.map((weekday, i) => day({ date: `2026-11-${23 + i}`, weekday }));
    assert.match(formatPlan(parsePlan({ kind: 'week', days, calendarConnected: true }), USER), /next week, Mon 11\/23–Sun 11\/29/);
    assert.throws(() => parsePlan({ kind: 'today', days: [day({ weekday: 'Someday' })], calendarConnected: true }), /weekday/);
  });

  it('overdue todos: one line, once per message, optional for older planners (2026-11-26)', () => {
    const overdue = [{ title: 'Art Technical Test', deadline: '2026-11-26', minutes: 120 }];
    for (const kind of ['today', 'proposal'] as const) {
      const text = formatPlan(parsePlan({ kind, days: [day({ overdue })], calendarConnected: true }), USER);
      assert.match(text, /📌 Past the deadline, so no longer planned: Art Technical Test \(due 11\/26, 2 h left\)/, kind);
    }
    const days = Array.from({ length: 7 }, (_, i) => day({ date: `2026-11-${23 + i}`, weekday: ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][i], overdue }));
    const week = formatPlan(parsePlan({ kind: 'week', days, calendarConnected: true }), USER);
    assert.equal(week.split('📌').length - 1, 1);
    assert.doesNotMatch(formatPlan(parsePlan({ kind: 'today', days: [day()], calendarConnected: true }), USER), /📌/);
    assert.throws(() => parsePlan({ kind: 'today', days: [day({ overdue: [{ title: 'x', deadline: '11/26', minutes: 1 }] })], calendarConnected: true }), /deadline/);
    assert.throws(() => parsePlan({ kind: 'today', days: [day({ overdue: [{ title: 'x', deadline: '2026-11-26', minutes: 1, todoId: 'a' }] })], calendarConnected: true }), /Unexpected/);
  });

  it('neutralises markdown, links and mentions in titles', () => {
    const text = formatPlan(parsePlan({ kind: 'today', days: [day({ blocks: [{ start: '07:00', end: '08:00', title: '[click](https://evil.example) @everyone **bold** `x`' }] })], calendarConnected: true }), null);
    assert.doesNotMatch(text, /\[click\]\(https:\/\/evil/);
    assert.doesNotMatch(text, /@everyone/);
    assert.doesNotMatch(text, /\*\*bold\*\*/);
  });

  it('rejects malformed plans', () => {
    for (const p of [
      { kind: 'other', days: [day()], calendarConnected: true },
      { kind: 'today', days: [], calendarConnected: true },
      { kind: 'today', days: [day({ blocks: [{ start: '7:00', end: '08:00', title: 'x' }] })], calendarConnected: true },
      { kind: 'today', days: [day({ extra: 1 })], calendarConnected: true },
      { kind: 'today', days: [day()], calendarConnected: true, content: 'free text' },
    ]) {
      assert.throws(() => parsePlan(p), Error, JSON.stringify(p));
    }
  });
});

describe('reminders and calendar messages', () => {
  it('reminder in Toronto time with location', () => {
    const text = formatReminder(parseReminder({ title: 'CSC303 lecture', start: '2026-11-23T14:00:00.000Z', minutesBefore: 15, location: 'BA 1160', fromPlanner: false }), USER);
    assert.match(text, /⏰ In 15 min:\*\* 09:00 CSC303 lecture · 📍 BA 1160/);
    assert.equal(text.split('\n').length, 1);
  });

  it('a bundled reminder lists the next events (also is optional)', () => {
    const r = parseReminder({
      title: 'S3 · STA301', start: '2026-11-22T17:00:00.000Z', minutesBefore: 5, location: null, fromPlanner: false,
      also: [{ title: 'LeetCode problem', start: '2026-11-22T17:20:00.000Z', location: null }, { title: 'C2 · CSC301', start: '2026-11-22T17:30:00.000Z', location: 'Lakeside library' }],
    });
    const lines = formatReminder(r, null).split('\n');
    assert.deepEqual(lines.slice(1), ['Then 12:20 LeetCode problem', 'Then 12:30 C2 · CSC301 · 📍 Lakeside library']);
    assert.throws(() => parseReminder({ ...r, also: [{ title: 'x', start: 'soon', location: null }] }), /date-time/);
    assert.throws(() => parseReminder({ ...r, also: [{ title: 'x', start: '2026-11-22T17:20:00Z', location: null, id: 1 }] }), /Unexpected/);
  });

  it('the today message states the real reminder settings, or nothing about reminders', () => {
    const remind = { minutes: 15, shortMinutes: 5, shortEventMinutes: 60, scope: 'all', bundleMinutes: 30, quiet: ['Lunch', 'Dinner', 'Shower'] };
    const text = formatPlan(parsePlan({ kind: 'today', days: [day()], calendarConnected: true, remind }), USER);
    assert.match(text, /⏰ I remind you of events 15 min before \(5 min for events of 1 h or less\)\. Events that follow within 30 min come in one message\. No reminder when the title has one of: Lunch, Dinner, Shower\./);
    assert.doesNotMatch(formatPlan(parsePlan({ kind: 'today', days: [day()], calendarConnected: true }), USER), /I remind you/);
    const planner = formatPlan(parsePlan({ kind: 'today', days: [day()], calendarConnected: true, remind: { ...remind, scope: 'planner', bundleMinutes: 0, quiet: [], shortEventMinutes: 0 } }), USER);
    assert.match(planner, /⏰ I remind you of planned blocks 15 min before\.$/m);
    assert.throws(() => parsePlan({ kind: 'today', days: [day()], calendarConnected: true, remind: { ...remind, extra: 1 } }), /Unexpected/);
    assert.throws(() => parsePlan({ kind: 'today', days: [day()], calendarConnected: true, remind: { ...remind, minutes: 0 } }), /remind.minutes/);
  });

  it('connect link: only Google\'s consent page', () => {
    const url = 'https://accounts.google.com/o/oauth2/v2/auth?client_id=123-abc.apps.googleusercontent.com&redirect_uri=http%3A%2F%2F127.0.0.1%3A8720%2Foauth%2Fcallback&state=abc';
    const text = formatCalendar(parseCalendar({ status: 'connect', authUrl: url, expiresAt: '2026-11-23T05:15:00Z' }), USER);
    assert.ok(text.includes(`<${url}>`));
    assert.match(text, /a browser on this PC/);
    for (const bad of ['https://evil.example/o/oauth2/v2/auth?x=1234567890123456789012', 'https://accounts.google.com.evil.io/o/oauth2/v2/auth?a=12345678901234567890']) {
      assert.throws(() => parseCalendar({ status: 'connect', authUrl: bad, expiresAt: '2026-11-23T05:15:00Z' }), /Google sign-in URL/);
    }
    assert.match(formatCalendar(parseCalendar({ status: 'connected' }), null), /calendar connected/i);
  });
});

describe('exact-time messages (remind_at, 2026-11-26)', () => {
  const alarm = { text: 'Put the handle on the bag', date: '2026-11-26', time: '20:30', at: '2026-11-27T01:30:00.000Z' };
  it('says "now" and the time with the owner words; no "In N min", nothing bundled', () => {
    const text = formatAlarm(parseAlarm(alarm), USER);
    assert.equal(text, `<@${USER}> **⏰ Now, 20:30** Put the handle on the bag`);
  });

  it('a late one (the planner was down) says how late; the field is optional', () => {
    assert.equal(formatAlarm(parseAlarm({ ...alarm, lateMinutes: 17 }), null), '**⏰ Reminder for 11/26 20:30 (17 min late)** Put the handle on the bag');
  });

  it('neutralises markdown and mentions, and rejects malformed alarms', () => {
    assert.doesNotMatch(formatAlarm(parseAlarm({ ...alarm, text: '@everyone [x](https://evil.example)' }), null), /@everyone|\]\(https:\/\//);
    for (const bad of [{ ...alarm, time: '8:30' }, { ...alarm, date: '11/26' }, { ...alarm, at: 'soon' }, { ...alarm, text: ' ' },
      { ...alarm, lateMinutes: -1 }, { ...alarm, extra: 1 }, { ...alarm, text: 'x'.repeat(301) }]) {
      assert.throws(() => parseAlarm(bad), Error, JSON.stringify(bad));
    }
  });
});
