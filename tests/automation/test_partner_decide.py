#!/usr/bin/python3
"""Recommendations, choices and the four levels of trust."""
from partner_work_test import advance, check, decide, finish, refuses, run, state

world = "company"
record = "decide record --kind 排版 --what 用哪版 --recommended 甲 --option 甲 --option 乙"
propose = "decide propose --kind 排版"
approve = "decide promote --kind 排版 --approved-by neal --quote 同意"
level = "decide level --kind 排版"


def agree(kind="排版", world=world, choice="甲"):
    oid = decide.record(world, kind, "用哪版", "甲", ["甲", "乙"])
    decide.choose(oid, choice)
    return oid


def streak(kind="排版", world=world):
    for _ in range(7):
        agree(kind, world)
    advance(28 * 24)
    return agree(kind, world)


check("level 1 asks", run(level) == {"level": 1, "policy": "请你选"})
check("recommendation required and among options",
      refuses(record.replace("recommended 甲", "recommended ''")) and refuses(record.replace("recommended 甲", "recommended 丙")))
with state.Store(world) as s:
    missing = s.add("decision", "缺推荐", "recorded")
try:
    decide.choose(missing["id"], "甲")
except state.Refused:
    check("choose API refuses missing recommendation", True)
else:
    check("choose API refuses missing recommendation", False)
oid = run(record)["id"]
pick = f"decide choose {oid} --choice 甲"
check("no premature outcome, invalid choice, cross-world or AI choice",
      refuses(f"decide outcome {oid} bad") and refuses(pick.replace("甲", "丙")) and refuses(pick, "life")
      and refuses(pick + " --by ai"))
advance(1)
run(pick)
with state.Store(world) as s:
    first, second = s.history(oid)
    check("recommendation recorded before choice", first["object"]["recommended"] == "甲"
          and "choice" not in first["object"] and second["object"]["choice"] == "甲" and first["at"] < second["at"])
check("no second choice", refuses(pick))
check("good outcome recorded once", run(f"decide outcome {oid} ok")["outcome"] == "ok"
      and refuses(f"decide outcome {oid} bad"))

for _ in range(6):
    agree()
advance(28 * 24)
check("seven is too few", refuses(propose))
agree(choice="乙")
for _ in range(7):
    agree()
check("a mismatch breaks continuity", refuses(propose))
advance(28 * 24 - 1)
agree()
check("eight over under 28 days is too short", refuses(propose))
advance(1)
agree()
check("approval needs a prior proposal", refuses(approve))
check("proposal alone never promotes", run(propose)["proposed"] == 2 and decide.level(world, "排版") == 1)
check("only explicit personal approval", refuses(approve.replace("neal", "ai")) and refuses(approve.replace("同意", "''")))
run(approve)
check("level 2 confirms, no reuse of a streak", run(level)["level"] == 2 and "确认" in run(level, plain=True)
      and refuses(approve) and refuses(propose))
check("world and kind independent", decide.level("study", "排版") == decide.level(world, "归档") == 1)
oid = run(record)["id"]
check("no AI choice at level 2", refuses(f"decide choose {oid} --choice 甲 --by ai"))
for target, policy in ((3, "当天"), (4, "周报")):
    streak()
    run(propose)
    check(f"one step to level {target}", run(approve)["level"] == target and policy in run(level, plain=True))
    new = run(record)["id"]
    auto = run(f"decide choose {new} --choice 甲 --by ai")
    check(f"level {target} AI choice carries reporting policy", auto["by"] == "ai" and policy in auto["policy"])
    period, other = ("day", "week") if target == 3 else ("week", "day")
    report = f"decide report {period}"
    check(f"only in {period} report", run(report) == [auto] and "选了甲" in run(report, plain=True)
          and not run(f"decide report {other}") and not run(report, "study"))
    advance(24 if target == 3 else 7 * 24)
    check(f"{period} report rolls over", not run(report))
check("ceiling and no retroactive AI authority", refuses(propose) and refuses(approve)
      and refuses(f"decide choose {oid} --choice 甲 --by ai"))
run(f"decide outcome {new} bad")
check("one bad outcome drops exactly one level", decide.level(world, "排版") == 3 and refuses(f"decide outcome {new} bad"))
bad = streak()
run(propose)
run(f"decide outcome {bad} bad")
check("bad outcome invalidates proposal and samples", decide.level(world, "排版") == 2
      and refuses(approve) and refuses(propose))

for kind, w in (("归档", world), ("排版", "study")):
    streak(kind, w)
    run(propose.replace("排版", kind), w)
    run(approve.replace("排版", kind), w)
streak()
run(propose)
run("decide --env-change company", world=None)
check("environment change affects all and only local kinds, invalidates proposals",
      decide.level(world, "归档") == decide.level(world, "排版") == 1 and decide.level("study", "排版") == 2
      and refuses(approve) and refuses(propose))
run("decide level --env-change company", world=None)
check("environment floor", decide.level(world, "排版") == 1)
for kind in ("publish_prod", "promise_outside", "pay", "sign", "send_as_neal", "delete"):
    streak(kind)
    oid = run(record.replace("排版", kind))["id"]
    check(f"{kind} permanently locked", refuses(propose.replace("排版", kind)) and refuses(approve.replace("排版", kind))
          and refuses(f"decide choose {oid} --choice 甲 --by ai") and decide.level(world, kind) == 1)
finish()
