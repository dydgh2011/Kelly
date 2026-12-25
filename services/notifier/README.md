# Notifier (Discord)

**The only service that can send messages to Discord.** Callers can send only typed events, and this service's templates ([src/format.ts](src/format.ts)) write the text. Neither a caller nor a language model behind it can post free text in the bot's name.

```
controller ◀─(delegator token, read only)── hermes-broker [task watcher] ──notify-internal──▶ notifier ──notify-egress──▶ discord.com webhook
```

## Events
| type | Sent by | Content |
|---|---|---|
| `task_finished` | hermes-broker (checks every 15 seconds) | when a task made by Hermes is completed / failed / canceled: summary, changed files, branch, path on the PC, review link |

Further messages (briefings, reminders) are added as new types. There is no free-text type.

## Rules
- The webhook URL exists only in `secrets/discord-webhook.url` (Docker secret) and never in a log or a response. The service refuses to start when it is not a Discord webhook URL.
- Only `DISCORD_MENTION_USER_ID` can be mentioned (`allowed_mentions`). `@everyone` never rings.
- The same `key` is sent once (kept for 30 days in the `notifier-data` volume). After a restart the broker sends only tasks that ended in the last 2 hours again, and the notifier drops the duplicates.
- When Discord fails, nothing is recorded and the caller gets 502/503; the broker tries again in the next round.
- 20 messages per minute.
- The log (type, key, status, Discord status and the reason of a failure, `error`, per request) goes to stdout and is appended to `/var/lib/notifier/logs/notifier-YYYY-MM-DD.jsonl` (UTC date) in the `notifier-data` volume. It is never deleted or rewritten, so it survives a new container. `NOTIFIER_LOG_DIR` sets the place (`off`: stdout only). The webhook URL is not in it either.

## Planner messages (optional fields)
- `plan.remind` {minutes, shortMinutes, shortEventMinutes, scope, bundleMinutes, quiet[]}: the "⏰ …" line of the morning message, written from the real settings. Without it there is no such line.
- `reminder.also` [{title, start, location}] (at most 10): the following events announced in the same message, one "Then 12:20 …" line each.
- Unknown fields are refused, so **deploy the notifier before the planner**.

## `alarm`: a message at an exact time
- Sent by the planner's `remind_at`: `alarm` {text, date, time, at, lateMinutes?}. One line: "**⏰ Now, 20:30** Water the plants". When the planner was down and sends it late: "**⏰ Reminder for 11/26 20:30 (17 min late)** …".
- Unlike a calendar reminder (`reminder`) it is never bundled and has no quiet rules. The same key (`alarm:<uuid>`) is sent once.
- An older notifier refuses the type with 400 and the planner records the alarm as `failed`: another reason to **deploy the notifier before the planner**.

## Installation
```powershell
node services/notifier/scripts/init-secrets.mjs
# secrets/notifier-broker.key (created), secrets/notifier.env (user id to mention, taken from the Hermes Discord settings)
# secrets/discord-webhook.url is made by the owner: Discord channel settings → Integrations → Webhooks → copy the URL → one line in the file
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild notifier
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild hermes-broker
```

## Tests
- `npm test` (also part of the Docker build): sent once and duplicates blocked, calls without a key refused, free text and unknown fields refused, retry after a Discord failure, limit per minute, templates (login expiry, 2000-character limit, no escape from a code block), state file kept
- In the broker: `services/hermes-broker/src/watcher.test.ts`
