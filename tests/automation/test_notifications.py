#!/usr/bin/python3
"""Phone previews, overnight outcomes, and notification decisions at the quiet-hours boundary."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

BIN = Path(__file__).resolve().parents[2] / "bin"
tmp = tempfile.TemporaryDirectory()
root = Path(tmp.name)
os.environ["XDG_STATE_HOME"] = str(root)
failures = []


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


def load(name):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


status = load("status-truth")
fp = status.fp
status.STATE = root / "status.json"
status.relay.answers = lambda dry: 0
fp.heartbeat = lambda: 0
status.bot_models = lambda: {}
status.verdict = lambda *args: ("示例误报", "false alarm")
clock = [0]
status.time = SimpleNamespace(time=lambda: clock[0])
fp.quiet_now=lambda ts, *_: ts >= 1
calls = []
fp.lark = lambda args: (calls.append("reply"), "")
fp.note_event = lambda kind, *args: calls.append(kind)


def list_messages(key, since):
    clock[0] = 1  # 23:00 arrives while waiting for the DM list
    return [{"message_id": "sample", "sender": {"sender_type": "app"},
             "content": "is out of usage"}] if key == "tele" else []


fp.dm_messages = list_messages
sys.argv = ["status-truth", "--dry-run"]
log = io.StringIO()
with contextlib.redirect_stdout(log):
    status.main()
check("dry run says quiet, no writes", "quiet" in log.getvalue() and "reply under" not in log.getvalue()
      and not calls and not status.STATE.exists())
clock[0] = 0
sys.argv.pop()
status.main()
check("23:00 during DM lookup: event only", calls == ["false-alarm"])


def result(headline, **kw):
    card = fp.result_card(fp.BOTS["assistant"], dict(
        state="done", title="示例" * 12, started_ts=1, updated_ts=2, headline=headline, **kw), 2)
    return card["config"]["summary"]["content"], json.dumps(card["body"], ensure_ascii=False)


summary, body = result("请确认上线时间")
check("request in headline", "👉" in body and "不用你动手" not in body)
summary, body = result("不需要你操作")
check("negative request", "👉" not in body)
summary, body = result("申请已提交")
check("application is not an imperative", "👉" not in body)
summary, body = result("还有一个安排待定")
check("uncertain headline", "不用你动手" not in body)
action = "请在明天早上九点前确认" + "示例" * 22 + "上线时间"
summary, body = result("完成" * 20, you=action)
check("action starts in first phone line", "待你" in result("已完成", you="今天确认")[0][:20])
check("long preview preserves full next action", action in summary and len(summary) <= 80 and action in body)

night = load("overnight")
evs = [{"kind": "relay-round", "text": "示例（exit 7）"}, {"kind": "relay-round", "text": "示例（timed out）"},
       {"kind": "switch", "text": "示例，0 个 bot 已切到示例。"}, {"kind": "relay-round", "text": "示例（exit 0）"},
       {"kind": "switch"}, {"kind": "relay-round-failed"}, {"kind": "switch-failed"}]
line = night.line(evs)
check("old and new events: only confirmed successes", "模型切换 1 次" in line and "长任务停下 1 次" in line)
check("failures visible separately", "接力失败 3 次" in line and "切换失败 2 次" in line)
line = night.line(evs + [{"kind": k, "bot": "示例" * 100} for k in night.ORDER])
check("failures visible even under cap", len(line) <= 120 and "接力失败" in line and "切换失败" in line)

sys.exit(bool(failures))
