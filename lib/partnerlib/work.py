"""从目标到交付，跟踪工单、交接、审查和验收证据。"""
import argparse
import json
import textwrap
from collections import Counter
from datetime import datetime

from . import state

VENDORS = ("claude", "codex", "agy")
STATES = dict(draft="草稿", clarified="已澄清", running="执行中", review="审查中", rework="返工",
              decide="待拍板", delivered="已交付", verified="已验证", closed="已关闭",
              paused="已暂停", cancelled="已取消")
OPEN = STATES.keys() - {"closed", "cancelled"}
STEPS = {"clarify": ({"draft"}, "clarified"), "start": ({"clarified"}, "running"),
         "submit": ({"running", "rework"}, "review"), "review": ({"review"}, "decide"),
         "rework": ({"decide"}, "rework"),
         "deliver": ({"decide"}, "delivered"), "verify": ({"delivered"}, "verified"),
         "close": ({"verified"}, "closed"), "pause": (OPEN - {"paused"}, "paused"),
         "resume": ("paused", None), "cancel": (OPEN, "cancelled")}
HANDOFF = ("commit", "done", "todo", "next", "external")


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
        if old not in o.get("cites", []):
            continue
        changes = dict(needs_recheck=True, cites=[new if c == old else c for c in o["cites"]])
        if o["kind"] == "order":
            changes.update(input_rev=o["input_rev"] + 1, handoff_ready=False)
            if o["status"] == "verified":
                changes.update(status="delivered")
            if o.get("resume_to") == "verified":
                changes.update(resume_to="delivered")
        affected.append(s.update(o, "recheck", **changes))
    return affected


def _evidence(s, order):
    now = state.now()
    evidence = s.find("evidence", order_id=order["id"])
    for e in evidence:
        e["valid"] = e["input_rev"] == order["input_rev"] and (e.get("valid_until") is None or e["valid_until"] > now)
    return evidence


def _edit(s, o, a):
    cmd, status = a.cmd, o["status"]
    if status not in OPEN:
        raise state.Refused("这份工单已经结束")
    if cmd == "handoff":
        data = {k: getattr(a, k) for k in HANDOFF}
        return s.update(o, cmd, handoff=data, handoff_ready=True)
    if cmd == "evidence":
        if not 1 <= a.line <= len(o["acceptance"]):
            raise state.Refused("没有这一条验收标准")
        if a.input_rev is not None and a.input_rev != o["input_rev"]:
            raise state.Stale("输入已经变了，请重新取证")
        s.add("evidence", o["acceptance"][a.line - 1], "recorded", order_id=o["id"], line=a.line,
              source=a.source, valid_until=a.valid_until, input_rev=o["input_rev"])
        return s.update(o, cmd)
    if cmd == "extra-call":
        s.log("extra_call", order_id=o["id"], reason=a.reason)
        return o

    allowed, target = STEPS[cmd]
    if status not in allowed:
        raise state.Refused(f"工单还在「{STATES[status]}」，不能这样改")
    if status in ("running", "review", "paused") and not o.get("handoff_ready"):
        raise state.Refused("请先写本次交接记录")
    changes = {"handoff_ready": cmd == "pause" and o.get("handoff_ready", False)}
    if cmd == "clarify":
        if a.confirmed_by != "neal":
            raise state.Refused("请你本人确认验收标准")
        changes.update(confirmed_by=a.confirmed_by, quote=a.quote, confirmed_at=state.now())
    elif cmd == "start":
        if a.executor == a.reviewer:
            raise state.Refused("执行和审查要由不同厂商负责")
        changes.update(executor=a.executor, reviewer=a.reviewer)
    elif cmd == "review":
        if a.by != o["reviewer"]:
            raise state.Refused("只能由指定的审查方给结论")
        changes.update(verdict=a.verdict, reason=a.reason, reviewed_by=a.by)
        if a.verdict == "pass":
            changes.update(why="审查通过，请拍板")
        elif o["rework"] < 2:
            target = "rework"
            changes.update(rework=o["rework"] + 1, input_rev=o["input_rev"] + 1)
        else:
            changes.update(why="返工超过 2 次")
            s.log("extra_call", order_id=o["id"], reason=changes["why"])
    elif cmd in ("deliver", "rework"):
        if a.confirmed_by != "neal":
            raise state.Refused("请记录本人拍板的原话")
        if cmd == "deliver":
            if o.get("verdict") != "pass" or o.get("reviewed_by") != o.get("reviewer"):
                raise state.Refused("尚未通过独立审查，不能交付")
            changes.update(approved_at=state.now(), approval_quote=a.quote)
        else:
            changes.update(rework=o["rework"] + 1, input_rev=o["input_rev"] + 1,
                           rework_quote=a.quote, verdict=None, why=None)
    elif cmd == "pause":
        changes.update(keep=a.keep, review_on=a.review_on, resume_to=status)
    elif cmd == "resume":
        target = o["resume_to"]
        changes.update(keep=None, review_on=None, resume_to=None)
    elif cmd == "verify":
        covered = {e["line"] for e in _evidence(s, o) if e["valid"]}
        missing = [i for i in range(1, len(o["acceptance"]) + 1) if i not in covered]
        if missing:
            raise state.Refused("缺有效证据的验收项：" + "、".join(map(str, missing[:10])))
        changes.update(needs_recheck=None)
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
            if a.rev is not None and a.rev != o["rev"]:
                raise state.Stale("工单刚被改过，请重新读一遍")
            if a.cmd == "show":
                result = dict(o, evidence=_evidence(s, o))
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
    area = sub.add_parser("work", description="新建 → 确认 → 开工 → 提审 → 审查 → 拍板交付 → 验证 → 关闭")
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
    command("clarify", "confirmed-by", "quote")
    p = command("start")
    p.add_argument("--executor", required=True, choices=VENDORS)
    p.add_argument("--reviewer", required=True, choices=VENDORS)
    command("handoff", *HANDOFF)
    command("submit")
    p = command("review", "reason")
    p.add_argument("--by", required=True, choices=VENDORS)
    p.add_argument("--verdict", required=True, choices=("pass", "fail"))
    command("deliver", "confirmed-by", "quote")
    command("rework", "confirmed-by", "quote")
    p = command("evidence", "source")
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
