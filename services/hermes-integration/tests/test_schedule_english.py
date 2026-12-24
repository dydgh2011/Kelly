"""What the owner's English words say, read by code (the schedule is in English only, owner 2026-12-24)."""
import importlib.util
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "personal-ai-controller"))
import harness  # noqa: E402
import schedule_words as w  # noqa: E402

THU, SUN, MON = date(2026, 11, 26), date(2026, 12, 27), date(2026, 12, 28)


def times(text):
    return sorted(harness.times_in(w.clocks(w.digits(text))))


def lengths(text):
    return sorted(harness.minutes_in(w.digits(text)))


class English(unittest.TestCase):
    def table(self, read, rows):
        bad = [f"{r[:-1]} -> {got}, not {r[-1]}" for r in rows for got in [read(*r[:-1])] if got != r[-1]]
        self.assertEqual(bad, [], "\n" + "\n".join(bad))

    def test_days(self):
        self.table(lambda text, today: [str(d)[5:] for d in w.days_in(w.digits(text), today)], [
            ("dentist tomorrow at 3", THU, ["11-27"]), ("the day after tomorrow", THU, ["11-28"]), ("Dec 1 at 9", THU, ["12-01"]), ("December 1st", THU, ["12-01"]),
            ("1 December", THU, ["12-01"]), ("on the 30th", THU, ["11-30"]), ("next Wednesday", THU, ["12-02"]), ("this Saturday", THU, ["11-28"]), ("Fri at 5", THU, ["11-27"]),
            ("Tuesday next week", THU, ["12-01"]), ("next week on Friday", THU, ["12-04"]), ("move Friday's gym to next week Monday", THU, ["11-27", "11-30"]),
            ("in 3 days", THU, ["11-29"]), ("last Tuesday", THU, ["11-24"]), ("this Monday", SUN, ["12-28"]), ("tonight at 8", THU, ["11-26"]),
            ("I need 30 minutes for chapter 2", THU, []), ("the first one", THU, []), ("Sunday 11am", SUN, ["12-27"]), ("Monday, Jan 4", SUN, ["01-04"]), ("Tue 1/5", SUN, ["01-05"]), ("Tuesday, January 5th at 5", SUN, ["01-05"]), ("Fri 1 Jan", SUN, ["01-01"]), ("the 2nd one", THU, []), ("Jan 4", SUN, ["01-04"]), ("may be late", THU, []), ("tmr 5pm", THU, ["11-27"]),
        ])

    def test_times(self):
        self.table(times, [
            ("at 3", ["03:00", "15:00"]), ("3pm", ["15:00"]), ("at 7:30 pm", ["19:30"]), ("noon", ["12:00"]), ("at half past three", ["03:30", "15:30"]), ("quarter to 5", ["04:45", "16:45"]),
            ("7 in the evening", ["19:00"]), ("tomorrow morning at 9", ["09:00"]), ("tonight at 8", ["20:00"]), ("8 tonight", ["20:00"]), ("9 to 11 CSC301", ["09:00", "11:00", "21:00", "23:00"]),
            ("from 9am to 11am", ["09:00", "11:00"]), ("3-5pm", ["15:00", "17:00"]), ("11 to 1pm", ["11:00", "13:00"]), ("until 5", ["05:00", "17:00"]), ("move it to 8", ["08:00", "20:00"]),
            ("make it 4", ["04:00", "16:00"]), ("three o'clock", ["03:00", "15:00"]), ("at three thirty", ["03:30", "15:30"]), ("from nine to eleven", ["09:00", "11:00", "21:00", "23:00"]),
            ("gym for 2 hours", []), ("chapters 3 to 5", []), ("chapters 3-5", []), ("cut it to 2 hours", []), ("Dec 28 to 30", []), ("questions 1-4", []), ("push it by 30 minutes", []),
            ("STA301 A3 for an hour", []), ("in 2 days", []), ("read pages 10 to 20", []), ("quiz 2 at 10am", ["10:00"]), ("1-2 gym", ["01:00", "02:00", "13:00", "14:00"]),
        ])

    def test_lengths(self):
        self.table(lengths, [
            ("an hour", [60]), ("30 more minutes", [30]), ("another hour", [60]), ("another half hour", [30]), ("an extra 20 minutes", [20]), ("one more hour", [60]), ("two more hours", [120]), ("half an hour", [30]), ("an hour and a half", [90]), ("1.5 hours", [90]), ("two hours", [120]), ("2 and a half hours", [150]), ("1 hour 30 minutes", [90]),
            ("1h30m", [90]), ("90 min", [90]), ("a couple of hours", [120]), ("two and a half hours", [150]), ("45-minute call", [45]), ("quarter of an hour", [15]), ("1 hour at 10:30", [60]),
            ("gym at 3", []), ("a 2-hour study block", [120]), ("thirty minutes", [30]), ("gym 1 hour 10am", [60]),
        ])

    def test_verbs(self):
        yes = lambda p: lambda text: bool(p.search(w.digits(text)))  # noqa: E731
        self.table(yes(w.REMOVE), [("cancel the gym", True), ("take the dentist off", True), ("I can't make it to the gym", True), ("get rid of lunch", True), ("dinner is called off", True),
                                   ("add gym at 3", False), ("drop off package at 3", False), ("move gym to 5", False)])
        self.table(w.direction, [("push gym back 30 minutes", 1), ("move it up 30 minutes", -1), ("30 min earlier", -1), ("an hour later", 1), ("delay lunch", 1), ("bring it forward", -1), ("move gym to 5", 0)])
        self.table(w.is_question, [("what do I have tomorrow", True), ("am I free at 3?", True), ("did you delete the gym?", True), ("when is my dentist", True), ("can you move gym to 5?", False),
                                   ("how about moving gym to 5?", False), ("when I finish the gym, add a shower", False), ("add gym at 5", False), ("what if I move gym to 5?", True)])
        self.table(yes(w.UNDO), [("undo", True), ("put it back", True), ("move gym back 30 min", False)])
        self.table(lambda t: bool(w.ONLY_UNDO.match(t)), [("undo", True), ("Undo that please", True), ("no, undo it", True), ("put it back how it was", True), ("no, put it back", True), ("oh wait, undo that", True), ("actually put it back at 5", False), ("put gym back 30 min", False), ("undo the gym and add lunch", False)])
        self.table(yes(w.KEEP_BOTH), [("keep both", True), ("let them overlap", True), ("remove both", False)])
        self.table(yes(w.NOW), [("from now for an hour", True), ("the dentist is now at 4", False), ("from now on", False)])

    def test_repeats(self):
        self.table(w.repeats, [("every Monday at 10", True), ("gym on Mondays at 6", True), ("gym Monday at 10", False), ("Mon and Wed 10-11 from Jan 11 to Apr 9", True), ("gym Mon, Wed, Fri next week", False)])
        self.table(w.weekdays_in, [("every Monday and Wednesday", ["MO", "WE"]), ("MWF 10-11", ["MO", "WE", "FR"]), ("TTh 2pm", ["TU", "TH"]), ("every weekday", ["MO", "TU", "WE", "TH", "FR"])])
        self.table(w.bounded, [("every day next week at 9", True), ("from today to Wednesday every day at 9", True), ("every day at 9", False), ("every weekday next week", True), ("every Monday", False),
                               ("오늘부터 수요일까지 매일 아침 9시", True)])
        self.table(lambda t: [str(d)[5:] for d in w.series_dates(t, SUN)], [("every Monday and Wednesday at 10 from Jan 11 to Apr 9", ["01-11", "04-09"]), ("every Tuesday until Jan 26", ["01-26"]),
                                                                           ("매주 월요일 수요일 10시, 1월 11일부터 4월 9일까지", ["01-11", "04-09"])])

    def test_answers(self):
        self.table(w.number_in, [("2", 2), ("option 2", 2), ("the second one", 2), ("first", 1), ("yes", None), ("#3", 3)])
        self.table(lambda t: "no" if w.NO.search(t) else "yes" if w.YES.search(t) else None, [("yes please", "yes"), ("sure", "yes"), ("go ahead", "yes"), ("do it", "yes"), ("nope", "no"), ("no", "no"),
                                                                                             ("leave it", "no"), ("never mind", "no"), ("sounds good", "yes"), ("add gym at 3", None)])

    def test_groups(self):
        read = lambda text, today: [[str(d)[5:] for d in g[2]] for g in w.day_groups(w.clocks(w.digits(text)), today)]  # noqa: E731
        self.table(read, [
            ("Mon: 9-11 CSC301\nTue: 3-5pm STA301", SUN, [["12-28"], ["12-29"]]), ("gym Mon, Wed, and Fri at 10", SUN, [["12-28", "12-30", "01-01"]]), ("MWF 10-11 gym", SUN, [["12-28", "12-30", "01-01"]]),
            ("gym 10-11 on Monday, Tuesday dentist at 2", SUN, [["12-28"], ["12-29"]]), ("gym 10-11 on Monday, Tuesday and Friday", SUN, [["12-28", "12-29", "01-01"]]),
            ("Monday through Wednesday 9-10 run", SUN, [["12-28", "12-29", "12-30"]]), ("run from today to Wednesday every day at 9", MON, [["12-28", "12-29", "12-30"]]),
            ("every weekday next week at 8", SUN, [["12-28", "12-29", "12-30", "12-31", "01-01"]]), ("Dec 28 gym 10-11; Dec 30 dentist at 2", SUN, [["12-28"], ["12-30"]]),
        ])

    def test_segments(self):
        self.table(lambda t: w.segments(w.digits(t)), [
            ("from now I'll do CSC301 A3 for an hour, then resume for 30 minutes", [("1 hour", "CSC301 A3"), ("30 minutes", "resume")]),
            ("for the next hour I'll do CSC301 A3 and then 30 min on resume", [("1 hour", "CSC301 A3"), ("30 min", "resume")]),
            ("add gym at 5 then shower at 6", []),
        ])

    def test_titles(self):
        self.table(w.mentions, [("move the workout to 5", "Gym", True), ("cancel lunch with Alex", "Dinner with Sam", False), ("push studying MAT301", "MAT301 mini", True), ("remove the dentist appointment", "Dentist", True)])
        self.table(lambda a, b: str(w.destination_day(a, b))[5:], [("move Friday's gym to Saturday at 10", SUN, "01-02"), ("move gym to 5", SUN, "")])


class RealMistakes(unittest.TestCase):
    """What gpt-6-luna and the code really got wrong in the English practice weeks (2026-12-24)."""

    def test_a_request_with_can_we_is_no_question(self):
        for text, asks in (("Can we push Monday's gym to 18:00?", False), ("could I move the dentist to 3?", False), ("When can we move the dentist?", True),
                           ("What do I have on Thursday?", True), ("should I move the gym?", True), ("did you delete the gym?", True)):
            self.assertEqual(w.is_question(text), asks, text)

    def test_misspelled_removals(self):
        for text in ("cancle the meeting", "delte the walk", "remvoe gym", "no walk, scratch that", "canceled"):
            self.assertTrue(w.REMOVE.search(text), text)
        for text in ("candle making at 5", "cancer research talk", "add a deli lunch"):
            self.assertFalse(w.REMOVE.search(text), text)

    def test_a_reordered_copy_is_found_with_its_time(self):
        text = w.read("On Tuesday I also have a dentist appointment at 11, about 40 minutes, and on Friday a birthday party from 5 pm to 9 pm.")
        got = lambda piece: [text[s:e] for s, e in w.quoted(w.read(piece), text)]  # noqa: E731
        self.assertEqual(got("dentist appointment at 11, about 40 minutes on Tuesday"), ["dentist appointment at 11:00, about 40 minutes"])
        self.assertEqual(got("birthday party from 5 pm to 9 pm on Friday"), ["birthday party from 5 pm to 9 pm"])

    def test_a_length_after_night_is_no_time(self):
        self.assertEqual((times("Wed 7pm movie night 2.5h"), lengths(w.read("Wed 7pm movie night 2.5h"))), (["19:00"], [150]))
        self.assertEqual(lengths(w.read("game night 2h")), [120])

    def test_homework_numbers_or_hours(self):
        sent = [{"start": "14:00", "end": "16:00"}]
        self.assertEqual(w.counted_ranges("mon econ hw 2-4", sent), "mon econ hw 14:00-16:00")
        self.assertEqual(w.counted_ranges("read chapters 3-5 at 2pm", sent), "read chapters 3-5 at 2pm")

    def test_two_dates_are_no_repeat(self):
        self.assertFalse(w.repeats("Monday 11-1 reading. The Monday after that (Jan 4) reading again and Jan 5 at 5pm flight, 2 hours."))
        for text in ("Mon and Wed 10-11 from Jan 11 to Apr 9", "Jan 11 - Apr 9, Mon 10am", "every Monday at 9", "Tuesdays 3pm until April 9"):
            self.assertTrue(w.repeats(text), text)

    def test_between_is_a_range(self):
        self.assertEqual(times(w.read("Monday I'll read for GEO101 between 1 and 3pm")), ["13:00", "15:00"])
        self.assertEqual(times(w.read("it takes between 1 and 3 hours")), [])

    def test_leave_out_is_a_removal(self):
        self.assertTrue(w.REMOVE.search("On second thought, please leave out the Monday reading"))
        self.assertFalse(w.REMOVE.search("I leave for the airport at 5"))

    def test_moved_by_days(self):
        self.assertEqual([str(w.shifted_day(t, date(2027, 1, 2)))[5:] for t in ("Leo postponed the move by a week", "push it back 2 days", "bring it forward 1 day")], ["01-09", "01-04", "01-01"])

    def test_a_range_is_both_ends_and_not_a_move(self):
        self.assertEqual(w.range_in(w.read("the career fair is from 3 to 5"), 900), ("15:00", "17:00"))
        self.assertIsNone(w.range_in(w.read("the career fair moved from 3 to 5"), 900))

    def test_place_names_spelled_two_ways_come_from_the_owners_data(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HERMES_HOME": home}):
            self.assertEqual(w._own_spellings(), ())
            (Path(home) / "personal-ai").mkdir()
            (Path(home) / "personal-ai" / "spellings.json").write_text('[["Northgate", "노스게이트"]]', encoding="utf-8")
            self.assertEqual(w._own_spellings(), (("northgate", "노스게이트"),))


if __name__ == "__main__":
    unittest.main()
