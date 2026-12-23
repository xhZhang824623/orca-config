#!/usr/bin/python3
"""Exercise the registered work commands against synthetic branches, journal turns and wake receipts."""
import json
import os
import runpy
from pathlib import Path
from unittest.mock import Mock, patch

from partner_work_test import check, decide, finish, refuses, run, state, tmp
from partnerlib import branch, review

# Before 2026-12-23 any order could open a same-model review while it waited for the default cross-family
# review. Stored orders may still hold such a chain, so this suite keeps exercising it as legacy data.
# New orders may open it only with clarify --require-cross (see test_partner_work.py).
legacy = patch.object(review, "same_review_allowed", return_value=True)
legacy.start()

root = Path(tmp.name)
os.environ["HOME"] = str(root)
jobs = runpy.run_path(str(review.BIN / "partner-tick"))["JOBS"]
check("tick registers one five-minute supplement check without running it",
      [(mins, cmd) for name, mins, _, cmd in jobs if name == "cross-review"] == [(5, ["work", "follow-up"])])
with patch.dict(os.environ, PARTNER_STATE="", PARTNER_FAKE="", PARTNER_NOW=""):
    q = review.runtime()
q.RUNS, q.oa.DB = root / "runs", root / "sessions"
q.mp.READINGS, q.mp.STATE = root / "readings", root / "policy"
probe = q.mp.agy_usage
q.mp.agy_usage = Mock()
adapter = q.oa.say
q.oa.say = Mock(return_value=True)
with q.sqlite3.connect(q.RUNS) as c:
    c.executescript("""CREATE TABLE runs(id,coordinator_orca_session_id);
    CREATE TABLE tasks(id,run_id);
    CREATE TABLE dispatch_contexts(id,assignee_orca_session_id,task_id);
    CREATE TABLE worker_dispatches(dispatch_id);
    INSERT INTO runs VALUES ('run','home');""")
with q.sqlite3.connect(q.oa.DB) as c:
    c.executescript("""CREATE TABLE agent_session_records(session_id PRIMARY KEY,record_json);
    CREATE TABLE agent_session_command_receipts(operation_id,method,status);
    CREATE TABLE journal_items(session_id,epoch,item_id,turn_item_id,opener_item_id,kind,hidden,
        turn_completed_at,ordinal,payload_json,message_role,lifecycle_state);""")

world, owner, artifact = "company", "ds", "cafe3077"
conclusion = artifact + " 作者认为测试均通过"
handoff = f"--commit {artifact} --done 作者思路 --todo 待办 --next 交审 --external 回执"
confirm = "--confirmed-by neal --quote 合成确认"
blind = "--owner ds --author-task author"
cross = "--by agy --verdict pass --reason 复现实测成功"
pause = "--keep 现场 --review-on 2027-01-05"
usage_low = {"week": (0, None), "5h": (80, None)}
usage_ok = {"week": (40, None), "5h": (80, None)}


def tick(seconds=1):
    os.environ["PARTNER_NOW"] = str(state.now() + seconds)
    return int(state.now() * 1000)


def quotas(pct=100, age=0, usage=usage_low):
    q.mp.READINGS.write_text(json.dumps({"series": {"local|claude|default|weekly":
                                                  [[state.now() - age, pct, state.now() + 86400]]}}))
    q.mp.agy_usage.return_value = usage
    q.mp.STATE.write_text(json.dumps(dict(at=state.now(), tier="fable")))
    record_turn("gemini", "antigravity", "gemini-4-carbon-high", outcome="failure", limit=True)
    with state.Store(world, owner) as s:
        for name in ("author", "gemini"):
            s.update(branch.row(s, name), "fixture")


def session(sid, provider="codex", model="gpt-6", outcome="success", age=0, profile="default"):
    rec = dict(provider=provider, model=model, profileId=profile, location=dict(executionHostId="local"),
               launchDirectory=str(root / ".orca/bots/digitalsurgery"), lease=dict(runtimeFence=8),
               lastTurn=dict(state="settled", outcome=outcome, at=int((state.now()-age)*1000)))
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("INSERT OR REPLACE INTO agent_session_records VALUES (?,?)", (sid, json.dumps(rec)))


def worker(task, sid, workspace=None, **kwargs):
    dispatch = "ctx_" + task
    branch.plan(world, owner, task, owner, "隔离检查", workspace or task, dispatch)
    with q.sqlite3.connect(q.RUNS) as c:
        c.execute("INSERT INTO tasks VALUES (?,'run')", (task,))
        c.execute("INSERT INTO dispatch_contexts VALUES (?,?,?)", (dispatch, sid, task))
        c.execute("INSERT INTO worker_dispatches VALUES (?)", (dispatch,))
    session(sid, **kwargs)


def log(task, note, done=False):
    with state.Store(world, owner) as s:
        return branch.update(s, branch.row(s, task), "done" if done else "progress", 1, note, "ctx_" + task)


def turn(sid, spec, response, tool=True, *, action="retest", arguments=None, output=None, provider="codex",
         model="gpt-6", workspace=None, profile="default", malformed=None):
    start, end = tick(), tick()
    tid = "turn-" + str(end)
    data = json.loads(response)
    example = data.get("counterexample", "空输入")
    arguments = arguments or dict(artifact=artifact, counterexample=example)
    execution = dict(provider=provider, model=model, profileId=profile, workspaceId=workspace or sid,
                     dispatchId="ctx_" + sid)

    def payload(text, offset):
        return json.dumps(dict(observedAt=start + offset, body=dict(blocks=[dict(type="text", text=text)])))

    with q.sqlite3.connect(q.oa.DB) as c:
        c.executemany("INSERT INTO journal_items VALUES (?,1,?,?,? ,?,0,?,?,?,?,?)", [
            (sid, tid, None, "req", "turn", end, 1, json.dumps(dict(body=dict(outcome="success", execution=execution))),
             None, "completed"),
            (sid, "req", tid, None, "message", None, 2, payload(spec, 50), "user", None),
            (sid, "output", tid, None, "message", None, 6, payload(response, 30 if malformed == "early" else 900),
             "assistant", None)])
        if tool:
            call = dict(observedAt=start + 200, body=dict(name=action, arguments=arguments, callId=tid))
            outcome = {"retest": "observed", "acceptance": "passed", "rollback-drill": "restored",
                       "trial-run": "exercised", "trial-stop": "restored", "trial-unused": "not_started"}.get(action, "unknown")
            result = dict(observedAt=start + 300, body=dict(callId=tid, exitCode=0, output=output or data.get("retest"),
                                                            outcome=outcome, executionId="result-" + tid))
            c.executemany("INSERT INTO journal_items VALUES (?,1,?,?,NULL,?,0,NULL,?,?,?,NULL)", [
                (sid, "example", tid, "message", 3, payload(example, 100 if malformed != "late" else 500), "assistant"),
                (sid, "call", tid, "tool-call", 4, json.dumps(call), None),
                (sid, "result", tid if malformed != "foreign" else "other", "tool-result", 5,
                 json.dumps(result if malformed != "empty" else {}), None)])
    session(sid, provider, model, profile=profile)
    tick()


def record_turn(sid, provider="codex", model="gpt-6", outcome="success", profile="default", age=0, limit=False):
    session(sid, provider, model, outcome=outcome, profile=profile, age=age)
    at = int((state.now() - age) * 1000)
    info = dict(provider=provider, model=model, profileId=profile, workspaceId=sid, dispatchId="ctx_" + sid)
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("DELETE FROM journal_items WHERE session_id=?", (sid,))
        c.execute("""INSERT INTO journal_items VALUES
            (?,1,'turn',NULL,'req','turn',0,?,1,?,NULL,'completed')""",
                  (sid, at, json.dumps(dict(body=dict(outcome=outcome, execution=info)))))
        if sid == "author":
            c.execute("""INSERT INTO journal_items VALUES
                (?,1,'msg','turn',NULL,'message',0,NULL,2,?,'assistant',NULL)""",
                      (sid, json.dumps(dict(body=dict(blocks=[dict(type="text", text=conclusion)])))))
        if limit:
            c.execute("""INSERT INTO journal_items VALUES
                (?,1,'status','turn',NULL,'status',0,NULL,2,?,NULL,NULL)""",
                      (sid, json.dumps(dict(body=dict(failure=dict(kind="usageLimitReached"))))))


def execution(task, action, observation="合成结果", **fields):
    worker(task, task)
    order = edit("show")
    t = order.get("trial_state", {})
    args = review.scope(order)
    if action.startswith("trial-"):
        args = dict(t["scope"], decision=t["decision"], epoch=t["epoch"], op_id=t["op_id"])
        if action == "trial-stop" and t.get("run"):
            ran = t["run"]
            args.update(run_id=ran["execution"]["execution_id"], run_epoch=ran["epoch"], run_turn=ran["turn_id"])
    args.update(fields)
    note = json.dumps(dict(observation=observation))
    turn(task, "合成操作", note, action=action, arguments=args, output=observation)
    log(task, note, done=True)
    return task


def stop_trial(prefix="stop"):
    t = edit("show")["trial_state"]
    cmd = "trial-stop" if t.get("run") else "trial-unused"
    task = execution(prefix + oid, cmd, impact="仅本地", **({"rollback": t["rollback"]} if t.get("run") else {}))
    return edit(cmd, "--impact 仅本地 --task " + task)


def edit(cmd, args=""):
    return run(f"work {cmd} {oid} {args}")


def blocked(cmd, args=""):
    return refuses(f"work {cmd} {oid} {args}")


def prepare(flags="--risk low", extra=""):
    global oid
    tick()
    oid = run("work new --title 合成样本 --goal 需求 --accept 反例可复现 " + extra)["id"]
    edit("clarify", confirm + " " + flags)
    edit("start", "--executor codex --reviewer agy")
    edit("handoff", handoff)
    edit("submit")
    edit("handoff", handoff)
    quotas()
    record_turn("author")
    return oid


def open_review():
    edit("blind", blind)
    return edit("show")["packet"]


def independent(task, spec, tool=True):
    worker(task, task)
    note = json.dumps(dict(counterexample="空输入", retest="空输入返回零"))
    turn(task, spec, note, tool)
    log(task, note)


def compare(task, passed=True, message=conclusion):
    note = json.dumps(dict(comparison="与预期逐项对照", verdict="pass" if passed else "fail"))
    turn(task, message, note, tool=False)
    log(task, note, done=True)


def supplement(task, provider="antigravity", model="gemini-4-carbon-high", verdict="pass"):
    worker(task, task)
    note = json.dumps(dict(artifact=artifact, verdict=verdict, reason="复现实测成功"))
    turn(task, edit("show")["formal_packet"], note, tool=False, provider=provider, model=model)
    log(task, note, done=True)


def complete():
    task = "same" + oid
    independent(task, open_review())
    edit("retest", "--task " + task)
    compare(task)
    return edit("compare", "--task " + task)


def authorization(title=None, choice=review.TRIAL):
    d = decide.record(world, "internal_trial", title or f"{oid}@1 {artifact}", choice, [choice])
    decide.choose(d, choice)
    execution("drill" + d, "rollback-drill", decision=d, rollback="恢复原件")
    return f"--decision {d} --quote 合成授权 --rollback 恢复原件 --rollback-proof drill{d}"


def follow():
    with patch.object(state, "fake", return_value=False):
        review.follow()  # q.oa.say and q.mp.agy_usage are both local mocks


def refused(fn):
    try:
        fn()
    except state.Refused:
        return True
    return False


def confirmed_stop(task):
    with state.Store(world, owner) as s:
        b = branch.update(s, branch.row(s, task), "stop", 1, "合成停止")
        branch.update(s, b, "stopped", 2, "合成进程已退出")
    tick()


agy = dict(provider="antigravity", model="gemini-4-carbon-high")


def track_reviewer(task):
    worker(task, task, **agy)
    edit("track", "--task " + task)
    return edit("show")["formal_packet"]


def formal_turn(task, packet, verdict, done=False):
    note = json.dumps(dict(artifact=artifact, verdict=verdict, reason="复现实测成功"))
    turn(task, packet, note, tool=False, **agy)
    if done:
        log(task, note, done=True)
    return note


def cited_order():
    old = decide.record(world, "范围", "旧范围", "小", ["小"])
    new = decide.record(world, "范围", "新范围", "小", ["小"])
    for d in (old, new):
        decide.choose(d, "小")
    prepare(extra="--cite " + old)
    complete()
    return f"work supersede --old {old} --new {new}"


worker("gemini", "gemini")
worker("author", "author")
log("author", conclusion, done=True)
session("home", "claude", "claude-fable-5-2")
prepare()
check("offline store never touches real quota or Orca", blocked("blind", blind) and not q.mp.agy_usage.called)
with patch.object(review, "runtime", return_value=q):
    check("owner, world, unbound author rejected", blocked("blind", blind.replace("ds", "tele"))
          and blocked("blind", blind.replace("ds", "juan")) and blocked("blind", blind + "X")
          and refuses(f"work blind {oid} {blind}", "study"))
    quotas(40)
    check("cross-vendor available first", blocked("blind", blind))
    quotas(usage={"week": (0, None)})
    check("partial Gemini data is unknown", blocked("blind", blind))
    quotas(age=q.mp.STALE+1)
    check("stale Claude and absent Codex positive proof refuse", blocked("blind", blind))
    quotas()
    record_turn("author", age=601)
    check("Codex default is not availability", blocked("blind", blind))
    record_turn("author")
    spec = open_review()
    check("only requirements, acceptance and artifact in cold packet",
          json.loads(spec.splitlines()[-1]) == dict(requirement="需求", acceptance=["反例可复现"], artifact=artifact)
          and all(word not in spec for word in ("回执", "作者思路", conclusion, "合成确认", oid))
          and blocked("blind", blind) and blocked("handoff", handoff.replace(artifact, "abcd7890")))
    check("no declaring a formal pass by flag", blocked("review", cross) and blocked("compare", "--task author")
          and blocked("trial", authorization()) and blocked("deliver", confirm))
    independent("leak", spec + conclusion)
    independent("empty", spec, tool=False)
    check("reject contaminated spec or no tool activity", blocked("retest", "--task leak")
          and blocked("retest", "--task empty"))
    independent("reader", spec)
    session("reader", "codex", "gpt-5")
    check("different model is not the same model", blocked("retest", "--task reader"))
    session("reader", age=1)
    with q.sqlite3.connect(q.RUNS) as c:
        c.execute("UPDATE dispatch_contexts SET assignee_orca_session_id='author' WHERE task_id='reader'")
    check("cannot reuse author session", blocked("retest", "--task reader"))
    with q.sqlite3.connect(q.RUNS) as c:
        c.execute("UPDATE dispatch_contexts SET assignee_orca_session_id='reader' WHERE task_id='reader'")
    cold = edit("retest", "--task reader")
    check("independent record saved once", cold["same"]["stage"] == "retested"
          and blocked("retest", "--task reader") and blocked("compare", "--task reader"))
    compare("reader")
    result = edit("compare", "--task reader")
    check("pending stays outside formal stats and acceptance", result["status"] == "review"
          and result["same"]["stage"] == "pass" and "verdict" not in result and "reviewed_by" not in result
          and not run("work stats")["samples"] and blocked("verify") and blocked("close")
          and blocked("compare", "--task reader") and blocked("deliver", confirm))
    check("unrelated or declined approval and missing rollback proof rejected",
          blocked("trial", authorization("另一版")) and blocked("trial", authorization(choice="不允许"))
          and blocked("trial", authorization().split("--rollback-proof")[0]))
    approval = authorization()
    quotas(usage=usage_ok)
    check("trial checks quota again", blocked("trial", approval))
    quotas()
    result = edit("trial", approval)
    check("trial is scoped and cannot be replayed", result["same"]["stage"] == "trial"
          and result["status"] == "review" and blocked("trial", approval) and blocked("review", cross))
    follow()
    edit("pause", pause)
    quotas(usage=usage_ok)
    check("paused trial requires cleanup", refused(follow))
    check("paused or exhausted does not wake", not q.oa.say.called)
    check("pause removes live trial eligibility", edit("show")["trial_state"]["status"] == "stop_required")
    stop_trial()
    edit("resume")
    edit("handoff", handoff)
    with patch.object(review.lease, "sending_allowed", return_value=False):
        check("standby cannot wake", refused(follow) and not q.oa.say.called)
    q.oa.say.return_value = None
    check("unknown delivery leaves durable intent", refused(follow) and q.oa.say.call_count == 1
          and edit("show")["follow_up"]["op"] == "intent")
    sid, msg, op = q.oa.say.call_args.args
    check("only owner, no private content", sid == "home" and oid in msg and "作者思路" not in msg and conclusion not in msg)
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("INSERT INTO agent_session_command_receipts VALUES (?,'agentSession.send','accepted')", (op,))
    follow()
    follow()
    check("recovered receipt, no duplicate wake or auto-pass", q.oa.say.call_count == 1
          and edit("show")["same"]["stage"] == "pass" and edit("show")["follow_up"]["op"] == "done")
    q.oa.say.return_value = True
    worker("real", "real")
    formal = json.dumps(dict(artifact=artifact, verdict="pass", reason="复现实测成功"))
    turn("real", edit("show")["formal_packet"], formal, tool=False)
    log("real", formal, done=True)
    check("cannot relabel same vendor by --by", blocked("review", cross + " --task real"))
    session("real", "antigravity", "claude-opus-5-5")
    check("Claude behind Antigravity is not Gemini", blocked("review", cross + " --task real"))
    session("real", "antigravity", "gemini-4-neon-xhigh")
    check("substituted verdict rejected", blocked("review", cross.replace("pass", "fail") + " --task real"))
    check("changing the session after execution is insufficient", blocked("review", cross + " --task real"))
    supplement("actual")
    result = edit("review", cross + " --task actual")
    check("formal review only then owner approval and acceptance", result["status"] == "decide"
          and result["reviewed_by"] == "agy" and "same" not in result and result["last_same"]["stage"] == "pass"
          and blocked("deliver", confirm.replace("neal", "ai")))
    edit("deliver", confirm)
    check("formal verification still requires evidence", blocked("verify"))
    execution("accept", "acceptance", line=1)
    edit("evidence", "--line 1 --source 合成结果 --task accept")
    edit("verify")
    edit("close")
    follow()
    check("settled order leaves schedule", q.oa.say.call_count == 1)

    for flags in ("--risk high --no-cross --cross-quote 不用两家", "--risk medium", "--require-cross --risk low", ""):
        prepare(flags)
        complete()
        check("cannot trial " + (flags or "unknown risk"), blocked("trial", authorization()))
        edit("cancel")
    prepare()
    independent("failed", open_review())
    edit("retest", "--task failed")
    compare("failed", False)
    failed = edit("compare", "--task failed")
    check("same-model failure returns for repairs, no stale review", failed["status"] == "rework"
          and failed["input_rev"] == 2 and failed["rework"] == 1 and "same" not in failed
          and "reviewed_by" not in failed)
    old = decide.record(world, "范围", "旧", "小", ["小"])
    new = decide.record(world, "范围", "新", "小", ["小"])
    for d in (old, new):
        decide.choose(d, "小")
    prepare(extra="--cite " + old)
    complete()
    run(f"work supersede --old {old} --new {new}")
    check("changed inputs discard pending review and trial", "same" not in edit("show")
          and blocked("trial", authorization()))
    prepare()
    complete()
    quotas(usage=usage_ok)
    q.oa.say.side_effect = [False, True]
    check("definite wake failure retries", refused(follow))
    follow()
    follow()
    check("one successful retry only", q.oa.say.call_count == 3)
    edit("cancel")
    follow()
    check("cancelled does not wake", q.oa.say.call_count == 3)

    prepare("--risk high --no-cross --cross-quote 不用两家")
    complete()
    supplement("high1")
    supplement("wrong")
    supplement("high2", "claude", "claude-opus-5-5")
    args = cross + " --task high1"
    check("high-risk requires two distinct independent families", blocked("review", args)
          and blocked("review", args + " --second-task wrong")
          and edit("review", args + " --second-task high2")["cross"]["second"]["reviewer"]["vendor"] == "claude")

    prepare()
    spec = open_review()
    independent("halt", spec)
    edit("retest", "--task halt")
    with state.Store(world, owner) as s:
        b = branch.update(s, branch.row(s, "halt"), "stop", 1, "合成中断")
        branch.update(s, b, "stopped", 2, "合成进程已退出")
    tick()
    independent("again", spec)
    check("confirmed interruption starts from a fresh independent retest",
          edit("retest", "--task again")["same"]["reader"]["task"] == "again")
    compare("again", message="提前给过结论")
    check("missing author comparison never passes", blocked("compare", "--task again"))
    edit("cancel")

    prepare()
    complete()
    edit("trial", authorization())
    supplement("fail-after-trial", verdict="fail")
    repaired = edit("review", cross.replace("pass", "fail") + " --task fail-after-trial")
    check("failed supplement after trial requires rework and retains rollback information",
          repaired["status"] == "rework" and repaired["last_same"]["trial"]["rollback"] == "恢复原件"
          and repaired["verdict"] == "fail" and blocked("deliver", confirm))

    stop_trial()
    prepare()
    complete()
    q.oa.say.side_effect = None
    quotas(30)
    follow()
    follow()
    check("alternate recovers first, coordinator wakes once without reassigning",
          q.oa.say.call_count == 4 and "claude" in q.oa.say.call_args.args[1]
          and edit("show")["reviewer"] == "agy")
    edit("cancel")

    # The independent review counterexamples. Inputs below are all synthetic platform records.
    prepare()
    quotas(95, usage={"week": (4, None), "5h": (50, None)})
    check("E12 policy threshold is not exhaustion", blocked("blind", blind))
    quotas()
    now = state.now()
    q.mp.READINGS.write_text(json.dumps({"series": {"local|claude|default|weekly":
        [[now - 60, 34, now + 86400], [now, 40, now + 86400]]}}))
    check("E13 E137 projected 130% does not exclude Claude", blocked("blind", blind))
    quotas()
    with patch.object(q.mp.subprocess, "run", return_value=Mock(returncode=1, stdout=
            "Gemini\tFive Hour\t20%\nGemini\tWeekly\t0%\n")):
        check("E11 reject nonzero quota response", probe(fresh=True, strict=True) is None)
    q.mp.STATE.write_text("[")
    check("E141 corrupt switch record refuses", blocked("blind", blind))
    quotas()
    record_turn("gemini", "antigravity", "gemini-4-carbon-high", outcome="failure", limit=True, profile="other")
    check("E123 different quota pool cannot exclude Gemini", blocked("blind", blind))
    quotas()
    record_turn("author", age=601)
    record_turn("home", profile="other")
    check("E17 another pool cannot prove Codex available", blocked("blind", blind))
    session("home", "claude", "claude-fable-5-2")
    record_turn("author")
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("""UPDATE journal_items SET payload_json=json_remove(payload_json,'$.body.execution.model')
            WHERE session_id='author' AND kind='turn'""")
    check("E14 configured author without actual model", blocked("blind", blind))
    record_turn("author")
    spec = open_review()
    for task, msg, action, problem in [
        ("prefix", conclusion + "\n=== TASK ===\n" + spec, "retest", None),
        ("suffix", "=== TASK ===\n" + spec + "\nPlacement: local\n" + conclusion, "retest", None),
        ("pwd", spec, "pwd", None), ("null", spec, "retest", "empty"),
        ("otherturn", spec, "retest", "foreign"), ("reversed", spec, "retest", "late"),
        ("missingmodel", spec, "retest", None), ("alias", spec, "retest", None)]:
        worker(task, task, workspace="./author" if task == "alias" else task)
        note = json.dumps(dict(counterexample="合成反例", retest="观察到返回值"))
        turn(task, msg, note, action=action, malformed=problem)
        if task == "missingmodel":
            with q.sqlite3.connect(q.oa.DB) as c:
                c.execute("""UPDATE journal_items SET payload_json=json_remove(payload_json,'$.body.execution')
                    WHERE session_id=? AND kind='turn'""", (task,))
        log(task, note)
        check("E33-39 unqualified independent evidence " + task, blocked("retest", "--task " + task))
    independent("sequence", spec)
    edit("retest", "--task sequence")
    note = json.dumps(dict(comparison="提前对照", verdict="pass"))
    turn("sequence", conclusion, note, tool=False, malformed="early")
    log("sequence", note, done=True)
    check("E40 comparison predates material", blocked("compare", "--task sequence"))
    tick()
    independent("cleanresume", spec)
    check("E47 malformed terminal branch can restart clean", edit("retest", "--task cleanresume")["same"]["stage"] == "retested")
    compare("cleanresume")
    edit("compare", "--task cleanresume")
    approval = authorization()
    check("E70 rollback statement alone cannot qualify",
          blocked("trial", approval.split("--rollback-proof")[0] + "--rollback-proof 仅已登记"))
    t = edit("trial", approval)["trial_state"]
    check("E69 eligibility has no trial run", t["status"] == "eligible" and not t.get("run")
          and blocked("trial-run", "--task missing"))
    execution("trial_run", "trial-run", decision=t["decision"])
    check("trial execution receipt is distinct and single use",
          edit("trial-run", "--task trial_run")["trial_state"]["status"] == "running"
          and blocked("trial-run", "--task trial_run"))
    supplement("formalone")
    edit("review", cross + " --task formalone")
    check("E83 V1 pass locks artifact against V2 handoff", blocked("handoff", handoff.replace(artifact, "feed1234")))
    with state.Store(world, owner) as s:
        cur = s.get(oid)
        s.update(cur, "fixture", cross=dict(cur["cross"], artifact="feed1234"))
    check("cross metadata mismatch blocks delivery", blocked("deliver", confirm))
    with state.Store(world, owner) as s:
        s.update(s.get(oid), "fixture", cross=cur["cross"])
    other = authorization(choice="合成撤回").split()[1]
    run(f"work supersede --old {t['decision']} --new {other}")
    revoked = edit("show")
    check("E84 post-pass supersede invalidates V1 and preserves cleanup",
          revoked["status"] == "review" and not revoked.get("verdict") and not revoked.get("cross")
          and revoked["trial_state"]["status"] == "stop_required" and blocked("deliver", confirm))
    stop_trial()
    edit("handoff", handoff)
    check("E81 plain review cannot bypass new scoped evidence", blocked("review", cross))
    supplement("formaltwo")
    check("bound V2 can be reviewed anew", edit("review", cross + " --task formaltwo --owner ds --author-task author")
          ["review_scope"]["input_rev"] == 2)
    edit("deliver", confirm)
    check("E69 configuration text alone cannot verify", blocked("evidence", "--line 1 --source 已配置未执行")
          and blocked("verify"))
    edit("cancel")

    for action in ("bad", "revoke", "supersede", "cancel", "parent"):
        prepare()
        complete()
        t = edit("trial", authorization())["trial_state"]
        if action == "bad":
            run(f"decide outcome {t['decision']} bad")
        elif action == "revoke":
            check("AI may not forge revocation", blocked("revoke-trial", confirm.replace("neal", "ai")))
            edit("revoke-trial", confirm)
        elif action == "supersede":
            other = authorization(choice="合成撤回").split()[1]
            run(f"work supersede --old {t['decision']} --new {other}")
        elif action == "parent":
            with state.Store(world, owner) as s:
                parent = s.add("job", "合成停止", "stopping")
                s.update(branch.row(s, "author"), "link", job=parent["id"])
        else:
            edit("cancel")
        shown = edit("show")
        check("E80-82 inactive trial with owner and rollback " + action,
              shown["trial_state"]["status"] == "stop_required" and shown["trial_state"]["owner"] == owner
              and "trial" not in shown.get("same", {}) and shown.get("last_same", {}).get("trial")
              and blocked("trial-run", "--task trial_run") and blocked("trial-stop", "--impact 无 --task missing"))
        clean = stop_trial()["trial_state"]
        check("scoped unused and impact receipt " + action, clean["status"] == "not_started"
              and clean["unused"]["execution"]["outcome"] == "not_started" and "receipt" not in clean)
        if action == "parent":
            with state.Store(world, owner) as s:
                s.update(branch.row(s, "author"), "unlink", job=None)
        if action != "cancel":
            edit("handoff", handoff)
            edit("cancel")

    for flags in ("--risk high --require-cross --cross-quote 要两家", "--require-cross"):
        prepare(flags)
        check("E71 E72 no same-model route still requires task " + flags, blocked("review", cross))
        edit("cancel")
    prepare("--risk high --no-cross --cross-quote 不用两家")
    check("high risk alone no longer forces another family: the executor's own check passes",
          edit("review", "--by codex --verdict pass --reason 自查通过")["status"] == "decide")
    edit("cancel")
    prepare("--risk high --require-cross --cross-quote 要两家")
    hard = cross + " --owner ds --author-task author --task strict1"
    supplement("strict1")
    worker("strict2", "strict2", workspace="strict1")
    turn("strict2", edit("show")["formal_packet"], formal, tool=False, provider="claude",
         model="claude-opus-5-5", workspace="strict1")
    log("strict2", formal, done=True)
    check("E74 high-risk reviewers cannot share workspace", blocked("review", hard + " --second-task strict2"))
    supplement("strict3", "claude", "claude-opus-5-5")
    check("direct two-family evidence passes to owner", edit("review", hard + " --second-task strict3")["status"] == "decide")
    edit("cancel")
    prepare()
    open_review()
    worker("foreign", "foreign")
    turn("foreign", edit("show")["formal_packet"].replace(oid, "another"), formal, tool=False,
         provider="antigravity", model="gemini-4-carbon-high")
    log("foreign", formal, done=True)
    check("E138 same artifact, foreign order", blocked("review", cross + " --task foreign"))
    check("E25 explicit rework during review", edit("rework", confirm)["status"] == "rework")
    edit("cancel")

    for alt in (True, False):
        prepare()
        complete()
        quotas(30 if alt else 100, usage=usage_low if alt else usage_ok)
        q.oa.say.reset_mock()
        q.oa.say.return_value = None
        check("channel timeout remains unresolved", refused(follow))
        tick(300)
        quotas(100 if alt else 30, usage=usage_ok if alt else usage_low)
        q.oa.say.return_value = True
        check("absent receipt cannot release channel " + str(alt), refused(follow) and q.oa.say.call_count == 1)
        with q.sqlite3.connect(q.oa.DB) as c:
            c.execute("INSERT INTO agent_session_command_receipts VALUES (?,'agentSession.send','refused')",
                      (q.oa.say.call_args.args[2],))
        follow()
        check("E108 E109 confirmed unsent channel can switch " + str(alt), q.oa.say.call_count == 2
              and edit("show")["follow_up"]["op" if alt else "alternate_op"] == "done")
        edit("cancel")

    prepare()
    complete()
    quotas(usage=usage_ok)
    q.oa.say.reset_mock()
    with state.Store(world, owner) as s:
        broken = s.add("order", "部分损坏", "review", same={"stage": "blind"})
    check("E120 broken row isolated", refused(follow) and q.oa.say.call_count == 1)
    with state.Store(world, owner) as s:
        s.update(s.get(broken["id"]), "fixture", status="cancelled")
    check("delivered is not task acceptance", edit("show")["tracking"]["stage"] == "delivered")
    tick(601)
    session("home", "claude", "claude-fable-5-2", outcome="failure")
    check("E103 delivery without progress stays blocked and receives bounded reminder",
          refused(follow) and refused(follow) and q.oa.say.call_count == 2
          and edit("show")["tracking"]["stage"] == "blocked")
    session("home", "claude", "claude-fable-5-2")
    worker("tracked", "tracked", provider="antigravity", model="gemini-4-carbon-high")
    check("task accepted separately", edit("track", "--task tracked")["tracking"]["stage"] == "accepted")
    tick(601)
    check("stalled assignment remains blocked", refused(follow) and edit("show")["tracking"]["stage"] == "blocked")
    note = json.dumps(dict(artifact=artifact, finding="已定位反例"))
    turn("tracked", edit("show")["formal_packet"], note, tool=False, provider="antigravity", model="gemini-4-carbon-high")
    log("tracked", note)
    follow()
    check("substantive progress is not completion", edit("show")["tracking"]["stage"] == "progress"
          and blocked("deliver", confirm))
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("""UPDATE agent_session_records SET record_json=json_set(record_json,'$.lease.runtimeFence',9)
                  WHERE session_id='tracked'""")
    check("lease drift requires coordinator", refused(follow) and edit("show")["tracking"]["stage"] == "blocked")
    turn("tracked", "收尾", formal, tool=False, provider="antigravity", model="gemini-4-carbon-high")
    log("tracked", formal, done=True)
    follow()
    check("completed branch still awaits formal registration", edit("show")["tracking"]["stage"] == "awaiting_review")
    check("formal registration closes tracking", edit("review", cross + " --task tracked")["tracking"]["stage"] == "completed")
    edit("cancel")

    prepare()
    complete()
    quotas(usage=usage_ok)
    q.oa.say.reset_mock()
    def overlap(*args, **kwargs):
        review.follow()
        return True
    q.oa.say.side_effect = overlap
    follow()
    q.oa.say.side_effect = None
    check("E110 E112 overlapping checks cannot send twice or downgrade done",
          q.oa.say.call_count == 1 and edit("show")["follow_up"]["op"] == "done")
    edit("cancel")
    prepare()
    complete()
    quotas(usage=usage_ok)
    def cancelled(*args, **kwargs):
        edit("cancel")
        return kwargs["still_valid"]()
    q.oa.say.side_effect = cancelled
    check("E114 cancellation before RPC invalidates wake", refused(follow)
          and edit("show")["status"] == "cancelled")
    q.oa.say.side_effect = None

    prepare()
    complete()
    with state.Store(world, owner) as s:
        parent = s.add("job", "合成父事项", "stopping")
        s.update(branch.row(s, "author"), "link", job=parent["id"])
    check("stopped parent prevents trial and wake", blocked("trial", authorization())
          and refused(follow) and q.oa.say.call_count == 2)
    edit("cancel")

    tick(700)
    worker("limit", "limit", outcome="failure")
    with state.Store(world, owner) as s, review.records(q) as (runs, db):
        def codex():
            return review.codex_quota(q, runs, db, s, owner, "home", state.now())["available"]
        check("generic Codex failure is not proof of exhaustion", codex() is None)
        record_turn("limit", outcome="failure", limit=True)
        check("latest structured Codex quota denial is usable", codex() is False)
        tick(601)
        check("expired quota denial is unknown", codex() is None)
    # Second rework. Check the business outcome, not merely a successful parser invocation.
    with state.Store(world, owner) as s:
        s.update(branch.row(s, "author"), "fixture", job=None)
    prepare()
    complete()
    auth_a = authorization()
    ta = edit("trial", auth_a)["trial_state"]
    edit("revoke-trial", confirm)
    check("N189 unstarted A cannot be closed as restored",
          blocked("trial-stop", "--task missing --impact 仅本地") and stop_trial()["trial_state"]["status"] == "not_started")
    auth_b = authorization()
    wrong = execution("wrong_drill", "rollback-drill", decision=ta["decision"], rollback=ta["rollback"])
    check("N189 another decision cannot adopt A drill",
          blocked("trial", auth_b.split("--rollback-proof")[0] + "--rollback-proof " + wrong))
    tb = edit("trial", auth_b)["trial_state"]
    check("N189 fresh B has a new operation and epoch", tb["epoch"] > ta["epoch"] and tb["op_id"] != ta["op_id"])
    execution("foreign_run", "trial-run", epoch=ta["epoch"], op_id=ta["op_id"])
    check("N190 old epoch and operation cannot start B", blocked("trial-run", "--task foreign_run"))
    execution("dup_execution", "trial-run")
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("""UPDATE journal_items SET payload_json=json_set(payload_json,'$.body.executionId',?)
                     WHERE session_id='dup_execution' AND kind='tool-result'""",
                  (tb["rollback_proof"]["execution"]["execution_id"],))
    check("N138 cloned execution ID on another branch", blocked("trial-run", "--task dup_execution"))
    execution("runB", "trial-run")
    edit("trial-run", "--task runB")
    check("N189 B genuine run then stop", stop_trial("stopB")["trial_state"]["status"] == "stopped")
    settled = edit("show")["trial_state"]
    check("historical unbound or early stop cannot support new release", all(refused(
        lambda: review.validate_settlement(bad_state)) for bad_state in (
            {k: v for k, v in settled.items() if k != "op_id"},
            dict(settled, stopped_requested=settled["settled_at"]))))
    new_drill = execution("new_drill", "rollback-drill", decision=ta["decision"], rollback=ta["rollback"])
    check("N189-190 A B A cannot resurrect even with a new matching drill",
          blocked("trial", auth_a.split("--rollback-proof")[0] + "--rollback-proof " + new_drill)
          and blocked("trial", auth_b) and blocked("trial-run", "--task runB")
          and edit("show")["trial_state"]["status"] == "stopped")
    with state.Store(world, owner) as s:
        check("decision tombstones persisted on A and B", all(s.get(t["decision"])["trial_use"]["op_id"] == t["op_id"]
                                                               for t in (ta, tb)))
    edit("cancel")

    prepare()
    complete()
    t = edit("trial", authorization())["trial_state"]
    # Supply even the correct future run identifier so the time guard is exercised independently.
    future = "turn-" + str(int((state.now() + 10) * 1000))
    execution("early_stop", "trial-stop", impact="仅本地", rollback=t["rollback"], run_epoch=1,
              run_turn=future, run_id="result-" + future)
    tick(5)
    execution("later_run", "trial-run")
    ran = edit("trial-run", "--task later_run")["trial_state"]["run"]
    check("N136 correct IDs but stop 8s before run is refused", ran["turn_id"] == future
          and blocked("trial-stop", "--task early_stop --impact 仅本地")
          and edit("show")["trial_state"]["status"] == "running")
    for field in ("run_id", "run_epoch", "run_turn", "op_id", "epoch", "decision"):
        task = execution("bad_" + field, "trial-stop", impact="仅本地", rollback=t["rollback"], **{field: "foreign"})
        check("N136 mismatched stop " + field, blocked("trial-stop", "--task " + task + " --impact 仅本地"))
    execution("no_run", "trial-unused", impact="仅本地")
    check("N136 running cannot be settled by non-start", blocked("trial-unused", "--task no_run --impact 仅本地"))
    supplement("newformal")
    edit("review", cross + " --task newformal")
    edit("deliver", confirm)
    execution("newaccept", "acceptance", line=1)
    edit("evidence", "--line 1 --source 合成结果 --task newaccept")
    edit("verify")
    check("N137 old stop cannot close verified work", blocked("close") and edit("show")["status"] == "verified")
    clean = stop_trial()["trial_state"]
    check("N137 fresh stop then close", clean["status"] == "stopped" and clean["receipt"]["execution"]["started"] > ran["turn"]
          and clean["receipt"]["arguments"]["run_id"] == ran["execution"]["execution_id"]
          and blocked("trial-stop", "--task stop" + oid + " --impact 仅本地") and edit("close")["status"] == "closed")

    prepare()
    complete()
    t = edit("trial", authorization())["trial_state"]
    execution("stale_req_run", "trial-run")
    edit("trial-run", "--task stale_req_run")
    edit("revoke-trial", confirm)
    execution("stale_req", "trial-stop", impact="仅本地", rollback=t["rollback"])
    edit("pause", pause)
    check("N187-188 most recent stop request supersedes earlier receipt",
          blocked("trial-stop", "--task stale_req --impact 仅本地") and stop_trial()["trial_state"]["status"] == "stopped")
    edit("cancel")

    prepare()
    complete()
    t = edit("trial", authorization())["trial_state"]
    execution("interrupted_run", "trial-run")
    past = "turn-" + str(int((state.now() - 1) * 1000))
    edit("revoke-trial", confirm)
    execution("false_unused", "trial-unused", impact="仅本地")
    check("interrupted run cannot be written off as unused",
          blocked("trial-unused", "--task false_unused --impact 仅本地")
          and blocked("trial-run", "--task interrupted_run"))
    execution("late_stop", "trial-stop", impact="仅本地", rollback=t["rollback"], run_epoch=1,
              run_turn=past, run_id="result-" + past)
    recovered = edit("trial-stop", "--task late_stop --run-task interrupted_run --impact 仅本地")
    check("interrupted registration can only recover to stopped", recovered["trial_state"]["status"] == "stopped"
          and recovered["trial_state"]["run"]["turn_id"] == past)
    edit("cancel")

    prepare()
    spec = open_review()
    independent("first_no", spec)
    edit("retest", "--task first_no")
    compare("first_no", False)
    tick()
    independent("second_yes", spec)
    check("N29 valid negative before compare survives replacement attempt", blocked("retest", "--task second_yes")
          and edit("show")["veto"]["task"] == "first_no" and not edit("show").get("verdict"))
    compare("second_yes")
    supplement("other_pass")
    supplement("other_fail", verdict="fail")
    check("N29 no reordered compare, formal pass, late fail or trial", blocked("compare", "--task second_yes")
          and blocked("review", cross + " --task other_pass")
          and blocked("review", cross.replace("pass", "fail") + " --task other_fail")
          and blocked("trial", authorization()))
    rejected = edit("compare", "--task first_no")
    check("N29 explicit disposition required after fail", rejected["status"] == "rework" and blocked("submit")
          and blocked("rework", confirm.replace("neal", "ai")))
    disposed = edit("rework", confirm)
    check("N29 disposition cannot release old product", disposed["disposition"]["veto"]["task"] == "first_no"
          and blocked("handoff", handoff) and blocked("submit"))
    original_artifact, old_conclusion = artifact, conclusion
    artifact = "fade9876"
    conclusion = artifact + " 返工结论"
    edit("handoff", handoff.replace(original_artifact, artifact))
    edit("submit")
    edit("handoff", handoff.replace(original_artifact, artifact))
    worker("newauthor", "newauthor")
    note = json.dumps(dict(commit=artifact))
    turn("newauthor", "返工", note, tool=False)
    log("newauthor", note, done=True)
    supplement("review_new")
    check("N29 new artifact requires fresh independent review", blocked("review", cross + " --task other_pass " + blind)
          and edit("review", cross + " --task review_new --owner ds --author-task newauthor")["review_scope"]["artifact"] == artifact)
    edit("cancel")
    artifact, conclusion = original_artifact, old_conclusion

    prepare()
    complete()
    supplement("direct_negative", verdict="fail")
    supplement("after_negative")
    check("mislabelling a submitted formal negative freezes qualification",
          blocked("review", cross + " --task direct_negative") and edit("show")["veto"]["task"] == "direct_negative"
          and blocked("review", cross + " --task after_negative") and blocked("trial", authorization()))
    check("actual negative may still be registered by the assigned reviewer",
          edit("review", cross.replace("pass", "fail") + " --task direct_negative")["status"] == "rework")
    with state.Store(world, owner) as s:
        s.update(s.get(oid), "pre_veto_fixture", veto=None)
    check("legacy formal fail restored before ordinary resubmission", blocked("submit")
          and edit("show")["veto"]["task"] == "direct_negative")
    edit("cancel")

    for verdict in ("fail", "pass"):
        prepare()
        complete()
        t = edit("trial", authorization())["trial_state"]
        name = "tracked_" + verdict
        worker(name, name, provider="antigravity", model="gemini-4-carbon-high")
        edit("track", "--task " + name)
        execution("before_" + name, "trial-run")
        note = json.dumps(dict(artifact=artifact, verdict=verdict, reason="复现实测成功"))
        turn(name, edit("show")["formal_packet"], note, tool=False, provider="antigravity", model="gemini-4-carbon-high")
        log(name, note, done=True)
        if verdict == "fail":
            check("N191 freeze before follow-up and without formal signatures",
                  blocked("trial-run", "--task before_" + name) and not edit("show").get("verdict")
                  and edit("show")["veto"]["task"] == name)
        check("N192 awaiting review freezes qualification " + verdict, refused(follow)
              and edit("show")["tracking"]["stage"] == "awaiting_review"
              and edit("show")["trial_state"]["status"] == "stop_required"
              and blocked("trial-run", "--task before_" + name) and blocked("trial", authorization()))
        result = edit("review", cross.replace("pass", verdict) + " --task " + name)
        check("N192 original reviewer can register " + verdict, result["verdict"] == verdict
              and result["status"] == ("decide" if verdict == "pass" else "rework") and blocked("deliver", confirm))
        execution("after_" + name, "trial-stop", impact="仅本地", rollback=t["rollback"], run_epoch=1,
                  run_turn="invalid", run_id="invalid")
        check("late formal registration cannot discharge an unrecorded run " + verdict,
              blocked("trial-stop", "--task after_" + name + " --run-task before_" + name + " --impact 仅本地"))
        with q.sqlite3.connect(q.oa.DB) as c:
            prior_turn = c.execute("SELECT item_id FROM journal_items WHERE session_id=? AND kind='turn'",
                                   ("before_" + name,)).fetchone()[0]
        execution("recover_" + name, "trial-stop", impact="仅本地", rollback=t["rollback"],
                  run_epoch=1, run_turn=prior_turn, run_id="result-" + prior_turn)
        edit("trial-stop", "--task recover_" + name + " --run-task before_" + name + " --impact 仅本地")
        if verdict == "fail":
            check("N192 stop does not erase veto", blocked("submit") and edit("show")["veto"]["task"] == name)
        edit("cancel")

    def mark_receipt(op, status):
        with q.sqlite3.connect(q.oa.DB) as c:
            c.execute("DELETE FROM agent_session_command_receipts WHERE operation_id=?", (op,))
            if status:
                c.execute("INSERT INTO agent_session_command_receipts VALUES (?,'agentSession.send',?)", (op, status))

    for pending in ("pending", "accepted", "mystery", None):
        prepare()
        complete()
        quotas(usage=usage_ok)
        op = edit("show")["same"]["op"]
        def rpc(*args, **kwargs):
            mark_receipt(op, pending)
            if pending == "pending":
                raise q.oa.subprocess.TimeoutExpired("mock", 60)
            return Mock(returncode=0, stdout="bad-json" if pending == "accepted" else "{}", stderr="")
        with patch.object(q.oa, "say", adapter), patch.object(q.oa.subprocess, "run", side_effect=rpc) as sends:
            check("N179-180 ambiguous reply locks intent " + str(pending),
                  refused(follow) and edit("show")["follow_up"]["op"] == "intent")
            recorded = edit("show")["rev"]
            query = edit("wake-status", "--op " + op)
            check("read-only reconciliation " + str(pending), query["local"] == "intent" and query["attempt"] == 1
                  and query["platform"] == (pending if pending in ("accepted", "pending") else "unknown")
                  and edit("show")["rev"] == recorded and blocked("wake-status", "--op foreign"))
            tick(10 if pending == "accepted" else 61)
            if pending != "accepted":
                check("N179 unknown never retries after timeout " + str(pending), refused(follow) and sends.call_count == 1)
                tick(601)
                quotas(30)
                check("N179 unknown prevents alternate and reminder " + str(pending), refused(follow) and sends.call_count == 1)
                mark_receipt(op, "accepted")
            follow()
            follow()
            check("N180 accepted after lost RPC no resend " + str(pending), sends.call_count == 1
                  and json.loads(sends.call_args.args[0][-1])["envelope"]["clientOperationId"] == op
                  and edit("show")["follow_up"]["op"] == "done"
                  and edit("show")["tracking"]["stage"] == "delivered")
        edit("cancel")

    prepare()
    complete()
    quotas(usage=usage_ok)
    op = edit("show")["same"]["op"]
    q.oa.say.reset_mock()
    q.oa.say.return_value = None
    check("first ambiguous attempt", refused(follow))
    mark_receipt(op, "refused")
    check("definite refusal permits second attempt on stable op", refused(follow) and q.oa.say.call_count == 2
          and all(call.args[2] == op for call in q.oa.say.call_args_list) and edit("wake-status", "--op " + op)["attempt"] == 2)
    tick(601)
    check("old refusal cannot unlock next unknown attempt", refused(follow) and q.oa.say.call_count == 2
          and edit("show")["follow_up"]["op"] == "intent")
    mark_receipt(op, "accepted")
    follow()
    edit("cancel")

    prepare()
    complete()
    quotas(usage=usage_ok)
    op = edit("show")["same"]["op"]
    q.oa.say.reset_mock()
    q.oa.say.return_value = True
    q.oa.say.side_effect = OSError("synthetic interruption")
    check("interrupted RPC blocks", refused(follow))
    q.oa.say.side_effect = None
    tick(700)
    check("interruption leaves durable attempt and no retry", refused(follow) and q.oa.say.call_count == 1
          and edit("wake-status", "--op " + op)["attempt"] == 1)
    edit("cancel")
    check("post-cancel status query never sends", edit("wake-status", "--op " + op)["local"] == "intent"
          and q.oa.say.call_count == 1)

    for body, expected in [({"ok": True, "result": {"ok": True}}, True),
                           ({"ok": True, "result": {"ok": False, "refusal": {"kind": "rejected"}}}, False),
                           ({"ok": True, "result": {"ok": True, "status": "pending"}}, None),
                           ({"ok": True, "result": {"ok": False}}, None),
                           ({"ok": True, "result": {"ok": "yes"}}, None), ([], None)]:
        with patch.object(q.oa.subprocess, "run", return_value=Mock(returncode=0, stdout=json.dumps(body))) as sends:
            check("RPC semantics " + str(body), adapter("home", "synthetic", op, expected=8, still_valid=lambda: True)
                  is expected and sends.call_count == 1)

    prepare()
    complete()
    quotas(usage=usage_ok)
    q.oa.say.reset_mock()
    follow()
    session("home", "claude", "claude-fable-5-2", outcome="failure")
    check("N145 one failure reminder", refused(follow) and q.oa.say.call_count == 2)
    session("home", "claude", "claude-fable-5-2")
    check("N146 unrelated success cannot clear failure", refused(follow) and q.oa.say.call_count == 2
          and edit("show")["tracking"]["stage"] == "blocked")
    edit("cancel")

    prepare()
    complete()
    quotas(usage=usage_ok)
    q.oa.say.reset_mock()
    follow()
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("""UPDATE agent_session_records SET record_json=json_set(record_json,'$.lease.runtimeFence',9)
                     WHERE session_id='home'""")
    check("N147 coordinator fence drift blocks", refused(follow) and q.oa.say.call_count == 1)
    session("home", "claude", "claude-fable-5-2")
    edit("cancel")

    prepare()
    complete()
    q.oa.say.reset_mock()
    worker("overlap2", "overlap2", workspace=edit("show")["same"]["reader"]["workspace"],
           provider="antigravity", model="gemini-4-carbon-high")
    check("N167 track rejects reader workspace", blocked("track", "--task overlap2"))
    worker("stalled", "stalled", provider="antigravity", model="gemini-4-carbon-high")
    edit("track", "--task stalled")
    tick(601)
    check("N148 stalled tracked task gets one check only", refused(follow) and refused(follow)
          and q.oa.say.call_count == 1 and "仅核实" in q.oa.say.call_args.args[1]
          and edit("show")["tracking"]["stage"] == "blocked")
    edit("cancel")

    prepare()
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("UPDATE journal_items SET epoch=2 WHERE session_id='gemini' AND kind='status'")
        c.execute("""INSERT INTO journal_items SELECT session_id,2,item_id,turn_item_id,opener_item_id,kind,1,
            turn_completed_at,ordinal,payload_json,message_role,lifecycle_state FROM journal_items
            WHERE session_id='gemini' AND kind='turn'""")
    check("N195-196 same millisecond hidden turn is not exhaustion", blocked("blind", blind))
    quotas()
    with q.sqlite3.connect(q.oa.DB) as c:
        c.execute("UPDATE journal_items SET opener_item_id=NULL WHERE session_id='gemini' AND kind='turn'")
    check("quota failure without original request remains unusable", blocked("blind", blind))
    quotas()
    check("N195-196 exact visible epoch accepted", edit("blind", blind)["same"]["stage"] == "blind")
    with state.Store(world, owner) as s:
        s.update(s.get(oid), "fixture", same={})
    check("N183 damaged empty same is not a legacy order", refused(follow)
          and edit("show")["tracking"]["stage"] == "blocked" and blocked("review", cross))
    edit("cancel")

    # ADV-1. A confirmed stop cannot discard the journal's comparison, even after a later turn.
    for decision in ("fail", "pass"):
        prepare()
        spec = open_review()
        first, second = "reader1_" + decision, "reader2_" + decision
        independent(first, spec)
        edit("retest", "--task " + first)
        turn(first, conclusion, json.dumps(dict(comparison="独立复现", verdict=decision)), tool=False)
        compared_at = "turn-" + str(int((state.now() - 1) * 1000))
        turn(first, "其他输入", json.dumps(dict(note="收尾")), tool=False)
        confirmed_stop(first)
        independent(second, spec)
        check("ADV-1 stopped reader with unregistered " + decision + " cannot be replaced",
              blocked("retest", "--task " + second) and edit("show")["same"]["reader"]["task"] == first)
        if decision == "fail":
            compare(second)
            supplement("bypass_reader")
            shown = edit("show")
            check("ADV-1 veto is from original turn and blocks second pass, trial and formal pass",
                  shown["veto"]["task"] == first and shown["veto"]["turn_id"] == compared_at
                  and not shown.get("verdict") and blocked("compare", "--task " + second)
                  and blocked("trial", authorization()) and blocked("trial-run", "--task runB")
                  and blocked("review", cross + " --task bypass_reader") and edit("show")["status"] == "review")
        else:
            check("ADV-1 same-model pass never signs formal review",
                  not edit("show").get("veto") and not edit("show").get("verdict") and blocked("trial", authorization()))
        edit("cancel")

    prepare()
    spec = open_review()
    independent("changed_vote", spec)
    edit("retest", "--task changed_vote")
    turn("changed_vote", conclusion, json.dumps(dict(comparison="独立复现", verdict="fail")), tool=False)
    compare("changed_vote")
    check("ADV-1 newer pass cannot replace an earlier valid failure on the same session",
          blocked("compare", "--task changed_vote") and edit("show")["veto"]["task"] == "changed_vote")
    edit("cancel")

    prepare()
    reader = complete()["same"]["reader"]["task"]
    edit("trial", authorization())
    execution("run_after_compare", "trial-run")
    turn(reader, conclusion, json.dumps(dict(comparison="补充反例", verdict="fail")), tool=False)
    check("ADV-1 late same-model fail after compare cannot start trial",
          blocked("trial-run", "--task run_after_compare") and edit("show")["veto"]["task"] == reader
          and edit("show")["trial_state"]["status"] == "stop_required")
    edit("cancel")

    prepare()
    spec = open_review()
    independent("unrelated", spec)
    edit("retest", "--task unrelated")
    turn("unrelated", "无关输入", json.dumps(dict(comparison="其他单", verdict="fail")), tool=False)
    confirmed_stop("unrelated")
    independent("retry_unrelated", spec)
    check("ADV-1 unrelated turn is not a comparison to this author's conclusion",
          edit("retest", "--task retry_unrelated")["same"]["reader"]["task"] == "retry_unrelated")
    edit("cancel")

    # ADV-2a. No work show or tick between the terminal output and the trial-run request.
    for decision in ("fail", "pass"):
        prepare()
        complete()
        edit("trial", authorization())
        name = "journal_" + decision
        packet = track_reviewer(name)
        execution("run_" + name, "trial-run")
        note = formal_turn(name, packet, decision)
        check("ADV-2a journal " + decision + " stops trial-run before branch done",
              blocked("trial-run", "--task run_" + name) and edit("show")["trial_state"]["status"] == "stop_required")
        held = edit("show")
        check("ADV-2a hold is durable without signing " + decision,
              held["status"] == "review" and not held.get("verdict") and not held.get("cross")
              and (held["veto"]["task"] == name if decision == "fail" else held["pending_formal"] == name))
        log(name, note, done=True)
        result = edit("review", cross.replace("pass", decision) + " --task " + name)
        check("ADV-2a original reviewer still registers " + decision + " with cleanup outstanding",
              result["verdict"] == decision and "pending_formal" not in result
              and result["trial_state"]["status"] == "stop_required" and blocked("deliver", confirm))
        edit("cancel")

    # ADV-2b. Stop before any observer sees the completed output. Check historical multi-turn evidence.
    for decision in ("fail", "pass"):
        prepare()
        complete()
        name, replacement = "f1_" + decision, "f2_" + decision
        packet = track_reviewer(name)
        turn(name, packet, json.dumps(dict(artifact=artifact, finding="初步复测")), tool=False, **agy)
        formal_turn(name, "完成审查", decision)
        turn(name, "其他输入", json.dumps(dict(note="其他任务")), tool=False, **agy)
        confirmed_stop(name)
        worker(replacement, replacement, **agy)
        check("ADV-2b stopped formal " + decision + " cannot be replaced before registration",
              blocked("track", "--task " + replacement) and edit("show")["tracking"]["task"] == name)
        formal_turn(replacement, packet, "pass", done=True)
        held = edit("show")
        quotas()
        check("ADV-2b original " + decision + " blocks new qualification and second formal pass",
              (held["veto"]["task"] == name if decision == "fail" else held["pending_formal"] == name)
              and blocked("trial", authorization()) and blocked("review", cross + " --task " + replacement)
              and edit("show")["status"] == "review" and not edit("show").get("verdict"))
        edit("cancel")

    prepare()
    complete()
    edit("trial", authorization())
    execution("live_run", "trial-run")
    edit("trial-run", "--task live_run")
    packet = track_reviewer("late_veto")
    formal_turn("late_veto", packet, "fail")
    formal_turn("late_veto", "改口", "pass", done=True)
    check("ADV-2 prior journal veto stops a running trial despite subsequent pass",
          blocked("review", cross + " --task late_veto") and edit("show")["veto"]["task"] == "late_veto"
          and edit("show")["trial_state"]["status"] == "stop_required")
    stop_trial()
    edit("cancel")

    prepare()
    complete()
    packet = track_reviewer("no_result")
    turn("no_result", packet, json.dumps(dict(artifact=artifact, finding="未得结论")), tool=False, **agy)
    confirmed_stop("no_result")
    formal_turn("after_stop", track_reviewer("after_stop"), "pass", done=True)
    check("ADV-2 confirmed stop with no verdict permits a genuine replacement",
          edit("review", cross + " --task after_stop")["status"] == "decide")
    edit("cancel")

    for fault in ("foreign_order", "hidden", "incomplete", "wrong_dispatch"):
        prepare()
        complete()
        packet = track_reviewer(fault)
        formal_turn(fault, packet.replace(oid, "other") if fault == "foreign_order" else packet, "fail")
        with q.sqlite3.connect(q.oa.DB) as c:
            if fault == "hidden":
                c.execute("UPDATE journal_items SET hidden=1 WHERE session_id=? AND kind='turn'", (fault,))
            elif fault == "incomplete":
                c.execute("UPDATE journal_items SET lifecycle_state='running' WHERE session_id=? AND kind='turn'", (fault,))
            elif fault == "wrong_dispatch":
                c.execute("""UPDATE journal_items SET payload_json=json_set(payload_json,'$.body.execution.dispatchId','other')
                             WHERE session_id=? AND kind='turn'""", (fault,))
        shown = edit("show")
        check("ADV-2 only matching completed evidence is a veto " + fault, not shown.get("veto")
              and bool(shown.get("unresolved_review")) == (fault == "wrong_dispatch"))
        if fault == "wrong_dispatch":
            confirmed_stop(fault)
            worker("blocked_replacement", "blocked_replacement", **agy)
            check("ADV-2 uncertain identity prevents replacement", blocked("track", "--task blocked_replacement"))
        edit("cancel")

    replace = cited_order()
    formal_turn("prior_no", track_reviewer("prior_no"), "fail")
    confirmed_stop("prior_no")
    upgraded = run(replace)[0]
    edit("handoff", handoff)
    quotas()
    check("ADV-2/3 supersede must preserve an unregistered veto from the previous revision",
          upgraded["input_rev"] == 2 and upgraded["veto"]["task"] == "prior_no"
          and upgraded["veto"]["scope"]["input_rev"] == 1 and blocked("blind", blind))
    edit("cancel")

    # ADV-3. Exercise review and invalidation separately, then use a fresh V2 decision and drill.
    for register in (True, False):
        replace = cited_order()
        name = "v1_" + str(register)
        formal_turn(name, track_reviewer(name), "pass", done=True)
        quotas()
        check("ADV-3 V1 pass held until formal registration " + name,
              edit("show")["pending_formal"] == name and blocked("trial", authorization()))
        if register:
            passed = edit("review", cross + " --task " + name)
            check("ADV-3 registration clears V1 hold", passed["status"] == "decide" and "pending_formal" not in passed)
        upgraded = run(replace)[0]
        check("ADV-3 supersede discards V1 pending and tracking " + name, upgraded["input_rev"] == 2
              and not any(k in upgraded for k in ("pending_formal", "tracking", "verdict", "cross")))
        quotas()
        edit("handoff", handoff)
        reader = "new_" + name
        independent(reader, open_review())
        edit("retest", "--task " + reader)
        compare(reader)
        edit("compare", "--task " + reader)
        check("ADV-3 V1 decision cannot qualify V2 " + name, blocked("trial", authorization()))
        new = edit("trial", authorization(f"{oid}@2 {artifact}"))["trial_state"]
        task = execution("run_" + reader, "trial-run")
        check("ADV-3 fresh V2 qualifies and runs " + name,
              new["scope"]["input_rev"] == 2 and new["status"] == "eligible"
              and edit("trial-run", "--task " + task)["trial_state"]["status"] == "running")
        stop_trial()
        edit("cancel")
finish()
