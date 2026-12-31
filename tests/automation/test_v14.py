"""Offline V14 acceptance. Fixtures are private, no real mail, RPC, reboot or model calls."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
from partnerlib import branch as b, change as c, state, day, deadlines, gate, job


class Acceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.now = 1800000000
        env = patch.dict(
            os.environ,
            HOME=tmp.name,
            PARTNER_NOW=str(self.now),
            PARTNER_FAKE=str(self.d / "sent"),
            PARTNER_NOWMD=str(self.d / "now.md"),
            PARTNER_STATE=str(self.d / "data"),
        )
        env.start()
        self.addCleanup(env.stop)
        (self.d / "now.md").write_text(
            "## 学习\n- [例子· study] 期末报告截止：2027-01-16 11:00〔#report〕\n"
        )

    def test_two_entries(self):
        for actor in ("assistant", "mail"):
            with state.Store("life", actor) as s:
                c.record(s, "mail.banner", "只列数量", actor, ["mail.card"], "next", value="counts")
        with state.Store("life", "mail") as s:
            self.assertEqual(len(s.find("change")), 1)
            with self.assertRaises(state.Refused):
                c.record(s, "mail.banner", "按默认排", "3", ["mail.card"], "next", value="default")

    def test_owner(self):
        for user in ("juan", "cuhk", "ds"):
            with self.assertRaises(state.Refused):
                c.queue("life", user)
        with state.Store("company", "assistant") as s:
            for user in ("juan", "mail", "medair"):
                with self.assertRaises(state.Refused):
                    c.record(s, "notes", "原文", "k", [user], "next")

    def test_context(self):
        with state.Store("company", "assistant") as s:
            a = c.record(s, "report", "写结论", "1", ["ds", "tele"], "personal")
            with self.assertRaises(state.Refused):
                c.revise(s, a["id"], 1, "approve", "yes")
            c.revise(s, a["id"], 1, "trial", "sample")
            c.revise(s, a["id"], 1, "approve", "同意此版")
            p = c.record(s, "report", "注明模拟", "2", ["tele"], "project", project="eng")
            c.revise(s, p["id"], 2, "trial", "工程试排")
            c.revise(s, p["id"], 2, "approve", "个人批准")
            c.record(s, "report", "只改这一份", "3", ["tele"], "this", issue="abc")
        self.assertEqual(c.queue("company", "tele", "eng", "abc")[0]["version"], 3)
        self.assertEqual(c.queue("company", "tele", "eng")[0]["version"], 2)
        self.assertEqual(c.queue("company", "ds", "eng")[0]["version"], 1)
        with state.Store("company", "tele") as s:
            c.revise(s, p["id"], 2, "withdraw", "恢复")
        self.assertEqual(c.queue("company", "tele", "eng")[0]["version"], 1)

    def test_knowledge(self):
        with state.Store("company", "tele") as s:
            a = c.record(s, "graph", "模拟数据", "one", ["tele"], "until", until=self.now + 600)
            m = c.record(
                s, "review", "注明来源", "two", ["tele"], "always", category="method", parents=[a["id"]]
            )
            c.revise(s, a["id"], 1, "withdraw", "过期")
            self.assertEqual(s.get(m["id"])["status"], "review")
            c.revise(s, a["id"], 1, "forget", "忘掉")
            self.assertFalse(s.find("change"))
            self.assertNotIn("模拟数据", str(s.history()))

    def test_timebox(self):
        with state.Store("study", "assistant") as s:
            c.record(
                s,
                "quiet",
                "普通通知暂缓",
                "quiet",
                ["assistant"],
                "until",
                until=self.now + 60,
                value="defer",
            )
            self.assertEqual(
                gate._route(dict(category="note", urgent=False, world="study"), {}, self.now, s), "wait"
            )
        os.environ["PARTNER_NOW"] = str(self.now + 61)
        c.sweep()
        self.assertEqual(c.queue("study", "assistant"), [])

    def test_date(self):
        d = deadlines._read()[0][0]
        old = d["at"]
        new = old + 86400
        os.environ["PARTNER_NOW"] = str(old - 3600)
        deadlines.calendar()
        cmd = ("study", "cuhk", d["key"], old, new, "owner-msg", "延期一天")
        x = c.deadline(*cmd)
        self.assertEqual(c.deadline(*cmd)["id"], x["id"])
        self.assertFalse(c.current_date(d))
        deadlines.calendar()
        deadlines.check()
        self.assertEqual(deadlines._read()[0][0]["at"], new)
        self.assertTrue(any(x["what"] == "期末报告" for x in day.brief()["due"]))
        log = (self.d / "sent").read_text()
        self.assertIn("patch", log)
        self.assertNotIn(":" + str(old) + ":4h", log)
        with state.Store("study", "assistant") as s:
            p = s.get(x["id"])["progress"]
            self.assertEqual(
                [p[k]["stage"] for k in ("calendar", "schedule", "brief")],
                ["verified", "verified", "tested"],
            )
            c.revise(s, x["id"], 1, "withdraw", "恢复")
        self.assertEqual(deadlines._read()[0][0]["at"], old)

    def test_readonly(self):
        d = deadlines._read()[0][0]
        x = c.deadline("study", "assistant", d["key"], d["at"], d["at"] + 3600, "new", "延期")
        with patch.object(deadlines, "_calendar_call", return_value=None):
            deadlines.calendar()
        with state.Store("study", "cuhk") as s:
            self.assertEqual(s.get(x["id"])["progress"]["calendar"]["stage"], "blocked")

    def test_parallel(self):
        for i in range(4):
            owner, w = ("medair", "study") if i < 3 else ("tele", "company")
            task = "branch" + str(i)
            b.plan(w, "assistant", task, owner, "原任务", "ws" + str(i), "old" + str(i))
            self.assertTrue(b.guard(task, fault=self.now + i))
            self.assertTrue(b.guard(task, fault=self.now + 300))
        for i, seconds in enumerate((99, 255, 540, 600)):
            owner, w = ("medair", "study") if i < 3 else ("tele", "company")
            task = "branch" + str(i)
            os.environ["PARTNER_NOW"] = str(self.now + seconds + i)
            with state.Store(w, owner) as s:
                b.update(s, b.row(s, task), "released", 1, "旧进程退出", "old" + str(i))
            self.assertTrue(b.guard(task, "old" + str(i), "1", "ws" + str(i), claim=True))
            with self.assertRaises(state.Refused):
                b.guard(task, "old" + str(i), "1", "ws" + str(i), claim=True)
            with state.Store(w, owner) as s:
                r = b.update(s, b.row(s, task), "bound", 1, "续做", "new")
                artifact = self.d / task
                artifact.write_text("已补充方法或测试")
                b.update(s, r, "progress", 1, artifact.read_text(), "new")
        self.assertEqual(b.stats()["verified"], 4)
        self.assertEqual(b.stats()["late"], 0)

    def test_stop_and_changes(self):
        j = job.take("study", "三路精读", "精读论文", "medair")
        for task in ["A", "B", "C"]:
            b.plan("study", "assistant", task, "medair", "精读", "ws", "old", job=j["id"])
        with state.Store("study", "medair") as s:
            b.update(s, b.row(s, "B"), "stop", 1, "暂停第二篇")
            b.update(s, b.row(s, "C"), "amend", 1, "只看统计")
        self.assertTrue(b.guard("A"))
        self.assertFalse(b.guard("B", fault=self.now))
        with self.assertRaises(state.Refused):
            b.guard("C", "old", "1", "ws", claim=True)
        job.stop(j["id"], "全停")
        self.assertFalse(b.guard("A"))
        with self.assertRaises(state.Refused):
            job.told(j["id"])

    def test_personal_scope(self):
        with state.Store("life", "assistant") as s:
            x = c.record(
                s, "reports.lead", "PRIVATE", "private-ref", list(c.BOTS), "personal", value="conclusion"
            )
            c.revise(s, x["id"], 1, "trial", "preview")
            c.revise(s, x["id"], 1, "approve", "同意范围")
        for actor in ("tele", "cuhk", "medair", "ds", "aiinfra"):
            view = c.queue(state.BOT_WORLD[actor], actor)
            self.assertTrue(view)
            self.assertNotIn("PRIVATE", str(view))
            self.assertNotIn("private-ref", str(view))
        self.assertRaises(state.Refused, c.queue, "life", "juan")

    def test_metrics(self):
        with state.Store("company", "ds") as s:
            x = c.record(s, "layout", "列清依据", "demo", ["ds"], "this", issue="one")
            c.acknowledge(s, x, "ds", "verified", "已核验第一份", "one")
        report = c.sweep()
        self.assertEqual(report["verified"], 1)
        self.assertEqual(report["recovery_verified"], 0)
        c.sweep()
        with state.Store("life", "assistant") as s:
            self.assertEqual(len(s.find("v14_snapshot")), 1)

    def test_note_is_not_recovery(self):
        b.plan("study", "assistant", "t", "medair", "论文", "w", "old")
        b.guard("t", fault=self.now)
        with state.Store("study", "medair") as s:
            r = b.update(s, b.row(s, "t"), "progress", 1, "已核对第一篇的图表", "old")
            self.assertEqual(r["fault"], self.now)
        self.assertEqual(b.stats()["verified"], 0)

    def test_takeover(self):
        self.assertFalse(b.takeover("unknown", "x"))
        b.plan("study", "assistant", "t", "medair", "论文", "w", "old")
        b.guard("t", fault=self.now)
        self.assertTrue(b.takeover("t", "撞额度"))
        with self.assertRaises(state.Refused):          # the coordinator can't start a second one meanwhile
            b.guard("t", "old", "1", "w", claim=True)
        b.handed("t", None, "没启动起来")
        self.assertTrue(b.guard("t", "old", "1", "w", claim=True))
        with self.assertRaises(state.Refused):          # and the program can't take it from the coordinator
            b.takeover("t", "撞额度")
        b.handed("t", "new", "不该生效")
        self.assertEqual(b.lookup("t")[1]["dispatch"], "old")
        with state.Store("study", "medair") as s:
            b.update(s, b.row(s, "t"), "reset-claim", 1, "查过派工列表，没有新派工")
        os.environ["PARTNER_NOW"] = str(self.now + 120)
        self.assertTrue(b.takeover("t", "撞额度"))
        b.handed("t", "new", "换 Opus")
        r = b.lookup("t")[1]
        self.assertEqual((r["dispatch"], r["status"], r.get("claim"), r.get("fault")), ("new", "running", None, None))
        self.assertEqual((b.stats()["verified"], b.stats()["late"]), (1, 0))

    def test_late(self):
        b.plan("study", "assistant", "test", "medair", "论文", "w")
        b.guard("test", fault=self.now)
        os.environ["PARTNER_NOW"] = str(self.now + 601)
        self.assertEqual(b.stats()["late"], 1)
        with state.Store("study", "medair") as s:
            b.update(s, b.row(s, "test"), "done", 1, "已核对第一篇的图表")
        self.assertEqual(b.stats()["late"], 1)
        self.assertEqual(b.stats()["verified"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
