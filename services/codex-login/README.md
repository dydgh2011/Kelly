# codex-login

The bridge to Kelly's main model (the owner's ChatGPT subscription, Codex). It is **the only container that holds the owner's Codex login**, and the login exists only in the volume `codex-login`.

- Called by: `llm-gateway` only (`codex-link`, internal). Kelly (hermes) cannot reach this container.
- Goes out to: `codex-login-egress` (chatgpt.com, auth.openai.com). Only this container uses it.
- Image: the Hermes image as it is. Its Codex client does the translation and refreshes the login. The log holds only kinds of errors, never the conversation.
- A dropped connection is tried once more. At the subscription limit (429), `Retry-After` says when it opens again and the gateway uses the backup models until then.
- The practice stack (`services/kelly-test`) uses the same `bridge.py` with a login volume of its own.

## Login (done by the owner)

```powershell
docker exec -it personal_ai-codex-login-1 /opt/hermes/.venv/bin/hermes auth add openai-codex --type oauth --no-browser
```

Open the address on the screen in a browser and enter the code. Never paste a code or a token into a chat.

## Turning it off

Remove the `LLM_CODEX_URL` line from `compose.llm.yaml` and run `scripts\stack.ps1 rebuild llm-gateway`. Kelly then uses the free models.

## Tests

```powershell
docker run --rm --network none -e HERMES_HOME=/tmp -e PYTHONPATH=/opt/hermes:/opt/hermes/.venv/lib/python3.14/site-packages -v "${PWD}\services\codex-login:/src:ro" --entrypoint /opt/hermes/.venv/bin/python personal_ai-hermes:local -B -P -m unittest discover -s /src/tests
```
