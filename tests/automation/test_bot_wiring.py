#!/usr/bin/python3
"""Every bot is listed by name in several scripts. A bot added to one table and not the others is half wired:
it can be told to push a card and has no profile, or its shared rules name a key that `partner` refuses.
This compares the tables with each other, then checks AIInfra (added 2026-12-31): company world, DM only.
Offline: only reads the tables; the one feishu-push call is a --dry-run that is refused before any card exists."""
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "bin"
tmp = tempfile.TemporaryDirectory()
os.environ["XDG_STATE_HOME"] = str(Path(tmp.name) / "state")
os.environ["PARTNER_STATE"] = str(Path(tmp.name) / "partner")
os.environ.pop("SOCIAL_FEISHU_DM", None)      # the opt-in personal app is wired by env, not by these tables
sys.path.insert(0, str(ROOT / "lib"))
from partnerlib import change, job, review, state  # noqa: E402

failures = []


def check(name, condition, detail=""):
    print("PASS" if condition else "FAIL", name, detail if not condition else "")
    if not condition:
        failures.append(name)


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(BIN / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


fp = load("feishu-push")
profiles = load("lark-bot-profiles").PROFILES
rules = load("partner-rules")
relay = load("needs-you-relay")
board = load("progress-board")
overnight = load("overnight")
company = load("company-memory")
memory = load("partner-memory")
secrets = load("partner-secrets")
resume = load("resume-after-boot")

# --- the tables agree with each other, for every bot
missing = {k: b["profile"] for k, b in fp.BOTS.items() if b["profile"] not in profiles}
check("every push key has a lark-cli profile in lark-bot-profiles", not missing, missing)
check("partner-secrets restores the same profiles", secrets.PROFILES == profiles,
      set(secrets.PROFILES) ^ set(profiles))
check("no two profiles share a Feishu app", len(set(profiles.values())) == len(profiles))
check("every push key has a log folder for its heartbeat", set(fp.LOG_DIRS) == set(fp.BOTS),
      set(fp.LOG_DIRS) ^ set(fp.BOTS))
check("every bot has a DM", all(b["chats"].get("dm", "")[:3] in ("oc_", "ou_") for b in fp.BOTS.values()))
dms = [b["chats"]["dm"] for b in fp.BOTS.values()]
check("no two bots share a DM", len(set(dms)) == len(dms))

# a bot the list holds without a Feishu app (apps: []) has rules and `partner`, and deliberately no push entry yet
waiting = set(fp.roster.unlinked())
check("a bot not linked to Feishu yet has no push entry, profile or log folder, and pushing as it is refused by name",
      not waiting & (set(fp.BOTS) | set(fp.LOG_DIRS)) and all(f"orca-{k}" not in profiles for k in waiting), waiting)
bad = {folder: key for folder, (key, world, _) in rules.WHO.items()
       if key not in waiting and (key not in fp.BOTS or fp.LOG_DIRS.get(key) != folder)}
check("shared rules: each folder's push key exists and points back at that folder", not bad, bad)
bad = {folder: (world, state.BOT_WORLD.get(key)) for folder, (key, world, _) in rules.WHO.items()
       if key not in state.BOT_WORLD or state.BOT_WORLD[key] not in (None, world)}
check("shared rules: the world written into a SOUL is the world `partner` allows that key", not bad, bad)
check("every key `partner` knows can push a card, or is on the list as not linked to Feishu yet",
      set(state.BOT_WORLD) - waiting <= set(fp.BOTS), set(state.BOT_WORLD) - waiting - set(fp.BOTS))
check("every bot with shared rules is known to `partner`",
      {key for key, _, _ in rules.WHO.values()} == set(state.BOT_WORLD),
      {key for key, _, _ in rules.WHO.values()} ^ set(state.BOT_WORLD))

bad = {i: k for i, k in relay.BOT_KEYS.items() if k not in fp.BOTS or fp.BOTS[k].get("other_tenant")}
check("needs-you-relay only relays for bots in Neal's Feishu that can push", not bad, bad)
mine = {k for k, b in fp.BOTS.items() if not b.get("other_tenant")}
check("needs-you-relay covers every one of Neal's bots (one id per bot name)",
      {fp.BOTS[k]["name"] for k in mine} == {fp.BOTS[k]["name"] for k in relay.BOT_KEYS.values()},
      {fp.BOTS[k]["name"] for k in mine} ^ {fp.BOTS[k]["name"] for k in relay.BOT_KEYS.values()})
check("progress board names every bot it may show", mine - board.SKIP <= set(board.NAMES),
      mine - board.SKIP - set(board.NAMES))
check("overnight names every bot", set(fp.BOTS) <= set(overnight.NAMES), set(fp.BOTS) - set(overnight.NAMES))

company_keys = {k for k, w in state.BOT_WORLD.items() if w == "company"}
company_folders = {fp.LOG_DIRS[k] for k in company_keys}
check("company bots write company memory under their own name",
      all(company.WHO.get(k) == fp.BOTS[k]["name"] for k in company_keys),
      {k: company.WHO.get(k) for k in company_keys})
check("company bots' memory stays out of Dropbox",
      company_folders <= set(memory.COMPANY) and not company_folders & {b for bots in memory.WORLDS.values() for b in bots},
      company_folders - set(memory.COMPANY))
home = {**{k: fp.roster.by_key(k)["folder"] for k in waiting}, **fp.LOG_DIRS}
bad = {k: review.FOLDERS.get(k) for k in change.BOTS if review.FOLDERS.get(k) != home[k]}
check("same-model review finds each owner's home folder", not bad, bad)
check("the Assistant can hand a job to every other bot of Neal's",
      set(change.BOTS) - {"assistant"} <= set(job.WHO), set(change.BOTS) - {"assistant"} - set(job.WHO))

# --- AIInfra: company world, reports to Neal's DM only
a = fp.BOTS.get("aiinfra") or {}
check("AIInfra pushes as its own app", a.get("profile") == "orca-aiinfra" and a.get("name") == "AIInfra"
      and profiles.get("orca-aiinfra", "").startswith("cli_"))
check("AIInfra has a DM and no group", set(a.get("chats", {})) == {"dm"} and a["chats"]["dm"].startswith("oc_"))
check("AIInfra is not another tenant's bot and borrows no user profile",
      not a.get("other_tenant") and not a.get("user_profile"))
check("AIInfra's shared rules: push key aiinfra, world company, no extras",
      rules.WHO.get("aiinfra") == ("aiinfra", "company", []))
body = rules.body("aiinfra")
check("AIInfra's rules name its own key and world", "`--world company`" in body and "`--as aiinfra`" in body
      and "--by aiinfra --world company" in body and "{{" not in body)
check("AIInfra works in the company world only", change.allowed("aiinfra", "company")
      and not change.allowed("aiinfra", "study") and not change.allowed("aiinfra", "life"))
check("its questions are relayed under its own key", relay.BOT_KEYS.get("5556a332") == "aiinfra")
check("the board and the brief show it by name", board.NAMES.get("aiinfra") == "AIInfra"
      and overnight.NAMES.get("aiinfra") == "AIInfra")
check("work cut off in its own folder is its own; the hand-over material in DigitalSurgery's folder stays there",
      resume.bot_of("id::/home/nealzhang/.orca/bots/aiinfra/work/x") == "aiinfra"
      and resume.bot_of("id::/home/nealzhang/.orca/bots/digitalsurgery/work/ai-infra-q1/aiinfra-handoff") == "ds")
check("every workspace owner can be woken", {b for _, b in resume.WORKSPACE_BOT} <= set(fp.BOTS))
r = subprocess.run([sys.executable, str(BIN / "feishu-push"), "--as", "aiinfra", "--to", "patrol", "--text", "内部进展",
                    "--dry-run"], capture_output=True, text=True, timeout=60)
check("a card for a group it does not have is refused", r.returncode != 0 and "patrol" in r.stderr + r.stdout,
      (r.returncode, (r.stderr or r.stdout)[-200:]))
r = subprocess.run([sys.executable, str(BIN / "feishu-push"), "--as", "aiinfra", "--to", "dm", "--title", "新基建接入预览",
                    "--text", "预览，不会发出", "--dry-run"], capture_output=True, text=True, timeout=60)
check("a DM card renders under its name", r.returncode == 0 and "AIInfra ·" in r.stdout, (r.returncode, r.stderr[-200:]))

print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
