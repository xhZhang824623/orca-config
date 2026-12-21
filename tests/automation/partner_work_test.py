"""Exercise the four registered parsers with an isolated clock, store and outside-action log."""
import argparse
import io
import json
import os
import shlex
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

tmp = tempfile.TemporaryDirectory()
fake = Path(tmp.name) / "outside.jsonl"
os.environ.update(PARTNER_STATE=tmp.name, PARTNER_NOW="2027-01-04 09:00", PARTNER_FAKE=str(fake))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from partnerlib import archive, commit, decide, state, work

parser = argparse.ArgumentParser()
areas = parser.add_subparsers(required=True)
for module in (archive, commit, decide, work):
    module.register(areas)
bad = []


def check(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


def run(command, world="company", plain=False):
    args = shlex.split(command)
    if world:
        args.extend(["--world", world])
    if not plain:
        args.append("--json")
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(io.StringIO()):
        a = parser.parse_args(args)
        a.run(a)
    lines = out.getvalue().splitlines()
    if plain:
        assert all(len(line) <= 60 for line in lines), lines
        return out.getvalue()
    assert len(lines) == 1, lines
    return json.loads(lines[0])


def refuses(command, world="company", plain=False):
    try:
        run(command, world, plain)
    except state.Refused:
        return True
    except SystemExit as e:
        return e.code == 2
    return False


def advance(hours):
    os.environ["PARTNER_NOW"] = str(state.now() + hours * 3600)


def finish():
    check("no outside actions", not fake.exists())
    sys.exit(bool(bad))
