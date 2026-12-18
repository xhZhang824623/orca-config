#!/usr/bin/python3
"""Offline wording and evidence checks for the plain-text reply under a false limit card."""
import json
import os
from pathlib import Path
import re
import runpy
import sys
import tempfile
import time
from unittest.mock import Mock

HERE = Path(__file__).resolve().parent
tmp = tempfile.TemporaryDirectory()
os.environ.update(HOME=tmp.name, XDG_STATE_HOME=tmp.name)
status = runpy.run_path(str(HERE.parents[1] / "bin/status-truth"))
fp, mp = status["fp"], status["mp"]
fp.lark = fp.send = fp.patch = mp.bots = Mock(side_effect=AssertionError("offline only"))
fp.BOTS = {"sample": {"name": "Sample"}}
now = time.mktime((2026, 1, 5, 14, 18, 0, 0, 0, -1))
failures = []


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


def render(activity=None, tier="opus", weekly=79, fable=None, reset=None, age=120):
    def series(key):
        pct = {"weekly": weekly, "fableWeekly": fable}[key]
        return [] if pct is None else [(now - age, pct, reset)]

    mp.series = series
    act = None
    if activity:
        what = activity["what"]
        act = dict(ts=now - activity["age"], idle=activity["idle"], what=fp.ASKING if what == "asking" else what)
    fp.bot_activity = lambda key, ts: act
    text, why = status["verdict"]("sample", now, {"Sample": tier})
    assert (text is not None) == (why == "false alarm")
    return text


cases = json.loads((HERE / "fixtures/status-truth.json").read_text())
for case in cases:
    text = render(case["activity"])
    check(case["case"] + " reply", text == case["reply"])
    check(case["case"] + " phone length and language", text and len(text) <= 80 and not re.search("[a-zA-Z]", text))

stale = dict(what="查资料", age=fp.ALIVE_FRESH, idle=False)
check("stale activity is unknown", render(stale) == render())
check("recent work without a tool name", "还在忙" in render(dict(stale, what="", age=1)))
check("fractional reading", "已用 79.5%" in render(weekly=79.5))
check("never round up to a full quota", "100%" not in render(weekly=99.99999))
reset = render(weekly=100, reset=now - 60)
check("a reset is not a measured zero", "已重置" in reset and "0%" not in reset and "14:16" not in reset)
check("both quotas readable and available", render(tier="fable", fable=75) == render())
for reason, args in [
    ("weekly limit", dict(weekly=100)), ("missing reading", dict(weekly=None)),
    ("stale reading", dict(age=mp.STALE + 1)), ("other model", dict(tier="codex")),
    ("missing model quota", dict(tier="fable")), ("model limit", dict(tier="fable", fable=100)),
]:
    check("no correction for " + reason, render(**args) is None)

sys.exit(bool(failures))
