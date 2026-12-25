# hermes-broker

The Hermes tools authenticate with `X-Broker-Key` and call `http://hermes-broker:8080`. The broker checks each request against fixed routes and adds the credential of the service it calls. It starts only with a valid client key file. `GET /health` is open for health checks. The Controller delegator token exists only in the broker.

Allowed routes (the broker answers anything else with 404/405 itself and passes nothing to the Controller):

| Method | Path | Notes |
|---|---|---|
| GET | `/health` | the broker itself |
| GET | `/system/status` | |
| GET | `/projects`, `/projects/:id`, `/projects/:id/status?refresh=` | the Controller shows active projects only |
| GET | `/tasks?status&agent&limit&offset`, `/tasks/:uuid` | query fields are allow-listed and validated |
| POST | `/tasks` | only `{agent, projectId, instruction}`, instruction ≤ 20,000 characters, body ≤ 64 KB. Without an Idempotency-Key, one is made from a hash of the content |
| POST | `/tasks/:uuid/cancel` | |

- `BROKER_CLIENT_KEY_FILE` names the key file, by default `/run/secrets/broker_client_key`. `services/hermes-broker/scripts/add-client-key.mjs` only creates a file that does not exist. Code that runs in Hermes as the same Unix user may be able to read the file.
- Limits on new tasks: `BROKER_SUBMIT_PER_MINUTE` (5), `BROKER_SUBMIT_PER_HOUR` (30). A repeated request (200 replay) does not count.
- A token string in a response is replaced with `[redacted]` (as a safeguard). The audit log is one JSON line per request: task id, agent, project, length of the instruction (never its text), status code.
- Node 22 built-in modules only, non-root, read-only rootfs, cap_drop ALL, 128 MB / 0.5 CPU / 64 pids, no host port.

## Planner routes

`/planner/...` passes on only the planner's fixed routes, with `X-Planner-Key` (`plannerRoutes` in `src/broker.ts`). Among them:

- `POST /planner/todos/:uuid/schedule`, `POST /planner/reports`, `GET /planner/pace?days=`, `GET /planner/agenda?days=`
- `GET /planner/time/resolve?date=&anchor=&event=&offset=` (read only), `POST /planner/alarms`, `GET /planner/alarms?status=&limit=`, `POST /planner/alarms/:n/cancel`, `POST /planner/changes/:n/restore`
- `POST /planner/items/:id/update` (the id is a block UUID or a Google event id), `POST /planner/items/retime`, `POST /planner/reflow`, `POST /planner/travel`, `POST /planner/travel/apply`, `POST /planner/changes/undo`

Writes (POST) are limited to 30 per minute; an overlap preview that writes nothing (`"dryRun": true`) does not count.

## Learning queries and schedule proposals

| Method | Path |
|---|---|
| GET | `/learning/domains`, `/learning/roadmaps`, `/learning/roadmaps/:uuid` |
| GET | `/learning/schedule/status` |
| GET | `/learning/schedule` (optional `date=YYYY-MM-DD`, `period=day\|week`) |
| POST | `/learning/schedule/propose` (only `date` and `period`) |

A deployment sets `LEARNING_URL=http://learning:3000` and `LEARNING_KEY_FILE=/run/secrets/learning_key` and connects Learning and the broker with a network of their own and the shared key file, which Learning's `init-secrets.mjs` provides. The broker only adds `X-Learning-Key` and removes the `/learning` prefix. Learning checks the permission of each request and keeps a proposal for the planner until it is finally approved.

Without this configuration the learning routes answer 503. Default limits: 60 queries per minute (`BROKER_LEARNING_QUERIES_PER_MINUTE`), 5 proposals per minute (`BROKER_LEARNING_PROPOSALS_PER_MINUTE`), 1 KiB per proposal. The audit log holds the authenticated caller, route, command and status.

```powershell
cd services\hermes-broker
npm ci
npm run build
npm test
docker logs personal_ai-hermes-broker-1    # audit log
```
