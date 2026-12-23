"""socialctl --world life. All platform writes need owner proof, even in a sandbox."""

import argparse
import fcntl
import os
import sys
from pathlib import Path

from . import store
from .adapters import SITES, browser
from .compose import compose
from .guard import Refused, check, encoded, load, require, safe_path, save
from .monitor import digest, monitor


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    default = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "social-assistant/life"
    p.add_argument("--root", type=Path, default=default)
    p.add_argument("--world", choices=["life"], default="life")
    sub = p.add_subparsers(required=True, dest="command")
    sub.add_parser("init").add_argument("--sandbox", action="store_true")
    sub.add_parser("topics").add_argument("--add")
    d = sub.add_parser("draft")
    d.add_argument("name")
    for key in ["idea", "background", "transcript", "title", "english", "medium-title", "x-copy", "image"]:
        d.add_argument("--" + key, default="")
    d.add_argument("--point", action="append", default=[])
    d.add_argument("--section", action="append", default=[])
    d.add_argument("--thread", action="store_true")
    v = sub.add_parser("preview")
    v.add_argument("name")
    v.add_argument("--dry-run", action="store_true", required=True)
    auth = sub.add_parser("approve")
    for key in ["confirmed-by", "source-message-id", "quote"]:
        auth.add_argument("--" + key, required=True)
    run = sub.add_parser("execute")
    for item in (auth, run):
        item.add_argument("name")
        item.add_argument("action", choices=store.ACTIONS)
    m = sub.add_parser("monitor")
    m.add_argument("platform", choices=SITES)
    m.add_argument("post")
    m.add_argument("--api", action="store_true")
    login = sub.add_parser("login")
    login.add_argument("platform", choices=SITES)
    for cmd in (run, m, login):
        group = cmd.add_mutually_exclusive_group(required=True)
        group.add_argument("--local-port", type=int)
        group.add_argument("--live", action="store_true")
        if cmd != login:
            group.add_argument("--dry-run", action="store_true")
    sub.add_parser("digest").add_argument("--days", choices=[1, 7], type=int, default=1)
    return p


def dispatch(root, a):
    sandbox = store.verify_root(root)
    base = None
    if getattr(a, "live", False):
        require(not sandbox, "演练工作区禁止联网")
    if getattr(a, "local_port", None) is not None:
        require(sandbox and 1024 <= a.local_port <= 65535, "仅演练目录支持本地非特权端口")
        base = f"http://127.0.0.1:{a.local_port}"
    if a.command == "topics":
        path = root / "topics.json"
        topics = load(path)
        if a.add:
            check(root, {"选题": a.add})
            topics.append(a.add)
            save(path, topics)
        return topics
    if a.command == "draft":
        store.identifier(a.name)
        store.create(root, a.name, compose(root, a))
        return store.preview(root, a.name)
    if a.command == "preview":
        return store.preview(root, a.name)
    if a.command == "approve":
        store.approve(root, a)
        return "approved"
    if a.command == "execute":
        return store.execute(root, a, base)
    if a.command == "login":
        require(not base and sys.stdin.isatty(), "请本人在独立交互终端登录")
        with browser(root, a.platform, None, "/", login=True):
            input("仅本人手动登录或扫码，完成后按回车关闭专用窗口。")
        return "已关闭登录窗口"
    if a.command == "monitor":
        if a.dry_run:
            return {"dry_run": True, "platform": a.platform}
        return monitor(root, a, base)
    return digest(root, a.days)


def main():
    a = parser().parse_args()
    try:
        root = safe_path(a.root.absolute())
        if a.command == "init":
            store.init(root, a.sandbox)
            print(root)
            return 0
        store.verify_root(root)
        with safe_path(root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = dispatch(root, a)
            print(result if isinstance(result, str) else encoded(result).decode().strip())
        return 0
    except Refused as exc:
        print(f"拒绝执行 · {exc}", file=sys.stderr)
        return 3
    except Exception as exc:  # noqa: BLE001
        # Browser traces, HTTP errors and JSON input can contain private data.
        print(f"已停止 · {type(exc).__name__} · 检查依赖、目录、文风配置与回执", file=sys.stderr)
        return 2
