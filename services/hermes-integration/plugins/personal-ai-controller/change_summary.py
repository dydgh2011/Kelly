"""Code-made footer: what really changed in this turn (2026-11-26).

Kelly once answered "반영했어" without calling any tool. The footer is built from the post_tool_call records of this
turn (turn_state.py), not from the model's text:
- every personal_ai_* change that succeeded is listed (tool, action, short subject), and everything it removed on
  the side ("Removed (replaced): title date time", from the tool result: a replace, plan blocks dropped with a todo);
- when the answer claims a change (반영했/추가했/넣었/…, added/updated/…) but nothing succeeded, a warning line;
- otherwise nothing is added.

Hermes hook `transform_llm_output` (agent/turn_finalizer.py `apply_llm_output_transform`): every registered
callback runs, then the FIRST one that returns a string wins and the rest are dropped. The knowledge plugin's
answer check (📌 From the notes) is such a callback too. So when this hook has a footer to add, it first runs the
transform callbacks registered after it on the answer (in Hermes's order) and appends its footer to their result;
the two notes then compose. The controller plugin is loaded at gateway start, the knowledge memory provider only
when the first agent is built (agent.log), so this hook comes first.
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import Any, Callable

try:  # loaded as a package by Hermes
    from . import turn_state
except ImportError:  # loaded as a plain module (tests)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import turn_state  # type: ignore[no-redef]

logger = logging.getLogger("personal_ai.changes")

HOOK = "transform_llm_output"
MAX_LINES = 8
MAX_REMOVED = 24   # side lines: removals, and before -> after of reflow-type changes (2026-11-26)
SUBJECT_MAX = 60

TOOL_LABEL = {
    "personal_ai_planner": "planner", "personal_ai_school": "school", "personal_ai_knowledge": "knowledge store",
    "personal_ai_task": "task", "personal_ai_worker_login": "login", "personal_ai_learning": "learning",
    # Hermes's built-in memo (MEMORY.md / USER.md): 2026-11-26 Kelly "remembered" an owner fact only there.
    "memory": "Hermes's own memo (not the knowledge store)",
}
# Argument fields that say what a change was about, in display order. Never codes, keys or long texts.
SUBJECT_FIELDS = ("title", "page", "date", "end_date", "start", "end", "dates", "todo_id", "event_id", "block_id",
                  "proposal", "item_numbers", "id", "status", "minutes", "estimate_minutes", "deadline", "agent",
                  "project_id", "rule", "match", "words", "from_place", "to_place", "extend_minutes", "shift_minutes")

HEADER = "🧾 What really changed in this answer (recorded by code)"
NOTHING = "⚠️ Nothing really changed in this answer (checked by code: no change succeeded)"

# Claims of a change made now. Past-tense forms only; "안 넣었어" / "추가했던" (a past reference) do not count.
_CLAIM_KO = re.compile(
    r"(?<!안 )(?<!못 )(?<!안)(?<!못)"
    r"(?:반영|추가|변경|수정|삭제|저장|등록|확정|기록|적용|입력|예약)(?:했|하였|해\s?(?:뒀|두었|놨|놓았))(?!던)"
    r"|(?<!안 )(?<!못 )(?:넣었|넣어\s?(?:뒀|두었|놨|놓았)|바꿨|바꾸었|바꿔\s?(?:뒀|놨)|지웠|옮겼|잡아\s?(?:뒀|두었|놨|놓았)|잡았)(?!던)"
    r"|(?:반영|추가|변경|수정|삭제|저장|등록|확정|적용)\s?(?:완료|됐|되었)"
    r"|(?<!안 )(?<!못 )기억(?:했|해\s?(?:뒀|두었|놨|놓았))(?!던)"
)
_CLAIM_EN = re.compile(
    # "You have gym scheduled at 5" is no claim: "I …", the first word of a sentence, or "has been …"
    r"(?im)(?:\bi(?:'ve|\s+have)?\s+(?:just\s+|now\s+|also\s+)*|^\W*|[.!:]\s+|\b(?:has|have|is|are)\s+(?:now\s+|been\s+)+)(?:added|updated|saved|deleted|removed|scheduled|changed|moved|booked|recorded|remembered|noted|"
    r"put\s+(?:it|them)\s+(?:in|on))\b(?!\s+(?:before|earlier|already))"
)
_NEGATED_EN = re.compile(r"(?i)\b(?:not|n't|never|no)\s+(?:\w+\s+){0,2}$")


def claims_change(text: str) -> bool:
    if not text:
        return False
    if _CLAIM_KO.search(text):
        return True
    for match in _CLAIM_EN.finditer(text):
        if not _NEGATED_EN.search(text[max(0, match.start() - 30):match.start()]):
            return True
    return False


def _value(value: Any) -> str:
    if isinstance(value, list):
        return ",".join(str(v) for v in value[:6]) + ("…" if len(value) > 6 else "")
    if isinstance(value, bool):
        return "yes" if value else "no"
    return " ".join(str(value).split())


def subject(tool_name: str, args: dict[str, Any]) -> str:
    parts = []
    for name in SUBJECT_FIELDS:
        if name in args and args[name] not in (None, "", []):
            parts.append(_value(args[name]) + (" min" if name in ("minutes", "estimate_minutes", "extend_minutes", "shift_minutes") else ""))
    settings = args.get("settings")
    if isinstance(settings, dict) and settings:
        parts.append("settings " + ",".join(sorted(str(k) for k in settings)[:6]))
    if tool_name in ("personal_ai_knowledge", "memory"):
        for name in ("text", "summary", "content"):
            if isinstance(args.get(name), str) and args[name].strip():
                parts.append(args[name])
                break
    text = " ".join(parts)
    return turn_state.snippet(text, SUBJECT_MAX) if text else ""


def footer(writes: list[tuple[str, dict[str, Any]]], not_applied: list[tuple[str, dict[str, Any], str]],
           answer: str, removed: list[str] | None = None) -> str:
    if writes:
        lines = [HEADER]
        for tool_name, args in writes[:MAX_LINES]:
            label = TOOL_LABEL.get(tool_name, tool_name.removeprefix("personal_ai_"))
            about = subject(tool_name, args)
            lines.append(f"- {label} {turn_state.action_of(args) or '?'}" + (f": {about}" if about else ""))
        if len(writes) > MAX_LINES:
            lines.append(f"- and {len(writes) - MAX_LINES} more")
        # What a change removed on the side (2026-11-26: a replace deleted 샤워·저녁 and the footer showed only the
        # event_add). From the tool results, never from the model's text; never cut by MAX_LINES.
        for line in (removed or [])[:MAX_REMOVED]:
            lines.append(f"- {line}")
        if removed and len(removed) > MAX_REMOVED:
            # the side-effect lines are moves (Changed/Moved/Extended…) as well as removals (Removed…): say which (2026-11-26:
            # "그 밖에 지운 것 20건" when nothing was deleted)
            rest = removed[MAX_REMOVED:]
            deleted = sum(1 for line in rest if str(line).startswith(("Removed", "지움")))
            lines.append(f"- {len(rest)} more changes" + (f" ({deleted} of them removed)" if deleted else ""))
        return "\n".join(lines)
    unchanged = [x for x in not_applied if x[2] == "unchanged"]
    held = len(not_applied) - len(unchanged)
    if claims_change(answer):
        return NOTHING + (f" · {len(unchanged)} already as asked" if unchanged else "") + (
            f" · {held} waiting for your OK or failed" if held else "")
    if unchanged:
        return "🧾 Nothing changed in this answer (recorded by code: it was already as asked)"
    return ""


# The model's own imitation of the code footer (2026-11-26 Discord 18:58: "🧾 저장한 것", "🧾 이번 답에서 실제로 바뀐 것"
# written by Kelly next to the real one). Only the code record may carry 🧾.
_FAKE_HEAD = re.compile(r"^\s*(?:[*_>#]+\s*)?🧾")
_BULLET = re.compile(r"^\s*(?:[-•*·]|\d+[.)])\s+")


def strip_fake_footer(text: str) -> str:
    """Removes every line the model wrote that starts with 🧾, with the bullet lines right under it."""
    if "🧾" not in (text or ""):
        return text
    out: list[str] = []
    in_block = False
    for line in text.split("\n"):
        if _FAKE_HEAD.match(line):
            in_block = True
            continue
        if in_block and _BULLET.match(line):
            continue
        in_block = False
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _is_this_hook(callback: Any) -> bool:
    func = getattr(callback, "__func__", callback)
    return func is transform_llm_output or (
        getattr(func, "__name__", "") == "transform_llm_output"
        and str(getattr(func, "__module__", "")).endswith("change_summary"))


def _later_transforms() -> tuple[list[Callable], Callable | None, bool]:
    """(callbacks registered after this hook, Hermes's kwargs-filtering invoker, this hook is first)."""
    try:
        from hermes_cli import plugins as hermes_plugins  # type: ignore[import-not-found]
        manager = hermes_plugins.get_plugin_manager()
        callbacks = list(getattr(manager, "_hooks", {}).get(HOOK, []))
    except Exception:  # noqa: BLE001 - outside Hermes (tests) or an API change: no chaining
        return [], None, True
    mine = [i for i, cb in enumerate(callbacks) if _is_this_hook(cb)]
    if not mine:
        return [], None, True
    invoker = getattr(type(manager), "_invoke_hook_callback", None)
    return [cb for cb in callbacks[mine[0] + 1:] if not _is_this_hook(cb)], invoker, mine[0] == 0


_warned_not_first = False


def _run_later_transforms(text: str, payload: dict[str, Any]) -> str:
    global _warned_not_first
    callbacks, invoker, first = _later_transforms()
    if not first and not _warned_not_first:
        _warned_not_first = True
        logger.warning("another %s hook runs before the change summary; its note can hide this footer", HOOK)
    for callback in callbacks:
        try:
            kwargs = {**payload, "response_text": text}
            out = invoker(callback, kwargs) if invoker else callback(**kwargs)
        except Exception as err:  # noqa: BLE001 - another plugin's note must never cost the reply
            logger.info("chained %s callback skipped: %s", HOOK, type(err).__name__)
            continue
        if isinstance(out, str) and out:
            text = out
    return text


def transform_llm_output(response_text: str = "", session_id: str = "", turn_id: str = "", **kwargs: Any) -> str | None:
    """Hermes hook. Returns the answer with the footer, or None to leave it alone. Never raises."""
    try:
        if not isinstance(response_text, str) or not response_text.strip():
            return None
        cleaned = strip_fake_footer(response_text)
        if cleaned != response_text:
            logger.info("removed the model's own 🧾 lines from the answer")
        writes, not_applied = turn_state.LEDGER.summary(session_id or "", turn_id or "")
        made = turn_state.LEDGER.schedule_answers(session_id or "", turn_id or "")
        if made:
            # The schedule tool's answer comes from the calendar itself; the model's own words about it are dropped.
            writes = [w for w in writes if w[0] != turn_state.SCHEDULE_TOOL]
            not_applied = [w for w in not_applied if w[0] != turn_state.SCHEDULE_TOOL]
            extra = cleaned.strip() if (writes or turn_state.LEDGER.other_tools(session_id or "", turn_id or "")) else ""
            if re.fullmatch(r"(?i)(?:ok|okay|오케이|네|완료)?[.!]?", extra) or claims_change(extra) and not writes:
                extra = ""
            cleaned = "\n\n".join(made + ([extra] if extra else []))
        removed = turn_state.LEDGER.side_effects(session_id or "", turn_id or "")
        note = footer(writes, not_applied, "" if made and not writes else cleaned, removed)
        payload = {**kwargs, "session_id": session_id, "turn_id": turn_id}
        if made and not extra:      # course facts from the note store do not belong under a calendar change (H7, 2026-12-24)
            return f"{cleaned}\n\n{note}" if note else cleaned
        if not note:
            if cleaned == response_text and not made:
                return None
            return _run_later_transforms(cleaned, payload)
        if writes:
            logger.info("change summary: %d change(s) in this turn", len(writes))
        else:
            logger.info("change summary: the answer claims a change but none succeeded (%d not applied)", len(not_applied))
        text = _run_later_transforms(cleaned, payload)
        return (text.rstrip() + "\n\n" + note) if text.strip() else note
    except Exception:  # noqa: BLE001
        logger.warning("change summary failed", exc_info=True)
        return None
