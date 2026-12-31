#!/usr/bin/python3
"""「全部任务进展」 board: summary over assistants, one row per key, waiting / overdue marks, first send then
in-place edits, the feishu-push hook, and every case of the 2026-12-23 independent review (concurrent runs,
wrong target, hook faults, broken task and board files, card size, partial resends, edit error codes).
Offline: sending and editing are stubbed; nothing reaches Feishu."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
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
DM = fp.BOTS["assistant"]["chats"]["dm"]
failures = []


def check(name, condition):
    print("PASS" if condition else "FAIL", name)
    if not condition:
        failures.append(name)


def quiet(fn, *a, **kw):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fn(*a, **kw)
    return rc, out.getvalue(), err.getvalue()


# ---------- transport stub: records every request, thread-safe
calls, calls_lock = [], threading.Lock()
replies = {"send": None, "patch": None}


def headline(card):
    return card.get("header", {}).get("subtitle", {}).get("content") or card["config"]["summary"]["content"]


def stub_send(bot, chat, card, key=None):
    with calls_lock:
        calls.append(("send", chat, headline(card), key))
        n = sum(c[0] == "send" for c in calls)
    if replies["send"]:
        return replies["send"](chat)
    return {"message_id": f"om_new{n}", "chat_id": chat}, ""


def stub_patch(bot, mid, card, chat=None):
    with calls_lock:
        calls.append(("patch", mid, headline(card)))
    if replies["patch"]:
        return replies["patch"](mid)
    return True, ""


fp.send, fp.patch = stub_send, stub_patch


def reset(send=None, patch=None):
    calls.clear()
    replies.update(send=send, patch=patch)


now = time.time()
sd = Path(tmp.name) / "fp" / "tasks"
sd.mkdir(parents=True)
board = sd.parent / "board.json"


def task(bot, key, folder=None, **kw):
    t = {"title": kw.pop("title", f"{key} 这件事"), "state": "running", "chat": "oc_x", "started_ts": now - 600,
         "updated_ts": now - 60, "eta_ts": now + 3600,
         "steps": [{"state": "done", "text": "第一步做完"}, {"state": "run", "text": "正在做第二步"},
                   {"state": "todo", "text": "第三步"}]}
    t.update(kw)
    path = (folder or sd) / f"{bot}__{key}.json"
    tmpf = path.with_suffix(".tmp")
    tmpf.write_text(json.dumps(t, ensure_ascii=False))
    tmpf.replace(path)


def clear(folder=None):
    for p in (folder or sd).glob("*.json"):
        p.unlink()


def set_board(**b):
    board.write_text(json.dumps(b, ensure_ascii=False))


def saved():
    return json.loads(board.read_text())


# ---------- content
items, failed = pb.collect(sd, now)
card = pb.render(items, now)
check("empty board is green", not items and not failed and card["header"]["template"] == "green"
      and "现在没有在办的事" in json.dumps(card, ensure_ascii=False))

task("ds", "fix-1", title="视频进度条修复")
task("tele", "login", title="远程登录改版", eta_ts=now - 3600)                      # overdue
task("assistant", "same-key", title="助理那份", steps=[{"state": "run", "text": "助理的步骤"}])
task("cuhk", "same-key", title="论文精读上线", eta_ts=now + 7200)
task("juan", "family", title="家里的事情")
task("ds", "ask-1", title="要不要先发布", state="decide",
     questions=[{"n": 1, "ask": "要先标已发布吗？", "options": []}])
task("ds", "old", title="已经做完的事", state="done")

items, failed = pb.collect(sd, now)
titles = [x["title"] for x in items]
check("all assistants summed, done and juan left out",
      set(titles) == {"视频进度条修复", "远程登录改版", "论文精读上线", "要不要先发布"} and failed == 0)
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

task("tele", "crew", title="带模型的任务", crew="开发：Claude Fable 5.2 · 审查：Codex")
withc = {x["key"]: x for x in pb.collect(sd, now)[0]}
check("crew line from the task state", withc["crew"]["crew"] == "开发：Claude Fable 5.2 · 审查：Codex"
      and withc["fix-1"]["crew"] is None and "    开发：Claude Fable 5.2" in pb.text_view(list(withc.values()), now))
(sd / "tele__crew.json").unlink()

# ---------- first send, in-place edit, unchanged, dry run, resend
reset()
rc, out, _ = quiet(pb.sync, sd, False)
b = saved()
check("first sync sends to the Assistant DM with an idempotency key", rc == 0 and len(calls) == 1
      and calls[0][:2] == ("send", DM) and len(calls[0][3]) == 32 and b["message_id"] == "om_new1"
      and b["chat"] == DM and b["open"] is True and "pending_send" not in b)
rc, out, _ = quiet(pb.sync, sd, False)
check("unchanged sends nothing", rc == 0 and len(calls) == 1 and "unchanged" in out)
task("ds", "fix-1", title="视频进度条修复", steps=[{"state": "done", "text": "a"}, {"state": "done", "text": "b"},
                                                 {"state": "run", "text": "最后一步"}])
rc, out, _ = quiet(pb.sync, sd, False)
check("change edits in place", rc == 0 and calls[-1][:2] == ("patch", "om_new1") and len(calls) == 2)
rc, out, _ = quiet(pb.sync, sd, True)
check("dry run sends nothing", rc == 0 and len(calls) == 2 and '"schema": "2.0"' in out)
rc, out, _ = quiet(pb.resend, sd, False)
b = saved()
check("resend: new card, old one shrinks", rc == 0 and calls[-2][0] == "send" and calls[-1][:2] == ("patch", "om_new1")
      and "已移到下方" in calls[-1][2] and b["message_id"] == "om_new2" and "re-sent at the bottom" in out
      and "已缩 1 张" in out and "pending_shrink" not in b)
rc, out, _ = quiet(pb.resend, sd, False)
check("resend dedup", rc == 0 and len(calls) == 4 and "already re-sent" in out)

# ---------- A1: an older run cannot write over a newer one (sync→sync and sync→resend)
def race(second):
    clear()
    task("ds", "race", title="并发测试任务")
    set_board(open=True, chat=DM, message_id="om_old1", sent_ts=now, digest="x")
    reset()
    read, go = threading.Event(), threading.Event()
    orig = pb.collect

    def slow_collect(*a, **kw):
        r = orig(*a, **kw)
        if threading.current_thread().name == "first":
            read.set()
            go.wait(5)
        return r
    pb.collect = slow_collect
    results = {}
    t1 = threading.Thread(name="first", target=lambda: results.setdefault(1, pb.sync(sd, False)))
    t1.start()
    read.wait(5)
    task("ds", "race", title="并发测试任务", state="done")
    t2 = threading.Thread(name="second", target=lambda: results.setdefault(2, second(sd, False)))
    t2.start()
    time.sleep(0.3)
    blocked = t2.is_alive() and not calls
    go.set()
    t1.join(5)
    t2.join(5)
    pb.collect = orig
    items, failed = pb.collect(sd, time.time())
    shown = [c for c in calls if c[0] == "send" or "已移到下方" not in c[2]]
    return blocked, shown[-1][2], saved().get("digest") == pb.digest(items, time.time(), failed)


with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    blocked, last, current = race(pb.sync)
check("A1 sync→sync: second waits, last request and disk match the latest tasks",
      blocked and "现在没有在办的事" in last and current)
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    blocked, last, current = race(pb.resend)
check("A1 sync→resend: same", blocked and "现在没有在办的事" in last and current)

# ---------- A2: only the configured Assistant DM; the receipt is checked before anything is recorded
clear()
task("ds", "route", title="路由测试任务")
for name, fn in (("sync", pb.sync), ("resend", pb.resend)):
    set_board(open=True, chat="oc_wrong", message_id="om_prev1", sent_ts=now)
    reset()
    before = board.read_text()
    rc, out, err = quiet(fn, sd, False)
    check(f"A2 {name}: board naming another chat stops every request", rc == 1 and not calls
          and "不是总助理私聊" in err and board.read_text() == before)
set_board(open=True, chat="oc_wrong")
reset()
check("A2 sync without id but wrong chat: no send", quiet(pb.sync, sd, False)[0] == 1 and not calls)
board.unlink()
reset(send=lambda chat: ({"message_id": "om_elsewhere1", "chat_id": "oc_other"}, ""))
rc, out, err = quiet(pb.sync, sd, False)
check("A2 receipt from another chat is not recorded", rc == 1 and "message_id" not in saved()
      and "board sent" not in out)
key1 = saved()["pending_send"]["key"]
reset(send=lambda chat: ({}, ""))
rc, out, err = quiet(pb.sync, sd, False)
check("A6 empty receipt is not success, retry keeps the same idempotency key", rc == 1 and "board sent" not in out
      and "message_id" not in saved() and calls[0][3] == key1 and saved()["pending_send"]["key"] == key1)
reset()
rc, out, err = quiet(pb.sync, sd, False)
check("A6 the retry with the same key records the card once", rc == 0 and calls[0][3] == key1
      and saved()["message_id"] == "om_new1" and "pending_send" not in saved())

# ---------- A6: broken board states never send a first card again
for name, content in (("truncated", '{"open":true,'), ("list", "[]"), ("bad id", json.dumps(
        {"open": True, "chat": DM, "message_id": None})), ("string open", json.dumps({"open": "true", "chat": DM}))):
    board.write_text(content)
    reset()
    rc, out, err = quiet(pb.sync, sd, False)
    rc2 = quiet(pb.resend, sd, False)[0]
    check(f"A6 board {name}: refused, kept, nothing sent", rc == 1 and rc2 == 1 and not calls
          and board.read_text() == content and "board sent" not in out)
set_board(open=True, chat=DM)
reset()
rc, out, err = quiet(pb.sync, sd, False)
check("A6 board without message id: sync does not send a first card again", rc == 1 and not calls
      and "resend" in err)
set_board(open=True, chat=DM, message_id="om_prev1", sent_ts="yesterday", digest="x")
reset(patch=lambda mid: (False, '{"code": 429, "msg": "too many requests"}'))
rc, out, err = quiet(pb.sync, sd, False)
check("A6 string sent_ts with a failed edit: no crash, no send", rc == 1 and [c[0] for c in calls] == ["patch"])

# ---------- A4: background runs only edit, re-check everything under the lock, keep paused boards paused
def background():
    return quiet(pb.main, ["sync", "--background", "--state-dir", str(sd)])


for name, content in (("paused", {"open": False, "chat": DM, "message_id": "om_prev1", "paused_note": "14:22 暂停"}),
                      ("string false", {"open": "false", "chat": DM, "message_id": "om_prev1"}),
                      ("no id", {"open": True, "chat": DM})):
    set_board(**content)
    reset()
    before = board.read_text()
    background()
    check(f"A4 background, board {name}: no request, file untouched", not calls and board.read_text() == before)
board.unlink()
reset()
background()
check("A4 background without board: no first card", not calls and not board.exists())
set_board(open=True, chat=DM, message_id="om_prev1", sent_ts=now - 60, digest="x", paused_note="留着")
reset(patch=lambda mid: (False, '{"code": 230011, "msg": "message recalled"}'))
rc, out, err = background()
b = saved()
check("A4 background, card recalled: no replacement card, noted for a manual sync",
      rc == 1 and [c[0] for c in calls] == ["patch"] and b["needs_resend"] == "recalled"
      and b["message_id"] == "om_prev1" and b["paused_note"] == "留着" and b["open"] is True)
other = Path(tmp.name) / "elsewhere" / "tasks"
other.mkdir(parents=True)
task("ds", "x", folder=other, title="别处的任务")
reset()
rc, out, err = quiet(pb.main, ["sync", "--state-dir", str(other)])
check("A4 a state dir other than feishu-push's only previews", rc == 0 and not calls and "只预览" in err
      and '"schema": "2.0"' in out and not (other.parent / "board.json").exists())

# ---------- A5: one broken task file never hides the others or turns the board green
bad_files = {"null": "null", "list": "[]", "empty step": {"steps": [{}]},
             "step without text": {"steps": [{"state": "run"}]}, "unknown step": {"steps": [{"state": "unknown", "text": "x"}]},
             "empty question": {"state": "decide", "questions": [{}]}, "eta string": {"eta_ts": "00:10"},
             "eta string seconds": {"eta_ts": "1798011000"}, "eta huge": {"eta_ts": 10 ** 20},
             "truncated": '{"title":'}
for name, payload in bad_files.items():
    clear()
    task("ds", "healthy", title="健康的任务")
    if isinstance(payload, dict):
        task("tele", "odd", title="奇怪的任务", **payload)
    else:
        (sd / "tele__odd.json").write_text(payload)
    try:
        items, failed = pb.collect(sd, now)
        card = pb.fit(items, now, failed)
        txt = json.dumps(card, ensure_ascii=False)
        ok = "健康的任务" in txt and card["header"]["template"] != "green" and (failed == 1 or "奇怪的任务" in txt)
    except Exception as e:
        ok = False
        print("   ", name, repr(e))
    check(f"A5 task file {name}: others still shown", ok)
clear()
(sd / "ds__only.json").write_text('{"title":')
items, failed = pb.collect(sd, now)
card = pb.fit(items, now, failed)
check("A5 the only task unreadable: not 「没有在办的事」, says how many failed",
      failed == 1 and card["header"]["template"] != "green" and "1 件读取失败" in json.dumps(card, ensure_ascii=False)
      and "现在没有在办的事" not in json.dumps(card, ensure_ascii=False))

# ---------- A7: the card stays under 30 KB with any number of tasks
clear()
for i in range(150):
    task("ds", f"many-{i:03d}", title=f"很多任务之第{i}件事情", crew="开发：Claude Fable 5.2 · 审查：Codex 加长说明加长",
         **({"state": "decide", "questions": [{"n": 1, "ask": "这件要先发布吗？"}]} if i == 149 else {}))
items, failed = pb.collect(sd, now)
card = pb.fit(items, now, failed)
txt = json.dumps(card, ensure_ascii=False)
check("A7 150 tasks fit within the limit, waiting first, says how many are left out",
      pb.size(card) <= pb.CARD_LIMIT and "还有" in txt and "件没放下" in txt and "很多任务之第149件事情" in txt
      and "150 件在办" in txt)
clear()
for i in range(28):
    task("ds", f"mid-{i:02d}", title=f"中等数量任务第{i}件", crew="开发：Claude Fable 5.2 · 审查：Codex")
items, failed = pb.collect(sd, now)
card = pb.fit(items, now, failed)
check("A7 28 tasks with crew: compact layout, all shown", pb.size(card) <= pb.CARD_LIMIT
      and "件没放下" not in json.dumps(card, ensure_ascii=False))

# ---------- A8: a failed shrink after resend is recorded and retried alone
clear()
task("ds", "shrink", title="重发收缩测试")
set_board(open=True, chat=DM, message_id="om_first1", sent_ts=now, digest="x")
reset(patch=lambda mid: (False, '{"code": 429, "msg": "rate limited"}'))
rc, out, err = quiet(pb.resend, sd, False)
b = saved()
check("A8 shrink failed: partial result, no success text, old id recorded", rc == 1 and "now points below" not in out
      and b["pending_shrink"] == ["om_first1"] and b["message_id"] == "om_new1")
real_time = time.time
try:
    time.time = lambda: real_time() + 181
    reset()
    rc, out, err = quiet(pb.resend, sd, False)
finally:
    time.time = real_time
check("A8 next resend only shrinks the old card, no new card", rc == 0 and calls == [
    ("patch", "om_first1", "⏬ 已移到下方：全部任务进展")] and "pending_shrink" not in saved())

# ---------- A9: edit errors by structured code first
DAY = 86400
for err, age, want in (('{"code": 230011}', 60, "recalled"), ('{"code": 230110}', 60, "deleted"),
                       ('{"code": 230031}', 60, "expired"), ('{"code": 429, "msg": "deleted"}', 15 * DAY, "temporary"),
                       ('{"code": 230025}', 15 * DAY, "refused"), ('"network": timed out', 15 * DAY, "temporary"),
                       ("message was deleted", 60, "deleted"), ("recalled by user", 60, "recalled"),
                       ("something odd", 15 * DAY, "error"), ("something odd", 60, "error"),
                       ("Error: code=230011 recall", 60, "recalled")):
    check(f"A9 {err!r} at {age // 60} min -> {want}", pb.classify(err, age) == want)
set_board(open=True, chat=DM, message_id="om_prev1", sent_ts=now - 15 * DAY, digest="x")
reset(patch=lambda mid: (False, '{"code": 230025, "msg": "card too large"}'))
rc = quiet(pb.sync, sd, False)[0]
check("A9 a refused edit sends no new card even when old", rc == 1 and [c[0] for c in calls] == ["patch"])
reset(patch=lambda mid: (False, '{"code": 230110, "msg": "deleted"}'))
rc, out, _ = quiet(pb.sync, sd, False)
check("A9 a deleted card is replaced by hand-run sync", rc == 0 and [c[0] for c in calls] == ["patch", "send"]
      and saved()["message_id"] == "om_new1")

# ---------- R1 (recheck): a pause, a note or a deletion made while a sync is editing survives
for action in ("paused", "noted", "deleted"):
    clear()
    task("ds", "r1", title="暂停复核任务")
    set_board(open=True, chat=DM, message_id="om_live1", sent_ts=now, digest="x")

    def during(mid, action=action):
        if action == "deleted":
            board.unlink()
        else:
            b = saved()
            b.update(open=False, paused_note="人工暂停") if action == "paused" else b.update(paused_note="只是说明")
            board.write_text(json.dumps(b, ensure_ascii=False))
        return True, ""
    reset(patch=during)
    rc, out, err = quiet(pb.sync, sd, False, True)
    if action == "deleted":
        check("R1 deleted during the background edit: not recreated", rc == 0 and not board.exists())
    else:
        b = saved()
        check(f"R1 {action} during the background edit: kept after the update",
              rc == 0 and b.get("paused_note") and (b["open"] is False) == (action == "paused"))
set_board(open=True, chat=DM, message_id="om_live1", sent_ts=now, digest="x", extra_field=1)
rc, out, _ = quiet(pb.main, ["pause", "--note", "14:22 暂停", "--state-dir", str(sd)])
b = saved()
check("R1 pause command: open false, note kept, other fields untouched", rc == 0 and b["open"] is False
      and b["paused_note"] == "14:22 暂停" and b["extra_field"] == 1 and b["message_id"] == "om_live1")
reset()
quiet(pb.sync, sd, False, True)
check("R1 paused board: background does nothing", not calls and saved()["open"] is False)
rc, out, _ = quiet(pb.sync, sd, False)
check("R1 a manual sync edits but keeps the pause", rc == 0 and calls and saved()["open"] is False
      and saved()["paused_note"] == "14:22 暂停")
rc, out, _ = quiet(pb.main, ["resume", "--state-dir", str(sd)])
check("R1 resume command", rc == 0 and saved()["open"] is True and "paused_note" not in saved())
board.unlink()
check("R1 pause without a board refuses", quiet(pb.main, ["pause", "--state-dir", str(sd)])[0] == 1
      and not board.exists())
board.write_text(json.dumps({"message_id": "om_x100b7d8275f9", "chat": DM, "sent_ts": now, "open": False,
                             "digest": "d", "updated_ts": now, "paused_note": "2026-12-23 14:22 总助理暂停"},
                            ensure_ascii=False))
check("R1 the hand-written paused board (open=false + paused_note) is accepted", pb.read_board(board)[0] == "ok")

# ---------- R2 (recheck): recovery records are checked as a whole before any request
for name, content in (("shrink without a bound card", {"open": True, "pending_shrink": ["om_unbound"]}),
                      ("shrink, card id but no chat", {"open": True, "message_id": "om_live1",
                                                      "pending_shrink": ["om_old1"]}),
                      ("current card listed to shrink", {"open": True, "chat": DM, "message_id": "om_live1",
                                                         "digest": "x", "pending_shrink": ["om_live1"]}),
                      ("duplicate old ids", {"open": True, "chat": DM, "message_id": "om_live1",
                                             "pending_shrink": ["om_old1", "om_old1"]}),
                      ("empty shrink list", {"open": True, "chat": DM, "message_id": "om_live1",
                                             "pending_shrink": []}),
                      ("pending_send garbage", {"open": True, "pending_send": "invalid"}),
                      ("pending_send wrong chat", {"open": True, "pending_send": {
                          "key": "a" * 32, "at": now, "op": "first", "old": None, "chat": "oc_wrong"}}),
                      ("pending_send for another card", {"open": True, "chat": DM, "message_id": "om_live1",
                                                         "pending_send": {"key": "a" * 32, "at": now,
                                                                          "op": "resend", "old": "om_other1",
                                                                          "chat": DM}}),
                      ("pending_send unknown op", {"open": True, "pending_send": {
                          "key": "a" * 32, "at": now, "op": "magic", "old": None, "chat": DM}}),
                      ("needs_resend without card", {"open": True, "chat": DM, "needs_resend": "recalled"})):
    for op in ("sync", "resend", "bg"):
        board.write_text(json.dumps(content))
        before = board.read_text()
        reset()
        rc, out, err = quiet(pb.sync, sd, False, True) if op == "bg" else quiet(getattr(pb, op), sd, False)
        ok = not calls and board.read_text() == before and (op == "bg" or rc == 1)
        check(f"R2 {name} ({op}): no request, file kept" + ("" if op == "bg" else ", exit 1"), ok)

# ---------- should-fix 1: a known lost card is replaced by a manual sync even when the content is the same
clear()
task("ds", "lost", title="失效恢复任务")
items, failed = pb.collect(sd, now)
set_board(open=True, chat=DM, message_id="om_live1", sent_ts=now, digest=pb.digest(items, now, failed),
          needs_resend="recalled")
reset()
quiet(pb.sync, sd, False, True)
check("S1 background leaves a known lost card alone (no edit of the dead id)", not calls)
rc, out, _ = quiet(pb.sync, sd, False)
check("S1 manual sync replaces it although the content is unchanged", rc == 0 and [c[0] for c in calls] == ["send"]
      and saved()["message_id"] == "om_new1" and "needs_resend" not in saved() and "replaced" in out)

# ---------- should-fix 2: lost main card plus a pending shrink; honest shrink results
set_board(open=True, chat=DM, message_id="om_new9", sent_ts=now, digest="x", needs_resend="recalled",
          pending_shrink=["om_old1"])
reset()
rc, out, err = quiet(pb.resend, sd, False)
check("S2 resend with a lost main card sends a usable card first, then shrinks the old one",
      rc == 0 and [c[0] for c in calls] == ["send", "patch"] and calls[1][1] == "om_old1"
      and "pending_shrink" not in saved() and "已缩 1 张" in out)
set_board(open=True, chat=DM, message_id="om_live1", sent_ts=now, digest="x", pending_shrink=["om_old1", "om_old2"])
reset(patch=lambda mid: (False, '{"code": 230031}') if mid == "om_old1" else (False, '{"code": 429}'))
rc, out, err = quiet(pb.resend, sd, False)
check("S2 shrink results: gone vs still pending, no success text", rc == 1 and "已消失 1 张" in err
      and "还有 1 张待处理" in err and saved()["pending_shrink"] == ["om_old2"] and not any(c[0] == "send" for c in calls))

# ---------- should-fix 3: interrupted sends resume with the same key; the old copy is registered with the new id
class Crash(Exception):
    pass


def crash(*a, **kw):
    raise Crash()


set_board(open=True, chat=DM, message_id="om_live1", sent_ts=now - 600, digest="x")
fp.send = crash
try:
    quiet(pb.resend, sd, False)
except Crash:
    pass
fp.send = stub_send
b = saved()
check("S3 crash while sending: the card id is kept, the send is recorded", b["message_id"] == "om_live1"
      and b["pending_send"]["op"] == "resend" and b["pending_send"]["old"] == "om_live1")
key = b["pending_send"]["key"]
reset()
rc, out, _ = quiet(pb.resend, sd, False)
b = saved()
check("S3 retry finishes it with the same key and shrinks the old copy", rc == 0 and calls[0][3] == key
      and calls[1][:2] == ("patch", "om_live1") and b["message_id"] == "om_new1" and "pending_send" not in b
      and "pending_shrink" not in b)
set_board(open=True, chat=DM, message_id="om_live1", sent_ts=now - 600, digest="x")
fp.patch = crash
try:
    quiet(pb.resend, sd, False)
except Crash:
    pass
fp.patch = stub_patch
b = saved()
check("S3 crash while shrinking: the new id and the old copy to shrink were written together",
      b["message_id"] != "om_live1" and b["pending_shrink"] == ["om_live1"])
# receipt replay: the first send went out but its receipt was lost, then the tasks changed
clear()
task("ds", "replay", title="回执重放任务")
board.unlink()
remote = {}


def replay(bot, chat, card, key=None):
    calls.append(("send", chat, headline(card), key))
    if key in remote:
        return {"message_id": "om_sent1", "chat_id": chat}, ""
    remote[key] = headline(card)
    return None, '"network": timed out'


fp.send = replay
reset()
quiet(pb.sync, sd, False)
task("ds", "replay", title="回执重放任务", state="done")
rc, out, _ = quiet(pb.sync, sd, False)
fp.send = stub_send
items, failed = pb.collect(sd, time.time())
check("S3 replayed receipt with older content: the new card is edited to the current content",
      rc == 0 and calls[-1][:2] == ("patch", "om_sent1") and "现在没有在办的事" in calls[-1][2]
      and saved()["digest"] == pb.digest(items, time.time(), failed))

# ---------- should-fix 4: unknown states and unencodable text count as unreadable; error codes first
for name, payload in (("misspelt state", '{"title": "拼错状态", "state": "runnnning"}'),
                      ("empty state", '{"title": "空状态", "state": ""}'),
                      ("lone surrogate", '{"title": "坏字符\\ud800", "state": "running"}')):
    clear()
    (sd / "ds__odd.json").write_text(payload)
    items, failed = pb.collect(sd, now)
    card = pb.fit(items, now, failed)
    try:
        pb.size(card)
        encodable = True
    except UnicodeEncodeError:
        encodable = False
    check(f"S4 {name}: counted as unreadable, board not green", failed == 1 and card["header"]["template"] != "green"
          and encodable)
for err, want in (("connection timed out", "temporary"), ("network unreachable", "temporary"),
                  ("HTTP 503", "temporary"), ('{"code":503,"msg":"log 230011"}', "temporary"),
                  ('{"code":230011,"msg":"recalled"}', "recalled"), ("429", "temporary")):
    check(f"S4 classify {err!r} at 15 days -> {want}", pb.classify(err, 15 * DAY) == want)

# ---------- one background runner plus a mark
clear()
task("ds", "runner", title="后台单实例任务")
set_board(open=True, chat=DM, message_id="om_live1", sent_ts=now, digest="x")
runner_lock = sd.parent / "board.runner.lock"
import fcntl
with open(runner_lock, "a") as fh:
    fcntl.flock(fh, fcntl.LOCK_EX)
    reset()
    rc = pb.background_runner(sd)
    held_mark = (sd.parent / "board.dirty").exists()
check("runner busy: a second start only leaves the mark", rc == 0 and not calls and held_mark)
reset()
rc = quiet(pb.background_runner, sd)[0]
check("runner free: picks up the mark, one edit, mark cleared", rc == 0 and [c[0] for c in calls] == ["patch"]
      and not (sd.parent / "board.dirty").exists())

# ---------- 28 KiB: counts from every task; the digest uses the card's own layout
clear()
for i in range(150):
    task("ds", f"wait-{i:03d}", title=f"全部等你定之第{i}件", state="decide", eta_ts=now - 7200,
         questions=[{"n": 1, "ask": "这件要先发布吗？"}])
items, failed = pb.collect(sd, now)
card = pb.fit(items, now, failed)
txt = json.dumps(card, ensure_ascii=False)
check("150 waiting: header counts all of them", "150 件在办 · 150 件等你定" in txt and pb.size(card) <= pb.CARD_LIMIT)
dense, shown = pb.layout(items, now, failed)
check("digest uses the same layout as the card", dense and pb.digest(items, now, failed) == __import__("hashlib")
      .sha256(json.dumps(pb.render(items, now, failed, "", dense, shown), ensure_ascii=False,
                         sort_keys=True).encode()).hexdigest())

# ---------- RECHECK-2 F1: pause / resume with --dry-run change nothing
def hook_attempts():
    """How many background syncs the next task save would start."""
    n = []
    orig = os.posix_spawn
    os.posix_spawn = lambda *a, **kw: n.append(a)
    fp.STATE_DIR = sd
    try:
        fp._board_start(sd)
    finally:
        os.posix_spawn = orig
    return len(n)


for command, start, extra in (("resume", {"open": False, "paused_note": "hold", "paused_ts": now - 100}, []),
                              ("pause", {"open": True, "resumed_ts": now - 100}, ["--note", "要暂停"])):
    set_board(chat=DM, message_id="om_live1", sent_ts=now - 200, digest="x", **start)
    before, hooks = board.read_bytes(), hook_attempts()
    reset()
    rc, out, err = quiet(pb.main, [command, "--dry-run", "--state-dir", str(sd)] + extra)
    b = saved()
    check(f"F1 {command} --dry-run: reports only; switch, note, times and file bytes unchanged",
          rc == 0 and "[dry-run]" in out and "没有改动" in out and board.read_bytes() == before
          and b["open"] is start["open"] and b.get("paused_note") == start.get("paused_note")
          and b.get("paused_ts") == start.get("paused_ts") and b.get("resumed_ts") == start.get("resumed_ts")
          and not calls)
    check(f"F1 {command} --dry-run: the next save starts the same number of background syncs ({hooks})",
          hook_attempts() == hooks)
board.unlink()
rc, out, err = quiet(pb.main, ["resume", "--dry-run", "--state-dir", str(sd)])
check("F1 resume --dry-run without board: nothing created", rc == 0 and not board.exists())
for name, extra in (("known lost", {"needs_resend": "expired"}),
                    ("mid-send", {"pending_send": {"key": "a" * 32, "at": now, "op": "resend", "old": "om_live1",
                                                   "chat": DM, "digest": "x"}})):
    set_board(open=False, chat=DM, message_id="om_live1", sent_ts=now, digest="x", **extra)
    before = board.read_bytes()
    rc, out, err = quiet(pb.main, ["resume", "--state-dir", str(sd)])
    check(f"F1 resume refused while the card is {name} (the background run would not update it)",
          rc == 1 and "没有恢复" in err and board.read_bytes() == before)


# ---------- RECHECK-2 F2: every card a resend delivers starts the 3-minute quiet time
class Clock:
    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


real_time = pb.time
clear()
task("ds", "f2", title="冷却测试任务")
PS = {"key": "b" * 32, "op": "first", "old": None, "chat": DM, "digest": "x", "via": "resend"}
cases = (("first send", {}), ("open without id", {"open": True}),
         ("replace a lost card", {"open": True, "chat": DM, "message_id": "om_live1", "needs_resend": "recalled",
                                  "sent_ts": now - 900, "digest": "x"}),
         ("lost card plus an old copy", {"open": True, "chat": DM, "message_id": "om_live1", "needs_resend": "deleted",
                                         "pending_shrink": ["om_older1"], "sent_ts": now - 900, "digest": "x"}),
         ("normal resend", {"open": True, "chat": DM, "message_id": "om_live1", "sent_ts": now - 900, "digest": "x"}),
         ("first send timed out, then resumed", None))
for name, start in cases:
    for gap, want in ((179, 0), (180, 1)):
        clock = Clock(now)
        pb.time = clock
        try:
            if board.exists():
                board.unlink()
            if start:
                set_board(**start)
            if start is None:  # the first try times out: the record stays, the next resend finishes it
                reset(send=lambda chat: (None, '{"network": "timeout"}'))
                quiet(pb.resend, sd, False)
                clock.t += 30
            reset()
            rc1, out1, err1 = quiet(pb.resend, sd, False)
            first = [c for c in calls if c[0] == "send"]
            clock.t += gap
            reset(send=lambda chat: ({"message_id": f"om_later{gap}", "chat_id": chat}, ""))
            rc2, out2, err2 = quiet(pb.resend, sd, False)
            second = [c for c in calls if c[0] == "send"]
        finally:
            pb.time = real_time
        check(f"F2 {name}: one card, then {'nothing' if not want else 'another'} {gap} s later",
              rc1 == 0 and len(first) == 1 and rc2 == 0 and len(second) == want
              and (want or "already re-sent" in out2))

# ---------- RECHECK-2 F3: a broken send record stops before any request, file untouched
GOOD = {"key": "c" * 32, "at": now - 5, "chat": DM, "digest": "x"}
LIVE = {"open": True, "chat": DM, "message_id": "om_live1", "sent_ts": now - 900, "digest": "x"}
bad_records = {
    "first without old": ({"open": True}, dict(GOOD, op="first")),
    "first without digest": ({"open": True}, {"key": "c" * 32, "at": now - 5, "chat": DM, "op": "first", "old": None}),
    "replace of a live card": (LIVE, dict(GOOD, op="replace", old="om_live1")),
    "resend of a lost card": (dict(LIVE, needs_resend="expired"), dict(GOOD, op="resend", old="om_live1")),
    "resend with old copies waiting": (dict(LIVE, pending_shrink=["om_older1"]), dict(GOOD, op="resend", old="om_live1")),
    "first with a card": (LIVE, dict(GOOD, op="first", old=None)),
    "wrong old": (dict(LIVE, needs_resend="expired"), dict(GOOD, op="replace", old="om_other1")),
    "boolean time": ({"open": True}, dict(GOOD, op="first", old=None, at=True)),
    "1970 time": ({"open": True}, dict(GOOD, op="first", old=None, at=1)),
    "unknown via": ({"open": True}, dict(GOOD, op="first", old=None, via="cron")),
    "extra key": ({"open": True}, dict(GOOD, op="first", old=None, extra=1)),
    "digest not text": ({"open": True}, dict(GOOD, op="first", old=None, digest=3)),
}
for name, (start, ps) in bad_records.items():
    for fn_name, fn in (("sync", pb.sync), ("resend", pb.resend)):
        board.write_text(json.dumps(dict(start, pending_send=ps)))
        before = board.read_bytes()
        reset()
        rc, out, err = quiet(fn, sd, False)
        check(f"F3 {name} ({fn_name}): exit 1, no request, file unchanged",
              rc == 1 and not calls and board.read_bytes() == before and "pending_send" in err)
board.write_text(json.dumps(dict(LIVE, needs_resend="expired", pending_shrink=["om_new1"])))
reset()
rc, out, err = quiet(pb.sync, sd, False)
b = saved()
check("F3 a receipt naming an old copy waiting to shrink is not written (the board stays readable)",
      rc == 1 and b["message_id"] == "om_live1" and "pending_send" in b and pb.read_board(board)[0] == "ok")
board.write_text(json.dumps(dict(LIVE, needs_resend="expired",
                                 pending_send=dict(GOOD, op="replace", old="om_live1", at=now - 3500))))
before = board.read_bytes()
reset()
rc, out, err = quiet(pb.sync, sd, False)
check("F3 a send record past Feishu's 1-hour key window is kept, nothing sent",
      rc == 1 and not calls and board.read_bytes() == before and "--forget-pending" in err)
reset()
rc, out, err = quiet(pb.main, ["sync", "--forget-pending", "--state-dir", str(sd)])
b = saved()
check("F3 --forget-pending drops it and replaces the lost card with a new key",
      rc == 0 and len([c for c in calls if c[0] == "send"]) == 1 and calls[0][3] != "c" * 32
      and b["message_id"] == "om_new1" and "pending_send" not in b)

# ---------- RECHECK-2 should-fix: external change of the send record, partial failure, wording of errors
set_board(open=True, chat=DM)
reset()


def swap_key(chat):
    b = saved()
    b["pending_send"]["key"] = "d" * 32
    board.write_text(json.dumps(b))
    return {"message_id": "om_new1", "chat_id": chat}, ""


reset(send=swap_key)
rc, out, err = quiet(pb.resend, sd, False)
check("should-fix: a send record replaced while the request was out is not overwritten by this receipt",
      rc == 1 and saved()["pending_send"]["key"] == "d" * 32 and "message_id" not in saved() and "核对" in err)
set_board(**LIVE)
reset(patch=lambda mid: (True, ""))


def turn_untrusted(chat):
    board.write_text(json.dumps(dict(saved(), chat="oc_wrong")))
    return {"message_id": "om_new9", "chat_id": chat}, ""


reset(send=turn_untrusted)
pb.time = Clock(now + 3600)  # past the resend quiet time
try:
    rc, out, err = quiet(pb.main, ["resend", "--state-dir", str(sd)])
finally:
    pb.time = real_time
check("should-fix: board turned untrusted while a resend was out: exit 1 with a message, no traceback",
      rc == 1 and "不是总助理私聊" in err and "Traceback" not in err)
set_board(**dict(LIVE, pending_shrink=["om_older1"]))
reset(patch=lambda mid: (False, '{"code": 429}') if mid == "om_older1" else (True, ""))
rc, out, err = quiet(pb.sync, sd, False)
check("should-fix: an old copy that could not be shrunk makes sync exit 1 even when the card was edited",
      rc == 1 and "还有 1 张待处理" in err)
for text in ("credential profile not found", "proxy server not found", "chat not found", "404 Not Found"):
    check(f"should-fix: '{text}' does not count as the message being gone", pb.classify(text) == "error")
check("should-fix: 'message has been deleted' still does", pb.classify("the message has been deleted") == "deleted")

# ---------- RECHECK-2 should-fix: a temporary background failure is retried, so the last update is not stuck
set_board(**LIVE)
clear()
task("ds", "bg", title="后台重试任务")
attempts = []


def flaky(mid):
    attempts.append(mid)
    return (False, '{"code": 429}') if len(attempts) < 3 else (True, "")


reset(patch=flaky)
clock = Clock(now)
pb.time = clock
try:
    rc = quiet(pb.background_runner, sd)[0]
finally:
    pb.time = real_time
check("should-fix: background retries a temporary edit failure with backoff until it goes through",
      rc == 0 and len(attempts) == 3 and saved()["digest"] != "x" and clock.t == now + sum(pb.BACKOFF[:2])
      and not (sd.parent / "board.dirty").exists())
reset(patch=lambda mid: (False, '{"code": 429}'))
set_board(**LIVE)
pb.time = Clock(now)
try:
    rc = quiet(pb.background_runner, sd)[0]
finally:
    pb.time = real_time
check("should-fix: after the last retry the mark stays for the next start",
      rc == pb.TEMPFAIL and len(calls) == len(pb.BACKOFF) + 1 and (sd.parent / "board.dirty").exists())
(sd.parent / "board.dirty").unlink()

# ---------- RECHECK-2 should-fix: the size bound covers the larger request with lark-cli's escapes
clear()
for i in range(180):
    task("ds", f"many{i}", title=f"很多任务之{i}号 <b>&", crew="开发：Claude Fable 5.2 · 审查：Codex",
         eta_ts=now - 60)
items, failed = pb.collect(sd, now)
c = pb.fit(items, now, failed)
content = json.dumps(c, ensure_ascii=False)
post = json.dumps({"receive_id": DM, "msg_type": "interactive", "uuid": "e" * 32, "content": content}, ensure_ascii=False)
go_like = post.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
check("should-fix: the chosen layout keeps a Go-escaped send request under 30 KB",
      len(go_like.encode()) <= pb.size(c) <= pb.CARD_LIMIT < 30 * 1024)
clear()

# ---------- A3 / A4: the feishu-push hook never blocks, never changes the command's result, fires only on saves
work = Path(tmp.name) / "hook"
work.mkdir()
bin_dir = work / "bin"
bin_dir.mkdir()
shutil.copy(ROOT / "bin/feishu-push", bin_dir / "feishu-push")
(work / "lib/partnerlib").mkdir(parents=True)        # the copy reads the bot list like the real one
shutil.copy(ROOT / "lib/partnerlib/roster.py", work / "lib/partnerlib/roster.py")
(work / "config").mkdir()
shutil.copy(ROOT / "config/bots.json", work / "config/bots.json")
marker = work / "synced"
(bin_dir / "progress-board").write_text(
    "import os, sys, time\n"
    f"open({str(marker)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
    "time.sleep(float(os.environ.get('CHILD_SLEEP', '0')))\n")
hook_state = work / "state"
hook_tasks = hook_state / "feishu-push" / "tasks"
hook_tasks.mkdir(parents=True)
hook_board = hook_tasks.parent / "board.json"
PARENT = (
    "import importlib.machinery, importlib.util, os, sys, atexit\n"
    f"l = importlib.machinery.SourceFileLoader('f', {str(bin_dir / 'feishu-push')!r})\n"
    "s = importlib.util.spec_from_loader('f', l); m = importlib.util.module_from_spec(s); l.exec_module(m)\n"
    "if os.environ.get('MODE') == 'register-fail':\n"
    "    def boom(*a, **k): raise RuntimeError('cannot register')\n"
    "    atexit.register = boom\n"
    "if os.environ.get('MODE') == 'spawn-fail':\n"
    "    def boom(*a, **k): raise OSError('cannot spawn')\n"
    "    os.posix_spawn = boom\n"
    "for k in ('ds__x', 'tele__y'):\n"
    "    m.save(m.STATE_DIR / (k + '.json'), {'title': '检查任务进度', 'state': 'running', 'updated_ts': 1.0e9,"
    " 'started_ts': 1.0e9})\n"
    "print('saved'); sys.exit(3)\n")


def run_parent(mode="", board_content=None, fifo=False, extra_env=None, args=None):
    marker.unlink(missing_ok=True)
    if hook_board.exists() or hook_board.is_symlink():
        hook_board.unlink()
    if fifo:
        os.mkfifo(hook_board)
    elif board_content is not None:
        hook_board.write_text(board_content)
    env = dict(os.environ, XDG_STATE_HOME=str(hook_state), MODE=mode, **(extra_env or {}))
    cmd = [sys.executable, "-c", PARENT] if args is None else [sys.executable, str(bin_dir / "feishu-push")] + args
    start = time.monotonic()
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=10)
    took = time.monotonic() - start
    time.sleep(0.4)
    return r, took, marker.read_text().splitlines() if marker.exists() else []


OPEN_BOARD = json.dumps({"open": True, "chat": DM, "message_id": "om_prev1"})
r, took, seen = run_parent(board_content=OPEN_BOARD)
check("A3 normal: one background sync for two saves, result unchanged",
      (r.returncode, r.stdout, r.stderr) == (3, "saved\n", "") and len(seen) == 1
      and seen[0] == f"sync --background --state-dir {hook_tasks}")
r, took, seen = run_parent(fifo=True)
check("A3 board.json is a FIFO: no hang, result unchanged, nothing started",
      (r.returncode, r.stdout, r.stderr) == (3, "saved\n", "") and took < 5 and not seen)
r, took, seen = run_parent("register-fail", OPEN_BOARD)
check("A3 atexit.register fails: result unchanged", (r.returncode, r.stdout, r.stderr) == (3, "saved\n", ""))
r, took, seen = run_parent("spawn-fail", OPEN_BOARD)
check("A3 spawning fails: result unchanged", (r.returncode, r.stdout, r.stderr) == (3, "saved\n", "") and not seen)
r, took, seen = run_parent(board_content=OPEN_BOARD, extra_env={"PYTHONWARNINGS": "default", "CHILD_SLEEP": "1.5"})
check("A3 slow background sync with warnings on: parent does not wait, no extra warning",
      (r.returncode, r.stdout, r.stderr) == (3, "saved\n", "") and took < 1.4 and len(seen) == 1)
hook_board.unlink()
hook_board.write_text("x" * (70 * 1024))
r, took, seen = run_parent(board_content="x" * (70 * 1024))
check("A3 oversized board.json: skipped", (r.returncode, r.stdout, r.stderr) == (3, "saved\n", "") and not seen)
for name, content in (("broken", "not json"), ("string false", json.dumps({"open": "false"})),
                      ("paused", json.dumps({"open": False, "paused_note": "暂停"})), ("missing", None)):
    r, took, seen = run_parent(board_content=content)
    check(f"A4 board {name}: no background sync", (r.returncode, r.stdout, r.stderr) == (3, "saved\n", "") and not seen)
r, took, seen = run_parent("", OPEN_BOARD, extra_env={"PARTNER_FAKE": str(work / "fake.log")})
check("A4 PARTNER_FAKE: no background sync", not seen)
(hook_tasks / "ds__q.json").write_text(json.dumps(
    {"title": "等待回答的任务", "state": "decide", "questions": [{"n": 1, "ask": "要不要先发布？", "options": []}],
     "started_ts": now, "updated_ts": now, "chat": "oc_x", "did": "D1"}, ensure_ascii=False))
r, took, seen = run_parent(board_content=OPEN_BOARD, args=["--pending"])
check("A4 --pending (writes a snapshot, no task) starts no sync", r.returncode == 0 and not seen
      and (hook_state / "feishu-push" / "pending-snapshot.json").exists())
r, took, seen = run_parent(board_content=OPEN_BOARD, args=["--as", "ds", "--list-tasks"])
check("A4 --list-tasks starts no sync", r.returncode == 0 and not seen)

print("ALL PASS" if not failures else f"{len(failures)} FAILED")
sys.exit(1 if failures else 0)
