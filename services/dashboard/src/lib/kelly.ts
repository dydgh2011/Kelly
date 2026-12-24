/**
 * Kelly's turn records, written by the Hermes plugin (services/hermes-integration/plugins/
 * personal-ai-controller/turn_log.py) as JSON lines. This module turns them into what the page
 * /kelly shows; the outcome of a turn is computed here from what the tools answered, never from
 * what Kelly said.
 */

export type StepStatus = 'changed' | 'unchanged' | 'preview' | 'needs_answer' | 'blocked' | 'failed' | 'read' | 'unknown';
const STATUSES: readonly string[] = ['changed', 'unchanged', 'preview', 'needs_answer', 'blocked', 'failed', 'read', 'unknown'];

export interface KellyStep {
  at: string;
  tool: string;
  action: string;
  args: Array<[string, string]>;
  write: boolean;
  status: StepStatus;
  why: string | null;
  message: string | null;
  display: string | null;
  changes: string[];
}

export type Outcome = 'opposite' | 'mismatch' | 'partial' | 'changed' | 'blocked' | 'failed' | 'asked' | 'unchanged' | 'unknown' | 'incomplete' | 'answered';
export const PROBLEMS: readonly Outcome[] = ['opposite', 'mismatch', 'partial', 'blocked', 'failed', 'unchanged', 'incomplete'];

/**
 * Why a turn went wrong, chosen by code from the record (never written by a model). The sentences are
 * in the dictionaries (kelly.cause).
 */
export type CauseCode =
  | 'opposite' | 'replaced' | 'eventIdInBlockTool' | 'blockIdInEventTool' | 'notShown' | 'sameCallAgain' | 'needsOk' | 'other'
  | 'nothingLeft' | 'onlyElsewhere' | 'noTool' | 'saidDone';
export interface Cause {
  code: CauseCode;
  tool: string;
  action: string;
  /** The item the call was about, by its title, when an earlier look-up in the conversation showed it. */
  target: string | null;
  why: string | null;
}

/** What changed and where: a fact in the knowledge store is not an event in the calendar. */
export interface Change {
  tool: string;
  line: string;
}

export interface KellyTurn {
  id: string;
  session: string;
  at: string;
  platform: string;
  model: string | null;
  /** null: the message was a login code, so it is not shown. */
  text: string | null;
  steps: KellyStep[];
  answer: string | null;
  outcome: Outcome;
  causes: Cause[];
  changes: Change[];
  removed: number;
}

/** Footer lines about something that was deleted (written by harness.py removed_lines). */
export const isRemoval = (line: string) => line.startsWith('지움');

const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null);
const argText = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v));

type Raw = Record<string, unknown>;

/** One JSON line, or null when it is not a usable record (a half-written last line, another format). */
export function parseLine(line: string): Raw | null {
  try {
    const v: unknown = JSON.parse(line);
    if (!v || typeof v !== 'object' || Array.isArray(v)) return null;
    const r = v as Raw;
    const known = r.e === 'start' || r.e === 'end' || (r.e === 'tool' && typeof r.name === 'string' && STATUSES.includes(r.status as string));
    return known && str(r.sid) && str(r.turn) && typeof r.at === 'string' && !Number.isNaN(Date.parse(r.at)) ? r : null;
  } catch {
    return null;
  }
}

function toStep(r: Raw): KellyStep {
  const args = r.args && typeof r.args === 'object' && !Array.isArray(r.args) ? Object.entries(r.args) : [];
  return {
    at: r.at as string,
    tool: r.name as string,
    action: str(r.action) ?? '',
    args: args.map(([k, v]) => [k, argText(v)]),
    write: r.write === true,
    status: r.status as StepStatus,
    why: str(r.why),
    message: str(r.message),
    display: str(r.display),
    changes: Array.isArray(r.changes) ? r.changes.filter((c): c is string => typeof c === 'string') : [],
  };
}

/** Hermes puts this in place of an answer when a turn broke off. */
const BROKEN = 'This turn did not complete';

/** Changes that were stopped and stayed so: not those the same action got through later in the turn. */
const openSteps = (steps: KellyStep[]) =>
  steps.filter((s, i) => s.write && (s.status === 'blocked' || s.status === 'failed')
    && !steps.slice(i + 1).some((n) => n.status === 'changed' && n.tool === s.tool && n.action === s.action));

export function outcomeOf(steps: KellyStep[], answer: string | null, claims: boolean, text = ''): Outcome {
  const changed = steps.some((s) => s.status === 'changed');
  const stopped = openSteps(steps);
  const open = (status: StepStatus) => stopped.some((s) => s.status === status);
  if (answer === null || answer.startsWith(BROKEN)) return 'incomplete';
  // The owner said "keep both" and what was there got deleted (2026-11-26 "중복되게해줘").
  if (KEEP.test(text) && !REPLACE.test(text) && steps.some((s) => s.status === 'changed' && argOf(s, 'replace') === 'true' && s.changes.some(isRemoval))) return 'opposite';
  if (changed) return open('blocked') || open('failed') ? 'partial' : 'changed';
  // An old change call whose result is lost: nobody can say whether the claim was true.
  if (steps.some((s) => s.status === 'unknown')) return 'unknown';
  if (claims) return 'mismatch';
  if (open('blocked')) return 'blocked';
  if (open('failed')) return 'failed';
  if (steps.some((s) => s.status === 'needs_answer' || s.status === 'preview')) return 'asked';
  if (steps.some((s) => s.status === 'unchanged')) return 'unchanged';
  return 'answered';
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const EVENT_ID = /^[A-Za-z0-9_]{3,300}$/;
const argOf = (s: KellyStep, name: string) => s.args.find(([k]) => k === name)?.[1];
const idOf = (s: KellyStep) => argOf(s, 'block_id') ?? argOf(s, 'event_id') ?? argOf(s, 'item_id');
/** The same words as harness.py replace_intent, for the plain cases only: both sides said = not judged. */
const KEEP = /중복|둘\s*다|그대로|유지|겹쳐도|겹치게|\bkeep\b|\bboth\b|^\s*1(?=\s|$|번)/i;
const REPLACE = /대체|바꿔|바꾸|빼|지워|지우|없애|대신|\breplace|\binstead\b|\bremove|^\s*2(?=\s|$|번)/i;
const signature = (s: KellyStep) => JSON.stringify([s.tool, s.action, s.why, [...s.args].sort(([a], [b]) => a.localeCompare(b))]);

/** What earlier turns of the same conversation showed: item titles by id, and calls that were blocked. */
interface Before {
  titles: Map<string, string>;
  blocked: Set<string>;
}

function learnTitles(steps: KellyStep[], titles: Map<string, string>) {
  for (const s of steps) {
    for (const line of (s.display ?? '').split('\n')) {
      const m = /^\s*(?:\[[^\]]*\]\s*)?(.+?)\s*\((?:event_id|block_id) ([A-Za-z0-9_-]+)/.exec(line);
      if (m) titles.set(m[2]!, m[1]!);
    }
  }
}

export function causesOf(steps: KellyStep[], outcome: Outcome, before: Before): Cause[] {
  const out: Cause[] = [];
  const add = (code: CauseCode, s?: KellyStep) => {
    const cause: Cause = { code, tool: s?.tool ?? '', action: s?.action ?? '', target: before.titles.get((s && idOf(s)) ?? '') ?? null, why: s?.why ?? null };
    if (!out.some((c) => JSON.stringify(c) === JSON.stringify(cause))) out.push(cause);
  };
  for (const s of steps) {
    if (s.status === 'changed' && argOf(s, 'replace') === 'true' && s.changes.some(isRemoval)) add(outcome === 'opposite' ? 'opposite' : 'replaced', s);
  }
  if (!PROBLEMS.includes(outcome) || outcome === 'incomplete') return out;
  const open = openSteps(steps);
  for (const s of open) {
    const block = argOf(s, 'block_id');
    const event = argOf(s, 'event_id');
    if (s.why === 'usage_error' && s.message?.startsWith('block_id must be') && block && !UUID.test(block) && EVENT_ID.test(block)) add('eventIdInBlockTool', s);
    else if (s.why === 'usage_error' && s.message?.startsWith('event_id must be') && event && UUID.test(event)) add('blockIdInEventTool', s);
    else if (s.why === 'confirmation') add(argOf(s, 'confirmed_by_user') !== 'true' ? 'needsOk' : before.blocked.has(signature(s)) ? 'sameCallAgain' : 'notShown', s);
    else add('other', s);
  }
  if (outcome === 'unchanged') add('nothingLeft', steps.find((s) => s.status === 'unchanged'));
  // Something was saved, but not where the stopped change was meant to go.
  const done = steps.filter((s) => s.status === 'changed');
  const missed = open.find((s) => !done.some((d) => d.tool === s.tool));
  if (outcome === 'partial' && missed) add('onlyElsewhere', { ...missed, why: null });
  if (outcome === 'mismatch') {
    if (!steps.some((s) => s.write)) add('noTool');
    add('saidDone');
  }
  return out;
}

/** Records in any order -> turns, newest first. A turn whose start was not recorded is left out. */
export function buildTurns(records: Raw[]): KellyTurn[] {
  const groups = new Map<string, Raw[]>();
  for (const r of records) {
    const key = `${r.sid} ${r.turn}`;
    const list = groups.get(key);
    if (list) list.push(r);
    else groups.set(key, [r]);
  }
  const turns: KellyTurn[] = [];
  for (const list of groups.values()) {
    const start = list.find((r) => r.e === 'start');
    if (!start) continue;
    const tools = list.filter((r) => r.e === 'tool');
    const steps = tools.map(toStep);
    const end = list.filter((r) => r.e === 'end').at(-1);
    const answer = end ? (typeof end.answer === 'string' ? end.answer : '') : null;
    const changes = steps.flatMap((s) => s.changes.map((line) => ({ tool: s.tool, line })));
    const text = typeof start.text === 'string' ? start.text : '';
    turns.push({
      id: `${start.sid}/${start.turn}`,
      session: start.sid as string,
      at: start.at as string,
      platform: str(start.platform) ?? '',
      model: str(start.model),
      text: tools.some((r) => r.hideText === true) ? null : text,
      steps,
      answer,
      outcome: outcomeOf(steps, answer, end?.claims === true, text),
      causes: [],
      changes,
      removed: changes.filter((c) => isRemoval(c.line)).length,
    });
  }
  turns.sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
  const sessions = new Map<string, Before>();
  for (const turn of turns) {
    const before = sessions.get(turn.session) ?? { titles: new Map(), blocked: new Set() };
    sessions.set(turn.session, before);
    learnTitles(turn.steps, before.titles);
    turn.causes = causesOf(turn.steps, turn.outcome, before);
    for (const s of turn.steps) if (s.status === 'blocked') before.blocked.add(signature(s));
  }
  return turns.reverse();
}

export type Show = 'all' | 'problems' | 'changed';
export interface KellyQuery {
  show: Show;
  /** false: only the owner's chat (Discord); true: also test prompts and terminal sessions. */
  everywhere: boolean;
  page: number;
}

type Params = Record<string, string | string[] | undefined>;
export function parseQuery(sp: Params): KellyQuery {
  const page = Number(sp.page);
  return {
    show: sp.show === 'problems' || sp.show === 'changed' ? sp.show : 'all',
    everywhere: sp.src === 'all',
    page: Number.isInteger(page) && page > 1 && page < 100000 ? page : 1,
  };
}

export function hrefOf(q: KellyQuery, change: Partial<KellyQuery>): string {
  const next = { ...q, page: 1, ...change };
  const p = new URLSearchParams();
  if (next.show !== 'all') p.set('show', next.show);
  if (next.everywhere) p.set('src', 'all');
  if (next.page > 1) p.set('page', String(next.page));
  const text = p.toString();
  return text ? `/kelly?${text}` : '/kelly';
}

export const isProblem = (t: KellyTurn) => PROBLEMS.includes(t.outcome);
const shown = (t: KellyTurn, show: Show) => (show === 'problems' ? isProblem(t) : show === 'changed' ? t.changes.length > 0 : true);

export const PAGE_SIZE = 30;
export function selectTurns(turns: KellyTurn[], q: KellyQuery) {
  const inScope = turns.filter((t) => q.everywhere || t.platform === 'discord');
  const matching = inScope.filter((t) => shown(t, q.show));
  const pages = Math.max(1, Math.ceil(matching.length / PAGE_SIZE));
  const page = Math.min(q.page, pages);
  return {
    counts: { all: inScope.length, problems: inScope.filter((t) => shown(t, 'problems')).length, changed: inScope.filter((t) => shown(t, 'changed')).length },
    turns: matching.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE),
    page,
    pages,
  };
}
