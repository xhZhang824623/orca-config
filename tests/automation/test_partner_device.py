#!/usr/bin/python3
"""Two independent devices, a shared folder and real age keys. No network."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

partner = Path(__file__).resolve().parents[2] / "bin/partner"
bad = []


def check(name, ok):
    print("PASS" if ok else "FAIL", name)
    if not ok:
        bad.append(name)


def call(device, *args, status=0, plain=False):
    env = dict(os.environ, PARTNER_STATE=str(base / device), PARTNER_NOW=str(now),
               PARTNER_FAKE=str(base / "fake"), PARTNER_VIA=str(via), PARTNER_AGE_KEY=str(base / device / "key"),
               PARTNER_SECRETS=str(base / "secrets"))
    p = subprocess.run([sys.executable, partner, *args, *([] if plain else ["--json"])],
                       capture_output=True, text=True, cwd=work, env=env)
    assert p.returncode == status, (args, p.returncode, p.stderr)
    return p.stderr if status else p.stdout if plain else json.loads(p.stdout)


def git(*args):
    return subprocess.check_output(["git", "-c", "user.name=test", "-c", "user.email=t@example.org",
                                    *args], text=True, cwd=work).strip()


def decrypt(device, file):
    return subprocess.run(["age", "-d", "-i", base / device / "key", file], capture_output=True).returncode == 0


with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    via, work = base / "via", base / "work"
    work.mkdir()
    git("init", "-q", "-b", "main")
    git("commit", "-qm", "one", "--allow-empty")
    (work / "notes").touch()
    now = 100
    for name, worlds in [("a", "life,study"), ("b", "study")]:
        code = call(name, "device", "join", name, "--worlds", worlds)["code"]
        check("private device key " + name, (base / name / "key").stat().st_mode & 0o777 == 0o600)
        if name == "b":
            call("b", "device", "approve", name, "--code", code, status=3)
            call("b", "scene", "pull", "--world", "study", status=3)
            check("approval code checked", "核对码" in call("a", "device", "approve", name, "--code", "0", status=3))
        call("a", "device", "approve", name, "--code", code)
    rows = call("b", "device", "list")
    check("world and last seen", rows[1]["worlds"] == ["study"] and rows[1]["last_seen"] == now
          and rows[0]["role"] == "admin")
    call("a", "scene", "save", "--world", "life", "--title", "散步")
    call("b", "scene", "pull", "--world", "life", status=3)
    check("only approved world decryptable", not decrypt("b", next((via / "life").glob("*.age"))))
    study = ["--world", "study"]
    v = call("a", "scene", "save", *study, "--title", "整理", "--goal", "成稿", "--fact", "有笔记",
             "--open", "顺序", "--files", "notes", "--running", "校对", "--external", "已投递", "--next", "审阅",
             "--cwd", work)
    sid = v["id"]
    check("git workspace", v["commit"] == git("rev-parse", "HEAD") and v["branch"] == "main"
          and v["dirty"] == ["?? notes"])
    age = next((via / "study").glob("*.age"))
    check("encrypted sync", decrypt("b", age) and "已投递".encode() not in age.read_bytes())
    git("commit", "-qm", "two", "--allow-empty")
    opened = call("b", "scene", "open", sid, plain=True)
    check("B resumes in one command, external first, commit warning",
          opened.startswith("已对外做过 已投递") and "提交" in opened and "校对" in opened and "审阅" in opened)
    check("A read only after handover", call("a", "scene", "list", *study)[0]["read_only"]
          and "只读" in call("a", "scene", "save", *study, "--id", sid, "--next", "改", status=3))
    call("a", "scene", "done", sid, status=3)
    via.rename(base / "down")
    call("a", "scene", "open", sid, "--offline")
    for name in ("a", "b"):
        call(name, "scene", "save", *study, "--id", sid, "--offline", "--next", name)
    (base / "down").rename(via)
    for name in ("a", "b"):
        call(name, "scene", "push", *study, "--via", via)
    versions = call("a", "scene", "pull", *study, "--via", via)
    check("both offline edits kept, marked and read only", {v["next"] for v in versions} == {"a", "b"}
          and all(v["conflict"] and v["read_only"] for v in versions))
    call("a", "scene", "done", sid, status=3)
    choice = next(v["version"] for v in versions if v["next"] == "b")
    call("a", "scene", "open", sid, "--choose", choice[:10])
    settled = call("b", "scene", "list")
    check("choice survives re-sync", len(settled) == 1 and settled[0]["next"] == "b" and not settled[0]["conflict"])
    secrets = base / "secrets"
    secrets.mkdir()
    (secrets / "recipients.txt").write_text("".join(d["pub"] + " # test\n" for d in rows))
    blob = secrets / "secrets.json.age"
    blob.write_bytes(subprocess.check_output(["age", "-r", rows[0]["pub"], "-r", rows[1]["pub"]],
                                             input=b'{"sample":{"item":"never-show"}}'))
    old = (via / "devices.json").read_bytes()
    bad_file = via / "study" / "broken.age"
    bad_file.write_bytes(b"broken")
    call("a", "device", "revoke", "b", status=3)
    check("rotation failure does not restore access", [d["name"] for d in call("a", "device", "list")] == ["a"])
    bad_file.unlink()
    report = call("a", "device", "revoke", "b", plain=True)
    check("rotation report names only, old bundle rekeyed", "sample/item" in report and "never-show" not in report
          and "自动" in report and "请你" in report and decrypt("a", blob) and not decrypt("b", blob)
          and rows[1]["pub"] not in (secrets / "recipients.txt").read_text())
    check("old scene rekeyed", all(not decrypt("b", f) for f in (via / "study").glob("*.age")))
    now += 1
    new = call("a", "scene", "save", *study, "--title", "第二份")
    check("revoked device cannot decrypt future files", not decrypt("b", via / "study" / (new["version"] + ".age")))
    call("b", "scene", "push", *study, status=3)
    check("revoked public key removed from the roster",
          rows[1]["pub"] not in (via / "devices.json").read_text())
    check("newest first", call("a", "scene", "list", *study)[0]["id"] == new["id"])
    call("a", "scene", "done", sid)
    check("completed scene hidden", len(call("a", "scene", "list", *study)) == 1)
    body, signature = json.loads(old)
    body["generation"] += 10
    (via / "devices.json").write_text(json.dumps([body, signature]))
    check("edited roster refused", "验证失败" in call("a", "device", "list", status=3))
    (via / "devices.json").write_bytes(old)
    check("stale approval list refused", "过旧" in call("a", "device", "list", status=3))
sys.exit(bool(bad))
