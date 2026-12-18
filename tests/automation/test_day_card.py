#!/usr/bin/python3
"""Check the visible day-card instructions before the long brief or work log."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
os.environ["XDG_STATE_HOME"] = tmp.name
day = runpy.run_path(str(ROOT / "bin/day-card"))
for fp in (day["fp"], day["wc"].fp):
    fp.send = fp.patch = fp.lark = Mock(side_effect=AssertionError("offline only"))
failures = []


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


def fixture(name):
    return json.loads((ROOT / f"tests/cards/day/{name}.json").read_text())["data"]


def render(**data):
    card = day["render"]({"name": "示例助理"}, data, 1797554700)
    header, els = card["header"], card["body"]["elements"]
    title, summary = header["title"]["content"], card["config"]["summary"]["content"]
    assert len(title) <= 24 and len(summary) <= 80
    return (title, header["template"], summary, json.dumps(els[0], ensure_ascii=False),
            json.dumps(els, ensure_ascii=False))


brief = fixture("brief-only")["brief"]
title, colour, summary, top, body = render(brief=brief)
check("morning action in notification", "早报" in title and brief["first"] in summary and "建议 09:30" in summary)
check("reply before details, once", colour == "yellow" and "#1 1A 2A" in top and body.count("#1 1A 2A") == 1)
check("mixed routes", "在这里回" in top and "DigitalSurgery" in top and "对话" in top)
check("suggestion before bot list", "建议 09:30" in top and "截止" not in top and "各助理进展" not in top)
check("evening update stays in the footer", "18:30" not in top + summary and "18:30" in body)
title, colour, summary, top, body = render(**fixture("deadline"))
check("unnumbered question goes to its owner", "采购助理" in top and "回复台数" in top and "在这里回" not in top)
check("different task has its own deadline", "建议 上午" in top and "16:00 截止" in top and "交评审记录" in top)
check("night line after the action", body.index("确认样机数量") < body.index("夜里自动处理") < body.index("各助理进展"))

due = {"what": "交申请", "time": "17:00", "kind": "due"}
title, colour, summary, top, body = render(brief={"status": "今天有事到期", "plan": [due]})
check("plan fallback without a bot or first", "交申请" in top and "17:00 截止" in summary and "没有等你" not in body)
title, colour, summary, top, body = render(brief=dict(brief, first="核对清单", plan=[due]))
check("no deadline borrowed from a different task", "交申请" in top and ("17:00" not in summary or "交申请" in summary))
title, colour, summary, top, body = render(brief=dict(brief, plan=[], reply_hint=None))
check("no invented time or answer", "09:30" not in top + summary and "在这里回" in top and "1A" not in top)
title, colour, summary, top, body = render(brief={"status": "暂无安排"})
check("status alone is informational", colour == "grey" and "暂无安排" in summary and "👉" not in body)
meeting = {"what": "评审会", "time": "14:00", "kind": "meeting"}
title, colour, summary, top, body = render(brief={"status": "下午有会", "plan": [meeting]})
check("meeting time is fixed", "会议 14:00" in top and "建议" not in top and "截止" not in top)
ask = fixture("deadline")["brief"]["bots"]
title, colour, summary, top, body = render(brief={"status": "一件等你", "plan": [meeting], "bots": ask})
check("missing first keeps the question with its reply", "需要几台样机" in top and "回复台数" in top
      and "评审会 · 会议 14:00" in top)
for state, expected in [("run", "orange"), ("warn", "red"), ("wait", "yellow")]:
    title, colour, summary, top, body = render(brief={"status": "助理进展", "bots": [{"bot": "甲", "state": state}]})
    check(f"status colour for {state}", colour == expected)
choices = [{"n": n, "what": f"示例决定{n}"} for n in range(1, 11)]
hint = " ".join(f"#{d['n']} A" for d in choices)
title, colour, summary, top, body = render(brief={"status": "有事等你", "reply_hint": hint,
                                                "bots": [{"bot": "甲", "decide": choices}]})
check("long reply stays intact below", "示例决定1" in top and "#1 A" not in top and hint in body)
title, colour, summary, top, body = render(brief={"status": "有事等你", "reply_hint": "#1 A #2 B",
                                                "bots": [{"bot": "甲", "decide": choices[:2]}]})
check("separate replies are possible", "分开回" in top and "#1 A #2 B" in top)
long_task = "核对" * 20
title, colour, summary, top, body = render(brief={"status": "今天到期", "first": "检查" * 20,
                                                "plan": [dict(due, what=long_task)]})
check("long notification cannot detach the time", "17:00" not in summary and long_task in top and "17:00" in top)

title, colour, summary, top, body = render(**fixture("with-worklog"))
check("filled still needs submission", "日报" in title and colour == "yellow" and "提交" in top and "提交" in summary)
check("only today's worklog on top", "#1" not in top + summary and "早上" in body and '"expanded": false' in body)
for state, step in [("kept", "原稿"), ("not_filled", "复制")]:
    title, colour, summary, top, body = render(worklog={"status": "请在今天九点前提交", "state": state})
    check(state, colour == "yellow" and step in top and "提交" in top and "九点前" in summary)
title, colour, summary, top, body = render(**fixture("submitted"))
check("submitted has no new call to submit", colour == "green" and "已提交" in summary and "草稿" not in title
      and "提交由你" not in body and "👉" not in body)
title, colour, summary, top, body = render(worklog={"status": "正在查提交记录"})
check("missing state makes no claims", colour == "grey" and "👉" not in body and "已提交" not in summary)
title, colour, summary, top, body = render(worklog={"status": "网页还没填好", "state": "not_filled"})
check("copy instructions reach the notification", "复制" in summary and "提交" in summary and '"expanded": true' in body)
sys.exit(bool(failures))
