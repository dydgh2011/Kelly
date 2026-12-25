# knowledge

The store of everything about the owner (the user). The goal is an AI that knows without being told. It works with fixed code and without a language model, and Hermes (Kelly) uses it only through the broker with a fixed tool (`personal_ai_knowledge`) and a memory provider plugin (`personal-ai-knowledge`).

## Four layers

| Layer | What | Written by | Can it change? |
|---|---|---|---|
| 0 originals (`raw_items`) | every turn of a conversation, attached documents (the file and its text), notes, school news (announcements, Piazza posts, mails) | automatic (the Hermes memory provider, the school service), `note` | **never** (database triggers block updates and deletes) |
| 1 activities (`activities`) | when, what, how many minutes, result, how it felt, related pages | Kelly `activity_add` | can be corrected or hidden, with a record |
| 2 wiki pages (`pages`, `facts`, `links`) | one page per subject: a summary, facts with date and source, links to other pages | Kelly `page_save`, `fact_add`, `fact_change`, `link` | a corrected fact stays as `superseded` |
| 3 profile | the page `me` (summary and facts about the owner) and the list of pages | Kelly | a short form goes into the Hermes system prompt |

Every change is in `change_log` with who (hermes / operator / system / dashboard), what, and the values before and after. `page_save` and `link` also accept an optional `reason`, which is recorded.

### Correcting and deleting

| Request | How | What stays |
|---|---|---|
| "That is wrong, change it to …" | `fact_change`, `activity_change`, `page_save` | the old value, in the record |
| "Delete it" (default) | `remove`/`archived`: hidden from search and recall | the record |
| "Delete it completely" | `purge` (original, fact, activity, page): the row, its search pieces and vectors, old versions of a fact, the original file and the content in the change log | a tombstone with the reason only |

Originals (layer 0) are protected by database triggers. Only the `purge` code can delete one, by putting it on an allow list (`purge_allow`) in the same transaction. Kelly cannot send a purge without the owner's explicit OK (`confirmed_by_user`).

Page types: course, topic, goal, project, person, habit, place, org, other (+ `me`).
Activity types: study, class, assignment, exam, project, coding, reading, experiment, exercise, chore, errand, social, work, rest, health, other.

### Kinds of facts (`facts.kind`)

A fact can have one kind that says what it records. The plugins then pick facts by kind instead of by words (weak points → `mistake`, scores → `score`, exam times → `exam` and so on). A fact without a kind (`null`) is still found with the word rules.

| Kind | Meaning |
|---|---|
| `score` | results of exams, quizzes and assignments (27/30 (90%)) |
| `mistake` | lost marks, mistakes, weak points |
| `exam` | date, time and place of an exam |
| `deadline` | due dates |
| `grading` | points, weights, penalty rules |
| `resource` | textbooks, notes, lists of exercises |
| `habit` / `preference` / `other` | habits, preferences and feedback, anything else |

- `kind` is optional in `POST /facts`. A wrong value is 400.
- `POST /facts/:id` with `kind` only changes the kind of the same fact (recorded as `retype`). When the text changes without a `kind`, the old one is kept; `kind: null` clears it.
- To add kinds to existing facts: `services/hermes-integration/scripts/backfill_fact_kinds.py` (word rules without a language model, a dry run by default).

## Search

- **Keywords**: SQLite FTS5 with prefix search. Filler words of a question are left out.
- **Meaning**: 1024-dimensional vectors from `bge-m3` in Ollama (on this PC), stored as int8 in sqlite-vec (`vec_items`); the nearest 300 are found in C code (fast enough for hundreds of thousands of pieces). A new item gets its vector in the background within seconds. When Ollama is off, only keywords are searched.
- Both results are combined by rank (RRF). Originals are searched in pieces of 1,200 characters, and one original appears only once in a result.
- **Automatic recall** (`/recall`): before Kelly answers, up to 6 lines (about 1,000 characters) of pages, facts and activities that clearly belong to the message are added. A keyword must match, or the similarity in meaning must be at least 0.5; an unrelated message gets nothing.
- **Other names**: when a question contains the title or an alias of a page (ignoring spaces), its other names are searched too. A question about "MAT301" finds the facts of "Linear Algebra". Short names (2 or 3 letters) must match as whole words.

## Language

Everything is stored in English: page titles and summaries, facts, activity titles.

- Default pages: `me` = "Me (owner)", `preferences` = "Preferences and feedback".
- The nightly review writes its daily and weekly reports in English and takes activity titles from the owner's own words ("I studied CSC301 for 1.5 hours yesterday" → "CSC301 study", 90 minutes). The exact words are in the connected original.
- `scripts/english-apply.mjs` changes older entries from an approved list through the normal API (`POST /pages`, `POST /facts/:id`, `POST /activities/:id`). It is a dry run without `--apply`. Entries changed since the list was made are skipped, and a fact's old version stays as superseded with its date and kind. The result is written next to the list as `apply-<time>.json`.

## Connection to Hermes (`services/hermes-integration/plugins/personal-ai-knowledge`)

It is the memory provider of Hermes (`memory.provider: personal-ai-knowledge` in `data/hermes/config.yaml`). Hermes' built-in notes (MEMORY.md / USER.md) stay in use next to it.

- `sync_turn`: stores each finished turn as an original (once per turn). When the message has the path of an attachment, the file and its text are stored too.
- `prefetch`: the automatic recall before an answer.
- `system_prompt_block`: rules of use, the profile and the list of pages.
- Passwords, API keys, tokens and Discord webhook addresses are replaced with `[redacted:…]` before anything is stored.
- Subagents and cron runs are not stored.

## API (8092, no host port, `X-Knowledge-Key`)

| Route | What it does |
|---|---|
| `GET /status` | counts, number of vectors, model for the search by meaning |
| `POST /raw`, `POST /raw/document`, `GET /raw`, `GET /raw/:id` | store, list and read originals (long ones in parts of 8,000 characters) |
| `GET /pages`, `POST /pages`, `GET /page?ref=` | list, create or change, and show pages |
| `POST /facts`, `POST /facts/:id` | add a fact, correct it (the old one is kept) or remove it, set its `kind` |
| `GET /facts?kind=&type=&page=&limit=&offset=` | facts of several pages (`kind=none`: facts without a kind; archived pages are left out; up to 500 at a time). Not open to the broker |
| `POST /links` | connect or disconnect pages |
| `POST /activities`, `POST /activities/:id`, `GET /timeline` | activities |
| `GET /profile`, `GET /search`, `GET /recall`, `GET /graph`, `GET /changes` | profile, search, automatic recall, graph (a short form for Kelly), change log |
| `GET /graph/view?facts=&archived=&type=&maxPages=&maxFacts=` | the graph for the graph page (see below) |
| `GET /facts/:id` | one whole fact (text, state, id of its source, id of a newer version) |
| `POST /edit/facts/:id`, `POST /edit/facts/:id/archive`, `POST /edit/pages`, `POST /edit/links` | **dashboard only**: corrections by the owner on the graph page (see below) |
| `POST /purge` | deletes for good (see the table above) |
| `GET /raw/by-sha/:sha`, `POST /raw/file` | **operator only**: bulk import (look for duplicates, register a file already copied into the blob folder after checking its size and hash again) |

`/graph` returns pages as nodes, with links and "pages of the same activity" as edges.

## The Dashboard's graph page (client `dashboard`)

Shows pages, facts and links as a graph and lets the owner correct them.

**Reading** `GET /graph/view`

| Parameter | Meaning (default) |
|---|---|
| `facts=1` | facts as nodes too (0: pages only) |
| `archived=1` | archived pages and archived facts (`status: removed`) too (0) |
| `type=course` | only pages of this type |
| `maxPages` / `maxFacts` | upper limits (500 / 2000 by default, at most 2000 / 5000). `me` comes first, then the most recently changed pages |

It returns `pages[]` (id, slug, title, type, aliases, archived, counts{facts, archivedFacts, activities}, updatedAt), `facts[]` (id, page = slug, text = the first 200 characters, clipped, kind, status, observedOn, updatedAt; only with `facts=1`), `links[]` (source, target, relation, note; only when both pages are included), `doneTogether[]` (source, target, weight: pages of the same activity, up to 2000), `totals`, `truncated`, and `vocab` (page types and fact kinds). Old versions of facts (`superseded`) are only in the record, never nodes. An unknown parameter is 400.

**Correcting** (all need a `reason` of up to 300 characters; `change_log` records actor `dashboard` and the reason; nothing is deleted for good)

| Route | Body | What it does |
|---|---|---|
| `POST /edit/facts/:id` | `text?`, `kind?` (null clears it), `reason` | a new text makes a new fact (new id), the old one stays as `superseded` (the observed date is kept). With `kind` only, the same fact gets another kind (`retype`) |
| `POST /edit/facts/:id/archive` | `archived: true/false`, `reason` | archives it (`removed`, left out of search and answers) or brings it back (`restore`) |
| `POST /edit/pages` | `page` (slug), `title?`, `aliases?`, `archived?`, `reason` | changes the title or the other names, archives or brings back. `me` and `preferences` cannot be archived |
| `POST /edit/links` | `from`, `to` (slugs), `relation`, `note?`, `remove?`, `reason` | adds or removes a link (not `done_together`, which is computed) |

- Pages are found by slug only, so a typing mistake never creates or changes another page. An unknown slug is 404.
- A title or alias that already names another page is 409. So are a fact with the same text on the same page, and a change to an old version or an archived fact.
- When nothing changes the answer is `changed: false` and nothing is recorded. Otherwise it contains the changed fact or page.
- It uses the same `changeFact`, `savePage` and `link` as Kelly, so the search index is updated too.

**The dashboard may use only this**: `GET /status`, `GET /graph/view`, `GET /page?ref=`, `GET /facts/:id` and the four corrections above. Originals (`/raw*`), search and recall, profile, timeline, change log, normal writing (`POST /pages`, `/facts`, `/links`, `/activities`), `purge` and operator routes are 403, refused before the body is read. A body is at most 64 KB.

## Structure and security

- Networks: `knowledge-internal` (with the broker and school), `knowledge-egress` (Ollama on this PC, `host.docker.internal:11434`), `knowledge-dashboard` (with the dashboard only, `internal: true`, so no way to the internet).
- Callers: each compose file adds its own to `KNOWLEDGE_CLIENTS` (hermes-broker) as `KNOWLEDGE_CLIENTS_<name>` (operator, school, dashboard). One key is one caller, and `CLIENT_ROUTES` in `src/api.ts` lists its routes. **school** can only add originals (`POST /raw`, `source: school`) and read `/status` (recorded as actor `system`); a school item is stored once, as `externalId: school:<service>:<id>`. **dashboard** has only the routes of the graph page (actor `dashboard`).
- `name?=/key-file` marks an optional caller: while its key file is missing, only that caller is left out (no access, a warning in the log) and the service starts. A file that is too short or has spaces still stops the service. The dashboard is added this way, because Compose only warns about a missing secret file and creates the container.
- **Where the data is**: original files in `data/knowledge/blobs/<sha256>.<extension>` (a host folder), the database in the volume `knowledge-data` (on D: when Docker Desktop's disk image is on D:), material to import in `data/knowledge-inbox/`.
- Of Hermes only the attachment folder (`data/hermes/cache/documents`) is mounted, read-only. Its other files (.env, auth.json) cannot be seen. The folder belongs to the Hermes user (0700), so this service runs with the same uid 10000 (not root).
- A file with the same content is stored once, also between chat attachments and imports.
- Read-only root file system, all capabilities dropped, no-new-privileges.

## Setup

```powershell
node services\knowledge\scripts\init-secrets.mjs      # knowledge-broker.key, knowledge-operator.key, knowledge-dashboard.key (prints no values, keeps existing ones)
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild knowledge
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 restart hermes
```

`data/hermes/config.yaml` needs `provider: personal-ai-knowledge` under `memory:`. To check: `docker exec personal_ai-hermes-1 hermes memory status`.

## Bulk import (operator)

Open only while `compose.knowledge-operator.yaml` is one of the Compose files.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 operator open
# 1) put the material into data\knowledge-inbox\ (folders, zips, ChatGPT or Claude export zips as they are)
docker compose @F --profile tools run --rm knowledge-importer scan            # everything; @F = the Compose files, see scripts\stack.ps1
docker compose @F --profile tools run --rm knowledge-importer scan courses\STA301 --dry-run
# 2) the operator files it with fixed commands
node services\knowledge\scripts\kb.mjs help
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 operator close
```

- Importing (`services/knowledge-importer`), per file: hash → skipped when it exists already (so it can be run again and continues) → the original is copied to the blob folder → text is extracted (PDF, DOCX, PPTX slides and notes, XLSX, ipynb, HTML, code and text) → registered. A zip is read file by file. Images, audio and video are stored and wait for local processing (`pending`).
- ChatGPT and Claude exports (`conversations.json`): one conversation = one original (`chatgpt-conversation`, `claude-conversation`), and one per document of a Claude project. The export file itself is kept as an original too. Entries of an exported memory do not become facts by themselves; they are reviewed first.
- `kb.mjs`: `search`, `page`, `pages`, `facts`, `timeline`, `raw-list`, `raw`, `page-save`, `fact-add`, `fact-change`, `link`, `activity-add`, `activity-change`, `note`, `purge` (needs `--yes`), `changes`. Content comes from `--json` or `--file` (for an array, once per item).

## Nightly review

Every day at 00:15 Toronto time the past day is reviewed, and after a Sunday also the week from Monday to Sunday. After downtime, missing days of the last 7 are caught up. The very first run starts with the last finished day. `KNOWLEDGE_NIGHTLY_AT` takes `HH:MM` or `off`.

- It uses the activities Kelly has stored. In addition it records work the owner reported as done in conversations and notes, such as `I studied CSC301 for 45 minutes today` or `activity: yesterday 30 min workout`. Only the reported time counts, and a matching course page is linked. When Kelly recorded the same activity around that time, it is not added twice.
- An explicit fact such as `fact [CSC301]: the exam is in the lecture hall` is added to that page, or to `me` without a subject. Activities and facts made this way keep the id of the original.
- Kelly can be asked for yesterday's review or a summary of last week; `review` of `personal_ai_knowledge` opens the report. Its details are computed from the current activities and facts, so later corrections are included.
- Images, lecture audio and video are read or transcribed by a separate local service and connected to the same original. [Formats, model and checks](../knowledge-media/README.md)

## Possible next steps

- Grouping files that differ only by edition, and a mastery model (`docs/knowledge/LEARNING_MODEL.md`).

## Tests

```powershell
cd services\knowledge; npm ci; npm run build; npm test
```

The tests also run in the Docker build; when one fails there is no image.
