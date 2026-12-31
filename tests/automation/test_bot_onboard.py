#!/usr/bin/python3
"""Onboarding a new bot: bin/bot-onboard (detect, add, exempt, check) and the tick's `partner onboard check`.
On 2026-12-31 AIInfra was created and ran without any shared rules; nothing noticed. Now a bot that is on no list is
reported, gets the safe part at once, costs Neal one card, and is onboarded when he has answered.
Everything runs in a pretend machine (onboard_sandbox.py): temp folders, a stand-in Orca and lark-cli, simulated sends."""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from onboard_sandbox import NEW_SOUL, ROOT, Sandbox  # noqa: E402

failures = []
tmp = tempfile.TemporaryDirectory()
n = [0]


def check(name, condition, detail=""):
    print("PASS" if condition else "FAIL", name, str(detail)[:700] if not condition else "")
    if not condition:
        failures.append(name)


def box(**kw):
    n[0] += 1
    return Sandbox(Path(tmp.name) / f"w{n[0]}", **kw)


def digest(folder):
    """Every file under a folder -> its hash: to show that a run changed nothing."""
    return {str(f.relative_to(folder)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(Path(folder).rglob("*")) if f.is_file()}


def said(r):
    return r.stdout + r.stderr


def titles(b):
    return [(c["card"].get("header") or {}).get("title", {}).get("content", "") for c in b.outside("card")]


# ================= nothing new: quiet
b = box()
r = b.tick()
check("no new bot: the tick's check says so and sends nothing", r.returncode == 0 and "都在名单上或已豁免" in r.stdout
      and not b.outside(), said(r))
check("no new bot: detect lists nothing; the exempt bot is not reported", "没有名单外的 bot" in b.run("bot-onboard", "detect").stdout
      and b.run("bot-onboard", "check").returncode == 0 and b.run("partner-rules", "check").returncode == 0)

# ================= state 1: newly found
b.new_bot(launch={"model": "claude-opus-5-6", "options": {"effort": "medium"}})
before = digest(b.bots)
r = b.run("bot-onboard", "detect")
check("detect: names the bot Orca has and the list does not, with a suggestion from its own purpose",
      r.returncode == 0 and "DataPlatform\tdataplatform\tOrca 里有\t建议 --world company --kind manager" in r.stdout, said(r))
r = b.run("partner-rules", "check")
check("rules check: a bot on no list is a problem, by name, exit 1 (it used to be skipped)", r.returncode == 1
      and "DataPlatform：Orca 里有，但不在 bot 名单" in r.stdout and "每个助手都是最新的" not in r.stdout, said(r))
r = b.run("bot-onboard", "check")
check("bot-onboard check (what selfcheck runs): the same, exit 1", r.returncode == 1 and "DataPlatform" in r.stdout, said(r))
r = b.tick("--dry-run")
check("tick --dry-run: says the three things it would do and changes nothing", r.returncode == 0
      and "会执行 orca bot set --bot DataPlatform --model claude-fable-5-2 --effort high" in r.stdout
      and "临时规则：会加进 SOUL.md" in r.stdout and "会发一张决策卡" in r.stdout and "option: 1A*|公司" in r.stdout
      and "option: 2A*|项目经理" in r.stdout and digest(b.bots) == before and not b.outside() and not b.calls(), said(r))
r = b.tick()
soul = b.soul("dataplatform")
check("new: the model is set at once, from the values model-policy uses", r.returncode == 0
      and ["bot", "set", "--bot", "DataPlatform", "--model", "claude-fable-5-2", "--effort", "high"] in b.calls(), b.calls())
check("new: a marked block of temporary rules is in its SOUL.md, in front of Never", "<!-- 接入中：" in soul
      and "只读和汇报，不改任何东西" in soul and "udevadm trigger" in soul and "--cap-add NET_ADMIN" in soul
      and soul.index("<!-- 接入中结束 -->") < soul.index("## Never"), soul[-900:])
check("new: its own words are all still there", all(line in soul for line in NEW_SOUL.splitlines() if line.strip()))
kept = list((b.tmp / "state/bot-onboard/backups").glob("*-dataplatform/SOUL.md"))
check("new: the file as it was is kept under the state folder first", len(kept) == 1 and kept[0].read_text() == NEW_SOUL, kept)
cards = b.outside("card")
check("new: exactly one card, from the Assistant, in Neal's DM with it", len(cards) == 1 and cards[0]["bot"] == "Assistant"
      and cards[0]["chat"] == "oc_49880fda30810a9e2affd9839fa01431" and titles(b) == ["🔶 新助手接入：DataPlatform"], titles(b))
text = json.dumps(cards[0]["card"], ensure_ascii=False)
check("the card asks the two things, with a recommended answer for each, and shows the bot's own purpose",
      "属于哪个世界" in text and "是项目经理还是助手" in text and "**A ★ 建议** · 公司" in text and "**A ★ 建议** · 项目经理" in text
      and "学习：" in text and "生活：" in text and "助手：保留现有规则" in text and "你是公司数据平台项目经理" in text, text[:900])
task = json.loads((b.tmp / "state/feishu-push/tasks/assistant__onboard-dataplatform.json").read_text())
check("the card is an ordinary open question of the Assistant (task onboard-<key>): quiet hours and merging stay feishu-push's",
      task["state"] == "decide" and len(task["questions"]) == 2 and not task.get("default_ts"), task.get("state"))
check("other bots' SOUL.md files were not touched", {k: v for k, v in digest(b.bots).items() if not k.startswith("dataplatform/")}
      == {k: v for k, v in before.items() if not k.startswith("dataplatform/")})

# ================= state 2: asked, not answered
for _ in range(3):
    r = b.tick()
check("asked: later ticks wait, send nothing more, change nothing more", r.returncode == 0 and "还没答，不重复发卡" in r.stdout
      and len(b.outside("card")) == 1 and b.soul("dataplatform") == soul and len([c for c in b.calls() if c[:2] == ["bot", "set"]]) == 1,
      (said(r), titles(b)))
check("asked: the checks still report it, and say Neal has been asked", "已发卡问 Neal，等他回答" in b.run("partner-rules", "check").stdout)
check("asked: status says where it stands", "不在名单上；已问 Neal，等回答" in b.run("partner", "onboard", "status").stdout)
r = b.run("feishu-push", "--as", "assistant", "--task", "onboard-dataplatform", "--decided", "1A")
r = b.tick()
check("half answered (only the world): still waiting", r.returncode == 0 and "还没答" in r.stdout and "dataplatform" not in
      [x["folder"] for x in b.listed()["bots"]], said(r))

# ================= state 3: answered
r = b.run("feishu-push", "--as", "assistant", "--task", "onboard-dataplatform", "--decided", "2A")
check("the Assistant records Neal's answer the usual way", r.returncode == 0, said(r))
centre_before = digest(b.centre)
r = b.tick("--dry-run")
check("answered, --dry-run: lists every step and changes nothing", r.returncode == 0 and "Neal 定了 公司 / 项目经理" in r.stdout
      and "名单：会加进 config/bots.json" in r.stdout and "规则文件：按 templates/project-manager-SOUL.md 生成" in r.stdout
      and digest(b.centre) == centre_before and b.soul("dataplatform") == soul and len(b.outside("card")) == 1, said(r))
r = b.tick()
out = said(r)
entry = next((x for x in b.listed()["bots"] if x["folder"] == "dataplatform"), {})
check("answered: the bot is on the list with everything a script needs", r.returncode == 0 and entry.get("key") == "dataplatform"
      and entry.get("name") == "DataPlatform" and entry.get("world") == "company" and entry.get("kind") == "manager"
      and entry.get("apps") == [{"key": "dataplatform", "profile": "orca-dataplatform", "app_id": "cli_a1b2c3d4e5f60789",
                                 "chats": {"dm": "oc_dataplatform"}}]
      and entry.get("memory") == "feishu" and entry.get("workspaces") == ["bots/dataplatform"] and "dm_pending" not in entry, (out, entry))
new = b.soul("dataplatform")
check("answered: the rule file keeps its purpose line and its own section first, word for word",
      new.startswith("# DataPlatform\n\n你是公司数据平台项目经理，负责跨业务的数据接入标准、存储分层和数据质量看板，各业务的接入由各自的开发经理负责。\n\n## How I work\n")
      and all(line in new for line in NEW_SOUL.splitlines() if line.strip()), new[:400])
check("answered: the manager template follows, with what needs a repository left to fill in", "## 我的工作方式：经理，不是写码的人" in new
      and "有仓库后再补" in new and "{{" not in new and "--as dataplatform" in new and "<assistant|ds>" not in new
      and "patrol" not in new.split("<!-- 伙伴核心：")[0] and "## 「【伙伴服务】」开头的消息" in new, "")
check("answered: no standing permission to send as Neal is handed out by a command", "现在没有常设的外发授权" in new
      and "他在对话里让我发，我就以他本人的身份直接发" not in new)
check("answered: the shared rules are in, for its key and world, and the temporary block is gone",
      "<!-- 伙伴核心：由 templates/partner-rules.md 生成" in new and "`--world company`" in new and "`--as dataplatform`" in new
      and "接入中" not in new)
never = new[new.index("## Never"):]
check("answered: one Never section, last, its own limit first", new.count("\n## Never") == 1 and never.index("Change anything")
      < never.index("不让测试碰开发主机本身") and new.index("<!-- 伙伴核心结束 -->") < new.index("## Never"), never[:300])
check("answered: partner-rules check is clean again", b.run("partner-rules", "check").returncode == 0 and "partner-rules check 通过" in out, out)
orca = b.calls()
check("answered: a company bot gets its nightly memory run, asked for the way Orca wants it (trigger-options first)",
      ["automations", "trigger-options", "--bot", "DataPlatform"] in orca
      and orca.index(["automations", "trigger-options", "--bot", "DataPlatform"]) < next(i for i, c in enumerate(orca) if c[:2] == ["automations", "create"])
      and any(c[:2] == ["automations", "create"] and "公司记忆沉淀（每晚 22:00）" in c and "FREQ=DAILY;BYHOUR=22;BYMINUTE=0" in c
              and c[c.index("--results-to") + 1] == "none" and "（你是 DataPlatform）" in c[c.index("--prompt") + 1] for c in orca), orca)
check("answered: the company memory options are only read; what is missing is left as an exact command",
      all(c[:2] == ["base", "+field-get"] for c in b.calls("lark")) and len(b.calls("lark")) == 8     # the preview and the run
      and "记忆.项目 缺「DataPlatform」" in out and "base +field-update --base-token" in out and '{"name": "DataPlatform"}' in out, out[-1500:])
rebuild = (b.centre / "docs/REBUILD.md").read_text()
check("answered: docs/REBUILD.md has its row and the distill guide its line",
      "| DataPlatform | `dataplatform` | `dataplatform` | 公司 / 项目经理 | `orca-dataplatform` → `cli_a1b2c3d4e5f60789` | dm |" in rebuild
      and "| DataPlatform | `dataplatform` | `DataPlatform` |" in (b.centre / "automations/company-distill.md").read_text(), "")
check("answered: the lark-cli profile is made through bin/lark-bot-profiles (simulated here), no secret anywhere",
      [x for x in b.outside("lark-profile")] and b.outside("lark-profile")[0]["profile"] == "orca-dataplatform"
      and "secret" not in json.dumps(b.outside()).lower() and "secret" not in out.lower())
check("answered: one more card, on the same task: finished, what is left for the Assistant, nothing else",
      titles(b) == ["🔶 新助手接入：DataPlatform", "✅ 已完成 · 新助手接入：DataPlatform"]
      and "不用你动手" in json.dumps(b.outside("card")[1]["card"], ensure_ascii=False)
      and "留给助理" in json.dumps(b.outside("card")[1]["card"], ensure_ascii=False), titles(b))
check("answered: the result says what a command could not do (polish) and that nothing was committed",
      "需要助理润色" in out and "接入命令不提交、不推送" in out and "docs/V14.md" in out, out[-900:])
r = b.run("partner", "onboard", "status")
check("status keeps the Assistant's list after the card went out", "DataPlatform：已接入" in r.stdout and "留给助理 1." in r.stdout, said(r))
log = (b.tmp / "partner/onboard.log").read_text()
check("every step is in the log", "safe part done" in log and "asked Neal" in log and "added as company/manager" in log
      and "result card sent" in log, log[-600:])

# ================= done: nothing repeats
state_now = (digest(b.bots), digest(b.centre), len(b.outside("card")), len(b.calls()))
r = b.tick()
check("done: the next tick has nothing to do", r.returncode == 0 and "都在名单上或已豁免" in r.stdout
      and (digest(b.bots), digest(b.centre), len(b.outside("card")), len(b.calls())) == state_now, said(r))
r = b.run("bot-onboard", "add", "DataPlatform", "--world", "company", "--kind", "manager")
check("add again by hand: no error, no file changed, no card, no second automation", r.returncode == 0
      and "已经在 config/bots.json 里，没动" in r.stdout and "已经有共用规则，正文没动" in r.stdout and "已经有了" in r.stdout
      and (digest(b.bots), digest(b.centre), len(b.outside("card"))) == state_now[:3]
      and len([c for c in b.calls() if c[:2] == ["automations", "create"]]) == 1, said(r))
r = b.run("bot-onboard", "add", "DataPlatform", "--world", "life", "--kind", "assistant")
check("add again with another world: refused, nothing changed", r.returncode == 1 and "已在名单上" in r.stderr
      and digest(b.centre) == state_now[1], said(r))
r = b.run("feishu-push", "--as", "dataplatform", "--to", "dm", "--title", "新助手推卡预览", "--text", "预览，不会发出", "--dry-run")
check("the new bot can push a card as itself", r.returncode == 0 and "DataPlatform ·" in r.stdout, said(r))

# ================= add by hand: assistant kind, study world, no DM yet
b = box()
b.new_bot(name="Reading-Assistant", folder="reading-assistant", app="cli_feedfacefeedface", seen=False,
          soul="# Reading-Assistant\n\n我帮 Neal 整理论文阅读笔记和课程资料。\n\n## How I work\n\n- 只读论文和笔记，不对外发消息。\n")
before = (digest(b.bots), digest(b.centre))
r = b.run("bot-onboard", "add", "reading-assistant", "--world", "study", "--kind", "assistant", "--dry-run")
check("add --dry-run: a preview, nothing written, nothing sent, Orca not changed", r.returncode == 0 and "【预览，什么都没改】" in r.stdout
      and (digest(b.bots), digest(b.centre)) == before and not b.outside() and not [c for c in b.calls() if c[:2] == ["bot", "set"]],
      said(r))
r = b.run("bot-onboard", "add", "Reading-Assistant", "--world", "study", "--kind", "assistant")
entry = next((x for x in b.listed()["bots"] if x["folder"] == "reading-assistant"), {})
check("add (assistant, study): key from the folder name, study extras, memory to Dropbox 学业, no company steps", r.returncode == 0
      and entry.get("key") == "reading" and entry.get("rules_extra") == ["study"] and entry.get("memory") == "学业"
      and "company_project" not in entry and not [c for c in b.calls() if c[0] == "automations"] and not b.calls("lark"), (said(r), entry))
check("add: no DM chat id yet -> pushes to Neal's user id for now, and says what Neal has to do",
      entry.get("dm_pending") is True and entry["apps"][0]["chats"]["dm"] == "ou_reading-assistant"
      and "需要 Neal 做" in r.stdout and "在飞书里给 Reading-Assistant 发一条消息" in r.stdout, said(r))
new = b.soul("reading-assistant")
check("add (assistant): its own rules first and untouched, then the helper sections, the shared rules, one Never",
      new.startswith("# Reading-Assistant\n\n我帮 Neal 整理论文阅读笔记和课程资料。\n\n## How I work\n\n- 只读论文和笔记，不对外发消息。\n")
      and "## 回复和推卡（只用中文）" in new and "--as reading" in new and "{{" not in new and "**学业专有**" in new
      and "`--world study`" in new and new.count("\n## Never") == 1 and "## 我的工作方式：经理" not in new, new[:600])
check("add: it did not send any card and did not commit", not b.outside("card") and "接入命令不提交、不推送" in r.stdout)
b.seen("cli_feedfacefeedface", "reading-assistant")
r = b.run("bot-onboard", "add", "Reading-Assistant", "--world", "study", "--kind", "assistant")
entry = next(x for x in b.listed()["bots"] if x["folder"] == "reading-assistant")
check("add again after Neal wrote to it: the DM becomes the chat id, nothing else moves", r.returncode == 0
      and entry["apps"][0]["chats"]["dm"] == "oc_reading-assistant" and "dm_pending" not in entry and b.soul("reading-assistant") == new,
      said(r))

# ================= add: things it refuses
b = box()
b.new_bot(name="NoApp", folder="noapp", app=None)
r = b.run("bot-onboard", "add", "NoApp", "--world", "life", "--kind", "assistant")
entry = next((x for x in b.listed()["bots"] if x["folder"] == "noapp"), {})
check("no Feishu app linked yet: it goes on the list without one, and Neal is told what is left",
      r.returncode == 0 and entry.get("apps") == [] and entry.get("memory") == "个人" and "还没接飞书应用" in r.stdout
      and "需要 Neal 做" in r.stdout and "lark-profile" not in [e["kind"] for e in b.outside()] and not b.calls("lark"), said(r))
check("no Feishu app: it has the shared rules and is no longer 'new'", "伙伴核心" in b.soul("noapp")
      and b.run("partner-rules", "check").returncode == 0 and "noapp" not in b.run("bot-onboard", "detect").stdout
      and "都在名单上或已豁免" in b.tick().stdout and not b.outside("card"))
r = b.run("feishu-push", "--as", "noapp", "--to", "dm", "--title", "t", "--text", "x")
check("no Feishu app: pushing as it fails with the reason, nothing is sent", r.returncode != 0 and "not linked to Feishu yet" in r.stderr
      and "还没接飞书应用" in r.stderr and not b.outside("card"), said(r))
r = b.run("feishu-push", "--as", "nobody", "--title", "t", "--text", "x")
check("a key nobody has is still argparse's own error", r.returncode == 2 and "invalid choice" in r.stderr and "noapp" not in r.stderr, said(r))
r = b.run("progress-board", "sync", "--dry-run")
check("no Feishu app: the board carries on without it, and the docs table says where it stands", r.returncode == 0
      and "NoApp" not in r.stdout and "还没接飞书应用" in (b.centre / "docs/REBUILD.md").read_text(), said(r)[-400:])
soul = b.soul("noapp")
fleet = b.fleet_now()
next(x for x in fleet if x["folder"] == "noapp")["larkApps"] = [{"appId": "cli_00000000000000cc", "botName": "NoApp", "ownerOpenId": "ou_noapp"}]
b.fleet = fleet
b.save_fleet()
b.seen("cli_00000000000000cc", "noapp")
r = b.run("bot-onboard", "add", "NoApp", "--world", "life", "--kind", "assistant")
entry = next((x for x in b.listed()["bots"] if x["folder"] == "noapp"), {})
check("once Neal links an app, the same command fills in profile and DM chat and touches nothing else",
      r.returncode == 0 and entry.get("apps") == [{"key": "noapp", "profile": "orca-noapp", "app_id": "cli_00000000000000cc",
                                                  "chats": {"dm": "oc_noapp"}}] and "dm_pending" not in entry
      and "补上了飞书应用" in r.stdout and b.soul("noapp") == soul and "lark-profile" in [e["kind"] for e in b.outside()], said(r))
r = b.run("feishu-push", "--as", "noapp", "--to", "dm", "--title", "推卡通道接入预览", "--text", "预览，不会发出", "--dry-run")
check("...and then it can push", r.returncode == 0, said(r))
r = b.run("bot-onboard", "add", "Nobody", "--world", "life", "--kind", "assistant")
check("refused: a bot Orca does not have", r.returncode == 1 and "找不到 bot" in r.stderr, said(r))
r = b.run("bot-onboard", "add", "Juan-Assistant", "--world", "life", "--kind", "assistant")
check("refused: another tenant's bot is never touched by onboarding", r.returncode == 1 and "别人飞书团队" in r.stderr, said(r))
r = b.run("bot-onboard", "add", "Social-Assistant", "--world", "life", "--kind", "assistant")
check("refused: an exempt bot stays exempt until the exemption is removed", r.returncode == 1 and "豁免名单" in r.stderr, said(r))
b.new_bot(name="DS", folder="ds", app="cli_00000000000000aa")
r = b.run("bot-onboard", "add", "ds", "--world", "company", "--kind", "manager")
check("refused: a push key that is taken; --key picks another", r.returncode == 1 and "--key" in r.stderr, said(r))
r = b.run("bot-onboard", "add", "ds", "--world", "company", "--kind", "manager", "--key", "ds2", "--project", "二期")
check("--key and --project are used", r.returncode == 0 and next(x for x in b.listed()["bots"] if x["folder"] == "ds")["key"] == "ds2"
      and next(x for x in b.listed()["bots"] if x["folder"] == "ds")["company_project"] == "二期", said(r))

# ================= another tenant's bot is never read; an exempt one is left alone
b = box()
juan = b.bots / "juan-assistant/SOUL.md"
juan.chmod(0)                                  # any attempt to read it would fail loudly
b.new_bot()
r1, r2, r3 = b.run("bot-onboard", "detect"), b.tick(), b.tick()
juan.chmod(0o644)
check("detect and the tick never open Juan-Assistant's files", r1.returncode == 0 and r2.returncode == 0 and r3.returncode == 0
      and "Permission" not in said(r1) + said(r2) + said(r3), said(r2))
check("no card ever goes to another tenant's bot or about the exempt one", titles(b) == ["🔶 新助手接入：DataPlatform"]
      and all(c["bot"] == "Assistant" for c in b.outside("card")))
r = b.run("bot-onboard", "exempt", "DataPlatform", "--reason", "只是试验用的 bot")
check("exempt: written with its reason; the temporary rules and the open card go away; checks are clean", r.returncode == 0
      and b.listed()["exempt"][-1]["reason"] == "只是试验用的 bot" and "接入中" not in b.soul("dataplatform")
      and b.soul("dataplatform").strip() == NEW_SOUL.strip() and b.run("partner-rules", "check").returncode == 0
      and json.loads((b.tmp / "state/feishu-push/tasks/assistant__onboard-dataplatform.json").read_text())["state"] == "done"
      and "豁免：只是试验用的 bot" in (b.centre / "docs/REBUILD.md").read_text(), said(r))
check("exempt: the tick then leaves it alone", "都在名单上或已豁免" in b.tick().stdout and len(b.outside("card")) == 1)
check("exempt needs a reason", b.run("bot-onboard", "exempt", "Assistant", "--reason", "x").returncode == 1)

# ================= a folder Orca does not know
b = box()
(b.bots / "leftover").mkdir()
(b.bots / "leftover/SOUL.md").write_text("# Leftover\n\n以前的 bot。\n")
r = b.tick()
check("a bot folder Orca does not have: reported by the checks, no card, no model call", b.run("partner-rules", "check").returncode == 1
      and "~/.orca/bots 下有文件夹" in b.run("bot-onboard", "check").stdout and not b.outside("card")
      and "只在 ~/.orca/bots 下有文件夹" in r.stdout and not b.calls(), said(r))

# ================= failures: caught, logged, retried, told once, never in the way of another bot
b = box()
b.new_bot(launch={"model": "claude-opus-5-6", "options": {"effort": "medium"}})
b.new_bot(name="Second", folder="second", app="cli_00000000000000bb",
          soul="# Second\n\n我帮 Neal 记家里的账。\n", launch={"model": "claude-fable-5-2", "options": {"effort": "high"}})
(b.stubs / "orca-fail").write_text("--bot DataPlatform")
r = b.tick()
check("one bot fails (Orca refuses its model change): exit 1 for the tick's own record, the reason on stderr, no traceback",
      r.returncode == 1 and "DataPlatform：没做成：设模型没成功" in r.stderr and "Traceback" not in said(r), said(r))
check("the other bot is handled in the same run", titles(b) == ["🔶 新助手接入：Second"] and "<!-- 接入中：" in b.soul("second"), titles(b))
check("the failed bot was not half done: no temporary rules, no card, a count and the reason in the state",
      "接入中" not in b.soul("dataplatform") and b.record("dataplatform").get("fails") == 1
      and "设模型没成功" in b.record("dataplatform").get("why", ""), b.record("dataplatform"))
r = b.tick()
check("second failure: still nothing to Neal", b.record("dataplatform")["fails"] == 2 and len(b.outside("card")) == 1, titles(b))
r = b.tick()
told = [t for t in titles(b) if "没做成" in t]
check("third failure in a row: Neal is told, once", b.record("dataplatform")["fails"] == 3 and told == ["新助手接入没做成"]
      and b.record("dataplatform").get("told_fail"), titles(b))
calls = len(b.calls())
for _ in range(3):
    r = b.tick()
check("after that: no more cards, and no retry before an hour has passed", [t for t in titles(b) if "没做成" in t] == told
      and len(b.calls()) == calls and b.record("dataplatform")["fails"] == 3, titles(b))
(b.stubs / "orca-fail").unlink()
later = dict(b.env, PARTNER_NOW="2027-01-05 11:30")
r = b.run("partner", "onboard", "check", env=later)
check("an hour later it tries again; once it works the count is cleared and the card goes out", r.returncode == 0
      and "fails" not in b.record("dataplatform") and any(t.startswith("🔶 新助手接入：DataPlatform") for t in titles(b))
      and "<!-- 接入中：" in b.soul("dataplatform"),
      (said(r), titles(b)))
# a hand edit breaks the list: git still has the good one, so the other jobs of the tick go on; this job says so
git = ["git", "-C", str(b.centre), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
for cmd in (["init", "-q"], ["add", "config/bots.json"], ["commit", "-qm", "list"]):
    subprocess.run([*git, *cmd], check=True, capture_output=True)
good = b.roster.read_text()
b.roster.write_text(good[:-3])
r = b.run("partner-tick", "run")
first = json.loads((b.tmp / "partner/tick.json").read_text())
c1, c2 = b.run("bot-onboard", "check"), b.run("partner-rules", "check")
b.roster.write_text(good)
r2 = b.run("partner-tick", "run")
tick = json.loads((b.tmp / "partner/tick.json").read_text())
failed = lambda t: {k for k, v in t.items() if v.get("fails")}  # noqa: E731
check("a broken list: the tick finishes, only the onboarding job fails, the others run on the last committed list",
      r.returncode == 0 and first.get("onboard", {}).get("fails") == 1 and failed(first) - failed(tick) == {"onboard"}
      and "not valid JSON" in first["onboard"].get("why", ""), (said(r), first.get("onboard"), failed(first), failed(tick)))
check("a broken list: bot-onboard check and partner-rules check both fail and name the file",
      c1.returncode == 1 and c2.returncode == 1 and "bots.json" in said(c1) and "bots.json" in said(c2)
      and "Traceback" not in said(c1) + said(c2), (said(c1), said(c2)))
check("the tick runs the onboarding job with the others, and it is good again", r2.returncode == 0 and tick.get("onboard", {}).get("ok")
      and "新 bot 接入\t每 5 分钟" in b.run("partner-tick", "list").stdout, tick.get("onboard"))

# ================= quiet hours stay feishu-push's business
b = box(now="2027-01-05 23:40")
b.new_bot()
r = b.tick()
task = json.loads((b.tmp / "state/feishu-push/tasks/assistant__onboard-dataplatform.json").read_text())
check("at night the question is held by feishu-push, not sent, and not asked again", r.returncode == 0 and not b.outside("card")
      and task.get("ask_held") and "还没答" in b.tick().stdout and not b.outside("card"), (said(r), task.get("ask_held")))

# ================= the real repository
import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402

sys.path.insert(0, str(ROOT / "lib"))
from partnerlib import onboard, roster  # noqa: E402

doc = (ROOT / "docs/REBUILD.md").read_text()
m = onboard.TABLE.search(doc)
check("docs/REBUILD.md: the bot table is the one made from config/bots.json", bool(m) and doc[m.end(1):m.start(2)] == onboard.roster_table())
loader = importlib.machinery.SourceFileLoader("tick", str(ROOT / "bin/partner-tick"))
tick_mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("tick", loader))
loader.exec_module(tick_mod)
names = [j[0] for j in tick_mod.JOBS]
check("the tick has the job, before the heartbeat that reports the run's health", "onboard" in names and names[-1] == "beat"
      and dict((j[0], j[3]) for j in tick_mod.JOBS)["onboard"] == ["onboard", "check"])
check("no new timer or service came with it", not [f.name for f in (ROOT / "systemd").iterdir() if "onboard" in f.name])
body, never = onboard.manager_parts("x")
check("the manager template still fills completely (a new {{placeholder}} would be caught here)", "{{" not in body + never)
check("suggestions come from the bot's own words", onboard.suggest("我负责 Neal 在 CUHK 的博士课程和作业") == ("study", "assistant")
      and onboard.suggest("你是远程手术项目的开发经理") == ("company", "manager") and onboard.suggest("我帮 Neal 订餐厅") == ("life", "assistant"))
check("the model comes from model-policy / agent-roles.yaml, not from a copy here",
      "claude-fable" not in (ROOT / "lib/partnerlib/onboard.py").read_text() and "claude-fable" not in (ROOT / "bin/bot-onboard").read_text())
check("exempt bots are written down with a reason; Juan-Assistant is listed as another tenant's",
      any(e["folder"] == "social-assistant" for e in roster.exempt()) and roster.by_folder("juan-assistant").get("other_tenant") is True)

print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
