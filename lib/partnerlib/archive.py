"""为重要问题保留独立判断、分歧、验证依据和适用边界。"""
import json
import textwrap
from datetime import datetime

from . import state

STEPS = {"ai-view": ("open", "sealed", "ai_view"), "my-view": ("sealed", "shared", "my_view"),
         "differences": ("shared", "compared", "differences"), "verify": ("compared", "verified", "verification"),
         "conclude": ("verified", "concluded", "reason")}
LABELS = dict(ai_view="伙伴的判断", my_view="你的判断", differences="分歧", verification="验证",
              reason="结论和依据", date="日期", applies_when="适用于", stops_when="不再适用于")


def _find(s, words):
    terms = " ".join(words).casefold().split()
    if not terms:
        raise state.Refused("请写要查的关键词")
    results = []
    for o in s.find("archive", "concluded"):
        text = " ".join(o[key] for key in ("title", *LABELS)).casefold()
        if all(term in text for term in terms):
            results.append({k: o[k] for k in ("id", "title", "reason", "date", "applies_when", "stops_when",
                                               "sources")})
    return results


def _apply(s, a):
    if a.cmd == "find":
        return _find(s, a.words)
    if a.cmd != "show" and not all(src.strip() for src in a.source):
        raise state.Refused("每一步都要注明出处")
    if a.cmd == "open":
        if not a.important or not a.question.strip():
            raise state.Refused("只给你标为重要的问题建档")
        return s.add("archive", a.question, "open", important=True, sources={"question": a.source})
    o = s.get(a.id)
    if o["kind"] != "archive":
        raise state.Refused("请指定判断档案")
    if a.cmd == "show":
        if "ai_view" in o and "my_view" not in o:
            raise state.Refused("请先独立写下你的判断，再查看伙伴的判断")
        return o
    before, after, key = STEPS[a.cmd]
    if o["status"] != before or not a.text.strip():
        raise state.Refused("请按顺序完整记录，每一步只能写一次")
    changes = {key: a.text.strip(), "sources": {**o["sources"], key: a.source}}
    if a.cmd == "conclude":
        if not a.applies_when.strip() or not a.stops_when.strip():
            raise state.Refused("要写清什么时候适用、什么时候不再适用")
        changes.update(applies_when=a.applies_when, stops_when=a.stops_when,
                       date=datetime.fromtimestamp(state.now()).date().isoformat())
    return s.update(o, a.cmd, status=after, **changes)


def _run(a):
    with state.Store(a.world, "archive") as s:
        result = _apply(s, a)
    if a.cmd not in ("show", "find"):
        result = {"id": result["id"], "status": result["status"]}
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    elif a.cmd in ("show", "find"):
        for o in ([result] if a.cmd == "show" else result):
            print(o["title"][:24])
            for key, label in LABELS.items():
                if key in o:
                    print(textwrap.fill(label + "：" + o[key], 60))
            for sources in o["sources"].values():
                print(textwrap.fill("出处：" + "、".join(sources), 60))
        if not result:
            print("没有找到相关结论")
    elif a.cmd == "open":
        print(result["id"])
    else:
        print("判断已封存" if a.cmd == "ai-view" else "已记入档案")


def register(sub):
    commands = sub.add_parser("archive").add_subparsers(dest="cmd", required=True)
    for cmd in ("open", *STEPS, "show", "find"):
        p = commands.add_parser(cmd)
        p.set_defaults(run=_run)
        p.add_argument("--world", required=True)
        p.add_argument("--json", action="store_true")
        if cmd not in ("find", "show"):
            p.add_argument("--source", required=True, action="append")
        if cmd == "find":
            p.add_argument("words", nargs="+")
        elif cmd == "open":
            p.add_argument("--question", required=True)
            p.add_argument("--important", action="store_true")
        else:
            p.add_argument("id")
            if cmd in STEPS:
                option = {"ai-view": "view", "my-view": "view", "differences": "differences",
                          "verify": "evidence", "conclude": "reason"}[cmd]
                p.add_argument("--text", "--" + option, dest="text", required=True)
            if cmd == "conclude":
                p.add_argument("--applies-when", required=True)
                p.add_argument("--stops-when", required=True)
