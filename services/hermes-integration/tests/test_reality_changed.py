"""Regression tests: one sentence of the owner is enough to change the schedule.

1. "from northgate to lakeside takes 50 minutes, not 40, fix today and later": settings_update travel with ONE item was
   blocked (settings always needed an OK), and the next OK then REPLACED the whole travel list.
2. "change today and later to match": block_update with confirmed_by_user=true in the same turn was blocked (not
   previewed), on an id that was a calendar EVENT; the next answer was blocked again (the blocked call never counted as
   shown); then usage_error "block_id must be the id shown by day". Nothing changed after four messages.
3. The model wrote its own "🧾 …" lines next to the code footer.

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
MSG_1 = "from northgate to lakeside takes 50 minutes, not 40 minutes, fix today and later"
MSG_2 = "change today and later to match,"
SETTINGS_CALL = {"action": "settings_update", "settings": {"travel": [{"from": "Northgate Main Campus", "to": "Lakeside Campus", "minutes": 50}]}}
REFERENCE_CALL = {"action": "reference_search", "calendar_name": "Northgate Main Campus", "text": "Lakeside", "repeating": False}
BLOCK_CALL = {"action": "block_update", "block_id": "evt0000000000000000travel1", "date": "2026-11-26", "start": "12:00", "end": "12:50",
              "confirmed_by_user": True}
DAY_RESULT = {"ok": True, "day": {"date": "2026-11-26", "blocks": [], "events": [
    {"id": "evt00000000000000000class_20261126T140000Z", "start": "09:00", "end": "12:00", "title": "ART101 lab"},
    {"id": "evt0000000000000000travel1", "start": "12:00", "end": "12:40", "title": "Travel Northgate → Lakeside"},
    {"id": "evt00000000000000000lunch1", "start": "12:40", "end": "13:10", "title": "Lunch (at home)"},
    {"id": "evt0000000000000000000gym1", "start": "17:40", "end": "19:50", "title": "Gym: push"}]}}
NEEDS_OK = {"ok": False, "error": {"code": "needs_confirmation", "message": "Planner settings: nothing was saved yet."}}
OVERLAP_Q = {"ok": False, "error": {"code": "needs_confirmation", "message": "x overlaps what is already planned:\n  15:00-16:00 Clinic\n"
                                    "  1 keep both (…)\n  2 replace (…)\n  3 another time"}}
# What the planner answers for travel_set apply / item_update (shapes of planner FlowView).
FLOW = {"ok": True, "batch": "5f0c6c1e-1111-4a2b-8c3d-000000000001", "changes": [
    {"date": "2026-11-26", "kind": "event", "id": "evt0000000000000000travel1", "title": "Travel Northgate → Lakeside",
     "from": {"start": "12:00", "end": "12:40"}, "to": {"start": "12:00", "end": "12:50"}, "how": "changed"},
    {"date": "2026-11-26", "kind": "event", "id": "evt0000000000000000000gym1", "title": "Gym: push",
     "from": {"start": "17:40", "end": "19:50"}, "to": {"start": "17:50", "end": "20:00"}, "how": "moved"}],
    "kept": [{"date": "2026-11-26", "title": "Lunch (at home)", "start": "12:40", "end": "13:10", "reason": "past"}],
    "notFitted": [], "overlaps": [], "warnings": [], "unchanged": [], "skipped": []}
TRAVEL_RESULT = {**FLOW, "from": "Northgate", "to": "Lakeside", "minutes": 50, "before": 40, "settingsChanged": True, "affected": FLOW["changes"][:1]}

# The model's own answers, before the code footer is added.
ANSWER_ASKS = ("This is what would change:\n\n- Northgate Main Campus → Lakeside Campus travel time: 40 min → 50 min\n\nA planner setting needs "
               "your OK first. Tell me and it goes in.\n\n🧾 Saved\n"
               "- Stored the fact “Northgate → Lakeside is 50 minutes one way.” on the Lakeside Campus page.")
ANSWER_DONE = ("Done.\n\n- Changed the Northgate Main Campus → Lakeside Campus travel time to 50 minutes.\n- No planned trip had to move.\n\n"
               "🧾 What really changed\n- planner settings travel: Northgate Main Campus → Lakeside Campus = 50 min")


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
        self.session = "session-1"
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

    def answer(self, text="I changed it."):
        return cs.transform_llm_output(response_text=text, session_id=self.session, turn_id=self.turn_id)


class IncidentReplay(Turns):
    def test_failure_1_travel_in_one_turn(self):
        self.turn(MSG_1)
        self.assertIsNone(self.call("personal_ai_knowledge", {"action": "fact_add", "page": "Lakeside Campus", "text": "Northgate → Lakeside 50 min"}))
        # the settings call is no longer held for a second turn: the owner said to change it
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
        out = self.answer("Changed: Northgate → Lakeside 50 minutes, today and later follow it. Say 'undo' to put it back.")
        self.assertIn("- planner travel_set", out)
        self.assertIn("- Travel time: Northgate ↔ Lakeside 40 min → 50 min", out)
        self.assertIn("- Changed: 11-26 Travel Northgate → Lakeside 12:00-12:40 → 12:00-12:50", out)
        self.assertIn("- Moved: 11-26 Gym: push 17:40-19:50 → 17:50-20:00", out)
        self.assertIn("- To undo: say 'undo' (batch 5f0c6c1e)", out)

    def test_failure_2_block_update_on_an_event_id_in_the_same_turn(self):
        self.turn(MSG_1)
        self.turn(MSG_2)
        self.assertIsNone(self.call(PLANNER, {"action": "day", "date": "2026-11-26"}, DAY_RESULT))
        with self.assertLogs("personal_ai.guard", "INFO") as logs:
            self.assertIsNone(self.call(PLANNER, BLOCK_CALL, FLOW), "passes on the owner's words")
        self.assertTrue(any("consent: owner's words" in line and "item_update" in line for line in logs.output), logs.output)
        # and planner_client sends it as item_update for that event (usage_error before)
        client = FakeClient({("POST", "/planner/items/evt0000000000000000travel1/update"): {k: v for k, v in FLOW.items() if k != "ok"}})
        out = planner_client.HANDLERS["block_update"](client, dict(BLOCK_CALL))
        self.assertTrue(out["ok"])
        self.assertEqual(client.calls[-1][2], {"date": "2026-11-26", "start": "12:00", "end": "12:50"})
        self.assertIn("12:00-12:40 → 12:00-12:50 Travel Northgate → Lakeside (changed)", out["display"])
        self.assertIn("To undo", out["display"])
        # 12:50 is 12:00 (code) + 50 / 12:40 + 10 (the owner's "50 minutes, not 40"); an invented 12:55 is not
        blocked = self.call(PLANNER, {**BLOCK_CALL, "end": "12:55"})
        self.assertIn("12:55 was not written by the owner", blocked["message"])

    def test_a_blocked_confirmed_call_counts_as_shown_so_the_answer_passes(self):
        call = {"action": "event_remove", "event_id": "evt0000000000000000travel1", "confirmed_by_user": True}
        self.turn("what do you think of the trip?")
        blocked = self.call(PLANNER, call)
        self.assertIn("kept this call as the change shown now", blocked["message"])
        self.turn("yes")
        self.assertIsNone(self.call(PLANNER, call), "no second preview round")

    def test_failure_3_the_models_own_receipt_lines_are_removed(self):
        self.turn(MSG_1)
        self.call("personal_ai_knowledge", {"action": "fact_add", "page": "Lakeside Campus", "text": "Travel time: Northgate → Lakeside is 50 minutes one way."})
        self.call(PLANNER, SETTINGS_CALL, NEEDS_OK)
        out = self.answer(ANSWER_ASKS)
        self.assertEqual(out.count("🧾"), 1, out)
        self.assertNotIn("🧾 Saved", out)
        self.assertNotIn("Stored the fact", out)
        self.assertTrue(out.endswith("- knowledge store fact_add: Lakeside Campus Travel time: Northgate → Lakeside is 50 min…"), out)
        self.turn("I checked it, go ahead")
        self.call(PLANNER, {**SETTINGS_CALL, "confirmed_by_user": True}, {"ok": True, "settings": {}})
        out = self.answer(ANSWER_DONE)
        self.assertEqual(out.count("🧾"), 1, out)
        self.assertNotIn("planner settings travel:", out)
        self.assertIn("- Changed the Northgate Main Campus → Lakeside Campus travel time to 50 minutes.", out, "the answer's own bullets stay")
        # without any change the fake lines go too, and nothing else is added
        self.turn("tell me today's schedule")
        self.assertEqual(self.answer("Today is free.\n\n🧾 What really changed\n- nothing"), "Today is free.")
        self.assertIsNone(self.answer("Today is free."))


class RemoveByEventId(Turns):
    """"take the job search off" -> "yes" -> block_remove with the id of a calendar EVENT -> usage_error, nothing removed,
    and the model said it was gone."""

    EVENT = "evt00000000000000000search"
    BLOCK = "5f0c6c1e-1111-4a2b-8c3d-000000000001"
    CALL = {"action": "block_remove", "block_id": EVENT, "confirmed_by_user": True}

    def test_the_incident_replayed_removes_the_event(self):
        self.turn("take the job search off")
        self.call(PLANNER, {"action": "day", "date": "2026-11-26"}, DAY_RESULT)
        self.assertIsNone(self.call(PLANNER, self.CALL), "the owner's own words say remove")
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
        self.turn("what do you think of the trip?")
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
        self.turn("lunch is 30 minutes, apply it")
        call = {"action": "retime_matching", "words": ["lunch"], "minutes": 30}
        self.assertIsNone(self.call(PLANNER, call, {**FLOW, "from": "2026-11-26", "to": "2026-12-26", "matched": 3}))
        self.assertIn("🧾", self.answer())
        # the planner_client side: one POST, no preview round
        client = FakeClient({("POST", "/planner/items/retime"): {**{k: v for k, v in FLOW.items() if k != "ok"}, "from": "2026-11-26", "to": "2026-12-26", "matched": 3}})
        out = planner_client.HANDLERS["retime_matching"](client, call)
        self.assertEqual([c[2] for c in client.calls], [{"words": ["lunch"], "minutes": 30}])
        self.assertIn("'lunch' 2026-11-26~2026-12-26: 3 found", out["display"])
        self.assertIn("Do not ask again", out["note"])

    def test_fifty_minutes_fix_today_and_later(self):
        self.turn("from northgate to lakeside takes 50 minutes, fix today and later")
        call = {"action": "travel_set", "from_place": "northgate", "to_place": "lakeside", "minutes": 50, "apply": True}
        self.assertIsNone(self.call(PLANNER, call, TRAVEL_RESULT))
        client = FakeClient({("POST", "/planner/travel"): {k: v for k, v in TRAVEL_RESULT.items() if k != "ok"} | {"applied": {k: v for k, v in FLOW.items() if k != "ok"}}})
        out = planner_client.HANDLERS["travel_set"](client, call)
        self.assertEqual(client.calls[-1][2], {"from": "northgate", "to": "lakeside", "minutes": 50, "apply": True})
        self.assertTrue(out["display"].startswith("Travel time Northgate ↔ Lakeside: 40 min → 50 min"))
        self.assertIn("17:40-19:50 → 17:50-20:00 Gym: push (moved)", out["display"])
        self.assertIn("Already past, kept: 11/26 12:40-13:10 Lunch (at home)", out["display"])

    def test_undo_on_the_owners_word(self):
        self.turn("undo")
        self.assertIsNone(self.call(PLANNER, {"action": "undo"}, {"ok": True, "batch": "b2", "target": "batch x (latest)",
                                                                   "undone": [{"changeId": 9, "entity": "event", "title": "Gym: push", "from": "2026-11-26 17:50-20:00", "to": "2026-11-26 17:40-19:50"}],
                                                                   "skipped": []}))
        self.assertIn("- Undone: Gym: push 2026-11-26 17:50-20:00 → 2026-11-26 17:40-19:50", self.answer("It is back."))


class StillNeedsTheOwner(Turns):
    def test_destructive_without_matching_words_waits_for_the_answer(self):
        call = {"action": "event_remove", "event_id": "evt123abc", "confirmed_by_user": True}
        self.turn("change the dentist tomorrow")
        self.assertIn("not shown to the owner", self.call(PLANNER, call)["message"])
        self.turn("yes delete it")
        self.assertIsNone(self.call(PLANNER, call))
        # the owner's own words say delete: same turn
        self.turn("delete the dentist tomorrow")
        self.assertIsNone(self.call(PLANNER, {**call, "event_id": "evt456def"}))
        # a whole series needs series words; confirming days, applying proposals and silencing reminders too
        for message, args in [("change the time of this class", {"action": "event_update", "event_id": "evt1abc", "scope": "series", "start": "10:00"}),
                              ("change tomorrow's plan", {"action": "confirm", "dates": ["2026-11-27"]}),
                              ("change the draft", {"action": "proposal_apply", "proposal": "A"}),
                              ("change the reminders", {"action": "settings_update", "settings": {"remindScope": "planner"}}),
                              ("change A3", {"action": "todo_update", "todo_id": "t", "deadline": "2026-12-01"})]:
            with self.subTest(message=message):
                self.turn(message)
                self.assertIsNotNone(self.call(PLANNER, {**args, "confirmed_by_user": True}))
        for message, args in [("change this class to 10:00 every week", {"action": "event_update", "event_id": "evt2abc", "scope": "series", "start": "10:00"}),
                              ("confirm tomorrow's plan", {"action": "confirm", "dates": ["2026-11-28"]}),
                              ("apply draft A", {"action": "proposal_apply", "proposal": "B"}),
                              ("turn off the lunch reminders", {"action": "settings_update", "settings": {"quietEvents": ["lunch"]}}),
                              ("change the A3 deadline to December 1", {"action": "todo_update", "todo_id": "t2", "deadline": "2026-12-01"})]:
            with self.subTest(message=message):
                self.turn(message)
                # the first call shows the change (event_update checks overlaps first); the OK follows in the same turn
                self.assertIsNone(self.call(PLANNER, args, {"ok": False, "error": {"code": "needs_confirmation", "message": "nothing was changed yet"}}))
                self.assertIsNone(self.call(PLANNER, {**args, "confirmed_by_user": True}))

    def test_outside_text_still_blocks_everything(self):
        self.turn("read the school notices and change the schedule")
        self.call("personal_ai_school", {"action": "updates"}, {"ok": True})
        for args in [{"action": "item_update", "item_id": "evt123abc", "extend_minutes": 10},
                     {"action": "travel_set", "from_place": "Home", "to_place": "Lakeside", "minutes": 40}, BLOCK_CALL]:
            self.assertIn("outside", self.call(PLANNER, args)["message"])

    def test_a_question_is_not_an_instruction(self):
        call = {"action": "retime_matching", "words": ["lunch"], "minutes": 30}
        self.turn("should I make lunch 30 minutes?")
        blocked = self.call(PLANNER, call)
        self.assertIn("does not tell you to change the schedule", blocked["message"])
        self.assertIsNone(self.call(PLANNER, {**call, "preview": True}, {**FLOW, "dryRun": True, "batch": None}), "a preview writes nothing")
        self.assertIsNone(self.answer("It would look like this. Shall I?"))
        self.turn("yes")
        self.assertIsNone(self.call(PLANNER, {**call, "confirmed_by_user": True}, FLOW))

    def test_overlaps_are_still_asked_about(self):
        add = {"action": "event_add", "title": "Dentist", "date": "2026-11-27", "start": "15:00", "end": "16:00", "category": "personal"}
        self.turn("add the dentist tomorrow at 15:00")
        self.assertIn("first WITHOUT confirmed_by_user", self.call(PLANNER, {**add, "confirmed_by_user": True})["message"])
        self.assertIsNone(self.call(PLANNER, add, OVERLAP_Q))
        self.assertIn("1 keep both", self.call(PLANNER, {**add, "confirmed_by_user": True})["message"])
        self.turn("1")
        self.assertIsNone(self.call(PLANNER, {**add, "confirmed_by_user": True}, {"ok": True, "event": {"replaced": []}}))
        # a plain "needs the OK" (no overlap) in the same turn passes on the owner's words
        upd = {"action": "event_update", "event_id": "evt9abc", "start": "15:00"}
        self.turn("move the dentist to 15:00")
        self.assertIsNone(self.call(PLANNER, upd, {"ok": False, "error": {"code": "needs_confirmation", "message": "Changing a calendar event: nothing was changed yet."}}))
        self.assertIsNone(self.call(PLANNER, {**upd, "confirmed_by_user": True}, {"ok": True, "event": {}}))


class Words(unittest.TestCase):
    def test_instruction(self):
        for text in [MSG_1, MSG_2, "yes change it", "lunch is 30 minutes, apply it", "push it back 30 minutes", "make the gym longer",
                     "make lunch 30 minutes", "move it to 3pm", "undo", "delete the dentist tomorrow"]:
            self.assertTrue(harness.is_instruction(text), text)
        for text in ["I checked it", "yes", "tell me today's schedule", "check today's schedule", "shall I make lunch 30 minutes?", "don't change it",
                     "what if I move it?", "should I move it?", "did you move the gym?", "", None]:
            self.assertFalse(harness.is_instruction(text), text)

    def test_minutes(self):
        self.assertEqual(harness.minutes_in(MSG_1), {40, 50})
        self.assertEqual(harness.owner_minutes([MSG_1]), {40, 50, 10, 90})
        self.assertEqual(harness.minutes_in("it took 1.5 hours"), {90})
        self.assertEqual(harness.minutes_in("1 hour more"), {60})
        self.assertEqual(harness.minutes_in("30 min late"), {30})
        self.assertEqual(harness.minutes_in("at 9"), set())

    def test_routing_and_destructive_labels(self):
        self.assertEqual(harness.effective_action(BLOCK_CALL), "item_update")
        self.assertEqual(harness.effective_action({"action": "event_update", "event_id": "5f0c6c1e-1111-4a2b-8c3d-000000000001"}), "item_update")
        self.assertEqual(harness.effective_action({"action": "block_update", "block_id": "5f0c6c1e-1111-4a2b-8c3d-000000000001"}), "block_update")
        self.assertEqual(harness.destructive(PLANNER, {"action": "settings_update", "settings": {"travel": []}}), [])
        self.assertEqual(harness.destructive(PLANNER, {"action": "proposal_edit", "remove_items": [1, 2, 3, 4]}), ["delete"])
        self.assertFalse(turn_state.is_write(PLANNER, {"action": "reflow", "preview": True}))
        self.assertTrue(turn_state.is_write(PLANNER, {"action": "reflow"}))

    def test_strip_keeps_everything_else(self):
        text = "I changed it.\n- 12:00 → 12:50\n\n**🧾 What changed**\n- made up 1\n- made up 2\n\nThat is all."
        self.assertEqual(cs.strip_fake_footer(text), "I changed it.\n- 12:00 → 12:50\n\nThat is all.")


class FakeClient:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def request(self, method, path, body=None, retry=True):
        # bulk changes carry a requestKey (one run per key); bodies are compared without it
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
        client = FakeClient({("POST", "/planner/reflow"): flow, ("POST", "/planner/items/"): flow, ("POST", "/planner/travel/apply"): {**flow, "from": "Home", "to": "Lakeside", "minutes": 40, "trips": 1},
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
        out = self.run_action("travel_apply", client, from_place="Home", to_place="Lakeside", days=14)
        self.assertEqual(client.calls[-1][2], {"from": "Home", "to": "Lakeside", "days": 14})
        self.assertTrue(out["display"].startswith("Home → Lakeside travel 40 min: 1 trips"))
        self.assertEqual(self.run_action("travel_set", client, from_place="Home", to_place="Lakeside")["error"]["code"], "usage_error")
        undo = self.run_action("undo", client, preview=True)
        self.assertEqual(client.calls[-1][2], {"dryRun": True})
        self.assertIn("Nothing was undone", undo["display"])


if __name__ == "__main__":
    unittest.main()


class NoChangeFooterTest(unittest.TestCase):
    """Every lunch was already 30 minutes (changes: []) and the model said it had changed 23 of them."""

    def setUp(self):
        self._saved = (guard.TURNS, guard.GATE, turn_state.LEDGER)
        guard.TURNS = turn_state.LEDGER = turn_state.TurnLedger()

    def tearDown(self):
        guard.TURNS, guard.GATE, turn_state.LEDGER = self._saved

    def test_successful_call_that_changed_nothing_is_not_a_change(self):
        guard.pre_llm_call(session_id="s9", turn_id="t1", user_message="my lunch is 30 minutes. apply it to the schedule from now on")
        args = {"action": "retime_matching", "words": ["lunch"], "minutes": 30, "apply": True}
        result = {"ok": True, "batch": None, "changes": [], "unchanged": [{"date": "2026-11-27", "title": "Lunch (at home)"}]}
        guard.post_tool_call(tool_name="personal_ai_planner", args=args, result=json.dumps(result), session_id="s9", turn_id="t1")
        out = cs.transform_llm_output(response_text="Done: I changed 23 lunches to 30 minutes.", session_id="s9", turn_id="t1",
                                      model="kelly", platform="discord")
        self.assertIn(cs.NOTHING, out)
        self.assertIn("1 already as asked", out)
        self.assertNotIn("retime_matching", out)
        self.assertTrue(turn_state.changed_nothing("personal_ai_planner", {"action": "undo"}, {"ok": True, "undone": []}))
        self.assertFalse(turn_state.changed_nothing("personal_ai_planner", {"action": "travel_set"},
                                                    {"ok": True, "settingsChanged": True, "applied": None}))
        self.assertFalse(turn_state.changed_nothing("personal_ai_planner", args, {"ok": True, "changes": [{"title": "x"}]}))


class TravelIncidentTest(unittest.TestCase):
    """travel_set timed out while the planner kept writing; the model sent it again; the footer then said nothing changed
    (preview counted, top-level `changes` missed)."""

    def setUp(self):
        self._saved = (guard.TURNS, guard.GATE, turn_state.LEDGER)
        guard.TURNS = turn_state.LEDGER = turn_state.TurnLedger()

    def tearDown(self):
        guard.TURNS, guard.GATE, turn_state.LEDGER = self._saved

    def test_footer_counts_the_real_apply_and_not_the_preview(self):
        msg = "from northgate to lakeside takes 50 minutes, not 40. fix today and later to match"
        guard.pre_llm_call(session_id="s7", turn_id="t1", user_message=msg)
        base = {"action": "travel_set", "from_place": "Northgate Main Campus", "to_place": "Lakeside Campus", "minutes": 50, "apply": True}
        change = {"date": "2026-12-03", "kind": "event", "id": "r009", "title": "Travel Northgate → Lakeside",
                  "from": {"start": "12:00", "end": "12:40"}, "to": {"start": "12:00", "end": "12:50"}, "how": "changed"}
        preview = {"ok": True, "batch": None, "settingsChanged": False, "changes": [change]}
        real = {"ok": True, "batch": "5f0c6c1e-1111-4a2b-8c3d-000000000002", "settingsChanged": False, "changes": [change]}
        guard.post_tool_call(tool_name=PLANNER, args={**base, "preview": True}, result=json.dumps(preview), session_id="s7", turn_id="t1")
        writes, not_applied = guard.TURNS.summary("s7", "t1")
        self.assertEqual((writes, not_applied), ([], []))
        guard.post_tool_call(tool_name=PLANNER, args=base, result=json.dumps(real), session_id="s7", turn_id="t1")
        out = cs.transform_llm_output(response_text="Done: I changed the Northgate ↔ Lakeside travel time to 50 minutes.", session_id="s7",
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
        removed = [f"Moved: 11-26 item {i} 10:00-11:00 → 10:10-11:10" for i in range(cs.MAX_REMOVED + 3)] + ["Removed (replaced): Shower · dinner 2026-11-26 20:30-21:30"]
        out = cs.footer([(PLANNER, {"action": "travel_set"})], [], "I changed it", removed)
        self.assertIn("- 4 more changes (1 of them removed)", out)
        out = cs.footer([(PLANNER, {"action": "travel_set"})], [], "I changed it", removed[:-1])
        self.assertIn("- 3 more changes", out)
        self.assertNotIn("of them removed", out)
