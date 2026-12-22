"""决定现在问还是等空档，合并交接卡，记录错过和打扰。

Use (object, revision, recipient, node) or "object:revision:recipient:node"
for reminders. A plain key identifies one unversioned DM. Kinds in the
active mode's now list and object keys matching its scope get priority.
"""
import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import modes, state, windows

SG = ZoneInfo("Asia/Singapore")
URGENT = {"incident_prod", "incident_safety", "deadline_24h"}
ASK = {"ask", "question", "decision", "choice", "proposal", "latest_start"}
ALARM = "急事请看"
HANDOVER = "空档交接清单"


@contextlib.contextmanager
def _lock():
    # Serialize selection through settlement, including overlapping timer runs.
    # No Store transaction may be open across once().
    state.root().mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(state.root(), os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def deliver(bot, title, text):
    """Transport boundary, replaceable in offline integrations."""
    push = Path(__file__).resolve().parents[2] / "bin/feishu-push"
    cmd = [str(push), "--as", bot, "--to", "dm", "--title", title]
    if title == ALARM:
        cmd.append("--urgent")
    try:
        # Newer push helpers merge these lines with their own waiting cards.
        if title == HANDOVER and '"--hand-over"' in push.read_text():
            cmd.extend(["--hand-over", text])
        return subprocess.run(cmd, input=text, text=True, capture_output=True, timeout=90).returncode == 0
    except OSError:
        return False


def _identity(key):
    if isinstance(key, str):
        match = re.fullmatch(r"(.+?):v?(\d+):([^:]+):([^:]+)", key)
        if not match:
            return key, 0, "dm", "once"
        key = match.groups()
    try:
        obj, version, recipient, node = key
        return str(obj), int(version), str(recipient), str(node)
    except (TypeError, ValueError):
        raise state.Refused("提醒需要对象、版本、收件人和提醒节点")


def _stale(s, obj, version):
    if not version:
        return False
    try:
        return s.get(obj)["rev"] > version
    except state.Refused:
        return False  # external calendar object, version tracked by notices


def _decide_by(r):
    prep = r["prep"] * 60
    return r["closes"] - prep - (900 + 0.25 * prep)


def _last(t, by, *, start=False):
    """No later ten-minute gap between the next absence and the decision."""
    if by - t < 600:
        return True
    cursor = None
    for a, b, _, ok in windows.busy(t, by + 1):
        if not ok:
            if cursor is not None and a - cursor >= 600:
                return False
            cursor = max(cursor or t, b)
    return start if cursor is None else by - cursor < 600


def _route(r, mode, t, store=None):
    kind, closes = r["category"], r.get("closes")
    if kind in URGENT and (kind != "deadline_24h" or closes is None or t < closes <= t + 86400):
        return "urgent"
    if r["urgent"] and mode["name"] == "normal" and all(
            ok or why == "会议" for _, _, why, ok in windows.busy(t, t + 1)):
        return "urgent"
    if closes is not None and closes <= t:
        return "gap"
    if not r["urgent"] and (closes is None or closes > t + 3600):
        from .change import usable
        def quiet(s):
            return any(usable(c,t) and (not closes or c["until"] < _decide_by(r))
                       for c in s.find("change","active",key="quiet"))
        if store is not None:
            held = quiet(store)
        else:
            with state.Store(r["world"],"gate") as s:
                held = quiet(s)
        if held:
            return "wait"
    available = windows.reachable(t)
    if kind == "latest_start":
        # No lead time means the work must begin immediately.
        return "now" if available and (closes is None or _last(t, closes, start=True)) else "wait"
    if available and (kind == "no_slot" or (closes is not None and _last(t, _decide_by(r)))):
        return "now"
    if any(tag in mode["now"] for tag in (kind, r["obj"], r["bot"])):
        return "now" if available else "gap"
    rule = mode["defer"].get(r["world"])
    if rule == "20:00":
        created = datetime.fromtimestamp(r["created"], SG)
        evening = created.replace(hour=20, minute=0, second=0, microsecond=0)
        if created >= evening:
            evening += timedelta(days=1)
        if t >= evening.timestamp():
            return "gap"
    return "defer" if rule else "gap"


def _lines(r, t):
    closes = r.get("closes")
    label = "请决定：" if r["category"] in ASK else ""
    if closes is not None and closes <= t:
        label = "已过期，按默认处理："
    body = label + r["text"]
    if closes is not None and r["category"] != "latest_start":
        body += datetime.fromtimestamp(closes, SG).strftime("（%m-%d %H:%M 截止）")
        if closes > t and r["category"] in ASK:
            body += datetime.fromtimestamp(_decide_by(r), SG).strftime("\n请在 %m-%d %H:%M 前决定")
    prep = "" if r["category"] in ("latest_start", "no_slot") else f'准备 {r["prep"]:g} 分钟，'
    body += f'\n{prep}错过：{r.get("cost") or "未说明"}'
    return "\n".join(line[i:i + 60] for line in body.splitlines() for i in range(0, len(line), 60))


def _mark(rows, **fields):
    for r in rows:
        with state.Store(r["world"], "gate") as s:
            r.update(s.update(r, **fields))


def _send(rows, bot, title, t):
    # Persist only a digest in the shared receipt, never the private overview.
    ids = sorted((r["world"], r["id"]) for r in rows)
    key = "gate:" + hashlib.sha256(json.dumps(ids).encode()).hexdigest()
    world = rows[0]["world"] if len(rows) == 1 else "life"
    body = "\n\n".join(_lines(r, t) for r in rows)
    _mark(rows, batch=key, receipt_world=world)

    def do():
        if state.fake("card", bot=bot, title=title, text=body):
            return True, "fake"
        ok = deliver(bot, title, body)
        return ok, "已发送" if ok else "发送失败"

    try:
        outcome, _ = state.once(world, key, "gate", do, actor="gate")
    except subprocess.TimeoutExpired:
        # The push might already have arrived. Leave the intent for reconciliation.
        outcome = "unknown"
    if outcome == "unknown":
        _mark(rows, status="unknown")
    if outcome in ("done", "already"):
        _mark(rows, status="sent")
        return True
    return False


def offer(world, key, text, *, kind, bot, urgent=False, closes=None, prep_min=0, cost=None):
    state.check_world(world)
    if bot not in state.BOT_WORLD or state.BOT_WORLD[bot] not in (None, world):
        raise state.Refused("请用这个世界的助手")
    if prep_min < 0 or not math.isfinite(prep_min) or (closes is not None and not math.isfinite(closes)):
        raise state.Refused("请检查准备时间和截止时间")
    obj, version, recipient, node = _identity(key)
    with _lock():
        t, mode = state.now(), modes.current()
        with state.Store(world, "gate") as s:
            prior = s.find("notice", obj=obj)
            if _stale(s, obj, version) or any(r["version"] > version for r in prior):
                return "dropped"
            for r in prior:
                if r["version"] < version:
                    if r["status"] == "held":
                        s.update(r, "supersede", status="void")
                elif (r["recipient"], r["node"]) == (recipient, node):
                    return "held" if r["status"] == "held" else "dropped"
            data = dict(obj=obj, version=version, recipient=recipient, node=node, text=text, category=kind,
                        bot=bot, urgent=urgent, closes=closes, prep=prep_min, cost=cost)
            route = _route(dict(data, world=world, created=t), mode, t, s)
            item = s.add("notice", text[:24], "held", deferred=route == "defer", **data)
        if route in ("urgent", "now") and _send([item], bot, ALARM if route == "urgent" else "请你看看", t):
            return "now"
        return "held"


def _pending():
    for world in state.WORLDS:
        with state.Store(world, "gate") as s:
            rows = s.find("notice", "held")
            for r in rows:
                if _stale(s, r["obj"], r["version"]):
                    r.update(s.update(r, "supersede", status="void"))
        for r in rows:
            if r["status"] == "void":
                continue
            if "batch" in r:  # interrupted between send and marking all members
                with state.Store(r["receipt_world"], "gate") as s:
                    rec = s.receipt(r["batch"])
                if rec and rec["state"] in ("done", "intent"):
                    _mark([r], status="sent" if rec["state"] == "done" else "unknown")
                    continue
            yield r


def release():
    with _lock():
        t, mode = state.now(), modes.current()
        ready = []
        sent = 0
        try:
            # A ten-minute gap can start between two five-minute ticks.
            left, right = windows.next_gap(t - 600)
            gap = left <= t < right
        except state.Refused:
            gap = False
        for r in _pending():
            route = _route(r, mode, t)
            if route == "urgent":
                sent += _send([r], r["bot"], ALARM, t)
            elif route == "now" or (route == "gap" and gap):
                ready.append(r)
            elif route == "defer" and not r["deferred"]:
                _mark([r], deferred=True)
        if ready:
            ready.sort(key=lambda r: (r["category"] not in ASK, r.get("closes") or math.inf, r["created"]))
            if _send(ready, "assistant", HANDOVER, t):
                sent += len(ready)
        return sent


def _log(a):
    with state.Store(a.world, "gate") as s:
        s.log("gate_" + a.event, why=a.why)


def _stats(a):
    counts = dict(missed=0, interrupted=0, unknown=0)
    for world in state.WORLDS:
        with state.Store(world, "gate") as s:
            for event in ("missed", "interrupted"):
                counts[event] += len(s.history(action="gate_" + event))
            counts["unknown"] += len(s.find("notice", "unknown"))
    if a.json:
        print(json.dumps(counts))
    else:
        print("错过 {missed} 次，打扰 {interrupted} 次，发送待核对 {unknown} 件".format(**counts))


def register(sub):
    cmd = sub.add_parser("gate").add_subparsers(required=True)
    for event in ("missed", "interrupted"):
        p = cmd.add_parser(event)
        p.add_argument("--why", required=event == "missed")
        p.add_argument("--world", choices=state.WORLDS, default="life")
        p.set_defaults(run=_log, event=event)
    p = cmd.add_parser("stats")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_stats)
    cmd.add_parser("release").set_defaults(run=lambda a: print(f"已交接 {release()} 件"))
    p = cmd.add_parser("offer")
    p.add_argument("--world", choices=state.WORLDS, required=True)
    for arg in ("key", "text", "kind"):
        p.add_argument("--" + arg, required=True)
    p.add_argument("--bot", default="assistant")
    p.add_argument("--urgent", action="store_true")
    p.add_argument("--closes", type=float, help="截止时间戳（秒）")
    p.add_argument("--prep-min", type=float, default=0)
    p.add_argument("--cost")
    p.set_defaults(run=lambda a: print({"now": "已发送", "held": "稍后交接", "dropped": "已去重"}[
        offer(a.world, a.key, a.text, kind=a.kind, bot=a.bot, urgent=a.urgent,
              closes=a.closes, prep_min=a.prep_min, cost=a.cost)]))
