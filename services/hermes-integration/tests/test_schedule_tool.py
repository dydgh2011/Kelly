"""The new schedule structure (schedule_client.py, schedule_words.py; switch PERSONAL_AI_SCHEDULE_V2).

Here: reading the owner's words, the open question, the code-made answer, the switch. What happens in a real calendar
is tested against the practice planner (services/kelly-test/replay.py), not with a copy of the planner's rules.

    python -m unittest discover -s services/hermes-integration/tests -p test_schedule_tool.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "plugins" / "personal-ai-controller"
_spec = importlib.util.spec_from_file_location("personal_ai_controller_schedule_test", PLUGIN_DIR / "__init__.py", submodule_search_locations=[str(PLUGIN_DIR)])
plugin = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = plugin
_spec.loader.exec_module(plugin)
sc, words = plugin.schedule_client, plugin.schedule_client.words
TURNS, guard, summary = plugin.guard.TURNS, plugin.guard, plugin.change_summary
TODAY = date(2026, 11, 26)  # a Thursday
NOW = datetime(2026, 11, 26, 10, 0)


class Planner:
    """The planner's answers for a calendar without rules: add, remove, undo by change id, exact times."""

    def __init__(self, items):
        self.items = {k: dict(zip(("title", "date", "start", "end", "category"), v)) for k, v in items.items()}
        self.log, self.posts, self.timeout = [], [], 15

    def view(self, d):
        return {"date": d, "status": "none", "blocks": [], "events": [{"id": k, "allDay": False, "seriesId": None, **v} for k, v in self.items.items() if v["date"] == d]}

    def change(self, action, key, undo):
        self.log.append({"id": len(self.log) + 1, "actor": "hermes", "action": action, "entity": "event", "entityId": key, "detail": {}, "undo": undo})

    def request(self, method, path, body=None, retry=True):
        path = path.removeprefix("/planner")
        if method == "GET":
            if path.startswith("/day"):
                return 200, {}, self.view(path[-10:])
            if path.startswith("/week"):
                first = date.fromisoformat(path[-10:])
                return 200, {}, {"days": [self.view(str(first + timedelta(days=n))) for n in range(7)]}
            if path.startswith("/changes"):
                return 200, {}, {"changes": [{k: v for k, v in r.items() if k != "undo"} for r in reversed(self.log)]}
            return 200, {}, {"settings": {"sleepStart": "23:00", "protectedEvents": ["exam"], "travel": [{"from": "Home", "to": "Lakeside", "minutes": 40}, {"from": "Northgate", "to": "Lakeside", "minutes": 40}]}}
        self.posts.append((path, body))
        if path == "/events":
            key = f"new{len(self.log)}"
            self.items[key] = {k: body[k] for k in ("title", "date", "start", "end", "category")}
            self.change("create", key, lambda: self.items.pop(key))
            return 200, {}, {"event": {"id": key, "when": "", "overlaps": []}}
        if path.endswith("/update"):
            key = path.split("/")[2]
            old = dict(self.items[key])
            self.items[key] = {**old, **{k: v for k, v in body.items() if k in old}}
            self.change("update", key, lambda: self.items.update({key: old}))
            return 200, {}, {"event": {"id": key, "when": "", "overlaps": []}}
        if path.endswith("/remove"):
            key = path.split("/")[2]
            old = self.items.pop(key)
            self.change("remove", key, lambda: self.items.update({key: old}))
            return 200, {}, {"removed": key}
        if path == "/reports":
            return 200, {}, {"report": {"id": 1, "note": body["note"]}}
        if path == "/changes/undo":
            self.log[body["changeId"] - 1]["undo"]()
            return 200, {}, {"undone": [{}], "skipped": []}
        raise AssertionError(path)


DAY = {"s1": ("S1 · STA301 diagnosis", "2026-11-26", "13:10", "14:25", "study"), "job": ("Job search: check", "2026-11-26", "14:25", "14:55", "task"),
       "c1": ("C1 · CSC301 diagnosis", "2026-11-26", "14:55", "16:10", "study"), "gym": ("Gym: push", "2026-11-26", "17:40", "19:50", "routine")}


class Words(unittest.TestCase):
    def test_days(self):
        for text, want in (("dentist tomorrow at 3", ["2026-11-27"]), ("MAT301 HW#4 all at once on Dec 1", ["2026-12-01"]), ("next Wednesday", ["2026-12-02"]),
                           ("this Saturday", ["2026-11-28"]), ("with MAT301 on Sunday", ["2026-11-29"]), ("move it to the 27th", ["2026-11-27"]), ("the afternoon of 12/3", ["2026-12-03"]),
                           ("from Jan 11 to Apr 9", ["2027-01-11", "2027-04-09"]), ("not tomorrow, the day after tomorrow", ["2026-11-27", "2026-11-28"]),
                           ("for 30 days", []), ("dentist tmr 12:30", ["2026-11-27"]), ("Friday next week", ["2026-12-04"]), ("time to send the mail", []), ("gym 30 minutes later", [])):
            self.assertEqual([str(d) for d in words.days_in(text, TODAY)], want, text)

    def test_time_is_the_owners_and_awake(self):
        said = words.harness.times_in("dentist tomorrow at 3")
        self.assertEqual(words.pick_time("03:00", said), "15:00", "at 3 is not at night")
        self.assertEqual(words.pick_time("15:00", said), "15:00")
        self.assertEqual(words.pick_time("09:30", said), "15:00", "an invented time gives way to the owner's")
        self.assertIsNone(words.pick_time("09:30", words.harness.times_in("add the dentist tomorrow")))
        self.assertIsNone(words.pick_time(None, words.harness.times_in("at 9")), "9 or 21: ask")
        self.assertEqual(words.pick_time("09:00", words.harness.times_in("at 9"), after=600), "21:00", "9:00 is over")
        self.assertEqual(words.pick_time("05:00", words.harness.times_in("at 5 am")), "05:00", "the owner said it")

    def test_minutes(self):
        self.assertEqual(words.pick_minutes(40, "it takes 50 minutes, not 40", []), 50)
        self.assertEqual(words.pick_minutes(45, "push the gym 30 minutes", []), 30)
        self.assertEqual(words.pick_minutes(30, "1 hour of A3 and then 30 minutes on the resume", []), 30)
        self.assertIsNone(words.pick_minutes(45, "add the dentist", []))

    def test_questions_do_not_change_anything(self):
        for text in ("did you remove today's job search?", "what happens if I cancel the gym today?", "should I move the gym?", "what do I have tomorrow?"):
            self.assertTrue(words.is_question(text), text)
        for text in ("could you push the gym 30 minutes?", "I have the dentist tomorrow at 3 for 1 hour", "remove the job search", "can you move the gym to 6pm?"):
            self.assertFalse(words.is_question(text), text)

    def test_whole_message_undo_only(self):
        for text in ("undo", "oh, undo that", "put it back how it was", "undo the last one"):
            self.assertTrue(words.ONLY_UNDO.match(text), text)
        for text in ("undo only the gym", "undo it and remove the shower", "undo what I removed yesterday"):
            self.assertFalse(words.ONLY_UNDO.match(text), text)

    def test_numbers_written_as_words(self):
        for text, want in (("dentist tomorrow at three for an hour", "dentist tomorrow at 3:00 for 1 hour"), ("at half past twelve for two and a half hours", "at 12:30 for 150 minutes"),
                           ("push the gym thirty minutes", "push the gym 30 minutes"), ("I'll start again", "I'll start again"), ("give me two reasons", "give me two reasons"),
                           ("one of them", "one of them"), ("the second part is enough", "the second part is enough"), ("push it 30 minutes", "push it 30 minutes")):
            self.assertEqual(words.digits(text), want)

    def test_segments(self):
        self.assertEqual(words.segments("sort out the overlap. from now I'll do CSC301 A3 for 1 hour, then resume for 30 minutes"), [("1 hour", "CSC301 A3"), ("30 minutes", "resume")])
        self.assertEqual(words.segments("for the next 2 hours I'll review STA301"), [("2 hours", "review STA301")])
        self.assertEqual(words.segments("push the gym 30 minutes"), [])

    def test_days_of_a_week_text(self):
        sunday, monday = date(2026, 12, 27), date(2026, 12, 28)

        def got(text, today):
            return [(text[a:b].strip(), [f"{d:%m%d}" for d in ds]) for a, b, ds in words.day_groups(text, today)]
        for text, today, want in (
                ("next week\nMon: 10am study\nWed, Thu 3pm\nSun: 2pm", sunday, [("Mon", ["1228"]), ("Wed, Thu", ["1230", "1231"]), ("Sun", ["0103"])]),
                ("Mon: 10am study\nTue: 3pm", monday, [("Mon", ["1228"]), ("Tue", ["1229"])]),
                ("Mon 10am study, Sun 3pm cleaning", sunday, [("Mon", ["1228"]), ("Sun", ["0103"])]),
                ("clean the room on Sunday for 1 hour, laundry 30 minutes", sunday, [("Sunday", ["0103"])]),
                ("Mon-Wed 9am English", sunday, [("Mon-Wed", ["1228", "1229", "1230"])]),
                ("Monday through Wednesday at 9", sunday, [("Monday through Wednesday", ["1228", "1229", "1230"])]),
                ("Mon 9-11 a, Tue 3-5pm b", sunday, [("Mon", ["1228"]), ("Tue", ["1229"])]),
                ("a sunny walk, the monthly report, the wedding", sunday, [])):
            self.assertEqual(got(text, today), want, text)

    def test_the_weekday_of_today_after_another_day_is_next_week(self):
        saturday = date(2026, 12, 26)
        self.assertEqual(words.days_in("cancel Friday's movie, we watch it Saturday at 7pm", saturday), [date(2027, 1, 1), date(2027, 1, 2)])
        self.assertEqual(words.days_in("remove Saturday's gym", saturday), [saturday])
        self.assertEqual(words.coming_weekday("clean the room on Saturday", saturday), date(2027, 1, 2))
        self.assertIsNone(words.coming_weekday("today is Saturday, clean the room", saturday))

    def test_only_the_owner_makes_a_repeat(self):
        for text, want in (("gym Mon, Wed, Fri this week from 10 to 11:30", False), ("English on Wednesday and Friday at 9", False), ("lecture every Mon and Wed at 10", True), ("gym on Mondays", True),
                           ("CSC303 lecture Mon and Wed 10-11 from Jan 11 to Apr 9", True), ("study on Monday, Dec 28 from 10 to 12", False), ("next week from Monday to Wednesday at 9", False)):
            self.assertEqual(words.repeats(text), want, text)

    def test_a_piece_the_model_copied_badly(self):
        text = "Monday and Wednesday I'll prepare from 10am to 1pm, Thursday lunch at 12:00 and basketball at 7pm for 2 hours"
        for piece, want in (("Monday I'll prepare from 10am to 1pm", "I'll prepare from 10am to 1pm"), ("Thursday ... basketball at 7pm for 2 hours", "basketball at 7pm for 2 hours"),
                            ("Thursday  lunch at 12:00", "Thursday lunch at 12:00"), ("Friday cleaning", None)):
            self.assertEqual([text[s:e] for s, e in words.quoted(piece, text)], [want] if want else [], piece)

    def test_clock_spelling(self):
        for text, want in (("10-12 CSC301", "10:00-12:00 CSC301"), ("3-5pm x", "3pm-5pm x"), ("11-1pm x", "11am-1pm x"), ("9:30-11 x", "9:30-11:00 x"),
                           ("10 to 12 x", "10:00 to 12:00 x"), ("read chapters 1-3", "read chapters 1-3"), ("12/28 study", "12/28 study"), ("2026-12-28", "2026-12-28")):
            self.assertEqual(words.clocks(text), want)

    def test_the_owners_verb_wins(self):
        move = [{"do": "move", "item": "Job search", "day": "today", "by_minutes": -120}]
        self.assertEqual(sc.right_verb(move, "take the job search off", TODAY), [{"do": "remove", "item": "Job search", "day": "today"}])
        self.assertEqual(sc.right_verb([{"do": "remove", "item": "gym"}], "push the gym 30 minutes", TODAY), [{"do": "move", "by_minutes": 30, "item": "gym"}])
        self.assertEqual(sc.right_verb(move, "move the job search to 5", TODAY), move)


class Tool(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store, self.planner, self.n = sc.Store(Path(self.tmp.name)), Planner(DAY), 0
        self.session = self.id()

    def say(self, text, *commands):
        """One message: what code does before the model, else the given commands. Returns the answer the owner sees."""
        self.n += 1
        turn = f"t{self.n}"
        TURNS.start_turn(self.session, turn, text)
        make = lambda _config: self.planner  # noqa: E731
        self.note = sc.before_model(text, self.session, turn, {}, make, NOW, self.store)
        self.by_code = bool(TURNS.schedule_answers(self.session, turn))
        self.result = sc.run_tool({"commands": list(commands)}, self.session, {}, make, NOW, self.store) if commands else None
        return summary.transform_llm_output("All done!", self.session, turn) or "All done!"

    def test_remove_and_undo_without_the_model(self):
        answer = self.say("remove the job search", {"do": "remove", "item": "Job search"})
        self.assertNotIn("job", self.planner.items)
        self.assertIn("－ Removed: Job search", answer)
        self.assertNotIn("All done", answer, "the model's words are not shown")
        answer = self.say("oh, undo that")
        self.assertTrue(self.by_code)
        self.assertIn("Undone", answer)
        self.assertIn("job", self.planner.items)

    def test_several_removals_are_asked_once(self):
        answer = self.say("remove all of today's study", {"do": "remove", "item": "study", "all": True})
        self.assertIn("Remove these 2?", answer)
        self.assertEqual(self.planner.posts, [])
        self.say("yes")
        self.assertTrue(self.by_code)
        self.assertEqual(set(self.planner.items), {"job", "gym"})

    def test_yes_counts_for_the_next_message_only(self):
        self.say("remove all of today's study", {"do": "remove", "item": "study", "all": True})
        self.say("what do I have tomorrow?")
        self.say("yes")
        self.assertFalse(self.by_code)
        self.assertEqual(self.planner.posts, [])

    def test_a_question_changes_nothing(self):
        self.say("did you remove today's yoga?", {"do": "remove", "item": "Job search"})
        self.assertEqual(self.result["error"]["code"], "question")
        self.assertEqual(self.planner.posts, [])

    def test_an_item_the_owner_did_not_name_is_asked(self):
        answer = self.say("remove that one", {"do": "remove", "item": "Gym: push"})
        self.assertIn("is this the one?", answer)
        self.assertEqual(self.planner.posts, [])

    def test_one_changing_call_per_message(self):
        TURNS_BEFORE = len(self.planner.posts)
        self.say("remove the job search", {"do": "remove", "item": "Job search"})
        again = sc.run_tool({"commands": [{"do": "remove", "item": "S1"}]}, self.session, {}, lambda _c: self.planner, NOW, self.store)
        self.assertEqual(again["error"]["code"], "already_done")
        self.assertEqual(len(self.planner.posts), TURNS_BEFORE + 1)

    def test_the_model_cannot_use_codes_own_fields(self):
        self.say("remove that one", {"do": "remove", "_ids": [["gym", "2026-11-26"]], "_ok": True})
        self.assertEqual(self.planner.posts, [])

    def test_still_there_is_answered_from_the_calendar(self):
        answer = self.say("did you remove today's job search?")
        self.assertTrue(self.by_code)
        self.assertIn("still in the calendar", answer)
        self.say("did you remove today's yoga?")
        self.assertFalse(self.by_code)
        self.assertEqual(self.planner.posts, [])

    @mock.patch.object(sc.words, "_SAME", (*sc.words._SAME, ("northgate", "north campus")))
    def test_a_trip_that_takes_longer_is_a_travel_time(self):
        moves = [{"do": "move", "item": "Travel Northgate → Lakeside", "by_minutes": 10}, {"do": "move", "item": "S1", "by_minutes": 10}]
        def made(text):
            return sc.trip_time(sc.Run(self.planner, text, [], NOW, self.store), moves)
        self.assertEqual(made("from northgate to lakeside takes 50 minutes, not 40, fix today and everything after"),
                         [{"do": "travel", "from_place": "Northgate", "to_place": "Lakeside", "minutes": 50}])
        self.assertEqual(made("CSC301 takes 30 more minutes, push what follows"), moves)
        def alone(text):
            return sc.new_travel_time(sc.Run(self.planner, text, [], NOW, self.store))
        self.assertEqual(alone("it takes 50 minutes from north campus to Lakeside, use that from now on")["minutes"], 50)
        self.assertEqual(alone("home from lakeside takes 45 minutes, fix it"), {"do": "travel", "from_place": "Lakeside", "to_place": "Home", "minutes": 45})
        for text in ("it took 50 minutes from north campus to Lakeside today", "does it take 50 minutes from north campus to Lakeside?", "the homework from Lakeside takes 50 minutes, fix it"):
            self.assertIsNone(alone(text), text)

    def test_a_day_word_code_cannot_read_is_never_today(self):
        answer = self.say("add the dentist someday at 12:30", {"do": "add", "title": "Dentist", "day": "someday", "start": "12:30"})
        self.assertIn("I could not tell which date", answer)
        self.assertEqual(self.planner.posts, [])

    def test_a_day_only_the_model_named_is_confirmed_with_one_word(self):
        self.assertIn("is that the day?", self.say("add the dentist at 3", {"do": "add", "title": "Dentist", "day": "tomorrow", "start": "15:00"}))
        self.assertEqual(self.planner.posts, [])
        self.say("yes")
        self.assertEqual((self.planner.posts[0][1]["date"], self.planner.posts[0][1]["start"]), ("2026-11-27", "15:00"))

    def test_an_overlap_is_never_a_removal(self):
        add = {"do": "add", "title": "CSC301 A3"}
        self.assertEqual(sc.right_verb([{"do": "remove", "item": "C1"}, add], "sort out the overlap, from now 1 hour of CSC301 A3", TODAY), [add])

    def test_a_merge_takes_the_item_away_itself(self):
        merge = {"do": "merge", "item": "today's MAT301 mini", "into": "MAT301", "into_day": "Sunday"}
        text = "I can't do today's MAT301 mini, merge it with Sunday's MAT301"
        self.assertEqual(sc.right_verb([{"do": "remove", "item": "MAT301 mini"}, merge], text, TODAY), [merge])
        both = [{"do": "remove", "_multi": [{"item": "MAT301 mini"}, {"item": "gym"}]}, merge]
        self.assertEqual(sc.right_verb(both, text, TODAY)[0]["_multi"], [{"item": "gym"}])

    def test_not_done_is_filed_by_code(self):
        self.planner.items["lc"] = {"title": "LeetCode 1 problem", "date": "2026-11-26", "start": "07:00", "end": "07:30", "category": "study"}
        answer = self.say("I didn't do LeetCode today, too tired")
        self.assertEqual(self.planner.posts, [("/reports", {"eventId": "lc", "status": "skipped", "note": "I didn't do LeetCode today, too tired"})])
        self.assertIn("Noted", answer)
        for text in ("I didn't do the gym", "I didn't do LeetCode, move it to tomorrow", "didn't I do LeetCode?"):   # not begun yet; wants more; a question
            self.say(text)
            self.assertFalse(self.by_code, text)

    def test_no_time_is_never_invented(self):
        answer = self.say("add the dentist today", {"do": "add", "title": "Dentist", "day": "today", "start": "16:30", "minutes": 45})
        self.assertEqual(self.planner.posts[-1][1]["start"], "10:00")
        self.assertIn("I used free time (60 min", answer)

    def test_undo_of_a_named_item(self):
        """"put the job application back" after another change took that other change back (H19, 2026-12-24)."""
        self.planner.items = {"a": ("Job application", "2026-11-26", "14:00", "15:00", "task"), "b": ("Laundry", "2026-11-26", "17:00", "18:00", "task")}
        self.planner.items = {k: dict(zip(("title", "date", "start", "end", "category"), v)) for k, v in self.planner.items.items()}
        self.say("remove the job application", {"do": "remove", "item": "Job application"})
        self.say("remove laundry", {"do": "remove", "item": "Laundry"})
        self.say("please put the job application back", {"do": "undo"})
        self.assertEqual(set(self.planner.items), {"a"})

    def test_both_of_one_name_are_listed_and_asked(self):
        """"delete both STA301 homework blocks" removed only Monday's (H14, 2026-12-24)."""
        for n, d in enumerate(("2026-11-30", "2026-12-02")):
            self.planner.items[f"h{n}"] = {"title": "STA301 homework", "date": d, "start": "09:00", "end": "11:00", "category": "study"}
        for sent in ([{"do": "remove", "item": "STA301 homework", "day": "Mon"}, {"do": "remove", "item": "STA301 homework", "day": "Wed"}], [{"do": "remove", "item": "STA301 homework", "all": True}]):
            answer = self.say("delete both STA301 homework blocks", *sent)
            self.assertIn("Remove these 2?", answer)
            self.assertEqual(self.planner.posts, [])

    def test_one_name_listed_for_two_days_is_the_next_one(self):
        """"take out the job applications": the model listed today's and tomorrow's, the owner said one name and no day."""
        def fresh():
            self.planner.items = {k: {"title": "Job applications: check + send 2", "date": d, "start": "14:00", "end": "14:30", "category": "task"} for k, d in (("a", "2026-11-26"), ("b", "2026-11-27"))}
        sent = [{"do": "remove", "item": "Job applications: check + send 2", "day": d} for d in ("today", "tomorrow")]
        fresh()
        self.assertIn("Removed: Job applications", self.say("take out the job applications", *sent))
        self.assertEqual(set(self.planner.items), {"b"})
        for text in ("take out both job applications", "take out all the job applications", "take out the job application blocks"):
            fresh()
            self.store = sc.Store(Path(self.tmp.name) / text)      # no open question: "all" would answer it
            self.assertIn("Remove these 2?", self.say(text, *sent), text)
            self.assertEqual(set(self.planner.items), {"a", "b"}, text)
        fresh()
        self.say("take out tomorrow's job applications", sent[1])
        self.assertEqual(set(self.planner.items), {"a"})

    def test_the_part_of_the_day_names_the_one(self):
        """"remove the afternoon one" (H27, 2026-12-24)."""
        for n, s in enumerate(("10:00", "14:00")):
            self.planner.items[f"b{n}"] = {"title": "BIO130", "date": "2026-12-01", "start": s, "end": f"{int(s[:2]) + 2}:00", "category": "study"}
        self.say("I only need BIO130 in the morning on Tuesday, remove the afternoon one", {"do": "remove", "item": "BIO130", "day": "Tuesday"})
        self.assertIn("b0", self.planner.items)
        self.assertNotIn("b1", self.planner.items)

    def test_an_end_time_in_any_shape(self):
        """"choir ends at 8:30" came as an end, as 30 minutes less, and as start plus length (H27, 2026-12-24)."""
        for sent in ({"end": "20:30"}, {"longer_by": -30}, {"start": "18:30", "minutes": 120}, {"minutes": 120}, {"by_minutes": -30}, {"longer_by": -60}, {}):
            self.planner.items = {"b1": {"title": "Choir", "date": "2026-12-02", "start": "18:30", "end": "21:00", "category": "personal"}}
            self.say("choir ends at 8:30 this week", {"do": "move", "item": "Choir", "day": "Wednesday", **sent})
            choir = self.planner.items["b1"]
            self.assertEqual((choir["date"], choir["start"], choir["end"]), ("2026-12-02", "18:30", "20:30"), sent)

    def test_another_item_that_ends_is_not_the_one_moved(self):
        """The end belongs to the item named before it."""
        self.planner.items = {"b1": {"title": "Choir", "date": "2026-12-02", "start": "18:30", "end": "21:00", "category": "personal"}}
        self.say("the seminar ends at 7, so move choir to then on Wednesday", {"do": "move", "item": "Choir", "day": "Wednesday", "start": "19:00"})
        self.assertEqual((self.planner.items["b1"]["start"], self.planner.items["b1"]["end"]), ("19:00", "21:30"))

    def test_minutes_the_owner_never_said_with_another_day(self):
        """Another day "at the same time" came with 2880 or -1 minutes and was asked about (H27, 2026-12-24)."""
        for by, to_day in ((2880, "Wednesday"), (-1, "Wednesday"), (45, "Wednesday"), (2880, None), (-1, None)):
            self.planner.items = {"b1": {"title": "Landlord call", "date": "2026-11-30", "start": "09:30", "end": "09:50", "category": "personal"}}
            self.say("The landlord asked to talk on Wednesday at the same time instead",
                     {"do": "move", "item": "Landlord call", "day": "Monday", "by_minutes": by, **({"to_day": to_day} if to_day else {})})
            moved = self.planner.items["b1"]
            self.assertEqual((moved["date"], moved["start"], moved["end"]), ("2026-12-02", "09:30", "09:50"), (by, to_day))
        # an hour the code cannot read is asked, not dropped
        self.planner.items = {"b1": {"title": "Landlord call", "date": "2026-11-30", "start": "09:30", "end": "09:50", "category": "personal"}}
        self.say("The landlord call moves to Wednesday, a quarter to eleven", {"do": "move", "item": "Landlord call", "day": "Monday", "to_day": "Wednesday", "by_minutes": 75})
        self.assertNotEqual((self.planner.items["b1"]["date"], self.planner.items["b1"]["start"]), ("2026-12-02", "09:30"))

    def test_a_time_copied_into_the_name(self):
        """The model sent "BIO130 14:00–16:00" as the name and nothing was found (H27, 2026-12-24)."""
        def two():
            self.planner.items = {f"b{n}": {"title": "BIO130", "date": "2026-12-01", "start": s, "end": f"{int(s[:2]) + 2}:00", "category": "study"} for n, s in enumerate(("10:00", "14:00"))}
        for name in ("BIO130 14:00–16:00", "14:00-16:00 BIO130", "BIO130 (14:00–16:00)"):
            two()
            self.say("I only need BIO130 in the morning on Tuesday, remove the afternoon one", {"do": "remove", "item": name, "day": "Tuesday"})
            self.assertEqual(list(self.planner.items), ["b0"], name)
        two()   # the time is the model's choice, not the owner's: with no word from the owner it is asked
        answer = self.say("remove BIO130 on Tuesday", {"do": "remove", "item": "BIO130 14:00–16:00", "day": "Tuesday"})
        self.assertIn("Which one", answer)
        self.assertEqual(len(self.planner.items), 2)

    def test_a_heading_holds_until_the_next_day_named(self):
        """The reading went to 12:30 and tomorrow's swimming to today (H42, 2026-12-24)."""
        self.planner.items = {}
        text = "Today: 11-12:30 CSC384 reading, 3pm haircut for 40 minutes. Tomorrow 10-12 CSC384 assignment and 6-7pm swimming."
        self.say(text, {"do": "add", "title": "CSC384 Reading", "day": "today", "start": "11:00", "end": "12:30", "said": "Today: 11-12:30 CSC384 reading"},
                 {"do": "add", "title": "Haircut", "day": "today", "start": "15:00", "minutes": 40, "said": "3pm haircut for 40 minutes"},
                 {"do": "add", "title": "CSC384 Assignment", "day": "tomorrow", "start": "10:00", "end": "12:00", "said": "Tomorrow 10-12 CSC384 assignment"},
                 {"do": "add", "title": "Swimming", "day": "tomorrow", "start": "18:00", "end": "19:00", "said": "6-7pm swimming"})
        self.assertEqual(sorted((i["date"][5:], i["start"], i["end"], i["title"]) for i in self.planner.items.values()),
                         [("11-26", "11:00", "12:30", "CSC384 Reading"), ("11-26", "15:00", "15:40", "Haircut"), ("11-27", "10:00", "12:00", "CSC384 Assignment"), ("11-27", "18:00", "19:00", "Swimming")])

    def test_the_second_item_of_a_line_copied_with_the_first(self):
        """The workout was written as "CSC301 study" and the review got the dentist's hour (G1, 2026-12-24)."""
        self.planner.items = {}
        rows = lambda: sorted((i["date"][5:], i["start"], i["end"], i["title"]) for i in self.planner.items.values())  # noqa: E731
        self.say("Next week:\nMon: 10-12 CSC301 study, 2-3:30pm gym, 7pm call with Sam 30 min\nTue: 11am dentist 1 hour, 3-5pm STA301 review",
                 {"do": "add", "title": "CSC301 Study", "day": "next Monday", "start": "10:00", "end": "12:00", "said": "Mon: 10-12 CSC301 study"},
                 {"do": "add", "title": "Gym", "day": "next Monday", "start": "14:00", "end": "15:30", "said": "Mon: 10-12 CSC301 study, 2-3:30pm gym"},
                 {"do": "add", "title": "Call with Sam", "day": "next Monday", "start": "19:00", "minutes": 30, "said": "Mon: 10-12 CSC301 study, 2-3:30pm gym, 7pm call with Sam 30 min"},
                 {"do": "add", "title": "Dentist", "day": "next Tuesday", "start": "11:00", "minutes": 60, "said": "Tue: 11am dentist 1 hour"},
                 {"do": "add", "title": "STA301 Review", "day": "next Tuesday", "start": "15:00", "end": "17:00", "said": "Tue: 11am dentist 1 hour, 3-5pm STA301 review"})
        self.assertEqual(rows(), [("11-30", "10:00", "12:00", "CSC301 Study"), ("11-30", "14:00", "15:30", "Gym"), ("11-30", "19:00", "19:30", "Call with Sam"),
                                  ("12-01", "11:00", "12:00", "Dentist"), ("12-01", "15:00", "17:00", "STA301 Review")])

    def test_the_day_the_model_looked_up_counts(self):
        """"remove the flu shot, I got it today": the shot stands on Tuesday (H36, 2026-12-24)."""
        self.planner.items["flu"] = {"title": "Flu Shot", "date": "2026-12-01", "start": "14:20", "end": "14:35", "category": "personal"}
        self.say("remove the flu shot, I got it today", {"do": "remove", "item": "Flu Shot", "day": "Tuesday"})
        self.assertNotIn("flu", self.planner.items)
        self.assertEqual(set(self.planner.items), set(DAY))

    def test_no_and_a_short_name_is_a_removal(self):
        """"nah no econ on thu" (H38, 2026-12-24)."""
        self.planner.items["e"] = {"title": "Economics Homework", "date": "2026-12-03", "start": "09:00", "end": "11:00", "category": "study"}
        self.say("nah no econ next thu", {"do": "remove", "item": "Economics Homework", "day": "next Thu"})
        self.assertNotIn("e", self.planner.items)

    def test_a_request_sent_as_an_answer_can_be_sent_again(self):
        """"tuesday homework at 2 pls" came as answer 1, and the right command after it was refused (H31, 2026-12-24)."""
        self.say("dentist tomorrow at 2 for 1 hour", {"do": "answer", "choice": 1})
        self.assertEqual(self.result["error"]["code"], "not_an_answer")
        again = sc.run_tool({"commands": [{"do": "add", "title": "Dentist", "day": "tomorrow", "start": "14:00", "minutes": 60}]}, self.session, {}, lambda _c: self.planner, NOW, self.store)
        self.assertTrue(again["ok"], again)
        self.assertEqual(self.planner.posts[0][1]["start"], "14:00")

    def test_a_failing_planner_is_said(self):
        def broken(method, path, body=None, retry=True):
            if method == "POST":
                raise sc.CliError("connection_error", "down")
            return Planner.request(self.planner, method, path, body, retry)
        self.planner.request = broken
        answer = self.say("remove the job search", {"do": "remove", "item": "Job search"})
        self.assertIn("I could not change anything", answer)

    def test_every_run_is_recorded(self):
        self.say("remove the job search", {"do": "remove", "item": "Job search"})
        rows = [json.loads(x) for x in (Path(self.tmp.name) / "ops.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((rows[0]["owner"], rows[0]["state"]), ("remove the job search", "done"))

    def test_text_of_others_blocks_the_change(self):
        TURNS.start_turn("taint", "t", "read my mail and change the schedule")
        self.assertIsNone(guard._decide("personal_ai_school", {"action": "read", "id": "1"}, "taint", "t"))
        self.assertIn("BLOCKED", guard._decide(sc.NAME, {"commands": [{"do": "remove", "item": "gym"}]}, "taint", "t"))
        self.assertIsNone(guard._decide(sc.NAME, {"commands": [{"do": "show", "day": "tomorrow"}]}, "taint", "t"))


class Switch(unittest.TestCase):
    def registered(self, value):
        ctx = mock.Mock()
        with mock.patch.dict(os.environ, {sc.SWITCH: value}):
            plugin.register(ctx)
        tools = {c.kwargs["name"]: c.kwargs for c in ctx.register_tool.call_args_list}
        return tools, [c.args[0] for c in ctx.register_hook.call_args_list]

    def test_off_is_exactly_the_old_structure(self):
        tools, hooks = self.registered("")
        self.assertNotIn(sc.NAME, tools)
        self.assertIs(tools["personal_ai_planner"]["schema"], plugin.PLANNER_SCHEMA)
        self.assertIs(tools["personal_ai_planner"]["handler"], plugin.handle_personal_ai_planner)
        self.assertNotIn(plugin.schedule_pre_llm_call, hooks)
        self.assertIsNone(guard.pre_llm_call("s", "t", "hello"))

    def test_on(self):
        tools, _ = self.registered("1")
        self.assertIn(sc.NAME, tools)
        actions = tools["personal_ai_planner"]["schema"]["parameters"]["properties"]["action"]["enum"]
        self.assertNotIn("event_add", actions)
        self.assertIn("report", actions)
        out = json.loads(tools["personal_ai_planner"]["handler"]({"action": "event_add"}))
        self.assertEqual(out["error"]["code"], "use_schedule")


if __name__ == "__main__":
    unittest.main()
