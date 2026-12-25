"""Tests for Kelly's turn record (turn_log.py) and the backfill of old conversations (2026-12-21).

    python -m unittest discover -s services/hermes-integration/tests -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIR = ROOT / "plugins" / "personal-ai-controller"


def load(name: str, path: Path, package: bool = False):
    spec = importlib.util.spec_from_file_location(name, path, submodule_search_locations=[str(PLUGIN_DIR)] if package else None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


plugin = load("personal_ai_controller_turnlog_test", PLUGIN_DIR / "__init__.py", True)
backfill = load("backfill_turns_test", ROOT / "scripts" / "backfill_turns.py")
guard, turn_log = plugin.guard, plugin.turn_log
PLANNER = "personal_ai_planner"
REPLACED = {"ok": True, "display": "가방 · 11/26(목) 21:00–21:05", "event": {"id": "e1", "title": "가방", "replaced": [
    {"date": "2026-11-26", "title": "샤워·저녁", "start": "20:30", "end": "21:30"}]}}


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "turns"
        self.env = mock.patch.dict(os.environ, {"PERSONAL_AI_TURN_LOG_DIR": str(self.dir)})
        self.env.start()
        self.saved = (guard.TURNS, guard.GATE)
        guard.TURNS = plugin.turn_state.TurnLedger()
        guard.GATE = guard.ConfirmationGate(clock=lambda: 1000.0)

    def tearDown(self):
        guard.TURNS, guard.GATE = self.saved
        self.env.stop()
        self.tmp.cleanup()

    def events(self):
        return [json.loads(x) for f in sorted(self.dir.glob("*.jsonl")) for x in f.read_text(encoding="utf-8").splitlines()]

    def test_a_turn_is_written_step_by_step(self):
        ids = {"session_id": "s", "turn_id": "t"}
        turn_log.pre_llm_call(**ids, user_message="[Thu 2026-11-26 08:27:26 EST] 중복되게해줘", platform="discord", model="m")
        turn_log.post_tool_call(**ids, tool_name=PLANNER, args={"action": "event_add", "title": "가방", "replace": True}, result=json.dumps(REPLACED))
        turn_log.post_llm_call(**ids, assistant_response="반영했어.\n\n🧾 이번 답에서 실제로 바뀐 것")
        start, tool, end = self.events()
        self.assertEqual((start["text"], start["platform"]), ("중복되게해줘", "discord"))
        self.assertEqual((tool["status"], tool["action"], tool["args"]), ("changed", "event_add", {"title": "가방", "replace": True}))
        self.assertEqual(tool["changes"], ["가방 · 11/26(목) 21:00–21:05", "Removed (replaced): 샤워·저녁 2026-11-26 20:30-21:30"])
        self.assertTrue(end["claims"])

    def test_the_guard_records_what_it_blocked_and_why(self):
        guard.pre_llm_call(session_id="s", turn_id="t", user_message="northgate에서 50분 걸려")
        out = guard.pre_tool_call(tool_name=PLANNER, args={"action": "settings_update", "settings": {"travel": []}}, session_id="s", turn_id="t")
        self.assertEqual(out["action"], "block")
        event = self.events()[-1]
        self.assertEqual((event["status"], event["why"], event["message"]), ("blocked", "confirmation", out["message"]))

    def test_a_record_that_cannot_be_written_changes_nothing(self):
        Path(self.tmp.name, "file").write_text("x")
        with mock.patch.dict(os.environ, {"PERSONAL_AI_TURN_LOG_DIR": str(Path(self.tmp.name, "file", "turns"))}):
            guard.pre_llm_call(session_id="s", turn_id="t", user_message="안녕")
            out = guard.pre_tool_call(tool_name=PLANNER, args={"action": "settings_update", "settings": {}}, session_id="s", turn_id="t")
            self.assertEqual(out["action"], "block")
            self.assertIsNone(turn_log.post_tool_call(tool_name=PLANNER, args={}, result="{}", session_id="s", turn_id="t"))

    def test_secrets_are_not_written(self):
        ids = {"session_id": "s", "turn_id": "t"}
        key = "sk-" + "a" * 40
        turn_log.pre_llm_call(**ids, user_message=f"내 키는 {key}")
        turn_log.post_tool_call(**ids, tool_name="personal_ai_worker_login", args={"action": "code", "code": "ABCD-1234", "x": {"api_key": "zzz"}},
                                result='{"ok": true}')
        text = json.dumps(self.events(), ensure_ascii=False)
        for secret in (key, "ABCD-1234", "zzz"):
            self.assertNotIn(secret, text)
        self.assertTrue(self.events()[-1]["hideText"])


class FolderOfAnotherOwnerTest(unittest.TestCase):
    def test_the_file_still_gets_its_mode_and_nothing_fails(self):
        """The backfill made the folder from the host, so Hermes may not chmod it (2026-12-23)."""
        done = []

        def chmod(path, mode):
            if path.suffix != ".jsonl":
                raise PermissionError
            done.append(mode)
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HERMES_HOME": home}), mock.patch.object(Path, "chmod", chmod):
            turn_log.append({"e": "start", "sid": "s", "turn": "t"})
            self.assertEqual(len(list(Path(home).rglob("*.jsonl"))), 1)
        self.assertEqual(done, [0o644])


class JudgeTest(unittest.TestCase):
    def status(self, tool, result, **args):
        return turn_log.judge(tool, args, json.dumps(result))["status"]

    def test_status_comes_from_the_result(self):
        self.assertEqual(self.status(PLANNER, {"ok": True}, action="day"), "read")
        self.assertEqual(self.status(PLANNER, {"ok": True, "changes": []}, action="block_update"), "unchanged")
        self.assertEqual(self.status(PLANNER, {"ok": True, "changes": [], "dryRun": True}, action="reflow"), "preview")
        self.assertEqual(self.status(PLANNER, {"ok": False, "error": {"code": "needs_confirmation", "message": "overlaps"}}, action="event_add"), "needs_answer")
        self.assertEqual(self.status(PLANNER, {"ok": False, "error": {"code": "conflict", "message": "x"}}, action="confirm"), "failed")
        self.assertEqual(turn_log.judge(PLANNER, {"action": "event_add"}, "not json")["status"], "failed")

    def test_every_guard_message_has_a_reason(self):
        source = (PLUGIN_DIR / "guard.py").read_text(encoding="utf-8") + (PLUGIN_DIR / "harness.py").read_text(encoding="utf-8")
        for words, _ in turn_log._BLOCK_REASONS:
            self.assertIn(words, " ".join(source.replace('"\n', "").split()).replace(' "', " ").replace('f"', ""), words)

    def test_a_settings_change_shows_the_whole_new_value(self):
        # 2026-11-26: one travel pair was sent and the other pairs were gone; "설정 travel" alone hid that
        pair = {"from": "Northgate", "to": "Lakeside", "minutes": 50}
        out = turn_log.judge(PLANNER, {"action": "settings_update", "settings": {"travel": [pair]}},
                             json.dumps({"ok": True, "settings": {"travel": [pair], "dayStart": "07:00"}}))
        self.assertEqual(out["changes"], ['setting travel → [{"from": "Northgate", "to": "Lakeside", "minutes": 50}]'])

    def test_a_saved_fact_is_shown_whole(self):
        text = "For exams and quizzes, add an all-day deadline event on the due date. " * 2
        out = turn_log.judge("personal_ai_knowledge", {"action": "fact_add", "page": "preferences", "text": text}, '{"ok": true, "id": "x"}')
        self.assertEqual(out["changes"], [f"preferences: {text}"])

    def test_clarify_keeps_the_offered_choices(self):
        out = turn_log.judge("clarify", {}, json.dumps({"responses": [{"question": "몇 시?", "choices_offered": ["19:00", "21:00"], "user_response": "21:00"}]}))
        self.assertEqual(out["display"], "몇 시? [19:00 / 21:00] → 21:00")

    def test_claims_are_kellys_own_words(self):
        claims = lambda text: turn_log.end_event("s", "t", text)["claims"]
        self.assertTrue(claims("구인공고는 뺐고, 그 자리는 아직 비워두는 상태야."))   # 2026-11-26, block_remove had failed
        self.assertFalse(claims("아직 안 뺐어."))
        self.assertFalse(claims("확인해줘.\n\n🧾 저장했어"))


class BackfillTest(unittest.TestCase):
    def build(self, rows, until=float("inf")):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.db"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE sessions (id, source, model)")
            db.execute("INSERT INTO sessions VALUES ('s', 'discord', 'm')")
            db.execute(f"CREATE TABLE messages ({backfill.COLUMNS})")
            for i, (role, at, content, calls, call_id, summary) in enumerate(rows, 1):
                db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?)", (i, "s", role, content, call_id, json.dumps(calls) if calls else None, None, at, summary))
            db.commit()
            db.close()
            return [e for _, e in backfill.build(path, until)]

    CALL = [{"id": "c1", "function": {"name": PLANNER, "arguments": '{"action": "event_add", "title": "가방"}'}}]
    TURN = [("user", 1.0, "넣어줘", None, None, 0), ("assistant", 2.0, "", CALL, None, 0),
            ("tool", 3.0, json.dumps(REPLACED), None, "c1", 0), ("assistant", 4.0, "넣었어", None, None, 0)]

    def test_compaction_copies_are_not_counted_twice(self):
        copies = [("user", 1.0, "[Thu 2026-11-26 08:27:26 EST] 넣어줘", None, None, 0), ("assistant", 9.0, "", self.CALL, None, 0),
                  ("tool", 9.0, "[personal_ai_planner] action=event_add (900 chars result)", None, "c1", 0), ("assistant", 9.0, "넣었어", None, None, 0),
                  ("user", 9.0, "[CONTEXT COMPACTION — REFERENCE ONLY] ...", None, None, 1)]
        new = [("user", 10.0, "고마워", None, None, 0), *copies, ("assistant", 11.0, "응", None, None, 0)]
        events = self.build([*self.TURN, *new])
        self.assertEqual([e["e"] for e in events], ["start", "tool", "end", "start", "end"])
        self.assertEqual(events[1]["status"], "changed")
        self.assertEqual(events[-1]["answer"], "응")

    def test_a_shortened_result_is_unknown_not_guessed(self):
        rows = list(self.TURN)
        rows[2] = ("tool", 3.0, "[personal_ai_planner] action=event_add (900 chars result)", None, "c1", 0)
        self.assertEqual(self.build(rows)[1]["status"], "unknown")

    def test_turns_the_live_record_has_are_left_out(self):
        self.assertEqual(self.build([*self.TURN, ("user", 50.0, "안녕", None, None, 0)], until=40.0)[-1]["answer"], "넣었어")


if __name__ == "__main__":
    unittest.main()
