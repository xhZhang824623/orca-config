"""保存和接续工作现场，保留离线冲突的两份内容。"""
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import uuid
from collections import Counter
from contextlib import nullcontext
from pathlib import Path

from . import state

FIELDS = {"external": "已对外做过", "goal": "目标", "fact": "事实", "open": "未决",
          "files": "文件", "running": "后台", "next": "下一步"}
PARTNER = Path(__file__).resolve().parents[2] / "bin/partner"


def workspace(cwd):
    def git(*args):
        p = subprocess.run(["git", "--no-optional-locks", "-C", cwd, *args],
                           capture_output=True, text=True, errors="replace", timeout=15)
        return p.stdout.rstrip("\n") if not p.returncode else ""
    return dict(branch=git("branch", "--show-current"), commit=git("rev-parse", "--verify", "HEAD"),
                dirty=git("status", "--porcelain").splitlines())


def merge(s, incoming):
    """Version ids, not timestamps, decide which copies supersede which."""
    for sid, versions in incoming.items():
        obj = next(iter(s.find("scene", sid=sid)), None)
        all_versions = {v["version"]: v for v in (obj or {}).get("heads", []) + versions}
        old = {parent for v in all_versions.values() for parent in v["ancestors"]}
        heads = sorted((v for k, v in all_versions.items() if k not in old),
                       key=lambda v: (v["at"], v["version"]), reverse=True)
        if obj and obj["heads"] == heads:
            continue
        first = heads[0]
        status = "conflict" if len(heads) > 1 else first["status"]
        if obj:
            s.update(obj, "scene", status=status, title=first["title"], heads=heads)
        else:
            s.add("scene", first["title"], status, sid=sid, heads=heads)


def pull(folder, world, key, name):
    incoming = {}
    for file in folder.glob("*.age"):
        raw = subprocess.run(["age", "-d", "-i", key, file], capture_output=True, check=True, timeout=30)
        v = json.loads(raw.stdout)
        if v["world"] != world or v["version"] + ".age" != file.name or not re.fullmatch(
                r"[0-9a-f]{32}", v["version"]):
            raise state.Refused("现场的世界或版本不符")
        incoming.setdefault(v["id"], []).append(v)
    with state.Store(world, name) as s:
        merge(s, incoming)


def push(folder, rows, keys):
    folder.mkdir(exist_ok=True, mode=0o700)
    recipients = [arg for key in keys for arg in ("-r", key)]
    for v in rows:
        path = folder / (v["version"] + ".age")
        if not path.exists():
            data = subprocess.run(["age", *recipients], input=json.dumps(v).encode(),
                                  capture_output=True, check=True, timeout=30)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
                f.write(data.stdout)
            Path(f.name).replace(path)
        for old in v["ancestors"]:
            if re.fullmatch(r"[0-9a-f]{32}", old):
                (folder / (old + ".age")).unlink(missing_ok=True)


def edit(s, a, name, heads):
    if heads:
        if len(heads) > 1 and not (a.command == "open" and a.choose):
            return heads
        v = heads[0].copy()
        if a.command == "open" and a.choose:
            choices = [h for h in heads if h["version"].startswith(a.choose)]
            if len(choices) != 1:
                raise state.Refused("请选清单中的一个版本")
            v = choices[0].copy()
        if a.command != "open" and v["holder"] != name:
            raise state.Refused("另一台设备在做，这里只读")
        if len(heads) == 1 and v["status"] == "done":
            raise state.Refused("这个现场已结束")
        if a.command == "open" and v["holder"] == name and len(heads) == 1:
            return heads
    else:
        v = dict(id="sc-" + uuid.uuid4().hex[:10], world=s.world)
    if a.command == "save":
        if a.title is not None:
            v["title"] = a.title.strip()
        if not v.get("title") or len(v["title"]) > 24 or len(v["title"].splitlines()) != 1:
            raise state.Refused("请给现场写一个不超过 24 字的标题")
        for field in FIELDS:
            v[field] = getattr(a, field) if getattr(a, field) is not None else v.get(field, "")
        v.update(workspace(a.cwd))
    ancestors = {p for h in heads for p in [*h["ancestors"], h["version"]]}
    v.update(ancestors=sorted(ancestors), version=uuid.uuid4().hex, holder=name, at=state.now(),
             status="done" if a.command == "done" else v.get("status", "open"))
    merge(s, {v["id"]: [v]})
    return [v]


def operate(a, me, via, lock):
    name = me["title"] if me else os.getenv("PARTNER_DEVICE", "本机")
    worlds = list(state.WORLDS) if not me else me["worlds"]
    devices = []
    if lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        p = subprocess.run([sys.executable, PARTNER, "device", "list", "--via", via, "--json"],
                           capture_output=True, check=True, timeout=40)
        devices = json.loads(p.stdout)
        local = next((d for d in devices if d["local"]), None)
        if not local:
            raise state.Refused("设备未获批准或已吊销")
        worlds = local["worlds"]
    elif me and me["status"] != "approved":
        raise state.Refused("请先联网核对设备")
    if a.world and a.world not in worlds:
        raise state.Refused("设备没有这个世界的权限")
    result = []
    for world in [a.world] if a.world else worlds:
        if lock:
            pull(via / world, world, me["key"], name)
        with state.Store(world, name) as s:
            if a.command in ("list", "pull", "push"):
                heads = [v for obj in s.find("scene") for v in obj["heads"]]
            else:
                objs = s.find("scene", sid=a.id) if a.id else []
                if a.id and not objs:
                    continue
                heads = edit(s, a, name, objs[0]["heads"] if objs else [])
        if lock and a.command not in ("pull", "list"):
            push(via / world, heads, [d["pub"] for d in devices if world in d["worlds"]])
        counts = Counter(v["id"] for v in heads)
        for v in heads:
            conflict = counts[v["id"]] > 1
            if a.command == "list" and not conflict and v["status"] == "done":
                continue
            row = dict(v, conflict=conflict, read_only=conflict or v["holder"] != name)
            del row["ancestors"]
            if a.command == "open":
                row["commit_changed"] = workspace(a.cwd)["commit"] != v["commit"]
            result.append(row)
    if getattr(a, "id", None) and not result:
        raise state.Refused("没有这个现场")
    if a.command in ("save", "done") and len(result) > 1:
        raise state.Refused("有离线冲突，请先打开现场选择版本")
    return sorted(result, key=lambda v: v["at"], reverse=True)


def main(a):
    with state.Store("life", "scene") as s:
        me = next(iter(s.find("device")), None)
    via = a.via or (me or {}).get("via")
    if not me and (via or a.command in ("push", "pull")):
        raise state.Refused("同步前请先申请加入设备")
    try:
        folder = Path(via) if via and not a.offline else None
        with (folder / ".lock").open("a") if folder else nullcontext() as lock:
            rows = operate(a, me, folder, lock)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError):
        raise state.Refused("无法核对设备或同步现场，请检查目录和钥匙")
    if a.json:
        print(json.dumps(rows[0] if len(rows) == 1 and a.command in ("save", "open", "done") else rows,
                         ensure_ascii=False))
    elif a.command in ("push", "pull"):
        print(f"已同步 {len(rows)} 个版本")
        if any(v["conflict"] for v in rows):
            print("有离线冲突，请打开现场选择版本")
    else:
        if a.command == "list":
            print("可以接着做的")
        for v in rows:
            if a.command == "open":
                print(textwrap.fill("已对外做过 " + (v["external"] or "无"), 60))
                if v["commit_changed"]:
                    print("注意，当前工作区提交与保存时不同")
            print(v["id"], v["title"], "只读" if v["read_only"] else "已完成" if v["status"] == "done" else "")
            if v["conflict"]:
                print("离线冲突，保留此版请用 --choose", v["version"][:10], v["holder"])
            if a.command == "open":
                for k, label in FIELDS.items():
                    if k != "external":
                        print(textwrap.fill(label + " " + (v[k] or "无"), 60))
                print(textwrap.fill("分支 " + v["branch"] + " " + v["commit"][:12], 60))
                for file in v["dirty"]:
                    print(textwrap.fill("未提交 " + file, 60))


def register(sub):
    commands = sub.add_parser("scene").add_subparsers(dest="command", required=True)
    for name in ("save", "open", "done", "list", "push", "pull"):
        p = commands.add_parser(name)
        p.add_argument("--world", choices=state.WORLDS, required=name in ("save", "push", "pull"))
        p.add_argument("--via", default=os.getenv("PARTNER_VIA"))
        p.add_argument("--json", action="store_true")
        if name not in ("push", "pull"):
            p.add_argument("--offline", action="store_true")
        if name in ("open", "done"):
            p.add_argument("id")
        if name in ("open", "save"):
            p.add_argument("--cwd", default=".")
        if name == "open":
            p.add_argument("--choose")
        if name == "save":
            p.add_argument("--id")
            p.add_argument("--title")
            for k in FIELDS:
                p.add_argument("--" + k)
        p.set_defaults(run=main, offline=False)
