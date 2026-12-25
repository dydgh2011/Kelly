"""Print one run so that a person can read it: python services/kelly-test/show.py <run>/<test>-<n> [...]"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
for name in sys.argv[1:]:
    r = json.loads((Path(__file__).resolve().parents[2] / "data/kelly-test/runs" / f"{name}.json").read_text(encoding="utf-8"))
    print(f"\n===== {name} {r['title']} -> {r['verdict']} | {', '.join(r['models'])} | calls {len(r['usage'])}")
    for t in r["turns"]:
        if t["e"] == "start":
            print(f"\nOwner: {t['text']}")
        elif t["e"] == "tool":
            print(f"  [{t['status']}{' ' + str(t.get('why')) if t.get('why') else ''}] {t['name'].replace('personal_ai_', '')} {t.get('action')} {json.dumps(t['args'], ensure_ascii=False)[:420]}")
            if t["status"] != "read":
                print("      ", " / ".join((t.get("message") or t.get("display") or "").splitlines())[:500])
            for c in t.get("changes") or []:
                print("       changed:", c)
        else:
            print(f"Kelly: {t['answer']}")
    for a in r["answers"]:
        if a["asked"]:
            print("  question with buttons:", json.dumps(a["asked"], ensure_ascii=False))
