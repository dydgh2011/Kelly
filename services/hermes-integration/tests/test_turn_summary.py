"""Tests for the code-made change footer (change_summary.py).

    python -m unittest discover -s services/hermes-integration/tests -v
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "plugins" / "personal-ai-controller"
_spec = importlib.util.spec_from_file_location("personal_ai_controller_summary_test", PLUGIN_DIR / "__init__.py",
                                               submodule_search_locations=[str(PLUGIN_DIR)])
plugin = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = plugin
_spec.loader.exec_module(plugin)
guard = plugin.guard
turn_state = plugin.turn_state
cs = plugin.change_summary

PLANNER = "personal_ai_planner"


class SummaryTest(unittest.TestCase):
    def setUp(self):
        self._saved = (guard.TURNS, guard.GATE, turn_state.LEDGER)
        guard.TURNS = turn_state.LEDGER = turn_state.TurnLedger()
        guard.GATE = guard.ConfirmationGate(clock=lambda: 1000.0)
        self.n = 0

    def tearDown(self):
        guard.TURNS, guard.GATE, turn_state.LEDGER = self._saved
        sys.modules.pop("hermes_cli", None)
        sys.modules.pop("hermes_cli.plugins", None)

    def turn(self, message="yes"):
        self.n += 1
        self.turn_id = f"s1:task:{self.n}"
        guard.pre_llm_call(session_id="s1", turn_id=self.turn_id, user_message=message)

    def call(self, tool, result, **args):
        blocked = guard.pre_tool_call(tool_name=tool, args=args, session_id="s1", turn_id=self.turn_id)
        if blocked is None:
            guard.post_tool_call(tool_name=tool, args=args, result=json.dumps(result), session_id="s1",
                                 turn_id=self.turn_id)
        return blocked

    def answer(self, text):
        return cs.transform_llm_output(response_text=text, session_id="s1", turn_id=self.turn_id, model="kelly",
                                       platform="discord")

    def test_lists_the_changes_that_succeeded(self):
        self.turn("add the dentist tomorrow at 3")
        self.call(PLANNER, {"ok": True, "display": "..."}, action="day", date="2026-11-27")
        self.call(PLANNER, {"ok": True}, action="event_add", title="Dentist", date="2026-11-27", start="15:00", end="16:00",
                  category="personal")
        self.call("personal_ai_knowledge", {"ok": True}, action="fact_add", page="preferences", text="No studying in the morning")
        self.call(PLANNER, {"ok": False, "error": {"code": "server_error"}}, action="todo_add", title="Broken", estimate_minutes=30)
        out = self.answer("I added the dentist tomorrow at 15:00.")
        self.assertTrue(out.startswith("I added the dentist tomorrow at 15:00.\n\n🧾"))
        self.assertIn("- planner event_add: Dentist 2026-11-27 15:00 16:00", out)
        self.assertIn("- knowledge store fact_add: preferences No studying in the morning", out)
        self.assertNotIn("Broken", out)
        self.assertNotIn(" day", out)

    def test_warns_when_the_answer_claims_a_change_that_did_not_happen(self):
        self.turn("keep exam days free from now on")
        out = self.answer("I saved it. Nothing else goes on exam or quiz days.")
        self.assertTrue(out.endswith(cs.NOTHING))
        # a change that only asked for the OK, or was blocked, is named as not applied
        self.turn()
        self.call(PLANNER, {"ok": False, "error": {"code": "needs_confirmation", "message": "..."}},
                  action="event_remove", event_id="e1")
        self.call(PLANNER, {"ok": True}, action="event_remove", event_id="e2", confirmed_by_user=True)  # gate: not shown
        out = self.answer("I removed the event.")
        self.assertIn(cs.NOTHING, out)
        self.assertIn("2 waiting for your OK or failed", out)

    def test_nothing_is_added_without_changes_or_claims(self):
        self.turn()
        self.call(PLANNER, {"ok": True}, action="week")
        for text in ["This is your week.", "Not added yet. Shall I?", "That one is not on the calendar.",
                     "The event you added last time is still there.", "I have not added it yet.", "Should I add it?", ""]:
            self.assertIsNone(self.answer(text), text)

    def test_builtin_memory_write_is_named_as_not_the_knowledge_store(self):
        # "I remembered that" after a Hermes memory add (USER.md), no knowledge fact
        self.turn("I like short summaries, remember that.")
        self.call("memory", {"success": True, "message": "Entry added."}, action="add", target="user",
                  content="User likes short summaries")
        out = self.answer("I remembered that: short summaries.")
        self.assertIn("🧾", out)
        self.assertIn("- Hermes's own memo (not the knowledge store) add: User likes short summaries", out)
        # without any write, the same claim gets the warning
        self.turn()
        self.assertTrue(self.answer("I remembered that.").endswith(cs.NOTHING))
        self.assertTrue(cs.claims_change("I remembered that."))
        self.assertFalse(cs.claims_change("Shall I remember it?"))

    def test_claim_patterns(self):
        for text in ["I added it", "Added.", "Done, it is on your calendar", "I moved it", "I've removed the gym", "Saved.", "It's been updated",
                     "All done!", "I put it at 3pm", "I added it to your calendar", "Updated.", "I've saved that preference"]:
            self.assertTrue(cs.claims_change(text), text)
        for text in ["Shall I add it?", "I'll add it", "I did not add it", "I couldn't change it", "the item you added before", "I didn't add it", "not updated"]:
            self.assertFalse(cs.claims_change(text), text)

    def test_never_shows_a_login_code_and_caps_the_list(self):
        self.turn()
        self.call("personal_ai_worker_login", {"ok": True}, action="code", agent="claude", code="SECRET-CODE-123")
        for i in range(12):
            self.call(PLANNER, {"ok": True}, action="todo_add", title=f"Todo {i}", estimate_minutes=30)
        out = self.answer("I added them")
        self.assertNotIn("SECRET-CODE-123", out)
        self.assertIn("- login code: claude", out)
        self.assertIn("and 5 more", out)

    def test_other_turns_and_sessions_are_not_mixed(self):
        self.turn()
        self.call(PLANNER, {"ok": True}, action="todo_add", title="A", estimate_minutes=30)
        self.turn()
        self.assertIsNone(self.answer("This is your week"))
        self.assertIn(cs.NOTHING, self.answer("I added it"), "the change of the previous turn is not this turn's")
        self.assertIn(cs.NOTHING, cs.transform_llm_output(response_text="I added it", session_id="s2", turn_id="s2:x"))

    def test_composes_with_the_knowledge_footer(self):
        calls = []

        def knowledge_check(response_text="", session_id="", **_):
            calls.append(response_text)
            return response_text + "\n\n📌 From the store (left out of the answer, added by code)\n- STA301 final 12/10"

        def narrow(response_text):  # a callback that declares only some fields
            return None

        class Manager:
            def __init__(self, hooks):
                self._hooks = {"transform_llm_output": hooks}

            @classmethod
            def _invoke_hook_callback(cls, callback, payload):
                import inspect
                params = inspect.signature(callback).parameters
                if any(p.kind == p.VAR_KEYWORD for p in params.values()):
                    return callback(**payload)
                return callback(**{k: v for k, v in payload.items() if k in params})

        manager = Manager([cs.transform_llm_output, narrow, knowledge_check])
        hermes_cli = types.ModuleType("hermes_cli")
        hermes_plugins = types.ModuleType("hermes_cli.plugins")
        hermes_plugins.get_plugin_manager = lambda: manager
        hermes_cli.plugins = hermes_plugins
        sys.modules["hermes_cli"], sys.modules["hermes_cli.plugins"] = hermes_cli, hermes_plugins

        self.turn()
        self.call(PLANNER, {"ok": True}, action="todo_add", title="STA301 study", estimate_minutes=90)
        out = self.answer("I added the todo.")
        self.assertEqual(calls, ["I added the todo."], "the knowledge check sees the model's answer")
        self.assertLess(out.index("📌 From the store"), out.index("🧾"), "both notes, the change list last")
        # no footer: leave the answer to the other hooks (Hermes then takes the knowledge note itself)
        self.turn()
        self.assertIsNone(self.answer("This is your week"))
        # if another transform hook runs first, say so in the log (its note would hide this footer)
        manager._hooks["transform_llm_output"] = [knowledge_check, cs.transform_llm_output]
        cs._warned_not_first = False
        self.turn()
        self.call(PLANNER, {"ok": True}, action="todo_add", title="x", estimate_minutes=30)
        with self.assertLogs("personal_ai.changes", "WARNING"):
            self.assertIn("🧾", self.answer("I added it"))

    def test_a_failing_chained_hook_does_not_cost_the_footer(self):
        def broken(**_):
            raise RuntimeError("boom")

        class Manager:
            _hooks = {"transform_llm_output": [cs.transform_llm_output, broken]}

        hermes_cli = types.ModuleType("hermes_cli")
        hermes_plugins = types.ModuleType("hermes_cli.plugins")
        hermes_plugins.get_plugin_manager = lambda: Manager()
        hermes_cli.plugins = hermes_plugins
        sys.modules["hermes_cli"], sys.modules["hermes_cli.plugins"] = hermes_cli, hermes_plugins
        self.turn()
        self.call(PLANNER, {"ok": True}, action="todo_add", title="x", estimate_minutes=30)
        self.assertTrue(self.answer("I added it").startswith("I added it\n\n🧾"))

    def test_never_raises(self):
        self.assertIsNone(cs.transform_llm_output())
        self.assertIsNone(cs.transform_llm_output(response_text=None))
        self.assertIsNone(cs.transform_llm_output(response_text="x", session_id=object()))


if __name__ == "__main__":
    unittest.main()
