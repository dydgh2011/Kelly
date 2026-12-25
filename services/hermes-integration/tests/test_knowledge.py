"""Tests for the personal-ai-knowledge memory provider and its tool (no Hermes needed)."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "plugins" / "personal-ai-knowledge"
_spec = importlib.util.spec_from_file_location("personal_ai_knowledge_plugin", PLUGIN_DIR / "__init__.py",
                                               submodule_search_locations=[str(PLUGIN_DIR)])
plugin = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = plugin
_spec.loader.exec_module(plugin)
kc = plugin.kc

UUID = "0f8fad5b-d9cb-469f-a165-70867728950e"


class FakeClient:
    """Records calls; answers from a table of (method, path) -> response or KnowledgeError."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def call(self, method, path, query=None, body=None, timeout=30.0):
        self.calls.append((method, path, query, body))
        answer = self.answers.get((method, path), {})
        if callable(answer):
            answer = answer(query)
        if isinstance(answer, Exception):
            raise answer
        return answer


class RedactTest(unittest.TestCase):
    def test_credentials_are_replaced(self):
        text = ("hook https://discord.com/api/webhooks/123456789/AbC-def_ghi and key sk-ant-api03-abcdefghijklmnopqrstuvwx "
                "AIzaSyA1234567890abcdefghijklmnopqrstuv ghp_abcdefghijklmnopqrstuvwxyz0123456789 "
                "Bearer abcdefghijklmnopqrstuvwxyz123 \ube44\ubc00\ubc88\ud638: hunter2 password=letmein")
        out = kc.redact(text)
        for secret in ("AbC-def_ghi", "abcdefghijklmnopqrstuvwx", "AIzaSyA", "ghp_", "Bearer abcdefghijklmnop", "hunter2", "letmein"):
            self.assertNotIn(secret, out)
        self.assertIn("[redacted:discord-webhook]", out)
        self.assertIn("\ube44\ubc00\ubc88\ud638: [redacted:password]", out)
        self.assertEqual(kc.redact("CSC303 homework due Friday"), "CSC303 homework due Friday")


class ToolTest(unittest.TestCase):
    def run_tool(self, client, **args):
        return kc.run_tool(args, client=client)

    def test_validation_happens_before_any_call(self):
        client = FakeClient()
        cases = [
            ({"action": "drop_table"}, "usage_error"),
            ({"action": "search"}, "usage_error"),
            ({"action": "fact_add", "page": "Gym"}, "usage_error"),
            ({"action": "fact_change", "fact_id": "../x", "text": "y"}, "usage_error"),
            ({"action": "activity_change", "activity_id": "1"}, "usage_error"),
            ({"action": "timeline", "date_from": "11/20"}, "usage_error"),
            ({"action": "raw", "raw_id": "../../k.db"}, "usage_error"),
            ({"action": "page_save", "summary": "x"}, "usage_error"),
        ]
        for args, code in cases:
            self.assertEqual(self.run_tool(client, **args)["error"]["code"], code, args)
        self.assertEqual(client.calls, [])

    def test_actions_map_to_fixed_routes_with_camel_case_fields(self):
        client = FakeClient({("GET", "/search"): {"results": [
            {"kind": "fact", "id": UUID, "title": "Gym", "snippet": "Gym: Mon, Wed, Fri", "page": {"slug": "gym", "title": "Gym", "type": "habit"},
             "date": "2026-11-22", "match": "both"}]}})
        found = self.run_tool(client, action="search", q="gym when", kinds=["fact", "bogus"], limit=5)
        self.assertEqual(found["results"], [{"kind": "fact", "title": "Gym", "snippet": "Gym: Mon, Wed, Fri", "page": "Gym", "date": "2026-11-22", "id": UUID}])
        self.assertEqual(client.calls[-1][2], {"q": "gym when", "limit": 5, "kinds": "fact"})
        self.assertIsNone(found["note"])
        raw_client = FakeClient({("GET", "/search"): {"results": [
            {"kind": "raw", "id": UUID, "title": "[STA 301] @136 Final Exam Formula Sheet?", "snippet": "will we be given a formula sheet"}]}})
        raw_found = self.run_tool(raw_client, action="search", q="formula sheet")
        self.assertIn("action raw", raw_found["note"])
        self.run_tool(client, action="fact_add", page="Gym", text="Moved to Tue and Thu evenings", observed_on="2026-11-22", source_raw_id=UUID)
        self.assertEqual(client.calls[-1][:2], ("POST", "/facts"))
        self.assertEqual(client.calls[-1][3], {"page": "Gym", "text": "Moved to Tue and Thu evenings", "sourceRawId": UUID, "observedOn": "2026-11-22"})
        self.run_tool(client, action="fact_change", fact_id=UUID, remove=True, reason="stopped")
        self.assertEqual(client.calls[-1][1:], (f"/facts/{UUID}", None, {"remove": True, "reason": "stopped"}))
        self.run_tool(client, action="link", from_page="CSC303", to_page="Internship prep", relation="goal_of")
        self.assertEqual(client.calls[-1][3], {"from": "CSC303", "to": "Internship prep", "relation": "goal_of"})
        self.run_tool(client, action="activity_add", title="Heap problems", kind="study", minutes=90, pages=["CSC303"], at="2026-11-21T19:00")
        self.assertEqual(client.calls[-1][3], {"at": "2026-11-21T19:00", "minutes": 90, "kind": "study", "title": "Heap problems", "pages": ["CSC303"]})
        self.run_tool(client, action="activity_change", activity_id=UUID, remove=True, title="ignored")
        self.assertEqual(client.calls[-1][3], {"remove": True})
        self.run_tool(client, action="timeline", date_from="2026-11-01", page="CSC303")
        self.assertEqual(client.calls[-1][2]["from"], "2026-11-01")
        note = self.run_tool(client, action="note", text="wifi password: abc123 remember it", title="Memo")
        self.assertTrue(note["ok"])
        self.assertEqual(client.calls[-1][3]["text"], "wifi password: [redacted:password] remember it")
        self.run_tool(client, action="raw", raw_id=UUID, offset=6000)
        self.assertEqual(client.calls[-1][1:3], (f"/raw/{UUID}", {"offset": 6000, "limit": 6000}))

    def test_purge_needs_the_owners_confirmation(self):
        client = FakeClient()
        unconfirmed = self.run_tool(client, action="purge", target="fact", fact_id=UUID, reason="saved by mistake")
        self.assertEqual(unconfirmed["error"]["code"], "needs_confirmation")
        self.assertEqual(self.run_tool(client, action="purge", target="fact", fact_id=UUID, confirmed_by_user=True)["error"]["code"], "usage_error")
        self.assertEqual(self.run_tool(client, action="purge", target="disk", reason="x", confirmed_by_user=True)["error"]["code"], "usage_error")
        self.assertEqual(client.calls, [])
        self.run_tool(client, action="purge", target="fact", fact_id=UUID, reason="saved by mistake", confirmed_by_user=True)
        self.assertEqual(client.calls[-1][1:], ("/purge", None, {"target": "fact", "reason": "saved by mistake", "id": UUID}))
        self.run_tool(client, action="purge", target="page", page="Old project", reason="not needed", confirmed_by_user=True)
        self.assertEqual(client.calls[-1][3], {"target": "page", "reason": "not needed", "page": "Old project"})

    def test_page_adds_facts_from_linked_pages_that_mention_it(self):
        pages = {
            "MAT301": {"page": {"slug": "mat301", "title": "MAT301", "type": "course", "aliases": ["Linear Algebra"]},
                       "facts": [{"id": UUID, "text": "Test 1 27/30", "observedOn": "2026-10-15"}],
                       "links": [{"relation": "covers", "to": {"slug": "tf", "title": "Justified T/F", "type": "topic"}},
                                 {"relation": "covers", "to": {"slug": "eig", "title": "Eigenvalues and diagonalization", "type": "topic"}},
                                 {"relation": "covers", "to": {"slug": "gone", "title": "Gone", "type": "topic"}}],
                       "linkedFrom": [{"relation": "part_of", "from": {"slug": "me", "title": "Me", "type": "me"}}]},
            "tf": {"page": {"slug": "tf"}, "facts": [
                {"id": "a", "text": "MAT 301 Quiz 1 T/F 0/1, Test 1 4(b) 0 marks", "observedOn": "2026-11-23"},
                {"id": "b", "text": "STA301 has T/F too", "observedOn": "2026-11-23"}]},
            "eig": {"page": {"slug": "eig"}, "facts": [{"id": "c", "text": "Linear Algebra section 3.3", "observedOn": "2026-09-02"}]},
            "gone": kc.KnowledgeError("not_found", "No page", 404),
        }
        client = FakeClient({("GET", "/page"): lambda q: pages[q["ref"]]})
        result = self.run_tool(client, action="page", page="MAT301")
        self.assertTrue(result["ok"])
        self.assertEqual(result["linkedFacts"], [
            {"page": "Justified T/F", "type": "topic",
             "facts": [{"id": "a", "text": "MAT 301 Quiz 1 T/F 0/1, Test 1 4(b) 0 marks", "observedOn": "2026-11-23"}]},
            {"page": "Eigenvalues and diagonalization", "type": "topic",
             "facts": [{"id": "c", "text": "Linear Algebra section 3.3", "observedOn": "2026-09-02"}]},
        ])
        self.assertIn("linkedFacts holds", result["note"])
        self.assertIn("never name fields", result["note"])      # course pages get the answering note
        self.assertEqual(result["recordedMistakes"], [
            {"page": "Justified T/F", "text": "MAT 301 Quiz 1 T/F 0/1, Test 1 4(b) 0 marks"}])  # "27/30", "section 3.3" are not mistakes
        self.assertEqual([c[2]["ref"] for c in client.calls], ["MAT301", "tf", "eig", "gone"])   # never the owner page
        plain = self.run_tool(FakeClient({("GET", "/page"): {"page": {"slug": "x", "title": "Gym"}, "facts": []}}),
                              action="page", page="Gym")
        self.assertNotIn("linkedFacts", plain)
        self.assertNotIn("note", plain)

    def test_errors_come_back_as_results(self):
        client = FakeClient({("GET", "/page"): kc.KnowledgeError("not_found", 'No page "CSC26"', 404, {"similar": ["CSC303"]})})
        result = self.run_tool(client, action="page", page="CSC26")
        self.assertEqual(result["error"], {"code": "not_found", "message": 'No page "CSC26"', "httpStatus": 404, "similar": ["CSC303"]})


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"PERSONAL_AI_BROKER_URL": "http://broker", "PERSONAL_AI_DOCUMENTS_DIR": self.tmp.name}
        self.client = FakeClient({
            ("GET", "/profile"): {"text": "Lakeside student, early riser", "pages": "course: CSC303", "pageCount": 1},
            ("GET", "/recall"): {"text": "- Gym: Mon, Wed, Fri morning", "count": 1},
        })
        self.provider = plugin.KnowledgeProvider(env=self.env, client=self.client)
        self.provider.initialize("s1", platform="discord", agent_context="primary")
        self._spawn = plugin.spawn_context_thread
        plugin.spawn_context_thread = lambda target, *, name, daemon=True, args=(), kwargs=None: _Sync(target, args)

    def tearDown(self):
        plugin.spawn_context_thread = self._spawn
        self.tmp.cleanup()

    def test_system_prompt_has_rules_and_profile(self):
        block = self.provider.system_prompt_block()
        self.assertIn("personal_ai_knowledge", block)
        self.assertIn("Lakeside student", block)
        self.assertIn("course: CSC303", block)
        self.assertEqual(self.provider.name, "personal-ai-knowledge")
        self.assertTrue(self.provider.is_available())

    def test_prefetch_recalls_only_for_real_messages(self):
        self.assertEqual(self.provider.prefetch(""), "")
        text = self.provider.prefetch("tell me my gym routine")
        self.assertTrue(text.startswith("## Known about the owner"))
        self.assertIn("Mon, Wed, Fri", text)
        self.assertEqual(self.provider.recall_status().count, 1)
        self.client.answers[("GET", "/recall")] = kc.KnowledgeError("unavailable", "down")
        self.assertEqual(self.provider.prefetch("my gym routine"), "")
        self.assertIsNone(self.provider.recall_status())

    def test_sync_turn_keeps_turns_and_attachments_redacted(self):
        (Path(self.tmp.name) / "doc_0123456789ab_notes.txt").write_text("Quiz 1 on Oct 3\nkey sk-ant-api03-abcdefghijklmnopqrstuvwx", encoding="utf-8")
        user = ("[The user sent a document: 'notes.txt'. It is saved at: /opt/data/cache/documents/doc_0123456789ab_notes.txt. "
                "Its text is not inlined here.]\n\nsort this out. The webhook is https://discord.com/api/webhooks/1/abcDEF")
        self.provider.sync_turn(user, "Sorted it out", session_id="s1", turn_author={"name": "owner"})
        raw = [c for c in self.client.calls if c[:2] == ("POST", "/raw")]
        doc = [c for c in self.client.calls if c[:2] == ("POST", "/raw/document")]
        self.assertEqual(len(raw), 1)
        body = raw[0][3]
        self.assertEqual(body["source"], "chat")
        self.assertEqual(body["kind"], "discord-turn")
        self.assertTrue(body["externalId"].startswith("turn:"))
        self.assertNotIn("abcDEF", body["text"])
        self.assertIn("kelly: Sorted it out", body["text"])
        self.assertEqual(body["meta"]["author"], "owner")
        self.assertEqual(len(doc), 1)
        self.assertEqual(doc[0][3]["file"], "doc_0123456789ab_notes.txt")
        self.assertIn("Quiz 1 on Oct 3", doc[0][3]["text"])
        self.assertNotIn("abcdefghijklmnopqrstuvwx", doc[0][3]["text"])
        # The same turn again gets the same external id (the store de-duplicates it).
        self.provider.sync_turn(user, "Sorted it out", session_id="s1")
        ids = [c[3]["externalId"] for c in self.client.calls if c[:2] == ("POST", "/raw")]
        self.assertEqual(ids[0], ids[1])

    def test_subagents_and_cron_do_not_store(self):
        sub = plugin.KnowledgeProvider(env=self.env, client=self.client)
        sub.initialize("s2", platform="cron", agent_context="cron")
        before = len(self.client.calls)
        sub.sync_turn("hello there", "hi")
        self.assertEqual(len(self.client.calls), before)

    def test_tool_dispatch(self):
        self.assertEqual([s["name"] for s in self.provider.get_tool_schemas()], ["personal_ai_knowledge"])
        bad = json.loads(self.provider.handle_tool_call("other_tool", {}))
        self.assertEqual(bad["error"]["code"], "usage_error")
        ok = json.loads(self.provider.handle_tool_call("personal_ai_knowledge", {"action": "profile"}))
        self.assertTrue(ok["ok"])

    def test_register_uses_the_memory_provider_hook(self):
        seen = []

        class Ctx:
            def register_memory_provider(self, provider):
                seen.append(provider)

        plugin.register(Ctx())
        self.assertIsInstance(seen[0], plugin.KnowledgeProvider)

        hooks = []

        class HookCtx(Ctx):
            def register_hook(self, name, callback):
                hooks.append((name, callback))

        plugin.register(HookCtx())
        self.assertEqual([h[0] for h in hooks], ["transform_llm_output"])


class CourseBriefTest(unittest.TestCase):
    """Code attaches the course record and appends asked-about facts the answer left out."""

    def setUp(self):
        cb = plugin.cb
        cb._index.update(at=0.0, pages=[])
        cb._pending.clear()
        pages = {
            "mat301": {"page": {"slug": "mat301", "title": "MAT301", "type": "course", "aliases": ["Linear Algebra"],
                                "summary": "Final 2026-12-19 (Sat) 09:00–12:00"},
                       "facts": [{"id": "1", "text": "Test 1: 27/30 (90%). Q2 9.5 (2d: miscalculated the third entry of A^{-1}b, 12→21)"},
                                 {"id": "2", "text": "Grading: 2 tests 20% each · final 40%"}],
                       "links": [{"relation": "covers", "to": {"slug": "tf", "title": "Justified T/F", "type": "topic"}}]},
            "tf": {"page": {"slug": "tf", "title": "Justified T/F", "type": "topic"},
                   "facts": [{"id": "3", "text": "MAT301 Quiz 1 T/F 0/1, Test 1 question 5 7.5/10, (c) wrong justification, 0 marks"}]},
        }
        self.client = FakeClient({
            ("GET", "/pages"): {"pages": [{"slug": "mat301", "title": "MAT301", "type": "course"},
                                          {"slug": "tf", "title": "Justified T/F", "type": "topic"},
                                          {"slug": "x", "title": "Gym", "type": "habit"}]},
            ("GET", "/page"): lambda q: pages[q["ref"]],
        })
        self.cb = cb

    def test_brief_attaches_the_named_course_with_linked_facts(self):
        text = self.cb.brief(self.client, "what are my weak topics in MAT 301?", "s1")
        self.assertIn("## Course record", text)
        self.assertIn("27/30 (90%)", text)
        self.assertIn("[Justified T/F] MAT301 Quiz 1 T/F 0/1", text)
        self.assertEqual(self.cb.brief(self.client, "linear algebra grading?", "s2").count("### MAT301"), 1)   # alias
        self.assertEqual(self.cb.brief(self.client, "I went to the gym today", "s3"), "")                     # not a course/topic

    def test_check_appends_only_what_the_answer_left_out(self):
        self.cb.brief(self.client, "what are my weak topics in MAT301?", "s1")
        full = "Test 1 27/30 (90%), Q2 9.5 miscalculated 12→21. Quiz 1 0/1, question 5 7.5/10."
        self.assertIsNone(self.cb.check(full, "s1"))
        self.cb.brief(self.client, "what are my weak topics in MAT301?", "s1")
        out = self.cb.check("Justifying T/F answers is weak.", "s1")
        self.assertTrue(out.startswith("Justifying T/F answers is weak.\n\n📌 From the notes"))
        self.assertIn("[MAT301] Test 1: 27/30 (90%)", out)
        self.assertIn("[Justified T/F] MAT301 Quiz 1", out)
        self.assertNotIn("Grading", out)                       # grading was not asked
        self.assertIsNone(self.cb.check("Another answer", "s1"))       # pending is used once
        self.assertIsNone(self.cb.check("Any answer", "other"))    # no brief for this session

    def test_headline_count_and_total_score_are_never_optional(self):
        fact = "Practice: 109 exercises by chapter: ch1 10 · ch2 18 · ch3 17 · ch4 25"
        self.assertFalse(self.cb._covered(fact, "Course notes: ch1 10, ch2 18, ch3 17, ch4 25"))
        self.assertTrue(self.cb._covered(fact, "109 exercises (10, 18, 17)"))
        self.assertFalse(self.cb._covered("Test 1: 27/30 (90%), Q2 9.5, Q5 7.5", "Q2 9.5, Q5 7.5, 90%"))

    def test_provider_hook_never_breaks_a_reply(self):
        provider = plugin.KnowledgeProvider(env={"PERSONAL_AI_BROKER_URL": "http://broker"}, client=self.client)
        self.assertIsNone(provider.check_answer(response_text="hi", session_id="none"))

    def test_long_documents_get_no_appended_notes(self):
        provider = plugin.KnowledgeProvider(env={"PERSONAL_AI_BROKER_URL": "http://broker"}, client=self.client)
        called = []
        old = plugin.cb.check, plugin.sb.check
        plugin.cb.check = plugin.sb.check = lambda text, sid: called.append(1) or text + "\n📌"
        try:
            self.assertIsNone(provider.check_answer(response_text="# Plan\n" + "x" * plugin.ANSWER_CHECK_MAX_CHARS, session_id="s"))
            self.assertEqual(called, [])
            self.assertTrue(provider.check_answer(response_text="short answer", session_id="s").endswith("📌"))
        finally:
            plugin.cb.check, plugin.sb.check = old


class EnglishStoreTest(unittest.TestCase):
    """Stored text is English; a page is found by its title, course code or any other name of it."""

    def setUp(self):
        cb = plugin.cb
        cb._index.update(at=0.0, pages=[])
        cb._pending.clear()
        pages = {
            "linear-algebra": {"page": {"slug": "linear-algebra", "title": "Linear Algebra", "type": "course",
                                        "aliases": ["MAT301", "lin alg"]},
                               "facts": [{"id": "1", "text": "Test 1: 27/30 (90%). Q2 calculation mistake (12→21)"},
                                         {"id": "2", "text": "Grading: 2 tests 20% each · final 40%"},
                                         {"id": "3", "text": "Final exam 2026-12-19 (Sat) 09:00–12:00, Main Gym"},
                                         {"id": "4", "text": "Practice: 109 exercises by chapter: ch1 10 · ch2 18"}],
                               "links": [{"relation": "covers", "to": {"slug": "eigen", "title": "Eigenvalues", "type": "topic"}}]},
            "eigen": {"page": {"slug": "eigen", "title": "Eigenvalues", "type": "topic", "aliases": ["eigenvectors"]},
                      "facts": [{"id": "5", "text": "MAT301 Test 1 4(b): wrong justification, lost 2.5 marks"}]},
        }
        self.client = FakeClient({
            ("GET", "/pages"): {"pages": [
                {"slug": "linear-algebra", "title": "Linear Algebra", "type": "course", "aliases": ["MAT301", "lin alg"]},
                {"slug": "eigen", "title": "Eigenvalues", "type": "topic", "aliases": ["eigenvectors"]},
                {"slug": "gym", "title": "Gym", "type": "habit", "aliases": ["workout"]}]},
            ("GET", "/page"): lambda q: pages[q["ref"]],
        })
        self.cb = cb

    def test_rules_and_tool_say_store_in_english(self):
        self.assertIn("Store in English", plugin.RULES)
        self.assertIn("written in English", kc.SCHEMA["description"])
        self.assertIn("lin alg", kc.SCHEMA["parameters"]["properties"]["aliases"]["description"])
        skill = (PLUGIN_DIR.parents[1] / "skills" / "personal-ai-knowledge" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("## Stored language: English", skill)
        self.assertNotIn("in the owner's language", skill)

    def test_a_question_finds_pages_by_alias_without_extra_reads(self):
        text = self.cb.brief(self.client, "where am I weak in lin alg?", "s1")
        self.assertIn("### Linear Algebra (course)", text)
        self.assertEqual(self.cb.brief(self.client, "what did I get wrong with eigenvectors?", "s2").count("### Eigenvalues"), 1)
        self.assertEqual(self.cb.brief(self.client, "I went to the gym today", "s3"), "")          # not a course/topic
        page_reads = [c for c in self.client.calls if c[1] == "/page" and c[2]["ref"] not in ("linear-algebra", "eigen")]
        self.assertEqual(page_reads, [])
        self.assertEqual(sum(1 for c in self.client.calls if c[1] == "/pages"), 1)        # aliases came with the index

    def test_untyped_facts_are_picked_for_each_question(self):
        page = "Linear Algebra"
        facts = [(page, {"text": t}) for t in (
            "Test 1: 27/30 (90%). Q2 calculation mistake (12→21)",
            "Grading: 2 tests 20% each · final 40%",
            "Final exam 2026-12-19 (Sat) 09:00–12:00, Main Gym",
            "Practice: 109 exercises by chapter: ch1 10 · ch2 18",
            "MAT301 Test 1 4(b): wrong justification, lost 2.5 marks",
            "Late: -10% per day",
            "Office hours Mon 14:00–15:00 (not an exam)",
        )]
        texts = lambda query: [t for _, t in self.cb._required(query, facts)]
        weak = ["Test 1: 27/30 (90%). Q2 calculation mistake (12→21)", "MAT301 Test 1 4(b): wrong justification, lost 2.5 marks"]
        self.assertEqual(texts("What are my weak points in MAT301?"), weak)
        self.assertEqual(texts("where did I lose marks?"), weak)
        self.assertEqual(texts("How is MAT301 weighted? grading?"), ["Grading: 2 tests 20% each · final 40%"])
        self.assertEqual(texts("how much is each test worth?"), ["Grading: 2 tests 20% each · final 40%"])
        self.assertIn("Final exam 2026-12-19 (Sat) 09:00–12:00, Main Gym", texts("When is the final exam?"))
        self.assertEqual(texts("Where can I practice? past exams?"), ["Practice: 109 exercises by chapter: ch1 10 · ch2 18"])
        self.assertEqual(texts("where are the exercises?"), ["Practice: 109 exercises by chapter: ch1 10 · ch2 18"])
        # mistake words, without catching rules
        for text in ("Q3 wrong denominator", "lost 2 marks on Q4", "careless sign error, missed (b)", "weak point: proofs"):
            self.assertTrue(kc.MISTAKE.search(text), text)
        for text in ("Late: -10% per day", "No justification means 0 marks", "Grading: final 40%"):
            self.assertFalse(kc.MISTAKE.search(text), text)

    def test_check_appends_facts_left_out(self):
        self.cb.brief(self.client, "MAT301 weak points?", "s1")
        out = self.cb.check("Justification T/F is weak.", "s1")
        self.assertIn("[Linear Algebra] Test 1: 27/30 (90%)", out)
        self.assertIn("[Eigenvalues] MAT301 Test 1 4(b): wrong justification", out)


class ScheduleBriefTest(unittest.TestCase):
    """Code lists every dated item, so 'first/next' never comes from one course."""

    def setUp(self):
        from datetime import date, datetime
        sb = plugin.sb
        self.sb = sb
        sb._cache.clear()
        sb._pending.clear()
        self._now, self._planner_items, self._school = sb.now, sb._planner_items, sb._school_pending
        sb._school_pending = lambda: []
        sb.now = lambda: datetime(2026, 11, 24, 1, 2, tzinfo=sb.TZ)
        sb._planner_items = lambda: [
            {"date": date(2026, 11, 26), "start": None, "end": None, "what": "Todo due · Art Technical Test", "source": "planner"},
            {"date": date(2026, 11, 26), "start": None, "end": None, "what": "Calendar · Due: Art Technical Test", "source": "planner"},
            {"date": date(2026, 12, 16), "start": "09:00", "end": "12:00", "what": "Calendar · CSC302 Final Exam", "source": "planner"},
        ]
        pages = {
            "csc302": {"page": {"title": "CSC302", "summary": "Theory of computation. Final 12/16"},
                       "facts": [{"text": "Final: 2026-12-16 (Wed) 09:00–12:00, Main Gym A/B"}]},
            "sta301": {"page": {"title": "STA301", "summary": "Probability. Final 12/10"},
                       "facts": [{"text": "Final: 2026-12-10 (Thu) 17:00–20:00, Main Gym A/B"},
                                 {"text": "Term Test 2 (2026-11-14): 16.5/25"}]},
        }
        self.client = FakeClient({
            ("GET", "/pages"): {"pages": [{"slug": "csc302"}, {"slug": "sta301"}]},
            ("GET", "/page"): lambda q: pages[q["ref"]],
        })

    def tearDown(self):
        self.sb.now, self.sb._planner_items, self.sb._school_pending = self._now, self._planner_items, self._school

    def test_undecided_school_deadlines_are_attached_for_todo_questions(self):
        self.sb._school_pending = lambda: [{"id": "quercus:1234567", "course": "CSC302", "title": "Week 11 Exercises",
                                            "dueLocal": "2026-11-25 19:00", "status": "pending"}]
        text = self.sb.brief(self.client, "what do I need to do today?", "s6")
        self.assertIn("School deadlines not decided yet", text)
        self.assertIn("- quercus:1234567 · CSC302 Week 11 Exercises · due 2026-11-25 19:00 Toronto", text)
        self.assertEqual(self.sb.brief(self.client, "I feel good today", "s7"), "")
        def boom():
            raise RuntimeError("school down")
        self.sb._school_pending = boom
        self.sb._cache.clear()
        text = self.sb.brief(self.client, "when is the next deadline?", "s8")
        self.assertNotIn("School deadlines", text)
        self.assertNotIn("could not read", text)   # the school list is optional, never reported as missing

    def test_upcoming_lists_every_course_sorted_with_time_left(self):
        text = self.sb.brief(self.client, "when is my first final? how long do I have?", "s1")
        lines = [l for l in text.splitlines() if l[:1].isdigit()]
        self.assertIn("2026-11-24(Tue) 01:02 Toronto", text)
        self.assertTrue(lines[0].startswith("1. 2026-11-26(Thu) · Todo due · Art Technical Test · 2 days left"))
        self.assertEqual(len(lines), 3)                                    # calendar copies merged, past test dropped
        self.assertIn("2026-12-10(Thu) 17:00–20:00 · STA301", lines[1])
        self.assertIn("16 days 15 h left", lines[1])
        self.assertIn("CSC302", lines[2])
        self.assertEqual(self.sb._pending["s1"]["first"]["what"][:6], "STA301")   # "final" picks finals only

    def test_check_appends_the_first_item_when_the_answer_misses_its_date(self):
        self.sb.brief(self.client, "which final is the earliest?", "s1")
        out = self.sb.check("The first one is CSC302, 2026-12-16.", "s1")
        self.assertIn("📌 From the schedule", out)
        self.assertIn("2026-12-10(Thu) 17:00–20:00 · STA301", out)
        self.sb.brief(self.client, "which final is the earliest?", "s1")
        self.assertIsNone(self.sb.check("STA301, December 10 at 17:00.", "s1"))
        # the answer may name the date with the month as a word
        for said in ("December 10", "Dec 10", "10 December"):
            self.assertIn(said, self.sb._date_forms(self.sb.date(2026, 12, 10)))

    def test_all_courses_for_comparisons_only_without_a_named_course(self):
        self.assertIn("- STA301: Probability", self.sb.brief(self.client, "which course is my weakest?", "s2"))
        self.assertEqual(self.sb.brief(self.client, "exercises per course for CSC302", "s3"), "")
        self.assertEqual(self.sb.brief(self.client, "compare all my courses, CSC 302 too", "s3"), "")
        self.assertIn("- STA301", self.sb.brief(self.client, "which course needs me for 120 minutes?", "s3"))
        self.assertEqual(self.sb.brief(self.client, "I feel good today", "s4"), "")

    def test_a_slow_or_failing_source_is_left_out_and_said(self):
        def boom():
            raise RuntimeError("planner down")
        self.sb._planner_items = boom
        text = self.sb.brief(self.client, "when is my next exam?", "s5")
        self.assertIn("could not read: planner", text)
        self.assertIn("STA301", text)

    def test_a_slow_source_never_holds_the_reply_past_the_budget(self):
        import threading
        import time as t
        release = threading.Event()

        def slow():
            release.wait(5)
            return []
        self.sb._planner_items = slow
        budget, self.sb.BUDGET = self.sb.BUDGET, 0.3
        try:
            started = t.monotonic()
            text = self.sb.brief(self.client, "when is my next exam?", "s6")
            took = t.monotonic() - started
        finally:
            self.sb.BUDGET = budget
            release.set()
        self.assertLess(took, 1.5)
        self.assertIn("could not read: planner", text)
        self.assertIn("STA301", text)

    def test_planner_reads_run_at_the_same_time(self):
        import time as t
        from types import SimpleNamespace
        calls = []

        def get(_pc, path):
            calls.append(path)
            t.sleep(0.4)
            if path.startswith("/todos"):
                return {"todos": [{"title": "CSC301 A3 Submission", "deadline": "2026-12-04T23:59"}]}
            return {"days": [{"date": "2026-11-26", "events": [{"title": "Art Technical Test", "deadline": True, "allDay": True}]}]}
        original = self.sb._planner
        self.sb._planner = lambda: (SimpleNamespace(_get=get), object())
        self.sb._planner_items = self._planner_items
        try:
            started = t.monotonic()
            items = self.sb._planner_items()
            took = t.monotonic() - started
        finally:
            self.sb._planner = original
        self.assertEqual(len(calls), 3)                       # todos + two weeks
        self.assertLess(took, 1.0)                            # not 3 x 0.4 s in a row
        self.assertEqual([i["what"] for i in items], ["Todo due · CSC301 A3 Submission", "Calendar · Art Technical Test", "Calendar · Art Technical Test"])


class FactKindTest(unittest.TestCase):
    """Code picks facts by kind; untyped facts (stored before kinds) keep the old word rules."""

    def run_tool(self, client, **args):
        return kc.run_tool(args, client=client)

    def test_tool_sends_and_validates_fact_kinds(self):
        self.assertEqual(kc.SCHEMA["parameters"]["properties"]["fact_kind"]["enum"], kc.FACT_KINDS)
        self.assertIn("score (test result)", kc.SCHEMA["description"])
        client = FakeClient()
        self.assertEqual(self.run_tool(client, action="fact_add", page="MAT301", text="x", fact_kind="grade")["error"]["code"], "usage_error")
        self.assertEqual(self.run_tool(client, action="fact_change", fact_id=UUID, fact_kind="study")["error"]["code"], "usage_error")
        self.assertEqual(client.calls, [])
        self.run_tool(client, action="fact_add", page="MAT301", text="Test 1: 27/30 (90%)", fact_kind="score")
        self.assertEqual(client.calls[-1][3], {"page": "MAT301", "text": "Test 1: 27/30 (90%)", "kind": "score"})
        self.run_tool(client, action="fact_add", page="MAT301", text="Textbook: the course notes")
        self.assertNotIn("kind", client.calls[-1][3])                       # no kind given: untyped, as before
        self.run_tool(client, action="fact_change", fact_id=UUID, fact_kind="mistake", reason="fixing the kind")
        self.assertEqual(client.calls[-1][1:], (f"/facts/{UUID}", None, {"kind": "mistake", "reason": "fixing the kind"}))
        self.run_tool(client, action="fact_change", fact_id=UUID, text="Test 1 4(b) 0/2.5", fact_kind="mistake")
        self.assertEqual(client.calls[-1][3], {"text": "Test 1 4(b) 0/2.5", "kind": "mistake"})
        self.assertEqual(self.run_tool(client, action="fact_change", fact_id=UUID)["error"]["code"], "usage_error")   # nothing to change

    def test_fact_is_prefers_the_kind_and_falls_back_for_untyped(self):
        self.assertTrue(kc.fact_is({"text": "anything", "kind": "mistake"}, ("mistake",), kc.MISTAKE))
        self.assertFalse(kc.fact_is({"text": "T/F without a justification gets 0/2", "kind": "grading"}, ("mistake",), kc.MISTAKE))
        self.assertTrue(kc.fact_is({"text": "T/F without a justification gets 0/2"}, ("mistake",), kc.MISTAKE))          # untyped: word rule
        self.assertTrue(kc.fact_is({"text": "x", "kind": None}, ("mistake",), lambda t: t == "x"))
        self.assertFalse(kc.fact_is({"text": "x"}, ("mistake",)))

    def test_recorded_mistakes_go_by_kind_first(self):
        page = {"page": {"slug": "sta301", "title": "STA301", "type": "course"}, "facts": [
            {"id": "1", "text": "Term Test 2: 16.5/25 (66%)", "kind": "score"},
            {"id": "2", "text": "Q3 used P(A) as the denominator", "kind": "mistake"},     # no mistake word: found by kind
            {"id": "3", "text": "Late: -10% per day, no justification: 0/2", "kind": "grading"},   # word false match: left out
            {"id": "4", "text": "Quiz 2 Bayes calculation mistake"},                                  # untyped: word rule as before
            {"id": "5", "text": "Textbook chapter 5 exercises"},                                         # untyped, no mistake word
        ]}
        result = self.run_tool(FakeClient({("GET", "/page"): page}), action="page", page="STA301")
        self.assertEqual(result["recordedMistakes"], [
            {"page": "STA301", "text": "Q3 used P(A) as the denominator", "kind": "mistake"},
            {"page": "STA301", "text": "Quiz 2 Bayes calculation mistake"}])

    def test_linked_facts_carry_their_kind(self):
        pages = {"MAT301": {"page": {"slug": "mat301", "title": "MAT301", "type": "topic"},
                            "links": [{"relation": "covers", "to": {"slug": "tf", "title": "Justified T/F", "type": "topic"}}]},
                 "tf": {"page": {"slug": "tf"}, "facts": [{"id": "a", "text": "MAT301 Test 1 4(b) 0/2.5", "kind": "mistake"}]}}
        result = self.run_tool(FakeClient({("GET", "/page"): lambda q: pages[q["ref"]]}), action="page", page="MAT301")
        self.assertEqual(result["linkedFacts"][0]["facts"][0]["kind"], "mistake")

    def test_course_brief_requires_facts_by_kind_and_words_for_untyped(self):
        cb = plugin.cb
        facts = [
            ("STA301", {"text": "Q3 used P(A) as the denominator", "kind": "mistake"}),
            ("STA301", {"text": "Term Test 2: 16.5/25", "kind": "score"}),
            ("STA301", {"text": "Final: 2026-12-10 (Thu), Main Gym", "kind": "exam"}),         # exam by kind, no time range
            ("STA301", {"text": "Office hours Mon 14:00–15:00", "kind": "other"}),            # time range but not an exam
            ("STA301", {"text": "Late: -10%, no justification: 0/2", "kind": "grading"}),
            ("STA301", {"text": "109 exercises by chapter", "kind": "resource"}),
            ("MAT301", {"text": "Test 1: 27/30 (90%)"}),                                     # untyped: TOTAL_SCORE
            ("MAT301", {"text": "Final 2026-12-19 (Sat) 09:00–12:00"}),                      # untyped: time range
            ("MAT301", {"text": "Grading: final 40%"}),                                      # untyped: grading words
        ]
        texts = lambda query: [t for _, t in cb._required(query, facts)]
        self.assertEqual(texts("where am I weak in STA301?"), ["Q3 used P(A) as the denominator", "Term Test 2: 16.5/25", "Test 1: 27/30 (90%)"])
        self.assertEqual(texts("when is the final?"), ["Final: 2026-12-10 (Thu), Main Gym", "Final 2026-12-19 (Sat) 09:00–12:00"])
        self.assertEqual(texts("what is the grading scheme?"), ["Late: -10%, no justification: 0/2", "Grading: final 40%"])
        self.assertEqual(texts("where can I practice?"), ["109 exercises by chapter"])

    def test_schedule_skips_typed_results_but_keeps_exams_and_untyped(self):
        from datetime import datetime
        sb = plugin.sb
        sb._cache.clear()
        saved = sb.now
        sb.now = lambda: datetime(2026, 11, 24, 9, 0, tzinfo=sb.TZ)
        try:
            client = FakeClient({
                ("GET", "/pages"): {"pages": [{"slug": "sta301"}]},
                ("GET", "/page"): {"page": {"title": "STA301"}, "facts": [
                    {"text": "Final: 2026-12-10 (Thu) 17:00–20:00", "kind": "exam"},
                    {"text": "Quiz 5 (2026-12-01) results 8/10", "kind": "score"},
                    {"text": "Assignment A4 due 2026-12-05 at 23:59"}]},
            })
            found = sb._course_items(client)
            items = [i["what"] for i in found]
        finally:
            sb.now = saved
            sb._cache.clear()
        self.assertEqual(items, ["STA301 · Final: 2026-12-10 (Thu) 17:00–20:00", "STA301 · Assignment A4 due 2026-12-05 at 23:59"])
        self.assertEqual([(i["start"], i["end"]) for i in found], [("17:00", "20:00"), ("23:59", None)], "the time after a weekday in brackets")


def _load_backfill():
    spec = importlib.util.spec_from_file_location("backfill_fact_kinds", PLUGIN_DIR.parents[1] / "scripts" / "backfill_fact_kinds.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BackfillTest(unittest.TestCase):
    """Deterministic kind proposals for existing facts; dry run by default, writes only through the API."""

    @classmethod
    def setUpClass(cls):
        cls.bf = _load_backfill()

    def test_proposals_follow_the_word_rules(self):
        course = {"slug": "mat301", "type": "course"}
        cases = [
            ("MAT301 Quiz 1 T/F 0/1, Test 1 4(b) 0 marks", course, "mistake"),
            ("Test 1: 27/30 (90%). Q2 9.5 (miscalculated the third entry, 12→21)", course, "mistake"),   # both: mistake wins (stays in recordedMistakes)
            ("Test 1: 27/30 (90%)", course, "score"),
            ("Term Test 2 (2026-11-14): 16.5/25", course, "score"),
            ("Test 1 was 10/15", course, "score"),
            ("Final: 2026-12-16 (Wed) 09:00–12:00, Main Gym A/B", course, "exam"),
            ("Final (12/16 Wed) Main Gym", course, "exam"),                       # a date, not a score
            ("Final 12/16 09:00–12:00", course, "exam"),
            ("Assignment A2 due 2026-11-28 23:59", course, "deadline"),
            ("Grading: 2 tests 20% each · final 40%", course, "grading"),
            ("Grading: labs 5% · A1 10% (due 10/10) · Midterm (2026-11-06) 30% · final 12/11 17:00–20:00 40%", course, "grading"),
            ("Late: -10% per day", course, "grading"),
            ("Practice: 109 exercises by chapter: ch1 10 · ch2 18", course, "resource"),
            ("Textbook: the course notes", course, "resource"),
            ("Mon, Wed, Fri at 7 in the morning", {"slug": "gym", "type": "habit"}, "habit"),
            ("Mail summary: deadlines first", {"slug": "preferences", "type": "other"}, "preference"),
            ("Instructor: Rivera", course, None),
        ]
        for text, page, kind in cases:
            self.assertEqual(self.bf.propose(text, page)[0], kind, text)

    def _db(self, with_kind: bool) -> str:
        import sqlite3
        path = os.path.join(self.tmp.name, f"k{int(with_kind)}.db")
        con = sqlite3.connect(path)
        con.executescript(
            "CREATE TABLE pages (id TEXT PRIMARY KEY, slug TEXT, title TEXT, type TEXT, archived INTEGER DEFAULT 0);"
            f"CREATE TABLE facts (id TEXT PRIMARY KEY, page_id TEXT, text TEXT, status TEXT, created_at TEXT{', kind TEXT' if with_kind else ''});")
        con.execute("INSERT INTO pages VALUES ('p1', 'mat301', 'MAT301', 'course', 0)")
        con.execute("INSERT INTO pages VALUES ('p2', 'old', 'Old', 'course', 1)")
        rows = [("f1", "p1", "Test 1: 27/30 (90%)"), ("f2", "p1", "Test 1 4(b) wrong justification, 0 marks"), ("f3", "p1", "Instructor: Rivera"),
                ("f4", "p2", "Quiz 0/1 mistake")]
        for i, (fid, pid, text) in enumerate(rows):
            con.execute(f"INSERT INTO facts (id, page_id, text, status, created_at) VALUES (?, ?, ?, 'active', ?)", (fid, pid, text, f"2026-11-0{i + 1}"))
        if with_kind:
            con.execute("UPDATE facts SET kind = 'score' WHERE id = 'f1'")
        con.commit()
        con.close()
        return path

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _main(self, *argv):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.bf.main(list(argv))
        return code, out.getvalue()

    def test_dry_run_on_a_database_copy_changes_nothing(self):
        before_v2 = self._db(with_kind=False)                       # a backup taken before the migration
        code, out = self._main("--db", before_v2)
        self.assertEqual(code, 0)
        self.assertIn("active facts: 3  already typed: 0  untyped: 3", out)   # archived page left out
        self.assertRegex(out, r"mistake\s+1\n\s+f2  \[MAT301\] Test 1 4\(b\)")
        self.assertRegex(out, r"score\s+1\n\s+f1")
        self.assertRegex(out, r"\(no rule: stays untyped\)\s+1")
        self.assertIn("recordedMistakes   gained 0; lost 0", out)
        self.assertIn("dry run: nothing was changed.", out)
        code, out = self._main("--db", self._db(with_kind=True), "--no-excerpts")
        self.assertIn("already typed: 1  untyped: 2", out)
        self.assertIn("already typed (left as they are): score 1", out)
        self.assertNotIn("justification", out)                               # ids only
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.bf.main(["--db", before_v2, "--apply"])             # never writes into a database file

    def test_apply_goes_through_the_api_for_untyped_facts_only(self):
        posted, keys = [], []
        facts = [{"id": UUID, "text": "Test 1 4(b) wrong justification, 0 marks", "kind": None, "page": {"slug": "mat301", "title": "MAT301", "type": "course"}},
                 {"id": "typed", "text": "Quiz 0/1 mistake", "kind": "other", "page": {"slug": "mat301", "title": "MAT301", "type": "course"}},
                 {"id": "plain", "text": "Instructor", "kind": None, "page": {"slug": "mat301", "title": "MAT301", "type": "course"}}]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, payload):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def do_GET(self):  # noqa: N802
                keys.append(self.headers.get("X-Knowledge-Key"))
                self._send({"facts": facts, "total": len(facts)})

            def do_POST(self):  # noqa: N802
                keys.append(self.headers.get("X-Knowledge-Key"))
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                posted.append((self.path, body))
                self._send({"id": UUID, "kind": body["kind"], "retyped": True})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        key_file = os.path.join(self.tmp.name, "op.key")
        with open(key_file, "w", encoding="utf-8") as f:
            f.write("o" * 40 + "\n")
        try:
            api = f"http://127.0.0.1:{server.server_address[1]}"
            code, out = self._main("--api", api, "--key-file", key_file)
            self.assertEqual((code, posted), (0, []))                  # dry run: reads only
            code, out = self._main("--api", api, "--key-file", key_file, "--apply")
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(code, 0)
        self.assertEqual(posted, [(f"/facts/{UUID}", {"kind": "mistake", "reason": "kind backfill (word rules)"})])
        self.assertIn("applied: 1 stored, 0 unchanged, 0 failed", out)
        self.assertTrue(all(k == "o" * 40 for k in keys))
        self.assertNotIn("o" * 40, out)


class _Sync:
    def __init__(self, target, args):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class HttpClientTest(unittest.TestCase):
    def test_sends_the_broker_key_and_maps_errors(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):  # noqa: N802
                seen.append((self.path, self.headers.get("X-Broker-Key")))
                if self.path.startswith("/knowledge/page"):
                    self.send_response(404)
                    payload = {"statusCode": 404, "code": "not_found", "message": "No page", "similar": ["CSC303"]}
                else:
                    self.send_response(200)
                    payload = {"results": []}
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".key") as f:
            f.write("b" * 40 + "\n")
        try:
            env = {"PERSONAL_AI_BROKER_URL": f"http://127.0.0.1:{server.server_address[1]}", "PERSONAL_AI_BROKER_KEY_FILE": f.name}
            ok = kc.run_tool({"action": "search", "q": "gym"}, env)
            self.assertTrue(ok["ok"])
            missing = kc.run_tool({"action": "page", "page": "CSC26"}, env)
            self.assertEqual(missing["error"]["similar"], ["CSC303"])
            self.assertTrue(seen[0][0].startswith("/knowledge/search?q="))
            self.assertTrue(all(key == "b" * 40 for _, key in seen))
            down = kc.run_tool({"action": "profile"}, {"PERSONAL_AI_BROKER_URL": "http://127.0.0.1:9"})
            self.assertEqual(down["error"]["code"], "unavailable")
        finally:
            server.shutdown()
            os.unlink(f.name)


class ReviewAndMediaTest(unittest.TestCase):
    def test_review_reads_only_a_known_summary_from_existing_routes(self):
        class Client:
            def __init__(self):
                self.calls = []

            def call(self, method, path, query=None, **kwargs):
                self.calls.append((method, path, query))
                if path == "/raw":
                    return {"items": [
                        {"kind": "daily-review", "id": "00000000-0000-4000-8000-000000000001"},
                        {"kind": "weekly-review", "id": "00000000-0000-4000-8000-000000000002"},
                    ]}
                return {"text": "Weekly activity"}

        client = Client()
        result = kc.run_tool({"action": "review", "review_period": "weekly", "date_to": "2026-11-22"}, client=client)
        self.assertEqual(result["review"]["text"], "Weekly activity")
        self.assertEqual(client.calls[0], ("GET", "/raw", {"source": "system", "from": "2026-11-22", "to": "2026-11-22", "limit": 30}))
        self.assertTrue(client.calls[1][1].endswith("0002"))

    def test_media_submit_accepts_plain_names_and_refuses_to_guess_between_files(self):
        class Client:
            def __init__(self):
                self.calls = []

            def call(self, method, path, **kwargs):
                self.calls.append((method, path, kwargs["body"]))
                return {"id": "fixture"}

        client = Client()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            images = root / "images"
            images.mkdir()
            (images / "my slide.png").write_bytes(b"fixture")
            env = {"PERSONAL_AI_KNOWLEDGE_CACHE_ROOT": directory}
            self.assertTrue(kc.run_tool({"action": "media_submit", "media_cache": "images"}, env, client)["ok"])
            self.assertEqual(client.calls[-1], ("POST", "/raw/document", {"file": "my slide.png", "cache": "images", "text": ""}))
            (images / "other.png").write_bytes(b"fixture")
            ambiguous = kc.run_tool({"action": "media_submit", "media_cache": "images"}, env, client)
            self.assertFalse(ambiguous["ok"])
            self.assertEqual(ambiguous["error"]["code"], "select_attachment")
            escaped = kc.run_tool({"action": "media_submit", "media_cache": "images", "media_file": "../test.png"}, env, client)
            self.assertFalse(escaped["ok"])
            self.assertEqual(len(client.calls), 1)

    def test_media_submit_waits_for_the_local_transcript(self):
        raw_id = "00000000-0000-4000-8000-0000000000aa"

        class Client:
            def __init__(self):
                self.reads = 0

            def call(self, method, path, query=None, body=None, timeout=30.0):
                if method == "POST":
                    return {"id": raw_id, "duplicate": False}
                self.reads += 1
                if self.reads < 3:
                    return {"extraction": {"method": "transcription", "status": "pending"}, "text": ""}
                return {"extraction": {"method": "transcription", "status": "complete"}, "text": "[00:00:00] hello", "more": False}

        now = [0.0]
        old = kc._clock, kc._sleep
        kc._clock, kc._sleep = (lambda: now[0]), (lambda s: now.__setitem__(0, now[0] + s))
        try:
            client = Client()
            done = kc.run_tool({"action": "media_submit", "media_cache": "documents", "media_file": "doc_ab_clip.m4a"}, {}, client)
            self.assertEqual((done["raw_id"], done["text"], client.reads), (raw_id, "[00:00:00] hello", 3))

            class Slow(Client):
                def call(self, method, path, query=None, body=None, timeout=30.0):
                    if method == "POST":
                        return {"id": raw_id}
                    return {"extraction": {"method": "transcription", "status": "pending"}, "text": ""}

            slow = kc.run_tool({"action": "media_submit", "media_cache": "documents", "media_file": "lecture.mp4"}, {}, Slow())
            self.assertEqual(slow["text"], "")
            self.assertIn("being transcribed", slow["note"])
            self.assertGreaterEqual(now[0], kc.MEDIA_WAIT_SECONDS)
        finally:
            kc._clock, kc._sleep = old

    def test_prefetch_names_the_transcription_call_for_audio_attachments(self):
        owner = ("[The user sent a video attachment: '5e45.m4a'. It is saved at: "
                 "/opt/data/cache/documents/native-inputs/4a3ce4/doc_9fb8efc4a4c9_5e45.m4a. Its content is not inlined here.]")
        hint = plugin.media_hint(owner)
        self.assertIn('action=media_submit media_cache=documents media_file="doc_9fb8efc4a4c9_5e45.m4a"', hint)
        self.assertEqual(plugin.media_hint("[User sent an image: /opt/data/cache/images/img_abc.png]"), "")
        self.assertEqual(plugin.media_hint("just a question"), "")

    def test_attachment_paths_support_native_cache_and_spaces(self):
        owner = "[The user sent a video attachment: 'Lecture 2.mp4'. It is saved at: /opt/data/cache/documents/Lecture 2.mp4.]\\n" \
                "[User sent an image: /opt/data/cache/images/img_abc.png]\\n" \
                "[User sent audio: /opt/data/cache/audio/recording.ogg]"
        matched = set(plugin.ATTACHMENT_PATH.findall(owner.replace("\\n", "\n")))
        self.assertEqual(matched, {("documents", "Lecture 2.mp4"), ("images", "img_abc.png"), ("audio", "recording.ogg")})

if __name__ == "__main__":
    unittest.main()
