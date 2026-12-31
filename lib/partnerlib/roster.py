"""The one list of bots: config/bots.json, and every per-bot table the scripts used to keep for themselves.

On 2026-12-31 a new bot (AIInfra) had none of the shared rules and nobody noticed: a dozen scripts each listed the
bots by name and skipped whoever was missing. Now each of them asks here, so a bot is added in one place
(bin/bot-onboard add writes the entry) and bin/partner-rules check reports a bot that is on no list.

Reading only needs the standard library and no other partnerlib module, so anything may import it.
PARTNER_ROSTER=<file> points tests at their own list.
"""
import json
import os
import re
import sys
from pathlib import Path

PATH = Path(os.environ.get("PARTNER_ROSTER") or Path(__file__).resolve().parents[2] / "config/bots.json")
WORLDS = ("company", "study", "life")
KINDS = ("manager", "assistant")
MEMORY_WORLDS = ("个人", "学业", "家庭")           # Dropbox world folders; "feishu" = the company Base, never Dropbox
MEMORY_OF = {"company": "feishu", "study": "学业", "life": "个人"}   # where a new bot of that world keeps its memory
KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")
_cache = {}


class RosterError(Exception):
    """config/bots.json is missing or wrong. Nothing may guess: a bot left out is a bot without rules."""


def check(data):
    """Raise RosterError on the first thing a script could trip over; returns data."""
    def need(ok, what):
        if not ok:
            raise RosterError(f"{PATH}: {what}")
    need(isinstance(data, dict) and isinstance(data.get("bots"), list) and data["bots"], "needs a non-empty \"bots\" list")
    seen = {"folder": set(), "key": set(), "profile": set(), "app_id": set(), "orca_id": set()}

    def once(kind, value, who):
        need(value not in seen[kind], f"{who}: {kind} {value!r} is used twice")
        seen[kind].add(value)
    for b in data["bots"]:
        who = b.get("folder") or "?"
        for f in ("folder", "key", "name", "orca_id", "kind", "memory"):
            need(isinstance(b.get(f), str) and b[f], f"{who}: needs {f}")
        need(re.fullmatch(r"[A-Za-z0-9._-]+", b["folder"]), f"{who}: folder must be a plain folder name")
        need(KEY.fullmatch(b["key"]), f"{who}: key {b['key']!r} must be lower-case letters, digits and -")
        need(b.get("world") in (*WORLDS, None), f"{who}: world must be one of {WORLDS} or null (front desk)")
        need(b["kind"] in KINDS, f"{who}: kind must be one of {KINDS}")
        need(b["memory"] in ("feishu", *MEMORY_WORLDS), f"{who}: memory must be feishu or one of {MEMORY_WORLDS}")
        need(isinstance(b.get("apps"), list), f"{who}: needs apps (an empty list while no Feishu app is linked)")
        if b["apps"]:
            need(b["apps"][0].get("key") == b["key"], f"{who}: its first app must carry the bot's own key")
        else:
            once("key", b["key"], who)                 # not linked to Feishu yet: the key is still its own
        once("folder", b["folder"], who)
        once("orca_id", b["orca_id"], who)
        for a in b["apps"]:
            for f in ("key", "profile", "app_id"):
                need(isinstance(a.get(f), str) and a[f], f"{who}: every app needs {f}")
            need(KEY.fullmatch(a["key"]), f"{who}: app key {a['key']!r} must be lower-case letters, digits and -")
            need(re.fullmatch(r"cli_[a-z0-9]+", a["app_id"]), f"{who}: app_id {a['app_id']!r} is not a Feishu app id")
            chats = a.get("chats")
            need(isinstance(chats, dict) and str(chats.get("dm", ""))[:3] in ("oc_", "ou_"),
                 f"{who}: app {a['key']} needs chats.dm (an oc_ chat id or the owner's ou_ id)")
            need(all(isinstance(c, str) and c[:3] in ("oc_", "ou_") for c in chats.values()), f"{who}: chats must be oc_/ou_ ids")
            for kind in ("key", "profile", "app_id"):
                once(kind, a[kind], who)
        need(all(isinstance(x, str) and x for x in b.get("workspaces", [])), f"{who}: workspaces must be path fragments")
        need(all(isinstance(x, str) for x in b.get("rules_extra", [])), f"{who}: rules_extra must be names of extra parts")
    for e in data.get("exempt", []):
        need(isinstance(e.get("folder"), str) and e["folder"], "every exempt entry needs folder")
        need(isinstance(e.get("reason"), str) and e["reason"].strip(), f"exempt {e['folder']}: needs the reason")
        once("folder", e["folder"], "exempt " + e["folder"])
        if e.get("orca_id"):
            once("orca_id", e["orca_id"], "exempt " + e["folder"])
        if e.get("key"):
            once("key", e["key"], "exempt " + e["folder"])
    need(isinstance(data.get("listing_order", {}), dict), "listing_order must be an object")
    return data


def read(path=None):
    """The checked list, straight from the file (no cache): what bin/bot-onboard edits."""
    path = Path(path or PATH)
    try:
        return check(json.loads(path.read_text()))
    except OSError as e:
        raise RosterError(f"cannot read the bot list {path}: {e}") from None
    except ValueError as e:
        raise RosterError(f"{path} is not valid JSON: {e}") from None


def committed():
    """The list as git last had it, or None. Only for the day the file on disk is broken (a hand edit gone wrong)."""
    import subprocess
    try:
        p = subprocess.run(["git", "-C", str(PATH.parent), "show", f"HEAD:./{PATH.name}"],
                           capture_output=True, text=True, timeout=20)
        return check(json.loads(p.stdout)) if p.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError, RosterError):
        return None


def data():
    """The list every table below is made from. Every push and every job of the 5-minute tick read it, so one
    bad comma must not stop them all: a broken file is replaced by the last committed one, with a warning on stderr.
    read() never does that, so bin/bot-onboard check (and with it selfcheck and the tick's own job) keeps failing
    until the file is mended."""
    if "data" not in _cache:
        try:
            _cache["data"] = read()
        except RosterError as e:
            last = committed()
            if last is None:
                raise
            print(f"⚠ bot 名单读不了，先按上次提交的版本跑（修好之前 bin/bot-onboard check 会一直报）：{e}", file=sys.stderr)
            _cache["data"], _cache["broken"] = last, str(e)
    return _cache["data"]


def strict():
    """For whoever edits the list or vouches for it: the file on disk or RosterError, never the committed stand-in."""
    _cache.clear()
    _cache["data"] = read()
    return _cache["data"]


def text(d):
    """How the file is written, so a later edit by bin/bot-onboard changes only the lines it means to."""
    return json.dumps(d, ensure_ascii=False, indent=1) + "\n"


def bots():
    return data()["bots"]


def exempt():
    return data().get("exempt", [])


def mine():
    """Neal's own bots: everything but a bot that lives in someone else's Feishu."""
    return [b for b in bots() if not b.get("other_tenant")]


def apps():
    """Every (bot, app) in file order: one push key each."""
    return [(b, a) for b in bots() for a in b["apps"]]


def ordered(kind, keys):
    """Some listings have always had their own order (history, or first match wins). Keep it; new bots follow."""
    keys = list(keys)
    first = [k for k in data().get("listing_order", {}).get(kind, []) if k in keys]
    return first + [k for k in keys if k not in first]


def by_key(key):
    """The bot that owns this push key (its own or a second app's), or None."""
    return next((b for b, a in apps() if a["key"] == key), None) or next((b for b in bots() if b["key"] == key), None)


def by_folder(folder):
    return next((b for b in bots() if b["folder"] == folder), None)


# ---------------------------------------------------------------- the tables, as each script has always had them

def push_bots():
    """bin/feishu-push BOTS: push key -> lark-cli profile, display name, chats it may post to."""
    out = {}
    for b, a in apps():
        entry = {"profile": a["profile"], "name": b["name"]}
        if a.get("user_profile"):
            entry["user_profile"] = a["user_profile"]
        if b.get("other_tenant"):
            entry["other_tenant"] = True
        entry["chats"] = dict(a["chats"])
        out[a["key"]] = entry
    return out


def log_dirs():
    """push key -> the bot's folder under ~/.orca/bots (its Claude log folder is named after it)."""
    return {a["key"]: b["folder"] for b, a in apps()}


def names():
    """push key -> the name Orca shows."""
    return {a["key"]: b["name"] for b, a in apps()}


def keys():
    """One push key per bot that can push, in file order: what `--as` takes for the bot itself."""
    return [b["key"] for b in bots() if b["apps"]]


def unlinked():
    """push key -> name of bots that have no Feishu app yet. They are on the list (rules, partner, memory), but
    nothing can be sent as them: feishu-push says so, the relay and the board pass them by."""
    return {b["key"]: b["name"] for b in bots() if not b["apps"]}


def profiles():
    """lark-cli profile -> Feishu app id."""
    table = {a["profile"]: a["app_id"] for _, a in apps()}
    return {p: table[p] for p in ordered("profiles", table)}


def rules_who(front_desk_world):
    """bin/partner-rules WHO: folder -> (push key, world written into the rules, extra parts)."""
    return {b["folder"]: (b["key"], b["world"] or front_desk_world, list(b.get("rules_extra", []))) for b in bots()}


def other_owner_folders():
    return {b["folder"] for b in bots() if b.get("other_tenant")}


def bot_world():
    """lib/partnerlib/state BOT_WORLD: push key -> world; None is the front desk, which must say which."""
    table = {b["key"]: b["world"] for b in bots()}
    return {k: table[k] for k in ordered("partner", table)}


def folders():
    """push key -> home folder, for Neal's own bots (same-model review looks for the owner's Home there)."""
    return {b["key"]: b["folder"] for b in mine()}


def hand_over():
    """Who the front desk can give a job to: push key -> name, every one of Neal's bots but the front desk."""
    table = {b["key"]: b["name"] for b in mine() if b["world"]}
    return {k: table[k] for k in ordered("job", table)}


def relay_keys():
    """bin/needs-you-relay BOT_KEYS: first 8 characters of the Orca bot id -> push key, Neal's own bots only."""
    return {b["orca_id"][:8]: b["key"] for b in mine() if b["apps"]}


def board_names():
    """bin/progress-board NAMES: how the overview card calls whoever works on a task, in Neal's words."""
    out = {a["key"]: b.get("board_name") or b["name"] for b, a in apps() if not b.get("other_tenant")}
    out.update({e["key"]: e.get("board_name") or e.get("name") or e["key"] for e in exempt() if e.get("key")})
    return out


def board_skip():
    return {a["key"] for b, a in apps() if b.get("other_tenant")}


def company():
    """Bots that write the company memory Base, in the order that Base's tool has always listed them."""
    table = {b["key"]: b for b in bots() if b.get("company_project")}
    return [table[k] for k in ordered("company_memory", table)]


def company_who():
    return {b["key"]: b["name"] for b in company()}


def company_projects():
    return tuple(dict.fromkeys(b["company_project"] for b in company()))


def memory_worlds():
    """bin/partner-memory WORLDS: Dropbox world folder -> bot folders whose memory syncs there."""
    return {w: [b["folder"] for b in bots() if b["memory"] == w] for w in MEMORY_WORLDS}


def memory_company():
    """Bot folders whose memory goes to Feishu, never to Dropbox."""
    return [b["folder"] for b in bots() if b["memory"] == "feishu"]


def workspaces():
    """bin/resume-after-boot WORKSPACE_BOT: (worktree path fragment, push key), first match wins. A bot without a
    Feishu app cannot be woken, so until it has one its workers stay with the default (the Assistant)."""
    table = {b["key"]: b.get("workspaces", []) for b in bots() if b.get("workspaces") and b["apps"]}
    return [(frag, k) for k in ordered("workspaces", table) for frag in table[k]]


def covered():
    """Folders and Orca ids that are accounted for: on the list, or exempt with a reason."""
    listed = bots() + exempt()
    return {x["folder"] for x in listed}, {x["orca_id"] for x in listed if x.get("orca_id")}
