"""本人要求异模型审查时的同模型复核和补审留证。额度、派工和唤醒使用本机 Orca 记录。"""
import contextlib
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import posixpath
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from . import branch, lease, state
from .change import allowed, require

BIN = Path(__file__).resolve().parents[2] / "bin"
FOLDERS = dict(assistant="assistant", ds="digitalsurgery", tele="telesurgery", aiinfra="aiinfra",
               cuhk="cuhk-assistant", medair="medair-assistant", mail="mail-assistant")
PROVIDERS = {"codex": "codex", "antigravity": "agy", "claude": "claude"}
PREFIX = {"codex": "gpt-", "agy": "gemini-", "claude": "claude-"}
# Real Orca records (checked on this machine 2026-12-31). Each family's own default account folder is its default pool.
HOMES = {"claude": ("CLAUDE_CONFIG_DIR", ".claude"), "codex": ("CODEX_HOME", ".codex"),
         "antigravity": ("GEMINI_HOME", ".gemini")}
PREAMBLE = "You are working inside Orca, a multi-agent IDE. You are a dispatched worker.\n"
TASK_MARK = "\n---\n\n=== TASK ===\n"
TRIAL = "允许低风险、可立即回退的内部试用"
STAGES = {"blind": "待复测", "retested": "已复测，待对照", "pass": "已通过", "trial": "仅有试用资格", "running": "试用有执行回执"}


def runtime():
    # Never fall through to a real usage probe, session DB or wake from an offline store.
    if any(os.getenv(k) for k in ("PARTNER_STATE", "PARTNER_NOW", "PARTNER_FAKE")):
        raise state.Refused("隔离状态不访问真实额度和派工记录")
    loader = importlib.machinery.SourceFileLoader("review_recovery", str(BIN / "quota-recovery"))
    q = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(q)
    q.mp.DRY_RUN = True  # read-only even on a fresh agy usage probe
    return q


@contextlib.contextmanager
def records(q):
    try:
        with contextlib.closing(sqlite3.connect(q.RUNS.as_uri() + "?mode=ro", uri=True)) as runs, \
                contextlib.closing(q.oa.db()) as db:
            yield runs, db
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError, KeyError, IndexError) as exc:
        raise state.Refused("无法核实本机额度或复核记录，请检查派工、会话和证据格式") from exc


def binding(runs, b):
    # Only a bound worker from the original run can supply evidence.
    table = "d" if any(x[1] == "task_id" for x in runs.execute("PRAGMA table_info(dispatch_contexts)")) else "w"
    rows = runs.execute(f"""SELECT d.assignee_orca_session_id, r.coordinator_orca_session_id
        FROM dispatch_contexts d JOIN worker_dispatches w ON w.dispatch_id=d.id
        JOIN tasks t ON t.id={table}.task_id JOIN runs r ON r.id=t.run_id
        WHERE d.id=? AND t.id=?""", (b["dispatch"], b["task"])).fetchall()
    require(len(rows) == 1, "缺唯一派工映射")
    row = rows[0]
    require(row and all(row) and row[0] != row[1], "无法核对派工与原协调对话")
    return row


def coordinator(q, db, sid, owner):
    rec = q.session(db, sid)
    require(rec.get("location", {}).get("executionHostId") == "local"
            and rec.get("launchDirectory") == str(Path.home() / ".orca/bots" / FOLDERS[owner]),
            "原协调对话和负责人不符")
    return rec


def scope(o):
    """One version of one order. Include the actual requirements in the binding."""
    data = {key: o.get(key) for key in ("world", "goal", "acceptance", "cites", "risk", "require_cross",
                                        "executor", "reviewer")}
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return dict(order_id=o["id"], input_rev=o["input_rev"], artifact=o["handoff"]["commit"], digest=digest)


def cross_requested(o):
    """Another family reviews only when Neal asked for it (clarify --require-cross). Not by default since 2026-12-23."""
    return bool(o.get("require_cross"))


def same_review_allowed(o):
    """Same-model review only bridges a cross-family review Neal asked for. Older orders may already hold one."""
    return cross_requested(o)


def strict(o):
    # High risk alone no longer forces another family. Orders that already hold same-model or formal
    # cross-review records keep the strict chain so their state stays consistent.
    return bool(o.get("require_cross") or o.get("review_required")
                or "same" in o or o.get("last_same") or o.get("cross") or o.get("veto"))


def reviewers(o):
    """Who may record the review verdict: the named reviewer, or the executor's own check when not strict."""
    return {o.get("reviewer")} if strict(o) else {o.get("reviewer"), o.get("executor")} - {None}


def session(db, sid):
    row = db.execute("SELECT record_json FROM agent_session_records WHERE session_id=?", (sid,)).fetchone()
    return json.loads(row[0]) if row else {}


def opener(db, sid, epoch, body):
    """The visible message that opened a real Orca turn. Claude turns name it by the provider's id."""
    uid = body.get("userItemId")
    if not isinstance(uid, str) or not uid:
        return None
    found = """SELECT item_id,payload_json FROM journal_items
        WHERE session_id=? AND epoch=? AND item_id=? AND hidden=0 AND message_role='user'"""
    row = db.execute(found, (sid, epoch, uid)).fetchone()
    if not row:
        alias = db.execute("""SELECT item_id FROM journal_item_aliases
            WHERE session_id=? AND epoch=? AND provider_item_id=?""", (sid, epoch, uid)).fetchall()
        row = db.execute(found, (sid, epoch, alias[0][0])).fetchone() if len(alias) == 1 else None
    return (row[0], json.loads(row[1])) if row else None


def stamp(event):
    """Orca's own record of who sent a message and for which dispatch. Not part of the message text."""
    tag = ((event or {}).get("body", {}).get("from") or {}).get("orchestration")
    return tag if isinstance(tag, dict) else {}


def orca_execution(runs, db, sid, rec, epoch, tid, body):
    """Execution identity of one real Orca turn, in the shape the synthetic rows carry it.

    Orca stores no execution block on a turn. Each field is read from the record Orca itself keeps:
      model      what the runtime reported, never the requested launch model. Claude: the turn's own usage
                 report. Codex: the runtime model Orca admitted for this dispatch (its turns report "unknown").
                 Antigravity: the model in the provider session handle that ran this turn.
      pool       the family's default account folder on this machine, on the session, its launch and this turn.
      workspace  where the session runs, equal to the worktree Orca gave the dispatch.
      dispatch   from Orca's stamp on the message that opened the turn. A turn nobody dispatched has none.
    """
    try:
        provider = rec["provider"]
        var, folder = HOMES[provider]
        home = dict(variable=var, path=str(Path.home() / folder))
        raw = db.execute("SELECT launch_account_json FROM journal_items WHERE session_id=? AND epoch=? AND item_id=?",
                         (sid, epoch, tid)).fetchall()
        require(len(raw) == 1 and raw[0][0], "缺本轮账号记录")
        account, launched = json.loads(raw[0][0]), rec["launchedAccount"]
        personal = "auth:oauth-personal" if provider == "antigravity" else None
        routes = ("unknown",) if provider == "antigravity" else ("system",)
        require(rec["accountHome"] == home and all(
            a["accountHome"] == home and a.get("route") in routes and a.get("accountId") == personal
            for a in (account, launched)), "不是本机默认额度池")
        first = opener(db, sid, epoch, body)
        dispatch = stamp(first[1]).get("dispatchId") if first else None
        started = None
        if dispatch:
            started = runs.execute("""SELECT w.worktree_id,w.start_options FROM worker_dispatches w
                JOIN dispatch_contexts d ON d.id=w.dispatch_id
                WHERE w.dispatch_id=? AND d.assignee_orca_session_id=?""", (dispatch, sid)).fetchall()
            require(len(started) == 1, "本轮派工不属于该会话")
        workspace = rec["location"]["workspaceId"]
        require(isinstance(workspace, str) and (not started or started[0][0] == workspace), "工作区与派工不符")
        if provider == "claude":
            used = body["contextUsage"]["used"]
            require(used["kind"] == "report", "缺本轮实际模型")
            model = used["model"]
        elif provider == "codex":
            require(started, "缺本轮实际模型")
            runtime = json.loads(started[0][1]).get("runtime") or {}
            require(runtime.get("source") == "admitted", "缺本轮实际模型")
            model = runtime.get("model")
        else:
            links = [x["handle"] for x in rec["providerHandleChain"] if x["mintedAtFence"] == account["fence"]]
            require(len(links) == 1 and links[0]["agent"] == "antigravity" and links[0]["transport"] == "acp",
                    "缺本轮实际模型")
            cursor = json.loads(links[0]["resumeCursor"])
            require(cursor["auth"] == "agy-login", "不是本机默认额度池")
            model = cursor["model"]
        require(isinstance(model, str) and model.strip(), "缺本轮实际模型")
    except sqlite3.Error as exc:
        raise state.Refused("无法读取 Orca 的执行记录") from exc
    return dict(provider=provider, model=model, profileId="default", workspaceId=workspace, dispatchId=dispatch)


def execution_of(runs, db, sid, rec, epoch, tid, body):
    """(identity, real). A turn that carries its own execution block is read as before."""
    if "execution" in body:
        require(type(epoch) is int and epoch >= 0, "轮次编号不符")
        return body["execution"], False
    require(isinstance(epoch, str) and epoch.strip(), "轮次编号不符")
    return orca_execution(runs, db, sid, rec, epoch, tid, body), True


def executed(runs, db, sid, rec):
    """Use execution metadata from the completed turn, never the requested launch model."""
    last = rec["lastTurn"]
    require(last["state"] == "settled" and 0 < last["at"] <= state.now() * 1000, "本轮未完成")
    rows = db.execute("""SELECT epoch,item_id,payload_json FROM journal_items WHERE session_id=?
        AND kind='turn' AND hidden=0 AND lifecycle_state='completed' AND turn_completed_at=?""",
                      (sid, last["at"])).fetchall()
    require(len(rows) == 1, "缺已执行轮次")
    epoch, tid, raw = rows[0]
    body = json.loads(raw)["body"]
    info, real = execution_of(runs, db, sid, rec, epoch, tid, body)
    vendor = PROVIDERS.get(info["provider"])
    require(isinstance(tid, str) and tid.strip()
            and body["outcome"] == last["outcome"] and vendor and rec["provider"] == info["provider"]
            and info["model"].startswith(PREFIX[vendor]) and info["profileId"] == "default"
            and (real or rec["profileId"] == "default")
            and rec.get("model", info["model"]) == info["model"], "实际模型或额度池不符")
    return info, epoch, tid


def place(workspace):
    """Folder of a real Orca worktree id (<repository id>::<absolute path>). Other ids stand for themselves."""
    return workspace.split("::", 1)[1] if isinstance(workspace, str) and "::" in workspace else workspace


def canonical(workspace):
    """A plain synthetic id, or a real worktree id whose path has no alias: no dot segment, doubled or trailing
    slash, and no symlink on the way. Folder contexts (folder:<id>) hide their path and are not accepted."""
    if not isinstance(workspace, str):
        return False
    if re.fullmatch(r"[A-Za-z0-9_-]+", workspace):
        return True
    found = re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}::(/.+)", workspace, re.S)
    path = found and found.group(1)
    return bool(path and "\x00" not in path and "\n" not in path and posixpath.normpath(path) == path
                and not path.startswith("//") and os.path.realpath(path) == path)


def apart(a, b):
    """Two workspaces are independent: not the same folder under another id, and neither inside the other."""
    a, b = place(a), place(b)
    if a is None or b is None:
        return True
    if a == b:
        return False
    return not (a.startswith("/") and b.startswith("/") and posixpath.commonpath([a, b]) in (a, b))


def worker(q, runs, db, s, task, status, owner):
    b = branch.row(s, task)
    require(b and b["owner"] == owner and allowed(owner, s.world) and b["status"] == status
            and b.get("dispatch") and b.get("proof") and not b.get("fault"), "缺本领域原负责人的有效派工和产物证据")
    if b.get("job"):
        require(s.get(b["job"])["status"] in ("doing", "checking"), "父事项已停止或不可执行")
    sid, home = binding(runs, b)
    rec = q.session(db, sid)
    info, _, _ = executed(runs, db, sid, rec)
    require(rec["location"]["executionHostId"] == "local" and not rec["location"].get("wslDistro")
            and rec["lastTurn"]["outcome"] == "success"
            and info["workspaceId"] == b["workspace"] and canonical(b["workspace"])
            and info["dispatchId"] == b["dispatch"], "缺本机任务的实际模型、工作区或派工证据")
    return dict(task=task, version=b["version"], dispatch=b["dispatch"], sid=sid, home=home,
                workspace=b["workspace"], vendor=PROVIDERS[info["provider"]], model=info["model"]), b


def recent_quota(q, runs, db, s, owner, home, now, vendor):
    """Only settled, scoped local turns of the configured default pool can exclude a provider."""
    ids = {home: None}
    for b in s.find("branch", owner=owner):
        if b.get("dispatch") and 0 <= now - b["updated"] <= q.WINDOW:
            try:
                sid, origin = binding(runs, b)
            except state.Refused:
                continue
            if origin == home:
                ids[sid] = b["dispatch"]
    latest = {}
    for sid, dispatch in ids.items():
        rec = q.session(db, sid)
        turn = rec.get("lastTurn") or {}
        at = turn.get("at", 0) / 1000
        if (PROVIDERS.get(rec.get("provider")) != vendor or rec.get("location", {}).get("executionHostId") != "local"
                or turn.get("state") != "settled" or not 0 <= now - at <= q.WINDOW or at < latest.get("at", 0)):
            continue
        try:
            info, epoch, tid = executed(runs, db, sid, rec)
            require(not dispatch or info["dispatchId"] == dispatch, "派工不符")
            ok = True if turn["outcome"] == "success" else None
            if turn["outcome"] == "failure":
                row = db.execute("""SELECT s.payload_json,t.opener_item_id FROM journal_items s
                    JOIN journal_items t ON t.session_id=s.session_id AND t.epoch=s.epoch AND t.item_id=s.turn_item_id
                    WHERE s.session_id=? AND s.epoch=? AND s.turn_item_id=? AND s.kind='status' AND s.hidden=0
                    AND t.kind='turn' AND t.hidden=0 AND t.turn_completed_at=? ORDER BY s.ordinal DESC LIMIT 1""",
                                 (sid, epoch, tid, turn["at"])).fetchone()
                if row and row[1] and (json.loads(row[0])["body"].get("failure") or {}).get("kind") == "usageLimitReached":
                    ok = False
        except (state.Refused, KeyError, TypeError, ValueError, AttributeError):
            ok = None
        if at == latest.get("at") and latest["available"] != ok:
            ok = None
        latest = dict(available=ok, at=at)
    return latest or dict(available=None)


def codex_quota(q, runs, db, s, owner, home, now):
    return recent_quota(q, runs, db, s, owner, home, now, "codex")


def quotas(q, runs, db, s, owner, home, usage):
    mp, now = q.mp, state.now()
    weekly = mp.quota("weekly", now)
    claude = None
    if weekly and 0 <= now - weekly["at"] <= q.WINDOW and weekly["reset"] and now < weekly["reset"]:
        claude = weekly["pct"] < 100
    try:
        policy = json.loads(mp.STATE.read_text())
    except (OSError, ValueError):
        policy = {}
    if (not isinstance(policy, dict) or policy.get("tier") not in mp.TIERS
            or not 0 <= now - policy.get("at", 0) <= q.WINDOW):
        claude = None
    elif policy.get("move_target", policy["tier"]) in ("agy", "codex") and claude:
        claude = None
    agy = None
    # agy usage does not identify the account. A zero alone cannot exclude a different profile.
    if usage and set(usage) == {"week", "5h"} and all(mp.valid_pct(p) and (not r or r > now)
                                                     for p, r in usage.values()):
        if min(p for p, _ in usage.values()) > 0:
            agy = True
        elif recent_quota(q, runs, db, s, owner, home, now, "agy")["available"] is False:
            agy = False
    return dict(claude=dict(available=claude, weekly=weekly), agy=dict(available=agy, remaining=usage),
                codex=codex_quota(q, runs, db, s, owner, home, now))


def sole(snapshot, vendor):
    require(all(v["available"] is (key == vendor) for key, v in snapshot.items()),
            "有异模型可用或单模型额度证据不足，继续授权工作，保留异模型审查")


def packet(o):
    payload = dict(requirement=o["goal"], acceptance=o["acceptance"], artifact=o["handoff"]["commit"])
    return ("先读取并严格执行 AGENTS.md。同模型复核，独立只读检查，不读作者分析或其他会话。"
            "先单独写出反例，使用 retest 实际复测，再单独输出一行 JSON（counterexample 原文、retest 实测结果），向原协调者提问等候对照。"
            "收到作者结论后单独输出一行 JSON（comparison、verdict，值为 pass 或 fail）。\n"
            + json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


# How a formal reviewer says that it could not review at all (commit not in its workspace, repository unreadable).
# That is no result: nothing is latched, and the session can give no result afterwards.
UNABLE = "无法审查："
# What every formal reviewer is told, word for word. Nothing of the order is in it: the order is the JSON line below it.
FORMAL_BRIEF = (
    "先读取并严格执行 AGENTS.md。这是异模型正式审查：独立只读检查，不读作者的分析、结论或其他会话，不改代码、不提交、不推送。"
    "对照下面 JSON 里的 requirement 和 acceptance，审查当前工作区仓库中 artifact 指向的提交，逐项自己核实，不采信任何自述。"
    "整轮只给一份结论：最终回复的最后一行单独是一行 JSON，键正好是 artifact、reason、verdict 三个，值都是非空字符串；"
    "artifact 原样填下面 JSON 里的 artifact，reason 用一句话写明依据，verdict 只能是 pass 或 fail。"
    "这一行不放进代码块，后面不再写任何内容，之前的回复里不要出现同样结构的 JSON。"
    "不要向协调者提问，也不要等待回复：这个会话不会再收到消息。"
    "对内容拿不准、无法确认满足 requirement 和 acceptance 的，判 fail，并在 reason 里写明缺什么。"
    "只有因环境原因根本无法审查时（当前工作区仓库里找不到 artifact 这个提交，或仓库无法读取），才不输出结论 JSON，"
    f"改为最后一行单独写「{UNABLE}」加原因。")


def formal_packet(o):
    """The whole task text of a formal review, to be sent as it is: the fixed brief, a newline, this version as one
    JSON line. A review counts only when the task was exactly this string."""
    return FORMAL_BRIEF + "\n" + json.dumps(dict(**scope(o), requirement=o["goal"], acceptance=o["acceptance"]),
                                            ensure_ascii=False, separators=(",", ":"))


def text_of(event):
    blocks = event["body"].get("blocks", [])
    if len(blocks) == 1 and blocks[0].get("type") == "text":
        return blocks[0]["text"]


def action_result(events, action, args, observation, after, before):
    """Match the platform call and successful result, not arbitrary tool traffic or text."""
    calls = {}
    for kind, _, event in events:
        body = event["body"]
        if (kind == "tool-call" and body.get("name") == action and body.get("arguments") == args
                and all(type(body["arguments"][k]) is type(v) for k, v in args.items())):
            require(body["callId"] and body["callId"] not in calls, "工具调用编号重复")
            calls[body["callId"]] = event["observedAt"]
        if kind == "tool-result" and body.get("callId") in calls:
            start = calls[body["callId"]]
            require(after < start < event["observedAt"] < before and type(body["exitCode"]) is int
                    and body["exitCode"] == 0 and body["output"] == observation, "缺实际有序执行结果")
            outcome = {"retest": "observed", "acceptance": "passed", "rollback-drill": "restored",
                       "trial-run": "exercised", "trial-stop": "restored", "trial-unused": "not_started"}[action]
            require(body["outcome"] == outcome and isinstance(body["executionId"], str)
                    and body["executionId"].strip(), "缺执行编号或实际操作未达预期")
            return dict(call=body["callId"], execution_id=body["executionId"], outcome=outcome,
                        started=start, finished=event["observedAt"])
    raise state.Refused("缺本轮对应操作的执行回执")


class InvalidComparison(state.Refused):
    """A present, attributable comparison with a demonstrably invalid input sequence."""


def matches_input(inputs, expected, after, at):
    return (len(inputs) == 1 and text_of(inputs[0]) == expected
            and after * 1000 <= inputs[0]["observedAt"] < at)


def task_text(runs, sid, home, event):
    """What the coordinator wrote for a real Orca dispatch: the message without Orca's own preamble.

    The preamble is removed only inside a boundary Orca vouches for: its stamp says this message is the task of this
    dispatch, the preamble names this coordinator, task and session, and what follows is the stored task text, byte
    for byte. Anything else is returned whole, so a look-alike prefix or an added suffix never matches a packet."""
    text, tag = text_of(event), stamp(event)
    if not isinstance(text, str) or tag.get("message") != "task":
        return text
    task, dispatch = tag.get("taskId"), tag.get("dispatchId")
    head, mark, spec = text.partition(TASK_MARK)
    stored = runs.execute("""SELECT t.spec FROM tasks t JOIN dispatch_contexts d ON d.task_id=t.id
        JOIN runs r ON r.id=t.run_id WHERE t.id=? AND d.id=? AND d.assignee_orca_session_id=?
        AND r.coordinator_orca_session_id=?""", (task, dispatch, sid, home)).fetchall()
    lines = head.split("\n")
    if (mark and head.startswith(PREAMBLE) and "=== TASK ===" not in head and len(stored) == 1 and stored[0][0] == spec
            and lines[1:4] == [f"Your coordinator's Orca session ID is: orca_session_id:{home}",
                               f"Your task ID is: {task}", f"Your Orca session ID is: orca_session_id:{sid}"]
            and f" --task-id {task} --dispatch-id {dispatch} " in head):
        return spec
    return text


def formal_start(runs, db, sid, home, packet, info, after, at):
    """The session's very first message is this version's packet, and its turn ran as the same identity."""
    row = db.execute("""SELECT m.payload_json,t.payload_json,m.hidden,t.hidden FROM journal_items m JOIN journal_items t
        ON m.session_id=t.session_id AND m.epoch=t.epoch AND m.turn_item_id=t.item_id
        WHERE m.session_id=? AND m.message_role='user' AND t.kind='turn'
        ORDER BY m.epoch,m.ordinal,t.turn_completed_at LIMIT 1""", (sid,)).fetchone()
    if row and "execution" in json.loads(row[1])["body"]:
        return (row[2] == row[3] == 0 and matches_input([json.loads(row[0])], packet, after, at)
                and json.loads(row[1])["body"]["execution"] == info)
    # Real Orca: the opening message belongs to no turn row. The turn names it instead. One epoch per session.
    users = db.execute("""SELECT epoch,item_id,hidden,payload_json FROM journal_items
        WHERE session_id=? AND message_role='user' ORDER BY ordinal LIMIT 1""", (sid,)).fetchall()
    turns = db.execute("""SELECT epoch,item_id,hidden,payload_json FROM journal_items
        WHERE session_id=? AND kind='turn' ORDER BY ordinal LIMIT 1""", (sid,)).fetchall()
    epochs = db.execute("SELECT count(DISTINCT epoch) FROM journal_items WHERE session_id=?", (sid,)).fetchone()[0]
    if not users or not turns or epochs != 1:
        return False
    (epoch, uid, hidden, raw), (_, tid, covered, turn) = users[0], turns[0]
    event, body = json.loads(raw), json.loads(turn)["body"]
    first = opener(db, sid, epoch, body)
    return bool(hidden == covered == 0 and first and first[0] == uid
                and task_text(runs, sid, home, event) == packet and after * 1000 <= event["observedAt"] < at
                and execution_of(runs, db, sid, session(db, sid), epoch, tid, body)[0] == info)


def result_line(text, keys):
    """A formal reviewer's own result when it closes a longer reply: the last line, a JSON object with exactly
    these fields. A second, different result line in the same reply makes it no result at all."""
    if not isinstance(text, str):
        return None
    found = []
    for line in text.split("\n"):
        if line.strip().startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict) and set(data) == set(keys):
                found.append(line.strip())
    last = text.rstrip().rsplit("\n", 1)[-1].strip()
    return last if found and found[-1] == last and len(set(found)) == 1 else None


def unable(event):
    """This reply ends on the line a formal reviewer writes when it could not review at all."""
    return any(block.get("type") == "text" and isinstance(block.get("text"), str)
               and block["text"].rstrip().rsplit("\n", 1)[-1].strip().startswith(UNABLE[:-1])
               for block in event["body"].get("blocks", []))


def proof(q, runs, db, actor, b, keys, after, *, first=None, source=None, action=None, args=None, formal=None):
    data = json.loads(b["proof"])
    require(isinstance(data, dict) and set(data) == set(keys)
            and all(isinstance(v, str) and v.strip() for v in data.values()), "分支证据字段不完整")
    sid = actor["sid"]
    rec = q.session(db, sid)
    info, epoch, tid = executed(runs, db, sid, rec)
    end = rec["lastTurn"]["at"]
    require(after * 1000 < end <= b["last"] * 1000 and info["model"] == actor["model"]
            and info["dispatchId"] == actor["dispatch"], "执行轮次与产物不符")
    events = [(kind, role, json.loads(raw)) for kind, role, raw in db.execute(
        """SELECT kind,message_role,payload_json FROM journal_items
        WHERE session_id=? AND epoch=? AND turn_item_id=? AND hidden=0 ORDER BY ordinal""", (sid, epoch, tid))]
    outputs = [e for _, role, e in events if role == "assistant" and (text_of(e) == b["proof"] or (
        formal is not None and result_line(text_of(e), keys) == b["proof"]))]
    if formal is not None:
        # Asking the same session again after it said it could not review is not a fresh review.
        require(not any(unable(json.loads(raw)) for (raw,) in db.execute(
            "SELECT payload_json FROM journal_items WHERE session_id=? AND message_role='assistant'", (sid,))),
            "审查方已声明无法审查，须换全新会话和工作区重审")
        # No other result in the same turn, whatever it says: one reviewer turn gives one result.
        require(sum(1 for _, role, e in events if role == "assistant" and (
            result_line(text_of(e), keys) or text_of(e) == b["proof"])) <= 1, "本轮有多份审查结论")
    require(len(outputs) == 1, "未找到对应轮次的复核原文")
    at = outputs[0]["observedAt"]
    require(after * 1000 < at <= end, "本轮输出时间不符")
    if first is not None or source is not None:
        inputs = [e for _, role, e in events if role == "user"]
        if not matches_input(inputs, first if first is not None else source, after, at):
            raise InvalidComparison("本轮输入不符或早于原证据")
        after = inputs[0]["observedAt"] / 1000
    if first is not None:
        counts = db.execute("""SELECT sum(kind='turn'), sum(message_role='user')
            FROM journal_items WHERE session_id=?""", (sid,)).fetchone()
        require(tuple(counts) == (1, 1), "复测须为全新会话的第一轮")
    if formal is not None:
        require(formal_start(runs, db, sid, actor["home"], formal, info, after, at), "正式审查需从本版原样任务包开始")
    result = dict(**data, turn=end, epoch=epoch, turn_id=tid, output_at=at, branch_rev=b["rev"])
    if action == "retest":
        examples = [e["observedAt"] for _, role, e in events
                    if role == "assistant" and text_of(e) == data["counterexample"]]
        require(len(examples) == 1 and after * 1000 < examples[0], "必须先独立写反例")
        after = examples[0] / 1000
        args = dict(args, counterexample=data["counterexample"])
    if action:
        result["execution"] = action_result(events, action, args, data.get("retest", data.get("observation")),
                                            after * 1000, at)
    return result


def execution(s, o, task, action, context, after, **fields):
    """Fetch scoped execution evidence for a rehearsal, actual trial, cleanup or acceptance line."""
    q = runtime()
    with records(q) as (runs, db):
        actor, b = worker(q, runs, db, s, task, "done", context["owner"])
        require(actor["home"] == context["author"]["home"] and b["created"] >= after and not b.get("review_order"),
                "执行回执不属于本轮或已使用")
        args = dict(context["scope"], **fields)
        result = proof(q, runs, db, actor, b, ("observation",), after, action=action, args=args)
        eid = result["execution"]["execution_id"]
        require(not s.find("branch", execution_id=eid), "执行编号已用，不能跨任务复用")
        if action == "rollback-drill":
            require(apart(actor["workspace"], context["author"]["workspace"]), "回退演练须隔离作者工作区")
        if action == "trial-unused":
            # An unregistered or interrupted run still needs investigation. Only inspect this operation.
            conflict = db.execute("""SELECT 1 FROM journal_items WHERE kind='tool-call' AND json_valid(payload_json)
                AND json_extract(payload_json,'$.body.name')='trial-run'
                AND json_extract(payload_json,'$.body.arguments.op_id')=? LIMIT 1""", (args["op_id"],)).fetchone()
            require(not conflict, "本轮已有运行调用，须核实实际运行和停试")
        s.update(b, "execution_link", review_order=o["id"], review_rev=args["input_rev"], execution_id=eid)
        return dict(result, actor=actor, operation=action, arguments=args)


def origin(q, runs, db, s, o, a):
    author, b = worker(q, runs, db, s, a.author_task, "done", a.owner)
    artifact = o["handoff"]["commit"]
    require(re.fullmatch("[0-9a-f]{7,64}", artifact) and author["vendor"] == o["executor"]
            and re.search(rf"(?<![0-9a-f]){artifact}(?![0-9a-f])", b["proof"]), "作者或产物与交接不符")
    sid = author["sid"]
    rec = q.session(db, sid)
    _, epoch, tid = executed(runs, db, sid, rec)
    messages = db.execute("""SELECT payload_json FROM journal_items WHERE session_id=? AND epoch=?
        AND turn_item_id=? AND message_role='assistant' AND hidden=0""", (sid, epoch, tid))
    require(any(text_of(json.loads(raw)) == b["proof"] for (raw,) in messages), "作者结论与实际轮次不符")
    coordinator(q, db, author["home"], a.owner)
    return dict(scope=scope(o), owner=a.owner, author=author, artifact=artifact,
                input_rev=o["input_rev"], opened=o.get("submitted", o["created"]))


def begin(s, o, a, q, usage):
    require(not o.get("same"), "已有待补审记录，先查工单")
    with records(q) as (runs, db):
        r = origin(q, runs, db, s, o, a)
        snapshot = quotas(q, runs, db, s, a.owner, r["author"]["home"], usage)
        sole(snapshot, r["author"]["vendor"])
    return dict(r, label="同模型复核", stage="blind", quota=snapshot, opened=state.now(),
                op=q.oa.new_op(), alternate_op=q.oa.new_op(), reminder=q.oa.new_op())


def current(s, o, r=None):
    """Do not continue a stopped or superseded parent's work."""
    r = r or o["same"]
    require(r.get("scope") == scope(o) and r["input_rev"] == o["input_rev"] and r["artifact"] == o["handoff"]["commit"], "输入或产物已变")
    b = branch.row(s, r["author"]["task"])
    require(b and b["status"] == "done" and b.get("dispatch") == r["author"]["dispatch"]
            and b["owner"] == r["owner"] and allowed(r["owner"], s.world), "原派工已变")
    if b.get("job"):
        require(s.get(b["job"])["status"] in ("doing", "checking"), "父事项已停止或不可执行")
    return b


def journal_verdict(s, o, kind, runs, db):
    """Look for completed decisions on the bound session, including turns before lastTurn.

    A branch stop clears proof and increments the branch version. It cannot erase the
    original dispatch or a completed decision. These observations only impose holds.
    """
    r = o["same"]
    formal = kind == "formal"
    link = o["tracking"] if formal else r["reader"]
    sid = link["sid"]
    b = branch.row(s, link["task"])
    require(b and b["owner"] == r["owner"] and b["dispatch"] == link["dispatch"]
            and b.get("review_order") == o["id"] and b.get("review_rev") == o["input_rev"]
            and r["scope"] == scope(o) and binding(runs, b) == (sid, r["author"]["home"]),
            "无法核实原审查任务的会话和版本")
    after = r["opened"] if formal else r["recorded"]
    packet = formal_packet(o) if formal else branch.row(s, r["author"]["task"])["proof"]
    keys = {"artifact", "reason", "verdict"} if formal else {"comparison", "verdict"}
    vendor = o["reviewer"] if formal else r["author"]["vendor"]
    rows = db.execute("""SELECT t.epoch,t.item_id,t.turn_completed_at,t.payload_json,m.payload_json
        FROM journal_items t JOIN journal_items m
          ON m.session_id=t.session_id AND m.epoch=t.epoch AND m.turn_item_id=t.item_id
        WHERE t.session_id=? AND t.kind='turn' AND t.hidden=0 AND t.lifecycle_state='completed'
          AND t.turn_completed_at>? AND t.turn_completed_at<=?
          AND m.hidden=0 AND m.message_role='assistant' ORDER BY t.turn_completed_at,m.ordinal""",
                      (sid, after * 1000, state.now() * 1000))
    found, rec = None, session(db, sid)
    for epoch, tid, end, raw, output in rows:
        event = json.loads(output)
        text = text_of(event)
        if not isinstance(text, str):
            continue
        try:
            data = json.loads(text)
        except ValueError:
            # A real formal reviewer closes a longer reply with the result on its own last line.
            line = result_line(text, keys) if formal else None
            if not line:
                continue
            data = json.loads(line)
        if (not isinstance(data, dict) or set(data) != keys or data["verdict"] not in ("fail", "pass")
                or not all(isinstance(v, str) and v.strip() for v in data.values())):
            continue
        body = json.loads(raw)["body"]
        at = event["observedAt"]
        if body["outcome"] != "success" or not after * 1000 < at <= end:
            continue
        info, _ = execution_of(runs, db, sid, rec, epoch, tid, body)
        if formal:
            if data["artifact"] != r["artifact"] or not formal_start(runs, db, sid, r["author"]["home"], packet, info,
                                                                     after, at):
                continue
        else:
            inputs = [json.loads(row[0]) for row in db.execute("""SELECT payload_json FROM journal_items
                WHERE session_id=? AND epoch=? AND turn_item_id=? AND hidden=0 AND message_role='user'""",
                                                               (sid, epoch, tid))]
            if not matches_input(inputs, packet, after, at):
                continue
        require(isinstance(tid, str) and tid.strip()
                and info["dispatchId"] == link["dispatch"] and info["profileId"] == "default"
                and info["workspaceId"] == link.get("workspace", b["workspace"]) == b["workspace"]
                and PROVIDERS.get(info["provider"]) == vendor and info["model"].startswith(PREFIX[vendor])
                and (formal or info["model"] == link["model"]), "原审查轮次身份待核实")
        found = dict(verdict=data["verdict"], epoch=epoch, turn_id=tid)
        if found["verdict"] == "fail":
            break
    return found


def examine(s, o, a, q, second=False, *, preview=False):
    cold = a.cmd == "retest"
    formal = a.cmd == "review"
    with records(q) as (runs, db):
        r = o.get("same") or origin(q, runs, db, s, o, a)
        original = current(s, o, r)
        author = r["author"]
        task = a.second_task if second else a.task
        actor, b = worker(q, runs, db, s, task, "running" if cold else "done", r["owner"])
        require(actor["home"] == author["home"] and actor["sid"] != author["sid"]
                and apart(actor["workspace"], author["workspace"]) and b["created"] >= r["opened"],
                "请由原协调对话另开独立工作区和会话")
        require(not b.get("review_order") or (b["review_order"], b["review_rev"]) == (o["id"], o["input_rev"]),
                "该复核分支已用于其他工单或版本")
        if not b.get("review_order") and not preview:
            s.update(b, "review_link", review_order=o["id"], review_rev=o["input_rev"])
        if formal:
            require((actor["vendor"] != a.by if second else actor["vendor"] == a.by)
                    and actor["vendor"] != author["vendor"]
                    and actor["sid"] != r.get("reader", {}).get("sid")
                    and apart(actor["workspace"], r.get("reader", {}).get("workspace")), "异模型补审方不符")
            if not second and (o.get("tracking") or {}).get("task"):
                tracked = o["tracking"]
                require(all(tracked[k] == actor[k] for k in ("task", "sid", "dispatch", "version"))
                        and q.session(db, actor["sid"])["lease"]["runtimeFence"] == tracked["fence"],
                        "原补审派工或租约已变")
            result = proof(q, runs, db, actor, b, ("artifact", "reason", "verdict"), r["opened"],
                           formal=formal_packet(o))
            require(result["artifact"] == r["artifact"] and (second or result["reason"] == a.reason)
                    and result["verdict"] == a.verdict,
                    "补审凭证与本版产物或结论不符")
            return dict(**result, reviewer=actor, scope=scope(o), author=author, owner=r["owner"])
        require(actor["model"] == author["model"] and actor["vendor"] == author["vendor"], "须为同一模型")
        if cold:
            if r["stage"] == "retested":
                prev = branch.row(s, r["reader"]["task"])
                require(not journal_verdict(s, o, "same", runs, db), "原复核已有对照结果，不能换人")
                require(((prev["status"] == "stopped" and prev.get("stop_proof"))
                         or (prev["status"] == "done" and o.get("invalid_comparison") == prev["id"]))
                        and b["created"] > prev["updated"]
                        and actor["sid"] != r["reader"]["sid"]
                        and apart(actor["workspace"], r["reader"]["workspace"]),
                        "核实原复核人已停止或对照记录无效后才能重开")
            else:
                require(r["stage"] == "blind", "已记录独立复测")
            result = proof(q, runs, db, actor, b, ("counterexample", "retest"), r["opened"], first=packet(o),
                           action="retest", args={"artifact": r["artifact"]})
            require(result["counterexample"] != result["retest"], "分别写反例与复测结果")
            return dict(r, stage="retested", reader=actor, independent=result, recorded=state.now())
        require(r["stage"] == "retested" and actor == r["reader"] and b["rev"] > r["independent"]["branch_rev"],
                "先记录独立反例和复测，再由原复核人对照")
        author_proof = original["proof"]
        result = proof(q, runs, db, actor, b, ("comparison", "verdict"), r["recorded"], source=author_proof)
        require(result["verdict"] in ("pass", "fail"), "缺少对照结论")
        return dict(r, stage=result["verdict"], compared=result)


def trial(s, o, a, q, usage):
    r = o["same"]
    current(s, o)
    require(r["stage"] == "pass" and o.get("risk") == "low" and not o.get("require_cross"),
            "只允许同模型复核通过、无异模型硬要求的低风险内部试用")
    d = s.get(a.decision)
    prior = o.get("trial_state") or {}
    validate_settlement(prior)
    require(prior.get("status") in (None, "stopped", "not_started") and not d.get("trial_use")
            and not any((event["object"].get("trial_state") or {}).get("decision") == a.decision
                        for event in s.history(o["id"], "trial") if event.get("object")),
            "先完成原试用处置，已消费或失效的决定不能复用")
    require(d["kind"] == "decision" and d["status"] == "chosen" and d["category"] == "internal_trial"
            and d["by"] == "neal" and d["choice"] == TRIAL and not d.get("outcome")
            and d["title"] == f'{o["id"]}@{o["input_rev"]} {r["artifact"]}', "缺本版内部试用的本人授权")
    with records(q) as (runs, db):
        coordinator(q, db, r["author"]["home"], r["owner"])
        snap = quotas(q, runs, db, s, r["owner"], r["author"]["home"], usage)
        sole(snap, o["executor"])
    after = max(r["compared"]["turn"] / 1000, d["chosen_at"], prior.get("settled_at", 0))
    drill = execution(s, o, a.rollback_proof, "rollback-drill", r, after, decision=d["id"], rollback=a.rollback)
    lineage = dict(decision=d["id"], op_id=q.oa.new_op(), epoch=o["rev"] + 1)
    # Consume once in the same transaction as eligibility. Endings never clear this decision marker.
    s.update(d, "trial_consumed", trial_use=dict(**lineage, scope=r["scope"], drill=drill["execution"]["execution_id"]))
    return dict(r, stage="trial", trial=dict(**lineage, quote=a.quote, rollback=a.rollback,
                                            rollback_proof=drill, at=state.now(), quota=snap))


def lineage(t):
    require(t.get("op_id") and t.get("epoch") and t.get("decision"), "缺本轮试用标识，请核实旧记录")
    return {key: t[key] for key in ("decision", "op_id", "epoch")}


def validate_settlement(t):
    """Do not grandfather an older unbound stop into a new qualification or delivery."""
    if not t or t.get("status") == "running":
        return
    require(t.get("status") in ("stopped", "not_started"), "先核实停试、影响及回退")
    try:
        args = dict(t["scope"], **lineage(t), impact=t["impact"])
        after = max(t["at"], t.get("stopped_requested", 0)) * 1000
        if t["status"] == "stopped":
            run = t["run"]
            require(run["arguments"] == dict(t["scope"], **lineage(t))
                    and run["execution"]["outcome"] == "exercised", "旧运行记录缺少本轮证据")
            after = max(after, run["turn"])
            args.update(rollback=t["rollback"], run_id=run["execution"]["execution_id"],
                        run_epoch=run["epoch"], run_turn=run["turn_id"])
            receipt, expected = t["receipt"], "restored"
        else:
            require(not t.get("run"), "已有运行，必须核实回退")
            receipt, expected = t["unused"], "not_started"
        require(receipt["arguments"] == args and receipt["execution"]["outcome"] == expected
                and after < receipt["execution"]["started"] < receipt["turn"] <= t["settled_at"] * 1000,
                "处置回执与本轮不符")
    except (KeyError, TypeError) as exc:
        raise state.Refused("旧试用处置记录不完整，请原负责人核实") from exc


def settle_trial(s, o, a):
    t = o.get("trial_state") or {}
    require(t.get("status") in ("stop_required", "running", "eligible"), "没有待核对的停试")
    args = lineage(t)
    after = max(t["at"], t.get("stopped_requested", 0))
    if a.cmd == "trial-unused":
        require(not t.get("run") and t["status"] != "running", "已有运行，必须核实回退")
        receipt = execution(s, o, a.task, a.cmd, t, after, **args, impact=a.impact)
        final = dict(t, status="not_started", unused=receipt)
    else:
        run = t.get("run")
        if a.run_task:
            require(not run, "不能替换本轮运行回执")
            run = execution(s, o, a.run_task, "trial-run", t, t["at"], **args)
        require(run and run["arguments"] == dict(t["scope"], **args), "停试须关联本轮实际运行")
        after = max(after, run["turn"] / 1000)
        receipt = execution(s, o, a.task, a.cmd, t, after, **args, impact=a.impact, rollback=t["rollback"],
                            run_id=run["execution"]["execution_id"], run_epoch=run["epoch"], run_turn=run["turn_id"])
        final = dict(t, status="stopped", run=run, receipt=receipt)
    changes = end_trial(o, "试用按计划结束")
    changes.update(trial_state=dict(final, impact=a.impact, settled_at=state.now()))
    validate_settlement(changes["trial_state"])
    return s.update(o, a.cmd, **changes)


def end_trial(o, reason):
    t = o.get("trial_state")
    if not t or t["status"] not in ("eligible", "running", "stop_required"):
        return {}
    changes = dict(trial_state=dict(t, status="stop_required", reason=reason, stopped_requested=state.now(),
                                    responsibility="原负责人立即停试、核查影响、按原授权回退并核实结果"))
    if o.get("same") and t["status"] != "stop_required":
        pending = {k: v for k, v in o["same"].items() if k != "trial"}
        changes.update(last_same=o["same"], same=dict(pending, stage="pass"))
    return changes


def veto(o, task, kind, result):
    return dict(scope=scope(o), task=task, kind=kind, epoch=result["epoch"], turn_id=result["turn_id"],
                observed=state.now(), verdict="fail")


def observe_submission(s, o, a):
    """A mismatched CLI verdict must not discard an actual negative formal result."""
    if o.get("veto") or o["status"] != "review" or not strict(o) or not o.get("handoff_ready"):
        return
    if not o.get("same") and not (a.owner and a.author_task):
        return
    for second, task in enumerate((a.task, a.second_task)):
        if not task or (second and o.get("risk") != "high"):
            continue
        b = branch.row(s, task)
        try:
            raw = json.loads((b or {}).get("proof") or "{}")
            if not isinstance(raw, dict) or raw.get("verdict") != "fail":
                continue
            actual = SimpleNamespace(**dict(vars(a), by=o["reviewer"], verdict="fail", reason=raw.get("reason")))
            result = examine(s, o, actual, runtime(), second=bool(second), preview=True)
        except (state.Refused, ValueError, TypeError):
            continue
        s.update(o, "observe_review", veto=veto(o, task, "formal", result), **end_trial(o, "正式审查否决"))
        return


def observe(s, o):
    """Latch a linked negative result even when the command about to run is refused.

    Do not sign a verdict. A formal pass also ends the window for starting an interim trial.
    """
    r, tracking = o.get("same"), o.get("tracking") or {}
    if not o.get("veto") and o["status"] in ("review", "rework", "decide"):
        # Orders from before the veto field may already be in rework with a genuine recorded failure.
        for kind, old in (("same", o.get("last_same") or {}), ("formal", o.get("cross") or {})):
            stamp = old.get("scope") or {}
            if (old.get("stage" if kind == "same" else "verdict") == "fail"
                    and stamp.get("order_id") == o["id"] and stamp.get("artifact")
                    and stamp["artifact"] not in o.get("rejected_artifacts", [])):
                hold = dict(scope=stamp, kind=kind, verdict="fail", observed=state.now(),
                            task=(old.get("reader") or old.get("reviewer") or {}).get("task"))
                return s.update(o, "observe_review", veto=hold, **end_trial(o, "旧版否决尚未处置"))
    if not r or o.get("veto"):
        return o
    targets = []
    if r.get("reader"):
        targets.append(("same", r["reader"]["task"]))
    if tracking.get("task"):
        targets.append(("formal", tracking["task"]))
    changes = {"unresolved_review": None} if targets and o.get("unresolved_review") else {}
    for kind, task in targets:
        b = branch.row(s, task)
        try:
            q = runtime()
            with records(q) as (runs, db):
                observed = journal_verdict(s, o, kind, runs, db)
            if observed and observed["verdict"] == "fail":
                changes.update(veto=veto(o, task, kind, observed))
                break
            if observed and kind == "formal":
                changes["pending_formal"] = task
            if b["status"] != "done" or (kind == "same" and r["stage"] != "retested"):
                continue
            if kind == "same":
                result = examine(s, o, SimpleNamespace(cmd="compare", task=task), q, preview=True)["compared"]
            else:
                with records(q) as (runs, db):
                    result = progress(s, o, q, runs, db, terminal=True)
        except state.Refused as exc:
            # Reopening is safe only for a demonstrated ordering error, never an unavailable journal.
            if kind == "same" and isinstance(exc, InvalidComparison):
                changes["invalid_comparison"] = b["id"]
            else:
                changes["unresolved_review"] = task
        else:
            if result["verdict"] == "fail":
                changes.update(veto=veto(o, task, kind, result))
                break
            if kind == "formal":
                changes["pending_formal"] = task
    if not changes:
        return o
    if "veto" in changes or changes.get("unresolved_review") or (
            "pending_formal" in changes and (o.get("trial_state") or {}).get("status") == "eligible"):
        if (o.get("trial_state") or {}).get("status") in ("eligible", "running"):
            changes.update(end_trial(o, "已有否决或待核实的审查结果"))
    if all(o.get(k) == v for k, v in changes.items()):
        return o
    return s.update(o, "observe_review", **changes)


def refresh(s, o):
    """Reconcile outside changes even if the next requested transition is refused."""
    o = observe(s, o)
    t = o.get("trial_state")
    if not t or t["status"] not in ("eligible", "running"):
        return o
    try:
        d = s.get(t["decision"])
        if (d.get("trial_use") != dict(lineage(t), scope=t["scope"], drill=t["rollback_proof"]["execution"]["execution_id"])
                or d["status"] != "chosen" or d.get("outcome") == "bad" or d.get("by") != "neal"
                or d.get("choice") != TRIAL or d.get("category") != "internal_trial"):
            reason = "试用决定被替换或结果不佳，暂停资格并核查"
        elif o["status"] not in ("review", "decide", "delivered", "verified"):
            reason = "工单已停"
        else:
            current(s, o, t)
            return o
    except state.Refused:
        reason = "原任务或试用依据失效"
    return s.update(o, "trial_hold", **end_trial(o, reason))


def validate_pass(s, o):
    stamp = scope(o)
    require(not o.get("veto") and not o.get("unresolved_review"), "否决或待核实的审查尚未处置")
    require(not o.get("needs_recheck") and o.get("verdict") == "pass" and o.get("reviewed_by") in reviewers(o)
            and o.get("review_scope") == stamp, "本版尚未通过审查，请重新提审")
    if strict(o):
        cross = o.get("cross") or {}
        require(cross.get("scope") == stamp and cross.get("artifact") == stamp["artifact"]
                and cross.get("verdict") == "pass" and cross.get("reason") == o.get("reason")
                and cross.get("reviewer", {}).get("vendor") == o["reviewer"], "正式审查与当前版本不符")
        if o.get("risk") == "high":
            other = cross.get("second") or {}
            require(other.get("scope") == stamp and other.get("artifact") == stamp["artifact"]
                    and other.get("verdict") == "pass" and other.get("reviewer", {}).get("vendor")
                    not in (None, o["reviewer"], o["executor"]), "缺本版第二家审查结论")
        current(s, o, dict(cross, input_rev=o["input_rev"]))
        for item in (cross, cross.get("second")):
            if item:
                actor = item["reviewer"]
                b = branch.row(s, actor["task"])
                require(b and b["status"] == "done" and b.get("review_order") == o["id"]
                        and b.get("review_rev") == o["input_rev"] and b["dispatch"] == actor["dispatch"]
                        and b["workspace"] == actor["workspace"] and b["version"] == actor["version"],
                        "原正式审查分支或版本已变")
    validate_settlement(o.get("trial_state"))


def track(s, o, task, q):
    """Link the original coordinator's actual assignment. Dispatch does not prove execution."""
    r = o["same"]
    current(s, o)
    with records(q) as (runs, db):
        b = branch.row(s, task)
        require(b and b["owner"] == r["owner"] and b["created"] >= r["opened"]
                and b.get("dispatch") and b["status"] == "running" and not branch.stopped(s, b)
                and not b.get("review_order"), "需要本版已绑定、可执行的独立任务")
        sid, home = binding(runs, b)
        require(home == r["author"]["home"] and sid not in (r["author"]["sid"], r.get("reader", {}).get("sid"))
                and apart(b["workspace"], r["author"]["workspace"])
                and apart(b["workspace"], r.get("reader", {}).get("workspace")), "派工归属或工作区不符")
        rec = q.session(db, sid)
        require(rec["location"]["executionHostId"] == "local" and PROVIDERS[rec["provider"]] == o["reviewer"]
                and type(rec["lease"]["runtimeFence"]) is int, "缺指定补审会话租约")
        old = o.get("tracking", {}).get("task")
        if old:
            prev = branch.row(s, old)
            require(prev and prev["status"] == "stopped" and prev.get("stop_proof"), "先核实原派工停止")
            require(not o.get("pending_formal") and not journal_verdict(s, o, "formal", runs, db),
                    "原补审已有待登记结果，不能换人")
        s.update(b, "review_link", review_order=o["id"], review_rev=o["input_rev"])
        return dict(stage="accepted", task=task, dispatch=b["dispatch"], version=b["version"], sid=sid,
                    workspace=b["workspace"], fence=rec["lease"]["runtimeFence"], at=state.now())


def progress(s, o, q, runs, db, *, terminal=False):
    t = o["tracking"]
    b = branch.row(s, t["task"])
    require(b and b["dispatch"] == t["dispatch"] and b["version"] == t["version"]
            and b["status"] in ("running", "done") and not b.get("fault")
            and binding(runs, b) == (t["sid"], o["same"]["author"]["home"]), "补审派工异常，请核实")
    rec = q.session(db, t["sid"])
    require(rec["lease"]["runtimeFence"] == t["fence"] and rec["lastTurn"]["outcome"] != "failure",
            "补审租约变化或执行失败，请核实")
    if not b.get("proof") and not terminal:
        require(state.now() - t["at"] < q.WINDOW, "受理后仍无补审证据")
        return "accepted"
    actor, b = worker(q, runs, db, s, t["task"], b["status"], o["same"]["owner"])
    reader = o["same"].get("reader", {})
    require(actor["vendor"] == o["reviewer"] and actor["sid"] != reader.get("sid")
            and apart(actor["workspace"], reader.get("workspace")), "补审模型或隔离条件不符")
    keys = ("artifact", "reason", "verdict") if b["status"] == "done" else ("artifact", "finding")
    result = proof(q, runs, db, actor, b, keys, o["same"]["opened"], formal=formal_packet(o))
    require(result["artifact"] == scope(o)["artifact"] and (b["status"] != "done"
            or result["verdict"] in ("pass", "fail")), "缺本版有效补审结果")
    if terminal:
        return result
    require(state.now() - result["turn"] / 1000 < q.WINDOW,
            "补审无本版近期进展或尚未登记正式结论")
    return "awaiting_review" if b["status"] == "done" else "progress"


def wake(q, o, op, vendor):
    r, world, oid = o["same"], o["world"], o["id"]
    sid = r["author"]["home"]
    key = "cross-review:" + op
    text = (f"【伙伴服务】异模型补审。先执行 partner work show {oid} --world {world} --json，"
            f"仅处理仍在审查中、input_rev={o['input_rev']} 且 same.op={r['op']} 的原工单。"
            f"{vendor} 有可用记录，先核对最新指令、配额、branch 和回执。原协调者按指定审查方安排独立补审，"
            "已派或执行权不明不重派。绑定后用 work track --task 登记受理，进展用 branch progress。"
            "高风险保留两家独立审查。核验产物后用 work review --task 回填。"
            "不得代批、发布或外发。无需回复本消息。")

    if op == r["reminder"]:
        text = "【补审进度待核实】请原协调者核实工单 " + oid + " 的派工、租约和执行回执，仅核实，禁止重派、代批或外发。"

    def valid():
        with state.Store(world, "work") as s:
            cur = s.get(oid)
            if cur["rev"] != o["rev"] or not lease.sending_allowed():
                return False
            current(s, cur)
            return True

    require(valid(), "工单或租约已变")
    with records(q) as (_, db):
        rec = coordinator(q, db, sid, r["owner"])
        require((rec.get("lastTurn") or {}).get("state") == "settled", "待原对话空闲")
        fence = rec["lease"]["runtimeFence"]
        require(type(fence) is int, "原对话租约未知")

    def send():
        # state.once has committed intent. Record the attempt before crossing the RPC boundary.
        with state.Store(world, "work") as s:
            previous = attempts(s, op)
            s.log("wake_attempt", op=op, attempt=len(previous) + 1, fence=fence)
        if state.fake("cross-review", order=oid, operation=op):
            return True, "fake"
        ok = q.oa.say(sid, text, op, expected=fence, still_valid=valid)
        require(ok is True or ok is False, "补审唤醒回执待核对")
        return ok, op if ok else "refused"

    result, _ = state.once(world, key, "cross-review", send, actor="work")
    return result


def attempts(s, op):
    return [e for e in s.history(action="wake_attempt") if e["op"] == op]


def wake_status(s, o, op):
    """Operator inspection only. Do not settle intent or dispatch anything."""
    require(any(op == (e["object"].get("same") or {}).get(key)
                for e in s.history(o["id"], "blind") if e.get("object")
                for key in ("op", "alternate_op", "reminder")), "不是本单补审操作")
    rec = s.receipt("cross-review:" + op) or {}
    history = attempts(s, op)
    return dict(op=op, attempt=len(history), local=rec.get("state", "unsent"),
                platform=runtime().oa.send_status(op), last_attempt=history[-1]["at"] if history else None)


def reconcile(q, world, op, receipt, history):
    """Only an explicit refusal can release an uncertain attempt. Never replay on an empty lookup."""
    local = receipt.get("state")
    require(local or not history, "缺已尝试操作的本地回执，禁止重发")
    if not local or local == "done":
        return
    key = "cross-review:" + op
    status = q.oa.send_status(op)
    if local == "failed" and receipt.get("result") == "refused" and status not in ("accepted", "pending"):
        return
    if status == "accepted":
        state.once(world, key, "cross-review", lambda: (True, "verified"), verify=lambda _: True, actor="work")
        receipt.update(state="done", updated=state.now())
        return
    # The platform table has no attempt number. A refusal may belong to an earlier attempt.
    require(status in ("refused", "rejected") and len(history) == 1, "补审回执未知，禁止重发或换路")
    state.once(world, key, "cross-review", lambda: (False, "refused"), verify=lambda _: False, actor="work")
    receipt.update(state="failed", result="refused")


def poll(q, o, usage):
    """Keep delivery, assignment, observed work and the formal outcome distinct."""
    r, world = o["same"], o["world"]
    tracking = o.get("tracking") or {}
    ops = [r["op"], r["alternate_op"], r["reminder"]]
    with state.Store(world, "work") as s, records(q) as (runs, db):
        current(s, o)
        require(s.get(o["id"])["rev"] == o["rev"], "工单已更新")
        rec = coordinator(q, db, r["author"]["home"], r["owner"])
        receipts = [s.receipt("cross-review:" + op) or {} for op in ops]
        histories = [attempts(s, op) for op in ops]
        if not tracking.get("task"):
            snap = quotas(q, runs, db, s, r["owner"], r["author"]["home"], usage)
    for op, receipt, history in zip(ops, receipts, histories):
        reconcile(q, world, op, receipt, history)
    sent = [i for i in (0, 1) if receipts[i].get("state") == "done"]
    primary = o["reviewer"]
    require(not o.get("veto") or tracking.get("task"), "本版已有否决，需核实返工")
    if tracking.get("task"):
        try:
            with state.Store(world, "work") as s, records(q) as (runs, db):
                return progress(s, o, q, runs, db)
        except state.Refused:
            if not receipts[2]:
                wake(q, o, ops[2], primary)
            raise
    if not sent:
        i = 0 if snap[primary]["available"] else 1
        vendor = primary if not i else next(v for v in snap if v not in (o["executor"], primary))
        if not snap[vendor]["available"]:
            return "waiting_quota"
        require(wake(q, o, ops[i], vendor) in ("done", "already"), "待核实补审唤醒")
        return "delivered"
    # Once delivered, a later unrelated successful turn is not evidence of recovery.
    index = sent[0]
    require(histories[index] and rec.get("lease", {}).get("runtimeFence") == histories[index][-1]["fence"],
            "协调对话租约待核实")
    if (receipts[2] or rec.get("lastTurn", {}).get("outcome") == "failure"
            or state.now() - receipts[index]["updated"] >= q.WINDOW):
        if not receipts[2]:
            wake(q, o, ops[2], primary)
        raise state.Refused("唤醒后未见补审任务，原协调者须核实")
    return "delivered"


def follow():
    """Serialize manual and scheduled checks. One bad row must not starve another."""
    if not lease.sending_allowed():
        raise state.Refused("只读设备不唤醒")
    state.root().mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state.root() / ".cross-review.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        pending, bad = [], []
        for world in state.WORLDS:
            if (state.root() / (world + ".db")).exists():
                with state.Store(world, "work") as s:
                    for o in s.find("order"):
                        trial = o.get("trial_state")
                        if ("same" in o and o["status"] == "review") or (trial and
                                (not isinstance(trial, dict) or trial.get("status") not in ("stopped", "not_started"))):
                            pending.append(o)
        if not pending:
            return
        q, usage = runtime(), None
        for o in pending:
            try:
                with state.Store(o["world"], "work") as s:
                    o = refresh(s, s.get(o["id"]))
                    if (o.get("trial_state") or {}).get("status") == "stop_required":
                        bad.append(o["id"])
                    require("same" not in o or o["same"], "复核记录损坏，请核实")
                    if o["status"] != "review" or not o.get("same"):
                        continue
                if usage is None:
                    usage = q.mp.agy_usage(fresh=True, strict=True) or {}
                stage = poll(q, o, usage)
                why = None
            except (state.Refused, KeyError, ValueError, TypeError, AttributeError, sqlite3.Error, OSError) as exc:
                stage = "blocked"
                why = str(exc) if isinstance(exc, state.Refused) else "补审记录不完整，请原协调者核实"
                bad.append(o["id"])
            with state.Store(o["world"], "work") as s:
                cur = s.get(o["id"])
                if cur["rev"] == o["rev"]:
                    info = cur.get("tracking")
                    t = dict(info if isinstance(info, dict) else {}, stage=stage, reason=why)
                    if t != cur.get("tracking"):
                        s.update(cur, "monitor", tracking=t)
        if bad:
            raise state.Refused("待核对补审或停试：" + "、".join(dict.fromkeys(bad)))
