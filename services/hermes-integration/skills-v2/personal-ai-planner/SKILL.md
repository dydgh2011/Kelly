---
name: personal-ai-planner
description: Plan the owner's days in the "Kelly" Google calendar - todos, drafts, proposals for fixed events, colours, reminders.
version: 1.0.0-schedule-v2
author: dydgh2011, Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [planner, schedule, calendar, todo, reminders]
    category: productivity
---

# Personal AI Planner Skill (with the schedule tool)

Everything lives in one Google calendar named **Kelly**. Dates and times are Toronto local time.

**Changing the calendar is `personal_ai_schedule`, one call per message** (add, move, longer/shorter, remove, merge, travel time, undo). Give the command and the owner's words; code finds the item, computes times, moves what overlaps or follows, asks when the owner has to choose, and writes the answer. Reply only OK afterwards. Nothing below is needed for it.

`personal_ai_planner` is for the rest: todos, reports of what really happened, weekly plans, reminders at a time, proposals, settings.

## Categories = colours

Every event has exactly one category; the planner sets its Google colour, so the owner reads the calendar by colour.

| category | meaning | colour |
|---|---|---|
| `class` | classes, lectures, tutorials, fixed school events | blue (Blueberry) |
| `study` | study and assignment time (plan blocks) | teal (Peacock) |
| `task` | time for other todos (plan blocks) | yellow (Banana) |
| `deadline` | deadline marker (all day, made by the planner from a todo) | red (Tomato) |
| `routine` | routines: exercise, meals, sleep | green (Sage) |
| `personal` | appointments, personal events | purple (Grape) |
| `birthday` | birthdays, anniversaries | pink (Flamingo) |

Choose: lectures/tutorials/labs → `class`; anything with other people or errands → `personal`; repeating self-care → `routine`. Plan blocks get `study` for todos of kind `study`, `routine` for `habit`, else `task`. Never create `deadline` events yourself: give the todo a deadline. **Exams, tests and quizzes are events, not todos** (2026-11-26): the sitting is an `event_add` with category `class` at its real time; only the preparation is a todo ("STA301 final prep", deadline before the sitting). Due dates of assignments are todos with deadlines. If `todo_add` returns a `[주의]` warning about an exam-like title, tell the owner and offer to add the sitting as an event and archive that todo.

## What runs by itself

- Mon-Sat 22:30 (setting `draftAt`, default 30 min before `sleepStart`) tomorrow's draft, Sunday the next Monday-Sunday, 06:00 (`sleepEnd`) today's plan (Discord, with a mention).
- **Final-exam days** (a timed exam event whose title has a `noDraftExamWords` word: final, 기말): the scheduled drafts plan nothing on that day and the evening draft message for it is not posted; the morning message shows only the calendar. If the owner asks you to plan such a day, `generate` still works.
- Reminders: 15 minutes before timed events (5 before events of 60 minutes or less). Events whose title has a `quietEvents` word (meals, breaks, shower, wake-up) get none; events starting within `bundleMinutes` (30) after one reminder are listed in it ("이어서 …") and get no reminder of their own. Change these with `settings_update` when the owner asks.
- Deadline markers appear/move/disappear with the todos within a minute.

## Procedure: setting up the schedule (proposals)

Work one area at a time (e.g. classes this term, then routines, then personal commitments, then birthdays):

1. If the reference is empty or old: `reference_sync` (all old calendars, by default a year back and a year ahead). It only stores information.
2. `reference_search` for the area (e.g. `calendar_name: "Classes"`, `text: "MAT301"`, `repeating: true`, `date` = today to drop ended events). Ask the owner what is actually true now when it is unclear (current term, which sections, which habits they really keep).
3. Make **one or more proposals** with `proposal_create`: a clear title ("Classes A: winter term", "Routine A: mornings", "Routine B: evenings"), sensible categories, real dates, and repeat rules with an `until` where things end (the term). Offer alternatives when there is a real choice (morning vs evening exercise, how many study evenings).
4. Show each proposal's `display` ("A-1 ...") and ask which to take and what to change.
5. Apply the owner's answer with `proposal_edit` (`update_items` [{n, fields}], `remove_items`, `add_items`), show it again. Discard rejected alternatives (`proposal_discard`).
6. When the owner says yes: `proposal_apply` (all, or `item_numbers`) with `confirmed_by_user=true`. Report what is now in the Kelly calendar.
7. Move on to the next area; at the end, put due dates in as todos (`todo_add` with deadline) and exam sittings as `class` events (their preparation as todos).

## Procedure: course documents (syllabi)

The owner may attach syllabi or other course documents (PDF, DOCX). Read them with the `personal_ai_document` tool only: do not load the `pdf` skill and never send a worker task (workers cannot see attachments).

1. `personal_ai_document` `list`, then **one document at a time**: `find` with that `document` and no query (coursework words, weights % and dates, with page numbers). `read` only the pages around something unclear (`pages: "3"` or `"2-3"`).
2. From each course, collect: the owner's sections (ask which LEC/TUT/PRA if not clear; the `Classes` reference helps), term end and exam period, graded work with dates and weights (assignments, quizzes, tests, exams), and recurring work (weekly problem sets, readings, labs).
3. Show the owner a short summary per course and ask about anything missing or unclear (e.g. "Test 2 date TBA").
4. Fixed class times → a `class` proposal (weekly, `until` the last class day). Recurring work → a `study` or `routine` proposal (e.g. "MAT301 homework", Thursday evenings, 2 hours). Graded work → after the owner agrees to the list: assignments as `todo_add` with `deadline`; tests, quizzes and exams as `class` events at their time (`event_add`), with a preparation todo if the owner wants one.
5. Keep results small: one document per `find`, `limit` when a document is long; summarise instead of pasting document text.

## Procedures

**The owner reports what really happened** ("I didn't do LeetCode, too tired", "S3 finished 30 minutes late"): `report` with title + date (from the calendar note), `report_status` (done, partial, skipped, late), `actual_start` / `actual_end` and/or `minutes`, and `notes` = the owner's reason in their words. If they also want the schedule changed, that part is `personal_ai_schedule`.

**New todo / assignment** ("I have to finish the CSC303 assignment by Friday"): `todo_add` with title, estimate_minutes, deadline, priority, kind (`study` for studying). A deadline marker appears. Ask when the owner wants to do it; offer to redraft (`generate`). When you estimate, call `pace` first and use the ratio of that course or category (e.g. 60 min × 1.3 = 80 min); say so ("STA301 usually takes 1.3 times the plan, so I set 80 minutes").

**Progress** ("I did an hour of the algorithms assignment", "I finished the report"): `todo_list`, then `todo_progress` (minutes and/or `done=true`). Minutes never finish a todo by themselves: only `done=true` does. When the display says "estimate used up", ask whether it is finished. Unfinished work is planned again. If the minutes belong to a planned block or event, use `report` instead (it adds the minutes to the todo too). When a todo is done or archived, its drafted blocks from now on leave the plan by themselves; tell the owner which ones (`blocks dropped from drafts` in the display). Blocks already in the calendar go when that day is confirmed again.

**Overdue todos** (`[overdue]` in `day`/`week`): open todos whose deadline has passed are no longer planned by themselves. Ask the owner once, per todo: finished (`todo_progress done=true`), a new deadline (`todo_update deadline`, needs their OK), or drop it (`todo_update status archived`, needs their OK). Never pick one yourself.

**Redrafting today** ("plan today again"): `generate` with today's date plans only from now on; blocks that already started stay.

**Preferences** ("nothing before 8 am", "at most 6 hours a day"): `settings_update`; tell the owner what changed.

**Calendar not connected / permissions changed**: `calendar_connect`; the link goes to Discord and must be opened in a browser on the home PC.

**A message at a time** ("message me when I get home", "tell me at 9"): `remind_at` (date, `time` the owner gave or `anchor` arrive_home / leave_home / after / before / now + `anchor_event`, `anchor_offset`; `text` = the owner's words).

**Upcoming exams and deadlines**: `agenda`, answer from the whole list.

## Pitfalls

- `needs_confirmation`: show the change, ask, end your turn; after the owner's answer call again with the same arguments and `confirmed_by_user=true`.
- `use_schedule`: that action is done with `personal_ai_schedule`.
- Never write 🧾 lines and never say something changed without a successful call in this turn.
- `rate_limited`: too many changes in a minute; wait.
