# Test Runner

An **isolated test runner** that produces the evidence for publishing policy A (tests are required). It runs the `testCommands` that an administrator approved in the project registry against **exactly the commit that is up for approval**. The result is the exit code of real processes, not a language model's answer, and it is reported with an HMAC signature.

```
Controller (test_validations) ◀──claim / result── test-runner ── test-internal (internal: no internet)
                                                     │ read-only: worker bundle, publisher export (both 0700, uid 1000 only)
                                                     └ test processes: uid 10001, clean environment, a new checkout per job
```

## Flow
1. A test run is requested, in one of two ways:
   - The Controller requests it when a worker completes a task of a GitHub project (`controller:auto`).
   - An administrator presses **Run tests** in the Dashboard.
   - Either way, the commands are a snapshot of the registry at the time of the request.
2. The runner prepares the commit and then runs all commands in order. A failed command does not skip the rest.
   - It verifies the worker's bundle and manifest (sha256).
   - It verifies the bundle against a trusted copy (the repo-sync export).
   - It checks that head and tree are the requested commit.
   - The checkout copies the objects and has no alternates or hooks.
3. For each command it records: exit code, signal, timeout, duration, sha256 of the output, end of the output.
4. The result becomes evidence (JSON) signed with `HMAC-SHA256(TEST_EVIDENCE_KEY)`. The Controller does not have this key; the publisher verifies the signature.
5. The Controller computes the state again: aborted > failed > skipped > passed. A "passed" that does not fit the exit codes is stored as the lower state.

## Isolation
- The orchestrator runs as root with only CHOWN, SETUID, SETGID, KILL and DAC_READ_SEARCH. Test commands run as uid 10001 without capabilities.
- The token and the evidence key exist only in the environment of the root process and are removed from `process.env` right after the start. Test processes get only PATH, HOME, LANG, CI, BASE_SHA, HEAD_SHA, TASK_ID and PROJECT_ID. They cannot read `/proc/1/environ`.
- `test-internal` is the only network: no internet, and nothing to connect to except the Controller.
- After each command all remaining processes of the sandbox uid are ended. The working directory is deleted every time.
- There is no Docker socket, GitHub credential, worker home or worker clone.

## Installation
```powershell
node services/test-runner/scripts/init-secrets.mjs
#   → controller.env: CONTROLLER_TEST_RUNNER_TOKEN
#   → secrets/test-runner.env: token + TEST_EVIDENCE_KEY (runner only)
#   → secrets/test-evidence.key: the same key (the publisher verifies the signature with it)
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild test-runner
```
Only an administrator can register a project's commands (`testCommands` in `PATCH /projects/:id`), each as `{ name, argv, timeoutSeconds }`. Documentation is no exception: register a command that checks the documents.

## Tests
- `npm test` runs as root inside the Docker build. It covers the uid change, exit codes, timeouts, cleaning up processes, blocked access to credentials and other repositories, and damaged artifacts.
- In the real environment: `services/github-publisher/scripts/e2e-policy.mjs <taskId> tests`.
