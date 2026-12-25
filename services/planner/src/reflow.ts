// "Reality changed": when one item of a day takes longer, starts later or moves, the items after it move so nothing
// overlaps (2026-11-26). Pure functions; the planner reads the day,
// calls `reflow` and writes the moves (planner.ts applyMoves), each logged with one batch id so it can be undone.
//
// Rules (code, not the model):
// - Fixed items never move: classes, exams, exam markers and deadlines (all-day, not passed in), repeating events,
//   overnight events, items whose title has a `fixedEvents` / `protectedEvents` word.
// - Flexible items after the change move later by as much as needed (a gap before them absorbs the delay); they keep
//   their length. Nothing is pulled earlier.
// - A moved item must not newly overlap an obstacle (a fixed item other than an unprotected class: the owner keeps
//   those in the calendar but does not attend, checks.ts). It is shortened to end at the obstacle when it is a
//   shrinkable item (study / task) and keeps at least `minBlock` minutes, else it goes after the obstacle.
// - Never past `limit` (sleepStart): a shrinkable item is shortened to end there, anything else is reported as not
//   fitted and left where it was (the owner decides).
// - Today: items that are already over are not changed (reported as kept); an item in progress keeps its start and
//   ends later. The cascade still counts them where they would have been, so what comes next moves correctly.

export interface FlowItem {
  key: string;
  title: string;
  /** Minutes since local midnight. */
  start: number;
  end: number;
  /** Why the item never moves (class, exam, repeating, ...); null = flexible. */
  fixed: string | null;
  /** A moved item must not newly overlap it. */
  obstacle: boolean;
  /** May be shortened to fit (study / task). Travel, meals and other routines keep their length. */
  shrinkable: boolean;
}

export interface FlowChange {
  /** The changed item; null = a point in time ("from 15:00 everything is 20 minutes late"). */
  key: string | null;
  start: number;
  end: number;
}

export interface FlowOptions {
  /** Latest end (sleepStart in minutes, at most 24:00). */
  limit: number;
  /** Shortest length a shrunk item may keep. */
  minBlock: number;
  /** Now in minutes when the day is today, else null. */
  now: number | null;
}

export type FlowHow = 'changed' | 'moved' | 'shrunk' | 'extended';

export interface FlowMove {
  key: string;
  from: { start: number; end: number };
  to: { start: number; end: number };
  how: FlowHow;
}

export interface FlowResult {
  moves: FlowMove[];
  /** Items the delay reached that are already over (today): not changed. */
  kept: Array<{ key: string; reason: 'past' }>;
  /** Items that would end after `limit` (or could not get past an obstacle): left where they were. */
  notFitted: Array<{ key: string; reason: 'sleep' | 'fixed'; wanted: { start: number; end: number } }>;
  /** Fixed items the changed item itself now overlaps (it is the owner's change; reported, not undone). */
  overlaps: Array<{ key: string; with: string }>;
}

const overlapping = (a: { start: number; end: number }, b: { start: number; end: number }) => a.start < b.end && b.start < a.end;

export function reflow(items: FlowItem[], change: FlowChange, opts: FlowOptions): FlowResult {
  const out: FlowResult = { moves: [], kept: [], notFitted: [], overlaps: [] };
  if (!(change.start >= 0 && change.end <= 24 * 60 && change.start <= change.end)) throw new Error('change outside the day');
  const changed = change.key === null ? null : items.find((i) => i.key === change.key);
  if (change.key !== null && !changed) throw new Error(`item ${change.key} is not on this day`);
  const origin = changed ? { start: changed.start, end: changed.end } : { start: change.start, end: change.start };
  if (changed && (changed.start !== change.start || changed.end !== change.end)) {
    out.moves.push({ key: changed.key, from: origin, to: { start: change.start, end: change.end }, how: 'changed' });
    for (const o of items) {
      if (o.obstacle && o.key !== changed.key && overlapping(o, change) && !overlapping(o, origin)) out.overlaps.push({ key: changed.key, with: o.key });
    }
  }
  const limit = Math.min(opts.limit, 24 * 60);
  const candidates = items
    .filter((x) => x.key !== change.key && x.fixed === null && x.start >= change.start && !(changed && overlapping(x, origin)))
    .sort((a, b) => a.start - b.start || a.end - b.end);
  let cursor = change.end;
  for (const x of candidates) {
    if (x.start >= cursor) continue; // a gap absorbs the delay; nothing after it needs to move for this change
    const len = x.end - x.start;
    let s = cursor;
    let e = s + len;
    let how: FlowHow = 'moved';
    const now = opts.now;
    if (now !== null && x.end <= now) {
      // already over: the record stays as it was; what comes next still moves as if it had moved
      out.kept.push({ key: x.key, reason: 'past' });
      cursor = e;
      continue;
    }
    const inProgress = now !== null && x.start < now;
    if (inProgress) {
      s = x.start;
      how = 'extended';
    } else {
      for (let hops = 0; hops < 20; hops++) {
        const ob = items.find((o) => o.obstacle && o.key !== x.key && o.key !== change.key && overlapping(o, { start: s, end: e }) && !overlapping(o, x));
        if (!ob) break;
        if (x.shrinkable && ob.start - s >= opts.minBlock) {
          e = ob.start;
          how = 'shrunk';
          break;
        }
        s = ob.end;
        e = s + len;
      }
    }
    if (e > limit) {
      if (x.shrinkable && limit - s >= opts.minBlock) {
        e = limit;
        how = inProgress ? 'extended' : 'shrunk';
      } else {
        out.notFitted.push({ key: x.key, reason: 'sleep', wanted: { start: s, end: e } });
        cursor = e;
        continue;
      }
    }
    if (s !== x.start || e !== x.end) out.moves.push({ key: x.key, from: { start: x.start, end: x.end }, to: { start: s, end: e }, how });
    cursor = e;
  }
  return out;
}

/** Applies moves to items (in memory), for several changes on one day in a row (retime of every "Lunch"). */
export function applied(items: FlowItem[], moves: FlowMove[]): FlowItem[] {
  const to = new Map(moves.map((m) => [m.key, m.to]));
  return items.map((i) => (to.has(i.key) ? { ...i, ...to.get(i.key)! } : i));
}

/** Merges move lists of the same day: one entry per item, from its first `from` to its last `to`. */
export function mergeMoves(lists: FlowMove[][]): FlowMove[] {
  const byKey = new Map<string, FlowMove>();
  for (const list of lists) {
    for (const m of list) {
      const prev = byKey.get(m.key);
      byKey.set(m.key, prev ? { key: m.key, from: prev.from, to: m.to, how: prev.how === 'changed' ? 'changed' : m.how } : m);
    }
  }
  return [...byKey.values()].filter((m) => m.from.start !== m.to.start || m.from.end !== m.to.end);
}
