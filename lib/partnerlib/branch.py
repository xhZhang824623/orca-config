"""逐路跟踪后台任务、最新要求、执行权、内容证据与超时。"""

import json

from . import state
from .change import allowed, require

ACTOR = "quota-recovery"


def row(s, task):
    rows = s.find("branch", task=task)
    return rows[0] if rows else None


def plan(world, by, task, owner, quote, work, dispatch=None, job=None, interval=1500):
    require(allowed(by, world) and allowed(owner, world), "归属不匹配")
    require(task and quote.strip() and work and interval >= 60, "缺少原任务、要求、工作区或检查间隔")
    with state.Store(world, by) as s:
        if job:
            j = s.get(job)
            require(j["kind"] == "job" and j["status"] == "doing", "不属于在办事项")
        old = row(s, task)
        if old:
            require(
                (old["owner"], old["title"], old["workspace"]) == (owner, quote.strip(), work),
                "已有任务，请按版本改动",
            )
            return old
        return s.add(
            "branch",
            quote,
            "running",
            task=task,
            owner=owner,
            workspace=work,
            dispatch=dispatch,
            job=job,
            version=1,
            interval=interval,
            last=state.now(),
        )


def stopped(s, b):
    return b["status"] in ("stopping", "stopped", "done") or (
        b.get("job") and s.get(b["job"])["status"] != "doing"
    )


def clear_fault(s, b):
    """A new execution (bound) or a finished task ends the interruption. A progress note never does: on 2026-12-25
    a coordinator's note two minutes after a Fable limit closed the fault while the worker stood still."""
    if b.get("fault"):
        seconds = state.now() - b["fault"]
        s.log("recovery_result", task=b["task"], fault=b["fault"], cause=b.get("cause", "quota"), seconds=seconds,
              late=seconds > 600)
    return dict(fault=None, cause=None)


def update(s, b, op, version, note, dispatch=None):
    require(b and b["version"] == version, "原任务不存在或要求已变化")
    require(s.actor in ("assistant", b["owner"]), "只有负责人和总助手能更新")
    require(note.strip(), "缺少原话或证据")
    t = state.now()
    if op == "stopped":
        require(s.actor == b["owner"], "请原负责人核实进程")
        require(b["status"] == "stopping", "先登记停止请求")
        return s.update(b, op, status="stopped", stop_proof=note)
    if op == "stop" and b["status"] in ("stopping", "stopped"):
        return b
    require(not stopped(s, b), "已停止、已完结或父任务不可执行")
    if op in ("stop", "amend"):
        return s.update(
            b,
            op,
            status="stopping" if op == "stop" else "changed",
            version=version + 1,
            instruction=note,
            proof=None,
            claim=None,
        )
    require(s.actor == b["owner"], "只由原负责人执行")
    if op == "released":
        require(dispatch and b.get("dispatch") == dispatch, "核对原派工编号")
        require(b["status"] != "starting", "新派工回执不明，请先核实")
        return s.update(b, op, status="ready", release=note, claim=None)
    if op == "reset-claim":
        require(
            b.get("claim") and b["status"] == "starting" and len(note.strip()) >= 10,
            "需要查实未创建新派工的证据",
        )
        return s.update(
            b, "not_dispatched", status="ready" if b.get("dispatch") else "running", claim=None, note=note
        )
    if op == "bound":
        require(
            dispatch and b["status"] in ("running", "starting") and dispatch != b.get("dispatch"),
            "请核实新派工",
        )
        require(not b.get("dispatch") or b.get("claim"), "尚未取得执行权")
        return s.update(b, op, status="running", dispatch=dispatch, release=None, claim=None, started=t,
                        **clear_fault(s, b))
    require(b["status"] not in ("starting", "ready"), "先绑定已开始的派工")
    require(not b.get("dispatch") or dispatch == b["dispatch"], "派工已更新")
    require(
        len(note.strip()) >= 6 and note.strip() not in ("进程运行中", "已收到接手请求"),
        "写明实际产物及核对结果",
    )
    return s.update(
        b,
        op,
        status="done" if op == "done" else "running",
        proof=note,
        last=t,
        stalled=None,
        **(clear_fault(s, b) if op == "done" else {}),
    )


def lookup(task):
    if not task:
        return
    found = []
    for w in sorted(state.WORLDS):
        if not (state.root() / (w + ".db")).exists():
            continue
        with state.Store(w, "branch") as s:
            b = row(s, task)
            if b:
                found.append((w, b))
    require(len(found) <= 1, "任务归属冲突")
    return found[0] if found else None


def guard(task, dispatch=None, version=None, workspace=None, claim=False, fault=None, cause="quota"):
    hit = lookup(task)
    if not hit:
        require(not claim or version is None, "缺少已登记的任务")
        return True
    with state.Store(hit[0], "branch") as s:
        b = row(s, task)
        if stopped(s, b):
            return False
        if fault and not b.get("fault"):
            b = s.update(b, "interrupted", fault=fault, cause=cause)
        if claim:
            require(version == str(b["version"]), "重读最新要求后用 --partner-version")
            require(b["workspace"] == str(workspace).removeprefix("id:"), "工作区发生变化")
            require(not b.get("claim"), "执行权已被取走，先核实上次启动")
            if b.get("dispatch"):
                require(dispatch == b["dispatch"] and b["status"] == "ready", "旧执行未确认停止")
            s.update(b, "claim", status="starting", claim=state.now())
        return True


def open_orders(task=None, text=""):
    """Open work orders this Task belongs to, or whose number (or-…) stands in `text`, the worker's instructions.
    Without either: every open order."""
    for world in sorted(state.WORLDS):
        if not (state.root() / (world + ".db")).exists():
            continue
        with state.Store(world, ACTOR) as s:
            for o in s.find("order"):
                if o["status"] not in ("superseded", "closed", "cancelled") and (
                        not task and not text or task and task in json.dumps(o, ensure_ascii=False)
                        or text and o["id"] in text):
                    yield o


def other_side(task=None, text="", asked=None):
    """Families ("claude", "agy", "codex") that may not take this work: Neal asked for a review by another family, and
    they are the other side of it. `asked`: the family wanted for a worker whose Task does not exist yet."""
    barred = set()
    for o in open_orders(task, text):
        if not o.get("require_cross"):
            continue
        if task and task in json.dumps(o, ensure_ascii=False):
            author = ((o.get("same") or {}).get("author") or {}).get("task")
            barred.add(o.get("reviewer") if task == author else o.get("executor"))
        elif task or text:
            barred |= {o.get("executor"), o.get("reviewer")} - {asked}
        elif asked != o.get("executor"):         # maybe a reviewer for this order: keep it off the author's family
            barred.add(o.get("executor"))
    return barred - {None}


def takeover(task, evidence):
    """quota-recovery takes the execution right of an interrupted task before it starts the replacement, so the
    coordinator cannot start a second one. False: not registered here, nothing to hold. Refused: stopped, finished,
    or someone is starting it right now."""
    hit = lookup(task)
    if not hit:
        return False
    with state.Store(hit[0], ACTOR) as s:
        b = row(s, task)
        require(not stopped(s, b), "任务已停或已完成")
        require(not b.get("claim") or b.get("claimed_by") == ACTOR, "执行权已被取走，先核实上次启动")
        s.update(b, "takeover", status="starting", release=evidence, claim=state.now(), claimed_by=ACTOR)
    return True


def handed(task, dispatch, note, asked=False):
    """After takeover(): bind the replacement, or (dispatch=None) give the right back for a normal worker-start.
    asked=True: the owner's chat started it with the command quota-recovery gave it, so the claim is worker-start's."""
    hit = lookup(task)
    if not hit:
        return
    with state.Store(hit[0], ACTOR) as s:
        b = row(s, task)
        if b.get("claimed_by") != ACTOR and not (asked and dispatch and b.get("claim")):
            return
        if dispatch:
            s.update(b, "bound", status="running" if b["status"] == "starting" else b["status"], dispatch=dispatch,
                     release=None, claim=None, claimed_by=None, started=state.now(), note=note, **clear_fault(s, b))
        else:
            s.update(b, "not_dispatched", status="ready" if b["status"] == "starting" else b["status"], claim=None,
                     claimed_by=None, note=note)


def stats():
    now = state.now()
    events = []
    stalled = 0
    for w in sorted(state.WORLDS):
        with state.Store(w, "branch") as s:
            events.extend(s.history(action="recovery_result", since=now - 604800))
            for b in s.find("branch"):
                if stopped(s, b):
                    continue
                if now - b["last"] > b["interval"]:
                    stalled += 1
                if b.get("fault"):
                    events.append(dict(late=now - b["fault"] > 600))
    return dict(
        total=len(events),
        verified=sum("seconds" in e and not e["late"] for e in events),
        late=sum(bool(e["late"]) for e in events),
        checkpoints_due=stalled,
    )


def dispatch(a):
    require(allowed(a.by, a.world), "入口无此领域权限")
    if a.action == "stats":
        return stats()
    if a.action == "plan":
        return plan(a.world, a.by, a.task, a.owner, a.note, a.workspace, a.dispatch, a.job, a.interval)
    with state.Store(a.world, a.by) as s:
        if a.action == "list":
            return [b for b in s.find("branch") if a.by in ("assistant", b["owner"])]
        return update(s, row(s, a.task), a.action, a.version, a.note, a.dispatch)


def register(sub):
    p = sub.add_parser("branch", description=__doc__)
    p.add_argument("--by", required=True)
    p.add_argument("--world", choices=sorted(state.WORLDS), required=True)
    ps = p.add_subparsers(dest="action", required=True)
    for op in (
        "plan",
        "list",
        "stats",
        "stop",
        "stopped",
        "amend",
        "released",
        "bound",
        "reset-claim",
        "progress",
        "done",
    ):
        q = ps.add_parser(op)
        if op not in ("list", "stats"):
            q.add_argument("task")
            q.add_argument("--note", required=True)
            q.add_argument("--dispatch")
            if op == "plan":
                q.add_argument("--owner", required=True)
                q.add_argument("--workspace", required=True)
                q.add_argument("--job")
                q.add_argument("--interval", type=int, default=1500)
            else:
                q.add_argument("--version", type=int, required=True)
        q.set_defaults(run=lambda a: print(json.dumps(dispatch(a), ensure_ascii=False)))
