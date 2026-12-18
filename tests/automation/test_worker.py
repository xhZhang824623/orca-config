#!/usr/bin/python3
"""Only local stubs are executable on the child PATH. Never resolve the desktop's screen reader."""
import sqlite3
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

BIN = Path(__file__).resolve().parents[2] / "bin"
failures = []


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    shim = home / ".config/orca/linux-orca-cli-shim/orca"
    shim.parent.mkdir(parents=True)
    for path in (shim, home / "orca"):
        path.write_text('#!/bin/sh\necho "$0 $*"\n')
        path.chmod(0o700)

    def worker():
        return subprocess.run([sys.executable, str(BIN / "worker-start"), "--agent", "codex"],
                              env=dict(HOME=tmp, PATH=tmp), text=True, capture_output=True)

    result = worker()
    check("worker uses explicit shim", result.returncode == 0 and
          result.stdout.strip() == str(shim) + " orchestration worker-start --agent codex")
    shim.unlink()
    result = worker()
    check("missing shim fails closed", result.returncode != 0 and "shim" in result.stderr and not result.stdout)

    lint = runpy.run_path(str(BIN / "selfcheck"))["run_lint"]
    lint.__globals__["BIN"] = home
    (home / "mixed").write_text('#!/usr/bin/python3\n# linux-orca-cli-shim\n'
                                'subprocess.run(["orca", "version"])\nos.execvp("orca", args)\n')
    check("lint checks each call, even alongside a shim", len(lint()) == 2)

    # Exercise just the settings export. No access to real profile data or backup destinations.
    (home / "out").mkdir()
    export = runpy.run_path(str(BIN / "backup-orca"))["orca_settings"]
    db_path = home / "profile.db"
    with sqlite3.connect(db_path) as db:
        db.execute("create table profile_state_documents(domain, payload)")
        db.execute("insert into profile_state_documents values ('bots', '[]')")
    calls = []
    export.__globals__.update(HOME=home, DEST=home / "out", PROFILE_DB=db_path,
                              sh=lambda args: calls.append(args) or "{}", lark_profiles=lambda p: None)
    export()
    check("backup lists automations only through explicit shim",
          calls == [[str(shim), "automations", "list", "--json"]])

sys.exit(bool(failures))
