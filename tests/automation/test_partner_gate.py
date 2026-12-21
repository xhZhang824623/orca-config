"""Replay a week and exercise the live timer boundary with independent processes."""
import json
import subprocess
import sys
from unittest.mock import patch

from partner_time import CLI, at, bad, cards, check, cli, event, save, tick
from partnerlib import gate, modes, state


def offer(key, text=None, kind="info", world="company", **kwargs):
    return gate.offer(world, key, text or key, kind=kind, bot="assistant", **kwargs)


# Monday through Sunday. Later choices can wait until after the morning block.
week = ["meeting", "class", "meeting", "exam", "flight", "class", "talk"]
rows = [event("10:00", "11:00", kind, day) for day, kind in enumerate(week)]
rows += [event("11:05", "12:00", day=d) for d in (0, 2)]
save(rows)
expected = {}
for day, kind in enumerate(week):
    early, late = f"早选择{day}", f"晚选择{day}"
    expected[early], expected[late] = at("10:00", day), at("14:00", day)
    for minute in range(0, 24 * 60, 5):
        hm = f"{minute // 60:02d}:{minute % 60:02d}"
        tick(hm, day)
        if hm == "01:00":
            offer(f"夜间消息{day}")
        if hm == "09:45":
            offer(early, kind="decision", closes=at("10:50", day), prep_min=20, cost="失去名额")
            offer(late, kind="ask", closes=at("15:00", day))
        if hm == "10:00":
            offer(f"稍后交接{day}")
        if hm == "10:30" and kind == "flight":
            offer("安全事故", kind="incident_safety", urgent=True)
        gate.release()

log = cards()
check("week has zero nonurgent interruptions, including bridged meetings and quiet hours",
      all(any(at("08:30", d) <= c["at"] < at("10:00", d)
              or at("12:00" if k == "meeting" else "11:00", d) <= c["at"] < at("23:00", d)
              for d, k in enumerate(week)) for c in log if "安全事故" not in c["text"]))
check("week has zero lost choices, each asked once before its decision time",
      all(len(times := [c["at"] for c in log if key in c["text"]]) == 1 and times[0] < limit
          for key, limit in expected.items()))
check("closes during class asked before class with prep and loss",
      any(c["at"] == at("09:45", 1) and "早选择1" in c["text"] and "20 分钟" in c["text"]
          and "失去名额" in c["text"] for c in log))
check("all night and in-block items accounted for",
      all(sum(f"{label}{d}" in c["text"] for c in log) == 1 for d in range(7) for label in ("夜间消息", "稍后交接")))
check("real incident goes out separately during flight",
      any("安全事故" in c["text"] and c["at"] == at("10:30", 4) for c in log))

tick("09:00", 7)
save([event("10:00", "11:00", "class", 7)])
modes.start("travel", "2027-01-13")
check("prep plus 15 min and 25% margin leaves five minutes after class, overrides mode",
      offer("末班", kind="ask", closes=at("12:10", 7), prep_min=40) == "now")
check("exactly ten minutes after class can wait",
      offer("能等", kind="ask", closes=at("12:15", 7), prep_min=40) == "held" and not gate.release())
tick("11:00", 7)
check("last call recalculated on release", gate.release() == 0)
tick("11:05", 7)
check("mode cannot hide an approaching decision", gate.release() == 1)
modes.end()

tick("23:05", 7)
offer("普通消息")
offer("通知", closes=at("08:40", 8))
offer("晚问题", kind="question", world="study", closes=at("13:00", 8))
offer("早问题", kind="choice", world="life", closes=at("12:00", 8))
offer("过期问题", kind="decision", closes=at("07:00", 8))
check("last call during active quiet block waits", not gate.release())
tick("08:30", 8)
before = len(cards())
runs = [subprocess.Popen([*CLI, "gate", "release"], stdout=subprocess.PIPE) for _ in range(2)]
for run in runs:
    run.communicate(timeout=15)
body = cards()[-1]["text"]
check("two real releases produce one private card", all(p.returncode == 0 for p in runs)
      and len(cards()) == before + 1 and cards()[-1]["bot"] == "assistant" and not gate.release())
check("answers then expiry order, expired choices stay visible",
      "已过期，按默认处理：过期问题" in body and body.index("过期问题") < body.index("早问题")
      < body.index("晚问题") < body.index("通知") < body.index("普通消息"))
with state.Store("life") as s:
    check("no copy of the mixed card in life history", "晚问题" not in str(s.history()) and "通知" not in str(s.history()))

save([event("09:00", "10:02", day=8), event("10:12", "12:00", day=8)])
tick("09:15", 8)
check("urgent daytime meeting exception", offer("临时急事", urgent=True) == "now")
offer("短空档")
tick("10:05", 8)
check("ten minute gap starting between ticks", gate.release() == 1 and "短空档" in cards()[-1]["text"])
tick("12:00", 8)
offer(("task", 1, "dm", "day"), "旧提醒")
offer("task:v2:dm:day", "新提醒")
check("late old revision refused even at a new node", offer("task:1:dm:hour", "迟到") == "dropped")
check("held duplicate coalesces, different node and recipient independent",
      offer("task:2:dm:day", "重复") == "held" and offer("task:2:dm:hour", "近提醒") == "held"
      and offer("task:2:self:day", "另一个") == "held" and gate.release() == 3)
check("rescheduled old reminder invalidated, sent duplicate dropped",
      "新提醒" in cards()[-1]["text"] and "旧提醒" not in cards()[-1]["text"]
      and offer(("task", 2, "dm", "day"), "重复") == "dropped")
with state.Store("company") as s:
    obj = s.add("order", "改期", "active")
offer((obj["id"], 1, "dm", "day"), "已改期")
with state.Store("company") as s:
    s.update(obj, due=at("17:00", 9))
check("source revision also invalidates pending reminder", not gate.release())

# Inject only stubs. Check the exact transport command and retry after known failure.
with patch.object(state, "fake", return_value=False), patch.object(gate.subprocess, "run") as run:
    run.return_value.returncode = 1
    check("failed send stays pending", offer("故障", kind="incident_prod") == "held")
    run.return_value.returncode = 0
    check("successful retry sent once", gate.release() == 1 and not gate.release() and run.call_count == 2)
    cmd = run.call_args.args[0]
    check("DM command for true urgency", cmd[0].endswith("/bin/feishu-push")
          and cmd[1:5] == ["--as", "assistant", "--to", "dm"] and "--urgent" in cmd)
    offer("合并交接")
    with patch.object(gate.Path, "read_text", return_value='"--hand-over"'):
        gate.release()
    check("newer push helper combines waiting cards and extra lines",
          run.call_args.args[0][-2] == "--hand-over" and "合并交接" in run.call_args.args[0][-1])

offer("回执已写")
before = len(cards())
once = state.once


def stop_after_receipt(*args, **kwargs):
    once(*args, **kwargs)
    raise KeyboardInterrupt


with patch.object(state, "once", stop_after_receipt):
    try:
        gate.release()
    except KeyboardInterrupt:
        pass
offer("新消息")
check("crash after receipt cannot resend even in changed batch",
      gate.release() == 1 and len(cards()) == before + 2 and "回执已写" not in cards()[-1]["text"])
cli("gate", "missed", "--why", "准备不足", "--world", "study")
cli("gate", "interrupted")
check("failure counters", json.loads(cli("gate", "stats", "--json")) == dict(missed=1, interrupted=1, unknown=0))
with patch.object(state, "fake", return_value=False), patch.object(gate, "deliver") as send:
    send.side_effect = subprocess.TimeoutExpired("push", 90)
    offer("结果未知", kind="incident_safety")
    check("timeout held for verification, never blindly retried", not gate.release() and send.call_count == 1)
check("unknown count visible", json.loads(cli("gate", "stats", "--json"))["unknown"] == 1)
sys.exit(bool(bad))
