#!/usr/bin/python3
"""All ten scenarios share the same synthetic calendar, stores and outside receipts."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from partner_work_test import advance, bad, check, refuses, run, state, tmp

os.environ.update(TZ="Asia/Singapore", PARTNER_NOTES=tmp.name, PARTNER_JOBS=tmp.name, PARTNER_BOTS=tmp.name)
time.tzset()
from partnerlib import commit, gate, job, meet, modes, overview, study, version, windows

root = Path(tmp.name)
bin_dir = Path(__file__).resolve().parents[2] / "bin"
now = state.now()
events = [dict(start=now, end=now+1800, kind="meeting", world="company", title="例会"),
          dict(start=now+900, end=now+2700, kind="class", world="study", title="课程")]
(root / "calendar.json").write_text(json.dumps(events))
check("S1 focus time defers an ordinary card", not windows.reachable(now)
      and gate.offer("company", "meeting-note", "待核对", kind="note", bot="assistant") == "held")
check("S2 moving between worlds exposes one collision in the private overview", len(overview.overlaps(events)) == 1)
check("S3 a single choice creates a commitment", not commit.mine("company"))
meet.add("company", "例会", "补记录", "neal", "同事")
meet.add("study", "组会", "复查数据", "导师", "neal")
check("S4 class still blocks when the meeting ends", not windows.reachable(now + 1800))
advance(1)
check("S4 catch-up once in the next gap", bool(gate.release()) and not gate.release())
check("S5 no implicit promises from minutes", "补记录" in meet.ask() and not commit.mine("company"))
check("S5 only confirmed commitment is visible", len(meet.pick("1", "记 1")) == 1
      and len(commit.mine("company")) == 1 and not commit.mine("study") and not meet.ask())
note = study.new("测量偏差")
check("S6 empty research notes cannot be packaged", bool(study.problems(study.read(note))))
note.write_text("""# 测量偏差
问题：偏差从哪里来
图：漂移 〔出处：图一〕
解释 A：温度 〔出处：实验一〕
解释 B：光照 〔出处：实验二〕
会改变下周实验的问题：先控制哪一项
## 论断
- 两组不同 〔出处：实验二〕
""")
check("S6 two competing explanations with sources", all(x in study.pack(note) for x in ("温度", "光照", "实验二")))
modes.start("holiday", "2027-01-06")
check("S7 holiday defers ordinary company work", gate.offer("company", "routine", "整理", kind="note", bot="assistant") == "held")
modes.end()
for i in range(10):
    world = ("company", "study", "life")[i % 3]
    order = run(f"work new --title 测试{i} --goal 可交付 --accept 可复现", world)["id"]
    def step(cmd, args=""):
        return run(f"work {cmd} {order} {args}", world)
    start = "--executor codex --reviewer agy"
    handoff = "--commit abc --done 测试 --todo 审查 --next 核对 --external 已发申请"
    assert refuses(f"work start {order} {start}", world)
    step("clarify", "--confirmed-by neal --quote 好")
    step("start", start)
    step("handoff", handoff)
    step("submit")
    step("handoff", handoff)
    if i % 2 == 0:
        assert step("review", "--by agy --verdict fail --reason 缺页")["status"] == "rework"
        step("submit")
        step("handoff", handoff)
    step("review", "--by agy --verdict pass --reason 满足")
    assert refuses(f"work deliver {order}", world)
    step("deliver", "--confirmed-by neal --quote 按这版交付")
    assert refuses(f"work verify {order}", world)
    step("evidence", "--line 1 --source 报告")
    step("verify")
    check(f"S8 order {i+1} accepted, reviewed, verified and closed", step("close")["status"] == "closed")
a = job.take("life", "对票", "逐张对票", "bg", "20m", "核对金额")
b = job.take("company", "修页面", "修页面", "ds")
check("S9 two jobs, one clear acknowledgement", job.receipt().count("**") == 4 and not job.receipt())
job.amend("修页面", "先修手机端")
job.told("修页面")
job.back("修页面", "已验证")
job.end("修页面", "done", "对照两张截图")
check("S9 only one job remains", [j["id"] for j in job.listing()[0]] == [a["id"]])
directory = Path(a["dir"])
first = directory / "agy"
second = directory / "codex"
first.write_text("#!/bin/sh\necho 部分结果 > RESULT.md\necho 'Individual quota reached. Resets in 3 hours.'\nsleep 30\n")
second.write_text("#!/bin/sh\ncat PREVIOUS.md BRIEF.md CHANGES.md > RESULT.md\n")
for f in (first, second):
    f.chmod(0o700)
def select(out, prompt, excluded):
    return [str(second if "agy" in excluded else first)]
job.amend("对票", "加上车票")
with patch.object(job, "agent", side_effect=select) as launch:
    job.work(a["id"], 0.03)
check("S10 a waiting process is stopped before a different provider continues in place", launch.call_count == 2
      and job.get(a["id"])["status"] == "checking" and "部分结果" in (directory / "RESULT.md").read_text()
      and "加上车票" in (directory / "RESULT.md").read_text())
job.end("对票", "done", "核对文件")
check("S10 no orphan jobs", not job.listing()[0])
version.propose("rule", "额度中断后逐路验收", "避免误报")
check("change needs evaluation and explicit approval", "还没评测" in version.friday())
from partnerlib import roster  # noqa: E402
folders = [b["folder"] for b in roster.bots()]      # every bot on config/bots.json, also one added later
for folder in folders:
    (root / folder).mkdir()
    (root / folder / "SOUL.md").write_text("## Never\n")
def rules(*args):
    return subprocess.run([bin_dir / "partner-rules", *args], text=True, capture_output=True)
check("help does not modify assistants", rules("apply", "--help").returncode != 0
      and (root / "assistant/SOUL.md").read_text() == "## Never\n")
check("generate for every bot on the list, no drift on second pass", rules("apply").stdout.count("wrote") == len(folders) >= 8
      and not rules("apply").stdout and not rules("check").returncode)
check("every owner has recovery guidance", all("10 分钟恢复" in f.read_text() for f in root.glob("*/SOUL.md")))
check("AIInfra gets the company rules under its own key", "`--world company`" in (root / "aiinfra/SOUL.md").read_text()
      and "`--as aiinfra`" in (root / "aiinfra/SOUL.md").read_text())
(root / "assistant/SOUL.md").unlink()
check("a missing assistant cannot be reported as synchronized", rules("check").returncode != 0)
sys.exit(bool(bad))
