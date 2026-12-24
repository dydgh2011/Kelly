"""The schedule tool without a model: the owner's message plus the command a model gave (or could give).

stdin, one JSON line per message: {"text": ..., "args": {...} or null, "new": bool}; stdout: KT_RESULT {json}
"""
import json
import os
import shutil
import sys

os.environ["PERSONAL_AI_SCHEDULE_DIR"] = "/tmp/replay"
shutil.rmtree("/tmp/replay", ignore_errors=True)
sys.path.insert(0, "/lab-plugins/personal-ai-controller")
import change_summary  # noqa: E402
import schedule_client as sc  # noqa: E402
import turn_state  # noqa: E402

for n, line in enumerate(sys.stdin):
    req = json.loads(line)
    turn = f"t{n}"
    turn_state.LEDGER.start_turn("lab", turn, req["text"])
    note = sc.before_model(req["text"], "lab", turn) or ""
    by_code, result = bool(turn_state.LEDGER.schedule_answers("lab", turn)), None
    if req.get("args") and not by_code:
        result = sc.run_tool(req["args"], "lab")
    answer = change_summary.transform_llm_output("OK", "lab", turn) or "OK"
    if answer == "OK":
        answer = note   # a question: the model answers from the note
    print("KT_RESULT " + json.dumps({"answer": answer, "asked": [], "note": note, "result": result, "by_code": by_code, "error": ""}, ensure_ascii=False), flush=True)
