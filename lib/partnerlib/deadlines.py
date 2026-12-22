"""截止提醒、私人日历和次日对账。

Run check every 15 minutes. Local dates end at 18:00. A NOW.md line belongs to the world of its section (学习 / 工作 / 生活),
tasks.json to company (sync's {key,title,at,world}, also accepts Feishu items).
Feishu already reminds of its own tasks, and now_sync.py turns NOW.md dates into such tasks with a daily digest; so this
module adds only what is missing there (NODES), and does everything for orders and commitments.
A late poll sends only the latest applicable reminder. Reconcile audits yesterday
even for deadlines that have already passed.
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from . import state

DAY = 86400
ALARM = "截止日期来源读不到"
NOW_LINE = re.compile(r"^\s*-\s*\[[^]]+·\s*([^]]+)]\s*(.+?)截止[：:]\s*"
                      r"(\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)(?=[。\s]|〔).*?〔#([^〕]+)〕")
SECTION = {"学习": "study", "工作": "company", "生活": "life"}
NODES = {"NOW.md": ("7d", "4h"), "tasks.json": ("1d",)}      # any other source: all three
CLOSED = {"done", "closed", "cancelled", "canceled", "completed"}
PUSH = Path(__file__).resolve().parents[2] / "bin/feishu-push"
BAD_INPUT = (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError)


def _epoch(value):
    if isinstance(value, dict):
        value = value["timestamp"]
    if str(value).isdigit() or isinstance(value, (int, float)):
        n = int(value)
        return n // 1000 if n >= 10**12 else n
    d = datetime.fromisoformat(value)
    if len(value) == 10:
        d = d.replace(hour=18)
    return int(d.timestamp())


def _item(source, world, key, title, due):
    if world not in state.WORLDS or not key or not title:
        raise ValueError
    at = _epoch(due)
    datetime.fromtimestamp(at)  # reject out-of-range input at the source
    return dict(key=f"{source}:{key}", title=" ".join(title.split()), at=at, world=world, source=source)


def _nowmd(broken):
    path = Path(os.environ.get("PARTNER_NOWMD", Path.home() / "Dropbox/Xianghui/AI-Config/NOW.md"))
    worlds = {**state.BOT_WORLD, **{w: w for w in state.WORLDS}, **{v: k for k, v in state.WORLDS.items()}}
    section = "study"
    for line in path.read_text().splitlines():
        if line.startswith("## "):
            section = next((w for k, w in SECTION.items() if k in line), "study")
        if m := NOW_LINE.match(line):
            who, title, due, key = m.groups()
            try:
                yield _item("NOW.md", worlds.get(who.strip().lower()) or section, key,
                            re.split("[：:]", title)[0].strip(), due)
            except BAD_INPUT:
                broken.add("NOW.md")
        elif re.search(r"^\s*-\s*\[.*截止[：:]", line):
            broken.add("NOW.md")


def _tasks(broken):
    data = json.loads((state.root() / "tasks.json").read_text())
    if isinstance(data, dict):
        data = data.get("data", data)["items"]
    if not isinstance(data, list):
        raise ValueError
    for t in data:
        try:
            due = t.get("at") or t.get("due")
            if (not due or t.get("status") in CLOSED or t.get("done") or t.get("completed")
                    or t.get("completed_at") not in (None, "", 0, "0")):
                continue
            key = t.get("key") or t.get("id") or t.get("guid")
            yield _item("tasks.json", t.get("world", "company"), key, t.get("title") or t.get("summary"), due)
        except BAD_INPUT:
            broken.add("tasks.json")


def _read():
    rows, broken = {}, set()
    today = datetime.fromtimestamp(state.now()).replace(hour=0, minute=0, second=0, microsecond=0)
    for source, reader in (("NOW.md", _nowmd), ("tasks.json", _tasks)):
        try:
            with state.Store("study" if source == "NOW.md" else "company", "deadlines") as s:
                action = "read_" + source
                recent = s.history(action=action, since=(today - timedelta(days=1)).timestamp())
                try:
                    batch = list(reader(broken))
                except FileNotFoundError:
                    if source == "tasks.json" and not s.history(action=action):
                        continue
                    raise
                if source == "NOW.md" and not batch and any(e["at"] < today.timestamp() for e in recent):
                    raise ValueError
                if batch or source == "tasks.json":
                    if not recent or recent[-1]["at"] < today.timestamp():
                        s.log(action)
                for item in batch:
                    rows[item["key"]] = item
        except (*BAD_INPUT, sqlite3.Error):
            broken.add(source)
    for world in state.WORLDS:
        try:
            with state.Store(world, "deadlines") as s:
                for kind in ("order", "commitment"):
                    for obj in s.find(kind):
                        if obj.get("due") and obj["status"] not in CLOSED:
                            try:
                                item = _item(kind, world, obj["id"], obj["title"], obj["due"])
                                rows[item["key"]] = item
                            except BAD_INPUT:
                                broken.add(kind)
        except (*BAD_INPUT, sqlite3.Error):
            broken.add(world)
    from .change import project_dates
    for world in state.WORLDS:
        if world not in broken:
            try:
                with state.Store(world, "deadlines") as ledger:
                    project_dates(ledger, rows)
            except (sqlite3.Error, OSError):
                broken.add(world)
    return sorted(rows.values(), key=lambda d: d["at"]), broken


def upcoming(until):
    rows, broken = _read()
    if broken:
        print(ALARM, file=sys.stderr)
    return [d for d in rows if state.now() <= d["at"] <= until]


def _send(world, key, title, text, verify=None, urgent=True):
    def do():
        if state.fake("deadline", key=key, world=world, title=title, text=text):
            return True, "fake"
        try:
            args = [PUSH, "--as", "assistant", "--to", "dm", "--title", title, "--text", text]
            r = subprocess.run(args + (["--urgent"] if urgent else []), capture_output=True, timeout=45)
            return r.returncode == 0, str(r.returncode)
        except OSError:
            return False, "未能启动发送"
    try:
        return state.once(world, key, "deadline", do, verify, actor="deadlines")[0]
    except subprocess.TimeoutExpired:  # intent remains unknown
        return "unknown"


def _scan():
    rows, broken = _read()
    # Keep just dates and source keys. Tomorrow the original may already be gone.
    for world in state.WORLDS:
        if world in broken:
            continue
        try:
            with state.Store(world, "deadlines") as s:
                schedule = {d["key"]: d["at"] for d in rows if d["world"] == world}
                history = s.history(action="deadline_times", since=state.now() - 9 * DAY)
                last = history[-1]["times"] if history else {}
                for key, at in last.items():
                    if key.partition(":")[0] in broken:
                        schedule.setdefault(key, at)
                if schedule != last:
                    s.log("deadline_times", times=schedule)
        except (OSError, sqlite3.Error):
            broken.add(world)
    if broken:
        day = datetime.fromtimestamp(state.now()).date()
        for source in sorted(broken):
            label = state.WORLDS.get(source, source)
            print(f"{ALARM}（{label}）", file=sys.stderr)
            for world in state.WORLDS:
                if world not in broken:
                    try:
                        _send(world, f"source:{source}:{day}", ALARM, f"请检查{label}，已有日程保留。")
                        break
                    except (OSError, sqlite3.Error):
                        continue
    return [d for d in rows if d["world"] not in broken], broken


def _awake(t):
    """A reminder that would fall in the night comes the evening before instead."""
    x = datetime.fromtimestamp(t)
    if x.hour < 8 or (x.hour == 8 and x.minute < 30):
        return (x.replace(hour=22, minute=0, second=0) - timedelta(days=1)).timestamp()
    return x.replace(hour=22, minute=0, second=0).timestamp() if x.hour >= 23 else t


def _nodes(d):
    at = d["at"]
    morning = datetime.fromtimestamp(at).replace(hour=9, minute=0, second=0) - timedelta(days=1)
    for name, start in (("7d", at - 7 * DAY), ("1d", morning.timestamp()), ("4h", at - 4 * 3600)):
        if name in NODES.get(d["key"].partition(":")[0], ("7d", "1d", "4h")):
            yield _awake(start), f"deadline:{d['key']}:{at}:{name}"


def check(verify=None):
    rows, broken = _scan()
    now = state.now()
    messages = [ALARM] if broken else []
    for d in rows:
        from .change import current_date, date_result
        if not current_date(d):
            continue
        date_result(d, "schedule", f"提醒按新时间排程 {d['at']}")
        if d["source"] == "tasks.json":
            date_result(d, "calendar", "外部任务日期须单独核对", "unsupported")
        active = [key for start, key in _nodes(d) if start <= now <= d["at"]]
        if not active:
            continue
        text = f"{datetime.fromtimestamp(d['at']):%m月%d日 %H:%M} 截止，{d['title'][:38]}"
        result = _send(d["world"], active[-1], "截止日期提醒", text, verify, urgent=active[-1].endswith(":4h"))
        if result != "already":
            messages.append({"done": "", "unknown": "待核实，", "failed": "发送失败，"}[result] + text)
    return messages


def reconcile():
    rows, broken = _scan()
    yesterday = datetime.fromtimestamp(state.now()).date() - timedelta(days=1)
    messages = [ALARM] if broken else []
    for world in state.WORLDS:
        if world in broken:
            continue
        current = {d["key"]: d for d in rows if d["world"] == world}
        expected = {(start, key): d["title"] for d in current.values() for start, key in _nodes(d)}
        with state.Store(world, "deadlines") as s:
            changes = s.history(action="deadline_times", since=state.now() - 11 * DAY)
            for version, following in zip(changes, changes[1:] + [{"at": state.now()}]):
                for source_key, at in version["times"].items():
                    if source_key in current:  # current date supersedes all older nodes
                        continue
                    for start, key in _nodes({"key": source_key, "at": at}):
                        if version["at"] <= start < following["at"]:
                            expected[start, key] = "原事项已撤下或读不到"
            missing = []
            for (start, key), title in expected.items():
                if datetime.fromtimestamp(start).date() != yesterday:
                    continue
                receipt = s.receipt(key)
                if not receipt or receipt["state"] != "done":
                    missing.append((key, f"昨日{datetime.fromtimestamp(start):%H:%M} 提醒缺回执，{title[:36]}"))
        for key, text in missing:
            messages.append(text)
            _send(world, "missing:" + key, "截止提醒缺回执", text)
    return messages


def _lark(argv):
    result = subprocess.run(argv, capture_output=True, timeout=45, check=True)
    data = json.loads(result.stdout)
    if data.get("code", 0) != 0 or data.get("ok") is False:
        raise ValueError
    return data.get("data", data)


def _calendar_call(world, key, args, run):
    argv = [os.environ.get("PARTNER_LARK_CLI", "lark-cli"), "calendar", *args, "--as", "user", "--json"]

    def do():
        if state.fake("calendar", key=key, world=world, argv=argv):
            return True, "fake"
        try:
            data = run(argv)
            if args[1] == "primary":
                return True, data["calendars"][0]["calendar"]["calendar_id"]
            if args[1] == "create":
                return True, data["event"]["event_id"]
            return True, "ok"
        except (OSError, subprocess.CalledProcessError):
            return False, "日历调用失败"

    try:
        # every call is safe to repeat (idempotency key, or the same edit again), so an unfinished one is simply redone
        status, result = state.once(world, key, "calendar", do, lambda _: False, actor="deadlines")
    except (KeyError, IndexError, TypeError, ValueError, subprocess.TimeoutExpired):
        return None  # uncertain outcome: leave the intent for verification
    if status in ("done", "already"):
        return key if result == "fake" else result
    return None


def calendar(run=_lark):
    rows, broken = _scan()
    now = state.now()
    messages = [ALARM] if broken else []
    for world in state.WORLDS:
        if world in broken:
            continue
        wanted = {d["key"]: d for d in rows if d["world"] == world and d["source"] != "tasks.json" and now <= d["at"] <= now + 60 * DAY}
        with state.Store(world, "deadlines") as s:
            saved = {o["key"]: o for o in s.find("deadline_event")}
        for key in sorted(wanted.keys() | saved.keys()):
            d, prev = wanted.get(key), saved.get(key, {})
            event = prev.get("event")
            if not d and (not event or prev["source"] in broken):
                continue
            from .change import current_date, date_result
            if d and not current_date(d):
                continue
            if d and event and (prev["at"], prev["title"]) == (d["at"], d["title"]):
                date_result(d,"calendar","已有对应时间的日历回执")
                continue
            op = "delete" if not d else "patch" if event else "create"
            target = d or prev
            token = str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps([world, key, prev.get("rev"), op,
                                                                  target["at"], target["title"]])))
            primary = _calendar_call(world, "calendar:primary", ["calendars", "primary"], run)
            if not primary:
                if d:
                    date_result(d,"calendar","主日历不可用","blocked")
                messages.append("主日历读不到")
                break
            args = ["events", op, "--calendar-id", primary]
            args += ["--event-id", event] if event else ["--idempotency-key", token]
            if d:
                args += ["--data", json.dumps(dict(summary="截止提醒 · " + d["title"][:17], visibility="private",
                                                  start_time={"timestamp": str(d["at"])},
                                                  end_time={"timestamp": str(d["at"] + 900)},
                                                  reminders=[{"minutes": m} for m in
                                                             ([120] if d["source"] == "NOW.md" else [1440, 120])]),
                                             ensure_ascii=False)]
            if d and not current_date(d):
                continue
            result = _calendar_call(world, token, args, run)
            if d:
                date_result(d, "calendar", "日历写入确认 "+token if result else "日历修改未确认",
                            "verified" if result else "blocked")
            if not result:
                messages.append("日历同步待核实，" + target["title"][:24])
                continue
            with state.Store(world, "deadlines") as s:
                changes = dict(key=key, source=target["source"], at=target["at"],
                               event=(event or result) if d else None)
                if prev:
                    s.update(prev, title=target["title"], status="active" if d else "removed", **changes)
                else:
                    s.add("deadline_event", d["title"], "active", **changes)
            messages.append({"create": "已建日程", "patch": "已改日程", "delete": "已撤日程"}[op]
                            + "，" + target["title"][:24])
    return messages


def _show(messages, as_json):
    print(json.dumps(messages, ensure_ascii=False) if as_json else "\n".join(messages) or "截止检查正常")


def register(sub):
    commands = sub.add_parser("deadlines").add_subparsers(required=True)
    for func in (check, calendar, reconcile):
        p = commands.add_parser(func.__name__)
        p.add_argument("--json", action="store_true")
        p.set_defaults(run=lambda a, f=func: _show(f(), a.json))
