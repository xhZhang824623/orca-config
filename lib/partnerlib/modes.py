"""设置有结束日期的打扰规则，结束时列出延后的消息。

The scope is a routing tag (message kind or object key). A date means
midnight Singapore time, the following midnight for deadline week.
"""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import state

SG = ZoneInfo("Asia/Singapore")
# Direct kinds, then exceptions to normal gap delivery by world.
RULES = {
    "normal": ("平常", [], {}),
    "sprint": ("部署冲刺", ["hard_deadline", "supervisor"], {"company": "20:00", "study": "end"}),
    "deadline": ("截止周", [], dict.fromkeys(state.WORLDS, "end")),
    "travel": ("出差", [], dict.fromkeys(state.WORLDS, "end")),
    "holiday": ("假期", ["deadline", "hard_deadline", "study_check", "alert"], dict.fromkeys(state.WORLDS, "end")),
    "research": ("研究冲刺", ["supervisor", "school", "school_deadline"], {"company": "20:00"}),
}


def _active(s):
    for obj in s.find("mode", "active"):
        if obj["until"] > state.now():
            return obj
        s.update(obj, "expire", status="ended")


def current():
    with state.Store("life", "mode") as s:
        obj = _active(s)
    name = obj["name"] if obj else "normal"
    _, direct, defer = RULES[name]
    tags = [obj["scope"] or name] if name in ("sprint", "deadline") else []
    return dict(name=name, until=obj and obj["until"], now=direct + tags, defer=defer.copy())


def start(name, until, scope=None):
    try:
        end = datetime.fromisoformat(until)
        if not end.tzinfo:
            end = end.replace(tzinfo=SG)
        if name == "deadline" and len(until) == 10:
            end += timedelta(days=1)
    except ValueError:
        raise state.Refused("请写结束日期，例如 2027-01-05")
    if name not in RULES or name == "normal" or end.timestamp() <= state.now():
        raise state.Refused("请选择有效的模式和未来的结束时间")
    with state.Store("life", "mode") as s:
        if _active(s):
            raise state.Refused("请先结束当前模式")
        s.add("mode", RULES[name][0], "active", name=name, until=end.timestamp(), scope=scope)


def end():
    with state.Store("life", "mode") as s:
        obj = _active(s)
        if obj:
            s.update(obj, "end", status="ended")
    # The list, like the handover, exists only for this private view.
    deferred = []
    for world in state.WORLDS:
        with state.Store(world, "mode") as s:
            deferred.extend(r["text"] for r in s.find("notice", "held") if r.get("deferred"))
    return deferred


def _show(a):
    m = current()
    if a.json:
        print(json.dumps(m, ensure_ascii=False))
    else:
        print(RULES[m["name"]][0])
        if m["until"]:
            print(datetime.fromtimestamp(m["until"], SG).strftime("到 %m-%d %H:%M 结束"))


def _end(a):
    items = end()
    if a.json:
        print(json.dumps(items, ensure_ascii=False))
    else:
        print(f"已恢复平常，延后了 {len(items)} 件")
        for item in items:
            print(item[:60])


def register(sub):
    cmd = sub.add_parser("mode", aliases=["modes"]).add_subparsers(required=True)
    p = cmd.add_parser("start")
    p.add_argument("name", choices=list(RULES)[1:])
    p.add_argument("--until", required=True)
    p.add_argument("--scope")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=lambda a: start(a.name, a.until, a.scope) or _show(a))
    for name, run in (("show", _show), ("end", _end)):
        p = cmd.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("--json", action="store_true")
