"""先记推荐再选，按世界和决定类型逐级授权。"""
import json
import textwrap
from datetime import datetime, timedelta

from . import state

LOCKED = {"publish_prod", "promise_outside", "pay", "sign", "send_as_neal", "delete"}
POLICY = {1: "请你选", 2: "请你确认", 3: "由伙伴决定，当天告诉你", 4: "由伙伴决定，周报汇总"}
RESET = dict(matches=0, first_match=None, last_match=None, proposed=None)


def _kind(kind):
    if not kind.strip():
        raise state.Refused("请写明决定类型")
    return kind.strip().casefold()


def _trust(s, kind):
    rows = s.find("trust", title=kind)
    return rows[0] if rows else None


def _level(s, kind):
    trust = _trust(s, kind)
    return 1 if not trust or kind in LOCKED else trust["level"]


def level(world, kind):
    with state.Store(world, "decide") as s:
        return _level(s, _kind(kind))


def record(world, kind, what, recommended, options):
    kind = _kind(kind)
    if not what.strip() or not recommended or not recommended.strip():
        raise state.Refused("先写问题和推荐，再做决定")
    options = [opt.strip() for opt in options]
    if options and (recommended.strip() not in options or "" in options):
        raise state.Refused("推荐要在有效选项中")
    with state.Store(world, "decide") as s:
        return s.add("decision", what, "recorded", category=kind, recommended=recommended.strip(),
                     options=options, level=_level(s, kind))["id"]


def _decision(s, oid):
    o = s.get(oid)
    if o["kind"] != "decision":
        raise state.Refused("请指定一条决定")
    return o


def _choose(s, oid, choice, by):
    o = _decision(s, oid)
    if not o.get("recommended") or o["status"] != "recorded":
        raise state.Refused("需要事先记录推荐，且只能选一次")
    if not choice.strip() or (o["options"] and choice.strip() not in o["options"]):
        raise state.Refused("请选择有效选项")
    kind = o["category"]
    current = _level(s, kind)
    if by == "ai" and min(o["level"], current) < 3:
        raise state.Refused("这类决定要你本人拍板")
    now = state.now()
    if by == "neal" and kind not in LOCKED:
        trust = _trust(s, kind) or s.add("trust", kind, "active", level=1, matches=0)
        if choice.strip() == o["recommended"]:
            s.update(trust, "match", matches=trust["matches"] + 1,
                     first_match=trust.get("first_match", now), last_match=now)
        else:
            s.update(trust, "mismatch", **RESET)
    return s.update(o, "choose", status="chosen", choice=choice.strip(), chosen_at=now, by=by,
                    choice_level=current, policy=POLICY[current])


def choose(id, choice):
    """The public API has no world argument. Refuse an ambiguous id."""
    worlds = []
    for world in state.WORLDS:
        with state.Store(world, "decide") as s:
            try:
                _decision(s, id)
            except state.Refused:
                continue
            worlds.append(world)
    if len(worlds) != 1:
        raise state.Refused("找不到唯一的决定，请指定世界")
    with state.Store(worlds[0], "decide") as s:
        return _choose(s, id, choice, "neal")


def _drop(s, trust, reason):
    return s.update(trust, reason, level=max(1, trust["level"] - 1), **RESET)


def _report(s, period):
    now = state.now()
    start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        start -= timedelta(days=start.weekday())
    level = 3 if period == "day" else 4
    return [o for o in s.find("decision", by="ai", choice_level=level)
            if start.timestamp() <= o["chosen_at"] <= now]


def _outcome(s, a):
    o = _decision(s, a.id)
    if "choice" not in o or o.get("outcome"):
        raise state.Refused("请先选择，结果只记一次")
    if a.outcome == "bad":
        trust = _trust(s, o["category"])
        if trust:
            _drop(s, trust, "bad")
    return s.update(o, "outcome", outcome=a.outcome)


def _ripe(t):
    return t["level"] < 4 and t["matches"] >= 8 and t["last_match"] - t["first_match"] >= 28 * 86400


def ready(world):
    """Kinds of decision that may be proposed for the next level on the Friday card."""
    with state.Store(world, "decide") as s:
        return [dict(id=t["id"], kind=t["title"], level=t["level"], matches=t["matches"], world=world)
                for t in s.find("trust") if t["title"] not in LOCKED and _ripe(t)]


def _raise_level(s, kind, a):
    t = _trust(s, kind)
    if kind in LOCKED:
        raise state.Refused("这类决定永远要你来选")
    if t and t["level"] >= 4:
        raise state.Refused("已经是最高级")
    if not t or not _ripe(t):
        raise state.Refused("连续一致至少 8 次并跨满 28 天才能提议升级")
    if a.cmd == "propose":
        return s.update(t, "propose", proposed=t["level"] + 1)
    if not t.get("proposed") or a.approved_by != "neal" or not a.quote.strip():
        raise state.Refused("先提议，再由你批准并附上原话")
    return s.update(t, "promote", level=t["proposed"], approved_by=a.approved_by, quote=a.quote, **RESET)


def _run(a):
    if a.env_change:
        if a.cmd not in (None, "level") or getattr(a, "world", None) not in (None, a.env_change):
            raise state.Refused("请单独指定环境变化的世界")
        with state.Store(a.env_change, "decide") as s:
            result = [_drop(s, t, "env_change") for t in s.find("trust")]
    elif a.cmd == "record":
        oid = record(a.world, a.kind, a.what, a.recommended, a.option)
        result = {"id": oid}
    elif not a.cmd:
        raise state.Refused("请选择操作或指定环境变化的世界")
    else:
        with state.Store(a.world, "decide") as s:
            if a.cmd == "level":
                n = _level(s, _kind(a.kind))
                result = dict(level=n, policy=POLICY[n])
            elif a.cmd in ("propose", "promote"):
                result = _raise_level(s, _kind(a.kind), a)
            elif a.cmd == "choose":
                result = _choose(s, a.id, a.choice, a.by)
            elif a.cmd == "outcome":
                result = _outcome(s, a)
            elif a.cmd == "report":
                result = _report(s, a.period)
            else:
                result = _decision(s, a.id)
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    elif a.env_change:
        print("已下调一级，最低保持一级")
    elif a.cmd == "record":
        print(result["id"])
    elif a.cmd == "report":
        for o in result:
            print(textwrap.fill(f"{o['title'][:24]}，伙伴选了{o['choice']}", 60))
    elif a.cmd == "choose" and result["by"] == "ai" and result["choice_level"] == 4:
        print("已记入周报")
    elif a.cmd == "propose":
        print(f"建议升至 {result['proposed']} 级，等你批准")
    elif a.cmd in ("level", "promote"):
        print(f"{result['level']} 级，{POLICY[result['level']]}")
    else:
        print(result["title"][:24])
        print(textwrap.fill("原推荐：" + result["recommended"], 60))
        if "choice" in result:
            print(textwrap.fill("已选：" + result["choice"], 60))
            if result["by"] == "ai":
                print(result["policy"])
        if "outcome" in result:
            print("结果良好" if result["outcome"] == "ok" else "结果不佳，已复查授权")


def register(sub):
    area = sub.add_parser("decide")
    area.add_argument("--env-change", metavar="WORLD")
    area.add_argument("--json", action="store_true")
    area.set_defaults(run=_run)
    commands = area.add_subparsers(dest="cmd")
    for cmd in ("record", "choose", "outcome", "level", "propose", "promote", "show", "report"):
        p = commands.add_parser(cmd)
        p.add_argument("--world", required=cmd != "level")
        p.add_argument("--json", action="store_true")
        if cmd in ("record", "level", "propose", "promote"):
            p.add_argument("--kind", required=cmd != "level", default="")
        elif cmd == "report":
            p.add_argument("period", choices=("day", "week"))
        else:
            p.add_argument("id")
        if cmd == "level":
            p.add_argument("--env-change", metavar="WORLD")
        elif cmd == "record":
            p.add_argument("--what", required=True)
            p.add_argument("--recommended", required=True)
            p.add_argument("--option", action="append", default=[])
        elif cmd == "choose":
            p.add_argument("--choice", required=True)
            p.add_argument("--by", choices=("neal", "ai"), default="neal")
        elif cmd == "outcome":
            p.add_argument("outcome", choices=("ok", "bad"))
        elif cmd == "promote":
            p.add_argument("--approved-by", required=True)
            p.add_argument("--quote", required=True)
