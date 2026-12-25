# llm-gateway

**The only service that holds the AI provider keys** (OpenAI public and private projects, Gemini, Groq). Other services send the name of a purpose with a key of their own, and the gateway decides which provider gets the request. It accepts the OpenAI format (`/v1/chat/completions`) as it is, so Hermes connects with `provider: custom`.

Why it is not LiteLLM:
- LiteLLM had two supply-chain attacks in 2026 (1.82.7 and 1.82.8, then 1.107.0, where even the Docker image was infected and stole AI keys).
- Counting free tokens and stopping at 80%, and asking the owner before anything is paid, are not built into it.
- All three providers speak the OpenAI format, so a small service is enough. No dependencies (node:sqlite).

## Purposes and routes

| Purpose | Used by | Order |
|---|---|---|
| `kelly` | Kelly's conversations and tools | **Codex (the owner's ChatGPT subscription) `gpt-6-luna`** → OpenAI public `gpt-5.4-mini` (up to 80% of the free quota) → Gemini `gemini-3.5-flash-lite`, free → local `qwen4-35b-a3b-compact` *(off)* → OpenAI private `gpt-5.4-nano` **(only on a day approved with `/ai-paid on`)** |
| `kelly-aux` | titles, shortening conversations, summaries of school news | Groq `gpt-oss-20b` (prompts up to 6,000 tokens) → Gemini, free → OpenAI public `gpt-5.4-nano` |
| `batch` | learning drafts, nightly work | Gemini, free → Groq |
| `private` | sensitive content (only when the owner chooses it) | OpenAI private `gpt-5.4-nano` (no approval needed, within the daily limit) |

Rights per caller (`CLIENT_RIGHTS` in `src/config.ts`):

| Caller | Purposes | `/usage` | `/control/paid` |
|---|---|---|---|
| hermes | kelly, kelly-aux, private | ✓ | ✓ (the `/ai-paid` command) |
| learning | batch, kelly-aux | | |
| school | kelly-aux, batch | | |
| dashboard | none | ✓ | |

## Codex and the local model

- Without `LLM_CODEX_URL` and `LLM_LOCAL_URL` both routes are off and nothing else changes.
- The Codex login exists only in a separate container ([codex-login](../codex-login/README.md)). Neither Kelly nor the gateway sees it.
- After a failure the route rests and the next one answers: at least 15 minutes at the subscription limit (429), 10 minutes for a login problem (401, 403), 2 minutes for any other error. Discord gets one message per reason and day (`main_down`).
- The local model reads about 135 tokens of input per second (measured on a GTX 1660 SUPER). Kelly's first answer takes around two minutes, so it is the last backup, right before the paid route.

## Free quotas

| Group | Quota | Stops at | Day starts |
|---|---|---|---|
| OpenAI shared traffic (gpt-5.4-mini, nano and others) | 2.5 million tokens a day | 80% (2 million) | midnight UTC |
| Gemini 3.5 Flash-Lite, free | 500 requests a day, 15 per minute, 250,000 tokens per minute | 96% (480 requests) | midnight Pacific |
| Groq gpt-oss-20b, free | 200,000 tokens a day, 8,000 per minute | 90% | UTC |

- A request that goes over the free OpenAI quota is billed **at full price, all of it**. The gateway therefore counts the usage itself (`usage` in the responses) and skips the route when "so far + estimate of this request + 4,096 for the output" is over 80%.
- After a 429 for a per-minute limit it waits once when the wait is 20 seconds or less, otherwise it takes the next route.
- Close to a limit, Discord gets one message ("using the next free route"). When every free route is closed, the message says that `/ai-paid on` allows paid use for today; without it Kelly pauses (429).
- Paid use stops at the daily limit `LLM_PAID_DAILY_CAP_USD` ($0.30 by default). Automatic recharging of the OpenAI account is off.

## Adjusting requests per provider

- Each provider gets only the fields it accepts. Gemini refuses `store` and `metadata`.
- **Gemini 3 needs a thought signature on every tool call in the history.** Calls made by another model get the empty marker that Gemini allows (`skip_thought_signature_validator`).
- **gpt-5.4-mini and nano cannot use tools together with `reasoning_effort` in chat completions.** With tools, the request is sent with `reasoning_effort: none`.
- For a stream, `stream_options.include_usage` is turned on and the last chunk gives the usage.
- Except for `private`, secrets (API keys, Discord webhooks, Bearer tokens, `password: ...`, card numbers that pass the Luhn check) are replaced with `[redacted:…]` before a request is sent.

## API (8094, no host port, `Authorization: Bearer <caller key>`)

| Route | What it does |
|---|---|
| `POST /v1/chat/completions` | OpenAI format. `model` = the purpose. The response header `X-Gateway-Route` names the route taken |
| `GET /v1/models` | the purposes this caller may use |
| `GET /usage?days=7` | today's use per free group, paid approval and spending, daily totals, recent errors |
| `GET /usage/series?from=&to=&bucket=hour\|day&by=client\|alias\|model` | totals for charts (read only, needs the `/usage` right). Dates are Toronto dates `YYYY-MM-DD` (last 7 days by default), up to 31 days by hour and 92 by day. Tokens (input, cached, output), calls, errors, 429s and cost per interval and group; latency p50/p95; daily use of each free group (by the group's own day) and where it stops; paid spending, limit and approved days; input tokens per Kelly call (in steps of 2,000) and calls per message (**estimated** from gaps of 20 seconds). Only totals and percentiles, never rows, error texts or messages |
| `POST /control/paid` `{"enable": true\|false}` | allows or stops paid use today (Toronto date). hermes only (`/ai-paid` in Discord) |
| `GET /health` | state |

The record (`/var/lib/llm-gateway/gateway.db`, volume `llm-data`) has, per call: time, caller, purpose, provider and model, result, tokens (with cached ones), cost (paid calls only) and the list price. Messages are not stored.

## Setup

```powershell
node services\llm-gateway\scripts\init-secrets.mjs --import secrets\temp\AI_API_keys.txt   # prints no values
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 rebuild llm-gateway
```

- Provider keys: `secrets/llm-openai-public.key`, `llm-openai-private.key`, `llm-gemini.key` (from `GEMINI_API_KEY` in hermes.env), `llm-groq.key`. Use `--replace` to change one.
- Caller keys: `secrets/llm-hermes.key` (and `llm-hermes.env` for Hermes), `llm-learning.key`, `llm-school.key`, `llm-dashboard.key`, `notifier-llm.key`.
- Hermes: `model:` in `data/hermes/config.yaml` is `default: kelly`, `provider: custom`, `base_url: http://llm-gateway:8094/v1`, `api_key: ${LLM_GATEWAY_KEY}`. Helper tasks (`auxiliary:`) use `kelly-aux`.
- Discord commands (handled by code, without an AI): `/ai-paid on|off|status`, `/ai-usage`.
- Dashboard: the `/ai-usage` page (read only).

## Tests

```powershell
cd services\llm-gateway; npm ci; npm run build; npm test
```

The tests also run in the Docker build; when one fails there is no image.
