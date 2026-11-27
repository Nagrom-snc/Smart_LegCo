#!/usr/bin/env python3
"""Run the daily-ingest.yml shell steps locally with a stub ingest and a fake gh."""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

wf = yaml.safe_load(Path(sys.argv[1]).read_text())
steps = {s.get("name"): s for s in wf["jobs"]["ingest"]["steps"]}
work = Path(tempfile.mkdtemp())

STUB = """import json, sys, os
from pathlib import Path
code = int(os.environ["STUB_EXIT"])
Path("data").mkdir(exist_ok=True)
if code in (0, 3):
    Path("data/meetings.csv").write_text(os.environ["STUB_PAYLOAD"])
print(json.dumps({"date": "2026-11-28", "download_failures": [] if code == 0 else [["x", 503]]}))
if code not in (0, 3):
    raise SystemExit(code)
sys.exit(code)
"""
GH = """#!/bin/bash
echo "gh $*" >> "$GH_LOG"
case "$1 $2" in
  "pr list") [ -f "$GH_STATE" ] && cat "$GH_STATE" || echo "";;
  "pr create") for a in "$@"; do [ "$prev" = "--head" ] && echo "$a" > "$GH_STATE.branch"; prev="$a"; done; echo "https://github.test/pr/1" | tee "$GH_STATE";;
  "pr merge") b=$(cat "$GH_STATE.branch"); git push -q origin "HEAD:main" && git push -q origin ":refs/heads/$b"; rm -f "$GH_STATE";;
esac
"""


def sh(cmd, cwd, env=None, check=True):
    return subprocess.run(["bash", "-e", "-c", cmd], cwd=cwd, env=env, capture_output=True, text=True, check=check)


remote = work / "remote.git"
subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
seed = work / "seed"
subprocess.run(["git", "clone", "-q", str(remote), str(seed)], check=True, capture_output=True)
(seed / "scripts").mkdir()
(seed / "scripts" / "ingest.py").write_text(STUB)
(seed / "scripts" / "check_data.py").write_text("print('ok')\n")
sh("git add -A && git -c user.name=t -c user.email=t@t commit -qm init && git push -q origin HEAD:main", seed)
bindir = work / "bin"
bindir.mkdir()
(bindir / "gh").write_text(GH)
(bindir / "gh").chmod(0o755)


def run_job(label, exit_code, payload):
    ws = work / f"ws-{label}"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "-b", "main", f"file://{remote}", str(ws)], check=True, capture_output=True)
    temp = work / f"tmp-{label}"
    temp.mkdir()
    out = temp / "out"
    out.touch()
    env = dict(os.environ, RUNNER_TEMP=str(temp), GITHUB_OUTPUT=str(out), INPUT_DATE="", STUB_EXIT=str(exit_code),
               STUB_PAYLOAD=payload, PATH=f"{bindir}:{os.environ['PATH']}", GH_LOG=str(work / "gh.log"),
               GH_STATE=str(work / "gh.state"), GH_TOKEN="x")
    outcomes = {}
    failed = False
    for name in ("Ingest", "Check data", "Merge into main", "Fail when downloads failed"):
        step = steps[name]
        if failed:
            outcomes[name] = "skipped"
            continue
        cond = step.get("if")
        if cond:
            value = dict(line.split("=", 1) for line in out.read_text().split())
            if value.get("exit_code") != "3":
                outcomes[name] = "skipped (if)"
                continue
        proc = sh(step["run"], ws, env=env, check=False)
        outcomes[name] = f"exit {proc.returncode}"
        if proc.returncode:
            failed = True
            outcomes[name] += " " + (proc.stderr.strip().splitlines() or [""])[-1][:90]
    print(label, outcomes)


run_job("ok", 0, "day 1")
run_job("download-failed", 3, "day 1 more")
run_job("crash", 1, "should not land")
run_job("rerun-same-day", 0, "day 1 again")
run_job("no-change", 0, "day 1 again")
print(subprocess.run(["git", "--git-dir", str(remote), "log", "--format=%s", "main"], capture_output=True, text=True).stdout)
print(subprocess.run(["git", "--git-dir", str(remote), "branch", "-a"], capture_output=True, text=True).stdout)
print((work / "gh.log").read_text())
shutil.rmtree(work)
