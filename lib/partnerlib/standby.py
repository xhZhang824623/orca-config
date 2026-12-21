"""工作站到笔记本的心跳、限量副本、收件和接管对账。"""
import fcntl
import hashlib
import json
import os
import re
import subprocess

from . import deadlines, lease, state

SSH = ["ssh", "-oBatchMode=yes", "-oConnectTimeout=6", "-oStrictHostKeyChecking=yes",
       "-oUpdateHostKeys=no", "-oClearAllForwardings=yes", "Laptop", ".local/bin/partner-watch receive"]


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def load():
    path = state.root() / "laptop.json"
    return json.loads(path.read_text()) if path.exists() else {}


def save(data):
    path = state.root() / "laptop.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.chmod(0o600)
    tmp.replace(path)


def snapshot(now, previous):
    rows, broken = deadlines._read()
    pending, reminders, index = [], [], {}
    for world in state.WORLDS:
        with state.Store(world, "standby") as store:
            for r in store.db.execute("SELECT key,at FROM receipts WHERE state='intent' ORDER BY at DESC LIMIT 100"):
                pending.append(dict(id=digest(r[0]), at=r[1], world=world))
            for r in rows:
                if r["world"] != world or not now-7*86400 <= r["at"] <= now+35*86400:
                    continue
                nodes = []
                for start, key in deadlines._nodes(r):
                    index[digest(key)] = (world, key)
                    receipt = store.receipt(key)
                    nodes.append(dict(id=digest(key), start=start,
                                      seen=bool(receipt and receipt["state"] in ("done", "intent"))))
                if r["at"] >= now:
                    reminders.append(dict(at=r["at"], title=r["title"][:64], nodes=nodes))
    tick = state.root() / "tick.json"
    tasks = state.root() / "tasks.json"
    tick_ok = tick.exists() and 0 <= now-tick.stat().st_mtime < 900
    fresh = tasks.exists() and 0 <= now-tasks.stat().st_mtime < 3600
    frame = dict(version=1, time=now, rows=reminders, pending=pending, valid=not broken and fresh,
                 healthy=tick_ok and not broken and fresh, term=lease.local("workstation")["number"],
                 ack=previous.get("ack", []), accepted=previous.get("accepted"))
    return frame, index


def transfer(frame):
    if os.getenv("PARTNER_FAKE") or os.getenv("PARTNER_STATE"):
        raise state.Refused("隔离运行不连接笔记本")
    raw = json.dumps(frame, ensure_ascii=False).encode()
    if len(raw)>2_000_000:
        raise state.Refused("副本过大")
    out = subprocess.run(SSH, input=raw, capture_output=True, timeout=24, check=True)
    return json.loads(out.stdout)


def record_items(reply, index):
    acknowledged = []
    for key, item in reply["queue"].items():
        if (not re.fullmatch("[0-9a-f]{32}", key) or item["world"] not in state.WORLDS or
                not isinstance(item["text"], str) or not 0 < len(item["text"]) <= 2000):
            raise ValueError
        with state.Store(item["world"], "standby") as s:
            if not s.find("laptop_note", external_id=key):
                s.add("laptop_note", "笔记本待办", "pending", external_id=key,
                      text=item["text"], noted_at=item["at"])
        acknowledged.append(key)
    for token, result in reply["sent"].items():
        if token not in index or result["status"] not in ("intent", "done"):
            continue
        world, key = index[token]
        with state.Store(world, "standby") as s:
            old = s.receipt(key)
            if old and old["state"] != "failed":
                continue
            # Do not claim a Feishu delivery. A separate local notice satisfied this reminder.
            s.db.execute("""INSERT INTO receipts VALUES(?,?,'laptop_notice',?,'laptop',?)
                         ON CONFLICT(key) DO UPDATE SET action='laptop_notice',result='laptop',
                         state=excluded.state,updated=excluded.updated WHERE receipts.state='failed'""",
                         (key, result["at"], result["status"], state.now()))
            s.log("laptop_notice", key=key, outcome=result["status"])
    return acknowledged


def reconcile(reply, current, registry):
    """Only mirror an explicit action. Never silently reclaim a role from another device."""
    mode, base, seq = reply["mode"], reply["base"], reply["seq"]
    if mode == "standby":
        return
    if mode not in ("active","return") or type(base) is not int or base <= 0 or type(seq) is not int:
        raise state.Refused("接管版本无效")
    if seq < current.get("accepted", 0):
        raise state.Refused("旧请求已失效")
    marker = state.root() / "laptop.hold"
    if (mode=="active" and current.get("accepted")==seq and marker.exists()
            and lease.local("workstation")["number"]==base+1):
        return
    marker.touch(mode=0o600)
    with (state.root()/".lease.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        row = registry.read()
        before = (row["holder"], row["number"])
        if mode == "active" and before == ("workstation",base):
            registry.replace(row,dict(holder="laptop",number=base+1,at=int(state.now())))
        elif mode == "return" and before == ("laptop",base+1):
            registry.replace(row,dict(holder="workstation",number=base+2,at=int(state.now())))
        latest = registry.read()
        after = (latest["holder"],latest["number"])
        if mode == "active" and after == ("laptop",base+1):
            lease.local("workstation",base+1,False)
        elif mode == "return" and after in (("workstation",base),("workstation",base+2)):
            lease.local("workstation",latest["number"],True)
            marker.unlink(missing_ok=True)
        else:
            raise state.Refused("协调号不一致，保留只读并等待核对")
        current["accepted"] = seq


def sync(send=transfer, registry=None):
    with (state.root() / "laptop-sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load()
        frame, index = snapshot(state.now(), data)
        reply = send(frame)
        if reply["last"] != frame["time"]:
            raise ValueError
        with (state.root() / "tick.lock").open("a") as tick_lock:
            fcntl.flock(tick_lock, fcntl.LOCK_EX)
            ack = record_items(reply,index)
            reconcile(reply,data,registry or lease.BaseRecord())
        data.update(last=frame["time"], role=reply["mode"], valid=frame["valid"], count=reply["count"],
                    pending=len(frame["pending"]), ack=ack)
        save(data)


def brief():
    data = load()
    if not data:
        return "笔记本待连接"
    ago = max(0,int(state.now()-data["last"]))
    roles = {"standby":"待命","active":"接管中","return":"交还中"}
    label = roles[data["role"]] if ago<300 else "连接待核对"
    return f"笔记本{label}，上次同步 {ago} 秒前，截止 {data['count']} 项，待核对 {data['pending']} 项。"


def inbox():
    rows = []
    for world in state.WORLDS:
        with state.Store(world, "standby") as s:
            rows.extend(s.find("laptop_note","pending"))
    return rows


def run(a):
    if a.cmd=="sync":
        if not lease.config() or lease.config()["device"]!="workstation":
            raise state.Refused("仅供已登记的工作站同步")
        try:
            sync()
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            raise state.Refused("未核实笔记本同步，原回执保留，下轮再试") from None
    elif a.cmd=="inbox":
        print(json.dumps(inbox(),ensure_ascii=False))
    elif a.cmd=="filed":
        with state.Store(a.world,"standby") as s:
            item=s.get(a.id)
            if item["kind"]!="laptop_note" or not a.reference.strip():
                raise state.Refused("需要对应待办和处理依据")
            s.update(item,"filed",status="filed",reference=a.reference)
    else:
        print(brief())


def register(sub):
    commands = sub.add_parser("standby",help=__doc__).add_subparsers(dest="cmd",required=True)
    for name in ("sync","status","inbox","filed"):
        p = commands.add_parser(name)
        p.set_defaults(run=run)
        if name=="filed":
            p.add_argument("id")
            p.add_argument("--world",choices=state.WORLDS,required=True)
            p.add_argument("--reference",required=True)
