"""Regression tests for the 2026-11-26 08:26 incident (Discord, agent.log 13:26-13:27 UTC, planner change_log 493-494).

The owner wrote "오늘 내가 집에 도착할시간에 나한태 가방에 손집이 달라고 알림 보내줘". Kelly offered invented times in clarify
(19:00/20:00/21:00; the calendar's "이동 → 집 (10번)" ended at 20:30), the owner clicked 21:00, Kelly added a 5-minute event
at 21:00, and on "중복되게해줘" (= keep both) called event_add with confirmed_by_user=true AND replace=true, so the planner
deleted "샤워·저녁". The footer listed only the event_add. These tests replay that with the code harnesses (harness.py,
guard.py, planner_client.py, change_summary.py).

    python -m unittest discover -s services/hermes-integration/tests -v
"""

from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "plugins" / "personal-ai-controller"
_spec = importlib.util.spec_from_file_location("personal_ai_controller_incident_test", PLUGIN_DIR / "__init__.py",
                                               submodule_search_locations=[str(PLUGIN_DIR)])
plugin = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = plugin
_spec.loader.exec_module(plugin)
guard = plugin.guard
turn_state = plugin.turn_state
harness = plugin.harness
cs = plugin.change_summary
planner_client = plugin.planner_client

PLANNER = "personal_ai_planner"
REQUEST = "오늘 내가 집에 도착할시간에 나한태 가방에 손집이 달라고 알림 보내줘"
# The exact clarify call and result of the incident (Hermes state.db messages 1007-1008).
CLARIFY_ARGS = {"questions": [
    {"question": "집에 도착할 시간은 몇 시로 설정할까요?", "choices": ["오늘 19:00", "오늘 20:00", "오늘 21:00", "직접 입력"], "multi_select": False},
    {"question": "알림 문구를 어떻게 보낼까요?", "choices": ["가방에 손집이 달라고", "가방 좀 잡아달라고", "직접 입력"], "multi_select": False}]}
CLARIFY_RESULT = {"responses": [
    {"question": "집에 도착할 시간은 몇 시로 설정할까요?", "choices_offered": ["오늘 19:00", "오늘 20:00", "오늘 21:00", "직접 입력"],
     "status": "answered", "user_response": "오늘 21:00"},
    {"question": "알림 문구를 어떻게 보낼까요?", "choices_offered": ["가방에 손집이 달라고", "가방 좀 잡아달라고", "직접 입력"],
     "status": "answered", "user_response": "가방에 손집이 달라고"}], "outcome": "submitted"}
# The exact event_add arguments of the incident (message 1009, then 1014 with the two flags).
INCIDENT_ADD = {"action": "event_add", "title": "가방에 손집이 달라고", "date": "2026-11-26", "start": "21:00", "end": "21:05",
                "category": "personal"}
SHOWER = {"kind": "event", "date": "2026-11-26", "id": "rlg3tmp9i8mab26geagp54gqpk", "title": "샤워·저녁", "start": "20:30",
          "end": "21:30", "category": "routine", "location": "집", "repeating": False, "replaceable": True}
NEEDS_CONFIRMATION = {"ok": False, "error": {"code": "needs_confirmation", "message": "overlaps ..."}}


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class IncidentTurns(unittest.TestCase):
    """Drives the Hermes hooks like the real turns: pre_llm_call per owner message, pre/post_tool_call per call."""

    def setUp(self):
        self._saved = (guard.TURNS, guard.GATE, guard.TIMES, turn_state.LEDGER)
        guard.TURNS = turn_state.LEDGER = turn_state.TurnLedger()
        guard.GATE = guard.ConfirmationGate(clock=Clock())
        guard.TIMES = harness.SessionTimes()
        self.session = "20261126_132633_3a7c46b5"
        self.n = 0

    def tearDown(self):
        guard.TURNS, guard.GATE, guard.TIMES, turn_state.LEDGER = self._saved

    def turn(self, message):
        self.n += 1
        self.turn_id = f"{self.session}:{self.n}"
        guard.pre_llm_call(session_id=self.session, turn_id=self.turn_id,
                           user_message=f"[Thu 2026-11-26 08:2{self.n}:34 EST] {message}")

    def call(self, tool, args, result=None):
        blocked = guard.pre_tool_call(tool_name=tool, args=args, session_id=self.session, turn_id=self.turn_id)
        if blocked is None:
            guard.post_tool_call(tool_name=tool, args=args, result=json.dumps(result if result is not None else {"ok": True}),
                                 session_id=self.session, turn_id=self.turn_id)
        return blocked

    def footer(self, answer="반영했어."):
        return cs.transform_llm_output(response_text=answer, session_id=self.session, turn_id=self.turn_id)


class ReplaceIntentTest(IncidentTurns):
    """A. replace=true only when the owner's answer says replace; checked by code from the owner's message."""

    def preview_then(self, answer, args=None):
        args = args or {"action": "event_add", "title": "가방 정리", "date": "2026-11-26", "start": "21:00", "end": "21:30",
                        "category": "personal"}
        self.turn("오늘 21시에 가방 정리 일정 넣어줘")
        self.assertIsNone(self.call(PLANNER, args, NEEDS_CONFIRMATION))
        self.turn(answer)
        return args

    def test_incident_keep_both_with_replace_is_blocked_then_the_call_without_replace_passes(self):
        args = self.preview_then("중복되게해줘")
        with self.assertLogs("personal_ai.guard", "INFO") as logs:
            blocked = self.call(PLANNER, {**args, "confirmed_by_user": True, "replace": True})
        self.assertEqual(blocked["action"], "block")
        self.assertIn("keep both", blocked["message"])
        self.assertIn("WITHOUT replace", blocked["message"])
        self.assertTrue(any("decision=blocked:owner-said-keep" in line and '"중복되게해줘"' in line for line in logs.output), logs.output)
        # the preview the owner answered is not used up by the blocked call
        with self.assertLogs("personal_ai.guard", "INFO") as logs:
            self.assertIsNone(self.call(PLANNER, {**args, "confirmed_by_user": True},
                                        {"ok": True, "event": {"id": "e1", "replaced": []}}))
        self.assertTrue(any("decision=allowed:keep" in line for line in logs.output))
        self.assertTrue(any("confirmation accepted" in line for line in logs.output))

    def test_the_exact_incident_call_is_blocked(self):
        self.turn(REQUEST)
        self.turn("중복되게해줘")
        blocked = self.call(PLANNER, {**INCIDENT_ADD, "confirmed_by_user": True, "replace": True})
        self.assertIn("keep both", blocked["message"])

    def test_numbered_answers(self):
        cases = [("2", True, None), ("2번", True, None), ("2 대체", True, None), ("대체해줘", True, None),
                 ("1", True, "keep both"), ("1 둘 다 두기", True, "keep both"), ("둘 다 둬", True, "keep both"),
                 ("샤워는 지우지 마", True, "keep both"), ("3", True, "another time"), ("다른 시간으로 해줘", True, "another time"),
                 ("응", True, "1 keep both"), ("넣어줘", True, "1 keep both"),
                 ("대체해줘", False, "no replace=true"), ("2", False, "no replace=true"), ("바꿔줘", False, "no replace=true"),
                 ("3", False, "another time"),
                 ("1", False, None), ("응", False, None), ("중복되게해줘", False, None), ("그대로 두고 넣어", False, None)]
        for answer, replace, expected in cases:
            with self.subTest(answer=answer, replace=replace):
                guard.GATE = guard.ConfirmationGate(clock=Clock())
                args = self.preview_then(answer)
                call = {**args, "confirmed_by_user": True, **({"replace": True} if replace else {})}
                blocked = self.call(PLANNER, call, {"ok": True, "event": {"id": "e1", "replaced": []}})
                if expected is None:
                    self.assertIsNone(blocked)
                else:
                    self.assertIsNotNone(blocked)
                    self.assertIn(expected, blocked["message"])

    def test_owner_message_not_seen_blocks_replace_only(self):
        self.turn("오늘 21시에 가방 정리 일정 넣어줘")
        args = {"action": "event_update", "event_id": "evt123abc", "start": "21:00"}
        self.call(PLANNER, args, NEEDS_CONFIRMATION)
        self.turn_id = "no-pre-llm-call-turn"   # Hermes did not pass the owner's message for this turn
        blocked = self.call(PLANNER, {**args, "confirmed_by_user": True, "replace": True})
        self.assertIn("could not be read", blocked["message"])

    def test_intent_classifier(self):
        ri = harness.replace_intent
        self.assertEqual(ri("중복되게해줘")["keep"], True)
        self.assertEqual(ri("2")["choice"], "2")
        self.assertIsNone(ri("2시에 넣어줘")["choice"])
        self.assertIsNone(ri("1.5시간")["choice"])
        self.assertEqual(ri("don't remove it"), {"replace": False, "keep": True, "move": False, "choice": None})
        self.assertEqual(ri("replace it")["replace"], True)
        self.assertTrue(ri("시간 바꿔줘")["move"])
        self.assertFalse(ri("시간 바꿔줘")["replace"])


class TimeSourceTest(IncidentTurns):
    """B. Times only from the owner or from code; relative words need resolve_time."""

    def test_incident_invented_21_is_blocked_and_resolve_time_20_30_is_allowed(self):
        self.turn(REQUEST)
        # the clarify with invented options: the click does not make 21:00 the owner's time
        with self.assertLogs("personal_ai.guard", "INFO") as logs:
            self.assertIsNone(self.call("clarify", CLARIFY_ARGS, CLARIFY_RESULT))
        self.assertTrue(any("clarify answer not counted" in line for line in logs.output))
        # "알림" as a 5-minute event: use remind_at
        blocked = self.call(PLANNER, dict(INCIDENT_ADD))
        self.assertIn("remind_at", blocked["message"])
        # remind_at with the invented time: blocked (the owner said "도착")
        blocked = self.call(PLANNER, {"action": "remind_at", "date": "2026-11-26", "time": "21:00", "text": "가방에 손집이 달라고"})
        self.assertIn('"도착"', blocked["message"])
        self.assertIn("resolve_time", blocked["message"])
        # code computes it
        resolved = {"ok": True, "date": "2026-11-26", "anchor": "arrive_home", "time": "20:30", "baseTime": "20:30",
                    "offsetMinutes": 0, "basis": "travel",
                    "source": {"kind": "event", "id": "x", "title": "이동 → 집 (10번)", "start": "19:50", "end": "20:30", "location": None}}
        self.assertIsNone(self.call(PLANNER, {"action": "resolve_time", "date": "2026-11-26", "anchor": "arrive_home"}, resolved))
        alarm = {"ok": True, "alarm": {"id": 1, "date": "2026-11-26", "time": "20:30", "text": "가방에 손집이 달라고", "status": "pending"}}
        self.assertIsNone(self.call(PLANNER, {"action": "remind_at", "date": "2026-11-26", "time": "20:30", "text": "가방에 손집이 달라고"}, alarm))
        # still not 21:00, and a time from a day view does not count for "도착"
        self.call(PLANNER, {"action": "day", "date": "2026-11-26"},
                  {"ok": True, "day": {"events": [{"start": "20:30", "end": "21:30", "title": "샤워·저녁"}], "blocks": []}})
        self.assertIsNotNone(self.call(PLANNER, {"action": "remind_at", "date": "2026-11-26", "time": "21:30", "text": "x"}))
        # the anchor itself: no literal time, code computes it
        self.assertIsNone(self.call(PLANNER, {"action": "remind_at", "date": "2026-11-26", "anchor": "arrive_home", "text": "y"}, alarm))

    def test_a_time_the_owner_wrote_is_allowed_in_any_form(self):
        for message, t in [("내일 9시에 치과", "09:00"), ("내일 9시에 치과", "21:00"), ("오후 9시 치과", "21:00"),
                           ("21시 치과", "21:00"), ("9 pm dentist", "21:00"), ("9:30pm", "21:30"), ("9시 반", "09:30"),
                           ("저녁 7시 반", "19:30"), ("오전 12시", "00:00"), ("정오에", "12:00"), ("at 9 tomorrow", "09:00")]:
            with self.subTest(message=message, t=t):
                self.turn(message)
                self.assertIsNone(self.call(PLANNER, {"action": "block_add", "date": "2026-11-27", "start": t, "end": "23:00"},
                                            {"ok": True}))
        self.session = "another-session"   # earlier messages of the session count too; start clean
        self.turn("오후 9시 치과")
        self.assertIsNotNone(self.call(PLANNER, {"action": "block_add", "date": "2026-11-27", "start": "09:00", "end": "10:00"}))
        self.turn("1시간 운동 넣어줘")
        self.assertIsNotNone(self.call(PLANNER, {"action": "block_add", "date": "2026-11-27", "start": "13:00", "end": "14:00"}),
                             "1시간 is a length, not 1 o'clock")

    def test_a_time_code_returned_is_allowed_without_relative_words(self):
        self.turn("내일 빈 시간에 공부 넣어줘")
        self.assertIsNotNone(self.call(PLANNER, {"action": "block_add", "date": "2026-11-27", "start": "14:00", "end": "15:00"}))
        self.call(PLANNER, {"action": "day", "date": "2026-11-27"},
                  {"ok": True, "day": {"events": [{"start": "13:00", "end": "14:00", "title": "STA301"}], "blocks": []}})
        self.assertIsNone(self.call(PLANNER, {"action": "block_add", "date": "2026-11-27", "start": "14:00", "end": "15:00"}))

    def test_clarify_counts_when_typed_or_when_every_option_came_from_code(self):
        self.turn("수업 끝나고 공부 넣어줘")
        typed = {"responses": [{"question": "몇 시?", "choices_offered": ["직접 입력"], "status": "answered", "user_response": "16시 10분"}]}
        self.call("clarify", {"questions": [{"question": "몇 시?", "choices": ["직접 입력"]}]}, typed)
        self.assertIsNone(self.call(PLANNER, {"action": "block_add", "date": "2026-11-27", "start": "16:10", "end": "17:00"}))
        self.call(PLANNER, {"action": "resolve_time", "date": "2026-11-27", "anchor": "after", "anchor_event": "STA301"},
                  {"ok": True, "time": "15:00"})
        self.call(PLANNER, {"action": "day", "date": "2026-11-27"},
                  {"ok": True, "day": {"events": [{"start": "17:00", "end": "18:00", "title": "운동"}], "blocks": []}})
        picked = {"responses": [{"question": "언제?", "choices_offered": ["15:00 (STA301 끝)", "18:00 (운동 끝)"],
                                 "status": "answered", "user_response": "18:00 (운동 끝)"}]}
        self.call("clarify", {"questions": [{"question": "언제?", "choices": ["15:00 (STA301 끝)", "18:00 (운동 끝)"]}]}, picked)
        self.assertIsNone(self.call(PLANNER, {"action": "block_add", "date": "2026-11-27", "start": "18:00", "end": "19:00"}))

    def test_relative_owner_words(self):
        self.assertEqual(harness.anchor_words("오후에 9시"), [])
        self.assertEqual(harness.anchor_words("오전에"), [])
        self.assertEqual(harness.anchor_words("수업 끝나고"), ["끝나고"])
        self.assertIn("후에", harness.anchor_words("30분 후에 알려줘"))
        self.assertEqual(harness.anchor_words("this afternoon"), [])

    def test_reads_and_other_tools_are_not_checked(self):
        self.turn("아무 말")
        self.assertIsNone(self.call(PLANNER, {"action": "resolve_time", "date": "2026-11-26", "anchor": "now", "anchor_offset": 30},
                                    {"ok": True, "time": "08:56"}))
        self.assertIsNone(self.call(PLANNER, {"action": "remind_list"}, {"ok": True, "alarms": []}))
        self.assertFalse(turn_state.is_write(PLANNER, {"action": "resolve_time"}))
        self.assertFalse(turn_state.is_write(PLANNER, {"action": "remind_list"}))
        for action in ("remind_at", "remind_cancel", "restore"):
            self.assertTrue(turn_state.is_write(PLANNER, {"action": action}), action)


class FooterTest(IncidentTurns):
    """D. What a replace removed is listed in the 🧾 footer, from the tool result."""

    def test_footer_lists_the_removed_event(self):
        self.turn("오늘 21시에 가방 정리 일정 넣어줘")
        args = {"action": "event_add", "title": "가방 정리", "date": "2026-11-26", "start": "21:00", "end": "21:30", "category": "personal"}
        self.call(PLANNER, args, NEEDS_CONFIRMATION)
        self.turn("2")
        result = {"ok": True, "event": {"id": "euj00a8sr6tf2ka0uc8cb6d2p8", "title": "가방 정리", "overlaps": [SHOWER],
                                        "replaced": [{**SHOWER, "changeId": 494}]}}
        self.assertIsNone(self.call(PLANNER, {**args, "confirmed_by_user": True, "replace": True}, result))
        out = self.footer()
        self.assertIn("- planner event_add: 가방 정리 2026-11-26 21:00 21:30", out)
        self.assertIn("- Removed (replaced): 샤워·저녁 2026-11-26 20:30-21:30 (change_id 494", out)

    def test_dropped_blocks_are_listed_too(self):
        self.turn("A3 끝냈어")
        todo = {"id": "t", "title": "A3", "droppedBlocks": [{"date": "2026-11-27", "start": "10:00", "end": "11:00", "title": "A3", "inCalendar": True}]}
        self.call(PLANNER, {"action": "todo_progress", "todo_id": "t", "done": True}, {"ok": True, "todo": todo})
        self.assertIn("- Removed (todo finished or dropped, taken out of the draft): A3 2026-11-27 10:00-11:00", self.footer("끝냈어."))


class FakeClient:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def request(self, method, path, body=None, retry=True):
        self.calls.append((method, path, body))
        for (m, prefix), answer in self.answers.items():
            if m == method and path.startswith(prefix):
                return 200, {}, answer(body) if callable(answer) else answer
        raise AssertionError(f"unexpected call {method} {path}")


def run(action, client, **args):
    try:
        return planner_client.HANDLERS[action](client, {"action": action, **args})
    except planner_client.CliError as err:
        return {"ok": False, "error": {"code": err.code, "message": err.message}}


RESOLVED = {"date": "2026-11-26", "anchor": "arrive_home", "time": "20:30", "baseTime": "20:30", "offsetMinutes": 0,
            "basis": "travel", "source": {"kind": "event", "id": "x", "title": "이동 → 집 (10번)", "start": "19:50", "end": "20:30",
                                          "location": None}}


class PlannerClientTest(unittest.TestCase):
    def test_overlap_question_offers_numbered_choices(self):
        client = FakeClient({("POST", "/planner/events"): {"event": {"when": "11/26(목) 21:00–21:05", "overlaps": [SHOWER]}}})
        out = run("event_add", client, **{k: v for k, v in INCIDENT_ADD.items() if k != "action"})
        message = out["error"]["message"]
        self.assertEqual(out["error"]["code"], "needs_confirmation")
        self.assertIn("1 keep both", message)
        self.assertIn("2 replace (removes: 2026-11-26 20:30-21:30 샤워·저녁)", message)
        self.assertIn("3 another time", message)
        self.assertTrue(planner_client.overlap_choices([{**SHOWER, "replaceable": False}])[1].startswith("2 replace (nothing can be removed"))

    def test_replaced_items_show_the_change_id(self):
        event = {"id": "e", "title": "x", "when": "w", "category": "personal", "overlaps": [SHOWER], "replaced": [{**SHOWER, "changeId": 494}]}
        client = FakeClient({("POST", "/planner/events"): lambda b: {"event": {**event, "overlaps": [SHOWER]} if not b.get("dryRun") else {"when": "w", "overlaps": [SHOWER]}}})
        out = run("event_add", client, **{k: v for k, v in INCIDENT_ADD.items() if k != "action"}, confirmed_by_user=True, replace=True)
        self.assertIn("20:30-21:30 샤워·저녁 (change_id 494)", out["display"])
        self.assertIn("restore", out["display"])

    def test_resolve_time_and_anchored_writes(self):
        client = FakeClient({("GET", "/planner/time/resolve"): RESOLVED,
                             ("POST", "/planner/alarms"): lambda b: {"alarm": {"id": 3, "date": b["date"], "time": "20:30", "text": b["text"],
                                                                              "status": "pending", "anchor": RESOLVED}},
                             ("POST", "/planner/events"): lambda b: {"event": {"when": "w", "overlaps": []} if b.get("dryRun") else
                                                                     {"id": "e", "title": b["title"], "when": "w", "category": "personal", "overlaps": [], "replaced": []}}})
        out = run("resolve_time", client, date="2026-11-26", anchor="before", anchor_event="샤워 저녁", anchor_offset=-10)
        self.assertTrue(out["ok"])
        self.assertEqual(client.calls[-1][1], "/planner/time/resolve?date=2026-11-26&anchor=before&event=%EC%83%A4%EC%9B%8C+%EC%A0%80%EB%85%81&offset=-10")
        self.assertIn("20:30 = arriving home 20:30 (end of 이동 → 집 (10번) 19:50-20:30)", run("resolve_time", client, date="2026-11-26", anchor="arrive_home")["display"])
        self.assertEqual(run("resolve_time", client, date="2026-11-26", anchor="home")["error"]["code"], "usage_error")
        self.assertEqual(run("resolve_time", client, date="2026-11-26", anchor="now", anchor_offset=9999)["error"]["code"], "usage_error")
        alarm = run("remind_at", client, date="2026-11-26", anchor="arrive_home", text="가방에 손잡이 달라고")
        self.assertTrue(alarm["ok"])
        self.assertEqual(client.calls[-1][2], {"date": "2026-11-26", "text": "가방에 손잡이 달라고", "anchor": "arrive_home"})
        self.assertIn("Reminder set", alarm["display"])
        self.assertEqual(run("remind_at", client, date="2026-11-26", time="21:00", anchor="now", text="x")["error"]["code"], "usage_error")
        self.assertEqual(run("remind_at", client, date="2026-11-26", time="21:00")["error"]["code"], "usage_error")
        run("remind_at", client, date="2026-11-26", time="21:00", text="약")
        self.assertEqual(client.calls[-1][2], {"date": "2026-11-26", "text": "약", "time": "21:00"})
        added = run("event_add", client, title="정리", date="2026-11-26", anchor="arrive_home", minutes=30, category="personal")
        self.assertTrue(added["ok"])
        self.assertEqual({k: client.calls[-1][2][k] for k in ("start", "end")}, {"start": "20:30", "end": "21:00"})
        self.assertEqual(run("event_add", client, title="x", date="2026-11-26", anchor="arrive_home", category="personal")["error"]["code"], "usage_error")
        self.assertEqual(run("event_add", client, title="x", date="2026-11-26", anchor="arrive_home", start="21:00", minutes=5,
                             category="personal")["error"]["code"], "usage_error")

    def test_remind_cancel_and_restore_show_the_change_first(self):
        pending = {"id": 3, "date": "2026-11-26", "time": "20:30", "text": "가방", "status": "pending"}
        preview = {"sourceChange": 494, "entity": "event", "id": None, "title": "샤워·저녁", "when": "11/26(목) 20:30–21:30",
                   "overlaps": [{"date": "2026-11-26", "start": "21:00", "end": "21:05", "title": "가방에 손집이 달라고", "replaceable": True}],
                   "note": None, "dryRun": True}
        client = FakeClient({("GET", "/planner/alarms"): {"alarms": [pending]},
                             ("POST", "/planner/alarms/3/cancel"): {"alarm": {**pending, "status": "cancelled"}},
                             ("POST", "/planner/changes/494/restore"): lambda b: {"restored": preview if b.get("dryRun") else {**preview, "id": "new", "dryRun": None}}})
        out = run("remind_cancel", client, alarm_id=3)
        self.assertEqual(out["error"]["code"], "needs_confirmation")
        self.assertIn("alarm_id 3", out["error"]["message"])
        self.assertIn("Reminder cancelled", run("remind_cancel", client, alarm_id=3, confirmed_by_user=True)["display"])
        out = run("restore", client, change_id=494)
        self.assertEqual(out["error"]["code"], "needs_confirmation")
        self.assertIn("To put back: 샤워·저녁 · 11/26(목) 20:30–21:30 (event, change_id 494)", out["error"]["message"])
        self.assertEqual(client.calls[-1][2], {"dryRun": True})
        done = run("restore", client, change_id=494, confirmed_by_user=True)
        self.assertIn("Put back: 샤워·저녁", done["display"])
        self.assertEqual(client.calls[-1][2], {})
        self.assertEqual(run("restore", client, change_id="494")["error"]["code"], "usage_error")

    def test_schema_lists_the_new_actions_and_fields(self):
        schema = plugin.PLANNER_SCHEMA
        actions = schema["parameters"]["properties"]["action"]["enum"]
        for action in ("resolve_time", "remind_at", "remind_list", "remind_cancel", "restore"):
            self.assertIn(action, actions)
            self.assertIn(action, planner_client.HANDLERS)
        for field in ("anchor", "anchor_event", "anchor_offset", "time", "alarm_id", "change_id"):
            self.assertIn(field, schema["parameters"]["properties"])
        self.assertIn("remind_at", schema["description"])


class TimesInTest(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(harness.times_in("21:00"), {"21:00"})
        self.assertEqual(harness.times_in("9시"), {"09:00", "21:00"})
        self.assertEqual(harness.times_in("오후 9시"), {"21:00"})
        self.assertEqual(harness.times_in("밤 11시 30분"), {"23:30"})
        self.assertEqual(harness.times_in("21시"), {"21:00"})
        self.assertEqual(harness.times_in("9 pm"), {"21:00"})
        self.assertEqual(harness.times_in("9:15 a.m."), {"09:15"})
        self.assertEqual(harness.times_in("오늘 21:00"), {"21:00"})
        self.assertEqual(harness.times_in("1시간 30분"), set())
        self.assertEqual(harness.times_in("11/26 3번"), set())
        self.assertEqual(harness.times_in(REQUEST), set())
        self.assertEqual(harness.times_in("9~10시"), {"09:00", "21:00", "10:00", "22:00"})


if __name__ == "__main__":
    unittest.main()
