#!/usr/bin/python3
"""Offline timer replay, including a real SIGKILL after the send intent commits."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

base = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(base / "lib"))
from partnerlib import deadlines as dl, state

scratch = tempfile.TemporaryDirectory()
bad = []


def test(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


def reset():
    global root, nowmd, fake
    root = Path(tempfile.mkdtemp(dir=scratch.name))
    nowmd, fake = root / "NOW.md", root / "fake"
    os.environ.update(PARTNER_STATE=str(root), PARTNER_NOWMD=str(nowmd), PARTNER_FAKE=str(fake),
                      PARTNER_NOW="2027-01-01 17:59", PARTNER_LARK_CLI="lark-cli")
    nowmd.write_text("")


def today(when):
    os.environ["PARTNER_NOW"] = "2027-01-" + when


def line(due, title="交作业", key="a"):
    return f"- [01-01 · study] {title}：先检查。截止：{due}。交回 〔#{key}〕\n"


def sent(kind="deadline"):
    return [x for x in map(json.loads, fake.read_text().splitlines()) if x["kind"] == kind] if fake.exists() else []


def cli(cmd):
    out = subprocess.check_output([sys.executable, base / "bin/partner", "deadlines", cmd, "--json"], text=True)
    return json.loads(out)


REAL_NODES, dl.NODES = dl.NODES, {}       # the engine with all three nodes; which source gets which is tested at the end
reset()
nowmd.write_text(line("2027-01-08"))
with state.Store("life") as s:
    s.add("commitment", "取包裹", "open", due=state.now() + 600)
    s.add("commitment", "已完成", "done", due=state.now() + 600)
with state.Store("company") as s:
    s.add("order", "校验", "running", due="2027-01-07 13:19")
    s.add("order", "取消", "cancelled", due="2027-01-07")
    s.add("order", "无日期", "draft")
cache = root / "tasks.json"
cache.write_text(json.dumps({"data": {"items": [
    dict(guid="t", summary="缓存", due={"timestamp": str(int(state.now() * 1000 + 700000))}, completed_at="0"),
    dict(guid="b", summary="完成", due={"timestamp": "1"}, completed_at="1")]}}))
rows = dl.upcoming(state.now() + 8 * dl.DAY)
test("four sources, open only, sorted, exact fields and world", [r["title"] for r in rows] ==
     ["取包裹", "缓存", "校验", "交作业"] and [r["world"] for r in rows] == ["life", "company", "company", "study"]
     and all(set(r) == {"title", "key", "world", "source", "at"} for r in rows))
test("date-only 18:00, explicit time and until", rows[-1]["at"] == state.now() + 7 * dl.DAY + 60
     and dl.datetime.fromtimestamp(rows[2]["at"]).strftime("%H:%M") == "13:19" and dl.upcoming(rows[1]["at"]) == rows[:2])
cache.write_text(json.dumps([dict(key="task:a", at=int(state.now()) + 500, title="复习", world="study", source="飞书任务")]))
test("sync task cache with key and at", [d["title"] for d in dl.upcoming(state.now() + 500)] == ["复习"])

reset()
nowmd.write_text(line("2027-01-08"))
test("before 7 days nothing sent, missing optional cache is fine", cli("check") == [] and not sent())
with patch.dict(os.environ, MODEL_QUOTA="0"), patch("subprocess.run", side_effect=AssertionError):
    for n, when in enumerate(("01 18:00", "07 09:00", "08 14:00"), 1):
        today(when)
        test(f"node {when}, repeat, no model or subprocess", len(dl.check()) == 1 and not dl.check() and len(sent()) == n)
test("one per key, due and node", [x["key"].split(":")[-1] for x in sent()] == ["7d", "1d", "4h"])
today("09 08:00")
test("past deadlines still reconciled, no false miss", cli("reconcile") == [] and not dl.check())
reset()
nowmd.write_text(line("2027-01-08"))
today("01 18:10")
dl.check()
nowmd.write_text(line("2027-01-15"))
today("07 09:00")
test("old date void including old 1-day node", not dl.check())
today("08 18:00")
test("moved date gets its own 7-day reminder", len(dl.check()) == 1 and len(sent()) == 2)
today("16 08:00")
test("yesterday's missed 4-hour reminder reported once", "交作业" in cli("reconcile")[0]
     and len(dl.reconcile()) == 1 and len(sent()) == 3)
reset()
nowmd.write_text(line("2027-01-08"))
today("01 18:00")
script = """
import os, signal
from partnerlib import deadlines, state
state.fake = lambda *a, **kw: os.kill(os.getpid(), signal.SIGKILL)
deadlines.check()
"""
r = subprocess.run([sys.executable, "-c", script], env=dict(os.environ, PYTHONPATH=str(base / "lib")))
test("SIGKILL between intent and send, next tick refuses blind replay",
     r.returncode == -signal.SIGKILL and "待核实" in dl.check()[0] and not sent())
today("02 08:30")
test("unsettled intent counts as missing", len(dl.reconcile()) == 1)
test("verified absent on other side, recover just once", len(dl.check(verify=lambda k: False)) == 1
     and not dl.check() and len(sent()) == 2 and not dl.reconcile())

reset()
nowmd.write_text(line("2027-01-22"))
dl.check()
today("02 08:30")
nowmd.write_text("格式换掉了")
test("zero parse after yesterday's success rings an alarm", dl.ALARM in dl.check() and sent()[0]["title"] == dl.ALARM)
nowmd.unlink()
test("unreadable file alarm repeated locally, same-day send deduplicated", dl.ALARM in cli("check") and len(sent()) == 1)
(root / "tasks.json").write_text("not json")
with state.Store("life") as s:
    s.add("order", "补货", "running", due=state.now() + 300)
test("corrupt cache alarm alongside healthy source", dl.ALARM in dl.check() and len(sent()) == 3 and "补货" in sent()[-1]["text"])

reset()
nowmd.write_text(line("2027-01-99") + line("2027-01-01 18:30", key="good"))
test("malformed row rings alarm without losing valid neighbor", dl.ALARM in dl.check() and len(sent()) == 2
     and "交作业" in sent()[-1]["text"])
reset()
with state.Store("study") as s:
    order = s.add("order", "按时检查", "running", due="2027-01-08")
dl.check()
today("02 07:30")
with state.Store("study") as s:
    s.update(order, status="closed")
test("missed yesterday then closed before reconciliation still reported", len(dl.reconcile()) == 1
     and "提醒缺回执" in sent()[0]["text"])

reset()
nowmd.write_text(line("2027-01-15") + line("2027-04-01", key="far"))
test("private calendar through CLI, within 60 days, second run quiet", len(cli("calendar")) == 1 and not dl.calendar())
args = sent("calendar")[-1]["argv"]
body = json.loads(args[args.index("--data") + 1])
test("private, one last reminder, no guests, idempotency key", args[:4] == ["lark-cli", "calendar", "events", "create"]
     and "--idempotency-key" in args and body["visibility"] == "private" and "attendees" not in body
     and body["reminders"] == [{"minutes": 120}])
nowmd.unlink()
test("unreadable source cannot erase calendar", dl.ALARM in dl.calendar() and len(sent("calendar")) == 2)
nowmd.write_text(line("2027-01-19"))
dl.calendar()
nowmd.write_text(line("2027-01-15"))
dl.calendar()
nowmd.write_text(line("2027-01-15", key="other"))
dl.calendar()
ops = [v["argv"] for v in sent("calendar") if v["argv"][2] == "events"]
test("move, move back, remove, add, stable event id", [a[3] for a in ops] == ["create", "patch", "patch", "delete", "create"]
     and len({a[a.index("--event-id") + 1] for a in ops[1:4]}) == 1 and not dl.calendar())

reset()
nowmd.write_text(line("2027-01-20"))
calls = []


def stub(argv):
    calls.append(argv)
    return {"calendars": [{"calendar": {"calendar_id": "primary-one"}}], "event": {"event_id": "event-one"}}


with patch.object(state, "fake", return_value=False):
    dl.calendar(stub)
    nowmd.write_text(line("2027-01-21"))
    dl.calendar(stub)
    nowmd.write_text(line("2027-04-01"))
    dl.calendar(stub)
test("injected CLI carries server calendar and event ids through update and removal",
     [c[3] for c in calls] == ["primary", "create", "patch", "delete"]
     and all("primary-one" in c for c in calls[1:]) and all("event-one" in c for c in calls[2:]))
dl.NODES = REAL_NODES
reset()
nowmd.write_text("## 学习\n" + line("2027-01-08 09:00") + "## 生活与工具\n" + line("2027-01-08", "续签证件", "b").replace("study", "小助手"))
test("a NOW.md line belongs to its section's world", [d["world"] for d in dl.upcoming(state.now() + 9 * dl.DAY)] == ["study", "life"])
with state.Store("company") as s:
    s.add("order", "发布", "running", due="2027-01-08 09:00")
seen = set()
for when in ("01 18:00", "07 09:00", "07 21:59", "07 22:00", "08 05:00", "08 14:00"):
    today(when)
    dl.check()
    for x in sent():
        if x["key"] not in seen:
            seen.add(x["key"])
            print("    ", when, x["key"].split(":", 1)[1])
got = sorted((x["key"].split(":")[1], x["key"].split(":")[-1], x["at"]) for x in sent())
test("NOW.md dates: only the reminders Feishu does not send itself", [k[1] for k in got if k[0] == "NOW.md"] == ["4h", "4h", "7d", "7d"])
test("an order gets all three", sorted(k[1] for k in got if k[0] == "order") == ["1d", "4h", "7d"])
night = [time.localtime(k[2]).tm_hour for k in got]
test("a 9 o'clock deadline is reminded the evening before, never at 5 in the morning", 5 not in night and 22 in night)
sys.exit(bool(bad))
