# repo-sync

Mirrors registered GitHub projects **read-only**. It does not run all the time (`profiles: [tools]`), only when it is called.
It has no Controller or GitHub credentials and uses only an internet network of its own (`repo-egress`).

```powershell
# Reads the project from the registry → mirrors it → records syncStatus/lastFetchedAt/cachedHeadSha (the admin token is used on the host only)
powershell -ExecutionPolicy Bypass -File services\repo-sync\scripts\sync-project.ps1 -ProjectId hello-world
# Directly
docker compose -f compose.yaml -f compose.workers.yaml -f compose.controller.yaml --profile tools run --rm repo-sync sync --id hello-world --url https://github.com/octocat/Hello-World.git --branch master
```

Cache: the named volume `personal_ai_repo-cache` → `/repo-cache/<projectId>.git` (bare). Mounted at the same path in another container, the Git paths stay valid.

Against a malicious repository:
- Bare repository, **no checkout** → `.gitattributes` filters, LFS smudge, submodules and checkout hooks have no chance to run
- `core.hooksPath=/dev/null`, system and global git settings ignored (`GIT_CONFIG_NOSYSTEM`, `GIT_CONFIG_GLOBAL=/dev/null`), an empty temporary HOME
- https only (`GIT_ALLOW_PROTOCOL`, `protocol.allow=never`), only `https://github.com/<owner>/<repo>` URLs, URLs with user information (a token) refused
- fsck of received objects (`transfer/fetch.fsckObjects`), no credential prompts, a time limit (600 seconds by default) and a size limit (2 GiB by default)
- A regular expression for project ids and no path outside the cache root; an existing directory is reused only when it is a bare repository of the same URL
- non-root (node), read-only rootfs, cap_drop ALL, no-new-privileges, 1 GB / 1 CPU / 128 pids

```powershell
cd services\repo-sync; npx npm@11 ci; npm run build; npm test   # checked with a repository that holds malicious hooks, filters and submodules
```

## Private repositories and exports per agent

```powershell
# 1) With the token ready (below), create the Controller again with the overlay → authenticated discovery and metadata
docker compose -f compose.yaml -f compose.workers.yaml -f compose.controller.yaml -f compose.github.yaml up -d --no-deps controller
# 2) Registering gives authMode=token, enabled=false. Sync → record the state → update the exports
powershell -ExecutionPolicy Bypass -File services\repo-sync\scripts\sync-project.ps1 -ProjectId <id>
# 3) After checking it, activate the project and update the exports
#    PATCH /projects/<id> { "enabled": true, "allowedAgents": ["claude"] }
powershell -ExecutionPolicy Bypass -File services\repo-sync\scripts\provision-exports.ps1
```

- **How the token is passed**: with `--auth token` it is read from `REPO_SYNC_TOKEN_FILE` (`/run/secrets/github_token`). The value goes into `http.<origin>/.extraHeader` through git's environment configuration (`GIT_CONFIG_COUNT/KEY/VALUE`), so it is in no URL, command line, repository config or output. Error messages have the token and its base64 form removed.
- **Error codes**:
  - `auth_required`: no token. It does not fall back to anonymous access.
  - `auth_failed`: an expired or wrong token
  - `not_found_or_no_access`: access withdrawn or no such repository. The existing mirror stays.
  - `limit_exceeded`
- **Limits (environment)**: `REPO_SYNC_MAX_BYTES` (2 GiB), `REPO_SYNC_MAX_CACHE_BYTES` (20 GiB), `REPO_SYNC_MAX_FILE_BYTES` (100 MB)
- **Exports**: `repo-sync export --agent <a> --projects=<id,...>` makes the agent's volume hold exactly that list. Each repository is an independent copy; repositories outside the list are deleted. A worker mounts only its own export, read-only, as `/repo-cache`.
