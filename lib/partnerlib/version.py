"""伙伴的版本：每周最多发一版，评测过了、Neal 批了才发，一句话能退回

  version propose --kind rule|skill|model|runtime --what … --why … [--world W]     from a correction, rework, incident, new model
  version amend ID --what … --why …            correct a proposal that is not on a card yet
  version evaluated ID --file RESULT.json      attach a `partner-eval run` result (its gate must pass before publishing)
  version friday                               this week's proposals as card text; empty when there are none
  version answer '1 3'|all|none [--refuse '2'] --quote …   Neal's choice on the Friday card; what he did not name
                                               stays open for the next card. Only a refusal: answer '' --refuse '2'
  version publish [--urgent]                   approved ones -> a new version: rules collected, tagged, changelog written
  version rollback [--to vN.M] --quote …       back to the previous version (rules and skills; memories are never touched)
  version show [--json]
Order of care: memory (free) -> rule (approve) -> skill (one world for 2 weeks) -> model (eval, review work first) -> runtime
(trial + exit drill + double run). Skill and runtime proposals keep the trial's end date; before it they can't spread.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import state

KINDS = {"rule": "规则", "skill": "技能", "model": "模型", "runtime": "平台"}
TRIAL = {"skill": 14, "runtime": 28}
BIN = Path(__file__).resolve().parents[2] / "bin"
CORE = Path(os.environ.get("PARTNER_CORE", Path.home() / "partner"))
W = "life"          # the partner itself is Neal's own, not the company's or the school's
DAY = 86400


def git(*args):
    p = subprocess.run(["git", "-C", str(CORE), *args], capture_output=True, text=True)
    if p.returncode:
        raise state.Refused(f"版本库出错：{p.stderr.strip()[:160]}")
    return p.stdout


def tool(*args):
    return subprocess.run([str(BIN / args[0]), *args[1:]], capture_output=True, text=True)


def tags():
    got = [t for t in git("tag", "--list", "v*").split() if re.fullmatch(r"v\d+\.\d+", t)]
    return sorted(got, key=lambda t: tuple(map(int, t[1:].split("."))))


def propose(kind, what, why, world=None):
    if kind not in KINDS:
        raise state.Refused(f"类型只能是：{'、'.join(KINDS)}")
    with state.Store(W, "bot") as s:
        for p in s.find("proposal", ("new", "asked", "approved")):
            if p["title"] == what.strip():
                return p
        return s.add("proposal", what, "new", what_kind=kind, why=why, for_world=world)


def amend(oid, what, why):
    """Correct a proposal that Neal has not been asked about yet: what he approves must be the final text."""
    with state.Store(W, "bot") as s:
        p = s.get(oid)
        if p["kind"] != "proposal" or p["status"] != "new":
            raise state.Refused("已经问过 Neal 的提议不能改，另提一条")
        return s.update(p, "amended", title=what.strip(), why=why)


def evaluated(oid, file):
    ok = tool("partner-eval", "gate", file)
    with state.Store(W, "bot") as s:
        return s.update(s.get(oid), "evaluated", eval_file=str(Path(file).resolve()), eval_ok=ok.returncode == 0,
                        eval_text=(ok.stdout.strip().splitlines() or ["没有输出"])[-1][:120])


def friday():
    with state.Store(W, "partner") as s:
        rows = s.find("proposal", ("new", "asked"))
        out = []
        for n, p in enumerate(rows, 1):
            s.update(p, "asked", status="asked", n=n)
            tested = p.get("eval_text") or ("还没评测，批了也要先过评测才发" if p["what_kind"] != "runtime" else "先试用再定")
            out.append(f"**{n}.** {KINDS[p['what_kind']]}：{p['title']}\n　为什么：{p['why']}\n　评测：{tested}")
    if not out:
        return ""
    return "\n".join(out) + "\n回「批 1 3」「全批」或「都不批」。不回就下周再问；没批的不会生效。"


def answer(numbers, quote, refuse=""):
    """Only what Neal named changes; 「都不批」 (none) names them all. An asked proposal he said nothing about keeps
    waiting and is on the next card, as the card promises (on 2026-12-25 approving one refused five others)."""
    if not (quote or "").strip():
        raise state.Refused("要附上 Neal 的原话")
    with state.Store(W, "neal") as s:
        rows = s.find("proposal", "asked")
        every, none = numbers.strip() == "all", numbers.strip() == "none"
        have = {p["n"] for p in rows}
        no = have if none else {int(x) for x in re.findall(r"\d+", refuse or "")}
        want = have - no if every else set() if none else {int(x) for x in re.findall(r"\d+", numbers)}
        if (want | no) - have or not (want or no or none):
            raise state.Refused("没有这个编号，先看周五那张卡")
        if want & no:
            raise state.Refused("同一条不能又批又不批，先问清楚")
        for p in rows:
            if p["n"] not in want | no:
                continue
            extra = {}
            if p["n"] in want and p["what_kind"] in TRIAL:
                extra["trial_until"] = int(state.now() + TRIAL[p["what_kind"]] * DAY)
            s.update(p, "answer", status="approved" if p["n"] in want else "refused", note=quote, **extra)
        return sorted(want)


def why_failed(check):
    """Which checks failed and where their full output is, from what selfcheck printed."""
    lines = check.stdout.splitlines()
    items = [ln.strip()[1:].strip()[:160] for ln in lines if ln.startswith("  ✗ ")]
    where = [ln for ln in lines if ln.startswith("完整输出")][-1:]
    if not items:                    # selfcheck itself broke
        items = [((check.stderr or check.stdout).strip().splitlines() or ["没有输出"])[-1][:160]]
    more = [f"另有 {len(items) - 5} 项"] if len(items) > 5 else []
    return "；".join(items[:5] + more + where) + f"（返回码 {check.returncode}）"


def publish(urgent=False):
    with state.Store(W, "partner") as s:
        ready = s.find("proposal", "approved")
        last = max((v["at"] for v in s.find("version")), default=0)
    if not ready:
        raise state.Refused("没有批准过的改动，不发版")
    if not urgent and state.now() - last < 7 * DAY - 3600:
        raise state.Refused("这周已经发过一版，下周再发（急修用 --urgent）")
    untested = [p["title"] for p in ready if p["what_kind"] != "runtime" and not p.get("eval_ok")]
    if untested and not urgent:
        raise state.Refused("评测没过或没做，不发：" + "、".join(untested))
    check = tool("selfcheck")
    if check.returncode:
        raise state.Refused("自检没过，不发版：" + why_failed(check))
    got = tool("partner-core", "sync", "--no-push")
    if got.returncode:
        raise state.Refused(f"规则没收齐：{(got.stderr or got.stdout).strip()[:160]}")
    old = (tags() or ["v2.3"])[-1]
    major, minor = map(int, old[1:].split("."))
    new = f"v{major}.{minor + 1}"
    note = "\n".join(f"- {KINDS[p['what_kind']]}：{p['title']}（{p['why']}）" for p in ready)
    git("tag", "-a", new, "-m", f"{new}\n\n{note}")
    with state.Store(W, "partner") as s:
        for p in ready:
            s.update(s.get(p["id"]), "published", status="published", version=new)
        s.add("version", new, "live", at=state.now(), notes=note, urgent=urgent, watch_until=int(state.now() + 14 * DAY))
    return new, note


def rollback(to, quote):
    if not (quote or "").strip():
        raise state.Refused("退回版本要 Neal 说：附上他的原话")
    have = tags()
    to = to or (have[-2] if len(have) > 1 else None)
    if not to or to not in have:
        raise state.Refused("没有更早的版本可以退")
    got = tool("partner-core", "rollback", to, "--yes")
    if got.returncode:
        raise state.Refused(f"没退成：{(got.stderr or got.stdout).strip()[:160]}")
    with state.Store(W, "neal") as s:
        for v in s.find("version", "live"):
            if tuple(map(int, v["title"][1:].split("."))) > tuple(map(int, to[1:].split("."))):
                s.update(v, "rolled_back", status="rolled_back", note=quote)
        s.log("rollback", to=to, quote=quote)
    return to


def show(a):
    with state.Store(W) as s:
        vs, ps = s.find("version"), s.find("proposal", ("new", "asked", "approved"))
    if a.json:
        print(json.dumps({"versions": vs, "proposals": ps}, ensure_ascii=False))
        return
    for v in vs[-5:]:
        print(f"{v['title']}　{time.strftime('%m-%d', time.localtime(v['at']))}　{'在用' if v['status'] == 'live' else '已退回'}\n{v['notes']}")
    print(f"等着的提议 {len(ps)} 条" if ps else "没有等着的提议")


def register(sub):
    p = sub.add_parser("version", help=__doc__.splitlines()[0]).add_subparsers(dest="cmd", required=True)
    a = p.add_parser("propose")
    a.add_argument("--kind", required=True, choices=KINDS)
    a.add_argument("--what", required=True)
    a.add_argument("--why", required=True)
    a.add_argument("--world")
    a.set_defaults(run=lambda x: print(propose(x.kind, x.what, x.why, x.world)["id"]))
    a = p.add_parser("amend")
    a.add_argument("id")
    a.add_argument("--what", required=True)
    a.add_argument("--why", required=True)
    a.set_defaults(run=lambda x: print(amend(x.id, x.what, x.why)["title"]))
    a = p.add_parser("evaluated")
    a.add_argument("id")
    a.add_argument("--file", required=True)
    a.set_defaults(run=lambda x: print(evaluated(x.id, x.file)["eval_text"]))
    p.add_parser("friday").set_defaults(run=lambda x: print(friday()))
    a = p.add_parser("answer")
    a.add_argument("numbers")
    a.add_argument("--refuse", default="", help="numbers he refused by name")
    a.add_argument("--quote", required=True)
    a.set_defaults(run=lambda x: print(f"批了 {len(answer(x.numbers, x.quote, x.refuse))} 条"))
    a = p.add_parser("publish")
    a.add_argument("--urgent", action="store_true")
    a.set_defaults(run=lambda x: print("已发 %s\n%s" % publish(x.urgent)))
    a = p.add_parser("rollback")
    a.add_argument("--to")
    a.add_argument("--quote", required=True)
    a.set_defaults(run=lambda x: print(f"已退回 {rollback(x.to, x.quote)}"))
    a = p.add_parser("show")
    a.add_argument("--json", action="store_true")
    a.set_defaults(run=show)
