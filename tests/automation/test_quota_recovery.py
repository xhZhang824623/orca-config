#!/usr/bin/python3
"""Bot chats stopped by a limit, and workers whose process died: both go to the chat that owns them.
Workers at a limit are replaced by the program itself: test_quota_workers.py.
Real SQLite journal shapes and CLI receipts. No network or running desktop needed."""
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock

root = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
d = Path(tmp.name)
os.environ["XDG_STATE_HOME"] = str(d)
os.environ["HOME"] = str(d)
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
q.mp.STATE, q.mp.WORKER_HITS, q.mp.EARLY, q.mp.OUTAGE = d / "policy", d / "hits", d / "early", d / "outage"
q.mp.agy_usage = lambda *a, **k: {"week": (60, None)}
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
    CREATE TABLE dispatch_contexts(id, assignee_orca_session_id, creator_orca_session_id, status, task_id, created_at);
    CREATE TABLE worker_dispatches(dispatch_id);
    INSERT INTO dispatch_contexts VALUES ('old0','executor','topic','dispatched','0',NULL);
    INSERT INTO worker_dispatches VALUES ('old0');
    INSERT INTO runs VALUES ('r','topic');
    CREATE TABLE tasks(id, run_id, status, completed_at, result, task_title);""")
    db.executemany("INSERT INTO tasks VALUES (?,'r','dispatched',NULL,NULL,'t')", [(str(i),) for i in range(4)])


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
replaced = q.recover_workers
q.recover_workers = Mock()
q.mp.push = Mock()
q.mp.fp_mod().quiet_now = lambda t: False
q.mp.fp_mod().note_event = Mock()
snapshot = q.collect(1060)
chats, hits, active = snapshot
check("an executor in bot chats is handled only via its coordinator",
      "executor" not in chats and all(x["sid"] == "topic" for x in hits.values()) and "old0" in hits)
check("S10 three stalled workers and one original topic, across pages, no foreign task or quoted refusal",
      len(hits) == 4 and "old3" not in hits and "old9" not in hits)
check("workers at a limit are the program's own job, not the coordinator's",
      all(x["reason"] == "quota" for x in hits.values() if "task" in x))
# From here on the same workers are ones whose process died.
for x in hits.values():
    if "task" in x:
        x["reason"] = "exit"
q.reconcile(1060, {}, *snapshot, dry=True)
check("scan cannot send or save", not q.STATE.exists() and not q.oa.say.called)
s = {}
q.reconcile(1060, s, *snapshot)
msg = q.oa.say.call_args
check("one targeted handover to original chat with all three exact attempts and correct fence",
      q.oa.say.call_count == 1 and msg.args[0] == "topic" and msg.kwargs["target"] == {"agent": "claude", "options": {"model": q.mp.FABLE, "effort": "high"}}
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
edge = {"original": dict(sid="topic", reason="exit", task="0", at=1000, run="r", workspace="ws0")}
logs["retry0"][0]["timestamp"] = 1600000
q.reconcile(1640, edge, chats, {}, active)
check("the ten minute limit uses the first tool time, not the next poll",
      edge["original"]["progress"] == 1600 and not edge["original"]["late"])
with sqlite3.connect(q.RUNS) as db:
    db.execute("UPDATE tasks SET status='completed',completed_at='1970-01-01T00:26:39.738Z' WHERE id='2'")
edge = {"old2": dict(sid="topic", reason="exit", task="2", at=1000, run="r", workspace="ws2")}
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
one = {"old0": dict(reason="exit", at=1000, sid="topic", task="0", run="r", workspace="ws0", source="agy")}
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
chain = {"d1": dict(reason="exit", sid="topic", task="1", at=1000, run="r", workspace="ws1", source="agy")}
next_hit = {"d2": dict(chain["d1"], source="codex", at=1320)}
q.reconcile(1360, chain, chats, next_hit, active)
check("another provider failing cannot reset the original ten minutes",
      chain["d1"]["phase"] == "superseded" and chain["d2"]["at"] == 1000)
# The owning chat is busy or waits for an answer: after five minutes Neal hears about it, once.
busy = {"topic": (bot, dict(rec, lastTurn=dict(state="open")))}
q.oa.say.reset_mock()
q.mp.fp_mod().note_event.reset_mock()
stuck = {}
dead = {"old1": dict(reason="exit", at=1000, sid="topic", task="1", run="r", workspace="ws1", source="agy")}
q.reconcile(1200, stuck, busy, dead, {})
check("a busy owner is not alerted about in the first minutes", not q.mp.push.called and not q.oa.say.called)
q.reconcile(1310, stuck, busy, dead, {})
q.reconcile(1370, stuck, busy, dead, {})
check("work that can't be delivered to a blocked chat: one card and one event",
      q.mp.push.call_count == 1 and "没交到它手上" in q.mp.push.call_args.args[0][-1]
      and [c.args[0] for c in q.mp.fp_mod().note_event.call_args_list] == ["resume-failed"])

# --- a bot chat refused on Antigravity or Codex goes on at once on the best model usable (2026-12-25)
real = time.time


def refused_chat(provider, locks, reset=None, at=None, reuse=False):
    """One run over a single bot chat whose last turn was refused `at`; returns (state, clock)."""
    at = at or real()
    if not reuse:
        for f in (q.STATE, q.mp.WORKER_HITS, q.mp.OUTAGE):
            f.unlink(missing_ok=True)
        q.oa.say.reset_mock()
        q.mp.push.reset_mock()
    q.mp.STATE.write_text(json.dumps({"tier": "codex", "locks": locks, "scanned": at}))
    r = dict(rec, provider=provider, lastTurn=dict(state="settled", outcome="failure", at=at * 1000))
    f = dict(limit, usageLimit=dict(resetsAt=reset * 1000)) if reset else limit
    with sqlite3.connect(q.oa.DB) as db:
        db.execute("DELETE FROM journal_items WHERE session_id='chat'")
        db.execute("DELETE FROM agent_session_records WHERE session_id='chat'")
        db.execute("INSERT INTO agent_session_records VALUES ('chat',?)", (json.dumps(r),))
        db.execute("INSERT INTO journal_items VALUES ('chat',1,'turn',NULL,'ask','turn',0,?,2,'{}',NULL,'completed')",
                   (at * 1000,))
        db.execute("INSERT INTO journal_items VALUES ('chat',1,'limit','turn',NULL,'status',0,NULL,3,?,NULL,NULL)",
                   (json.dumps({"body": {"failure": f}}),))
    return at


def run_at(when):
    q.time.time = lambda: when
    try:
        st = json.loads(q.STATE.read_text()) if q.STATE.exists() else {}
        q.reconcile(when, st, *q.collect(when))
        return json.loads(q.STATE.read_text())
    finally:
        q.time.time = real


rows.clear()
q.recover_workers = replaced
q.oa.say.return_value = q.mp.push.return_value = True
q.local = lambda *a: (dict(chats=[dict(id="chat")]) if a[:2] == ("bot", "chats") else
                      dict(workers=[], page=dict(hasMore=False)))
gone = {"claude": {"at": real() - 60, "until": real() + 9000}}
at = refused_chat("codex", {})
run_at(at + 30)
check("a chat refused on Codex goes back to the top of the ladder, with its original message",
      q.oa.say.call_args.kwargs["target"]["options"]["model"] == q.mp.FABLE and "ask" in q.oa.say.call_args.args[1])
check("the refusal is remembered, so workers and bots skip Codex too", "codex" in q.mp.worker_hits(at + 60)
      and "codex" not in q.mp.worker_hits(at + 3700))
at = refused_chat("antigravity", gone, reset=real() + 1500)
run_at(at + 30)
check("refused on Antigravity while Claude is out: Codex", q.oa.say.call_args.kwargs["target"] == {"agent": "codex"}
      and 1400 < q.mp.worker_hits(at + 60)["antigravity"]["reset"] - at < 1600)
at = refused_chat("codex", gone)
run_at(at + 30)
check("refused on Codex while Claude is out: Antigravity",
      q.oa.say.call_args.kwargs["target"] == {"agent": "antigravity", "options": {"model": "gemini-4-carbon",
                                                                                 "effort": "high"}})
at = refused_chat("codex", {"claude": {"at": real() - 60, "until": real() + 7200}}, reset=real() + 90000)
q.mp.note_worker_hit("antigravity", at, at + 90000, at)
run_at(at + 30)
s = run_at(at + 90)
check("nothing usable: the chat waits, one card names the first model back and when", not q.oa.say.called
      and q.mp.push.call_count == 1 and "Claude Fable 5.2" in q.mp.push.call_args.args[0][-1]
      and q.mp.hm(at + 7200) in q.mp.push.call_args.args[0][-1] and s["chat:chat:ask"]["phase"] == "waiting")
run_at(at + 4000)
check("still waiting after an hour, still one card", not q.oa.say.called and q.mp.push.call_count == 1)
run_at(at + 7260)
check("Claude is back: the chat goes on by itself", q.oa.say.call_count == 1
      and q.oa.say.call_args.kwargs["target"]["agent"] == "claude")
at = refused_chat("codex", {}, at=real() - 8000)
run_at(real())
check("an old refusal nobody was waiting on is left alone", not q.oa.say.called)
sys.exit(bool(bad))
