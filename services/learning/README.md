# Learning Service (AI Learning OS)

Manages fields of study (domains), an idea inbox, goals, versioned study roadmaps and roadmap drafts written by an AI. Its data is **separate** from the roadmaps of coding projects.

```
Browser ─▶ Dashboard (/learning, existing login and CSRF) ──learning-internal──▶ learning (this service, learning-data volume)
                                                                                 └─ learning-egress ─▶ AI provider (only when configured)
```

## Rules
- **Every change goes through a proposal.** Manual edits, AI drafts, restores and imports all create a proposal; a new version exists only after the owner has seen the difference and approved it.
  - Approval is one conditional UPDATE that checks the base version. If another version was made in between, the answer is 409 (`VERSION_CONFLICT`).
- **An approved version never changes.** Restoring makes a new version with the earlier content.
- **The prerequisite graph is a DAG.** Direct and indirect cycles are refused with 422 (`PREREQUISITE_CYCLE`), and the answer contains the cycle.
- **An AI draft is only ever stored as a proposal.** When validation fails it becomes `invalid`; the current version and the goal's deadline (fixed by the owner) stay. Material suggested by the AI is marked `ai_suggested` (not verified).
- **Archive instead of delete.** Domains and ideas become archived; nothing is erased.
- **Audit log**: who, what and which item for every change, with a hash of the content (never the content itself).

## Study schedule and reviews

`/learning/planner` in the Dashboard previews today or seven days from a start date, in Toronto time. It lays the weekly availability over the busy times of the Kelly calendar and places open assignments and reviews in blocks of 30 or 60 minutes. Work that is left is part of the next plan too. Fixed deadlines stay. A review date is computed from the last check and its level; to renew an old check, mastery is checked again with new evidence.

`PATCH /schedule/availability` is for the Dashboard only. `POST /schedule/propose` creates a proposal in the planner that waits for approval. The proposal is opened in Kelly by its number, and the blocks approved there become todos and events in the Kelly calendar.

The connection is set with `LEARNING_PLANNER_URL`, `LEARNING_PLANNER_KEY_FILE` and `LEARNING_BROKER_KEY_FILE`. Learning's secret setup creates `learning-planner.key` and `learning-broker.key`: the first is mounted read-only in the planner and Learning, the second in the Hermes broker and Learning. Each pair of services has an internal network of its own. With the caller key set, the broker can call only the allowed queries (domains, roadmaps, schedule) and create schedule proposals.

Run `scripts\stack.ps1 backup learning` before an update to database version 3. The JSON export contains the weekly availability, and exports of versions 1 and 2 can still be imported.

## Installation
```powershell
node services/learning/scripts/init-secrets.mjs
#   → secrets/learning.env (LEARNING_DASHBOARD_TOKEN and a place for the AI settings)
#   → secrets/learning-dashboard.token (mounted in the Dashboard only)
#   → secrets/learning-ai.key (empty, for the AI key)
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild learning
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild dashboard
```

## Turning on AI drafts (done by the owner)
1. Uncomment and fill in these lines of `secrets/learning.env`:
   - `LEARNING_AI_PROVIDER=gemini`
   - `LEARNING_AI_MODEL`
   - `LEARNING_AI_MONTHLY_BUDGET_USD`: the monthly limit. Each call is checked at its worst-case cost before it is made.
   - `LEARNING_AI_INPUT_USD_PER_MTOK`, `LEARNING_AI_OUTPUT_USD_PER_MTOK`: prices for computing the cost
2. Put the API key into `secrets/learning-ai.key` as one line. It is sent only as a header and is never in a URL or a log.
3. Create the container again: `scripts\stack.ps1 rebuild learning`.

Until then the answer is `PROVIDER_NOT_CONFIGURED`, and the Dashboard overview names the missing settings.

## Backup and restore
```powershell
node services/learning/scripts/backup.mjs                                    # data/backups/learning/ (keeps the last 14)
node services/learning/scripts/restore.mjs data/backups/learning/<file>.db   # stops only the learning service and starts it again
```
`Export JSON` in the Dashboard (or `GET /export`) writes a JSON export. `POST /import` restores only into an empty database and checks the content hash of every version again.

## Tests
- `npm test` (also part of the Docker build): unit tests for DAG, diff and hash, and end-to-end tests (authentication, domains, ideas, versions, 409, 422, restore, a mock Gemini, budget, timeout, 429, export/import, data after a restart)
- In a real browser: `npm install --prefix services/dashboard/browser-test`, then `node services/dashboard/browser-test/learning.mjs`
  - It creates `[E2E]` test data. Make a backup first and restore it afterwards.
