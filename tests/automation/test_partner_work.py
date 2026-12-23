#!/usr/bin/python3
"""End-to-end orders, change propagation, crash safety and concurrent edits."""
import os

from partner_work_test import advance, check, decide, finish, refuses, run, state, work

new = "work new --title 做样例 --goal 交付样例 --accept 可复现 --accept 有说明 --group 示例 --due '2027-01-10 16:00'"
confirm = "--confirmed-by neal --quote 好"
start = "--executor codex --reviewer agy"
handoff = "--commit abc --done 已测试 --todo 补说明 --next 交审 --external 已发申请"
review = "--by agy --verdict pass --reason 满足"
fail = "--by agy --verdict fail --reason 缺页"
pause = "--keep 现场 --review-on 2027-01-05"


def edit(cmd, args="", plain=False):
    return run(f"work {cmd} {oid} {args}", plain=plain)


def blocked(cmd, args=""):
    return refuses(f"work {cmd} {oid} {args}")


def prepare():
    edit("clarify", confirm)
    edit("start", start)
    edit("handoff", handoff)
    edit("submit")
    edit("handoff", handoff)


def prove():
    for n in (1, 2):
        edit("evidence", f"--line {n} --source 报告")


check("no samples has no false zeros", "没有样本" in run("work stats", plain=True)
      and "0" not in run("work stats", plain=True) and run("work stats")["first_pass_rate"] is None)
check("requires goal and acceptance", refuses("work new --title 工单 --goal 目标")
      and refuses("work new --title 工单 --accept 标准") and refuses(new.replace("可复现", "''")))
order = run(new)
oid = order["id"]
with state.Store("company") as s:
    goal = s.get(order["goal_id"])
    check("draft linked to goal, deadline and group", goal["title"] == order["goal"] and order["status"] == "draft"
          and goal["due"] == order["due"] > state.now() and order["group"] == "示例" and len(order["acceptance"]) == 2)
check("draft awaits confirmation in its world only",
      work.turn_items("company") == [dict(id=oid, title="做样例", why="请确认验收标准", world="company")]
      and not work.turn_items("life") and refuses(f"work show {oid}", "life"))
check("no skipping confirmation", blocked("start", start) and blocked("deliver") and blocked("close")
      and blocked("clarify", "--confirmed-by neal") and blocked("clarify", confirm.replace("neal", "ai"))
      and blocked("clarify", confirm.replace("好", "''")))
check("confirmation recorded", edit("clarify", confirm)["quote"] == "好" and not work.turn_items("company"))
check("executor required, known vendors only", blocked("start", start.replace("codex", "unknown"))
      and blocked("start", "--reviewer agy"))
check("running", edit("start", start)["status"] == "running" and blocked("start", start))
check("leaving running needs complete handoff", blocked("submit") and blocked("cancel") and blocked("pause", pause)
      and blocked("handoff", handoff.split(" --external")[0]))
check("pause needs keep and review date", blocked("pause", "--keep 文件") and blocked("pause", "--review-on 2027-01-05"))
edit("handoff", handoff)
check("pause while running", edit("pause", pause)["status"] == "paused" and not work.turn_items("company")
      and blocked("submit") and blocked("pause", pause))
advance(24)
check("pause review on due date", "复查" in work.turn_items("company")[0]["why"])
out = edit("resume", plain=True)
check("resume leads with external actions, restores running", "不要重复" in out.splitlines()[0]
      and "已发申请" in out.splitlines()[0] and all(v in out for v in ("abc", "已测试", "补说明", "交审"))
      and edit("show")["status"] == "running" and blocked("resume") and blocked("submit"))
edit("handoff", handoff)
check("submit for review", edit("submit")["status"] == "review")
check("review needs fresh handoff", blocked("review", review) and blocked("cancel") and blocked("pause", pause))
edit("handoff", handoff)
check("only the named reviewer or the executor, with reason", blocked("review", review.replace("agy", "claude")) and blocked("review", review.split(" --reason")[0])
      and blocked("review", review.replace("pass", "other")))
check("first pass to decision", edit("review", review)["status"] == "decide"
      and "拍板" in work.turn_items("company")[0]["why"] and blocked("verify"))
check("delivery needs the owner decision", blocked("deliver") and blocked("deliver", "--confirmed-by bot --quote 好"))
check("delivery before verification", edit("deliver", confirm)["status"] == "delivered" and blocked("verify") and blocked("close"))
check("valid source and line required", blocked("evidence", "--line 1 --source ''")
      and blocked("evidence", "--line 0 --source 来源") and blocked("evidence", "--line 3 --source 来源"))
edit("evidence", "--line 1 --source 实测 --input-rev 1")
check("one line short", blocked("verify"))
edit("evidence", "--line 2 --source 旧版 --valid-until '2027-01-05 10:00'")
advance(1)
check("expiry boundary and wrong input revision", blocked("verify") and blocked("evidence", "--line 2 --source 资料 --input-rev 2"))
check("show distinguishes valid from expired sources", [e["valid"] for e in edit("show")["evidence"]] == [True, False]
      and "失效证据：旧版" in edit("show", plain=True))
edit("evidence", "--line 2 --source 新版 --valid-until 2027-01-06")
check("verified then closed", edit("verify")["status"] == "verified" and edit("close")["status"] == "closed")
check("closed is final", blocked("cancel") and blocked("pause", pause) and blocked("handoff", handoff)
      and blocked("extra-call", "--reason 测试"))
with state.Store("company") as s:
    check("goal closed, no extra intervention on normal path", s.get(goal["id"])["status"] == "closed"
          and not s.history(action="extra_call"))

oid = run(new)["id"]
prepare()
edit("extra-call", "--reason 补背景")
edit("evidence", "--line 1 --source 旧报告")
advance(2)
for count in (1, 2):
    obj = edit("review", fail)
    check(f"failure {count} goes to rework", obj["status"] == "rework" and obj["rework"] == count
          and blocked("review", fail) and blocked("deliver"))
    edit("submit")
    edit("handoff", handoff)
obj = edit("review", fail)
check("third failure escalates", obj["why"] == "返工超过 2 次" and obj["status"] == "decide"
      and obj["rework"] == 2 and blocked("submit"))
check("failed review cannot be delivered with owner approval", blocked("deliver", confirm))
check("owner can ask for another review after escalation", edit("rework", confirm)["status"] == "rework")
edit("submit")
edit("handoff", handoff)
edit("review", review)
edit("deliver", confirm)
edit("evidence", "--line 2 --source 报告")
check("pre-rework evidence no longer counts", obj["input_rev"] == 3 and blocked("verify"))
with state.Store("company") as s:
    check("escalation plus manual call logged", [e["reason"] for e in s.history(action="extra_call")]
          == ["补背景", "返工超过 2 次"])
stats = run("work stats")
check("lead to decision, pass rate, reasons, intervention count",
      stats == dict(samples=2, lead_seconds=13*3600, first_pass_rate=0.5, rework_reasons={"缺页": 2}, extra_calls=2))
check("period boundaries", run("work stats --since '2027-01-05 10:00'")["lead_seconds"] == 7200
      and run("work stats --until '2027-01-05 09:00'")["extra_calls"] == 0
      and refuses("work stats --since 2028-01-01 --until 2027-01-01"))
out = run("work stats", plain=True)
check("plain stats", all(v in out for v in ("13.0 小时", "50%", "缺页", "额外介入 2 次")))
edit("cancel")
check("cannot change cancelled order", blocked("verify") and blocked("resume"))

oid = run(new)["id"]
edit("pause", pause)
check("leaving paused draft needs handoff", blocked("cancel") and blocked("resume"))
edit("handoff", handoff)
check("cancel paused order", edit("cancel")["status"] == "cancelled")


def decision(world="company"):
    d = decide.record(world, "范围", "选范围", "小", ["小"])
    decide.choose(d, "小")
    return d


old, replacement = decision(), decision()
cite = f" --decision {old}"
oid = run(new + cite)["id"]
prepare()
edit("review", review)
edit("deliver", confirm)
prove()
edit("verify")
commitment = "commit new --what 交样例 --owner neal --to 对方 --turn other --review-on 2027-01-10" + cite
waiting = run(commitment)["id"]
done = run(commitment)["id"]
run(f"commit done {done} --evidence 回执")
cancelled = run(new + cite)["id"]
run(f"work cancel {cancelled}")
unrelated = run(new)["id"]
replace = f"work supersede --old {old} --new "
check("only distinct chosen decisions in same world", all(refuses(replace + invalid)
      for invalid in (old, oid, decision("study"), decide.record("company", "范围", "范围", "小", ["小"]))))
affected = run(replace + replacement)
check("lists and flags only open citations", {o["id"] for o in affected} == {oid, waiting}
      and all(o["needs_recheck"] and o["cites"] == [replacement] for o in affected))
with state.Store("company") as s:
    check("replacement links and unaffected items", s.get(old)["superseded_by"] == replacement
          and s.get(replacement)["replaces"] == [old]
          and all(not s.get(i).get("needs_recheck") for i in (done, cancelled, unrelated)))
check("no obsolete citations or duplicate replacement", refuses(new + cite) and refuses(commitment)
      and refuses(replace + replacement))
check("verified order must be checked against new inputs", blocked("close") and blocked("verify")
      and edit("show")["input_rev"] == 2 and any(x["id"] == oid and "复核" in x["why"] for x in work.turn_items("company")))
prove()
check("new evidence cannot replace new review", blocked("verify") and blocked("deliver", confirm))
edit("handoff", handoff)
edit("review", review)
edit("deliver", confirm)
check("fresh evidence permits verification", not edit("verify").get("needs_recheck"))

# Walk every branch from a real draft, including the return from rework.
path = [("draft", []), ("clarified", [("clarify", confirm)]), ("running", [("start", start)]),
        ("review", [("handoff", handoff), ("submit", "")]),
        ("rework", [("handoff", handoff), ("review", fail)]),
        ("decide", [("submit", ""), ("handoff", handoff), ("review", review)]),
        ("delivered", [("deliver", confirm)]),
        ("verified", [("evidence", "--line 1 --source 文档"), ("evidence", "--line 2 --source 报告"), ("verify", "")])]
for index, (status, _) in enumerate(path):
    oid = run(new)["id"]
    for _, steps in path[:index+1]:
        for cmd, args in steps:
            edit(cmd, args)
    edit("handoff", handoff)
    paused = edit("pause", pause)
    resumed = edit("resume")
    if status in ("running", "review"):
        edit("handoff", handoff)
    check(f"pause, resume, cancel from {status}", paused["status"] == "paused" and paused["keep"] == "现场"
          and resumed["status"] == status and edit("cancel")["status"] == "cancelled")

# Since 2026-12-23 no default cross-family review: the executor checks its own work, and another family
# reviews only when Neal asked for it (clarify --require-cross).
# High risk: ask Neal whether he wants a two-family review, record his words; never decide alone.
oid = run(new)["id"]
check("high risk without asking Neal is refused", blocked("clarify", confirm + " --risk high")
      and blocked("clarify", confirm + " --risk high --no-cross")
      and blocked("clarify", confirm + " --risk high --require-cross")
      and blocked("clarify", confirm + " --risk high --no-cross --require-cross --cross-quote 都行")
      and blocked("clarify", confirm + " --risk high --no-cross --cross-quote ''")
      and edit("show")["status"] == "draft")
check("low and medium need no asking and take no answer", blocked("clarify", confirm + " --risk medium --no-cross --cross-quote 不用")
      and blocked("clarify", confirm + " --risk low --cross-quote 不用"))
o = edit("clarify", confirm + " --risk high --no-cross --cross-quote 不用两家，你们自己测好就行")
check("Neal said no: his words are kept and the order runs by default", o["status"] == "clarified"
      and not o["require_cross"] and o["cross_answer"]["want"] is False
      and o["cross_answer"]["quote"] == "不用两家，你们自己测好就行")
o = edit("start", "--executor claude")
check("default start names no other family, the executor checks", o["executor"] == o["reviewer"] == "claude")
edit("handoff", handoff)
edit("submit")
edit("handoff", handoff)
check("no same-model review without Neal's request", blocked("blind", "--owner ds --author-task author"))
check("another vendor cannot sign the executor's own check", blocked("review", "--by codex --verdict pass --reason 满足"))
o = edit("review", "--by claude --verdict pass --reason 自测和全量测试通过")
check("own check reaches Neal's decision, high risk included", o["status"] == "decide" and o["reviewed_by"] == "claude")
check("delivery still needs Neal's own words", blocked("deliver") and blocked("deliver", "--confirmed-by bot --quote 好"))
edit("deliver", confirm)
check("acceptance evidence still required", blocked("verify"))
prove()
check("own check verifies and closes", edit("verify")["status"] == "verified" and edit("close")["status"] == "closed")

oid = run(new)["id"]
prepare()
check("older order with another family named: the executor's own check also counts",
      edit("review", "--by codex --verdict fail --reason 自查发现缺页")["status"] == "rework")
edit("submit")
edit("handoff", handoff)
edit("review", "--by codex --verdict pass --reason 补齐")
edit("deliver", confirm)
prove()
check("older order delivers and verifies after the own check", edit("verify")["status"] == "verified")

oid = run(new)["id"]
edit("clarify", confirm + " --require-cross")
check("Neal's request needs a different named reviewer", blocked("start", "--executor claude")
      and blocked("start", "--executor claude --reviewer claude"))
edit("start", "--executor claude --reviewer codex")
edit("handoff", handoff)
edit("submit")
edit("handoff", handoff)
check("on Neal's request the executor cannot sign", blocked("review", "--by claude --verdict pass --reason 自查"))
check("on Neal's request a bare flag is no formal review", blocked("review", "--by codex --verdict pass --reason 满足"))
check("on Neal's request no delivery before the formal review", blocked("deliver", confirm))
edit("cancel")

oid = run(new)["id"]
o = edit("clarify", confirm + " --risk high --require-cross --cross-quote 这个要两家审")
check("Neal said yes: two families are required", o["require_cross"] and o["cross_answer"]["want"]
      and blocked("start", "--executor claude") and blocked("start", "--executor claude --reviewer claude"))
edit("start", "--executor claude --reviewer codex")
edit("handoff", handoff)
edit("submit")
edit("handoff", handoff)
check("Neal's yes on high risk: no own check, a bare flag is no review, no delivery",
      blocked("review", "--by claude --verdict pass --reason 自查")
      and blocked("review", "--by codex --verdict pass --reason 满足")
      and blocked("review", "--by codex --verdict pass --reason 满足 --task t1 --owner ds --author-task a1")
      and blocked("deliver", confirm))
edit("cancel")

for level in ("low", "medium"):
    oid = run(new)["id"]
    edit("clarify", f"{confirm} --risk {level}")
    check(f"{level} risk starts without asking", edit("start", "--executor claude")["status"] == "running"
          and "cross_answer" not in edit("show"))
    edit("handoff", handoff)
    edit("cancel")

# An older high-risk order confirmed before the asking rule: it may record Neal's answer at start, never skip it.
oid = run(new)["id"]
edit("clarify", confirm)
with state.Store("company") as s:
    s.update(s.get(oid), "legacy", risk="high", require_cross=False)
check("older confirmed high-risk order: start asks first", blocked("start", "--executor claude")
      and blocked("start", "--executor claude --no-cross"))
o = edit("start", "--executor claude --no-cross --cross-quote 不用")
check("older confirmed high-risk order: answer recorded at start", o["status"] == "running"
      and o["cross_answer"]["quote"] == "不用" and o["reviewer"] == "claude")
edit("handoff", handoff)
edit("cancel")
oid = run(new)["id"]
edit("clarify", confirm)
check("low risk cannot record a two-family answer at start", blocked("start", "--executor claude --no-cross --cross-quote 不用"))
edit("start", "--executor claude")
with state.Store("company") as s:
    s.update(s.get(oid), "legacy", risk="high", require_cross=False)
edit("handoff", handoff)
edit("submit")
edit("handoff", handoff)
o = edit("review", "--by claude --verdict pass --reason 自查")
check("older started high-risk order is not asked again and finishes", o["status"] == "decide")
edit("deliver", confirm)
prove()
check("older started high-risk order verifies", edit("verify")["status"] == "verified")

# Kill a worker immediately after writing its handoff. A new process must see the
# previous state and be able to continue from that durable handoff.
oid = run(new)["id"]
edit("clarify", confirm)
edit("start", start)
pid = os.fork()
if pid == 0:
    edit("handoff", handoff)
    os._exit(19)
saved = os.waitpid(pid, 0)[1]
o = edit("show")
check("worker crash between handoff and submit leaves running", os.waitstatus_to_exitcode(saved) == 19
      and o["status"] == "running" and o["handoff"]["commit"] == "abc")

# Two workers use the same observed revision. Only one transition may commit.
workers = []
for _ in range(2):
    pid = os.fork()
    if pid == 0:
        try:
            edit("submit", f"--rev {o['rev']}")
        except state.Stale:
            os._exit(10)
        os._exit(0)
    workers.append(pid)
results = sorted(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) for pid in workers)
check("two writers, exactly one Stale", results == [0, 10] and edit("show")["status"] == "review"
      and edit("show")["rev"] == o["rev"] + 1)
finish()
