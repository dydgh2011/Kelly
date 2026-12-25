"""The new schedule tool `personal_ai_schedule` (2026-12-23, behind PERSONAL_AI_SCHEDULE_V2=1).

Kelly's model only picks one to three commands and copies the owner's words. Code does the rest:
  1. reads days, times and lengths from the owner's own message (schedule_words.py) and finds the item;
  2. works out what happens to the other items; asks only when the owner has to choose;
  3. writes through the planner, reads the calendar back and makes the answer from the real difference
     (the model's own text is replaced, change_summary.py).

The owner's rules (2026-12-22):
  Q1 an appointment over study time goes in, the study item moves to free time, and the answer says so
  Q2 no time given: a free slot is used and named
  Q3 the day would end after sleepStart: nothing is decided, the choices are shown
  Q4 several removals at once, or a repeating one: the list is shown and asked once
A question is kept as `pending`; the owner's next message is read as its answer by code.
Every run is appended to schedule/ops.jsonl; the last ones are what "undo" takes back.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import urllib.parse
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

try:
    from . import controller_client as client_lib, planner_client, schedule_words as words, turn_state
except ImportError:  # plain module (tests)
    import controller_client as client_lib  # type: ignore[no-redef]
    import planner_client  # type: ignore[no-redef]
    import schedule_words as words  # type: ignore[no-redef]
    import turn_state  # type: ignore[no-redef]

logger = logging.getLogger("personal_ai.schedule")
NAME = "personal_ai_schedule"
DO = ("add", "move", "remove", "merge", "travel", "undo", "keep_both", "answer", "show", "ask")
READS = frozenset({"show", "ask"})
CliError = client_lib.CliError
to_min, hhmm = words.to_min, words.hhmm

# As in the planner (anchors.ts, planner.ts).
TRAVEL = re.compile(r"travel|commute|\bbus\b", re.I)
EXAM = re.compile(r"final exam|midterm|term test|\btest\s*\d|\bquiz\b|\bexam\b", re.I)
SEARCH_DAYS = 7        # how far a moved study item may go
DEFAULT_MINUTES = 60   # Q2: a new item without a length; the answer names it
PENDING_HOURS = 12
SWITCH = "PERSONAL_AI_SCHEDULE_V2"


def enabled() -> bool:
    return os.environ.get(SWITCH) == "1"


SCHEMA = {
    "name": NAME,
    "description": (
        "Changes or reads the owner's calendar. One call per owner message, with every command it needs, in order. You only choose the "
        "command and copy the owner's words; code finds the item, checks times, moves what overlaps, asks when a choice "
        "is needed, and writes the answer the owner sees. Leave out every value the owner did not say. Never ask the "
        "owner first: call this and let code decide.\n"
        "- add: a new item (title; day, start, end, minutes if said). 'from now' = start 'now'; 'then' = start 'next'. "
        "Repeats: repeat_days + until. Several items in one message (a whole week): ONE add per item, up to 40, all in this one call, "
        "each with `said` = the owner's exact words for that item with its time, copied unchanged ('gym 2-3pm on Monday').\n"
        "- move: another time or day, later/earlier (by_minutes), longer/shorter (longer_by, or minutes = new length), "
        "'takes 30 more minutes' = longer_by 30. Items after it follow by themselves: never list them.\n"
        "- remove: 'delete', 'cancel', 'can't do' for a coming item. all=true for a whole group ('all my studying'), series=true for "
        "'every week'. pull_up=true when what follows should come earlier ('skip it and go straight home').\n"
        "- merge: an item into another one ('merge it with Sunday\'s'): item + into + into_day.\n"
        "- travel: a trip takes a different time from now on: from_place, to_place, minutes.\n"
        "- undo: 'undo'. 'no, not that one, X' = undo, then the right command.\n"
        "- keep_both: 'keep both', 'let them overlap' after an item was moved away because of an overlap.\n"
        "- answer: the owner answers the open question shown in the calendar note.\n"
        "- show: days that are not in the calendar note.\n"
        "- ask: only when you cannot tell which command is meant; code asks."),
    "parameters": {"type": "object", "additionalProperties": False, "required": ["commands"], "properties": {
        "commands": {"type": "array", "minItems": 1, "maxItems": 40, "items": {
            "type": "object", "additionalProperties": False, "required": ["do"], "properties": {
                "do": {"type": "string", "enum": list(DO)},
                "item": {"type": "string", "description": "move/remove/merge: the item, as its title in the calendar note"},
                "title": {"type": "string", "description": "add: short English title in the owner's words"},
                "category": {"type": "string", "enum": list(planner_client.CATEGORIES),
                             "description": "add: study (own study, homework), personal (appointments, people), task, routine, class"},
                "day": {"type": "string", "description": "the owner's word for the day: today, tomorrow, Dec 1, next Wednesday. For move: where the item is now"},
                "to_day": {"type": "string", "description": "move: the new day, in the owner's words"},
                "start": {"type": "string", "description": "HH:MM (24 h) the owner said; 'now'; 'next' = right after the command before"},
                "end": {"type": "string", "description": "HH:MM the owner said"},
                "minutes": {"type": "integer", "description": "length in minutes the owner said"},
                "by_minutes": {"type": "integer", "description": "move: later (+) or earlier (-)"},
                "longer_by": {"type": "integer", "description": "move: takes longer (+) or shorter (-)"},
                "after": {"type": "string", "description": "add/move: starts when this item ends ('after class')"},
                "all": {"type": "boolean"}, "series": {"type": "boolean"}, "pull_up": {"type": "boolean"},
                "into": {"type": "string"}, "into_day": {"type": "string"},
                "from_place": {"type": "string"}, "to_place": {"type": "string"},
                "repeat_days": {"type": "array", "items": {"type": "string", "enum": list(words.RFC_DAYS)}},
                "until": {"type": "string", "description": "add with repeat_days: the last day, in the owner's words"},
                "said": {"type": "string", "description": "with several items: the part of the owner's message about this one, copied exactly"},
                "choice": {"type": "integer", "description": "answer: the number of the choice the owner means"},
            }}}}},
}


# What the planner tool keeps next to this one.
PLANNER_ACTIONS = ("agenda", "generate", "confirm", "todo_list", "todo_add", "todo_update", "todo_progress", "todo_schedule", "report", "pace",
                   "calendars", "reference_sync", "reference_search", "proposal_create", "proposal_list", "proposal_show", "proposal_edit",
                   "proposal_apply", "proposal_discard", "status", "settings_update", "changes", "calendar_connect",
                   "resolve_time", "remind_at", "remind_list", "remind_cancel")
_GONE = ("extend_minutes", "shift_minutes", "from_place", "to_place", "both_directions", "apply", "reflow", "item_id", "batch", "change_id",
         "replace", "scope", "at", "days_ahead")


def planner_schema(full: dict[str, Any]) -> dict[str, Any]:
    """The planner tool without the calendar changes this tool does."""
    props = {k: v for k, v in full["parameters"]["properties"].items() if k not in _GONE}
    props["action"] = {**props["action"], "enum": list(PLANNER_ACTIONS)}
    return {**full, "parameters": {**full["parameters"], "properties": props}, "description": (
        f"Todos, plans, reports, reminders and settings of the owner's planner. Calendar items are changed with {NAME}, never here. "
        "Dates YYYY-MM-DD, times HH:MM, Toronto time. "
        "agenda (days): every coming exam, deadline and overdue todo. "
        "report (title + date, report_status done|partial|skipped|late, actual_start?, actual_end?, minutes?, notes = the owner's reason): "
        "when the owner says how a planned item really went ('didn't do it', 'finished at 3'). pace: actual against planned time. "
        "todo_add (title, estimate_minutes, deadline?, priority 1-3, kind task|study|habit), todo_list, todo_update, todo_progress, "
        "todo_schedule (todo_id, date, start, end). generate (date, days): draft plan blocks from open todos; confirm (dates, "
        "confirmed_by_user): writes them to the calendar after the owner said yes. "
        "remind_at (date, time or anchor arrive_home|leave_home|after|before|now + anchor_event + anchor_offset, text): ONE Discord message "
        "at that time, for 'remind me at …'. remind_list, remind_cancel (alarm_id). resolve_time: a time code works out. "
        "proposal_* (drafts of many fixed events the owner picks from), calendars / reference_* (the old calendars, information only), "
        "status, settings_update (after the owner's OK), changes, calendar_connect. Deleting, confirming, deadlines and settings need the "
        "owner's words; if code asks for confirmation, show it, end your turn, and call again with confirmed_by_user=true after the answer. "
        "Use only times the owner wrote or code returned. Never say something is done before the call succeeded.")}


class Ask(Exception):
    """Code needs the owner. options: [{label, keys (regex), run (resolved command) or None}]."""

    def __init__(self, text: str, options: list[dict[str, Any]] | None = None, day: date | None = None):
        self.day = day       # the only open point is whether this day is meant
        super().__init__(text)
        self.text, self.options = text, options or []


class Say(Exception):
    """Nothing to do; the owner is told why."""


# ---- what is remembered: the open question and the last runs ------------------------------------------------------

class Store:
    def __init__(self, folder: Path | None = None):
        self._folder, self._lock, self._memory = folder, threading.RLock(), {"pending": None, "ops": []}

    def folder(self) -> Path | None:
        if self._folder:
            return self._folder
        explicit, home = os.environ.get("PERSONAL_AI_SCHEDULE_DIR"), os.environ.get("HERMES_HOME")
        return Path(explicit) if explicit else Path(home) / "personal-ai" / "schedule" if home else None

    def read(self) -> dict[str, Any]:
        with self._lock:
            where = self.folder()
            try:
                return json.loads((where / "state.json").read_text(encoding="utf-8")) if where else self._memory
            except (OSError, ValueError):
                return {"pending": None, "ops": []}

    def write(self, state: dict[str, Any]) -> None:
        with self._lock:
            state = {"pending": state.get("pending"), "ops": state.get("ops", [])[-20:]}
            where = self.folder()
            if not where:
                self._memory = state
                return
            where.mkdir(parents=True, exist_ok=True)
            tmp = where / "state.json.tmp"
            tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            tmp.replace(where / "state.json")

    def log(self, row: dict[str, Any]) -> None:
        where = self.folder()
        if where:
            with self._lock:
                where.mkdir(parents=True, exist_ok=True)
                with open(where / "ops.jsonl", "a", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


STORE = Store()


def local_now() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Toronto")).replace(tzinfo=None)
    except Exception:  # noqa: BLE001 - no zone data (Windows tests): the computer's own clock
        return datetime.now()


# ---- the calendar, read once per run --------------------------------------------------------------------------

class Calendar:
    def __init__(self, client: Any, today: date):
        self.client, self.today = client, today
        self.days: dict[str, list[dict[str, Any]]] = {}
        self.views: dict[str, dict[str, Any]] = {}
        self._settings: dict[str, Any] | None = None

    def settings(self) -> dict[str, Any]:
        if self._settings is None:
            self._settings = planner_client._get(self.client, "/settings")["settings"]
        return self._settings

    def _keep(self, view: dict[str, Any]) -> None:
        d = view["date"]
        out = []
        for kind, rows in (("event", view.get("events") or []), ("block", view.get("blocks") or [])):
            for x in rows:
                if x.get("allDay") or not x.get("start") or not x.get("end"):
                    continue
                s, e = to_min(x["start"]), to_min(x["end"])
                out.append({"id": x["id"], "kind": kind, "date": d, "start": s, "end": e if e > s else 1440, "title": x["title"],
                            "category": x.get("category"), "series": x.get("seriesId"), "in_calendar": x.get("inCalendar")})
        self.views[d], self.days[d] = view, sorted(out, key=lambda i: (i["start"], i["end"]))

    def day(self, d: date | str) -> list[dict[str, Any]]:
        key = str(d)
        if key not in self.days:
            self._keep(planner_client._get(self.client, f"/day?date={key}"))
        return self.days[key]

    def span(self, first: date, n: int) -> None:
        """Reads n days with as few requests as possible."""
        d = first
        while d < first + timedelta(days=n):
            if str(d) in self.days:
                d += timedelta(days=1)
                continue
            for view in planner_client._get(self.client, f"/week?start={d}")["days"]:
                if view["date"] not in self.days:
                    self._keep(view)
            d += timedelta(days=7)

    def forget(self, keys: set[str]) -> None:
        for k in keys:
            self.days.pop(k, None)
            self.views.pop(k, None)

    def deadline_on(self, d: date, title: str) -> bool:
        """A deadline marker of the same course or work is on day d."""
        self.day(d)
        codes = {c.upper() for c in words.COURSE.findall(title)} | {t for t in words.tokens(title) if len(t) > 2 and not t.isdigit()}
        codes |= {c.casefold() for c in codes}
        return any(e.get("deadline") and codes & set(words.tokens(e["title"])) for e in self.views[str(d)].get("events") or [])


def is_class(i: dict[str, Any]) -> bool:
    return i["category"] == "class"


class Run:
    """One call of the tool: commands -> steps -> the real difference."""

    def __init__(self, client: Any, message: str, recent: list[str], now: datetime, store: Store = STORE):
        self.client, self.message, self.recent, self.now, self.store = client, message, recent, now, store
        self.typed = message                             # what the owner typed now; `message` is the request being run
        self.today, self.minute = now.date(), now.hour * 60 + now.minute
        self.cal = Calendar(client, self.today)
        self.before: dict[str, dict[str, Any]] = {}      # item id -> as it was before this run
        self.touched: set[str] = set()
        self.primary: set[str] = set()                   # what the owner named
        self.displaced: set[str] = set()                 # moved out of the way by code (Q1)
        self.notes: list[str] = []
        self.checks: list[tuple[str, str, int, int]] = []  # (id, day, start, end) that must be true afterwards
        self.chain: tuple[date, int] | None = None       # end of the command before ("then")
        self.last_change = 0
        self.wrote = False
        self.planned: set[str] = set()                   # put in by this message: never moved by the next one of it
        self.gone: dict[str, Any] | None = None          # the one item this message took away ("in its place")
        self.many = False                                # several items in one message: notes name the item
        self.no_length: list[str] = []
        self.no_time: list[str] = []
        self.left_out: list[str] = []

    # -- small helpers --

    def msgs(self) -> list[str]:
        return [self.message] + [m for m in self.recent if m != self.message]

    def label(self, d: date | str) -> str:
        return words.label(d if isinstance(d, date) else date.fromisoformat(d), self.today)

    def span(self, i: dict[str, Any]) -> str:
        return f"{hhmm(i['start'])}–{hhmm(i['end'])}"

    def limit(self) -> int:
        t = str(self.cal.settings().get("sleepStart") or "23:00")
        return to_min(t) if "12:00" <= t else 1380

    def fixed(self, i: dict[str, Any]) -> str | None:
        """Why code never moves it by itself."""
        s, title = self.cal.settings(), i["title"].casefold()
        if i["id"] in self.planned:
            return "just added"
        if EXAM.search(i["title"]) and not (i["category"] == "study"):
            return "exam"
        if any(str(w).casefold() in title for w in s.get("protectedEvents") or []):
            return "exam or must-go class"
        if is_class(i):
            return "class"
        if any(str(w).casefold() in title for w in s.get("fixedEvents") or []):
            return "fixed item"
        if i["series"]:
            return "repeating item"
        if TRAVEL.search(i["title"]):
            return "travel"
        return "appointment" if i["category"] == "personal" else None

    def skippable_class(self, i: dict[str, Any]) -> bool:
        return self.fixed(i) == "class"

    def item(self, item_id: str, day: str) -> dict[str, Any]:
        for i in self.cal.day(day):
            if i["id"] == item_id:
                return i
        raise Say("That item is not in the calendar any more. Nothing was changed.")

    # -- reading the owner's words --

    def say_day(self, given: str | None, needed: bool = False, destination: bool = False, trust: bool = False) -> date | None:
        """The day meant by `given`, checked against the owner's messages."""
        model = words.days_in(given, self.today)
        said = words.days_in(self.message, self.today)
        if model and model[0] in said:
            return model[0]
        if model and model[0] == self.today and model[0] + timedelta(days=7) in said:
            return model[0] + timedelta(days=7)   # "Saturday" on a Saturday, read in the whole message as the next one
        if said and (needed or model):
            if len(said) == 1:
                return said[0]
            if model:
                raise Ask(f"Which day do you mean? ({' / '.join(self.label(d) for d in said)})")
        if model and any(model[0] in words.days_in(m, self.today) for m in self.recent[:4]):
            return model[0]
        if model and model[0] != self.today and (needed or destination):
            raise Ask(f"{self.label(model[0])} — is that the day? If not, tell me the date.", day=model[0])
        if given and not model and not said and (needed or destination or given.casefold() in self.message.casefold()):
            # never today by default: a misspelled "tomorow 12:30" would go into today
            raise Ask(f"I could not tell which date ‘{given}’ is. Please give the date.")
        return None

    def new_day(self, c: dict[str, Any], key: str, **kw: Any) -> date | None:
        """The day something goes to; a day only the model named is confirmed with one word."""
        if c.get("_to"):
            return date.fromisoformat(c["_to"])
        try:
            return self.say_day(c.get(key), destination=True, **kw)
        except Ask as q:
            if q.day:
                raise Ask(str(q.text), [self.option("Yes", {**c, "_to": str(q.day)}, yes=True), self.cancel()]) from None
            raise

    def say_time(self, given: str | None, day: date, after: int | None = None) -> int | None:
        if given in (None, ""):
            given = None
        said = words.harness.times_in(self.message) or words.bare_hour(self.message, given)
        if not said and given:
            for m in self.recent[:3]:
                said = words.harness.times_in(m)
                if given in said:
                    break
        if after is None and day == self.today:
            after = self.minute - 5
        if given is None:
            return None
        got = words.pick_time(given if re.match(r"^\d\d:\d\d$", given) else None, said, after)
        return to_min(got) if got else None

    def say_end(self, given: str | None, day: date, start: int) -> int | None:
        """The end, only when the owner said it: 11:30 beside "move it to 10" was read as 22:00, the other 10 (2026-12-24)."""
        if not re.fullmatch(r"\d\d:\d\d", str(given or "")):
            return None
        twin = lambda t: {t, hhmm((to_min(t) + 720) % 1440)}  # noqa: E731
        spans = [got for _, _, got in words.clock_spans(self.message)]
        own = next((n for n, got in enumerate(spans) if hhmm(start) in got), None)
        rest = [got for n, got in enumerate(spans) if n != own]
        if spans and not any(twin(given) & got for got in rest):
            left = "".join(" " if any(s <= n < e for s, e, _ in words.clock_spans(self.message)) else x for n, x in enumerate(self.message))
            bare = words.bare_hour(left, given)      # "can start at 10, end stays 12" (H23, 2026-12-24)
            return to_min(given) if given in bare and to_min(given) > start else None
        return self.say_time(given, day, start + 5)

    def minutes(self, given: Any) -> int | None:
        return words.pick_minutes(abs(given) if isinstance(given, int) and not isinstance(given, bool) else None, self.message, self.recent[:4])

    def known(self, i: dict[str, Any]) -> bool:
        """The owner named this item, or it is what the last run was about."""
        if any(words.mentions(m, i["title"]) for m in self.msgs()[:3]):
            return True
        ops = self.store.read()["ops"]
        return bool(ops) and not ops[-1].get("undone") and i["id"] in ops[-1].get("primary", [])

    def find(self, text: str | None, day: date | None, running: bool = False, purpose: str = "move") -> list[dict[str, Any]]:
        """Items the words mean, all on one day: the named day, else today, else the next day that has one."""
        want = words.tokens(text)
        if not want:
            return []
        only_class = bool(words.CLASS_WORDS.search(text or ""))
        want = [w for w in want if not words.CLASS_WORDS.search(w)] or want
        wants_class = only_class or bool(words.CLASS_WORDS.search(self.message)) or any(re.search(r"\dh5$", w) for w in want)
        days = [day] if day else [self.today + timedelta(days=n) for n in range(15)]
        if not day:
            self.cal.span(self.today, 15)
        passes = [(True, only_class, False), (False, only_class, False)] + ([(True, False, False)] if only_class else []) + [(True, False, True)]
        for need_all, only_class, single in passes:   # "yoga class" is no lecture; last, a class that does not repeat
            for d in days:
                rows = [i for i in self.cal.day(d) if (is_class(i) if only_class else wants_class or not is_class(i) or (single and not i["series"]))]
                if d == self.today:
                    coming = [i for i in rows if i["end"] > self.minute]
                    rows = coming if not day or any(self._hit(i, want, need_all) for i in coming) else rows
                hits = [i for i in rows if self._hit(i, want, need_all)]
                if not hits:
                    continue
                exact = [i for i in hits if i["title"].casefold().strip() == (text or "").casefold().strip()]
                live = [i for i in hits if d == self.today and i["start"] <= self.minute < i["end"]]
                hits = exact or (live if running and live else hits)
                if len(hits) > 1:   # the owner's own words may be narrower than the model's
                    score = {i["id"]: sum(words.token_in(t, self.message) for t in set(words.tokens(i["title"])) if len(t) > 1) for i in hits}
                    top = max(score.values())
                    hits = [i for i in hits if score[i["id"]] == top]
                return hits
        return []

    @staticmethod
    def _hit(i: dict[str, Any], want: list[str], need_all: bool) -> bool:
        test = [words.token_in(w, i["title"]) for w in want]
        return all(test) if need_all else sum(test) * 2 > len(test)

    def one(self, cmd: dict[str, Any], day: date | None, verb: str, key: str = "item", running: bool = False) -> dict[str, Any]:
        """The one item meant, or a question naming the candidates."""
        if cmd.get("_id"):
            return self.item(cmd["_id"], cmd["_day"])
        if not day:   # "today's MAT301 mini" as the item: the day in it counts when the owner said it too
            inside = [d for d in words.days_in(str(cmd.get(key) or ""), self.today) if d in words.days_in(self.message, self.today)]
            day = inside[0] if len(inside) == 1 else None
        hits = self.find(cmd.get(key), day, running)
        if not hits and day == self.today and words.coming_weekday(self.message, self.today):
            day = words.coming_weekday(self.message, self.today)
            hits = self.find(cmd.get(key), day, running)
        if not hits and day == self.today and words.RFC_DAYS[day.weekday()] in words.weekdays_in(self.message) and not re.search(r"\btoday\b|\btonight\b", self.message, re.I):
            hits = self.find(cmd.get(key), day + timedelta(days=7), running)      # "grandma is busy sunday, saturday 11am works" on a Sunday (H31, 2026-12-24)
        if not hits and day and self.today < day < self.today + timedelta(days=7) and len(words.weekdays_in(self.message)) == 1 \
                and not re.search(r"\btomorrow\b|\bthis\b", self.message, re.I):
            hits = self.find(cmd.get(key), day + timedelta(days=7), running)      # "skip LeetCode on Sunday" while planning next week (H11, 2026-12-24)
        if not hits and day:
            # "remove the flu shot, I got it today": the item stands on the day the model looked up (H36), or on one other day (H39, 2026-12-24)
            named = words.days_in(cmd.get("day"), self.today)[:1]
            for d in [x for n in named for x in (n, n + timedelta(days=7)) if x >= self.today and x != day] + [None]:
                got = self.find(cmd.get(key), d, running)
                if len(got) == 1 and not is_class(got[0]) and words.mentions(self.message, got[0]["title"]):
                    hits = got
                    break
        if not hits:
            coming = [i for i in self.cal.day(day or self.today) if (day and day != self.today) or i["end"] > self.minute]
            rows = "\n".join(f"- {self.span(i)} {i['title']}" for i in coming if not is_class(i))
            what = f"I could not find ‘{cmd[key]}’. " if words.tokens(cmd.get(key)) else ""
            raise Ask(f"{what}Which item should I {verb}? On {self.label(day or self.today)}:\n{rows}")
        if len(hits) > 1:      # "remove the afternoon one" (H27, 2026-12-24)
            part = re.findall(r"\b(morning|afternoon|evening|earlier|later|first|last)\s+(?:one|session|block|class|part)\b", self.message, re.I)
            if len(part) == 1:
                lo, hi = {"morning": (0, 720), "afternoon": (720, 1020), "evening": (1020, 1440)}.get(part[0].lower(), (0, 0))
                hits = [i for i in hits if lo <= i["start"] < hi] or hits if hi else [hits[0] if part[0].lower() in ("earlier", "first") else hits[-1]]
        if len(hits) > 1:
            raise Ask(f"Which one should I {verb}?", [self.option(f"{self.label(i['date'])} {self.span(i)} {i['title']}", {**cmd, "_id": i["id"], "_day": i["date"]}) for i in hits[:6]])
        i = hits[0]
        gone = [x for x in self.before.values() if x["date"] == str(self.today)]   # also what this run took away already
        over = not day and i["date"] != str(self.today) and any(self._hit(x, words.tokens(cmd.get(key)), True) for x in self.cal.day(self.today) + gone if not is_class(x))
        if (over or not self.known(i)) and not cmd.get("_listed"):   # "remove it" for one that is already over today: the next day's is not meant without a word
            raise Ask(f"{self.label(i['date'])} {self.span(i)} ‘{i['title']}’ — is this the one?",
                      [self.option("Yes", {**cmd, "_id": i["id"], "_day": i["date"]}, yes=True), self.cancel()])
        return i

    @staticmethod
    def option(label: str, run: dict[str, Any] | None, keys: str = "", yes: bool = False) -> dict[str, Any]:
        return {"label": label, "run": run, "keys": keys, "yes": yes}

    def cancel(self) -> dict[str, Any]:
        return self.option("Leave it as it is", None)

    # -- free time --

    def free(self, d: date, minutes: int, near: int | None = None, skip: set[str] = frozenset(), over_class: bool = False,
             taken: list[tuple[int, int]] = ()) -> int | None:
        """Start of a free slot on day d: the first one, or the one closest to `near`."""
        rows = [i for i in self.cal.day(d) if i["id"] not in skip and not (over_class and self.skippable_class(i))]
        wake = max((i["end"] for i in rows if re.match(r"wake", i["title"], re.I)), default=8 * 60)
        lo, hi = max(wake, 6 * 60), self.limit()
        if d == self.today:
            lo = max(lo, -(-self.minute // 5) * 5)
        busy = sorted([(i["start"], i["end"]) for i in rows] + list(taken))
        gaps, at = [], lo
        for s, e in busy + [(hi, hi)]:
            if min(s, hi) - at >= minutes:
                gaps.append((at, min(s, hi)))
            at = max(at, e)
        if not gaps:
            return None
        if near is None:
            return gaps[0][0]
        starts = [min(max(near, s), e - minutes) for s, e in gaps]
        return min(starts, key=lambda s: abs(s - near))

    def slot(self, i: dict[str, Any], skip: set[str], taken: dict[str, list[tuple[int, int]]], first: date | None = None,
             same_day: bool = True) -> tuple[date, int] | None:
        """Where an item that has to give way goes: the same day near its old time, else the next days. Never past
        a deadline of the same course; lectures the owner skips are used only when nothing else is free."""
        length, home = i["end"] - i["start"], date.fromisoformat(i["date"])
        last = first or home
        days = [home] if same_day and home >= self.today else []
        only_home = i["category"] not in ("study", "task")
        if not only_home:
            days += [last + timedelta(days=n) for n in range(0 if first else 1, SEARCH_DAYS + 1)]
        for d in days:
            for over in (False, True):
                at = self.free(d, length, i["start"], skip, over, taken.get(str(d), []))
                if at is not None:
                    return d, at
            if self.cal.deadline_on(d, i["title"]):
                return None
        return None

    # -- writing --

    def remember(self, *days: date | str) -> None:
        for d in days:
            if str(d) in self.touched:   # as it was before this run, not in the middle of it
                continue
            for i in self.cal.day(d):
                self.before.setdefault(i["id"], dict(i))
            self.touched.add(str(d))

    def post(self, path: str, body: dict[str, Any], bulk: bool = False) -> dict[str, Any]:
        if not self.wrote:
            rows = planner_client._get(self.client, "/changes?limit=1")["changes"]
            self.last_change = max((c["id"] for c in rows), default=0)
            self.wrote = True
        return (planner_client._post_bulk if bulk else planner_client._post)(self.client, path, body)

    def update(self, i: dict[str, Any], **body: Any) -> dict[str, Any]:
        return self.post(f"/items/{urllib.parse.quote(i['id'], safe='')}/update", body)

    def preview(self, i: dict[str, Any], **body: Any) -> dict[str, Any]:
        return planner_client._post(self.client, f"/items/{urllib.parse.quote(i['id'], safe='')}/update", {**body, "dryRun": True})

    def place(self, i: dict[str, Any], d: date, start: int, end: int) -> None:
        """One item to exactly this time; nothing else moves."""
        self.remember(i["date"], d)
        same = str(d) == i["date"]
        self.update(i, **({} if same else {"date": str(d)}), start=hhmm(start), end=hhmm(end), **({"reflow": False} if same else {}))
        self.checks = [c for c in self.checks if c[0] != i["id"]] + [(i["id"], str(d), start, end)]
        self.cal.forget({i["date"], str(d)})

    def clear(self, d: date, start: int, end: int, own: str, clash: list[dict[str, Any]]) -> None:
        """Q1: study (and small routines) under the new item move to free time; the rest is named and stays."""
        movable = [i for i in clash if not self.fixed(i)]
        for i in clash:
            if i not in movable:
                self.notes.append(f"It overlaps ‘{i['title']}’ ({self.span(i)}, {self.fixed(i)}). I kept both.")
        skip, taken, plan = {i["id"] for i in movable} | {own}, {str(d): [(start, end)]}, []
        for i in movable:
            to = self.slot(i, skip, taken)
            if to is None:
                self.notes.append(f"‘{i['title']}’ ({self.span(i)}) still overlaps: there was no free time to move it to.")
                taken.setdefault(str(d), []).append((i["start"], i["end"]))
                continue
            taken.setdefault(str(to[0]), []).append((to[1], to[1] + i["end"] - i["start"]))
            plan.append((i, to))
        for i, (day, at) in plan:
            self.place(i, day, at, at + i["end"] - i["start"])
            self.displaced.add(i["id"])

    def clashes(self, d: date, start: int, end: int, own: str = "") -> list[dict[str, Any]]:
        return [i for i in self.cal.day(d) if i["id"] != own and i["start"] < end and start < i["end"]]

    # -- commands --

    def add(self, c: dict[str, Any]) -> None:
        title = " ".join(str(c.get("title") or c.get("item") or "").split())
        if not title:
            raise Ask("What should I add?")
        category = c.get("category") if c.get("category") in planner_client.CATEGORIES else "personal"
        if category == "class" and not words.CLASS_WORDS.search(f"{title} {self.message}") and not EXAM.search(f"{title} {self.message}"):
            category = "study"      # "MWF 9am STA301" came as a class, and classes are never moved by name (H3, 2026-12-24)
        raw = str(c.get("start") or "").strip().casefold()
        if (c.get("_weekly") or not c.get("_said")) and words.repeats(self.message) and (c.get("repeat_days") or words.weekdays_in(self.message)):
            return self.add_series(c, title, category)
        unsaid = raw not in words.harness.times_in(self.message)   # the model wrote 15:20 for "from now"
        now_start = raw == "now" or (unsaid and self.chain is None and not c.get("_start") and bool(words.NOW.search(self.message)))
        follow = self.chain is not None and (raw == "next" or (unsaid and bool(words.NEXT.search(self.message))))
        given = c.get("minutes")
        if given is None and all(re.fullmatch(r"\d\d:\d\d", str(c.get(k) or "")) for k in ("start", "end")):
            given = to_min(c["end"]) - to_min(c["start"])   # a length too: counts only when the owner said that many minutes
        minutes, end = self.minutes(given), None
        if now_start:
            day, start = self.today, self.minute // 5 * 5
        elif follow:
            day, start = self.chain  # type: ignore[misc]
        else:
            day = self.new_day(c, "day", needed=True)
            if day == self.today and not c.get("_to"):
                day = words.coming_weekday(self.message, self.today) or day
            start = c.get("_start")
            if start is None and self.gone and words.SAME_SPOT.search(self.message) and raw not in words.harness.times_in(self.message):
                day, start = date.fromisoformat(self.gone["date"]), self.gone["start"]
            if start is None and c.get("after"):
                hits = self.find(c["after"], day)
                if len(hits) != 1:
                    raise Ask(f"I could not find one item called ‘{c['after']}’. What time should I use?")
                day, start = date.fromisoformat(hits[0]["date"]), hits[0]["end"]
            day = day or self.today
            if start is None:
                start = self.say_time(raw, day)
                if start is None and raw and words.harness.times_in(self.message):
                    raise Ask(f"{self.label(day)} What time exactly, morning or evening?")
            if start is not None:
                end = self.say_end(c.get("end"), day, start)
        length = minutes or (end - start if end is not None and start is not None and end > start else None)
        if c.get("_minutes"):
            length = c["_minutes"]
        if length is None and given:       # "same thing tomorrow at 10": as long as the one there is (H25, 2026-12-24)
            self.cal.span(self.today, 8)
            alike = {i["end"] - i["start"] for n in range(8) for i in self.cal.day(self.today + timedelta(days=n)) if i["title"].casefold() == title.casefold()}
            length = given if given in alike else None
        guessed = length is None
        length = length or DEFAULT_MINUTES
        if day < self.today:
            raise Ask(f"{self.label(day)} is already over. When should it be?")
        same = [i for i in self.cal.day(day) if i["title"].casefold() == title.casefold() and (start is None or i["start"] == start)]
        if same and start is not None:
            raise Say(f"‘{title}’ is already there: {self.label(day)} {self.span(same[0])}.")
        if start is None:
            for over in (False, True):
                start = self.free(day, length, meal_time(title), over_class=over)
                if start is not None:
                    break
            if start is None:
                self.no_room(c, title, day, length)
            picked = True
        else:
            picked = False
            if day == self.today and start < self.minute - 10:
                raise Ask(f"{hhmm(start)} today has already passed. When should it be?")
        end = start + length
        if end > 1440:
            raise Ask("That goes past midnight. From when to when should it be?")
        clash = [] if picked else self.clashes(day, start, end)
        exams = [i for i in clash if self.fixed(i) in ("exam", "exam or must-go class")]
        if exams and not c.get("_ok"):
            i = exams[0]
            raise Ask(f"It overlaps ‘{i['title']}’ ({self.label(day)} {self.span(i)}). Add it anyway?",
                      [self.option("Yes, add it and keep both", {**c, "_ok": True, "_to": str(day), "_start": start, "_minutes": length}, yes=True), self.cancel()])
        self.remember(day)
        push = now_start or follow
        if push:
            self.push(day, start, length, c, title)
        done = self.post("/events", {"title": title, "category": category, "date": str(day), "start": hhmm(start), "end": hhmm(end)})["event"]
        self.cal.forget({str(day)})
        self.primary.add(done["id"])
        self.planned.add(done["id"])
        self.checks.append((done["id"], str(day), start, end))
        self.chain = (day, end)
        if self.many:
            self.no_time += [title] if picked else []
            self.no_length += [title] if guessed else []
        elif picked:
            self.notes.append(f"You gave no time, so I used free time{f' ({length} min)' if guessed else ''}. Tell me if it should be different.")
        elif guessed:
            self.notes.append(f"You gave no length, so I made it {length} min.")
        left = self.clashes(day, start, end, done["id"])
        if left:
            self.clear(day, start, end, done["id"], left)

    def add_said(self, c: dict[str, Any]) -> None:
        """One of several items: only its own words and its own day are read. What is unclear is named, the rest goes in."""
        kept = self.message, self.recent
        self.message, self.recent, self.chain, self.many = c["_said"], [], None, True
        try:
            if not c.get("start") and not c.get("after"):   # the model left the time out: "at 10" is 10:00, "at 2" is 14:00
                got = [t for t in sorted(words.clock_spans(self.message)[0][2]) if "08:00" <= t < "20:00"] if words.clock_spans(self.message) else []
                c = {**c, **({"start": got[0]} if got else {})}
            if c.get("start") and not c.get("end"):   # "10:00-12:00" with the start only
                spans = words.clock_spans(self.message)
                if len(spans) == 2 and re.fullmatch(r"\s*(?:[-~–]|to|until|till)\s*", self.message[spans[0][1]:spans[1][0]]):
                    late = [t for t in sorted(spans[1][2]) if t > str(c["start"])]
                    c = {**c, **({"end": late[0]} if late else {})}
            self.add(c)
        except Ask as q:
            self.left_out.append(f"‘{c.get('title') or c['_said']}’: {q.text.splitlines()[0]}")
        finally:
            self.message, self.recent = kept

    def many_notes(self) -> list[str]:
        out = []
        if self.no_time:
            out.append(f"No time given, so I used free time: {', '.join(dict.fromkeys(self.no_time))}")
        if self.no_length:
            out.append(f"No length given, so I made it {DEFAULT_MINUTES} min: {', '.join(dict.fromkeys(self.no_length))}")
        if self.left_out:
            out.append("⚠ Not added (please tell me again):\n" + "\n".join(f"- {x}" for x in self.left_out))
        return out

    def no_room(self, c: dict[str, Any], title: str, day: date, length: int) -> None:
        self.cal.span(day, SEARCH_DAYS + 1)
        options = []
        most = next((n for n in range(length - 5, 24, -5) if self.free(day, n) is not None), None)
        if most:
            at = self.free(day, most)
            options.append(self.option(f"Only the {most} min that are free that day ({hhmm(at)}–{hhmm(at + most)})", {**c, "_to": str(day), "_start": at, "_minutes": most}))
        for n in range(1, SEARCH_DAYS + 1):
            d = day + timedelta(days=n)
            at = self.free(d, length)
            if at is not None:
                options.append(self.option(f"{self.label(d)} {hhmm(at)}–{hhmm(at + length)}", {**c, "_to": str(d), "_start": at, "_minutes": length}))
            if len(options) == 3:
                break
        raise Ask(f"There is no free {length} min on {self.label(day)}. What should I do with ‘{title}’?", options + [self.cancel()])

    def push(self, day: date, start: int, length: int, c: dict[str, Any], title: str) -> None:
        """"from now …": what is running stops now, everything after it comes later."""
        running = [i for i in self.clashes(day, start, start + 1) if not self.fixed(i) and i["start"] < start]
        body = {"date": str(day), "at": hhmm(start), "extendMinutes": length}
        view = planner_client._post(self.client, "/reflow", {**body, "dryRun": True})
        late = self.overflow(view)
        if late and not c.get("_ok"):
            self.late_question(f"With ‘{title}’ now,", view, late, day, c, None)
        for i in running:
            rest = i["end"] - start
            self.place(i, day, i["start"], start)
            self.displaced.add(i["id"])
            if i["category"] in ("study", "task") and rest >= 10:
                self.rest = (i, rest)
        if view["changes"]:
            self.post("/reflow", body)
            self.cal.forget({str(day)})
        if late and c.get("_ok"):
            self.stay_up(view, late, day)

    rest: tuple[dict[str, Any], int] | None = None

    def place_rest(self) -> None:
        """What was left of the study item that was stopped goes to the next free time."""
        if not self.rest:
            return
        i, minutes = self.rest
        self.rest = None
        to = self.slot({**i, "end": i["start"] + minutes}, set(), {})
        if not to:
            self.notes.append(f"I found no free time for the remaining {minutes} min of ‘{i['title']}’.")
            return
        d, at = to
        self.remember(d)
        done = self.post("/events", {"title": i["title"], "category": i["category"], "date": str(d), "start": hhmm(at), "end": hhmm(at + minutes)})["event"]
        self.displaced.add(done["id"])
        self.checks.append((done["id"], str(d), at, at + minutes))
        self.cal.forget({str(d)})
        self.notes.append(f"The remaining {minutes} min of ‘{i['title']}’ are now on {self.label(d)} {hhmm(at)}–{hhmm(at + minutes)}.")

    def add_series(self, c: dict[str, Any], title: str, category: str) -> None:
        days = words.weekdays_in(self.message) or [x for x in c.get("repeat_days") or [] if x in words.RFC_DAYS]
        said = words.days_in(self.message, self.today)
        start = self.say_time(c.get("start"), said[0] if said else self.today, 0)
        end = self.say_time(c.get("end"), said[0] if said else self.today, (start or 0) + 5) if c.get("end") else None
        length = self.minutes(c.get("minutes")) if end is None else None
        if not days or start is None or (end is None and not length):
            raise Ask("A repeating item needs its weekdays, a start time, and an end time or length. Please tell me what is missing.")
        # The weekday names of the repeat are days too ("from Monday"): a first day needs a date or a word like next week.
        dated = words.series_dates(self.message, self.today)
        begins = bool(words.FROM.search(self.message))
        first = dated[0] if len(dated) >= 2 or (dated and begins and not words.UNTIL.search(self.message)) else self.today
        until = dated[1] if len(dated) >= 2 else dated[0] if dated and words.UNTIL.search(self.message) else None
        while words.RFC_DAYS[first.weekday()] not in days:
            first += timedelta(days=1)
        body = {"title": title, "category": category if category != "personal" or not words.CLASS_WORDS.search(self.message) else "class",
                "date": str(first), "start": hhmm(start), "end": hhmm(end if end is not None else start + length), "repeat": "weekly",
                "repeatDays": days, **({"until": str(until)} if until else {})}
        look = planner_client._post(self.client, "/events", {**body, "dryRun": True})["event"]
        self.remember(first)
        done = self.post("/events", body)["event"]
        self.cal.forget({str(first)})
        self.primary.add(done["id"])
        names = ", ".join(words._EN_DAYS[words.RFC_DAYS.index(x)][:3].title() for x in days)
        self.series_line = (f"{self.series_line}\n" if self.series_line else "") + f"＋ {title}: every {names} {body['start']}–{body['end']} (from {self.label(first)}{f' until {self.label(until)}' if until else ''})"
        exams = [o for o in look["overlaps"] if EXAM.search(o["title"])]
        if exams:
            self.notes.append("Days it overlaps an exam: " + ", ".join(f"{o['date'][5:]} {o['title']}" for o in exams[:4]))
        elif look["overlaps"]:
            self.notes.append(f"It overlaps {len(look['overlaps'])} existing item(s). I kept both.")
        if not until:
            self.notes.append("You gave no last day, so it repeats without end.")

    series_line: str | None = None

    def move(self, c: dict[str, Any]) -> None:
        said = words.days_in(self.message, self.today)
        day = None if c.get("_id") else self.say_day(c.get("day"))
        relative = not c.get("_to") and len(said) <= 1 and not words.names_destination_day(self.message) and bool(words.shifted_day(self.message, self.today))
        to = self.new_day(c, "to_day") if (c.get("_to") or c.get("to_day")) and not relative else None
        if not c.get("_id") and to is None and words.names_destination_day(self.message) and len(said) == 1:
            day, to = None, said[0]        # "push it to tomorrow": the day is where it goes
        if to is None and not c.get("_id") and len(said) == 2 and words.destination_day(self.message, self.today) in said:
            to = words.destination_day(self.message, self.today)     # "Friday's gym to Saturday at 10" with one day given
            day = next(d for d in said if d != to)
        if to is not None and day == to and len(said) == 1:
            day = None if words.names_destination_day(self.message) else day
            old = words.days_in(c.get("day"), self.today)     # "I'd rather call mom on Saturday": the model knows it is on Friday now (H9, 2026-12-24)
            if len(old) == 1 and old[0] != to and self.find(c.get("item"), old[0]):
                day = old[0]
        if to == self.today and not c.get("_to"):    # "push laundry to Sunday" on a Sunday is the next one (H3, 2026-12-24)
            to = words.coming_weekday(self.message, self.today) or to
        i = self.one(c, day, "move", running=bool(c.get("longer_by")))
        home = date.fromisoformat(i["date"])
        said_amount = re.search(r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|half|quarter|hours?|minutes?)\b", self.message, re.I) or words.harness.minutes_in(self.message) or words.harness.times_in(self.message) or words.direction(self.message)
        by = c.get("by_minutes") or 0
        if to is None and by and not relative and len(said) == 1 and self.today <= said[0] != home and (not said_amount or (by % 1440 == 0 and home + timedelta(days=by // 1440) == said[0])):
            to = said[0]      # the day left out and only 2880 minutes sent: the one day the owner named is where it goes (H27, 2026-12-24)
        if to == self.today < home and not re.search(r"\btoday\b|\btonight\b", self.message, re.I):
            to += timedelta(days=7)      # "the concert is on Sunday, not Saturday", said on a Sunday (H23, 2026-12-24)
        lone = to and not c.get("_to") and words.weekdays_in(self.message) and not re.search(r"\btoday\b|\btonight\b|\btomorrow\b|\bthis\b|\d/\d", self.message, re.I)
        if lone and to < words.monday(home) and (to + timedelta(days=7) - home).days < (home - to).days:
            to += timedelta(days=7)      # Saturday's movie "only on Sunday": the day after it, not the Sunday before (H39, 2026-12-24)
        if c.get("start") == hhmm(i["start"]) and c.get("end") and c["start"] not in words.harness.times_in(self.message):
            c = {k: v for k, v in c.items() if k != "start"}      # "closes at 1, so we finish then" with the start it already has (H33, 2026-12-24)
        span = words.range_in(self.message, i["start"]) if not c.get("start") and (c.get("by_minutes") or c.get("longer_by")) else None
        if span:       # "is from 3 to 5" came as 120 minutes later (H22, 2026-12-24)
            c = {**{k: v for k, v in c.items() if k not in ("by_minutes", "longer_by", "minutes")}, "start": span[0], "end": span[1]}
        landing = hhmm(max(0, i["start"] + (c.get("by_minutes") or 0)) % 1440)
        if c.get("by_minutes") and landing in (words.harness.times_in(self.message) or (set() if words.harness.minutes_in(self.message) else words.bare_hour(self.message, landing))):      # also "asked for 11" (H36)
            # the model's result is exactly a time the owner wrote ("starts at 7:30, still an hour and a half", H12, 2026-12-24)
            c = {**{k: v for k, v in c.items() if k != "by_minutes"}, "start": hhmm((i["start"] + c["by_minutes"]) % 1440)}
        if to and to != home and c.get("by_minutes") and (c["by_minutes"] % 1440 == 0 or not said_amount):
            # "on Wednesday at the same time instead" came with 2880 minutes, another time with -1: only the day was said (H27, 2026-12-24)
            c = {k: v for k, v in c.items() if k != "by_minutes"}
        if c.get("longer_by") and not c.get("start") and not c.get("end") and hhmm(max(0, i["end"] + c["longer_by"]) % 1440) in words.harness.times_in(self.message):
            # "choir ends at 8:30" came as 30 minutes less: the end is the time the owner wrote (H27, 2026-12-24)
            c = {**{k: v for k, v in c.items() if k != "longer_by"}, "end": hhmm((i["end"] + c["longer_by"]) % 1440)}
        if c.get("minutes") and not c.get("end") and c.get("start") in (None, hhmm(i["start"])) and ENDS.search(self.message) and not STARTS.search(self.message) \
                and hhmm((i["start"] + int(c["minutes"])) % 1440) in words.harness.times_in(self.message):
            # the same words came as the start it already has and 120 minutes: only the end was said (H27, 2026-12-24)
            c = {**{k: v for k, v in c.items() if k not in ("start", "minutes")}, "end": hhmm((i["start"] + int(c["minutes"])) % 1440)}
        ends, clock = ENDS.search(self.message), words.clock_spans(self.message)
        if ends and words.mentions(self.message[:ends.start()], i["title"]) and len(clock) == 1 and clock[0][0] >= ends.end() and not c.get("end") and not c.get("after") \
                and c.get("start") in (None, hhmm(i["start"])) and not STARTS.search(self.message) and not STILL_ENDS.search(self.message) and not words.harness.minutes_in(self.message):
            # "choir ends at 8:30": the owner gave only its end, whatever minutes the model made of it (H27, 2026-12-24)
            late = [t for t in clock[0][2] if to_min(t) > i["start"]]
            if late:
                c = {**{k: v for k, v in c.items() if k not in ("start", "minutes", "by_minutes", "longer_by")}, "end": min(late, key=lambda t: abs(to_min(t) - i["end"]))}
        if relative:       # "one day later, same time" (H11, 2026-12-24)
            to = words.shifted_day(self.message, home)
            c = {k: v for k, v in c.items() if k != "by_minutes"}
        to = to or home
        length = i["end"] - i["start"]
        start, end = c.get("_start"), None
        if start is None:
            by, longer = c.get("by_minutes") or None, c.get("longer_by") or None
            end_only = False
            if ENDS.search(self.message) and not STARTS.search(self.message) and not STILL_ENDS.search(self.message) and not words.harness.times_in(self.message) \
                    and words.direction(self.message) and words.harness.minutes_in(self.message):
                by, longer, end_only = None, words.direction(self.message) * (abs(longer or by or 1)), True    # "finishes an hour earlier": only its end (H18, 2026-12-24)
            if by is not None and longer is None and re.search(r"\blonger\b|\bmore\s+(?:minutes?|mins?|hours?|time)\b|\bran\s+over\b|\bextend", self.message, re.I):
                by, longer = None, by
            if by is not None and not words.direction(self.message) and TAKES.search(self.message):
                by = None   # "it takes 50 minutes" is how long it takes, never how far it moves
            if by is not None and longer is None and words.harness.times_in(self.message) and not words.harness.minutes_in(self.message):
                # "the meeting was pushed to 2" came as 60 minutes later: the owner gave the new time (2026-12-24)
                c, by = {**c, "start": c.get("start") or hhmm(max(0, i["start"] + by) % 1440)}, None
            if by is None and longer is None and words.direction(self.message) and words.harness.minutes_in(self.message) and not words.harness.times_in(self.message):
                by = words.direction(self.message)   # "30 minutes later" with the model's own start and end instead
            amount = self.minutes(by if by is not None else longer if longer is not None else c.get("minutes"))
            way = words.direction(self.message)
            if start is None and amount and way and STILL_ENDS.search(self.message):   # "starts an hour later but still ends at 9" (H11, 2026-12-24)
                start, end = i["start"] + way * amount, i["end"]
            elif c.get("after"):
                hits = [x for x in self.find(c["after"], to) if x["id"] != i["id"]]
                if len(hits) != 1:
                    raise Ask(f"I could not find one item called ‘{c['after']}’. What time should it move to?")
                start = hits[0]["end"]
            elif by is not None or (longer is not None and way and not end_only and not re.search(r"longer|shorter|more|extend|shorten|\bcut\b|\btrim\b|takes?", self.message, re.I)):
                if amount is None:
                    raise Ask(f"How many minutes should I move ‘{i['title']}’?")
                sign = way or (-1 if (by or 0) < 0 else 1)
                start = i["start"] + sign * amount
            else:
                if longer is not None:
                    if amount is None:
                        raise Ask(f"How many more minutes does ‘{i['title']}’ need?")
                    if not MORE.search(self.message) and length + longer in words.harness.minutes_in(self.message):
                        length += longer      # "needs 3 hours not 2" with +60 on 2 hours: the result is the length the owner wrote (H14, 2026-12-24)
                    elif end_only:
                        length += way * amount
                    elif TO_LENGTH.search(self.message) or (LASTS.search(self.message) and not MORE.search(self.message)):   # "will take an hour and a half", "cut it to 1 hour": the new length, whatever sign the model gave
                        length = amount
                    else:
                        shorter = SHORTER.search(self.message)
                        length += -amount if shorter or (longer < 0 and not LONGER.search(self.message)) else amount
                start = self.say_time(c.get("start"), to)
                if start is None and c.get("start") and words.harness.times_in(self.message):
                    raise Ask(f"{self.label(to)} What time exactly, morning or evening?")
                end = self.say_end(c.get("end"), to, start if start is not None else i["start"])
                if start is not None and end is None and longer is None and STILL_ENDS.search(self.message) and start < i["end"]:
                    end = i["end"]       # "come in at 4, ending at the same time" (H16, 2026-12-24)
                if end is None and longer is None and amount:
                    length = amount
                changed = start is not None or end is not None or length != i["end"] - i["start"] or to != home
                if start is None and (to == home or end is not None):
                    start = i["start"]
                if not changed:
                    if c.get("minutes") or c.get("start"):
                        raise Say(f"‘{i['title']}’ is already at {self.label(home)} {self.span(i)}.")
                    raise Ask(f"When should ‘{i['title']}’ ({self.label(home)} {self.span(i)}) move to?")
        if c.get("_minutes"):
            length = c["_minutes"]
        if end is not None and end > (start or 0):
            length = end - start  # type: ignore[operator]
        self.primary.add(i["id"])
        if to != home:
            return self.move_day(c, i, to, start, length)
        if start < 0 or start + length > 1440 or length < 5:
            raise Ask("That would go outside the day. What time should it be?")
        if (start, start + length) == (i["start"], i["end"]):
            raise Say(f"‘{i['title']}’ is already at {self.label(home)} {self.span(i)}.")
        self.shift(c, i, home, start, length)

    def shift(self, c: dict[str, Any], i: dict[str, Any], d: date, start: int, length: int) -> None:
        """Another time on the same day; what follows moves later (planner reflow)."""
        body = {"start": hhmm(start), "end": hhmm(start + length)} if start + length < 1440 else {"start": hhmm(start), "minutes": length}
        resolved = {"do": "move", "_id": i["id"], "_day": i["date"], "_start": start, "_minutes": length}
        view = self.preview(i, **body)
        late, mode = self.overflow(view), c.get("_mode")
        if late and not mode:
            self.late_question(f"With ‘{i['title']}’ at {hhmm(start)}–{hhmm(start + length)},", view, late, d, resolved, i)
        front = [x for x in self.clashes(d, start, start + length, i["id"]) if x["start"] < start and not self.skippable_class(x)
                 and not (x["start"] < i["end"] and i["start"] < x["end"])]
        if front and start < i["start"] and not mode and c.get("by_minutes") is not None:
            x = front[0]
            raise Ask(f"Moving ‘{i['title']}’ earlier makes it overlap ‘{x['title']}’ ({self.span(x)}). What should I do?", [
                self.option("Move it and keep both", {**resolved, "_mode": "keep"}, r"overlap|both"),
                self.option(f"Move ‘{x['title']}’ to other free time", {**resolved, "_mode": "clear"}, r"other|free time"), self.cancel()])
        self.remember(d)
        if mode in ("tomorrow", "merge"):
            self.give_way(c, d)
        self.update(i, **body)
        self.checks.append((i["id"], str(d), start, start + length))
        self.cal.forget({str(d)})
        if late and mode == "late":
            self.stay_up(view, late, d)
        if front and mode != "keep":
            self.clear(d, start, start + length, i["id"], front)

    def move_day(self, c: dict[str, Any], i: dict[str, Any], to: date, start: int | None, length: int) -> None:
        if to < self.today:
            raise Ask(f"{self.label(to)} is already over. Which day should it move to?")
        rows = [x for x in self.cal.day(to) if x["id"] != i["id"]]
        if start is None and (re.search(r"\bsame\s+time\b", self.message, re.I)
                              or not any(x["start"] < i["end"] and i["start"] < x["end"] for x in rows) and (to != self.today or i["start"] >= self.minute)):
            start = i["start"]       # the time it had, also before 8 (H21, 2026-12-24)
        picked = start is None
        if picked:
            for over in (False, True):
                start = self.free(to, length, i["start"], over_class=over)
                if start is not None:
                    break
            if start is None:
                self.no_room({"do": "move", "_id": i["id"], "_day": i["date"]}, i["title"], to, length)
        self.place(i, to, start, start + length)
        if picked:
            if start != i["start"]:
                self.notes.append("You gave no time, so I used free time that day. Tell me if it should be different.")
        else:
            left = self.clashes(to, start, start + length, i["id"])
            if left:
                self.clear(to, start, start + length, i["id"], left)

    # Q3: the day would end after sleepStart

    def overflow(self, view: dict[str, Any]) -> list[dict[str, Any]]:
        """Items that no longer fit before sleepStart, with the time they would really need."""
        out, limit, at = [], self.limit(), None
        rows = [{"id": x.get("id"), "title": x["title"], "date": x["date"], "from": (to_min(x["from"]["start"]), to_min(x["from"]["end"])),
                 "to": (to_min(x["to"]["start"]), to_min(x["to"]["end"])), "how": x["how"]} for x in view.get("changes") or []]
        rows += [{"id": None, "title": x["title"], "date": x["date"], "from": (to_min(x["start"]), to_min(x["end"])),
                  "to": (to_min(x["wanted"]["start"]), to_min(x["wanted"]["end"]) or 1440), "how": "unfit"} for x in view.get("notFitted") or []]
        for r in sorted(rows, key=lambda r: r["to"]):
            length = r["from"][1] - r["from"][0]
            if r["how"] == "unfit" or (r["how"] == "shrunk" and r["to"][1] == limit):
                start = max(r["to"][0], at or 0)
                at = start + length
                match = next((i for i in self.cal.day(r["date"]) if i["title"] == r["title"] and (i["start"], i["end"]) == r["from"]), None)
                if match:
                    out.append({**match, "new": (start, at)})
        return out

    def late_question(self, lead: str, view: dict[str, Any], late: list[dict[str, Any]], d: date, resolved: dict[str, Any], own: dict[str, Any] | None) -> None:
        end = late[-1]["new"][1]
        final = {x["id"]: (to_min(x["to"]["start"]), to_min(x["to"]["end"])) for x in view.get("changes") or [] if x.get("id")}
        final.update({x["id"]: x["new"] for x in late})
        rows = [i for i in self.cal.day(d) if i["id"] in final and not (own and i["id"] == own["id"])]
        options = []
        if end <= 1440:
            shown = " · ".join(f"{i['title']} {hhmm(final[i['id']][0])}–{hhmm(final[i['id']][1])}" for i in rows[-3:])
            options.append(self.option(f"Stay up late: {shown}", {**resolved, "_mode": "late", "_ok": True}, r"stay|late|push\s+through"))
        # the smallest study item that makes the rest fit
        tail = sorted((i for i in rows if i["category"] in ("study", "task") and not self.fixed(i)), key=lambda i: i["end"] - i["start"])
        fit = next((i for i in tail if i["end"] - i["start"] >= end - self.limit()), None)
        if fit and own:
            self.cal.span(d, SEARCH_DAYS + 1)
            n = fit["end"] - fit["start"]
            to = self.slot(fit, {fit["id"]}, {}, first=d + timedelta(days=1), same_day=False)
            if to:
                full = "" if (to[0] - d).days == 1 else f"{self.label(d + timedelta(days=1))} is full, so "
                options.append(self.option(f"{full}move ‘{fit['title']}’ ({n} min) to {self.label(to[0])} {hhmm(to[1])}–{hhmm(to[1] + n)}",
                                           {**resolved, "_mode": "tomorrow", "_give": fit["id"], "_to_slot": [str(to[0]), to[1]]}, r"tomorrow|another\s+day|other\s+day"))
            code = words.COURSE.search(fit["title"])
            mate = code and next((x for k in range(1, SEARCH_DAYS + 1) for x in self.cal.day(d + timedelta(days=k))
                                  if code[0].casefold() in x["title"].casefold() and x["category"] == "study" and not self.fixed(x)), None)
            if mate:
                room = self.preview(mate, extendMinutes=n)
                if not self.overflow(room) and not room.get("overlaps"):
                    options.append(self.option(f"Merge ‘{fit['title']}’ ({n} min) into ‘{mate['title']}’ on {self.label(mate['date'])}",
                                               {**resolved, "_mode": "merge", "_give": fit["id"], "_into": [mate["id"], mate["date"]]}, r"merge|combine|same\s+course"))
        raise Ask(f"{lead} the last item ends at {hhmm(min(end, 1439)) if end < 1440 else 'midnight or later'}, past your bedtime ({hhmm(self.limit())}). What should I do?", options + [self.cancel()])

    def give_way(self, c: dict[str, Any], d: date) -> None:
        i = self.item(c["_give"], str(d))
        if c["_mode"] == "tomorrow":
            day, at = date.fromisoformat(c["_to_slot"][0]), c["_to_slot"][1]
            self.place(i, day, at, at + i["end"] - i["start"])
        else:
            self.join(i, self.item(*c["_into"]))
        self.displaced.add(i["id"])

    def stay_up(self, view: dict[str, Any], late: list[dict[str, Any]], d: date) -> None:
        for x in reversed(late):
            self.place(x, d, *x["new"])

    def join(self, i: dict[str, Any], into: dict[str, Any]) -> None:
        n = i["end"] - i["start"]
        self.remember(i["date"], into["date"])
        view = self.preview(into, extendMinutes=n)
        if self.overflow(view) or into["end"] + n > 1440:
            raise Say(f"Adding {n} min to ‘{into['title']}’ ({self.label(into['date'])} {self.span(into)}) would go past your bedtime. I did not merge them.")
        self.update(into, extendMinutes=n)
        self.delete(i)
        self.primary.add(into["id"])
        self.checks.append((into["id"], into["date"], into["start"], into["end"] + n))
        self.cal.forget({i["date"], into["date"]})

    def merge(self, c: dict[str, Any]) -> None:
        said = words.days_in(self.message, self.today)
        into_day = self.say_day(c.get("into_day"), destination=True) or (said[-1] if said else None)
        day = self.say_day(c.get("day")) if c.get("day") else None
        if not day and len(said) > 1 and said[0] != into_day:
            day = said[0]   # "I can't do today's mini, merge it with Sunday's"
        i = self.one(c, day if day != into_day else None, "merge")
        if str(into_day) == i["date"]:
            into_day = None
        hits = [x for x in self.find(c.get("into") or c.get("item"), into_day) if x["id"] != i["id"]]
        if not hits:
            code = words.COURSE.search(i["title"])
            hits = [x for x in self.find(code[0], into_day) if x["id"] != i["id"]] if code and into_day else []
        if len(hits) != 1:
            raise Ask("Which item should it be merged into?" + "".join(f"\n- {self.label(x['date'])} {self.span(x)} {x['title']}" for x in hits))
        self.primary.add(i["id"])
        self.join(i, hits[0])

    def delete(self, i: dict[str, Any], series: bool = False) -> None:
        if i["kind"] == "block":
            view = self.cal.views[i["date"]]
            clean = i["in_calendar"] and view.get("status") == "confirmed" and not view.get("pendingChanges")
            self.post(f"/blocks/{i['id']}/remove", {})
            if clean:
                self.post("/plans/confirm", {"dates": [i["date"]]})
        else:
            self.post(f"/events/{i['id']}/remove", {"scope": "series" if series else "this"})

    def one_name(self, listed: list[dict[str, Any]]) -> bool:
        """The model listed one name on several days, and the owner did not say several: "both", "all", or a plural that is not the name itself ("the STA301 blocks")."""
        names = {str(x.get("item") or "").strip().casefold() for x in listed}
        if len(names) != 1 or words.ALL.search(self.message) or EVERYTHING.search(self.message):
            return False
        own = set(re.findall(r"[a-z]+", names.pop()))
        return not any(w not in own and (w[:-1] in own or w in SEVERAL) for w in re.findall(r"[a-z]+s\b", self.message.casefold()))

    def remove(self, c: dict[str, Any]) -> None:
        if c.get("_ids"):
            targets = [self.item(x, d) for x, d in c["_ids"]]
        else:
            day = self.say_day(c.get("day"))
            series = bool(c.get("series")) and bool(words.SERIES.search(self.message))
            # "both the gym and CSC301 study" names each one; "all of today's study" names none
            named = [x for x in c.get("_multi") or [] if any(words.token_in(t, self.message) for t in words.tokens(x.get("item")) if not words.STUDY.search(t))]
            if c.get("_multi") and not named and words.ALL.search(self.message) and words.STUDY.search(self.message):
                c = {"do": "remove", "all": True, "item": "study"}   # the model listed what "all study" means: code knows
            if c.get("_multi") and not words.days_in(self.message, self.today) and self.one_name(c["_multi"]):
                c = {**c["_multi"][0], "day": None, "pull_up": c.get("pull_up")}      # "take out the job applications", listed for today and tomorrow by the model
            if c.get("_multi"):
                targets = []
                for x in c["_multi"]:
                    named_day = [d for d in words.days_in(x.get("day"), self.today) if d in words.days_in(self.message, self.today)]
                    if not named_day and not words.days_in(self.message, self.today):      # "delete both STA301 blocks": Mon and Wed, looked up by the model (H14, 2026-12-24)
                        named_day = [d for d in words.days_in(x.get("day"), self.today) if self.find(x.get("item"), d)]
                    # "remove the MAT301 review and today's CSC302": today is not the review's day (H4, 2026-12-24); all are asked together
                    hit = self.one({**x, "_listed": True}, named_day[0] if named_day else None, "remove")
                    if hit["id"] not in {t["id"] for t in targets}:
                        targets.append(hit)
            elif c.get("all") and (words.ALL.search(self.message) or EVERYTHING.search(self.message)) and words.tokens(c.get("item")) and not words.days_in(self.message, self.today) \
                    and not words.STUDY.fullmatch(str(c["item"]).strip()):
                # "delete both STA301 homework blocks": no day said, so every one that is coming; asked before it is done (H14, 2026-12-24)
                self.cal.span(self.today, 14)
                targets = [i for n in range(14) for i in self.cal.day(self.today + timedelta(days=n))
                           if self._hit(i, words.tokens(c["item"]), True) and not is_class(i) and (n or i["end"] > self.minute)]
                if not targets:
                    raise Say(f"I could not find ‘{c['item']}’ in the next two weeks.")
            elif c.get("all") and words.ALL.search(self.message):
                rows = [i for i in self.cal.day(day or self.today) if (day and day != self.today) or i["end"] > self.minute]
                if words.STUDY.search(str(c.get("item") or "") + self.message):
                    targets = [i for i in rows if i["category"] == "study"]
                elif words.tokens(c.get("item")):
                    targets = [i for i in rows if self._hit(i, words.tokens(c["item"]), True)]
                else:
                    targets = [i for i in rows if not is_class(i)]
                if not targets:
                    raise Say(f"There is nothing to remove on {self.label(day or self.today)}.")
            else:
                targets = [self.one(c, day, "remove")]
                i = targets[0]
                if not c.get("_id") and not series and not i["series"] and i["date"] != str(self.today) and not words.days_in(self.message, self.today):
                    # the same name on several days and no day said: the owner picks (Q4), never the first one (H14, 2026-12-24)
                    self.cal.span(self.today, 14)
                    same = [x for n in range(14) for x in self.cal.day(self.today + timedelta(days=n)) if x["title"].casefold() == i["title"].casefold() and not x["series"]]
                    if len(same) > 1:
                        raise Ask("Which one should I remove?", [self.option(f"{self.label(x['date'])} {self.span(x)} {x['title']}", {**c, "_id": x["id"], "_day": x["date"]}) for x in same[:6]] + [self.cancel()])
            if series and not targets[0]["series"]:
                series = False
            c = {"do": "remove", "_ids": [[i["id"], i["date"]] for i in targets], "_series": series, "pull_up": c.get("pull_up")}
            if series:
                i = targets[0]
                raise Ask(f"Remove the whole weekly series ‘{i['title']}’ ({date.fromisoformat(i['date']):%A} {self.span(i)})? Past ones go too.",
                          [self.option("Yes, remove the whole series", c, yes=True), self.option("Remove only this one", {**c, "_series": False}, r"only|just|once|this\s+(?:one|time|week)"), self.cancel()])
            if len(targets) > 1:
                rows = "\n".join(f"- {self.label(i['date'])} {self.span(i)} {i['title']}" for i in targets)
                raise Ask(f"Remove these {len(targets)}?\n{rows}", [self.option("Yes, remove them all", c, yes=True), self.cancel()])
            plain_no = any(words.mentions(m[1], targets[0]["title"]) for m in re.finditer(r"\bno\s+(?!longer\b|more\b)(\w+(?:\s+\w+)?)", self.message, re.I))   # "Priya is sick, no lunch"
            if not words.REMOVE.search(self.message) and not plain_no and not (words.INSTEAD.search(self.message) and words.mentions(self.message, targets[0]["title"])):
                i = targets[0]
                raise Ask(f"Remove ‘{i['title']}’ ({self.label(i['date'])} {self.span(i)})?", [self.option("Yes, remove it", c, yes=True), self.cancel()])
        for i in targets:
            self.remember(i["date"])
            self.primary.add(i["id"])
        self.gone = targets[0] if len(targets) == 1 else None
        rows = {d: list(self.cal.day(d)) for d in {i["date"] for i in targets}}
        for i in targets:
            self.delete(i, bool(c.get("_series")))
            if c.get("_series"):
                self.notes.append(f"The whole weekly series ‘{i['title']}’ is gone.")
        self.cal.forget(set(rows))
        if c.get("pull_up") and len(targets) == 1 and words.PULL.search(self.message):
            gone = targets[0]
            cursor, before = gone["start"], gone["end"]
            for i in rows[gone["date"]]:
                if i["start"] < gone["end"] or i["id"] == gone["id"] or is_class(i):
                    continue
                if self.fixed(i) not in (None, "travel") or i["start"] > before + 15:   # only what follows directly
                    break
                before = i["end"]
                self.place(i, date.fromisoformat(i["date"]), cursor, cursor + i["end"] - i["start"])
                cursor += i["end"] - i["start"]

    def travel(self, c: dict[str, Any]) -> None:
        minutes = self.minutes(c.get("minutes"))
        if minutes is None or not c.get("from_place") or not c.get("to_place"):
            raise Ask("From where to where, and how many minutes does it take?")
        body = {"from": c["from_place"], "to": c["to_place"], "minutes": minutes, "apply": True, "days": 30,
                "bothDirections": bool(re.search(r"both|round\s*trip|(?:each|either)\s+way|back\s+and\s+forth", self.message, re.I))}
        look = planner_client._post_bulk(self.client, "/travel", {**body, "dryRun": True})
        view = look.get("applied") or {}
        days = sorted({x["date"] for k in ("changes", "notFitted") for x in view.get(k) or []})
        if not days and look.get("before") == minutes:
            raise Say(f"{look['from']} ↔ {look['to']} is already {minutes} min, and the calendar fits it.")
        self.remember(*days)
        done = self.post("/travel", body, bulk=True)
        self.cal.forget(set(days))
        self.primary |= {x["id"] for x in done.get("affected") or [] if x.get("id")}
        if done.get("before") != minutes:
            self.settings_line = f"Travel time {done['from']} ↔ {done['to']}: {done.get('before')} → {minutes} min (used from now on)"
        for x in view.get("notFitted") or []:
            self.notes.append(f"{self.label(x['date'])} ‘{x['title']}’ stays at {x['start']}–{x['end']}: it would go past your bedtime.")

    settings_line: str | None = None

    def undo(self, _: dict[str, Any], only_displaced: bool = False) -> None:
        state = self.store.read()
        ops = [o for o in state["ops"] if not o.get("undone")]
        op = ops[-1] if ops else None
        named = [o for o in ops if 0 < len(o.get("titles") or []) <= 3 and any(words.mentions(self.message, t) for t in o["titles"])]
        if named and not only_displaced and op not in named:
            op = named[-1]      # "put CSC343 back" after another change is not the last change (H19, 2026-12-24)
        if only_displaced:
            if not op or not op.get("moved"):
                raise Say("Nothing was moved because of an overlap. All is as it was.")
            groups = op["moved"]
        else:
            if not op:
                raise Say("There is nothing to undo.")
            groups = op["groups"]
        self.remember(*op["days"])
        for g in groups:
            out = self.post("/changes/undo", g, bulk=True)
            for x in out.get("skipped") or []:
                self.notes.append(f"I could not undo one part ({x['what']}): it changed again after that.")
        self.cal.forget(set(op["days"]))
        if only_displaced:
            op["moved"] = []
            op["groups"] = [g for g in op["groups"] if g not in groups]
        else:
            op["undone"] = True
        self.store.write(state)
        self.undoing, self.flat = not only_displaced, True
        self.last_change = max((x["id"] for x in planner_client._get(self.client, "/changes?limit=1")["changes"]), default=0)
        if op.get("settings") and not only_displaced:
            self.settings_line = "The travel time is back to what it was."
        if op.get("series") and not only_displaced:
            self.series_line = op["series"].replace("＋ ", "－ Removed: ")

    undoing = False
    question: Exception = Ask("What should I change?")
    flat = False      # an undo: every line is what the owner asked for

    # -- one call --

    def execute(self, commands: list[dict[str, Any]]) -> dict[str, Any]:
        """Runs the commands. Returns {"state": done|asked|nothing|failed, "answer": text}."""
        question, trouble, state = None, "", "nothing"
        for n, c in enumerate(commands):
            if n and c["do"] == "move" and c.get("item") and not c.get("_id") and not words.mentions(self.message, c["item"]) and not EVERYTHING.search(self.message):
                continue   # an item that only follows, listed by the model: code has moved it already
            try:
                if c.get("_said"):
                    self.add_said(c)
                elif c["do"] == "_question":
                    raise self.question
                elif c["do"] == "undo":
                    self.undo(c)
                elif c["do"] == "keep_both":
                    self.undo(c, only_displaced=True)
                else:
                    getattr(self, c["do"])(c)
            except Ask as q:
                question = (q, commands[n + 1:])
                break
            except Say as s:
                self.notes.append(str(s))
            except CliError as err:
                logger.warning("schedule %s failed: %s", c["do"], err.code)
                trouble = "The calendar service did not accept this change: " + self.plain(err)
                break
        if not question and not trouble:
            try:
                self.place_rest()
            except CliError as err:
                trouble = "I could not put the rest of the study time back in: " + self.plain(err)
        lines = self.difference()
        if self.wrote and not lines and not trouble and not self.notes and not question:
            trouble = "I read the calendar again and nothing has changed."
        wrong = self.verify() if lines else []
        parts = []
        if lines:
            state = "done"
            parts.append(("Undone:\n" if self.undoing and len(commands) == 1 else "Done:\n") + "\n".join(lines))
        if wrong:
            parts.append("⚠ I read the calendar again and it is not as it should be: " + "; ".join(wrong))
        parts += self.many_notes() + self.notes
        if trouble:
            state = "failed"
            parts.append(("⚠ Only this much worked. " if lines else "⚠ I could not change anything. ") + trouble)
        saved = self.save_op(commands, state) if self.wrote else None
        if question:
            q, rest = question
            text = q.text + "".join(f"\n{k}) {o['label']}" for k, o in enumerate(q.options, 1))
            parts.append(text)
            state = "asked"
            kept = self.store.read()
            kept["pending"] = {"at": self.now.isoformat(), "owner": self.message, "text": text, "options": q.options, "rest": rest}
            self.store.write(kept)
        elif lines and not self.undoing:
            parts.append("To take it back, say “undo”.")
        answer = "\n\n".join(parts) if parts else "There is nothing to change."
        self.store.log({"at": self.now.isoformat(), "owner": self.typed, "commands": commands, "state": state, "answer": answer, "op": saved})
        return {"state": state, "answer": answer, "changed": len(lines)}

    @staticmethod
    def plain(err: CliError) -> str:
        return {"past_time": "that time has already passed.", "not_found": "that item is not in the calendar."}.get(err.code, err.message[:200])

    def difference(self) -> list[str]:
        """What really changed, from the calendar as it is now."""
        if not self.wrote:
            return []
        self.cal.forget(set(self.touched))
        now = {i["id"]: i for d in sorted(self.touched) for i in self.cal.day(d)}
        head, moved = [], []
        side: list[tuple[str, int, str]] = []     # (day, minutes later, text)
        if self.settings_line:
            head.append(self.settings_line)
        if self.series_line:
            head.append(self.series_line)
        was = dict(self.before)
        # an item put back after a removal has a new id: same title and time is the same item
        rows: list[tuple[str, dict[str, Any] | None, dict[str, Any] | None]] = []
        for key in {**was, **now}:
            a, b = was.get(key), now.get(key)
            if a and b and (a["date"], a["start"], a["end"], a["title"]) == (b["date"], b["start"], b["end"], b["title"]):
                continue
            if self.series_line and (b or a)["series"] and not (a and b):   # type: ignore[index]
                continue
            rows.append((key, a, b))
        new = [b for _, a, b in rows if b and not a and b["id"] in self.primary]
        listed = {b["id"] for b in new} if len(new) >= 4 else set()     # a whole week: one heading per day
        for d in sorted({b["date"] for b in new}) if listed else []:
            head += [f"{self.label(d)}"] + [f"＋ {self.span(b)} {b['title']}" for b in sorted(new, key=lambda b: b["start"]) if b["date"] == d]
        rows = [r for r in rows if r[0] not in listed]
        for key, a, b in sorted(rows, key=lambda r: ((r[2] or r[1])["date"], (r[2] or r[1])["start"])):  # type: ignore[index]
            x = b or a
            if a and b:
                day = self.label(b["date"])
                same = a["date"] == b["date"]
                text = f"- {b['title']}: {day} {self.span(a)} → {self.span(b)}" if same else f"- {b['title']}: {self.label(a['date'])} {self.span(a)} → {day} {self.span(b)}"
            elif b:
                text = f"＋ {b['title']}: {self.label(b['date'])} {self.span(b)}"
            else:
                text = f"－ Removed: {x['title']} ({self.label(x['date'])} {self.span(x)})"  # type: ignore[index]
            if a and b and key not in self.primary | self.displaced and not self.flat and a["date"] == b["date"]:
                side.append((b["date"], b["start"] - a["start"], f"{self.span(b)} {re.sub(r' *[(][^()]*[)] *$', '', b['title'])}"))
            else:
                (moved if key in self.displaced and not self.flat else head).append(text)
        same = [i for i, _, _, _ in self.checks if i in self.primary and i in now and i not in {k for k, _, _ in rows} | listed]
        head += [f"- {now[i]['title']}: {self.label(now[i]['date'])} {self.span(now[i])} (unchanged)" for i in dict.fromkeys(same)] if rows else []
        out = head + (["Moved because of an overlap:"] + moved if moved else [])
        for d, by in dict.fromkeys((d, by) for d, by, _ in side):
            how = f"{abs(by)} min {'later' if by > 0 else 'earlier'}" if by else "new length"
            out += [f"Moved along ({self.label(d)}, {how}):"] + [f"- {t}" for dd, b2, t in side if (dd, b2) == (d, by)]
        return out

    def verify(self) -> list[str]:
        out = []
        for item_id, d, start, end in self.checks:
            got = next((i for i in self.cal.day(d) if i["id"] == item_id), None)
            if not got or (got["start"], got["end"]) != (start, end):
                out.append(f"{self.label(d)} should be {hhmm(start)}–{hhmm(end)}, but it is " + (self.span(got) if got else "missing"))
        return out

    def titles(self) -> list[str]:
        """The names of the items this run was about."""
        now = {i["id"]: i["title"] for d in self.touched for i in self.cal.day(d)}
        return sorted({now.get(x) or self.before.get(x, {}).get("title") or "" for x in self.primary} - {""})

    def save_op(self, commands: list[dict[str, Any]], state: str) -> dict[str, Any] | None:
        """The planner's own change records of this run, newest first: what an undo takes back."""
        rows = [r for r in planner_client._get(self.client, "/changes?limit=200")["changes"]
                if r["id"] > self.last_change and r["actor"] == "hermes" and r["entity"] in ("event", "block", "settings")
                and r["action"] in ("create", "update", "remove", "restore")]
        if not rows:
            return None
        groups, moved, seen = [], [], set()
        for r in sorted(rows, key=lambda r: -r["id"]):
            batch = (r.get("detail") or {}).get("batch")
            g = {"batch": batch} if isinstance(batch, str) else {"changeId": r["id"]}
            if str(g) in seen:
                continue
            seen.add(str(g))
            groups.append(g)
            if r["entityId"] in self.displaced:
                moved.append(g)
        op = {"at": self.now.isoformat(), "do": [c["do"] for c in commands], "groups": groups, "moved": moved, "days": sorted(self.touched),
              "primary": sorted(self.primary), "titles": self.titles(), "settings": any(r["entity"] == "settings" for r in rows), "series": self.series_line}
        kept = self.store.read()
        kept["ops"] = kept["ops"] + [op]
        kept["pending"] = None
        self.store.write(kept)
        return op


# ---- the owner's answer to an open question -------------------------------------------------------------------

def next_turn(store: Store) -> None:
    """A question is answered by the owner's next message only: later a "yes" may be about something else."""
    state = store.read()
    if state.get("pending"):
        state["pending"] = None if state["pending"].get("seen") else {**state["pending"], "seen": True}
        store.write(state)


def by_code(client: Any, message: str, now: datetime | None = None, store: Store | None = None) -> str | None:
    """Messages that need no model: the answer to the open question, "undo", "keep both"."""
    store, now = store or STORE, now or local_now()
    typed, message = message, words.read(message)
    pending = open_question(store, now)
    hit = read_answer(pending, message) if pending else None
    if hit and not words.is_question(message) and not (words.harness.times_in(message) or words.harness.minutes_in(message)) and len(message) <= 60:
        return handle(client, {"commands": [{"do": "answer"}]}, typed, [], now, store).get("answer")
    ops = [o for o in store.read()["ops"] if not o.get("undone")]
    fresh = ops and now - datetime.fromisoformat(ops[-1]["at"]) < timedelta(hours=6)
    if fresh and (words.ONLY_UNDO.match(message) or (ops[-1].get("moved") and words.ONLY_BOTH.match(message))):
        do = "undo" if words.ONLY_UNDO.match(message) else "keep_both"
        return handle(client, {"commands": [{"do": do}]}, typed, [], now, store).get("answer")
    run = Run(client, message, [], now, store)
    run.typed = typed
    trip = new_travel_time(run)
    if trip:
        return handle(client, {"commands": [trip]}, typed, [], now, store).get("answer")
    return not_done(run) or still_there(run)


_NOT_DONE = re.compile(r"\b(?:did ?n[o']?t|could ?n[o']?t|never)\s+(?:\w+\s+){0,2}?(?:do|finish|go|make|manage|get\s+to)\b|\bskipped\b|\bmissed\b", re.I)
_MORE = re.compile(r"\b(?:move|push|resched\w*|tomorrow|add|put|again|instead|merge|cancel\w*|to)\b(?!\s+(?:do|go|finish)\b)", re.I)


def not_done(run: Run) -> str | None:
    """"didn't do LeetCode today, too tired": a report on one planned item that has begun. Code files it, with the owner's
    words as the reason (a model wrote it into the knowledge store instead, 2026-12-23)."""
    text = run.message
    if len(text) > 80 or not _NOT_DONE.search(text) or words.is_question(text) or _MORE.search(text) or words.REMOVE.search(text) or words.direction(text):
        return None
    said = words.days_in(text, run.today)
    day = said[0] if said else run.today
    if len(said) > 1 or day > run.today:
        return None
    hits = [i for i in run.cal.day(day) if words.mentions(text, i["title"]) and (day < run.today or i["start"] <= run.minute)]
    if len(hits) != 1:
        return None
    i = hits[0]
    r = planner_client._post(run.client, "/reports", {"blockId" if i["kind"] == "block" else "eventId": i["id"], "status": "skipped", "note": run.typed})["report"]
    answer = (f"Noted: {i['title']} ({run.label(i['date'])} {run.span(i)}) · not done\nReason: “{r.get('note') or run.typed}”\n\n"
              "The calendar is unchanged. Tell me if you want it on another day.")
    run.store.log({"at": run.now.isoformat(), "owner": text, "state": "reported", "answer": answer, "report": r["id"]})
    return answer


_REMOVED = re.compile(r"\b(?:delet|remov|cancel)\w*|\bgone\b|\btak(?:e|en)\s+(?:off|out)\b", re.I)


def still_there(run: Run) -> str | None:
    """"did you remove today's job search?": the calendar answers, when the item is there."""
    text = run.message
    if len(text) > 60 or not words.is_question(text) or not _REMOVED.search(text):
        return None
    day = (words.days_in(text, run.today) or [run.today])[0]
    hits = [i for i in run.cal.day(day) if words.mentions(text, i["title"])]
    if len(hits) != 1:
        return None
    answer = f"No, it is still in the calendar: {hits[0]['title']} ({run.label(day)} {run.span(hits[0])})"
    run.store.log({"at": run.now.isoformat(), "owner": text, "state": "answered", "answer": answer})
    return answer


def open_question(store: Store, now: datetime) -> dict[str, Any] | None:
    p = store.read().get("pending")
    if not p or now - datetime.fromisoformat(p["at"]) > timedelta(hours=PENDING_HOURS):
        return None
    return p


def read_answer(pending: dict[str, Any], message: str) -> dict[str, Any] | None:
    """The option the owner's message means, read by code. None: it is not (clearly) an answer."""
    options = pending["options"]
    if not options:
        return None
    n = words.number_in(message)
    if n:
        return options[n - 1] if n <= len(options) else None
    hits = [o for o in options if o.get("keys") and re.search(o["keys"], message, re.I)]
    if len(hits) >= 1:
        return hits[0]
    if words.NO.search(message):
        return next((o for o in options if o["run"] is None), None)
    yes = [o for o in options if o.get("yes")]
    if yes and (words.YES.search(message)):
        return yes[0]
    # "which of these?": the owner names one (its time or a word only it has)
    times = words.harness.times_in(message)
    named = [o for o in options if o["run"] and (any(t in o["label"] for t in times) or any(len(w) > 1 and words.token_in(w, o["label"]) for w in words.tokens(message)))]
    return named[0] if len(named) == 1 else None


# ---- the tool ---------------------------------------------------------------------------------------------------

DONE_NOTE = ("Code shows `answer` to the owner exactly as it is; your own text is not shown. Do not call this tool again for this "
             "message. Reply with just: OK. (Only if the owner also asked something else, answer that part in one line.)")
QUESTION_NOTE = "The owner only asked a question. Nothing is changed. Answer it in English from the calendar note or with do=show."


# "BIO130 14:00–16:00": the model copies the time next to the name from the calendar note (H27, 2026-12-24)
_ITEM_SPAN = re.compile(r"[\s,·(@]*\b\d{1,2}:\d{2}\s*[–—~-]\s*\d{1,2}:\d{2}\b[\s,·):]*")


def _clean(commands: Any) -> list[dict[str, Any]]:
    if isinstance(commands, dict):
        commands = [commands]
    if not isinstance(commands, list) or not commands:
        raise CliError("usage_error", "commands must be a list of 1-40 objects with do")
    out = []
    allowed = SCHEMA["parameters"]["properties"]["commands"]["items"]["properties"]
    for c in commands[:40]:
        if not isinstance(c, dict) or c.get("do") not in DO:
            raise CliError("usage_error", f"do must be one of {', '.join(DO)}")
        # names starting with "_" are code's own: the model cannot give them
        c = {k: v for k, v in c.items() if k in allowed and v not in (None, "", [], False)}
        for key in ("item", "into"):   # only the name finds an item; which of two is meant comes from the owner's words, else it is asked
            if isinstance(c.get(key), str):
                c[key] = _ITEM_SPAN.sub(" ", c[key]).strip() or c[key]
        out.append(c)
    removes = [c for c in out if c["do"] == "remove"]
    if len(removes) > 1:   # Q4: several removals are one question
        first = out.index(removes[0])
        out = [c for c in out if c["do"] != "remove"]
        out.insert(first, {"do": "remove", "_multi": removes})
    return out


_MEALS = ((re.compile(r"\bbreakfast\b", re.I), 8 * 60), (re.compile(r"\b(?:lunch|brunch)\b", re.I), 12 * 60 + 30), (re.compile(r"\b(?:dinner|supper)\b", re.I), 18 * 60 + 30))


def meal_time(title: str) -> int | None:
    """Lunch without a time goes near noon, not into the first free slot of the morning (H7, 2026-12-24)."""
    return next((at for p, at in _MEALS if p.search(title)), None)


def fill_time(commands: list[dict[str, Any]], message: str) -> list[dict[str, Any]]:
    """"move it to Thursday at 10" came with start "Thursday": what is no time is dropped, and the one time the owner
    wrote is used (H7, 2026-12-24)."""
    for c in commands:
        if c.get("start") and not re.fullmatch(r"\d\d:\d\d|now|next", str(c["start"]).strip().casefold()):
            c.pop("start")
    if len(commands) != 1 or commands[0]["do"] not in ("add", "move"):
        return commands
    c, spans = commands[0], words.clock_spans(message)
    if len(spans) != 1 or any(c.get(k) for k in ("start", "end", "after", "by_minutes", "longer_by", "said", "repeat_days")):
        return commands
    if re.search(r"\b(?:by|until|till|before|after)\s*$|\bfrom\s*$", message[:spans[0][0]], re.I):
        return commands
    if re.search(ENDS.pattern + r"\s*(?:at|by|around|about)?\s*$", message[:spans[0][0]], re.I):
        return commands   # "choir ends at 8:30" became a choir that starts at 8:30 in the morning (2026-12-24)
    got = [t for t in sorted(spans[0][2]) if "08:00" <= t < "20:00"] or sorted(spans[0][2])
    return [{**c, "start": got[0]}] if len(got) == 1 else commands


def new_or_moved(run: Run, commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """"gym 7pm" while a gym is already planned: a new one or a new time? The model put a second one on a day nobody
    named (H13, 2026-12-24). The owner decides."""
    text = run.message
    if len(commands) != 1 or commands[0]["do"] != "add" or commands[0].get("_new") or _NEW.search(text) or words.days_in(text, run.today) or words.repeats(text):
        return commands
    c, name = commands[0], set(words.tokens(commands[0].get("title")))
    if not name or not words.harness.times_in(text) or c.get("start") not in words.harness.times_in(text):
        return commands
    run.cal.span(run.today, 8)
    same = [i for n in range(8) for i in run.cal.day(run.today + timedelta(days=n)) if set(words.tokens(i["title"])) == name and not is_class(i) and (n or i["end"] > run.minute)]
    if len(same) != 1:
        return commands
    i, day = same[0], (words.days_in(c.get("day"), run.today) or [run.today])[0]
    raise Ask(f"‘{i['title']}’ is already planned: {run.label(i['date'])} {run.span(i)}. What do you mean?",
              [run.option(f"Move it to {c['start']}", {"do": "move", "_id": i["id"], "_day": i["date"], "item": i["title"], "start": c["start"]}, r"move|change|that one|instead"),
               run.option(f"Add another one: {run.label(day)} {c['start']}", {**c, "_new": True, "_to": str(day)}, r"add|another|new|both"), run.cancel()])


def right_verb(commands: list[dict[str, Any]], message: str, today: date) -> list[dict[str, Any]]:
    """The owner's verb wins over the model's command ("take the job search off" came as move -120)."""
    if any(c["do"] == "add" for c in commands) and not words.REMOVE.search(message):
        def swapped(c: dict[str, Any]) -> bool:   # "a call instead of the gym": the owner named what goes
            return bool(words.INSTEAD.search(message)) and all(words.mentions(message, str(x.get("item") or "")) for x in c.get("_multi") or [c])
        commands = [c for c in commands if c["do"] != "remove" or swapped(c)]   # what a new item overlaps is moved by code, never removed
    if [c["do"] for c in commands] == ["remove", "add"] and "_multi" not in commands[0]:
        gone, new = commands
        a, b = set(words.tokens(gone.get("item"))), set(words.tokens(new.get("title")))
        if a and b and (a <= b or b <= a) and not gone.get("all") and not gone.get("series") and (new.get("start") or new.get("day")):
            # taken away and put in again is a move: the item keeps its length ("I can't do Friday's gym, move it to Saturday at 10")
            return [{"do": "move", "item": gone["item"], **({"day": gone["day"]} if gone.get("day") else {}),
                     **({"to_day": new["day"]} if new.get("day") else {}), **{k: new[k] for k in ("start", "end", "minutes", "after") if new.get(k)}}]
    merged = [set(words.tokens(c.get("item"))) for c in commands if c["do"] == "merge"]
    if merged:   # merging takes the item away itself; removed first, another day's item of the same name was merged (W5, 2026-12-23)
        def doubled(c: dict[str, Any]) -> bool:
            mine = set(words.tokens(c.get("item")))
            return bool(mine) and any(mine <= m or m <= mine for m in merged if m)
        out = []
        for c in commands:
            if c["do"] == "remove" and "_multi" in c:
                left = [x for x in c["_multi"] if not doubled(x)]
                c = {**c, "_multi": left} if left else None
            elif c["do"] == "remove" and doubled(c):
                c = None
            out += [c] if c else []
        commands = out
    if len(commands) != 1:
        return commands
    c, amount = commands[0], words.harness.minutes_in(message)
    moved = words.direction(message) or amount or words.harness.times_in(message) or words.names_destination_day(message)
    # "Sarah can't make it Wednesday, how about Friday same time" names where it goes: never a removal (H6, 2026-12-24)
    moved = moved or len(words.days_in(message, today)) > 1 or re.search(r"\b(?:how|what)\s+about\b|\binstead\b|\bsame\s+time\b", message, re.I)
    if c["do"] == "move" and words.REMOVE.search(message) and not moved and not re.search(r"\bmove\b|\breschedul|\bshift\b", message, re.I):
        return [{"do": "remove", **{k: v for k, v in c.items() if k in ("item", "day")}}]
    if c["do"] == "remove" and not words.REMOVE.search(message) and words.direction(message) and len(amount) == 1:
        return [{"do": "move", "by_minutes": words.direction(message) * next(iter(amount)), **{k: v for k, v in c.items() if k in ("item", "day")}}]
    return commands


SEVERAL = {"blocks", "sessions", "events", "items", "entries", "ones", "times", "days"}
EVERYTHING = re.compile(r"\beverything\b|\ball\b|\bboth\b", re.I)      # "shift everything on Wednesday one hour later" names none (H14, 2026-12-24)
ENDS = re.compile(r"\b(?:ends?|ending|finish(?:es|ing)?|wraps?\s+up|is\s+over)\b", re.I)
STARTS = re.compile(r"\b(?:starts?|starting|begins?)\b", re.I)
STILL_ENDS = re.compile(r"\bstill\s+(?:ends?|finish(?:es)?|is\s+over|goes\s+(?:to|until))\b|\b(?:ends?|ending|finish(?:es|ing)?)\s+at\s+the\s+same\s+time\b|\bsame\s+(?:end|finish)|\bend(?:\s+time)?\s+stays\b", re.I)
TAKES = re.compile(r"\btakes?\b|\btook\b|\bis\s+(?:now\s+)?(?:actually\s+)?\d+\s*min", re.I)
SHORTER = re.compile(r"\bshorter\b|\bshorten|\bcut\b|\btrim\b|\breduce|\bless\b", re.I)
LONGER = re.compile(r"\blonger\b|\bextend|\bmore\b", re.I)
LASTS = re.compile(r"\b(?:takes?|taking|lasts?|be|is)\b", re.I)
MORE = re.compile(r"\bmore\b|\blonger\b|\bextra\b|\banother\b|\badditional|\bover\b|\bshorter\b|\bless\b", re.I)
TO_LENGTH = re.compile(r"\bto\s+(?:just\s+|only\s+)?\d+(?:\.5)?\s*(?:hours?|hrs?|h|minutes?|mins?|m)\b", re.I)
_FROM = re.compile(r"\s*(?:→|->|to\b)", re.I)


def trip_in(run: Run) -> dict[str, Any] | None:
    """"from Northgate to Lakeside takes 50 minutes, not 40" and "home from Lakeside takes 45 minutes": a new travel time between two places of the settings."""
    text = run.message
    minutes = words.pick_minutes(None, text, [])
    if minutes is None or not TAKES.search(text) or re.search(r"\blonger\b|\bmore\b", text, re.I) or words.is_question(text):
        return None
    for t in run.cal.settings().get("travel") or []:
        for a, b in ((t["from"], t["to"]), (t["to"], t["from"])):
            at = words.place_in(a, text)
            if at < 0:
                continue
            first = any(_FROM.match(text, at + n) for n in range(1, len(a) + 1)) and words.place_in(b, text, at + 1) > at
            if first or (re.search(r"\bfrom\s+(?:the\s+)?$", text[:at], re.I) and words.place_in(b, text) >= 0):
                return {"do": "travel", "from_place": a, "to_place": b, "minutes": minutes}
    return None


def trip_time(run: Run, commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Whatever the model made of a new travel time (six moves of 10 minutes, 2026-12-23), it is one."""
    if any(c["do"] not in ("move", "travel") for c in commands):
        return commands
    trip = trip_in(run)
    return [trip] if trip else commands


_FROM_NOW = re.compile(r"from now on|\badjust\b|\bupdate\b|\bnow\s+(?:takes|\d)|\bis\s+now\b|\bnot\s+\d+|\bfix\b|\bset\b|\bchange\b", re.I)


def new_travel_time(run: Run) -> dict[str, Any] | None:
    """The whole message is a new travel time to plan with: no model needed (one put it in the knowledge store only,
    and said the calendar would follow, 2026-12-23). "it took 50 minutes" alone is what happened once, not a setting."""
    text = run.message
    if len(text) > 100 or not _FROM_NOW.search(text) or words.REMOVE.search(text) or words.direction(text) or words.harness.times_in(text):
        return None
    return trip_in(run)


def from_now(run: Run, commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """"from now 1 hour of CSC301 A3, then 30 minutes on the resume": new items in a row. The model made one of them a move of the
    running CSC301 item (2026-12-23); then the owner's own words are used."""
    parts = words.segments(run.message)
    if not 1 <= len(parts) <= 3:
        return commands
    if len(commands) == len(parts) and all(c["do"] == "add" for c in commands):
        # the model's titles, the owner's lengths and order (it sent only an end time for "30 minutes", 2026-12-23)
        lengths = [words.harness.minutes_in(length) for length, _ in parts]
        return [{**{k: v for k, v in c.items() if k not in ("end", "after")}, "start": "next" if n else "now", "minutes": next(iter(m))}
                for n, (c, m) in enumerate(zip(commands, lengths))] if all(len(m) == 1 for m in lengths) else commands
    today = [i for i in run.cal.day(run.today) if i["end"] > run.minute]
    out = []
    for n, (length, title) in enumerate(parts):
        minutes = words.harness.minutes_in(length)
        if len(minutes) != 1 or not words.tokens(title) or len(title) > 60 or any(run._hit(i, words.tokens(title), True) for i in today):
            return commands      # not clear, or an item that is planned today already
        out.append({"do": "add", "title": title, "category": "study" if words.COURSE.search(title) else "task",
                    "start": "next" if n else "now", "minutes": next(iter(minutes))})
    return out


_CHANGE = re.compile(r"\b(?:can\s+only|only\s+works|make|change|move|switch|reschedule|set|instead|now|still|will\s+be)\b", re.I)
_NEW = re.compile(r"\b(?:add|another|also|new|second|extra|put|plus)\b", re.I)


def changed_item(run: Run, commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """"make Wednesday's STA301 1pm instead" came as a new STA301 (and the whole week again): it is a move of the one there
    is (H3, 2026-12-24)."""
    text = run.message
    if len(commands) == 1 and commands[0]["do"] == "add" and MORE.search(text) and not words.harness.times_in(text):
        # "study CSC303 for one more hour" came as a second CSC303 after the first: it takes longer (H10, 2026-12-24)
        c, amount = commands[0], words.harness.minutes_in(text)
        a, b = set(words.tokens(c.get("title"))), set(words.tokens(c.get("after")))
        if a and b and (a <= b or b <= a) and len(amount) == 1:
            return [{"do": "move", "item": c["after"], "longer_by": next(iter(amount)), **({"day": c["day"]} if c.get("day") else {})}]
    if not _CHANGE.search(text) or _NEW.search(text) or any(c["do"] != "add" for c in commands):
        return commands
    mine = [c for c in commands if words.mentions(text, str(c.get("title") or ""))]
    said = words.days_in(text, run.today)
    times = words.harness.times_in(text)
    mine = [c for c in mine if c.get("start") in times] or mine[:1]
    if len(mine) != 1 or len(said) > 1:
        return commands
    c = mine[0]
    hits = run.find(c["title"], said[0] if said else None)
    if not hits and said and said[0] >= run.today:      # "the TA can only meet on Tuesday at 2pm": it stands on another day (H14, 2026-12-24)
        run.cal.span(run.today, 14)
        name = set(words.tokens(c["title"]))
        there = [i for n in range(14) for i in run.cal.day(run.today + timedelta(days=n)) if words.tokens(i["title"]) and set(words.tokens(i["title"])) <= name and not is_class(i) and not i["series"]]
        if len(there) == 1:
            i = there[0]
            return [{"do": "move", "item": i["title"], "_id": i["id"], "_day": i["date"], "_to": str(said[0]), **{k: c[k] for k in ("start", "end", "minutes") if c.get(k)}}]
    if len(hits) != 1:
        return commands
    return [{"do": "move", "item": hits[0]["title"], "day": hits[0]["date"], "_id": hits[0]["id"], "_day": hits[0]["date"], **{k: c[k] for k in ("start", "end", "minutes") if c.get(k)}}]


def several(run: Run, commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Several new items in one message ("Mon: 10-12 study, 2pm gym / Tue: …"): each is read from its own piece of the
    owner's text, on the days that piece is about. A time of the text that no item took is named in the answer."""
    adds = [c for c in commands if c["do"] == "add"]
    text = words.clocks(run.message)
    groups = words.day_groups(text, run.today)
    weekly = words.repeats(text) and not (groups and words.bounded(text))   # "every day next week" is seven days
    if (weekly and len(adds) == 1) or not adds or any(c.get("start") in ("now", "next") for c in adds) or words.segments(run.message):
        return commands
    if len(adds) == 1 and not any(len(g[2]) > 1 for g in groups):
        return commands
    parts, used, out, spans = words.pieces(text), [], [], words.clock_spans(text)
    copied = [(str(c.get("title") or "").lower(), p) for c in adds for p in words.quoted(words.clocks(words.digits(str(c.get("said") or ""))).strip(" ,.\n"), text)]
    outside = text        # "from Jan 11 to Apr 9: …" before the items holds for all of them
    for c in adds:
        for s, e in words.quoted(words.clocks(words.digits(str(c.get("said") or ""))).strip(" ,.\n"), text)[:1]:
            outside = outside[:s] + " " * (e - s) + outside[e:]
    shared = " ".join(outside.split()) if weekly and (words.series_dates(outside, run.today) or words.repeats(outside)) else ""
    taken: set[int] = set()
    for c in commands:
        if c["do"] != "add":
            out.append(c)
            continue
        wanted = [d for g in words.day_groups(str(c.get("day") or ""), run.today) for d in g[2]] or words.days_in(c.get("day"), run.today)
        if len(words.days_in(c.get("day"), run.today)) == 1:      # "Monday, Jan 4" is one day (H22, 2026-12-24)
            wanted = words.days_in(c.get("day"), run.today)
        found = words.quoted(words.clocks(words.digits(str(c.get("said") or ""))).strip(" ,.\n"), text)
        if not found:     # no words copied, or changed ones: the piece that has the title
            name = words.tokens(c.get("title"))
            found = [p for p in parts if name and all(words.token_in(t, text[p[0]:p[1]]) for t in name)]
        if not found:
            run.left_out.append(f"‘{c.get('title') or c.get('said')}’: I could not find it in your message")
            continue
        fresh = [p for p in found if (p, c.get("title")) not in used] or found
        span = next((p for p in fresh if set(words.days_of(text, p, groups, wanted)) & set(wanted)), fresh[0])
        used.append((span, c.get("title")))
        span = own_part(text, span, str(c.get("title") or "").lower(), copied)
        own = f"{shared} {text[span[0]:span[1]]}".strip()
        if weekly and words.repeats(own) and not words.bounded(own) and (words.weekdays_in(own) or c.get("repeat_days")):
            # each item repeats or not by its own words: one "every" made the whole message a repeat (G12, 2026-12-24)
            taken |= {n for n, (s, e, _) in enumerate(spans) if span[0] <= s < span[1]}
            out.append({**{k: v for k, v in c.items() if k not in ("said",)}, "_said": own, "_weekly": True})
            continue
        if c.get("start") and not words.clock_spans(text[span[0]:span[1]]):
            # copied with a small change around the time ("from 5-9pm" for "5-9pm", H16, 2026-12-24): the whole piece it stands in
            whole = next((p for p in parts if p[0] <= span[0] < p[1] and any(p[0] <= s < p[1] and n not in taken and c["start"] in got for n, (s, _, got) in enumerate(spans))), None)
            span = (span[0], max(span[1], whole[1])) if whole else span
        days = words.days_of(text, span, groups, wanted)
        if not days:
            run.left_out.append(f"‘{c.get('title')}’: which day?")
            continue
        piece = text[span[0]:span[1]]
        if words.REST.search(piece) and not words.clock_spans(piece) and not words.harness.minutes_in(piece):
            run.notes.append(f"I kept {', '.join(run.label(d) for d in days)} free.")   # "Sunday is my day off" is no item
            continue
        for s, e, _ in groups:
            s, e = max(s, span[0]), min(e, span[1])
            if s < e:
                piece = piece[:s - span[0]] + " " * (e - s) + piece[e - span[0]:]
        piece = re.sub(r"^[\s:]+", "", piece)      # "Today: 11-12:30" became "28 : 11" beside the date (H42, 2026-12-24)
        mine = [n for n, (s, e, _) in enumerate(spans) if span[0] <= s < span[1]]
        if len(mine) > 2:   # a whole line copied for one item: only the times the model chose belong to it
            want = [str(c.get(k)) for k in ("start", "end") if c.get(k)]
            mine = [n for w in want for n in [next((n for n in mine if n not in taken and w in spans[n][2]), None)] if n is not None]
        taken |= set(mine)
        for d in days:
            row = {k: v for k, v in c.items() if k not in ("repeat_days", "said", "day")}
            row |= {"_said": f"{d} {' '.join(piece.split())}", "_to": str(d)}
            same = lambda x: (x.get("_to"), x.get("title"), x.get("start")) == (row["_to"], row.get("title"), row.get("start"))  # noqa: E731
            if not any(same(x) and (x.get("start") or x.get("_said") == row["_said"]) for x in out):
                out.append(row)
            elif c.get("day") and d not in wanted:      # never dropped in silence (H22, 2026-12-24)
                run.left_out.append(f"‘{' '.join(piece.split())}’")
    if all(c["do"] == "add" for c in commands):
        lost = [p for p in parts if any(n not in taken and p[0] <= s < p[1] for n, (s, _, _) in enumerate(spans))]
        run.left_out += [f"‘{text[s:e].strip(' ,.')}’" for s, e in lost]
    timed = lambda c: bool(words.clock_spans(c.get("_said") or ""))  # noqa: E731 - free time is looked for last
    return [c for c in out if c["do"] != "add"] + sorted([c for c in out if c["do"] == "add"], key=lambda c: (not timed(c), c.get("_to") or ""))


def own_part(text: str, span: tuple[int, int], title: str, copied: list[tuple[str, tuple[int, int]]]) -> tuple[int, int]:
    """The words of this item alone. For the second item of a line the model copied the first one too ("Mon: 10-12
    study, 2-3:30 gym" for the gym), and the gym got the name and the length of the study (G1, 2026-12-24)."""
    timed = lambda s, e: bool(words.clock_spans(text[s:e]) or words.harness.minutes_in(text[s:e]))  # noqa: E731
    for _ in copied:
        for other, (s, e) in copied:
            if other == title or not (span[0] <= s and e <= span[1]) or (s, e) == span or not timed(s, e):
                continue
            rest = (e, span[1]) if s == span[0] else (span[0], s) if e == span[1] else None
            if rest and timed(*rest):
                lead = re.match(r"[\s,;.&+]*(?:(?:and|then)\b\s*)*", text[rest[0]:rest[1]]).end()
                span = (rest[0] + lead, rest[0] + len(text[rest[0]:rest[1]].rstrip(" ,;\n")))
                break
        else:
            break
    return span


def owner_gave_times(message: str) -> bool:
    return len(words.clock_spans(words.read(message))) >= 2


def is_write(args: Any) -> bool:
    commands = args.get("commands") if isinstance(args, dict) else None
    commands = [commands] if isinstance(commands, dict) else commands
    return not isinstance(commands, list) or any(not isinstance(c, dict) or c.get("do") not in READS for c in commands)


def show(run: Run, commands: list[dict[str, Any]]) -> dict[str, Any]:
    days = []
    for c in commands:
        if c["do"] == "show":
            days += words.days_in(c.get("day"), run.today) or ([] if c.get("day") else [run.today])
    if not days or any(re.search(r"week", str(c.get("day") or ""), re.I) and not words.days_in(c.get("day"), run.today) for c in commands):
        first = words.monday(run.today) + timedelta(days=7) if re.search(r"next\s+week", run.message + str(commands), re.I) else run.today
        days += [first + timedelta(days=n) for n in range(7)]
    text = "\n\n".join(day_text(run, d) for d in sorted(set(days))[:14])
    return {"ok": True, "state": "shown", "calendar": text, "note": "Answer the owner from this, in English."}


def day_text(run: Run, d: date) -> str:
    rows = run.cal.day(d)
    marks = [e["title"] for e in run.cal.views[str(d)].get("events") or [] if e.get("allDay")]
    out = [f"{run.label(d)}" + (f" [all day: {', '.join(marks)}]" if marks else "")]
    for i in rows:
        when = " (over)" if d == run.today and i["end"] <= run.minute else " (now)" if d == run.today and i["start"] <= run.minute < i["end"] else ""
        out.append(f"{run.span(i)} {i['title']}{when}")
    return "\n".join(out if rows else out + ["(nothing with a time)"])


def handle(client: Any, args: dict[str, Any], message: str | None, recent: list[str], now: datetime | None = None, store: Store | None = None) -> dict[str, Any]:
    """One tool call -> a JSON-able result."""
    store, now = store or STORE, now or local_now()
    commands = _clean((args or {}).get("commands"))
    if message is None:
        return {"ok": False, "error": {"code": "no_owner", "message": "The calendar changes only on the owner's own message."}}
    typed, message = message, words.read(message)
    for c in commands:      # "5:30pm" from the model is 17:30 (H3, 2026-12-24)
        for k in ("start", "end"):
            got = words.harness.times_in(words.read(str(c.get(k) or "")))
            bare = re.fullmatch(r"\s*(\d{1,2}):(\d\d)\s*", str(c.get(k) or ""))
            if len(got) == 1:
                c[k] = next(iter(got))
            elif bare and int(bare[1]) < 24:      # "9:30" is 09:30
                c[k] = f"{int(bare[1]):02d}:{bare[2]}"
    adds = [c for c in commands if c["do"] == "add" and c.get("said")]
    if adds:
        message = words.counted_ranges(message, adds)
        for c in adds:
            c["said"] = words.counted_ranges(str(c["said"]), [c])
    commands = fill_time(commands, message)
    run = Run(client, message, [words.read(m) for m in recent], now, store)
    run.typed = typed
    pending = open_question(store, now)
    if pending:
        # The owner's words are read as the answer first, whatever command the model chose.
        hit = read_answer(pending, message)
        says_answer = commands[0]["do"] == "answer"
        if not hit and says_answer and isinstance(commands[0].get("choice"), int) and 1 <= commands[0]["choice"] <= len(pending["options"]):
            guess = pending["options"][commands[0]["choice"] - 1]
            hit = guess if not guess["run"] or guess["run"]["do"] != "remove" else None
        fresh = not says_answer and bool(words.harness.times_in(message) or words.harness.minutes_in(message))
        if hit and not fresh:
            state = store.read()
            state["pending"] = None
            store.write(state)
            if hit["run"] is None:
                answer = "Left as it was. Nothing was changed."
                store.log({"at": now.isoformat(), "owner": message, "state": "cancelled", "answer": answer})
                return {"ok": True, "state": "nothing", "answer": answer, "note": DONE_NOTE}
            run.message = pending["owner"]   # the answer completes the first request: its words count ("every week", "straight home")
            return finish(run, [hit["run"]] + pending["rest"])
        if says_answer and pending["options"] and (words.harness.times_in(message) or words.harness.minutes_in(message) or words.days_in(message, run.today)):
            # a new request instead of an answer ("choir ends at 8:30 this week") was lost (H27, 2026-12-24)
            return {"ok": False, "error": {"code": "not_an_answer", "message": "This message is a new request, not an answer to the open question (nothing was changed). Call again now with the command for this message, not do=answer."}}
        if says_answer and pending["options"]:
            return asked(f"I could not tell which one you mean. Please give the number.\n{pending['text']}")
    commands = [c for c in commands if c["do"] != "answer"]
    if not commands and (words.harness.times_in(message) or words.harness.minutes_in(message)):      # "tuesday homework at 2 pls" (H31, 2026-12-24)
        return {"ok": False, "error": {"code": "not_an_answer", "message": "There is no open question with choices (nothing was changed). Call again now with the command for this message, not do=answer."}}
    if not commands:
        return asked("What should I change? Please give the item and the time.")
    if any(c["do"] == "show" for c in commands) and not is_write({"commands": commands}):
        return show(run, commands)
    if all(c["do"] in READS for c in commands):
        rows = "\n".join(f"- {run.span(i)} {i['title']}" for i in run.cal.day(run.today) if i["end"] > run.minute and not is_class(i))
        return asked(f"Which item should I change, and how? Please give its name and time. Left today:\n{rows}")
    if words.is_question(message):
        return {"ok": False, "error": {"code": "question", "message": QUESTION_NOTE}}
    if words.KEEP_BOTH.search(message) and not words.REMOVE.search(message) and not words.harness.times_in(message):
        ops = [o for o in store.read()["ops"] if not o.get("undone")]
        if ops and ops[-1].get("moved"):
            commands = [{"do": "keep_both"}]
    if any(c["do"] == "undo" for c in commands) and not words.UNDO.search(message) and not re.search(r"\bno\b|\bnot\b|wrong|mistake|back", message, re.I):
        commands = [c for c in commands if c["do"] != "undo"] or [{"do": "ask"}]
        if commands[0]["do"] == "ask":
            return asked("Should I undo the last change? Say “undo”.")
    try:
        new_or_moved(run, commands)
    except Ask as q:
        run.question = q
        return finish(run, [{"do": "_question"}])
    return finish(run, trip_time(run, several(run, changed_item(run, right_verb(from_now(run, [c for c in commands if c["do"] not in READS]), message, run.today)))))


def asked(text: str) -> dict[str, Any]:
    return {"ok": False, "state": "asked", "answer": text, "error": {"code": "needs_confirmation", "message": text}, "note": DONE_NOTE}


def finish(run: Run, commands: list[dict[str, Any]]) -> dict[str, Any]:
    out = run.execute(commands)
    if out["state"] == "asked":
        return {**asked(out["answer"]), "changed": out["changed"]}
    if out["state"] == "failed":
        return {"ok": False, **out, "error": {"code": "schedule_failed", "message": out["answer"]}, "note": DONE_NOTE}
    return {"ok": True, **out, "note": DONE_NOTE}


# ---- the calendar note under the owner's message (pre_llm_call) -----------------------------------------------

_NEAR_EXAM = re.compile(r"\bdue\b|\bexam|deadline|\btests?\b|\bquiz|\bmidterm|\bfinals?\b|\bassignment", re.I)


def context(client: Any, message: str, now: datetime | None = None, store: Store | None = None) -> str:
    """Facts Kelly needs to pick a command, read by code: today, tomorrow, the days the message names, the open
    question and the last change."""
    now, store = now or local_now(), store or STORE
    run = Run(client, message, [], now, store)
    days = [run.today, run.today + timedelta(days=1)] + [d for d in words.days_in(message, run.today) if d >= run.today][:3]
    lines = ["[Calendar note: added by code from the calendar. The owner did not write this]", f"Now {now:%Y-%m-%d} {now:%A} {now:%H:%M}"]
    lines += ["\n" + day_text(run, d) for d in sorted(set(days))]
    if _NEAR_EXAM.search(message):
        run.cal.span(run.today, 28)
        marks = [f"{run.label(d)} {e['title']}" for d in sorted(run.cal.views) if date.fromisoformat(d) >= run.today
                 for e in run.cal.views[d].get("events") or [] if e.get("deadline") or e.get("examMarker") or EXAM.search(e["title"])]
        lines.append("\nComing exams and deadlines: " + ("; ".join(dict.fromkeys(marks)) or "none"))
    pending = open_question(store, now)
    if pending:
        how = "if this message answers it: do=answer" if pending["options"] else "if this message answers it: send the first command again, completed with the answer"
        lines.append(f"\nQuestion waiting for the owner's answer ({how}):\n{pending['text']}")
    ops = [o for o in store.read()["ops"] if not o.get("undone")]
    if ops and now - datetime.fromisoformat(ops[-1]["at"]) < timedelta(hours=6):
        lines.append(f"\nLast change: {', '.join(ops[-1]['do'])} ({ops[-1]['at'][11:16]}); to take it back: do=undo")
    lines.append(f"\nIf the owner wants the calendar changed, call {NAME} once. If the owner asks a question, answer from this note. Always answer in English.")
    return "\n".join(lines)


def run_tool(args: dict[str, Any], session_id: str = "", env: dict[str, str] | None = None, client_factory: Callable[..., Any] = client_lib.Client,
             now: datetime | None = None, store: Store | None = None) -> dict[str, Any]:
    """The handler's body: never raises. One changing call per owner message."""
    ledger = turn_state.LEDGER
    try:
        if is_write(args) and ledger.schedule_answers(session_id):
            return {"ok": False, "error": {"code": "already_done", "message": "This message was already handled; nothing more was changed. " + DONE_NOTE}}
        client = client_factory(client_lib.Config(env if env is not None else dict(os.environ)))
        recent = ledger.recent_owner_messages(session_id, 6)
        out = handle(client, args, ledger.owner_message(session_id, ""), recent[1:], now, store)
    except CliError as err:
        out = {"ok": False, "error": {"code": err.code, "message": err.message}}
    except Exception as err:  # noqa: BLE001 - report, never crash the agent loop
        logger.warning("%s failed: %s", NAME, type(err).__name__, exc_info=True)
        text = f"⚠ An error stopped this change ({type(err).__name__}). Please check the calendar."
        out = {"ok": False, "state": "failed", "answer": text, "error": {"code": "server_error", "message": text}}
    if out.get("answer"):
        ledger.add_schedule_answer(session_id, out["answer"])
    return out


def before_model(message: str, session_id: str, turn_id: str, env: dict[str, str] | None = None, client_factory: Callable[..., Any] = client_lib.Client,
                 now: datetime | None = None, store: Store | None = None) -> str | None:
    """pre_llm_call: runs what code can decide alone, else gives the calendar note. Never raises."""
    store = store or STORE
    try:
        client = client_factory(client_lib.Config(env if env is not None else dict(os.environ)))
        next_turn(store)   # first: a question from two messages ago is closed before this one is read
        done = None
        try:
            done = by_code(client, message, now, store)
        except CliError as err:
            logger.warning("schedule answer by code failed: %s", err.code)
        if done:
            turn_state.LEDGER.add_schedule_answer(session_id, done, turn_id)
            return f"[Code has already handled this message and shows the owner the answer below. Call no tool; reply only OK]\n{done}"
        return context(client, message, now, store)
    except Exception as err:  # noqa: BLE001 - without the note Kelly still answers
        logger.warning("calendar note not added: %s", type(err).__name__)
        return None
