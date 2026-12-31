#!/usr/bin/python3
"""The one bot list (config/bots.json) and its reader, lib/partnerlib/roster.py: every table the scripts used to keep
for themselves comes out of it, a bot added to it shows up in all of them, and a broken list stops everything
instead of silently dropping a bot. Offline: reads the list and a temp copy of it."""
import copy
import importlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
from partnerlib import roster  # noqa: E402

failures = []


def check(name, condition, detail=""):
    print("PASS" if condition else "FAIL", name, detail if not condition else "")
    if not condition:
        failures.append(name)


real = roster.read()
check("the list in the repository is valid and written the way bot-onboard writes it",
      (ROOT / "config/bots.json").read_text() == roster.text(real))

# --- the bots of 2026-12-31 keep exactly the values the scripts had in their own tables (commit 3c454b6)
push = roster.push_bots()
check("push table: the entries of the old BOTS, to the letter", all(push.get(k) == v for k, v in {
    "assistant": {"profile": "orca-assistant", "name": "Assistant", "chats": {"dm": "oc_49880fda30810a9e2affd9839fa01431"}},
    "ds": {"profile": "orca-ds", "name": "DigitalSurgery", "chats": {"dm": "oc_556fd09ba63c9fcf2ce5e2d06eeaf4be",
                                                                     "patrol": "oc_34ef6dec37e974f82e267cd790037b47"}},
    "aiinfra": {"profile": "orca-aiinfra", "name": "AIInfra", "chats": {"dm": "oc_83534349f1662f364a9b5d5c366d9db7"}},
    "cuhk-medair": {"profile": "medair", "name": "CUHK-Assistant", "user_profile": "medair",
                    "chats": {"dm": "oc_f8e31becfb05abe24d7382263dc01d4f"}},
    "medair": {"profile": "orca-medair", "name": "MedAir-Assistant", "user_profile": "medair",
               "chats": {"dm": "oc_1b18a125ab62c8176c87d164d368638a"}},
    "mail": {"profile": "orca-mail", "name": "Mail-Assistant", "chats": {"dm": "ou_c544329b2c951a04769cb13b54ab0180"}},
    "juan": {"profile": "orca-juan", "name": "Juan-Assistant", "other_tenant": True,
             "chats": {"dm": "oc_a0f92add780f9b8404db72ff4f5eabf9", "family": "oc_74caf309099a4b36d0fdcaac49e00211"}},
}.items()), push)
old_order = ["assistant", "ds", "tele", "aiinfra", "cuhk", "cuhk-medair", "medair", "mail", "juan"]
check("push table: the old order first, new bots after", list(push)[:9] == old_order, list(push))
check("log folders follow the push keys", list(roster.log_dirs().items())[:9] == [
    ("assistant", "assistant"), ("ds", "digitalsurgery"), ("tele", "telesurgery"), ("aiinfra", "aiinfra"),
    ("cuhk", "cuhk-assistant"), ("cuhk-medair", "cuhk-assistant"), ("medair", "medair-assistant"),
    ("mail", "mail-assistant"), ("juan", "juan-assistant")])
check("profiles: one bot with two apps has two; the old listing order is kept", list(roster.profiles().items())[:9] == [
    ("orca-assistant", "cli_ab950193c7fa1bf7"), ("orca-ds", "cli_ab957d04b0b81c16"), ("orca-tele", "cli_abaa677b30391c2f"),
    ("orca-aiinfra", "cli_abbcae0f49b95bfd"), ("orca-cuhk", "cli_abaa043eb6b91c0d"), ("orca-medair", "cli_abaa08e62ff95c1a"),
    ("medair", "cli_abaa0bfc04391bce"), ("orca-mail", "cli_aba8ddf7f5781bcb"), ("orca-juan", "cli_aba825e87ff85cdc")],
      roster.profiles())
who = roster.rules_who("<front>")
check("shared rules: folder -> key, world, extras", who["assistant"] == ("assistant", "<front>", ["assistant"])
      and who["aiinfra"] == ("aiinfra", "company", []) and who["cuhk-assistant"] == ("cuhk", "study", ["study"])
      and who["juan-assistant"] == ("juan", "life", []) and roster.other_owner_folders() == {"juan-assistant"}, who)
check("partner keys: company first, then the front desk (None), as before", list(roster.bot_world().items())[:8] == [
    ("ds", "company"), ("tele", "company"), ("aiinfra", "company"), ("assistant", None), ("cuhk", "study"),
    ("medair", "study"), ("mail", "life"), ("juan", "life")], roster.bot_world())
check("hand-over: every bot of Neal's but the front desk, in the old order", list(roster.hand_over().items())[:6] == [
    ("ds", "DigitalSurgery"), ("tele", "TeleSurgery"), ("aiinfra", "AIInfra"), ("cuhk", "CUHK-Assistant"),
    ("mail", "Mail-Assistant"), ("medair", "MedAir-Assistant")] and "juan" not in roster.hand_over()
      and "assistant" not in roster.hand_over(), roster.hand_over())
check("relay: Orca id prefix -> key, never another tenant's bot", list(roster.relay_keys().items())[:7] == [
    ("fa98bdd8", "assistant"), ("70ca692f", "ds"), ("f9638f83", "tele"), ("5556a332", "aiinfra"), ("1f17475a", "cuhk"),
    ("cd7d8fc5", "medair"), ("dbbe513a", "mail")] and "juan" not in roster.relay_keys().values())
board = roster.board_names()
check("board names in Neal's words; the exempt social app keeps its name; another tenant is skipped",
      (board["assistant"], board["ds"], board["cuhk-medair"], board["aiinfra"], board["social"])
      == ("总助理", "DS", "港中文助手", "AIInfra", "社交助手") and "juan" not in board and roster.board_skip() == {"juan"}, board)
check("company memory: who and which 项目", list(roster.company_who().items())[:4] == [
    ("ds", "DigitalSurgery"), ("tele", "TeleSurgery"), ("aiinfra", "AIInfra"), ("assistant", "Assistant")]
      and roster.company_projects()[:4] == ("数字外科", "远程手术", "AI 新基建", "CSR 通用"))
worlds = roster.memory_worlds()
check("memory: Dropbox worlds and the Feishu ones", worlds["个人"][:1] == ["mail-assistant"]
      and worlds["学业"][:2] == ["cuhk-assistant", "medair-assistant"] and worlds["家庭"] == ["juan-assistant"]
      and roster.memory_company()[:4] == ["assistant", "digitalsurgery", "telesurgery", "aiinfra"], worlds)
check("workspaces: first match wins, in the old order", roster.workspaces()[:7] == [
    ("telesurgery", "tele"), ("sentireecosystem", "ds"), ("digitalsurgery", "ds"), ("cuhk", "cuhk"), ("medair", "medair"),
    ("mail-assistant", "mail"), ("bots/aiinfra", "aiinfra")], roster.workspaces())
check("review finds each owner's folder", list(roster.folders().items())[:7] == [
    ("assistant", "assistant"), ("ds", "digitalsurgery"), ("tele", "telesurgery"), ("aiinfra", "aiinfra"),
    ("cuhk", "cuhk-assistant"), ("medair", "medair-assistant"), ("mail", "mail-assistant")])
folders, ids = roster.covered()
check("the exempt bot is accounted for, with its reason", "social-assistant" in folders
      and "c531dc67-1490-41fc-ac7b-2c6dd7ce8bd7" in ids and all(e["reason"].strip() for e in roster.exempt()))

# --- a new bot is added in one place and shows up everywhere
tmp = tempfile.TemporaryDirectory()
path = Path(tmp.name) / "bots.json"
more = copy.deepcopy(real)
more["bots"].append({"folder": "newbot", "key": "newbot", "name": "NewBot", "orca_id": "11111111-2222-4333-8444-555555555555",
                     "world": "company", "kind": "manager",
                     "apps": [{"key": "newbot", "profile": "orca-newbot", "app_id": "cli_0123456789abcdef", "chats": {"dm": "oc_newbot"}}],
                     "memory": "feishu", "company_project": "新项目", "workspaces": ["bots/newbot"]})
path.write_text(roster.text(more))
probe = """
import json, sys, importlib.machinery, importlib.util
sys.path.insert(0, sys.argv[1] + "/lib")
def load(name):
    l = importlib.machinery.SourceFileLoader(name.replace("-", "_"), sys.argv[1] + "/bin/" + name)
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader(l.name, l)); l.exec_module(m); return m
from partnerlib import change, job, review, state
fp = load("feishu-push")
out = dict(push=fp.BOTS.get("newbot"), log=fp.LOG_DIRS.get("newbot"), usage="|newbot" in fp.__doc__,
           rules=load("partner-rules").WHO.get("newbot"), profile=load("lark-bot-profiles").PROFILES.get("orca-newbot"),
           secrets=load("partner-secrets").PROFILES.get("orca-newbot"), relay=load("needs-you-relay").BOT_KEYS.get("11111111"),
           board=load("progress-board").NAMES.get("newbot"), overnight=load("overnight").NAMES.get("newbot"),
           company=load("company-memory").WHO.get("newbot"), projects=list(load("company-memory").PROJECTS),
           memory="newbot" in load("partner-memory").COMPANY, resume=load("resume-after-boot").bot_of("id::/x/.orca/bots/newbot/work"),
           world=state.BOT_WORLD.get("newbot"), allowed=change.allowed("newbot", "company") and not change.allowed("newbot", "life"),
           review=review.FOLDERS.get("newbot"), job=job.WHO.get("newbot"), job_doc="|newbot" in job.__doc__)
print(json.dumps(out, ensure_ascii=False))
"""
env = dict(os.environ, PARTNER_ROSTER=str(path), XDG_STATE_HOME=tmp.name + "/state", PARTNER_STATE=tmp.name + "/partner",
           PARTNER_FAKE=tmp.name + "/fake")
env.pop("SOCIAL_FEISHU_DM", None)
r = subprocess.run([sys.executable, "-c", probe, str(ROOT)], capture_output=True, text=True, env=env, timeout=120)
got = json.loads(r.stdout) if r.returncode == 0 else {}
check("the probe ran", r.returncode == 0, r.stderr[-400:])
check("one entry: it can push, has a profile and a log folder, and the usage names it",
      got.get("push") == {"profile": "orca-newbot", "name": "NewBot", "chats": {"dm": "oc_newbot"}} and got.get("log") == "newbot"
      and got.get("usage") and got.get("profile") == got.get("secrets") == "cli_0123456789abcdef", got)
check("one entry: shared rules, `partner` and its world", got.get("rules") == ["newbot", "company", []]
      and got.get("world") == "company" and got.get("allowed"), got)
check("one entry: relay, board, brief, review, hand-over", got.get("relay") == "newbot" and got.get("board") == "NewBot"
      and got.get("overnight") == "NewBot" and got.get("review") == "newbot" and got.get("job") == "交给 NewBot"
      and got.get("job_doc"), got)
check("one entry: company memory under its name and project, out of Dropbox, its folder is its workspace",
      got.get("company") == "NewBot" and got.get("projects", [])[-1:] == ["新项目"] and got.get("memory")
      and got.get("resume") == "newbot", got)
r = subprocess.run([sys.executable, str(ROOT / "bin/feishu-push"), "--as", "newbot", "--to", "dm", "--title", "新助手推卡预览",
                    "--text", "预览，不会发出", "--dry-run"], capture_output=True, text=True, env=env, timeout=60)
check("one entry: a card renders under its name", r.returncode == 0 and "NewBot ·" in r.stdout, (r.returncode, r.stderr[-200:]))


# --- a bot with no Feishu app yet (AIHome on 2026-12-31): on the list, cannot push, passed by quietly
quiet = copy.deepcopy(real)
quiet["bots"] = [b for b in quiet["bots"] if b["folder"] != "nofeishu"]
quiet["bots"].append({"folder": "nofeishu", "key": "nofeishu", "name": "NoFeishu", "orca_id": "22222222-2222-4333-8444-555555555555",
                      "world": "life", "kind": "manager", "apps": [], "memory": "个人", "workspaces": ["nofeishu-repo"]})
path.write_text(roster.text(quiet))
probe3 = probe.replace("newbot", "nofeishu").replace("11111111", "22222222").replace(
    "print(json.dumps(out", "out['unlinked'] = fp.roster.unlinked().get('nofeishu')\n"
    "out['resume'] = load('resume-after-boot').bot_of('id::/home/x/nofeishu-repo/wt')\n"
    "out['worlds'] = 'nofeishu' in load('partner-memory').WORLDS['个人']\nprint(json.dumps(out")
r = subprocess.run([sys.executable, "-c", probe3, str(ROOT)], capture_output=True, text=True, env=env, timeout=120)
got = json.loads(r.stdout) if r.returncode == 0 else {}
check("no Feishu app: the list takes it, and the scripts still load", r.returncode == 0 and got.get("unlinked") == "NoFeishu", r.stderr[-400:])
check("no Feishu app: no push entry, no profile, not in the usage, not relayed, not on the board",
      got and not any(got.get(k) for k in ("push", "log", "usage", "profile", "secrets", "relay", "board", "overnight", "company")), got)
check("no Feishu app: shared rules, `partner`, review, hand-over and memory work all the same",
      got.get("rules") == ["nofeishu", "life", []] and got.get("world") == "life" and got.get("review") == "nofeishu"
      and got.get("job") == "交给 NoFeishu" and got.get("worlds") and not got.get("memory"), got)
check("no Feishu app: it cannot be woken after a reboot, so its workers stay with the Assistant until it is linked",
      got.get("resume") == "assistant", got)
r = subprocess.run([sys.executable, str(ROOT / "bin/feishu-push"), "--as", "nofeishu", "--to", "dm", "--title", "新助手推卡预览",
                    "--text", "预览，不会发出", "--dry-run"], capture_output=True, text=True, env=env, timeout=60)
check("no Feishu app: pushing as it says 'not linked to Feishu yet' and names the command that fixes it",
      r.returncode == 1 and "not linked to Feishu yet" in r.stderr and "bot-onboard add NoFeishu" in r.stderr, (r.returncode, r.stderr[-300:]))
aihome = roster.by_folder("aihome")
check("AIHome is on the list (so it is not 'new'), in the life world, by-hand SOUL, with its repository",
      aihome is not None and aihome["world"] == "life" and aihome["kind"] == "manager" and aihome.get("soul") == "hand"
      and aihome["orca_id"] == "09ccf113-b8a2-4b4f-9657-0728a24dc46f" and "aihome" in roster.covered()[0]
      and aihome["orca_id"] in roster.covered()[1] and (aihome["apps"] or roster.unlinked().get("aihome") == "AIHome"), aihome)


# --- a broken list is refused, never half used
def broken(change, why):
    d = copy.deepcopy(real)
    change(d)
    try:
        roster.check(d)
    except roster.RosterError as e:
        return why in str(e)
    return False


def dup_key(d):
    d["bots"][2]["key"] = d["bots"][2]["apps"][0]["key"] = "ds"


check("refused: a key used twice", broken(dup_key, "used twice"))
check("refused: a bot without a Feishu app taking a key that is in use",
      broken(lambda d: d["bots"].append(dict(quiet["bots"][-1], key=d["bots"][1]["key"])), "used twice"))
check("refused: no DM", broken(lambda d: d["bots"][1]["apps"][0]["chats"].pop("dm"), "chats.dm"))
check("refused: a world that does not exist", broken(lambda d: d["bots"][1].update(world="work"), "world must be"))
check("refused: a kind that does not exist", broken(lambda d: d["bots"][1].update(kind="boss"), "kind must be"))
check("refused: the first app is not the bot's own key", broken(lambda d: d["bots"][1]["apps"][0].update(key="other"), "own key"))
check("refused: an exemption without its reason", broken(lambda d: d["exempt"][0].update(reason=" "), "needs the reason"))
check("refused: a bot both listed and exempt", broken(lambda d: d["exempt"].append({"folder": "aiinfra", "reason": "x"}), "used twice"))
check("refused: something that is not an app id", broken(lambda d: d["bots"][1]["apps"][0].update(app_id="secret"), "not a Feishu app id"))
bad = Path(tmp.name) / "bad.json"
bad.write_text("{not json")
r = subprocess.run([sys.executable, str(ROOT / "bin/feishu-push"), "--as", "ds", "--list-tasks"], capture_output=True, text=True,
                   env=dict(env, PARTNER_ROSTER=str(bad)), timeout=60)
check("a list that cannot be read stops the script with the reason", r.returncode != 0 and "is not valid JSON" in r.stderr, r.stderr[-300:])
r = subprocess.run([sys.executable, str(ROOT / "bin/partner-rules"), "check"], capture_output=True, text=True,
                   env=dict(env, PARTNER_ROSTER=str(Path(tmp.name) / "missing.json")), timeout=60)
check("a missing list stops the rules check: no bot is silently skipped", r.returncode != 0 and "cannot read the bot list" in r.stderr,
      r.stderr[-300:])
# --- a hand edit breaks the file: everything but the onboarding itself goes on with what git has
repo = Path(tmp.name) / "repo"
(repo / "config").mkdir(parents=True)
(repo / "config/bots.json").write_text(roster.text(real))
git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
for cmd in (["init", "-q"], ["add", "."], ["commit", "-qm", "list"]):
    subprocess.run([*git, *cmd], check=True, capture_output=True)
(repo / "config/bots.json").write_text(roster.text(real)[:-3])
probe2 = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom partnerlib import roster\n"
          "print(len(roster.bots()), roster._cache.get('broken', '')[:0] == '' and 'broken' in roster._cache)\n"
          "try:\n    roster.strict()\nexcept roster.RosterError as e:\n    print('strict refuses')\n")
r = subprocess.run([sys.executable, "-c", probe2, str(ROOT / "lib")], capture_output=True, text=True,
                   env=dict(env, PARTNER_ROSTER=str(repo / "config/bots.json")), timeout=60)
check("a broken file with a good one in git: scripts run on the committed list and say so; strict readers refuse",
      r.returncode == 0 and r.stdout.split() == [str(len(real["bots"])), "True", "strict", "refuses"]
      and "上次提交的版本" in r.stderr and "not valid JSON" in r.stderr, r.stdout + r.stderr[-300:])
check("no script keeps a table of its own any more", not [
    f.name for f in list((ROOT / "bin").iterdir()) + list((ROOT / "lib/partnerlib").glob("*.py"))
    if f.is_file() and f.name != "roster.py" and any(x in f.read_text(errors="ignore") for x in
                                                     ('"orca-tele"', '"digitalsurgery"', '"70ca692f"', "oc_556fd09ba63c9fcf2ce5e2d06eeaf4be"))])
importlib.reload(roster)

print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
