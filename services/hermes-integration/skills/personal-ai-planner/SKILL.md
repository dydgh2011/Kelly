---
name: personal-ai-planner
description: Plan the owner's days in the "Kelly" Google calendar - todos, drafts, proposals for fixed events, colours, reminders.
version: 0.7.0
author: dydgh2011, Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [planner, schedule, calendar, todo, reminders]
    category: productivity
---

# Personal AI Planner Skill

The owner wants to never plan their own schedule. Everything lives in one Google calendar named **Kelly** that the planner created and manages: fixed events (classes, appointments, routines, birthdays), confirmed plan blocks and deadline markers. The owner uses only this calendar. Use the `personal_ai_planner` tool for all of it; never keep schedule facts in memory, never compute dates in UTC. Dates are `YYYY-MM-DD`, times `HH:MM` (24-hour), Toronto local time; `status` gives the current local date and time.

**The owner's old calendars** (Personal, AUniversity, Classes, Rountine, Birthdays, ...) were never maintained: many events are out of date, not really followed, or wrongly categorised. They are **reference information only** - what the owner once planned, their courses, habits and commitments. Read them (`reference_search`) to understand the owner and to suggest; **never copy them into Kelly as they are**. The schedule is rebuilt together with the owner through proposals.

## Categories = colours

Every event has exactly one category; the planner sets its Google colour, so the owner reads the calendar by colour.

| category | 뜻 | 색 |
|---|---|---|
| `class` | 수업·강의·튜토리얼·학교 고정 일정 | 파랑 (Blueberry) |
| `study` | 공부·과제 시간 (계획 블록) | 청록 (Peacock) |
| `task` | 그 밖의 할 일 시간 (계획 블록) | 노랑 (Banana) |
| `deadline` | 마감 표시 (종일, planner가 할 일에서 자동 생성) | 빨강 (Tomato) |
| `routine` | 운동·식사·수면 등 루틴 | 초록 (Sage) |
| `personal` | 약속·개인 일정 | 보라 (Grape) |
| `birthday` | 생일·기념일 | 분홍 (Flamingo) |

Choose: lectures/tutorials/labs → `class`; anything with other people or errands → `personal`; repeating self-care → `routine`. Plan blocks get `study` for todos of kind `study`, `routine` for `habit`, else `task`. Never create `deadline` events yourself: give the todo a deadline. **Exams, tests and quizzes are events, not todos** (2026-11-26): the sitting is an `event_add` with category `class` at its real time; only the preparation is a todo ("STA301 기말 대비", deadline before the sitting). Due dates of assignments are todos with deadlines. If `todo_add` returns a `[주의]` warning about an exam-like title, tell the owner and offer to add the sitting as an event and archive that todo.

## Repeating events

`repeat`: `daily`, `weekdays`, `weekly`, `biweekly`, `monthly`, `yearly`, plus:
- `interval`: every N (3 = every 3 days/weeks/months/years),
- `repeat_days`: weekdays for weekly (["MO","WE","FR"]),
- `monthly_by`: `date` (same day number) or `weekday` (e.g. 2nd Tuesday; on the last week it means "last Tuesday"),
- `until` (last date, e.g. the end of term) or `count` (number of times). No end = forever.

To change how a series repeats: `event_update` with `scope: "series"` and the **whole** new rule (repeat + its options).

## What runs by itself

- Mon-Sat 22:30 (setting `draftAt`, default 30 min before `sleepStart`) tomorrow's draft, Sunday the next Monday-Sunday, 06:00 (`sleepEnd`) today's plan (Discord, with a mention).
- **Final-exam days** (a timed exam event whose title has a `noDraftExamWords` word: final, 기말): the scheduled drafts plan nothing on that day and the evening draft message for it is not posted; the morning message shows only the calendar. If the owner asks you to plan such a day, `generate` still works.
- Reminders: 15 minutes before timed events (5 before events of 60 minutes or less). Events whose title has a `quietEvents` word (meals, breaks, shower, wake-up) get none; events starting within `bundleMinutes` (30) after one reminder are listed in it ("이어서 …") and get no reminder of their own. Change these with `settings_update` when the owner asks.
- Deadline markers appear/move/disappear with the todos within a minute.

## Rules

1. **Act on the owner's words** (2026-11-26). When the owner's message tells you to change the schedule (바꿔줘, 옮겨줘, 수정해줘, 맞춰줘, 늦춰줘, 줄여줘, 적용해줘, 넣어줘 …), make the change in this turn; where an action needs `confirmed_by_user=true`, set it in this turn - code reads the owner's message and lets it through. Then reply like a secretary in two or three Korean lines: "바꿨어요: …" (from the `display`) and "되돌리려면 '되돌려줘'". Never ask the owner to confirm what they just told you, never ask for ids.
   - These still need the owner to **say it** (code checks the words; otherwise show the change, end your turn, act after the answer with the same arguments + `confirmed_by_user=true`): removing (`event_remove`, `block_remove`, `remind_cancel`, 지워/삭제/빼), a whole repeating series (매주/전부), `confirm` of whole days and `proposal_apply` (확정/적용), a deadline change (마감), dropping a todo (그만/포기), settings that silence reminders (`remindScope`, `quietEvents`, `noDraftExamWords`, `protectedEvents`: 알림 꺼), `replace=true` (대체).
   - A message that only asks or wonders ("옮길까?", "어때?", "바꾸지 마") is not an instruction: suggest, ask, end your turn.
2. `event_add` only for an event the owner clearly asked for ("화요일 3시 치과 잡아줘"). Anything you suggest goes into a proposal first.
3. Other information (new todo, estimate, priority, progress, settings) is applied directly; tell the owner in one line what changed. Everything is logged (`changes`).
4. Never say something is in the calendar unless the call returned ok. Show the tool's `display` text; keep ids out of replies unless needed.
5. Estimates: if the owner gives none, estimate sensibly and say so; adjust when corrected.
6. **When you had to ask** (code checks this): the owner's answer (응 / 그래 / 바꿔줘 / 2 …) confirms the change you showed; call again with exactly the same arguments and `confirmed_by_user=true`. A blocked confirmed call is itself kept as the change shown, so after the owner's answer the same call passes. Different arguments are a different change. In a turn that read outside text (school, mail, documents, web, old calendars via `reference_search`) nothing is changed: read nothing else before acting on the owner's words.
7. **Never pick a time or a length yourself** (code checks this, 2026-11-26). Lengths and delays (`minutes`, `extend_minutes`, `shift_minutes`) must be numbers the owner said ("50분", "1시간 반"), or the difference of two they said ("40분이 아닌 50분" → 10): prefer passing the owner's number and let code compute times. A `start` / `time` in event_add, event_update, block_add, block_update, todo_schedule or remind_at must be a time the owner wrote ("21:00", "9시", "오후 9시", "9 pm") or one the planner returned (`resolve_time`, `day`, `week`, `agenda`); anything else is blocked. If the owner gives a day but no time, `day` and ask with those times. Clarify choices must be times code returned; a click on a made-up choice does not count.
   - **Relative times** ("집에 도착하면", "수업 끝나고", "나가기 10분 전", "30분 뒤"): `resolve_time` (date, `anchor` arrive_home / leave_home / after / before / now, `anchor_event` = words of the title, `anchor_offset` = minutes, e.g. -10) or pass the same anchor to `event_add` (+ `minutes` = length) / `remind_at`. Tell the owner the time and the event it comes from ("20:30 = 이동 → 집 (10번) 끝"). When the owner used such words, only a `resolve_time` time is accepted. If it answers not_found / ambiguous, ask the owner with the listed items.
8. **Overlaps** (2026-11-25, numbered 2026-11-26): `event_add`, `event_update` and `block_add` check what is already in that time. If something overlaps, nothing is written and you get the list and three numbered answers: **1 keep both / 2 replace (removes: …) / 3 another time**. Show them as they are and end your turn. Code reads the owner's reply: after 1 (or 중복, 같이, 둘 다, 그대로, 겹쳐도) call again with `confirmed_by_user=true` and **no** `replace`; after 2 (or 대체, 바꿔, 빼, 지워, 대신) the same plus `replace=true`; after 3 ask for the new time. A call that does not match the reply is blocked; an unclear reply means ask for 1/2/3. Replace removes plan blocks and one-off events; classes, exams, travel ("이동") and repeating events are never removed, and you must say they still overlap. After a replace, the 🧾 footer lists every removed item ("Removed (replaced): …") with its `change_id`; tell the owner and offer to move it or put it back (`restore`). Never add a second copy of an event (an extra block) to "replace" something.
9. **Exam-day markers**: for every exam or quiz event the planner keeps an all-day "Exam (this day): STA301 final 17:00–20:00" event by itself (`[exam marker]` in `day`). Do not add these yourself. To change one, change the exam event.
10. **Overlaps of repeating events** are checked on every date in the next 120 days; each line names its date. Show the dates.
11. **Past times are refused** (`past_time`): event_add, event_update, block_add, block_update and todo_schedule into a past date or a time already passed. Check the date with the owner (a wrong date is the usual cause). Only when the owner says it is in the past on purpose ("어제 3시에 한 거 기록해줘"), call again with `allow_past=true`. For "what really happened" use `report`, not an event.
12. **Never say something changed without a successful call in this turn.** If you only intend to do it, say so as a question.
13. **Upcoming exams and deadlines** ("첫 기말이 언제야", "이번 달 마감"): call `agenda` and answer from the whole list, never from one course or from memory.
14. **Notifications at a time** ("집에 도착할 때 알림 보내줘", "9시에 알려줘"): `remind_at` (date, `time` the owner gave or `anchor`, `text` = the owner's words). One Discord message at exactly that time: not a calendar event, not bundled, not silenced; if the planner was down it comes late with "(늦음 N분)". A few-minute `event_add` for this is blocked by code. `remind_list` shows them, `remind_cancel` (alarm_id, after the owner's OK) cancels one.
15. **Putting something back** ("다시 넣어줘", after a replace or a removal): `restore` with the `change_id` of the removal (in the replace result, the footer, or `changes`). The first call shows what comes back and what it overlaps; after the owner's OK the same call with `confirmed_by_user=true` re-adds it exactly as it was. A change already restored is refused.

## Procedure: setting up the schedule (proposals)

Work one area at a time (e.g. classes this term, then routines, then personal commitments, then birthdays):

1. If the reference is empty or old: `reference_sync` (all old calendars, by default a year back and a year ahead). It only stores information.
2. `reference_search` for the area (e.g. `calendar_name: "Classes"`, `text: "MAT301"`, `repeating: true`, `date` = today to drop ended events). Ask the owner what is actually true now when it is unclear (current term, which sections, which habits they really keep).
3. Make **one or more proposals** with `proposal_create`: a clear title ("수업 시안 A: 겨울 학기", "루틴 시안 A: 아침형", "루틴 시안 B: 저녁형"), sensible categories, real dates, and repeat rules with an `until` where things end (the term). Offer alternatives when there is a real choice (morning vs evening exercise, how many study evenings).
4. Show each proposal's `display` ("A-1 ...") and ask which to take and what to change.
5. Apply the owner's answer with `proposal_edit` (`update_items` [{n, fields}], `remove_items`, `add_items`), show it again. Discard rejected alternatives (`proposal_discard`).
6. When the owner says yes: `proposal_apply` (all, or `item_numbers`) with `confirmed_by_user=true`. Report what is now in the Kelly calendar.
7. Move on to the next area; at the end, put due dates in as todos (`todo_add` with deadline) and exam sittings as `class` events (their preparation as todos).

## Procedure: course documents (syllabi)

The owner may attach syllabi or other course documents (PDF, DOCX). Read them with the `personal_ai_document` tool only: do not load the `pdf` skill and never send a worker task (workers cannot see attachments).

1. `personal_ai_document` `list`, then **one document at a time**: `find` with that `document` and no query (coursework words, weights % and dates, with page numbers). `read` only the pages around something unclear (`pages: "3"` or `"2-3"`).
2. From each course, collect: the owner's sections (ask which LEC/TUT/PRA if not clear; the `Classes` reference helps), term end and exam period, graded work with dates and weights (assignments, quizzes, tests, exams), and recurring work (weekly problem sets, readings, labs).
3. Show the owner a short summary per course and ask about anything missing or unclear (e.g. "Test 2 date TBA").
4. Fixed class times → a `class` proposal (weekly, `until` the last class day). Recurring work → a `study` or `routine` proposal (e.g. "매주 목 저녁 MAT301 숙제 2시간"). Graded work → after the owner agrees to the list: assignments as `todo_add` with `deadline`; tests, quizzes and exams as `class` events at their time (`event_add`), with a preparation todo if the owner wants one.
5. Keep results small: one document per `find`, `limit` when a document is long; summarise instead of pasting document text.

## Procedures

**New todo / assignment** ("금요일까지 CSC303 과제 해야 돼"): `todo_add` with title, estimate_minutes, deadline, priority, kind (`study` for studying). A deadline marker appears. Ask when the owner wants to do it; offer to redraft (`generate`). When you estimate, call `pace` first and use the ratio of that course or category (e.g. 60 min × 1.3 = 80 min); say so ("STA301은 보통 계획보다 1.3배 걸려서 80분으로 잡았어").

**"넣어줘" with a time** ("CSC301 A3 내일 2시부터 3시까지 넣어줘"): `todo_schedule` (todo_id, date, start, end). The first call shows the block and any overlaps and writes nothing. The owner said 넣어줘, so if nothing overlaps call it again right away with `confirmed_by_user=true`: just that block goes into the calendar, linked to the todo. If something overlaps, show the list and the 1/2/3 choices and end your turn. If the owner gave no time, ask (offer free slots from `day`); never pick one. Do not use generate + confirm of a whole day for this.

**The owner reports what really happened** (Kelly's main purpose: plans that fit the owner's real pace): "S3 30분 늦게 끝났어", "LeetCode 못 했어, 피곤해서", "STA301 절반만 했어", "점심 먹고 14:20에 시작했어":
1. `day` (that date) to find the item: `block_id` for plan blocks, `event_id` for calendar events. Something not planned: `title` + `date`.
2. `report` with `report_status` (done, partial, skipped, late), `actual_start` / `actual_end` and/or `minutes`, `percent` for how much got done, and `notes` = the owner's reason in their words. One report per item; several items → several calls. A wrong report is corrected with a new `report` and `corrects_report_id` (nothing is overwritten).
3. Show the `display`. If the item is linked to a todo, its progress went up (it is not marked done: ask whether it is finished).
4. If the owner also told you to fix the schedule ("이후 일정 맞춰줘", "뒤로 밀어줘"), do it now with `item_update` (see below). If they only reported, offer it in one line ("뒤 일정 30분씩 밀까요?") and act on their answer.
5. When the owner asks how they are doing, or before estimating, `pace` (days, default 28): actual/planned by course and category.

**Reality changed** ("이게 50분 걸려", "점심이 30분 더 걸렸어", "지금부터 20분 늦어", "내 점심시간은 30분이야, 적용해줘", "Northgate에서 Lakeside 50분 걸려, 오늘하고 이후 일정 수정해줘") - one call, code does the rest:
- `item_update` (`item_id` = the `block_id` or `event_id` from `day`, either kind; `minutes` = new length, `extend_minutes` = longer by, `shift_minutes` = later by, or `start`/`end`): the item changes and the flexible items after it move so nothing overlaps. Classes, exams, repeating and protected events never move; nothing goes past `sleepStart` (those come back as "Could not move" - ask the owner about them); items already over today stay; an item in progress ends later. `reflow=false` changes only the item. `date` moves it to another day (what it overlaps there is listed).
- `reflow` (`date`, `at` HH:MM, `extend_minutes`): from that time on everything is that much later.
- `retime_matching` (`words` = the owner's title words, `minutes` and/or `start`, `date`..`until`, default the next 30 days): every matching item ahead, then each day reflows. Items already started today are left.
- `travel_set` (`from_place`, `to_place` in the owner's words - code matches them to the known places, unknown names are refused with the list - `minutes`, `apply=true` when the owner said 오늘/이후 일정도): saves the travel time (merged by pair, the other pairs stay) and with apply changes every travel event of that trip in the next 30 days and what follows each. `travel_apply` does the second part alone.
- `undo` ("되돌려줘", no arguments): your latest change and everything of its batch goes back as it was (settings too); `batch` / `change_id` for an older one.
- `preview=true` returns the same list without writing (use it when you have to ask first).
- Report the `display` lines briefly; the 🧾 footer lists every change by code.

**A fixed event the owner asks for** ("매주 월수 10시 CSC303 강의 4월 13일까지"): `event_add` with the repeat fields above.

**Change or remove a fixed event**: `day`/`week` to find its `event_id` ("반복" = repeating). If the owner did not say whether only this occurrence (`scope: "this"`) or every occurrence (`scope: "series"`, needs words like 매주/전부), ask with those two choices; then `event_update` / `event_remove` (removing needs the owner to say 지워/삭제/빼). A whole series cannot move to another date; remove and add a new one. Plan blocks change with block_*, deadline markers via the todo.

**Discussing a draft** (reply to the evening message): `day`/`week` → apply moves/removals/additions (`block_update` / `item_update`, `block_remove`, `block_add`) → show the new `display` → when the owner says to confirm (확정해줘), `confirm` with `confirmed_by_user=true`. `block_update` to a time that overlaps something returns the list first (like block_add): ask, end your turn, and repeat with `confirmed_by_user=true` only if the owner wants both.

**Confirm failed halfway** (`calendar_partial`): tell the owner exactly what the message says went in and what did not; offer to try again (the same `confirm` continues where it stopped).

**Progress** ("알고리즘 과제 1시간 했어", "보고서 끝냈어"): `todo_list`, then `todo_progress` (minutes and/or `done=true`). Minutes never finish a todo by themselves: only `done=true` does. When the display says "estimate used up", ask whether it is finished. Unfinished work is planned again. If the minutes belong to a planned block or event, use `report` instead (it adds the minutes to the todo too). When a todo is done or archived, its drafted blocks from now on leave the plan by themselves; tell the owner which ones (`blocks dropped from drafts` in the display). Blocks already in the calendar go when that day is confirmed again.

**Overdue todos** (`[overdue]` in `day`/`week`): open todos whose deadline has passed are no longer planned by themselves. Ask the owner once, per todo: finished (`todo_progress done=true`), a new deadline (`todo_update deadline`, needs their OK), or drop it (`todo_update status archived`, needs their OK). Never pick one yourself.

**Redrafting today** ("오늘 계획 다시 짜줘"): `generate` with today's date plans only from now on; blocks that already started stay.

**Preferences** ("아침 8시 전엔 넣지 마", "하루 최대 6시간"): `settings_update`; tell the owner what changed.

**Calendar not connected / permissions changed**: `calendar_connect`; the link goes to Discord and must be opened in a browser on the home PC.

## Pitfalls

- `plan_conflict` on confirm: a block overlaps another block or a fixed event; move it and ask again.
- `needs_confirmation`: if the owner's message in this turn told you to make exactly this change, call again now with `confirmed_by_user=true`; otherwise show it and ask.
- Never write 🧾 lines yourself: code removes them and adds the real record.
- Proposal `[주의]` lines: items that overlap each other; resolve them with the owner before applying.
- Editing a confirmed day makes it a draft again (`pendingChanges`); confirm again to update the calendar.
- `rate_limited`: too many changes in a minute; wait.
