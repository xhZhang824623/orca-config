#!/usr/bin/python3
"""The same chat can have several yellow cards. Check the actual reply examples and the redraw path."""
import json
import os
from pathlib import Path
import re
import runpy
import tempfile
import time
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
os.environ.update(XDG_STATE_HOME=tmp.name, TZ="Asia/Shanghai")
time.tzset()
cards = runpy.run_path(str(ROOT / "bin/card-render"))
fp, now = cards["fp"], cards["FIXED_NOW"]
fp.lark = fp.send = fp.patch = Mock(side_effect=AssertionError("offline only"))
bot = {"name": "示例助理"}
failures = []


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


def fixture(name):
    data = json.loads((ROOT / f"tests/cards/decision/{name}.json").read_text())["data"]
    assert data.pop("named")
    return data


def parts(card):
    header = card["header"]
    assert header["template"] == "yellow"
    els = card["body"]["elements"]
    return (header["title"]["content"], card["config"]["summary"]["content"],
            json.dumps(els[0], ensure_ascii=False), json.dumps(els, ensure_ascii=False))


def render(t):
    return parts(fp.render_decision(bot, t, now, named=True))


def examples(t, expected):
    title, summary, top, body = render(t)
    did = t["did"]
    check(f"{did} on header and notification", did in title and did in summary[:10])
    check(f"{did} reply before context", "这里" in top and re.findall("「(.*?)」", top) == expected)
    check(f"{did} no ambiguous or repeated examples", re.findall("「(.*?)」", body) == expected)
    for raw in re.findall("「(.*?)」", top):
        picks = fp.parse_picks(raw, fp.open_questions(t), did)
        check(f"{raw} answers just the open questions", [q for q, _ in picks] == fp.open_questions(t))
    return top


single, multi = fixture("named-single"), fixture("named-multiple")
top = examples(single, ["D12 A", "D12 B"])
check("authorized default on first screen", "10:00" in top and "授权" in top and "选 A" in top)
top = examples(multi, ["D13 1A 2B", "D13 都按建议"])
check("no deadline invented", "等你回复" in top and "10:00" not in top)
check("a verdict does not hide the reply", "D13 都按建议" in render(dict(multi, verdict="建议留四个座位"))[2])
try:
    fp.parse_picks("D12 A", single["questions"], "D13")
except SystemExit:
    check("wrong card number rejected", True)
else:
    check("wrong card number rejected", False)

first, second = multi["questions"]
partial = dict(multi, questions=[dict(first, picked="B"), second])
examples(partial, ["D13 2A", "D13 2B"])
check("old answer stays visible", "✓ B" in render(partial)[3])
unmarked = dict(first, options=[dict(o, rec=False) for o in first["options"]])
top = render(dict(multi, questions=[unmarked, second]))[2]
check("no blanket recommendation when one is missing", "D13 1A 2B" in top and "都按建议" not in top)
for qs in ([dict(first, options=[])], [dict(first, options=[]), dict(second, options=[])],
           [first, dict(second, options=[])]):
    top = render(dict(multi, questions=qs))[2]
    check(f"free text with {len(qs)} questions and {len(qs[0]['options'])} choices",
          "D13 " in top and "都按建议" not in top and (len(qs) == 1 or "题号" in top))
top = render(dict(single, default_kind=None))[2]
check("ignore unauthorized legacy default", "10:00" not in top and "等你回复" in top)
top = render(dict(single, default_ts=now - 60))[2]
check("after deadline keep reply without claiming execution", "已过" in top and "D12 A" in top and "已执行" not in top)
check("next day default includes date", "12月19日" in render(dict(single, default_ts=now + 86400))[2])
top = render(dict(multi, default_ts=now + 1800, default_kind="example", default_letter="*"))[2]
check("authorized recommendation on the same card", "10:00" in top and "采纳建议" in top and "D13 都按建议" in top)
many = [dict(first["options"][0], letter=x, rec=x == "E") for x in "ABCDE"]
top = render(dict(single, questions=[dict(first, options=many)]))[2]
check("many options use one named example", re.findall("「(.*?)」", top) == ["D12 E"])
long_ask = "这次报名表里还没有填写联系电话的参会者是否也要列入签到名单？"
title, summary, top, body = render(dict(single, questions=[dict(first, ask=long_ask)]))
check("long question preserved and number visible", len(title) <= 24 and "D12" in title and long_ask in top)
check("notification stays short", len(summary) <= 60 and "D12" in summary)
legacy = dict(single, did=None)
check("no invented card number for old tasks", render(legacy) == parts(fp.render_decision(bot, legacy, now)))
check("custom reply route retained", "请到原对话回答" in render(dict(multi, hint="请到原对话回答"))[2])

# send_question must redraw the first card when the second appears, only in the same chat.
fp.STATE_DIR.mkdir(parents=True)
fp.save(fp.STATE_DIR / "assistant__other.json", dict(single, chat="oc_other", ask_msg="other", did="D11"))
fp.send = Mock(side_effect=[({"message_id": mid}, "") for mid in ("one", "two")])
fp.patch = Mock(return_value=(True, ""))
for name, data in [("one", single), ("two", multi)]:
    fp.send_question("assistant", bot, dict(data), now, fp.STATE_DIR / f"assistant__{name}.json")
sent = [parts(c.args[2]) for c in fp.send.call_args_list]
check("different chat leaves first card simple", "D12 A" not in sent[0][3])
check("second card names itself", "D13 都按建议" in sent[1][2])
check("only the earlier card in this chat is redrawn", fp.patch.call_count == 1 and
      fp.patch.call_args.args[1] == "one" and "D12 A" in parts(fp.patch.call_args.args[2])[2])
raise SystemExit(bool(failures))
