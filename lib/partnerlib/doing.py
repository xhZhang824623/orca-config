"""「X 在干嘛」「为什么停了」：直接从状态里答，不用现场排查

  doing show [BOT] [--json]    one line per assistant: working or idle, last step at, which model, open jobs with ETA, what
                               it waits for. BOT is a push key (ds, tele, cuhk …)
Evidence is Orca's own journal, the live cards and the model switch record; anything unreadable is said to be unknown.
"""
import importlib.machinery
import importlib.util
import json
import time
from pathlib import Path

from . import state

BIN = Path(__file__).resolve().parents[2] / "bin"
STUCK = 15 * 60


def push():
    loader = importlib.machinery.SourceFileLoader("feishu_push", str(BIN / "feishu-push"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("feishu_push", loader))
    loader.exec_module(mod)
    return mod


def hm(t):
    return time.strftime("%H:%M" if abs(state.now() - t) < 72000 else "%m-%d %H:%M", time.localtime(t))


def one(fp, key):
    now = state.now()
    act = fp.bot_activity(key, now)
    turn = fp.home_turn(key) or {}
    jobs = []
    for k, task, t in fp.all_tasks():
        if k != key or t.get("state") not in fp.OPEN:
            continue
        steps = t.get("steps") or []
        step = next((s["text"] for s in steps if s["state"] == "run"), "")
        jobs.append({"task": task, "title": t["title"], "state": t["state"], "step": step, "eta": t.get("eta_ts"),
                     "late": fp.overdue(t, now) or None, "updated": t["updated_ts"]})
    if not act:
        mode, text = "unknown", "看不到它的活动记录，不确定"
    elif act.get("what") == fp.ASKING:
        mode, text = "asking", f"停在一个问题上，{hm(act['ts'])} 起等你回答"
    elif not act["idle"] and now - act["ts"] <= STUCK:
        mode, text = "working", f"在干活{'（' + act['what'] + '）' if act['what'] else ''}，最后一步 {hm(act['ts'])}"
    elif not act["idle"]:
        mode, text = "quiet", f"说在跑，但 {hm(act['ts'])} 之后没有动静，可能卡住了"
    elif turn.get("stopped"):
        mode, text = "stopped", f"{hm(turn['stopped'])} 被你叫停，之后没接着做"
    else:
        mode, text = "idle", f"没有在跑的事，最后一次活动 {hm(act['ts'])}"
    if mode == "idle" and any(j["state"] == "running" for j in jobs):
        text += "；有没收尾的任务，见下"
    return {"bot": key, "name": fp.BOTS[key]["name"], "mode": mode, "text": text, "jobs": jobs}


def rows(key=None):
    fp = push()
    if key and key not in fp.BOTS:
        raise state.Refused(f"没有这个助手：{key}。可以问：{'、'.join(fp.BOTS)}")
    keys = [key] if key else list({b["name"]: k for k, b in reversed(fp.BOTS.items())}.values())[::-1]   # one per name
    return [one(fp, k) for k in keys]


def show(a):
    got = rows(a.bot)
    if a.json:
        print(json.dumps(got, ensure_ascii=False))
        return
    for r in got:
        print(f"{r['name']}：{r['text']}")
        for j in r["jobs"]:
            word = "等你定" if j["state"] == "decide" else j["step"] or "进行中"
            print(f"　· {j['title']}：{word}" + (f"，预计 {hm(j['eta'])}" if j["eta"] else "") + (f"，{j['late']}" if j["late"] else ""))


def register(sub):
    p = sub.add_parser("doing", help=__doc__.splitlines()[0]).add_subparsers(dest="cmd", required=True)
    s = p.add_parser("show")
    s.add_argument("bot", nargs="?")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=show)
