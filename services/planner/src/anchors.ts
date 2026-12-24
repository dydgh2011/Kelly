// Relative times computed by code (2026-11-26 incident: "오늘 집에 도착할 시간에 알림" — Kelly offered invented times
// 19:00/20:00/21:00 instead of reading the calendar, where "이동 → 집 (10번)" ended at 20:30).
//
// An anchor names a moment of a day in words the owner uses; the time comes from that day's calendar items:
//   arrive_home  end of the last travel event whose destination is home (title "이동 → 집 …"), else the start of
//                the first item at home after an item somewhere else (location)
//   leave_home   start of the first travel event of the day that leaves home, else the end of the last item at
//                home before the first item somewhere else (location)
//   after        end of the named event (anchorEvent: words of its title), or of the event going on now / next
//   before       start of the named event, or of the next event
//   now          the current time (today only), for "30분 뒤에" with an offset
// An offset (minutes, -720..720) moves the result ("10분 전에" = -10). Nothing here guesses: when no item fits, or
// several do, the caller gets the day's items to ask the owner with.

import type { Settings } from './schedule.js';
import { fromMinutes, toMinutes } from './time.js';

export type Anchor = 'arrive_home' | 'leave_home' | 'after' | 'before' | 'now';
export const ANCHORS: Anchor[] = ['arrive_home', 'leave_home', 'after', 'before', 'now'];

/** Travel events (the planner never replaces them either). */
export const TRAVEL_TITLE = /이동|출발|travel|commute|\bbus\b|버스/i;

export interface AnchorItem {
  kind: 'event' | 'block';
  id: string;
  title: string;
  start: string;
  end: string;
  location: string | null;
}

export interface AnchorResult {
  anchor: Anchor;
  /** HH:MM local: the anchor time plus the offset. */
  time: string;
  /** HH:MM local: the anchor time before the offset. */
  baseTime: string;
  offsetMinutes: number;
  /** How the item was found. */
  basis: 'travel' | 'location' | 'title' | 'next' | 'now';
  /** The calendar item the time comes from (null for "now"). */
  source: AnchorItem | null;
}

export class AnchorError extends Error {
  constructor(
    readonly code: 'not_found' | 'ambiguous' | 'invalid_request',
    message: string,
    readonly candidates: AnchorItem[] = [],
  ) {
    super(message);
  }
}

const ARROW = /→|->|=>|➡/;
const PARTICLES = ['', '에', '으로', '로', '에서', '까지'];

/** Words that mean the owner's home: homePlace, the match words of that place, "집" / "home". */
export function homeWords(s: Pick<Settings, 'homePlace' | 'places'>): string[] {
  const words = new Set<string>(['집', 'home']);
  if (s.homePlace) {
    words.add(s.homePlace);
    for (const p of s.places ?? []) if (p.name === s.homePlace) for (const m of p.match) words.add(m);
  }
  return [...words].filter(Boolean);
}

/**
 * True when `text` names one of `words` as a word of its own ("집", "집에", "home") - "집중" is not home.
 */
export function namesPlace(text: string | null, words: string[]): boolean {
  if (!text) return false;
  const tokens = text.toLowerCase().split(/[\s,()[\]·/|:;~]+/).filter(Boolean);
  return words.some((w) => {
    const word = w.toLowerCase();
    if (/^[a-z0-9 ]+$/.test(word)) return new RegExp(`\\b${word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`, 'i').test(text);
    return tokens.some((t) => PARTICLES.some((p) => t === word + p)) || text.trim().toLowerCase() === word;
  });
}

function place(text: string | null, s: Pick<Settings, 'homePlace' | 'places'>): string | null {
  if (!text) return null;
  if (namesPlace(text, homeWords(s))) return s.homePlace || '집';
  for (const p of s.places ?? []) if (p.match.some((m) => text.toLowerCase().includes(m.toLowerCase()))) return p.name;
  return text.trim() || null;
}

/** "이동 → 집 (10번)" -> "집"; "이동 → Lakeside (10번) · 뉴스 퀘스트" -> "Lakeside"; null when the title has no arrow. */
export function travelDestination(title: string): string | null {
  const parts = title.split(ARROW);
  if (parts.length < 2) return null;
  return parts[parts.length - 1].replace(/\(.*?\)/g, ' ').split('·')[0].trim() || null;
}

/** "이동 Northgate → Lakeside" -> "Northgate"; "이동 → Lakeside" -> "" (no origin named). */
export function travelOrigin(title: string): string | null {
  const parts = title.split(ARROW);
  if (parts.length < 2) return null;
  return parts[0].replace(TRAVEL_TITLE, ' ').replace(/[()·:]/g, ' ').trim();
}

const squash = (s: string) => s.toLowerCase().replace(/\s+/g, '');

export function itemLine(i: AnchorItem): string {
  return `${i.start}-${i.end} ${i.title}${i.location ? ` @${i.location}` : ''}`;
}

/**
 * Computes the time of `anchor` from one day's timed items. `nowMinutes` is the current local time when the day is
 * today (null for another day).
 */
export function resolveAnchor(
  anchor: Anchor,
  itemsIn: AnchorItem[],
  s: Pick<Settings, 'homePlace' | 'places'>,
  opts: { event?: string | null; nowMinutes?: number | null; offset?: number } = {},
): AnchorResult {
  const offset = opts.offset ?? 0;
  const items = [...itemsIn].sort((a, b) => toMinutes(a.start) - toMinutes(b.start) || toMinutes(a.end) - toMinutes(b.end));
  const home = homeWords(s);
  const atHome = (i: AnchorItem) => namesPlace(i.location, home);
  const done = (base: number, basis: AnchorResult['basis'], source: AnchorItem | null): AnchorResult => {
    const total = base + offset;
    if (total < 0 || total > 24 * 60) throw new AnchorError('invalid_request', `The time with the offset (${offset} minutes) is outside the day`);
    return { anchor, time: fromMinutes(total), baseTime: fromMinutes(base), offsetMinutes: offset, basis, source };
  };
  const event = opts.event?.trim() || null;

  if (anchor === 'now') {
    if (opts.nowMinutes === null || opts.nowMinutes === undefined) throw new AnchorError('invalid_request', 'anchor "now" works only for today');
    return done(opts.nowMinutes, 'now', null);
  }

  if (anchor === 'arrive_home') {
    const trips = items.filter((i) => TRAVEL_TITLE.test(i.title) && namesPlace(travelDestination(i.title), home));
    if (trips.length) return done(toMinutes(trips[trips.length - 1].end), 'travel', trips[trips.length - 1]);
    let prev: string | null = null;
    let found: AnchorItem | null = null;
    for (const i of items) {
      const p = place(i.location, s);
      if (!p) continue;
      if (atHome(i) && prev !== null && prev !== (s.homePlace || '집')) found = i;
      prev = atHome(i) ? s.homePlace || '집' : p;
    }
    if (found) return done(toMinutes(found.start), 'location', found);
    throw new AnchorError('not_found', 'No travel event to home ("이동 → 집") and no item at home after one somewhere else on this day', items);
  }

  if (anchor === 'leave_home') {
    const trips = items.filter((i) => {
      if (!TRAVEL_TITLE.test(i.title)) return false;
      const to = travelDestination(i.title);
      if (to !== null && namesPlace(to, home)) return false;
      const from = travelOrigin(i.title);
      return !from || namesPlace(from, home);
    });
    if (trips.length) return done(toMinutes(trips[0].start), 'travel', trips[0]);
    let lastHome: AnchorItem | null = null;
    for (const i of items) {
      if (!place(i.location, s)) continue;
      if (atHome(i)) lastHome = i;
      else if (lastHome) return done(toMinutes(lastHome.end), 'location', lastHome);
    }
    throw new AnchorError('not_found', 'No travel event leaving home and no item at home followed by one somewhere else on this day', items);
  }

  // after / before
  let target: AnchorItem | undefined;
  let basis: AnchorResult['basis'] = 'title';
  if (event) {
    const matches = items.filter((i) => squash(i.title).includes(squash(event)));
    if (!matches.length) throw new AnchorError('not_found', `No item on this day has "${event}" in its title`, items);
    if (matches.length > 1) throw new AnchorError('ambiguous', `${matches.length} items on this day have "${event}" in their title; ask the owner which one`, matches);
    target = matches[0];
  } else {
    basis = 'next';
    const now = opts.nowMinutes ?? null;
    target = anchor === 'after'
      ? items.find((i) => now === null || toMinutes(i.end) > now)
      : items.find((i) => now === null || toMinutes(i.start) >= now);
    if (!target) throw new AnchorError('not_found', `No ${now === null ? '' : 'later '}item on this day`, items);
  }
  return done(toMinutes(anchor === 'after' ? target.end : target.start), basis, target);
}
