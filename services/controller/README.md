# Task Controller (NestJS)

Manages coding tasks: Hermes (the managing AI) registers them, and the Claude and Codex workers **fetch them themselves (pull)** and run them.
The Controller runs no processes and does not control Docker. It only keeps the state of the tasks.

```text
Hermes ──▶ hermes-broker ──(delegator token)──▶ Controller ◀──(worker token)── claude-worker / codex-worker
                          │  SQLite (named volume)
                          └─ /tasks, /system/status        /internal/* (claim, heartbeat, complete, fail, cancel-ack)
```

## Structure

```text
src/
├── main.ts                 loads the configuration (exits at once when it is wrong) → starts Nest
├── app.module.ts / app.setup.ts   modules, ValidationPipe, body limit (shared with the tests)
├── config/                 checks environment variables (token length and duplicates, project ids, probe URLs)
├── auth/                   global Bearer token guard, admin/delegator/worker roles, token → principal
├── tasks/                  task model, state table, repository (abstract) + SQLite, management API
├── workers/                internal worker API, last contact of each worker (in memory)
├── projects/               registry of project ids
├── health/                 /health (open), /system/status (admin, delegator)
├── database/               SQLite connection, PRAGMAs, migrations (user_version)
└── common/                 clock (so tests can control time)
test/                       e2e tests (supertest), shared helpers
scripts/init-secrets.mjs    creates tokens (prints no values, never overwrites a file)
scripts/verify.ps1          end-to-end check of the running container
```

## Running it (PowerShell, in the repository root `D:\personal_ai`)

```powershell
# 1) once: create the tokens → secrets\controller.env and others (git-ignored)
node services\controller\scripts\init-secrets.mjs

# 2) build and start
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild controller

# 3) check
Invoke-RestMethod http://127.0.0.1:8700/health
powershell -ExecutionPolicy Bypass -File services\controller\scripts\verify.ps1
```

> Always use all Compose files together, as `scripts\stack.ps1` does. With only some of them the other containers count as "orphans", and `--remove-orphans` would delete them.

## Configuration

The tokens are in `secrets/controller.env`, everything else is under `environment` in `compose.controller.yaml`. `.env.example` has the full list.

| Variable | Default | Meaning |
|---|---|---|
| `CONTROLLER_ADMIN_TOKEN` | (required) | management API, at least 32 characters |
| `CONTROLLER_CLAUDE_WORKER_TOKEN` / `CONTROLLER_CODEX_WORKER_TOKEN` | (required) | worker API. The token decides whose tasks can be claimed |
| `CONTROLLER_HERMES_TOKEN` | (optional) | the delegator role for Hermes. Without it nobody can log in as delegator. `scripts/add-hermes-token.mjs` adds it |
| `CONTROLLER_IDEMPOTENCY_WINDOW_SECONDS` | `600` | how long a request with the same `Idempotency-Key` returns the existing task |
| `CONTROLLER_PROJECT_IDS` | `sandbox` | added to the registry at the start as active local projects **when missing** (existing rows stay as they are) |
| `GITHUB_API_URL` | `https://api.github.com` | address of the GitHub REST API |
| `GITHUB_TOKEN_FILE` | (none) | file with a read-only GitHub token. Without it access is anonymous (public repositories only) |
| `CONTROLLER_LEASE_SECONDS` | `900` (compose: `300`) | how long a lease lasts after a claim or a heartbeat |
| `CONTROLLER_LEASE_SWEEP_SECONDS` | `15` | how often expired leases are cleaned up |
| `CONTROLLER_STATUS_PROBES` | `hermes=http://hermes:9119/` | services checked by `/system/status` |
| `CONTROLLER_HOST_PORT` | `8700` | host port (always on `127.0.0.1`) |

## API

Every response is JSON. An error is `{ statusCode, message, error }`.
`401` = token missing or wrong, `403` = wrong role, `400` = invalid input, `404` = not found, `409` = state change not allowed.

### Roles

| Role | Token | May do |
|---|---|---|
| `admin` | `CONTROLLER_ADMIN_TOKEN` (given to no service) | the whole management API, every task |
| `delegator` | `CONTROLLER_HERMES_TOKEN` (hermes-broker only) | create tasks in **active** projects for an allowed agent (`projectId` required), see and cancel **only the tasks it created**, see active projects (reduced data), `/system/status`. Other tasks and inactive projects are 404 |
| `worker` | `CONTROLLER_*_WORKER_TOKEN` | `/internal/*` only, and only tasks of its own agent |

A delegator has no `/internal/*` (403), and there is no API at all for reading or changing tokens, for Docker, for direct database access, or for push and merge.
Each task records `createdBy` (`admin` or `delegator:hermes`). Tasks from before schema v2 are recorded as `admin`.

### Project registry (`projects` table)

| Method | Path | Role | Notes |
|---|---|---|---|
| `GET` | `/projects` | admin (all), delegator (active ones, reduced) | `{ items }` |
| `GET` | `/projects/:id` | admin, delegator (active ones) | |
| `GET` | `/projects/:id/status?refresh=true` | admin, delegator (active ones) | number of tasks, sync state, head of the default branch on GitHub compared with the cache (cached for 60 seconds) |
| `POST` | `/projects` | admin | `{ id, source: "local"\|"github", fullName?, allowedAgents, enabled?, allowCodeChanges?, defaultBranch?, description? }` |
| `PATCH` | `/projects/:id` | admin | `enabled, allowCodeChanges, allowedAgents, defaultBranch, description`, the sync result, `testCommands`, `commitAuthor` (`null` clears it), `commitStyle { mode: off\|auto\|manual, guide? }`, `agentInstructions { rules, forbiddenPaths }` |
| `GET` | `/github/repositories?owner=\|org=` | admin | repository discovery (read-only GitHub API, with paging and rate limits) |
| `GET` | `/internal/projects` | worker | the active projects this agent may use, with the settings the worker needs |

- For a GitHub project, `githubRepositoryId`, default branch, clone URL (without credentials) and visibility come **from GitHub**. A request cannot set the remote URL.
- A new project starts with `enabled: false` and `allowCodeChanges: false`. The same id, the same repository (ignoring case) or the same GitHub id is 409.
- A task needs a project that exists and is `enabled`, and an agent in `allowedAgents` (for admin and delegator alike).
- Discovery returns `complete: false`: only repositories visible with the current credentials (anonymous, token or GitHub App installation).
- Without credentials a private repository looks like a 404, and it is not accessed until credentials are set up on purpose.
- Syncing (clone and fetch) is done by a separate tool, `services/repo-sync`. The Controller has no git.

### Management API (admin and delegator tokens)

| Method | Path | Notes |
|---|---|---|
| `GET` | `/health` | **No authentication.** `{ "status": "ok" }`, or 503 when the database has a problem |
| `GET` | `/system/status` | Controller, database, task counts, last contact of the workers, service probes |
| `POST` | `/tasks` | `{ agent: "claude"\|"codex", instruction, projectId?, model?, effort? }` → 201. Optional header `Idempotency-Key` (8–128 characters). Without `model` and `effort` the agent's defaults are used |
| `GET` | `/tasks?status=&agent=&limit=50&offset=0` | `{ items, total, limit, offset }` (newest first, limit ≤ 200) |
| `GET` | `/tasks/:id` | one task |
| `POST` | `/tasks/:id/cancel` | `{ outcome, message, task }` |
| `GET` | `/agent-defaults` | default `model` and `effort` per agent (null = the CLI's default), when and by whom they were changed, `effortLevels` |
| `POST` | `/agent-defaults/:agent` | `{ model?, effort? }` → 200. A missing field stays, `null` returns to the CLI's default. Applies to tasks created from then on |

**Model and effort**: a task stores its `model` and `effort` when it is created (the requested value, else the agent's default, else null for the CLI's default). Changing a default does not change existing tasks. Effort is `low`, `medium`, `high`, `xhigh` or `max` (Claude `--effort`, Codex `model_reasoning_effort`). Codex's `ultra`, which hands out subtasks by itself, is refused because the workers run unattended. A model name has letters, digits and `. _ : - [ ]`, up to 80 characters, and cannot start with `-` (so it is never read as a CLI option). Whether the model exists is up to the CLI. Kelly passes these values on only when the owner names them, and changes a default only after confirmation (`confirmed_by_user`). They can also be changed at the top of the Dashboard's `/tasks`.

`Idempotency-Key`: when the same creator sends the same key again within `CONTROLLER_IDEMPOTENCY_WINDOW_SECONDS`, no new task is made and the existing one is returned with `200` and `Idempotent-Replayed: true`. The same key with different content is `409`. Requests at the same moment also create only one task (transaction).

`outcome`:
- `canceled`: a queued task was canceled before it ran
- `cancel_requested`: only the **request** to cancel a running task is recorded. It is not `canceled` until the worker confirms that it stopped (`cancel-ack`)
- `cancel_already_requested`: it was requested before (idempotent)

### Worker API (worker tokens)

| Method | Path | Body | Notes |
|---|---|---|---|
| `POST` | `/internal/workers/claim` | – | atomically turns the oldest queued task of this agent into running and returns it, or `{ "task": null }` |
| `POST` | `/internal/tasks/:id/heartbeat` | – | extends the lease. `{ task, cancelRequested }` |
| `POST` | `/internal/tasks/:id/complete` | `{ result }` | → completed |
| `POST` | `/internal/tasks/:id/fail` | `{ error }` | → failed |
| `POST` | `/internal/tasks/:id/cancel-ack` | – | cancel_requested → canceled (only when it really stopped) |

A worker can report only tasks it claimed itself (`claimedBy`). Tasks of the other agent are 404.

### States

```text
queued ──claim──▶ running ──complete──▶ completed
  │                 │   └────fail─────▶ failed
  │                 └─cancel─▶ cancel_requested ──cancel-ack──▶ canceled
  │                                     └── complete / fail (the real result, when it ended before it saw the request)
  └──────cancel──────────────────────────────────────────────▶ canceled
```

The table is in one place, `src/tasks/task-state.ts`, and every change is a compare-and-set: `UPDATE ... WHERE status IN (...) RETURNING *`.

### Leases

- A claim sets `leaseExpiresAt = now + CONTROLLER_LEASE_SECONDS` (300 seconds in Compose), and every heartbeat extends it.
- heartbeat, complete, fail and cancel-ack work **only while the lease is valid** (`lease_expires_at > now`). Afterwards the answer is 409; the worker treats the task as lost and stops.
- `LeaseReaper` runs at the start and then every `CONTROLLER_LEASE_SWEEP_SECONDS` (15 seconds) and turns expired `running` and `cancel_requested` tasks into `failed`, with an `error` that starts with `lease_expired:`.
- An expired coding task is **never run again automatically**, because partial changes may be left. Look at them, then register a new task.

### PowerShell example

```powershell
$t = @{}; Get-Content secrets\controller.env | % { if ($_ -match '^([A-Z_]+)=(.+)$') { $t[$Matches[1]] = $Matches[2] } }
$admin = @{ Authorization = "Bearer $($t.CONTROLLER_ADMIN_TOKEN)" }
$task = Invoke-RestMethod -Method Post http://127.0.0.1:8700/tasks -Headers $admin `
  -ContentType 'application/json' -Body (@{ agent = 'claude'; projectId = 'sandbox'; instruction = 'Tidy up the README' } | ConvertTo-Json)
Invoke-RestMethod "http://127.0.0.1:8700/tasks/$($task.id)" -Headers $admin
Invoke-RestMethod -Method Post "http://127.0.0.1:8700/tasks/$($task.id)/cancel" -Headers $admin
```

## Data

- SQLite file: `/var/lib/controller/controller.db` in the container, in the named volume `personal_ai_controller-data`
- A named volume instead of a Windows bind mount, because file locks and WAL shared memory are not reliable on a shared Windows folder
- PRAGMAs: `journal_mode=WAL`, `synchronous=FULL` (a committed state survives a power cut), `busy_timeout=5000`
- Schema: `src/database/migrations.ts`, version in `PRAGMA user_version`

Backup (a consistent snapshot, also while it is running):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 backup controller
```

> `docker compose down -v` deletes this volume. Never use `-v`.

## Security

- No Docker socket and no code that runs host commands. A `projectId` is only a regular expression match (`^[a-z0-9][a-z0-9_-]{0,63}$`) and a key of the registry, never a path
- Global guard: every route without `@Public()` needs authentication, and one without `@RequireRole()` is for admin only (fail-closed)
- Tokens are compared as SHA-256 digests in constant time. Configuration errors and logs contain no token, and logs contain no instruction text
- Container: user `node` (uid 1000), read-only rootfs, `cap_drop: ALL`, `no-new-privileges`, 512 MB / 1 CPU / 256 pids
- The port is open on `127.0.0.1` only. Workers and Hermes are on different networks, so a worker cannot reach Hermes
- Input: whitelist + forbidNonWhitelisted, instruction ≤ 20,000 characters, result and error ≤ 500,000 characters, JSON body ≤ 2 MB
- `ignore-scripts=true` in `.npmrc`: no install scripts of dependencies (better-sqlite3 ships a prebuilt binary)

## Limits

- No automatic retry, on purpose. After a lost lease, check the workspace and register a new task
- The last contact of the workers is kept in memory and starts over after a restart
- One instance only (SQLite). Changing a token needs a restart. Values from an env_file can be seen with `docker inspect` (Docker secrets would avoid that)
- For every task a worker checks the registry with `GET /internal/projects`. That view has no remote URL; GitHub projects are checked out from the repo-sync cache only (services/worker/README.md)

## Moving to PostgreSQL

Write a `PostgresTaskRepository` that implements `TaskRepository` (an asynchronous interface) and change `useClass` in `tasks.module.ts`. This claim gives the same guarantee:

```sql
UPDATE tasks SET status = 'running', claimed_by = $1, ...
WHERE id = (SELECT id FROM tasks WHERE agent = $2 AND status = 'queued'
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING *;
```

## Development

```powershell
cd services\controller
npx npm@11 ci        # npm 10.9.x on the host fails because of a bug with vitest's peer dependencies
npm run build        # tsc → dist/
npm test             # vitest: unit and e2e (SQLite in memory or in temporary files, nothing external)
```

`npm test` also runs in the Docker build; when it fails there is no image.
