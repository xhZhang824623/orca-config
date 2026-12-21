"""查看日历、每周固定时段和下一个能联系的空档。"""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import state

SG = ZoneInfo("Asia/Singapore")
DAY = 86400
MIN_GAP = 600
HARD = {"class": "上课", "exam": "考试", "surgery": "手术", "talk": "演讲", "flight": "航班"}
NIGHT = {"days": range(7), "from": "23:00", "to": "08:30", "why": "夜间", "reachable": False}


def _read(name):
    try:
        data = json.loads((state.root() / name).read_text())
        if isinstance(data, list) and all(isinstance(row, dict) for row in data):
            return data
    except (OSError, ValueError):
        pass
    if name == "calendar.json":
        return None
    if (state.root() / name).exists():
        raise state.Refused("固定时段读不到，请检查设置")
    return []


def _calendar(rows):
    """Keep known appointments even if sync is late. Ignore free and date-only markers."""
    meetings, blocks = [], []
    for r in rows or ():
        kind = r.get("kind", "meeting")
        if r.get("free") or (r.get("all_day") and kind not in HARD):
            continue
        a, b = r["start"], r["end"]
        if kind == "meeting":
            meetings.append((a, b))
        else:
            blocks.append((a, b, HARD.get(kind, "日程"), False))
    joined = []
    for a, b in sorted(meetings):
        if joined and a - joined[-1][1] < MIN_GAP:
            a, end = joined.pop()
            b = max(b, end)
        joined.append((a, b))
    return blocks + [(a, b, "会议", False) for a, b in joined]


def _offset(raw):
    h, m = map(int, raw.split(":"))
    if not (0 <= h < 24 and 0 <= m < 60 or h == 24 and m == 0):
        raise ValueError
    return h * 3600 + m * 60


def _weekly(start, end):
    # Include yesterday's overnight rules. Monday = 0.
    first = datetime.fromtimestamp(start, SG).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        for r in [NIGHT, *_read("windows.json")]:
            left, right = _offset(r["from"]), _offset(r["to"])
            if right <= left:
                right += DAY
            day = first - timedelta(days=1)
            while day.timestamp() < end:
                if day.weekday() in r["days"]:
                    yield day.timestamp() + left, day.timestamp() + right, r["why"], r["reachable"]
                day += timedelta(days=1)
    except (KeyError, ValueError, TypeError, AttributeError):
        raise state.Refused("固定时段要写明星期、起止时间、原因和能否联系")


def _blocks(start, end, events):
    return sorted((max(a, start), min(b, end), why, ok)
                  for a, b, why, ok in [*events, *_weekly(start, end)]
                  if max(a, start) < min(b, end))


def busy(start, end):
    """Half-open intervals, clipped to the query. Any overlapping veto wins."""
    return _blocks(start, end, _calendar(_read("calendar.json")))


def reachable(t):
    return all(ok for _, _, _, ok in busy(t, t + 1))


def next_gap(t):
    """First ten minutes or longer, including what remains of the current gap."""
    events = _calendar(_read("calendar.json"))
    last = max((b for _, b, _, _ in events), default=t)
    while True:
        end = t + 8 * DAY
        cursor = t
        for a, b, _, ok in _blocks(t, end, events):
            if not ok:
                if a - cursor >= MIN_GAP:
                    return cursor, a
                cursor = max(cursor, b)
        if t >= last:
            raise state.Refused("每周都没有十分钟空档，请检查固定时段")
        t += 7 * DAY  # overlap the search boundary


def _show(a):
    t = state.now()
    rows = _read("calendar.json")
    warning = ""
    if rows is None:
        warning = "日历读不到，未知时段按可联系处理"
    elif t - (state.root() / "calendar.json").stat().st_mtime > 6 * 3600:
        warning = "日历已超过 6 小时没更新，未知时段按可联系处理"
    periods = _blocks(t, t + DAY, _calendar(rows))
    try:
        gap = next_gap(t)
    except state.Refused as e:
        gap = None
        warning = f"{warning} {e}".strip()
    if a.json:
        print(json.dumps(dict(warning=warning, busy=periods, next_gap=gap, reachable=reachable(t)), ensure_ascii=False))
        return
    if warning:
        print(warning)
    def stamp(x):
        return datetime.fromtimestamp(x, SG).strftime("%m-%d %H:%M")
    if gap:
        print(f"下个空档 {stamp(gap[0])} 至 {stamp(gap[1])}")
    for left, right, why, ok in periods:
        print(f"{stamp(left)} 至 {stamp(right)} {'可联系' if ok else '勿扰'} {why[:24]}")


def register(sub):
    p = sub.add_parser("windows").add_subparsers(required=True).add_parser("show")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_show)
