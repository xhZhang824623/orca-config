#!/usr/bin/python3
"""Progress cards. Only the task update knows the step. A heartbeat is evidence about the assistant."""
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
os.environ.update(XDG_STATE_HOME=tmp.name, TZ="Asia/Singapore")
time.tzset()
cards = runpy.run_path(str(ROOT / "bin/card-render"))
fp = cards["fp"]
fp.send = fp.patch = fp.ping = fp.lark = fp.wake = Mock(side_effect=AssertionError("offline only"))
now = cards["FIXED_NOW"]
failures = []
fp.home_turn = lambda bot_key: None  # never the real Orca journal


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


def fixture(name):
    return json.loads((ROOT / f"tests/cards/task/{name}.json").read_text())["data"]


def render(data, bot="assistant", at=now):
    card = cards["render"]("task", data, bot, at)
    els = card["body"]["elements"]
    header = card["header"]
    top = json.dumps([header, els[0]], ensure_ascii=False)
    summary = card["config"]["summary"]["content"]
    assert len(summary) <= 80
    return header["template"], summary, top, els


live = fixture("heartbeat")
colour, summary, top, els = render(live)
check("current step before the history", "第 6/7 步" in top and "核对费用明细" in top)
check("estimate in first panel and notification", "预计 10:30 完成" in top and "预计 10:30" in summary)
check("assistant activity separate from task time", colour == "orange" and "09:29" in top and "查资料" in top
      and "09:20 更新" in els[-1]["content"] and "09:29" not in els[-1]["content"])
check("unknown tool is not guessed", "助手有活动" in render(dict(live, alive_what=""))[2])
check("delegating work", "助手在分派工作" in render(dict(live, alive_what="交给后台助手"))[2])
panels = [e for e in els if e["tag"] == "collapsible_panel"]
check("step history separate from evidence", len(panels) == 2 and all(not p["expanded"] for p in panels)
      and all(step["text"] in str(panels[0]) for step in live["steps"]) and live["details"] in str(panels[1]))
check("latest note stays outside folds", any(e.get("content") == live["text"] for e in els))
long_title = "例" * 24
_, summary, top, _ = render(dict(live, title=long_title))
check("full capped task name and estimate", f'"content": "{long_title}"' in top and "预计 10:30" in summary)

asking = fixture("asking")
for name in ("asking", "overdue-asking"):
    t = fixture(name)
    colour, summary, top, els = render(t)
    check(name + " yellow and actionable", colour == "yellow" and "问题卡" in summary
          and "长按对应的问题卡" in top and "「回复」" in top)
    check(name + " no desktop instructions", "Orca" not in str(els) and "bot " not in str(els))
    check(name + " estimate stays distinct from reply", ("超时" in top) == name.startswith("overdue")
          and ("原预计 08:50" if name.startswith("overdue") else "预计 10:00") in top and "截止" not in top)
check("short lists stay open", not any(e["tag"] == "collapsible_panel" for e in render(asking)[3]))
colour, summary, top, _ = render(asking, "mail")
check("no unreachable phone reply in a one-way chat", colour == "yellow" and "电脑" in top and "长按" not in top)
colour, _, top, _ = render(dict(asking, updated_ts=now))
check("newer progress supersedes old question", colour == "orange" and "问题卡" not in top)
colour, summary, top, els = render(fixture("overdue-working"))
check("overdue but busy", colour == "orange" and "超时" in summary and "09:30" in top and "后台" in top
      and "原预计 08:50" in top and "可能卡住" not in top)
stuck = dict(fixture("overdue-stuck"), updated_ts=now-2400, alive_ts=now-1200, alive_what="查资料")
colour, summary, top, els = render(stuck)
check("stuck has an optional way to ask", colour == "red" and "可能卡住" in top and "「进度」" in top
      and "「进度」" in summary and "原预计 08:50" in top)
check("stale activity cannot contradict a warning", "查资料" not in str(els) and "仍在干活" not in str(els))
check("mark old progress as historical", "上次进度记录" in els[-3]["content"] and els[-2]["content"] == stuck["text"])
warning = fp.stall_warning(dict(stuck, title=long_title, updated_ts=now-86400), now)
check("one short dated reply under the red card", len(warning) <= 80 and long_title in warning
      and "12月17日 09:30" in warning and "可能卡住" in warning and "「进度」" in warning)
colour, _, top, _ = render(dict(stuck, eta_ts=None, started_ts=now-9600, updated_ts=now-7500))
check("no estimate and two hours of silence", colour == "red" and "07:25" in top and "未更新" in top
      and "预计" not in top)
colour, summary, top, _ = render(dict(live, eta_ts=now-300))
check("grace period uses past tense", colour == "orange" and "原预计 09:25" in top and "原预计 09:25" in summary
      and "超时" not in top)
_, summary, top, _ = render(dict(live, eta_ts=now+15*3600))
check("tomorrow is dated", "12月19日 00:30" in top and "12月19日 00:30" in summary)
_, _, top, _ = render(dict(live, steps=[], eta_ts=None))
check("no inferred step or forecast", "完成时间待定" in top and "步" not in top)
_, _, top, _ = render(dict(live, steps=live["steps"][:3]))
check("skipped is not done", "完成 2/3 步" in top and "跳过 1 步" in top)
_, _, top, _ = render(dict(live, steps=[dict(state="fail", text="核对支出")]))
check("failed step is explicit", "失败" in top and "核对支出" in top)
with_failure = live["steps"] + [dict(state="fail", text="核对支出")]
_, _, _, els = render(dict(live, steps=with_failure))
check("never hide a failure in history", any("核对支出" in str(e) for e in els if e["tag"] == "div"))
with patch.object(fp, "icon_keys", return_value={}):
    _, _, _, els = render(dict(live, decisions=[dict(step=2, letter="甲", text="按部门分组", by="neal", at=now)]))
    check("text fallback and prior decision preserved", "按部门分组" in str(els) and "◉" in str(els))

# Run the timer against one fake task. Its edit must not send a new card or mark a heartbeat as a task update.
fp.STATE_DIR.mkdir(parents=True, exist_ok=True)
path = fp.task_file("assistant", "seating")
fp.save(path, dict(live, alive_ts=None, alive_what=None, message_id="om_example"))
fp.DRY_RUN = False
fp.bot_activity = lambda *_: dict(ts=now, what=fp.ASKING, idle=False)
fp.patch = Mock(return_value=(True, ""))
with patch.object(fp.time, "time", return_value=now):
    fp.heartbeat()
    fp.heartbeat()
check("one silent yellow edit", fp.patch.call_count == 1 and fp.patch.call_args.args[2]["header"]["template"] == "yellow")
check("heartbeat does not advance task time", json.loads(path.read_text())["updated_ts"] == live["updated_ts"])

# The 「停下」 button: Orca's own Stop action on our card, only while the bot is in a turn.
VALUE = {"action": "stop", "externalId": "cli_x:oc_example"}
turn = {"running": True, "stopped": None}
fp.home_turn = lambda bot_key: dict(turn)
real_stop_value, fp.stop_value = fp.stop_value, lambda bot, chat: dict(VALUE)
fp.bot_activity = lambda *_: dict(ts=now, what="查资料", idle=not turn["running"])
fp.patch = Mock(return_value=(True, ""))
last = lambda: json.dumps(fp.patch.call_args.args[2], ensure_ascii=False)
fp.save(path, dict(live, alive_ts=None, alive_what=None, message_id="om_example"))
with patch.object(fp.time, "time", return_value=now):
    fp.heartbeat()
    check("button carries Orca's stop action and asks first", json.dumps(VALUE) in last() and "让助手停下？" in last()
          and "第 6/7 步" in last())
    fp.heartbeat()
    fp.heartbeat()
    edits = fp.patch.call_count
    fp.heartbeat()
    check("no edit when nothing changed", fp.patch.call_count == edits)
    turn["running"] = False
    fp.heartbeat()
    check("turn over: button removed", fp.patch.call_count == edits + 1 and '"stop"' not in last() and "停下" not in last())
    turn["stopped"] = now - 5
    fp.heartbeat()
    check("stopped by Neal: says so and how to go on", "让助手停下了" in last() and "「继续」" in last()
          and fp.patch.call_args.args[2]["header"]["template"] == "grey")
    t = json.loads(path.read_text())
    check("a stopped task never warns as late", fp.overdue(dict(t, eta_ts=now-7200), now) is None)
    turn.update(running=True, stopped=None)
    fp.heartbeat()
    check("working again: button back, note gone", '"stop"' in last() and "让助手停下了" not in last())
fp.home_turn = lambda bot_key: None
fp.LARK_CONFIG = Path(tmp.name) / "lark.json"
fp.LARK_CONFIG.write_text(json.dumps({"apps": [{"name": "p", "appId": "cli_p"}]}))
dm = dict(profile="p", chats={"dm": "oc_dm", "patrol": "oc_group"})
check("button only in the bot's own chat", real_stop_value(dm, "oc_dm") == {"action": "stop", "externalId": "cli_p:oc_dm"}
      and real_stop_value(dm, "oc_group") is None and real_stop_value(dict(dm, other_tenant=True), "oc_dm") is None
      and real_stop_value(dict(dm, profile="gone"), "oc_dm") is None)

# Paused tasks have their own decision card. Keep the open question above the history.
paused = fixture("paused")
colour, summary, top, els = render(paused)
check("paused step and task first", colour == "yellow" and paused["title"] in top and "第 6/7 步暂停" in top
      and "预留座位" in top)
check("only the unanswered question", "第 2 题" in top and "要留几个机动座位？" in top and "讲者" not in top)
check("reply to the matching decision", "D13" in summary and "长按决策卡 D13" in top and "「回复」" in top)
check("no deadline from task ETA", "等你回复" in top and "10:00" not in render(dict(paused, eta_ts=now+1800))[2])
check("question shown just once", str(els).count("要留几个机动座位？") == 1)
panels = [e for e in els if e["tag"] == "collapsible_panel"]
check("history folds with earlier answer and pause icon", len(panels) == 2 and "第一排" in str(panels[0])
      and "img_test_wait" in str(panels[0]) and paused["details"] in str(panels[1]))
first, second = paused["questions"]
both = dict(paused, questions=[dict(first, picked=None), second], decisions=[])
check("more questions indicated", "共 2 题" in render(both)[2] and first["ask"] in render(both)[2])
failed = dict(paused, steps=[*paused["steps"][:5], dict(state="fail", text="核对座位")])
_, _, top, els = render(failed)
check("paused failure still visible", "失败" in top and any("img_test_fail" in str(e) for e in els if e["tag"] == "div"))
_, _, top, els = render(dict(paused, steps=[], title=long_title))
check("no steps or clipped title", f'"content": "{long_title}"' in top and "步" not in top and "D13" in top)
check("legacy unnumbered question", "长按决策卡" in render(dict(paused, did=None, questions=[], ask="保留几排？"))[2])
_, _, top, els = render(dict(paused, questions=[], text="请确认座位图。"))
check("plain text request before history, no invented card", "决策卡" not in top and "这里回复" in top
      and "请确认座位图。" in str(els[:2]) and str(els).count("请确认座位图。") == 1)
check("no request provided", "需要确认什么" in render(dict(paused, questions=[], text=None))[2])

due = fixture("paused-due")
for pinged in (None, now):
    _, _, top, els = render(dict(due, default_pinged=pinged))
    check(f"due plan does not prove notification or execution ({bool(pinged)})", "已过 09:00" in top
          and "原定选 A" in top and "回复" in top and not any(s in top for s in ("已通知", "已执行", "bot")))
check("ignore unauthorized legacy default", "09:00" not in render(dict(due, default_kind=None))[2])
check("date the next day's authorized plan", "12月19日 09:30" in render(dict(due, default_ts=now+86400))[2])
check("authorized recommendation", "采纳建议" in render(dict(both, default_ts=now+60, default_kind="example",
                                                        default_letter="*"))[2])

held = fixture("paused-held")
night = held["updated_ts"]
_, _, top, _ = render(held, at=night)
check("quiet hours show the earliest dispatch, not an exact promise", "最早" in top and "12月19日 08:30" in top
      and "收到决策卡 D14" in top and "下方" not in top)
check("after midnight just the time", "08:30" in render(held, at=night+3600)[2]
      and "12月19日" not in render(held, at=night+3600)[2])
_, _, top, _ = render(held, at=night+9*3600)
check("daytime retry has no invented time", "收到决策卡 D14" in top and "08:30" not in top and "长按" not in top)
check("already delivered before quiet hours", "08:30" not in render(paused, at=night)[2])
check("urgent question has no quiet-hours delay", "08:30" not in render(dict(held, ask_held=False), at=night)[2])
check("unnumbered held question", "收到决策卡后" in render(dict(held, did=None), at=night)[2])

# The first live edit precedes writing ask_held. Exercise that order without touching a real chat.
fp.patch.reset_mock()
fp.save(path, dict(live, message_id="om_example", chat="oc_example"))
args = ["feishu-push", "--as", "assistant", "--task", "seating", "--ask", "还需要加上哪几位讲者？",
        "--about", "会场需要核对讲者名单。"]
with patch.object(fp.time, "time", return_value=night), patch.object(sys, "argv", args):
    assert fp.main() == 0
saved = json.loads(path.read_text())
check("first edit names the held card", fp.patch.call_count == 1 and saved["ask_held"] and not fp.send.called
      and "12月19日 08:30" in str(fp.patch.call_args.args[2]) and saved["did"] in str(fp.patch.call_args.args[2]))

# 「谁在做、用什么模型」: only from --crew kept in the task state; old state files render exactly as before
crew = "开发：Claude Fable 5.2 · 审查：Codex"
plain_card = cards["render"]("task", live, "assistant", now)
with_crew = cards["render"]("task", dict(live, crew=crew), "assistant", now)
els = with_crew["body"]["elements"]
check("crew line right under the step panel", els[1].get("content") == f"<font color='grey'>{crew}</font>"
      and els[1].get("text_size") == "notation" and els[0] == plain_card["body"]["elements"][0])
check("old state file unchanged", cards["render"]("task", dict(live, crew=None), "assistant", now) == plain_card
      and crew not in json.dumps(plain_card, ensure_ascii=False))
check("decide card carries crew too", crew in json.dumps(cards["render"]("task", dict(paused, crew=crew), "assistant",
                                                                          now), ensure_ascii=False))
decision = json.loads((ROOT / "tests/cards/decision/named-single.json").read_text())["data"]
dec = cards["render"]("decision", dict(decision, crew=crew), "assistant", now)["body"]["elements"][-1]["content"]
check("decision card footer", crew in dec and "<font color='grey'>" in dec)
check("decision without crew unchanged", cards["render"]("decision", decision, "assistant", now)
      == cards["render"]("decision", dict(decision, crew=""), "assistant", now))
result = json.loads((ROOT / "tests/cards/result/done.json").read_text())["data"]
res = cards["render"]("result", dict(result, crew=crew), "assistant", now)["body"]["elements"][-1]["content"]
check("result card footer", res.endswith(f" · {crew}</font>"))
check("ids dropped, long text cut", fp.crew_text("开发：Codex（ctx_2231e1a81507）task_107d809d31a9") == "开发：Codex"
      and len(fp.crew_text("开发：" + "很长的模型名" * 20)) == fp.CREW_CAP and fp.crew_text("  ") == "")
fp.patch.reset_mock()
fp.save(path, dict(live, message_id="om_example", chat="oc_example"))
for argv, want in (([" --crew", crew], crew), ([], crew), (["--crew", ""], None)):
    args = ["feishu-push", "--as", "assistant", "--task", "seating"] + [x.strip() for x in argv]
    with patch.object(fp.time, "time", return_value=now), patch.object(sys, "argv", args):
        assert fp.main() == 0
    check(f"--crew kept across updates: {argv}", json.loads(path.read_text()).get("crew") == want)
raise SystemExit(bool(failures))
