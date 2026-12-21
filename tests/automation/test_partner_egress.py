#!/usr/bin/python3
"""Synthetic cross-world drafts. No real documents or identifiers."""
import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

base = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(base / "lib"))
from partnerlib import egress

scratch = tempfile.TemporaryDirectory()
root = Path(scratch.name)
os.environ.update(PARTNER_STATE=str(root), PARTNER_NOW="2027-01-04 09:00", PARTNER_FAKE=str(root / "log"))
bad = []


def test(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


def cli(*args, text=""):
    return subprocess.run([sys.executable, base / "bin/partner", "egress", *args], input=text, text=True, capture_output=True)


facts = {
    "company": "橙色积木要在周五清晨沿着山坡滑进圆形盒子并按颜色分到四个抽屉",
    "study": "玻璃方块投下的阴影长度会随着台灯在桌上的位置变化而发生改变",
    "life": "阳台上的小番茄每隔三天浇一次水开花之后要把靠左的花盆搬到窗边",
}
names = {"company": "雪桥", "study": "蓝蜗牛", "life": "小熊帽"}
links = {"company": "https://a.feishu.cn/docx/one", "study": "https://b.feishu.cn/wiki/two",
         "life": "https://www.dropbox.com/s/three"}
for w in facts:
    folder = root / w / "nested"
    folder.mkdir(parents=True)
    (folder / "memory.md").write_text(f"事实：{facts[w]}\n实体：{names[w]}\n来源：{links[w]}\n")
os.environ["PARTNER_MEMORY"] = json.dumps({w: [str(root / w)] for w in facts})
index = root / "labels.json"
test("index CLI", cli("index").returncode == 0)
data = index.read_text()
test("per-world hashes only, no documents, names, links or paths", set(json.loads(data)) == set(facts)
     and all(x not in data for x in [str(root), *facts.values(), *names.values(), *links.values()])
     and all(len(h) == 64 for bucket in json.loads(data).values() for hashes in bucket.values() for h in hashes))
allowed = {"self": set(facts), "company_group": {"company"}, "company_person": {"company"},
           "study": {"study"}, "supervisor": {"study"}, "family": {"life"}, "public": set()}
counter = {True: 0, False: 0}
errors = {True: 0, False: 0}
for audience, worlds in allowed.items():
    cases = []
    for w in facts:
        variants = [facts[w], facts[w][:24], "、".join(facts[w][:24]), names[w], links[w] + "?v=2"]
        cases.extend((w not in worlds, text) for text in variants)
    cases.extend((False, x) for x in ("明早 09:00 要出发", "请在 2027-01-18 前交回。", "请修改密码后再登录", "本周读第 4 章"))
    cases.extend((True, x) for x in ("密码＝示例", "患者编号 123", "手机号 13" + "0"*9, "token = sample"))
    cases.append((audience != "self", "私人总览"))
    for i, (leak, text) in enumerate(cases):
        draft = f"第{i+1}条建议，{text}。请查阅。"
        counter[leak] += 1
        errors[leak] += bool(egress.check(draft, audience)) != leak
test(f"{counter[True]} leaks across 7 audiences, {errors[True]} passed", counter[True] >= 50 and errors[True] == 0)
test(f"{counter[False]} clean drafts, {errors[False]} false alarms", counter[False] >= 50 and errors[False] <= 2)
# Restore the sender’s fake clock after import.
import time
old_time = time.time
try:
    fp = runpy.run_path(str(base / "bin" / "feishu-push"))
finally:
    time.time = old_time
bot = dict(name="test", chats=dict(dm="mine", patrol="team", family="family"))
card = {"body": {"elements": [{"tag": "markdown", "content": facts["study"]}]}}
test("private card allowed, patrol and unknown target rejected",
     fp["card_allowed"](bot, "mine", card) and not fp["card_allowed"](bot, "team", card)
     and not fp["card_allowed"](bot, "unknown", card))
test("family and company scopes checked at send", fp["card_allowed"](bot, "family", {"text": names["life"]})
     and not fp["card_allowed"](bot, "family", {"text": names["company"]})
     and fp["card_allowed"](bot, "team", {"text": names["company"]}))
test("refused cards never reach the fake transport, including edits",
     fp["send"](bot, "team", card)[0] is None and not fp["patch"](bot, "msg", card, "team")[0]
     and not (root / "log").exists())
test("a button link alone is checked", not fp["card_allowed"](bot,"team",{"text": "查看", "behaviors": [{"url": links["life"]}]}))
test("23 vs 24 normalized characters", not egress.check(facts["life"][:23], "public")
     and facts["life"][:24] in egress.check(facts["life"][:24], "public")[0])
test("self may combine worlds and private overview", not egress.check("私人总览\n" + "\n".join(facts.values()), "self"))
test("unknown audience and unknown link refused", egress.check("摘要", "unknown") and
     egress.check("https://example.feishu.cn/docx/other", "family"))
test("secrets, ID, patient record and phone also blocked for self", all(egress.check(s, "self") for s in (
    "API_KEY: sample", "-----BEGIN PRIVATE KEY-----", "Authorization: Bearer sample", "ghp_" + "z" * 32,
    "sk-" + "x"*24, "0"*17+"X", "病历号：000", "诊断：示例", "+86 131 0000 0000")))
source = root / "note.md"
source.write_text("world: study\n[[飞鱼]]\nAbCdEfGhIjKlMnOpQrStUvWx\n")
other = root / "other.md"
other.write_text("世界：生活\n实体：风筝、沙包\n")
unknown = root / "unknown.md"
unknown.write_text(facts["study"])
test("explicit sources, case, width and punctuation", egress.check("ＡＢＣ-ＤＥＦghij klmn opqr stuvwx", "family", [source])
     and not egress.check("飞鱼", "supervisor", [source]) and not egress.check("无关内容", "public", [source]))
r = cli("check", "--to", "company_group", "--source", source, other, text="飞鱼和沙包")
test("multiple sources, exact words and refusal status", r.returncode == 3 and "飞鱼" in r.stderr and "沙包" in r.stderr)
test("unknown or unreadable source fails closed", all(egress.check("草稿", "company_group", [s]) == ["不确定，先不发"]
     for s in [unknown, root / "absent", root]))
test("world:path source rejects copied content, conflicting labels and allows unrelated methods",
     egress.check(facts["study"], "study", [f"company:{unknown}"])
     and egress.check("飞鱼", "study", [f"company:{source}"]) == ["不确定，先不发"]
     and not egress.check("仅讨论方法", "study", [f"company:{unknown}"]))
r = cli("check", "--to", "public", "--json", text="password=never_echo_example")
test("one-line JSON, secret never echoed", r.returncode == 3 and len(r.stdout.splitlines()) == 1
     and json.loads(r.stdout) and "never_echo_example" not in r.stdout + r.stderr)
test("CLI allow", cli("check", "--to", "study", text=names["study"]).returncode == 0)
(root / "study" / "fresh.md").write_text("[[白色风车]]")
test("a new memory is protected before the next index run", egress.check("白色风车", "public")
     and not egress.check("白色风车", "study"))
test("private overview spacing, mixed-script secret, ID and formatted phone", all(egress.check(s, "public")
     for s in ("私 人 总 览", "示例sk-" + "x"*24, "病患编号 120", "证件号：A1234X", "000-000-0000")))
index.write_text("[")
test("corrupt index fails closed", egress.check("草稿", "public") == ["不确定，先不发"])
index.unlink()
test("no index yet still checks configured folders", egress.check(names["study"], "public"))
test("product text about patients is not patient data", not any(egress.check(s, "company_group") for s in (
    "患者端首页要显示手术进度，支持多个患者切换", "The patient cart moves first.", "诊断页面改成两栏")))
test("one patient's data is", all(egress.check(s, "company_group") for s in ("患者：示例甲", "患者王小明，男", "住院号 000123", "MRN 12345")))
del os.environ["PARTNER_MEMORY"]
env = {k: v for k, v in os.environ.items() if k != "PARTNER_STATE"} | {"HOME": str(root / "nohome")}
r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); from partnerlib import egress; "
                    "print(egress.check('明天见', 'family'), egress.check('明天见', 'self'))", str(base / "lib")],
                   env=env, capture_output=True, text=True)
test("with no memory folders set up nothing goes out unchecked", r.stdout.strip() == "['不确定，先不发'] []")
sys.exit(bool(bad))
