"""把日历、任务和课表读成本地一份，给时间窗和截止提醒用（只读，不改飞书）

  sync run      refresh calendar.json (yesterday … +35 days) and tasks.json (open tasks with a due date)
  sync status   how old each file is
A source that can't be read leaves the old file alone, so its age shows and windows/deadlines can say so.
"""
import datetime as dt
import json
import os
import re
import subprocess
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from . import state

TZ = ZoneInfo("Asia/Shanghai")
CLI = os.environ.get("PARTNER_LARK_CLI", "/home/nealzhang/.nvm/versions/node/v20.20.1/bin/lark-cli")
PROGRAMME = Path(os.environ.get("PARTNER_PROGRAMME", Path.home() / "Dropbox/Xianghui/CUHK/PROGRAMME.md"))
KINDS = [("exam", r"考试|期中|期末考|\bexam\b|midterm|口试"), ("surgery", r"手术(?!.*(周会|评审|讨论|视界))|surgical demo|live surg"),
         ("flight", r"航班|飞行|\bflight\b|[A-Z]{2}\d{3,4}\b"), ("talk", r"演讲|答辩|seminar|讲座|\btalk\b|keynote|presentation"),
         ("class", r"上课|\b(CSCI|ENGG|AIST|CMSC|SEEM)\s?\d{4}\b|lecture")]
STUDY = re.compile(r"CUHK|中大|MedAir|seminar|课题组|导师|\b(CSCI|ENGG|AIST|CMSC|SEEM)\s?\d{4}\b", re.I)
WEEK = "一二三四五六日"


def kind_of(title):
    return next((k for k, rx in KINDS if re.search(rx, title, re.I)), "meeting")


def events(raw):
    """Feishu agenda items -> [{start,end,title,world,kind,all_day,free,tentative}]"""
    out = []
    for e in raw:
        if e.get("self_rsvp_status") == "decline":
            continue
        s, t = e.get("start_time") or {}, e.get("end_time") or {}
        all_day = "date" in s
        if all_day:
            a = dt.datetime.fromisoformat(s["date"]).replace(tzinfo=TZ)
            b = dt.datetime.fromisoformat(t.get("date") or s["date"]).replace(tzinfo=TZ)
            b = b if b > a else a + dt.timedelta(days=1)
        else:
            a, b = (dt.datetime.fromisoformat(x["datetime"]) for x in (s, t))
        title = (e.get("summary") or "（无标题）").strip()
        out.append({"start": int(a.timestamp()), "end": int(b.timestamp()), "title": title,
                    "world": "study" if STUDY.search(title) else "company", "kind": kind_of(title),
                    "all_day": all_day, "free": e.get("free_busy_status") == "free",
                    "tentative": e.get("self_rsvp_status") in ("needs_action", "tentative")})
    return out


def classes(text, start, end):
    """Weekly classes from PROGRAMME.md: 「… Term 2（2027-01-11 至 04-24）：CSCI1234（周三 15:30–18:15）、…」"""
    out = []
    for ln in text.splitlines():
        m = re.search(r"（(\d{4})-(\d\d)-(\d\d) 至 (?:(\d{4})-)?(\d\d)-(\d\d)）", ln)
        if not m:
            continue
        first = dt.date(int(m[1]), int(m[2]), int(m[3]))
        last = dt.date(int(m[4] or m[1]), int(m[5]), int(m[6]))
        for c in re.finditer(r"([A-Z]{4}\s?\d{4})[^（、。]*（周([一二三四五六日])\s*(\d\d?:\d\d)[–-](\d\d?:\d\d)", ln):
            day = first + dt.timedelta(days=(WEEK.index(c[2]) - first.weekday()) % 7)
            while day <= last:
                a, b = (dt.datetime.combine(day, dt.time(*map(int, x.split(":"))), TZ).timestamp() for x in (c[3], c[4]))
                if a < end and b > start:
                    out.append({"start": int(a), "end": int(b), "title": f"{c[1]} 上课", "world": "study",
                                "kind": "class", "all_day": False, "free": False})
                day += dt.timedelta(days=7)
    return out


def places(start, end, hours=((0, 1, 2, 3, 4), 9, 21)):
    """When Neal is normally at the office: the workstation and the stable international line are there. Free rows, so
    they never count as busy; the latest-start rule reads place and network from them."""
    out, day = [], dt.datetime.fromtimestamp(start, TZ).date()
    while day <= dt.datetime.fromtimestamp(end, TZ).date():
        if day.weekday() in hours[0]:
            a, b = (dt.datetime.combine(day, dt.time(h), TZ).timestamp() for h in hours[1:])
            out.append({"start": int(a), "end": int(b), "title": "在公司", "world": "company", "kind": "place", "all_day": False,
                        "free": True, "place": "office", "network": True})
        day += dt.timedelta(days=1)
    return out


def tasks(raw, ours):
    """Open Feishu tasks with a due date; the ones NOW.md created are skipped (NOW.md is read directly)."""
    out = []
    for t in raw:
        due = t.get("due_at")
        if t.get("completed") or not due or t.get("guid") in ours:
            continue
        title = re.sub(r"\s+", " ", re.sub(r"https?://\S+", "", t.get("summary") or "")).strip()
        out.append({"key": f"task:{t['guid']}", "title": title or "（只有链接的任务）", "at": int(dt.datetime.fromisoformat(due).timestamp()),
                    "world": "study" if STUDY.search(title) else "company", "source": "飞书任务"})
    return out


def lark(*args):
    p = subprocess.run([CLI, *args, "--as", "user"], capture_output=True, text=True, timeout=90,
                       env={**os.environ, "PATH": f"{Path(CLI).parent}:/usr/bin:/bin", "LARKSUITE_CLI_NO_UPDATE_NOTIFIER": "1"})
    d = json.loads(p.stdout[p.stdout.find("{"):] or "{}") if "{" in p.stdout else {}
    if not d.get("ok"):
        raise RuntimeError(((d.get("error") or {}).get("message") or p.stderr or "no answer")[:200])
    return d["data"]


def write(name, rows):
    path = state.root() / name
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    part = path.with_name(f".{name}.{os.getpid()}")
    part.write_text(json.dumps(rows, ensure_ascii=False))
    part.chmod(0o600)
    os.utime(part, (state.now(), state.now()))
    os.replace(part, path)


def iso(t):
    return dt.datetime.fromtimestamp(t, TZ).isoformat(timespec="seconds")


def run(_a=None):
    now, bad = state.now(), []
    start, end = now - 86400, now + 35 * 86400
    try:
        rows = events(lark("calendar", "+agenda", "--start", iso(start), "--end", iso(end)))
        rows += classes(PROGRAMME.read_text(), start, end) if PROGRAMME.exists() else []
        rows += places(start, end)
        seen, keep = set(), []
        for e in sorted(rows, key=lambda e: (e["start"], e["title"])):
            if (e["start"], e["end"], e["title"]) not in seen:
                seen.add((e["start"], e["end"], e["title"]))
                keep.append(e)
        write("calendar.json", keep)
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        bad.append(f"日历读不到：{type(e).__name__}")
    try:
        ours = set()
        with_ids = Path(os.environ.get("PARTNER_NOW_SYNC", Path.home() / "Dropbox/Xianghui/AI-Config/tools/now_sync_state.json"))
        if with_ids.exists():
            ours = set(re.findall(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", with_ids.read_text()))
        got = lark("task", "+get-my-tasks", "--complete=false", "--page-all",
                   "--due-start", iso(now - 2 * 86400), "--due-end", iso(now + 60 * 86400))
        write("tasks.json", tasks(got.get("items") or [], ours))
    except (RuntimeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        bad.append(f"飞书任务读不到：{type(e).__name__}")
    for b in bad:
        print(b)
    return 1 if bad else 0


def age():
    out = {}
    for name in ("calendar.json", "tasks.json"):
        p = state.root() / name
        out[name] = int(state.now() - p.stat().st_mtime) if p.exists() else None
    return out


def status(a):
    got = age()
    if a.json:
        print(json.dumps(got))
        return
    for name, label in (("calendar.json", "日历"), ("tasks.json", "飞书任务")):
        s = got[name]
        print(f"{label}：" + ("还没读过" if s is None else f"{s // 60} 分钟前更新" + ("（太旧，时间判断不准）" if s > 6 * 3600 else "")))


def register(sub):
    p = sub.add_parser("sync", help=__doc__.splitlines()[0]).add_subparsers(dest="cmd", required=True)
    p.add_parser("run").set_defaults(run=run)
    s = p.add_parser("status")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=status)
