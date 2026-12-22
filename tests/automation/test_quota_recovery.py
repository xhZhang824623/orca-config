#!/usr/bin/python3
"""Real SQLite journal shapes and CLI receipts. No network or running desktop needed."""
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

root = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
d = Path(tmp.name)
os.environ["XDG_STATE_HOME"] = str(d)
loader = importlib.machinery.SourceFileLoader("recovery", str(root / "bin/quota-recovery"))
q = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(q)
q.oa.DB, q.RUNS, q.STATE = d / "sessions", d / "runs", d / "state"
bad = []


def check(label, ok):
    print("PASS" if ok else "FAIL", label)
    if not ok:
        bad.append(label)


bot = dict(name="Assistant", folder="assistant", agent="codex", chatSessionId="home")
rec = dict(provider="antigravity", location=dict(executionHostId="local"),
           lease=dict(runtimeFence=7), lastTurn=dict(state="settled", outcome="failure", at=1000000))
limit = dict(kind="usageLimitReached")
with sqlite3.connect(q.oa.DB) as db:
    db.executescript("""CREATE TABLE agent_session_records(session_id, record_json);
    CREATE TABLE journal_items(session_id, epoch, item_id, turn_item_id, opener_item_id,
        kind, hidden, turn_completed_at, ordinal, payload_json, message_role, lifecycle_state);
    CREATE TABLE agent_session_command_receipts(operation_id, method, status);""")
    db.execute("INSERT INTO agent_session_records VALUES ('topic',?)", (json.dumps(rec),))
    db.execute("INSERT INTO journal_items VALUES ('topic',1,'turn',NULL,'request','turn',0,1000000,2,'{}',NULL,'completed')")
    db.execute("INSERT INTO journal_items VALUES ('topic',1,'limit','turn',NULL,'status',0,NULL,3,?,NULL,NULL)",
               (json.dumps({"body": {"failure": limit}}),))
    db.execute("INSERT INTO agent_session_records VALUES ('executor',?)", (json.dumps(rec),))
    db.execute("""INSERT INTO journal_items SELECT 'executor',epoch,item_id,turn_item_id,opener_item_id,
        kind,hidden,turn_completed_at,ordinal,payload_json,message_role,lifecycle_state FROM journal_items
        WHERE session_id='topic'""")
with sqlite3.connect(q.RUNS) as db:
    db.executescript("""CREATE TABLE runs(id, coordinator_orca_session_id);
    CREATE TABLE dispatch_contexts(id, assignee_orca_session_id);
    CREATE TABLE worker_dispatches(dispatch_id);
    INSERT INTO dispatch_contexts VALUES ('old0','executor');
    INSERT INTO worker_dispatches VALUES ('old0');
    INSERT INTO runs VALUES ('r','topic');
    CREATE TABLE tasks(id, run_id, status, completed_at);""")
    db.executemany("INSERT INTO tasks VALUES (?,'r','dispatched',NULL)", [(str(i),) for i in range(4)])


def worker(i, activity="done"):
    return dict(runId="r", taskId=str(i), dispatchId="old" + str(i), dispatchStatus="dispatched",
                projection=dict(host=dict(kind="local"), resource=dict(state="owned"), outcome="in_progress",
                                stage=dict(activity=activity), liveness=dict(verdict="live"),
                                provider=dict(id="antigravity"), workspace=dict(id="ws" + str(i))))


rows = [worker(i) for i in range(4)] + [worker(9)]
logs = {w["dispatchId"]: [dict(role="system", timestamp=1000000, blocks=[dict(failure=limit)])] for w in rows}
logs["old3"][-1]["role"] = "user"


def cli(*args):
    if args[:2] == ("bot", "chats"):
        return dict(chats=[dict(id="topic"), dict(id="executor")])
    if args[1] == "worker-list":
        more = "--cursor" not in args
        return dict(workers=rows[:2] if more else rows[2:], page=dict(hasMore=more, nextCursor="next"))
    assert args[1] == "worker-read"
    return dict(dispatchId=args[-1], transcript=dict(messages=logs[args[-1]]))


q.local, q.mp.bots = cli, lambda: [bot]
q.oa.say = Mock(return_value=True)
q.mp.push = Mock()
q.mp.fp_mod().quiet_now = lambda t: False
q.mp.fp_mod().note_event = Mock()
snapshot = q.collect(1060)
chats, hits, active = snapshot
check("an executor in bot chats is handled only via its coordinator",
      "executor" not in chats and all(x["sid"] == "topic" for x in hits.values()) and "old0" in hits)
check("S10 three stalled workers and one original topic, across pages, no foreign task or quoted refusal",
      len(hits) == 4 and "old3" not in hits and "old9" not in hits)
unknown = worker(2)
unknown["projection"]["liveness"]["verdict"] = "unverifiable"
check("a busy or unverifiable worker is left alone", q.last_limit(worker(1, "working")) is None
      and q.last_limit(unknown) is None)
q.reconcile(1060, {}, *snapshot, dry=True)
check("scan cannot send or save", not q.STATE.exists() and not q.oa.say.called)
s = {}
q.reconcile(1060, s, *snapshot)
msg = q.oa.say.call_args
check("one targeted handover to original chat with all three exact attempts and correct fence",
      q.oa.say.call_count == 1 and msg.args[0] == "topic" and msg.kwargs["target"]["agent"] == "codex"
      and msg.kwargs["expected"] == 7 and all(k in msg.args[1] for k in ("old0", "old1", "old2", "--retry-of", "10 分钟")))
args = q.oa.send_params("topic", "test", "op", {"agent": "codex"}, 7)
check("target included in RPC fields and fingerprint", args["targetSelection"]["agent"] == "codex"
      and args["envelope"]["payloadFingerprint"] != q.oa.send_params("topic", "test", "op", None, 7)["envelope"]["payloadFingerprint"])
s = json.loads(q.STATE.read_text())
q.reconcile(1110, s, *snapshot)
check("acceptance cannot prove progress and restart does not replay", q.oa.say.call_count == 1
      and all(x["phase"] == "accepted" for x in s.values()))
for w in rows[:3]:
    w["projection"]["stage"]["activity"] = "working"
    w["dispatchId"] = "retry" + w["taskId"]
    logs[w["dispatchId"]] = [dict(timestamp=1120000, role="assistant", blocks=[dict(type="tool-call")])]
rows[2]["projection"]["workspace"]["id"] = "wrong"
logs["retry1"][0]["timestamp"] = 900000
with sqlite3.connect(q.oa.DB) as db:
    db.execute("INSERT INTO journal_items VALUES ('topic',1,'follow',NULL,?,'turn',0,NULL,4,'{}',NULL,NULL)",
               ("orca:" + msg.args[2],))
    db.execute("INSERT INTO journal_items VALUES ('topic',1,'p','follow',NULL,'tool',0,NULL,5,'{}',NULL,NULL)")
q.reconcile(1180, s, chats, {}, active)
check("only fresh output in the same workspace and a tool under the exact chat operation count",
      sum(x["phase"] == "resumed" for x in s.values()) == 2 and s["old0"]["phase"] == "resumed")
logs["retry1"][0]["timestamp"] = 1200000
rows[2]["projection"]["workspace"]["id"] = "ws2"
q.reconcile(1240, s, chats, {}, active)
check("all branches verified before ten minutes", all(x["closed"] <= x["at"] + q.WINDOW for x in s.values()))
check("no false warnings", not q.mp.push.called)
with sqlite3.connect(q.oa.DB) as db:
    db.execute("""UPDATE journal_items SET kind='tool-call',payload_json='{"observedAt":1599800}'
                  WHERE item_id='p'""")
    check("native tool-call appears before the chat settles", q.proof(dict(at=1000, sid="topic", op=msg.args[2]),
          {}, db, 1620) == 1599.8)
edge = {"original": dict(sid="topic", task="0", at=1000, run="r", workspace="ws0")}
logs["retry0"][0]["timestamp"] = 1600000
q.reconcile(1640, edge, chats, {}, active)
check("the ten minute limit uses the first tool time, not the next poll",
      edge["original"]["progress"] == 1600 and not edge["original"]["late"])
with sqlite3.connect(q.RUNS) as db:
    db.execute("UPDATE tasks SET status='completed',completed_at='1970-01-01T00:26:39.738Z' WHERE id='2'")
edge = {"old2": dict(sid="topic", task="2", at=1000, run="r", workspace="ws2")}
q.reconcile(1640, edge, chats, {}, {})
check("a completed task uses its actual timestamp", edge["old2"]["completed"] == 1599.738 and not edge["old2"]["late"])
stale = {"chat:executor:request": dict(sid="executor", opener="request", phase="accepted", at=1000)}
q.reconcile(1720, stale, chats, {}, {})
retired = stale["chat:executor:request"]
check("an exited executor's duplicate chat is retired without a false alarm or retry",
      retired["phase"] == "duplicate_worker" and retired["closed"] == 1720 and not retired["late"]
      and not q.mp.push.called and q.oa.say.call_count == 1)

q.oa.say.reset_mock()
q.oa.say.return_value = None
timeout = {}
one = {"old0": dict(at=1000, sid="topic", task="0", run="r", workspace="ws0", source="agy")}
q.reconcile(1010, timeout, chats, one, active)
op = q.oa.say.call_args.args[2]
with sqlite3.connect(q.oa.DB) as db:
    db.execute("INSERT INTO agent_session_command_receipts VALUES (?,'agentSession.send','accepted')", (op,))
q.reconcile(1080, timeout, chats, one, active)
check("timeout reconciles exact receipt without replay", q.oa.say.call_count == 1 and timeout["old0"]["phase"] == "accepted")
q.reconcile(1420, timeout, chats, one, active)
check("seven minute risk is recorded without an extra ping", timeout["old0"]["warned"] and not q.mp.push.called)
q.reconcile(1601, timeout, chats, one, active)
check("technical timeout stays visible without unsolicited pushes", q.mp.push.call_count == 0
      and timeout["old0"]["late"] and "closed" not in timeout["old0"])
with sqlite3.connect(q.oa.DB) as db:
    db.execute("INSERT INTO journal_items VALUES ('topic',1,'ignored',NULL,?,'turn',0,NULL,6,'{}',NULL,'completed')",
               ("orca:" + op,))
q.oa.say.return_value = True
q.reconcile(1661, timeout, chats, one, active)
q.reconcile(1990, timeout, chats, one, active)
check("one bounded follow-up for settled but ignored handover", q.oa.say.call_count == 2
      and "额度中断复查" in q.oa.say.call_args.args[1])
with sqlite3.connect(q.RUNS) as db:
    db.execute("UPDATE tasks SET status='cancelled' WHERE id='0'")
q.reconcile(2000, timeout, chats, {}, {})
check("cancellation is final without another launch", timeout["old0"]["phase"] == "cancelled" and q.oa.say.call_count == 2)
chain = {"d1": dict(sid="topic", task="1", at=1000, run="r", workspace="ws1", source="agy")}
next_hit = {"d2": dict(chain["d1"], source="codex", at=1320)}
q.reconcile(1360, chain, chats, next_hit, active)
check("another provider failing cannot reset the original ten minutes",
      chain["d1"]["phase"] == "superseded" and chain["d2"]["at"] == 1000)
# Two original owners, three supervised research tasks and one engineering task.
os.environ["PARTNER_STATE"]=str(d/"p14")
os.environ["PARTNER_NOW"]="1000"
for i in range(4):
    q.branch.plan("study" if i<3 else "company","assistant",str(i),"medair" if i<3 else "tele",
                  "模拟任务","ws"+str(i),"old"+str(i))
with sqlite3.connect(q.oa.DB) as db:
    db.execute("INSERT INTO agent_session_records VALUES ('other',?)",(json.dumps(rec),))
with sqlite3.connect(q.RUNS) as db:
    db.execute("UPDATE tasks SET status='dispatched',completed_at=NULL")
chats14={"topic":(bot,rec),"other":(dict(bot,folder="telesurgery",name="TeleSurgery"),rec)}
hits14={"old"+str(i):dict(at=1000,sid="topic" if i<3 else "other",run="r",task=str(i),workspace="ws"+str(i),source="agy") for i in range(4)}
q.oa.say.reset_mock()
s14={}
q.reconcile(1050,s14,chats14,hits14,{str(i):worker(i) for i in range(4)})
check("four branches notify only two owners",q.oa.say.call_count==2 and all(("old3" in call.args[1])==(call.args[0]=="other") for call in q.oa.say.call_args_list))
newrows={}
for i in range(4):
    w=worker(i,"working")
    w["dispatchId"]="next"+str(i)
    logs[w["dispatchId"]]=[dict(timestamp=1100000,role="assistant",blocks=[dict(type="tool-call")])]
    newrows[str(i)]=w
q.reconcile(1120,s14,chats14,{},newrows)
check("ordinary tool activity is not delivery evidence",all(not x.get("closed") and x.get("first_activity") for x in s14.values()))
for i in range(4):
    os.environ["PARTNER_NOW"]=str(1200+i)
    with q.branch.state.Store("study" if i<3 else "company","medair" if i<3 else "tele") as st:
        q.branch.update(st,q.branch.row(st,str(i)),"released",1,"已核实旧派工退出","old"+str(i))
    q.branch.guard(str(i),"old"+str(i),"1","ws"+str(i),claim=True)
    with q.branch.state.Store("study" if i<3 else "company","medair" if i<3 else "tele") as st:
        current=q.branch.update(st,q.branch.row(st,str(i)),"bound",1,"绑定原工作区","next"+str(i))
        q.branch.update(st,current,"progress",1,"已核对新产出与原来的约定","next"+str(i))
q.reconcile(1640,s14,chats14,{},newrows)
check("four proof times survive a late poll",all(x.get("phase")=="verified" and not x["late"] for x in s14.values()))
sys.exit(bool(bad))
