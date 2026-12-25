# planner

Manages todos and the plan of each day. Everything goes into one Google calendar that the planner created itself, **Kelly**: fixed events (classes, appointments, routines, birthdays), confirmed plan blocks and deadline markers. The user looks at this calendar only; older calendars are read once for importing. The Kelly calendar is the original, so when the user moves or deletes a plan event there, the planner follows. It works with fixed code and without a language model, and Hermes (Kelly) uses it only through the broker with a fixed tool (`personal_ai_planner`).

## Categories and colours

Every event has one category, and the planner sets the Google colour for it (`CATEGORY_COLOR` in `src/google.ts`, the only place where it is defined).

| Category | Meaning | Colour |
|---|---|---|
| class | classes, lectures, fixed school events | blue (Blueberry) |
| study | study and assignment time (plan blocks) | teal (Peacock) |
| task | time for any other todo (plan blocks) | yellow (Banana) |
| deadline | deadline marker (all day, made from a todo) | red (Tomato) |
| routine | exercise, meals and other routines | green (Sage) |
| personal | appointments and personal events | purple (Grape) |
| birthday | birthdays and anniversaries | pink (Flamingo) |

Discord messages have dots in the same colours (🔵🩵🟡🔴🟢🟣🩷).

## Google permissions (as few as possible)

- `calendar.app.created`: writing only to calendars the planner created (Kelly). It cannot change or delete an existing calendar.
- `calendar.calendarlist.readonly`, `calendar.events.readonly`: reading the list of existing calendars and their events (for the first import).

## Existing calendars are reference only

Older calendars often hold events that no longer match reality or have the wrong category, so they are not copied into the Kelly calendar.

- `reference_sync`: stores the events of the chosen calendars (one year back to one year ahead by default) unchanged in `reference_events` in the planner's database. Running it again updates them without duplicates. It writes nothing to the Kelly calendar.
- `reference_search`: searches by calendar, words in the title, date and repetition, as background for a proposal.

## Proposals

Fixed events (classes, routines, appointments) are built again from proposals that Kelly makes and the user picks from and edits.

1. `proposal_create`: a named proposal (A, B, ...) with its items. Each item goes through the same checks as event_add, and items that overlap get a note.
2. `proposal_edit`: change items (`update_items`), remove them (`remove_items`) or add some (`add_items`).
3. `proposal_apply` (needs the user's OK): writes only the chosen items to the Kelly calendar. A written item is marked ✅ and can no longer be changed in the proposal (use event_update from then on).
4. `proposal_discard`: throws away a proposal that was not chosen.

### Checking a proposal (`src/checks.ts`)

Whenever a proposal is made, shown or changed, code checks the items that are not in the calendar yet and returns `warnings`. Kelly fixes them or tells the user why they stay. Typical mistakes of a plan written by a small model are studying after the exam, wrong travel times and forgotten deadlines.

| Check | Setting |
|---|---|
| overlaps with sleep | `sleepStart`, `sleepEnd` (23:00–06:00 by default) |
| an event away from home ends after the last bus | `lastBus` {weekday, saturday, sunday}, `homePlace`, `places` |
| the place changes and there is not enough travel time | `places` [{name, match[]}], `travel` [{from, to, minutes}] (a pair that is not in the table is not checked) |
| overlaps with an event that must be kept (exam, required class), or with an existing event that is not a class | `protectedEvents` (words in the title, by default exam, test, midterm). A class that is not protected is ignored (one that is not attended) |
| a todo is due in this period but missing from the proposal | deadlines of open todos |

### Proposals from Learning

With a key of its own, Learning can only read the busy times of a period and the study time already placed, and store blocks for assignments and reviews as a proposal. Kelly shows it in the usual list of proposals. Approving the chosen blocks creates the todos and the connected calendar events. Blocks of the same study item share one todo, and the deadline of an existing todo stays when a new proposal is applied.

Mount Learning's `learning-planner.key` read-only in the planner and set `PLANNER_LEARNING_KEY_FILE` to its path. The key allows `GET /learning/availability` and `POST /learning/proposals`, nothing else.

## Repeating events

`repeat` (daily, weekdays, weekly, biweekly, monthly, yearly) can be combined with `interval` (every N), `repeatDays` (weekdays), `monthlyBy` (date: the same date / weekday: such as the second Tuesday, or "the last Tuesday" in the last week), and `until` (end date) or `count` (number of times). Code writes the RRULE; the language model only picks from these options.

## What it does and when

| When | What |
|---|---|
| Mon–Sat at `draftAt` (default: 30 minutes before `sleepStart`, 22:30) | makes the draft for tomorrow and posts it to Discord (a confirmed day stays as it is) |
| Sun at `draftAt` | posts the drafts for Monday to Sunday of next week |
| `sleepEnd` (06:00 by default) | posts today's plan with a mention (makes a draft when there is none). The last line states the real reminder settings |
| 15 minutes before an event (5 minutes for events of 60 minutes or less) | a Discord reminder, for every timed event in the Kelly calendar (with `remindScope: planner` only for plan blocks). `shortEventMinutes` sets what is short (0 turns it off), `shortRemindMinutes` when its reminder comes |
| always | an all-day event "Due (by this day): …" for every todo with a deadline is created, changed and deleted with it (something to finish by that day, not an event of that day) |

- After downtime, a job missed on the same evening (`draftAt` to midnight) or morning (up to 4 hours after `sleepEnd`) is caught up. Job keys (`proposal:<date of the evening>`, `morning:<date>`) make sure that it never runs twice, even on a day when the time was changed.
- **No automatic draft on the day of a final exam**: on a day with an exam event (the same rule as for exam markers: `class` or `task`, not study or travel) whose title has a word of `noDraftExamWords` (`final` by default), the evening, weekly and morning drafts make no blocks, and automatic blocks that are not in the calendar are taken out of the draft (`change_log` has a `skip` with these blocks). When tomorrow is such a day there is no evening message either. The morning message shows only that day's calendar. Asking Kelly for a plan (`generate`) works on that day too. `[]` turns this off.
- **Fewer reminders**: events whose title has a word of `quietEvents` (lunch, dinner, breakfast, snack, break, shower, wake up) get none. A reminder also lists the next events that start within `bundleMinutes` (30 by default, up to 5 events) as "Then …", and those get no reminder of their own. 0 turns this off. The record of sent reminders (`reminders`) is never deleted.

## How a draft is made (`src/schedule.ts`)

- A day goes from `dayStart` to `dayEnd` (07:00 to 22:30). Calendar events and blocks that stay are kept free, with a break before and after (`breakMinutes`, 10 by default).
- Work with a deadline is spread evenly over the days that are left, and on the day of the deadline all that is left is placed. What does not fit is reported.
- **An open todo past its deadline is not placed again.** It appears under `overdue` in the day view, and Kelly asks whether it is finished, has a new deadline or is given up.
- **Planning today again changes only the time from now on.** Blocks that have started stay as a record, and new blocks start after the current time (rounded up to 5 minutes). Time that has passed does not count as done.
- **When a todo is finished (done) or archived**, its automatic blocks (origin auto) from now on leave the draft. Blocks already in the calendar are deleted when that day is confirmed again (as with block_remove). Blocks the user placed or moved (manual) stay. The job that runs every minute does the same, so a todo closed in another way is covered too. `change_log` records each block with the reason (`todo done` or `todo archived`).
- Work without a deadline gets at most `undatedDailyMinutes` a day (2 hours by default). The daily total is at most `maxFocusMinutes` (8 hours), one block at most `maxBlockMinutes` (90 minutes).
- **No block is shorter than `minBlockMinutes`** (25 minutes by default). A todo with less work left is not placed and is recorded as `tooSmall` in the `generate` entry of `change_log` (its deadline marker stays). When splitting would leave a small rest, the block before it becomes shorter so that the last one has the minimum length.
- **Blocks are spread out**: the largest gap is filled first (the earlier one when equal), and the time left over is shared out in front of the blocks (at most 60 minutes each, in steps of 5). The same input gives the same draft.
- Blocks the user changed (manual) stay when a day is planned again.
- A block of a past day does not count as finished. Only when the user tells Kelly that it is done (`todo_progress`) is it left out of the next plan.
- `todo_progress` closes a todo only with `done=true`. When the estimate is used up it stays open, and Kelly sees "estimate used up - ask if it is finished".

## Real times and the user's pace

After an event the user says when it really ended, what was late and how much was done. These records are kept, and planning follows the pace they show.

- `POST /reports`: for a block (`blockId`), an event of the Kelly calendar (`eventId`) or something unplanned (`title` + `date`): `status` (done | partial | skipped | late), `actualStart`, `actualEnd`, `minutes`, `percent` (how much was done), `note` (the reason the user gave). The planned times, minutes, category and course code (such as STA301 in the title) are stored with it. A future date is refused.
- The `reports` table is **never changed**. A correction is a new row with `corrects` (the id of the corrected report). For a block of a todo, the progress of the todo grows by these minutes (only by the difference for a correction). It is not marked as finished.
- Without minutes: computed from the real start and end; with an end only, from the planned start; for done, the planned minutes; for skipped, 0.
- `GET /pace?days=28`: from the reports of the period, the ratio of real to planned time per course and category (`ratio`; partly done work is compared with `percent` of the plan), how many minutes late events ended on average (`endDelayMinutes`), and the number per status. Of corrected reports only the last one counts.
- In the day view, blocks and events have their last report under `reported`, which Kelly shows next to the item.

## Coming exams and deadlines (`GET /agenda?days=30`)

Returns by date the exam events of the Kelly calendar (the same rule as for exam markers), exam markers without an event, deadlines of open todos and overdue todos (up to 180 days). It answers questions such as "when is my first final" across all courses.

## Times computed by code (`GET /time/resolve`)

For "remind me when I get home", the time comes from that day's calendar and is computed by code ([src/anchors.ts](src/anchors.ts)), never guessed by a language model.

- `?date=&anchor=&event=&offset=`. `anchor`: `arrive_home` (the end of the travel event to home, else the start of the first event at home after one somewhere else), `leave_home` (the start of the first travel event away from home, else the end of the last event at home before one somewhere else), `after`/`before` (the end or start of the event whose title has the words of `event`; without them, the current or next event), `now` (today only). `offset` is in minutes (-720 to 720).
- Home is the setting `homePlace`, the match words of that entry in `places`, and "home" (as a whole word, so not "homework").
- No matching event is 404 `not_found`, several are 409 `ambiguous` (the message lists the events of that day). When the calendar cannot be read nothing is computed. It only reads.

## Messages at an exact time (`/alarms`)

"Send me a message at X" is not a calendar event.
- `POST /alarms` {date, time | anchor (+ anchorEvent, offset), text}: one Discord message at that time (notifier type `alarm`), never bundled and without quiet rules. A time in the past is `past_time`. When a waiting alarm has the same date, time and text, no new one is made (`duplicate: true`).
- Alarms are sent first in every job cycle (30 seconds). Alarms missed while the planner was down are sent when it is back, with `lateMinutes` when they are more than 2 minutes late. The notifier key is `alarm:<uuid>`, so sending again delivers it only once. When the notifier refuses it with 400 it is recorded as `failed` and not sent again; after a connection error the next cycle tries again.
- `GET /alarms?status=pending|all`, `POST /alarms/:id/cancel` {reason?}. Rows are never deleted (pending → sent | cancelled | failed). change_log: create / send / cancel / fail (entity `alarm`).

## Putting back what was deleted (`POST /changes/:id/restore`)

Takes the id of a `remove` entry in change_log (an event or a plan block) and puts it back as it was recorded (title, time, category, place, notes, repetition). With `dryRun: true` nothing is written, and the answer says what would come back and what it overlaps. An entry that was already restored is 409 `already_restored`, one that is not a removal is 400. The result is a `restore` entry (`detail.sourceChange` = the id of the original entry). An event comes back with a new Google id, and a single date of a repeating event as a one-time event. A block returns to that day's draft and reaches the calendar when the day is confirmed. For something removed by `replace`, the id is in `replaced[].changeId` of that result. Every row of `GET /changes` has an `id`.

## When reality changes (`src/reflow.ts`)

One call changes the item, and code moves what comes after it ("it takes 50 minutes from Northgate to Lakeside, fix today and the days after"). The entries of one call share a batch id (`change_log.detail.batch`).

- `POST /items/:id/update`: any id (calendar event, plan block, or the Google id of a block). `start`/`end`, `minutes` (new length), `extendMinutes`, `shiftMinutes`, `date` (moves it to another day and only reports overlaps there), `title`/`notes`/`location`/`category`, `reflow` (true by default), `dryRun`.
- `POST /reflow`: `itemId` with the same changes, or `date` + `at` (HH:MM) + `extendMinutes` ("everything from 15:00 is 20 minutes late").
- `POST /items/retime`: `words` (1 to 5 words of the title), `minutes` and/or `start`, `from`/`to` (today to 30 days ahead by default, at most 60 days). Items that have started and fixed items are skipped.
- `POST /travel`: `from`, `to` (in the user's words, matched with known places; an unknown name is 400 `unknown_place` with the list of known ones), `minutes`, `apply` (true also runs travel/apply below in the same batch).
- `POST /travel/apply`: sets travel events between two places (title "Travel A → B"; without an origin, the place before it) to the travel time and adjusts those days. `date`, `days` (30 by default), `bothDirections`.
- `POST /changes/undo`: without arguments Kelly's last change (the whole batch), or `changeId` or `batch`. A changed item gets its earlier values (skipped when it was changed again since), a created one is removed, a removed one restored, a setting gets its earlier value. Each step is an `undo` entry (`detail.sourceChange`) and works once.

Rules (`reflow.ts`): fixed items do not move (classes, exams, repeating events, events over midnight, words in `protectedEvents` and `fixedEvents`). Only flexible items after the changed one move later, as far as needed (they stop at the first gap), with their length unchanged; nothing moves earlier. When an exam or a protected event would now overlap, study and task blocks are shortened to end before it (at least `minBlockMinutes`) or go after it. Past `sleepStart`, study and task blocks are shortened to end there; anything else stays and is reported in `notFitted`. Items of today that are over stay (`kept`), and for a running one only the end moves. The changed item itself changes even when it is already over today, because the user is saying how long it really took. `warnings` in the result come from `checks.ts` (last bus, travel time, sleep). More than 200 changes in one call are 400 (choose a smaller range). A plan block that is in the calendar is also changed in Google at once, without another confirmation.

In `settings` from Kelly (`hermes`), `places` are **merged** by name and `travel` by pair of places (in either direction); a short list never replaces the whole table. An operator (`system`) replaces them. `fixedEvents` holds words of titles that reflow must not move ([] by default).

Notes (`notes`, the event's description) keep their line breaks (`\r\n` → `\n`, other control characters become spaces), up to 4000 characters. A title is one line.

## Placing one todo at a given time (`POST /todos/:id/schedule`)

For "put it in tomorrow at 2", `dryRun: true` shows the block and what it overlaps. After the user's OK, **only that block** is written to the Kelly calendar and connected to the todo (a manual block, which stays when the day is planned again). The rest of that day's draft does not change. Works for open todos only.

## No times in the past

`event_add`, `event_update` (when the time changes), `block_add`, `block_update` (when it moves) and placing a todo refuse a past date or a time that has passed (with 15 minutes of tolerance) as `past_time`. `allowPast: true` is for recording something past on purpose. A repeating event is refused only when the whole series is over, so a course that started earlier in the term is fine.

## Records

- The log goes to stdout and is appended to `/var/lib/planner/logs/planner-YYYY-MM-DD.jsonl` (UTC date) in the volume `planner-data`. It is never deleted or rewritten. `PLANNER_LOG_DIR` sets the place (`off`: stdout only).
- Failures are in `change_log` as `action: fail` (step, error code, status, short message, no secrets): writing events (`event_add`, `event_update`, `event_remove`, `proposal_apply`, `todo_schedule`), confirming a plan (`confirm`: what was written and what was not), jobs (`job`: the same error once every 10 minutes, `recover` when it works again), messages the notifier refused (`notify`).
- When Google fails during a confirmation, `calendar_partial` (502) says which day, what was written and what was not. Confirming the same dates again continues from there.

## More settings

| Setting | Default | Meaning |
|---|---|---|
| `noDraftExamWords` | `["final"]` | no automatic draft on a day with an exam event that has one of these words in its title (`[]` turns it off) |
| `quietEvents` | Lunch, Dinner, Breakfast, Snack, Break, Shower, Wake up | no reminder for events with one of these words in the title |
| `bundleMinutes` | 30 | a reminder also lists the next events that start within this many minutes (0 turns it off, at most 180) |
| `draftAt` | `null` (= 30 minutes before `sleepStart`; 23:00 when that is outside 18:00–23:55) | time of the evening draft (18:00–23:55) |

The morning message comes at `sleepEnd` (06:00 when that is outside 03:00–11:59).

## Confirmation

- Confirming a plan (writing to the calendar), changing or deleting fixed events, importing, changing a deadline and deleting a todo need the user's explicit OK. Without `confirmed_by_user=true` the plugin does not send the call.
- Other changes (adding a todo, estimate, priority, progress, settings) apply at once, and the user is told.
- Every change is in `change_log` with who (hermes / system / calendar), what, and the values before and after (`changes`). A deleted event keeps its title, time, place, notes, repetition and the reason, so that it can be put back.
- How the plugin decides whether the user agreed is described in the [Hermes integration](../hermes-integration/README.md) (`guard.py`): the user's own words in this message are the agreement; otherwise a preview from an **earlier turn** is needed, and one preview works once.

## Overlaps and replacing

- `POST /events` and `POST /events/:id/update` accept `dryRun: true`: nothing is written, and the answer lists the events and plan blocks already at that time (`overlaps`).
- Kelly's tool always calls `dryRun` before it adds or moves a timed event. When something overlaps, it writes nothing and asks the user with the list. `block_add` is checked in the same way.
- For a repeating event **every date** within 120 days is checked (or up to `until` or `count`), and each overlap has its `date`.
- `POST /blocks/:id/update` also returns `overlaps` for the new time and accepts `dryRun`. Kelly's tool asks first when something overlaps.
- Moving only the start of an event that crosses midnight keeps its length and moves the end to the next day.
- Overlap warnings inside a proposal also compare one-time items (dates) with repeating ones (weekdays).
- After writing, `replace: true` deletes **only plan blocks and one-time events** among the overlaps. Classes, exams and quizzes, travel and repeating events stay and are reported as still overlapping. What was deleted is returned as `replaced`, with the reason ("replaced by event …") in the record.

## Exam markers

- Every exam or quiz event in the Kelly calendar (category `class` or `task`, with Final Exam, Midterm, Test N, Quiz and similar in the title) gets an all-day event such as **"Exam (this day): STA301 final 17:00–20:00"**. Study and travel events ("solve past tests", "leave 1 hour before the exam") are left out.
- When an all-day event with the same title exists on that day already, it is adopted instead of making a new one.
- The marker moves with the exam and is deleted with it. Markers of past exams stay. A marker cannot be edited directly (change the exam event); it is recorded in `exam_markers` and in `change_log` (`exam_marker`). The next 120 days are checked in every cycle.

## Structure and security

- API: 8091, no host port. Only a caller with `X-Planner-Key` (hermes-broker) is accepted.
- Return address of the Google login: only `127.0.0.1:8720/oauth/callback` is open on the host. It accepts only a state (PKCE) that the planner issued within the last 15 minutes.
- Networks: `planner-internal` (broker only), `notify-internal` (notifier), `planner-egress` (Google). It cannot reach the Controller.
- The Google token exists only in SQLite in the volume `planner-data` and never in an API response or a log.
- Google's own pop-up reminders are off for events the planner writes, so they do not double the Discord reminders.

## Setup

```powershell
node services\planner\scripts\init-secrets.mjs
# secrets\google-oauth-client.json: the OAuth client JSON of a "Desktop app" from Google Cloud
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild notifier
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild planner
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 restart hermes
```

To connect the calendar, tell Kelly "connect my calendar"; a link arrives in Discord. Open it in a browser **on this PC**, because the login returns to 127.0.0.1.

## Tests

```powershell
cd services\planner; npm ci; npm run build; npm test
```

The tests also run in the Docker build; when one fails there is no image.
