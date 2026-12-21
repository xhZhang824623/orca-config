#!/usr/bin/python3
"""Cards while Neal can't be reached (class, meeting, night, a mode), and the one hand-over card afterwards.
Made-up data, temp state, no network."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="handover-"))
os.environ.update(XDG_STATE_HOME=str(tmp), TZ="Asia/Shanghai", PARTNER_STATE=str(tmp / "partner"),
                  PARTNER_FAKE=str(tmp / "fake.jsonl"))
time.tzset()
loader = importlib.machinery.SourceFileLoader("feishu_push", str(ROOT / "bin/feishu-push"))
fp = importlib.util.module_from_spec(importlib.util.spec_from_loader("feishu_push", loader))
loader.exec_module(fp)
bad = 0


def check(name, ok, got=""):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  got: {str(got)[:600]}"))


def ts(s):
    return time.mktime(time.strptime(s, "%Y-%m-%d %H:%M"))


clock = [ts("2027-01-13 14:30")]
real = time.time
fp.time.time = lambda: clock[0]


def at(s):
    clock[0] = ts(s)
    os.environ["PARTNER_NOW"] = s
    fp._away.clear()


sent, edits, woken = [], [], []
fp.send = lambda bot, chat, card, key=None: (sent.append((bot["name"], chat, card, key)) or {"message_id": f"om_{len(sent)}", "chat_id": chat}, "")
fp.patch = lambda bot, mid, card, chat=None: (edits.append((mid, card)) or True, "")
fp.wake = lambda key, text: woken.append((key, text)) or True
fp.home_turn = lambda k: None
fp.bot_activity = lambda k, now=None: None
fp.release_partner = lambda now: None
fp.LARK_STATE = tmp / "lark.json"
(tmp / "partner").mkdir()
(tmp / "partner/calendar.json").write_text(json.dumps([
    {"start": ts("2027-01-13 15:30"), "end": ts("2027-01-13 18:15"), "title": "上课", "world": "study", "kind": "class"},
    {"start": ts("2027-01-14 10:00"), "end": ts("2027-01-14 11:00"), "title": "周会", "world": "company", "kind": "meeting"}]))


def push(*args):
    sys.argv = ["feishu-push", *args]
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = fp.main()
        except SystemExit as e:
            rc = e.code
    return rc, out.getvalue() + err.getvalue()


def ask(bot, task, q, *more):
    return push("--as", bot, "--task", task, "--title", f"测试事项{task}", "--ask", q, "--about", "一件编出来的事",
                "--option", "A*|按计划做", "--option", "B|先等等", *more)


at("2027-01-13 14:30")
ask("ds", "k1", "要不要今天发布？", "--closes", "17:00", "--prep", "30")
check("before class: the question goes out at once", len(sent) == 1 and "17:00 前要定，准备要 30 分钟" in json.dumps(sent[0][2], ensure_ascii=False), sent)
at("2027-01-13 15:40")
rc, out = ask("ds", "k2", "先修哪个问题？")
check("in class: held, with the time it will go", len(sent) == 1 and "18:15" in out, out)
ask("tele", "k3", "用哪种线路？", "--closes", "20:00")
push("--as", "tele", "--task", "k4", "--title", "线路测试报告", "--step", "run: 跑测试")
push("--as", "tele", "--task", "k4", "--state", "done", "--notify", "--headline", "线路测试跑完了", "--text", "都过了")
rc, out = ask("ds", "k5", "来得及吗？", "--closes", "16:30")
check("a choice that closes during class is reported to the bot", "gate missed" in out, out)
push("--reap")
check("still nothing during class", len(sent) == 1, sent[1:])
rc, out = ask("ds", "k6", "线上出故障了，回退吗？", "--urgent")
check("urgent goes through", len(sent) == 2)
fp.LARK_STATE.write_text(json.dumps({"seenMessages": [{"appId": "x", "messageId": "m", "seenAt": clock[0] * 1000}]}))
fp._away.clear()
ask("ds", "k7", "他正在手机上问，发不发？")
check("Neal just wrote on Feishu: cards are not held", len(sent) == 3)
fp.LARK_STATE.unlink()
fp._away.clear()
at("2027-01-13 18:20")
n = len(sent)
push("--reap")
card = json.dumps(sent[n][2], ensure_ascii=False) if len(sent) > n else ""
check("after class: exactly one card, in the Assistant's chat", len(sent) == n + 1 and sent[n][0] == "Assistant", [s[0] for s in sent[n:]])
check("it holds every question and the result", all(x in card for x in ("先修哪个问题", "用哪种线路", "来得及吗", "线路测试跑完了")), card)
check("first to expire first; an expired one says so", card.index("来得及吗") < card.index("用哪种线路") < card.index("先修哪个") and "已过时限" in card, card)
check("the ready answer uses the day's numbers", "都按推荐就回" in card and "#" in card, card)
push("--reap")
check("nothing is sent twice", len(sent) == n + 1)
(tmp / "demo.json").write_text(json.dumps(sent[n][2], ensure_ascii=False))
rc, out = push("--pending")
k = next(x.split("\t")[0] for x in out.splitlines() if "测试事项k2" in x)
fp.subprocess.run, keep = (lambda cmd, **kw: type("R", (), dict(zip(("returncode", "stdout", "stderr"), (*push(*cmd[1:]), ""))))()), fp.subprocess.run
rc, out = push("--answer", f"{k} A")
fp.subprocess.run = keep
t = json.loads(fp.task_file("ds", "k2").read_text())
check("answering by number closes the question and wakes the bot", rc == 0 and t["state"] == "done" and woken and woken[-1][0] == "ds", (rc, out, t["state"]))
check("an update of an already listed question sends no second card", (push("--as", "tele", "--task", "k3", "--text", "补充一句"), len(sent))[1] == n + 1, sent[n + 1:])
at("2027-01-14 10:10")
ask("tele", "k8", "只有一件，怎么发？")
at("2027-01-14 11:05")
n = len(sent)
push("--reap")
check("a single held question goes out as its own card", len(sent) == n + 1 and sent[n][0] == "TeleSurgery", [s[0] for s in sent[n:]])
at("2027-01-14 23:30")
n = len(sent)
ask("ds", "k9", "夜里问的，明早发？")
ask("juan", "j1", "给家里的一条，明早发？")
at("2027-01-15 08:35")
push("--reap")
check("night cards go out in the morning, Juan-Assistant's too", sorted(s[0] for s in sent[n:]) == ["DigitalSurgery", "Juan-Assistant"], [s[0] for s in sent[n:]])
sys.path.insert(0, str(ROOT / "lib"))
from partnerlib import modes  # noqa: E402
modes.start("sprint", "2027-01-20", "ds")
at("2027-01-15 09:00")
n = len(sent)
ask("ds", "m1", "冲刺里的事，发吗？")
ask("tele", "m2", "冲刺外的事，发吗？")
check("sprint: only the project in the sprint may ask by day", [s[0] for s in sent[n:]] == ["DigitalSurgery"], [s[0] for s in sent[n:]])
at("2027-01-15 20:05")
push("--reap")
check("…the rest arrives at 20:00", "TeleSurgery" in [s[0] for s in sent[n:]], [s[0] for s in sent[n:]])
(fp.CONFIG / "nope").exists()
fp.partner_mod = lambda name: None
at("2027-01-14 10:10")
check("a broken calendar never holds a card by day", not fp.quiet_now(clock[0], "ds"))
print("FAILED" if bad else "all passed")
sys.exit(1 if bad else 0)
