#!/usr/bin/python3
"""Package G: sync parsing, clash overview, after-meeting question, research pack and bridge, versions, the clock.
Made-up data only; a temp state folder, a fixed clock and a fake outside world. PASS/FAIL per line."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
tmp = Path(tempfile.mkdtemp(prefix="partner-g-"))
os.environ.update(PARTNER_STATE=str(tmp / "state"), PARTNER_NOW="2027-01-10 19:30", PARTNER_FAKE=str(tmp / "fake.jsonl"),
                  PARTNER_NOWMD=str(tmp / "NOW.md"), PARTNER_MEMORY="{}", PARTNER_NOTES=str(tmp / "notes"), PARTNER_PROGRAMME=str(tmp / "P.md"),
                  TZ="Asia/Shanghai")
time.tzset()
from partnerlib import day, meet, overview, state, study, sync, version  # noqa: E402

bad = 0


def check(name, ok, got=""):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  got: {got!r}"[:400]))


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
    except state.Refused as e:
        return str(e)
    return ""


def rows_of(world, kind):
    with state.Store(world) as s:
        return s.find(kind)


def at(s):
    os.environ["PARTNER_NOW"] = s


def ts(s):
    return time.mktime(time.strptime(s, "%Y-%m-%d %H:%M"))


def fakes(kind=None):
    p = Path(os.environ["PARTNER_FAKE"])
    rows = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    return [r for r in rows if not kind or r["kind"] == kind]


(tmp / "NOW.md").write_text("# Now\n\n## 学习\n- [01-01 · x] 交选课表：进行中。截止：2027-01-15。 〔#aaaa〕\n")
PROG = "- 2026-27 Term 2（2027-01-11 至 04-24）：CSCI1234（周三 15:30–18:15）、ENGG5678（周四 14:30–17:15）、CSCI9000。\n"

# --- sync: raw Feishu items and the timetable
raw = [{"summary": "产品周会", "start_time": {"datetime": "2027-01-14T14:00:00+08:00"}, "end_time": {"datetime": "2027-01-14T15:00:00+08:00"},
        "free_busy_status": "busy", "self_rsvp_status": "accept"},
       {"summary": "不去的会", "start_time": {"datetime": "2027-01-14T14:00:00+08:00"}, "end_time": {"datetime": "2027-01-14T15:00:00+08:00"},
        "self_rsvp_status": "decline"},
       {"summary": "公司年会", "start_time": {"date": "2027-01-16"}, "end_time": {"date": "2027-01-16"}},
       {"summary": "Department Seminar 3", "start_time": {"datetime": "2027-01-12T11:00:00+08:00"}, "end_time": {"datetime": "2027-01-12T12:00:00+08:00"}}]
ev = sync.events(raw)
check("declined meeting is not busy", len(ev) == 3, ev)
check("seminar belongs to study and is a talk", ev[2]["world"] == "study" and ev[2]["kind"] == "talk", ev[2])
check("all-day event lasts a day", ev[1]["all_day"] and ev[1]["end"] - ev[1]["start"] == 86400, ev[1])
cl = sync.classes(PROG, ts("2027-01-10 00:00"), ts("2027-02-14 00:00"))
check("classes repeat weekly inside the term only", len(cl) == 10 and cl[0]["start"] == ts("2027-01-13 15:30"), len(cl))
check("no class before the term", not sync.classes(PROG, ts("2026-12-21 00:00"), ts("2027-01-11 00:00")))
tk = sync.tasks([{"guid": "g1", "summary": "写周报 https://x.y/z", "due_at": "2027-01-12T18:00:00+08:00"},
                 {"guid": "g2", "summary": "同步过来的", "due_at": "2027-01-12T18:00:00+08:00"},
                 {"guid": "g3", "summary": "没有日期"}], {"g2"})
check("tasks: own ones skipped, no link in the title", [t["title"] for t in tk] == ["写周报"], tk)

# --- overview
sync.write("calendar.json", ev + cl)
rows = overview.clashes(28)
over = [r for r in rows if r["kind"] == "overlap"]
check("class against company meeting is one row", len(over) == 1 and "上课" in over[0]["what"] and "产品周会" in over[0]["what"], over)
check("the class stays, the meeting moves", "建议把「产品周会」改期" in over[0]["advice"], over)
check("overview card says it is private", "只发给你本人" in overview.card())
check("overview stores nothing", not any(rows_of(w, None) for w in state.WORLDS))
near = [{"key": "a", "title": "论文初稿", "at": ts("2027-01-14 18:00"), "world": "study"},
        {"key": "b", "title": "发布评审", "at": ts("2027-01-15 10:00"), "world": "company"}]
got = overview.deadline_clashes([], near)
check("deadlines of two worlds within a day are flagged once", [g["kind"] for g in got] == ["pile"], got)
full = [{"start": ts("2027-01-14 08:30"), "end": ts("2027-01-14 22:00"), "title": "x", "world": "company", "kind": "meeting"},
        {"start": ts("2027-01-15 08:30"), "end": ts("2027-01-15 18:00"), "title": "y", "world": "company", "kind": "meeting"}]
got = overview.deadline_clashes(full, [{"key": "c", "title": "交作业", "at": ts("2027-01-15 18:00"), "world": "study"}])
check("a deadline with no room before it is flagged", [g["kind"] for g in got] == ["no_room"], got)

# --- after-meeting question
at("2027-01-12 17:00")
meet.add("company", "产品周会", "给出接口清单", "neal", "测试组", "2027-01-20")
meet.add("company", "产品周会", "补充测试数据", "小王", "neal")
again = meet.add("company", "产品周会", "给出接口清单", "neal", "测试组")
check("same candidate read twice stays one", len(meet.today()) == 2, again)
at("2027-01-12 18:05")
text = meet.ask()
check("numbered candidates with their meeting", "**1.**" in text and "**2.**" in text and "产品周会" in text, text)
check("a wrong number is refused", "没有这个编号" in refused(meet.pick, "7", "记 7"))
check("picking needs Neal's words", "原话" in refused(meet.pick, "1", " "))
made = meet.pick("1", "记 1")
from partnerlib import commit  # noqa: E402
check("the picked one becomes a commitment on Neal's side", [c["title"] for c in commit.mine("company")] == ["给出接口清单"], made)
check("the other is not recorded", meet.today() == [] and len(commit.due("company", ts("2030-01-01 00:00"))) == 1)
meet.add("study", "组会", "整理对照实验", "neal", "导师")
meet.ask()
at("2027-01-13 20:00")
check("no answer in 24 h means no", meet.today() == [] and commit.mine("study") == [])

# --- research
p = study.new("遮挡下的分割")
check("empty note can't be a pack", "缺「图」" in refused(study.pack, p), refused(study.pack, p))
good = ("# 遮挡下的分割\n问题：为什么掉点\n图：fig1.png 遮挡率与精度 〔出处：exp-12〕\n解释 A：数据太少 〔出处：exp-12〕\n"
        "解释 B：标注边界不准 〔出处：exp-13〕\n会改变下周实验的问题：先重标还是先加数据？\n## 论断\n- 掉点主要来自边界 〔出处：exp-13〕\n")
p.write_text(good)
check("a full note becomes a 7-minute pack", all(x in study.pack(p) for x in ("0–1 分钟", "一张图", "A. 数据太少", "请导师定")))
p.write_text(good + "- 换模型没有用\n")
check("a claim without an experiment blocks it", "换模型没有用" in refused(study.pack, p))
b = study.propose("把长任务拆成可恢复的小段", "客户甲的导出任务在 40 分钟处中断，丢了 3 台设备的结果", "https://arxiv.org/abs/0000.00000")
check("no idea in study before approval", rows_of("study", "idea") == [])
check("the bridge needs Neal's words", "原话" in refused(study.approve, b["id"], ""))
idea = study.approve(b["id"], "可以")
check("only the method crosses", "客户甲" not in json.dumps(idea, ensure_ascii=False) and idea["method"].startswith("把长任务"), idea)
leak = study.propose("客户甲的导出任务在 40 分钟处中断，丢了 3 台设备的结果，可以分段", "客户甲的导出任务在 40 分钟处中断，丢了 3 台设备的结果", "u")
check("a method that still carries company facts is stopped", "公司的内容" in refused(study.approve, leak["id"], "可以"))
p.write_text(good)
clock = iter([0, 0, 1, 90, 90, 100])
with contextlib.redirect_stdout(io.StringIO()):
    study.drill(p, 10, ask=lambda _: next(iter([""])), clock=lambda: next(clock))
v = [Path(f["vendor"]).name for f in fakes("model")]
check("drill uses two vendors", v[:2] == ["agy", "codex"], v)

# --- the clock's cards
at("2027-01-10 19:30")       # a Sunday evening
check("Sunday card goes out", day.cards() == ["sunday"], fakes("card")[-1:])
check("…once", day.cards() == [])
at("2027-01-17 23:30")
check("nothing at night", day.cards() == [])
from partnerlib import modes  # noqa: E402
modes.start("holiday", "2027-01-26")
at("2027-01-24 19:30")
check("no routine card on holiday", day.cards() == [])
modes.end()
b = day.brief()
check("brief lists Neal's turn and the due dates", b["turn"] and b["turn"][0]["world"] == "公司", b)
at("2027-01-25 08:40")
check("Monday brief proposes at most three results", 1 <= len(day.brief().get("results", [])) <= 3)

# --- versions (the tools it calls are stubbed; the git part is tested in test_partner_core.sh)
core = tmp / "core"
os.system(f"git init -q {core} && git -C {core} -c user.name=t -c user.email=t@t commit -q --allow-empty -m a "
          f"&& git -C {core} config user.name t && git -C {core} config user.email t@t && git -C {core} tag v2.3")
version.CORE = core


class R:
    returncode, stdout, stderr = 0, "通过 18/18", ""


calls = []
version.tool = lambda *a: calls.append(a) or R
r = version.propose("rule", "会议纪要写结论", "这周纠正了 2 次")
version.amend(r["id"], "会议纪要先写结论", "这周纠正了 3 次")
r = version.propose("rule", "会议纪要先写结论", "这周纠正了 3 次")
check("an amended proposal is still one proposal, with the final text", r["title"] == "会议纪要先写结论" and r["rev"] == 2)
check("Friday card lists it", "会议纪要先写结论" in version.friday())
check("not approved, not published", "没有批准过" in refused(version.publish))
version.answer("1", "批 1")
check("approved but untested is not published", "评测没过" in refused(version.publish), refused(version.publish))
version.evaluated(r["id"], "x.json")
check("published as the next version", version.publish()[0] == "v2.4" and version.tags()[-1] == "v2.4")
r = version.propose("model", "审查换新模型", "准确率更高")
version.friday()
version.answer("all", "全批")
version.evaluated(r["id"], "x.json")
check("one version a week", "这周已经发过" in refused(version.publish))
four = [version.propose("rule", f"规则{x}", "试") for x in "甲乙丙丁"]
version.friday()
version.answer("1", "批 1", refuse="3")
def status():
    with version.state.Store(version.W, "bot") as st:
        return [st.get(p["id"])["status"] for p in four]
check("only what Neal named is decided; the rest keeps waiting", status() == ["approved", "asked", "refused", "asked"], status())
check("and is on the next card", "规则乙" in version.friday() and "规则丁" in version.friday())
check("approved and refused at once is not accepted", "又批又不批" in refused(lambda: version.answer("1", "x", refuse="1")))
version.answer("none", "都不批")
check("「都不批」 refuses the rest", status() == ["approved", "refused", "refused", "refused"], status())
check("an urgent fix may go", version.publish(urgent=True)[0] == "v2.5")
check("rollback needs Neal's words", "原话" in refused(version.rollback, None, ""))
check("rollback goes to the one before", version.rollback(None, "退回上个版本") == "v2.4" and ("partner-core", "rollback", "v2.4", "--yes") in calls)

print(f"{'FAILED ' + str(bad) if bad else 'all passed'}")
sys.exit(1 if bad else 0)
