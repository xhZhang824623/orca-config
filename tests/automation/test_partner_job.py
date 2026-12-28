#!/usr/bin/python3
"""The chief of staff never confuses Neal: two requests at once, an addition halfway, a change of mind, 「停掉那个」,
one report per job, nothing lost. Real background worker loop with a stub agent; temp state, fake outside world."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
tmp = Path(tempfile.mkdtemp(prefix="partner-job-"))
stub = tmp / "agent"
stub.write_text("""#!/bin/sh
# waits until the file "go" exists, then writes what it was told into the result
n=0; while [ ! -f go ] && [ $n -lt 200 ]; do sleep 0.05; n=$((n+1)); done
[ -f broken ] || { echo '做好了'; cat BRIEF.md CHANGES.md; } > "$1"
""")
stub.chmod(0o755)
os.environ.update(PARTNER_STATE=str(tmp / "state"), PARTNER_NOW="2027-01-11 10:00", PARTNER_FAKE=str(tmp / "fake.jsonl"),
                  PARTNER_JOBS=str(tmp / "jobs"), PARTNER_JOB_AGENT=str(stub), TZ="Asia/Shanghai")
time.tzset()
from partnerlib import job, state  # noqa: E402

bad = 0


def check(name, ok, got=""):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  got: {got!r}"[:500]))


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
    except state.Refused as e:
        return str(e)
    return ""


def at(s):
    os.environ["PARTNER_NOW"] = s


def fakes(kind):
    p = tmp / "fake.jsonl"
    return [r for r in map(json.loads, p.read_text().splitlines()) if r["kind"] == kind] if p.exists() else []


def cli(*a):
    r = subprocess.run([str(ROOT / "bin/partner"), "job", *a], capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def start(j):
    t = threading.Thread(target=job.work, args=(j["id"], 0.05))
    t.start()
    time.sleep(0.4)
    return t


# --- two requests in one message
inv = job.take("life", "发票", "帮我整理发票，再看下视频 bug", "bg", "10m", "整理 12 月发票，列成表")
at("2027-01-11 10:01")
bug = job.take("company", "视频 bug", "帮我整理发票，再看下视频 bug", "ds")
got = job.receipt()
check("one receipt names both jobs, who does each and how long", got ==
      "收到 2 件：\n1. **发票**：后台在办，约 10 分钟\n2. **视频 bug**：交给 DigitalSurgery", got)
check("the receipt is said once", job.receipt() == "")
check("a second open job can't take the same name", "已经有一件" in refused(job.take, "life", "发票", "再来", "ds"))
check("the main chat refuses long work for itself", "2 分钟" in refused(job.take, "life", "查航班", "查下", "me", "20m"))
check("a background job needs a real brief", "--brief" in refused(job.take, "life", "查航班", "查下", "bg", "20m"))
check("each job is stored in its own world", [j["world"] for j in job.everything()] == ["life", "company"])

# --- an addition halfway, worked in by the running worker
t = start(inv)
check("「补充」 with two open jobs and no name: ask, never guess", "分不清" in refused(job.amend, None, "加上打车的"))
job.amend("发票", "打车的也算上")
(Path(inv["dir"]) / "go").touch()
t.join(20)
text = (Path(inv["dir"]) / "RESULT.md").read_text()
check("the result covers the addition", "打车的也算上" in text, text)
check("the assistant is woken once for it", len(fakes("wake")) == 1, fakes("wake"))
check("the addition is confirmed in one line", job.receipt() == "**发票**：加上「打车的也算上」")

# --- reported once, after checking
check("no report without checking", "核对" in refused(job.end, "发票", "done", ""))
job.end("发票", "done", "逐张对过金额")
again = refused(job.end, "发票", "done", "x")
check("the same result is never reported twice", "不再报第二次" in again, again)

# --- a change of mind restarts the worker at once
fl = job.take("life", "查航班", "查下去东京的航班", "bg", "20m", "查 1 月 20 日去东京的航班")
t = start(fl)
job.amend("查航班", "不去东京了，改大阪", change=True)
time.sleep(0.6)
(Path(fl["dir"]) / "go").touch()
t.join(20)
check("a change of mind reaches the result", "改大阪" in (Path(fl["dir"]) / "RESULT.md").read_text())
check("an addition after it finished starts the worker again", (job.amend("查航班", "要直飞"), len(fakes("worker")))[1] == 5, fakes("worker"))
t = start(fl)
t.join(20)
job.end("查航班", "done", "和官网对过")

# --- an addition to a job someone else does
job.amend("视频 bug", "先看安卓的")
check("done is refused while the addition was not passed on", "先看安卓的" in refused(job.end, "视频 bug", "done", "看过"))
job.told("视频 bug")
job.back("视频 bug", "修好了，MR 已建")
check("a result that came back says it is being checked", "我在核对" in job.line(job.pick("视频 bug")))

# --- 「停掉那个」
rep = job.take("study", "读论文", "把这篇读了", "bg", "30m", "读论文写三点")
t = start(rep)
why = refused(job.stop, None, "停掉那个")
check("「停掉那个」 with two open: names both, asks", "视频 bug" in why and "读论文" in why, why)
job.end("视频 bug", "done", "在测试环境点过")
job.stop(None, "停掉那个")
t.join(20)
check("with one open it stops that one, and the worker is gone", job.get(rep["id"])["status"] == "stopped" and not (Path(rep["dir"]) / "RESULT.md").exists())
check("a stopped job is never reported as done", "停了" in refused(job.end, "读论文", "done", "x"))
ds = job.take("company", "导出报表", "导出上周报表", "ds")
job.stop("导出报表", "不用了")
check("stopping someone else's job: result arriving late is refused", "让停" in refused(job.back, "导出报表", "做完了"))
check("and it can't be ended as done", "让停" in refused(job.end, "导出报表", "done", "x"))
job.told("导出报表")

# --- nothing disappears
job.take("company", "慢接口", "看下慢接口", "tele", "30m")
job.receipt()
broken = job.take("life", "整理照片", "整理下照片", "bg", "10m", "按月份归类")
(Path(broken["dir"]) / "broken").touch()
(Path(broken["dir"]) / "go").touch()
n = len(fakes("wake"))
start(broken).join(20)
check("a failed worker is tried twice, then says so", len(fakes("wake")) == n + 1 and "没做成" in fakes("wake")[-1]["text"], fakes("wake")[-1:])
check("not done needs a reason", "原因" in refused(job.end, "整理照片", "notdone", None))
n = len(fakes("wake"))
at("2027-01-11 10:20")
check("only the unread failure is due so far", [j["title"] for j, _ in job.check()] == ["整理照片"])
at("2027-01-11 10:50")
check("a job past its estimate wakes the assistant", [j["title"] for j, _ in job.check()] == ["慢接口"])
at("2027-01-11 11:30")
check("once, not every five minutes", not job.check() and len(fakes("wake")) == n + 2)
at("2027-01-12 03:00")
job.set_eta("慢接口", "10m")
at("2027-01-12 04:00")
check("never at night", not job.check())
at("2027-01-12 09:30")
code, out = cli("wait", "慢接口", "--for", "选 A 还是 B")
code, out = cli("list")
check("「在忙什么」: waiting for Neal comes first", code == 0 and out.splitlines()[0] == "**慢接口**：等你：选 A 还是 B", out)
code, out = cli("end", "慢接口", "--as", "notdone", "--text", "对方没给权限，明天再催")
check("the report line starts with the job's name", code == 0 and "开头写「**慢接口**：没做完」" in out, out)
code, out = cli("end", "慢接口", "--as", "done", "--checked", "x")
check("a refusal exits 3 with a plain reason", code == 3 and out.startswith("不行："), out)

# --- the behaviour cases are run with the rules the assistant really gets
shown = (ROOT / "tests/behaviour/rules/chief.md").read_text().split("\n\n", 1)[1].strip()
rules = (ROOT / "templates/partner-rules.md").read_text() + json.loads((ROOT / "templates/partner-rules-extra.json").read_text())["assistant"]
gone = [ln for ln in shown.splitlines() if ln and not ln.startswith("<!--") and ln not in rules]
check("the test's rule text is the real rule text", not gone, gone)

print("all good" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
