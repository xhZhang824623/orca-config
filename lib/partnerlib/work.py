"""从目标到交付，跟踪工单、交接、审查和验收证据。

默认由执行方自己核对后提审（2026-12-23 起不再默认要求另一家模型审查）。只有本人明确要求
（clarify --require-cross）时才强制另一家正式审查，以及配套的同模型复核和补审。
高风险开工前必须记下本人对「要不要两家审查」的答复和原话（--require-cross 或 --no-cross，带 --cross-quote）。
"""
import argparse
import json
import textwrap
from collections import Counter
from datetime import datetime

from . import review, state

VENDORS = ("claude", "codex", "agy")
STATES = dict(draft="草稿", clarified="已澄清", running="执行中", review="审查中", rework="返工",
              decide="待拍板", delivered="已交付", verified="已验证", closed="已关闭",
              paused="已暂停", cancelled="已取消")
OPEN = STATES.keys() - {"closed", "cancelled"}
STEPS = {"clarify": ({"draft"}, "clarified"), "start": ({"clarified"}, "running"),
         "submit": ({"running", "rework"}, "review"), "review": ({"review"}, "decide"),
         "rework": ({"decide", "review", "delivered", "verified"}, "rework"),
         "deliver": ({"decide"}, "delivered"), "verify": ({"delivered"}, "verified"),
         "close": ({"verified"}, "closed"), "pause": (OPEN - {"paused"}, "paused"),
         "resume": ("paused", None), "cancel": (OPEN, "cancelled")}
HANDOFF = ("commit", "done", "todo", "next", "external")
ASK_CROSS = "高风险先请示 Neal 要不要两家审查：他说要加 --require-cross，说不要加 --no-cross，都带 --cross-quote '<他的原话>'"


def _cross_answer(o, a, risk):
    """High risk: Neal's own answer on a two-family review, with his words. Low and medium are unaffected."""
    want = True if a.require_cross else False if a.no_cross else None
    if want is not None and a.require_cross and a.no_cross:
        raise state.Refused("--require-cross 和 --no-cross 只能选一个")
    if risk != "high":
        if a.no_cross or a.cross_quote:
            raise state.Refused("只有高风险需要请示两家审查")
        return {}
    if want is None or not a.cross_quote:
        if o.get("cross_answer"):
            return {}
        raise state.Refused(ASK_CROSS)
    return dict(require_cross=want, cross_answer=dict(want=want, quote=a.cross_quote, at=state.now()))


def _date(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        raise argparse.ArgumentTypeError("请写日期和时间，如 2027-01-04 09:00")


def _say(line):
    print(textwrap.fill(line, width=60))


def turn_items(world):
    with state.Store(world, "work") as s:
        items = []
        for o in s.find("order", OPEN):
            why = {"draft": "请确认验收标准", "decide": o.get("why", "请拍板")}.get(o["status"])
            if o["status"] == "paused" and o["review_on"] <= state.now():
                why = "暂停到期，请复查"
            if o.get("needs_recheck"):
                why = "原决定已变，请复核"
            if why:
                items.append(dict(id=o["id"], title=o["title"], why=why, world=world))
        return items


def _new(s, a):
    for oid in a.cites:
        decision = s.get(oid)
        if decision["kind"] != "decision" or decision["status"] != "chosen":
            raise state.Refused("请引用本世界已拍板的决定")
    data = dict(acceptance=a.accept, due=a.due, group=a.group)
    goal = s.add("goal", a.goal, "open", **data)
    return s.add("order", a.title, "draft", goal=a.goal, goal_id=goal["id"], cites=a.cites,
                 input_rev=1, rework=0, **data)


def _supersede(s, old, new):
    before, after = s.get(old), s.get(new)
    if old == new or any(o["kind"] != "decision" or o["status"] != "chosen" for o in (before, after)):
        raise state.Refused("需要本世界两条不同且有效的决定")
    s.update(before, "supersede", status="superseded", superseded_by=new)
    s.update(after, "replace", replaces=[*after.get("replaces", []), old])
    affected = []
    for o in s.find("order", OPEN) + s.find("commitment", ("open", "waiting")):
        if old not in o.get("cites", []) and old != (o.get("trial_state") or {}).get("decision"):
            continue
        changes = dict(needs_recheck=True, cites=[new if c == old else c for c in o["cites"]])
        if o["kind"] == "order":
            o = review.observe(s, o)
            changes.update(_invalidate(o, "原决定已替换"))
            if o.get("same"):
                changes.update(same=None, last_same=o["same"])
            if o["status"] in ("decide", "delivered", "verified"):
                changes.update(status="review")
            if o.get("resume_to") in ("decide", "delivered", "verified"):
                changes.update(resume_to="review")
        affected.append(s.update(o, "recheck", **changes))
    return affected


def _invalidate(o, reason):
    return dict(input_rev=o["input_rev"] + 1, handoff_ready=False, verdict=None, cross=None,
                reviewed_by=None, reason=None, why=None, review_scope=None, approved_at=None,
                approval_quote=None, delivery_scope=None, review_required=review.strict(o),
                submitted=state.now(), tracking=None, pending_formal=None, invalid_comparison=None,
                **review.end_trial(o, reason))


def _evidence(s, order):
    now = state.now()
    evidence = s.find("evidence", order_id=order["id"])
    for e in evidence:
        e["valid"] = (e["input_rev"] == order["input_rev"] and e.get("scope") == review.scope(order)
                      and (not review.strict(order) or bool(e.get("receipt")))
                      and (e.get("valid_until") is None or e["valid_until"] > now))
    return evidence


def _failed(s, o):
    if o["rework"] < 2:
        return dict(status="rework", rework=o["rework"] + 1, input_rev=o["input_rev"] + 1)
    why = "返工超过 2 次"
    s.log("extra_call", order_id=o["id"], reason=why)
    return dict(status="decide", why=why)


def _edit(s, o, a):
    cmd, status = a.cmd, o["status"]
    trial = o.get("trial_state") or {}
    if cmd in ("trial-stop", "trial-unused"):
        return review.settle_trial(s, o, a)
    if status not in OPEN:
        raise state.Refused("这份工单已经结束")
    veto = o.get("veto")
    if veto and cmd in ("trial", "trial-run", "track", "blind", "retest", "compare", "review", "submit"):
        registering = ((cmd == "compare" and veto["kind"] == "same")
                       or (cmd == "review" and a.verdict == "fail" and veto["kind"] == "formal"))
        if not registering or a.task != veto["task"] or review.scope(o) != veto["scope"]:
            raise state.Refused("已有本版否决，先核实处置、返工换版、重新审查")
    if o.get("unresolved_review") and cmd in ("trial", "trial-run", "track", "retest", "review", "blind", "compare"):
        raise state.Refused("原复核证据待核实，禁止另路放行")
    if cmd in ("trial", "trial-run") and (o.get("pending_formal")
            or (o.get("tracking") or {}).get("stage") in ("blocked", "awaiting_review")):
        raise state.Refused("补审已有结果或异常待核实，不得申请或启动试用")
    if cmd == "revoke-trial":
        changes = review.end_trial(o, "本人撤回试用")
        if a.confirmed_by != "neal" or not changes:
            raise state.Refused("需要本人原话和本版有效试用资格")
        return s.update(o, cmd, note=a.quote, **changes)
    if cmd == "trial-run":
        if status != "review" or trial.get("status") != "eligible" or not o.get("same"):
            raise state.Refused("请先取得本版有效试用资格")
        receipt = review.execution(s, o, a.task, "trial-run", trial, trial["at"], **review.lineage(trial))
        return s.update(o, cmd, same=dict(o["same"], stage="running"),
                        trial_state=dict(trial, status="running", run=receipt))
    if cmd == "track":
        if status != "review" or not o.get("same"):
            raise state.Refused("缺待补审记录")
        return s.update(o, cmd, tracking=review.track(s, o, a.task, review.runtime()))
    if cmd == "handoff":
        data = {k: getattr(a, k) for k in HANDOFF}
        if data["commit"] in o.get("rejected_artifacts", []):
            raise state.Refused("否决产物不得复用，需提交返工后的新产物")
        if data["commit"] != o.get("handoff", data)["commit"] and (o.get("same") or o.get("verdict")
                or o.get("review_scope") or o.get("cross") or o.get("delivery_scope")) and status != "rework":
            raise state.Refused("产物已变，先恢复工单并登记返工，重新提审")
        return s.update(o, cmd, handoff=data, handoff_ready=True)
    if cmd == "evidence":
        if not 1 <= a.line <= len(o["acceptance"]):
            raise state.Refused("没有这一条验收标准")
        if a.input_rev is not None and a.input_rev != o["input_rev"]:
            raise state.Stale("输入已经变了，请重新取证")
        if not o.get("handoff"):
            raise state.Refused("先交接产物")
        receipt = None
        if review.strict(o):
            if not a.task or not o.get("cross") or status != "delivered":
                raise state.Refused("需要已交付版本的逐项执行任务")
            receipt = review.execution(s, o, a.task, "acceptance", o["cross"], o["approved_at"], line=a.line)
            if receipt["observation"] != a.source:
                raise state.Refused("请引用本轮实际观察结果")
        s.add("evidence", o["acceptance"][a.line - 1], "recorded", order_id=o["id"], line=a.line,
              source=a.source, valid_until=a.valid_until, input_rev=o["input_rev"], scope=review.scope(o), receipt=receipt)
        return s.update(o, cmd)
    if cmd == "extra-call":
        s.log("extra_call", order_id=o["id"], reason=a.reason)
        return o

    if cmd in ("blind", "retest", "compare", "trial"):
        if status != "review" or not o.get("handoff_ready"):
            raise state.Refused("请提审并写本次交接记录")
        if cmd == "blind":
            r = review.begin(s, o, a, a.runtime, a.usage)
        elif not o.get("same"):
            raise state.Refused("请先核实单模型额度并登记本轮复核")
        elif cmd == "trial":
            r = review.trial(s, o, a, a.runtime, a.usage)
        else:
            r = review.examine(s, o, a, review.runtime())
            if veto and r["stage"] != "fail":
                raise state.Refused("原复核已否决，不能改登记为通过")
        if r["stage"] == "fail":
            return s.update(o, cmd, same=None, last_same=r, handoff_ready=False,
                            veto=veto or review.veto(o, a.task, "same", r["compared"]), **_failed(s, o))
        if cmd == "trial":
            active = dict(r["trial"], status="eligible", scope=r["scope"], owner=r["owner"],
                          author=r["author"], input_rev=r["input_rev"], artifact=r["artifact"])
            return s.update(o, cmd, same=r, trial_state=active)
        return s.update(o, cmd, same=r, review_required=True, invalid_comparison=None)

    allowed, target = STEPS[cmd]
    disposition = cmd == "rework" and status == "rework" and veto
    if status not in allowed and not disposition:
        raise state.Refused(f"工单还在「{STATES[status]}」，不能这样改")
    if status in ("running", "review", "paused") and not o.get("handoff_ready"):
        raise state.Refused("请先写本次交接记录")
    changes = {"handoff_ready": cmd == "pause" and o.get("handoff_ready", False)}
    if cmd == "clarify":
        if a.confirmed_by != "neal":
            raise state.Refused("请你本人确认验收标准")
        changes.update(confirmed_by=a.confirmed_by, quote=a.quote, confirmed_at=state.now())
        if a.risk == "high" and not (a.require_cross or a.no_cross):
            raise state.Refused(ASK_CROSS)
        answer = _cross_answer(o, a, a.risk)
        if a.risk or a.require_cross:
            changes.update(risk=a.risk, require_cross=a.require_cross)
        changes.update(answer)
    elif cmd == "start":
        if o.get("risk") == "high":
            # Orders started before 2026-12-23 already passed this step and are not touched.
            changes.update(_cross_answer(o, a, "high"))
            o = dict(o, **changes)
        elif a.require_cross or a.no_cross or a.cross_quote:
            raise state.Refused("只有高风险在开工时补记两家审查的请示")
        if review.cross_requested(o) and a.reviewer in (None, a.executor):
            raise state.Refused("本人要求异模型审查，请用 --reviewer 指定另一家")
        changes.update(executor=a.executor, reviewer=a.reviewer or a.executor)
    elif cmd == "submit":
        if o.get("rejected_artifacts") and (not o.get("handoff_ready")
                or o["handoff"]["commit"] in o["rejected_artifacts"]):
            raise state.Refused("需先交接返工后的新产物")
        changes.update(submitted=state.now(), verdict=None, cross=None, review_scope=None, reviewed_by=None, tracking=None)
    elif cmd == "review":
        if a.by not in review.reviewers(o):
            raise state.Refused("只能由指定的审查方给结论" if review.strict(o) else "只能由执行方或指定的审查方给结论")
        if review.strict(o):
            if not a.task or (not o.get("same") and not (a.author_task and a.owner)):
                raise state.Refused("请附实际审查任务和作者派工")
            if (o.get("tracking") or {}).get("task") not in (None, a.task):
                raise state.Refused("先核对已接手的补审任务")
            runtime = review.runtime()
            cross = review.examine(s, o, a, runtime)
            if o.get("risk") == "high" and a.verdict == "pass":
                if not a.second_task:
                    raise state.Refused("高风险还要另一家独立审查")
                cross["second"] = review.examine(s, o, a, runtime, second=True)
                if any(cross["second"]["reviewer"][k] == cross["reviewer"][k] for k in ("sid", "workspace", "task")) \
                        or not review.apart(cross["second"]["reviewer"]["workspace"], cross["reviewer"]["workspace"]):
                    raise state.Refused("高风险两路审查须独立")
            changes.update(same=None, cross=cross, review_required=True)
            if a.verdict == "fail":
                changes["veto"] = veto or review.veto(o, a.task, "formal", cross)
            if o.get("same"):
                past = o.get("last_same") or {}
                saved = (past if a.verdict == "fail" and past.get("trial") and past.get("op") == o["same"]["op"]
                         else o["same"])
                changes.update(last_same=saved, tracking=dict(stage="completed", task=a.task, at=state.now()))
        elif a.task or a.second_task:
            raise state.Refused("只有已登记的补审使用复核任务参数")
        changes.update(verdict=a.verdict, reason=a.reason, reviewed_by=a.by, pending_formal=None)
        if a.verdict == "pass":
            changes.update(why="审查通过，请拍板", review_scope=review.scope(o), needs_recheck=None)
            if trial.get("status") == "eligible":
                changes.update(review.end_trial(o, "正式审查结束，核实未启用或停试"))
                changes.update(same=None)
        else:
            changes.update(review.end_trial(o, "正式审查未通过"))
            changes.update(same=None)
            changes.update(_failed(s, o))
            target = changes.pop("status")
    elif cmd in ("deliver", "rework"):
        if a.confirmed_by != "neal":
            raise state.Refused("请记录本人拍板的原话")
        if cmd == "deliver":
            review.validate_pass(s, o)
            changes.update(approved_at=state.now(), approval_quote=a.quote, delivery_scope=review.scope(o))
        else:
            if not disposition:
                changes.update(_invalidate(o, "已登记返工"), rework=o["rework"] + 1)
            changes.update(rework_quote=a.quote, same=None, pending_formal=None, unresolved_review=None,
                           invalid_comparison=None, veto=None)
            if veto:
                changes.update(rejected_artifacts=[*o.get("rejected_artifacts", []), veto["scope"]["artifact"]],
                               disposition=dict(veto=veto, quote=a.quote, at=state.now()))
            if o.get("same"):
                changes["last_same"] = o["same"]
    elif cmd == "pause":
        changes.update(review.end_trial(o, "工单已暂停"))
        changes.update(keep=a.keep, review_on=a.review_on, resume_to=status)
    elif cmd == "cancel":
        changes.update(review.end_trial(o, "工单已取消"))
        if o.get("same"):
            changes.update(same=None, last_same=o["same"])
    elif cmd == "resume":
        target = o["resume_to"]
        changes.update(keep=None, review_on=None, resume_to=None)
    elif cmd in ("verify", "close"):
        review.validate_pass(s, o)
        if o.get("delivery_scope") != review.scope(o):
            raise state.Refused("本版尚未交付")
        covered = {e["line"] for e in _evidence(s, o) if e["valid"]}
        missing = [i for i in range(1, len(o["acceptance"]) + 1) if i not in covered]
        if missing:
            raise state.Refused("缺有效证据的验收项：" + "、".join(map(str, missing[:10])))
        changes.update(needs_recheck=None)
        if cmd == "close" and trial.get("status") == "running":
            raise state.Refused("请先核实停试、影响及回退后关闭")
    if target not in OPEN:
        s.update(s.get(o["goal_id"]), cmd, status=target)
    return s.update(o, cmd, status=target, **changes)


def _stats(s, since, until):
    if since > until:
        raise state.Refused("开始日期不能晚于结束日期")
    decisions, reasons = {}, Counter()
    calls = sum(e["at"] <= until for e in s.history(action="extra_call", since=since))
    for e in s.history(action="review", since=since):
        if e["at"] > until:
            continue
        o = e.get("object")
        if o and o["kind"] == "order":
            if o["status"] == "decide":
                decisions.setdefault(o["id"], o)
            else:
                reasons[o["reason"]] += 1
    n = len(decisions)
    lead = sum(o["updated"] - o["created"] for o in decisions.values()) / n if n else None
    rate = sum(o["rework"] == 0 for o in decisions.values()) / n if n else None
    return dict(samples=n, lead_seconds=lead, first_pass_rate=rate, rework_reasons=reasons, extra_calls=calls)


def _run(a):
    if "" in vars(a).values() or (a.cmd == "new" and not all(a.accept)):
        raise state.Refused("内容不能为空")
    if a.cmd == "wake-status":
        with state.Store(a.world, "work") as s:
            result = review.wake_status(s, s.get(a.id), a.op)
        print(json.dumps(result, ensure_ascii=False))
        return
    if a.cmd in ("blind", "trial"):
        state.check_world(a.world)
        if a.cmd == "blind":
            with state.Store(a.world, "work") as s:
                o = s.get(a.id)
            if o["kind"] == "order" and not review.same_review_allowed(o):
                raise state.Refused("本单没有本人要求的异模型审查，不用同模型复核，自己核对后提审即可")
        a.runtime = review.runtime()
        a.usage = a.runtime.mp.agy_usage(fresh=True, strict=True)
    if getattr(a, "id", None):
        with state.Store(a.world, "work") as s:
            o = s.get(a.id)
            if o["kind"] == "order":
                o = review.refresh(s, o)
                if a.cmd == "review":
                    review.observe_submission(s, o, a)
    with state.Store(a.world, "work") as s:
        if a.cmd == "new":
            result = _new(s, a)
        elif a.cmd == "supersede":
            result = _supersede(s, a.old, a.new)
        elif a.cmd == "stats":
            result = _stats(s, a.since, a.until if a.until is not None else state.now())
        else:
            o = s.get(a.id)
            if o["kind"] != "order":
                raise state.Refused("请指定工单")
            o = review.refresh(s, o)
            if a.rev is not None and a.rev != o["rev"]:
                raise state.Stale("工单刚被改过，请重新读一遍")
            if a.cmd == "show":
                result = dict(o, evidence=_evidence(s, o))
                if o.get("handoff"):
                    result["formal_packet"] = review.formal_packet(o)
                if o.get("same"):
                    result["packet"] = review.packet(o)
                    result["follow_up"] = {
                        key: (s.receipt("cross-review:" + o["same"].get(key, "")) or {}).get("state", "pending")
                        for key in ("op", "alternate_op", "reminder")}
            else:
                result = _edit(s, o, a)
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    elif a.cmd == "supersede":
        for o in result:
            _say("待复核 " + o["title"][:24])
        if not result:
            print("没有待复核的事项")
    elif a.cmd == "stats":
        if result["samples"]:
            print(f"平均交付周期 {result['lead_seconds'] / 3600:.1f} 小时")
            print(f"一次通过率 {result['first_pass_rate']:.0%}")
        else:
            print("交付周期和一次通过率没有样本")
        for why, count in result["rework_reasons"].items():
            _say(f"返工 {count} 次，{why}")
        if result["samples"] or result["extra_calls"]:
            print(f"额外介入 {result['extra_calls']} 次")
    else:
        if a.cmd == "resume":
            h = result["handoff"]
            _say("不要重复，已执行的外部动作：" + h["external"])
            for label, key in zip(("提交", "已做", "未做", "下一步"), HANDOFF):
                _say(label + "：" + h[key])
        _say(f"{result['title'][:24]} · {STATES[result['status']]}")
        if a.cmd == "new":
            print(result["id"])
        if result.get("same"):
            _say("同模型复核 · " + review.STAGES[result["same"]["stage"]] + " · 待异模型补审，尚未正式通过")
        if result.get("trial_state", {}).get("status") == "stop_required":
            _say(result["trial_state"]["responsibility"])
        if a.cmd == "show":
            _say("目标：" + result["goal"])
            for n, item in enumerate(result["acceptance"], 1):
                _say(f"{n}. {item}")
                for e in result["evidence"]:
                    if e["line"] == n:
                        _say(("有效证据：" if e["valid"] else "失效证据：") + e["source"])
        if result.get("needs_recheck"):
            print("原决定已变，请复核")
        if result["status"] == "decide":
            _say(result["why"])


def register(sub):
    area = sub.add_parser("work", description="新建 → 确认 → 开工 → 提审 → 核对 → 拍板交付 → 验证 → 关闭")
    commands = area.add_subparsers(dest="cmd", required=True)

    def command(name, *required, order=True):
        p = commands.add_parser(name)
        p.set_defaults(run=_run)
        p.add_argument("--world", required=True)
        p.add_argument("--json", action="store_true")
        if order:
            p.add_argument("id")
            p.add_argument("--rev", type=int, help="只修改这个版本")
        for key in required:
            p.add_argument("--" + key, required=True, type=str.strip)
        return p

    p = command("new", "title", "goal", order=False)
    p.add_argument("--accept", action="append", required=True, type=str.strip)
    p.add_argument("--due", type=_date)
    p.add_argument("--group", type=str.strip)
    p.add_argument("--decision", "--cite", dest="cites", action="append", default=[])
    command("show")
    p = command("clarify", "confirmed-by", "quote")
    p.add_argument("--risk", choices=("low", "medium", "high"))
    p.add_argument("--require-cross", action="store_true",
                   help="只在本人明确要求另一家模型审查时加；默认不需要。加了就强制另一家正式审查，不适用试用例外")

    def ask_cross(p, start=False):
        if start:
            p.add_argument("--require-cross", action="store_true", help="高风险：请示后 Neal 说要两家审查")
        p.add_argument("--no-cross", action="store_true", help="高风险：请示后 Neal 说不要两家审查，按默认自查")
        p.add_argument("--cross-quote", type=str.strip, help="高风险必填：Neal 对「要不要两家审查」的原话")
    ask_cross(p)
    p = command("start")
    ask_cross(p, start=True)
    p.add_argument("--executor", required=True, choices=VENDORS)
    p.add_argument("--reviewer", choices=VENDORS,
                   help="本人要求异模型时必填另一家；默认不填，由执行方自己核对")
    command("handoff", *HANDOFF)
    command("submit")
    command("blind", "owner", "author-task").description = "仅本人要求异模型审查的工单：只剩作者模型有额度时登记同模型复核"
    command("retest", "task")
    command("compare", "task")
    command("trial", "decision", "quote", "rollback", "rollback-proof")
    command("trial-run", "task")
    command("revoke-trial", "confirmed-by", "quote")
    command("trial-stop", "task", "impact").add_argument("--run-task", help="补录此前未登记的实际运行，仅用于停试核实")
    command("trial-unused", "task", "impact")
    command("track", "task")
    command("wake-status", "op").description = "只查本单操作号、尝试次数及回执，不发送或改写结论"
    commands.add_parser("follow-up", help="定时核对待补审额度并唤醒原协调对话").set_defaults(run=lambda _: review.follow())
    p = command("review", "reason")
    p.add_argument("--owner")
    p.add_argument("--author-task")
    p.add_argument("--task", help="待补审时必填异模型审查任务")
    p.add_argument("--second-task", help="高风险补审还需另一家审查任务")
    p.add_argument("--by", required=True, choices=VENDORS, help="执行方自查写执行方；本人要求异模型时写指定的审查方")
    p.add_argument("--verdict", required=True, choices=("pass", "fail"))
    command("deliver", "confirmed-by", "quote")
    command("rework", "confirmed-by", "quote")
    p = command("evidence", "source")
    p.add_argument("--task")
    p.add_argument("--line", required=True, type=int)
    p.add_argument("--valid-until", type=_date)
    p.add_argument("--input-rev", type=int)
    for name in ("verify", "close", "cancel", "resume"):
        command(name)
    command("pause", "keep").add_argument("--review-on", required=True, type=_date)
    command("extra-call", "reason")
    command("supersede", "old", "new", order=False)
    p = command("stats", order=False)
    p.add_argument("--since", type=_date, default=0)
    p.add_argument("--until", type=_date)
