"""Schedule and comparison brief: code gathers every candidate, so the model never picks from one.

1. Upcoming: when the owner asks about dates, order or time left (exam, deadline, when, first, how
   long left ...), code lists every dated item it can find - future dates in course facts, open planner
   todos with a deadline, exam/deadline events in the planner's next two weeks - sorted, with the time
   left computed from now in Toronto time.
2. All courses: when the owner compares courses (which course, all my courses ...) without naming one,
   every course page's summary is attached.
3. check(): for "first / next" questions, the answer must contain the date of the first matching item;
   if it does not, that item is appended under a fixed heading (store/planner text, not a model's).

Standard library only. Sources are read in parallel within a time budget and cached briefly; a source
that fails or is slow is left out and the block says so.
"""

from __future__ import annotations

import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

try:
    from . import knowledge_client as kc
except ImportError:  # loaded by path in tests
    import knowledge_client as kc  # type: ignore[no-redef]

def _toronto():
    """America/Toronto; without tz data (Windows Python) the same rule by hand: EDT (UTC-4) from the
    second Sunday of March 02:00 to the first Sunday of November 02:00, else EST (UTC-5)."""
    try:
        return ZoneInfo("America/Toronto")
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError, missing tzdata
        from datetime import timezone, tzinfo

        class Toronto(tzinfo):
            def _dst(self, dt):
                if dt is None:
                    return False
                march = date(dt.year, 3, 8 + (6 - date(dt.year, 3, 8).weekday()) % 7)
                nov = date(dt.year, 11, 1 + (6 - date(dt.year, 11, 1).weekday()) % 7)
                naive = dt.replace(tzinfo=None)
                return datetime(march.year, march.month, march.day, 2) <= naive < datetime(nov.year, nov.month, nov.day, 2)

            def utcoffset(self, dt):
                return timedelta(hours=-4 if self._dst(dt) else -5)

            def dst(self, dt):
                return timedelta(hours=1 if self._dst(dt) else 0)

            def tzname(self, dt):
                return "EDT" if self._dst(dt) else "EST"

            def fromutc(self, dt):
                std = dt + timedelta(hours=-5)
                return std + timedelta(hours=1) if self._dst(std.replace(tzinfo=None)) else std

        _ = timezone
        return Toronto()


TZ = _toronto()
CACHE_TTL = 120          # seconds a source result is reused
BUDGET = 3.0             # seconds for all sources together (Hermes allows 8 for the whole prefetch, recall included)
MAX_ITEMS = 20
PLANNER_DAYS = 14
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
HEADING = "📌 From the schedule (added by code: the nearest item, missing from the answer)"

ASK_SCHEDULE = re.compile(
    r"\bwhen\b|how\s+(?:many\s+days|long|much\s+time)|\bdays\s+(?:left|until)\b|soonest|earliest|upcoming|coming\s+up|what(?:['’]s|\s+is)\s+(?:next|first)\b|"
    r"\bschedule\b|(?:this|next)\s+week\b|D-?day|deadline|due|exam|final|midterm|quiz|\btests?\b|assignment", re.I)
ASK_TODO = re.compile(r"todo|to-do|(?:have|need)\s+to\s+do\b", re.I)
ASK_FIRST = re.compile(r"earliest|soonest|nearest|closest|\bfirst\b|next", re.I)
_COURSES = r"(?:course|class|subject)(?:s|es)?\b"
ASK_COMPARE = re.compile(r"\b(?:which|what|every|each|per|by|between|across|compare)\s+(?:of\s+)?(?:(?:all|the|my)\s+)*" + _COURSES +
                         r"|\ball\s+(?:of\s+)?(?:(?:the|my)\s+)*(?:\w+\s+)?" + _COURSES, re.I)
# Which items a "first/next X" question is about.
KINDS = [
    (re.compile(r"final", re.I), re.compile(r"final", re.I)),
    (re.compile(r"midterm", re.I), re.compile(r"midterm|Test\s*\d|Term Test", re.I)),
    (re.compile(r"quiz", re.I), re.compile(r"quiz", re.I)),
    (re.compile(r"exam|test", re.I), re.compile(r"exam|test|quiz|final|midterm", re.I)),
    (re.compile(r"deadline|due|assignment", re.I), re.compile(r"due|assignment|\bA\d\b|deadline", re.I)),
]
FACT_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:\s*\([^)]{1,12}\))?(?:,?\s*(?:at\s+|from\s+)?(\d{1,2}):(\d{2})(?:\s*(?:[–-]|to)\s*(\d{1,2}):(\d{2}))?)?")
COURSE_CODE = re.compile(r"\b([A-Z]{3}\d{3})")
NAMED_COURSE = re.compile(r"\b(?:[A-Z]{3}\s?|[a-z]{3})\d{3}")     # CSC302, CSC 302, csc302; not "for 120 minutes"
LABEL = re.compile(r"^(Todo due|Calendar)\s*·\s*(Due[^:]*:\s*)?")   # the same deadline as a todo and as a calendar event
# Typed facts of these kinds are results, study material or routines, never upcoming items (even with a date in them).
NOT_UPCOMING = {"score", "mistake", "resource", "habit", "preference"}
EVENT_WORTH = re.compile(r"exam|test|quiz|final|midterm|due|deadline", re.I)

_lock = threading.Lock()
_cache: dict[str, tuple[float, Any]] = {}
_pending: dict[str, dict[str, Any]] = {}


def now() -> datetime:
    return datetime.now(TZ)


def _cached(key: str, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
    value = fn()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def _planner():
    """planner_client + controller_client from the sibling plugin (same repository, read-only)."""
    sibling = Path(__file__).resolve().parent.parent / "personal-ai-controller"
    if str(sibling) not in sys.path:
        sys.path.append(str(sibling))
    import controller_client  # type: ignore[import-not-found]
    import planner_client  # type: ignore[import-not-found]

    import os
    return planner_client, controller_client.Client(controller_client.Config(dict(os.environ)))


# ---- sources ------------------------------------------------------------------------------------

def _courses(client) -> list[dict[str, Any]]:
    """Every course page with its facts."""
    def load():
        pages = [p for p in client.call("GET", "/pages", {"type": "course"}).get("pages", [])]
        return [client.call("GET", "/page", {"ref": p["slug"]}) for p in pages]
    return _cached("courses", load)


def _course_items(client) -> list[dict[str, Any]]:
    items = []
    today = now().date()
    for result in _courses(client):
        title = (result.get("page") or {}).get("title") or ""
        for f in result.get("facts") or []:
            if f.get("kind") in NOT_UPCOMING:
                continue
            text = str(f.get("text") or "")
            m = FACT_DATE.search(text)
            if not m:
                continue
            y, mo, d, h1, m1, h2, m2 = m.groups()
            try:
                day = date(int(y), int(mo), int(d))
            except ValueError:
                continue
            if day < today:
                continue
            start = f"{int(h1):02d}:{m1}" if h1 else None
            end = f"{int(h2):02d}:{m2}" if h2 else None
            label = text if len(text) <= 110 else text[:109] + "…"
            items.append({"date": day, "start": start, "end": end, "what": f"{title} · {label}", "source": "notes"})
    return items


def _planner_items() -> list[dict[str, Any]]:
    def load():
        planner_client, pc = _planner()
        start = now().date()
        paths = ["/todos?status=open"] + [f"/week?start={(start + timedelta(days=w)).isoformat()}" for w in range(0, PLANNER_DAYS, 7)]
        # One request each, at the same time: a week read takes 1-2 s (calendar sync), in a row they missed the budget.
        with ThreadPoolExecutor(max_workers=len(paths)) as pool:
            todos, *weeks = list(pool.map(lambda p: planner_client._get(pc, p), paths))
        items = []
        for t in todos.get("todos", []):
            dl = str(t.get("deadline") or "")
            m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?", dl)
            if m:
                y, mo, d, h, mi = m.groups()
                items.append({"date": date(int(y), int(mo), int(d)), "start": f"{h}:{mi}" if h else None, "end": None,
                              "what": f"Todo due · {t.get('title')}", "source": "planner"})
        for data in weeks:
            for day in data.get("days", []) if isinstance(data, dict) else []:
                for e in day.get("events", []):
                    title = str(e.get("title") or "")
                    if e.get("examMarker") or title.startswith("Exam (this day)"):
                        continue  # the exam itself is listed; its all-day marker would be a duplicate
                    if not (e.get("deadline") or e.get("category") == "deadline" or EVENT_WORTH.search(title)):
                        continue
                    y, mo, d = (int(x) for x in str(day["date"]).split("-"))
                    items.append({"date": date(y, mo, d), "start": None if e.get("allDay") else e.get("start"),
                                  "end": None if e.get("allDay") else e.get("end"),
                                  "what": f"Calendar · {title}" + (f" · {e['location']}" if e.get("location") else ""),
                                  "source": "planner"})
        return items
    return _cached("planner", load)


def _school_pending() -> list[dict[str, Any]]:
    """Quercus deadlines the owner has not decided yet (todo candidates made by the school service)."""
    def load():
        _, pc = _planner()
        _, _, body = pc.request("GET", "/school/deadlines")
        return [c for c in body.get("items", []) if c.get("status") in ("pending", "changed")]
    return _cached("school", load)


def _merge(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort by time; drop a calendar copy of an item the store already has (same day, start, course)."""
    items.sort(key=lambda i: (i["date"], i["start"] or "99:99", i["source"] != "notes"))
    out, seen = [], set()
    for i in items:
        codes = COURSE_CODE.findall(i["what"])
        same = codes[0] if codes else re.sub(r"\s+", "", LABEL.sub("", i["what"]).split(" · ")[0]).lower()
        key = (i["date"], i["start"], same)
        if key in seen:
            continue
        seen.add(key)
        out.append(i)
    return out


def _gather(client) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    missing = []
    candidates: list[dict[str, Any]] = []
    pool = ThreadPoolExecutor(max_workers=3)
    try:
        jobs = {pool.submit(_course_items, client): "knowledge store", pool.submit(_planner_items): "planner"}
        school = pool.submit(_school_pending)
        done, _ = wait([*jobs, school], timeout=BUDGET)
        items: list[dict[str, Any]] = []
        for job in jobs:
            if job in done and job.exception() is None:
                items += job.result()
            else:
                missing.append(jobs[job])
        if school in done and school.exception() is None:  # optional source: never listed as missing
            candidates = school.result()
    finally:
        # Never wait past the budget: a slow source finishes in the background and fills the cache
        # for the next message (a `with` block would block here until it is done).
        pool.shutdown(wait=False)
    return _merge(items), missing, candidates


# ---- rendering ------------------------------------------------------------------------------------

def _when(i: dict[str, Any]) -> str:
    d = i["date"]
    s = f"{d.isoformat()}({WEEKDAYS[d.weekday()]})"
    if i["start"]:
        s += f" {i['start']}" + (f"–{i['end']}" if i["end"] else "")
    return s


def _left(i: dict[str, Any], at: datetime) -> str:
    h, m = (int(x) for x in (i["start"] or "00:00").split(":"))
    target = datetime(i["date"].year, i["date"].month, i["date"].day, h, m, tzinfo=TZ)
    delta = target - at
    if delta.total_seconds() < 0:
        return "in progress or past" if i["start"] else "today"
    days, hours = delta.days, delta.seconds // 3600
    if not i["start"]:
        n = (i["date"] - at.date()).days
        return f"{n} day{'s' if n != 1 else ''} left" if n else "today"
    return f"{days} day{'s' if days != 1 else ''} {hours} h left" if days else f"{hours} h {delta.seconds % 3600 // 60} min left"


def _matching(query: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for ask, pick in KINDS:
        if ask.search(query):
            return [i for i in items if pick.search(i["what"])]
    return items


def brief(client, query: str, session_id: str = "") -> str:
    """Upcoming-items block and/or all-courses block for this message ('' when neither applies)."""
    with _lock:
        _pending.pop(session_id or "", None)
    if not query or not query.strip():
        return ""
    blocks = []
    at = now()
    if ASK_SCHEDULE.search(query) or ASK_TODO.search(query):
        items, missing, candidates = _gather(client)
        stamp = f"{at.date().isoformat()}({WEEKDAYS[at.weekday()]}) {at:%H:%M} Toronto"
        lines = [f"## Upcoming (made by code: every dated item found, sorted; time left from now = {stamp}). "
                 "Compare all of them; never answer 'first/next' from one course."]
        for n, i in enumerate(items[:MAX_ITEMS], 1):
            lines.append(f"{n}. {_when(i)} · {i['what']} · {_left(i, at)}")
        if not items:
            lines.append("(no dated items ahead)")
        if missing:
            lines.append(f"(could not read: {', '.join(missing)} - this list may be incomplete)")
        blocks.append("\n".join(lines))
        if candidates:
            lines = ["## School deadlines not decided yet (made by code from Quercus; not in the planner). Ask the owner, "
                     "per item, whether to add it as a todo (personal_ai_school deadline_add) or skip it (deadline_dismiss)."]
            for c in candidates[:MAX_ITEMS]:
                moved = " · deadline changed" if c.get("status") == "changed" else ""
                lines.append(f"- {c.get('id')} · {c.get('course') or ''} {c.get('title')} · due {c.get('dueLocal')} Toronto{moved}")
            blocks.append("\n".join(lines))
        if ASK_FIRST.search(query):
            pick = _matching(query, items)
            if pick:
                with _lock:
                    _pending[session_id or ""] = {"at": time.time(), "first": pick[0], "now": at}
    if ASK_COMPARE.search(query) and not NAMED_COURSE.search(query):
        try:
            courses = _courses(client)
        except kc.KnowledgeError:
            courses = []
        if courses:
            lines = ["## All courses (made by code; compare every course before answering)"]
            for r in courses:
                p = r.get("page") or {}
                lines.append(f"- {p.get('title')}: {p.get('summary') or '(no summary)'}")
            blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _date_forms(d: date) -> list[str]:
    # English answers write the month as a word: "December 5", "Dec 5", "5 Dec"
    words = [f"{d:%B} {d.day}", f"{d:%b} {d.day}", f"{d.day} {d:%B}", f"{d.day} {d:%b}"]
    return [*words, d.isoformat(), f"{d.month:02d}-{d.day:02d}", f"{d.month}/{d.day}", f"{d.month:02d}/{d.day:02d}"]


def check(response_text: str, session_id: str = "") -> str | None:
    """Answer plus the first matching item when a 'first/next' answer does not name its date."""
    with _lock:
        pending = _pending.pop(session_id or "", None)
    if not pending or not response_text or time.time() - pending["at"] > 900:
        return None
    first = pending["first"]
    if any(f in response_text for f in _date_forms(first["date"])):
        return None
    line = f"- Nearest item: {_when(first)} · {first['what']} · {_left(first, pending['now'])}"
    return response_text.rstrip() + "\n\n" + HEADING + "\n" + line
