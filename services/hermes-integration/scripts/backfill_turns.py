"""Writes Kelly's past conversations as turn records, the format turn_log.py writes live (2026-12-21).

    python services/hermes-integration/scripts/backfill_turns.py            show what would be written
    python services/hermes-integration/scripts/backfill_turns.py --write    write data/hermes/personal-ai/turns/backfill-<day>.jsonl

Reads a temporary copy of data/hermes/state.db; the database itself is never opened. Only its own backfill-* files
are written, and an existing one is replaced by the same (or a longer) history. Turns that the live record already
has are left out.

Hermes stores a conversation again after every context compaction (the summary, then copies of the last messages),
and shortens old tool results. So: rows seen before are skipped, summaries are skipped, and a shortened result is
recorded as "unknown", never guessed.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "personal-ai-controller"))
import turn_log  # noqa: E402
import turn_state  # noqa: E402

COLUMNS = "id, session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp, _compressed_summary"


def read_rows(state_db: Path) -> tuple[list[dict], dict[str, dict]]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(state_db) + suffix)
            if source.exists():
                shutil.copy(source, Path(tmp) / ("state.db" + suffix))
        db = sqlite3.connect(Path(tmp) / "state.db")
        try:
            db.row_factory = sqlite3.Row
            rows = [dict(r) for r in db.execute(f"SELECT {COLUMNS} FROM messages ORDER BY session_id, id")]
            sessions = {r["id"]: dict(r) for r in db.execute("SELECT id, source, model FROM sessions")}
        finally:
            db.close()
    return rows, sessions


def shortened(content: str, tool_name: str) -> bool:
    return content.startswith(f"[{tool_name}]") or content.startswith(f"[{tool_name} output demoted")


def session_events(sid: str, rows: list[dict], platform: str, model: str) -> list[tuple[float, dict]]:
    """(time, event) in conversation order."""
    out: list[tuple[float, dict]] = []
    seen_users: set[tuple[float, str]] = set()
    seen_texts: dict[str, int] = {}      # assistant text -> number of compactions when first seen
    seen_calls: set[tuple[str, str, str]] = set()
    calls: dict[str, list[tuple[str, dict]]] = {}
    seen_results: set[tuple[str, str]] = set()
    compactions = 0
    replaying = False                    # inside the copies a compaction wrote
    turn = ""
    answer: tuple[float, str] | None = None

    def close() -> None:
        nonlocal answer
        if turn:
            # A turn without an answer (interrupted) has no end record, as in the live log.
            if answer:
                out.append((answer[0], turn_log.end_event(sid, turn, answer[1])))
        answer = None

    for row in rows:
        content, at = row["content"] or "", float(row["timestamp"])
        if row["_compressed_summary"] or content.startswith("[CONTEXT COMPACTION"):
            compactions += 1
        elif row["role"] == "user":
            text = turn_state.message_text(content)
            key = (round(at, 1), text)
            if key in seen_users:
                replaying = True
                continue
            replaying = False
            seen_users.add(key)
            close()
            turn = f"db:{row['id']}"
            out.append((at, turn_log.start_event(sid, turn, content, platform, model)))
        elif row["role"] == "assistant":
            for call in json.loads(row["tool_calls"] or "[]"):
                function = call.get("function") or {}
                key = (str(call.get("id")), str(function.get("name")), str(function.get("arguments")))
                if key in seen_calls:
                    continue
                seen_calls.add(key)
                try:
                    args = json.loads(function.get("arguments") or "{}")
                except ValueError:
                    args = {}
                calls.setdefault(key[0], []).append((key[1], args if isinstance(args, dict) else {}))
            if content.strip() and turn:
                if content in seen_texts and (replaying or seen_texts[content] != compactions):
                    continue   # the copy a compaction made
                seen_texts.setdefault(content, compactions)
                answer = (at, content)
        elif row["role"] == "tool" and turn:
            call_id = str(row["tool_call_id"])
            waiting = calls.get(call_id)
            if (call_id, content) in seen_results or not waiting:
                continue
            seen_results.add((call_id, content))
            name, args = waiting.pop(0)   # parallel calls can share one id: results come in call order
            if shortened(content, name):
                write = turn_state.is_write(name, args) or turn_state.is_memory_write(name, args)
                outcome = {"write": write, "status": "unknown" if write else "read"}
            else:
                outcome = turn_log.judge(name, args, content)
            out.append((at, turn_log.tool_event(sid, turn, name, args, outcome)))
    close()
    return out


def live_start(folder: Path) -> float:
    """Time of the first live record: from then on turn_log.py keeps the history itself."""
    first = float("inf")
    for path in folder.glob("[0-9]*.jsonl") if folder.is_dir() else []:
        with open(path, encoding="utf-8") as f:
            for text in f:
                try:
                    first = min(first, datetime.fromisoformat(json.loads(text)["at"].replace("Z", "+00:00")).timestamp())
                    break
                except (ValueError, KeyError):
                    continue
    return first


def build(state_db: Path, until: float = float("inf")) -> list[tuple[float, dict]]:
    rows, sessions = read_rows(state_db)
    by_session: dict[str, list[dict]] = {}
    for row in rows:
        by_session.setdefault(row["session_id"], []).append(row)
    events: list[tuple[float, dict]] = []
    for sid, own in by_session.items():
        info = sessions.get(sid, {})
        found = session_events(sid, own, info.get("source") or "", info.get("model") or "")
        late = {e["turn"] for at, e in found if e["e"] == "start" and at >= until}
        events += [(at, e) for at, e in found if e["turn"] not in late]
    return events


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-db", type=Path, default=ROOT / "data" / "hermes" / "state.db")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "hermes" / "personal-ai" / "turns")
    parser.add_argument("--write", action="store_true")
    options = parser.parse_args()
    events = build(options.state_db, live_start(options.out))
    days: dict[str, list[str]] = {}
    for at, event in events:
        when = datetime.fromtimestamp(at, timezone.utc)
        days.setdefault(f"{when:%Y-%m-%d}", []).append(turn_log.line(event, when))
    print("turns by platform:", dict(Counter(e["platform"] for _, e in events if e["e"] == "start")))
    print("tool calls by status:", dict(Counter(e["status"] for _, e in events if e["e"] == "tool")))
    if options.write:
        options.out.mkdir(parents=True, exist_ok=True)
        for day, lines in sorted(days.items()):
            target = options.out / f"backfill-{day}.jsonl"
            part = target.with_suffix(".part")
            part.write_text("".join(lines), encoding="utf-8", newline="\n")
            part.replace(target)
    print(("written: " if options.write else "would write: ") + ", ".join(f"backfill-{d}.jsonl ({len(x)})" for d, x in sorted(days.items())))


if __name__ == "__main__":
    main()
