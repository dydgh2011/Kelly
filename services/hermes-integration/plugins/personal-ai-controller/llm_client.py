"""Slash commands for the LLM gateway, handled by code (no model involved):

    /ai-paid on|off|status   allow paid AI (OpenAI Private nano) for the rest of today, or stop it
    /ai-usage                today's free quotas, paid spend, approval

They run even when every free quota is used up, which is exactly when the owner needs them.
The gateway key comes from LLM_GATEWAY_KEY (also Hermes' model key); the tools the model can call
have no way to reach /control/paid.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

TIMEOUT = 10


def _call(method: str, path: str, body: dict[str, Any] | None = None, env: dict[str, str] | None = None) -> dict[str, Any]:
    env = env if env is not None else dict(os.environ)
    base = (env.get("LLM_GATEWAY_URL") or "http://llm-gateway:8094").rstrip("/")
    key = env.get("LLM_GATEWAY_KEY", "").strip()
    if not key:
        raise RuntimeError("LLM_GATEWAY_KEY is not set")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:  # noqa: S310 (fixed internal URL)
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        try:
            detail = json.loads(err.read().decode("utf-8")).get("error", {}).get("message", "")
        finally:
            err.close()
        raise RuntimeError(f"gateway {err.code}: {detail}") from None


def _tokens(n: float) -> str:
    return f"{n / 1_000_000:.2f}M" if n >= 1_000_000 else f"{round(n / 1000)}K"


def usage_text(env: dict[str, str] | None = None) -> str:
    u = _call("GET", "/usage?days=1", env=env)
    lines = [f"**AI usage** ({u['localDay']})"]
    for p in u["pools"]:
        if p["tokensPerDay"]:
            used = f"{_tokens(p['tokens'])} / {_tokens(p['tokensPerDay'])} tokens"
        else:
            used = f"{p['requests']} / {p['requestsPerDay']} requests"
        stop = round(p["stopAt"] * 100)
        lines.append(f"- {p['label']}: {used} ({round(p['usedShare'] * 100)}%, stops at {stop}%)")
    paid = u["paid"]
    state = "allowed (until midnight tonight)" if paid["approvedToday"] else "off"
    lines.append(f"- Paid: {state}, today ${paid['spentTodayUsd']:.4f} / cap ${paid['dailyCapUsd']:.2f}")
    lines.append(f"- Paid total so far: ${u['totalSpentUsd']:.4f}")
    return "\n".join(lines)


def paid_command(raw_args: str, env: dict[str, str] | None = None) -> str:
    arg = (raw_args or "").strip().lower()
    if arg in ("", "status"):
        u = _call("GET", "/usage?days=1", env=env)
        p = u["paid"]
        return (f"Paid AI: {'allowed (until midnight tonight)' if p['approvedToday'] else 'off'} · "
                f"today ${p['spentTodayUsd']:.4f} / cap ${p['dailyCapUsd']:.2f}\n"
                "Allow: `/ai-paid on` · Turn off: `/ai-paid off`")
    if arg not in ("on", "off"):
        return "Usage: `/ai-paid on` (allow paid AI for today only) · `/ai-paid off` · `/ai-paid status`"
    r = _call("POST", "/control/paid", {"enable": arg == "on"}, env=env)
    if r["approvedToday"]:
        return (f"✅ Paid AI (OpenAI Private nano) is allowed until midnight tonight ({r['localDay']}). "
                f"Cap ${r['dailyCapUsd']:.2f}, spent ${r['spentTodayUsd']:.4f}. Free quota is still used first when there is any.")
    return "⏹️ Paid AI is off. When the free quota runs out, Kelly rests."


def handle_paid(raw_args: str = "", **_: Any) -> str:
    try:
        return paid_command(raw_args)
    except Exception as err:  # noqa: BLE001 - the owner sees the reason
        return f"Could not reach the gateway: {err}"


def handle_usage(raw_args: str = "", **_: Any) -> str:
    try:
        return usage_text()
    except Exception as err:  # noqa: BLE001
        return f"Could not reach the gateway: {err}"
