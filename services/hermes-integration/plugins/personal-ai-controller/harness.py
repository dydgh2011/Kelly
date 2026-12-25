"""Code checks of what the owner actually said, for planner changes (2026-11-26 incident).

On 2026-11-26 08:26 the owner wrote a request for a reminder "when I get home". Kelly (a low-cost
model) then
1. offered invented times (19:00/20:00/21:00) in a clarify question without reading the calendar, where
   "이동 → 집 (10번)" ended at 20:30; the owner clicked 21:00;
2. answered the overlap question's reply "중복되게해줘" (= keep both) with replace=true, and the planner deleted
   "샤워·저녁";
3. made a 5-minute calendar event for "notify me at X" (its reminder comes 5 minutes early and can be bundled).

Mistakes are stopped by code, not by prompt rules. This module holds the deterministic parts guard.py
uses:
- `replace_intent` / `check_replace`: what the owner's answer to an overlap question says (1 keep both, 2 replace,
  3 another time, or the same in words); a confirmed call whose `replace` does not match it is blocked.
- `times_in`: the clock times written in a message ("21:00", "9시", "오후 9시", "21시", "9 pm", "9시 반").
- `SessionTimes`: times code returned in this session (resolve_time, day, week, agenda, ...) and clarify answers
  that count as the owner's (typed by the owner, or picked from options that all came from code).
- `check_times`: a planner change with a literal start/time must use a time the owner wrote, or one code returned;
  when the owner described the time relative to something ("도착", "끝나고", "after"), only resolve_time counts.
- `check_notify_event`: "알림 보내줘" is remind_at, not a short calendar event.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Iterable

PLANNER = "personal_ai_planner"
TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$|^24:00$")

# ---- the owner's answer to an overlap question ------------------------------------------------------------

# Actions that take `replace` (removes what overlaps). Any other personal_ai_* call that carries `replace` counts too.
REPLACE_ACTIONS = frozenset({(PLANNER, "event_add"), (PLANNER, "event_update")})

# "빼지 마", "지우지 말고", "대체하지 마", "don't remove": a negated replace word means keep.
_NEGATED_REPLACE = re.compile(
    r"(?:대체|바꾸|바꿔|빼|지우|지워|없애)\s*(?:하)?\s*지\s*(?:마|말|않)"
    r"|(?:don'?t|do\s+not|never|not)\s+(?:replace|remove|delete)", re.I)
# "다른 시간으로", "시간 바꿔", "another time": choice 3, not a replacement.
_MOVE = re.compile(r"(?:다른|딴)\s*(?:시간|때|날|시각)|시간\s*(?:을|를)?\s*(?:바꿔|바꾸|옮겨|옮기)"
                   r"|\b(?:another|other|different)\s+time\b", re.I)
_REPLACE = re.compile(r"대체|바꿔|바꾸|빼|지워|지우|없애|대신|\breplace|\binstead\b|\bremove", re.I)
_KEEP = re.compile(r"중복|같이|둘\s*다|그대로|유지|겹쳐도|겹치게|\bkeep\b|\bboth\b", re.I)
# "1", "2번", "3)", "1 둘 다 두기"; not "2시", "1.5", "3개".
_CHOICE = re.compile(r"^\s*([123])(?=\s|$|번|\)|\.(?!\d)|,|!|요|이요|로|으로)")
CHOICE_INTENT = {"1": "keep", "2": "replace", "3": "move"}


def replace_intent(message: str | None) -> dict[str, Any]:
    """{"replace", "keep", "move": bool, "choice": "1"|"2"|"3"|None} read from the owner's message."""
    text = message or ""
    out: dict[str, Any] = {"replace": False, "keep": False, "move": False, "choice": None}
    m = _CHOICE.match(text)
    if m:
        out["choice"] = m.group(1)
        out[CHOICE_INTENT[m.group(1)]] = True
    if _NEGATED_REPLACE.search(text):
        out["keep"] = True
        text = _NEGATED_REPLACE.sub(" ", text)
    if _MOVE.search(text):
        out["move"] = True
        text = _MOVE.sub(" ", text)
    if _KEEP.search(text):
        out["keep"] = True
    if _REPLACE.search(text):
        out["replace"] = True
    return out


def takes_replace(tool_name: str, args: Any) -> bool:
    if not isinstance(args, dict) or not tool_name.startswith("personal_ai_"):
        return False
    return (tool_name, str(args.get("action") or "")) in REPLACE_ACTIONS or "replace" in args


def _ask_numbers(reason: str) -> str:
    return ("BLOCKED (nothing was changed): " + reason + " Ask the owner to pick one answer and end your turn:\n"
            "  1 keep both (nothing is removed)\n  2 replace (removes what overlaps - show the list)\n  3 another time\n"
            "Code reads the owner's reply. Do not say it is done.")


def check_replace(tool_name: str, args: Any, owner_message: str | None) -> tuple[str | None, str, dict[str, Any]]:
    """For a confirmed call that takes `replace`: (block message or None, decision label, intent)."""
    replace = isinstance(args, dict) and args.get("replace") is True
    if owner_message is None:
        intent: dict[str, Any] = {}
        if replace:
            return (_ask_numbers("replace=true deletes the owner's items, and the owner's answer in this turn could not "
                                 "be read by code."), "blocked:no-owner-message", intent)
        return None, "allowed:no-owner-message", intent
    intent = replace_intent(owner_message)
    said_replace = intent["replace"] and not intent["keep"] and not intent["move"]
    if replace:
        if said_replace:
            return None, "allowed:replace", intent
        if intent["keep"]:
            return ("BLOCKED (nothing was changed): the owner said to keep both (\"" + _short(owner_message) + "\"), so "
                    "nothing may be removed. Call again with the same arguments and confirmed_by_user=true WITHOUT "
                    "replace.", "blocked:owner-said-keep", intent)
        if intent["move"]:
            return ("BLOCKED (nothing was changed): the owner wants another time (\"" + _short(owner_message) + "\"). "
                    "Ask which time (or use resolve_time) and end your turn; never pick it yourself.",
                    "blocked:owner-said-move", intent)
        return (_ask_numbers("replace=true deletes the owner's items, and the owner's answer (\"" + _short(owner_message) +
                             "\") does not clearly say replace."), "blocked:unclear", intent)
    if said_replace:
        return ("BLOCKED (nothing was changed): the owner's answer (\"" + _short(owner_message) + "\") reads as replace "
                "(remove, then add instead), but this call has no replace=true. If that is what they meant, call again with the "
                "same arguments, confirmed_by_user=true and replace=true. If you are not sure, ask the owner to answer "
                "1 (keep both), 2 (replace) or 3 (another time) and end your turn.", "blocked:replace-dropped", intent)
    if intent["move"] and not intent["keep"]:
        return ("BLOCKED (nothing was changed): the owner wants another time (\"" + _short(owner_message) + "\"), not "
                "this time. Ask which time (or use resolve_time) and end your turn; never pick it yourself.",
                "blocked:owner-said-move", intent)
    return None, "allowed:keep" if intent["keep"] else "allowed:no-replace", intent


def _short(text: str, limit: int = 40) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


# ---- clock times in a message -----------------------------------------------------------------------------

_MARK = r"(오후|저녁|밤|오전|아침|새벽|낮)"
_AMPM = r"(a\.?m\.?|p\.?m\.?)"
_HM = re.compile(_MARK + r"?\s*(\d{1,2})\s*:\s*(\d{2})\s*" + _AMPM + r"?(?![\d])", re.I)
_SI = re.compile(_MARK + r"?\s*(\d{1,2})\s*시(?!간|험)(?:\s*(\d{1,2})\s*분|\s*(반))?")   # not "1시간"
_RANGE_SI = re.compile(_MARK + r"?\s*(\d{1,2})\s*[~\-–]\s*\d{1,2}\s*시")
_H_AMPM = re.compile(r"(?<![\d:])(\d{1,2})\s*" + _AMPM + r"(?![a-z])", re.I)
_AT_H = re.compile(r"\bat\s+(\d{1,2})\b(?!\s*[:\d])", re.I)
_PM_MARKS = ("오후", "저녁", "밤")
_AM_MARKS = ("오전", "아침", "새벽")


def _hours(h: int, mark: str | None, ampm: str | None) -> list[int]:
    ampm = (ampm or "").lower().replace(".", "")
    if h > 24:
        return []
    if mark in _PM_MARKS or ampm == "pm":
        return [h + 12 if h < 12 else h]
    if mark in _AM_MARKS or ampm == "am":
        return [0 if h == 12 else h]
    if mark == "낮":
        return [h + 12 if 1 <= h <= 6 else h]
    if 1 <= h <= 11:
        return [h, h + 12]
    if h == 12:
        return [12, 0]
    return [h]


def _fmt(h: int, m: int) -> str | None:
    if m > 59 or h > 24 or (h == 24 and m):
        return None
    return f"{h:02d}:{m:02d}"


def times_in(text: str | None) -> set[str]:
    """Every clock time written in `text`, as HH:MM. An hour without 오전/오후/am/pm counts both ways (9시 -> 09:00
    and 21:00)."""
    if not text:
        return set()
    out: set[str] = set()

    def add(hours: Iterable[int], minute: int) -> None:
        for h in hours:
            t = _fmt(h, minute)
            if t:
                out.add(t)

    for m in _HM.finditer(text):
        add(_hours(int(m.group(2)), m.group(1), m.group(4)), int(m.group(3)))
    for m in _SI.finditer(text):
        minute = int(m.group(3)) if m.group(3) else 30 if m.group(4) else 0
        add(_hours(int(m.group(2)), m.group(1), None), minute)
    for m in _RANGE_SI.finditer(text):
        add(_hours(int(m.group(2)), m.group(1), None), 0)
    for m in _H_AMPM.finditer(text):
        add(_hours(int(m.group(1)), None, m.group(2)), 0)
    for m in _AT_H.finditer(text):
        add(_hours(int(m.group(1)), None, None), 0)
    if "정오" in text or re.search(r"\bnoon\b", text, re.I):
        out.add("12:00")
    if "자정" in text or re.search(r"\bmidnight\b", text, re.I):
        out.update({"00:00", "24:00"})
    return out


# The owner described the time relative to something: only resolve_time may produce it.
ANCHOR_WORDS = re.compile(
    r"도착|집에\s*(?:오면|가면|들어가면|들어오면|와서|가서)|들어오면|귀가|끝나고|끝나면|끝난\s*(?:뒤|후)|마치고|마치면"
    r"|출발|나가기\s*전|나갈\s*때|(?<!오)후에|뒤에|(?<!오)전에"   # not 오후에 / 오전에
    r"|\barriv|\bafter\b|\bbefore\b|\bget(?:s|ting)?\s+home\b|\bleav(?:e|ing)\b", re.I)


def anchor_words(text: str | None) -> list[str]:
    return sorted({m.group(0) for m in ANCHOR_WORDS.finditer(text or "")})


# ---- times code returned in this session ---------------------------------------------------------------------

class SessionTimes:
    """Times per session: "code" (planner reads), "resolve" (resolve_time), "owner" (clarify answers that count as
    the owner's). In memory; a Hermes restart starts empty (the safe side: the model reads the day again)."""

    KINDS = ("code", "resolve", "owner")

    def __init__(self, ttl: float = 6 * 3600, max_sessions: int = 200, max_entries: int = 400, clock=None):
        self.ttl = ttl
        self.max_sessions = max_sessions
        self.max_entries = max_entries
        self.clock = clock or time.time
        self._data: dict[str, list[tuple[str, str, str, float]]] = {}   # session -> [(time, kind, source, ts)]
        self._lock = threading.Lock()

    def add(self, session_id: str, times: Iterable[str], kind: str, source: str) -> int:
        if not session_id or kind not in self.KINDS:
            return 0
        now = self.clock()
        added = 0
        with self._lock:
            rows = [r for r in self._data.get(session_id, []) if now - r[3] < self.ttl]
            for t in times:
                if isinstance(t, str) and TIME.match(t):
                    rows.append((t, kind, source, now))
                    added += 1
            self._data[session_id] = rows[-self.max_entries:]
            if len(self._data) > self.max_sessions:
                newest = {sid: max((r[3] for r in rs), default=0.0) for sid, rs in self._data.items()}
                for sid in sorted(newest, key=newest.get)[: len(self._data) - self.max_sessions]:
                    if sid != session_id:
                        self._data.pop(sid, None)
        return added

    def get(self, session_id: str, kinds: Iterable[str]) -> dict[str, str]:
        """time -> source of the newest entry of those kinds."""
        wanted = set(kinds)
        now = self.clock()
        with self._lock:
            return {t: src for t, kind, src, ts in self._data.get(session_id, []) if kind in wanted and now - ts < self.ttl}


def _item_times(items: Any) -> list[str]:
    out = []
    for i in items if isinstance(items, list) else []:
        if isinstance(i, dict):
            out += [i[k] for k in ("start", "end", "time") if isinstance(i.get(k), str)]
    return out


def _day_times(day: Any) -> list[str]:
    if not isinstance(day, dict):
        return []
    return _item_times(day.get("events")) + _item_times(day.get("blocks"))


def planner_result_times(action: str, data: Any) -> list[tuple[str, str]]:
    """(time, kind) pairs a successful planner read returned."""
    if not isinstance(data, dict) or data.get("ok") is not True:
        return []
    if action == "resolve_time":
        return [(data["time"], "resolve")] if isinstance(data.get("time"), str) else []
    times: list[str] = []
    if action == "day":
        times = _day_times(data.get("day"))
    elif action in ("week", "generate", "confirm"):
        for d in data.get("days") or []:
            times += _day_times(d)
    elif action == "agenda":
        times = _item_times(data.get("items"))
    elif action == "remind_list":
        times = _item_times(data.get("alarms"))
    return [(t, "code") for t in times]


def clarify_answers(args: Any, data: Any) -> list[tuple[str, list[str], bool]]:
    """(answer text, offered choices, typed by the owner) for each answered clarify question.

    Hermes clarify result: {"responses": [{"question", "choices_offered", "status", "user_response"}], ...}
    (state.db, 2026-11-26). Older single-question results: {"choices_offered", "user_response"}.
    """
    out = []
    responses = data.get("responses") if isinstance(data, dict) else None
    if responses is None and isinstance(data, dict) and "user_response" in data:
        responses = [data]
    for r in responses if isinstance(responses, list) else []:
        if not isinstance(r, dict):
            continue
        answers = r.get("user_response")
        answers = answers if isinstance(answers, list) else [answers]
        offered = [c for c in r.get("choices_offered") or [] if isinstance(c, str)]
        for a in answers:
            if isinstance(a, str) and a.strip():
                out.append((a, offered, a not in offered))
    return out


# ---- a planner change with a literal time --------------------------------------------------------------------

TIME_FIELDS: dict[str, tuple[str, ...]] = {
    "event_add": ("start",), "event_update": ("start",), "block_add": ("start",), "block_update": ("start",),
    "todo_schedule": ("start",), "remind_at": ("time",),
    # reality changed (2026-11-26): a time may also be a code / owner time plus or minus the owner's minutes
    "item_update": ("start", "end"), "reflow": ("start", "end", "at"), "retime_matching": ("start",),
}
DERIVED_TIME_ACTIONS = frozenset({"item_update", "reflow"})


def literal_times(tool_name: str, args: Any) -> list[str]:
    if tool_name != PLANNER or not isinstance(args, dict):
        return []
    fields = TIME_FIELDS.get(effective_action(args), ())
    return [args[f] for f in fields if isinstance(args.get(f), str) and TIME.match(args[f])]


def check_times(tool_name: str, args: Any, owner_messages: list[str], session_times: dict[str, dict[str, str]],
                anchor_messages: list[str] | None = None) -> tuple[str | None, str]:
    """(block message or None, decision label). `owner_messages`: the owner's recent messages (times they wrote);
    `anchor_messages`: the ones whose relative words count (default: the same); `session_times`:
    {"owner"|"code"|"resolve": {time: source}}."""
    literal = literal_times(tool_name, args)
    if not literal:
        return None, "no-literal-time"
    said: set[str] = set()
    for m in owner_messages:
        said |= times_in(m)
    owner = said | set(session_times.get("owner", {}))
    resolved = session_times.get("resolve", {})
    code = {**session_times.get("code", {}), **resolved}
    anchors = sorted({w for m in (owner_messages if anchor_messages is None else anchor_messages) for w in anchor_words(m)})
    derived = (derived_times(set(owner) | set(code), owner_minutes(owner_messages))
               if effective_action(args) in DERIVED_TIME_ACTIONS else set())
    for t in literal:
        if t in owner:
            continue
        if anchors:
            if t in resolved:
                continue
            return ("BLOCKED (nothing was changed): the owner described the time relative to something (" +
                    ", ".join(f'"{w}"' for w in anchors[:4]) + f"), so code must compute it; {t} was not returned by "
                    "resolve_time. Call personal_ai_planner resolve_time (anchor arrive_home / leave_home / after / "
                    "before / now, anchor_event = words of the event title, anchor_offset = minutes) or pass that "
                    "anchor to event_add / remind_at, then tell the owner the computed time and the event it comes "
                    "from. Never offer or pick times yourself. Do not say it is done.", f"blocked:anchor:{t}")
        if t in code:
            continue
        if t in derived:
            continue
        return (f"BLOCKED (nothing was changed): {t} was not written by the owner and was not returned by code. "
                "Never pick or guess a time. If the owner described it (도착, 끝나고, 30분 뒤 …), use resolve_time or "
                "pass anchor to event_add / remind_at. Otherwise call day and ask the owner, offering only the times "
                "code returned (clarify choices must be those times). Do not say it is done.", f"blocked:invented:{t}")
    return None, "allowed"


# ---- what a change removed on the side (for the 🧾 footer) -------------------------------------------------

def removed_lines(tool_name: str, data: Any) -> list[str]:
    """Footer lines for what a successful planner change removed besides its own subject, read from its result."""
    if tool_name != PLANNER or not isinstance(data, dict) or data.get("ok") is not True:
        return []
    lines = []
    event = data.get("event") if isinstance(data.get("event"), dict) else {}
    for o in event.get("replaced") or []:
        if isinstance(o, dict):
            when = " ".join(x for x in (o.get("date"), f"{o.get('start')}-{o.get('end')}" if o.get("start") else None) if x)
            ref = f" (change_id {o['changeId']}, restore puts it back)" if o.get("changeId") else ""
            lines.append(f"Removed (replaced): {o.get('title')} {when}{ref}".replace("  ", " "))
    todo = data.get("todo") if isinstance(data.get("todo"), dict) else {}
    for b in todo.get("droppedBlocks") or []:
        if isinstance(b, dict):
            lines.append(f"Removed (todo finished or dropped, taken out of the draft): {b.get('title')} {b.get('date')} {b.get('start')}-{b.get('end')}")
    return lines


# ---- "알림 보내줘" is an exact-time message, not a calendar event ---------------------------------------------

_NOTIFY = re.compile(r"알림|알려\s*줘|알려\s*주|리마인드|깨워|\bremind|\bnotify|\bping\b|\balert\b", re.I)
_CALENDAR = re.compile(r"일정|캘린더|calendar|\bevent\b", re.I)
SHORT_EVENT_MINUTES = 10


def _minutes(t: str) -> int:
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def check_notify_event(tool_name: str, args: Any, owner_messages: list[str]) -> str | None:
    """Blocks a very short event_add when the owner asked for a message at a time (2026-11-26: a 5-minute event's
    reminder came 5 minutes early and could be bundled). Not when the owner said 일정 / 캘린더 / event."""
    if tool_name != PLANNER or not isinstance(args, dict) or args.get("action") != "event_add" or args.get("all_day"):
        return None
    start, end = args.get("start"), args.get("end")
    if isinstance(start, str) and isinstance(end, str) and TIME.match(start) and TIME.match(end):
        length = _minutes(end) - _minutes(start)
    elif isinstance(args.get("minutes"), int):
        length = args["minutes"]
    else:
        return None
    if length > SHORT_EVENT_MINUTES:
        return None
    text = " ".join(owner_messages)
    if not _NOTIFY.search(text) or _CALENDAR.search(text):
        return None
    return ("BLOCKED (nothing was changed): the owner asked for a message at a time (알림), so use personal_ai_planner "
            "remind_at (date + time the owner gave, or anchor such as arrive_home; text = the owner's words). It sends "
            "one Discord message at exactly that time. A short calendar event is wrong: its reminder comes early and "
            "can be bundled with other events. Do not say it is done.")


# ---- consent by the owner's words (2026-11-26) ---------------------------------------------------
#
# One clear message is enough. A planner change
# passes in the SAME turn when the owner's message of this turn is a direct instruction to change the schedule and
# the turn read no outside text. Destructive effects need matching words in that message; without them the old path
# stays (show, end the turn, the owner answers, the same call with confirmed_by_user=true). Code reads the message.

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
_EVENT_ID = re.compile(r"^[A-Za-z0-9_]{3,300}$")

# Imperative / request forms of "change the schedule" (Korean and English). A typo such as "바꿔ㅜ저" still has "바꿔".
_INSTRUCTION = re.compile(
    r"바꿔|바꾸|바꿀래|옮겨|옮기|넣어|넣고|추가|빼\s*(?:줘|주|고|라)|지워|지우|삭제|수정|맞춰|맞추|조정|늦춰|늦추|미뤄|미루|당겨|앞당|"
    r"줄여|줄이|늘려|늘리|연장|적용|반영|고쳐|고치|변경|되돌려|되돌리|원래대로|취소|확정|꺼\s*줘|꺼\s*주|끄고|켜\s*줘|잡아\s*줘|등록|설정해|"
    r"(?:으로|로|게|대로)\s*해\s*(?:줘|주|줄래|봐|라)|"
    r"\b(?:move|change|add|remove|delete|shift|apply|update|set|push|delay|postpone|undo|revert|fix|reschedule|extend|"
    r"shorten|put|cancel)\b", re.I)
# Not an instruction: negations and deliberation ("바꾸지 마", "옮길까?", "어때?", "should I").
_NOT_INSTRUCTION = re.compile(
    r"(?:하|바꾸|옮기|넣|건드리|지우|빼|고치|수정하|적용하)\s*지\s*(?:마|말)|하지\s*않아도|안\s*바꿔도|"
    r"(?:할까|될까|어때|어떨까|좋을까|괜찮을까|나을까|해야\s*할까|어떻게\s*생각)|"
    r"\b(?:don'?t|do\s+not|never|should\s+(?:i|we)|what\s+if|would\s+it)\b", re.I)


def is_instruction(message: str | None) -> bool:
    """The owner's message tells Kelly to change something now."""
    text = message or ""
    return bool(_INSTRUCTION.search(text)) and not _NOT_INSTRUCTION.search(text)


# Destructive effects and the words that must be in the owner's message for them to pass in the same turn.
_DELETE = re.compile(r"지워|지우|삭제|빼|없애|취소|치워|\b(?:remove|delete|cancel|drop|clear)\b", re.I)
_SILENCE = re.compile(r"끄|꺼|없애|안\s*받|받지\s*않|받지\s*마|그만|조용|필요\s*없|\b(?:off|mute|silence|stop|disable)\b", re.I)
_APPLY = re.compile(r"적용|반영|확정|캘린더에|넣어|\b(?:apply|confirm|go\s+with)\b", re.I)
_SERIES = re.compile(r"매주|매일|매번|매달|반복|전부|모두|앞으로|다\s*(?:바꿔|옮겨|지워)|\b(?:series|every|all)\b", re.I)
_DEADLINE = re.compile(r"마감|기한|deadline|due", re.I)
_ARCHIVE = re.compile(r"지워|지우|삭제|빼|없애|취소|그만|포기|안\s*할|안\s*해도|\b(?:drop|archive|remove|delete|cancel)\b", re.I)
SILENCING_SETTINGS = frozenset({"remindScope", "quietEvents", "noDraftExamWords", "protectedEvents"})
BULK_REMOVE = 3

DESTRUCTIVE_WORDS = {"delete": _DELETE, "silence": _SILENCE, "apply": _APPLY, "series": _SERIES, "deadline": _DEADLINE,
                     "archive": _ARCHIVE}


def effective_action(args: Any) -> str:
    """The action a planner call really runs: block_update with an event id and event_update with a block id go
    through item_update; block_remove with an event id is event_remove and the other way round (planner_client
    routes them, 2026-11-26)."""
    if not isinstance(args, dict):
        return ""
    action = str(args.get("action") or "")
    if action in ("block_update", "block_remove") and isinstance(args.get("block_id"), str) \
            and not _UUID.match(args["block_id"]) and _EVENT_ID.match(args["block_id"]):
        return "item_update" if action == "block_update" else "event_remove"
    if action in ("event_update", "event_remove") and isinstance(args.get("event_id"), str) and _UUID.match(args["event_id"]):
        return "item_update" if action == "event_update" else "block_remove"
    return action


def destructive(tool_name: str, args: Any) -> list[str]:
    """What is destructive about this planner call (labels of DESTRUCTIVE_WORDS); [] = nothing."""
    if tool_name != PLANNER or not isinstance(args, dict):
        return []
    action = effective_action(args)
    out: list[str] = []
    if action in ("event_remove", "block_remove", "remind_cancel", "proposal_discard"):
        out.append("delete")
    if action in ("event_remove", "event_update") and args.get("scope") == "series":
        out.append("series")
    if action == "proposal_edit" and isinstance(args.get("remove_items"), list) and len(args["remove_items"]) > BULK_REMOVE:
        out.append("delete")
    if action in ("proposal_apply", "confirm"):
        out.append("apply")
    if action == "todo_update":
        if args.get("deadline") not in (None, ""):
            out.append("deadline")
        if args.get("status") == "archived":
            out.append("archive")
    if action == "settings_update" and isinstance(args.get("settings"), dict) and SILENCING_SETTINGS & set(args["settings"]):
        out.append("silence")
    return out


def has_intent(labels: list[str], message: str | None) -> bool:
    text = message or ""
    return all(DESTRUCTIVE_WORDS[label].search(text) for label in labels)


# Planner actions that write without confirmed_by_user (they change much at once): the owner's words are checked
# on every call, confirmed or not. A preview (preview=true) writes nothing and is not checked.
OWNER_WORD_ACTIONS = frozenset({"item_update", "reflow", "retime_matching", "travel_set", "travel_apply", "undo"})
# Actions whose first call checks what overlaps: a same-turn confirmed call needs that check in this turn first.
OVERLAP_ACTIONS = frozenset({"event_add", "event_update", "block_add", "block_update", "todo_schedule", "restore"})


def is_overlap_question(message: str | None) -> bool:
    """A planner needs_confirmation answer that is an overlap question (planner_client wording)."""
    text = message or ""
    return "1 keep both" in text.lower() or "overlap" in text.lower() or "1 둘 다 두기" in text or "겹치는 것" in text


# ---- minutes the owner said ("40분이 아닌 50분", "1시간 반", "30 min") ------------------------------------------

_MIN_KO = re.compile(r"(\d{1,4})\s*분")
_HOUR_KO = re.compile(r"(\d{1,2})\s*시간(\s*반)?")
_HOUR_WORD = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
_HOUR_WORD_KO = re.compile(r"(한|두|세|네|다섯)\s*시간(\s*반)?")
_MIN_EN = re.compile(r"(\d{1,4})\s*(?:m|min|mins|minutes?)\b", re.I)
_HOUR_EN = re.compile(r"(\d{1,2}(?:\.5)?)\s*(?:h|hr|hrs|hours?)\b", re.I)


def minutes_in(text: str | None) -> set[int]:
    """Every length in minutes written in `text`."""
    if not text:
        return set()
    out: set[int] = set()
    for m in _MIN_KO.finditer(text):
        out.add(int(m.group(1)))
    for m in _HOUR_KO.finditer(text):
        out.add(int(m.group(1)) * 60 + (30 if m.group(2) else 0))
    for m in _HOUR_WORD_KO.finditer(text):
        out.add(_HOUR_WORD[m.group(1)] * 60 + (30 if m.group(2) else 0))
    if re.search(r"반\s*시간", text):
        out.add(30)
    for m in _MIN_EN.finditer(text):
        out.add(int(m.group(1)))
    for m in _HOUR_EN.finditer(text):
        out.add(int(float(m.group(1)) * 60))
    if re.search(r"half\s+an?\s+hour", text, re.I):
        out.add(30)
    return out


def owner_minutes(messages: list[str]) -> set[int]:
    """The owner's numbers and every difference / sum of two of them ("40분이 아닌 50분" -> 40, 50, 10, 90)."""
    said: set[int] = set()
    for m in messages:
        said |= minutes_in(m)
    out = set(said)
    for a in said:
        for b in said:
            if a != b:
                out.add(abs(a - b))
                out.add(a + b)
    return out


MINUTE_FIELDS: dict[str, tuple[str, ...]] = {
    "item_update": ("minutes", "extend_minutes", "shift_minutes"), "reflow": ("minutes", "extend_minutes", "shift_minutes"),
    "retime_matching": ("minutes",), "travel_set": ("minutes",), "travel_apply": ("minutes",),
}


def check_minutes(tool_name: str, args: Any, owner_messages: list[str]) -> tuple[str | None, str]:
    """A length / delay in minutes on a reality-changed call must be one the owner said (or the difference / sum of
    two the owner said). (block message or None, decision label)."""
    if tool_name != PLANNER or not isinstance(args, dict):
        return None, "no-minutes"
    fields = MINUTE_FIELDS.get(effective_action(args), ())
    values = [(f, args[f]) for f in fields if isinstance(args.get(f), int) and not isinstance(args.get(f), bool)]
    if not values:
        return None, "no-minutes"
    allowed = owner_minutes(owner_messages)
    for field, value in values:
        if abs(value) not in allowed:
            return (f"BLOCKED (nothing was changed): {field}={value} is not a number of minutes the owner said "
                    f"(owner said: {', '.join(str(x) for x in sorted(minutes_in(' '.join(owner_messages)))) or 'none'}). "
                    "Use the owner's own number: minutes = the new length they said (code computes the times), or "
                    "extend_minutes / shift_minutes = how much later they said. If they gave no number, ask them. "
                    "Do not say it is done.", f"blocked:minutes:{value}")
    return None, "allowed"


def derived_times(bases: Iterable[str], minutes: set[int]) -> set[str]:
    """Times that are a code / owner time plus or minus a number of minutes the owner said (12:00 + 50 = 12:50)."""
    out: set[str] = set()
    for t in bases:
        if not TIME.match(t):
            continue
        base = _minutes(t)
        for m in minutes:
            for v in (base + m, base - m):
                if 0 <= v <= 24 * 60:
                    out.add(f"{v // 60:02d}:{v % 60:02d}")
    return out


# ---- reality-changed results for the 🧾 footer ------------------------------------------------------------------

FLOW_ACTIONS = frozenset({"item_update", "reflow", "retime_matching", "travel_set", "travel_apply"})
_HOW = {"changed": "Changed", "moved": "Moved", "shrunk": "Shortened", "extended": "Extended"}


def flow_lines(tool_name: str, args: Any, data: Any) -> list[str]:
    """Footer lines (before -> after) for what a reality-changed call or an undo really changed, from its result."""
    if tool_name != PLANNER or not isinstance(data, dict) or data.get("ok") is not True or data.get("dryRun"):
        return []
    action = effective_action(args)
    lines: list[str] = []
    if action == "undo":
        for u in data.get("undone") or []:
            if isinstance(u, dict):
                lines.append(f"Undone: {u.get('title')} {u.get('from')} → {u.get('to')}")
        return lines
    if action not in FLOW_ACTIONS:
        return []
    if action == "travel_set" and data.get("settingsChanged"):
        lines.append(f"Travel time: {data.get('from')} ↔ {data.get('to')} {data.get('before')} min → {data.get('minutes')} min")
    for c in data.get("changes") or []:
        if isinstance(c, dict) and isinstance(c.get("from"), dict) and isinstance(c.get("to"), dict):
            lines.append(f"{_HOW.get(c.get('how'), c.get('how'))}: {str(c.get('date', ''))[5:]} {c.get('title')} "
                         f"{c['from'].get('start')}-{c['from'].get('end')} → {c['to'].get('start')}-{c['to'].get('end')}")
    for n in data.get("notFitted") or []:
        if isinstance(n, dict):
            lines.append(f"Could not move (kept): {str(n.get('date', ''))[5:]} {n.get('title')} {n.get('start')}-{n.get('end')}")
    if data.get("batch") and (lines or data.get("changes")):
        lines.append(f"To undo: say 'undo' (batch {str(data['batch'])[:8]})")
    return lines
