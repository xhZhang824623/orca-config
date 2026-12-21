#!/usr/bin/python3
"""Crash a sender with committed intents, then take over from its local replica."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "lib"))
from partnerlib import lease, state

bad = []


def check(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


def call(device, *args, status=0):
    p = subprocess.run([sys.executable, root / "bin/partner", "lease", *args, "--json"], env=dict(
        os.environ, PARTNER_STATE=str(base / device), PARTNER_DEVICE=device), text=True, capture_output=True)
    assert p.returncode == status, (args, p.stderr, p.stdout)
    return json.loads(p.stdout) if p.stdout else p.stderr


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    file, fake = base / "lease", base / "log"
    os.environ.update(PARTNER_STATE=str(base / "a"), PARTNER_NOW="123", PARTNER_FAKE=str(fake),
                      PARTNER_LEASE_FILE=str(file))
    file.write_text(json.dumps(dict(holder="", at=0, number=0)))
    take = ("take", "--confirmed-by", "neal")
    call("a", "take", status=3)
    check("only explicit confirmation takes", call("a", *take)["number"] == 1)
    check("starts as holder", call("a", "may-send")["may_send"])
    call("b", "give-back", status=3)
    old = file.read_bytes()
    file.unlink()
    check("unreachable preserves existing roles", call("a", "may-send")["may_send"]
          and not call("b", "may-send", status=3)["may_send"])
    call("b", *take, status=3)
    check("missing store never re-created", not file.exists())
    file.write_bytes(old)
    # The child dies just before delivery, or just after it but before recording success.
    for key in ("missing", "found", "unknown"):
        child = subprocess.run([sys.executable, "-c", """
import os, sys
from partnerlib import state
key = sys.argv[1]
def crash():
    if key != "missing":
        state.fake("card" if key == "found" else "unavailable", world="study", key=key)
    os._exit(17)
state.once("study", key, "card", crash)
""", key], env=dict(os.environ, PYTHONPATH=str(root / "lib")))
        assert child.returncode == 17
    # Simulate restoring just the pending world on B while A is stopped.
    (base / "b").mkdir(exist_ok=True)
    for path in (base / "a").glob("study.db*"):
        shutil.copy(path, base / "b")
    row = call("b", *take)
    check("takeover reconciles by key", {p["key"]: p["status"] for p in row["pending"]} ==
          {"missing": "done", "found": "already", "unknown": "unknown"})
    check("only three fields shared", call("a", "show") == {"holder": "b", "number": 2, "at": 123})
    check("old coordinator returns read only", not call("a", "may-send", status=3)["may_send"])
    check("take again only sees unresolved intent", [p["key"] for p in call("b", *take)["pending"]] == ["unknown"])
    check("exactly one delivery per verifiable key, none for unknown",
          sorted(e["key"] for e in map(json.loads, fake.read_text().splitlines()) if e["kind"] == "card")
          == ["found", "missing"])
    check("give back increments term", call("b", "give-back")["number"] == 4)
    call("b", "may-send", status=3)
    call("a", *take)
    check("stale replica does not resend", len([e for e in map(json.loads, fake.read_text().splitlines())
                                               if e["kind"] == "card"]) == 2)
    file.write_bytes(old)
    call("b", *take, status=3)
    check("rollback freezes former holder", not call("a", "may-send", status=3)["may_send"])
    # Exercise command construction and the Base matrix adapter without contacting the service.
    base_row = dict(number=20, holder="a", at=101)
    def cli(cmd, **kwargs):
        assert "--record-id" in cmd and "--format" in cmd and "json" in cmd
        if cmd[2] == "+record-upsert":
            base_row.update(json.loads(cmd[cmd.index("--json") + 1]))
        data = dict(fields=list(base_row), data=[list(base_row.values())])
        return subprocess.CompletedProcess(cmd, 0, json.dumps(dict(data=data)))

    with patch.dict(os.environ, PARTNER_BASE_TOKEN="test", PARTNER_BASE_TABLE="t", PARTNER_BASE_RECORD="r"), \
            patch.object(state, "fake", return_value=False), patch.object(subprocess, "run", side_effect=cli):
        check("Base read and update only the lease row",
              lease.coordinate(lease.BaseRecord(), "b", "take", "neal") == base_row ==
              dict(number=21, holder="b", at=123))
    with patch.object(lease, "config", return_value={"device": "helper"}):
        check("unregistered device cannot publish", not lease.sending_allowed())
        lease.local("helper", 1, True)
        check("current holder can publish", lease.sending_allowed())
        lease.local("helper", 2)
        check("former holder stops publishing", not lease.sending_allowed())
sys.exit(bool(bad))
