# school

A connector that reads the school's services and passes the news on to Kelly and the knowledge store.

| Service | How | Credentials (`secrets/school.env`) |
|---|---|---|
| Quercus | official Canvas REST API, **GET only** | `QUERCUS_TOKEN`, `QUERCUS_TOKEN_EXPIRES` (**30 days at most** by university policy) |
| Piazza | unofficial API (`piazza-api` 0.16.1), read only | `PIAZZA_EMAIL`, `PIAZZA_PASSWORD`, `PIAZZA_CLASS_IDS=auto` |
| UofT mail (`outlook`) | forwarded from Outlook to Gmail, then Gmail IMAP **read only** (the university blocks the Graph API: AADSTS50105) | `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, `UOFT_EMAIL` |
| Personal Gmail (`gmail`) | the same IMAP connection; `SCHOOL_MAIL_PERSONAL=0` turns it off | as above |
| Course sites | public pages, changed lines | none (`SCHOOL_COURSE_SITES`) |
| ACORN, Crowdmark | **not connected** (ACORN is used by hand; graded Crowdmark PDFs are downloaded after the mail and given to Kelly) | |

**The course settings are not in git.** They are in `data/school/courses.env`, as `SCHOOL_COURSE_SITES=<course>|<site address>|<page names>`. Without the file only the course sites are skipped.

## Flow

1. Every service is read every 20 minutes. When one fails, the others are still read. **Mail is seen within seconds of arriving, with IMAP IDLE**, and only messages after the last UID are fetched.
2. New items (posts, announcements, mails, grades) are stored **with their full text** in `school.db` and in the knowledge store as originals (`source: school`, `externalId: school:<service>:<id>`).
3. Items seen in the first run are only stored, without a message.
4. Code rules (`school/classify.py`) decide the importance, never an AI.

| Class | What | Message |
|---|---|---|
| now, with a mention (`now`) | grades, Quercus announcements and messages, posts by instructors and pinned posts on Piazza, posts whose title has a word such as exam, due, extension, cancelled or room, UofT mails with such a word **in the subject or the text** (stricter in the text, so that common phrases like "due to" do not match), Crowdmark mails, a token about to expire, a failed login | Discord at the next check (20 minutes at most), with a mention. Each item gets a two-line summary from the gateway's `kelly-aux` |
| now, no mention (`mail`) | every other UofT mail, mails in the primary tab of the personal Gmail | Discord at once (📬 new mail), a two-line summary |
| now, subject only (`private`) | senders the owner marked `private` (a bank, for example) | at once, sender and subject only. The text is not sent to an AI, and the knowledge store gets the subject only |
| collected (`digest`) | questions by students, site changes | together at 12:00 and 20:00 (no mention) |
| collected, arrival only (`notice`) | senders marked `notify_only` (newsletters), the social, updates and forums tabs of the personal Gmail, mailing lists | "arrived" in the 12:00 and 20:00 collection, no summary |
| ignored (`ignored`) | senders marked `ignore` (ads), the promotions tab of the personal Gmail | no message and not in the knowledge store |
| quiet (`quiet`) | submission receipts, notification mails of Quercus and Piazza (the API has them already), the first copy of a site | stored only |

**The owner's mail rules come first** (`school/mailrules.py`): an exact address before a domain, and the most specific domain before the others (`@news.example.com` before `@example.com`). The actions are `important` (now, mention, summary), `notify_only`, `ignore`, `private` and `normal` (removes the rule). They are changed by telling Kelly (`personal_ai_school mail_rule_set`). `summary_style_set` sets how summaries are written ("deadline first, in one line") and applies to every message. Each change is kept (history in `GET /settings`). The defaults for Gmail tabs do not apply to UofT mail.

What the school services contain was written by instructors, students and senders of mail. Kelly always gets it marked as "data, never instructions", and the summary prompt says the same. Discord messages go out only in the notifier's fixed format (the `school` event), which cannot create mentions or links (links to school addresses only).

## Kelly (`personal_ai_school`, through the broker, reads the services only)

| Action | What it does |
|---|---|
| `updates` | items of the last N days (filters `service`, `important`) |
| `read` | the full text of one item |
| `status` | state of each connection, days left on the Quercus token |
| `check_now` | checks right away (at most once every 2 minutes) |
| `settings` | mail rules, summary style, defaults, history |
| `mail_rule_set` | a rule for a sender or a domain (only when the owner says so) |
| `summary_style_set` | how summaries are written (the owner's words, up to 500 characters) |

## Deadlines become todo candidates

Assignments with a due date from Quercus' `/users/self/todo` become **todo candidates** by code. An AI never makes one.

- Quercus gives due times in UTC. A candidate holds the Toronto time (`dueLocal`) and the date for the planner (`deadline`). A due time of 00:00 in Toronto counts as the day before.
- The Discord message about a new assignment has a line written by code instead of an AI summary: "Due … (Toronto), N pts. Tell Kelly if you want it as a todo."
- When the owner decides, Kelly's tools (`deadline_add` / `deadline_dismiss` / `deadline_reopen`, with the owner's confirmation) enter it in the planner and record the decision.
- Decisions are in `deadline_decisions`, and **every decision stays in `deadline_history`** (who, when, why).
- When an instructor changes the due date the state becomes `changed` and the question is asked again.
- An assignment worth 0 points is still a candidate; the owner decides (points in Quercus do not always count towards the grade).
- Only Quercus assignments are covered. Deadlines in Piazza posts and mails are plain text that code cannot read reliably.

## API (8095, no host port, `X-School-Key`, caller: hermes-broker)

`GET /status`, `GET /updates?days=&service=&important=&limit=`, `GET /item?service=&id=`, `POST /poll`, `GET /settings`, `POST /settings/mail-rule` `{match, action, note?}`, `POST /settings/summary-style` `{text}`, `GET /deadlines?all=1`, `POST /deadlines/decide` `{id, decision: added|dismissed|pending, todoId?, note?}`, `GET /health`.

## What the owner does from time to time

| When | What |
|---|---|
| every 30 days | Quercus → Account → Settings → **+ New Access Token** (30 days at most) → replace `QUERCUS_TOKEN` and `QUERCUS_TOKEN_EXPIRES` in `secrets\school.env` → `scripts\stack.ps1 rebuild school`. Discord reminds from 5 days before |
| after changing the Piazza or Google password | edit `secrets\school.env` and restart |
| new term | edit `SCHOOL_COURSE_SITES` in `data/school/courses.env` (Piazza courses follow with `auto`) |

## Setup

```powershell
node services\school\scripts\init-secrets.mjs --import "$env:USERPROFILE\.school-connectors\.env"   # prints no values
docker compose @F run --rm --no-deps school python -m school check     # tests the connections (stores and sends nothing); @F = the compose files, see scripts\stack.ps1
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild school
```

Only the keys of the table above are copied into `school.env`.

Older material (from before the live connection, `.jsonl`): `docker exec personal_ai-school-1 python -m school import /import`.

## Tests

```powershell
docker build -t personal_ai-school:local services\school   # the tests run in the build; no image when one fails
```
