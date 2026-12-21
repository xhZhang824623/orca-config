#!/usr/bin/python3
"""Actually restore two offline snapshots in an isolated home."""
import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

if os.getenv("PARTNER_DRILL") == "1":
    sys.exit(0)  # a restored selfcheck must not start another nested container
drill = Path(__file__).resolve().parents[2] / "bin/rebuild-drill"
module = runpy.run_path(str(drill))
bad = []


def check(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    os.environ.update(PARTNER_STATE=str(folder / "state"), PARTNER_NOW="123", PARTNER_FAKE=str(folder / "fake"))
    run = subprocess.run
    p = run([sys.executable, drill, "--sample"], text=True, capture_output=True)
    check("sample restores from restic, checks real cards and selfcheck",
          p.returncode == 0 and all("通过 | " + s in p.stdout for s in (
              "恢复快照", "助手 2 MEMORY.md", "identity/PROFILE.md", "rules/codex-global.md",
              "study 完整性", "company 条数 1/1", "card-render --check", "selfcheck")) and "分钟" in p.stdout)

    def damage(cmd, **kwargs):
        if "backup" in cmd:
            tree = kwargs["cwd"]
            (tree / ".orca/bots/two/MEMORY.md").unlink()
            (tree / ".orca/bots/one/SOUL.md").write_text("   ")
            (tree / "partner/rules/codex-global.md").unlink()
            (tree / ".local/state/partner/life.db").write_bytes(b"broken")
            path = tree / "partner/rebuild.json"
            spec = json.loads(path.read_text())
            spec["items"]["study"] += 1
            path.write_text(json.dumps(spec))
            (tree / "partner/tools/bin/card-render").write_text("raise SystemExit(1)")
        return run(cmd, **kwargs)

    with patch.object(subprocess, "run", side_effect=damage):
        repo, password = module["sample"](folder)
    p = run([sys.executable, drill, "--repo", repo, "--password-file", password], capture_output=True, text=True)
    check("missing and empty bot files both fail the drill", p.returncode == 1 and
          "缺失 | 助手 2 MEMORY.md" in p.stdout and "缺失 | 助手 1 SOUL.md" in p.stdout)
    check("bad rules, corrupt DB, wrong count and restored checks all reported",
          all("缺失 | " + s in p.stdout for s in (
              "rules/codex-global.md", "life 数据库", "study 条数 1/2", "card-render --check", "selfcheck")))
    docker = module["sandbox"](repo, password, True)
    check("disposable Docker, no network, only two read-only mounts",
          "--rm" in docker and "--network=none" in docker and "--privileged" not in docker
          and docker.count("--mount") == 2 and sum("readonly" in arg for arg in docker) == 2)
    check("password never printed or passed by value", password.read_text() not in p.stderr + p.stdout + str(docker))

    import sqlite3
    home = folder / "synthetic"
    stage = home / ".cache/partner-backup/db"
    stage.mkdir(parents=True)
    (home / ".orca/bots/example").mkdir(parents=True)
    worlds = home / ".local/state/partner"
    worlds.mkdir(parents=True)
    stage_partner = runpy.run_path(str(drill.parent / "partner-backup"))["stage_partner"]
    with sqlite3.connect(worlds / "company.db") as live:
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("CREATE TABLE objects(id)")
        live.execute("INSERT INTO objects VALUES (1)")
        live.commit()
        with patch.dict(stage_partner.__globals__, HOME=home, STAGE=stage):
            stage_partner()
        live.execute("INSERT INTO objects VALUES (2)")
        live.commit()
    manifest = json.loads((stage / "rebuild.json").read_text())
    with sqlite3.connect(stage / "worlds/company.db") as snap:
        check("immutable WAL snapshot and exact counts, missing worlds explicit",
              manifest["items"] == {"company": 1, "study": None, "life": None}
              and snap.execute("SELECT count(*) FROM objects").fetchone()[0] == 1)
    check("staged manifest maps to tools and bot list", (stage / "rebuild.json").parents[3] == home
          and manifest["bots"] == ["example"] and (home / manifest["tools"] / "bin/selfcheck").is_file())
sys.exit(bool(bad))
