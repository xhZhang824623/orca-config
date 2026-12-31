"""A whole pretend machine for the bot-onboarding tests: bot folders, the bot list, Orca's bots.list, Orca's Feishu
state, a stand-in `orca` and `lark-cli`, and copies of the docs the onboarding edits. Nothing real is read or written:
every path the code under test uses is pointed into one temp folder by the environment `Sandbox.env` holds.
(Not a test itself; tests/automation/test_bot_onboard.py and the demo in docs use it.)"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "bin"
# a freshly created bot, the way Orca writes its SOUL.md (13 lines; modelled on AIInfra's on 2026-12-31)
NEW_SOUL = """# DataPlatform

你是公司数据平台项目经理，负责跨业务的数据接入标准、存储分层和数据质量看板，各业务的接入由各自的开发经理负责。

## How I work

- Watches: 关注数据接入的延迟、质量问题单和各业务的接入进度。
- Does: 首次接手只读资料，梳理下一步设计和待定项。实施、真实数据使用、外发和上线均需另行授权。
- Reports: 用简短中文向 Neal 私下报告，不向群聊发送内部进展。

## Never

- Change anything (comments, labels, pull requests, posts anywhere but here) until my owner says I can. I start by reading and reporting only.
"""
FAKE_ORCA = r'''#!/usr/bin/python3
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
with open(os.path.join(here, "orca-calls.jsonl"), "a") as f:
    f.write(json.dumps(args, ensure_ascii=False) + "\n")
fail = os.path.join(here, "orca-fail")
if os.path.exists(fail) and open(fail).read().strip() in " ".join(args):
    sys.stderr.write("stub: Orca refused\n"); sys.exit(1)
if args[:2] == ["automations", "list"]:
    autos = json.load(open(os.path.join(here, "automations.json")))
    print(json.dumps({"ok": True, "result": {"automations": autos}}))
elif args[:2] == ["automations", "create"]:
    autos = json.load(open(os.path.join(here, "automations.json")))
    bots = json.load(open(os.path.join(here, "orca-bots.json")))["bots"]
    name = args[args.index("--bot") + 1]
    autos.append({"name": args[args.index("--name") + 1], "rrule": args[args.index("--trigger") + 1],
                  "prompt": args[args.index("--prompt") + 1],
                  "bot": {"botId": next(b["id"] for b in bots if b["name"] == name)}})
    json.dump(autos, open(os.path.join(here, "automations.json"), "w"), ensure_ascii=False)
    print("created")
elif args[:2] == ["bot", "set"]:
    path = os.path.join(here, "orca-bots.json")
    data = json.load(open(path))
    b = next(b for b in data["bots"] if b["name"] == args[args.index("--bot") + 1])
    b["agent"] = "claude"
    b["launch"] = {"model": args[args.index("--model") + 1], "options": {"effort": args[args.index("--effort") + 1]}}
    json.dump(data, open(path, "w"), ensure_ascii=False)
    print("ok")
else:
    print("ok")
'''
FAKE_LARK = r'''#!/usr/bin/python3
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
with open(os.path.join(here, "lark-calls.jsonl"), "a") as f:
    f.write(json.dumps(args, ensure_ascii=False) + "\n")
if args[:2] == ["base", "+field-get"]:
    table, field = args[args.index("--table-id") + 1], args[args.index("--field-id") + 1]
    options = json.load(open(os.path.join(here, "base-options.json")))
    names = options["project"] if field == "项目" else options["name"]
    print(json.dumps({"ok": True, "data": {"field": {"id": "fld" + str(abs(hash(table + field)) % 9999), "name": field,
          "type": "select", "multiple": False, "options": [{"name": n, "hue": "Blue"} for n in names]}}}, ensure_ascii=False))
else:
    print(json.dumps({"ok": False, "error": "the stand-in lark-cli only reads fields"}))
    sys.exit(1)
'''

# folders, keys and Feishu apps the tests invent for bots "Neal has just created"
MADE_UP = {"dataplatform", "reading-assistant", "reading", "noapp", "ds", "second", "leftover"}
MADE_UP_APPS = {"cli_a1b2c3d4e5f60789", "cli_feedfacefeedface", "cli_00000000000000aa", "cli_00000000000000bb", "cli_00000000000000cc"}


class Sandbox:
    def __init__(self, tmp, now="2027-01-05 10:00"):
        self.tmp = tmp = Path(tmp)
        self.bots, self.centre, self.stubs = tmp / "bots", tmp / "centre", tmp / "stubs"
        for d in (self.bots, self.centre / "config", self.centre / "docs", self.centre / "automations", self.stubs):
            d.mkdir(parents=True)
        self.roster = self.centre / "config/bots.json"
        shutil.copy(ROOT / "config/bots.json", self.roster)
        shutil.copy(ROOT / "docs/REBUILD.md", self.centre / "docs/REBUILD.md")
        shutil.copy(ROOT / "automations/company-distill.md", self.centre / "automations/company-distill.md")
        self.fake = tmp / "outside.jsonl"
        self.env = dict(os.environ, PARTNER_BOTS=str(self.bots), PARTNER_ROSTER=str(self.roster),
                        PARTNER_ORCA_BOTS=str(self.stubs / "orca-bots.json"), PARTNER_LARK_STATE=str(self.stubs / "lark-state.json"),
                        PARTNER_ONBOARD_DOCS=str(self.centre), PARTNER_STATE=str(tmp / "partner"), PARTNER_FAKE=str(self.fake),
                        PARTNER_NOW=now, XDG_STATE_HOME=str(tmp / "state"), PARTNER_ORCA_CLI=str(self.stubs / "orca"),
                        PARTNER_LARK_CLI=str(self.stubs / "lark-cli"))
        self.env.pop("SOCIAL_FEISHU_DM", None)
        data = json.loads(self.roster.read_text())
        # the day a real bot takes one of the made-up names below, the pretend machine simply does not have it
        data["bots"] = [b for b in data["bots"] if b["folder"] not in MADE_UP and b["key"] not in MADE_UP - {"ds"}
                        and not any(a["app_id"] in MADE_UP_APPS for a in b["apps"])]
        data["exempt"] = [e for e in data.get("exempt", []) if e["folder"] not in MADE_UP]
        self.roster.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        launch = {"model": "claude-fable-5-2", "options": {"effort": "high"}}
        fleet = []
        for b in data["bots"]:
            (self.bots / b["folder"]).mkdir()
            (self.bots / b["folder"] / "SOUL.md").write_text(f"# {b['name']}\n\n样本助手。\n\n## Never\n\n- 样本。\n")
            fleet.append({"id": b["orca_id"], "name": b["name"], "folder": b["folder"], "agent": "claude", "launch": launch,
                          "larkApps": [{"appId": a["app_id"], "botName": b["name"], "ownerOpenId": "ou_owner"} for a in b["apps"]]})
        for e in data["exempt"]:
            (self.bots / e["folder"]).mkdir()
            (self.bots / e["folder"] / "SOUL.md").write_text(f"# {e['name']}\n\n样本。\n")
            fleet.append({"id": e["orca_id"], "name": e["name"], "folder": e["folder"], "agent": "claude", "launch": launch, "larkApps": []})
        self.fleet = fleet
        self.save_fleet()
        (self.stubs / "lark-state.json").write_text(json.dumps({"seenPeople": []}))
        (self.stubs / "automations.json").write_text(json.dumps([
            {"name": "公司记忆沉淀（每晚 21:30）", "rrule": "FREQ=DAILY;BYHOUR=21;BYMINUTE=30", "bot": {"botId": "70ca692f-0841-460e-a133-e5d0936b5c31"}},
            {"name": "公司记忆沉淀（每晚 21:50）", "rrule": "FREQ=DAILY;BYHOUR=21;BYMINUTE=50", "bot": {"botId": "fa98bdd8-0903-4393-936d-ebddb1f6c66d"}},
        ], ensure_ascii=False))
        (self.stubs / "base-options.json").write_text(json.dumps(
            {"project": ["数字外科", "远程手术", "CSR 通用", "AI 新基建"], "name": ["DigitalSurgery", "TeleSurgery", "Assistant", "Neal", "AIInfra"]},
            ensure_ascii=False))
        for name, body in (("orca", FAKE_ORCA), ("lark-cli", FAKE_LARK)):
            (self.stubs / name).write_text(body)
            (self.stubs / name).chmod(0o755)
        r = self.run("partner-rules", "apply")
        assert r.returncode == 0, r.stdout + r.stderr

    def save_fleet(self):
        (self.stubs / "orca-bots.json").write_text(json.dumps({"bots": self.fleet}, ensure_ascii=False))

    def fleet_now(self):
        """Orca's bots as the stand-in CLI left them (it applies `bot set`)."""
        return json.loads((self.stubs / "orca-bots.json").read_text())["bots"]

    def new_bot(self, name="DataPlatform", folder="dataplatform", soul=NEW_SOUL, app="cli_a1b2c3d4e5f60789", seen=True,
                agent="claude", launch=None, bot_id=None):
        """Neal creates a bot in Orca, links its Feishu app and (seen=True) has written to it once."""
        bot_id = bot_id or f"0a0a0a0a-0000-4000-8000-{abs(hash(folder)) % 10**12:012d}"
        if soul is not None:
            (self.bots / folder).mkdir(exist_ok=True)
            (self.bots / folder / "SOUL.md").write_text(soul)
        self.fleet = self.fleet_now()
        self.fleet.append({"id": bot_id, "name": name, "folder": folder, "agent": agent, "launch": launch or {},
                           "larkApps": [{"appId": app, "botName": name, "ownerOpenId": f"ou_{folder}"}] if app else []})
        self.save_fleet()
        if seen and app:
            self.seen(app, folder)
        return bot_id

    def seen(self, app, folder):
        path = self.stubs / "lark-state.json"
        data = json.loads(path.read_text())
        data["seenPeople"].append({"appId": app, "openId": f"ou_{folder}", "dmChatId": f"oc_{folder}"})
        path.write_text(json.dumps(data))

    def run(self, tool, *args, env=None):
        return subprocess.run([sys.executable, str(BIN / tool), *args], capture_output=True, text=True, timeout=300,
                              env=dict(self.env, **(env or {})))

    def tick(self, *args):
        """What partner-tick runs every 5 minutes for this job."""
        return self.run("partner", "onboard", "check", *args)

    def outside(self, kind=None):
        """What would have left the machine (cards, edits), newest last."""
        if not self.fake.exists():
            return []
        rows = [json.loads(x) for x in self.fake.read_text().splitlines()]
        return [r for r in rows if not kind or r["kind"] == kind]

    def calls(self, which="orca"):
        path = self.stubs / f"{which}-calls.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def soul(self, folder):
        return (self.bots / folder / "SOUL.md").read_text()

    def listed(self):
        return json.loads(self.roster.read_text())

    def record(self, folder):
        try:
            return json.loads((self.tmp / "partner/onboard.json").read_text())["bots"].get(folder, {})
        except OSError:
            return {}
