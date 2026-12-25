"""What the owner's words say, read by code. The owner writes to Kelly in English.

Kelly's model only says which command it is and copies words; days, clock times, lengths, directions and yes/no are
read here from the owner's own message. A value the owner did not write is not used.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable

try:
    from . import harness
except ImportError:  # plain module (tests)
    import harness  # type: ignore[no-redef]

_EN_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
RFC_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")

_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_SLASH = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])")
_DAY_EN = r"(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:s|nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)s?"
_NEXT_WEEK = r"next\s+week(?:'?s)?"
_EN_WEEKDAY = re.compile(r"\b(?:(this(?:\s+coming)?|coming|next|last|" + _NEXT_WEEK + r")[ \t]+(?:on\s+)?)?" + _DAY_EN + r"\b(?:[ \t]+(?:of\s+)?(" + _NEXT_WEEK + r"))?", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
_EN_DATE = re.compile(r"\b" + _MONTH + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?!\s*[:%]|\s*(?:am|pm)\b)(?:,?\s+(20\d\d))?", re.I)
_EN_DATE2 = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"(?![a-z])", re.I)
_ORDINAL = re.compile(r"\bthe\s+(\d{1,2})(?:st|nd|rd|th)\b(?!\s+(?:one|option|time|item|question|chapter|week|draft|part|lecture))", re.I)
_IN_DAYS = re.compile(r"\bin\s+(\d{1,2})\s+days?\b", re.I)


def _day_no(name: str) -> int:
    return [d[:3] for d in _EN_DAYS].index(name[:3].lower())


def _month_no(name: str) -> int:
    return _MONTHS.index(name[:3].lower()) + 1
_WORDS = (("day after tomorrow", 2), ("tmrw", 1), ("tmr", 1), ("this morning", 0), ("this afternoon", 0), ("this evening", 0),
          ("yesterday", -1), ("today", 0), ("tonight", 0), ("tomorrow", 1))


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _safe(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _near(m: int, d: int, today: date) -> date | None:
    """A month and day without a year: this year, or next year when it is more than two months gone."""
    out = _safe(today.year, m, d)
    if out and (today - out).days > 60:
        out = _safe(today.year + 1, m, d)
    return out


_DAY_OF_DATE = re.compile(_DAY_EN + r"[,.]?\s+(?=(?:the\s+)?(?:\d{1,2}/\d{1,2}\b|" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?\b|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + "))", re.I)


def days_in(text: str | None, today: date) -> list[date]:
    """Every day the text names, in the order of the text."""
    found: list[tuple[int, date]] = []
    left = _DAY_OF_DATE.sub(lambda m: "·" * len(m[0]), text or "")      # "Tue 1/5" is one day, not also the coming Tuesday (H22, 2026-12-24)

    def take(pattern: re.Pattern[str], make) -> None:
        nonlocal left
        for m in list(pattern.finditer(left)):
            d = make(m)
            if d:
                found.append((m.start(), d))
        left = pattern.sub(lambda m: "·" * len(m.group(0)), left)

    take(_ISO, lambda m: _safe(int(m[1]), int(m[2]), int(m[3])))
    take(_SLASH, lambda m: _near(int(m[1]), int(m[2]), today))
    take(_EN_DATE, lambda m: _safe(int(m[3]), _month_no(m[1]), int(m[2])) if m[3] else _near(_month_no(m[1]), int(m[2]), today))
    take(_EN_DATE2, lambda m: _near(_month_no(m[2]), int(m[1]), today))
    take(_IN_DAYS, lambda m: today + timedelta(days=int(m[1])))
    week = re.search(r"\bnext\s+week\b", left, re.I)

    def english(m) -> date:
        """"next week … Tuesday" and "Tuesday next week" are next week; "Friday's gym to next week" leaves the Friday alone."""
        which, n = " ".join((m[1] or "").lower().split()), _day_no(m[2])
        if m[3] or which.startswith("next") or (not which and week and m.start() > week.start()):
            return monday(today) + timedelta(days=7 + n)
        if which == "last":
            return today - timedelta(days=(today.weekday() - n) % 7 or 7)
        return today + timedelta(days=(n - today.weekday()) % 7)

    take(_EN_WEEKDAY, english)
    for word, off in _WORDS:
        take(re.compile(re.escape(word), re.I), lambda m, off=off: today + timedelta(days=off))

    def bare(m) -> date | None:
        n = int(m[1])
        out = _safe(today.year, today.month, n)
        if out and out < today:
            first = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
            out = _safe(first.year, first.month, n)
        return out

    take(_ORDINAL, bare)
    out: list[date] = []
    bare_today = {m.start() for m in _EN_WEEKDAY.finditer(text or "") if not m[1]}
    for at, d in sorted(found, key=lambda x: x[0]):
        if d == today and at in bare_today and any(x > today for x in out):
            d += timedelta(days=7)   # said on a Saturday: "cancel Friday's movie, Saturday at 7" is the Saturday after that Friday
        if d not in out:
            out.append(d)
    return out


def coming_weekday(text: str | None, today: date) -> date | None:
    """"clean the room on Sunday" said on a Sunday: today would be called today, so it is the next Sunday. None: nothing of the kind."""
    names = list(_EN_WEEKDAY.finditer(text or ""))
    if len(names) != 1 or names[0][1] or re.search(r"today|tonight", text or "", re.I) or days_in(text, today) != [today]:
        return None
    return today + timedelta(days=7)


_TO_DAY = re.compile(r"\b(?:to|until|till|onto)\s+(?:(?:this|next|coming|the)\s+)*(?:week\s+)?(?:on\s+)?(?:tomorrow|day\s+after\s+tomorrow|today|\d{1,2}/\d{1,2}\b|\d{1,2}(?:st|nd|rd|th)\b|" + _DAY_EN[1:-3] + r"\b|" + _MONTH[1:-4] + r"\s+\d)", re.I)


_COUNT = {"a": 1, "one": 1, "two": 2, "three": 3}
_REL_DAY = re.compile(r"\b(a|one|two|three|\d)\s+(day|week)s?\s+(later|earlier|sooner|before|after|back|forward)\b|\b(?:the\s+)?(next|following|previous)\s+day\b|\b(?:the\s+)?day\s+(after|before)\b(?!\s+(?:tomorrow|yesterday))", re.I)


def shifted_day(text: str | None, home: date) -> date | None:
    """"one day later", "a week earlier", "the day after": counted from the day the item is on."""
    m = _REL_DAY.search(text or "")
    if not m:       # "postponed by a week", "push it back 2 days"
        by = re.search(r"\b(?:by|back|forward|out)\s+(a|one|two|three|\d)\s+(day|week)s?\b", text or "", re.I)
        if not by:
            return None
        n = (_COUNT.get(by[1].lower()) or int(by[1])) * (7 if by[2].lower() == "week" else 1)
        return home + timedelta(days=-n if re.search(r"\bforward\b|\bearlier\b|\bbring\b", text or "", re.I) else n)
    if m[1]:
        n = _COUNT.get(m[1].lower()) or int(m[1])
        way = -1 if m[3].lower() in ("earlier", "sooner", "before", "forward") else 1
        return home + timedelta(days=way * n * (7 if m[2].lower() == "week" else 1))
    return home + timedelta(days=-1 if (m[4] or m[5]).lower() in ("previous", "before") else 1)


def names_destination_day(text: str | None) -> bool:
    """"to tomorrow", "until Friday": the day in the message is where something goes, not where it is."""
    return bool(_TO_DAY.search(text or ""))


def destination_day(text: str | None, today: date) -> date | None:
    """"Friday's gym to Saturday at 10": the day after the last "to"."""
    t = text or ""
    spots = list(_TO_DAY.finditer(t))
    got = days_in(re.split(r"[,.;\n]|\s(?:and|at)\s", t[spots[-1].start():])[0], today) if spots else []
    return got[0] if len(got) == 1 else None


_INITIALS = re.compile(r"(?<![A-Za-z0-9/])(M/?W/?F|M/?W|W/?F|M/?F|T/?Th/?F|T/?Th|Tu/?Th|T/?R)(?![A-Za-z0-9/])")


def _initials(run: str) -> list[int]:
    """"MWF" -> 0, 2, 4; "TTh" -> 1, 3."""
    return [{"M": 0, "T": 1, "Tu": 1, "W": 2, "Th": 3, "R": 3, "F": 4}[x] for x in re.findall(r"Th|Tu|[MTWRF]", run)]


def weekdays_in(text: str | None) -> list[str]:
    """Weekdays of a repeat: "every Monday and Wednesday", "MWF", "every weekday"."""
    t = text or ""
    hit = [RFC_DAYS[_day_no(m[2])] for m in _EN_WEEKDAY.finditer(t)]
    for run in _INITIALS.findall(t):
        hit += [RFC_DAYS[n] for n in _initials(run)]
    if re.search(r"weekday", t, re.I):
        hit += list(RFC_DAYS[:5])
    return [d for d in RFC_DAYS if d in hit]


# ---- clock times and lengths ----------------------------------------------------------------------------------

def to_min(t: str) -> int:
    return int(t[:2]) * 60 + int(t[3:5])


def hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


AWAKE = (6 * 60, 23 * 60)


def pick_time(model: str | None, said: Iterable[str], after: int | None = None) -> str | None:
    """The one clock time meant: must be among the owner's (`said`, where "at 3" is 03:00 and 15:00). The model only
    chooses between the two readings; a time while the owner sleeps, or already over (`after`), gives way."""
    options = sorted(set(said))
    if not options:
        return None

    def fits(t: str) -> bool:
        m = to_min(t)
        return AWAKE[0] <= m < AWAKE[1] and (after is None or m >= after)

    if model in options:
        other = hhmm((to_min(model) + 720) % 1440)
        return other if not fits(model) and other in options and fits(other) else model
    good = [t for t in options if fits(t)]
    return good[0] if len(good) == 1 else options[0] if len(options) == 1 else None


_NOT_MIN = re.compile(r"\b(?:not|instead\s+of|rather\s+than)\s+(\d{1,3})\b", re.I)


def pick_minutes(model: int | None, current: str, recent: list[str]) -> int | None:
    """A length the owner wrote. One number in this message wins over the model's; "50 minutes, not 40" is 50."""
    said = harness.minutes_in(current) - {int(n) for n in _NOT_MIN.findall(current)}
    if len(said) == 1:
        return next(iter(said))
    if model in said:
        return model
    if said:
        return None
    return model if model is not None and model in set().union(*(harness.minutes_in(m) for m in recent), set()) else None


_EARLIER = re.compile(r"\bearlier\b|\bsooner\b|\b(?:bring|move|pull|shift)\b[^.\n]{0,40}\b(?:forward|up|ahead)\b", re.I)
_LATER = re.compile(r"\blater\b|\bdelay|\bpush(?:ed|ing)?\b(?![^.\n]{0,40}\b(?:up|forward)\b)|\bpostpone|\b(?:move|shift|bump)(?:ed)?\b[^.\n]{0,40}\bback\b|\blate\b", re.I)


def direction(text: str | None) -> int:
    """-1 earlier, +1 later, 0 not said."""
    early, late = bool(_EARLIER.search(text or "")), bool(_LATER.search(text or ""))
    return -1 if early and not late else 1 if late and not early else 0


NOW = re.compile(r"\bnow\b(?!\s+(?:on|at|is)\b)", re.I)
NEXT = re.compile(r"\bthen\b|after\s+that|\bafterwards?\b|followed\s+by", re.I)
PULL = re.compile(r"\bstraight\b|right\s+away|\bearlier\b|\bdirectly\b", re.I)
SERIES = re.compile(r"\bevery\b|\bseries\b|\bweekly\b|\brepeat|\brecurring\b|\ball\s+(?:of\s+)?(?:the|my|them)\b|from\s+now\s+on|\b(?:mon|tues|wednes|thurs|fri|satur|sun)days\b", re.I)
_REPEATS = re.compile(r"\bevery\b|\beach\s+(?:week|day|morning|evening|night|mon|tue|wed|thu|fri|sat|sun)|\bdaily\b|\bweekly\b|\brepeat|\brecurring\b|\b(?:mon|tues|wednes|thurs|fri|satur|sun)days\b", re.I)
REST = re.compile(r"\brest(?:ing)?\b(?!\s+of\b)|\b(?:day|days)\s+off\b|\boff\s*$|\bfree\b|\bnothing\b|\bno\s+plans\b|\b(?:keep|leave)\b[^.\n]{0,30}\b(?:empty|clear|open)\b", re.I)


def repeats(text: str | None) -> bool:
    """The owner wants it every week: said so, or gave a first or last date ("Mon and Wed at 10 from Jan 11 to Apr 9"). "Mon,
    Wed, Fri this week" is three days: a model's own repeat made a workout without end (2026-12-24)."""
    t = text or ""
    spots = [m for p in (_ISO, _SLASH, _EN_DATE) for m in p.finditer(t)]
    spots.sort(key=lambda m: m.start())
    # two dates are a first and a last day only when joined: "(Jan 4) reading again and Jan 5 flight" are two days (H22, 2026-12-24)
    joined = any(re.fullmatch(r"\s*(?:\([^)]*\))?\s*(?:[-~–]|to|through|thru|until|till)\s*(?:\w+day,?\s*)?", t[a.end():b.start()], re.I) for a, b in zip(spots, spots[1:]) if a.end() <= b.start())
    dated = joined or any(re.search(r"(?:from|until|till|through|starting|to)\s*$", t[:m.start()], re.I) for m in spots)
    named = bool(_WEEK.search(t))     # "next week: … Sunday 8pm weekly review" is the name of one item (H3, 2026-12-24)
    said = any(not (named and m[0].lower() in ("weekly", "daily")) for m in _REPEATS.finditer(t))
    return said or (dated and bool(weekdays_in(t)) and not re.search(r"\b(?:this|next)\s+week\b", t, re.I))


FROM = re.compile(r"\b(?:from|starting|starts?|beginning)\b", re.I)
UNTIL = re.compile(r"\b(?:until|till|til|through|thru|ending|ends?)\b", re.I)


def series_dates(text: str, today: date) -> list[date]:
    """First and last day of a repeat: dates, and weekdays only beside from/until ("every Monday until Friday")."""
    def blank(m: re.Match[str]) -> str:
        near = re.search(r"(?:from|starting|until|till|through)\s*$", text[:m.start()], re.I)
        return m[0] if near or m[1] or m[3] else " " * len(m[0])
    return days_in(_EN_WEEKDAY.sub(blank, text), today)


ALL = re.compile(r"\ball\b|\beverything\b|\bwhole\s+day\b|\bentire\b", re.I)
REMOVE = re.compile(r"\b(?:remove|remvoe|remov|reomve|delete|delte|delet|deleet|canc(?:le|el|al|ell|il|elle)|cancel(?:s|l?ed)|cancl?ed|scratch|drop(?!\s+(?:off|by))|clear|skip(?:ping)?|scrap|ditch)\b"
                    r"|\bget\s+rid\s+of\b|\bleave\b[^.\n]{0,40}\bout\b|\btake\b[^.\n]{0,40}\b(?:off|out)\b|\bcalled\s+off\b|\bno\s+longer\b|\bnot\s+(?:happening|going|doing|gonna)\b|\bisn't\s+happening\b"
                    r"|\b(?:can't|cannot|can\s+not|won't|will\s+not|couldn't|don't\s+(?:need|want))\b", re.I)
INSTEAD = re.compile(r"\binstead\b|\brather\s+than\b|\breplace|\bswap\b|\bin\s+place\s+of\b", re.I)      # "a call instead of the gym"
SAME_SPOT = re.compile(r"\bin\s+its\s+place\b|\b(?:same|that)\s+(?:time|slot|spot)\b|\bthere\b(?!\s+(?:is|are|was|will)\b|'s)", re.I)       # "remove it and put the resume there"
KEEP_BOTH = re.compile(r"\b(?:keep|leave)\s+(?:them\s+)?both\b|\boverlap|\bdouble.?book", re.I)
UNDO = re.compile(r"\bundo\b|\brevert\b|\b(?:put|change|move|switch)\s+(?:it|that|them|everything)\s+back\b|\bback\s+(?:to\s+)?(?:how|the\s+way)\b|\brestore\b", re.I)
# The whole message is one of these: code does it without the model.
ONLY_UNDO = re.compile(r"^[\s,.]*(?:(?:no|nah|wait|oh|oops|sorry|actually|please|just|can\s+you|never\s*mind)\b[\s,.]*)*(?:(?:undo|revert)(?:\s+(?:it|that|this|please|the\s+last\s+(?:one|change)))*|(?:put|change|move)\s+(?:it|that|them)\s+back(?:\s+(?:please|(?:to\s+)?(?:how|the\s+way|where)\s+it\s+was))*)[\s.!?~]*$", re.I)
ONLY_BOTH = re.compile(r"^[\s,.]*(?:(?:keep|leave)\s+(?:them\s+)?both|(?:let\s+them\s+)?overlap(?:ping)?(?:\s+is)?(?:\s+(?:fine|ok|okay))?)[\s.!~]*$", re.I)
STUDY = re.compile(r"\bstud(?:y|ies|ying)\b", re.I)
CLASS_WORDS = re.compile(r"\blec|\btut|\bpra\b|\bclass|\blab\b", re.I)

# A question about the schedule never changes it: "did you remove it?", "what if I cancel it?", "should I move it?".
_REQUEST = re.compile(r"(?:\b(?:can|could|would|will)\s+you\b|please|\b(?:how|what)\s+about\b|\blet's\b|\bi\s+(?:want|need|'d\s+like)\b|\bi'd\s+like\b|\bis\s+it\s+possible\s+to\b|\bwhy\s+don't\b)", re.I)
_ASKING = re.compile(r"^\s*(?:hey\s+|kelly[\s,]+|so\s+|and\s+)*(?:what|where|which|who|how|when(?:'s|\s+(?:is|are|do|does|did|will|was|am))|do\s+i|did|does|have\s+i|am\s+i|is|are|will|should|was|were)\b|\?\s*$", re.I)


# "Can we push Monday's gym to 18:00?" asks for it (H9, 2026-12-24); "when can we …?" does not
_CAN_WE = re.compile(r"^(?!\s*(?:when|what|where|how|which|who|if)\b)[^?]*\b(?:can|could|may)\s+(?:we|i)\s+(?:please\s+|just\s+|maybe\s+|also\s+)*(?:push|move|shift|change|switch|swap|make|add|put|cancel|remove|delete|drop|skip|clear|reschedule|postpone|delay|bring|extend|shorten|cut|start|get\s+rid)\b", re.I)


def is_question(text: str | None) -> bool:
    t = text or ""
    return bool(_ASKING.search(t)) and not _REQUEST.search(t) and not _CAN_WE.search(t)


YES = re.compile(r"^\s*(?:yes|yep|yup|yeah|ya|ok|okay|sure|go|do\s+it|do\s+that|please|correct|right|that's\s+(?:right|fine|it)|sounds\s+good|confirm|perfect|fine|great|exactly)(?=$|[\s,.!~])", re.I)
NO = re.compile(r"^\s*(?:no\b|nope|nah|not\b|don't|do\s+not|stop\b|cancel\b|leave\s+(?:it|them)|keep\s+(?:it|them)\b(?!\s+both)|never\s*mind|forget\s+it)", re.I)
_NUMBER = re.compile(r"^\s*([1-9])\s*(?:\)|\.|$|,|\s)")


_NTH = re.compile(r"(?:\b(?:option|number|choice|no\.)|#)\s*([1-9])\b|(?:^|\bthe\s+)(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)\b(?:\s+(?:one|option|choice))?", re.I)


def number_in(text: str | None) -> int | None:
    m = _NTH.search(text or "")
    if m:
        return int(m[1]) if m[1] else ({"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}.get(m[2].lower()) or int(m[2][0]))
    m = _NUMBER.search(text or "")
    return int(m[1]) if m else None


_STOP = {"the", "my", "event",
         "a", "an", "at", "on", "in", "of", "for", "with", "and", "or", "from", "by", "me", "it", "this", "that", "some", "to", "s", "t", "i", "is", "one", "item",
         "session", "appointment", "appt", "time", "schedule", "calendar", "today", "tomorrow", "am", "pm", *_EN_DAYS, "mon", "tue", "wed", "thu", "fri", "sat", "sun"}


def _own_spellings() -> tuple[tuple[str, ...], ...]:
    """Names only the owner uses (places spelled two ways), kept with the data and not in the public code."""
    try:
        file = Path(os.environ.get("HERMES_HOME", "/opt/data")) / "personal-ai" / "spellings.json"
        return tuple(tuple(str(w).casefold() for w in group) for group in json.loads(file.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return ()


_SAME = (("gym", "workout", "exercise"), ("dinner", "supper"), ("groceries", "grocery"), ("cleaning", "clean"), ("dentist", "dental"), ("assignment", "homework", "hw"),
         ("movie", "film"), ("travel", "commute", "bus", "trip"), ("diary", "journal"), ("job", "jobs", "applications"), *_own_spellings())


def tokens(text: str | None) -> list[str]:
    raw = re.findall(r"[A-Za-z]+#?\d+[A-Za-z0-9]*|[^\W\d_]+|\d+", (text or "").casefold())
    return [t for t in raw if t not in _STOP]


def token_in(token: str, text: str) -> bool:
    """The word (or a word that means the same) is in `text`. Short codes (S1) only as whole words."""
    t = text.casefold()
    stem = re.fullmatch(r"([a-z]{3,}?)(?:ing|es|s)", token)     # "studying" / "study", "groceries"
    group = next((g for g in _SAME if token in g), (token,))
    for word in group + ((stem[1],) if stem and len(group) == 1 and len(stem[1]) > 3 else ()):
        if re.fullmatch(r"[a-z0-9#]+", word):
            if re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![0-9])", t):
                return True
        elif word in t:
            return True
    return False


def place_in(name: str, text: str, after: int = 0) -> int:
    """Where a place is named in the text (also by the owner's other spelling), else -1."""
    t, key = text.casefold(), name.casefold()
    at = [m.start() for w in next((g for g in _SAME if key in g), (key,)) for m in [re.compile(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])").search(t, after)] if m]
    return min(at, default=-1)      # "home" is not in "homework"


COURSE = re.compile(r"[A-Za-z]{3}\d{3}")


def mentions(text: str | None, title: str) -> bool:
    """The owner's text names this item: one of its title words (two letters or more) is in it."""
    t = text or ""
    if any(c.casefold() in t.casefold() for c in COURSE.findall(title)):
        return True
    if any(len(w) >= 2 and not w.isdigit() and token_in(w, t) for w in tokens(title)):
        return True
    short = {x for x in re.findall(r"[a-z]{4,}", t.casefold())}       # "econ" is "Economics Homework" (H38, 2026-12-24)
    return any(len(w) >= len(x) + 3 and w.casefold().startswith(x) for w in tokens(title) for x in short)


def label(d: date, today: date) -> str:
    near = {0: "today ", 1: "tomorrow "}.get((d - today).days, "")
    return f"{near}{_EN_DAYS[d.weekday()][:3].title()} {d.month}/{d.day}"


# ---- numbers written as words ---------------------------------------------------------------------------------

_ONES = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_ONES |= {"fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45, "forty five": 45, "fifty": 50, "ninety": 90}
_NUM = "|".join(sorted(_ONES, key=len, reverse=True))
_UNIT = r"(?:hours?|hrs?|h|minutes?|mins?|m)\b"
_NOT_CLOCK = (r"(?!\d|[:/.%]\d|%|st\b|nd\b|rd\b|th\b|\s*-?\s*(?:hours?|hrs?|h|minutes?|mins?|m|[ap]\.?m|days?|weeks?|months?|people|pages?|questions?|problems?|chapters?|times?|more|of|"
              r"km|dollars|percent|o'?clock|" + _MONTH[1:-4] + r")\b)")
_COUNTED = re.compile(r"(?:(?<![A-Za-z])(?:chapters?|ch|pages?|pp?|questions?|q|problems?|sections?|weeks?|lectures?|lec|tut|units?|parts?|test|quiz|assignment|hw|a|" + _MONTH[1:-4] + r")|#)\.?\s*$", re.I)      # "lab prep 3-6", "lunch 12-1" only end in p and ch


def digits(text: str | None) -> str:
    """"noon", "half past three", "an hour and a half", "from nine to 11", "7 in the evening" -> digits the readers know."""
    text = text or ""
    if not re.search(r"[A-Za-z]", text):
        return text
    sub = lambda p, r, t: re.sub(p, r, t, flags=re.I)  # noqa: E731
    t = text.replace("’", "'").replace("‘", "'")
    word = lambda m: str(_ONES[m[1].lower()])  # noqa: E731
    # "30 more minutes", "another half hour": the number and its unit side by side (11e, 2026-12-24)
    t = sub(rf"\b(\d{{1,3}}(?:\.5)?|{_NUM}|an|a)\s+(more|extra|additional)\s+(half[\s-]+(?:an\s+)?hour|{_UNIT})", r"\1 \3 \2", t)
    t = sub(rf"\banother\s+((?:\d{{1,3}}|{_NUM})\s+{_UNIT}|half[\s-]+(?:an\s+)?hour)", r"\1 more", t)
    t = sub(r"\banother\s+(hour|minute)\b", r"1 \1 more", t)
    t = sub(r"\b(?:an?|the|one)\s+(?:full|whole|good|solid|entire)\s+hour\b", "1 hour", t)
    t = sub(rf"\b({_NUM})(?=[\s-]*(?:and\s+a\s+half\s+)?(?:{_UNIT}|days?\b|o'?clock|[ap]\.?m\b))", word, t)
    t = sub(rf"(?<=\bat )({_NUM})\b(?!\s+(?:of|more))|(?<=\bfrom )({_NUM})\b(?=\s*(?:to|until|till|-))|(?<=\buntil )({_NUM})\b|(?<=\bpast )({_NUM})\b|(?<=\bto )({_NUM})\b(?=\s*(?:$|[,.!]|on\b|instead|thirty|and\b))",
            lambda m: str(_ONES[next(x for x in m.groups() if x).lower()]), t)
    t = sub(rf"(?<=\d )(thirty|fifteen|forty[\s-]five)\b(?!\s*(?:{_UNIT}))", lambda m: ":" + str(_ONES[" ".join(re.split(r"[\s-]+", m[1].lower()))]), t)
    t = sub(r"(\d) (:\d\d)", r"\1\2", t)
    t = sub(r"\bhalf\s+(?:of\s+)?an?\s+hour\b|\bhalf[\s-]hour\b", "30 minutes", t)
    t = sub(r"\b(?:an?\s+)?quarter\s+(?:of\s+an\s+|an\s+)?hour\b", "15 minutes", t)
    t = sub(r"\ba\s+couple\s+(?:of\s+)?hours\b", "2 hours", t)
    t = sub(r"\ban?\s+hour\b|\b(?<=the next )hour\b", "1 hour", t)
    t = sub(r"(\d{1,2})[\s-]*(?:hours?|hrs?)\s+and\s+a\s+half\b|(\d{1,2})\s+and\s+a\s+half\s*(?:hours?|hrs?)\b", lambda m: f"{int(m[1] or m[2]) * 60 + 30} minutes", t)
    t = sub(r"(?<![\d:.])(\d{1,2})[\s-]*(?:hours?|hrs?|h)\s*(?:and\s+)?(\d{1,2})\s*(?:minutes?|mins?|m)?\b(?!\s*(?:[:/]|[ap]\.?m\b|-))", lambda m: f"{int(m[1]) * 60 + int(m[2])} minutes" if int(m[2]) in range(5, 60, 5) else m[0], t)
    t = sub(rf"(\d)-(?={_UNIT})", r"\1 ", t)
    # "between 1 and 3pm" is a range (H35, 2026-12-24); "between 1 and 3 hours" is not
    t = sub(rf"\bbetween\s+(\d{{1,2}}(?::\d\d)?(?:\s*[ap]\.?m\b\.?)?)\s+and\s+(\d{{1,2}}(?::\d\d)?(?:\s*[ap]\.?m\b\.?)?)(?!\d|[:/]|\s*(?:{_UNIT}|days?\b))", r"from \1 to \2", t)
    t = sub(r"\bhalf\s+past\s+(\d{1,2})\b", r"\1:30", t)
    t = sub(r"\b(?:a\s+)?quarter\s+past\s+(\d{1,2})\b", r"\1:15", t)
    t = sub(r"\b(?:a\s+)?quarter\s+to\s+(\d{1,2})\b", lambda m: f"{(int(m[1]) - 2) % 12 + 1}:45", t)
    t = sub(r"\bnoon\b|\bmidday\b", "12:00 pm", t)
    t = sub(r"\bmidnight\b", "24:00", t)
    t = sub(r"\b(\d{1,2})\s*o'?clock\b", r"\1:00", t)
    # a bare hour after a word that only a time follows ("at 3", "until 5", "to 8"); "to 3 hours" is a length
    t = sub(r"(\b(?:at|until|till|til|around|before|by|after|from|to|@)\s+)(\d{1,2})(?!\s*(?:[-~–]|to|until|till)\s*\d{1,2}(?::\d\d)?\s*[ap]\.?m)" + _NOT_CLOCK, lambda m: m[0] if int(m[2]) > 24 or int(m[2]) == 0 or _COUNTED.search(re.sub(r"\d+\s*$", "", t[:m.start()])) else f"{m[1]}{m[2]}:00", t)
    t = sub(r"(\bmake\s+(?:it|that)\s+)(\d{1,2})" + _NOT_CLOCK, r"\1\2:00", t)
    # the part of the day said beside an hour decides between morning and evening
    clock = r"(\d{1,2}(?::\d\d)?)(?!\d|:|\.\d|\s*[ap]\.?m\b|\s*(?:h|hrs?|hours?|m|mins?|minutes?)\b)"      # "movie night 2.5h" is a length (H28, 2026-12-24)
    t = sub(rf"\b{clock}(?=\s+(?:in\s+the|tomorrow|this)\s+morning\b)", r"\1 am", t)
    t = sub(rf"\b{clock}(?=\s+(?:in\s+the\s+|tomorrow\s+|this\s+)(?:afternoon|evening)\b|\s+(?:at\s+night|tonight|tomorrow\s+night)\b)", r"\1 pm", t)
    t = sub(rf"(\bmorning\s+(?:at\s+)?){clock}", r"\1\2 am", t)
    t = sub(rf"(\b(?:afternoon|evening|night|tonight)\s+(?:at\s+)?){clock}", r"\1\2 pm", t)
    return t


_SHIFT = re.compile(r"\b(?:mov|chang|push|shift|switch|reschedul|postpon|delay)\w*\b", re.I)


def range_in(text: str, home: int) -> tuple[str, str] | None:
    """"the career fair is from 3 to 5": both ends, when the message has just these two times. "moved from 3 to 5" is none."""
    spans = clock_spans(text)
    if len(spans) != 2 or not re.fullmatch(r"\s*(?:[-~–]|to|until|till)\s*", text[spans[0][1]:spans[1][0]], re.I) or _SHIFT.search(text):
        return None
    starts, now = sorted(spans[0][2]), hhmm(home)
    start = now if now in starts else next((t for t in starts if "08:00" <= t < "20:00"), starts[0])
    end = next((t for t in sorted(spans[1][2]) if t > start), None)
    return (start, end) if end else None


def counted_ranges(text: str, commands: list[dict]) -> str:
    """"econ hw 2-4": pages or hours? Hours when the model read just these two numbers as start and end (H38, 2026-12-24)."""
    def clock(m: re.Match[str]) -> str:
        if not _COUNTED.search(text[:m.start()]):
            return m[0]
        for c in commands:
            a, b = str(c.get("start") or ""), str(c.get("end") or "")
            if re.fullmatch(r"\d\d:00", a) and re.fullmatch(r"\d\d:00", b) and int(a[:2]) % 12 == int(m[1]) % 12 and int(b[:2]) % 12 == int(m[2]) % 12:
                return f"{a}-{b}"
        return m[0]
    return re.sub(r"(?<![\d/:.\-])(\d{1,2})\s*[-–]\s*(\d{1,2})(?![\d/:.\-]|\s*[ap]\.?m\b)", clock, text)


def bare_hour(text: str, given: str | None) -> set[str]:
    """"gym Monday 8": the hour the model read, when that number stands alone in a text without any clock time."""
    if not re.fullmatch(r"\d\d:00", str(given or "")):
        return set()
    h = int(str(given)[:2])
    for m in re.finditer(r"(?<![\w:/.#-])(\d{1,2})(?![\w/])" + _NOT_CLOCK, text):
        if int(m[1]) in (h, h - 12) and not _COUNTED.search(text[:m.start()]):
            return set(harness.times_in(f"{int(m[1])}:00"))
    return set()


def read(text: str | None) -> str:
    """The owner's message as the rest of the code reads it."""
    return clocks(digits(text))


_EN_HEAD = r"(from\s+now|right\s+now|starting\s+now|now|for\s+the\s+next|(?:and\s+)?then|after\s+that|afterwards?|followed\s+by)[\s,:]*(?:i'?(?:ll|m|\s+will|\s+am)?\s+(?:going\s+to\s+|gonna\s+)?)?(?:do(?:ing)?\s+|spend(?:ing)?\s+|work(?:ing)?\s+on\s+)?"
_EN_LEN = r"(\d{1,3}(?:\.5)?\s*(?:hours?|hrs?|h|minutes?|mins?|m)\b)"
_EN_END = r"(?=\s*(?:[,.;\n]|\band\s+then\b|\bthen\b|\bafter\s+that\b|\bfollowed\s+by\b|$))"
_EN_SEGMENT = re.compile(_EN_HEAD + r"(?:(?:for\s+)?" + _EN_LEN + r"[\s,:]*(?:of\s+|on\s+|for\s+|i'll\s+(?:do\s+|work\s+on\s+)?|doing\s+)?(.+?)|(.+?)\s+for\s+" + _EN_LEN + r")" + _EN_END, re.I)


def segments(text: str) -> list[tuple[str, str]]:
    """"from now I'll do CSC301 A3 for 1 hour, then resume for 30 minutes" -> [("1 hour", "CSC301 A3"), ("30 minutes", "resume")]."""
    english = list(_EN_SEGMENT.finditer(text))
    if english and re.search(r"now|for\s+the\s+next", english[0][1], re.I):
        return [(m[2] or m[5], (m[3] or m[4]).strip()) for m in english]
    return []


# ---- several items in one message (a whole week, 2026-12-23) ---------------------------------------------------

_EN_RANGE = re.compile(r"(?<![\d:/.])(\d{1,2}(?::\d\d)?)(\s*(?:[-~–]|to|until|till)\s*)(\d{1,2}(?::\d\d)?)" + _NOT_CLOCK + r"(?!\s*[-/]\s*\d)", re.I)
_PM_RANGE = re.compile(r"(?<![\d:])(\d{1,2})((?::\d\d)?)(\s*(?:[-~–]|to|until|till)\s*)(\d{1,2})((?::\d\d)?)\s*(am|pm)\b", re.I)


def clocks(text: str) -> str:
    """"10-12 CSC301" -> "10:00-12:00 CSC301", "3-5pm" -> "3pm-5pm": both ends are written as times, so that they are read."""
    def half(m: re.Match[str]) -> str:   # "3-5pm" is 3pm-5pm, "11-1pm" is 11am-1pm
        a, b, mark = int(m[1]) % 12, int(m[4]) % 12, m[6].lower()
        first = mark if a < b else "am" if mark == "pm" else "pm"
        return f"{m[1]}{m[2]}{first}{m[3]}{m[4]}{m[5]}{mark}"
    text = _PM_RANGE.sub(half, text)

    def plain(m: re.Match[str]) -> str:   # "9-11 CSC301", "9 to 11"; not "chapters 3-5" or "Dec 28-30"
        if _COUNTED.search(text[:m.start()]) or any(not 1 <= int(x.split(":")[0]) <= 24 for x in (m[1], m[3])):
            return m[0]
        return "".join((m[1] if ":" in m[1] else m[1] + ":00", m[2], m[3] if ":" in m[3] else m[3] + ":00"))
    return _EN_RANGE.sub(plain, text)


_CLOCK = re.compile(r"\d{1,2}(?:\s*:\s*\d{2}(?:\s*[ap]\.?m\b\.?)?|\s*[ap]\.?m\b\.?)", re.I)


def clock_spans(text: str) -> list[tuple[int, int, set[str]]]:
    """Every clock time with its place in the text."""
    out = []
    for m in _CLOCK.finditer(text):
        got = harness.times_in(m[0])
        if got:
            out.append((m.start(), m.end(), got))
    return out


_GROUP_TOKENS = (
    ("iso", _ISO), ("endate", _EN_DATE), ("endate", _EN_DATE2), ("endate", _ORDINAL), ("slash", _SLASH), ("en", _EN_WEEKDAY), ("initials", _INITIALS),
    ("set", re.compile(r"\b(?:every\s+)?weekdays?\b|\bweekends?\b|\b(?:every|each)\s*(?:single\s+)?(?:day|morning|afternoon|evening|night)\b|\bdaily\b", re.I)),
    ("word", re.compile(r"\bday\s+after\s+tomorrow\b|\btonight\b|\btmrw?\b|\bthis\s+(?:morning|afternoon|evening)\b|\btoday\b|\btomorrow\b", re.I)),
)
_WEEK = re.compile(r"\b(this|next)\s+week\b", re.I)
_LINK = re.compile(r"\s*(?:,?\s*(?:and|&|\+)\s*(?:on\s+)?|[,/·&+]|and)?\s*", re.I)
_TO = re.compile(r"\s*(?:[~\-–]|to|through|thru|till|until)\s*", re.I)
_EVERY_DAY = re.compile(r"(?:every|each)\s*(?:single\s+)?(?:day|morning|afternoon|evening|night)|daily", re.I)


def _ends_clause(text: str, before: list, gap: str, end: int) -> bool:
    """"gym 10-11 on Monday, Tuesday dentist at 2": the comma ends the gym; "gym 10-11 on Monday, Tuesday and Friday" does not."""
    if gap.strip() != ",":
        return False
    cut = max(text.rfind(c, 0, before[0]) for c in "\n;,.")
    own = text[cut + 1:before[0]]
    return bool(clock_spans(own)) and not re.match(r"\s*(?:,\s*(?:and\b|" + _DAY_EN + r"\b)|and\b|&|$|[.;\n])", text[end:], re.I)


def bounded(text: str) -> bool:
    """"every day" with its days named ("next week", "from today to Wednesday"): those days, not a repeat without end."""
    if not _EVERY_DAY.search(text) and not re.search(r"\bevery\s+weekday", text, re.I):
        return False
    if _WEEK.search(text):
        return True
    left = _EVERY_DAY.sub(lambda m: "·" * len(m[0]), text)
    spots = sorted(m.span() for kind, p in _GROUP_TOKENS if kind != "set" for m in p.finditer(left))
    return any(_TO.fullmatch(text[a[1]:b[0]]) for a, b in zip(spots, spots[1:]))


def day_groups(text: str, today: date) -> list[tuple[int, int, list[date]]]:
    """Where the text names days, and which: "MWF", "Mon-Fri", "Tue:", "Saturday and Sunday", "weekdays". A week named once
    ("next week: Mon …") holds for every weekday after it."""
    base, named = None, _WEEK.search(text)
    if named:
        base = monday(today) + timedelta(days=0 if named[1].lower() == "this" else 7)

    def wd(n: int) -> date:
        return base + timedelta(days=n) if base else today + timedelta(days=(n - today.weekday()) % 7)

    def later(got: list[date], before: list[date], alone: bool, name: str) -> list[date]:
        """Today's weekday in a list: today when it comes first ("Mon: … Tue: …" on a Monday), the next one after other
        days ("Mon … Sun" on a Sunday) or when it is the only day named."""
        if base or today not in got or re.search(r"\d|today|this", name, re.I):
            return got
        return [today + timedelta(days=7) if d == today and (alone or any(x > today for x in before + got[:n])) else d for n, d in enumerate(got)]

    def dates(kind: str, m: re.Match[str]) -> list[date]:
        if kind == "en":
            return days_in(m[0], today) if m[1] or m[3] else [wd(_day_no(m[2]))]
        if kind == "initials":
            return [wd(n) for n in _initials(m[1])]
        if kind == "set":
            w = m[0].lower()
            return [wd(n) for n in (range(7) if _EVERY_DAY.fullmatch(w) else range(5, 7) if "end" in w else range(5))]
        return days_in(m[0], today)

    left, found = text, []
    for kind, pattern in _GROUP_TOKENS:
        for m in list(pattern.finditer(left)):
            got = dates(kind, m)
            if got:
                found.append([m.start(), m.end(), got])
        left = pattern.sub(lambda m: "·" * len(m[0]), left)
    out: list[list] = []
    found.sort()
    if any(_TO.fullmatch(text[a[1]:b[0]]) for a, b in zip(found, found[1:])):   # "today to Wednesday, every day at 9": those days, not seven
        found = [g for g in found if not _EVERY_DAY.fullmatch(text[g[0]:g[1]])]
    for s, e, got in found:
        got = later(got, [d for g in out for d in g[2]], len(found) == 1, text[s:e])
        gap = text[out[-1][1]:s] if out else ""
        if out and _TO.fullmatch(gap) and len(got) == 1 and got[0] > out[-1][2][-1]:
            first = out[-1][2][-1]
            out[-1][1:] = [e, out[-1][2] + [first + timedelta(days=n) for n in range(1, (got[0] - first).days + 1)]]
        elif out and _LINK.fullmatch(gap) and not _ends_clause(text, out[-1], gap, e):
            out[-1][1:] = [e, out[-1][2] + [d for d in got if d not in out[-1][2]]]
        else:
            out.append([s, e, got])
    return [(s, e, got) for s, e, got in out]


def places(piece: str, text: str) -> list[tuple[int, int]]:
    """Every place where the piece stands in the text, whatever the spaces."""
    parts = re.findall(r"\S", piece)
    return [m.span() for m in re.finditer(r"\s*".join(map(re.escape, parts)), text, re.I)] if parts else []


_ONLY_DAY = re.compile(r"(?:(?:and|on|this|next|the|coming|also|for|in|at|every|week|day|today|tomorrow|(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?s?)[\s,]*)+", re.I)


def quoted(piece: str, text: str) -> list[tuple[int, int]]:
    """Where a piece the model copied stands. It changes the start ("Monday 10-1 …" for "Monday and Wednesday 10-1 …") or leaves
    out the middle ("Thursday ... basketball at 7"): then the longest end of it that is in the text and has a time or two words."""
    found = places(piece, text)
    if found:
        return found
    # else the longest run of its words that is in the text, first one with a time; a day alone is no item
    # ("dentist appointment at 11 on Tuesday" for "On Tuesday I have a dentist appointment at 11", H11, 2026-12-24)
    best: tuple[tuple[bool, int], list[tuple[int, int]]] | None = None
    for part in reversed(re.split(r"\.{2,}|…", piece)):
        left = part.split()
        for n in range(len(left), 0, -1):
            for a in range(len(left) - n + 1):
                run = " ".join(left[a:a + n])
                timed = bool(clock_spans(run))
                if (n < 2 and not timed) or (best and (timed, n) <= best[0]) or _ONLY_DAY.fullmatch(run.strip(" ,.")):
                    continue
                at = places(run, text)
                if at:
                    best = ((timed, n), at)
    return best[1] if best else []


_CUT = re.compile(r"[\n;]|,(?!\d)|\.(?=\s|$)|\b(?:and\s+)?then\b")


def pieces(text: str) -> list[tuple[int, int]]:
    """The text cut at lines, commas, full stops and "then"."""
    out, at = [], 0
    for m in _CUT.finditer(text):
        out.append((at, m.end()))
        at = m.end()
    return [(s, e) for s, e in out + [(at, len(text))] if text[s:e].strip(" ,.\n")]


def days_of(text: str, span: tuple[int, int], groups: list[tuple[int, int, list[date]]], wanted: list[date]) -> list[date]:
    """The days a piece of the text is about: named in it, else the last ones named before it. A heading ("Mon:") of
    the same line comes first: "Mon: 10am prepare Friday's talk" is on Monday. `wanted` (the model) only picks between them."""
    inside = [g for g in groups if g[0] < span[1] and g[1] > span[0]]
    before = [g for g in groups if g[1] <= span[0]]
    line = text.rfind("\n", 0, span[0]) + 1
    head = [g for g in groups if g[0] >= line and g[0] <= span[0] and re.match(r"\s*(?:\([^)]*\)\s*)?:", text[g[1]:])][-1:]
    options = [g[2] for g in head + inside] or [g[2] for g in before[-1:]]
    if head and not inside:      # "Today: 11-12:30 a. Tomorrow 10-12 b and 6-7pm c": c may be tomorrow's too (H42, 2026-12-24)
        options += [g[2] for g in before[-1:]]
    return next((d for d in options if set(d) & set(wanted)), options[0] if options else [])
