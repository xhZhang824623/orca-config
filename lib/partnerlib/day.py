"""每天、每周、每月的固定节奏：早报要的数据、会后一问、周五提议、周日总览、月度体检

  day brief [--json]      for the morning brief: mode, what is Neal's turn, due soon, what was held, Monday's three results
  day cards               send the cards that are due now (the 5-minute tick calls this); at most once each
  day show NAME           print one card without sending it: evening | friday | sunday | month
A card waits until Neal can be reached, and is skipped for good when its time window ends. In 假期 and 出差 no routine card
goes out. Every line is built from stored state by fixed code; nothing here asks a model.
"""
import json
import subprocess
import time
from pathlib import Path

from . import state

BIN = Path(__file__).resolve().parents[2] / "bin"
DAY = 86400
# name: (weekdays or None, days of the month or None, from hour, until hour, title)
CARDS = {
    "evening": ((0, 1, 2, 3, 4), None, 18, 22, "会后一问：要记哪几条"),
    "friday": ((4,), None, 20, 23, "本周提议和变化"),
    "sunday": ((6,), None, 19, 23, "下周三个世界撞不撞"),
    "month": (None, (1, 2, 3), 12, 22, "伙伴月度体检"),
}


def worlds():
    return state.WORLDS.items()


def tool(*args):
    """Lines of another area's command, or a line that says it could not be read."""
    try:
        p = subprocess.run([str(BIN / "partner"), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return [f"{args[0]} 读不到"]
    if p.returncode:
        return [(p.stderr.strip().splitlines() or [f"{args[0]} 读不到"])[-1][:100]]
    return [ln for ln in p.stdout.splitlines() if ln.strip()]


def when(t):
    return time.strftime("%m-%d" + (" %H:%M" if time.strftime("%H:%M", time.localtime(t)) != "00:00" else ""), time.localtime(t))


def brief():
    from . import commit, deadlines, gate, job, modes, standby, work
    now = state.now()
    mode = modes.current()
    turn, soon, waiting = [], [], []
    for w, label in worlds():
        turn += [{"world": label, "what": o["title"], "why": o.get("why") or ""} for o in work.turn_items(w)]
        turn += [{"world": label, "what": c["title"], "why": f"答应了 {c['to']}"} for c in commit.mine(w)]
        waiting += [{"world": label, "what": c["title"], "who": c["owner"]} for c in commit.due(w, now) if c["turn"] != "neal"]
    due = sorted(deadlines.upcoming(now + 7 * DAY), key=lambda d: d["at"])
    from . import change
    for d in due:
        change.date_result(d, "brief", f"早报已采用 {d['at']}，未核实送达", "tested")
    soon = [{"world": state.WORLDS[d["world"]], "what": d["title"], "at": when(d["at"])} for d in due]
    out = {"mode": mode["name"], "mode_until": mode["until"] and when(mode["until"]), "turn": turn, "due": soon,
           "jobs": [job.line(j) for j in job.listing()[0]], "chase": waiting, "held": sum(1 for _ in gate._pending())}
    if (state.root() / "laptop.json").exists():
        out.update(standby=standby.brief(), laptop_unread=len(standby.inbox()))
    if time.localtime(now).tm_wday == 0:
        picks = [t["what"] for t in turn] + [d["what"] for d in soon]
        out["results"] = list(dict.fromkeys(picks))[:3]
    return out


def evening():
    from . import meet
    return meet.ask()


def friday():
    from . import decide, version
    since = time.strftime("%Y-%m-%d", time.localtime(state.now() - 7 * DAY))
    lines = []
    for w, label in worlds():
        got = tool("work", "stats", "--world", w, "--since", since)
        if got and "没有样本" not in got[0]:
            lines.append(f"**{label}** " + "，".join(got[:4]))
    drafts = [f"· {label}：{ln}" for w, label in worlds() for ln in tool("commit", "absence", "--world", w) if ln.startswith("授权草稿")]
    ladder = [f"· {label}：「{k['kind']}」连续 {k['matches']} 次和你想的一样，升到 {k['level'] + 1} 级？回「升级 {k['kind']}」"
              for w, label in worlds() for k in decide.ready(w)]
    part = [("**这周的变化**\n" + "\n".join(lines)) if lines else "",
            ("**可以交给别人的**（只是草稿）\n" + "\n".join(drafts)) if drafts else "",
            ("**可以少问你的**\n" + "\n".join(ladder)) if ladder else "", version.friday()]
    from . import change, branch
    recent = change.summary(since=state.now()-7*DAY)
    runs = branch.stats()
    if recent.get("targets") or recent.get("proposed") or runs["total"]:
        part.append(f"本周有更新的要求中，已有 {recent.get('verified',0)}/{recent.get('targets',0)} 处核验。"
                    f"待批 {recent.get('proposed',0)} 项。登记分支十分钟内核验 {runs['verified']}/{runs['total']}，"
                    f"超时 {runs['late']}，待查检查点 {runs['checkpoints_due']}。")
    return "\n\n".join(p for p in part if p)


def sunday():
    from . import focus, overview
    return "\n\n".join(p for p in (focus.card(), overview.card(), "\n".join(ln for ln in tool("start", "ledger") if "0 分钟" not in ln[-6:])) if p)


def month():
    last = time.localtime(state.now() - 5 * DAY)
    return "\n".join(tool("health", "report", "--month", time.strftime("%Y-%m", last)))


BUILD = {"evening": evening, "friday": friday, "sunday": sunday, "month": month}


def key(name, t):
    x = time.localtime(t)
    return f"card:{name}:" + (time.strftime("%Y-%m", x) if name == "month" else time.strftime("%Y-%m-%d", x))


def deliver(title, text):
    if state.fake("card", bot="assistant", title=title, text=text):
        return True, "fake"
    p = subprocess.run([str(BIN / "feishu-push"), "--as", "assistant", "--to", "dm", "--title", title], input=text,
                       capture_output=True, text=True, timeout=90)
    return p.returncode == 0, "sent" if p.returncode == 0 else (p.stderr or p.stdout).strip()[:200]


def cards():
    from . import modes, windows
    now, x, sent = state.now(), time.localtime(state.now()), []
    if modes.current()["name"] in ("holiday", "travel"):
        return sent
    for name, (weekdays, monthdays, start, end, title) in CARDS.items():
        if (weekdays and x.tm_wday not in weekdays) or (monthdays and x.tm_mday not in monthdays) or not start <= x.tm_hour < end:
            continue
        with state.Store("life", "day") as s:
            r = s.receipt(key(name, now))
        if (r and r["state"] == "done") or not windows.reachable(now):
            continue
        text = BUILD[name]()
        if not text.strip():
            continue                       # nothing to say: no card (a later tick looks again)
        got, _ = state.once("life", key(name, now), f"card {name}", lambda t=title, b=text: deliver(t, b), actor="day")
        if got == "done":
            sent.append(name)
    return sent


def register(sub):
    p = sub.add_parser("day", help=__doc__.splitlines()[0]).add_subparsers(dest="cmd", required=True)
    b = p.add_parser("brief")
    b.add_argument("--json", action="store_true")

    def show_brief(a):
        got = brief()
        if a.json:
            return print(json.dumps(got, ensure_ascii=False))
        if "standby" in got:
            print(got["standby"], f"笔记本待核对收件 {got['laptop_unread']} 项。")
        for k, label in (("turn", "轮到你"), ("due", "7 天内截止"), ("chase", "该去看一眼")):
            print(f"{label} {len(got[k])} 件" + "".join(f"\n　· {r['world']}：{r['what']}" for r in got[k]))
    b.set_defaults(run=show_brief)
    p.add_parser("cards").set_defaults(run=lambda a: print("发了：" + "、".join(cards() or ["没有到点的"])))
    s = p.add_parser("show")
    s.add_argument("name", choices=BUILD)
    s.set_defaults(run=lambda a: print(BUILD[a.name]() or "（没有内容，不会发）"))
