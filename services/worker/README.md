# Agent Worker (polling client)

A long-running Node.js process inside the worker container. It fetches (pulls) the tasks of its agent from the Controller, runs the coding CLI (Claude Code or Codex) and reports the result. It has no runtime dependencies (Node 22 built-in modules only).

```text
loop:  POST /internal/workers/claim ──(none)──▶ wait 5 seconds
          │ task
          ▼
       workspace.prepare      checks /workspace/<projectId> → .worktrees/<taskId> (branch <agent>/task-<taskId>)
          ▼
       claude -p … | codex exec --json … -   (stdin = instruction, no shell)   ◀── heartbeat every 10 seconds (extends the lease, sees a cancel request)
          ▼
       workspace.finalize     commits the changes on the task branch (success, failure or cancel; nothing is deleted)
          ▼
       complete | fail | cancel-ack   (the result is agent-worker/v1 JSON)
```

## Structure

```text
src/
├── main.ts               configuration → builds the parts → handles SIGTERM
├── worker.ts             poll loop, backoff, recovers an interrupted task after a restart
├── executor.ts           one task: workspace → CLI + heartbeat → commit → report (the same for every agent)
├── controller-client.ts  client of the /internal API (Bearer token, knows which errors can be retried)
├── process-runner.ts     spawn(shell:false), closes stdin after the instruction, time and output limits, SIGTERM→SIGKILL for the process group
├── workspace.ts          checks the projectId, worktree and branch, commit (hooks off, no merge or push)
├── project-settings.ts   checks the project's settings, builds the project prompt, reads the commit style
├── state.ts              single-instance lock, record of the current task, local reports
├── backoff.ts / logger.ts / config.ts
├── runners/
│   ├── agent-runner.ts   the AgentRunner interface + allow list for environment variables
│   ├── claude-runner.ts  arguments for Claude Code and reading its JSON result
│   └── codex-runner.ts   arguments and permission profile for codex exec and reading its JSONL events
└── testing/              FakeController (an in-memory server with the real API contract), helpers
test-fixtures/fake-claude.mjs   a mock CLI with the output format of Claude Code
test-fixtures/fake-codex.mjs    a mock CLI with the format of codex exec --json (waits for the end of stdin)
scripts/submit-task.ps1         submits a task from PowerShell, waits and shows the result
scripts/verify-worker.ps1       checks a running worker (-Agent claude|codex; -RealTask makes one real call)
scripts/codex-sandbox-probe.mjs tries to break out of the sandbox inside codex-worker (no model call)
```

## Permissions of Claude Code (checked with Claude Code 2.1.310)

```text
claude -p --output-format json --restricted --tools Read,Edit,Write,Glob,Grep
       --permission-mode acceptEdits --permission-prompts none --strict-mcp-config
       --disable-slash-commands --session-id <taskId> --append-system-prompt <notes for unattended runs>
```

| Option | Effect |
|---|---|
| `--restricted` | removes tools that run code (Bash and others) and WebFetch, keeps the file tools inside the working directory, ignores user and project settings, refuses a bypass, and asks a person before writing git or settings files |
| `--tools` | writable project: `Read,Edit,Write,Glob,Grep` / read-only project: `Read,Glob,Grep` |
| `--permission-prompts none` | anything that needs approval is refused at once instead of waiting (reported as `permissionDenials`) |
| `--strict-mcp-config`, `--disable-slash-commands` | no MCP servers, skills or commands |

Not used: `--dangerously-skip-permissions`, `bypassPermissions`, `--bare` (it would use only an API key instead of OAuth).
The CLI's environment is an allow list (HOME, PATH, LANG and a few more), so `CONTROLLER_WORKER_TOKEN` and `ANTHROPIC_API_KEY` are not passed on.
The instruction goes in through stdin, not argv, so a sentence that starts with `--` is never read as an option.

## Permissions of Codex (checked with codex-cli 0.164.0)

```text
codex exec --json --color never --ephemeral --ignore-user-config --ignore-rules
     -c default_permissions="agent-worker" -c permissions.agent-worker={…}
     -c approval_policy="never" -c web_search="disabled" (+ update check/analytics/feedback/history off)
     --disable apps,plugins,remote_plugin,hooks,browser_use,computer_use,image_generation,
               daemon_auto_start,skill_mcp_dependency_install,tool_suggest,goals,memories
     -C <worktree> [--model <WORKER_MODEL>] -          ← the instruction is stdin, which is closed afterwards
```

The permission profile `agent-worker` (enforced by bubblewrap + seccomp, for shell commands and apply_patch alike):

| Path | Access |
|---|---|
| the task's worktree (`:workspace_roots`) | write (read in a read-only project). `.git`, `.codex` and `.agents` inside it are read-only |
| `:minimal` (/usr, /bin, /etc and what tools need to run) | read |
| everything else (`:root`), `/tmp`, `$TMPDIR` | denied, including `~/.codex/auth.json`, the worker's state, the main checkout and other worktrees |
| network | blocked (a network namespace of its own) |

- Commands run by the model are in a pid namespace of their own and cannot see the worker process or its environment (`CONTROLLER_WORKER_TOKEN`).
- The git metadata of a worktree is in the `.git` of the main checkout, so Codex cannot use git. The worker makes the commit.
- Not used: `--dangerously-bypass-approvals-and-sandbox`, `danger-full-access`, `--dangerously-bypass-hook-trust`, an API key.
- The JSONL does not name the model. Without `WORKER_MODEL` the report says `model: "cli-default"`.

**bubblewrap in Docker:** Docker's default seccomp profile blocks user namespaces, and the Codex sandbox cannot start (`bwrap: No permissions to create a new namespace`). Only codex-worker gets `images/coding-worker/seccomp/codex-worker.json` (Docker's default profile + `clone/unshare/mount/umount2/pivot_root`). There are no added capabilities and no privileged mode; the container still has `cap_drop: ALL` and `no-new-privileges`. To make the profile again: `node images/coding-worker/seccomp/build-codex-profile.mjs`.

**arg0 warning:** `failed to clean up stale arg0 temp dirs` was a harmless warning, because a Windows bind mount does not support flock. `~/.codex/tmp` is a tmpfs now.

Sandbox check (no model call; `codex sandbox` with the runner's own arguments):

```powershell
Get-Content -Raw services\worker\scripts\codex-sandbox-probe.mjs | docker exec -i personal_ai-codex-worker-1 node -
```

## Keeping tasks apart

- **The Controller's registry decides which projects are allowed.** The worker asks `GET /internal/projects` for every task.
  - A project that is not listed (unknown, inactive or for the other agent) is reported as failed without running the CLI.
  - `allowCodeChanges` decides whether it may write.
  - When the registry cannot be read, nothing runs (fail-closed). A change in the registry applies from the next task, without a restart.
- `WORKER_PROJECTS` and `WORKER_WRITABLE_PROJECTS` are an **additional limit**, only when they are set (not by default).
- Local projects: a regular expression for the projectId → `realpath` must be inside `/workspace` (no escape through a symlink) → it must be the root of a git repository.
- A task without a `projectId` fails without running the CLI.
- A writing task runs only in its own worktree, `/workspace/.worktrees/<taskId>` (branch `claude/task-<taskId>` or `codex/task-<taskId>`). The main checkout is never touched.
- When the worktree of a task exists already, it refuses to run (no task runs twice).
- The worker makes the commit itself (`core.hooksPath=/dev/null`, `--no-verify`). It **never merges, pushes or deletes a worktree**.
- A missing `sandbox` is created at the first start with `git init -b main` and a README commit.

### Settings per project (`src/project-settings.ts`)

- `agentInstructions.rules` is added **after** the fixed prompt (`UNATTENDED_PROMPT`): for Claude with `--append-system-prompt`, for Codex in front of the task in stdin.
- `agentInstructions.forbiddenPaths`: right before the commit, the changed paths are compared with the base commit. When one matches, the worker runs `git reset`, **commits nothing** and reports the task as failed (`workspace.blockedPaths`). Reading them cannot be blocked, only asked for in the prompt.
- `commitStyle`: `auto` reads the last 50 subjects up to the task's base commit (read only) and code describes the style in fixed sentences. The repository's own commit texts never go into the prompt (only into the report, `workspace.commitStyle.examples`). `manual` uses the given `guide`. When the agent ends with a line `COMMIT_MESSAGE: …`, that line (up to 100 characters) becomes the subject of a successful task, unless it names an agent or a tool. `off` (the default) uses the worker's own message.
- `commitAuthor`: author and committer of the task's commits (POLICY B). Without it the commits are made as `<agent>-worker`, and the project cannot be published.
- A value outside its limits stops the task (fail-closed). A Controller that does not send these settings counts as "nothing set".

### GitHub projects (registry `source: github`)

```text
/repo-cache/<id>.git                 bare mirror made by repo-sync (mounted read-only in the worker)
   │ file:// fetch (objects are copied, no alternates or hard links)
/workspace/repos/<id>.git            bare repository of this worker, remote branches are refs/remotes/origin/*
   │ worktree add <cachedHeadSha>
/workspace/.worktrees/<taskId>       task branch <agent>/task-<taskId>, with the result commit
```

- **Conditions**: `syncStatus=synced`, `cachedHeadSha` is in the cache, the cache is a bare repository inside the cache root, size ≤ `WORKER_MAX_REPO_BYTES`. If one does not hold, the task fails without running the CLI.
- **Git URLs and paths** are never taken from the task or the registry. A repository is chosen by its project id only.
- **Security settings**: `core.hooksPath=/dev/null`, `core.symlinks=false` (a symlink becomes a normal file with the link text), submodules are not initialized, fsck, `GIT_ALLOW_PROTOCOL=file`, global and system git settings are ignored. The report counts symlinks and submodules in `workspace.notes`.
- **Results are kept**: a failed or canceled task is also committed on its branch. Nothing is written to the default branch, the cache or GitHub (the worker has no GitHub credentials).
- **Why not `--shared`**: after a forced update or gc of the cache, objects borrowed through alternates would be gone and task commits could break. There is one independent repository per worker (Hello-World: 68 KB in the cache, 124 KB in the worker), and a task adds only a worktree.

On the host: `D:\personal_ai\workspaces\claude\.worktrees\<taskId>\` and `D:\personal_ai\workspaces\codex\.worktrees\<taskId>\`.
Claude and Codex have separate homes (logins) and separate `/workspace` folders (`data/{claude,codex}-home`, `workspaces/{claude,codex}`).
The `.git` file of a worktree points to a path in the container (`/workspace/...`), so run git inside the container:

```powershell
docker exec personal_ai-claude-worker-1 git -C /workspace/sandbox log --oneline --all --graph
```

## Failures

| Situation | What happens |
|---|---|
| Controller cannot be reached (claim) | tries again with exponential backoff and jitter (0.5 to 60 seconds) and logs when it is back |
| a heartbeat fails once | only a warning, the task goes on, next try at the next interval |
| heartbeat 409/404 (lease expired, task lost) | stops the CLI and reports nothing (`lost`) |
| cancel request (`cancelRequested`) | SIGTERM to the CLI's process group → SIGKILL after 10 seconds → commits the changes → `cancel-ack` |
| time limit (30 minutes by default) | stops the CLI → `fail` (`timedOut: true`) |
| the report fails (5xx, network) | up to 8 tries with backoff. It is kept in `~/.agent-worker/reports/<id>.json` in any case |
| the worker stops normally (SIGTERM) | stops the CLI → commits → `fail` (`interrupted`) |
| the worker is killed (SIGKILL, out of memory, power cut) | after a restart it reads `current-task.json`, commits and reports `fail` (`interrupted`). The task is not run again |
| the worker never comes back | the Controller marks the task `failed` (`lease_expired:`) after the lease (300 seconds) and does not queue it again |
| a second worker process | refuses to start because of `~/.agent-worker/worker.lock` |

## Report format (JSON text in `result` or `error`)

```json
{
  "format": "agent-worker/v1", "taskId": "…", "agent": "claude", "workerId": "claude-worker", "attempt": 1,
  "outcome": "completed | failed | canceled | interrupted",
  "message": "the final answer of the agent, or the reason of the failure",
  "exitCode": 0, "signal": null, "durationMs": 8948, "timedOut": false, "stdoutTruncated": false,
  "stderrTail": "…the last 4000 characters…",
  "agentDetails": { "subtype": "success", "numTurns": 3, "sessionId": "<taskId>", "permissionDenials": [], "tokens": {…} },
  "workspace": { "projectId": "sandbox", "mode": "write", "path": "/workspace/.worktrees/<id>",
                 "branch": "claude/task-<id>", "baseCommit": "…", "commit": "…",
                 "changedFiles": [{ "status": "A", "path": "index.html" }] },
  "workspaceError": null
}
```

## Configuration (compose.workers.yaml)

| Variable | Default | Meaning |
|---|---|---|
| `CONTROLLER_URL`, `CONTROLLER_WORKER_TOKEN` | (required) | `secrets/<agent>-worker.controller.env` |
| `WORKER_AGENT` | `claude` | which runner |
| `WORKER_PROJECTS` / `WORKER_WRITABLE_PROJECTS` | (not set) | additional limit on top of the registry |
| `WORKER_REPO_CACHE` | `/repo-cache` | the repo-sync cache (mounted read-only) |
| `WORKER_MAX_REPO_BYTES` | 1 GiB | a larger cache is refused |
| `WORKER_POLL_INTERVAL_SECONDS` | `5` | time between claims when there is no task |
| `WORKER_HEARTBEAT_SECONDS` | `10` (compose) | heartbeat interval, which is also how long a cancel request takes to be seen. Must be shorter than a third of the lease |
| `WORKER_TASK_TIMEOUT_SECONDS` | `1800` | time limit per task |
| `WORKER_MAX_OUTPUT_BYTES` | 2 MiB (codex in compose: 8 MiB) | how much stdout is kept. Beyond it, one half from the start and one from the end (the final result is at the end) |
| `WORKER_MODEL` | (the CLI's default) | `--model`. A `model` in the task comes first (see below) |
| `WORKER_AGENT_COMMAND` | `["<agent>"]` | the program (JSON array, for tests) |

**Model and effort per task**: the Controller puts `model` and `effort` into the task (the owner's default or a request for this task, else null). The worker checks them again in `src/runners/run-options.ts`, and a wrong value fails the task without starting the CLI. Claude gets `--model` and `--effort`, Codex `--model` and `-c model_reasoning_effort="…"`. The values really used are in the report under `run`. Changing a default needs no new worker container.

Adding a project (no restart of the workers):
- GitHub: `POST /projects` → `services\repo-sync\scripts\sync-project.ps1 -ProjectId <id>` → `PATCH /projects/<id>` `{ "enabled": true, "allowCodeChanges": true }`
- local: register and enable it, and put a git repository into `workspaces/<agent>/<id>` of each worker.

## Development

```powershell
cd services\worker
npx npm@11 ci
npm run build
npm test          # node:test, mock CLIs + FakeController, no model calls (also part of the Docker build)
```

## Adding an agent

Implement `AgentRunner` (`buildInvocation`, `interpret`) in `runners/<agent>-runner.ts` and connect it in `createRunner` in `main.ts`. Everything else (poll loop, heartbeat, cancel, workspace, lock, recovery, report) is shared. Codex was added this way.
