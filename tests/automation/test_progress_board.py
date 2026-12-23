#!/usr/bin/python3
"""「全部任务进展」 board: summary over assistants, one row per key, waiting / overdue marks, first send then
in-place edits, and the feishu-push hook never changing feishu-push's result. Offline: sending is stubbed."""
import contextlib
import importlib.machinery
import io
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
os.environ.update(XDG_STATE_HOME=tmp.name, TZ="Asia/Singapore")
os.environ.pop("PARTNER_FAKE", None)
time.tzset()
loader = importlib.machinery.SourceFileLoader("progress_board", str(ROOT / "bin/progress-board"))
spec = importlib.util.spec_from_loader("progress_board", loader)
pb = importlib.util.module_from_spec(spec)
loader.exec_module(pb)
fp = pb.fp
fp.lark = fp.wake = fp.ping = Mock(side_effect=AssertionError("offline only"))
failures = []


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


now = time.time()
sd = Path(tmp.name) / "fp" / "tasks"
sd.mkdir(parents=True)


def task(bot, key, **kw):
    t = {"title": kw.pop("title", f"{key} 这件事"), "state": "running", "chat": "oc_x", "started_ts": now - 600,
         "updated_ts": now - 60, "eta_ts": now + 3600,
         "steps": [{"state": "done", "text": "第一步做完"}, {"state": "run", "text": "正在做第二步"},
                   {"state": "todo", "text": "第三步"}]}
    t.update(kw)
    (sd / f"{bot}__{key}.json").write_text(json.dumps(t, ensure_ascii=False))


# empty first
items = pb.collect(sd, now)
card = pb.render(items, now)
check("empty board is green", not items and card["header"]["template"] == "green"
      and "现在没有在办的事" in json.dumps(card, ensure_ascii=False))

task("ds", "fix-1", title="视频进度条修复")
task("tele", "login", title="远程登录改版", eta_ts=now - 3600)                      # overdue
task("assistant", "same-key", title="助理那份", steps=[{"state": "run", "text": "助理的步骤"}])
task("cuhk", "same-key", title="论文精读上线", eta_ts=now + 7200)
task("juan", "family", title="家里的事情")
task("ds", "ask-1", title="要不要先发布", state="decide",
     questions=[{"n": 1, "ask": "要先标已发布吗？", "options": []}])
task("ds", "old", title="已经做完的事", state="done")

items = pb.collect(sd, now)
titles = [x["title"] for x in items]
check("all assistants summed, done and juan left out",
      set(titles) == {"视频进度条修复", "远程登录改版", "论文精读上线", "要不要先发布"})
same = [x for x in items if x["key"] == "same-key"]
check("same key once, from the non-assistant", len(same) == 1 and same[0]["who"] == "港中文助手"
      and "正在做第二步" in same[0]["step"] and same[0]["fraction"] == "1/3")
check("waiting first, with the question", items[0]["title"] == "要不要先发布" and items[0]["wait"]
      and items[0]["questions"] == ["要先标已发布吗？"])
late = next(x for x in items if x["title"] == "远程登录改版")
check("overdue marked", bool(late["late"]) and "已过预计时间" in late["late"])
card = pb.render(items, now)
text = json.dumps(card, ensure_ascii=False)
check("header counts", f"4 件在办 · 1 件等你定 · {fp.hm(now)} 更新" in text
      and card["header"]["template"] == "yellow")
check("per-item marks", "等你定：要先标已发布吗？" in text and "已超时" in text and "yellow-50" in text
      and "red-50" in text and "Tele" in text and "DS" in text)
check("show prints text only", "[等你定]要不要先发布" in pb.text_view(items, now))

task("tele", "crew", title="带模型的任务", crew="开发：Claude Fable 5.2 · 审查：Codex（ctx_abc12345）")
withc = {x["key"]: x for x in pb.collect(sd, now)}
check("crew line from the task state, ids dropped", withc["crew"]["crew"] == "开发：Claude Fable 5.2 · 审查：Codex"
      and "开发：Claude Fable 5.2 · 审查：Codex" in json.dumps(pb.render(list(withc.values()), now), ensure_ascii=False)
      and withc["fix-1"]["crew"] is None and "    开发：Claude Fable 5.2" in pb.text_view(list(withc.values()), now))
(sd / "tele__crew.json").unlink()

# first send, then in-place edit, then unchanged
sent, edits = [], []
fp.send = lambda bot, chat, card, key=None: (sent.append((bot["name"], chat)) or {"message_id": "om_1", "chat_id": chat}, "")
fp.patch = lambda bot, mid, card, chat=None: (edits.append((mid, card)) or True, "")
board = sd.parent / "board.json"
check("first sync sends", pb.sync(sd, False) == 0 and len(sent) == 1 and not edits
      and sent[0] == ("Assistant", fp.BOTS["assistant"]["chats"]["dm"])
      and json.loads(board.read_text())["message_id"] == "om_1" and json.loads(board.read_text())["open"])
check("unchanged sends nothing", pb.sync(sd, False) == 0 and len(sent) == 1 and not edits)
task("ds", "fix-1", title="视频进度条修复", steps=[{"state": "done", "text": "a"}, {"state": "done", "text": "b"},
                                                 {"state": "run", "text": "最后一步"}])
check("change edits in place", pb.sync(sd, False) == 0 and len(sent) == 1 and len(edits) == 1
      and edits[0][0] == "om_1" and "最后一步" in json.dumps(edits[0][1], ensure_ascii=False))
with contextlib.redirect_stdout(io.StringIO()):
    dry = pb.sync(sd, True)
check("dry run sends nothing", dry == 0 and len(sent) == 1 and len(edits) == 1)

# resend: new card, old one shrinks, a second call within 3 minutes does nothing
fp.send = lambda bot, chat, card, key=None: (sent.append(chat) or {"message_id": f"om_{len(sent)}", "chat_id": chat}, "")
check("resend", pb.resend(sd, False) == 0 and len(sent) == 2 and edits[-1][0] == "om_1"
      and "已移到下方" in json.dumps(edits[-1][1], ensure_ascii=False)
      and json.loads(board.read_text())["message_id"] == "om_2")
check("resend dedup", pb.resend(sd, False) == 0 and len(sent) == 2)

# hook: feishu-push still exits 0 with the same output, and starts the board sync in the background
env = dict(os.environ, XDG_STATE_HOME=tmp.name)
hook_dir = Path(tmp.name) / "feishu-push" / "tasks"
hook_dir.mkdir(parents=True, exist_ok=True)
stub = Path(tmp.name) / "bin"
stub.mkdir()
for f in ("feishu-push",):
    (stub / f).write_text((ROOT / "bin" / f).read_text())
marker = Path(tmp.name) / "synced"
(stub / "progress-board").write_text(f"#!/bin/sh\necho \"$@\" > {marker}\n")
(stub / "progress-board").chmod(0o755)
# a feishu-push copy whose progress-board is the stub; Popen runs it with python, so make it valid python
(stub / "progress-board").write_text(f"import sys\nopen({str(marker)!r}, 'w').write(' '.join(sys.argv[1:]))\n")
(hook_dir.parent / "board.json").write_text(json.dumps({"message_id": "om_1", "open": True}))
cmd = [sys.executable, str(stub / "feishu-push"), "--as", "ds", "--list-tasks"]
r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
check("no save, no hook", r.returncode == 0 and not marker.exists())
# a save through the module: the hook fires at exit and does not touch the exit code
code = (f"import importlib.machinery,importlib.util,json,sys\n"
        f"l=importlib.machinery.SourceFileLoader('f',{str(stub / 'feishu-push')!r})\n"
        f"s=importlib.util.spec_from_loader('f',l);m=importlib.util.module_from_spec(s);l.exec_module(m)\n"
        f"m.save(m.STATE_DIR/'ds__x.json',{{'title':'t','state':'done'}})\nprint('saved');sys.exit(3)\n")
r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
for _ in range(50):
    if marker.exists():
        break
    time.sleep(0.1)
check("hook keeps exit code and output", r.returncode == 3 and r.stdout == "saved\n" and not r.stderr)
check("hook starts board sync", marker.exists() and marker.read_text().startswith("sync --state-dir"))
marker.unlink(missing_ok=True)
(hook_dir.parent / "board.json").write_text("not json")
r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
time.sleep(0.5)
check("broken board.json: hook silent", r.returncode == 3 and not r.stderr and not marker.exists())

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
