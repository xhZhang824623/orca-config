"""私人总览：三个世界撞车了没有（只给 Neal 本人，不写进任何世界）

  overview show [--days 28] [--json]    clashes between worlds: overlapping events, deadlines that pile up or have no room
  overview card                         the same as Chinese card text; empty when nothing clashes
Reads the calendar copy and the deadlines; stores nothing.
"""
import json
import time

from . import state

HARD = {"exam": 6, "surgery": 5, "flight": 5, "class": 4, "talk": 3, "meeting": 1}
KIND = {"exam": "考试", "surgery": "手术", "flight": "航班", "class": "上课", "talk": "讲座", "meeting": "会议"}
WEEK = "一二三四五六日"


def day(t):
    x = time.localtime(t)
    return f"{x.tm_mon:02d}-{x.tm_mday:02d} 周{WEEK[x.tm_wday]}"


def hm(t):
    return time.strftime("%H:%M", time.localtime(t))


def short(s, n=18):
    return s if len(s) <= n else s[:n - 1] + "…"


def calendar():
    p = state.root() / "calendar.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        raise state.Refused("日历还没读到，看不出撞没撞：先跑 partner sync run") from None


def overlaps(events):
    """Events of different worlds that overlap. The same pair every week becomes one row with a count."""
    timed = sorted((e for e in events if not e.get("all_day") and not e.get("free")), key=lambda e: e["start"])
    pairs = {}
    for i, a in enumerate(timed):
        for b in timed[i + 1:]:
            if b["start"] >= a["end"]:
                break
            if a["world"] == b["world"]:
                continue
            keep, move = sorted((a, b), key=lambda e: (-HARD.get(e.get("kind"), 1), bool(e.get("tentative")), e["start"]))
            key = (keep["title"], move["title"], time.localtime(a["start"]).tm_wday)
            pairs.setdefault(key, []).append((max(a["start"], b["start"]), keep, move))
    out = []
    for hits in pairs.values():
        at, keep, move = hits[0]
        same = HARD.get(keep.get("kind"), 1) == HARD.get(move.get("kind"), 1)
        out.append({"at": at, "kind": "overlap", "times": len(hits),
                    "what": f"{state.WORLDS[keep['world']]}「{short(keep['title'])}」{hm(keep['start'])} 撞 "
                            f"{state.WORLDS[move['world']]}「{short(move['title'])}」{hm(move['start'])}",
                    "advice": "两个都能动，选一个改期" if same else
                              f"{KIND.get(keep.get('kind'), '这件')}不好改，建议把「{short(move['title'], 12)}」改期或请人代"})
    return out


def free_hours(events, start, end):
    """Hours between 08:30 and 23:00 not taken by an event."""
    free, t = 0.0, start
    while t < end:
        x = time.localtime(t)
        minute = x.tm_hour * 60 + x.tm_min
        if 510 <= minute < 1380 and not any(e["start"] <= t < e["end"] for e in events
                                            if not e.get("all_day") and not e.get("free")):
            free += 0.25
        t += 900
    return free


def deadline_clashes(events, due):
    out, due = [], sorted(due, key=lambda d: d["at"])
    seen = set()
    for i, d in enumerate(due):
        near = [x for x in due[i + 1:] if x["at"] - d["at"] <= 86400 and x["world"] != d["world"]]
        if near and d["key"] not in seen:
            seen.update(x["key"] for x in near)
            names = "、".join(f"{state.WORLDS[x['world']]}「{short(x['title'], 14)}」" for x in [d, *near[:2]])
            out.append({"at": d["at"], "kind": "pile", "times": 1, "what": f"一天之内要交 {len(near) + 1} 件：{names}",
                        "advice": f"先把「{short(d['title'], 12)}」提前两天做完"})
        room = free_hours(events, d["at"] - 86400, d["at"])
        if room < 3:
            out.append({"at": d["at"], "kind": "no_room", "times": 1,
                        "what": f"{state.WORLDS[d['world']]}「{short(d['title'])}」截止前一天只剩 {room:.1f} 小时空档",
                        "advice": "提前留一段整块时间，或现在就去延期"})
    return out


def clashes(days=28):
    now = state.now()
    until = now + days * 86400
    events = [e for e in calendar() if e["end"] > now and e["start"] < until]
    from . import deadlines
    due = [d for d in deadlines.upcoming(until) if d["at"] > now]
    return sorted(overlaps(events) + deadline_clashes(events, due), key=lambda c: c["at"])


def card(days=28):
    rows = clashes(days)
    if not rows:
        return ""
    lines = [f"**{day(c['at'])}{' 起，' + str(c['times']) + ' 次' if c['times'] > 1 else ''}** {c['what']}\n→ {c['advice']}"
             for c in rows[:5]]
    if len(rows) > 5:
        lines.append(f"还有 {len(rows) - 5} 处，回「撞车全部」看")
    return "\n".join(lines) + "\n只发给你本人。要改期就回一句，助理起草，你点头才发。"


def show(a):
    rows = clashes(a.days)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False))
        return
    print("\n".join(f"{day(c['at'])}　{c['what']}（{c['times']} 次）\n　　→ {c['advice']}" for c in rows) or f"接下来 {a.days} 天三个世界没有撞车")


def register(sub):
    p = sub.add_parser("overview", help=__doc__.splitlines()[0]).add_subparsers(dest="cmd", required=True)
    s = p.add_parser("show")
    s.add_argument("--days", type=int, default=28)
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=show)
    c = p.add_parser("card")
    c.set_defaults(run=lambda a: print(card()))
