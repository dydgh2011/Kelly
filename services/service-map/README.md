# Service map collector

Writes the snapshot that the Dashboard's service map reads. It runs **on the host**: it needs the Docker CLI, and no container gets the Docker socket.

```text
compose config · docker inspect · catalog.mjs
rules.mjs (allow lists in the source code) · calls.mjs (docker logs, gateway totals) ─▶ collect.mjs (host) ─▶ data/service-map/service-map.json ─▶ Dashboard (read only)
```

## Running it

```powershell
node D:\personal_ai\services\service-map\collect.mjs
```

- The Compose files of the project (`personal_ai`) come from `docker compose ls`; there is no separate list to keep.
- Options: `--project <name>`, `--out <file>`, `--stdout` (print instead of writing), `--no-calls` (do not count recent calls).
- The result is written to a temporary file and renamed, so the Dashboard never reads half a file.
- When Docker is off it fails and leaves the earlier file. The Dashboard sees from an old `generatedAt` that collecting has stopped.

## What is in the snapshot and what is not

| In | Not in |
|---|---|
| service name, description, layer, image name | **values** of environment variables |
| networks and whether they are internal, ports, volumes (paths inside the project as relative paths) | build args, labels, command, entrypoint |
| **names** of secrets | paths and contents of secret files |
| **names** of URL variables that point to another service (such as `CONTROLLER_URL`) | the URLs themselves, outside addresses |
| state (running, health, start time, restarts, exit code) | everything else from `docker inspect` |

It is an allow list: only the needed fields are copied, so a new field in Compose cannot leak by itself.

## Two kinds of connection

- **links** (calls): an environment variable with the value `http://<other service>:port` means that the service calls the other one.
- **reachable**: two services on the same network can reach each other.
- Where they do not agree, there is an entry in `findings`:
  - `link-unreachable` (warning): it calls a service it cannot reach. This is broken.
  - `reachable-unused` (info): it can reach a service it never calls. This access could be removed.

## Other findings

| code | Level | Meaning |
|---|---|---|
| `port-exposed` | danger | a port is open beyond 127.0.0.1 |
| `not-running`, `unhealthy` | warning | the container is missing or stopped, or its health check fails |
| `internal-has-internet` | warning | the name is `*-internal` but it is not `internal: true` |
| `writable-root`, `caps-kept` | info | not read-only, or not all capabilities dropped |
| `uncatalogued`, `catalog-extra` | info | `catalog.mjs` and Compose differ |

## Allowed operations per connection (`rules.mjs`)

These are not written by hand. The **table each service really checks** is read from the source code in the repository and attached to the connection (`links[].allowed`). The collector reads the repository it is in (`services/service-map/../..`), which on the running system is `D:\personal_ai`, the code the stack was started from.

| Connection | Read from | Who enforces it |
|---|---|---|
| hermes → hermes-broker | `ROUTES` in `hermes-broker/src/broker.ts` (with helpers such as `plannerRoutes()`) | the receiver (broker) |
| hermes-broker → controller, planner, knowledge, school, learning | `target` in the same `ROUTES` | the sender |
| hermes-broker, school, dashboard → knowledge | `CLIENT_ROUTES` and the `clients` of each route in `knowledge/src/api.ts` | the receiver |
| hermes, learning, school, dashboard → llm-gateway | `CLIENT_RIGHTS` in `llm-gateway/src/config.ts` (purposes, `/usage`, `/control/paid`); it also checks that `gateway.ts` still enforces them | the receiver |
| dashboard, workers, github-publisher, test-runner, hermes-broker → controller | `@RequireRole` in `controller/src/**/*.controller.ts` (admin when missing); role ↔ service from `token-registry.ts` and `app-config.ts` | the receiver |
| dashboard → learning | NestJS controllers and route decorators in `learning/src/**`; the Dashboard has the owner's rights | the receiver |
| every caller → notifier | event types (`PAYLOAD`) in `notifier/src/notifier.ts`; callers are not distinguished | the receiver |

- Only names, methods and path shapes go in. Variable parts become `:id`, `:project` or `{claude|codex}`. Keys, tokens and values of environment variables are never read.
- Each parser checks that it read as many entries as the code has and fails otherwise, so a map never becomes smaller without notice. A failed parser is reported as `rules-extract-failed`; the others still work.
- The tests read the **real source** and check known routes (`tasks.create`, `planner.day`, `POST /internal/workers/claim` for workers) and safety properties (Hermes cannot approve, reject or publish; the Dashboard's knowledge key can only edit). Changing a route means changing the test too.

## Recent calls (`calls.mjs`)

Counts the last 24 hours per connection (`links[].calls`) and, where possible, per operation. **Only counts and status codes** are kept.

| Source | How | Connections counted |
|---|---|---|
| hermes-broker log | `docker logs --since 24h` → only `op` and `status` of each request line | hermes → broker, and broker → controller, planner, knowledge, school (Kelly's requests passed on) |
| knowledge, planner and notifier logs | the same way: `client` (caller name) + `op` + `status` | every other connection to these services (school → knowledge, planner → notifier, the broker's messages) |
| `calls` table of llm-gateway | `docker exec` opens a **read-only** SQLite connection in the gateway container and runs only `SELECT client, alias, outcome, COUNT(*) … GROUP BY` | hermes, learning, school → llm-gateway, per purpose |

- `/usage/series` of the gateway is not used: it needs a caller key, and the collector never reads keys. The `docker exec` query returns only totals (caller, purpose, success or failure, count), never prompts, error texts or token counts.
- The gateway's numbers count **provider calls**: a request that tries two free routes counts as 2.
- Paths, ids, bodies and error texts of a log line are thrown away as soon as it is read. Health checks are not counted.
- A connection without a source has no `calls` at all (not measured). `0` means "looked and found none". Examples: dashboard → controller (the Controller has no request log), dashboard → llm-gateway (the `calls` table holds chat calls only).
- The broker's own background calls (watching tasks in the Controller) are not in its log and not in broker → controller.
- When one source fails (a stopped container, for example) it is reported as `calls-unavailable` (info) and the others are still counted. It takes about 2 seconds on the real stack.

| code | Level | Meaning |
|---|---|---|
| `rules-extract-failed` | warning | the allowed operations could not be read from the code (the parser did not keep up with a change) |
| `call-outside-rules` | warning | an operation outside the allow list succeeded (the running code may differ from the repository) |
| `link-no-rules` | info | there is no parser for this connection |
| `calls-unavailable` | info | the calls of that service could not be read |

The snapshot `version` is still 1. The later fields (`links[].allowed`, `links[].calls`, `callWindow`) are optional: an older Dashboard ignores them, and the new one can draw an older snapshot.

## Changing a service's description

`SERVICES` in `catalog.mjs` holds the title, layer (`LAYERS`), description and outside connections (name and purpose only) of each service. No addresses, keys or account names.

## Tests

```powershell
node --test D:\personal_ai\services\service-map\collect.test.mjs
```
