"""Kelly's turn record: what the owner said, what Kelly called, why it was stopped, what really changed (2026-12-21).

The dashboard page /kelly shows it, so the owner can see inside without reading state.db and agent.log. It only
records: nothing here blocks a call or changes an answer, and no error here reaches Hermes.

Append-only JSON lines, one file per UTC day, in $HERMES_HOME/personal-ai/turns/ (host: data/hermes/personal-ai/turns).
Only that folder is mounted (read-only) into the dashboard: the rest of HERMES_HOME holds credentials.

  {"e":"start", at, sid, turn, platform, model, text}            the message as Kelly got it
  {"e":"tool",  at, sid, turn, name, action, args, write, status, why, message, display, changes}
  {"e":"end",   at, sid, turn, answer, claims}                   the answer as it was sent (with the code footer);
                                                                 claims: Kelly's own words say something was changed

status is decided from the tool's result, never from the model's words:
  changed      a change that succeeded (`changes`: one line each)
  unchanged    a change call that succeeded but changed nothing
  preview      only showed what would change
  needs_answer the tool wrote nothing and asks for the owner's answer
  blocked      the guard stopped the call before it ran (`why`: its reason code)
  failed       the tool answered with an error (`why`: its error code)
  read         looked something up
  unknown      (backfill only) the old result was shortened by Hermes, so nobody can tell any more

Secrets: arguments named like a credential are never written, and token-shaped text is masked.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # loaded as a package by Hermes
    from . import change_summary, harness, turn_state
except ImportError:  # loaded as a plain module (tests, backfill)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import change_summary  # type: ignore[no-redef]
    import harness  # type: ignore[no-redef]
    import turn_state  # type: ignore[no-redef]

logger = logging.getLogger("personal_ai.turn_log")

VERSION = 1
TEXT_MAX = 8000
VALUE_MAX = 1000
DISPLAY_MAX = 3000
READ_DISPLAY_MAX = 800
MAX_CHANGES = 60

_SECRET_KEY = re.compile(r"(?i)^(?:code|key|cookie|authorization)$|password|passwd|secret|token|api_?key|credential")
_SECRET_TEXT = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[A-Za-z0-9_-]{30,}|"
    r"xox[abprs]-[A-Za-z0-9-]{10,}|gsk_[A-Za-z0-9]{20,}|ya29\.[A-Za-z0-9_-]{20,}|eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+)")
MASK = "[hidden]"
LOGIN_TOOL = "personal_ai_worker_login"

_lock = threading.Lock()


def folder() -> Path | None:
    """Where records go; None (nothing is written) outside Hermes, e.g. in tests on the host."""
    explicit = os.environ.get("PERSONAL_AI_TURN_LOG_DIR")
    if explicit:
        return Path(explicit)
    home = os.environ.get("HERMES_HOME")
    return Path(home) / "personal-ai" / "turns" if home else None


def clean(text: Any, limit: int = TEXT_MAX) -> str:
    out = _SECRET_TEXT.sub(MASK, text if isinstance(text, str) else "")
    return out if len(out) <= limit else out[: limit - 1] + "…"


def clean_value(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return clean(value, VALUE_MAX)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= 4:
        return "…"
    if isinstance(value, dict):
        return {str(k): MASK if _SECRET_KEY.search(str(k)) else clean_value(v, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        return [clean_value(v, depth + 1) for v in list(value)[:40]]
    return clean(str(value), VALUE_MAX)


def _error(data: Any) -> tuple[str, str]:
    """(code, message) of a tool's error answer: {"error": {"code", "message"}} or {"error": "text"}."""
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return str(error.get("code") or "error"), str(error.get("message") or "")
    return ("error", error) if isinstance(error, str) else ("", "")


# Guard messages, for records made from an old conversation (backfill): the live hook passes the reason code itself.
_BLOCK_REASONS = (
    ("text written by other people", "outside_text"), ("owner's answer says", "replace_intent"),
    ("was not returned by resolve_time", "time_source"), ("was not written by the owner", "time_source"),
    ("is not a number of minutes", "minutes_source"), ("message at a time", "notify_not_event"),
    ("overlaps what is already planned and the owner", "overlap_answer"), ("first WITHOUT confirmed_by_user", "overlap_check"),
    ("does not tell you to change the schedule", "consent"), ("planner settings change only", "confirmation"),
    ("confirmed_by_user=true needs", "confirmation"),
)


def block_reason(message: str) -> str:
    return next((code for words, code in _BLOCK_REASONS if words in message), "policy")


def _clarify_text(responses: list[Any]) -> str:
    """Question, the choices Kelly offered and the owner's answer: a wrong time often starts in the choices."""
    lines = []
    for r in responses:
        if isinstance(r, dict):
            offered = " / ".join(str(c) for c in r.get("choices_offered") or [])
            lines.append(f"{r.get('question', '')}" + (f" [{offered}]" if offered else "") + f" → {r.get('user_response') or '-'}")
    return "\n".join(lines)


def judge(tool_name: str, args: Any, result: Any) -> dict[str, Any]:
    """What a finished call did, read from its result."""
    data = turn_state.parse_result(result)
    write = turn_state.is_write(tool_name, args) or turn_state.is_memory_write(tool_name, args)
    code, message = _error(data)
    display = data.get("display") if isinstance(data, dict) and isinstance(data.get("display"), str) else ""
    if tool_name == "clarify" and isinstance(data, dict) and isinstance(data.get("responses"), list):
        display = _clarify_text(data["responses"])
    out: dict[str, Any] = {"write": write}
    if message.startswith("BLOCKED"):
        return {**out, "status": "blocked", "why": block_reason(message), "message": clean(message, 2000)}
    if code or (isinstance(data, dict) and (data.get("ok") is False or data.get("success") is False)):
        status = "needs_answer" if code == "needs_confirmation" else "failed"
        return {**out, "status": status, "why": code or "error", "message": clean(message, 2000)}
    if not write:
        # A read's answer can hold text by other people (mail, documents): only a short part is kept.
        return {**out, "status": "read", "display": clean(display, READ_DISPLAY_MAX)}
    if turn_state.is_preview(args, result):
        return {**out, "status": "preview", "display": clean(display, DISPLAY_MAX)}
    if not turn_state.succeeded(result):
        return {**out, "status": "failed", "why": "unreadable_result", "message": clean(result, 500)}
    # `changes: []` without a batch: the call was fine but everything already was as asked (whatever the action).
    empty = data.get("changes") == [] and not data.get("batch") and not data.get("settingsChanged") and not data.get("applied")
    if empty or turn_state.changed_nothing(tool_name, args, result):
        return {**out, "status": "unchanged", "display": clean(display, DISPLAY_MAX)}
    flow = harness.flow_lines(tool_name, args, data)
    lines = flow + harness.removed_lines(tool_name, data)
    asked, now = (args or {}).get("settings"), data.get("settings")
    if turn_state.action_of(args) == "settings_update" and isinstance(asked, dict) and isinstance(now, dict):
        # The whole value after the change: a list can lose entries nobody mentioned (2026-11-26, travel pairs).
        lines = [f"setting {key} → {json.dumps(clean_value(now.get(key)), ensure_ascii=False)}" for key in asked] + lines
    elif not flow:
        first = next((x.strip() for x in display.split("\n") if x.strip()), "")
        given = args if isinstance(args, dict) else {}
        text = given.get("text") or given.get("content")   # a saved fact or memo: whole, not the footer's 60 letters
        whole = f"{given.get('page') or ''}: {text}".lstrip(": ") if isinstance(text, str) and text.strip() else ""
        lines.insert(0, first or whole or change_summary.subject(tool_name, given))
    return {**out, "status": "changed", "display": clean(display, DISPLAY_MAX),
            "changes": [clean(x, 300) for x in lines if x][:MAX_CHANGES]}


# ---- events ----------------------------------------------------------------------------------------------------

def start_event(sid: str, turn: str, text: Any, platform: str, model: str) -> dict[str, Any]:
    return {"e": "start", "sid": sid, "turn": turn, "platform": platform, "model": model,
            "text": clean(turn_state.message_text(text))}


def tool_event(sid: str, turn: str, tool_name: str, args: Any, outcome: dict[str, Any]) -> dict[str, Any]:
    event = {"e": "tool", "sid": sid, "turn": turn, "name": tool_name, "action": turn_state.action_of(args),
             "args": {k: v for k, v in clean_value(args).items() if k != "action"} if isinstance(args, dict) else {}, **outcome}
    if tool_name == LOGIN_TOOL and isinstance(args, dict) and args.get("code"):
        event["hideText"] = True   # the owner's message of this turn is a login code: the dashboard does not show it
    return {k: v for k, v in event.items() if v not in ("", None)}


# Claims the footer's own check does not know (2026-11-26 "구인공고는 뺐고" after a failed block_remove).
_MORE_CLAIMS = re.compile(r"(?<!안 )(?<!못 )(?<!안)(?<!못)(?:뺐|빼\s?(?:뒀|놨|놓았)|취소했|정리했|맞췄|맞춰\s?(?:뒀|놨))(?!던)")
_CODE_NOTE = re.compile(r"(?m)^(?:🧾|⚠️ 이번 답에서|📌)")


def end_event(sid: str, turn: str, answer: Any) -> dict[str, Any]:
    text = answer if isinstance(answer, str) else ""
    own_words = _CODE_NOTE.split(text, maxsplit=1)[0]   # the notes under the answer are written by code
    claims = change_summary.claims_change(own_words) or bool(_MORE_CLAIMS.search(own_words))
    return {"e": "end", "sid": sid, "turn": turn, "answer": clean(text), "claims": claims}


def line(event: dict[str, Any], at: datetime) -> str:
    stamp = at.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return json.dumps({"v": VERSION, "at": stamp, **event}, ensure_ascii=False, default=str) + "\n"


def append(event: dict[str, Any]) -> None:
    where = folder()
    if where is None or not event.get("sid") or not event.get("turn"):
        return
    now = datetime.now(timezone.utc)
    with _lock:
        where.mkdir(parents=True, exist_ok=True)
        target = where / f"{now:%Y-%m-%d}.jsonl"
        new = not target.exists()
        with open(target, "a", encoding="utf-8", newline="\n") as f:
            f.write(line(event, now))
        if new:   # the dashboard reads them as another user, whatever umask Hermes runs with
            for path, mode in ((where, 0o755), (target, 0o644)):
                try:   # the folder can belong to the host (backfill); the file must still get its mode
                    path.chmod(mode)
                except PermissionError:
                    pass


# ---- Hermes hooks (observers: always None) ---------------------------------------------------------------------

def _safely(make) -> None:
    try:
        append(make())
    except Exception as err:  # noqa: BLE001 - a record must never cost the owner an answer
        logger.warning("turn record not written: %s", type(err).__name__)


def pre_llm_call(session_id: str = "", turn_id: str = "", user_message: Any = None, platform: str = "",
                 model: str = "", **_: Any) -> None:
    _safely(lambda: start_event(session_id, turn_id, user_message, platform, model))


def blocked(tool_name: str, args: Any, session_id: str, turn_id: str, message: str, why: str) -> None:
    write = turn_state.is_write(tool_name, args)
    _safely(lambda: tool_event(session_id, turn_id, tool_name, args,
                               {"write": write, "status": "blocked", "why": why, "message": clean(message, 2000)}))


def post_tool_call(tool_name: str = "", args: Any = None, result: Any = None, session_id: str = "",
                   turn_id: str = "", **_: Any) -> None:
    _safely(lambda: tool_event(session_id, turn_id, tool_name, args, judge(tool_name, args, result)))


def post_llm_call(session_id: str = "", turn_id: str = "", assistant_response: Any = None, **_: Any) -> None:
    _safely(lambda: end_event(session_id, turn_id, assistant_response))
