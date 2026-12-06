#!/usr/bin/env bash
# Usage: scripts/create_issues.sh <owner/repo>      (needs `gh auth login`)
# Creates labels, milestones (Day 1, Day 2) and one issue per file in issues/.
set -euo pipefail
REPO="${1:?usage: $0 owner/repo}"
python3 - "$REPO" <<'PY'
import subprocess, sys, yaml
repo = sys.argv[1]
for l in yaml.safe_load(open(".github/labels.yml")):
    cmd = ["gh","label","create",l["name"],"--repo",repo,"--color",l["color"],"--force"]
    if l.get("description"): cmd += ["--description", l["description"]]
    subprocess.run(cmd, check=False)
for m in ("Day 1","Day 2"):
    subprocess.run(["gh","api",f"repos/{repo}/milestones","-f",f"title={m}"], check=False, stdout=subprocess.DEVNULL)
PY
for f in issues/*.md; do
  title=$(sed -n 's/^title: //p' "$f" | head -1)
  labels=$(sed -n 's/^labels: //p' "$f" | head -1)
  milestone=$(sed -n 's/^milestone: //p' "$f" | head -1)
  body=$(sed '1,/^---$/d' "$f")
  gh issue create --repo "$REPO" --title "$title" --label "$labels" --milestone "$milestone" --body "$body"
done
