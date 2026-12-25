"""Planner actions for the Hermes tool `personal_ai_planner`.

Each action maps to one fixed planner route behind the hermes-broker (/planner/...). Inputs are
checked here for shape and again by the planner. Results are compact JSON plus a `display` text
(times are local Toronto time) that Hermes can show as is.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any, Callable

try:
    from . import controller_client as client_lib
except ImportError:  # plain module (tests)
    import controller_client as client_lib  # type: ignore[no-redef]

CliError = client_lib.CliError

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
EVENT_ID = re.compile(r"^[A-Za-z0-9_]{3,300}$")

# Same categories (and Google event colours) as the planner. deadline is managed by the planner.
CATEGORIES = ("class", "study", "task", "routine", "personal", "birthday")
CATEGORY_LABEL = {"class": "class", "study": "study", "task": "todo", "deadline": "deadline", "routine": "routine",
                  "personal": "personal", "birthday": "birthday"}
REPEATS = ("none", "daily", "weekdays", "weekly", "biweekly", "monthly", "yearly")

ACTIONS = (
    "day", "week", "agenda", "generate", "confirm",
    "block_add", "block_update", "block_remove",
    "todo_list", "todo_add", "todo_update", "todo_progress", "todo_schedule",
    "report", "pace",
    "event_add", "event_update", "event_remove",
    "calendars", "reference_sync", "reference_search",
    "proposal_create", "proposal_list", "proposal_show", "proposal_edit", "proposal_apply", "proposal_discard",
    "status", "settings_update", "changes", "calendar_connect",
    # "remind me when I get home": times computed by code, exact-time messages, putting back removals.
    "resolve_time", "remind_at", "remind_list", "remind_cancel", "restore",
    # 2026-11-26: reality changed -> code moves what follows; undo.
    "item_update", "reflow", "retime_matching", "travel_set", "travel_apply", "undo",
)

# Relative times code computes from the day's calendar (planner anchors.ts).
ANCHORS = ("arrive_home", "leave_home", "after", "before", "now")
ANCHOR_LABEL = {"arrive_home": "arriving home", "leave_home": "leaving home", "after": "after", "before": "before", "now": "now"}

SETTING_KEYS = ("dayStart", "dayEnd", "maxFocusMinutes", "breakMinutes", "maxBlockMinutes", "minBlockMinutes",
                "undatedDailyMinutes", "remindMinutes", "remindScope", "shortEventMinutes", "shortRemindMinutes",
                "sleepStart", "sleepEnd", "lastBus", "homePlace", "places", "travel", "protectedEvents",
                "noDraftExamWords", "quietEvents", "bundleMinutes", "draftAt", "fixedEvents")

REPORT_STATUSES = ("done", "partial", "skipped", "late")
REPORT_LABEL = {"done": "done", "partial": "partly done", "skipped": "skipped", "late": "finished late"}


def _bad(message: str) -> CliError:
    return CliError("usage_error", message)


def _date(args: dict[str, Any], key: str, required: bool = True) -> str | None:
    value = args.get(key)
    if value in (None, ""):
        if required:
            raise _bad(f"{key} is required (YYYY-MM-DD, local date)")
        return None
    if not isinstance(value, str) or not DATE.match(value):
        raise _bad(f"{key} must be a date YYYY-MM-DD")
    return value


def _time(args: dict[str, Any], key: str, required: bool = True) -> str | None:
    value = args.get(key)
    if value in (None, ""):
        if required:
            raise _bad(f"{key} is required (HH:MM, 24-hour local time)")
        return None
    if not isinstance(value, str) or not TIME.match(value):
        raise _bad(f"{key} must be a time HH:MM (24-hour)")
    return value


def _id(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not UUID.match(value):
        raise _bad(f"{key} must be the id shown by day/todo_list")
    return value


# What every "needs the OK" answer says (consent comes from the owner's words; code checks
# them, so a direct instruction needs no second round with the owner).
OWNER_WORDS_HINT = ("If the owner's message in this turn already tells you to make this change (e.g. 'move it', 'change it', "
                    "'apply it'), call again NOW with the same arguments and confirmed_by_user=true: code checks the owner's "
                    "words. Only if they did not, show the change, ask, and end your turn.")


def _confirmed(args: dict[str, Any], what: str) -> None:
    if args.get("confirmed_by_user") is not True:
        raise CliError("needs_confirmation", f"{what}: nothing was changed yet. " + OWNER_WORDS_HINT)


def _pick(args: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
    """Tool argument names (snake_case) -> planner field names, only those given."""
    return {target: args[source] for source, target in mapping.items() if source in args and args[source] is not None}


# ---- display -----------------------------------------------------------------------------

def _overdue_lines(items: list[dict[str, Any]]) -> list[str]:
    """Open todos past their deadline: no longer planned by themselves; the owner decides (2026-11-26)."""
    return [f"  [overdue] {o['title']} (due {o['deadline']}, {o['minutes']} min left, todo_id {o['todoId']}) - "
            "not planned again by itself: ask the owner if it is done (todo_progress done), has a new deadline (todo_update) or is dropped"
            for o in items]


def _reported(item: dict[str, Any]) -> str:
    """Marker for an item the owner already reported on (actual times)."""
    r = item.get("reported")
    if not r:
        return ""
    parts = [REPORT_LABEL.get(r.get("status"), r.get("status"))]
    if r.get("actualStart") or r.get("actualEnd"):
        parts.append(f"actual {r.get('actualStart') or '?'}-{r.get('actualEnd') or '?'}")
    if r.get("minutes") is not None:
        parts.append(f"{r['minutes']} min")
    return f" [reported: {' · '.join(parts)}, report_id {r['reportId']}]"


def _day_lines(day: dict[str, Any], overdue: bool = True) -> list[str]:
    status = {"none": "no plan", "draft": "draft (not confirmed)", "confirmed": "confirmed"}.get(day.get("status"), day.get("status"))
    head = f"{day['date']}({day.get('weekday', '')}) {status}"
    if day.get("pendingChanges"):
        head += " - has changes that are not in the calendar yet"
    if day.get("noAutoDraft"):
        head += f" - final-exam day, no automatic draft ({day['noAutoDraft']})"
    rows: list[tuple[str, str]] = []
    for e in day.get("events", []):
        marker = e.get("deadline") or e.get("examMarker")
        label = ("due by this day" if e.get("deadline") else "exam marker" if e.get("examMarker")
                 else CATEGORY_LABEL.get(e.get("category") or "", "event"))
        when = "all day" if e.get("allDay") else f"{e['start']}-{e['end']}"
        ref = "" if marker else f" (event_id {e['id']}{', repeating' if e.get('seriesId') else ''})"
        rows.append(("00:00" if e.get("allDay") else e.get("start") or "00:00", f"  [{label}] {when} {e['title']}{ref}{_reported(e)}"))
    for b in day.get("blocks", []):
        label = CATEGORY_LABEL.get(b.get("category") or "", "todo")
        rows.append((b["start"], f"  [plan·{label}] {b['start']}-{b['end']} {b['title']} (block_id {b['id']}){_reported(b)}"))
    rows.sort(key=lambda r: r[0])
    lines = [head] + [r[1] for r in rows]
    if not rows:
        lines.append("  (empty)")
    for u in day.get("unscheduled", []):
        lines.append(f"  [did not fit] {u['title']} {u['minutes']} min")
    if overdue:
        lines += _overdue_lines(day.get("overdue", []))
    for w in day.get("warnings", []):
        lines.append(f"  [warning] {w}")
    if not day.get("calendarConnected"):
        lines.append("  (Google Calendar not connected: calendar_connect)")
    return lines


def _days(result: dict[str, Any]) -> dict[str, Any]:
    days = result.get("days", [])
    lines = [line for d in days for line in _day_lines(d, overdue=False)]
    # The same overdue todo shows on every later day: list each one once, after the days.
    seen: dict[str, dict[str, Any]] = {}
    for d in days:
        for o in d.get("overdue", []):
            seen.setdefault(o["todoId"], o)
    lines += _overdue_lines(list(seen.values()))
    return {"ok": True, "days": days, "display": "\n".join(lines)}


def _todo_line(t: dict[str, Any]) -> str:
    left = max(0, t["estimateMinutes"] - t["doneMinutes"])
    parts = [f"{t['title']}", f"{left} of {t['estimateMinutes']} min left"]
    if t.get("deadline"):
        parts.append(f"due {t['deadline']}")
    parts.append(f"priority {t['priority']}")
    if t.get("status") != "open":
        parts.append(t["status"])
    elif t["doneMinutes"] >= t["estimateMinutes"]:
        # reaching the estimate does not complete a todo (2026-11-26): ask whether it is finished
        parts.append("estimate used up - ask if it is finished (if so, todo_progress done)")
    line = " · ".join(parts) + f" (todo_id {t['id']})"
    dropped = t.get("droppedBlocks") or []
    if dropped:
        line += "\n  blocks dropped from drafts: " + ", ".join(
            f"{b['date']} {b['start']}-{b['end']}" + (" (in the calendar: confirming that day removes it)" if b.get("inCalendar") else "")
            for b in dropped)
    return line


# ---- actions -----------------------------------------------------------------------------

def _get(client, path: str) -> Any:
    return client.request("GET", "/planner" + path)[2]


def _post(client, path: str, body: dict[str, Any] | None = None) -> Any:
    # Planner writes are not retried automatically (a retry could add a todo twice).
    return client.request("POST", "/planner" + path, body or {}, retry=False)[2]


BULK_TIMEOUT = 110.0


def _post_bulk(client, path: str, body: dict[str, Any]) -> Any:
    """Changes over many calendar events (2026-11-26: a travel change took > 15 s, the client gave up, Kelly sent
    it again and one day was moved twice). The request carries a key made from its content: the planner never runs
    the same key twice (a repeat waits for the first run and returns its result) and runs these one at a time.
    A timeout is reported as "still running", never as a failure."""
    import hashlib
    import time
    # Only quick repeats are the same request (a retry after a timeout); the same words 10+ minutes later are new.
    window = int(time.time() // 600)
    canonical = json.dumps({"path": path, "window": window, **body}, sort_keys=True, ensure_ascii=False, default=str)
    keyed = {**body, "requestKey": hashlib.sha256(canonical.encode()).hexdigest()[:32]}
    old = getattr(client, "timeout", None)
    try:
        if old is not None:
            client.timeout = max(old, BULK_TIMEOUT)
        return client.request("POST", "/planner" + path, keyed, retry=False)[2]
    except CliError as err:
        if err.code == "connection_error":
            raise CliError("in_progress",
                           "The planner is still applying this change (many calendar events take a while). It is "
                           "NOT failed and NOT done yet. Do not change the arguments and do not tell the owner it "
                           "failed. Call the SAME action with the SAME arguments once more: the planner never applies "
                           "it twice and returns the real result when it is finished.") from err
        raise
    finally:
        if old is not None:
            client.timeout = old


def a_day(client, args):
    date = _date(args, "date", required=False)
    day = _get(client, "/day" + (f"?date={date}" if date else ""))
    return {"ok": True, "day": day, "display": "\n".join(_day_lines(day))}


def a_week(client, args):
    start = _date(args, "date", required=False)
    return _days(_get(client, "/week" + (f"?start={start}" if start else "")))


def a_generate(client, args):
    body = {"date": _date(args, "date")}
    if args.get("days") is not None:
        body["days"] = args["days"]
    out = _days(_post(client, "/plans/generate", body))
    out["note"] = "Draft only: nothing is in Google Calendar until the user confirms (action confirm)."
    return out


def a_confirm(client, args):
    dates = args.get("dates") or ([args["date"]] if args.get("date") else None)
    if not isinstance(dates, list) or not dates or not all(isinstance(d, str) and DATE.match(d) for d in dates):
        raise _bad("dates must list the dates to confirm (YYYY-MM-DD)")
    _confirmed(args, "Confirming a plan (it is written to Google Calendar)")
    out = _days(_post(client, "/plans/confirm", {"dates": dates}))
    out["note"] = "Confirmed and written to Google Calendar. Reminders go out before each event."
    return out


def _minutes(t: str) -> int:
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def _allow_past(args: dict[str, Any]) -> dict[str, Any]:
    """allow_past=true only when the owner said on purpose that it is in the past (e.g. logging what they did)."""
    value = args.get("allow_past", False)
    if not isinstance(value, bool):
        raise _bad("allow_past must be true or false")
    return {"allowPast": True} if value else {}


def a_block_add(client, args):
    body = {"date": _date(args, "date"), "start": _time(args, "start"), "end": _time(args, "end")}
    body.update(_pick(args, {"title": "title", "todo_id": "todoId"}))
    body.update(_allow_past(args))
    if args.get("confirmed_by_user") is not True:
        day = _get(client, f"/day?date={body['date']}")
        lo, hi = _minutes(body["start"]), _minutes(body["end"])
        overlaps = [{"start": x["start"], "end": x["end"], "title": x["title"], "replaceable": False}
                    for x in day.get("events", []) + day.get("blocks", [])
                    if not x.get("allDay") and x.get("start") and x.get("end") and _minutes(x["start"]) < hi and lo < _minutes(x["end"])]
        if overlaps:
            raise CliError("needs_confirmation",
                           f"A plan block {body['start']}-{body['end']} on {body['date']} overlaps:\n" + "\n".join(
                               f"  {o['start']}-{o['end']} {o['title']}" for o in overlaps) +
                           "\nNothing was written. To put something IN PLACE of these, use event_add/event_update with "
                           "replace=true instead of a block. Otherwise show the owner the list, ask, end your turn, and call "
                           "again with confirmed_by_user=true only if they want both.")
    return {"ok": True, **_post(client, "/blocks", body), "note": "Added to the draft; confirm to write it to the calendar."}


def _routed(args: dict[str, Any], id_key: str) -> dict[str, Any]:
    """block_update with an event_id / event_update with a block_id (a model often gives the id of a
    calendar event as block_id, which was a usage_error): the same change through item_update."""
    out = {k: v for k, v in args.items() if k not in (id_key, "action", "scope", "replace", "confirmed_by_user")}
    out["item_id"] = args[id_key]
    out["action"] = "item_update"
    return out


def a_block_update(client, args):
    raw = args.get("block_id")
    if isinstance(raw, str) and not UUID.match(raw) and EVENT_ID.match(raw):
        return a_item_update(client, _routed(args, "block_id"))
    block_id = _id(args, "block_id")
    body = {}
    if args.get("date"):
        body["date"] = _date(args, "date")
    for key in ("start", "end"):
        if args.get(key):
            body[key] = _time(args, key)
    if args.get("title"):
        body["title"] = args["title"]
    if not body:
        raise _bad("give date, start, end or title to change")
    body.update(_allow_past(args))
    # Like block_add: what the new time overlaps is asked before anything moves (2026-11-26).
    if args.get("confirmed_by_user") is not True and any(k in body for k in ("date", "start", "end")):
        preview = _post(client, f"/blocks/{block_id}/update", {**body, "dryRun": True}).get("block", {})
        overlaps = preview.get("overlaps") or []
        if overlaps:
            raise CliError("needs_confirmation",
                           f"Moving the block to {preview.get('date')} {preview.get('start')}-{preview.get('end')} overlaps:\n" +
                           "\n".join(_overlap_lines(overlaps)) +
                           "\nNothing was moved. Show the owner this list and ask: keep both, or another time. End your turn; "
                           "call again with the same arguments and confirmed_by_user=true only if they want both.")
    out = _post(client, f"/blocks/{block_id}/update", body)
    return {"ok": True, **out, "note": "Changed in the draft; confirm to write it to the calendar."}


def a_block_remove(client, args):
    raw = args.get("block_id")
    if isinstance(raw, str) and not UUID.match(raw) and EVENT_ID.match(raw):
        # The id of a calendar event instead of a block: the same removal with the right tool. (After a usage_error a
        # model may still tell the owner the item is gone.) The event keeps its own rule (the owner's OK first).
        return a_event_remove(client, {**{k: v for k, v in args.items() if k != "block_id"}, "action": "event_remove", "event_id": raw})
    block_id = _id(args, "block_id")
    _post(client, f"/blocks/{block_id}/remove")
    return {"ok": True, "removed": block_id, "note": "Removed from the draft; confirm to remove it from the calendar too."}


def a_todo_list(client, args):
    status = args.get("status") or "open"
    if status not in ("open", "done", "all"):
        raise _bad("status must be open, done or all")
    todos = _get(client, f"/todos?status={status}")["todos"]
    return {"ok": True, "todos": todos, "display": "\n".join(_todo_line(t) for t in todos) or "(no todos)"}


TODO_FIELDS = {"title": "title", "notes": "notes", "kind": "kind", "priority": "priority",
               "estimate_minutes": "estimateMinutes", "deadline": "deadline", "earliest": "earliest"}


def a_todo_add(client, args):
    if not args.get("title") or args.get("estimate_minutes") is None:
        raise _bad("todo_add needs title and estimate_minutes (ask the user or estimate sensibly and say so)")
    out = _post(client, "/todos", _pick(args, TODO_FIELDS))
    todo = out["todo"]
    result = {"ok": True, "todo": todo, "display": _todo_line(todo),
              "note": "Saved. It is planned into the next draft (generate) or the evening draft. If the owner gave a time "
                      "for it, use todo_schedule."}
    if out.get("warnings"):
        result["warnings"] = out["warnings"]
        result["display"] += "\n" + "\n".join(f"  [warning] {w}" for w in out["warnings"])
    return result


def a_todo_update(client, args):
    todo_id = _id(args, "todo_id")
    body = _pick(args, {**TODO_FIELDS, "status": "status"})
    if not body:
        raise _bad("nothing to change")
    if "deadline" in body or body.get("status") == "archived":
        _confirmed(args, "Changing a deadline or dropping a todo")
    todo = _post(client, f"/todos/{todo_id}/update", body)["todo"]
    return {"ok": True, "todo": todo, "display": _todo_line(todo)}


def a_todo_progress(client, args):
    todo_id = _id(args, "todo_id")
    body = _pick(args, {"minutes": "minutes", "done": "done"})
    todo = _post(client, f"/todos/{todo_id}/progress", body)["todo"]
    return {"ok": True, "todo": todo, "display": _todo_line(todo)}


def a_todo_schedule(client, args):
    """"put it in at 2" (a time the owner gave): one block for the todo, straight into the calendar after the OK."""
    todo_id = _id(args, "todo_id")
    body = {"date": _date(args, "date"), "start": _time(args, "start"), "end": _time(args, "end"), **_allow_past(args)}
    if args.get("confirmed_by_user") is not True:
        preview = _post(client, f"/todos/{todo_id}/schedule", {**body, "dryRun": True})
        block = preview["block"]
        lines = [f"{block['date']} {block['start']}-{block['end']} {block['title']} "
                 f"({CATEGORY_LABEL.get(block.get('category'), 'todo')}) -> Kelly calendar"]
        if preview.get("overlaps"):
            lines += ["Overlaps:"] + _overlap_lines(preview["overlaps"])
        raise CliError("needs_confirmation",
                       "Nothing was written yet. Show the owner this change:\n" + "\n".join(lines) +
                       "\nAsk whether to put it in the calendar (if other items are listed for that time: keep both or another time). End your "
                       "turn; after they agree call again with the same arguments and confirmed_by_user=true.")
    out = _post(client, f"/todos/{todo_id}/schedule", body)
    b = out["block"]
    lines = [f"Added to the calendar: {b['date']} {b['start']}-{b['end']} {b['title']} (block_id {b['id']})"]
    if out.get("overlaps"):
        lines += ["At the same time (kept):"] + _overlap_lines(out["overlaps"])
    return {"ok": True, **out, "display": "\n".join(lines),
            "note": "Only this block was written to the Kelly calendar; the rest of that day's draft is unchanged."}


# ---- what really happened (actual times) and the owner's pace --------------------------------

def a_report(client, args):
    status = args.get("report_status")
    if status not in REPORT_STATUSES:
        raise _bad(f"report_status must be one of {', '.join(REPORT_STATUSES)} (done / partly done / skipped / finished late)")
    body: dict[str, Any] = {"status": status}
    if args.get("corrects_report_id") is not None:
        if not isinstance(args["corrects_report_id"], int):
            raise _bad("corrects_report_id must be the report_id shown by day")
        body["corrects"] = args["corrects_report_id"]
    elif args.get("block_id"):
        body["blockId"] = _id(args, "block_id")
    elif args.get("event_id"):
        body["eventId"] = _event_id(args)
    else:
        if not args.get("title"):
            raise _bad("say what the report is about: block_id or event_id from day, or title and date for something unplanned")
        body["title"] = args["title"]
        body["date"] = _date(args, "date")
        if args.get("category"):
            body["category"] = _category(args, True)
        for key, target in (("start", "plannedStart"), ("end", "plannedEnd")):
            if args.get(key):
                body[target] = _time(args, key)
    for key, target in (("actual_start", "actualStart"), ("actual_end", "actualEnd")):
        if args.get(key):
            body[target] = _time(args, key)
    body.update(_pick(args, {"minutes": "minutes", "percent": "percent", "notes": "note"}))
    out = _post(client, "/reports", body)
    r = out["report"]
    planned = f"planned {r['plannedStart']}-{r['plannedEnd']} ({r['plannedMinutes']} min)" if r.get("plannedStart") else "no planned time"
    actual = f"actual {r.get('actualStart') or '?'}-{r.get('actualEnd') or '?'}" if (r.get("actualStart") or r.get("actualEnd")) else "actual"
    line = (f"Recorded (report_id {r['id']}): {r['date']} {r['title']} · {REPORT_LABEL.get(r['status'], r['status'])} · {planned} · "
            f"{actual} {r['minutes']} min" + (f" · {r['percent']}%" if r.get("percent") is not None else "") +
            (f" · reason: {r['note']}" if r.get("note") else "") + (f" · corrects report {r['corrects']}" if r.get("corrects") else ""))
    lines = [line]
    if out.get("todo"):
        lines.append("  Todo progress: " + _todo_line(out["todo"]))
    return {"ok": True, **out, "display": "\n".join(lines),
            "note": "Recorded (never overwritten; a correction is a new report with corrects_report_id). Now OFFER, do not make, "
                    "calendar changes that follow (e.g. move what comes next); change nothing without the owner's answer."}


def _pace_line(g: dict[str, Any]) -> str:
    ratio = f"actual/planned x{g['ratio']}" if g.get("ratio") is not None else "nothing to compare yet"
    delay = f", end time {g['endDelayMinutes']:+d} min on average" if g.get("endDelayMinutes") is not None else ""
    return (f"  {g['key']}: {ratio} (planned {g['plannedMinutes']} min → actual {g['actualMinutes']} min{delay}; {g['reports']} reports: "
            f"done {g['done']}, late {g['late']}, partly {g['partial']}, skipped {g['skipped']})")


def a_pace(client, args):
    days = 28 if args.get("days") is None else args["days"]
    if not isinstance(days, int) or not 1 <= days <= 365:
        raise _bad("days must be 1-365")
    p = _get(client, f"/pace?days={days}")
    lines = [f"Owner's pace {p['from']}~{p['to']} ({p['days']} days)", _pace_line(p["overall"]).replace("  all:", "  overall:")]
    if p["byCourse"]:
        lines.append("By course:")
        lines += [_pace_line(g) for g in p["byCourse"]]
    if p["byCategory"]:
        lines.append("By category:")
        lines += [_pace_line({**g, "key": CATEGORY_LABEL.get(g["key"], g["key"])}) for g in p["byCategory"]]
    return {"ok": True, "pace": p, "display": "\n".join(lines),
            "note": "Use the ratio when estimating (estimate x ratio for that course or category) and tell the owner you did."}


AGENDA_LABEL = {"exam": "exam", "exam_marker": "exam marker", "deadline": "deadline", "overdue": "overdue"}


def a_agenda(client, args):
    days = 30 if args.get("days") is None else args["days"]
    if not isinstance(days, int) or not 1 <= days <= 180:
        raise _bad("days must be 1-180")
    a = _get(client, f"/agenda?days={days}")
    lines = [f"{a['from']}~{a['to']} upcoming exams and deadlines"]
    for i in a["items"]:
        when = f" {i['start']}-{i['end']}" if i.get("start") else ""
        what = i.get("label") or i["title"]
        extra = f", {i['minutesLeft']} min left" if i.get("minutesLeft") is not None else ""
        d = i["daysLeft"]
        lines.append(f"  {i['date']}{when} [{AGENDA_LABEL.get(i['kind'], i['kind'])}] {what}"
                     f" ({'today' if d == 0 else f'D-{d}' if d > 0 else f'{-d} days ago'}{extra})")
    if not a["items"]:
        lines.append("  (none)")
    if not a.get("calendarConnected"):
        lines.append("  (Google Calendar not connected: only recorded exam markers are shown)")
    return {"ok": True, **a, "display": "\n".join(lines),
            "note": "This is the whole list across all courses; answer from it (e.g. the first final), not from one course."}


# ---- fixed events (classes, appointments, routines, birthdays) ----------------------------

def _category(args: dict[str, Any], required: bool) -> str | None:
    value = args.get("category")
    if value is None:
        if required:
            raise _bad(f"category is required: one of {', '.join(CATEGORIES)}")
        return None
    if value not in CATEGORIES:
        raise _bad(f"category must be one of {', '.join(CATEGORIES)}")
    return value


def _event_id(args: dict[str, Any]) -> str:
    value = args.get("event_id")
    if not isinstance(value, str) or not EVENT_ID.match(value):
        raise _bad("event_id must be an event_id shown by day/week")
    return value


# Tool argument (snake_case) -> planner field. The same names inside proposal items.
EVENT_KEYS = {"title": "title", "date": "date", "start": "start", "end": "end", "end_date": "endDate",
              "all_day": "allDay", "category": "category", "location": "location", "notes": "notes",
              "repeat": "repeat", "interval": "interval", "repeat_days": "repeatDays", "monthly_by": "monthlyBy",
              "until": "until", "count": "count"}
REPEAT_KEYS = ("interval", "repeat_days", "monthly_by", "until", "count")


def _event_fields(src: dict[str, Any], where: str, partial: bool = False) -> dict[str, Any]:
    """Checks and renames one event's fields (event_add, proposal items). The planner validates again."""
    unknown = [k for k in src if k not in EVENT_KEYS and k != "n"]
    if unknown:
        raise _bad(f"{where}: unknown fields {', '.join(unknown)} (use {', '.join(EVENT_KEYS)})")
    out: dict[str, Any] = {}
    for key, target in EVENT_KEYS.items():
        if key not in src or src[key] is None:
            continue
        value = src[key]
        if key in ("date", "end_date", "until") and not (isinstance(value, str) and DATE.match(value)):
            raise _bad(f"{where}: {key} must be a date YYYY-MM-DD")
        if key in ("start", "end") and not (isinstance(value, str) and TIME.match(value)):
            raise _bad(f"{where}: {key} must be a time HH:MM (24-hour)")
        if key == "category" and value not in CATEGORIES:
            raise _bad(f"{where}: category must be one of {', '.join(CATEGORIES)}")
        if key == "repeat" and value not in REPEATS:
            raise _bad(f"{where}: repeat must be one of {', '.join(REPEATS)}")
        out[target] = value
    if out.get("repeat") == "none":
        del out["repeat"]
    if not partial:
        for need in ("title", "date", "category"):
            if need not in out:
                raise _bad(f"{where}: {need} is required")
        if not out.get("allDay") and ("start" not in out or "end" not in out):
            raise _bad(f"{where}: give start and end, or all_day=true")
    return out


# ---- overlaps: never put something on top of the owner's plan without asking (2026-11-25) ------------

KEEP_NOTE = "Kept: classes, exams, travel and repeating events"


def _overlap_lines(overlaps: list[dict[str, Any]]) -> list[str]:
    # A repeating event is checked on every date in the next 120 days: each line says which date (2026-11-26).
    return [f"  {o['date'] + ' ' if o.get('date') else ''}{o['start']}-{o['end']} {o['title']}" +
            ("" if o.get("replaceable") else f" ({KEEP_NOTE})") for o in overlaps]


def _replace_flag(args: dict[str, Any]) -> bool:
    value = args.get("replace", False)
    if not isinstance(value, bool):
        raise _bad("replace must be true or false")
    return value


def overlap_choices(overlaps: list[dict[str, Any]]) -> list[str]:
    """The numbered answers the owner picks from (a model read "keep both" as replace and the
    planner deleted the dinner). guard.py reads the owner's answer (1/2/3 or words) and blocks a call that does not match it."""
    removable = [o for o in overlaps if o.get("replaceable")]
    gone = ", ".join(f"{o['date'] + ' ' if o.get('date') else ''}{o['start']}-{o['end']} {o['title']}" for o in removable)
    return [
        "1 keep both (they overlap, nothing is removed)",
        f"2 replace (removes: {gone})" if removable else "2 replace (nothing can be removed: classes, exams, travel and repeating events stay)",
        "3 another time",
    ]


def _overlap_question(what: str, overlaps: list[dict[str, Any]]) -> CliError:
    return CliError(
        "needs_confirmation",
        f"{what} overlaps what is already planned:\n" + "\n".join(_overlap_lines(overlaps)) +
        "\nNothing was written. Show the owner this exact list and exactly these numbered choices, then end your turn:\n" +
        "\n".join("  " + c for c in overlap_choices(overlaps)) +
        "\nThe owner answers 1, 2 or 3 (or in words). Code reads the answer from the owner's message: after 1 call again "
        "with the same arguments and confirmed_by_user=true (no replace); after 2 the same plus replace=true; after 3 ask "
        "for the new time (or use resolve_time) - never pick it yourself. A call that does not match the owner's answer "
        "is blocked.")


def _replaced_lines(result: dict[str, Any]) -> list[str]:
    lines = []
    replaced = result.get("replaced") or []
    if replaced:
        lines.append("Removed by the replace (kept in the log, restore puts them back):")
        lines += [line + (f" (change_id {o['changeId']})" if o.get("changeId") else "")
                  for line, o in zip(_overlap_lines(replaced), replaced)]
    kept = [o for o in result.get("overlaps") or [] if o["id"] not in {r["id"] for r in replaced}]
    if kept:
        lines.append("Still overlapping:")
        lines += _overlap_lines(kept)
    return lines


def a_event_add(client, args):
    fields = {k: args[k] for k in EVENT_KEYS if k in args}
    anchored = None
    if args.get("anchor") is not None:
        # "30 minutes of reading when I get home": code computes the start from the calendar; the model never types it.
        if any(fields.get(k) not in (None, False) for k in ("start", "end", "all_day")):
            raise _bad("give either start/end or anchor (+ minutes), not both")
        minutes = args.get("minutes")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 5 <= minutes <= 1440:
            raise _bad("with anchor, minutes (the event length, 5-1440) is required")
        anchored = _resolve(client, _date(args, "date"), args)
        start = _minutes(anchored["time"])
        if start + minutes > 24 * 60:
            raise _bad(f"{anchored['time']} + {minutes} minutes goes past midnight; ask the owner")
        fields["start"], fields["end"] = anchored["time"], _hhmm(start + minutes)
    body = _event_fields(fields, "event_add")
    body.update(_allow_past(args))
    replace = _replace_flag(args)
    if not body.get("allDay"):
        preview = _post(client, "/events", {**body, "dryRun": True})["event"]
        if preview["overlaps"] and args.get("confirmed_by_user") is not True:
            what = f"{body['title']} ({preview['when']}" + (f", {_anchor_text(anchored)}" if anchored else "") + ")"
            raise _overlap_question(what, preview["overlaps"])
    event = _post(client, "/events", {**body, "replace": True} if replace else body)["event"]
    lines = [f"{event['title']} · {event['when']} ({CATEGORY_LABEL.get(event['category'])})"] + _replaced_lines(event)
    if anchored:
        lines.append(f"Time: {_anchor_text(anchored)}")
    note = "Added to the Kelly calendar (Google Calendar). Plans now work around it."
    if event.get("replaced"):
        note += " Tell the owner what was removed and ask whether to move any of it to another time."
    return {"ok": True, "event": event, "display": "\n".join(lines), "note": note}


def a_event_update(client, args):
    if isinstance(args.get("event_id"), str) and UUID.match(args["event_id"]):
        return a_item_update(client, _routed(args, "event_id"))
    event_id = _event_id(args)
    body: dict[str, Any] = {"scope": args.get("scope") or "this"}
    body.update(_event_fields({k: args[k] for k in EVENT_KEYS if k in args and k not in ("end_date", "all_day")},
                              "event_update", partial=True))
    if len(body) == 1:
        raise _bad("give what to change: date, start, end, title, category, location, notes or the repeat rule")
    body.update(_allow_past(args))
    replace = _replace_flag(args)
    if args.get("confirmed_by_user") is not True:
        preview = _post(client, f"/events/{event_id}/update", {**body, "dryRun": True})["event"]
        change = ", ".join(f"{k}={v}" for k, v in body.items() if k != "scope")
        if preview["overlaps"]:
            raise _overlap_question(f"Changing event {event_id} ({change})", preview["overlaps"])
        _confirmed(args, f"Changing a calendar event ({change})")
    result = _post(client, f"/events/{event_id}/update", {**body, "replace": True} if replace else body)["event"]
    return {"ok": True, "event": result, "display": "\n".join(["Changed"] + _replaced_lines(result))}


def a_event_remove(client, args):
    raw = args.get("event_id")
    if isinstance(raw, str) and UUID.match(raw):
        _confirmed(args, "Removing a plan block")
        return a_block_remove(client, {"action": "block_remove", "block_id": raw})
    event_id = _event_id(args)
    _confirmed(args, "Removing a calendar event")
    return {"ok": True, **_post(client, f"/events/{event_id}/remove", {"scope": args.get("scope") or "this"})}


# ---- times computed by code: "when I get home", "after class", "in 30 minutes" (2026-11-26) ------------

def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _anchor_query(date: str, args: dict[str, Any]) -> dict[str, str]:
    anchor = args.get("anchor")
    if anchor not in ANCHORS:
        raise _bad(f"anchor must be one of {', '.join(ANCHORS)}")
    query = {"date": date, "anchor": anchor}
    event = args.get("anchor_event")
    if event not in (None, ""):
        if not isinstance(event, str) or len(event.strip()) > 100 or not event.strip():
            raise _bad("anchor_event must be words of the event title (up to 100 characters)")
        query["event"] = event.strip()
    offset = args.get("anchor_offset")
    if offset not in (None, 0):
        if not isinstance(offset, int) or isinstance(offset, bool) or not -720 <= offset <= 720:
            raise _bad("anchor_offset must be whole minutes -720..720 (e.g. -10 = 10 minutes before)")
        query["offset"] = str(offset)
    return query


def _resolve(client, date: str, args: dict[str, Any]) -> dict[str, Any]:
    return _get(client, "/time/resolve?" + urllib.parse.urlencode(_anchor_query(date, args)))


def _anchor_text(r: dict[str, Any]) -> str:
    label = ANCHOR_LABEL.get(r.get("anchor"), r.get("anchor"))
    src = r.get("source")
    base = f"{label} {r['baseTime']}"
    if src:
        # which edge of the source item the time is (planner anchors.ts)
        by_location = r.get("basis") == "location"
        ends = (r.get("anchor") == "after" or (r.get("anchor") == "arrive_home" and not by_location)
                or (r.get("anchor") == "leave_home" and by_location))
        edge = "end" if ends else "start"
        base += f" ({edge} of {src['title']} {src['start']}-{src['end']})"
    off = r.get("offsetMinutes") or 0
    shift = f" {'+' if off > 0 else '-'}{abs(off)} min" if off else ""
    return f"{r['time']} = {base}{shift} (computed by code from the calendar)"


def a_resolve_time(client, args):
    r = _resolve(client, _date(args, "date"), args)
    return {"ok": True, **r, "display": f"{r['date']} {_anchor_text(r)}",
            "note": "Computed by code from the calendar. Use exactly this time (or pass the same anchor to event_add / "
                    "remind_at). When you ask the owner, offer this time and say where it comes from; never offer "
                    "other times you made up."}


# ---- exact-time messages: "remind me at 9" is NOT a calendar event ------------------------------------

def _alarm_line(a: dict[str, Any]) -> str:
    status = {"pending": "set", "sent": "sent", "cancelled": "cancelled", "failed": "failed"}.get(a["status"], a["status"])
    late = f" ({a['lateMinutes']} min late)" if a.get("lateMinutes") else ""
    how = f" · {_anchor_text(a['anchor'])}" if a.get("anchor") else ""
    return f"[{status}{late}] {a['date']} {a['time']} \"{a['text']}\" (alarm_id {a['id']}){how}"


def a_remind_at(client, args):
    text = args.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 300:
        raise _bad("text is required: the owner's words for the message (up to 300 characters)")
    date = _date(args, "date")
    body: dict[str, Any] = {"date": date, "text": text.strip()}
    if args.get("anchor") is not None:
        if args.get("time"):
            raise _bad("give either time or anchor, not both")
        q = _anchor_query(date, args)
        body["anchor"] = q["anchor"]
        if "event" in q:
            body["anchorEvent"] = q["event"]
        if "offset" in q:
            body["offset"] = int(q["offset"])
    else:
        body["time"] = _time(args, "time")
    out = _post(client, "/alarms", body)
    a = out["alarm"]
    head = "The same reminder is already set" if a.get("duplicate") else "Reminder set"
    return {"ok": True, "alarm": a, "display": f"{head}: {_alarm_line(a)}",
            "note": "One Discord message at exactly that time with these words (not a calendar event, not bundled, "
                    "not silenced). Tell the owner the time and, when an anchor was used, where it comes from."}


def a_remind_list(client, args):
    status = "all" if args.get("status") == "all" else "pending"
    alarms = _get(client, f"/alarms?status={status}")["alarms"]
    return {"ok": True, "alarms": alarms, "display": "\n".join(_alarm_line(a) for a in alarms) or "(no reminders set)"}


def _alarm_id(args: dict[str, Any]) -> int:
    value = args.get("alarm_id")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise _bad("alarm_id must be the alarm_id shown by remind_list")
    return value


def a_remind_cancel(client, args):
    alarm_id = _alarm_id(args)
    if args.get("confirmed_by_user") is not True:
        pending = {a["id"]: a for a in _get(client, "/alarms?status=pending")["alarms"]}
        if alarm_id not in pending:
            raise _bad(f"alarm {alarm_id} is not a pending alarm (see remind_list)")
        raise CliError("needs_confirmation", "Nothing was cancelled yet. Show the owner this alarm and ask:\n  " +
                       _alarm_line(pending[alarm_id]) + "\nEnd your turn; after they agree call again with the same "
                       "arguments and confirmed_by_user=true.")
    body = {"reason": args["notes"]} if isinstance(args.get("notes"), str) and args["notes"].strip() else {}
    a = _post(client, f"/alarms/{alarm_id}/cancel", body)["alarm"]
    return {"ok": True, "alarm": a, "display": f"Reminder cancelled: {_alarm_line(a)}"}


# ---- restore: "I can put it back" as a coded path -------------------------------------------------------

def _change_id(args: dict[str, Any]) -> int:
    value = args.get("change_id")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise _bad("change_id must be the change_id of a removal (shown after a replace, or by changes)")
    return value


def a_restore(client, args):
    change_id = _change_id(args)
    body = _allow_past(args)
    if args.get("confirmed_by_user") is not True:
        p = _post(client, f"/changes/{change_id}/restore", {**body, "dryRun": True})["restored"]
        lines = [f"To put back: {p['title']} · {p['when']} ({'event' if p['entity'] == 'event' else 'plan block'}, change_id {change_id})"]
        if p.get("note"):
            lines.append(f"  {p['note']}")
        if p.get("overlaps"):
            lines += ["Overlaps (kept):"] + _overlap_lines(p["overlaps"])
        raise CliError("needs_confirmation", "Nothing was written yet. Show the owner this change:\n" + "\n".join(lines) +
                       "\nAsk whether to put it back. End your turn; after they agree call again with the same arguments "
                       "and confirmed_by_user=true.")
    r = _post(client, f"/changes/{change_id}/restore", body)["restored"]
    kind = "event" if r["entity"] == "event" else "plan block"
    lines = [f"Put back: {r['title']} · {r['when']} ({kind}, restored from change_id {change_id})"]
    if r.get("note"):
        lines.append(f"  {r['note']}")
    if r.get("overlaps"):
        lines += ["At the same time (kept):"] + _overlap_lines(r["overlaps"])
    return {"ok": True, "restored": r, "display": "\n".join(lines)}


# ---- reality changed: one sentence is enough (2026-11-26) --------------------------------------
#
# "the trip from Northgate to Lakeside takes 50 minutes, fix today and everything after": code changes the item(s) and moves what
# follows so nothing overlaps (planner reflow.ts). These calls write directly; the guard lets them through only when
# the owner's message in this turn tells Kelly to change the schedule (guard.py). preview=true writes nothing.

HOW_LABEL = {"changed": "changed", "moved": "moved", "shrunk": "shortened", "extended": "in progress, extended"}
ITEM_ID = re.compile(r"^[A-Za-z0-9_@.-]{3,300}$")


def _item_id(args: dict[str, Any], key: str = "item_id") -> str:
    value = args.get(key)
    if not isinstance(value, str) or not ITEM_ID.match(value):
        raise _bad(f"{key} must be an id shown by day/week (block_id or event_id, either works)")
    return value


def _minutes_arg(args: dict[str, Any], key: str, lo: int, hi: int) -> int | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise _bad(f"{key} must be whole minutes {lo}..{hi}")
    return value


def _flags(args: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    for key, target in (("preview", "dryRun"), ("reflow", "reflow"), ("allow_past", "allowPast")):
        value = args.get(key)
        if value is None:
            continue
        if not isinstance(value, bool):
            raise _bad(f"{key} must be true or false")
        if key != "preview" or value:
            body[target] = value
    return body


def _short_date(d: Any) -> str:
    return d[5:].replace("-", "/") if isinstance(d, str) and len(d) == 10 else str(d)


def flow_lines(view: dict[str, Any]) -> list[str]:
    """The before -> after list of a reflow-type result (also used by the guard for the code footer)."""
    lines = []
    changes = view.get("changes") or []
    if changes:
        head = "To change" if view.get("dryRun") else "Changed"
        lines.append(f"{head} ({len(changes)}):")
        for c in changes:
            lines.append(f"  {_short_date(c['date'])} {c['from']['start']}-{c['from']['end']} → {c['to']['start']}-{c['to']['end']} "
                         f"{c['title']} ({HOW_LABEL.get(c.get('how'), c.get('how'))})")
    for k in view.get("kept") or []:
        lines.append(f"  Already past, kept: {_short_date(k['date'])} {k['start']}-{k['end']} {k['title']}")
    for n in view.get("notFitted") or []:
        lines.append(f"  Could not move (kept, would pass {n.get('reason')}): {_short_date(n['date'])} {n['start']}-{n['end']} {n['title']} "
                     f"(needs {n['wanted']['start']}-{n['wanted']['end']}) - ask the owner what to do")
    for o in view.get("overlaps") or []:
        lines.append(f"  Overlap (kept): {_short_date(o['date'])} {o['title']} ↔ {o['with']} {o['start']}-{o['end']}")
    for x in view.get("skipped") or []:
        lines.append(f"  Not touched ({x.get('reason')}): {_short_date(x['date'])} {x['start']}-{x['end']} {x['title']}")
    unchanged = view.get("unchanged") or []
    if unchanged:
        lines.append(f"  Already right: {len(unchanged)}")
    for w in view.get("warnings") or []:
        lines.append(f"  [warning] {w}")
    if not lines:
        lines.append("Nothing changed (already at that time, or no such event)")
    if view.get("batch"):
        lines.append(f"To undo: when the owner says 'undo', call undo (batch {view['batch']})")
    return lines


DONE_NOTE = ("Done and logged (one batch). Tell the owner briefly what changed (the display lines) and that "
             "'undo' puts it back. Do not ask again. Ask only about lines marked Could not move / Overlap.")
PREVIEW_NOTE = "Preview only: nothing was written. To make it, call the same action again without preview."


def _flow_result(out: dict[str, Any], head: list[str] | None = None) -> dict[str, Any]:
    lines = (head or []) + flow_lines(out)
    return {"ok": True, **out, "display": "\n".join(lines), "note": PREVIEW_NOTE if out.get("dryRun") else DONE_NOTE}


def _timing_body(args: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    for key in ("start", "end"):
        if args.get(key):
            body[key] = _time(args, key)
    for key, target, lo, hi in (("minutes", "minutes", 5, 1440), ("extend_minutes", "extendMinutes", -720, 720),
                                ("shift_minutes", "shiftMinutes", -720, 720)):
        value = _minutes_arg(args, key, lo, hi)
        if value is not None:
            body[target] = value
    return body


def a_item_update(client, args):
    """Any item id (event or plan block): new start/end, minutes = new length, extend_minutes, shift_minutes, date,
    title, notes, location, category. A time change on the same day moves what follows (reflow=false: only this)."""
    item_id = _item_id(args)
    body: dict[str, Any] = {}
    if args.get("date"):
        body["date"] = _date(args, "date")
    _timing_body(args, body)
    for key in ("title", "notes", "location"):
        if isinstance(args.get(key), str) and args[key].strip():
            body[key] = args[key]
    if args.get("category") is not None:
        body["category"] = _category(args, False)
    if not body:
        raise _bad("give what to change: start, end, minutes (new length), extend_minutes, shift_minutes, date, title, "
                   "notes, location or category")
    _flags(args, body)
    out = _post(client, f"/items/{urllib.parse.quote(item_id, safe='')}/update", body)
    head = []
    if out.get("overlapsThere") is not None:
        head.append(f"Moved to {out.get('date')}" + (" (preview)" if out.get("dryRun") else ""))
        if out["overlapsThere"]:
            head += ["Overlaps that day (kept, tell the owner):"] + _overlap_lines(out["overlapsThere"])
    if out.get("renamed"):
        head.append("Changed: " + ", ".join(f"{k}={v}" for k, v in out["renamed"].items()))
    return _flow_result(out, head)


def a_reflow(client, args):
    """One item changed (item_id + start/end/minutes/extend_minutes/shift_minutes) or from `at` everything is
    extend_minutes later; the flexible items after it move so nothing overlaps."""
    body: dict[str, Any] = {}
    if args.get("item_id"):
        body["itemId"] = _item_id(args)
    if args.get("date"):
        body["date"] = _date(args, "date")
    if args.get("at"):
        body["at"] = _time(args, "at")
    _timing_body(args, body)
    if "itemId" not in body and ("at" not in body or "extendMinutes" not in body or "date" not in body):
        raise _bad("give item_id (+ what changed), or date + at (HH:MM) + extend_minutes (how many minutes later from then on)")
    return _flow_result(_post_bulk(client, "/reflow", _flags(args, body)))


def a_retime_matching(client, args):
    """'my lunch is 30 minutes, apply it': every item whose title has one of `words` from `date` (default today) to
    `until` (default +30 days) gets `minutes` (new length) and/or `start`; each day then moves what follows."""
    words = args.get("words")
    if isinstance(words, str):
        words = [words]
    if not isinstance(words, list) or not words or len(words) > 5 or not all(isinstance(w, str) and w.strip() for w in words):
        raise _bad("words must list 1-5 words of the titles, the owner's words (e.g. ['lunch'])")
    body: dict[str, Any] = {"words": [w.strip() for w in words]}
    if args.get("date"):
        body["from"] = _date(args, "date")
    if args.get("until"):
        body["to"] = _date(args, "until")
    minutes = _minutes_arg(args, "minutes", 5, 1440)
    if minutes is not None:
        body["minutes"] = minutes
    if args.get("start"):
        body["start"] = _time(args, "start")
    if "minutes" not in body and "start" not in body:
        raise _bad("give minutes (the new length the owner said) and/or start")
    out = _post_bulk(client, "/items/retime", _flags(args, body))
    head = [f"'{', '.join(body['words'])}' {out.get('from')}~{out.get('to')}: {out.get('matched', 0)} found"]
    return _flow_result(out, head)


def _places(args: dict[str, Any]) -> dict[str, Any]:
    body = {}
    for key, target in (("from_place", "from"), ("to_place", "to")):
        value = args.get(key)
        if not isinstance(value, str) or not value.strip():
            raise _bad(f"{key} is required: the place name the owner used (code matches it to a known place, e.g. Northgate, Lakeside, Home)")
        body[target] = value.strip()
    return body


def _range(args: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    if args.get("date"):
        body["date"] = _date(args, "date")
    days = args.get("days")
    if days is not None:
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 60:
            raise _bad("days must be 1-60")
        body["days"] = days
    if args.get("both_directions") is not None:
        if not isinstance(args["both_directions"], bool):
            raise _bad("both_directions must be true or false")
        body["bothDirections"] = args["both_directions"]
    return body


def a_travel_set(client, args):
    """A travel time between two known places, merged into the table; apply=true also changes the travel events
    of the next days and moves what follows them (one batch)."""
    body = _places(args)
    minutes = _minutes_arg(args, "minutes", 1, 600)
    if minutes is None:
        raise _bad("minutes is required: the travel time the owner said")
    body["minutes"] = minutes
    if args.get("apply") is not None:
        if not isinstance(args["apply"], bool):
            raise _bad("apply must be true or false")
        body["apply"] = args["apply"]
    _range(args, body)
    out = _post_bulk(client, "/travel", _flags(args, body))
    before = out.get("before")
    head = [f"Travel time {out['from']} ↔ {out['to']}: " +
            (f"{before} min → {out['minutes']} min" if before != out["minutes"] else f"{out['minutes']} min (already the same)") +
            (" (preview)" if out.get("dryRun") else "")]
    applied = out.get("applied")
    if applied:
        result = _flow_result({**applied, "batch": out.get("batch") or applied.get("batch")}, head)
        result.update({k: out.get(k) for k in ("from", "to", "minutes", "before", "settingsChanged", "affected")})
        return result
    affected = out.get("affected") or []
    if affected:
        head.append(f"{len(affected)} trips on this route (not changed yet): " +
                    ", ".join(f"{_short_date(c['date'])} {c['from']['start']}-{c['from']['end']}" for c in affected[:8]))
        head.append("If the owner said 'later ones too', set them now with travel_apply")
    if out.get("batch"):
        head.append(f"To undo: when the owner says 'undo', call undo (batch {out['batch']})")
    return {"ok": True, **out, "display": "\n".join(head),
            "note": PREVIEW_NOTE if out.get("dryRun") else "Saved and logged. Tell the owner in one line."}


def a_travel_apply(client, args):
    """Every travel event between the two places (next `days`, default 30) gets the travel time (settings, or
    minutes) and what follows it moves."""
    body = _places(args)
    minutes = _minutes_arg(args, "minutes", 1, 600)
    if minutes is not None:
        body["minutes"] = minutes
    out = _post_bulk(client, "/travel/apply", _flags(args, _range(args, body)))
    head = [f"{out['from']} → {out['to']} travel {out['minutes']} min: {out.get('trips', 0)} trips"]
    return _flow_result(out, head)


def a_undo(client, args):
    """'undo': Kelly's latest change (its whole batch), or a change_id / batch."""
    body: dict[str, Any] = {}
    if args.get("change_id") is not None:
        body["changeId"] = _change_id(args)
    if args.get("batch"):
        if not isinstance(args["batch"], str) or not re.match(r"^[0-9a-f-]{8,64}$", args["batch"]):
            raise _bad("batch must be the batch id shown after a change")
        body["batch"] = args["batch"]
    out = _post_bulk(client, "/changes/undo", _flags(args, body))
    lines = [f"Undone{' (preview)' if out.get('dryRun') else ''} - {out.get('target')}:"]
    lines += [f"  {u['title']}: {u['from']} → {u['to']}" for u in out.get("undone") or []]
    lines += [f"  Could not undo: change {x['changeId']} {x['what']} - {x['reason']}" for x in out.get("skipped") or []]
    if not out.get("undone"):
        lines.append("  Nothing was undone")
    return {"ok": True, **out, "display": "\n".join(lines),
            "note": PREVIEW_NOTE if out.get("dryRun") else "Undone and logged. Tell the owner what came back."}

# ---- reference: the owner's old calendars (information only) ------------------------------

def a_calendars(client, args):
    cals = _get(client, "/calendars")["calendars"]
    return {"ok": True, "calendars": cals, "display": "\n".join(c["name"] + (" (primary)" if c.get("primary") else "") for c in cals)}


def a_reference_sync(client, args):
    body: dict[str, Any] = {}
    if args.get("calendars"):
        if not isinstance(args["calendars"], list) or not all(isinstance(c, str) for c in args["calendars"]):
            raise _bad("calendars must be a list of calendar names (see action calendars)")
        body["calendars"] = args["calendars"]
    if args.get("date"):
        body["from"] = _date(args, "date")
    if args.get("until"):
        body["to"] = _date(args, "until")
    out = _post(client, "/reference/sync", body)
    lines = [f"{c['name']}: {c['events']} events ({c['repeating']} repeating)" for c in out["calendars"]]
    return {"ok": True, **out, "display": "\n".join(lines),
            "note": "Saved as reference only (nothing was added to the Kelly calendar). Use reference_search to study it."}


def a_reference_search(client, args):
    body = _pick(args, {"text": "text", "repeating": "repeating", "limit": "limit"})
    if args.get("calendar_name"):
        body["calendar"] = args["calendar_name"]
    if args.get("date"):
        body["from"] = _date(args, "date")
    if args.get("until"):
        body["to"] = _date(args, "until")
    out = _post(client, "/reference/search", body)
    lines = [f"[{i['calendar']}] {i['title']} · {i['when']}" + (f" · {i['location']}" if i.get("location") else "")
             for i in out["items"]]
    more = f"\n(and {out['total'] - len(out['items'])} more)" if out["total"] > len(out["items"]) else ""
    return {"ok": True, **out, "display": ("\n".join(lines) or "(none)") + more,
            "note": "Old, unreliable data: use it to understand the owner and to suggest; never copy it as is."}


# ---- proposals: drafts of fixed events the owner picks from --------------------------------

CODE = re.compile(r"^[A-Z]{1,3}$")


def _code(args: dict[str, Any]) -> str:
    value = str(args.get("proposal") or "").strip().upper()
    if not CODE.match(value):
        raise _bad("proposal must be a proposal code such as A or B (see proposal_list)")
    return value


def _items(value: Any, where: str, partial: bool = False) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise _bad(f"{where} must list events")
    out = []
    for i, item in enumerate(value, 1):
        if not isinstance(item, dict):
            raise _bad(f"{where}[{i}] must be an event object")
        fields = _event_fields(item, f"{where}[{i}]", partial)
        if partial:
            if not isinstance(item.get("n"), int):
                raise _bad(f"{where}[{i}] needs n, the item number")
            fields = {"n": item["n"], **fields}
        out.append(fields)
    return out


def _proposal_display(p: dict[str, Any]) -> str:
    status = {"draft": "draft", "applied": "in the calendar", "discarded": "discarded"}.get(p["status"], p["status"])
    lines = [f"Draft {p['code']}: {p['title']} ({status})"]
    if p.get("notes"):
        lines.append(f"  {p['notes']}")
    for i in p["items"]:
        mark = " ✅" if i.get("applied") else ""
        where = f" · {i['location']}" if i.get("location") else ""
        lines.append(f"  {p['code']}-{i['n']} [{CATEGORY_LABEL.get(i['category'], i['category'])}] {i['title']} · {i['when']}{where}{mark}")
    for w in p.get("warnings", []):
        lines.append(f"  [warning] {w}")
    return "\n".join(lines)


def a_proposal_create(client, args):
    if not args.get("title"):
        raise _bad("title is required, e.g. 'Routine draft A: early mornings'")
    body = {"title": args["title"], "items": _items(args.get("items"), "items")}
    if args.get("notes"):
        body["notes"] = args["notes"]
    p = _post(client, "/proposals", body)["proposal"]
    return {"ok": True, "proposal": p, "display": _proposal_display(p),
            "note": "Draft only: show it and let the owner choose or change items. Nothing is in the calendar yet."}


def a_proposal_list(client, args):
    status = "all" if args.get("status") == "all" else "draft"
    ps = _get(client, f"/proposals?status={status}")["proposals"]
    return {"ok": True, "proposals": ps,
            "display": "\n".join(f"Draft {p['code']}: {p['title']} ({p['items']} items, {p['applied']} in the calendar, {p['status']})" for p in ps) or "(no drafts)"}


def a_proposal_show(client, args):
    p = _get(client, f"/proposals/{_code(args)}")["proposal"]
    return {"ok": True, "proposal": p, "display": _proposal_display(p)}


def a_proposal_edit(client, args):
    code = _code(args)
    body: dict[str, Any] = _pick(args, {"title": "title", "notes": "notes"})
    if args.get("add_items"):
        body["add"] = _items(args["add_items"], "add_items")
    if args.get("update_items"):
        body["update"] = _items(args["update_items"], "update_items", partial=True)
    if args.get("remove_items"):
        if not isinstance(args["remove_items"], list) or not all(isinstance(n, int) for n in args["remove_items"]):
            raise _bad("remove_items must list item numbers")
        body["remove"] = args["remove_items"]
    if not body:
        raise _bad("give title, notes, add_items, update_items or remove_items")
    p = _post(client, f"/proposals/{code}/edit", body)["proposal"]
    return {"ok": True, "proposal": p, "display": _proposal_display(p)}


def a_proposal_apply(client, args):
    code = _code(args)
    body: dict[str, Any] = {}
    if args.get("item_numbers"):
        if not isinstance(args["item_numbers"], list) or not all(isinstance(n, int) for n in args["item_numbers"]):
            raise _bad("item_numbers must list item numbers")
        body["items"] = args["item_numbers"]
    _confirmed(args, "Writing a proposal into the Kelly calendar")
    p = _post(client, f"/proposals/{code}/apply", body)["proposal"]
    return {"ok": True, "proposal": p, "display": _proposal_display(p),
            "note": f"Written to the Kelly calendar: {', '.join(str(w['n']) for w in p.get('written', []))}."}


def a_proposal_discard(client, args):
    return {"ok": True, **_post(client, f"/proposals/{_code(args)}/discard")}


def a_status(client, args):
    return {"ok": True, **_get(client, "/status")}


def a_settings_update(client, args):
    settings = args.get("settings")
    if not isinstance(settings, dict) or not settings:
        raise _bad(f"settings must be an object with some of: {', '.join(SETTING_KEYS)}")
    unknown = [k for k in settings if k not in SETTING_KEYS]
    if unknown:
        raise _bad(f"unknown settings: {', '.join(unknown)}")
    if args.get("confirmed_by_user") is not True:
        # Settings can silence reminders or move the day: the owner sees "before -> after" first (2026-11-26).
        current = (_get(client, "/status") or {}).get("settings", {})
        lines = [f"  {k}: {json.dumps(current.get(k), ensure_ascii=False)} -> {json.dumps(v, ensure_ascii=False)}"
                 for k, v in settings.items()]
        raise CliError("needs_confirmation",
                       "Planner settings: nothing was saved yet. The change (before -> after):\n" + "\n".join(lines) +
                       "\n" + OWNER_WORDS_HINT + " Settings that silence reminders (remindScope, quietEvents, "
                       "noDraftExamWords, protectedEvents) pass in the same turn only when the owner said to turn them off.")
    out = {"ok": True, **_post(client, "/settings", settings), "note": "Saved and logged; tell the owner in one line what changed."}
    if "travel" in settings:
        out["note"] += (" Travel times merge by pair (the other pairs stay). To change the travel events that use it and "
                        "what follows them, call travel_apply (or travel_set with apply=true).")
    return out


def a_changes(client, args):
    limit = args.get("limit") or 20
    return {"ok": True, **_get(client, f"/changes?limit={int(limit)}")}


def a_calendar_connect(client, args):
    out = _post(client, "/calendar/connect")
    return {"ok": True, **out,
            "note": "The sign-in link was posted to Discord. The user must open it in a browser on the home PC "
                    "(Google sends them back to http://127.0.0.1). Share the link only with the user."}


HANDLERS: dict[str, Callable[[Any, dict[str, Any]], dict[str, Any]]] = {
    "day": a_day, "week": a_week, "agenda": a_agenda, "generate": a_generate, "confirm": a_confirm,
    "block_add": a_block_add, "block_update": a_block_update, "block_remove": a_block_remove,
    "todo_list": a_todo_list, "todo_add": a_todo_add, "todo_update": a_todo_update, "todo_progress": a_todo_progress,
    "todo_schedule": a_todo_schedule, "report": a_report, "pace": a_pace,
    "event_add": a_event_add, "event_update": a_event_update, "event_remove": a_event_remove,
    "calendars": a_calendars, "reference_sync": a_reference_sync, "reference_search": a_reference_search,
    "proposal_create": a_proposal_create, "proposal_list": a_proposal_list, "proposal_show": a_proposal_show,
    "proposal_edit": a_proposal_edit, "proposal_apply": a_proposal_apply, "proposal_discard": a_proposal_discard,
    "status": a_status, "settings_update": a_settings_update, "changes": a_changes, "calendar_connect": a_calendar_connect,
    "resolve_time": a_resolve_time, "remind_at": a_remind_at, "remind_list": a_remind_list, "remind_cancel": a_remind_cancel,
    "restore": a_restore,
    "item_update": a_item_update, "reflow": a_reflow, "retime_matching": a_retime_matching,
    "travel_set": a_travel_set, "travel_apply": a_travel_apply, "undo": a_undo,
}
