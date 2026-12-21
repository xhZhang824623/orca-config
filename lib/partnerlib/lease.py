"""协调登记、启动前核对和接管时的待发核验。"""
import fcntl
import json
import os
import socket
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from . import state


class FileRecord:
    """One pre-existing JSON row. A missing mount is never an invitation to take over."""

    def __init__(self, path):
        self.path = Path(path)

    def read(self):
        return json.loads(self.path.read_bytes())

    def replace(self, previous, row):
        with (self.path.parent / ".record.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.read() != previous:
                raise state.Refused("登记已变，请重新核对")
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
                f.write(json.dumps(row).encode())
            Path(f.name).replace(self.path)


def config():
    """A machine-local binding. Never silently borrow a real registration in a sandbox."""
    path = Path.home() / ".config/partner/coordination.json"
    if os.getenv("PARTNER_STATE") or os.getenv("PARTNER_FAKE") or not path.exists():
        return {}
    try:
        conf = json.loads(path.read_text())
        if not all(isinstance(conf[k], str) and conf[k] for k in ("device", "base", "table", "record")):
            raise ValueError
        return conf
    except (OSError, ValueError, KeyError, TypeError):
        raise state.Refused("协调设备配置不可用，暂停对外发送") from None


def sending_allowed():
    conf = config()
    if not conf:
        return True
    return not (state.root() / "laptop.hold").exists() and local(conf["device"])["status"] == "holder"


class BaseRecord:
    """One pre-provisioned Base row, written only on explicit handover."""

    def request(self, row=None):
        # Each start needs a fresh observation. A write is identified by its term.
        conf = config()
        kind = "get" if row is None else "upsert"
        key = "lease:" + (uuid.uuid4().hex if row is None else f'{row["number"]}:{row["holder"]}')

        def do():
            if state.fake("lease-" + kind, row=row):
                return True, "fake"
            try:
                cmd = [os.getenv("PARTNER_LARK_CLI", "lark-cli"), "base", "+record-" + kind, "--as", "user", "--format", "json",
                       "--base-token", conf.get("base") or os.environ["PARTNER_BASE_TOKEN"], "--table-id", conf.get("table") or os.environ["PARTNER_BASE_TABLE"],
                       "--record-id", conf.get("record") or os.environ["PARTNER_BASE_RECORD"]]
                if row is not None:
                    cmd += ["--json", json.dumps(row)]
                p = subprocess.run(cmd, capture_output=True, timeout=30, check=True)
                data = json.loads(p.stdout)["data"]
                if row is not None:
                    return True, "ok"
                fields = data["fields"]
                cells, = data["data"]
                record = dict(zip(fields, cells, strict=True))
                record["holder"] = record["holder"] or ""
                return True, json.dumps(record)
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
                return False, "无法读取或更新登记"

        if row is None:  # Reads must always be fresh and never fill the action journal.
            ok, value = do()
            status = "done" if ok else "unknown"
        else:
            status, value = state.once("life", key, "lease", do, actor="lease")
        if status not in ("done", "already") or value == "fake":
            raise OSError
        return value

    def read(self):
        return json.loads(self.request())

    def replace(self, previous, row):
        if self.read() != previous:
            raise state.Refused("登记已变，请重新核对")
        self.request(row)


def local(name, number=None, held=False):
    with state.Store("life", "lease") as s:
        obj = next(iter(s.find("lease", title=name)), None)
        if number is None:
            return obj or {"number": 0, "status": "reader"}
        status = "holder" if held else "reader"
        if not obj:
            return s.add("lease", name, status, number=number)
        if obj["number"] > number or (obj["number"] == number and obj["status"] == status):
            return obj
        return s.update(obj, status=status, number=number)


def coordinate(store, name, command, confirmed_by=None):
    if command == "take" and confirmed_by != "neal":
        raise state.Refused("接管需要你本人确认")
    mine = local(name)
    held = mine["status"] == "holder" and not (state.root() / "laptop.hold").exists()
    try:
        row = store.read()
        if (type(row["number"]) is not int or row["number"] < 0 or
                not isinstance(row["holder"], str) or not isinstance(row["at"], (int, float))):
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError):
        if command != "may-send":
            raise state.Refused("协调登记不可用，保留原有角色")
        return dict(may_send=held, reachable=False, number=mine["number"])
    held = held and row["holder"] == name and row["number"] == mine["number"]
    if not held:
        local(name, max(mine["number"], row["number"]))
    if command == "show":
        return row
    if command == "may-send":
        return dict(may_send=held, reachable=True, number=row["number"])
    if row["number"] < mine["number"]:
        raise state.Refused("登记比本机记录旧，不能接管")
    take = command == "take"
    if not take and not held:
        raise state.Refused("只有当前协调设备可以交还")
    new = dict(holder=name if take else "", number=row["number"] + 1, at=int(state.now()))
    if not take:
        local(name, row["number"])  # fail closed even if disconnected during release
    try:
        store.replace(row, new)
        if store.read() != new:
            raise state.Refused("登记已变，请重新核对")
    except (OSError, ValueError, TypeError, KeyError):
        raise state.Refused("无法确认协调登记，请重新核对")
    local(name, new["number"], take)
    return new


def outbox(op, world, key):
    """The delivery adapter owns the original message and its destination."""
    if not os.getenv("PARTNER_OUTBOX"):
        return "unknown"
    try:
        p = subprocess.run([os.environ["PARTNER_OUTBOX"], op, world, key], check=True,
                           timeout=30, capture_output=True, text=True)
        return p.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def recover(world, term):
    with state.Store(world, "lease") as s:
        rows = s.db.execute("SELECT key,action FROM receipts WHERE state='intent' ORDER BY at").fetchall()
    result = []
    for key, action in rows:
        if action not in ("card", "send", "feishu", "message", "push"):
            continue

        def probe():
            if state.fake("verify", world=world, key=key):
                return True, "fake"
            return True, outbox("verify", world, key)

        def verify(k):
            status, seen = state.once(world, f"lease:verify:{term}:{k}", "verify", probe, actor="lease")
            if status not in ("done", "already"):
                return None
            if seen == "fake":
                events = [json.loads(line) for line in Path(os.environ["PARTNER_FAKE"]).read_text().splitlines()]
                if any(e.get("key") == k and e.get("world") == world and e["kind"] == "unavailable" for e in events):
                    return None
                return any(e.get("key") == k and e.get("world") == world and e["kind"] == action for e in events)
            return {"found": True, "missing": False}.get(seen)

        def send():
            if state.fake(action, world=world, key=key):
                return True, "fake"
            if outbox("send", world, key) != "done":
                raise OSError  # leave the intent unresolved for the next verification
            return True, "done"

        try:
            status, _ = state.once(world, key, action, send, verify=verify, actor="lease")
        except (OSError, ValueError):
            status = "unknown"
        result.append(dict(world=world, key=key, status=status))
    return result


def main(a):
    with state.Store("life", "lease") as s:
        device = next(iter(s.find("device")), None)
    if device:
        partner = Path(__file__).resolve().parents[2] / "bin/partner"
        p = subprocess.run([sys.executable, partner, "device", "list", "--json"], capture_output=True)
        if p.returncode or not any(d["local"] for d in json.loads(p.stdout)):
            raise state.Refused("无法核对本机授权，请检查设备清单")
    name = device["title"] if device else config().get("device") or os.getenv("PARTNER_DEVICE", socket.gethostname())
    adapter = FileRecord(a.file) if a.file else BaseRecord()
    with (state.root() / ".lease.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        row = coordinate(adapter, name, a.command, getattr(a, "confirmed_by", None))
        if a.command == "take":
            worlds = device["worlds"] if device else state.WORLDS
            row["pending"] = [item for w in worlds for item in recover(w, row["number"])]
    if a.json:
        print(json.dumps(row, ensure_ascii=False))
    elif a.command == "may-send":
        print("可以发送" if row["may_send"] else "只读，不能发送")
        if not row["reachable"]:
            print("登记不可用，沿用原有角色")
    else:
        print("协调设备", row["holder"] or "已交还", "第", row["number"], "次")
        labels = {"done": "已补发", "already": "已发过", "unknown": "查不到，请你核对"}
        for i, item in enumerate(row.get("pending", []), 1):
            print(state.WORLDS[item["world"]], "待发", i, labels[item["status"]])
    if row.get("may_send") is False:
        return 3


def register(sub):
    commands = sub.add_parser("lease").add_subparsers(dest="command", required=True)
    for command in ("show", "take", "give-back", "may-send"):
        p = commands.add_parser(command)
        p.add_argument("--file", default=os.getenv("PARTNER_LEASE_FILE"))
        p.add_argument("--json", action="store_true")
        if command == "take":
            p.add_argument("--confirmed-by")
        p.set_defaults(run=main)
