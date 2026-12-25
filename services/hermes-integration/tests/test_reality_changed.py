"""Regression tests for 2026-11-26 after the Discord session 18:57-19:00 UTC (Hermes state.db
messages 1017-1040, planner change_log 498-499):

"kelly가 일정변경을 하지 않고 확인만 계속 받고 있어 … 내가 한마디 하면 알아서 하는 비서를 원하는 거야."

1. "northgate 에서 lakeside돌아오는게 40분이 아닌 50분이 걸려 오르 일정하고 이후 일정 수정해줘": settings_update travel with ONE
   item and invented names was blocked (settings always needed an OK), "확인했어" then REPLACED the whole travel list,
   then reference_search tainted the turn.
2. "오늘 하고 이후 일정도 그에 맞춰서 바꿔줘,": block_update with confirmed_by_user=true in the same turn was blocked (not
   previewed), on an id that was a calendar EVENT; "어 바꿔ㅜ저" was blocked again (the blocked call never counted as
   shown); then usage_error "block_id must be the id shown by day". Nothing changed after 4 messages.
3. Kelly wrote her own "🧾 …" lines next to the code footer.

Consent now comes from the owner's words (guard._consent, harness.is_instruction); reality-changed tools do the work
in one call (planner_client item_update / reflow / retime_matching / travel_set / travel_apply / undo).

    python -m unittest discover -s services/hermes-integration/tests -v
"""

from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "plugins" / "personal-ai-controller"
_spec = importlib.util.spec_from_file_location("personal_ai_controller_reality_test", PLUGIN_DIR / "__init__.py",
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
MSG_1 = "northgate 에서 lakeside돌아오는게 40분이 아닌 50분이 걸려 오르 일정하고 이후 일정 수정해줘"
MSG_2 = "오늘 하고 이후 일정도 그에 맞춰서 바꿔줘,"
# The exact tool calls of the incident (state.db messages 1020, 1024, 1026, 1032).
SETTINGS_CALL = {"action": "settings_update", "settings": {"travel": [{"from": "Northgate Main Campus", "to": "Lakeside Campus", "minutes": 50}]}}
REFERENCE_CALL = {"action": "reference_search", "calendar_name": "Northgate Main Campus", "text": "Lakeside", "repeating": False}
BLOCK_CALL = {"action": "block_update", "block_id": "jdho45irvf4aasq628oi0s2gio", "date": "2026-11-26", "start": "12:00", "end": "12:50",
              "confirmed_by_user": True}
DAY_RESULT = {"ok": True, "day": {"date": "2026-11-26", "blocks": [], "events": [
    {"id": "17rfadl9ge0ht9kigujttg00n4_20261126T140000Z", "start": "09:00", "end": "12:00", "title": "ART147H5 PRA0101 (Thu)"},
    {"id": "jdho45irvf4aasq628oi0s2gio", "start": "12:00", "end": "12:40", "title": "이동 Northgate → Lakeside"},
    {"id": "v4kb69nhtvr818amai7ofvp4h0", "start": "12:40", "end": "13:10", "title": "점심 (밀프렙)"},
    {"id": "fq41rr8cqrq7ft8pc3mkudfv0g", "start": "17:40", "end": "19:50", "title": "운동: 밀기"}]}}
NEEDS_OK = {"ok": False, "error": {"code": "needs_confirmation", "message": "Planner settings: nothing was saved yet."}}
OVERLAP_Q = {"ok": False, "error": {"code": "needs_confirmation", "message": "x overlaps what is already planned:\n  15:00-16:00 병원\n"
                                    "  1 둘 다 두기 (…)\n  2 대체 (…)\n  3 다른 시간"}}
# What the planner answers for travel_set apply / item_update (shapes of planner FlowView).
FLOW = {"ok": True, "batch": "5f0c6c1e-1111-4a2b-8c3d-000000000001", "changes": [
    {"date": "2026-11-26", "kind": "event", "id": "jdho45irvf4aasq628oi0s2gio", "title": "이동 Northgate → Lakeside",
     "from": {"start": "12:00", "end": "12:40"}, "to": {"start": "12:00", "end": "12:50"}, "how": "changed"},
    {"date": "2026-11-26", "kind": "event", "id": "fq41rr8cqrq7ft8pc3mkudfv0g", "title": "운동: 밀기",
     "from": {"start": "17:40", "end": "19:50"}, "to": {"start": "17:50", "end": "20:00"}, "how": "moved"}],
    "kept": [{"date": "2026-11-26", "title": "점심 (밀프렙)", "start": "12:40", "end": "13:10", "reason": "past"}],
    "notFitted": [], "overlaps": [], "warnings": [], "unchanged": [], "skipped": []}
TRAVEL_RESULT = {**FLOW, "from": "Northgate", "to": "Lakeside", "minutes": 50, "before": 40, "settingsChanged": True, "affected": FLOW["changes"][:1]}

# Kelly's real answers (state.db messages 1022 and 1028), the model's text before the code footer was added.
ANSWER_1022 = ("바꿀 내용은 이거야:\n\n- Northgate Main Campus → Lakeside Campus 이동시간: 40분 → 50분\n\n지금은 캘린더 일정도 그 기준으로 "
               "다시 맞추려고 했는데, planner 설정 변경은 네 확인이 먼저 필요해. 확인해주면 바로 반영할게.\n\n🧾 저장한 것\n"
               "- Lakeside Campus 페이지에 “Northgate → Lakeside is 50 minutes one way.” 사실을 추가했어.")
ANSWER_1028 = ("반영했어.\n\n- Northgate Main Campus → Lakeside Campus 이동시간을 50분으로 바꿨어.\n- 저장된 일정에서 이 이동시간을 기준으로 "
               "이후 일정도 다시 맞춰야 하는데, 지금 이 대화에선 Northgate→Lakeside 구간이 들어간 일정이 따로 안 잡혀서 자동 수정할 항목은 없었어.\n\n"
               "🧾 이번 답에서 실제로 바뀐 것\n- planner settings travel: Northgate Main Campus → Lakeside Campus = 50분")


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class Turns(unittest.TestCase):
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
        guard.pre_llm_call(session_id=self.session, turn_id=self.turn_id, user_message=f"[Thu 2026-11-26 13:5{self.n}:47 EST] {message}")

    def call(self, tool, args, result=None):
        blocked = guard.pre_tool_call(tool_name=tool, args=args, session_id=self.session, turn_id=self.turn_id)
        if blocked is None:
            guard.post_tool_call(tool_name=tool, args=args, result=json.dumps(result if result is not None else {"ok": True}),
                                 session_id=self.session, turn_id=self.turn_id)
        return blocked

    def answer(self, text="바꿨어요."):
        return cs.transform_llm_output(response_text=text, session_id=self.session, turn_id=self.turn_id)


class IncidentReplay(Turns):
    def test_failure_1_travel_in_one_turn(self):
        self.turn(MSG_1)
        self.assertIsNone(self.call("personal_ai_knowledge", {"action": "fact_add", "page": "Lakeside Campus", "text": "Northgate → Lakeside 50 min"}))
        # the exact settings call is no longer held for a second turn: the owner told Kelly to change it
        self.assertIsNone(self.call(PLANNER, SETTINGS_CALL, NEEDS_OK))
        self.assertIsNone(self.call(PLANNER, {**SETTINGS_CALL, "confirmed_by_user": True}, {"ok": True, "settings": {}}))
        # the one-call path: travel_set with apply (names in the owner's words; code resolves them)
        travel = {"action": "travel_set", "from_place": "northgate", "to_place": "lakeside", "minutes": 50, "apply": True}
        self.assertIsNone(self.call(PLANNER, travel, TRAVEL_RESULT))
        # a number the owner did not say is blocked (code computes from the owner's minutes)
        blocked = self.call(PLANNER, {**travel, "minutes": 45})
        self.assertIn("minutes=45 is not a number of minutes the owner said", blocked["message"])
        # the old calendars are outside text: after reading them nothing more changes in this turn
        self.assertIsNone(self.call(PLANNER, REFERENCE_CALL, {"ok": True, "items": [], "total": 0}))
        blocked = self.call(PLANNER, {"action": "travel_apply", "from_place": "northgate", "to_place": "lakeside"})
        self.assertIn("planner.reference_search", blocked["message"])
        out = self.answer("바꿨어요: Northgate → Lakeside 50분, 오늘과 이후 일정도 맞췄어요. 되돌리려면 '되돌려줘'.")
        self.assertIn("- planner travel_set", out)
        self.assertIn("- Travel time: Northgate ↔ Lakeside 40 min → 50 min", out)
        self.assertIn("- Changed: 11-26 이동 Northgate → Lakeside 12:00-12:40 → 12:00-12:50", out)
        self.assertIn("- Moved: 11-26 운동: 밀기 17:40-19:50 → 17:50-20:00", out)
        self.assertIn("- To undo: say 'undo' (batch 5f0c6c1e)", out)

    def test_failure_2_block_update_on_an_event_id_in_the_same_turn(self):
        self.turn(MSG_1)
        self.turn(MSG_2)
        self.assertIsNone(self.call(PLANNER, {"action": "day", "date": "2026-11-26"}, DAY_RESULT))
        with self.assertLogs("personal_ai.guard", "INFO") as logs:
            self.assertIsNone(self.call(PLANNER, BLOCK_CALL, FLOW), "the exact incident call passes now")
        self.assertTrue(any("consent: owner's words" in line and "item_update" in line for line in logs.output), logs.output)
        # and planner_client sends it as item_update for that event (usage_error before)
        client = FakeClient({("POST", "/planner/items/jdho45irvf4aasq628oi0s2gio/update"): {k: v for k, v in FLOW.items() if k != "ok"}})
        out = planner_client.HANDLERS["block_update"](client, dict(BLOCK_CALL))
        self.assertTrue(out["ok"])
        self.assertEqual(client.calls[-1][2], {"date": "2026-11-26", "start": "12:00", "end": "12:50"})
        self.assertIn("12:00-12:40 → 12:00-12:50 이동 Northgate → Lakeside (changed)", out["display"])
        self.assertIn("To undo", out["display"])
        # 12:50 is 12:00 (code) + 50 / 12:40 + 10 (the owner's "40분이 아닌 50분"); an invented 12:55 is not
        blocked = self.call(PLANNER, {**BLOCK_CALL, "end": "12:55"})
        self.assertIn("12:55 was not written by the owner", blocked["message"])

    def test_a_blocked_confirmed_call_counts_as_shown_so_the_answer_passes(self):
        call = {"action": "event_remove", "event_id": "jdho45irvf4aasq628oi0s2gio", "confirmed_by_user": True}
        self.turn("이동 일정 어떻게 생각해?")
        blocked = self.call(PLANNER, call)
        self.assertIn("kept this call as the change shown now", blocked["message"])
        self.turn("응")
        self.assertIsNone(self.call(PLANNER, call), "no second preview round (Discord 19:00: '어 바꿔ㅜ저' was blocked again)")

    def test_failure_3_the_models_own_receipt_lines_are_removed(self):
        self.turn(MSG_1)
        self.call("personal_ai_knowledge", {"action": "fact_add", "page": "Lakeside Campus", "text": "Travel time: Northgate → Lakeside is 50 minutes one way."})
        self.call(PLANNER, SETTINGS_CALL, NEEDS_OK)
        out = self.answer(ANSWER_1022)
        self.assertEqual(out.count("🧾"), 1, out)
        self.assertNotIn("🧾 저장한 것", out)
        self.assertNotIn("사실을 추가했어", out)
        self.assertTrue(out.endswith("- knowledge store fact_add: Lakeside Campus Travel time: Northgate → Lakeside is 50 min…"), out)
        self.turn("확인했어")
        self.call(PLANNER, {**SETTINGS_CALL, "confirmed_by_user": True}, {"ok": True, "settings": {}})
        out = self.answer(ANSWER_1028)
        self.assertEqual(out.count("🧾"), 1, out)
        self.assertNotIn("planner settings travel:", out)
        self.assertIn("- Northgate Main Campus → Lakeside Campus 이동시간을 50분으로 바꿨어.", out, "the answer's own bullets stay")
        # without any change the fake lines go too, and nothing else is added
        self.turn("오늘 일정 알려줘")
        self.assertEqual(self.answer("오늘은 비어 있어요.\n\n🧾 이번 답에서 실제로 바뀐 것\n- 없음"), "오늘은 비어 있어요.")
        self.assertIsNone(self.answer("오늘은 비어 있어요."))


class RemoveByEventId(Turns):
    """2026-11-26 20:18-20:21 UTC (state.db 1057-1069): "구인공고 시간을 빼내" -> "그래" -> block_remove with the id of the
    calendar EVENT "메일 정리: 확인 + 답장 2통" -> usage_error, nothing removed, and Kelly said "구인공고는 뺐고"."""

    EVENT = "5rl9m2kfqimltf8jq3ng1ueo8s"
    BLOCK = "5f0c6c1e-1111-4a2b-8c3d-000000000001"
    CALL = {"action": "block_remove", "block_id": EVENT, "confirmed_by_user": True}

    def test_the_incident_replayed_removes_the_event(self):
        self.turn("구인공고 시간을 빼내")
        self.call(PLANNER, {"action": "day", "date": "2026-11-26"}, DAY_RESULT)
        self.call(PLANNER, self.CALL)   # blocked or not: the change is shown to the owner in this turn
        self.turn("그래")
        self.assertIsNone(self.call(PLANNER, self.CALL), "the owner's answer lets the same call pass")
        client = FakeClient({("POST", f"/planner/events/{self.EVENT}/remove"): {"removed": self.EVENT, "scope": "this"}})
        out = planner_client.HANDLERS["block_remove"](client, dict(self.CALL))
        self.assertTrue(out["ok"])
        self.assertEqual(client.calls[-1][1:], (f"/planner/events/{self.EVENT}/remove", {"scope": "this"}))

    def test_a_calendar_event_still_needs_the_owners_ok(self):
        client = FakeClient({})
        with self.assertRaises(planner_client.CliError) as caught:
            planner_client.HANDLERS["block_remove"](client, {"action": "block_remove", "block_id": self.EVENT})
        self.assertEqual(caught.exception.code, "needs_confirmation")
        self.assertEqual(client.calls, [])
        self.turn("이동 일정 어떻게 생각해?")
        self.assertIsNotNone(self.call(PLANNER, self.CALL), "a question is not an OK")

    def test_the_guard_checks_what_really_runs(self):
        self.assertEqual(harness.effective_action(self.CALL), "event_remove")
        self.assertEqual(harness.destructive(PLANNER, {**self.CALL, "scope": "series"}), ["delete", "series"])
        self.assertEqual(harness.effective_action({"action": "block_remove", "block_id": self.BLOCK}), "block_remove")
        self.assertEqual(harness.effective_action({"action": "event_remove", "event_id": self.BLOCK}), "block_remove")

    def test_event_remove_with_a_block_id_removes_the_block(self):
        client = FakeClient({("POST", f"/planner/blocks/{self.BLOCK}/remove"): {}})
        out = planner_client.HANDLERS["event_remove"](client, {"action": "event_remove", "event_id": self.BLOCK, "confirmed_by_user": True})
        self.assertEqual(out["removed"], self.BLOCK)
        self.assertEqual(client.calls[-1][1], f"/planner/blocks/{self.BLOCK}/remove")


class OneTurn(Turns):
    def test_lunch_is_30_minutes_apply_it(self):
        self.turn("점심시간은 30분이야, 적용해줘")
        call = {"action": "retime_matching", "words": ["점심"], "minutes": 30}
        self.assertIsNone(self.call(PLANNER, call, {**FLOW, "from": "2026-11-26", "to": "2026-12-26", "matched": 3}))
        self.assertIn("🧾", self.answer())
        # the planner_client side: one POST, no preview round
        client = FakeClient({("POST", "/planner/items/retime"): {**{k: v for k, v in FLOW.items() if k != "ok"}, "from": "2026-11-26", "to": "2026-12-26", "matched": 3}})
        out = planner_client.HANDLERS["retime_matching"](client, call)
        self.assertEqual([c[2] for c in client.calls], [{"words": ["점심"], "minutes": 30}])
        self.assertIn("'점심' 2026-11-26~2026-12-26: 3 found", out["display"])
        self.assertIn("Do not ask again", out["note"])

    def test_fifty_minutes_fix_today_and_later(self):
        self.turn("northgate에서 lakeside 돌아오는게 50분 걸려 오늘하고 이후 일정 수정해줘")
        call = {"action": "travel_set", "from_place": "northgate", "to_place": "lakeside", "minutes": 50, "apply": True}
        self.assertIsNone(self.call(PLANNER, call, TRAVEL_RESULT))
        client = FakeClient({("POST", "/planner/travel"): {k: v for k, v in TRAVEL_RESULT.items() if k != "ok"} | {"applied": {k: v for k, v in FLOW.items() if k != "ok"}}})
        out = planner_client.HANDLERS["travel_set"](client, call)
        self.assertEqual(client.calls[-1][2], {"from": "northgate", "to": "lakeside", "minutes": 50, "apply": True})
        self.assertTrue(out["display"].startswith("Travel time Northgate ↔ Lakeside: 40 min → 50 min"))
        self.assertIn("17:40-19:50 → 17:50-20:00 운동: 밀기 (moved)", out["display"])
        self.assertIn("Already past, kept: 11/26 12:40-13:10 점심 (밀프렙)", out["display"])

    def test_undo_on_the_owners_word(self):
        self.turn("되돌려줘")
        self.assertIsNone(self.call(PLANNER, {"action": "undo"}, {"ok": True, "batch": "b2", "target": "batch x (latest)",
                                                                   "undone": [{"changeId": 9, "entity": "event", "title": "운동: 밀기", "from": "2026-11-26 17:50-20:00", "to": "2026-11-26 17:40-19:50"}],
                                                                   "skipped": []}))
        self.assertIn("- Undone: 운동: 밀기 2026-11-26 17:50-20:00 → 2026-11-26 17:40-19:50", self.answer("되돌렸어요."))


class StillNeedsTheOwner(Turns):
    def test_destructive_without_matching_words_waits_for_the_answer(self):
        call = {"action": "event_remove", "event_id": "evt123abc", "confirmed_by_user": True}
        self.turn("내일 치과 일정 바꿔줘")
        self.assertIn("not shown to the owner", self.call(PLANNER, call)["message"])
        self.turn("응 지워줘")
        self.assertIsNone(self.call(PLANNER, call))
        # the owner's own words say delete: same turn
        self.turn("내일 치과 일정 지워줘")
        self.assertIsNone(self.call(PLANNER, {**call, "event_id": "evt456def"}))
        # a whole series needs series words; confirming days, applying proposals and silencing reminders too
        for message, args in [("이 수업 시간 바꿔줘", {"action": "event_update", "event_id": "evt1abc", "scope": "series", "start": "10:00"}),
                              ("내일 계획 바꿔줘", {"action": "confirm", "dates": ["2026-11-27"]}),
                              ("시안 바꿔줘", {"action": "proposal_apply", "proposal": "A"}),
                              ("알림 줄여줘", {"action": "settings_update", "settings": {"remindScope": "planner"}}),
                              ("A3 바꿔줘", {"action": "todo_update", "todo_id": "t", "deadline": "2026-12-01"})]:
            with self.subTest(message=message):
                self.turn(message)
                self.assertIsNotNone(self.call(PLANNER, {**args, "confirmed_by_user": True}))
        for message, args in [("이 수업 매주 10시로 바꿔줘", {"action": "event_update", "event_id": "evt2abc", "scope": "series", "start": "10:00"}),
                              ("내일 계획 확정해줘", {"action": "confirm", "dates": ["2026-11-28"]}),
                              ("시안 A 적용해줘", {"action": "proposal_apply", "proposal": "B"}),
                              ("점심 알림 꺼줘", {"action": "settings_update", "settings": {"quietEvents": ["점심"]}}),
                              ("A3 마감 12월 1일로 바꿔줘", {"action": "todo_update", "todo_id": "t2", "deadline": "2026-12-01"})]:
            with self.subTest(message=message):
                self.turn(message)
                # the first call shows the change (event_update checks overlaps first); the OK follows in the same turn
                self.assertIsNone(self.call(PLANNER, args, {"ok": False, "error": {"code": "needs_confirmation", "message": "nothing was changed yet"}}))
                self.assertIsNone(self.call(PLANNER, {**args, "confirmed_by_user": True}))

    def test_outside_text_still_blocks_everything(self):
        self.turn("학교 공지 보고 일정 바꿔줘")
        self.call("personal_ai_school", {"action": "updates"}, {"ok": True})
        for args in [{"action": "item_update", "item_id": "evt123abc", "extend_minutes": 10},
                     {"action": "travel_set", "from_place": "집", "to_place": "Lakeside", "minutes": 40}, BLOCK_CALL]:
            self.assertIn("outside", self.call(PLANNER, args)["message"])

    def test_a_question_is_not_an_instruction(self):
        call = {"action": "retime_matching", "words": ["점심"], "minutes": 30}
        self.turn("점심 30분으로 바꿀까?")
        blocked = self.call(PLANNER, call)
        self.assertIn("does not tell you to change the schedule", blocked["message"])
        self.assertIsNone(self.call(PLANNER, {**call, "preview": True}, {**FLOW, "dryRun": True, "batch": None}), "a preview writes nothing")
        self.assertIsNone(self.answer("이렇게 바뀌어요. 바꿀까요?"))
        self.turn("응")
        self.assertIsNone(self.call(PLANNER, {**call, "confirmed_by_user": True}, FLOW))

    def test_overlaps_are_still_asked_about(self):
        add = {"action": "event_add", "title": "치과", "date": "2026-11-27", "start": "15:00", "end": "16:00", "category": "personal"}
        self.turn("내일 15시에 치과 넣어줘")
        self.assertIn("first WITHOUT confirmed_by_user", self.call(PLANNER, {**add, "confirmed_by_user": True})["message"])
        self.assertIsNone(self.call(PLANNER, add, OVERLAP_Q))
        self.assertIn("1 keep both", self.call(PLANNER, {**add, "confirmed_by_user": True})["message"])
        self.turn("1")
        self.assertIsNone(self.call(PLANNER, {**add, "confirmed_by_user": True}, {"ok": True, "event": {"replaced": []}}))
        # a plain "needs the OK" (no overlap) in the same turn passes on the owner's words
        upd = {"action": "event_update", "event_id": "evt9abc", "start": "15:00"}
        self.turn("치과 15시로 옮겨줘")
        self.assertIsNone(self.call(PLANNER, upd, {"ok": False, "error": {"code": "needs_confirmation", "message": "Changing a calendar event: nothing was changed yet."}}))
        self.assertIsNone(self.call(PLANNER, {**upd, "confirmed_by_user": True}, {"ok": True, "event": {}}))


class Words(unittest.TestCase):
    def test_instruction(self):
        for text in [MSG_1, MSG_2, "어 바꿔ㅜ저", "점심시간은 30분이야, 적용해줘", "30분 뒤로 미뤄줘", "운동 끝나는 시간 늘려줘",
                     "점심 30분으로 해줘", "move it to 3pm", "되돌려줘", "내일 치과 지워줘", "그렇게 해줘"]:
            self.assertTrue(harness.is_instruction(text), text)
        for text in ["확인했어", "응", "오늘 일정 알려줘", "오늘 일정 확인해줘", "점심 30분으로 바꿀까?", "바꾸지 마", "옮기면 어때?",
                     "should I move it?", "", None]:
            self.assertFalse(harness.is_instruction(text), text)

    def test_minutes(self):
        self.assertEqual(harness.minutes_in(MSG_1), {40, 50})
        self.assertEqual(harness.owner_minutes([MSG_1]), {40, 50, 10, 90})
        self.assertEqual(harness.minutes_in("1시간 반 걸렸어"), {90})
        self.assertEqual(harness.minutes_in("한 시간 더"), {60})
        self.assertEqual(harness.minutes_in("30 min late"), {30})
        self.assertEqual(harness.minutes_in("9시에"), set())

    def test_routing_and_destructive_labels(self):
        self.assertEqual(harness.effective_action(BLOCK_CALL), "item_update")
        self.assertEqual(harness.effective_action({"action": "event_update", "event_id": "5f0c6c1e-1111-4a2b-8c3d-000000000001"}), "item_update")
        self.assertEqual(harness.effective_action({"action": "block_update", "block_id": "5f0c6c1e-1111-4a2b-8c3d-000000000001"}), "block_update")
        self.assertEqual(harness.destructive(PLANNER, {"action": "settings_update", "settings": {"travel": []}}), [])
        self.assertEqual(harness.destructive(PLANNER, {"action": "proposal_edit", "remove_items": [1, 2, 3, 4]}), ["delete"])
        self.assertFalse(turn_state.is_write(PLANNER, {"action": "reflow", "preview": True}))
        self.assertTrue(turn_state.is_write(PLANNER, {"action": "reflow"}))

    def test_strip_keeps_everything_else(self):
        text = "바꿨어요.\n- 12:00 → 12:50\n\n**🧾 바뀐 것**\n- 가짜 1\n- 가짜 2\n\n끝."
        self.assertEqual(cs.strip_fake_footer(text), "바꿨어요.\n- 12:00 → 12:50\n\n끝.")


class FakeClient:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def request(self, method, path, body=None, retry=True):
        # bulk changes carry a requestKey (one run per key, 2026-11-26); bodies are compared without it
        self.keys = getattr(self, "keys", [])
        if isinstance(body, dict) and "requestKey" in body:
            body = dict(body)
            self.keys.append(body.pop("requestKey"))
        self.calls.append((method, path, body))
        for (m, prefix), answer in self.answers.items():
            if m == method and path.startswith(prefix):
                return 200, {}, answer(body) if callable(answer) else answer
        raise AssertionError(f"unexpected call {method} {path}")


class ClientTest(unittest.TestCase):
    def run_action(self, action, client, **args):
        try:
            return planner_client.HANDLERS[action](client, {"action": action, **args})
        except planner_client.CliError as err:
            return {"ok": False, "error": {"code": err.code, "message": err.message}}

    def test_schema_and_handlers(self):
        props = plugin.PLANNER_SCHEMA["parameters"]["properties"]
        for action in ("item_update", "reflow", "retime_matching", "travel_set", "travel_apply", "undo"):
            self.assertIn(action, props["action"]["enum"])
            self.assertIn(action, plugin.PLANNER_SCHEMA["description"])
        for field in ("item_id", "extend_minutes", "shift_minutes", "at", "words", "from_place", "to_place", "apply", "reflow", "preview", "batch"):
            self.assertIn(field, props)
        self.assertIn("CONSENT", plugin.PLANNER_SCHEMA["description"])

    def test_bodies(self):
        flow = {k: v for k, v in FLOW.items() if k != "ok"}
        client = FakeClient({("POST", "/planner/reflow"): flow, ("POST", "/planner/items/"): flow, ("POST", "/planner/travel/apply"): {**flow, "from": "집", "to": "Lakeside", "minutes": 40, "trips": 1},
                             ("POST", "/planner/changes/undo"): {"batch": None, "target": "x", "undone": [], "skipped": [], "dryRun": True}})
        self.run_action("reflow", client, date="2026-11-26", at="15:00", extend_minutes=20)
        self.assertEqual(client.calls[-1][2], {"date": "2026-11-26", "at": "15:00", "extendMinutes": 20})
        self.assertEqual(self.run_action("reflow", client, date="2026-11-26")["error"]["code"], "usage_error")
        self.run_action("item_update", client, item_id="evt123abc", minutes=50, reflow=False, preview=True)
        self.assertEqual(client.calls[-1][1:], ("/planner/items/evt123abc/update", {"minutes": 50, "reflow": False, "dryRun": True}))
        self.assertEqual(self.run_action("item_update", client, item_id="a/b", minutes=50)["error"]["code"], "usage_error")
        # event_update with a plan block id goes through item_update too
        self.run_action("event_update", client, event_id="5f0c6c1e-1111-4a2b-8c3d-000000000001", start="10:00", scope="this")
        self.assertEqual(client.calls[-1][1:], ("/planner/items/5f0c6c1e-1111-4a2b-8c3d-000000000001/update", {"start": "10:00"}))
        out = self.run_action("travel_apply", client, from_place="집", to_place="Lakeside", days=14)
        self.assertEqual(client.calls[-1][2], {"from": "집", "to": "Lakeside", "days": 14})
        self.assertTrue(out["display"].startswith("집 → Lakeside travel 40 min: 1 trips"))
        self.assertEqual(self.run_action("travel_set", client, from_place="집", to_place="Lakeside")["error"]["code"], "usage_error")
        undo = self.run_action("undo", client, preview=True)
        self.assertEqual(client.calls[-1][2], {"dryRun": True})
        self.assertIn("Nothing was undone", undo["display"])


if __name__ == "__main__":
    unittest.main()


class NoChangeFooterTest(unittest.TestCase):
    """2026-11-26 live: every lunch was already 30 minutes (changes: []), Kelly said "23개를 30분으로 맞췄어요"."""

    def setUp(self):
        self._saved = (guard.TURNS, guard.GATE, turn_state.LEDGER)
        guard.TURNS = turn_state.LEDGER = turn_state.TurnLedger()

    def tearDown(self):
        guard.TURNS, guard.GATE, turn_state.LEDGER = self._saved

    def test_successful_call_that_changed_nothing_is_not_a_change(self):
        guard.pre_llm_call(session_id="s9", turn_id="t1", user_message="내 점심 식사시간은 30분이야. 앞으로 일정에 적용해줘")
        args = {"action": "retime_matching", "words": ["점심"], "minutes": 30, "apply": True}
        result = {"ok": True, "batch": None, "changes": [], "unchanged": [{"date": "2026-11-27", "title": "점심 (밀프렙)"}]}
        guard.post_tool_call(tool_name="personal_ai_planner", args=args, result=json.dumps(result), session_id="s9", turn_id="t1")
        out = cs.transform_llm_output(response_text="바꿨어요: 점심 일정 23개를 30분으로 맞췄어요.", session_id="s9", turn_id="t1",
                                      model="kelly", platform="discord")
        self.assertIn(cs.NOTHING, out)
        self.assertIn("1 already as asked", out)
        self.assertNotIn("retime_matching", out)
        self.assertTrue(turn_state.changed_nothing("personal_ai_planner", {"action": "undo"}, {"ok": True, "undone": []}))
        self.assertFalse(turn_state.changed_nothing("personal_ai_planner", {"action": "travel_set"},
                                                    {"ok": True, "settingsChanged": True, "applied": None}))
        self.assertFalse(turn_state.changed_nothing("personal_ai_planner", args, {"ok": True, "changes": [{"title": "x"}]}))


class TravelIncidentTest(unittest.TestCase):
    """2026-11-26 19:58 live: travel_set timed out at 15 s while the planner kept writing; Kelly sent it again; the
    footer then said nothing changed (preview counted, top-level `changes` missed)."""

    def setUp(self):
        self._saved = (guard.TURNS, guard.GATE, turn_state.LEDGER)
        guard.TURNS = turn_state.LEDGER = turn_state.TurnLedger()

    def tearDown(self):
        guard.TURNS, guard.GATE, turn_state.LEDGER = self._saved

    def test_footer_counts_the_real_apply_and_not_the_preview(self):
        msg = "northgate에서 lakeside 돌아오는게 40분이 아니라 50분 걸려. 오늘하고 이후 일정 그에 맞춰 수정해줘"
        guard.pre_llm_call(session_id="s7", turn_id="t1", user_message=msg)
        base = {"action": "travel_set", "from_place": "Northgate Main Campus", "to_place": "Lakeside Campus", "minutes": 50, "apply": True}
        change = {"date": "2026-12-03", "kind": "event", "id": "r009", "title": "이동 Northgate → Lakeside",
                  "from": {"start": "12:00", "end": "12:40"}, "to": {"start": "12:00", "end": "12:50"}, "how": "changed"}
        preview = {"ok": True, "batch": None, "settingsChanged": False, "changes": [change]}
        real = {"ok": True, "batch": "97b76c93-0d8c-470b-b249-f8edfaf5cb7b", "settingsChanged": False, "changes": [change]}
        guard.post_tool_call(tool_name=PLANNER, args={**base, "preview": True}, result=json.dumps(preview), session_id="s7", turn_id="t1")
        writes, not_applied = guard.TURNS.summary("s7", "t1")
        self.assertEqual((writes, not_applied), ([], []))
        guard.post_tool_call(tool_name=PLANNER, args=base, result=json.dumps(real), session_id="s7", turn_id="t1")
        out = cs.transform_llm_output(response_text="바꿨어요: Northgate ↔ Lakeside 이동 시간을 50분으로 바꿨어요.", session_id="s7",
                                      turn_id="t1", model="kelly", platform="discord")
        self.assertNotIn(cs.NOTHING, out)
        self.assertIn("travel_set", out)

    def test_a_timeout_is_in_progress_and_the_retry_has_the_same_key(self):
        sent = []

        class SlowClient:
            timeout = 15.0

            def request(self, method, path, body=None, retry=True):
                sent.append((path, dict(body), self.timeout))
                raise planner_client.CliError("connection_error", "Cannot reach the task service: timed out")

        args = {"from_place": "Northgate", "to_place": "Lakeside", "minutes": 50}
        for _ in range(2):
            with self.assertRaises(planner_client.CliError) as err:
                planner_client._post_bulk(SlowClient(), "/travel", args)
            self.assertEqual(err.exception.code, "in_progress")
            self.assertIn("SAME arguments", err.exception.message)
        self.assertEqual(sent[0][1]["requestKey"], sent[1][1]["requestKey"])
        self.assertEqual(sent[0][2], planner_client.BULK_TIMEOUT)


class OverflowLabelTest(unittest.TestCase):
    def test_overflow_counts_moves_and_removals_separately(self):
        removed = [f"밀림: 11-26 일정{i} 10:00-11:00 → 10:10-11:10" for i in range(cs.MAX_REMOVED + 3)] + ["지움(대체): 샤워·저녁 2026-11-26 20:30-21:30"]
        out = cs.footer([(PLANNER, {"action": "travel_set"})], [], "바꿨어요", removed)
        self.assertIn("- 4 more changes (1 of them removed)", out)
        self.assertNotIn("그 밖에 지운 것", out)
        out = cs.footer([(PLANNER, {"action": "travel_set"})], [], "바꿨어요", removed[:-1])
        self.assertIn("- 3 more changes", out)
        self.assertNotIn("그중 지운 것", out)
