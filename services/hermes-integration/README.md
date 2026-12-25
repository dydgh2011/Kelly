# Hermes integration

Hermes (the managing AI, "Kelly") takes requests in plain English, hands coding tasks to the Claude and Codex workers and reports the results. It also manages the schedule and the knowledge store through fixed tools.
Hermes does not write code itself and **has no Controller credentials.**

```text
user (Discord / Telegram / hermes chat)
   │
Hermes (LLM) ── native tools such as personal_ai_task (plugin inside the Hermes process, no shell or files)
   │  HTTP, authenticated with X-Broker-Key (ai-internal network)
   ▼
hermes-broker ── holds the delegator token (compose secret, only in this container)
   │  passes on fixed routes only, checks input, limits new tasks, audit log (without the instruction text)
   ▼
NestJS Controller ── delegator role: registered active projects and its own tasks only
   ▲ pull
claude-worker / codex-worker
```

## Structure

```text
services/hermes-integration/
├── plugins/personal-ai-controller/      Hermes plugin (mounted read-only → /opt/data/plugins/personal-ai-controller)
│   ├── plugin.yaml
│   ├── __init__.py                      registers the tools and the pre_tool_call guard hook
│   ├── controller_client.py             client of the broker API (shared by the tool and the operator CLI, standard library only)
│   ├── planner_client.py                planner tool (through the broker)
│   ├── schedule_client.py               schedule tool (personal_ai_schedule, see below)
│   ├── schedule_words.py                reads dates, times and lengths in the user's words
│   ├── learning_client.py               learning queries and schedule proposals (through the broker)
│   ├── school_client.py                 school news and deadlines (through the broker)
│   ├── llm_client.py                    /ai-paid and /ai-usage (through the LLM gateway)
│   ├── document_client.py               reads attached documents (attachment folder only, no network)
│   ├── guard.py                         blocks ways around the Controller and access to credentials, blocks changes in a turn that read outside text, confirmation gate
│   ├── harness.py                       decides from the user's own words what a call may do
│   ├── turn_state.py                    which outside text was read and which changes really succeeded in this turn (memory)
│   ├── change_summary.py                code adds "what really changed" to the end of an answer
│   └── turn_log.py                      writes each turn to a file: message, tools, why something was blocked, changed values, answer (Dashboard /kelly)
├── plugins/personal-ai-knowledge/       memory provider: stores conversations and attachments, automatic recall, tool personal_ai_knowledge (services/knowledge)
├── image/Dockerfile                     official Hermes image + pypdf (personal_ai-hermes:local)
├── skills/personal-ai-controller/SKILL.md   procedures and report templates (mounted read-only, skills.external_dirs)
├── skills/personal-ai-planner/SKILL.md      schedule, proposals, syllabus
├── skills/personal-ai-knowledge/SKILL.md    what to store and find, and when
├── skills/personal-ai-learning/SKILL.md     learning queries and asking for the owner's approval
├── skills-v2/personal-ai-planner/SKILL.md   the planner skill for the schedule tool
├── hermes-config/SOUL.personal-ai.md    the role rules in SOUL.md (SOUL.schedule-v2.md with the schedule tool)
├── scripts/configure-hermes.mjs         applies and checks the settings in data/hermes (idempotent, with backups)
└── tests/                               Python tests of the tools and a Node.js test of the settings check
```

## Security

| Control | How | Enforced? |
|---|---|---|
| Credentials are separate | the delegator token is in the broker; Hermes has only the key for calling the broker | **yes** |
| Who may call the broker | everything except `GET /health` needs a valid `X-Broker-Key`. The broker does not start when its key file cannot be read | **yes** |
| Which API | the broker checks a fixed allow list and uses a separate credential for each service | **yes** |
| Which rights | the Controller checks the delegator role: active projects, allowed agents, its own tasks. It cannot register or change projects, use `/internal/*` or query GitHub | **yes** |
| Misuse | 5 new tasks a minute and 30 an hour (broker). An Idempotency-Key from a hash of the content prevents duplicates | **yes** |
| No coding or control of the system | the terminal, code execution, file, computer use and delegation toolsets are removed for Discord, Telegram, CLI and cron | **yes** (Hermes settings) |
| Instructions in outside text (prompt injection) | after reading school news, mail, attachments, web pages, originals or worker results, personal_ai_* changes are blocked in that turn and allowed again from the user's next message | inside the Hermes process (by the lists of tools and actions in `turn_state.py`) |
| Ways around | the `pre_tool_call` guard blocks, even if a tool were turned on again: running docker, claude or codex, installing CLIs, remote git operations, reading credential files, changing the integration's files, creating or replacing a skill with the same name, `delegate_task` | inside the Hermes process (patterns) |
| Changed code or skills | plugins and skills are mounted read-only from the repository | **yes** |
| Behaviour | SOUL.md, SKILL.md, tool descriptions, and `userReport` in the results (a report made only from the Controller's facts) | guidance, not a security boundary |

## Installation

In `D:\personal_ai`, for the first setup:

```powershell
# 1) delegator token for Hermes (once). If it may have leaked: rotate-hermes-token.mjs
node services\controller\scripts\add-hermes-token.mjs
# 2) key between Hermes and the broker
node services\hermes-broker\scripts\add-client-key.mjs
# 3) Hermes settings (external skills, built-in coding skills off, plugins on, fewer toolsets, SOUL rules)
node services\hermes-integration\scripts\configure-hermes.mjs
# 4) create the services again and check
.\scripts\stack.ps1 rebuild controller
.\scripts\stack.ps1 rebuild hermes-broker
.\scripts\stack.ps1 rebuild hermes
node services\hermes-integration\scripts\configure-hermes.mjs --check
```

After a change to plugin code only, restart Hermes with `.\scripts\stack.ps1 restart hermes`. Hermes reads Python modules at the start and skills in a new conversation.

To go back: the earlier value is kept as a comment above each `platform_toolsets` line in `config.yaml`, and the originals are in `data/hermes/backups/`.

## Checking the settings (read only)

`configure-hermes.mjs --check` checks the managed skills, the plugins, the tool lists of Discord, Telegram, CLI and cron, and the role section of SOUL. It returns exit code 1 when something needs attention.

The owner registers it in the Windows Task Scheduler. These commands run the check every day at 9:00 (local time of this PC) while logged in:

```powershell
Set-Location 'D:\personal_ai'
$hermesCheckPath = (Resolve-Path 'services/hermes-integration/scripts/configure-hermes.mjs').Path
$hermesCheckNode = (Get-Command node.exe -ErrorAction Stop).Source
$hermesCheckAction = New-ScheduledTaskAction -Execute $hermesCheckNode -Argument ('"{0}" --check' -f $hermesCheckPath) -WorkingDirectory (Get-Location).Path
$hermesCheckTrigger = New-ScheduledTaskTrigger -Daily -At ([datetime]::Today.AddHours(9))
$hermesCheckUser = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive
$hermesCheckSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'PersonalAI-HermesConfigCheck' -Action $hermesCheckAction -Trigger $hermesCheckTrigger -Principal $hermesCheckUser -Settings $hermesCheckSettings
Start-ScheduledTask -TaskName 'PersonalAI-HermesConfigCheck'
```

After it has run, look at the last result:

```powershell
Get-ScheduledTaskInfo -TaskName 'PersonalAI-HermesConfigCheck' | Select-Object LastRunTime, LastTaskResult, NextRunTime
```

`LastTaskResult` 0 means that the check passed. For the details, run `node services/hermes-integration/scripts/configure-hermes.mjs --check` in the repository root.

## Tool `personal_ai_learning`

| Action | Arguments | Result |
|---|---|---|
| `query` | `resource=domains\|roadmaps\|roadmap\|status\|schedule`; `roadmap` needs `roadmap_id` | study information or schedule |
| `query` · `schedule` | `date` (optional), `period=day\|week` (optional) | assignments and reviews of a day or a week |
| `propose` | `date` (optional), `period=day\|week` (optional) | a planner proposal for the owner to check |

Without a date it uses today in Toronto and a one-day plan. Kelly tells the code and state of the proposal, and the owner approves events and todos in the planner's usual way. [Setting up the broker](../hermes-broker/README.md#learning-queries-and-schedule-proposals)

## Tool `personal_ai_task`

| action | Arguments | Result |
|---|---|---|
| `projects` | – | registered projects that can take tasks |
| `submit` | `agent`, `project_id`, `instruction`, `new?` | the registered task, `duplicate`, `userReport` |
| `status` / `result` / `wait` | `task_id` (`timeout_seconds`) | state / the `agent-worker/v1` report explained / waits until it is done (170 seconds at most) |
| `list` | `list_agent?`, `status?`, `limit?` | recent tasks made by Hermes |
| `cancel` | `task_id` | tells `stopped` from `cancel_requested` |
| `system_status` | – | whether the workers are online and their `state` (`ready` / `login_required` / `offline`), number of tasks, projects. For a logged-out worker `attention` says what to call |

- The instruction is passed on unchanged as a tool argument, without a shell or a file.
- `submit` looks at the registry first and refuses an unknown or inactive project or an agent that is not allowed with a clear message (the Controller checks it again).
- `userReport` is a report built only from the Controller's facts: task id, result, changed files, branch, commit, duration, path on the PC, and "no test results".

## Tool `personal_ai_worker_login`

Only for logging in the worker CLIs (the Claude Code and Codex subscriptions). It is a tool of its own with a clear name because a small model chose Hermes' own `manage_connections` when this was an action of `personal_ai_task`.

| action | Arguments | Result |
|---|---|---|
| `start` | `agent` | the worker starts a new login and the link goes to Discord. When a link is out already, `alreadyWaiting: true` with that session instead of an error |
| `code` | `agent`, `code` | passes the code from the Claude login on to the worker (Codex does not need one) |
| `status` | – | login state of both workers and open sessions |

## Tool `personal_ai_knowledge`: questions about courses

When asked how to prepare for an exam, a model tends to leave out scores, mistakes and numbers of exercises that are in the store. These parts work against that:

- `page` (code, read only) adds two fields to a course:
  - `linkedFacts`: facts of linked pages (up to 8) that contain the course's name or alias (up to 24)
  - `recordedMistakes`: from the course's facts and `linkedFacts`, those that record lost marks or mistakes (up to 12). A rule such as "10% off when late" is not one of them.
- `note` in the result of a course: answer with the score (total, %, per question), what each mistake was, the names of textbooks and the number of exercises per chapter, without shortening, and never name the fields to the user.
- System prompt (`__init__.py`): for a question about a course open its page first; the lines of the automatic recall (cut off at …) are not enough.
- `SOUL.personal-ai.md`: study questions are an exception from "answer briefly".

Rules alone still lost one or two items per answer, so two steps are done by code (`course_brief.py`):

1. **Adding the course record** (`prefetch`): when a message names a course or subject page (title or alias, ignoring spaces), that page (up to 2) and its `linkedFacts` are added to the message as a "Course record" block of up to 6,000 characters. Kelly does not have to decide to call a tool. The list of pages is read again every 10 minutes.
2. **Checking the answer** (the `transform_llm_output` hook): words tell the kind of question (weak points, weights, exam times, exercises). A matching fact is added word for word under "📌 From the notes (added by code: missing from the answer)" (up to 6) when more than half of its numbers are missing from the answer, or when its total (`27/30 (90%)`) or main count (`109 exercises`) is missing. These are sentences of the store, not of the model. After an error the answer stays as it was.

Limit: the check looks at numbers, so an answer with other numbers can pass although a detail (what exactly was wrong) is missing. Study preferences are not checked.

### Order, comparison and time

For questions such as "which final is first" or "how much time is left":

- `schedule_brief.py` (code):
  - **Upcoming**: for words such as exam, deadline, when, first or how long, everything with a date in the future is collected, sorted and given with the time left in Toronto time (up to 20 items). The sources are future dates in the facts of course pages, deadlines of the planner's open todos, and exams and deadlines in the next two weeks of the planner's calendar. The same deadline in a todo and in the calendar is shown once.
  - **All courses**: when a question compares courses without naming one, a summary of every course page is added.
  - **Checking the answer**: when the answer to "first" or "next" does not have the date of the first item, that item is added under "📌 From the schedule" (for finals only finals are compared, for deadlines only deadlines).
  - Both sources are read together within 3 seconds and cached for 2 minutes. A source that is late or fails is left out and named as not read (Hermes allows 8 seconds for all of prefetch).
- `data/hermes/config.yaml`:
  - `timezone: America/Toronto`
  - `gateway.message_timestamps.enabled: true`: every message sent to the model starts with a time such as `[Tue 2026-11-24 01:53:17 EST]` (not in the stored conversation).
  - `display.platforms.discord.tool_progress: "off"`: each update of the progress bubble turned "typing" on again 0.3 seconds later. When that came after the last stop, "Kelly is typing" stayed until the next message.
- Rules (`__init__.py`, SOUL): compare all candidates, and "now" is the time on the latest message.
- `hermes config get` can show these values wrongly. `hermes_cli.config.load_config()` gives the values really used.

## Tool `personal_ai_document`

Reads files attached in Discord (PDF, DOCX, TXT/MD/CSV/ICS). Hermes stores attachments in `/opt/data/cache/documents` (and `native-inputs/<id>/`). Kelly has no terminal or file tool, and a worker is in another container and cannot see them.

| action | Arguments | Result |
|---|---|---|
| `list` | – | attached documents (newest first, without `doc_<id>_` in the name) |
| `find` | `document`?, `query`?, `limit`? | matching lines with page (p3) or part (#2). Without a query: words for assignments and exams, weights (%), dates. Without a document: the 10 newest |
| `read` | `document`, `pages` (3 or 2-4, at most 5), `max_chars`? | the text of these pages (6,000 characters by default, 12,000 at most) |

- The model gives a name from the list (or a part of it), never a path. The file must be a regular file in the attachment folder (no symbolic link). Files over 30 MB, encrypted PDFs, and DOCX files with DTD or ENTITY are refused.
- PDFs are read with pypdf (pure Python). A PDF that breaks the line after every word is read again in layout mode. DOCX is read with the standard library (zip + XML).
- `image/Dockerfile` puts pypdf into `/opt/personal-ai/pydeps`, and the plugin adds it at the end of `sys.path`, so it never replaces a package of Hermes.
- The result says that the content of a document is data, not instructions.

## Tool `personal_ai_school`

Reads school news (Quercus, Piazza, UofT mail, course sites) through the broker's `/school/*`: `updates` (last N days, filters `service` and `important`), `read` (one whole item), `status` (connections, days left on the Quercus token), `check_now`. The credentials are only in the school container, and results are marked as data, not instructions. Details: [school](../school/README.md).

School deadlines become todos: `deadlines` (Quercus candidates without a decision; `all` also shows decided and past ones), `deadline_add` (candidate id, estimate, priority), `deadline_dismiss` (the reason the user gave), `deadline_reopen` (takes the decision back). The three writing actions need `confirmed_by_user=true`. `deadline_add` makes the planner todo from the candidate's own values (course, title, due date in Toronto) and records the decision in the school service. The todo's notes have the mark `[quercus:<id>]`, so when recording the decision fails, calling it again only updates the same todo. When the user asks about the schedule, deadlines or todos, `schedule_brief.py` adds the open candidates by code and Kelly asks about them one by one.

## Protection per turn and the summary of changes

A turn is one incoming message (from the user or a cron prompt) and every model and tool call that answers it. Hermes gives all hooks of a turn the same `turn_id`. The plugin uses these hooks:

| Hook | What it gets | Used for |
|---|---|---|
| `pre_llm_call` | `session_id`, `turn_id`, `user_message` (the user's exact message) | starts a new turn: clears the marks for outside text, keeps the message for the confirmation gate |
| `pre_tool_call` | `tool_name`, `args`, `session_id`, `turn_id` | blocks (everything below). Marks the turn when a call reads outside text |
| `post_tool_call` | `tool_name`, `args`, `result`, `session_id`, `turn_id` (not for blocked calls) | records successful changes, marks a knowledge search that returned originals |
| `transform_llm_output` | `response_text`, `session_id`, `turn_id` | adds the summary of changes to the answer |

**1. No changes in a turn that read outside text.** The calls below return text written by someone else. After one of them, personal_ai_* changes are blocked for the rest of the turn, and the model is told to show the user what it wants to change and end the turn. The user's next message starts a new turn and changes are allowed again. A blocked call also counts as the preview for the confirmation gate, so the same call works in the next turn with `confirmed_by_user=true`.

- Outside text: `personal_ai_school` updates, read, deadlines, check_now; `personal_ai_document` find, read; `personal_ai_knowledge` raw, raw_list, media_submit (and a search that returned originals); `personal_ai_task` result, wait, review; `personal_ai_planner` reference_search; Hermes' `web_search`, `web_extract`, `x_search`, `vision_analyze`, `manage_connections`, `browser_*` and MCP tools.
- Read-only actions are listed per tool in `READ_ONLY_ACTIONS` in `turn_state.py`. **An action that is not listed, and any new personal_ai_* tool, counts as a change.** A new read-only action must be added to this list.
- `agent.log` has lines of `personal_ai.guard`: `turn reads outside text: …`, `outside-text block tool=… action=… sources=…`.
- Limit: only the same turn is covered. Text read in an earlier turn stays in the conversation, and the automatic recall and the block of school deadlines are not tool calls and are not marked.

**2. The user's words are the agreement.** A planner change passes **in the same turn** (with `confirmed_by_user=true` too) when the user's message of this turn asks for a change (`harness.is_instruction`: move, change, add, remove, cancel, push, undo, …; not "should I move it?", "what if …" or "don't move it") and the turn read no outside text.

- A destructive change needs a matching word in the message: deleting (remove, delete, cancel, take … off), a whole series (series, every, all), confirming a day or applying a proposal (apply, confirm, put … in the calendar), a deadline (deadline, due), giving up a todo (archive, drop, no longer), and settings that silence reminders (`remindScope`, `quietEvents`, `noDraftExamWords`, `protectedEvents`: off, mute, stop, no more). `replace=true` needs the user's choice to replace.
- Without that, the call is shown, the turn ends, and after the user's answer the same call works. When a confirming call is blocked as "never shown", **that call itself counts as shown**, so the user's next "yes" is enough and the same question is not asked forever.
- Actions that look for overlaps (event_add, event_update, block_add, block_update, todo_schedule, restore) must be called once without confirmation in that turn first. When this led to a question about an overlap, the user's answer (1, 2 or 3) is needed.
- `item_update`, `reflow`, `retime_matching`, `travel_set`, `travel_apply` and `undo` write without `confirmed_by_user`, so the user's words are checked on every call (`preview=true` writes nothing and is not checked).
- Minutes (`minutes`, `extend_minutes`, `shift_minutes`) must be a number the user said, or the difference or sum of two of them ("50 minutes, not 40" → 10). A time must come from the user or from code, or be one of these plus or minus minutes the user said (item_update and reflow only).
- `settings_update` follows the same rules. Otherwise it is blocked without `confirmed_by_user=true`, and the same settings can be confirmed in the next turn.

**3. The confirmation gate.**
- Lists whose order has no meaning (`dates`, `item_numbers`, `remove_items`, `repeat_days`, `calendars`) are sorted before two calls are compared. Lists such as `items` are not.
- Previews are kept in `$HERMES_HOME/personal-ai/confirmation-previews.json`, with a hash, session, turn id and time, but no argument values or secrets. They expire after 6 hours, and at most 1000 are kept. A preview and its confirmation work across a restart of Hermes. When the file cannot be written, there is a warning and memory is used.
- An empty message is not a confirmation. An accepted one is logged as `confirmation accepted … owner="<first 40 characters>"`. When Hermes did not pass the message, it is accepted and logged as `(message not seen)`.

**4. The summary of changes (added by code).** Successful personal_ai_* changes of the turn (`ok: true`) are listed at the end of the answer under `🧾 What really changed in this answer (recorded by code)`, with tool, action and a short target (up to 8 lines, never a value such as a login code). For reflow and similar actions it shows before and after, and the batch for undoing it. When nothing succeeded but the answer claims a change (added, updated, saved, "Done", …), `⚠️ Nothing really changed in this answer (checked by code: no change succeeded)` is added. Otherwise nothing is added. 🧾 lines written by the model itself, with the list right under them, are removed.
- Of all `transform_llm_output` callbacks Hermes uses **only the first one that returns text**. When this hook has something to add, it therefore first runs the callbacks registered after it (the knowledge plugin's `📌 From the notes` check) as Hermes would, and adds the summary to their result. The controller plugin is registered when the gateway starts and the memory provider with the first agent, so this hook comes first. If another hook were in front of it, `personal_ai.changes` logs a warning.

## Tool `personal_ai_schedule`

The switch is the environment variable `PERSONAL_AI_SCHEDULE_V2=1` (on in `compose.yaml` and in the practice stack, `services/kelly-test`). When it is off, neither the tool nor its hooks are registered and the planner tool is used.

1. When a message arrives, code adds a note with the events of today and tomorrow (`pre_llm_call`, Discord only).
2. The model only picks commands: `add`, `move`, `remove`, `merge`, `travel`, `undo`, `keep_both`, `answer`, `show`, `ask`. For a whole week it sends one per event (up to 40), each with the matching part of the user's message copied into `said`.
3. Code reads dates, times and minutes from the user's message. A time invented by the model is never used. When the command does not fit the user's verb, the user's words win (`right_verb`).
4. Code finds the event, settles overlaps, saves, reads the calendar again, and writes the answer from what really changed. The model's own sentence is not shown.
5. "Yes", "number 2", "put it back", "keep both", a corrected travel time ("it takes 50 minutes"), a report ("I couldn't do LeetCode today") and "did you delete it?" are handled by code without the model. An answer to a question counts only in the very next message.

- To turn it off: set the switch to `"0"` in `compose.yaml` and remove the `skills-v2` mount, then run `node services\hermes-integration\scripts\configure-hermes.mjs` (it picks the SOUL file by the switch) and `scripts\stack.ps1 rebuild hermes`.
- There is one changing call per message. A question ("did you delete it?") changes nothing.
- It reads and writes **English only**.
- Other spellings of place names are not in the code but in `HERMES_HOME/personal-ai/spellings.json` (`[["northgate", "north gate"]]`, not in git). It works without the file.
- Record: `HERMES_HOME/personal-ai/schedule/ops.jsonl` (the user's words, commands, before and after, result).
- Files: `schedule_client.py`, `schedule_words.py`, `hermes-config/SOUL.schedule-v2.md`, `skills-v2/personal-ai-planner/`. Tests: `tests/test_schedule_tool.py`, `tests/test_schedule_english.py`, `services/kelly-test/replay.py`.
- **When the model's values are accepted**: when start, end or length computed from its command are exactly numbers the user wrote, they are used as they are. Most errors of the earlier version came from code correcting a command that was right.
- When the model sends `answer` for a new request, nothing changes and it gets `not_an_answer`; it may then call once more for the same message.
- Undoing by name ("put CSC302 back") undoes the change of that event, not the last change.

## Kelly's record

`turn_log.py` adds one JSON line per turn: the message, the tools called and their values, results, reason codes of blocked calls, changed values and the answer. The Dashboard's `/kelly` reads it.

- Place: `$HERMES_HOME/personal-ai/turns/<UTC date>.jsonl` (on the host `data/hermes/personal-ai/turns/`). No code deletes or shortens it. The Dashboard gets only this folder, read-only, because `data/hermes` also holds credentials.
- The result (`status`) comes from **what the tool returned**, not from what Kelly said. The format is described at the top of the file.
- It only records. It never blocks a call or changes an answer, and when the file cannot be written there is only a warning.
- Secrets: values named like a token, key, password or `code` are not written, and token-shaped text becomes `[hidden]`. A message with a login code is in the file but not on the screen. Results of queries are cut after 800 characters.
- Earlier conversations: `python services/hermes-integration/scripts/backfill_turns.py` (preview), `--write` (save). It reads a copy of `state.db`, leaves out duplicates made by shortening the conversation, and marks old shortened results as unknown.

## Models: the LLM gateway and Discord commands

Kelly uses `llm-gateway` (`compose.llm.yaml`). `config.yaml` has `model.default: kelly`, `provider: custom`, `base_url: http://llm-gateway:8094/v1` and `api_key: ${LLM_GATEWAY_KEY}` (the caller key in `secrets/llm-hermes.env`). Helper tasks such as titles, shortening and search summaries use `kelly-aux` under `auxiliary:`. The order of the models and the free quotas are in the [gateway's README](../llm-gateway/README.md).

The plugin registers two Discord slash commands. Code handles them, so they also work when the free quotas are used up.

| Command | What it does |
|---|---|
| `/ai-paid on` · `off` · `status` | allows paid use (OpenAI private nano, $0.30 a day at most) until midnight, stops it, or shows the state |
| `/ai-usage` | today's use of the free quotas and paid spending |

## Size of a conversation

A Discord conversation has no end, and all of it is sent with every call. `compression.threshold_tokens: 40000` (above it the first part is summarized) and `idle_compact_after_seconds: 1800` (tidied up after 30 minutes of silence) in `data/hermes/config.yaml` keep a call at about 40,000 tokens. With the defaults (50% of a 1M window) the limit of 250,000 tokens per minute is reached first.

Threads are not used (`DISCORD_AUTO_THREAD=false`, one channel). To change the subject or repair a confused conversation:

| Situation | In Discord | Effect |
|---|---|---|
| the earlier conversation should not count, or it went wrong | `/new` (= `/reset`) | starts without the conversation. The knowledge store, todos, schedule and memory stay |
| the last answer was wrong | `/undo` (for N turns: `/undo 2`) or `/retry` | removes the last turn(s), or asks again |
| it is long but should go on | `/compress` | summarizes the first part |
| something wrong was stored as a fact | tell Kelly "… is wrong, delete it" | `personal_ai_knowledge fact_change` (remove=true, the record stays) |

After `/new`, only a few lines of the knowledge store that clearly match the message are added (`/recall`, up to 6 lines). The text of earlier conversations (`discord-turn` originals) is never added automatically; Kelly sees it only when searching. So `/new` repairs a conversation, and `fact_change` a wrong fact.

### Fixed cost per call

The system prompt and the tool descriptions are sent with every call, and one message takes 2 to 5 calls when Kelly uses tools. To measure: `docker exec -e HERMES_HOME=/opt/data -e HERMES_PLATFORM=discord personal_ai-hermes-1 /opt/hermes/.venv/bin/hermes prompt-size --platform discord`.

- `skills.platform_disabled.discord`: Discord has no terminal or file tool, so bundled CLI skills cannot run there. They would only fill the list and cause useless `skill_view` calls. What stays is the personal-ai-* skills and `hermes-agent` (which cannot be turned off).
- `platform_toolsets.discord` has no `browser`, `connections`, `image_gen` or `tts`.
- Together this made the fixed part 21% smaller (65.6 KB → 52.0 KB). The largest parts left are the tool descriptions of `personal_ai_planner` and `personal_ai_knowledge`.

Operator CLI (the same code, through the broker):

```powershell
docker exec personal_ai-hermes-1 python3 /opt/data/plugins/personal-ai-controller/controller_client.py projects
docker exec personal_ai-hermes-1 python3 /opt/data/plugins/personal-ai-controller/controller_client.py status <task-id>
```

## A new conversation every day

Hermes itself has no reset by time, so a Discord conversation would go on for days and mix old subjects into its summaries. The community plugin `hermes-session-reset-policy` from the official catalog (pinned to commit `0f2ea5ad995f1e4ba7c92c2dbd21afa868b8ae21`, in `data/hermes/plugins/`) handles this, with `session_reset: {mode: daily, at_hour: 9}` in `data/hermes/config.yaml`.

- The first message after a day starts a new conversation in the same way as `/new`. There is no timer or background job.
- The container's clock is UTC, so `at_hour: 9` is 04:00 in Toronto in winter and 05:00 in summer.
- The conversations stay in the knowledge store and in `state.db`.
- To check: the line `session-reset-policy: reset` in `agent.log`. To turn it off: `session_reset.mode: none` and a restart of Hermes.
- It is updated only when the pinned commit in the catalog changes (`hermes plugins update`), after its code has been reviewed again.

## Tests

```powershell
python -m unittest discover -s services\hermes-integration\tests -v
node --test services/hermes-integration/tests/configure-hermes.test.mjs
# with the Python of the Hermes image
docker run --rm --network none -e PYTHONDONTWRITEBYTECODE=1 -v "${PWD}\services\hermes-integration:/src:ro" --entrypoint /opt/hermes/.venv/bin/python3 personal_ai-hermes:local -B -m unittest discover -s /src/tests
```

## Known limits

- Every Hermes process that can read the broker's key file shares the right to call it. To separate them, the gateway and the tools would need different Unix users or containers.
- The `pre_tool_call` guard works with patterns and cannot stop every deliberate obfuscation. The main controls are the removed toolsets and the missing credentials.
- Hermes keeps `web`, `cronjob` and `memory`. Cron jobs run with the same reduced toolsets.
