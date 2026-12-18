#!/usr/bin/python3
"""Check the worklog on its own and inside the evening card, with no live state or messages."""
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
worklog = day["wc"]
for fp in (worklog.fp, day["fp"]):
    fp.send = fp.patch = fp.lark = Mock(side_effect=AssertionError("offline only"))

bot, now = {"name": "示例助理"}, 1797589800
failures = []


def check(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        failures.append(name)


def text(obj):
    return json.dumps(obj, ensure_ascii=False)


def fixture(name):
    return json.loads((ROOT / f"tests/cards/worklog/{name}.json").read_text())["data"]


def render(data):
    card = worklog.render(bot, data, now)
    header = card["header"]
    summary = card["config"]["summary"]["content"]
    assert len(header["title"]["content"]) <= 24 and len(summary) <= 80
    assert header["subtitle"]["content"] == data["status"]
    return header, summary, card["body"]["elements"]


for name, step in [("filled", "核对"), ("kept", "原稿"), ("not-filled", "复制")]:
    data = fixture(name)
    header, summary, els = render(data)
    top = text(els[0])
    check(name + " draft needs attention", header["template"] == "yellow" and "草稿" in header["title"]["content"])
    check(name + " notification", "日报" in summary and "提交" in summary and (name == "filled" or step in summary))
    check(name + " action and destination first", step in top and "工作日志" in top and "提交" in top
          and data.get("where", "") in top and text(els).count("👉") == 1)
    check(name + " no repeat reminder at the bottom", "提交" not in text(els[-1]))
    copy = [e for e in els if "纯文本" in text(e.get("header"))]
    check(name + " exact copy once", len(copy) == 1 and copy[0]["elements"][0]["content"] == worklog.plain_text(data)
          and copy[0]["expanded"] == (name == "not-filled"))
    evening = day["render"](bot, {"worklog": data, "brief": {"status": "早上暂无安排"}, "brief_ts": now - 36000}, now)
    combined = evening["body"]["elements"]
    check(name + " same worklog plus folded morning", evening["header"] == header
          and evening["config"]["summary"]["content"] == summary and combined[:-2] == els[:-1]
          and "早上" in text(combined[-2]) and combined[-2].get("expanded") is False)

filled = fixture("filled")
header, summary, els = render(filled)
check("no assumed deadline", "截止" not in summary + text(els[0]) and "18:30" not in summary + text(els[0]))
check("missing sources before projects", filled["missed"] in text(els[:2]) and text(els).count(filled["missed"]) == 1)
check("ready to merge is not finished", "完成 1" in text(els) and "完成 2" not in text(els)
      and "color='green'>可合并" not in text(els))
header, summary, els = render(fixture("not-filled"))
check("supplied deadline survives", "20:00" in summary)
check("copy and deadline fit a short notification", summary.index("20:00") <= 17 and "复制" in summary[:8])
check("copy above breakdown", els[1].get("expanded") is True and "纯文本" in text(els[1].get("header")))
check("unfinished is not green", "完成 2" not in text(els) and "color='green'>未完成" not in text(els))
header, summary, els = render(fixture("submitted"))
check("submitted is complete", header["template"] == "green" and "草稿" not in text(header) and "18:15" in summary)
check("submitted is not asked to submit again", "👉" not in text(els) and "提交" not in text(els))
header, summary, els = render({"status": "今晚八点截止", "state": "kept"})
check("deadline without submission verb", "核对原稿" in summary and "今晚八点截止" in summary)
for state in (None, "unknown"):
    header, summary, els = render({"status": "还在核对记录", "state": state})
    check(f"no claims for {state}", header["template"] == "grey" and "👉" not in text(els)
          and "提交" not in summary + text(els))

long_notes = ["核对会务安排" * 12, "明天再核对人数"]
missed = "未读到会议记录" * 16
header, summary, els = render(dict(filled, notes=long_notes, missed=missed))
folds = [e for e in els if e.get("expanded") is False]
check("long caveats folded intact", missed in text(folds) and all(n in text(folds) for n in long_notes)
      and "没读到" in text(els[1].get("header")))
items = [{"project": "会场", "lines": [f"核对第{i}排（完成）" for i in range(1, 8)]}]
header, summary, els = render(dict(filled, items=items))
visible = text([e for e in els if e.get("expanded", True)])
check("long project list keeps totals visible", "完成 7" in visible and "核对第7排" not in visible
      and any("核对第7排" in text(e) and "项目明细" in text(e) for e in els))
header, summary, els = render(dict(fixture("not-filled"), items=items))
check("manual copy still first without nested panels", els[1].get("expanded") and "核对第7排" in text(els[1])
      and all("collapsible_panel" not in text(e.get("elements")) for e in els))
sys.exit(bool(failures))
