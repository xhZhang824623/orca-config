"""跟踪谁欠谁、何时复查，只起草跟进和授权建议。"""
import json
import textwrap
from collections import defaultdict
from datetime import datetime

from . import state

OPEN = ("open", "waiting")


def mine(world):
    with state.Store(world, "commit") as s:
        return s.find("commitment", OPEN, turn="neal")


def due(world, until):
    with state.Store(world, "commit") as s:
        return [o for o in s.find("commitment", OPEN) if o["review_on"] <= until]


def _date(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        raise state.Refused("请写日期，如 2027-01-04")


def new(world, what, *, owner, to, turn, review_on, last_decide=None, cost=None, kind=None, cites=(), source=None):
    if turn not in ("neal", "other") or not all(v and v.strip() for v in (what, owner, to)):
        raise state.Refused("请写清谁欠谁什么、轮到谁")
    review = _date(review_on)
    deadline = _date(last_decide) if last_decide is not None else None
    with state.Store(world, "commit") as s:
        for oid in cites:
            decision = s.get(oid)
            if decision["kind"] != "decision" or decision["status"] != "chosen":
                raise state.Refused("请引用本世界已拍板的决定")
        return s.add("commitment", what, "open" if turn == "neal" else "waiting", source=source,
                     owner=owner.strip(), to=to.strip(), turn=turn, review_on=review,
                     last_decide=deadline, due=deadline, cost=cost, category=kind or what.strip(), cites=cites)


def _scan(s):
    now = state.now()
    today = datetime.fromtimestamp(now).date().isoformat()
    if any(e["day"] == today for e in s.history(action="commit_scan")):
        return []
    items = []
    for o in s.find("commitment", OPEN):
        item = dict(id=o["id"], title=o["title"], mine=o["turn"] == "neal")
        if o.get("changed_at", 0) <= o["review_on"] < now:
            item["reminder"] = "去看一眼"
        if o.get("needs_recheck"):
            item["reminder"] = "原决定已变，请复核"
        if o["owner"] != "neal" and o["to"] == "neal":
            item["draft"] = f"{o['owner']}，请问「{o['title'][:24]}」进展如何？"
        if item["mine"] or "reminder" in item or "draft" in item:
            items.append(item)
    s.log("commit_scan", day=today)
    return items


def _absence(s, delegate):
    """Count intervals, not edits. Clip waits spanning the beginning of the window."""
    now = state.now()
    start = now - 28 * 86400
    waits = defaultdict(list)
    for o in s.find("commitment"):
        since = None
        for event in s.history(o["id"]):
            obj = event.get("object")
            if not obj:
                continue
            if obj["status"] in OPEN and obj["turn"] == "neal":
                if since is None:
                    since = max(start, event["at"])
            elif since is not None:
                if event["at"] > since:
                    waits[o["category"]].append((event["at"] - since, o))
                since = None
        if since is not None and since < now:
            waits[o["category"]].append((now - since, o))
    drafts = []
    for category, samples in waits.items():
        seconds = sum(t for t, _ in samples)
        if len(samples) >= 3 and seconds >= 86400:
            o = samples[-1][1]
            who = delegate or (o["owner"] if o["owner"] != "neal" else o["to"])
            drafts.append(dict(kind=category, waits=len(samples), hours=seconds / 3600,
                               to=who, trial_days=14, revoke="说「收回授权」，恢复由你决定"))
    return drafts


def _edit(s, a):
    o = s.get(a.id)
    if o["kind"] != "commitment":
        raise state.Refused("请指定一条承诺")
    if a.cmd == "show":
        return o
    if o["status"] not in OPEN:
        raise state.Refused("这条承诺已经结束")
    if a.cmd == "done":
        return s.update(o, "done", status="done", evidence=a.evidence, needs_recheck=None)
    if a.cmd == "cancel":
        decision = s.get(a.decision)
        if decision["kind"] != "decision" or decision["status"] != "chosen":
            raise state.Refused("取消需要本世界已拍板的决定")
        return s.update(o, "cancel", status="cancelled", decision=a.decision, needs_recheck=None)
    review = o["review_on"] if a.review_on is None else _date(a.review_on)
    if a.turn == o["turn"] and review == o["review_on"]:
        raise state.Refused("轮到的人没有变化")
    return s.update(o, "turn", status="open" if a.turn == "neal" else "waiting", turn=a.turn,
                    review_on=review, changed_at=state.now())


def _run(a):
    if any(isinstance(v, str) and not v.strip() for v in vars(a).values()):
        raise state.Refused("内容不能为空")
    if a.cmd == "new":
        result = new(a.world, a.what, owner=a.owner, to=a.to, turn=a.turn, review_on=a.review_on,
                     last_decide=a.last_decide, cost=a.cost, kind=a.kind, cites=a.cites)
    else:
        with state.Store(a.world, "commit") as s:
            if a.cmd == "scan":
                result = _scan(s)
            elif a.cmd == "absence":
                if a.to == "neal":
                    raise state.Refused("授权对象要另选一人")
                result = _absence(s, a.to)
            else:
                result = _edit(s, a)
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    elif a.cmd == "scan":
        for item in result:
            if item["mine"]:
                print("轮到你：" + item["title"][:24])
            if "reminder" in item:
                print(item["reminder"] + "：" + item["title"][:24])
            if "draft" in item:
                print(textwrap.fill("跟进草稿（未发送）：" + item["draft"], width=60))
    elif a.cmd == "absence":
        for item in result:
            print(textwrap.fill(f"授权草稿：{item['kind']}交给{item['to']}，试行 {item['trial_days']} 天", 60))
            print(item["revoke"])
    else:
        label = dict(open="轮到你", waiting="等对方", done="已完成", cancelled="已取消")
        print(f"{result['title'][:24]} · {label[result['status']]}")
        if a.cmd == "new":
            print(result["id"])


def register(sub):
    commands = sub.add_parser("commit").add_subparsers(dest="cmd", required=True)
    for cmd in ("new", "turn", "done", "cancel", "scan", "absence", "show"):
        p = commands.add_parser(cmd)
        p.set_defaults(run=_run)
        p.add_argument("--world", required=True)
        p.add_argument("--json", action="store_true")
        if cmd in ("turn", "done", "cancel", "show"):
            p.add_argument("id")
        if cmd in ("new", "turn"):
            p.add_argument("--turn", choices=("neal", "other"), required=True)
            p.add_argument("--review-on", required=cmd == "new")
        if cmd == "new":
            for key in ("what", "owner", "to", "kind", "cost"):
                p.add_argument("--" + key, required=key in ("what", "owner", "to"), type=str.strip)
            p.add_argument("--last-decide")
            p.add_argument("--decision", "--cite", dest="cites", action="append", default=[])
        elif cmd == "cancel":
            p.add_argument("--decision", required=True)
        elif cmd == "done":
            p.add_argument("--evidence", required=True, type=str.strip)
        elif cmd == "absence":
            p.add_argument("--to", type=str.strip)
