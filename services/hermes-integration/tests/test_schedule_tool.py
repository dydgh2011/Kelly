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
            return 200, {}, {"settings": {"sleepStart": "23:00", "protectedEvents": ["시험"], "travel": [{"from": "집", "to": "Lakeside", "minutes": 40}, {"from": "Northgate", "to": "Lakeside", "minutes": 40}]}}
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


DAY = {"s1": ("S1 · STA301 진단", "2026-11-26", "13:10", "14:25", "study"), "job": ("구인공고: 확인", "2026-11-26", "14:25", "14:55", "task"),
       "c1": ("C1 · CSC301 진단", "2026-11-26", "14:55", "16:10", "study"), "gym": ("운동: 밀기", "2026-11-26", "17:40", "19:50", "routine")}


class Words(unittest.TestCase):
    def test_days(self):
        for text, want in (("내일 3시에 치과", ["2026-11-27"]), ("MAT301 HW#4 12월 1일에 한번에", ["2026-12-01"]), ("다음 주 수요일은", ["2026-12-02"]),
                           ("이번 주 토요일", ["2026-11-28"]), ("일요일 MAT301이랑", ["2026-11-29"]), ("27일로 옮겨", ["2026-11-27"]), ("12/3 오후", ["2026-12-03"]),
                           ("내년 1월 11일부터 4월 9일까지", ["2027-01-11", "2027-04-09"]), ("모레 말고 내일", ["2026-11-28", "2026-11-27"]),
                           ("내일모레", ["2026-11-28"]), ("tomorrow at 3", ["2026-11-27"]), ("30일 동안", []), ("낼 12:30에 치과", ["2026-11-27"]), ("담주 금욜", ["2026-12-04"]), ("메일 보낼 시간", []), ("과제 낼게", []), ("운동 30분 뒤로", [])):
            self.assertEqual([str(d) for d in words.days_in(text, TODAY)], want, text)

    def test_time_is_the_owners_and_awake(self):
        said = words.harness.times_in("내일 3시에 치과")
        self.assertEqual(words.pick_time("03:00", said), "15:00", "3시 is not at night")
        self.assertEqual(words.pick_time("15:00", said), "15:00")
        self.assertEqual(words.pick_time("09:30", said), "15:00", "an invented time gives way to the owner's")
        self.assertIsNone(words.pick_time("09:30", words.harness.times_in("내일 치과 넣어줘")))
        self.assertIsNone(words.pick_time(None, words.harness.times_in("9시에")), "9 or 21: ask")
        self.assertEqual(words.pick_time("09:00", words.harness.times_in("9시에"), after=600), "21:00", "9:00 is over")
        self.assertEqual(words.pick_time("05:00", words.harness.times_in("오전 5시에")), "05:00", "the owner said it")

    def test_minutes(self):
        self.assertEqual(words.pick_minutes(40, "40분이 아닌 50분이 걸려", []), 50)
        self.assertEqual(words.pick_minutes(45, "운동 30분 뒤로", []), 30)
        self.assertEqual(words.pick_minutes(30, "1시간은 A3 하고 그다음 30분은 이력서", []), 30)
        self.assertIsNone(words.pick_minutes(45, "치과 넣어줘", []))

    def test_questions_do_not_change_anything(self):
        for text in ("오늘 구인공고 일정 삭제했어?", "오늘 운동 취소하면 어떻게 돼?", "운동 옮길까?", "내일 뭐 있어?"):
            self.assertTrue(words.is_question(text), text)
        for text in ("운동 30분 밀어줄래?", "내일 3시에 치과 1시간 있어", "구인공고 빼줘", "can you move the gym to 6pm?"):
            self.assertFalse(words.is_question(text), text)

    def test_whole_message_undo_only(self):
        for text in ("되돌려줘", "아 되돌려줘", "원래대로 해줘", "방금 거 되돌려줘"):
            self.assertTrue(words.ONLY_UNDO.match(text), text)
        for text in ("운동만 되돌려줘", "되돌려줘 그리고 샤워 빼줘", "어제 지운 거 되돌려줘"):
            self.assertFalse(words.ONLY_UNDO.match(text), text)

    def test_numbers_written_as_words(self):
        for text, want in (("치과 내일 세시 한시간", "치과 내일 3시 1시간"), ("열두시 반에 두 시간 반", "12시 반에 2시간 반"), ("운동 삼십분 뒤로", "운동 30분 뒤로"),
                           ("세시 십오분", "3시 15분"), ("다시 시작할게", "다시 시작할게"), ("한시름 놨어", "한시름 놨어"), ("이분이 오셔", "이분이 오셔"),
                           ("충분해", "충분해"), ("네 시험 끝났어", "네 시험 끝났어"), ("오분만", "5분만"), ("구분해줘", "구분해줘"), ("이 부분 빼줘", "이 부분 빼줘"), ("30분 뒤로", "30분 뒤로")):
            self.assertEqual(words.digits(text), want)

    def test_segments(self):
        self.assertEqual(words.segments("겹치는거 정리해줘, 지금부터 1시간은 CSC301 A3 하고 그다음 30분은 이력서 쓸거야"), [("1시간", "CSC301 A3"), ("30분", "이력서")])
        self.assertEqual(words.segments("지금부터 2시간 반 동안 STA301 복습할게"), [("2시간 반", "STA301 복습")])
        self.assertEqual(words.segments("운동 30분 뒤로 밀어줘"), [])

    def test_days_of_a_week_text(self):
        sunday, monday = date(2026, 12, 27), date(2026, 12, 28)

        def got(text, today):
            return [(text[a:b].strip(), [f"{d:%m%d}" for d in ds]) for a, b, ds in words.day_groups(text, today)]
        for text, today, want in (
                ("다음 주 일정\n월: 10시 공부\n수목 3시\n일: 2시", sunday, [("월", ["1228"]), ("수목", ["1230", "1231"]), ("일", ["0103"])]),
                ("월: 10시 공부\n화: 3시", monday, [("월", ["1228"]), ("화", ["1229"])]),
                ("월 10시 공부, 일 3시 청소", sunday, [("월", ["1228"]), ("일", ["0103"])]),
                ("일요일에 방청소 1시간, 빨래 30분", sunday, [("일요일", ["0103"])]),
                ("월~수 9시 영어", sunday, [("월~수", ["1228", "1229", "1230"])]),
                ("월요일부터 수요일까지 9시", sunday, [("월요일부터 수요일", ["1228", "1229", "1230"])]),
                ("Mon 9-11 a, Tue 3-5pm b", sunday, [("Mon", ["1228"]), ("Tue", ["1229"])]),
                ("금일 회의, 수목원, 화학 공부", sunday, [])):
            self.assertEqual(got(text, today), want, text)

    def test_the_weekday_of_today_after_another_day_is_next_week(self):
        saturday = date(2026, 12, 26)
        self.assertEqual(words.days_in("금욜 영화 취소하고 토욜 저녁 7시에 보기로 했어", saturday), [date(2027, 1, 1), date(2027, 1, 2)])
        self.assertEqual(words.days_in("토욜 운동 빼줘", saturday), [saturday])
        self.assertEqual(words.coming_weekday("토욜에 청소", saturday), date(2027, 1, 2))
        self.assertIsNone(words.coming_weekday("오늘 토욜인데 청소", saturday))

    def test_only_the_owner_makes_a_repeat(self):
        for text, want in (("이번 주 월수금은 10시부터 11시 반까지 운동", False), ("수요일이랑 금요일 9시 영어", False), ("매주 월수 10시 강의", True), ("월요일마다 운동", True),
                           ("CSC303 강의 월,수요일 10시-11시 1월 11일부터 4월 9일까지", True), ("12월 28일 월요일 10시부터 12시까지 공부", False), ("다음 주 월요일부터 수요일까지 9시", False)):
            self.assertEqual(words.repeats(text), want, text)

    def test_the_title_in_the_owners_words(self):
        for text, want in (("12월 28일 은 매일 아침 8시에 영어 듣기 30분", "영어 듣기"), ("12월 29일 2시에 치과 1시간", "치과"), ("12월 28일 10시부터 11시 반까지 운동하고", "운동"),
                           ("12월 28일 헬스 5시~6시 반", "헬스"), ("12월 30일 3시부터 6시까지 CSC301 과제 할거야", "CSC301 과제")):
            self.assertEqual(words.title_in(text), want, text)

    def test_a_piece_the_model_copied_badly(self):
        text = "월요일이랑 수요일은 오전 10시부터 1시까지 예습할거고 목요일은 12시에 점심 먹고 저녁 7시에 농구 2시간"
        for piece, want in (("월요일은 오전 10시부터 1시까지 예습할거고", "오전 10시부터 1시까지 예습할거고"), ("목요일은 ... 저녁 7시에 농구 2시간", "저녁 7시에 농구 2시간"),
                            ("목요일은 12시에  점심 먹고", "목요일은 12시에 점심 먹고"), ("금요일 청소", None)):
            self.assertEqual([text[s:e] for s, e in words.quoted(piece, text)], [want] if want else [], piece)

    def test_foreign_titles(self):
        for title, text, want in (("Lunch with Minsu", "민수랑 점심", True), ("CSC303 preview", "CSC303 예습", True), ("CSC303 예습", "csc303 예습", False), ("장보기", "장보고", False), ("gym", "1-2 gym", False)):
            self.assertEqual(words.foreign(title, text), want, title)

    def test_clock_spelling(self):
        for text, want in (("10-12 CSC301", "10:00-12:00 CSC301"), ("3-5pm x", "3pm-5pm x"), ("11-1pm x", "11am-1pm x"), ("9:30-11 x", "9:30-11:00 x"),
                           ("10시-12 x", "10시-12시 x"), ("10시부터 12까지", "10시부터 12시까지"), ("1-3장 읽기", "1-3장 읽기"), ("12/28 공부", "12/28 공부"), ("2026-12-28", "2026-12-28")):
            self.assertEqual(words.clocks(text), want)

    def test_particles(self):
        self.assertEqual(words.particles("‘운동: 밀기’을 ‘C1 진단’와 ‘미니 (대화형)’은 "), "‘운동: 밀기’를 ‘C1 진단’과 ‘미니 (대화형)’은 ")

    def test_the_owners_verb_wins(self):
        move = [{"do": "move", "item": "구인공고", "day": "오늘", "by_minutes": -120}]
        self.assertEqual(sc.right_verb(move, "구인공고 시간을 빼내", TODAY), [{"do": "remove", "item": "구인공고", "day": "오늘"}])
        self.assertEqual(sc.right_verb([{"do": "remove", "item": "운동"}], "운동 30분 뒤로 밀어줘", TODAY), [{"do": "move", "by_minutes": 30, "item": "운동"}])
        self.assertEqual(sc.right_verb(move, "구인공고 5시로 옮겨줘", TODAY), move)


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
        return summary.transform_llm_output("다 처리했어요!", self.session, turn) or "다 처리했어요!"

    def test_remove_and_undo_without_the_model(self):
        answer = self.say("구인공고 빼줘", {"do": "remove", "item": "구인공고"})
        self.assertNotIn("job", self.planner.items)
        self.assertIn("－ Removed: 구인공고", answer)
        self.assertNotIn("다 처리했어요", answer, "the model's words are not shown")
        answer = self.say("아 되돌려줘")
        self.assertTrue(self.by_code)
        self.assertIn("Undone", answer)
        self.assertIn("job", self.planner.items)

    def test_several_removals_are_asked_once(self):
        answer = self.say("오늘 공부 다 지워줘", {"do": "remove", "item": "공부", "all": True})
        self.assertIn("Remove these 2?", answer)
        self.assertEqual(self.planner.posts, [])
        self.say("응")
        self.assertTrue(self.by_code)
        self.assertEqual(set(self.planner.items), {"job", "gym"})

    def test_yes_counts_for_the_next_message_only(self):
        self.say("오늘 공부 다 지워줘", {"do": "remove", "item": "공부", "all": True})
        self.say("내일 뭐 있어?")
        self.say("응")
        self.assertFalse(self.by_code)
        self.assertEqual(self.planner.posts, [])

    def test_a_question_changes_nothing(self):
        self.say("오늘 요가 일정 삭제했어?", {"do": "remove", "item": "구인공고"})
        self.assertEqual(self.result["error"]["code"], "question")
        self.assertEqual(self.planner.posts, [])

    def test_an_item_the_owner_did_not_name_is_asked(self):
        answer = self.say("그거 빼줘", {"do": "remove", "item": "운동: 밀기"})
        self.assertIn("is this the one?", answer)
        self.assertEqual(self.planner.posts, [])

    def test_one_changing_call_per_message(self):
        TURNS_BEFORE = len(self.planner.posts)
        self.say("구인공고 빼줘", {"do": "remove", "item": "구인공고"})
        again = sc.run_tool({"commands": [{"do": "remove", "item": "S1"}]}, self.session, {}, lambda _c: self.planner, NOW, self.store)
        self.assertEqual(again["error"]["code"], "already_done")
        self.assertEqual(len(self.planner.posts), TURNS_BEFORE + 1)

    def test_the_model_cannot_use_codes_own_fields(self):
        self.say("그거 빼줘", {"do": "remove", "_ids": [["gym", "2026-11-26"]], "_ok": True})
        self.assertEqual(self.planner.posts, [])

    def test_still_there_is_answered_from_the_calendar(self):
        answer = self.say("오늘 구인공고 일정 삭제했어?")
        self.assertTrue(self.by_code)
        self.assertIn("still in the calendar", answer)
        self.say("오늘 요가 삭제했어?")
        self.assertFalse(self.by_code)
        self.assertEqual(self.planner.posts, [])

    @mock.patch.object(sc.words, "_SAME", (*sc.words._SAME, ("northgate", "노스게이트")))
    def test_a_trip_that_takes_longer_is_a_travel_time(self):
        moves = [{"do": "move", "item": "이동 Northgate → Lakeside", "by_minutes": 10}, {"do": "move", "item": "S1", "by_minutes": 10}]
        def made(text):
            return sc.trip_time(sc.Run(self.planner, text, [], NOW, self.store), moves)
        self.assertEqual(made("northgate에서 lakeside 돌아오는게 40분이 아닌 50분이 걸려 오늘 일정하고 이후 일정 수정해줘"),
                         [{"do": "travel", "from_place": "Northgate", "to_place": "Lakeside", "minutes": 50}])
        self.assertEqual(made("CSC301 30분 더 걸려 뒤에 거 밀어줘"), moves)
        def alone(text):
            return sc.new_travel_time(sc.Run(self.planner, text, [], NOW, self.store))
        self.assertEqual(alone("노스게이트에서 Lakeside까지 50분 걸리더라 앞으로 그렇게 잡아줘")["minutes"], 50)
        self.assertEqual(alone("lakeside에서 집까지 45분 걸려 수정해줘"), {"do": "travel", "from_place": "Lakeside", "to_place": "집", "minutes": 45})
        for text in ("오늘은 노스게이트에서 Lakeside까지 50분 걸렸어", "노스게이트에서 Lakeside까지 50분 걸려?", "Lakeside에서 과제 50분 걸려 수정해줘"):
            self.assertIsNone(alone(text), text)

    def test_a_day_word_code_cannot_read_is_never_today(self):
        answer = self.say("담담날 12:30에 치과 넣어줘", {"do": "add", "title": "치과", "day": "담담날", "start": "12:30"})
        self.assertIn("I could not tell which date", answer)
        self.assertEqual(self.planner.posts, [])

    def test_a_day_only_the_model_named_is_confirmed_with_one_word(self):
        self.assertIn("is that the day?", self.say("치과 넣어줘 3시에", {"do": "add", "title": "치과", "day": "내일", "start": "15:00"}))
        self.assertEqual(self.planner.posts, [])
        self.say("응")
        self.assertEqual((self.planner.posts[0][1]["date"], self.planner.posts[0][1]["start"]), ("2026-11-27", "15:00"))

    def test_an_overlap_is_never_a_removal(self):
        add = {"do": "add", "title": "CSC301 A3"}
        self.assertEqual(sc.right_verb([{"do": "remove", "item": "C1"}, add], "겹치는거 정리해줘, 지금부터 1시간은 CSC301 A3", TODAY), [add])

    def test_a_merge_takes_the_item_away_itself(self):
        merge = {"do": "merge", "item": "오늘 MAT301 미니", "into": "MAT301", "into_day": "일요일"}
        text = "오늘 MAT301 미니는 못 할 거 같아, 일요일 MAT301이랑 합쳐줘"
        self.assertEqual(sc.right_verb([{"do": "remove", "item": "MAT301 미니"}, merge], text, TODAY), [merge])
        both = [{"do": "remove", "_multi": [{"item": "MAT301 미니"}, {"item": "운동"}]}, merge]
        self.assertEqual(sc.right_verb(both, text, TODAY)[0]["_multi"], [{"item": "운동"}])

    def test_not_done_is_filed_by_code(self):
        self.planner.items["lc"] = {"title": "LeetCode 1문제", "date": "2026-11-26", "start": "07:00", "end": "07:30", "category": "study"}
        answer = self.say("오늘 LeetCode 못 했어 피곤해서")
        self.assertEqual(self.planner.posts, [("/reports", {"eventId": "lc", "status": "skipped", "note": "오늘 LeetCode 못 했어 피곤해서"})])
        self.assertIn("Noted", answer)
        for text in ("운동 못 했어", "LeetCode 못 했어 내일로 옮겨줘", "LeetCode 못 했어?"):   # not begun yet; wants more; a question
            self.say(text)
            self.assertFalse(self.by_code, text)

    def test_no_time_is_never_invented(self):
        answer = self.say("오늘 치과 넣어줘", {"do": "add", "title": "치과", "day": "오늘", "start": "16:30", "minutes": 45})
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
        """The workout was written as "CSC301 공부" and the review got the dentist's hour (G1, 2026-12-24)."""
        self.planner.items = {}
        rows = lambda: sorted((i["date"][5:], i["start"], i["end"], i["title"]) for i in self.planner.items.values())  # noqa: E731
        self.say("다음 주 일정 넣어줘\n월: 10시-12시 CSC301 공부, 2시-3시 반 운동\n화: 11시 치과 1시간, 3시-5시 STA301 복습",
                 {"do": "add", "title": "CSC301 Study", "day": "next Monday", "start": "10:00", "end": "12:00", "said": "월: 10시-12시 CSC301 공부"},
                 {"do": "add", "title": "Workout", "day": "next Monday", "start": "14:00", "end": "15:30", "said": "월: 10시-12시 CSC301 공부, 2시-3시 반 운동"},
                 {"do": "add", "title": "Dentist", "day": "next Tuesday", "start": "11:00", "minutes": 60, "said": "화: 11시 치과 1시간"},
                 {"do": "add", "title": "STA301 Review", "day": "next Tuesday", "start": "15:00", "end": "17:00", "said": "화: 11시 치과 1시간, 3시-5시 STA301 복습"})
        self.assertEqual(rows(), [("11-30", "10:00", "12:00", "CSC301 공부"), ("11-30", "14:00", "15:30", "운동"),
                                  ("12-01", "11:00", "12:00", "치과"), ("12-01", "15:00", "17:00", "STA301 복습")])
        self.planner.items = {}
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
        answer = self.say("구인공고 빼줘", {"do": "remove", "item": "구인공고"})
        self.assertIn("I could not change anything", answer)

    def test_every_run_is_recorded(self):
        self.say("구인공고 빼줘", {"do": "remove", "item": "구인공고"})
        rows = [json.loads(x) for x in (Path(self.tmp.name) / "ops.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((rows[0]["owner"], rows[0]["state"]), ("구인공고 빼줘", "done"))

    def test_text_of_others_blocks_the_change(self):
        TURNS.start_turn("taint", "t", "메일 보고 일정 바꿔줘")
        self.assertIsNone(guard._decide("personal_ai_school", {"action": "read", "id": "1"}, "taint", "t"))
        self.assertIn("BLOCKED", guard._decide(sc.NAME, {"commands": [{"do": "remove", "item": "운동"}]}, "taint", "t"))
        self.assertIsNone(guard._decide(sc.NAME, {"commands": [{"do": "show", "day": "내일"}]}, "taint", "t"))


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
        self.assertIsNone(guard.pre_llm_call("s", "t", "안녕"))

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
