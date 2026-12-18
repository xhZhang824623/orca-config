#!/usr/bin/python3
"""Check the morning reply routes and timing on a phone, including the standalone brief."""
import json
import os
from pathlib import Path
import runpy
import tempfile
import time
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
os.environ.update(XDG_STATE_HOME=tmp.name, TZ="Asia/Singapore")
time.tzset()
cards = runpy.run_path(str(ROOT / "bin/card-render"))
fp = cards["fp"]
fp.send = fp.patch = fp.lark = fp.wake = Mock(side_effect=AssertionError("offline only"))
failures = []


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


def fixture(name):
    return json.loads((ROOT / f"tests/cards/brief/{name}.json").read_text())["data"]


def render(brief, compare=False):
    card = cards["render"]("brief", brief, now=1797554700)
    els = card["body"]["elements"]
    header = card["header"]
    summary = card["config"]["summary"]["content"]
    assert len(header["title"]["content"]) <= 24 and len(summary) <= 80
    assert "18:30" not in els[-1]["content"]
    if compare:
        day = cards["render"]("day", {"brief": brief}, now=1797554700)
        check("same morning layout and summary " + brief["status"],
              day["body"]["elements"][:-1] == els[:-1] and day["config"] == card["config"]
              and day["header"]["template"] == header["template"] and "18:30" in day["body"]["elements"][-1]["content"])
    return (header["template"], summary, json.dumps(els[0], ensure_ascii=False), json.dumps(els, ensure_ascii=False))


full = fixture("full")
colour, summary, top, body = render(full, True)
check("first action and suggested time in notification", full["first"] in summary and "建议 09:30" in summary)
check("numbered reply here once", colour == "yellow" and "在这里回" in top and "#1 1A 2A" in top
      and body.count("#1 1A 2A") == 1)
check("unnumbered question in the other chat", "没编号" in top and "DigitalSurgery" in top and "对话" in top)
check("night stays between action and details", body.index(full["first"]) < body.index("夜里自动处理") < body.index("各助理进展"))
check("secondary details stay folded", '"expanded": false' in body and "底座" in body)
check("state colours match the header language", "color='yellow'>等你" in body and "color='orange'>进行中" in body
      and "color='yellow'>决定" in body)

colour, summary, top, body = render(fixture("ask"), True)
check("missing first uses question", "确认参会人数" in top and "确认参会人数" in summary)
check("reply to the owner only", "会务助理" in top and "回复人数" in top and "在这里回" not in body)
check("suggestion is not a deadline", "建议 上午" in top and "截止" not in top + summary)
colour, summary, top, body = render(fixture("quiet"), True)
check("no bots does not cancel the plan", "示例专注时间" in top and "上午" in top and "没有等你" not in body)
check("no second section without the first", "今日建议安排" in body and "②" not in body)
colour, summary, top, body = render({"status": "今天暂无安排"})
check("status alone makes no claims", colour == "grey" and "今天暂无安排" in summary and "👉" not in body and "没有等你" not in body)

numbered = fixture("numbered")
colour, summary, top, body = render(numbered, True)
hint = numbered["reply_hint"]
check("nonconsecutive numbers and split replies", hint in top and "分开回" in top and body.count(hint) == 1)
check("deadline on card and notification", "11:00 截止" in top and "11:00 截止" in summary)
check("no unnumbered shortcut", "都按建议" not in body)
_, _, top, body = render(dict(numbered, reply_hint="#7 都按建议"))
check("keep a numbered partial example", "#7 都按建议" in top and body.count("都按建议") == 1)
for invalid in ("都按建议", "#3 A #8 B", "#7 B #7 A", "#3 A #7"):
    _, _, top, body = render(dict(numbered, reply_hint=invalid))
    check(f"omit ambiguous example {invalid}", invalid not in body and "在这里回复编号和选项" in top)

choices = [{"n": n, "what": f"示例决定{n}"} for n in range(1, 11)]
long_hint = " ".join(f"#{d['n']} A" for d in choices)
_, _, top, body = render({"status": "有事等你", "bots": [{"bot": "甲", "decide": choices}], "reply_hint": long_hint})
check("long example kept whole once, with directions", "进展下方" in top and "#1 A" not in top
      and body.count(long_hint) == 1 and "都按建议" not in body)

# Exercise the brief's actual number lookup without running a child process or waking a bot.
fp.STATE_DIR.mkdir(parents=True, exist_ok=True)
items = [dict(k=3, task="hall", bot="one", did="D5"), dict(k=7, task="lunch", bot="two", did="D8")]
fp.save(fp.snapshot_file(), {"day": time.strftime("%Y-%m-%d"), "items": items})
for item in items:
    fp.save(fp.task_file(item["bot"], item["task"]), {"title": "示例决定", "state": "done"})
with patch.object(fp.subprocess, "run", return_value=Mock(returncode=0)) as run:
    rc = fp.answer_from_brief(hint, demo=True)
    commands = [call.args[0] for call in run.call_args_list]
    check("example goes to the two matching cards", rc == 0 and [cmd[2:7] for cmd in commands] == [
        ["one", "--task", "hall", "--decided", "D5 A"], ["two", "--task", "lunch", "--decided", "D8 B"]])
raise SystemExit(bool(failures))
