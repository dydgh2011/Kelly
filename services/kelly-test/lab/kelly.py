"""The practice Kelly: the owner's messages of one test, as the Discord gateway would deliver them.

stdin, one JSON line per message: {"text": "...", "new": true (a new conversation), "clarify": ["answer", ...]}
stdout, one line per answer: KT_RESULT {json}

One process for the whole test, like the gateway: the plugins keep the times the owner said and the changes they showed
in memory. (With a process per message "keep both" was blocked because the "at 3" of the message before was gone.)

Hermes' own agent, config, SOUL, skills and plugins run unchanged. What the gateway adds is added here too: platform
"discord", its toolsets, and the message time in front of the text (the stored message stays clean).
"""
import json
import os
import sys
import time

import logging  # noqa: E402

from gateway.message_timestamps import render_user_content_with_timestamp  # noqa: E402
from gateway.session_context import set_session_vars  # noqa: E402
from hermes_cli import oneshot  # noqa: E402
from hermes_cli.config import load_config  # noqa: E402
from hermes_cli.runtime_provider import resolve_runtime_with_fallback  # noqa: E402
from hermes_cli.tools_config import _get_platform_tools  # noqa: E402
from hermes_constants import resolve_reasoning_config  # noqa: E402
from hermes_time import get_timezone  # noqa: E402
from run_agent import AIAgent  # noqa: E402

try:
    set_session_vars(platform="discord", chat_id="lab", chat_name="lab", user_id="lab", user_name="owner", session_key="lab")
except TypeError:
    set_session_vars(platform="discord")
os.environ["HERMES_PLATFORM"] = "discord"

cfg = load_config()
choice = oneshot._resolve_model_and_provider(cfg, None, None)
db = oneshot._create_session_db_for_oneshot()
runtime, _ = resolve_runtime_with_fallback(cfg, requested=choice.provider, target_model=choice.model or None,
                                           explicit_base_url=choice.base_url, explicit_api_key=choice.api_key)
answers, asked = [], []


def clarify(questions):
    """Buttons in Discord: the scripted answer is typed by the owner; without one nobody answers."""
    out = {}
    for q in questions:
        asked.append({"question": q["question"], "choices": q.get("choices")})
        if not answers:
            return {"answers": out, "outcome": "timed_out", "notice": "The user did not respond."}
        out[q["qid"]] = answers.pop(0)
    return {"answers": out, "outcome": "submitted"}


def new_agent():
    a = AIAgent(
        api_key=runtime.get("api_key"), base_url=runtime.get("base_url"), provider=runtime.get("provider"),
        requested_provider=runtime.get("requested_provider"), api_mode=runtime.get("api_mode"), model=choice.model,
        enabled_toolsets=sorted(_get_platform_tools(cfg, "discord")), quiet_mode=True, platform="discord", session_db=db,
        request_overrides=runtime.get("request_overrides"),
        reasoning_config=resolve_reasoning_config(cfg, choice.model), clarify_callback=clarify,
    )
    a.suppress_status_output = True
    return a


agent, history = None, []
for line in sys.stdin:
    if not line.strip():
        continue
    req = json.loads(line)
    answers[:], asked[:] = req.get("clarify") or [], []
    if agent is None or req.get("new"):
        agent, history = new_agent(), []
    now, started, error, result = time.time(), time.monotonic(), "", {}
    try:
        result = agent.run_conversation(render_user_content_with_timestamp(req["text"], now, tz=get_timezone()),
                                        conversation_history=history or None, persist_user_message=req["text"],
                                        persist_user_timestamp=now)
        history = result.get("messages") or history
    except Exception as exc:  # noqa: BLE001 - the runner records it
        logging.exception("turn failed")
        error = f"{type(exc).__name__}: {exc}"
    time.sleep(1.5)  # the plugin stores the turn in the background
    print("\nKT_RESULT " + json.dumps({"session": agent.session_id, "answer": result.get("final_response") or "", "asked": asked,
                                       "error": error or str(result.get("error") or ""), "seconds": round(time.monotonic() - started, 1)},
                                      ensure_ascii=False), flush=True)
os._exit(0)
