"""会后一问：会里可能出现的新承诺，傍晚列给你挑；不回就不记

  meet add --world W --meeting T --what … --owner neal|<name> --to … [--due 'YYYY-MM-DD'] [--said …]   a candidate the bot found
  meet ask [--world W]            the card text for today's candidates (numbers stay put); empty when there are none
  meet pick --numbers '1 3'|none --quote '…'    Neal's answer: the picked ones become commitments
  meet list [--json]
Candidates nobody answered are dropped after 24 h: no answer never means yes.
"""
import json
import re
import time

from . import state

DAY = 86400


def drop_old(s):
    for c in s.find("candidate", "asked"):
        if state.now() - c["asked_at"] > DAY:
            s.update(c, "expired", status="expired")
    for c in s.find("candidate", "new"):
        if state.now() - c["created"] > 2 * DAY:
            s.update(c, "expired", status="expired")


def add(world, meeting, what, owner, to, due=None, said=None, actor="bot"):
    if due and not re.fullmatch(r"\d{4}-\d\d-\d\d", due):
        raise state.Refused("日期写成 YYYY-MM-DD")
    with state.Store(world, actor) as s:
        for c in s.find("candidate", ("new", "asked", "taken", "refused")):
            if c["title"] == what.strip() and c["meeting"] == meeting:
                return c            # the same notes read twice
        return s.add("candidate", what, "new", meeting=meeting, owner=owner, to=to, due=due, said=said)


def today():
    """Every open candidate of the three worlds, numbered; numbers are kept once shown."""
    rows = []
    for w in state.WORLDS:
        with state.Store(w, "partner") as s:
            drop_old(s)
            rows += s.find("candidate", ("new", "asked"))
    used = {c["n"] for c in rows if c.get("n")}
    nxt = max(used, default=0)
    for c in sorted(rows, key=lambda c: c["created"]):
        if not c.get("n"):
            nxt += 1
            c["n"] = nxt
    return sorted(rows, key=lambda c: c["n"])


def ask(world=None):
    rows = [c for c in today() if not world or c["world"] == world]
    if not rows:
        return ""
    for c in rows:
        with state.Store(c["world"], "partner") as s:
            cur = s.get(c["id"])
            if cur["status"] == "new":
                s.update(cur, "asked", status="asked", n=c["n"], asked_at=state.now())
    lines = []
    for c in rows:
        who = "你" if c["owner"] == "neal" else c["owner"]
        lines.append(f"**{c['n']}.** {who} → {c['to']}：{c['title']}" + (f"（{c['due'][5:]} 前）" if c.get("due") else "")
                     + f"\n　来自「{c['meeting']}」")
    return "\n".join(lines) + "\n要记的回编号，比如「记 1 3」；都不记回「不记」。不回就不记。"


def pick(numbers, quote, actor="neal"):
    from . import commit
    if not (quote or "").strip():
        raise state.Refused("要附上 Neal 的原话")
    wanted = set() if numbers.strip() in ("none", "不记") else {int(x) for x in re.findall(r"\d+", numbers)}
    rows = [c for c in today() if c["status"] == "asked"]
    unknown = wanted - {c["n"] for c in rows}
    if unknown or (not wanted and numbers.strip() not in ("none", "不记")):
        raise state.Refused(f"没有这个编号：{'、'.join(map(str, sorted(unknown))) or numbers}")
    made = []
    for c in rows:
        if c["n"] in wanted:
            review = c.get("due") or time.strftime("%Y-%m-%d", time.localtime(state.now() + 7 * DAY))
            made.append(commit.new(c["world"], c["title"], owner=c["owner"], to=c["to"], review_on=review,
                                   turn="neal" if c["owner"] == "neal" else "other", source=f"会议「{c['meeting']}」"))
        with state.Store(c["world"], actor) as s:
            s.update(s.get(c["id"]), "picked" if c["n"] in wanted else "refused",
                     status="taken" if c["n"] in wanted else "refused", note=quote)
    return made


def register(sub):
    p = sub.add_parser("meet", help=__doc__.splitlines()[0]).add_subparsers(dest="cmd", required=True)
    a = p.add_parser("add")
    a.add_argument("--world", required=True)
    for f in ("meeting", "what", "owner", "to"):
        a.add_argument(f"--{f}", required=True)
    a.add_argument("--due")
    a.add_argument("--said", help="the sentence in the notes this comes from")
    a.set_defaults(run=lambda x: print(add(x.world, x.meeting, x.what, x.owner, x.to, x.due, x.said)["id"]))
    k = p.add_parser("ask")
    k.add_argument("--world")
    k.set_defaults(run=lambda x: print(ask(x.world)))
    q = p.add_parser("pick")
    q.add_argument("--numbers", required=True)
    q.add_argument("--quote", required=True)
    q.set_defaults(run=lambda x: print(f"记了 {len(pick(x.numbers, x.quote))} 条"))
    li = p.add_parser("list")
    li.add_argument("--json", action="store_true")
    li.set_defaults(run=lambda x: print(json.dumps(today(), ensure_ascii=False) if x.json else
                                        "\n".join(f"{c['n']}. {c['title']}（{c['status']}）" for c in today()) or "没有候选"))
