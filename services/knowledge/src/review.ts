const DAY_MS = 86_400_000;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
// Plans and things that were not done are not activities.
const PLANS = /not yet|tomorrow|going to|gonna|plan(?:ning)? to|need to|have to|\bwill\b|didn'?t|haven'?t|couldn'?t/i;
const KINDS = [
  ['study', /study|studied|review(?:ed)?|practi[cs]e|[A-Z]{2,5}\d{3}[A-Z]?\b/i],
  ['class', /lecture|class/i],
  ['assignment', /assignment|homework/i],
  ['exercise', /workout|worked out|exercise|gym|\bran\b|running|\bwalk/i],
  ['reading', /reading|book/i],
  ['coding', /coding|programming/i],
  ['chore', /laundry|cleaning|cleaned|cooking|cooked|dishes/i],
  ['work', /work shift/i],
] as const;
// "2 hours 15 min", "1.5 hours", "2 hours and a half", "45 mins"; "an hour", "half an hour" (HALF_HOUR, AN_HOUR).
const DURATION = /(\d{1,2}(?:\.\d{1,2})?)\s*(?:hours?|hrs?|h\b)(?:\s*(?:and\s+)?(?:(\d{1,2})\s*min(?:ute)?s?|(a half)))?|(\d{1,4})\s*min(?:ute)?s?\b/i;
const HALF_HOUR = /\bhalf an hour\b/i;
const AN_HOUR = /\b(?:an|one) hour(?: and a half)?\b/i;
const DONE = /^(?:I\s+)?(?:finished|studied|completed|read|did|reviewed|practi[cs]ed|worked on|worked out|watched|attended|wrote|solved|went to|ran|walked|cleaned|cooked)\s+/i;
const KIND_TITLE: Record<string, string> = {
  study: 'study', class: 'class', assignment: 'assignment', exercise: 'workout', reading: 'reading',
  coding: 'coding', chore: 'chores', work: 'work', other: 'activity',
};

/** Title for a reported activity; a bare course code gets its kind: "studied CSC301" -> "CSC301 study". */
export function activityTitle(title: string, kind: string): string {
  const only = /^[A-Z]{2,5}\d{3}[A-Z]?\d?$/i.exec(title.trim());
  return only ? `${only[0].toUpperCase()} ${KIND_TITLE[kind] ?? 'activity'}` : title;
}

export type ReviewPeriod = { from: string; to: string };
/** title: stored; spoken: the title in the owner's words, to match an activity Kelly already recorded. */
export type ActivityEntry = { type: 'activity'; at: string; title: string; spoken: string; minutes?: number; kind: (typeof KINDS)[number][0] | 'other'; page?: string };
export type FactEntry = { type: 'fact'; at: string; page: string; text: string };

export function isDay(value: string): boolean {
  const date = new Date(value + 'T00:00:00Z');
  return DATE.test(value) && Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

export function shiftDay(day: string, delta: number): string {
  return new Date(Date.parse(day + 'T00:00:00Z') + delta * DAY_MS).toISOString().slice(0, 10);
}

export function closedDay(now: Date, timeZone: string, at: string): string {
  const day = new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' }).format(now);
  const time = new Intl.DateTimeFormat('en-GB', { timeZone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(now);
  return shiftDay(day, time >= at ? -1 : -2);
}

/** Finds local midnight even on a 23- or 25-hour day. */
export function utcDayStart(day: string, timeZone: string): string {
  const utc = Date.parse(day + 'T00:00:00Z');
  const date = new Intl.DateTimeFormat('en-CA', { timeZone, year: 'numeric', month: '2-digit', day: '2-digit' });
  let lo = utc - 2 * DAY_MS;
  let hi = utc + 2 * DAY_MS;
  while (hi - lo > 1) {
    const mid = Math.floor((lo + hi) / 2);
    if (date.format(mid) < day) lo = mid;
    else hi = mid;
  }
  return new Date(hi).toISOString();
}

export function lastClosedWeek(day: string): ReviewPeriod {
  const lastSunday = shiftDay(day, -new Date(day + 'T00:00:00Z').getUTCDay());
  return { from: shiftDay(lastSunday, -6), to: lastSunday };
}

export function normalizedActivity(title: string): string {
  return title.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
}

export function reportedEntries(source: string, text: string, day: string): Array<ActivityEntry | FactEntry> {
  if (source === 'chat') {
    if (!text.startsWith('owner: ')) return [];
    // Existing Kelly turns mark owner and assistant separately. Only the first message is evidence.
    text = text.slice(7).split(/\r?\n\r?\nkelly:\s/, 1)[0];
    // The gateway may inline an attachment or a quoted reply in the user-facing prompt.
    if (/\[(?:the user sent|user sent|attached|image analysis|replying to)\b|saved at:\s+\/opt\/data\/cache\//iu.test(text)) return [];
  } else if (source !== 'note') {
    return [];
  }
  const entries: Array<ActivityEntry | FactEntry> = [];
  let fenced = false;
  for (const rawLine of text.trim().split(/\r?\n/).slice(0, 50)) {
    let line = rawLine.trim();
    if (line.startsWith('```') || line.startsWith('~~~')) {
      fenced = !fenced;
      continue;
    }
    if (fenced || !line || line.length > 1050 || /^[>"“]/.test(line)) continue;
    let atShift = 0;
    const fact = /^(?:fact|remember)\s*(?:\[([^\]\r\n]{1,120})\])?\s*:\s*(.{1,1000})$/iu.exec(line);
    if (fact) {
      entries.push({ type: 'fact', at: day, page: fact[1]?.trim() || 'me', text: fact[2].trim() });
      continue;
    }
    const explicit = /^activity\s*:\s*/i.test(line);
    line = line.replace(/^activity\s*:\s*/i, '');
    if (PLANS.test(line) || /[?？]$/.test(line)) continue;
    const dayWord = /^(today|yesterday|last night)\s*,?\s+/i.exec(line);
    const at = dayWord && /yesterday|last night/i.test(dayWord[1]) ? shiftDay(day, -1) : day;
    if (dayWord) line = line.slice(dayWord[0].length);
    // "I studied CSC301 for 45 minutes yesterday": the day word at the end.
    line = line.replace(/[.!。]+$/u, '').replace(/\s*,?\s*\b(?:today|yesterday|last night)$/i, (m) => {
      if (!dayWord && /yesterday|last night/i.test(m)) atShift = -1;
      return '';
    });
    line = line.replace(/[.!。]+$/u, '').trim();
    const kind = KINDS.find(([, pattern]) => pattern.test(line))?.[0] ?? 'other';
    const done = DONE.exec(line);
    if (!explicit && (!done || kind === 'other')) continue;
    // "worked out", "ran", "walked" carry the activity in the verb: keep a noun for the title.
    const verbTitle = done && /worked out|ran|walked|cleaned|cooked/i.test(done[0]) ? KIND_TITLE[kind] : '';
    line = line.replace(DONE, verbTitle ? verbTitle + ' ' : '').trim();
    const duration = DURATION.exec(line);
    let counted = duration ? Math.round(Number(duration[1] ?? 0) * 60) + Number(duration[2] ?? duration[4] ?? (duration[3] ? 30 : 0)) : 0;
    if (!duration && HALF_HOUR.test(line)) counted = 30;
    else if (!duration && AN_HOUR.test(line)) counted = /a half/i.test(AN_HOUR.exec(line)![0]) ? 90 : 60;
    const spoken = line.replace(DURATION, '').replace(HALF_HOUR, '').replace(AN_HOUR, '')
      .replace(/\b(?:for|about)\s*$/i, '').replace(/\s+(?:for|about)\s+(?=\S)/i, ' ').replace(/\s+/g, ' ').trim();
    if (!spoken || !normalizedActivity(spoken) || spoken.length > 200 || counted > 1440) continue;
    const page = /\b[A-Z]{2,5}\d{3}[A-Z]?\b/i.exec(spoken)?.[0];
    const title = activityTitle(spoken, kind);
    entries.push({
      type: 'activity', at: atShift ? shiftDay(at, atShift) : at, title, spoken, kind,
      ...(counted ? { minutes: counted } : {}), ...(page ? { page } : {}),
    });
  }
  return entries;
}
