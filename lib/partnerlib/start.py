"""倒推最晚开工时间，记录工作借走的私人时间，周日建议下周空档。

Calendar place and network are interval attributes. Mark availability
with free rows (e.g. place="office", network=true) or all-day markers.
A title identifies a task within its world unless --key is supplied.
"""
import json
import math
from datetime import datetime
from zoneinfo import ZoneInfo

from . import gate, state, windows

SG = ZoneInfo("Asia/Singapore")
DAY = 86400


def _at(raw):
    try:
        dt = datetime.fromisoformat(raw)
        if len(raw) == 10:
            dt = dt.replace(hour=18)
        return (dt if dt.tzinfo else dt.replace(tzinfo=SG)).timestamp()
    except ValueError:
        raise state.Refused("请写日期和时间，例如 2027-01-05 18:00")


def _stamp(t):
    return datetime.fromtimestamp(t, SG).strftime("%m-%d %H:%M")


def _calendar():
    try:
        return json.loads((state.root() / "calendar.json").read_text())
    except (ValueError, OSError):
        return []


def _free(start, end, taken):
    cursor = start
    for a, b in sorted(taken):
        if cursor >= end:
            break
        if a > cursor:
            yield cursor, min(a, end)
        cursor = max(cursor, b)
    if cursor < end:
        yield cursor, end


def latest(due, hours, device, network=False, attention="low"):
    t = state.now()
    if not math.isfinite(hours) or hours <= 0 or due <= t:
        raise state.Refused("请写正数工时和未来的截止时间")
    blocks = windows.busy(t - 5400, due + 5400)
    taken = [(a, b) for a, b, _, ok in blocks if not ok]
    if attention == "high":
        meetings = [(a, b) for a, b, why, _ in blocks if why == "会议"]
        for (_, left), (right, _) in zip(meetings, meetings[1:]):
            if right - left < 5400:
                taken.append((left, right))
        day = datetime.fromtimestamp(t, SG).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        while day < due:
            taken.append((day + 21 * 3600, day + DAY))
            day += DAY
    if device == "workstation" or network:
        rows = _calendar()
        for field, value in (("place", "office"), ("network", True)):
            if (field == "place" and device != "workstation") or (field == "network" and not network):
                continue
            available = [(r["start"], r["end"]) for r in rows if r.get(field) == value]
            taken.extend(_free(t, due, available))
            taken.extend((r["start"], r["end"]) for r in rows if field in r and r[field] != value)
    length = hours * 3600
    return max((b - length for a, b in _free(t, due, taken) if b - a >= length), default=None)


def _add(a):
    due = _at(a.due)
    when = latest(due, a.hours, a.device, a.network, a.attention)
    fields = dict(due=due, hours=a.hours, device=a.device, network=a.network, attention=a.attention, latest=when)
    key = a.key or a.title
    with state.Store(a.world, "start") as s:
        existing = s.find("start", task=key)
        if not existing:
            obj = s.add("start", a.title, "planned", task=key, **fields)
        else:
            obj = existing[0]
            if obj["title"] != a.title or any(obj.get(k) != v for k, v in fields.items()):
                obj = s.update(obj, "reschedule", title=a.title, **fields)
    outcome, message = _remind(obj)
    if a.json:
        print(json.dumps(dict(latest=when, reminder=outcome)))
    else:
        print(message[:60])


def _remind(obj):
    when = obj.get("latest")
    message = f'{obj["title"]}，需要连续 {obj["hours"]:g} 小时'
    closes = when
    if when is None:
        message += "，没有合适的时段，请调整安排"
    elif when <= state.now():
        message += "，请现在开工"
        closes = None
    else:
        message += f"，最晚 {_stamp(when)} 开工"
    outcome = gate.offer(obj["world"], (obj["id"], obj["rev"], "dm", "start"), message,
                         kind="no_slot" if when is None else "latest_start", bot="assistant",
                         closes=closes, cost="可能赶不上截止时间")
    return outcome, message


def _check(a):
    """Replan after calendar sync. Never move a start that has already arrived."""
    _borrowed()  # capture past work before it ages out of the rolling calendar
    changes = 0
    for world in state.WORLDS:
        with state.Store(world, "start") as s:
            plans = s.find("start", "planned")
        for obj in plans:
            if (obj.get("latest") or obj["due"]) <= state.now():
                continue
            when = latest(obj["due"], obj["hours"], obj["device"], obj["network"], obj["attention"])
            if when != obj.get("latest"):
                with state.Store(world, "start") as s:
                    obj = s.update(obj, "replan", latest=when)
                changes += 1
            _remind(obj)
    print(json.dumps(dict(changed=changes)) if a.json else f"更新了 {changes} 件开工安排")


def _missed(a):
    with state.Store(a.world, "start") as s:
        s.log("start_missed", why=a.why)
        print(f'错过开工 {len(s.history(action="start_missed"))} 次')


def _record(start, end, work):
    private = [(a, b) for a, b, why, _ in windows.busy(start, end) if why == "私人"]
    with state.Store("company", "start") as s:
        spans = [(r["start"], r["end"]) for r in s.history(action="borrowed", since=start)]
        for x, y in work:
            for a, b in private:
                for left, right in _free(max(x, a), min(y, b), spans):
                    s.log("borrowed", start=left, end=right)
                    spans.append((left, right))
    return sum(max(0, min(end, b) - max(start, a)) for a, b in spans)


def _borrowed(left=None, right=None):
    t = state.now()
    now = datetime.fromtimestamp(t, SG)
    monday = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() - now.weekday() * DAY
    work = [(r["start"], r["end"]) for r in _calendar()
            if r.get("world") == "company" and not r.get("free") and not r.get("all_day")]
    if left or right:
        if not (left and right and monday <= _at(left) < _at(right) <= t):
            raise state.Refused("请写本周已经工作过的起止时间")
        work.append((_at(left), _at(right)))
    return now, monday, _record(monday, t, work)


def _ledger(a):
    now, monday, seconds = _borrowed(a.left, a.right)
    slots = []
    if seconds and now.weekday() == 6:
        left, end = monday + 7 * DAY, monday + 14 * DAY
        taken = [(x, y) for x, y, _, _ in windows.busy(left, end)]
        remaining = seconds
        for x, y in _free(left, end, taken):
            if y - x >= min(600, remaining):
                length = min(y - x, remaining)
                slots.append((x, x + length))
                remaining -= length
                if not remaining:
                    break
    if a.json:
        print(json.dumps(dict(minutes=seconds / 60, suggestions=slots)))
    else:
        print(f"本周借用私人时间 {seconds / 60:g} 分钟")
        for x, y in slots:
            print(f"建议下周留白 {_stamp(x)} 至 {_stamp(y)}")


def register(sub):
    cmd = sub.add_parser("start").add_subparsers(required=True)
    p = cmd.add_parser("check")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_check)
    p = cmd.add_parser("add")
    p.add_argument("--world", choices=state.WORLDS, required=True)
    p.add_argument("--key")
    p.add_argument("--title", required=True)
    p.add_argument("--due", required=True)
    p.add_argument("--hours", type=float, required=True)
    p.add_argument("--device", choices=("workstation", "laptop", "any"), required=True)
    p.add_argument("--network", action="store_true")
    p.add_argument("--attention", choices=("high", "low"), default="low")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_add)
    p = cmd.add_parser("missed")
    p.add_argument("--world", choices=state.WORLDS, default="life")
    p.add_argument("--why")
    p.set_defaults(run=_missed)
    p = cmd.add_parser("ledger", aliases=["suggest"])
    p.add_argument("--from", dest="left")
    p.add_argument("--to", dest="right")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_ledger)
