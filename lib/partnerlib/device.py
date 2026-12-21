"""设备加入、按世界授权和吊销。"""
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from . import state


def run(*args, data=b""):
    p = subprocess.run(args, input=data, capture_output=True, timeout=60)
    if p.returncode:
        raise state.Refused("钥匙或设备清单验证失败，请检查后再试")
    return p.stdout


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    Path(f.name).replace(path)


def encode(obj):
    return json.dumps(obj, sort_keys=True).encode()


def code(request, admin):
    return hashlib.sha256(encode([request, admin])).hexdigest()[:12]


def roster(path, me):
    if not path.exists() and not me["generation"]:
        return {"generation": 0, "devices": {}}
    body, signature = json.loads(path.read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        allowed, sig = Path(tmp) / "allowed", Path(tmp) / "sig"
        allowed.write_text("admin " + me["admin"] + "\n")
        sig.write_text(signature)
        run("ssh-keygen", "-Y", "verify", "-f", allowed, "-I", "admin", "-n", "partner",
            "-s", sig, data=encode(body))
    if body["generation"] < me["generation"]:
        raise state.Refused("同步目录里的设备清单过旧")
    return body


def join(a, via, s, me):
    worlds = sorted({state.check_world(w) for group in a.worlds for w in group.split(",")})
    if me and (a.name != me["title"] or worlds != me["worlds"]):
        raise state.Refused("这台设备已有申请，不能换名或更改范围")
    base = state.root() if os.getenv("PARTNER_STATE") else Path.home() / ".config/partner"
    key = Path(os.getenv("PARTNER_AGE_KEY", base / "age/device.key")).absolute()
    key.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not key.exists():
        run("age-keygen", "-o", key)
    key.chmod(0o600)
    pub = run("age-keygen", "-y", key).decode().strip()
    # First pairing pins the administrator's public signing key on this device.
    admin = via / "admin.pub"
    if not admin.exists():
        if me or (via / "devices.json").exists():
            raise state.Refused("缺少原来的管理公钥")
        sign = key.parent / "admin"
        if not sign.exists():
            run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "admin", "-f", sign)
        with admin.open("xb") as f:
            f.write(sign.with_suffix(".pub").read_bytes())
    pinned = admin.read_text().strip()
    if not me:
        s.add("device", a.name, "pending", via=str(via), key=str(key), pub=pub, worlds=worlds,
              admin=pinned, generation=0)
    elif me["pub"] != pub or me["status"] != "pending" or me["admin"] != pinned:
        raise state.Refused("这台设备已有登记")
    req = dict(name=a.name, worlds=worlds, pub=pub)
    atomic(via / (a.name + ".request"), encode(req))
    return {"code": code(req, pinned), "worlds": worlds}


def rekey(path, key, recipients, world=None):
    raw = run("age", "-d", "-i", key, path)
    if world and json.loads(raw)["world"] != world:
        raise state.Refused("现场与所在世界不符，已停止重新加密")
    data = run("age", *(arg for pub in recipients for arg in ("-r", pub)), data=raw)
    if run("age", "-d", "-i", key, data=data) != raw:
        raise state.Refused("重新加密后内容不符")
    atomic(path, data)
    return raw


def fingerprint(pub):
    return hashlib.sha256(pub.encode()).hexdigest()


def remove_legacy_key(key, revoked):
    # partner-secrets has one all-world bundle. Never add a scoped recipient here.
    default = state.root() if os.getenv("PARTNER_STATE") else Path.home() / "partner"
    folder = Path(os.getenv("PARTNER_SECRETS", default / "secrets"))
    path = folder / "recipients.txt"
    if not path.is_file():
        return []
    lines = path.read_text().splitlines()
    keep = [line for line in lines if fingerprint(line.split("#")[0].strip()) != revoked]
    if lines == keep:
        return []
    keys = [line.split()[0] for line in keep if line.strip().startswith("age1")]
    blob = folder / "secrets.json.age"
    secrets = json.loads(rekey(blob, key, keys)) if blob.exists() else {}
    atomic(path, ("\n".join(keep) + "\n").encode())
    return [f"{group}/{name}" for group, entries in secrets.items() for name in entries]


def change(a, via, me, body):
    devices = body["devices"]
    retired = body.setdefault("retired", {})
    key = Path(me["key"])
    if devices and devices.get(me["title"], {}).get("role") != "admin":
        raise state.Refused("请在管理设备上操作")
    if not devices and (a.command != "approve" or a.name != me["title"]):
        raise state.Refused("请先在首台设备上核对自己的申请")
    if a.command == "approve":
        path = via / (a.name + ".request")
        req = json.loads(path.read_bytes())
        if code(req, me["admin"]) != a.code or req["name"] != a.name:
            raise state.Refused("申请与核对码不符")
        if (a.name in devices or a.name in retired or any(d["pub"] == req["pub"] for d in devices.values())
                or any(d["digest"] == fingerprint(req["pub"]) for d in retired.values())):
            raise state.Refused("名字或钥匙已经用过")
        if not set(req["worlds"]) <= set(me["worlds"]):
            raise state.Refused("不能批准自己没有的世界")
        target = devices[a.name] = dict(req, role="member" if devices else "admin")
    else:
        if a.name == me["title"] or (a.name not in devices and a.name not in retired):
            raise state.Refused("只能吊销已批准的其他设备")
        if a.name in devices:
            old = devices.pop(a.name)
            retired[a.name] = dict(digest=fingerprint(old["pub"]), worlds=old["worlds"])
        target = retired[a.name]

    body["generation"] += 1
    signature = run("ssh-keygen", "-Y", "sign", "-f", key.parent / "admin", "-n", "partner",
                    data=encode(body)).decode()
    # Only publish a roster signed by our pinned administrator.
    if (key.parent / "admin.pub").read_text().strip() != me["admin"]:
        raise state.Refused("管理钥匙不符")
    # Withdraw access before touching old files. A failed rotation can be retried by name.
    if a.command == "revoke":
        atomic(via / "devices.json", encode([body, signature]))
    for world in target["worlds"]:
        keys = [d["pub"] for d in devices.values() if world in d["worlds"]]
        for file in (via / world).glob("*.age"):
            rekey(file, key, keys, world)
    if a.command == "approve":
        atomic(via / "devices.json", encode([body, signature]))
        path.unlink(missing_ok=True)
        return {"worlds": target["worlds"]}
    manual = remove_legacy_key(key, target["digest"]) + ["设备登录会话", "SSH 和私网节点"]
    return {"worlds": target["worlds"], "auto": ["文件密钥"], "manual": manual}


def execute(a):
    if a.command != "list" and not re.fullmatch(r"[\w-]{1,24}", a.name):
        raise state.Refused("设备名只用文字、数字、横线或下划线，最多 24 字")
    with state.Store("life", "device") as s:
        me = next(iter(s.find("device")), None)
        if not me and a.command != "join":
            raise state.Refused("请先申请加入")
        via = Path(a.via or (me or {}).get("via") or state.root() / "exchange").resolve()
        if me and str(via) != me["via"]:
            raise state.Refused("请使用加入时的同步目录")
        if a.command == "join":
            via.mkdir(parents=True, exist_ok=True, mode=0o700)
            return join(a, via, s, me)
        if run("age-keygen", "-y", me["key"]).decode().strip() != me["pub"]:
            raise state.Refused("本机钥匙不符")
        with (via / ".lock").open("a") as lock:
            if a.command != "list":
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            body = roster(via / "devices.json", me)
            if a.command != "list":
                result = change(a, via, me, body)
            devices = body["devices"]
            local = devices.get(me["title"], {}).get("pub") == me["pub"]
            status = "approved" if local else "pending" if me["status"] == "pending" else "revoked"
            if body["generation"] != me["generation"] or status != me["status"]:
                s.update(me, status=status, generation=body["generation"])
            if local:
                atomic(via / (me["title"] + ".seen"), encode(state.now()))
            if a.command != "list":
                return result
            rows = []
            for name, d in devices.items():
                seen = via / (name + ".seen")
                rows.append(dict(d, local=local and name == me["title"],
                                 last_seen=json.loads(seen.read_bytes()) if seen.exists() else None))
            return rows


def main(a):
    try:
        result = execute(a)
    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
        raise state.Refused("无法核对设备、钥匙或同步目录，请检查后重试")
    if a.json:
        print(json.dumps(result, ensure_ascii=False))
    elif a.command == "join":
        print("请在管理设备上核对", result["code"])
    elif a.command == "list":
        for row in result:
            print(row["name"], "管理设备" if row["role"] == "admin" else "成员",
                  "、".join(state.WORLDS[w] for w in row["worlds"]))
            print("最近在线", datetime.fromtimestamp(row["last_seen"]).strftime("%m-%d %H:%M")
                  if row["last_seen"] is not None else "尚未上线")
    elif a.command == "approve":
        print("已批准", "、".join(state.WORLDS[w] for w in result["worlds"]))
    else:
        print("已吊销，自动完成了文件密钥轮换")
        for name in result["manual"]:
            print("请你更换或撤销", name[:50])


def register(sub):
    commands = sub.add_parser("device").add_subparsers(dest="command", required=True)
    for name in ("join", "approve", "revoke", "list"):
        p = commands.add_parser(name)
        p.add_argument("--via", default=os.getenv("PARTNER_VIA"))
        p.add_argument("--json", action="store_true")
        if name != "list":
            p.add_argument("name")
        if name == "join":
            p.add_argument("--worlds", nargs="+", required=True)
        if name == "approve":
            p.add_argument("--code", required=True)
        p.set_defaults(run=main)
