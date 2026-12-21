#!/usr/bin/python3
"""Local checkpoints work even before the first device joins."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

partner = Path(__file__).resolve().parents[2] / "bin/partner"
bad = []


def check(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


def scene(*args, status=0):
    p = subprocess.run([sys.executable, partner, "scene", *args], capture_output=True, text=True, cwd=tmp)
    assert p.returncode == status, (args, p.stderr)
    if "--json" in args:
        assert len(p.stdout.splitlines()) == 1
        return json.loads(p.stdout)
    return p.stdout


with tempfile.TemporaryDirectory() as tmp:
    os.environ.update(PARTNER_STATE=tmp, PARTNER_NOW="123", PARTNER_FAKE=tmp + "/log")
    os.environ.pop("PARTNER_VIA", None)
    saved = scene("save", "--world", "study", "--title", "草稿", "--external", "已发", "--json")
    sid = saved["id"]
    check("resume list", scene("list").startswith("可以接着做的") and sid in scene("list"))
    scene("save", "--id", sid, "--world", "study", "--next", "修订", "--json")
    v = scene("open", sid, "--json")
    check("partial checkpoint retains past actions outside git", v["external"] == "已发" and
          v["next"] == "修订" and not v["commit_changed"])
    scene("open", sid, "--world", "life", status=3)
    scene("push", "--world", "study", "--via", tmp, status=3)
    scene("done", sid)
    scene("open", sid, status=3)
    check("done cannot be resumed", not scene("list", "--json"))
sys.exit(bool(bad))
