"""Isolated Monday in Singapore for the offline time package tests."""
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = [sys.executable, str(ROOT / "bin/partner")]
sys.path.insert(0, str(ROOT / "lib"))
bad = []
tmp = tempfile.TemporaryDirectory()
folder = Path(tmp.name)
outbox = folder / "fake"
os.environ.update(PARTNER_STATE=tmp.name, PARTNER_FAKE=str(outbox), TZ="UTC")


def at(hm, day=0):
    return datetime.fromisoformat(f"2027-01-04T{hm}+08:00").timestamp() + day * 86400


def tick(hm, day=0):
    os.environ["PARTNER_NOW"] = str(at(hm, day))


tick("09:00")


def event(left, right, kind="meeting", day=0, world="company", **extra):
    return dict(start=at(left, day), end=at(right, day), kind=kind, world=world, title="预约", **extra)


def save(rows, name="calendar"):
    path = folder / (name + ".json")
    path.write_text(json.dumps(rows))
    os.utime(path, (float(os.environ["PARTNER_NOW"]),) * 2)
    return path


def cards():
    return [json.loads(line) for line in outbox.read_text().splitlines()] if outbox.exists() else []


def cli(*args, rc=0):
    r = subprocess.run([*CLI, *args], capture_output=True, text=True)
    assert r.returncode == rc, (args, r.returncode, r.stderr)
    return r.stdout.strip()


def check(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)
