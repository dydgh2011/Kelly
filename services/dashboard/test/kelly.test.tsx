import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { causeText, gist, KellyView } from '@/app/(admin)/kelly/view';
import { en } from '@/i18n';
import { buildTurns, hrefOf, parseLine, parseQuery, selectTurns } from '@/lib/kelly';
import { readKellyTurns } from '@/lib/kelly-server';
import { MODULES } from '@/modules/registry';

const P = 'personal_ai_planner';
type Rec = Record<string, unknown>;
const at = (n: number) => `2026-11-26T20:20:${String(n).padStart(2, '0')}.000Z`;
const start = (turn: string, text: string, extra: Rec = {}): Rec => ({ v: 1, at: at(0), e: 'start', sid: 's', turn, platform: 'discord', text, ...extra });
const tool = (turn: string, action: string, status: string, extra: Rec = {}): Rec =>
  ({ v: 1, at: at(1), e: 'tool', sid: 's', turn, name: P, action, args: {}, write: status !== 'read', status, ...extra });
const end = (turn: string, answer: string, claims = false): Rec => ({ v: 1, at: at(2), e: 'end', sid: 's', turn, answer, claims });
const only = (...records: Rec[]) => buildTurns(records)[0]!;
const query = parseQuery({});

describe('outcome of a turn', () => {
  it('"I took it out" after a failed delete is "said, not done"', () => {
    const t = only(start('1', 'yes'), tool('1', 'block_remove', 'failed', { why: 'usage_error' }), end('1', 'I took the reading block out', true));
    expect(t.outcome).toBe('mismatch');
    expect(gist(en, t)).toContain(en.kelly.why.usage_error);
    expect(t.causes.map((c) => c.code)).toEqual(['other', 'saidDone']);
  });
  it('is partial when a stopped change is left over, but not when the same action got through later', () => {
    const blocked = tool('1', 'event_add', 'blocked', { why: 'time_source' });
    const done = (action: string) => tool('1', action, 'changed', { changes: ['Dentist 15:00'] });
    expect(only(start('1', 'x'), blocked, done('todo_add'), end('1', 'ok', true)).outcome).toBe('partial');
    expect(only(start('1', 'x'), blocked, done('event_add'), end('1', 'ok', true)).outcome).toBe('changed');
  });
  it('tells blocked, asked, answered, lost and unfinished turns apart', () => {
    expect(only(start('1', 'x'), tool('1', 'settings_update', 'blocked'), end('1', '?')).outcome).toBe('blocked');
    expect(only(start('1', 'x'), tool('1', 'event_add', 'needs_answer'), end('1', '?')).outcome).toBe('asked');
    expect(only(start('1', 'x'), tool('1', 'day', 'read'), end('1', '.')).outcome).toBe('answered');
    expect(only(start('1', 'x'), tool('1', 'event_add', 'unknown'), end('1', 'Added it', true)).outcome).toBe('unknown');
    expect(only(start('1', 'x'), tool('1', 'event_add', 'changed')).outcome).toBe('incomplete');
    expect(only(start('1', 'x'), end('1', 'This turn did not complete. Some actions may')).outcome).toBe('incomplete');
  });
});

describe('why it went wrong', () => {
  const EVENT = '5rl9m2kfqimltf8jq3ng1ueo8s';
  const BAD_ID = { why: 'usage_error', message: 'block_id must be the id shown by day/todo_list' };
  const later = (r: Rec, minute: number): Rec => ({ ...r, at: String(r.at).replace('T20:20', `T20:${minute}`) });
  const call = { args: { block_id: EVENT, confirmed_by_user: true } };

  it('"yes": names the event, the wrong tool, and that Kelly said it was done', () => {
    const [last, first] = buildTurns([
      start('1', 'take out the mail block'),
      tool('1', 'day', 'read', { display: `2026-11-26 (Thu)\n  [Todo] 14:25-14:55 Mail: check + 2 replies (event_id ${EVENT})` }),
      tool('1', 'block_remove', 'blocked', { ...call, why: 'confirmation' }), end('1', 'Shall I change it like this?'),
      later(start('2', 'yes'), 21), later(tool('2', 'block_remove', 'failed', { ...call, ...BAD_ID }), 21), later(end('2', 'I took the mail block out', true), 21),
    ]);
    expect(first!.causes.map((c) => c.code)).toEqual(['notShown']);
    expect(last!.causes.map((c) => c.code)).toEqual(['eventIdInBlockTool', 'saidDone']);
    expect(causeText(en, last!.causes[0]!)).toContain('“14:25-14:55 Mail: check + 2 replies” is an event in the calendar');
  });
  it('"yes, change it": the same blocked call again, then the wrong tool', () => {
    const blocked = tool('1', 'block_update', 'blocked', { ...call, why: 'confirmation' });
    const [last] = buildTurns([start('1', 'change it'), blocked, end('1', '?'), later(start('2', 'yes, chnage it'), 21), later({ ...blocked, turn: '2' }, 21),
      later(tool('2', 'block_update', 'failed', { args: { block_id: EVENT }, ...BAD_ID }), 21), later(end('2', '?'), 21)]);
    expect(last!.causes.map((c) => c.code)).toEqual(['sameCallAgain', 'eventIdInBlockTool']);
  });
  it('"keep both" with replace=true is the opposite of what was asked, and counts as a problem', () => {
    const replaced = tool('1', 'event_add', 'changed', { args: { replace: true }, changes: ['Pack bag 21:00', 'Removed (replaced): Dinner'] });
    const t = only(start('1', 'keep both'), replaced, end('1', 'Done, it is in the calendar', true));
    expect([t.outcome, t.causes.map((c) => c.code)]).toEqual(['opposite', ['opposite']]);
    expect(selectTurns([t], query).counts.problems).toBe(1);
    // asked to replace: not a problem, but the page still says why something was deleted
    const asked = only(start('1', 'replace it'), replaced, end('1', 'Done, it is in the calendar', true));
    expect([asked.outcome, asked.causes.map((c) => c.code)]).toEqual(['changed', ['replaced']]);
  });
  it('Northgate 50 min: saved in the knowledge store, but the schedule waited for the OK', () => {
    const t = only(start('1', '50 minutes'), tool('1', 'fact_add', 'changed', { name: 'personal_ai_knowledge', changes: ['x'] }),
      tool('1', 'settings_update', 'blocked', { why: 'confirmation' }), end('1', '?'));
    expect(t.causes.map((c) => c.code)).toEqual(['needsOk', 'onlyElsewhere']);
    expect(causeText(en, t.causes[1]!)).toContain('nothing changed in');
  });
  it('says so when Kelly claimed a change without calling a tool', () => {
    expect(only(start('1', 'x'), end('1', 'Added it', true)).causes.map((c) => c.code)).toEqual(['noTool', 'saidDone']);
  });
  it('gives no cause when nothing went wrong', () => {
    expect(only(start('1', 'x'), tool('1', 'event_add', 'changed', { changes: ['Dentist'] }), end('1', 'ok', true)).causes).toEqual([]);
    expect(only(start('1', 'x'), tool('1', 'event_add', 'needs_answer', { why: 'needs_confirmation' }), end('1', '?')).causes).toEqual([]);
  });
});

describe('records', () => {
  it('skips broken lines and unknown kinds', () => {
    for (const bad of ['', '{"e":"tool"', '[]', 'null', JSON.stringify({ ...start('1', 'x'), at: 'never' }), JSON.stringify(tool('1', 'x', 'magic'))]) {
      expect(parseLine(bad)).toBeNull();
    }
    expect(parseLine(JSON.stringify(start('1', 'x')))).not.toBeNull();
  });
  it('reads live and backfilled files, newest days first, within the size limit', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'kelly-'));
    expect(await readKellyTurns(dir)).toEqual({ ok: false, code: 'missing' });
    expect(await readKellyTurns(join(dir, 'nope'))).toEqual({ ok: false, code: 'missing' });
    writeFileSync(join(dir, 'backfill-2026-11-25.jsonl'), JSON.stringify({ ...start('old', 'old'), at: '2026-11-25T10:00:00Z' }) + '\n');
    writeFileSync(join(dir, '2026-11-26.jsonl'), `${JSON.stringify(start('new', 'new'))}\n{"half`);
    writeFileSync(join(dir, 'notes.txt'), 'x');
    const all = await readKellyTurns(dir);
    expect(all.ok && [all.turns.map((t) => t.text), all.skippedLines, all.olderThan]).toEqual([['new', 'old'], 1, null]);
    const few = await readKellyTurns(dir, 10);
    expect(few.ok && [few.turns.length, few.olderThan]).toEqual([1, '2026-11-26']);
  });
});

describe('page', () => {
  const turns = buildTurns([
    start('1', 'keep both'),
    tool('1', 'event_add', 'changed', { args: { replace: true }, changes: ['Pack bag 21:00', 'Removed (replaced): Dinner 20:30-21:30'] }),
    end('1', 'Done, it is in the calendar', true),
    start('2', '<script>alert(1)</script>', { platform: 'oneshot' }),
    end('2', 'x'),
  ]);
  it('shows the values, the removal and the reason, and escapes text', () => {
    const html = renderToStaticMarkup(<KellyView t={en} turns={turns} query={{ ...query, everywhere: true }} skippedLines={0} olderThan={null} />);
    expect(html).toContain('Removed (replaced): Dinner 20:30-21:30');
    expect(html).toContain('<dt>replace</dt><dd>true</dd>');
    expect(html).toContain(en.kelly.removed(1));
    expect(html).toContain(`${en.kelly.tools[P]}: Pack bag 21:00`);
    expect(html).toContain(en.kelly.causeTitle);
    expect(html).not.toContain('<script>');
  });
  it('shows only Discord by default, and filters', () => {
    expect(selectTurns(turns, query).counts).toEqual({ all: 1, problems: 1, changed: 1 });
    expect(selectTurns(turns, { ...query, everywhere: true, page: 9 })).toMatchObject({ page: 1, pages: 1, counts: { all: 2 } });
    expect(parseQuery({ show: 'x', page: '-1' })).toEqual(query);
    expect(hrefOf({ show: 'problems', everywhere: true, page: 3 }, { show: 'changed' })).toBe('/kelly?show=changed&src=all');
  });
  it('never shows a message that was a login code', () => {
    const t = only(start('1', 'ABCD-1234'), tool('1', 'code', 'changed', { name: 'personal_ai_worker_login', hideText: true }), end('1', 'ok'));
    expect(renderToStaticMarkup(<KellyView t={en} turns={[t]} query={query} skippedLines={0} olderThan={null} />)).not.toContain('ABCD-1234');
  });
  it('is in the menu', () => {
    expect(MODULES.find((m) => m.id === 'kelly')).toMatchObject({ href: '/kelly', permission: 'admin' });
  });
});
