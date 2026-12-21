#!/usr/bin/python3
"""Heartbeat checks, endpoints and privacy with a disposable home and no network."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

base = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(base / "lib"))
from partnerlib import beat, state

scratch = tempfile.TemporaryDirectory()
home = Path(scratch.name)
log = home / "fake"
os.environ.update(HOME=str(home), XDG_STATE_HOME=str(home), PARTNER_STATE=str(home / "state"),
                  PARTNER_NOW="2027-01-04 09:00", PARTNER_FAKE=str(log))
bad = []


def test(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


def cli(*args):
    return subprocess.run([sys.executable, base / "bin/partner", "beat", *args], capture_output=True, text=True)


def write(name, age=0, body=""):
    p = home / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    os.utime(p, (state.now() - age,) * 2)
    return p


r = cli("ping")
test("unconfigured exits zero and does not ping", not r.returncode and r.stdout.strip() == "没配外部心跳" and not log.exists())
url = "https://example.invalid/private-route"
write(".config/partner/heartbeat.url", body=url)
db = ".config/orca/agent-session-domain.db"
policy = ".orca/model-policy.json"
card = "feishu-push/tasks/sample__work.json"
write(db, 900)
write(policy, 600)
write(card, body='{"state":"running"}')
disk = SimpleNamespace(free=5 * 1024**3 + 1)
proc = SimpleNamespace(returncode=0)
with patch.object(beat.subprocess, "run", return_value=proc), patch.object(beat.shutil, "disk_usage", return_value=disk):
    test("15 and 10 minute thresholds inclusive", not beat.ping() and not beat.ping())
    calls = list(map(json.loads, log.read_text().splitlines()))
    test("check Feishu first, then ping, dedup; address absent", [x["kind"] for x in calls] == ["feishu-probe", "heartbeat"]
         and url not in log.read_text())
    write(db, 901)
    test("active stale DB", beat.status() == ["db"])
    write(db + "-wal", 60)
    test("recent WAL counts", not beat.status())
    write(db + "-wal", 950)
    write(card, body='{"state":"done"}')
    test("idle old DB", not beat.status())
    write(policy, 601)
    proc.returncode = 1
    disk.free -= 1
    test("process, disk strictly above 5GB, late model-policy", beat.ping() == ["app", "disk", "policy"])
    response = MagicMock()
    response.__enter__.return_value.status = 200
    with patch.object(state, "fake", return_value=False), patch.object(beat, "urlopen") as http:
        os.environ["PARTNER_NOW"] = "2027-01-04 09:02"
        http.side_effect = [OSError(url), response]
        failed = beat.ping()
        req = http.call_args.args[0]
        test("offline Feishu, fail GET sends only codes", failed == ["app", "disk", "policy", "net"]
             and req.get_method() == "GET" and req.full_url == url + "/fail" and req.data == b"app,disk,policy,net")
        os.environ["PARTNER_NOW"] = "2027-01-04 09:03"
        write(policy)
        disk.free += 1
        proc.returncode = 0
        http.side_effect = [response, OSError(url)]
        test("normal GET address, transport error sanitized", beat.ping() == ["ping"]
             and http.call_args.args[0].full_url == url and http.call_args.args[0].get_method() == "GET")
        with state.Store("life") as store:
            receipt = store.history(action="receipt")[-1]
            test("no address in receipt", url not in str(store.receipt(receipt["key"])))
r = cli("status", "--json")
test("brief JSON, no address", not r.returncode and "problems" in json.loads(r.stdout) and url not in r.stdout + r.stderr)
r = cli("ping")
test("address never printed or faked", not r.returncode and url not in r.stdout + r.stderr + log.read_text())
sys.exit(bool(bad))
