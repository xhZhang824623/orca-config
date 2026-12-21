"""检查本机、飞书和外部心跳。

The session DB and WAL are stat'ed only. When both are old, use the same
running-card state as feishu-push. An unavailable card directory proves no idle.
Neither the heartbeat address nor transport errors belong in receipts or logs.
"""
import json
import os
import shutil
import subprocess
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from . import state

REASONS = {"app": "进程不在", "db": "活动记录停更", "disk": "磁盘不足", "policy": "模型策略停更",
           "net": "飞书不通", "ping": "外部心跳失败", "config": "没配外部心跳"}


def _recent(path, age):
    try:
        return path.is_file() and 0 <= state.now() - path.stat().st_mtime <= age
    except OSError:
        return False


def _activity(home):
    db = home / ".config/orca/agent-session-domain.db"
    if not db.is_file():
        return False
    if _recent(db, 900) or _recent(Path(str(db) + "-wal"), 900):
        return True
    cards = Path(os.environ.get("XDG_STATE_HOME", home / ".local/state")) / "feishu-push/tasks"
    return not any(json.loads(p.read_text())["state"] == "running"
                   for p in cards.iterdir() if p.match("*__*.json"))


def _get(kind, url, code=""):
    def do():
        if state.fake(kind, code=code):
            return True, "fake"
        try:
            if urlsplit(url).scheme != "https":
                return False, "配置有误"
            req = Request(url, data=code.encode() if code else None, method="GET")
            with urlopen(req, timeout=5) as response:
                return 200 <= response.status < 400, str(response.status)
        except (OSError, ValueError, HTTPException):
            return False, "连接失败"

    key = f"{kind}:{int(state.now() // 60)}:{code}"
    result, _ = state.once("life", key, kind, do, actor="beat")
    return result in ("done", "already")


def status():
    home = Path.home()
    probes = {
        "app": lambda: subprocess.run(["pgrep", "-xf", r"/[^ ]*/orca-ide --no-sandbox"],
                                      capture_output=True, timeout=5).returncode == 0,
        "db": lambda: _activity(home),
        "disk": lambda: shutil.disk_usage(home).free > 5 * 1024**3,
        "policy": lambda: _recent(home / ".orca/model-policy.json", 600),
        "net": lambda: _get("feishu-probe", "https://open.feishu.cn/"),
    }
    failed = []
    for code, probe in probes.items():
        try:
            if probe():
                continue
        except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
            pass
        failed.append(code)
    return failed


def ping():
    try:
        url = (Path.home() / ".config/partner/heartbeat.url").read_text().strip()
    except FileNotFoundError:
        return ["config"]
    except (OSError, UnicodeError):
        return ["ping"]
    if not url:
        return ["config"]
    failures = status()
    if failures:
        url = url.rstrip("/") + "/fail"
    if not _get("heartbeat", url, ",".join(failures)):
        failures.append("ping")
    return failures


def _show(failures, as_json):
    reasons = [REASONS[c] for c in failures]
    if as_json:
        print(json.dumps({"ok": not failures, "problems": reasons}, ensure_ascii=False))
    else:
        print("、".join(reasons) if reasons else "伙伴运行正常")


def register(sub):
    commands = sub.add_parser("beat").add_subparsers(required=True)
    for func in (ping, status):
        p = commands.add_parser(func.__name__)
        p.add_argument("--json", action="store_true")
        p.set_defaults(run=lambda a, f=func: _show(f(), a.json))
