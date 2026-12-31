#!/usr/bin/python3
"""A failed self-check keeps everything the failed checks said (on 2026-12-29 a publish was refused with 「自检没过」 and
nothing else, and the output was gone). bin/selfcheck runs here in a temp copy with stub checks; offline."""
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="test-selfcheck-"))
bad = 0


def check(name, ok, got=""):
    global bad
    bad += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  got: {got!r}"[:900]))


def box(name, tests, card="print('ok a')", rules="print('ok')", extra=None, limit=600):
    """A small repository whose checks are stubs. The time limit of a test is a constant, so it is set in the copy."""
    home = tmp / name
    (home / "bin").mkdir(parents=True)
    (home / "tests/automation").mkdir(parents=True)
    text = (ROOT / "bin/selfcheck").read_text()
    assert text.count("TEST_TIMEOUT = 600\n") == 1
    (home / "bin/selfcheck").write_text(text.replace("TEST_TIMEOUT = 600\n", f"TEST_TIMEOUT = {limit}\n"))
    for tool, body in {"card-render": card, "partner-eval": rules, **(extra or {})}.items():
        (home / "bin" / tool).write_text("#!/usr/bin/python3\n" + body + "\n")
    for file, body in tests.items():
        (home / "tests/automation" / file).write_text(body)
    for f in (home / "bin").iterdir():
        f.chmod(0o755)
    return home


def selfcheck(home, *args):
    r = subprocess.run([sys.executable, str(home / "bin/selfcheck"), *args], capture_output=True, text=True,
                       env=dict(os.environ, XDG_STATE_HOME=str(home / "state")))
    return r.returncode, r.stdout, r.stderr


def files(home):
    return sorted((home / "state/partner/selfcheck").glob("*"))


GOOD = {"test_a.py": "print('PASS one')\nprint('PASS two')\n", "test_b.sh": "echo 'PASS three'\n"}

# --- all good: the output of before, and no file
home = box("good", GOOD)
code, out, err = selfcheck(home)
check("all good: same lines, exit 0", (code, err) == (0, "") and re.fullmatch(
    r"compile  ok  \(3 scripts\)\ncards    ok\nok       test_a\.py: 2 passed \(\d+s\)\nok       test_b\.sh: 1 passed \(\d+s\)\n"
    r"rules    ok\nlint     ok\nall good\n", out), (code, out, err))
code, out, _ = selfcheck(home, "--brief")
check("all good: the brief line is unchanged", (code, out) == (0, "伙伴自检：全部通过（3 个场景、卡片快照、脚本语法、调用检查）\n"), out)
check("all good: nothing is written", not (home / "state").exists())

# --- a bot that is on no list is a failed check of its own (2026-12-31: AIInfra ran without any shared rules)
home = box("listed", GOOD, extra={"bot-onboard": "import sys\nassert sys.argv[1:] == ['check']\nprint('bot 名单：都在名单上或已豁免')"})
code, out, err = selfcheck(home)
check("every bot is on the list: its own line, exit 0", (code, err) == (0, "") and "rules    ok\nroster   ok\nlint     ok\nall good\n" in out,
      (code, out, err))
home = box("unlisted", GOOD, extra={"bot-onboard": "import sys\nprint('NewBot：Orca 里有，但不在 bot 名单（config/bots.json）上，也没写豁免')\n"
                                                   "sys.exit(1)"})
code, out, err = selfcheck(home)
check("a bot on no list: roster FAIL, named, exit 1", code == 1 and "roster   FAIL\n" in out
      and "  ✗ bot 名单 NewBot：Orca 里有，但不在 bot 名单" in out and "1 problem(s)" in out, (code, out, err))
saved = files(home)
check("what the check said is kept in the file", len(saved) == 1 and "===== roster" in saved[0].read_text()
      and "NewBot" in saved[0].read_text(), [f.name for f in saved])
code, out, _ = selfcheck(home, "--brief")
check("the brief line names it", code == 1 and out.startswith("伙伴自检：1 项没过，要查（bot 名单 NewBot"), out)

# --- one of each: a failing test, one killed at the time limit, a failing card check, rules, syntax, lint
noise = "".join(f"print('PASS step {i}')\n" for i in range(300))
home = box("bad", {
    **GOOD,
    "test_fails.py": f"import sys\n{noise}print('FAIL the one that matters')\nprint('trace line', file=sys.stderr)\nsys.exit(1)\n",
    "test_silent.py": "import sys\nprint('last words')\nsys.exit('went wrong here')\n",
    "test_slow.py": "import sys, time\nprint('PASS before it hung')\nprint('waiting for x', file=sys.stderr)\ntime.sleep(120)\n",
}, card="import sys\n" + "".join(f"print('bad card {i}')\n" for i in range(12)) + "print('card trace', file=sys.stderr)\nsys.exit(1)",
    rules="print('models.md：和共用规则对不上')\nraise SystemExit(1)",
    extra={"broken": "def (:", "caller": 'subprocess.run(["orca", "version"])'}, limit=6)
code, out, err = selfcheck(home)
saved = files(home)
check("a failure exits 1 and leaves one file", code == 1 and len(saved) == 1, (code, out, err))
text = saved[0].read_text() if saved else ""
check("its path is the last line", out.splitlines()[-1] == f"完整输出：{saved[0] if saved else ''}", out[-300:])
check("only the owner can read it", saved and stat.S_IMODE(saved[0].stat().st_mode) == 0o600)
part = {m[1]: m[2] for m in re.finditer(r"^===== (\S+)\n(.*?)(?=^===== |\Z)", text, re.M | re.S)}
check("every failed check is in it, no passed one",
      set(part) == {"compile", "cards", "test_fails.py", "test_silent.py", "test_slow.py", "rules", "lint"}, sorted(part))
part = {k: part.get(k, "") for k in ("compile", "cards", "test_fails.py", "test_silent.py", "test_slow.py", "rules", "lint")}
check("the failing test: all its stdout and stderr", "PASS step 0\n" in part["test_fails.py"] and "PASS step 299\n" in
      part["test_fails.py"] and "FAIL the one that matters" in part["test_fails.py"] and "trace line" in part["test_fails.py"])
check("exit code, start, duration and load", all(re.search(p, part["test_fails.py"], re.M) for p in (
    r"^返回码：1$", r"^开始：\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$", r"^用时：[\d.]+ 秒$", r"^负载.*开始时 [\d.]+ [\d.]+ [\d.]+；结束时")),
    part["test_fails.py"][:300])
check("a test without FAIL lines too", "last words" in part["test_silent.py"] and "went wrong here" in part["test_silent.py"])
check("the killed test: what it said before", all(x in part["test_slow.py"] for x in (
    "返回码：超时被停", "PASS before it hung", "waiting for x")), part["test_slow.py"])
check("the card check: every line, not the first five", "bad card 11" in part["cards"] and "card trace" in part["cards"])
check("rules, syntax and lint", "对不上" in part["rules"] and "broken" in part["compile"] and "caller:2" in part["lint"], text[-900:])
check("the summary still names each", all(x in out for x in (
    "✗ compile broken", "✗ cards bad card 0", "✗ test_fails.py: FAIL the one", "✗ test_silent.py: exit 1: went wrong here",
    "✗ test_slow.py: timed out", "✗ 评测规则摘录 models.md", "✗ caller:2")), out)

# --- the newest 20 stay; a folder that can't be written is no crash
home = box("many", {"test_x.py": "print('FAIL x')\n"})
folder = home / "state/partner/selfcheck"
folder.mkdir(parents=True)
for i in range(25):
    (folder / f"20260101-0000{i:02d}-77.txt").write_text("old")
(folder / "note.md").write_text("not ours")
code, out, _ = selfcheck(home, "--brief")
left = [f.name for f in files(home)]
check("the brief line stays one line and says where", code == 1 and len(out.splitlines()) == 1 and "test_x.py" in out
      and f"完整输出：{folder}/" in out, out)
check("the newest 20 are kept, other files are not touched", len(left) == 21 and "note.md" in left
      and "20260101-000005-77.txt" not in left and "20260101-000006-77.txt" in left, left)
shutil.rmtree(home / "state")
(home / "state").write_text("a file where the folder should be")
code, out, err = selfcheck(home)
check("nowhere to write: says so, still exit 1", code == 1 and "完整输出没存下来" in out.splitlines()[-1] and not err, (out, err))

# --- `partner version publish` passes it on, refuses as before and tries once
home = box("publish", {"test_x.py": "import os\nopen(os.environ['RUNS'], 'a').write('x')\nprint('FAIL the flaky one')\n"})
shutil.copy(ROOT / "bin/partner", home / "bin/partner")
shutil.copytree(ROOT / "lib/partnerlib", home / "lib/partnerlib", ignore=shutil.ignore_patterns("__pycache__"))
(home / "config").mkdir()
shutil.copy(ROOT / "config/bots.json", home / "config/bots.json")      # partnerlib reads the bot list
core = tmp / "core"
subprocess.run(["git", "init", "-q", str(core)], check=True)
env = dict(os.environ, PARTNER_STATE=str(tmp / "pstate"), PARTNER_NOW="2027-01-15 17:00", PARTNER_FAKE=str(tmp / "fake.jsonl"),
           PARTNER_CORE=str(core), XDG_STATE_HOME=str(home / "state"), RUNS=str(tmp / "runs"))
ready = """import sys
sys.path.insert(0, sys.argv[1])
from partnerlib import state, version
r = version.propose("rule", "先写结论", "试")
version.friday()
version.answer("1", "批 1")
with state.Store(version.W, "bot") as s:
    s.update(s.get(r["id"]), "evaluated", eval_ok=True)
"""
subprocess.run([sys.executable, "-c", ready, str(home / "lib")], env=env, check=True, capture_output=True)


def publish():
    r = subprocess.run([sys.executable, str(home / "bin/partner"), "version", "publish"], env=env, capture_output=True, text=True)
    return r.returncode, r.stderr


code, err = publish()
check("publish: refused with exit 3, which check and where the output is", code == 3 and err.startswith("不行：自检没过，不发版")
      and "test_x.py: FAIL the flaky one" in err and files(home) and str(files(home)[0]) in err, (code, err))
check("publish: no second try", (tmp / "runs").read_text() == "x")
(home / "bin/selfcheck").write_text("#!/usr/bin/python3\nraise ValueError('selfcheck broke')\n")
code, err = publish()
check("publish: a self-check that breaks is refused with its error", code == 3 and "selfcheck broke" in err, (code, err))
check("publish: nothing was tagged", not subprocess.check_output(["git", "-C", str(core), "tag"]))

shutil.rmtree(tmp)
print("all good" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
