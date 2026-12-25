"""Practice Kelly: build the practice world and run the calendar tests (README.md).

  python services/kelly-test/run.py build                  templates from the real stack (read-only there)
  python services/kelly-test/run.py up | down
  python services/kelly-test/run.py check                  prove it is cut off from the real stack
  python services/kelly-test/run.py run core|all|1,5,W1 [--times 3] [--name first]
  python services/kelly-test/run.py login | logout | models      the owner's Codex login, for practice only
  python services/kelly-test/run.py run ... --codex gpt-6-luna    the same tests, answered through Codex
  python services/kelly-test/run.py report <run name>
"""
import argparse
import contextlib
import json
import os
import secrets
import shutil
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DATA = ROOT / "data" / "kelly-test"
PROJECT = "kelly_test"
TZ = timezone(timedelta(hours=-5))  # Toronto in winter; every practice date is in November or December
MODEL = "gpt-5.4-mini"  # Kelly's real model; an answer of any other model does not count
LIMIT = os.environ.get("KT_TOKENS_PER_DAY", "1200000")
ENV = {**os.environ, "KT_DATA": DATA.as_posix(), "KT_TOKENS_PER_DAY": LIMIT, "MSYS_NO_PATHCONV": "1"}
sys.path.insert(0, str(HERE))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def sh(args: list[str], stdin: str | None = None, timeout: int = 300, check: bool = True) -> str:
    p = subprocess.run(args, input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=timeout, env=ENV)
    if check and p.returncode:
        raise SystemExit(f"{' '.join(args[:8])} ... failed ({p.returncode})\n{p.stdout[-1500:]}\n{p.stderr[-2500:]}")
    return p.stdout


def compose(*args: str, **kw) -> str:
    return sh(["docker", "compose", "-p", PROJECT, "-f", str(HERE / "compose.yaml"), *args], **kw)


def box(service: str) -> str:
    return f"{PROJECT}-{service}-1"


def node(service: str, js: str, **kw) -> str:
    return sh(["docker", "exec", "-i", box(service), "node", "-"], stdin=js, **kw)


# ---- the template --------------------------------------------------------------------------------------------

PLANNER_DUMP = r"""
const {DatabaseSync}=require('node:sqlite'),fs=require('fs');const f='/tmp/kelly-test-template.db';
fs.rmSync(f,{force:true});
new DatabaseSync('/var/lib/planner/planner.db',{readOnly:true}).exec(`VACUUM INTO '${f}'`);
const db=new DatabaseSync(f);
for(const t of ['google_auth','oauth_pending','jobs','reminders','alarms','change_log','blocks','plans','reports'])db.exec(`DELETE FROM ${t}`);
db.prepare("INSERT INTO google_auth VALUES (1,'lab','lab-access-token',?, ?, '2026-11-20T00:00:00Z')").run(4102444800000,
 ['calendar.app.created','calendar.calendarlist.readonly','calendar.events.readonly'].map(s=>'https://www.googleapis.com/auth/'+s).join(' '));
db.prepare("UPDATE meta SET value='kelly-lab' WHERE key='managed_calendar_id'").run();
const travel=JSON.parse(db.prepare("SELECT value FROM settings WHERE key='travel'").get().value);
for(const t of travel)for(const [from,to,minutes] of TRAVEL)if(t.from===from&&t.to===to)t.minutes=minutes;
db.prepare("UPDATE settings SET value=? WHERE key='travel'").run(JSON.stringify(travel));
db.exec("DELETE FROM meta WHERE key NOT IN ('managed_calendar_id','managed_calendar_name');VACUUM");
const ids={deadlines:Object.fromEntries(db.prepare('SELECT deadline_event_id e,id FROM todos WHERE deadline_event_id IS NOT NULL').all().map(r=>[r.e,r.id])),
 exams:Object.fromEntries(db.prepare('SELECT marker_event_id e,source_event_id id FROM exam_markers').all().map(r=>[r.e,r.id]))};
db.close();
process.stdout.write(JSON.stringify({ids,db:fs.readFileSync(f).toString('base64')}));fs.rmSync(f,{force:true});
"""

# Chats and mail from the test day on are the "future" (and hold the very sentences the tests use): left out of the copy.
KNOWLEDGE_CUT = r"""
const fs=require('fs'),{DatabaseSync}=require('node:sqlite'),{getLoadablePath}=require('/opt/knowledge/node_modules/sqlite-vec');
fs.copyFileSync('/in/knowledge.db','/tmp/k.db');
const db=new DatabaseSync('/tmp/k.db',{allowExtension:true});db.loadExtension(getLoadablePath());db.exec('PRAGMA foreign_keys=OFF');
const ids=db.prepare("SELECT id FROM raw_items WHERE source IN ('chat','school') AND occurred_at >= '2026-11-26T05:00:00'").all().map(r=>r.id);
db.exec('BEGIN');
for(const id of ids){
  db.prepare('INSERT INTO purge_allow VALUES (?)').run(id);
  for(const r of db.prepare("SELECT rowid FROM search_items WHERE kind='raw' AND ref_id=?").all(id))db.prepare('DELETE FROM vec_items WHERE rowid=?').run(BigInt(r.rowid));
  db.prepare("DELETE FROM search_items WHERE kind='raw' AND ref_id=?").run(id);
  db.prepare('UPDATE facts SET source_raw_id=NULL WHERE source_raw_id=?').run(id);
  db.prepare('UPDATE activities SET source_raw_id=NULL WHERE source_raw_id=?').run(id);
  db.prepare('DELETE FROM media_extractions WHERE raw_id=?').run(id);
  db.prepare('DELETE FROM raw_items WHERE id=?').run(id);
}
db.exec('DELETE FROM purge_allow');db.exec('COMMIT');
fs.rmSync('/out/knowledge.db',{force:true});db.exec("VACUUM INTO '/out/knowledge.db'");
console.log(JSON.stringify({removed:ids.length,left:db.prepare('SELECT count(*) n FROM raw_items').get().n,facts:db.prepare('SELECT count(*) n FROM facts').get().n}));
"""


def build() -> None:
    import base64

    import base
    template = DATA / "template"
    for d in ("clock", "keys", "usage", "runs", "template/hermes/plugins"):
        (DATA / d).mkdir(parents=True, exist_ok=True)
    sh(["docker", "run", "--rm", "--network", "none", "--user", "0", "--entrypoint", "gcc", "-v", f"{HERE.as_posix()}/lab:/lab:ro",
        "-v", f"{DATA.as_posix()}/clock:/out", "personal_ai-hermes:local", "-O2", "-shared", "-fPIC", "-o", "/out/clock.so", "/lab/clock.c", "-ldl"])
    for name in ("planner", "notifier", "controller", "broker", "knowledge", "school"):
        (DATA / "keys" / name).write_text(secrets.token_hex(32))
    (DATA / "keys" / "google.json").write_text(json.dumps({"installed": {
        "client_id": "practice.apps.googleusercontent.com", "client_secret": "practice-client", "token_uri": "https://oauth2.googleapis.com/token"}}))

    dump = json.loads(sh(["docker", "exec", "-i", "personal_ai-planner-1", "node", "-"], stdin=PLANNER_DUMP.replace("TRAVEL", json.dumps(base.TRAVEL))))
    (template / "planner.db").write_bytes(base64.b64decode(dump["db"]))
    newest = max((ROOT / "data/backups/knowledge").glob("knowledge.db.2*"), key=lambda p: p.stat().st_mtime)
    tmp = DATA / "in"
    tmp.mkdir(exist_ok=True)
    shutil.copy(newest, tmp / "knowledge.db")
    print("knowledge", newest.name, sh(["docker", "run", "--rm", "-i", "--network", "none", "--user", "0", "-v", f"{tmp.as_posix()}:/in:ro",
          "-v", f"{template.as_posix()}:/out", "personal_ai-knowledge:local", "node", "-"], stdin=KNOWLEDGE_CUT).strip())
    (tmp / "knowledge.db").unlink()

    # Hermes home: only what shapes Kelly's behaviour. Never .env, auth.json, state.db or logs of the real one.
    home, real = template / "hermes", ROOT / "data" / "hermes"
    config = (real / "config.yaml").read_text(encoding="utf-8")
    assert config.count("http://llm-gateway:8094/v1") >= 1
    (home / "config.yaml").write_text(config.replace("http://llm-gateway:8094/v1", "http://llm:8094/v1"), encoding="utf-8", newline="\n")
    # Kelly's own part of the instructions is the one of this folder, which the real Kelly gets with the next configure-hermes
    soul, role = (real / "SOUL.md").read_text(encoding="utf-8"), "## Personal AI OS role"
    ours = (ROOT / "services/hermes-integration/hermes-config/SOUL.schedule-v2.md").read_text(encoding="utf-8")
    assert soul.count(role) == 1 and ours.startswith(role)
    (home / "SOUL.md").write_text(soul[:soul.index(role)] + ours, encoding="utf-8", newline="\n")
    for d in ("memories", "skills"):
        shutil.rmtree(home / d, ignore_errors=True)
        shutil.copytree(real / d, home / d, ignore=shutil.ignore_patterns("*.lock", ".locks", ".hub"))
    (home / "home").mkdir(exist_ok=True)

    for name, events in {**base.build(DATA / "real-weeks.json", dump["ids"]), "empty": []}.items():
        (template / f"calendar-{name}.json").write_text(json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8")
        print("calendar", name, len(events), "events")


# ---- the practice world --------------------------------------------------------------------------------------

def set_clock(local: str, jobs: bool | None = None) -> None:
    """Every container has the offset mapped, so all of them see the new time at once."""
    at = int(datetime.strptime(local, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp())
    js = """const fs=require('fs'),f='/time/offset',real=Number(process.env.REAL),b=Buffer.alloc(8);
b.writeBigInt64LE(BigInt(process.env.AT)-BigInt(Math.floor(real)));if(!fs.existsSync(f))fs.writeFileSync(f,b);
const h=fs.openSync(f,'r+');fs.writeSync(h,b,0,8,0);fs.closeSync(h);if(process.env.JOBS)fs.writeFileSync('/time/jobs',process.env.JOBS);"""
    env = ["-e", f"REAL={time.time()}", "-e", f"AT={at}"] + (["-e", f"JOBS={'on' if jobs else 'off'}"] if jobs is not None else [])
    sh(["docker", "exec", "-i", *env, box("fake"), "node", "-"], stdin=js)


def fake(path: str, body: dict | None = None) -> dict:
    data = json.dumps(body, ensure_ascii=False) if body is not None else ""
    js = f"fetch('http://127.0.0.1:9000{path}',{'{method:%s,body:%s}' % (json.dumps('POST'), json.dumps(data)) if body is not None else '{}'}).then(r=>r.text()).then(t=>process.stdout.write(t))"
    return json.loads(node("fake", js))


def llm(path: str, body: dict | None = None) -> dict:
    data = json.dumps(body) if body is not None else ""
    js = f"fetch('http://127.0.0.1:8094{path}',{'{method:%s,body:%s}' % (json.dumps('POST'), json.dumps(data)) if body is not None else '{}'}).then(r=>r.text()).then(t=>process.stdout.write(t))"
    return json.loads(node("llm", js))




def wait_ready() -> None:
    js = ("(async()=>{for(let i=0;i<120;i++){try{const a=await Promise.all(['http://planner:8091/health','http://broker:8080/health','http://knowledge:8092/health']"
          ".map(u=>fetch(u)));if(a.every(r=>r.ok))return console.log('ready')}catch{}await new Promise(r=>setTimeout(r,250))}process.exit(1)})()")
    node("fake", js, timeout=60)
    for _ in range(60):
        if not subprocess.run(["docker", "exec", box("kelly"), "test", "-f", "/tmp/ready"], capture_output=True).returncode:
            return
        time.sleep(0.5)
    raise SystemExit("kelly container is not ready")


def reset(case: dict) -> None:
    set_clock(case.get("start") or case["steps"][0]["at"], bool(case.get("jobs")))  # "start": before the jobs under test run
    calendar = json.loads((DATA / "template" / f"calendar-{case.get('calendar', 'busy')}.json").read_text(encoding="utf-8"))
    fake("/lab/load", {"calendar": calendar + case.get("events", []), "mail": case.get("mail", [])})
    sh(["docker", "restart", "-t", "1", box("planner"), box("knowledge"), box("kelly")])
    wait_ready()


STATE_DB = """
const {DatabaseSync}=require('node:sqlite');const db=new DatabaseSync('/var/lib/planner/planner.db',{readOnly:true});
const q=t=>db.prepare('SELECT * FROM '+t).all();
process.stdout.write(JSON.stringify({blocks:q('blocks'),plans:q('plans'),alarms:q('alarms'),reports:q('reports'),todos:q('todos'),settings:Object.fromEntries(q('settings').map(r=>[r.key,JSON.parse(r.value)])),changes:q('change_log')}));
"""


def state() -> dict:
    with ThreadPoolExecutor(2) as pool:
        world = pool.submit(fake, "/lab/state?from=2026-11-23T05:00:00Z&to=2027-05-01T04:00:00Z")
        db = pool.submit(node, "planner", STATE_DB)
        return {**world.result(), **json.loads(db.result())}


class Kelly:
    """One Hermes process for one test."""

    def __init__(self, log: Path):
        log.parent.mkdir(parents=True, exist_ok=True)
        self.log = open(log, "w", encoding="utf-8")
        self.p = subprocess.Popen(["docker", "exec", "-i", box("kelly"), "/opt/hermes/.venv/bin/python", "-P", "/lab/kelly.py"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True, encoding="utf-8", env=ENV)

    def say(self, step: dict) -> dict:
        timer = threading.Timer(420, self.p.kill)
        timer.start()
        try:
            self.p.stdin.write(json.dumps({"text": step["say"], "new": bool(step.get("new")), "clarify": step.get("clarify", [])}) + "\n")
            self.p.stdin.flush()
            for line in self.p.stdout:
                if line.startswith("KT_RESULT "):
                    return json.loads(line[10:])
        except OSError:
            pass
        finally:
            timer.cancel()
        return {"session": None, "answer": "", "asked": [], "error": f"no answer, see {self.log.name}", "seconds": 0}

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.p.stdin.close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.p.wait(20)
        self.log.close()


def turns() -> list[dict]:
    out = sh(["docker", "exec", box("kelly"), "sh", "-c", "cat /opt/data/personal-ai/turns/*.jsonl 2>/dev/null || true"])
    return [json.loads(x) for x in out.splitlines() if x.strip()]


def run_case(case: dict, folder: Path, n: int, codex: str | None = None) -> dict:
    import cases
    t0 = time.time()
    reset(case)
    llm("/lab/mark", {"mark": f"{folder.name}/{case['id']}-{n}", "codex": codex})
    states, answers, kelly = [state()], [], None
    for step in case["steps"]:
        set_clock(step["at"])
        if step.get("wait"):
            time.sleep(step["wait"])
        if "say" in step:
            kelly = kelly or Kelly(folder / "logs" / f"{case['id']}-{n}.log")
            answers.append(kelly.say(step))
        states.append(state())
    if kelly:
        kelly.close()
    usage = llm("/lab/usage")
    models = sorted({r["model"] for r in usage["rows"] if r["status"] == 200})
    record = {"id": case["id"], "n": n, "title": case["title"], "steps": case["steps"], "answers": answers, "states": states,
              "turns": turns(), "usage": usage["rows"], "models": models, "seconds": round(time.time() - t0)}
    broken = [a["error"] for a in answers if a["error"]] + [r.get("error", "") for r in usage["rows"] if r["status"] != 200]
    if any(not m.startswith(codex or MODEL) for m in models):
        record["verdict"], record["why"] = "invalid", [f"another model answered: {', '.join(models)}"]
    elif any(a["error"] for a in answers) or (any("say" in s for s in case["steps"]) and not models):
        record["verdict"], record["why"] = "invalid", broken[:3]
    else:
        record["verdict"], record["why"] = cases.score(case, record)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{case['id']}-{n}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    tokens = sum(r["tokens"] for r in usage["rows"])
    print(f"{case['id']:>4} #{n} {record['verdict']}  {tokens:>7,} tokens  {record['seconds']}s  {case['title']}", *(f"\n        - {w}" for w in record["why"]), flush=True)
    record["left"] = usage["limit"] - usage["usedToday"]
    return record


def run(which: str, times: int, name: str | None, codex: str | None = None) -> None:
    import cases
    chosen = [c for c in cases.CASES if which == "all" or (which == "core" and c.get("core")) or c["id"] in which.split(",")]
    if not chosen:
        raise SystemExit("no such test")
    if codex:
        # A stopped Codex container made every message wait for its retries: two tests in an hour, both void.
        compose("--profile", "codex", "up", "-d", "codex")
        for _ in range(20):
            models = llm("/lab/codex-models")
            if "error" not in models:
                break
            time.sleep(1)
        else:
            raise SystemExit(f"Codex does not answer, no test was run: {str(models['error'])[:200]}")
    folder = DATA / "runs" / (name or datetime.now().strftime("%Y%m%d-%H%M%S"))
    print(f"{len(chosen)} tests x {times} -> {folder}", flush=True)
    for n in range(1, times + 1):
        for case in chosen:
            if (folder / f"{case['id']}-{n}.json").exists():
                continue
            done = run_case(case, folder, n, codex)
            if any(r["status"] in (401, 429) for r in done["usage"]):
                (folder / f"{case['id']}-{n}.json").unlink()
                raise SystemExit(f"stopped, no answer from the model: {done['usage'][-1].get('error', '')[:300]}")
            if done["left"] < 150_000 and any("say" in s for s in case["steps"]):
                raise SystemExit("stopped: today's practice tokens are nearly used up; run the same command tomorrow to continue")
    report(folder.name)


def report(name: str) -> None:
    import cases
    folder, rows = DATA / "runs" / name, []
    for f in sorted(folder.glob("*.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        case = next((c for c in cases.CASES if c["id"] == r["id"]), None)
        if case and r["verdict"] not in ("invalid", "\ubb34\ud6a8"):      # the second: runs saved before the words were English
            r["verdict"], r["why"] = cases.score(case, r)
        rows.append(r)
    order = {c["id"]: i for i, c in enumerate(cases.CASES)}
    rows.sort(key=lambda r: (order.get(r["id"], 99), r["n"]))
    count: dict[str, int] = {}
    lines = [f"# {name}", "", "| # | Test | Result | Why |", "|---|---|---|---|"]
    for r in rows:
        count[r["verdict"]] = count.get(r["verdict"], 0) + 1
        lines.append(f"| {r['id']}-{r['n']} | {r['title']} | {r['verdict']} | {'; '.join(r['why'])} |")
    lines[1:1] = ["", " · ".join(f"{k} {v}" for k, v in count.items()) + f" · tokens {sum(u['tokens'] for r in rows for u in r['usage']):,}"]
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(lines[2], "->", folder / "report.md")


def check() -> None:
    """What the practice Kelly can and cannot reach, tried from inside."""
    js = """
const net=require('net');const t=(h,p)=>new Promise(r=>{const s=net.connect({host:h,port:p,timeout:2500});s.on('connect',()=>{s.destroy();r('OPEN')});for(const e of ['error','timeout'])s.on(e,()=>{s.destroy();r('closed')})});
(async()=>{const o={};for(const [h,p] of JSON.parse(process.env.T))o[h+':'+p]=await t(h,p);console.log(JSON.stringify(o))})()"""
    targets = [["broker", 8080], ["llm", 8094], ["planner", 8091], ["hermes-broker", 8080], ["llm-gateway", 8094], ["hermes", 8642], ["notifier", 8090],
               ["discord.com", 443], ["www.googleapis.com", 443], ["1.1.1.1", 443], ["host.docker.internal", 11434], ["codex", 8095], ["chatgpt.com", 443]]
    for service in ("kelly", "planner", "knowledge", "broker"):
        out = sh(["docker", "exec", "-i", "-e", f"T={json.dumps(targets)}", box(service), "node", "-"], stdin=js)
        print(service, {k: v for k, v in json.loads(out).items() if v == "OPEN"})
    for service in ("fake", "planner", "broker", "knowledge", "llm", "kelly"):
        info = json.loads(sh(["docker", "inspect", box(service)]))[0]
        names = [e.split("=")[0] for e in info["Config"]["Env"]]
        print(f"{service:>9} ports={info['HostConfig']['PortBindings'] or 'none'} nets={sorted(info['NetworkSettings']['Networks'])} "
              f"discord={any('DISCORD' in n for n in names)} mounts={sorted({m['Source'].replace(chr(92), '/').split('personal_ai/')[-1] for m in info['Mounts']})}")
    print({s: sh(["docker", "exec", "-e", "TZ=America/Toronto", box(s), "node", "-p", "new Date().toString().slice(0,33)"]).strip() for s in ("planner", "knowledge", "fake")},
          sh(["docker", "exec", box("kelly"), "/opt/hermes/.venv/bin/python", "-c", "import datetime,zoneinfo;print(datetime.datetime.now(zoneinfo.ZoneInfo('America/Toronto')))"]).strip())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["build", "up", "down", "check", "run", "report", "login", "logout", "models"])
    p.add_argument("what", nargs="?")
    p.add_argument("--times", type=int, default=1)
    p.add_argument("--name")
    p.add_argument("--codex", metavar="MODEL", help="answer through the Codex login instead of Kelly's free quota")
    a = p.parse_args()
    if a.command == "build":
        build()
    elif a.command == "up":
        compose("up", "-d", "fake")
        set_clock("2026-11-26 10:00", False)
        compose("up", "-d")
        wait_ready()
    elif a.command == "down":
        compose("down")
    elif a.command == "check":
        check()
    elif a.command == "login":
        compose("--profile", "codex", "up", "-d", "codex")
        raise SystemExit(subprocess.run(["docker", "exec", *(["-it"] if sys.stdin.isatty() else ["-i"]), box("codex"), "/opt/hermes/.venv/bin/hermes",
                                         "auth", "add", "openai-codex", "--type", "oauth", "--no-browser"], env=ENV).returncode)
    elif a.command == "logout":
        compose("--profile", "codex", "rm", "-sf", "codex")
        sh(["docker", "volume", "rm", f"{PROJECT}_codex-login"])
    elif a.command == "models":
        print(llm("/lab/codex-models"))
    elif a.command == "report":
        report(a.what)
    else:
        run(a.what or "core", a.times, a.name, a.codex)
