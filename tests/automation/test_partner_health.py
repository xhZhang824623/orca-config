#!/usr/bin/python3
"""Memory hygiene, lookup, background causes and portable single-world export."""
import json
import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

base = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(base / "lib"))
from partnerlib import state

scratch = tempfile.TemporaryDirectory()
root = Path(scratch.name)
company, study = root / "company", root / "study"
company.mkdir()
study.mkdir()
os.environ.update(PARTNER_STATE=str(root / "state"), PARTNER_FAKE=str(root / "fake"), PARTNER_NOW="2027-01-04 09:00",
                  PARTNER_MEMORY=json.dumps({"company": [str(company)], "study": [str(study)]}))
bad = []


def test(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


def cli(*args):
    return subprocess.run([sys.executable, base / "bin/partner", "health", *args], text=True, capture_output=True)


def read(*args):
    r = cli(*args, "--json")
    assert not r.returncode and len(r.stdout.splitlines()) == 1, r.stderr
    return json.loads(r.stdout)


test("empty sample has no invented percentage", read("report", "--month")["expired_share"] is None)
(study / "empty.md").write_text("复习笔记")
(study / "nested").mkdir()
(study / "nested" / "math.md").write_text("事实：周五复习\n来源：课程表\n记下：2026-12-03 · 最近确认：12-17\n用途：周计划\n有效期：2027-01-04")
(study / "dup.md").write_text("---\ndate: 2025-08-01\nsource: 记录\nlast_confirmed: 2026-12-04\n"
                              "expires: 2027-01-03\n---\n周五 复习。")
(company / "one.md").write_text("事实：周五复习\n日期：2027-01-01\n来源：其他世界")
boundary = date(2027, 1, 4) - timedelta(days=180)
(company / "two.md").write_text(f"fact: 整理索引\ndate: 2025-05-01\nsource: 摘要\nconfirmed: {boundary}")
(company / "three.md").write_text(f"记下：{boundary + timedelta(days=1)}\n来源：合订本\n校对")
(study / "ignore.txt").write_text("其它")
r = read("report", "--month", "2027-01")
issues = {Path(m["path"]).name: m["issues"] for m in r["problems"]}
test("date/source gaps", issues["empty.md"] == ["缺来源", "缺日期"])
test("expired share, inclusive through expiration date", r["total"] == 6 and r["expired"] == 1
     and r["expired_share"] == 1/6 and "已过期" in issues["dup.md"])
test("normalized duplicates in own world only", issues["math.md"] == ["事实重复"] and "事实重复" in issues["dup.md"]
     and "one.md" not in issues)
test("180 days since confirmation, fallback to recorded date", issues["two.md"] == ["180 天未确认"]
     and "three.md" not in issues and "180 天未确认" not in issues["dup.md"])
test("invalid month refused", cli("report", "--month", "2027-13").returncode == 3)
for when, world, why in [("2026-12-31 23:59", "study", "not_recorded"), ("2027-01-01 00:00", "study", "not_recalled"),
                         ("2027-01-30 14:00", "life", "not_recorded"), ("2027-01-31 23:59", "study", "not_recalled"),
                         ("2027-02-01 00:00", "company", "not_recorded")]:
    os.environ["PARTNER_NOW"] = when
    assert cli("asked-background", "--world", world, "--what", "复习时间", "--why", why).returncode == 0
r = read("report", "--month", "2027-01")
test("monthly reminder total and causes with exclusive end", r["asked_background"] == 3 and
     r["causes"] == {"not_recorded": 1, "not_recalled": 2} and read("report", "--month")["asked_background"] == 1)
with state.Store("study") as s:
    events = s.history(action="asked_background")
    test("what and why stay in world", len(events) == 3 and events[0]["what"] == "复习时间" and events[0]["why"] == "not_recorded")
    s.add("order", "整理题目", "open")
    s.add("order", "跳过", "open", password="never_export")
with state.Store("company") as s:
    s.add("order", "另一世界记录", "open")
test("unrecognized cause refused", cli("asked-background", "--world", "life", "--what", "背景", "--why", "other").returncode == 2)
rows = read("where", "周五", "周计划")
test("multiword lookup, memory, source and use", len(rows) == 1 and rows[0]["path"].endswith("/math.md")
     and (rows[0]["fact"], rows[0]["source"], rows[0]["use"]) == ("周五复习", "课程表", "周计划"))
test("plain lookup and no hits", "课程表" in cli("where", "周计划").stdout and not read("where", "无此事"))
(study / "hidden.md").write_text("事实：这里有凭据\npassword=never_export")
(study / "another.md").write_text("普通文本\napi_key=never_export")
out = root / "export"
r = cli("export", "--world", "study", "--out", out)
p = out / "study.json"
data = json.loads(p.read_text())
test("portable private JSON with original Markdown, objects, history", not r.returncode and p.stat().st_mode & 0o777 == 0o600
     and len(data["memories"]) == 3 and "最近确认" in p.read_text() and data["objects"][0]["title"] == "整理题目"
     and any(e["action"] == "asked_background" for e in data["events"]))
test("export filters sensitive files, objects, history and other worlds",
     all(word not in p.read_text() + r.stdout for word in ("never_export", "其他世界", "另一世界记录", "password")))
test("lookup and background avoid secrets", not read("where", "凭据") and
     cli("asked-background", "--world", "life", "--what", "密码：示例", "--why", "not_recorded").returncode == 3)
os.environ["PARTNER_MEMORY"] = json.dumps({"study": [str(root / "no-directory")]})
test("unreadable memories reported", cli("report").returncode == 3)
sys.exit(bool(bad))
