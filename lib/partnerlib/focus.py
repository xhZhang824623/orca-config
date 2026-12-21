"""按周核对连续两小时的空档、实际整块时间和管理成本，只留汇总数字。"""
import json
from datetime import date, datetime, time, timedelta

from . import state, windows

DAY = timedelta(days=1)


def today():
    return datetime.fromtimestamp(state.now(), windows.SG).date()


def monday(day):
    return day - day.weekday() * DAY


def periods(day):
    start = datetime.combine(day, time(8, 30), windows.SG).timestamp()
    end = datetime.combine(day, time(23), windows.SG).timestamp()
    free, cursor = [], start
    for left, right, _, _ in windows.busy(start, end) + [(end, end, "", False)]:
        if left - cursor >= 7200:
            free.append(int((left - cursor) // 60))
        cursor = max(cursor, right)
    return free


def save(store, kind, key, values):
    prior = store.find(kind, key=key)
    if not prior:
        return store.add(kind, key, "recorded", key=key, **values)
    if any(prior[0].get(k) != v for k, v in values.items()):
        return store.update(prior[0], "correct", **values)
    return prior[0]


def capture():
    # Calendar sync covers a rolling 24 h of history. Do not reconstruct older days.
    from .sync import age
    age_s = age()["calendar.json"]
    if age_s is None or not 0 <= age_s <= 3600 or windows._read("calendar.json") is None:
        raise state.Refused("日历缺失或已过时，暂不估算整块时间")
    now = datetime.fromtimestamp(state.now(), windows.SG)
    days = [now.date()]
    if now.hour < 8:
        days.insert(0, now.date() - DAY)
    with state.Store("life", "focus") as store:
        for day in days:
            slots = periods(day)
            save(store, "focus_day", day.isoformat(), dict(minutes=sum(slots), blocks=len(slots)))


def record(day, actual, management, maintenance):
    if day > today() or not (0 <= actual <= 10080 and 0 <= management <= 10080 and 0 <= maintenance <= 10080):
        raise state.Refused("请核对日期和本周分钟数")
    if 0 < actual < 120:
        raise state.Refused("只统计每段至少两小时的整块时间，没有填 0")
    with state.Store("life", "neal") as s:
        return save(s, "focus_week", monday(day).isoformat(),
                    dict(actual=actual, management=management, maintenance=maintenance))


def summary(day):
    week = monday(day)
    with state.Store("life", "focus") as s:
        days = [d for d in s.find("focus_day") if week <= date.fromisoformat(d["key"]) < week + 7 * DAY]
        reports = {w["key"]: w for w in s.find("focus_week")}
    current = reports.get(week.isoformat(), {})
    prev = reports.get((week - 7 * DAY).isoformat())
    delta = current["actual"] - prev["actual"] if current and prev else None
    return dict(week=week.isoformat(), days=len(days), blocks=sum(d["blocks"] for d in days),
                potential=sum(d["minutes"] for d in days) if days else None, delta=delta,
                **{k: current.get(k) for k in ("actual", "management", "maintenance")})


def card(day=None):
    v = summary(day or today())
    if not v["days"] and v["actual"] is None:
        return ""
    text = [f"**整块时间 · {v['week']} 当周**"]
    if v["days"]:
        text.append(f"日历覆盖 {v['days']}/7 天，连续两小时以上的空档 {v['blocks']} 段。")
    if v["actual"] is None:
        text.append("实际可支配时间还没记。可回复本周整块时间、管理助手、维护系统各多少分钟。")
    else:
        change = "" if v["delta"] is None else f"（比上周 {v['delta']:+d} 分钟）"
        text.append(f"实际整块时间 {v['actual']} 分钟{change}，管理 {v['management']} 分钟，维护 {v['maintenance']} 分钟。")
    return "\n".join(text)


def run(a):
    if a.action == "capture":
        capture()
        return
    day = a.date or today()
    if a.action == "record":
        record(day, a.actual, a.management, a.maintenance)
    print(json.dumps(summary(day), ensure_ascii=False) if a.json else card(day) or "本周暂无记录")


def register(sub):
    actions = sub.add_parser("focus", help=__doc__).add_subparsers(dest="action", required=True)
    for name in ("capture", "show", "record"):
        p = actions.add_parser(name)
        p.set_defaults(run=run)
        if name != "capture":
            p.add_argument("--date", type=date.fromisoformat, help="当周任一天，默认今天")
            p.add_argument("--json", action="store_true")
        if name == "record":
            for k in ("actual", "management", "maintenance"):
                p.add_argument("--" + k, type=int, required=True, help="分钟")
