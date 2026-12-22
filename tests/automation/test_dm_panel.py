#!/usr/bin/python3
"""Only synthetic events, a temporary Home registry, and local or mocked delivery."""
import concurrent.futures
import copy
import itertools
import time
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "bin/dm-panel"
tool = runpy.run_path(str(BIN))
fp, run = tool["fp"], tool["execute"]
Sandbox, Live, Refused = tool["Sandbox"], tool["Live"], tool["Refused"]
digest = tool["digest"]
shape_errors = runpy.run_path(str(ROOT / "bin/card-render"))["shape_errors"]
A, M = "assistant", "mail"
QUESTIONS = [
    {"title": "会议回信", "question": "拟一封确认下午 14:00 会议的简短回信"},
    {"title": "报名日期", "question": "确认报名日"},
    {"title": "资料整理", "question": "核对资料数量"},
    {"title": "总助理独办", "question": "列出私有提纲"},
]


def show(data):
    return json.dumps(data, ensure_ascii=False)


def rows(card):
    return [element for element in card["body"]["elements"]
            if str(element.get("element_id", "")).startswith("item")]


def row_elements(row):
    if row["tag"] == "collapsible_panel":
        return row["elements"]
    return row["columns"][0]["elements"]


class Panel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.a, self.m = Sandbox(self.tmp, A), Sandbox(self.tmp, M)
        self.path = self.a.root / "panels.json"
        self.outbox = self.a.root / "outbox.jsonl"
        with patch("time.time", return_value=1):
            self.scope = run(self.a, "enable")["scope"]
            run(self.m, "enable")
        self.start = dict(event="batch1", items=QUESTIONS, source=self.source("start"), card_mode="summary")
        with patch("time.time", return_value=2.5):
            self.b = run(self.a, "start", data=self.start)["batch"]

    def source(self, name, target="new", at=2000, role=A):
        data = dict(scope=self.scope, id="om_" + name, target=target, at_ms=at)
        return run(self.a if role == A else self.m, "capture", data=data)["source"]

    def correction(self, name, at=3000, role=A, version=1):
        return self.source(name, f"{self.b}/1/{version}", at, role)

    def call(self, role, command, **data):
        return run(self.a if role == A else self.m, command, self.b, data)

    def assign(self, q=1):
        return self.call(A, "assign", q=q, v=1, event=f"assign{q}")["ticket"]

    def accept(self, ticket, q=1, v=1):
        return self.call(M, "accept", q=q, v=v, ticket=ticket, event=f"receipt{q}-{v}")

    def messages(self):
        return [json.loads(line) for line in self.outbox.read_text().splitlines()]

    def test_order_revisions_and_both_targets(self):
        mids = {A: self.call(A, "sync")["message_id"]}
        self.call(A, "progress", event="private", seq=1, q=1, v=1, text="内部核对")
        tickets = {i: self.assign(i) for i in (1, 2, 3)}
        self.assertEqual(run(self.m, "list")["batches"], [])
        self.assertIn("待接手", show(self.call(A, "preview")))
        with self.assertRaises(Refused):
            self.call(M, "sync")
        # Answer 2 before its receipt. Completion doesn't expose the question in the Mail DM.
        self.call(M, "answer", event="a2", q=2, v=1, ticket=tickets[2], text="报名在周三")
        self.assertEqual(self.call(A, "status")["items"][1]["phase"], "已答复")
        self.accept(tickets[3], 3)
        self.assertEqual([i["q"] for i in self.call(M, "status")["items"]], [3])
        mids[M] = self.call(M, "sync")["message_id"]
        self.call(M, "answer", event="a3", q=3, v=1, ticket=tickets[3], text="资料共三份")
        self.accept(tickets[2], 2)
        self.assertEqual(self.call(M, "status")["items"][0]["phase"], "已答复")
        self.accept(tickets[1])
        self.call(M, "progress", event="p2", seq=2, q=1, v=1, ticket=tickets[1], text="正在核对", eta=8)
        self.assertEqual(self.call(M, "progress", event="p1", seq=1, q=1, v=1, ticket=tickets[1],
                                   text="更早进度")["result"], "stale")
        self.assertIn("预计还需 8 分钟", show(self.call(M, "preview")))
        self.assertNotIn("更早进度", show(self.call(M, "preview")))
        for role in (A, M):
            self.call(role, "sync")
        self.call(M, "answer", event="a1", q=1, v=1, ticket=tickets[1], text="已拟 14:00 回信")
        before = {}
        for role in (A, M):
            before[role] = rows(self.call(role, "preview"))[1:]
            self.call(role, "sync")
        follow = dict(q=1, v=1, event="reschedule", title="会议回信", source=self.correction("schedule"),
                      question="改到 15:30，重新拟回信")
        new = self.call(A, "follow", **follow)
        self.assertEqual(new["v"], 2)
        self.assertNotEqual(new["ticket"], tickets[1])
        self.assertEqual(self.call(A, "follow", **follow)["result"], "duplicate")
        self.assertIn("待接手", show(self.call(M, "preview")))
        self.assertNotIn("14:00", self.path.read_text())
        self.accept(new["ticket"], 1, 2)
        answer = dict(q=1, v=2, ticket=new["ticket"], event="new", text="会议改为 15:30，回信待确认")
        self.call(M, "answer", **answer)
        self.assertEqual(self.call(M, "answer", **answer)["result"], "duplicate")
        for action, data, expected in [
            ("answer", dict(q=1, v=1, ticket=tickets[1], event="late", text="旧稿 14:00"), "stale"),
            ("accept", dict(q=1, v=1, ticket=tickets[1], event="late-ack"), "stale"),
            ("progress", dict(q=1, v=2, ticket=new["ticket"], event="late-p", seq=3, text="迟到进度"), "ignored"),
            ("answer", dict(answer, event="late2", text="另一稿"), "ignored"),
            ("accept", dict(q=1, v=2, ticket=new["ticket"], event="late-ack2"), "ignored"),
        ]:
            self.assertEqual(self.call(M, action, **data)["result"], expected)
        for role, count in ((A, 4), (M, 3)):
            card = self.call(role, "preview")
            self.assertEqual(shape_errors(card), [])
            self.assertTrue(card["config"]["update_multi"])
            self.assertFalse(card["config"]["enable_forward"])
            self.assertEqual(rows(card)[1:], before[role])
            self.assertEqual([r["element_id"] for r in rows(card)], [f"item{i+1}" for i in range(count)])
            self.assertLessEqual(show(card).count("会议回信"), 2)
            self.assertLessEqual(show(card).count(answer["text"]), 2)
            self.assertGreaterEqual(show(card).count("<text_tag"), count)
            self.assertEqual(show(card).count("已用"), count)
            for item in rows(card):
                contents = row_elements(item)
                self.assertTrue(any(element.get("text", {}).get("tag") == "plain_text"
                                    for element in contents[1:3]))
                self.assertEqual(contents[-1]["tag"], "collapsible_panel")
                self.assertFalse(contents[-1]["expanded"])
            # 14:00 can be the actual render time. Check the business fields separately.
            for block in rows(card):
                content = row_elements(block)
                business = [content[0]["columns"][0]["elements"][0], content[1], content[-1]["elements"][0]]
                self.assertNotIn("14:00", show(business))
            for absent in ("预计", "内部核对", "迟到进度", "另一稿"):
                self.assertNotIn(absent, show(card))
            if role == M:
                self.assertNotIn("私有提纲", show(card))
                self.assertNotIn("总助理独办", show(card))
                self.assertNotIn(mids[A], show(self.call(M, "status")))
            self.assertIn(self.b, show(card["header"]))
            self.assertEqual(self.call(role, "sync")["result"], "updated")
            self.assertEqual(self.call(role, "sync")["result"], "unchanged")
        self.assertNotEqual(mids[A], mids[M])
        for role in (A, M):
            stream = [e for e in self.messages() if e["role"] == role]
            self.assertEqual([e["op"] for e in stream], ["send", "patch", "patch", "patch"])
            self.assertEqual({e["message_id"] for e in stream}, {mids[role]})
            self.assertEqual(stream[-1]["card"], self.call(role, "preview"))
            self.assertTrue(self.call(A, "status")["receipts"][role]["synced"])

    def test_fixed_render_minutes(self):
        for minute in (0, 1):
            stamp = time.mktime((2026, 12, 22, 14, minute, 25, 0, 0, -1))
            with self.subTest(minute=minute), patch("time.time", return_value=stamp):
                Panel("test_order_revisions_and_both_targets").debug()

    def test_only_authorized_transitions(self):
        ticket = self.assign()
        for role, action, extra in [
            (A, "accept", dict(ticket=ticket, q=2)), (A, "answer", dict(text="冒名答复")),
            (M, "assign", dict(ticket=ticket)), (M, "accept", dict(q=4, ticket=ticket)),
            (M, "follow", dict(ticket=ticket, source=self.correction("premature"), question="未接手追问")),
            (M, "progress", dict(ticket=ticket, seq=1, text="缺回执")),
            (M, "answer", dict(ticket="0" * 16, text="错凭据")),
            (M, "answer", dict(ticket=ticket, text="版本超前", v=9)),
            (A, "progress", dict(q=True, seq=1, text="错题号")),
        ]:
            with self.subTest(action=action, extra=extra), self.assertRaises(Refused):
                self.call(role, action, **dict({"v": 1, "q": 1, "event": "bad"}, **extra))
        other = run(self.a, "start", data=dict(event="batch2", source=self.source("two"), items=QUESTIONS, card_mode="summary"))["batch"]
        run(self.a, "assign", other, dict(event="another", q=1, v=1))
        with self.assertRaises(Refused):
            run(self.m, "accept", other, dict(q=1, v=1, ticket=ticket, event="wrong"))
        self.accept(ticket)
        # A real Mail-side correction has to name the already joined task.
        out = self.call(M, "follow", q=1, v=1, ticket=ticket, event="change", question="核对新时间",
                        source=self.correction("change", role=M))
        self.assertEqual(out["v"], 2)
        with self.assertRaises(Refused):
            self.call(M, "answer", q=1, v=2, ticket=ticket, event="mismatch", text="过期凭据")
        with self.assertRaises(Refused):
            self.call(M, "follow", q=1, v=1, ticket=ticket, event="change", question="重复编号",
                      source=self.correction("change", role=M))
        self.call(A, "answer", q=4, v=1, event="own", text="已列提纲")
        self.assertNotIn("已列提纲", show(self.call(M, "preview")))
        self.assertEqual(run(self.m, "list")["batches"], [self.b])

    def test_follow_replaces_time_in_title_and_restarts_clock(self):
        with patch("time.time", return_value=1000):
            self.b = run(self.a, "start", data=dict(event="time", source=self.source("time"), card_mode="summary", items=[
                dict(title="14:00 回信", question="确认原定时间")]))["batch"]
            self.call(A, "answer", q=1, v=1, event="first", text="已拟 14:00 回信")
        with patch("time.time", return_value=4000):
            self.call(A, "follow", q=1, v=1, event="retitle", title="15:30 回信", question="推迟会议",
                      source=self.correction("retitle", at=3999000))
        with patch("time.time", return_value=4106):
            self.call(A, "progress", q=1, v=2, event="work", text="正在重拟", seq=1, eta=8)
        card = show(self.call(A, "preview"))
        self.assertNotIn("14:00", card)
        self.assertIn("15:30 回信", card)
        self.assertIn("已用 1 分 46 秒  |  预计还需 8 分钟", card)

    def test_off_is_sticky_and_scope_is_bound(self):
        self.call(A, "sync")
        self.a.binding = "other-session"
        with self.assertRaises(Refused):
            self.call(A, "sync")
        with self.assertRaises(Refused):
            run(self.m, "disable")
        run(self.a, "disable")
        for role in (A, M):
            with self.assertRaises(Refused):
                self.call(role, "sync")
        run(self.a, "enable")
        self.assertEqual(run(self.a, "list")["batches"], [])
        with self.assertRaises(Refused):
            self.call(A, "sync")
        with self.assertRaises(Refused):
            run(self.a, "start", data=self.start)
        self.assertEqual(len(self.messages()), 1)

    def test_safety_and_receipt_corruption(self):
        for text in ("摘要 test@example.invalid", "收件人 ou_synthetic", "会议链接 https://example.invalid",
                     "示例＠甲", "示例\u202e甲", "标题" * 300, "纯中文" + chr(0)):
            with self.assertRaises(Refused):
                self.call(A, "answer", event="bad", q=1, v=1, text=text)
            self.assertNotIn(text, self.path.read_text())
        self.call(A, "sync")
        state = json.loads(self.path.read_text())
        state["batches"][self.b]["delivery"][A]["message_id"] = "om_other"
        self.path.write_text(show(state))
        with self.assertRaises(Refused):
            self.call(A, "sync")
        self.assertEqual(len(self.messages()), 1)

    def test_five_questions_and_distinct_origins(self):
        specs = [dict(title="题" * 24, question="问" * 120)] * 5
        for role, name in ((A, "first"), (M, "second")):
            ref = self.source("coincident", role=role)
            with self.assertRaises(Refused):
                run(self.a, "start", data=dict(event=name, source=ref, items=specs + specs[:1], card_mode="summary"))
            self.b = run(self.a, "start", data=dict(event=name, source=ref, items=specs, card_mode="summary"))["batch"]
        self.assertEqual(len(run(self.a, "list")["batches"]), 3)
        for q in range(1, 6):
            self.call(A, "answer", q=q, v=1, event=f"max{q}", text="答" * 500)
        card = self.call(A, "preview")
        self.assertEqual(len(rows(card)), 5)
        self.assertEqual(shape_errors(card), [])

    def test_partial_failure_restart_and_edit_expiry(self):
        self.accept(self.assign())
        self.call(A, "sync")
        with patch.object(self.m, "quiet", return_value=True):
            self.assertEqual(self.call(M, "sync")["result"], "held")
        with patch.object(self.m, "send", return_value=(None, True)), self.assertRaises(Refused):
            self.call(M, "sync")
        with patch.object(self.m, "send", return_value=(None, False)), self.assertRaises(Refused):
            self.call(M, "sync")
        self.m = Sandbox(self.tmp, M)
        with self.assertRaises(Refused):
            self.call(M, "sync")
        self.assertEqual(self.call(A, "sync")["result"], "unchanged")
        attempt = self.call(M, "status")["receipts"][M]["uncertain"]
        with self.assertRaises(Refused):
            self.call(M, "confirm-unsent", attempt="wrong", proof="test")
        for proof in ("x", "synthetic-proof"):
            with self.assertRaises(Refused):
                self.call(M, "confirm-unsent", attempt=attempt, proof=proof)
        self.assertEqual(run(self.m, "pending")["pending"][0]["attempt"], attempt)
        with self.assertRaises(Refused):
            self.call(M, "sync")
        self.b = run(self.a, "start", data=dict(event="other", source=self.source("other"), items=QUESTIONS, card_mode="summary"))["batch"]
        other = self.call(A, "assign", event="new-task", q=1, v=1)["ticket"]
        self.call(M, "accept", q=1, v=1, event="new-ack", ticket=other)
        mid = self.call(M, "sync")["message_id"]
        ticket = self.call(M, "status")["items"][0]["ticket"]
        self.call(M, "progress", q=1, v=1, ticket=ticket, event="step", text="整理中", seq=1)
        with patch.object(self.m, "patch", return_value=False), self.assertRaises(Refused):
            self.call(M, "sync")
        self.call(M, "answer", q=1, v=1, ticket=ticket, event="done", text="已经核对")
        self.assertEqual(self.call(M, "sync")["message_id"], mid)
        self.assertNotIn("整理中", show(self.messages()[-1]))
        with patch("time.time", return_value=9000000000):
            self.call(M, "follow", event="after-window", q=1, v=1, ticket=ticket, question="改期",
                      source=self.correction("expired", at=8999999999000, role=M))
            with self.assertRaisesRegex(Refused, "编辑窗口"):
                self.call(M, "sync")
        self.assertEqual([m["op"] for m in self.messages()], ["send", "send", "patch"])

    def test_source_order_relay_and_version_receipts(self):
        ticket = self.assign()
        self.accept(ticket)
        # Two originals in the same second. The later one is delivered first.
        with patch("time.time", return_value=10.6):
            ref = self.correction("origin", at=10500, role=M)
            change = dict(q=1, v=1, source=ref, question="最终定在六点")
            result = self.call(M, "follow", **change, event="mail-copy", ticket=ticket)
            self.assertEqual(self.call(A, "follow", **change, event="relay")["result"], "duplicate")
            self.assertEqual(result["v"], 2)
        with self.assertRaises(Refused):
            self.call(A, "follow", **dict(change, question="另一种解释"), event="wrong")
        with self.assertRaises(Refused):
            self.correction("origin", at=10500, role=M, version=2)
        self.call(M, "answer", q=1, v=2, ticket=result["ticket"], event="early", text="正是六点")
        self.assertIn("待接手", show(self.call(A, "preview")))
        self.assertNotIn("六点", show(self.call(M, "preview")))
        self.assertNotIn("已答复", show(self.call(M, "preview")))
        with self.assertRaises(Refused):
            self.call(M, "sync")
        self.assertEqual(self.call(A, "status")["items"][0]["accepted"], 1)
        self.accept(result["ticket"], v=2)
        for side in (A, M):
            self.call(side, "sync")
            self.assertIn("正是六点", show(self.call(side, "preview")))
            self.assertIn("确认接手", show(self.call(side, "preview")))
        # New arrival forged onto the current version, stale original target, tie, future target.
        for at, version in ((10001, 2), (10500, 2), (10001, 1), (10700, 1)):
            token = self.correction(f"x{at}_{version}", at=at, version=version)
            with self.assertRaisesRegex(Refused, "待核对"):
                self.call(A, "follow", q=1, v=2, source=token, event=f"late{at}", question="迟到的五点")
        with self.assertRaisesRegex(Refused, "待核对"):
            self.call(A, "follow", q=1, v=2, event="no-origin", question="时间不明")
        for side in (A, M):
            self.assertEqual(self.call(side, "sync")["result"], "unchanged")
            self.assertIn("正是六点", show(self.call(side, "preview")))
        # The next real message can repeat the same words. Reverse the relay direction.
        ref = self.correction("origin", at=10700, role=A, version=2)
        change.update(source=ref, v=2)
        result2 = self.call(A, "follow", **change, event="again")
        self.assertEqual(result2["v"], 3)
        self.assertEqual(self.call(M, "follow", **change, event="copy2", ticket=result["ticket"])["result"],
                         "duplicate")
        self.accept(result2["ticket"], v=3)
        self.assertEqual(self.call(M, "status")["items"][0]["accepted"], 3)

    def test_omitted_title_ambiguous_time_and_target(self):
        with patch("time.time", return_value=5):
            self.b = run(self.a, "start", data=dict(event="title", source=self.source("title"), card_mode="summary",
                         items=[dict(title="三点见面", question="看三点的安排")]))["batch"]
        for instant in (None, True, 1000, 10**18):
            with self.assertRaises(Refused):
                self.correction("bad", at=instant)
        with self.assertRaises(Refused):
            self.call(A, "follow", q=2, v=1, source=self.correction("other", at=5100),
                      event="mixed", question="串题")
        with patch("time.time", return_value=5.6):
            out = self.call(A, "follow", q=1, v=1, event="first", question="先到五点",
                            source=self.correction("first", at=5500))
        self.assertEqual(out["v"], 2)
        self.assertIn("三点见面", show(self.call(A, "preview")))
        with patch("time.time", return_value=5.9):
            out = self.call(A, "follow", q=1, v=2, event="second", question="改为六点",
                            source=self.correction("second", at=5800, version=2))
        self.assertEqual(out["v"], 3)
        self.assertNotIn("五点", show(self.call(A, "preview")))

    def test_scope_unseen_backlog_and_read_only_pending(self):
        unseen = self.source("old-request")
        with patch.object(self.a, "send", return_value=(None, False)), self.assertRaises(Refused):
            self.call(A, "sync")
        pending = run(self.a, "pending")
        self.assertEqual(len(pending["pending"]), 1)
        self.assertNotIn("会议", show(pending))
        run(self.a, "disable")
        self.assertEqual(run(self.a, "pending"), pending)
        self.assertFalse(run(self.m, "pending")["pending"])
        during = dict(scope=self.scope, id="om_during", at_ms=6000, target="new")
        with self.assertRaises(Refused):
            run(self.a, "capture", data=during)
        with patch("time.time", return_value=7):
            self.scope = run(self.a, "enable")["scope"]
            run(self.m, "enable")
        for data in (during, dict(during, scope=self.scope), dict(during, at_ms=7001)):
            with self.assertRaises(Refused):
                run(self.a, "capture", data=data)
        with self.assertRaises(Refused):
            run(self.a, "start", data=dict(event="old", source=unseen, items=QUESTIONS, card_mode="summary"))
        self.assertEqual(run(self.a, "pending"), pending)
        for op in ("verify", "preview", "sync", "status"):
            with self.assertRaises(Refused):
                self.call(A, op)
        for name in ("one", "two"):
            run(self.a, "start", data=dict(event=name, source=self.source(name, at=8000), items=QUESTIONS, card_mode="summary"))
        self.assertEqual(len(run(self.a, "list")["batches"]), 2)
        self.assertFalse(self.outbox.exists())

    def test_old_format_frozen_and_crashed_send(self):
        def interrupt(path, state):
            if state["batches"][self.b]["delivery"][A].get("message_id"):
                raise OSError("simulated power loss")
            tool["save"](path, state)
        with patch.dict(run.__globals__, save=interrupt), self.assertRaises(OSError):
            self.call(A, "sync")
        with self.assertRaises(Refused):
            self.call(A, "sync")
        state = json.loads(self.path.read_text())
        state["format"] = 1
        record = state["batches"][self.b]["delivery"][A]
        record["attempt"] = record.pop("pending")["attempt"]
        self.path.write_text(show(state))
        self.assertFalse(run(self.a, "check")["enabled"])
        run(self.a, "enable")
        self.assertEqual(run(self.a, "pending")["pending"][0]["attempt"], record["attempt"])
        with self.assertRaises(Refused):
            self.call(A, "sync")
        self.assertEqual(len(self.messages()), 1)

    def test_delayed_patch_fences_and_remote_regression(self):
        mid = self.call(A, "sync")["message_id"]
        self.call(A, "progress", q=1, v=1, event="p1", text="第一步", seq=1)
        late = self.call(A, "preview")
        with patch.object(self.a, "patch", return_value=None), self.assertRaises(Refused):
            self.call(A, "sync")
        self.a = Sandbox(self.tmp, A)
        self.call(A, "progress", q=1, v=1, event="p2", text="第二步", seq=2)
        receipt = self.call(A, "status")["receipts"][A]
        self.assertEqual(receipt["message_id"], mid)
        self.assertTrue(receipt["uncertain"])
        self.assertFalse(receipt["synced"])
        for op in ("sync", "verify"):
            with self.assertRaises(Refused):
                self.call(A, op)
        self.assertEqual(len(self.messages()), 1)
        self.a.record(mid, late, op="delayed")
        self.assertFalse(self.call(A, "verify")["synced"])
        self.assertEqual(self.call(A, "sync")["message_id"], mid)
        self.assertTrue(self.call(A, "status")["receipts"][A]["synced"])
        # Fault injection: an extra stale write actually lands AFTER the newer success.
        self.a.record(mid, late, op="reordered")
        self.assertFalse(self.call(A, "status")["receipts"][A]["synced"])
        with self.assertRaises(Refused):
            self.call(A, "sync")
        self.assertEqual(self.call(A, "verify")["result"], "mismatch")
        self.assertEqual(self.call(A, "sync")["message_id"], mid)
        self.assertTrue(self.call(A, "verify")["synced"])
        self.assertIn("第二步", show(self.messages()[-1]))
        self.assertEqual(sum(e["op"] == "send" for e in self.messages()), 1)

    def test_commit_interruption(self):
        mid = self.call(A, "sync")["message_id"]
        self.call(A, "progress", q=1, v=1, event="p1", text="检查中", seq=1)
        def interrupt(path, state):
            record = state["batches"][self.b]["delivery"][A]
            if not record.get("pending"):
                raise OSError("simulated crash")
            tool["save"](path, state)
        with patch.dict(run.__globals__, save=interrupt), self.assertRaises(OSError):
            self.call(A, "sync")
        self.assertEqual(run(self.a, "pending")["pending"][0]["message_id"], mid)
        self.assertTrue(self.call(A, "verify")["synced"])
        self.assertEqual(self.call(A, "sync")["result"], "unchanged")

    def test_permutations(self):
        ticket = self.assign()
        ref = self.correction("amend")
        initial = json.loads(self.path.read_text())
        def act(state, op):
            data = dict(q=1, v=1, event=op)
            if op == "follow":
                data.update(question="新方向", source=ref)
                return tool["panel"].apply(state, A, op, self.b, data, 5)
            if op.startswith("p"):
                data.update(text="旧进度", seq=int(op[-1]))
                op = "progress"
            elif op == "answer":
                data.update(text="旧结论")
            return tool["panel"].apply(state, M, op, self.b, dict(data, ticket=ticket), 5)

        for order in itertools.permutations(["accept", "p1", "p2", "answer", "follow"]):
            state = copy.deepcopy(initial)
            items = state["batches"][self.b]["items"]
            for name in order:
                try:
                    act(state, name)
                except Refused:
                    self.assertIn(name, ("p1", "p2"))
                    continue
                self.assertEqual(act(state, name)["result"], "duplicate")
            self.assertEqual(items[0]["v"], 2)
            self.assertIn("新方向", show(items))
            self.assertNotIn("旧", show(items))
            self.assertEqual(items[1:], initial["batches"][self.b]["items"][1:])
        for order in itertools.permutations(["accept", "p1", "p2"]):
            state = copy.deepcopy(initial)
            for name in order:
                try:
                    act(state, name)
                except Refused:
                    self.assertTrue(name.startswith("p"))
            act(state, "p2")
            self.assertEqual(state["batches"][self.b]["items"][0]["seq"], 2)

    def test_concurrent_cli(self):
        def cli(action, data=None):
            cmd = [str(BIN), "--sandbox", str(self.tmp), "--as", A, action, self.b]
            proc = subprocess.run(cmd, input=show(data), text=True, capture_output=True, check=True)
            return json.loads(proc.stdout)["result"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(cli, ["sync"] * 12))
            self.assertEqual(results.count("sent"), 1)
            progress = [dict(q=1, event=f"progress-{i}", v=1, text=f"准备第{i}步", seq=i) for i in range(1, 13)]
            list(pool.map(lambda d: cli("progress", d), progress))
            self.assertEqual(self.call(A, "status")["items"][0]["seq"], 12)
            data = [dict(q=i, event=f"done-{i}", v=1, text=f"完成第{i}题") for i in (2, 3, 1)] * 2
            results = list(pool.map(lambda d: cli("answer", d), data))
            self.assertEqual(results.count("applied"), 3)
            self.assertEqual(results.count("duplicate"), 3)
            results = list(pool.map(cli, ["sync"] * 6))
            self.assertEqual(results.count("updated"), 1)
        self.assertEqual(len(self.messages()), 2)
        self.assertIn("已完成 3 / 4", show(self.messages()[-1]))
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_live_adapter_under_mock(self):
        # Never open the real Orca DB, read the real profiles, or execute lark-cli.
        dbfile = self.tmp / "registry"
        with sqlite3.connect(dbfile) as db:
            db.execute("CREATE TABLE agent_session_records(session_id,record_json)")
            for role in (A, M):
                directory = str(self.tmp / ".orca/bots" / fp.LOG_DIRS[role])
                db.execute("INSERT INTO agent_session_records VALUES (?,?)", (role, show(dict(
                    conversationName="Home", launchDirectory=directory, updatedAt=1))))
        bots = {r: {"name": r, "profile": f"orca-{r}", "chats": {"dm": prefix + "fixture"}}
                for r, prefix in [(A, "oc_"), (M, "ou_")]}
        calls, cards, updates = [], {}, {}
        apps = {"orca-assistant": "cli_ab950193c7fa1bf7",
                "orca-mail": "cli_aba8ddf7f5781bcb"}
        profiles = [dict(name=name, appId=app) for name, app in apps.items()]
        anchors = {r: dict(app_id=apps["orca-" + r], message_id="om_anchor_" + r, chat_type="p2p",
                           chat_id="oc_fixture" if r == A else "oc_resolved", open_id="ou_fixture") for r in (A, M)}
        incoming = {}
        source_text = ["新建面板 核实会议"]
        def endpoint(argv, **kw):
            if argv[1:] == ["profile", "list"]:
                return subprocess.CompletedProcess(argv, 0, show(profiles), "")
            role = argv[2].removeprefix("orca-")
            self.assertIn("--as", argv)
            self.assertEqual(argv[argv.index("--as") + 1], "bot")
            if "GET" in argv and "/chats/" in argv[argv.index("GET") + 1]:
                chat_id = argv[argv.index("GET") + 1].split("/")[-1]
                return subprocess.CompletedProcess(
                    argv, 0, show(dict(ok=True, data=dict(
                        chat_id=chat_id, chat_mode="p2p", external=False, owner_id="ou_fixture"))), "")
            if "GET" in argv:
                mid = argv[argv.index("GET") + 1].split("/")[-1]
                owner = mid.startswith(("om_anchor", "om_source"))
                sender = (dict(sender_type="user", id_type="open_id", id=anchors[role]["open_id"]) if owner else
                          dict(sender_type="app", id_type="app_id", id=apps["orca-" + role]))
                # Real messages.get rows omit chat_type and app_id. chat_info() supplies
                # the p2p and owner checks from chats.get instead.
                card = cards.get(role) or {}
                if owner or not card:
                    content = {"text": source_text[0]} if owner else card
                else:
                    header = card["header"]
                    content = {"title": header["title"]["content"] + "\n" + header["subtitle"]["content"],
                               "elements": [[{"tag": "text", "text": "请升级至最新版本客户端，以查看内容"}]]}
                create_time = "1770000001000"
                updated = bool(updates.get(role)) if not owner else False
                row = dict(message_id=mid, chat_id=anchors[role]["chat_id"], sender=sender,
                           msg_type="text" if owner else "interactive", create_time=create_time,
                           update_time="1770000002000" if updated else create_time, updated=updated,
                           deleted=False, body=dict(content=show(content)))
                row.update(incoming)
                if "update_time" not in incoming and not updated:
                    row["update_time"] = row["create_time"]
                return subprocess.CompletedProcess(argv, 0, show(dict(ok=True, data=dict(items=[row]))), "")
            if "PATCH" in argv:
                self.assertIn(f"/open-apis/im/v1/messages/om_test_{role}", argv)
                body = json.loads((Path(kw["cwd"]) / "body.json").read_text())
                card = json.loads(body["content"])
                updates[role] = updates.get(role, 0) + 1
            else:
                self.assertIn("+messages-send", argv)
                flag = "--chat-id" if role == A else "--user-id"
                self.assertEqual(argv[argv.index(flag) + 1], bots[role]["chats"]["dm"])
                self.assertIn("--idempotency-key", argv)
                card = json.loads(argv[argv.index("--content") + 1])
            self.assertFalse(shape_errors(card))
            if role == M:
                self.assertNotIn("私有提纲", show(card))
            cards[role] = card
            calls.append((role, "PATCH" in argv))
            data = {"message_id": "om_test_" + role, "chat_id": "oc_fixture" if role == A else "oc_resolved"}
            return subprocess.CompletedProcess(argv, 0, show({"ok": True, "data": data}), "")

        with (patch.dict(os.environ, {"HOME": str(self.tmp)}, clear=True),
              patch.object(fp, "STATE_DIR", self.tmp / ".local/state/feishu-push/tasks"),
              patch.dict(tool["APPS"], apps), patch("time.time", return_value=1770000002),
              patch.object(fp, "ORCA_DB", dbfile), patch.object(fp, "BOTS", bots),
              patch.object(fp, "quiet_now", return_value=False) as quiet,
              patch("subprocess.run", side_effect=endpoint), patch("partnerlib.lease.sending_allowed") as allowed):
            os.environ["ORCA_AGENT_SESSION_ID"] = A
            with self.assertRaises(Refused):
                Live(M)
            with self.assertRaises(Refused):
                Live("ds")
            self.a = Live(A)
            self.assertFalse(run(self.a, "check")["enabled"])
            anchor = anchors[A]
            self.assertTrue(run(self.a, "enable")["enabled"])
            run(self.a, "disable")
            since_channel = Live(A, "om_anchor_assistant")
            with patch("time.time", return_value=1770000002):
                since_result = run(since_channel, "enable")
            self.assertEqual(since_result["since_ms"], 1770000000999)
            run(since_channel, "disable")
            for field, value in (("chat_type", "group"), ("chat_id", "oc_other"), ("app_id", apps["orca-mail"]),
                                 ("open_id", "ou_other")):
                with self.assertRaises(Refused):
                    run(self.a, "enable", data={**anchor, field: value})
            for bad in (dict(chat_id="oc_other"), dict(chat_type="group"), dict(deleted=True),
                        dict(update_time="1770000002000"),
                        dict(sender={"id": "wrong", "sender_type": "user", "id_type": "open_id"})):
                with patch.dict(incoming, bad), self.assertRaises(Refused):
                    run(self.a, "enable", data=anchor)
            with patch.dict(bots[A]["chats"], dm="oc_wrong"), self.assertRaises(Refused):
                run(Live(A), "enable", data=anchor)
            with patch("time.time", return_value=1770000000):
                scope = run(self.a, "enable", data=anchor)["scope"]
            request = dict(id="om_source_first", scope=scope)
            for bad in (dict(create_time="1769999999999"), dict(updated=True), dict(sender= {}),
                        dict(chat_type="group"), dict(chat_id="oc_other")):
                with patch.dict(incoming, bad), self.assertRaises(Refused):
                    run(self.a, "capture", data=request)
            source_text[0] = "测试面板：模拟会议改期，原时间 14:00，稍后改为 15:30。"
            natural = run(self.a, "capture", data=request)
            self.assertEqual(natural["target"], "new")
            self.assertIn("测试面板", natural["title"])
            self.assertIn("模拟会议改期", natural["question"])
            ref = natural["source"]
            source_text[0] = "新建面板 核实会议"
            legacy = run(self.a, "capture", data={"id": "om_source_legacy", "scope": scope})
            self.assertEqual(legacy["target"], "new")
            self.b = run(self.a, "start", data=dict(event="live-test", source=ref, items=QUESTIONS, card_mode="summary"))["batch"]
            source_text[0] = "第1题改到15:30"
            natural_follow = run(self.a, "capture", data={"id": "om_source_natural_follow", "scope": scope})
            self.assertEqual(natural_follow["target"], f"{self.b}/1/1")
            source_text[0] = "新建面板 核实会议"
            with self.assertRaises(Refused):
                self.assign()
            for bad in ("", "cli_other"):
                with patch.dict(profiles[0], appId=bad), self.assertRaises(Refused):
                    run(self.a, "check")
            removed = profiles.pop(0)
            with self.assertRaises(Refused):
                self.call(A, "sync")
            profiles.insert(0, removed)
            self.assertEqual(calls, [])
            allowed.return_value = False
            with self.assertRaises(Refused):
                self.call(A, "sync")
            self.assertFalse(calls)
            allowed.return_value = True
            self.call(A, "sync")
            os.environ["ORCA_AGENT_SESSION_ID"] = M
            self.m = Live(M)
            run(self.m, "enable", data=anchors[M])
            os.environ["ORCA_AGENT_SESSION_ID"] = A
            ticket = self.assign()
            os.environ["ORCA_AGENT_SESSION_ID"] = M
            self.accept(ticket)
            for bad in (dict(chat_type="group"), dict(chat_id="oc_other"), dict(sender={"id":"wrong_app"}),
                        dict(app_id=apps["orca-assistant"])):
                result = dict(message_id="om_wrong", chat_id="oc_resolved")
                result.update(bad)
                with patch.object(fp, "send", return_value=(result, "")):
                    self.assertEqual(self.m.send({}, "check"), (None, False))
            with patch.object(fp, "send", return_value=({"message_id": "om_wrong", "chat_id": "oc_fixture"}, "")):
                self.assertEqual(self.m.send({}, "check"), (None, False))
            self.call(M, "sync")
            self.call(M, "answer", ticket=ticket, event="answer-test", q=1, v=1, text="新答复")
            with patch.dict(incoming, chat_type="group"), self.assertRaises(Refused):
                self.call(M, "sync")
            self.call(M, "sync")
            os.environ["ORCA_AGENT_SESSION_ID"] = A
            self.call(A, "sync")
            self.assertEqual([c.args[1] for c in quiet.call_args_list], [A, A, M])
            self.assertEqual(calls, [(A, False), (M, False), (M, True), (A, True)])
            source_text[0] = f"{self.b}/1/1 更正会议时间"
            with patch.dict(incoming, create_time="1770000002500"), patch("time.time", return_value=1770000003):
                change = run(self.a, "capture", data=dict(request, id="om_source_correction"))
                self.assertEqual(change["target"], f"{self.b}/1/1")
                self.call(A, "follow", q=1, v=1, event="change", source=change["source"], question="更正会议时间")
            with patch.object(fp, "patch", return_value=(False, fp.CARD_REFUSAL)), self.assertRaises(Refused):
                self.call(A, "sync")
            self.assertFalse(run(self.a, "pending")["pending"])
            with patch.object(fp, "patch", return_value=(False, '"network": edit timed out')), self.assertRaises(Refused):
                self.call(A, "sync")
            self.assertFalse(self.call(A, "status")["receipts"][A]["synced"])
            pending_state = json.loads((self.a.root / "panels.json").read_text())
            legacy_pending = pending_state["batches"][self.b]["delivery"][A]["pending"]
            legacy_pending.pop("expected_card")
            legacy_pending["expected"] = "legacy-before-schema-fix"
            (self.a.root / "panels.json").write_text(show(pending_state))
            self.assertEqual(self.call(A, "verify")["result"], "verified")
            self.assertEqual(run(self.a, "pending")["pending"], [])
            self.assertEqual(self.call(A, "sync")["result"], "updated")
            raw = (self.a.root / "panels.json").read_text()
            for absent in ("ou_fixture", "oc_fixture", "oc_resolved", "answer-test"):
                self.assertNotIn(absent, raw)
            self.assertFalse(fp.STATE_DIR.exists())
            with sqlite3.connect(dbfile) as db:
                directory = str(self.tmp / ".orca/bots" / fp.LOG_DIRS[A])
                db.execute("INSERT INTO agent_session_records VALUES (?,?)", ("replaced", show(dict(
                    conversationName="Home", launchDirectory=directory, updatedAt=2))))
            self.assertEqual(self.call(A, "sync")["result"], "unchanged")
            os.environ["ORCA_AGENT_SESSION_ID"] = M
            self.assertIn(self.call(M, "sync")["result"], ("unchanged", "updated"))
            os.environ["ORCA_AGENT_SESSION_ID"] = "replaced"
            self.assertFalse(run(Live(A), "disable")["enabled"])

    def test_task_cards_parent_routes_pin_recall_and_sink(self):
        source = self.source("task-three", at=int(time.time() * 1000) - 100)
        batch = run(self.a, "start", data={"event": "task-three", "source": source,
                     "card_mode": "task", "items": "第一项，第二项，第三项"})["batch"]
        sent = run(self.a, "sync", batch)
        self.assertEqual([row["q"] for row in sent["cards"]], [1, 2, 3])
        for card in run(self.a, "preview", batch)["cards"]:
            self.assertEqual(shape_errors(card), [])
            self.assertNotIn("/1/1", show(card))
            self.assertIn("原问题 ·", show(card))
            self.assertIn("追问 / 改要求", show(card))
            self.assertEqual(card["body"]["elements"][-1],
                             fp.footer("手机左滑或长按本卡 / 电脑点右上角『↩ 回复』，即可补充或修改要求"))
        state = json.loads(self.path.read_text())
        records = state["batches"][batch]["delivery"][A]["cards"]
        self.assertEqual(len(records), 3)
        self.assertEqual({state["card_routes"][r["message_id"]]["q"] for r in records.values()}, {1, 2, 3})
        self.assertEqual([row["op"] for row in self.messages() if row["op"] == "pin"], ["pin"] * 3)

        # Replying to the old second card finds the current item without a title or q/v prefix.
        old_q2 = records["2"]["message_id"]
        old_q1 = records["1"]["message_id"]
        old_q3 = records["3"]["message_id"]
        routed = run(self.a, "capture", data={"scope": self.scope, "id": "om_parent_q2",
                    "at_ms": int(time.time() * 1000), "parent_id": old_q2, "text": "改到下午三点"})
        self.assertEqual(routed["target"], f"{batch}/2/1")
        for q, mid in ((1, old_q1), (3, old_q3)):
            other = run(self.a, "capture", data={"scope": self.scope, "id": f"om_parent_q{q}",
                         "at_ms": int(time.time() * 1000), "parent_id": mid, "text": f"追问第{q}项"})
            self.assertEqual(other["target"], f"{batch}/{q}/1")
        changed = run(self.a, "follow", batch, {"event": "parent-follow", "q": 2, "v": 1,
                    "source": routed["source"], "question": "改到下午三点"})
        self.assertEqual(changed["v"], 2)
        self.assertEqual(run(self.a, "sync", batch)["result"], "updated")

        # Recall moves each open card and keeps old ids in the parent route table.
        recalled = run(self.a, "recall")
        self.assertEqual({row["q"] for row in recalled["cards"]}, {1, 2, 3})
        state = json.loads(self.path.read_text())
        for old in (old_q2,):
            self.assertEqual(state["card_routes"][old]["q"], 2)
            self.assertEqual(state["card_routes"][old]["kind"], "pointer")
        current_q3 = state["batches"][batch]["delivery"][A]["cards"]["3"]["message_id"]
        # An unrelated card buries q3, so completion uses a reply to the original message.
        self.a.send({"schema": "2.0", "body": {"elements": []}}, "noise")
        run(self.a, "progress", batch, {"q": 3, "v": 1, "event": "decision-q3", "seq": 1,
                  "text": "请你拍板后继续", "needs_decision": True})
        self.assertEqual(run(self.a, "preview", batch)["cards"][2]["header"]["template"], "yellow")
        run(self.a, "answer", batch, {"q": 3, "v": 1, "event": "done-q3", "text": "第三项已完成"})
        outcome = run(self.a, "sync", batch)
        self.assertIn("replied", [row["result"] for row in outcome["cards"]])
        state = json.loads(self.path.read_text())
        q3 = state["batches"][batch]["delivery"][A]["cards"]["3"]
        self.assertNotEqual(q3["message_id"], current_q3)
        self.assertEqual(q3["pin_state"], "unpinned")
        self.assertEqual(state["card_routes"][current_q3]["kind"], "pointer")
        self.assertTrue(any(row.get("op") == "reply" and row.get("reply_to") == "om_task-three"
                             for row in self.messages()))
        unpin_count = len([row for row in self.messages() if row.get("op") == "unpin"])
        run(self.a, "sync", batch)
        self.assertEqual(len([row for row in self.messages() if row.get("op") == "unpin"]), unpin_count)

        # Pin scope failure is a graceful state, while card delivery still succeeds.
        source2 = self.source("task-pin-off", at=int(time.time() * 1000) - 100)
        batch2 = run(self.a, "start", data={"event": "task-pin-off", "source": source2,
                      "card_mode": "task", "items": [{"title": "无 Pin 题", "question": "验证降级"}]})["batch"]
        self.a.pin_supported = False
        run(self.a, "sync", batch2)
        pin_calls = len([row for row in self.messages() if row.get("op") == "pin"])
        run(self.a, "sync", batch2)
        self.assertEqual(len([row for row in self.messages() if row.get("op") == "pin"]), pin_calls)
        state = json.loads(self.path.read_text())
        self.assertEqual(state["batches"][batch2]["delivery"][A]["cards"]["1"]["pin_state"], "unsupported")
        self.assertTrue(run(self.a, "status", batch2)["receipts"][A]["synced"])

    def test_live_reaction_update_is_safe_but_edit_is_rejected(self):
        live = Live.__new__(Live)
        live.profile = "orca-assistant"
        live.role = A
        live.app = "cli_ab950193c7fa1bf7"
        live.route = {"chat": digest("oc_reaction"), "user": digest("ou_reaction")}
        live.body_hashes = {}
        live.last_update_time = None
        live.chat_info = lambda chat, owner: None
        mid = "om_reaction"
        base = {"message_id": mid, "chat_id": "oc_reaction", "sender": {
            "sender_type": "user", "id_type": "open_id", "id": "ou_reaction"},
            "msg_type": "text", "create_time": "1770000001000", "update_time": "1770000001000",
            "updated": False, "deleted": False, "body": {"content": json.dumps({"text": "原话"})}}
        with patch.object(fp, "lark", return_value=({"items": [base]}, "")):
            live.message(mid, owner=True)
        reaction = dict(base, updated=True, update_time="1770000002000",
                        reactions=[{"emoji_type": "eyes"}])
        with patch.object(fp, "lark", return_value=({"items": [reaction]}, "")):
            live.message(mid, owner=True)
        edited = dict(reaction, reactions=[], edited=True)
        with patch.object(fp, "lark", return_value=({"items": [edited]}, "")), self.assertRaises(Refused):
            live.message(mid, owner=True)
        # First CLI process has no prior body hash and messages.get omits reaction fields.
        fresh = Live.__new__(Live)
        fresh.profile, fresh.role, fresh.app = "orca-assistant", A, "cli_ab950193c7fa1bf7"
        fresh.route = live.route
        fresh.body_hashes, fresh.last_update_time = {}, None
        fresh.chat_info = lambda chat, owner: None
        reaction_row = dict(base, updated=True, update_time="1770000002000")
        with patch.object(fp, "lark", side_effect=[({"items": [reaction_row]}, ""),
                                                      ({"items": [{"emoji_type": "eyes"}]}, "")]):
            fresh.message(mid, owner=True)
        fresh_edit = Live.__new__(Live)
        fresh_edit.profile, fresh_edit.role, fresh_edit.app = fresh.profile, A, fresh.app
        fresh_edit.route, fresh_edit.body_hashes, fresh_edit.last_update_time = fresh.route, {}, None
        fresh_edit.chat_info = lambda chat, owner: None
        with patch.object(fp, "lark", side_effect=[({"items": [reaction_row]}, ""), ({"items": []}, "")]), self.assertRaises(Refused):
            fresh_edit.message(mid, owner=True)

    def test_task_disable_is_local_and_keys_are_role_scoped(self):
        source = self.source("disable-task", at=int(time.time() * 1000) - 100)
        batch = run(self.a, "start", data={"event": "disable-task", "source": source,
                     "card_mode": "task", "items": [{"title": "邮件题", "question": "邮件助手处理"}]})["batch"]
        ticket = run(self.a, "assign", batch, {"event": "assign-disable", "q": 1, "v": 1})["ticket"]
        run(self.m, "accept", batch, {"event": "accept-disable", "q": 1, "v": 1, "ticket": ticket})
        run(self.a, "sync", batch)
        run(self.m, "sync", batch)
        state = json.loads(self.path.read_text())
        assistant_mid = state["batches"][batch]["delivery"][A]["cards"]["1"]["message_id"]
        mail_mid = state["batches"][batch]["delivery"][M]["cards"]["1"]["message_id"]
        self.assertNotEqual(assistant_mid, mail_mid)
        run(self.a, "disable")
        state = json.loads(self.path.read_text())
        self.assertNotIn("pinned_message_id", state["batches"][batch]["delivery"][A]["cards"]["1"])
        self.assertEqual(state["batches"][batch]["delivery"][M]["cards"]["1"].get("pinned_message_id"), mail_mid)
        unpins = [row for row in self.messages() if row.get("op") == "unpin"]
        self.assertEqual([row["message_id"] for row in unpins], [assistant_mid])

    def test_task_three_done_cards_patch_without_sibling_reply(self):
        source = self.source("three-patch", at=int(time.time() * 1000) - 100)
        batch = run(self.a, "start", data={"event": "three-patch", "source": source,
                     "card_mode": "task", "items": "甲题，乙题，丙题"})["batch"]
        run(self.a, "sync", batch)
        for q in (3, 2, 1):
            run(self.a, "answer", batch, {"event": f"done-{q}", "q": q, "v": 1, "text": f"第{q}题完成"})
            result = run(self.a, "sync", batch)
            self.assertNotIn("replied", [row["result"] for row in result["cards"]])
        self.assertFalse(any(row.get("op") == "reply" for row in self.messages()))

    def test_task_decision_sink_then_follow_sinks_again_and_compact_pointer(self):
        source = self.source("decision-task", at=int(time.time() * 1000) - 100)
        batch = run(self.a, "start", data={"event": "decision-task", "source": source,
                     "card_mode": "task", "items": [{"title": "拍板题", "question": "请决定方案"}]})["batch"]
        run(self.a, "sync", batch)
        state = json.loads(self.path.read_text())
        first = state["batches"][batch]["delivery"][A]["cards"]["1"]["message_id"]
        self.a.send({"schema": "2.0", "body": {"elements": []}}, "outside-decision")
        run(self.a, "progress", batch, {"event": "ask-decision", "q": 1, "v": 1, "seq": 1,
                  "text": "请你拍板", "needs_decision": True})
        result = run(self.a, "sync", batch)
        self.assertIn("replied", [row["result"] for row in result["cards"]])
        state = json.loads(self.path.read_text())
        record = state["batches"][batch]["delivery"][A]["cards"]["1"]
        bottom = record["message_id"]
        self.assertEqual(record["sink_key"], "1:decision")
        self.assertEqual(record.get("pin_state"), "pinned")
        pointer = [row for row in self.messages() if row["message_id"] == first and row.get("card") is not None][-1]["card"]
        self.assertEqual(len(pointer["body"]["elements"]), 1)
        self.assertIn("⏸ 已在下方发起确认", show(pointer))

        # The same v1 can leave decision state, then still needs a final v1 result sink.
        run(self.a, "progress", batch, {"event": "decision-continue", "q": 1, "v": 1,
                  "seq": 2, "text": "拍板后继续执行"})
        self.a.send({"schema": "2.0", "body": {"elements": []}}, "outside-decision-done")
        run(self.a, "answer", batch, {"event": "decision-done-v1", "q": 1, "v": 1, "text": "v1 最终完成"})
        result = run(self.a, "sync", batch)
        self.assertIn("replied", [row["result"] for row in result["cards"]])
        state = json.loads(self.path.read_text())
        self.assertEqual(state["batches"][batch]["delivery"][A]["cards"]["1"]["sink_key"], "1:closed")

        follow_source = run(self.a, "capture", data={"scope": self.scope, "id": "om_decision_follow",
                    "at_ms": int(time.time() * 1000), "parent_id": bottom, "text": "改成另一个方案"})
        run(self.a, "follow", batch, {"event": "decision-follow", "q": 1, "v": 1,
                  "source": follow_source["source"], "question": "改成另一个方案"})
        run(self.a, "answer", batch, {"event": "decision-done-v2", "q": 1, "v": 2,
                  "text": "第二版已完成"})
        self.a.send({"schema": "2.0", "body": {"elements": []}}, "outside-decision-2")
        result = run(self.a, "sync", batch)
        self.assertIn("replied", [row["result"] for row in result["cards"]])
        state = json.loads(self.path.read_text())
        self.assertEqual(state["batches"][batch]["delivery"][A]["cards"]["1"]["sink_key"], "2:closed")

        failed_source = self.source("failed-task", at=int(time.time() * 1000) - 100)
        failed_batch = run(self.a, "start", data={"event": "failed-task", "source": failed_source,
                           "card_mode": "task", "items": [{"title": "失败题", "question": "验证失败交付"}]})["batch"]
        run(self.a, "sync", failed_batch)
        self.a.send({"schema": "2.0", "body": {"elements": []}}, "outside-failed")
        run(self.a, "fail", failed_batch, {"event": "fail-task", "q": 1, "v": 1, "text": "执行失败"})
        failed_result = run(self.a, "sync", failed_batch)
        self.assertIn("replied", [row["result"] for row in failed_result["cards"]])

    def test_task_mail_projection_hides_unaccepted_revision_and_verify_recovery(self):
        source = self.source("mail-task", at=int(time.time() * 1000) - 100)
        batch = run(self.a, "start", data={"event": "mail-task", "source": source,
                     "card_mode": "task", "items": [{"title": "邮件题", "question": "第一版要求"}]})["batch"]
        ticket = run(self.a, "assign", batch, {"event": "assign-mail-task", "q": 1, "v": 1})["ticket"]
        run(self.m, "accept", batch, {"event": "accept-mail-task", "q": 1, "v": 1, "ticket": ticket})
        run(self.m, "sync", batch)
        old = json.loads(self.path.read_text())["batches"][batch]["delivery"][M]["cards"]["1"]["message_id"]
        follow_source = run(self.a, "capture", data={"scope": self.scope, "id": "om_mail_follow",
                    "at_ms": int(time.time() * 1000) - 1, "target": f"{batch}/1/1", "text": "第二版要求"})
        new = run(self.a, "follow", batch, {"event": "mail-follow", "q": 1, "v": 1,
                  "source": follow_source["source"], "question": "第二版要求"})
        self.assertEqual(new["v"], 2)
        for card in run(self.m, "preview", batch)["cards"]:
            self.assertNotIn("第二版要求", show(card))
            self.assertNotIn("邮件题", show(card))
        recall = run(self.m, "recall")
        self.assertIn(recall["result"], ("unchanged", "recalled", "debounced"))
        for row in self.messages():
            if row["role"] == M and row.get("card"):
                self.assertNotIn("第二版要求", show(row["card"]))
        self.assertNotEqual(old, json.loads(self.path.read_text())["batches"][batch]["delivery"][M]["cards"]["1"]["message_id"])

    def test_task_verify_pending_uses_old_projection_and_half_recall_stays_locked(self):
        source = self.source("verify-task", at=int(time.time() * 1000) - 100)
        batch = run(self.a, "start", data={"event": "verify-task", "source": source,
                     "card_mode": "task", "items": [{"title": "核验题", "question": "核验卡片"},
                                                       {"title": "未发题", "question": "还未发送"}]})["batch"]
        run(self.a, "sync", batch)
        self.assertTrue(run(self.a, "verify", batch)["synced"])
        run(self.a, "progress", batch, {"event": "verify-progress", "q": 1, "v": 1,
                  "seq": 1, "text": "第一步"})
        old_card = run(self.a, "preview", batch)["cards"][0]
        with patch.object(self.a, "patch", return_value=None), self.assertRaises(Refused):
            run(self.a, "sync", batch)
        run(self.a, "progress", batch, {"event": "verify-progress-2", "q": 1, "v": 1,
                  "seq": 2, "text": "第二步"})
        mid = json.loads(self.path.read_text())["batches"][batch]["delivery"][A]["cards"]["1"]["message_id"]
        self.a.record(mid, old_card, op="late")
        verified = run(self.a, "verify", batch)
        self.assertTrue(verified["cards"][0]["synced"])
        self.assertEqual(run(self.a, "sync", batch)["result"], "updated")

        # A recall with the new card sent but old pointer PATCH unknown remains pending.
        state = json.loads(self.path.read_text())
        record = state["batches"][batch]["delivery"][A]["cards"]["1"]
        with patch.object(self.a, "patch", return_value=None), self.assertRaises(Refused):
            run(self.a, "recall")
        state = json.loads(self.path.read_text())
        self.assertEqual(state["batches"][batch]["delivery"][A]["cards"]["1"]["pending"]["op"], "recall")
        self.assertTrue(run(self.a, "pending")["pending"])
        # The old pointer has not landed, so verify refuses to unlock and create an orphan state.
        with self.assertRaises(Refused):
            run(self.a, "verify", batch)

    def test_reply_local_rejection_and_quiet_do_not_leave_pending(self):
        source = self.source("reply-guard", at=int(time.time() * 1000) - 100)
        batch = run(self.a, "start", data={"event": "reply-guard", "source": source,
                     "card_mode": "task", "items": [{"title": "回执题", "question": "检查本地准入"}]})["batch"]
        run(self.a, "sync", batch)
        self.a.send({"schema": "2.0", "body": {"elements": []}}, "outside-reply-guard")
        run(self.a, "answer", batch, {"event": "reply-guard-done", "q": 1, "v": 1, "text": "已完成"})
        with patch.object(self.a, "reply", return_value=(None, True)), self.assertRaises(Refused):
            run(self.a, "sync", batch)
        self.assertFalse(run(self.a, "pending")["pending"])

        # Quiet hours skip the local reply before a pending record is written.
        run(self.a, "progress", batch, {"event": "reply-guard-progress", "q": 1, "v": 1,
                  "seq": 1, "text": "继续处理中"})
        run(self.a, "answer", batch, {"event": "reply-guard-done-2", "q": 1, "v": 1, "text": "再次完成"})
        with patch.object(self.a, "quiet", return_value=True):
            self.assertEqual(run(self.a, "sync", batch)["result"], "updated")
        self.assertFalse(run(self.a, "pending")["pending"])

    def test_live_reply_card_allowed_uses_dm_audience(self):
        live = Live.__new__(Live)
        live.profile, live.role, live.app = "orca-mail", M, "cli_aba8ddf7f5781bcb"
        live.dm, live.chat_id = "ou_mail_user", "oc_mail_p2p"
        live.bot = {"profile": "orca-mail", "chats": {"dm": live.dm}}
        live.last_update_time = None
        live.message = lambda mid, expected=None: None
        seen = {}
        def allowed(bot, chat, card):
            seen["chat"] = chat
            return True
        with patch.object(fp, "card_allowed", side_effect=allowed), patch.object(fp, "quiet_now", return_value=False), \
             patch.object(fp, "lark", return_value=({"message_id": "om_reply_mail", "chat_id": "oc_mail_p2p"}, "")):
            result = live.reply("om_origin_mail", {"schema": "2.0", "body": {"elements": []}})
        self.assertEqual(seen["chat"], live.dm)
        self.assertEqual(result, ("om_reply_mail", False))

    def test_recall_keeps_new_card_update_time_after_old_pointer_patch(self):
        class ClockSandbox(Sandbox):
            def __init__(self, root, role):
                super().__init__(root, role)
                self.clock = 1000
                self.last_update_time = None
            def send(self, card, key):
                self.clock += 1
                self.last_update_time = self.clock
                return super().send(card, key)
            def patch(self, mid, card, previous_update=None):
                self.clock += 100
                self.last_update_time = self.clock
                return super().patch(mid, card, previous_update)
        a = ClockSandbox(self.tmp, A)
        run(a, "enable")
        scope = json.loads((a.root / "panels.json").read_text())["scope"]
        source = run(a, "capture", data={"scope": scope, "id": "om_clock_start",
                     "at_ms": int(time.time() * 1000) - 1, "target": "new"})["source"]
        batch = run(a, "start", data={"event": "clock-start", "source": source,
                      "card_mode": "task", "items": [{"title": "时钟题", "question": "验证时间"}]})["batch"]
        run(a, "sync", batch)
        state = json.loads((a.root / "panels.json").read_text())
        old_update = state["batches"][batch]["delivery"][A]["cards"]["1"]["update_time"]
        recalled = run(a, "recall")
        self.assertEqual(recalled["result"], "recalled")
        state = json.loads((a.root / "panels.json").read_text())
        record = state["batches"][batch]["delivery"][A]["cards"]["1"]
        self.assertGreater(record["update_time"], old_update)
        self.assertLess(record["update_time"], 1100)
        self.assertTrue(run(a, "verify", batch)["synced"])

    def test_capture_persists_no_raw_text_and_live_parent_uses_api_root_only(self):
        secret = "内部机密 secret@corp.invalid"
        run(self.a, "capture", data={"scope": self.scope, "id": "om_redact",
                  "at_ms": int(time.time() * 1000) - 1, "target": "new", "text": secret})
        self.assertNotIn(secret, self.path.read_text())

        live = Live.__new__(Live)
        live.profile = "orca-assistant"
        live.role = A
        live.route = {"chat": digest("oc_root"), "user": digest("ou_root")}
        live.app = "cli_ab950193c7fa1bf7"
        live.body_hashes = {}
        live.chat_id = "oc_root"
        live.bind_owner = lambda row: None
        row = {"message_id": "om_live-parent", "chat_id": "oc_root", "parent_id": "om_unknown",
               "root_id": "om_card-root", "create_time": "1770000001000", "update_time": "1770000001000",
               "updated": False, "deleted": False, "msg_type": "text",
               "sender": {"sender_type": "user", "id_type": "open_id", "id": "ou_root"},
               "body": {"content": json.dumps({"text": "直接追问"})}}
        live.message = lambda mid, owner=False: row
        state = {"generation": 1, "scope": "scope", "card_routes": {
            "om_card-root": {"batch": "P1234ABCD", "q": 1, "role": A, "generation": 1}},
            "batches": {"P1234ABCD": {"id": "P1234ABCD", "items": [{"v": 1}], "generation": 1}}}
        self.assertEqual(live.original({"scope": "scope", "id": row["message_id"]}, state)[1], "P1234ABCD/1/1")
        with self.assertRaises(Refused):
            live.original({"scope": "scope", "id": row["message_id"], "parent_id": "om_card-root"},
                          {**state, "card_routes": {}})
        live.dm, live.chat_id = "ou_wrong_container", "oc_root"
        seen = {}
        def messages_endpoint(argv, **kwargs):
            seen["params"] = json.loads(argv[argv.index("--params") + 1])
            return {"items": [{"message_id": "om_card-root"}]}, ""
        with patch.object(fp, "lark", side_effect=messages_endpoint):
            self.assertEqual(live.latest_messages(), [{"message_id": "om_card-root"}])
        self.assertEqual(seen["params"]["container_id"], "oc_root")
        self.assertEqual(seen["params"]["sort_type"], "ByCreateTimeDesc")


if __name__ == "__main__":
    class Results(unittest.TextTestResult):
        def addSuccess(self, test):
            super().addSuccess(test)
            print("PASS", test._testMethodName)

    unittest.main(testRunner=unittest.TextTestRunner(resultclass=Results))
