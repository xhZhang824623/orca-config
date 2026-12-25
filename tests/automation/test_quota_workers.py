#!/usr/bin/python3
"""A worker at a usage limit is replaced without the coordinator, in the same workspace, on the best model left.
A small stand-in for Orca (tasks, dispatches, transcripts) answers the CLI calls; nothing real is contacted."""
import importlib.machinery
import importlib.util
import json
import os
import shlex
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock

root = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
d = Path(tmp.name)
os.environ.update(HOME=str(d), XDG_STATE_HOME=str(d / "state"), PARTNER_STATE=str(d / "partner"),
                  PARTNER_FAKE=str(d / "fake"))
os.environ.pop("PARTNER_NOW", None)
loader = importlib.machinery.SourceFileLoader("recovery", str(root / "bin/quota-recovery"))
q = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(q)
mp, branch, real_is_chat = q.mp, q.branch, q.is_chat
bad = []


def check(label, ok, info=""):
    print("PASS" if ok else "FAIL", label, *([] if ok else [info]))
    if not ok:
        bad.append(label)


FABLE_LIMIT = "You've hit your Fable limit · resets Dec 31, 9am (Asia/Singapore). Switch to another model"
HOUR = 3600
CHAT_REFUSED = ("Agent session owner is a chat, and a chat is identified only by the Orca session ID its own environment "
                "sends, never by naming it. No effects were applied.")


def lock(*kinds, until=None):
    """A saved policy with these Claude quotas out."""
    return {"tier": "fable", "scanned": time.time(),
            "locks": {k: {"at": time.time(), "until": until or time.time() + 30 * HOUR} for k in kinds}}


class Orca:
    """Dispatches and transcripts, and what worker-stop / worker-start do to them."""

    def __init__(self, chat=False):
        """chat: the coordinator is a bot's own chat, which Orca lets nobody act for; else it is itself a worker."""
        self.is_chat, q.is_chat = chat, lambda sid: chat and sid == "owner"
        for f in (d / "runs", d / "sessions"):
            f.unlink(missing_ok=True)
        q.RUNS, q.oa.DB, q.STATE = d / "runs", d / "sessions", d / "q/state.json"
        mp.STATE, mp.WORKER_HITS, mp.EARLY = d / "policy.json", d / "hits.json", d / "q/early"
        mp.OUTAGE = d / "outage.json"
        for f in (q.STATE, mp.STATE, mp.WORKER_HITS, mp.OUTAGE, *mp.EARLY.glob("*")):
            f.unlink(missing_ok=True)
        shutil.rmtree(d / "partner", ignore_errors=True)
        q.STATE.parent.mkdir(exist_ok=True)
        self.calls, self.stop, self.start, self.rows, self.logs = [], "stopped", [], {}, {}
        with sqlite3.connect(q.RUNS) as db:
            db.executescript("""CREATE TABLE runs(id, coordinator_orca_session_id);
              CREATE TABLE tasks(id, run_id, status, completed_at, result, task_title);
              CREATE TABLE dispatch_contexts(id, task_id, status, created_at, assignee_orca_session_id,
                creator_orca_session_id);
              CREATE TABLE worker_dispatches(dispatch_id, start_options);
              INSERT INTO runs VALUES ('r','owner');""")
        with sqlite3.connect(q.oa.DB) as db:
            db.executescript("""CREATE TABLE agent_session_records(session_id, record_json);
              CREATE TABLE agent_session_command_receipts(operation_id, method, status);""")
        self.chat("owner", state="open")          # the coordinator is in the middle of a long turn
        mp.STATE.write_text(json.dumps({"tier": "fable", "locks": {}, "scanned": time.time() - 60}))
        q.oa.say = Mock(return_value=True)
        mp.push = Mock(return_value=True)
        mp.fp_mod().note_event = Mock()
        mp.agy_usage = lambda *a, **k: {"5h": (80, None), "week": (60, None)}
        q.local, q.orca = self.read, self.act
        mp.bots = lambda: [dict(name="DigitalSurgery", folder="digitalsurgery", agent="claude", launch={})]

    def chat(self, sid, state="open"):
        rec = dict(provider="claude", location=dict(executionHostId="local"), lease=dict(runtimeFence=1),
                   lastTurn=dict(state=state))
        with sqlite3.connect(q.oa.DB) as db:
            db.execute("INSERT INTO agent_session_records VALUES (?,?)", (sid, json.dumps(rec)))

    def worker(self, name, task="t", provider="claude", model="claude-fable-5-2", creator="owner", new_task=True,
               effort="high", **projection):
        with sqlite3.connect(q.RUNS) as db:
            if new_task:
                db.execute("INSERT INTO tasks VALUES (?,'r','dispatched',NULL,NULL,?)", (task, "看板 " + task))
            db.execute("UPDATE tasks SET status='dispatched' WHERE id=?", (task,))
            db.execute("INSERT INTO dispatch_contexts VALUES (?,?,'dispatched',datetime('now'),?,?)",
                       (name, task, "s-" + name, creator))
            db.execute("INSERT INTO worker_dispatches VALUES (?,?)", (name, json.dumps(
                dict(launch=dict(effective=dict(agent=provider, model=model, effort=effort))))))
        self.chat("s-" + name)
        self.rows[name] = dict(runId="r", taskId=task, dispatchId=name, dispatchStatus="dispatched", projection=dict(
            dict(host=dict(kind="local"), resource=dict(state="owned"), outcome="in_progress",
                 stage=dict(activity="working"), liveness=dict(verdict="live"), provider=dict(id=provider, model=model),
                 workspace=dict(id="repo::/work/" + task)), **projection))
        self.logs[name] = []

    def tool(self, name, at=None, state="completed"):
        self.logs[name].append(dict(role="assistant", timestamp=(at or time.time()) * 1000,
                                    blocks=[dict(type="tool-call", state=state)]))

    def limit(self, name, at=None, text=FABLE_LIMIT, scope="fableWeekly", reset=None):
        self.logs[name].append(dict(role="system", timestamp=(at or time.time()) * 1000, blocks=[dict(
            type="text", failure=dict(kind="usageLimitReached", detail=dict(text=text), usageLimit=dict(
                blockers=[dict(scope=scope, resetsAt=(reset or time.time() + 5 * HOUR) * 1000)])))]))

    def read(self, *a):
        if a[:2] == ("bot", "chats"):
            return dict(chats=[dict(id="owner")])
        if a[1] == "worker-list":
            return dict(workers=list(self.rows.values()), page=dict(hasMore=False))
        return dict(dispatchId=a[-1], transcript=dict(messages=self.logs[a[-1]]))

    def end(self, name):
        self.rows.pop(name, None)
        with sqlite3.connect(q.RUNS) as db:
            db.execute("UPDATE dispatch_contexts SET status='failed' WHERE id=?", (name,))
            db.execute("UPDATE tasks SET status='blocked' WHERE id=(SELECT task_id FROM dispatch_contexts WHERE id=?)",
                       (name,))

    def act(self, *a, timeout=0):
        opt = dict(zip(a[2::2], a[3::2]))
        self.calls.append((a[1], opt))
        if a[1] == "worker-stop":
            if self.stop == "stopped":
                self.end(opt["--dispatch"])
            return dict(ok=True, result=dict(state=self.stop))
        if a[1] == "worker-abandon":
            self.end(opt["--dispatch"])
            return dict(ok=True, result=dict(state="abandoned"))
        if self.is_chat and opt["--from"] == "orca_session_id:owner":
            return dict(ok=False, error=dict(code="session_caller_chat_not_declarable", message=CHAT_REFUSED))
        how = self.start.pop(0) if self.start else "ready"
        if how == "refused":
            return dict(ok=False, error=dict(code="agent_unconfigured", message="no such agent"))
        name = f"new{sum(c[0] == 'worker-start' for c in self.calls)}"
        self.worker(name, opt["--task"], opt["--agent"], opt.get("--model"), creator=opt["--from"].split(":")[1],
                    new_task=False, effort=opt.get("--effort"))
        return dict(ok=True, result=dict(state="ready", dispatchId=name)) if how == "ready" else None

    def settle(self, sid="owner", state="settled"):
        with sqlite3.connect(q.oa.DB) as db:
            db.execute("UPDATE agent_session_records SET record_json=json_set(record_json,'$.lastTurn.state',?) "
                       "WHERE session_id=?", (state, sid))

    def started(self):
        return [(o["--agent"], o.get("--model"), o["--retry-of"]) for c, o in self.calls if c == "worker-start"]

    def tick(self, later=0):
        """One run of the timer, `later` seconds from now."""
        real = time.time
        q.time.time = lambda: real() + later
        try:
            state = json.loads(q.STATE.read_text()) if q.STATE.exists() else {}
            q.reconcile(q.time.time(), state, *q.collect(q.time.time()))
            return json.loads(q.STATE.read_text())
        finally:
            q.time.time = real

    def mail(self, to):
        return [c.args[1] for c in q.oa.say.call_args_list if c.args[0] == to]


# --- detection
o = Orca()
o.worker("old", stage=dict(activity="unknown"), resource=dict(state="external"))
o.tool("old", time.time() - 30)
o.limit("old", time.time() - 20)
found = q.last_limit(o.rows["old"])
check("a reused terminal with unknown activity at a limit is found (ctx_5a1982943d1f, 2026-12-25)",
      found and found["kind"] == "fable" and found["reset"] > time.time())
o.logs["old"].append(dict(role="system", timestamp=time.time() * 1000, blocks=[dict(type="text", text="status")]))
check("a status line after the refusal does not hide it", q.last_limit(o.rows["old"]))
quote = [dict(role="user", timestamp=1000, blocks=[dict(type="text", text=FABLE_LIMIT)])]
check("a quoted refusal in a user message is not a limit", q.limit_of(quote, "claude") is None)
check("a worker that went on after the refusal is not at a limit", q.limit_of(
    o.logs["old"] + [dict(role="user", timestamp=1, blocks=[dict(type="text", text="继续")])], "claude") is None)
said = [dict(role="assistant", timestamp=1000, blocks=[dict(type="text", text=FABLE_LIMIT)])]
check("a Claude agent in a terminal: its last message is the refusal", q.limit_of(said, "claude")["kind"] == "fable")
said[0]["blocks"][0]["text"] = "The log says: " + FABLE_LIMIT
check("a worker that writes about a limit is not at one", q.limit_of(said, "claude") is None)

# --- replaced at once, although the coordinator is busy; the notice and proof follow
s = o.tick()
check("first run: stopped and started again on Opus, same task, no wait for the busy coordinator",
      [c[0] for c in o.calls] == ["worker-stop", "worker-start"] and o.started() == [("claude", mp.OPUS, "old")]
      and s["old"]["phase"] == "redispatched" and o.calls[1][1]["--from"] == "orca_session_id:owner", o.calls)
check("no --worktree: Orca reuses the interrupted worker's workspace and its uncommitted files",
      "--worktree" not in o.calls[1][1])
check("coordinator told what happened", len(o.mail("owner")) == 1 and all(
    w in o.mail("owner")[0] for w in ("已自动换模型接上", "old", "new1", "Claude Opus 5.6", "不要再重派")))
check("the replacement learns that work exists", "没提交的文件" in o.mail("s-new1")[0] and "git diff" in o.mail("s-new1")[0])
check("the refusal is passed to model-policy", mp.worker_hits(time.time())["fable"]["reset"] > time.time())
s = o.tick(60)
check("a started replacement alone proves nothing", "closed" not in s["old"] and len(o.started()) == 1)
o.tool("new1")
s = o.tick(120)
check("verified by the replacement's own tool call", s["old"]["phase"] == "verified" and not s["old"]["late"]
      and [c.args[0] for c in mp.fp_mod().note_event.call_args_list] == ["worker-moved"])
s = o.tick(180)
check("messages go out once and Neal is not disturbed", len(o.mail("owner")) == 1 and not mp.push.called)

# --- progress notes are not proof (ctx_b78e25b88b85, 2026-12-25)
o = Orca()
branch.plan("company", "assistant", "t", "ds", "做看板", "repo::/work/t", "old")
o.worker("old")
o.limit("old", time.time() - 90)
branch.guard("t", fault=time.time() - 90)
with branch.state.Store("company", "ds") as st:
    b = branch.update(st, branch.row(st, "t"), "progress", 1, "看板第二页的接口已写完", "old")
check("a progress note keeps the fault", b.get("fault") and b["proof"])
s = o.tick()
b = branch.lookup("t")[1]
check("a registered task is still replaced after a progress note, and bound to the new dispatch",
      o.started() == [("claude", mp.OPUS, "old")] and s["old"]["phase"] == "redispatched"
      and b["dispatch"] == "new1" and b["status"] == "running" and not b.get("claim") and not b.get("fault"), b)
with branch.state.Store("company", "ds") as st:
    branch.update(st, branch.row(st, "t"), "progress", 1, "看板第三页已核对", "new1")
s = o.tick(60)
check("a note on the new dispatch does not count as recovery either", not s["old"].get("closed"))
s = o.tick(400)
s = o.tick(460)
events = [c.args[0] for c in mp.fp_mod().note_event.call_args_list]
check("no activity for 5 minutes: one Feishu card and one resume-failed event",
      mp.push.call_count == 1 and events == ["resume-failed"] and "没有动静" in mp.push.call_args.args[0][-1], events)
card = mp.push.call_args.args[0]
check("the card goes to Neal's chat with the assistant, in plain words", card[:4] == ["--as", "assistant", "--to", "dm"]
      and "DigitalSurgery" in card[-1] and "Dispatch" not in card[-1] and "new1" not in card[-1], card)
o.tool("new1", time.time() + 470)
s = o.tick(520)
check("it works after all: verified, and Neal hears that too", s["old"]["phase"] == "verified"
      and mp.push.call_count == 2 and "不用管" in mp.push.call_args.args[0][-1])

with branch.state.Store("company", "ds") as st:
    branch.update(st, branch.row(st, "t"), "stop", 1, "先停")
o.limit("new1", time.time() + 600)
n = len(o.calls)
s = o.tick(660)
check("a task Neal stopped is not started again", len(o.calls) == n and s["new1"]["phase"] == "cancelled")

# --- the original goes on by itself
o = Orca()
o.worker("old")
o.limit("old")
o.stop = "running"
o.act = q.orca = Mock(return_value=None)          # Orca answers nothing: no idea whether anything happened
s = o.tick()
check("an unanswered stop is not taken for a stop", s["old"]["phase"] == "failed" and not s["old"].get("stopped")
      and all(c.args[1] != "worker-start" for c in q.orca.call_args_list))
o.tool("old", time.time() + 5)
s = o.tick(60)
check("tool activity in the original after the fault also counts", s["old"]["phase"] == "verified")

# --- the terminal can't be stopped
o = Orca()
o.worker("old")
o.limit("old")
o.stop = "stop_unknown"
o.tick()
check("a refusal counts as stopped even when the terminal stays live",
      [c[0] for c in o.calls] == ["worker-stop", "worker-abandon", "worker-start"], o.calls)

# --- which model comes next
o = Orca()
o.worker("old")
o.limit("old", text="You've hit your weekly limit · resets Dec 31, 9am (Asia/Singapore).", scope="weekly")
o.tick()
check("the whole Claude quota is gone: Antigravity Carbon", o.started() == [("antigravity", mp.AGY_BEST, "old")])
o.limit("new1", text="Individual quota reached.", scope=None)
s = o.tick(60)
check("the replacement hits a limit too: Codex, on the original clock", o.started()[1:] == [("codex", None, "new1")]
      and s["old"]["phase"] == "superseded" and s["new1"]["at"] == s["old"]["at"], o.started())
o = Orca()
mp.agy_usage = lambda *a, **k: {"5h": (12, None), "week": (60, None)}
o.worker("old")
o.limit("old", text="You've hit your limit · resets 9pm", scope="weekly")
o.tick()
check("Gemini low: Neon", o.started() == [("antigravity", mp.AGY_LIGHT, "old")])
o = Orca()
o.worker("old", provider="antigravity", model="gemini-4-carbon")
o.limit("old", text="Individual quota reached.", scope=None)
o.tick()
check("an Antigravity worker is out: the top of the ladder, and the notice says it is no second-family review",
      o.started() == [("claude", mp.FABLE, "old")] and "不能算另一家审查" in o.mail("owner")[0], o.started())
o = Orca()
mp.STATE.write_text(json.dumps(lock("claude")))
o.worker("old", provider="antigravity", model="gemini-4-carbon")
o.limit("old", text="Individual quota reached.", scope=None)
o.tick()
check("the same without Claude: Codex", o.started() == [("codex", None, "old")])
for name, locks, want in (("Fable", (), mp.FABLE), ("Opus while Fable is out", ("fable",), mp.OPUS)):
    o = Orca()
    mp.STATE.write_text(json.dumps(lock(*locks)))
    o.worker("old", provider="codex", model=None)
    o.limit("old", text=None, scope=None)
    o.tick()
    check(f"a Codex worker is out: round to the top, {name}", o.started() == [("claude", want, "old")], o.started())
o = Orca()
o.worker("old", provider="codex", model=None)
o.logs["old"].append(dict(role="system", timestamp=time.time() * 1000, blocks=[dict(failure=dict(kind="usageLimitReached"))]))
mp.STATE.write_text(json.dumps(lock("claude")))
mp.agy_usage = lambda *a, **k: {"week": (2, None)}
o.tick()
check("Codex refused without a reset time and nothing else left: not started again on Codex", not o.started())
o.tick(1800)
check("... for an hour", not o.started())
o.tick(3700)
check("... then Codex is usable again", o.started() == [("codex", None, "old")], o.started())

# --- nothing usable at all: one card, then on by itself
o = Orca()
now = time.time()
mp.STATE.write_text(json.dumps(lock("claude", until=now + 9000)))
mp.note_worker_hit("codex", now, now + 20000, now)
for n in ("a", "b"):
    o.worker(n, task="t" + n, provider="antigravity", model="gemini-4-carbon")
    o.limit(n, text="Individual quota reached.", scope=None, reset=now + 5400)
s = o.tick()
card = mp.push.call_args.args[0][-1]
check("everything out, two workers down: one card with the first model back and its time", mp.push.call_count == 1
      and "AGY" in card and mp.hm(now + 5400) in card and {s[n]["phase"] for n in "ab"} == {"waiting"}, card)
check("nothing is stopped or started meanwhile", not o.calls)
for t in range(300, 5400, 600):
    s = o.tick(t)
check("no more cards, no failure, however many rounds", mp.push.call_count == 1 and not o.calls
      and {s[n]["phase"] for n in "ab"} == {"waiting"} and not s["a"].get("problem"))
o.tick(5460)
check("the first model is back: both go on", sorted(x[0] for x in o.started()) == ["antigravity"] * 2, o.started())
o = Orca()
mp.agy_usage = lambda *a, **k: None
mp.STATE.write_text(json.dumps(lock("claude")))
o.worker("old", provider="codex", model=None)
o.limit("old", text=None, scope=None)
o.tick()
check("Antigravity's usage can't be read and nothing else is left: it is tried, no dead end",
      o.started() == [("antigravity", mp.AGY_BEST, "old")])

# --- effort
o = Orca()
o.worker("old", effort="xhigh")
o.limit("old", text="You've hit your weekly limit · resets Dec 31, 9am", scope="weekly")
o.tick()
o.limit("new1", text="Individual quota reached.", scope=None)
o.tick(60)
mp.STATE.write_text(json.dumps(lock()))
mp.WORKER_HITS.unlink()
o.limit("new2", time.time() + 100, text=None, scope=None)
o.tick(120)
check("the effort a Task had on Claude survives Antigravity and Codex", [c[1].get("--effort") for c in o.calls
      if c[0] == "worker-start"] == [None, None, "xhigh"], o.calls)
o = Orca()
o.start = ["refused"]
o.worker("old")
o.limit("old")
o.tick()
check("one model fails to start: the next one, in the same run", [x[:2] for x in o.started()] ==
      [("claude", mp.OPUS), ("antigravity", mp.AGY_BEST)])
o = Orca()
with branch.state.Store("company", "ds") as st:
    st.add("order", "权限改造", "doing", require_cross=True, executor="codex", reviewer="agy", review_task="t")
o.start = ["refused"]
o.worker("old")
o.limit("old")
o.tick()
check("a task under a two-family review never goes to the other side's family", [x[0] for x in o.started()] ==
      ["claude", "antigravity"])
o = Orca()
with branch.state.Store("company", "ds") as st:
    st.add("order", "权限改造", "doing", require_cross=True, executor="claude", reviewer="agy", review_task="t")
o.worker("old", provider="antigravity", model="gemini-4-carbon")
o.limit("old", text="Individual quota reached.", scope=None)
o.tick()
check("the reviewer Neal asked for never becomes the author's family, although Claude is usable",
      o.started() == [("codex", None, "old")], o.started())
o.limit("new1", time.time() + 30, text=None, scope=None)
s = o.tick(60)
check("no other family left: it waits, and Neal is told why, not that everything is out", len(o.started()) == 1
      and mp.push.call_count == 1 and "另一家审查" in mp.push.call_args.args[0][-1] and not mp.OUTAGE.exists())

# --- nothing starts
o = Orca()
o.start = ["refused"] * 9
o.worker("old")
o.limit("old", time.time() - 60)
s = o.tick()
check("no replacement: alert and event at once, with the reason", mp.push.call_count == 1
      and "都没启动起来" in mp.push.call_args.args[0][-1] and s["old"]["phase"] == "failed"
      and [c.args[0] for c in mp.fp_mod().note_event.call_args_list] == ["resume-failed"])
n = len(o.started())
o.tick(60)
check("not hammered every minute", len(o.started()) == n and mp.push.call_count == 1)
o.start = []
s = o.tick(360)
check("tried again after five minutes, with the old worker already gone", len(o.started()) == n + 1
      and s["old"]["phase"] == "redispatched")

# --- interrupted half way
o = Orca()
o.start = ["lost"]
o.worker("old")
o.limit("old")
s = o.tick()
check("a start without an answer is not repeated on a guess", s["old"]["phase"] == "starting" or s["old"].get("new"))
s = o.tick(60)
check("the next run finds the replacement in Orca's records", len(o.started()) == 1 and s["old"]["new"] == "new1"
      and len(o.mail("owner")) == 1)

# --- someone else was faster, or the task ended
o = Orca()
o.worker("old")
o.limit("old", time.time() - 30)
o.tick()
o = Orca()
o.worker("old")
o.limit("old", time.time() - 30)
state = json.dumps({"old": dict(sid="owner", task="t", run="r", at=time.time() - 30, reason="quota", source="claude",
                                model=mp.FABLE, workspace="repo::/work/t", kind="fable")})
q.STATE.write_text(state)
o.end("old")
o.worker("mine", new_task=False)
o.tool("mine")
s = o.tick(5)
check("the coordinator already replaced it: nothing is started, its work is the proof",
      not o.calls and s["old"]["phase"] == "verified" and not o.mail("owner"))
o = Orca()
o.worker("old")
q.STATE.write_text(state)
o.end("old")
with sqlite3.connect(q.RUNS) as db:
    db.execute("UPDATE tasks SET status='failed', result='cancelled'")
s = o.tick()
check("a cancelled task stays cancelled", not o.calls and s["old"]["phase"] == "cancelled")

# --- the coordinator can't be reached
o = Orca()
q.oa.say = Mock(return_value=False)
o.worker("old")
o.limit("old")
o.tick()
o.tool("new1")
o.tick(60)
check("a refused notice is not an alert yet", not mp.push.called)
s = o.tick(400)
o.tick(460)
check("notice undeliverable for 5 minutes: Neal is told the chat is stuck, once", mp.push.call_count == 1
      and "卡住" in mp.push.call_args.args[0][-1] and s["old"]["phase"] == "verified")

# --- the coordinator is a bot's chat: Orca lets only that chat start the replacement (ctx_385694ac58be, 2026-12-25)
o = Orca(chat=True)
branch.plan("company", "assistant", "t", "ds", "做看板", "repo::/work/t", "old")
o.worker("old")
o.limit("old")
s = o.tick()
sent = o.mail("owner")
line = next((ln for ln in sent[0].splitlines() if "worker-start" in ln), "") if sent else ""
check("a chat coordinator is woken in the same run with the finished command, not with a failure notice",
      len(sent) == 1 and "没成功" not in sent[0] and s["old"]["phase"] == "asked" and shlex.split(line) == [
          str(q.BIN / "worker-start"), "--environment", "local", "--task", "t", "--retry-of", "old", "--worktree",
          "id:repo::/work/t", "--agent", "claude", "--model", mp.OPUS, "--effort", "high", "--partner-version", "1"],
      sent)
check("the refusal is not tried on every model, and Neal is not disturbed", len(o.started()) == 1
      and not mp.push.called and not mp.fp_mod().note_event.called)
check("the chat may take the execution right", branch.guard("t", "old", "1", "id:repo::/work/t", claim=True))
o.worker("mine", model=mp.OPUS, new_task=False)
o.tool("mine", time.time() + 30)
s = o.tick(60)
b = branch.lookup("t")[1]
check("its replacement is bound, briefed and verified by the program", s["old"]["phase"] == "verified"
      and s["old"]["by"] == "asked" and s["old"]["to"] == "Claude Opus 5.6" and b["dispatch"] == "mine"
      and not b.get("claim") and "没提交的文件" in o.mail("s-mine")[0] and len(o.mail("owner")) == 1, (s["old"], b))
o = Orca(chat=True)
o.worker("old")
o.limit("old")
o.tick()
o.tick(320)
check("the chat is still busy: no second command piles up", len(o.mail("owner")) == 1)
check("not run for 5 minutes: Neal is told why", mp.push.call_count == 1
      and "还没有运行" in mp.push.call_args.args[0][-1])
o.settle()
s = o.tick(400)
check("the chat is free and did nothing: asked once more", len(o.mail("owner")) == 2 and mp.push.call_count == 1)
o = Orca(chat=True)
q.oa.say = Mock(return_value=False)
o.worker("old")
o.limit("old")
o.tick()
o.worker("mine", new_task=False)
o.tick(60)
check("already replaced: an undelivered command is dropped", len(o.mail("owner")) == 1)
o = Orca(chat=True)
mp.STATE.write_text(json.dumps({"tier": "opus", "locks": {"fable": {"at": time.time(), "until": time.time() + HOUR}}}))
o.worker("busy")
o.tool("busy", time.time() - 5)
mp.EARLY.mkdir(parents=True, exist_ok=True)
(mp.EARLY / "busy.json").write_text(json.dumps(dict(dispatch="busy", at=time.time(), kinds=["fable"])))
o.tick()
check("an early move waits while the chat is busy: the worker keeps working", not o.calls)
o.settle()
o.tick(60)
check("and happens once the chat can answer", o.calls[0][0] == "worker-stop" and "快用完" in o.mail("owner")[0])

check("a worker's session can be named, a bot's chat can't", real_is_chat("owner") and not real_is_chat("s-busy"))

# --- one bad row never stops the round (2026-12-25 16:47:37 and 16:48:40)
for label, broken in (("a dispatch without a provider", dict(provider=None)), ("a row that makes no sense", None)):
    o = Orca()
    o.worker("bad", task="b")
    o.worker("old")
    o.limit("old")
    o.rows["bad"]["projection"] = dict(o.rows["bad"]["projection"], **broken) if broken else "?"
    s = o.tick()
    check(f"{label} is skipped, the others are still replaced", o.started() == [("claude", mp.OPUS, "old")]
          and "bad" not in s, s)
o = Orca()
o.worker("old")
o.limit("old")
q.STATE.write_text(json.dumps({"exited": dict(sid="owner", task="x", run="r", at=time.time(), reason="exit",
                                              workspace="w", source="claude")}))
guard, branch.guard = branch.guard, lambda task, *a, **k: guard(task, *a, **k) if task != "x" else 1 / 0
s = o.tick()
branch.guard = guard
check("a bad saved record is skipped too", o.started() == [("claude", mp.OPUS, "old")] and "exited" in s)

# --- a coordinator that is itself a worker
o = Orca()
o.worker("parent", task="p")
o.worker("child", task="c", creator="s-parent")
o.limit("parent")
o.limit("child")
o.tick()
check("a worker and its own helper both at a limit: only the parent is replaced",
      [x[2] for x in o.started()] == ["parent"], o.started())
s = o.tick(60)
check("the helper is left to the new parent", s["child"]["phase"] == "with_parent" and len(o.started()) == 1)

# --- moved early: a lock started
o = Orca()
mp.STATE.write_text(json.dumps({"tier": "opus", "locks": {"fable": {"at": time.time(), "until": time.time() + HOUR}}}))
mp.EARLY.mkdir(parents=True, exist_ok=True)


def ask(name):
    (mp.EARLY / f"{name}.json").write_text(json.dumps(dict(dispatch=name, at=time.time(), kinds=["fable"])))


q.time.sleep = lambda s: None
o.worker("busy")
o.tool("busy", time.time() - 5, state="running")
ask("busy")
s = o.tick()
check("in the middle of a tool call: not touched", not o.calls and s["busy"]["reason"] == "early"
      and not list(mp.EARLY.glob("*.json")))
o.logs["busy"][-1]["blocks"][0]["state"] = "completed"
s = o.tick(60)
check("between two tool calls: moved to Opus before it hits the limit", o.started() == [("claude", mp.OPUS, "busy")]
      and "提前换" in o.mail("owner")[0])
check("its old tool calls prove nothing", not s["busy"].get("closed"))
o.tool("new1", time.time() + 70)
check("early move verified by new activity", o.tick(120)["busy"]["phase"] == "verified")
o = Orca()
mp.STATE.write_text(json.dumps({"tier": "opus", "locks": {"fable": {"at": time.time(), "until": time.time() + HOUR}}}))
o.worker("idle")
o.tool("idle")
o.settle("s-idle")
ask("idle")
o.tick()
check("an idle worker waiting for an answer is left alone", not o.calls)
o.limit("idle", time.time() + 30)
s = o.tick(60)
check("until it does hit the limit", o.started() == [("claude", mp.OPUS, "idle")] and s["idle"]["reason"] == "quota")
o = Orca()
o.worker("fine")
o.tool("fine")
ask("fine")
check("the quota came back meanwhile: nothing moves", o.tick()["fine"]["phase"] == "not_needed" and not o.calls)

# --- a drill never touches a real worker
o = Orca()
o.worker("real")
try:
    q.prepare_drill(Mock(dispatch="real"), time.time())
    refused = False
except SystemExit:
    refused = True
check("a drill refuses a real task", refused and not q.DRILL)
sys.exit(bool(bad))
