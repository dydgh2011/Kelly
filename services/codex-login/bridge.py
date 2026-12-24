"""Chat Completions in, the owner's Codex (ChatGPT) login out.

Hermes' own Codex client does the translation and refreshes the login. Only the llm-gateway (practice: the `llm`
forwarder) can reach this container; Kelly cannot, and never sees the login. Every call runs at the model's lowest
reasoning effort. Prompts and answers are never logged.
"""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent.auxiliary_client import _build_codex_client
from hermes_cli.auth import resolve_codex_runtime_credentials
from hermes_cli.codex_models import _fetch_models_from_api


def value(o, *names, default=0):
    for n in names:
        o = o.get(n) if isinstance(o, dict) else getattr(o, n, None)
        if o is None:
            return default
    return o


def models() -> list[str]:
    creds = resolve_codex_runtime_credentials()
    return _fetch_models_from_api(creds["api_key"], creds.get("base_url"))


def lowest(model: str, base_url: str) -> dict:
    from agent.transports.codex import _codex_efforts_for_route
    efforts = _codex_efforts_for_route(model, base_url, is_codex_backend=True) or ()
    if "none" in efforts:
        return {"enabled": False}
    return {"effort": next((e for e in ("minimal", "low") if e in efforts), "low")}


def retry_after(exc: Exception) -> int | None:
    """Seconds until the plan's limit opens again, when the answer says so."""
    response = getattr(exc, "response", None)
    header = response.headers.get("retry-after", "") if response is not None else ""
    if header.isdigit():
        return int(header)
    error = getattr(exc, "body", None)
    error = error.get("error", error) if isinstance(error, dict) else None
    if not isinstance(error, dict):
        return None
    if isinstance(error.get("resets_in_seconds"), (int, float)):
        return max(0, int(error["resets_in_seconds"]))
    if isinstance(error.get("resets_at"), (int, float)):
        return max(0, int(error["resets_at"] - time.time()))
    return None


def answer(body: dict) -> dict:
    """A dropped connection (about 1 call in 100 in the practice runs) is tried once more."""
    try:
        return chat(body)
    except Exception as exc:
        if type(exc).__name__ != "APIConnectionError":
            raise
        time.sleep(1)
        return chat(body)


def chat(body: dict) -> dict:
    client, model = _build_codex_client(body["model"])
    if client is None:
        raise PermissionError("no Codex login")
    reasoning = lowest(model, str(client.base_url))
    try:
        r = client.chat.completions.create(model=model, messages=body["messages"], tools=body.get("tools") or None, timeout=180,
                                           extra_body={"reasoning": reasoning})
    finally:
        client.close()
    m = r.choices[0].message
    message = {"role": "assistant", "content": m.content}
    if m.tool_calls:
        message["tool_calls"] = [{"id": t.id, "type": "function", "function": {"name": t.function.name, "arguments": t.function.arguments}} for t in m.tool_calls]
    u = r.usage
    prompt, out = value(u, "prompt_tokens"), value(u, "completion_tokens")
    return {"id": f"codex-{time.time_ns()}", "created": int(time.time()), "model": model, "reasoning": reasoning, "message": message,
            "finish_reason": "tool_calls" if m.tool_calls else r.choices[0].finish_reason or "stop",
            "usage": {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": value(u, "total_tokens") or prompt + out,
                      "prompt_tokens_details": {"cached_tokens": value(u, "prompt_tokens_details", "cached_tokens")}}}


class Handler(BaseHTTPRequestHandler):
    def send(self, status: int, body: bytes, kind: str = "application/json", wait: int | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if wait is not None:
            self.send_header("Retry-After", str(wait))
        self.end_headers()
        self.wfile.write(body)

    def fail(self, exc: Exception) -> None:
        status = getattr(exc, "status_code", None) or (401 if isinstance(exc, PermissionError) or getattr(exc, "relogin_required", False) else 502)
        print("codex call failed:", status, type(exc).__name__, file=sys.stderr, flush=True)
        self.send(status, json.dumps({"error": {"message": f"{type(exc).__name__}: {exc}"[:500], "type": "codex"}}).encode(), wait=retry_after(exc) if status == 429 else None)

    def do_GET(self) -> None:
        if self.path == "/health":
            return self.send(200, b"{}")
        try:
            self.send(200, json.dumps({"models": models()}).encode())
        except Exception as exc:
            self.fail(exc)

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        if not self.path.endswith("/chat/completions") or not 0 < size <= 20 * 1024 * 1024:
            return self.send(404, b"{}")
        body = json.loads(self.rfile.read(size))
        try:
            r = answer(body)
        except Exception as exc:
            return self.fail(exc)
        base = {k: r[k] for k in ("id", "created", "model")}
        if not body.get("stream"):
            return self.send(200, json.dumps({**base, "object": "chat.completion", "usage": r["usage"], "choices": [
                {"index": 0, "message": r["message"], "finish_reason": r["finish_reason"]}]}).encode())
        delta = {**r["message"], **({"tool_calls": [{"index": i, **t} for i, t in enumerate(r["message"]["tool_calls"])]} if "tool_calls" in r["message"] else {})}
        chunks = [{**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                  {**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": r["finish_reason"]}]},
                  {**base, "object": "chat.completion.chunk", "choices": [], "usage": r["usage"]}]
        self.send(200, "".join(f"data: {json.dumps(c)}\n\n" for c in chunks).encode() + b"data: [DONE]\n\n", "text/event-stream")

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8095"))), Handler).serve_forever()
