#!/usr/bin/python3
"""Formal cross-family review against records shaped like the ones Orca really writes (checked 2026-12-31).

test_partner_single_review.py feeds the checks an idealised layout: an `execution` block on every turn, integer
epochs, short workspace names, the packet as the whole first message. Orca writes none of that. Here every row has
the real layout for all three families:

  turn        no execution block; epoch is a UUID string; the opening message has no turn_item_id and the turn names
              it (Claude by the provider's id, resolved through journal_item_aliases)
  model       Claude: the turn's own usage report (the session's options hold the requested model, which differs);
              Codex: the turn reports "unknown", Orca's admitted runtime model sits on the dispatch;
              Antigravity: the model in the provider handle that ran the turn
  pool        accountHome on the session, its launch and the turn; no profileId anywhere
  workspace   <repository id>::<absolute path>
  first input Orca's dispatch preamble, then the task text
  result      a longer reply that ends with the JSON on a line of its own

Every refusal below differs from an accepted review in one fault only, and each order ends with a review that passes,
so a refusal is the fault and not a broken fixture. Nothing here loosens a rule: the packet is still the whole task
text, the session still starts with it, families and workspaces still differ, a negative result still freezes.
"""
import itertools
import json
import os
import uuid
from pathlib import Path
from unittest.mock import patch

from partner_work_test import check, finish, refuses, run, state, tmp
from partnerlib import branch, review

root = Path(tmp.name)
base = root.resolve() / "worktrees"
os.environ["HOME"] = str(root)
with patch.dict(os.environ, PARTNER_STATE="", PARTNER_FAKE="", PARTNER_NOW=""):
    q = review.runtime()
q.RUNS, q.oa.DB = root / "runs", root / "sessions"
with q.sqlite3.connect(q.RUNS) as c:
    c.executescript("""CREATE TABLE runs(id TEXT PRIMARY KEY, coordinator_orca_session_id TEXT);
    CREATE TABLE tasks(id TEXT PRIMARY KEY, run_id TEXT, spec TEXT);
    CREATE TABLE dispatch_contexts(id TEXT PRIMARY KEY, run_id TEXT, task_id TEXT, assignee_orca_session_id TEXT);
    CREATE TABLE worker_dispatches(dispatch_id TEXT PRIMARY KEY, worktree_id TEXT, start_options TEXT);""")
with q.sqlite3.connect(q.oa.DB) as c:
    c.executescript("""CREATE TABLE agent_session_records(session_id TEXT PRIMARY KEY, record_json TEXT);
    CREATE TABLE agent_session_command_receipts(operation_id, method, status);
    CREATE TABLE journal_items(session_id TEXT, epoch TEXT, item_id TEXT, ordinal INTEGER, hidden INTEGER,
        turn_item_id TEXT, kind TEXT, message_role TEXT, opener_item_id TEXT, lifecycle_state TEXT,
        turn_completed_at REAL, payload_json TEXT, launch_account_json TEXT);
    CREATE TABLE journal_item_aliases(session_id TEXT, epoch TEXT, provider_item_id TEXT, item_id TEXT);""")

world, owner = "company", "ds"
artifact = "defcd5131079f33e90a3d9d45e784f344f0b57d0"
HOME = "45c0ee45-9aeb-4dab-97c0-91aae943e2a4"
REPO = "c9a8e138-f06c-4325-9181-e1e41c154ff7"
FAMILIES = {"claude": ("claude", "CLAUDE_CONFIG_DIR", ".claude", "claude-opus-5-6"),
            "codex": ("codex", "CODEX_HOME", ".codex", "gpt-6.3-astra"),
            "agy": ("antigravity", "GEMINI_HOME", ".gemini", "gemini-4-carbon-high")}
handoff = f"--commit {artifact} --done 已实现 --todo 待审 --next 交审 --external 无"
confirm = "--confirmed-by neal --quote 合成确认"
W = {}
names = itertools.count(1)


def tick(seconds=1):
    os.environ["PARTNER_NOW"] = str(state.now() + seconds)
    return int(state.now() * 1000)


def sql(path, statement, *args):
    with q.sqlite3.connect(path) as c:
        return c.execute(statement, args).fetchall()


def place(name, repo=REPO):
    return f"{repo}::{base}/{name}"


def save(w):
    sql(q.oa.DB, "INSERT OR REPLACE INTO agent_session_records VALUES (?,?)", w["sid"], json.dumps(w["rec"]))


def worker(task, family, spec, *, workspace=None, recorded=None, model=None, options="usual", pool=None, route=None,
           auth="agy-login", runtime="admitted", stored=None, sid=None, plan=True):
    """One dispatch as Orca records it: task, dispatch, worktree and start options, and the session it runs in.
    sid: dispatch into that existing session instead (Orca does this for follow-up work)."""
    provider, var, folder, usual = FAMILIES[family]
    model, dispatch, workspace = model or usual, "ctx_" + task, workspace or place(task)
    if plan:
        branch.plan(world, owner, task, owner, "真实结构检查", workspace, dispatch)
    home = dict(variable=var, path=pool or str(root / folder))
    launched = dict(fence=2, accountHome=home, route=route or ("unknown" if family == "agy" else "system"))
    start = dict(agent=provider, launch=dict(requested=dict(agent=provider, model=None, effort=None),
                                             effective=dict(agent=provider, model=model, effort="high")))
    if family == "agy":
        launched["accountId"] = "auth:oauth-personal"
        handle = dict(transport="acp", agent="antigravity", nativeId=str(uuid.uuid4()),
                      resumeCursor=json.dumps(dict(v=1, auth=auth, model=model, mcp=[])))
        usual_options = dict(model=model.rsplit("-", 1)[0], effort=model.rsplit("-", 1)[1])
    else:
        handle = dict(provider=provider, threadId=str(uuid.uuid4()))
        # Claude's session options hold what was asked for. The turn reports what ran (they differ on real rows).
        usual_options = dict(model="claude-fable-5-2" if family == "claude" else model, effort="xhigh")
        if runtime:
            start["runtime"] = dict(source=runtime, model=model, effort="xhigh")
    sql(q.RUNS, "INSERT INTO tasks VALUES (?,'run',?)", task, spec if stored is None else stored)
    if sid:
        old = next(w for w in W.values() if w["sid"] == sid)
        w = W[task] = dict(old, task=task, dispatch=dispatch)
    else:
        sid = str(uuid.uuid4())
        rec = dict(schemaVersion=2, sessionId=sid, provider=provider, accountHome=home, permissionMode="full-access",
                   location=dict(executionHostId="local", wslDistro=None, workspaceId=recorded or workspace,
                                 workspaceKind="git-worktree"),
                   options=usual_options if options == "usual" else options, lease=dict(runtimeFence=2),
                   launchedAccount=launched, providerHandleChain=[dict(
                       linkId="link-2", handle=handle, origin="created", mintedAtFence=2, observedAt=tick())])
        w = W[task] = dict(task=task, sid=sid, family=family, provider=provider, model=model, dispatch=dispatch,
                           epoch=str(uuid.uuid4()), rec=rec, account=launched, ordinal=itertools.count(1))
        save(w)
    sql(q.RUNS, "INSERT INTO dispatch_contexts VALUES (?,'run',?,?)", dispatch, task, sid)
    sql(q.RUNS, "INSERT INTO worker_dispatches VALUES (?,?,?)", dispatch, workspace, json.dumps(start))
    return w


def brief(task, spec, *, home=HOME, sid=None, named=None):
    """The first message of a dispatch as Orca composes it (its long middle part cut short)."""
    w = W[task]
    sid, named = sid or w["sid"], named or task
    return (review.PREAMBLE + f"Your coordinator's Orca session ID is: orca_session_id:{home}\n"
            f"Your task ID is: {named}\nYour Orca session ID is: orca_session_id:{sid}\n"
            f"Configured model={w['model']} effort=high. If asked, quote these settings without guessing.\n\n"
            "The coordinator cannot see this chat. Reach it with the `orca-ide orchestration` commands\nbelow.\n\n"
            "=== CLI COMMANDS ===\n\n```sh\n"
            f"  orca-ide orchestration send --from orca_session_id:{sid} --type worker_done --subject '<short status>'"
            f" --body '<3-sentence summary>' --task-id {named} --dispatch-id ctx_{named} --outcome succeeded\n```\n\n"
            "=== SUB-DISPATCH ===\nNesting is capped; your helpers may not be able to start helpers of their own.\n"
            + review.TASK_MARK + spec)


def turn(task, message, replies, *, sent="task", outcome="success", usage=None, account=None, hidden=0,
         settled=True):
    """One turn as Orca journals it: the opening message (no turn_item_id), the turn that names it, the replies."""
    w = W[task]
    sid, epoch, provider, family = w["sid"], w["epoch"], w["provider"], w["family"]
    start = tick()
    native = str(uuid.uuid4())
    uid, tid = f"orca:{start}-{uuid.uuid4().hex}", f"legacy:{provider}:{sid}:turn-lifecycle%3A{native}"
    tag = {"task": dict(message="task", runId="run", taskId=task, dispatchId=w["dispatch"]),
           "mail": dict(message="mail-notice", mailbox="dispatch:" + w["dispatch"], dispatchId=w["dispatch"]),
           "typed": None}[sent]
    sender = dict(kind="agent", senders=[dict(name="DigitalSurgery", agent="claude", bot=True)], orchestration=tag)
    body = dict(kind="message", role="user", blocks=[dict(type="text", text=message)])
    if tag:
        body["from"] = sender
    rows = [(next(w["ordinal"]), uid, None, "message", "user", None, None,
             dict(itemId=uid, observedAt=start + 50, body=body, turnScope=dict(kind="thread")), None)]
    named = uid
    if family == "claude":
        named = f"claude:{native}:{uuid.uuid4()}"
        sql(q.oa.DB, "INSERT INTO journal_item_aliases VALUES (?,?,?,?)", sid, epoch, named, uid)
    usage = usage or dict(used={"claude": dict(kind="report", model=w["model"], usedTokens=30101),
                                "codex": dict(kind="report", model="unknown", usedTokens=216957),
                                "agy": dict(kind="estimate", usage=dict(inputTokens=98251))}[family])
    position = next(w["ordinal"])
    said = [(next(w["ordinal"]), f"{provider}:{uuid.uuid4()}", tid, "message", "assistant", None, None,
             dict(observedAt=start + 200 + 10 * n, body=dict(kind="message", role="assistant",
                                                             blocks=[dict(type="text", text=text)])), None)
            for n, text in enumerate(replies)]
    end = tick()
    rows.append((position, tid, None, "turn", None, "completed", float(end), dict(itemId=tid, body=dict(
        kind="turn", contextUsage=usage, turnId=native, state="completed", outcome=outcome, userItemId=named,
        startedAt=start + 60, requestedAt=start, completedAt=end)), json.dumps(account or w["account"])))
    with q.sqlite3.connect(q.oa.DB) as c:
        c.executemany("INSERT INTO journal_items VALUES (?,?,?,?,?,?,?,?,NULL,?,?,?,?)", [
            (sid, epoch, item, ordinal, hidden if kind == "turn" else 0, of, kind, role, life, done, json.dumps(data),
             acct) for ordinal, item, of, kind, role, life, done, data, acct in rows + said])
    w["rec"]["lastTurn"] = dict(state="settled" if settled else "running", at=end, outcome=outcome)
    save(w)
    tick()
    return tid


def log(task, note, done=True):
    with state.Store(world, owner) as s:
        return branch.update(s, branch.row(s, task), "done" if done else "progress", 1, note, "ctx_" + task)


def edit(cmd, args=""):
    return run(f"work {cmd} {oid} {args}")


def blocked(cmd, args=""):
    return refuses(f"work {cmd} {oid} {args}")


def refused(args, why):
    """work review is refused, and for this reason (part of the message Neal would see)."""
    try:
        edit("review", args)
    except state.Refused as exc:
        if why not in str(exc):
            print("     refused for another reason:", exc)
        return why in str(exc)
    return False


def result(verdict, reason="复现实测成功", commit=None):
    return json.dumps(dict(artifact=commit or artifact, reason=reason, verdict=verdict), ensure_ascii=False,
                      separators=(",", ":"))


def closing(line):
    return f"独立审查完成，已提交审查报告。\n\n全程只读，未运行数据库和后端用例。\n\n{line}"


def reviewer(family, verdict="pass", *, spec=None, reply=None, note=None, done=True, opening=None, sent="task",
             task=None, first_reply="我先核对提交和基线。", **options):
    """A fresh review session: dispatched with this version's packet as the whole task text, ends on its result."""
    task = task or f"task_{family}{next(names)}"
    packet = edit("show")["formal_packet"]
    at_turn = {k: options.pop(k) for k in ("usage", "account", "hidden", "settled", "outcome") if k in options}
    worker(task, family, packet if spec is None else spec, **options)
    line = result(verdict)
    text = opening(task) if callable(opening) else opening or brief(task, packet if spec is None else spec)
    turn(task, text, [first_reply, reply or closing(line)], sent=sent, **at_turn)
    if done:
        log(task, note or line)
    return task


def prepare(executor="claude", lead="codex", flags="--risk low --require-cross"):
    global oid
    tick()
    oid = run("work new --title 真实结构样本 --goal 需求 --accept 反例可复现")["id"]
    edit("clarify", confirm + " " + flags)
    edit("start", f"--executor {executor} --reviewer {lead}")
    edit("handoff", handoff)
    edit("submit")
    edit("handoff", handoff)
    tick()
    return oid


def register(task, by="codex", verdict="pass", second=None, writer="author"):
    return (f"--by {by} --verdict {verdict} --reason 复现实测成功 --owner ds --author-task {writer} --task {task}"
            + (f" --second-task {second}" if second else ""))


def author(task, family, conclusion=None, note=None, **options):
    """The author's own dispatch. Its last reply holds the full commit and is what the branch records."""
    conclusion = conclusion or f"已完成，提交 {artifact}，自测和全量测试均通过。"
    worker(task, family, "实现需求", **options)
    turn(task, brief(task, "实现需求"), ["开始实现。", conclusion])
    log(task, note or conclusion)


sql(q.RUNS, "INSERT INTO runs VALUES ('run',?)", HOME)
sql(q.oa.DB, "INSERT INTO agent_session_records VALUES (?,?)", HOME, json.dumps(dict(
    sessionId=HOME, provider="claude", location=dict(executionHostId="local", wslDistro=None),
    launchDirectory=str(root / ".orca/bots/digitalsurgery"), lease=dict(runtimeFence=8),
    lastTurn=dict(state="settled", outcome="success", at=int(state.now() * 1000)))))
author("author", "claude")
author("author_codex", "codex")

with patch.object(review, "runtime", return_value=q):
    # --- the three families, as Orca really records them
    prepare(flags="--risk high --require-cross --cross-quote 要两家")
    lead, other = reviewer("codex"), reviewer("agy")
    check("real layout: high risk needs the second family too", blocked("review", register(lead)))
    passed = edit("review", register(lead, second=other))
    cross = passed["cross"]
    check("real layout: Claude author, Codex and Antigravity reviewers pass to the owner",
          passed["status"] == "decide" and passed["reviewed_by"] == "codex"
          and cross["reviewer"]["model"] == "gpt-6.3-astra" and cross["reviewer"]["vendor"] == "codex"
          and cross["second"]["reviewer"]["model"] == "gemini-4-carbon-high"
          and cross["second"]["reviewer"]["vendor"] == "agy" and cross["author"]["model"] == "claude-opus-5-6"
          and cross["author"]["vendor"] == "claude" and cross["reviewer"]["workspace"] == place(lead)
          and isinstance(cross["epoch"], str) and cross["verdict"] == "pass")
    check("real layout: the registered pass can be delivered", edit("deliver", confirm)["status"] == "delivered")
    edit("cancel")

    prepare("codex", "claude")
    task = reviewer("claude", "fail")
    failed = edit("review", register(task, "claude", "fail", writer="author_codex"))
    check("real layout: Codex author, Claude reviewer; a registered fail goes back for rework",
          failed["status"] == "rework" and failed["veto"]["task"] == task
          and failed["cross"]["reviewer"]["model"] == "claude-opus-5-6"
          and failed["cross"]["author"]["model"] == "gpt-6.3-astra")
    edit("cancel")

    prepare(lead="agy")
    whole = reviewer("agy", model="gemini-4-neon-high", options=None, reply=result("pass"))
    check("real layout: Antigravity without session options, result as the whole reply",
          edit("review", register(whole, "agy"))["cross"]["reviewer"]["model"] == "gemini-4-neon-high")
    edit("cancel")

    # --- R1 model family: what ran, not what was asked for
    MODEL, POOL, PLACE = "实际模型或额度池不符", "不是本机默认额度池", "缺本机任务的实际模型、工作区或派工证据"
    PACKET, APART, TURN = "正式审查需从本版原样任务包开始", "请由原协调对话另开独立工作区和会话", "执行轮次与产物不符"
    VETO, MAIL = "已有本版否决", "──── From: coordinator (handoff) ────\nSubject: 请再确认"
    prepare(lead="agy")
    gemini = dict(fence=2, accountHome=dict(variable="GEMINI_HOME", path=str(root / ".gemini")), route="unknown",
                  accountId="auth:oauth-personal")
    check("R1 Claude behind Antigravity is not Gemini",
          refused(register(reviewer("agy", model="claude-opus-5-6", options=None), "agy"), MODEL))
    check("R1 no provider handle for the launch that ran the turn",
          refused(register(reviewer("agy", account=dict(gemini, fence=4)), "agy"), "缺本轮实际模型"))
    # --- R2 quota pool (Antigravity)
    check("R2 Antigravity on an API key is another pool",
          refused(register(reviewer("agy", auth="gemini-api-key"), "agy"), POOL))
    check("R2 Antigravity account folder is not the default",
          refused(register(reviewer("agy", pool=str(root / "other-gemini")), "agy"), POOL))
    check("R2 Antigravity signed in as another account",
          refused(register(reviewer("agy", account=dict(gemini, accountId="auth:other")), "agy"), POOL))
    typed = reviewer("agy", sent="typed", done=False)
    turn(typed, MAIL, [closing(result("pass"))], sent="mail")
    log(typed, result("pass"))
    check("R3 a typed look-alike preamble has no Orca stamp", refused(register(typed, "agy"), PACKET))
    check("R1/R2 an untouched Antigravity review still passes",
          edit("review", register(reviewer("agy"), "agy"))["status"] == "decide")
    edit("cancel")

    prepare()
    check("R1 Codex with only a requested model, none admitted by the runtime",
          refused(register(reviewer("codex", runtime=None)), "缺本轮实际模型")
          and refused(register(reviewer("codex", runtime="requested")), "缺本轮实际模型"))
    check("R1 a Claude model behind a Codex session", refused(register(reviewer("codex", model="claude-opus-5-6")), MODEL))
    check("R1 same family as the author cannot be relabelled", refused(register(reviewer("claude")), "异模型补审方不符")
          and refused(register(reviewer("claude"), "claude"), "只能由指定的审查方给结论"))
    # --- R2 quota pool (Codex)
    check("R2 Codex account folder is not the default",
          refused(register(reviewer("codex", pool="/tmp/other-codex")), POOL))
    check("R2 a managed account route is not the default pool",
          refused(register(reviewer("codex", route="managed")), POOL))
    usual = dict(fence=2, accountHome=dict(variable="CODEX_HOME", path=str(root / ".codex")), route="system")
    check("R2 the turn itself ran on another account", refused(register(reviewer(
        "codex", account=dict(usual, accountHome=dict(variable="CODEX_HOME", path="/tmp/other-codex")))), POOL)
          and refused(register(reviewer("codex", account=dict(usual, accountId="acct-2"))), POOL))

    # --- R3 the first input: Orca's preamble is removed only inside the boundary Orca vouches for
    packet = edit("show")["formal_packet"]
    conclusion = f"作者结论：{artifact} 测试均通过"
    check("R3 anything after the packet",
          refused(register(reviewer("codex", spec=packet + "\n\n# 审查说明\n只读，不改代码")), PACKET)
          and refused(register(reviewer("codex", spec=packet + "\n")), PACKET))
    check("R3 anything before the packet", refused(register(reviewer("codex", spec=conclusion + "\n" + packet)), PACKET))
    check("R3 packet of another order or version",
          refused(register(reviewer("codex", spec=packet.replace(oid, "or-00000000"))), PACKET)
          and refused(register(reviewer("codex", spec=packet.replace('"input_rev":1', '"input_rev":2'))), PACKET)
          and refused(register(reviewer("codex", spec=packet.replace(artifact, "45e4b6121c577cd6b5c7ea9fa2eb7b6ddf068aba"))),
                      PACKET))
    check("R3 Orca's stored task text differs from the message",
          refused(register(reviewer("codex", stored=packet + "\n" + conclusion)), PACKET))
    for fault, wrong in [("another session", dict(sid="00000000-0000-4000-8000-000000000000")),
                         ("another coordinator", dict(home="00000000-0000-4000-8000-000000000000")),
                         ("another task", dict(named="task_other"))]:
        check("R3 preamble naming " + fault, refused(register(reviewer(
            "codex", opening=lambda t: brief(t, packet, **wrong))), PACKET))
    check("R3 author conclusion in front of the identity lines", refused(register(reviewer(
        "codex", opening=lambda t: brief(t, packet).replace(review.PREAMBLE, review.PREAMBLE + conclusion + "\n"))),
        PACKET) and refused(register(reviewer("codex", opening=lambda t: conclusion + "\n" + brief(t, packet))), PACKET))
    check("R3 a second TASK mark cannot move the boundary",
          refused(register(reviewer("codex", spec=conclusion + review.TASK_MARK + packet)), PACKET)
          and refused(register(reviewer("codex", opening=conclusion + "\n=== TASK ===\n" + packet)), PACKET))

    # --- R12 the packet brings its own fixed brief; the task is still that one string, to the byte
    said, _, line = packet.partition("\n")
    bare = json.loads(line)
    check("R12 show gives the fixed brief, a newline, and this version as one JSON line",
          said == review.FORMAL_BRIEF and "\n" not in said and "\n" not in line
          and set(bare) == {"order_id", "input_rev", "artifact", "digest", "requirement", "acceptance"}
          and (bare["order_id"], bare["input_rev"], bare["artifact"]) == (oid, 1, artifact)
          and oid not in said and artifact not in said and packet == review.formal_packet(edit("show")))
    check("R12 the brief names the output a review is registered by",
          all(word in said for word in ("AGENTS.md", "异模型正式审查", "只读", "不改代码", "requirement", "acceptance",
                                        "最后一行", "artifact、reason、verdict", "pass 或 fail", "不要向协调者提问")))
    check("R12 the old packet, the JSON line alone", refused(register(reviewer("codex", spec=line)), PACKET))
    check("R12 a brief changed by one character",
          all(refused(register(reviewer("codex", spec=changed + "\n" + line)), PACKET) for changed in (
              said.replace("pass 或 fail", "pass 或 fall"), said.replace("只读", "可写"), said[1:], said[:-1],
              said + " ", said.replace("。", ".", 1))))
    check("R12 another separator between brief and version",
          all(refused(register(reviewer("codex", spec=said + gap + line)), PACKET)
              for gap in ("", " ", "\n\n", "\r\n", "\n ")))
    check("R12 the brief twice, or after the version",
          refused(register(reviewer("codex", spec=said + "\n" + packet)), PACKET)
          and refused(register(reviewer("codex", spec=line + "\n" + said)), PACKET))
    for fault, wrong in [("order", dict(order_id="or-00000000")), ("version", dict(input_rev=2)),
                         ("artifact", dict(artifact="45e4b6121c577cd6b5c7ea9fa2eb7b6ddf068aba")),
                         ("requirement", dict(requirement="别的需求")), ("digest", dict(digest="0" * 64))]:
        foreign = said + "\n" + json.dumps(dict(bare, **wrong), ensure_ascii=False, separators=(",", ":"))
        check("R12 brief intact, the JSON is of another " + fault,
              foreign.startswith(review.FORMAL_BRIEF + "\n") and refused(register(reviewer("codex", spec=foreign)), PACKET))
    check("R12 the same JSON with its fields in another order",
          refused(register(reviewer("codex", spec=said + "\n" + json.dumps(
              dict(reversed(list(bare.items()))), ensure_ascii=False, separators=(",", ":")))), PACKET))
    done = edit("review", register(reviewer("codex")))
    check("R12 the new packet as the whole task, result on the last line, registers",
          done["status"] == "decide" and done["cross"]["verdict"] == "pass"
          and done["cross"]["reviewer"]["model"] == "gpt-6.3-astra")
    edit("cancel")
    before = oid
    prepare()
    packet = edit("show")["formal_packet"]
    check("R12 the brief is the same for every order, the JSON is not",
          oid != before and packet.partition("\n")[0] == said and packet.partition("\n")[2] != line)

    # --- R4 workspace: independent, canonical, and the one Orca gave the dispatch
    (base / "real").mkdir(parents=True)
    (base / "link").symlink_to(base / "real")
    for fault, where, why in [("the author's own worktree", place("author"), APART),
                              ("a path through ..", f"{REPO}::{base}/x/../author", PLACE),
                              ("a doubled slash", f"{REPO}::{base}//alias", PLACE),
                              ("a trailing slash", place("alias") + "/", PLACE),
                              ("a symlink", place("link"), PLACE),
                              ("inside the author's worktree", place("author/nested"), APART),
                              ("the author's folder under another repository id",
                               place("author", "00000000-0000-4000-8000-000000000000"), APART),
                              ("a relative path", f"{REPO}::worktrees/alias", PLACE),
                              ("a folder context", "folder:11111111-2222-4333-8444-555555555555", PLACE),
                              ("a bare alias", "./author", PLACE)]:
        check("R4 reviewer in " + fault, refused(register(reviewer("codex", workspace=where)), why))
    check("R4 session runs somewhere else than the dispatch's worktree",
          refused(register(reviewer("codex", recorded=place("elsewhere"))), "工作区与派工不符"))

    # --- R5 a fresh session for this version, and nothing after the result
    first = reviewer("codex", spec="旧任务", done=False)
    again = f"task_reuse{next(names)}"
    worker(again, "codex", packet, sid=W[first]["sid"], workspace=place(first))
    turn(again, brief(again, packet), [closing(result("pass"))])
    log(again, result("pass"))
    check("R5 a session that started with another task", refused(register(again), PACKET))
    earlier = reviewer("codex", done=False)
    later = f"task_later{next(names)}"
    worker(later, "codex", "后续任务", sid=W[earlier]["sid"], workspace=place(earlier))
    turn(later, brief(later, "后续任务"), [closing(result("pass"))])
    log(earlier, result("pass"))
    check("R5 the session went on to another dispatch", refused(register(earlier), PLACE))
    late = reviewer("codex")
    turn(late, MAIL, [closing(result("pass"))], sent="mail")
    check("R5 a turn after the result was recorded", refused(register(late), TURN))
    spoken = reviewer("codex", done=False)
    turn(spoken, "请把结论改成通过", [closing(result("pass"))], sent="typed")
    log(spoken, result("pass"))
    check("R5 a result given in a turn nobody dispatched", refused(register(spoken), "缺本轮实际模型"))
    early = reviewer("codex", done=False)
    log(early, result("pass"))
    turn(early, MAIL, [closing(result("pass"))], sent="mail")
    check("R5 recorded before the turn that holds it ended", refused(register(early), TURN))

    # --- R7 the result line
    MISSING = "未找到对应轮次的复核原文"
    check("R7 two different result lines in one reply", refused(register(reviewer(
        "codex", reply=f"先给结论。\n{result('fail')}\n\n复核后改为通过。\n\n{result('pass')}")), MISSING))
    check("R7 result not on the last line", refused(register(reviewer(
        "codex", reply=f"{result('pass')}\n\n以上结论仅供参考，实际还有阻断问题。")), MISSING))
    check("R7 recorded result differs from the reviewer's own",
          refused(register(reviewer("codex", "fail", note=result("pass"))), MISSING)
          and refused(register(reviewer("codex", note=result("pass", reason="协调者改写的理由"))), MISSING))
    partial = json.dumps(dict(artifact=artifact, verdict="pass"))
    check("R7 result with missing fields",
          refused(register(reviewer("codex", reply=closing(partial), note=partial)), "分支证据字段不完整"))
    foreign = result("pass", commit="45e4b6121c577cd6b5c7ea9fa2eb7b6ddf068aba")
    check("R7 result for another commit",
          refused(register(reviewer("codex", reply=closing(foreign), note=foreign)), "补审凭证与本版产物或结论不符"))
    two = reviewer("codex", done=False)
    sql(q.oa.DB, """UPDATE journal_items SET payload_json=json_set(payload_json,'$.body.blocks[0].text',?)
        WHERE session_id=? AND message_role='assistant' AND ordinal=3""", closing(result("fail")), W[two]["sid"])
    log(two, result("pass"))
    check("R7 an earlier reply of the same turn gave another result", refused(register(two), "本轮有多份审查结论"))

    # --- R8 the record must exist, be finished and be visible
    gone = reviewer("codex")
    sql(q.oa.DB, "DELETE FROM agent_session_records WHERE session_id=?", W[gone]["sid"])
    check("R8 session record gone (worktree deleted before registering)",
          refused(register(gone), "无法核实本机额度或复核记录"))
    wiped = reviewer("codex")
    sql(q.oa.DB, "DELETE FROM journal_items WHERE session_id=?", W[wiped]["sid"])
    check("R8 journal gone", refused(register(wiped), "缺已执行轮次"))
    check("R8 turn still running", refused(register(reviewer("codex", settled=False)), "本轮未完成"))
    check("R8 hidden turn", refused(register(reviewer("codex", hidden=1)), "缺已执行轮次"))
    check("R8 failed turn", refused(register(reviewer("codex", outcome="failure")), PLACE))
    unbound = reviewer("codex")
    sql(q.RUNS, "DELETE FROM worker_dispatches WHERE dispatch_id=?", "ctx_" + unbound)
    check("R8 no dispatch record", refused(register(unbound), "缺唯一派工映射"))
    remote = reviewer("codex")
    W[remote]["rec"]["location"]["executionHostId"] = "ssh:other"
    save(W[remote])
    check("R8 not on this machine", refused(register(remote), PLACE))

    # --- R11 the author's side keeps every rule too
    author("summary", "claude", note=f"协调者摘要：提交 {artifact} 可以合并")
    author("short", "claude", conclusion="已完成，提交 defcd513，测试均通过。")
    author("otherpool", "claude", pool="/tmp/other-claude")
    author("estimate", "claude")
    sql(q.oa.DB, """UPDATE journal_items SET payload_json=json_set(payload_json,'$.body.contextUsage.used',
        json('{"kind":"estimate"}')) WHERE session_id=? AND kind='turn'""", W["estimate"]["sid"])
    author("moved_on", "claude")
    turn("moved_on", MAIL, ["工作区保持原样。"], sent="mail")
    clean = reviewer("codex")
    check("R11 author branch holds the coordinator's summary, not the author's reply",
          refused(register(clean, writer="summary"), "作者结论与实际轮次不符"))
    check("R11 author's session went on after the recorded conclusion",
          refused(register(clean, writer="moved_on"), "作者结论与实际轮次不符"))
    check("R11 author's reply has only a short commit", refused(register(clean, writer="short"), "作者或产物与交接不符"))
    check("R11 author ran on another account folder", refused(register(clean, writer="otherpool"), POOL))
    check("R11 author turn without a reported model", refused(register(clean, writer="estimate"), "缺本轮实际模型"))
    check("R11 author of another family than the order's executor",
          refused(register(clean, writer="author_codex"), "作者或产物与交接不符"))

    # --- R6 a negative result cannot be replaced or mislabelled
    negative, positive = reviewer("codex", "fail"), reviewer("codex")
    check("R1-R11 the order is intact: nothing above was registered", edit("show")["status"] == "review"
          and not edit("show").get("verdict") and not edit("show").get("veto"))
    check("R6 a real fail submitted as pass is refused and freezes this version",
          refused(register(negative), VETO) and edit("show")["veto"]["task"] == negative
          and edit("show")["veto"]["kind"] == "formal" and not edit("show").get("verdict"))
    check("R6 no other reviewer's pass after that", refused(register(positive), VETO)
          and refused(register(clean), VETO) and blocked("submit"))
    honest = edit("review", register(negative, verdict="fail"))
    check("R6 the real fail registers as it is", honest["status"] == "rework" and honest["verdict"] == "fail"
          and blocked("deliver", confirm))
    edit("cancel")

    prepare()
    check("an untouched Codex review still passes on a new order",
          edit("review", register(reviewer("codex")))["status"] == "decide")
    edit("cancel")

    # --- R9 high risk: two families, two sessions, two independent worktrees
    prepare(flags="--risk high --require-cross --cross-quote 要两家")
    lead = reviewer("codex")
    check("R9 second reviewer of the lead's family",
          refused(register(lead, second=reviewer("codex")), "异模型补审方不符"))
    check("R9 second reviewer of the author's family",
          refused(register(lead, second=reviewer("claude")), "异模型补审方不符"))
    check("R9 second reviewer inside or in the lead's worktree",
          refused(register(lead, second=reviewer("agy", workspace=place(lead + "/sub"))), "高风险两路审查须独立")
          and refused(register(lead, second=reviewer("agy", workspace=place(lead))), "高风险两路审查须独立"))
    check("R9 a second review that says fail is not passed over",
          refused(register(lead, second=reviewer("agy", "fail")), VETO))
    frozen = edit("show")
    check("R9 that negative result freezes the version", frozen["veto"]["kind"] == "formal"
          and not frozen.get("verdict") and refused(register(lead, second=reviewer("agy")), VETO))
    edit("cancel")

    # --- R10 a negative result in the session's history is latched (orders that came through a same-model review)
    prepare(lead="agy")
    changed = reviewer("agy", "fail", done=False)
    turn(changed, MAIL, [closing(result("pass"))], sent="mail")
    log(changed, result("pass"))
    with state.Store(world, owner) as s, review.records(q) as (runs, db):
        o = s.get(oid)
        writer, _ = review.worker(q, runs, db, s, "author", "done", owner)
        s.update(branch.row(s, changed), "fixture", review_order=oid, review_rev=o["input_rev"])
        s.update(o, "fixture", tracking=dict(stage="accepted", task=changed, dispatch="ctx_" + changed, version=1,
                                             sid=W[changed]["sid"], workspace=place(changed), fence=2, at=state.now()),
                 same=dict(stage="pass", owner=owner, scope=review.scope(o), artifact=artifact, author=writer,
                           input_rev=o["input_rev"], opened=o["submitted"], op="a", alternate_op="b", reminder="c"))
    held = edit("show")
    check("R10 an earlier fail on the session outlives a later pass", held["veto"]["task"] == changed
          and held["veto"]["kind"] == "formal" and isinstance(held["veto"]["epoch"], str)
          and refused(register(changed, "agy"), VETO))
    edit("cancel")

    # --- R13 "cannot review" (commit not in the workspace, repository unreadable) is no result, and ends the session
    GONE = "审查方已声明无法审查，须换全新会话和工作区重审"
    keys = ("artifact", "reason", "verdict")
    stuck = f"已读取 AGENTS.md，按任务包核对。\n\n{review.UNABLE}当前工作区仓库里找不到提交 {artifact}"
    check("R13 the brief asks for that line only when the review cannot be done at all",
          review.FORMAL_BRIEF.endswith(f"改为最后一行单独写「{review.UNABLE}」加原因。") and "判 fail" in review.FORMAL_BRIEF
          and review.UNABLE == "无法审查：")
    check("R13 the line is not a result", review.result_line(stuck, keys) is None
          and review.result_line(stuck + "\n" + result("fail"), keys) == result("fail"))
    prepare()
    check("R13 nothing recorded on the branch, nothing to register",
          refused(register(reviewer("codex", reply=stuck, done=False)), "缺本领域原负责人的有效派工和产物证据"))
    check("R13 the coordinator cannot record a result the reviewer never gave",
          all(refused(register(reviewer("codex", reply=stuck, note=result(said)), verdict=said), GONE)
              for said in ("pass", "fail")))
    check("R13 the sentence itself recorded as the result",
          refused(register(reviewer("codex", reply=stuck, note=stuck.rsplit("\n", 1)[-1])),
                  "无法核实本机额度或复核记录"))
    check("R13 none of this freezes the version", edit("show")["status"] == "review" and not edit("show").get("veto"))
    for later in ("pass", "fail"):
        again = reviewer("codex", reply=stuck, done=False)
        turn(again, MAIL, [closing(result(later))], sent="mail")
        log(again, result(later))
        check(f"R13 asked again in the same session, its later {later} does not count",
              refused(register(again, verdict=later), GONE) and not edit("show").get("veto"))
    mixed = reviewer("codex", done=False)
    turn(mixed, MAIL, ["补充：" + stuck], sent="mail")
    log(mixed, result("pass"))
    check("R13 a result followed by 'cannot review' in a later turn", refused(register(mixed), GONE))
    check("R13 'cannot review' in an earlier reply of the same turn", refused(register(reviewer(
        "codex", reply=None, done=True, opening=None, first_reply=stuck)), GONE))
    check("R13 a fresh session in a new workspace still registers",
          edit("review", register(reviewer("codex")))["status"] == "decide")
    edit("cancel")
    # the journal watch of a tracked review (orders that came through a same-model review) latches nothing either
    prepare(lead="agy")
    silent = reviewer("agy", reply=stuck, done=False)
    with state.Store(world, owner) as s, review.records(q) as (runs, db):
        o = s.get(oid)
        writer, _ = review.worker(q, runs, db, s, "author", "done", owner)
        s.update(branch.row(s, silent), "fixture", review_order=oid, review_rev=o["input_rev"])
        s.update(o, "fixture", tracking=dict(stage="accepted", task=silent, dispatch="ctx_" + silent, version=1,
                                             sid=W[silent]["sid"], workspace=place(silent), fence=2, at=state.now()),
                 same=dict(stage="pass", owner=owner, scope=review.scope(o), artifact=artifact, author=writer,
                           input_rev=o["input_rev"], opened=o["submitted"], op="a", alternate_op="b", reminder="c"))
    watched = edit("show")
    check("R13 a tracked review that could not review latches no veto",
          not watched.get("veto") and watched["status"] == "review" and not watched.get("pending_formal"))
    edit("cancel")
finish()
