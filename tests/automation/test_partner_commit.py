#!/usr/bin/python3
"""Two directions of debt, daily scans and measured waits for a delegation draft."""
from partner_work_test import advance, check, commit, decide, finish, refuses, run, state

new = "commit new --what 整理提纲 --owner neal --to 对方 --turn neal --review-on 2027-01-05"
other = "commit new --what 交图 --owner 对方 --to neal --turn other --review-on 2027-01-05"
check("require review date, owner and valid turn", refuses(new.split(" --review-on")[0])
      and refuses(new.replace("owner neal", "owner ''")) and refuses(new.replace("turn neal", "turn any")))
a = run(new + " --last-decide '2027-01-06 10:30' --cost 错过排期")
b = run(other)
c = run(new.replace("turn neal", "turn other"))
check("both directions and optional cost", a["owner"] == b["to"] == "neal" and b["owner"] == a["to"]
      and a["due"] == a["last_decide"] > a["review_on"] and a["cost"] == "错过排期")
check("mine excludes others, due inclusive and scoped", commit.mine("company") == [a]
      and not commit.due("company", a["review_on"] - 1) and len(commit.due("company", a["review_on"])) == 3
      and not commit.due("study", a["review_on"]))
items = {item["id"]: item for item in run("commit scan")}
check("mine in brief, incoming draft only, no premature reminder", items[a["id"]]["mine"]
      and "reminder" not in items[a["id"]] and "交图" in items[b["id"]]["draft"] and c["id"] not in items)
check("once daily", not run("commit scan"))
advance(24)
turn = f"commit turn {c['id']} --turn neal"
check("cannot turn in another world", refuses(turn, "study"))
check("turn changes and refuses no-op", run(turn)["turn"] == "neal" and refuses(turn))
items = {item["id"]: item for item in run("commit scan")}
check("next day, review overdue only if no change", items[a["id"]]["reminder"] == items[b["id"]]["reminder"] == "去看一眼"
      and "reminder" not in items[c["id"]])
advance(24)
out = run("commit scan", plain=True)
check("plain scan labels unsent draft", "轮到你" in out and "去看一眼" in out and "草稿（未发送）" in out)
done = f"commit done {a['id']}"
check("completion requires evidence", refuses(done) and refuses(done + " --evidence '  '"))
check("complete only once", run(done + " --evidence 报告")["status"] == "done" and refuses(done + " --evidence 其他"))
cancel = f"commit cancel {b['id']}"
oid = decide.record("company", "范围", "撤掉", "是", ["是"])
check("cancel needs actual choice", refuses(cancel) and refuses(cancel + f" --decision {oid}")
      and refuses(cancel + f" --decision {a['id']}"))
decide.choose(oid, "是")
check("cancel with decision, cannot turn again", run(cancel + f" --decision {oid}")["status"] == "cancelled"
      and refuses(f"commit turn {b['id']} --turn neal"))
run(turn.replace("neal", "other") + " --review-on 2027-02-01")
advance(24)
check("closed and rescheduled absent", not commit.mine("company") and not commit.due("company", state.now())
      and not run("commit scan"))
late = run(other.replace("turn other", "turn neal"), "life")
check("no-op reschedule cannot suppress overdue reminder",
      refuses(f"commit turn {late['id']} --turn neal --review-on 2027-01-05", "life"))
item, = run("commit scan", "life")
check("late entry still overdue and incoming debt can need my follow-up",
      item["mine"] and item["reminder"] == "去看一眼" and "交图" in item["draft"])

# Old history, repeated turns on one item, and a wait still in progress.
task = run(new + " --kind 校对", "study")["id"]
switch = f"commit turn {task} --turn "
advance(72)
run(switch + "other", "study")
advance(29 * 24)
absence = "commit absence --to 代理人"
for hours in (12, 11):
    run(switch + "neal", "study")
    advance(hours)
    run(switch + "other", "study")
run(new + " --kind 其他", "study")
advance(2)
check("two waits, old and unrelated waits excluded", not run(absence, "study"))
run(switch + "neal", "study")
advance(0.5)
check("three waits under 24 hours excluded", not run(absence, "study"))
advance(0.5)
before = commit.mine("study")
draft, = run(absence, "study")
check("exactly three waits and 24h including current",
      draft["waits"] == 3 and draft["hours"] == 24 and draft["kind"] == "校对")
check("draft names delegate, duration and revocation without changing turn",
      draft["to"] == "代理人" and draft["trial_days"] > 0 and "收回" in draft["revoke"]
      and before == commit.mine("study") and refuses("commit absence --to neal", "study"))
check("draft is scoped, never applied", "授权草稿" in run("commit absence", "study", plain=True)
      and not run(absence, "life"))
advance(28 * 24)
check("one long ongoing wait is not three", not run(absence, "study"))
picked = commit.new("life", "记要点", owner="neal", to="同伴", review_on="2027-05-01",
                    turn="neal", source="会议「复查」")
check("picked meeting item keeps its source", picked in commit.mine("life") and picked["source"] == "会议「复查」"
      and refuses(new.replace("2027-01-05", "无日期")))
finish()
