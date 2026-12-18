#!/usr/bin/python3
"""Reading Neal's answers and the bots' questions: orca-answer.parse and needs-you-relay.parse_comment,
on made-up texts shaped like the real ones."""
import os, tempfile
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
import importlib.machinery, importlib.util
from pathlib import Path
BIN = Path(__file__).resolve().parents[2] / "bin"
L = importlib.machinery.SourceFileLoader("r", str(BIN / "needs-you-relay"))
sp = importlib.util.spec_from_loader("r", L); r = importlib.util.module_from_spec(sp); L.exec_module(r)
oa = r.oa


def check(name, ok, info=""):
    print("PASS" if ok else "FAIL", name, "" if ok else info)


Q = [{"id": f"q{i}", "options": [{"id": f"q{i}a", "label": "甲（推荐）"}, {"id": f"q{i}b", "label": "乙"},
                                  {"id": f"q{i}c", "label": "丙 (Not recommended)"}]} for i in (1, 2)]
check("1A 2B", oa.parse("1A 2B", Q) == [{"questionId": "q1", "optionIds": ["q1a"]}, {"questionId": "q2", "optionIds": ["q2b"]}])
check("都按推荐 picks the marked ones", [p["optionIds"][0] for p in oa.parse("都按推荐", Q)] == ["q1a", "q2a"])
for bad, why in (("1A", "还差"), ("3A", "没有第 3 题"), ("1D 2A", "没有选项"), ("好", "还差"), ("ok", "还差")):
    try:
        oa.parse(bad, Q); check(f"{bad!r} refused", False, "accepted")
    except SystemExit as e:
        check(f"{bad!r} refused ({why})", why in str(e), str(e))
one = [{"id": "q1", "options": [{"id": "a", "label": "甲"}, {"id": "b", "label": "乙"}]}]
check("single letter for one question", oa.parse("b", one)[0]["optionIds"] == ["b"])
try:
    oa.parse("都按推荐", one); check("都按推荐 without a marked option refused", False)
except SystemExit:
    check("都按推荐 without a marked option refused", True)

C = """示例页面已上测试环境，截图已发。

**还差一步**：线上开关默认关着。

- 开关打开后，老用户第一次进来会看到引导。

1. 线上开关什么时候打开？
   - 下周一早上打开 (recommended)
   - 等引导文案定了再开

2. 引导文案谁来写？
   - 助理起草，你过目 (recommended)
   - 你自己写
"""
bg, qs = r.parse_comment(C)
check("comment: two questions with options", [len(q["options"]) for q in qs] == [2, 2], qs)
check("comment: recommended marked, marker stripped", qs[0]["options"][0] == ("下周一早上打开", True), qs[0])
check("comment: bullets before the questions stay background", "老用户" in bg and "线上开关什么时候" not in bg, bg)
bg, qs = r.parse_comment("草稿填好了，有 2 处要你补充。\n\n1. 英文名用哪个？\n\n2. 先给谁看？\n")
check("comment: open questions without options", [q["ask"] for q in qs] == ["英文名用哪个？", "先给谁看？"], qs)
bg, qs = r.parse_comment("只是告诉你：已经合并了。")
check("comment: no question → background only", qs == [] and bg, qs)
bg, qs = r.parse_comment("做完了。\n\n要现在合并吗？\n   - 合并 (recommended)\n   - 先不合\n")
check("comment: single trailing question", len(qs) == 1 and qs[0]["options"][0][1], qs)
