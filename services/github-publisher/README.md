# GitHub Publisher

Takes the commit of an approved task, **verifies it independently** with trusted Git objects, and prepares its publication on GitHub (branch and draft pull request). It pushes only when a separate publish approval exists and publishing is turned on. It never merges.

```
Dashboard ──"Validate / Dry-run"──▶ Controller (publications table)
                                       ▲  claim / result (publisher token, publisher-internal network)
                                       │
                               github-publisher ──▶ api.github.com (publisher-egress)
                                 │ mounted read-only
                                 ├─ /artifacts/claude, /artifacts/codex   ← git bundle + manifest written by the worker
                                 └─ /repo-exports/<project>.git           ← export made by repo-sync for the publisher
```

## How it works
1. An administrator presses **Validate / Dry-run** on an approved commit in the Dashboard. The Controller accepts the request only when the head SHA is the one of the approved review. A review has at most one open request (a unique index in the database).
2. The publisher claims the request (5-minute lease). An expired lease, after a restart for example, can be claimed again; after three failures the request is failed.
3. After the checks below it sends a structured report to the Controller: `ready` when all pass, `failed` when one does not. The same record goes into its own journal (`/var/lib/publisher/publications.jsonl`).

## Checks (one failure blocks)
| id | What is checked |
|---|---|
| task_completed | the task is completed |
| review_approved | the review is approved, for the requested head, and it is the latest one |
| review_complete | every changed line was shown at approval: patch recorded, nothing cut off, no binary or sensitive files, tree recorded |
| tests_reported | the test evidence, see the policies below |
| target_allowed | a GitHub project that is enabled and has allowCodeChanges on, listed in `PUBLISHER_ALLOWED_REPOSITORIES`, with the same remoteUrl |
| target_branch | `personal-ai/<taskId>` (never the default branch) |
| artifact | the manifest matches the approval (task, agent, project, branch, base, head), the bundle has the right sha256 and size. A copy of the bundle is checked, not the file in the worker's volume |
| trusted_repository | `<project>.git` in the publisher export is a bare repository and its `personal-ai.upstream` is the registry's remoteUrl |
| base_in_repository | the approved base is in the default branch's history of the trusted copy |
| bundle | `git bundle verify` passes (the commits it needs are in this repository, so it holds no objects of another one), with exactly one ref, `refs/heads/<agent>/task-<taskId>` |
| head_matches / tree_matches | the bundle's tip is the approved head and `head^{tree}` the approved headTree |
| base_is_ancestor / linear_history | the base is an ancestor of the head, with only commits directly on top of it and no merges |
| files_match | `git diff --name-status base head` is exactly the file list of the approval screen |
| no_agent_trace | no commit message has a tool trailer |
| remote_repository | id, name and default branch of the GitHub repository are those of the registry. Blocked when a private repository cannot be seen |
| base_current | the head of the remote default branch is the approved base. Otherwise it stops and asks for a new review; it never rebases or merges by itself |
| target_branch_free | the target branch does not exist on the remote yet (otherwise it counts as published twice) |

The checks run in a temporary bare repository in `/tmp` (tmpfs). It reads the trusted copy through `alternates` and fetches the needed commits from the bundle. Hooks, global settings and network protocols are not used.

## Fixed policies
The publisher refuses to start with any other value.
- **POLICY A** `PUBLISHER_REQUIRE_REPORTED_TESTS=true`: evidence signed by the test runner must exist for this commit, every command must have exit code 0, and the commands must be those in the registry now. Test results claimed in a worker's report are no evidence (shown as a warning only).
- **POLICY B** `PUBLISHER_COMMIT_AUTHOR_POLICY=owner`: author and committer of every commit in base..head are the project's commit author, no commit message has a tool trailer, and the head's message is the one recorded at review. A project without a commit author is not published. The approved SHA is pushed as it is (no amend, rebase or rewriting).

### Order of the preflight and reason codes
| Order | Check | Reason code |
|---|---|---|
| 1 | task completed | `TASK_NOT_COMPLETED` |
| 2 | review approved | `REVIEW_NOT_APPROVED` |
| 3 | the commit | `ARTIFACT_INVALID` / `COMMIT_MISMATCH` |
| 4 | tree | `TREE_MISMATCH` |
| 5 | base | `BASE_INVALID` |
| 6 | files, completeness of the review, author | `FILES_MISMATCH`, `REVIEW_INCOMPLETE`, `AUTHOR_CHANGED`, `AGENT_TRACE` |
| 7 | test evidence exists | `TEST_REPORT_MISSING` / `TEST_EVIDENCE_INVALID` |
| 8 | test result | `TEST_FAILED` / `TEST_ABORTED` / `TEST_SKIPPED` / `TEST_COMMANDS_CHANGED` |
| 9 | SHA that was tested | `TEST_COMMIT_MISMATCH` |
| 10 | allowed repository | `REPOSITORY_NOT_ALLOWED` / `REMOTE_REPOSITORY_MISMATCH` |
| 11 | remote default branch | `REMOTE_BASE_CHANGED` / `TARGET_BRANCH_EXISTS` |
| 12 | separate publish approval | `PUBLISH_APPROVAL_REQUIRED` |

Main fields of the report:
- `eligible`: every check except 12 (publish approval) passed.
- `canPublish`: `eligible`, and a valid publish approval exists.
- `reason`: the code of the first check that failed, in the order above. Example: `{ "eligible": false, "reason": "TEST_REPORT_MISSING", "canPublish": false }`

## Approval and publishing
- **Publish authorization**:
  - A record of its own, separate from the review approval.
  - It holds the approver, task, review, repository id, head SHA, test validation id, dry-run id and time.
  - It expires after 30 minutes, can be used once, and an idempotency key handles repeated requests.
  - The Controller checks the same policy again (409 codes).
- **Publish request**:
  - With `CONTROLLER_PUBLISH_ENABLED=false` (the default) it is refused with `PUBLISH_DISABLED`.
  - `PUBLISHER_PUBLISH_BACKEND` is `disabled` by default. `mock` is for tests, and `github` needs the GitHub App.
- **No double publishing**: an approval is used up atomically, and a review has one publication at most (unique index). The publisher's journal also refuses to push a published review again.

### GitHub App
- **Authentication**: the App ID, Installation ID and PEM (Docker secret) make an App JWT. Personal tokens are refused: with `GITHUB_TOKEN` or `GH_TOKEN` set, the service does not start. An installation token is issued for **one repository only**.
  - Reading: `metadata:read`, `contents:read`
  - Publishing: also `contents:write`, `pull_requests:write`
- **Tokens** are cached in memory only and renewed 5 minutes before they expire.
- **Requests**: a repository outside the allow list is refused before GitHub is called. 5xx responses are tried again, and a rate limit is waited for, up to a limit.
- **Audit log**: `github-audit.jsonl` records issued tokens, requests and pushes, never the value of a token.
- **Writer**: pushes the commit objects of the verified repository as they are to `personal-ai/<task>` and opens a draft pull request.
  - The credential is passed only as an extraHeader in the environment of the git process, so it is in no URL, setting or log.
  - It never force-pushes. Asking for the same commit again does nothing (idempotent).

## Installation
```powershell
node services/github-publisher/scripts/init-secrets.mjs      # CONTROLLER_PUBLISHER_TOKEN + secrets/publisher-controller.token
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild github-publisher
powershell -ExecutionPolicy Bypass -File services\repo-sync\scripts\provision-exports.ps1   # with the publisher export
```
For a task that ended before workers wrote artifacts, make the artifact inside the worker:
```powershell
docker exec personal_ai-codex-worker-1 node /opt/agent-worker/export-artifact.js --task <taskId> --project <projectId> --base <baseSha>
```

## Tests
- `npm test` (part of the Docker build): local bare "remote" repositories, a repo-sync export, worker bundles, a fake GitHub reader and a mock GitHub HTTP API.
- `node services/github-publisher/scripts/e2e-dry-run.mjs <taskId> --expect ready|failed`: makes the request in the real Dashboard and checks the publisher's verdict.
- The whole policy in the real environment:
```powershell
node services/github-publisher/scripts/e2e-policy.mjs <taskId> state tests dry-run authorize dry-run publish
```
