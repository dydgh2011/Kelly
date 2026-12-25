# Admin Dashboard

The administrator's screen of Personal AI OS (Next.js 16.4.3 / React 19.3.1). The Next.js server calls the Controller and the other services on the browser's behalf (a BFF); the browser never reaches them or their tokens.

```
browser ──(HttpOnly session cookie)──▶ dashboard:3000 (127.0.0.1:8710)
                                     │  Bearer CONTROLLER_DASHBOARD_TOKEN (Docker secret, read on the server only)
                                     ▼  admin-internal network (only the Controller and the Dashboard)
                                  controller:3000
```

## Installation

```powershell
# 1) Create the secrets: prints no values and never overwrites one
node services/dashboard/scripts/init-secrets.mjs
#    - adds CONTROLLER_DASHBOARD_TOKEN to secrets/controller.env
#    - secrets/dashboard-controller.token: mounted in the Dashboard only
#    - secrets/dashboard-admin.hash: scrypt hash, mounted in the Dashboard only
#    - secrets/dashboard-admin.password: the generated first password. Open it yourself; it can be deleted afterwards (never mounted)

# 2) Create the Controller again once so that it reads the new token, then start the Dashboard
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild controller
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild dashboard
```

Open http://127.0.0.1:8710 in a browser. The user name is `owner` (`DASHBOARD_ADMIN_USER` changes it).

To change the password, run this and restart the Dashboard. The restart ends all sessions.

```powershell
'a-new-password-of-12-or-more' | node services/dashboard/scripts/init-secrets.mjs set-password
docker restart personal_ai-dashboard-1
```

## Screens

| Path | Content |
|---|---|
| `/` | state of the Controller, its database, Hermes (probed by the Controller) and the Claude and Codex workers, number of tasks, reviews that wait, response time. An unknown value is `unknown`; CPU, RAM, GPU and disk are "not collected" |
| `/kelly` | Kelly's record (read only): for each message, what was said → which tools were called with which values → why something was blocked → what really changed → Kelly's answer. The reason at the top is chosen by code from the record (`causesOf` in `src/lib/kelly.ts`). The "Problems" view shows answers that did the opposite, claimed something else, did only part, were blocked, failed, found it already done, or never finished. The files are written by `turn_log.py` in the Hermes plugin; only `data/hermes/personal-ai/turns` is mounted, read-only (`KELLY_TURNS_DIR`). It shows the last 12 MB at once and never shortens the files |
| `/tasks` | filters for agent, project and status, paging, refresh every 5 seconds |
| `/tasks/:id` | instruction, result or error, branch, base and commit SHA, duration, changed files, cancel |
| `/projects` | the registry, with the settings of each project (never credentials) |
| `/reviews` | reviews by state |
| `/reviews/:id` | diff per file, warnings, confirmation step (`?confirm=approve`), approve or reject, history, **Publication**: Validate / Dry-run, results of the checks, planned branch and pull request |
| `/learning` | study roadmaps, assignments, mastery and the study schedule (services/learning) |
| `/ai-usage` | use of the free quotas, tokens, errors and cost (services/llm-gateway, read only) |
| `/knowledge` | the knowledge store as a graph, with corrections by the owner (services/knowledge) |
| `/services` | the service map (services/service-map, read only) |

## Security

- **Session**: a random 32-byte id, sent only as a cookie (`HttpOnly; SameSite=Strict; Path=/`). It ends after 30 minutes without use or 8 hours, and at once with a logout.
  - Sessions are kept in `/var/lib/dashboard/sessions.json` (volume `dashboard-data`, mode 600), so a login survives a restart or a new container.
  - The file holds no cookie value, only its HMAC (`h`), the user, and the times of creation and last use. The CSRF token is not stored but computed each time.
  - The HMAC key comes from the hash of the admin password + the admin's name + `DASHBOARD_SESSION_EPOCH`. Changing one of them ends every session (the hash file is read again every 5 seconds).
  - The time of last use is written at most once a minute. After a restart a session can end up to a minute early, never late.
  - A damaged or unreadable file means "no sessions" (log in again). With `DASHBOARD_SESSION_FILE=none` sessions stay in memory.
- **CSRF**: every POST that changes something needs the CSRF token of the session, and `Origin`/`Sec-Fetch-Site` must be the same origin. The login refuses cross-site requests.
- **Login limit**:
  - What failures are counted by:
    - without a device cookie: by IP, and separately by "user on an unknown device"
    - with a device cookie: by that device only
    - 5 failures in 15 minutes lock any of these
  - The device cookie (`pai_device`) is given after a successful login, signed with an HMAC key derived from the password hash, valid for 30 days, and sent only to `Path=/api/auth/login`.
  - Effect: with Docker's port mapping every connection comes from the same gateway IP, and still a local attacker cannot lock out the owner's browser.
  - A new password makes every device cookie invalid.
- **Client IP**:
  - `server-entry.cjs` takes the address of the TCP peer as the client IP and removes `X-Forwarded-*`, `X-Real-IP` and `Forwarded` headers sent by the client.
  - They are used only when the request comes from a proxy listed in `DASHBOARD_TRUSTED_PROXIES`, and then only the last entry, which that proxy added.
  - Next.js by itself would keep the client's `X-Forwarded-For`.
- **Audit log**: `/var/lib/dashboard/audit.log` (volume `dashboard-data`) records logins, logouts, cancels, approvals and rejections, with their failures. Passwords, tokens and diffs are never in it.
- **Rendering**: diffs and commit messages are React text nodes; `dangerouslySetInnerHTML` is not used. CSP, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: same-origin` and `Cache-Control: no-store` are set.
- **Approval**:
  - The confirmation step shows the project, base, head and list of files. The checkbox is required, and the headSha seen on screen is the one that is sent.
  - When the Controller refuses a wrong SHA or a second decision with 409, the screen shows the reason.
  - An approval is a record only. It does not push, merge or open a pull request.
- **Patches of private repositories**: the Controller gives a patch only to an admin credential, and the Dashboard shows it only to the logged-in administrator.
- **Container**: non-root (uid 1000), read-only rootfs, `cap_drop: ALL`, `no-new-privileges`, no Docker socket, no repository volumes, port on 127.0.0.1 only.

Behind HTTPS (Tailscale or a reverse proxy) set `DASHBOARD_COOKIE_SECURE=true`. The proxy must pass `Host` on unchanged and overwrite `X-Forwarded-For`.

## Tests

```powershell
cd services/dashboard; npm test          # unit tests (also part of the Docker build)
node services/dashboard/scripts/e2e.mjs  # against the running Dashboard and Controller (read only)
node services/dashboard/scripts/e2e.mjs --approve <taskId> --reject <taskId>   # records real decisions (changes the Controller's database only)
node services/dashboard/scripts/e2e.mjs --confirm-only <taskId>                # stops right before the decision
```

## Adding a module

Add one entry to `src/modules/registry.ts` and create the route `src/app/(admin)/<module>/`. Navigation and permissions come from this list. No plugin code is loaded at run time.

## The first password file (`secrets/dashboard-admin.password`)
The container does not use this file (only the hash is mounted). It is needed only for handing over the first password, and by the E2E scripts when the environment variable is not set.

To remove it safely:
1. Save the password in a password manager.
2. Log in once in the browser. This also creates the device cookie.
3. Delete the file with `Remove-Item secrets\dashboard-admin.password`.
4. From then on, set `$env:DASHBOARD_E2E_PASSWORD` before running the E2E scripts.

A forgotten password is replaced with `set-password` (see Installation).

Note: `mode 0600` has no effect on Windows. The `secrets\` folder inherits the default ACL of the D: drive, so other local accounts can read it.

## CSRF in real browsers
- `Referrer-Policy` is `same-origin`. With `no-referrer`, browsers send `Origin: null` with every form POST, and the origin check would refuse every approval.
- `Origin: null` is accepted only when the browser also sends `Sec-Fetch-Site: same-origin`. The CSRF token of the session is always required.
- A refused POST does nothing and sends the user back (303 with the header `X-PAI-Rejected`).
  - Failed CSRF check: back to the same screen with an error message.
  - No session or an expired one: to the login screen, which asks to log in again.
- Check in a real browser: `npm install --prefix services/dashboard/browser-test`, then `node services/dashboard/browser-test/approval.mjs <test task to approve> <test task to reject>` (uses Edge, only for reviews made for this test, restarts the Dashboard once).

## Texts

Every text on screen is English and lives in one typed dictionary, `src/i18n/en/*.ts`, without an npm dependency.

- Server code, client components and tests all use `import { en } from '@/i18n'`. A text with a value in it is a small function (`` (n) => `${n} min ago` ``). A key that does not exist is a compile error.
- **Messages after an action**: a route handler puts a sentence of the dictionary into `?ok=` or `?error=`, and `<Flash>` shows it as it is. The CSRF and session messages of the middleware (`src/proxy.ts`) come from the same dictionary.
- **Dates and numbers**: `src/i18n/format.ts` (`en-US`). Each screen keeps its time zone (America/Toronto or UTC). `en-CA` is used only for computing `YYYY-MM-DD`.
- **Not in the dictionary**: sentences sent by other services (`message` of the Controller, Learning and the knowledge store, texts of the service map), what the owner typed, texts written by an AI, the audit log, and state codes (`running`, `awaiting_approval` and others, which are also filter values). Errors that come with a code are looked up by the code (`publication.reasons`, `learnFlash.codes`, `svc.findingTitles`). Connection errors made by the Dashboard itself have the code `local` (`errorText` and `backendMessage` in `ui.tsx`).
- Long texts must not overflow buttons, table headers and chips at 390 px; `globals.css` and the learning CSS have rules for line breaks.
