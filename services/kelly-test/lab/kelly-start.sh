# The practice Hermes home: fresh from the template at every start.
set -e
cp -r /template/hermes/. /opt/data/
cp -r /lab-plugins/. /opt/data/plugins/
if [ "$PERSONAL_AI_SCHEDULE_V2" = 1 ]; then
  # the planner skill and the SOUL section that go with the new schedule tool
  mkdir -p /opt/data/skills-ext
  cp -r /opt/personal-ai/skills/. /opt/data/skills-ext/
  cp -r /opt/personal-ai/skills-v2/. /opt/data/skills-ext/
  /opt/hermes/.venv/bin/python - <<'PY'
from pathlib import Path
home = Path("/opt/data")
config = home / "config.yaml"
text = config.read_text(encoding="utf-8")
assert "/opt/personal-ai/skills" in text
config.write_text(text.replace("/opt/personal-ai/skills", "/opt/data/skills-ext"), encoding="utf-8")
soul, head = (home / "SOUL.md").read_text(encoding="utf-8"), "## Personal AI OS role"
at = soul.index(head)
after = soul.find("\n## ", at + len(head))
new = Path("/hermes-config/SOUL.schedule-v2.md").read_text(encoding="utf-8").strip()
(home / "SOUL.md").write_text(soul[:at] + new + ("" if after < 0 else "\n" + soul[after:]), encoding="utf-8")
PY
fi
touch /tmp/ready
exec sleep infinity
