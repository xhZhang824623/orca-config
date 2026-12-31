"""新 bot 接入：Orca 里有、名单（config/bots.json）上没有的 bot，先做安全的部分，问 Neal 一次，答完做完其余

  onboard check [--dry-run]   what the 5-minute tick runs. For every bot Orca has that the list neither names nor exempts:
                              1. at once, the safe part: set its model, and put a short marked block of temporary rules
                                 into its SOUL.md (read and report only; the development-host safety rule)
                              2. one decision card as the Assistant (feishu-push --as assistant --task onboard-<key>):
                                 which world, manager or assistant. One card per bot, ever
                              3. once that card is answered (--decided), everything `bot-onboard add` does, then a
                                 result card on the same task. A failure is logged and tried again; after three in a
                                 row Neal is told once, and it is retried hourly
  onboard status              one line per bot that is being onboarded or still unaccounted for
bin/bot-onboard detect | add | exempt | check | docs is the same code for a person.

State: <partner state>/onboard.json and onboard.log. Before any existing file is changed, a copy goes to
~/.local/state/bot-onboard/backups/<time>-<bot>/. Nothing here calls a model: where a rule file needs judgement, the
result says 「需要助理润色」 and keeps the bot's own words on top, untouched.

Tests: PARTNER_BOTS (bot folders), PARTNER_ROSTER (the list), PARTNER_ORCA_BOTS (a JSON file standing in for Orca's
bots.list), PARTNER_LARK_STATE, PARTNER_ONBOARD_DOCS (where docs/REBUILD.md and automations/ live), and PARTNER_FAKE
(outside actions are written there instead of being done).
"""
import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import roster, state

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / "bin"
SHIM = Path.home() / ".config/orca/linux-orca-cli-shim/orca"
LARK_CLI = "/home/nealzhang/.nvm/versions/node/v20.20.1/bin/lark-cli"
COMPANY_BASE = "Q7TlbPvEaa4O1SsKNFIclodsnVe"          # 「伙伴记忆（公司）」, the Base bin/company-memory writes
BASE_FIELDS = (("记忆", "项目", "project"), ("记忆", "谁写的", "name"), ("决定", "项目", "project"), ("决定", "谁记的", "name"))
DISTILL = "公司记忆沉淀"
DISTILL_GUIDE = "/home/nealzhang/orca/projects/Orca环境搭建/automations/company-distill.md"   # the live checkout, as in the existing three
LATE = 3                       # failures in a row before Neal is told (once)
RETRY_AFTER_TOLD = 3600        # then try again this often
RESERVED = {"me", "bg", "neal", "social"}
WORLD_CN = {"company": "公司", "study": "学习", "life": "生活"}
KIND_CN = {"manager": "项目经理", "assistant": "助手"}
LATER = "有仓库后再补"
RULES_MARK = "<!-- 伙伴核心："
TEMP = re.compile(r"<!-- 接入中：[^\n]*-->\n.*?<!-- 接入中结束 -->\n\n?", re.S)
TEMP_BLOCK = """<!-- 接入中：临时规则，由 bin/bot-onboard 写入，正式接入时自动换掉，勿手改 -->
## 规则接入中（临时）

- 共用规则还没接入。现在只读和汇报，不改任何东西：文件、代码、配置、评论、标签、合并请求、对外消息都不动。Neal 让动手的事，先告诉他「规则接入中」，等接入完成再做。
- 不让测试碰开发主机本身（它也是 Neal 的桌面）：`docker --privileged` 容器里不跑不加过滤的 `udevadm trigger`（只许 `--subsystem-match=net` 这类只碰容器自己设备的），不往 `/sys` 写 uevent，不 `modprobe`/`rmmod`，不重启 udev、logind、gdm、docker；只为建网络命名空间就用 `--cap-add NET_ADMIN`，别用 `--privileged`。
<!-- 接入中结束 -->
"""
NO_SEND = """## 代 Neal 发飞书消息

现在没有常设的外发授权（接入时默认从严，Neal 要给再改这一节）。Neal 明确让发某一条时，先把收件人和原文给他看，他点头后只发这一条；发完回报发给谁、发出的原文、时间。账号、密码、证件等敏感信息不发。邮件、作业提交、报名、付款只起草。
"""


def without_temp(text):
    """The SOUL text with the temporary block taken out again, exactly as it was before the block went in."""
    m = TEMP.search(text)
    if not m:
        return text
    head, tail = text[:m.start()], text[m.end():]
    return head + tail if tail.strip() else head.rstrip("\n") + "\n"


class Failed(Exception):
    """A step could not be done. The message is plain Chinese and goes into the log and, if it lasts, to Neal."""


# ---------------------------------------------------------------- where things are

def bots_dir():
    return Path(os.environ.get("PARTNER_BOTS") or Path.home() / ".orca/bots")


def docs_root():
    return Path(os.environ.get("PARTNER_ONBOARD_DOCS") or ROOT)


def state_home():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")


def simulated():
    return bool(os.environ.get("PARTNER_FAKE") or os.environ.get("PARTNER_STATE") or os.environ.get("PARTNER_NOW"))


def state_path():
    return state.root() / "onboard.json"


def load_state():
    try:
        got = json.loads(state_path().read_text())
        return got if isinstance(got.get("bots"), dict) else {"bots": {}}
    except (OSError, ValueError, AttributeError):
        return {"bots": {}}


def save_state(st):
    state.root().mkdir(parents=True, exist_ok=True, mode=0o700)
    part = state_path().with_suffix(".part")
    part.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    os.replace(part, state_path())


def log(text):
    """One line per thing done or gone wrong; never a secret (nothing here ever holds one)."""
    with contextlib.suppress(OSError):
        state.root().mkdir(parents=True, exist_ok=True, mode=0o700)
        with (state.root() / "onboard.log").open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(state.now()))} {text}\n")


def backup(path, label):
    """Copy an existing file aside before it is changed; returns where, or None when there was nothing to keep."""
    path = Path(path)
    if not path.is_file():
        return None
    folder = state_home() / "bot-onboard/backups" / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(state.now()))}-{label}"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    dest = folder / path.name
    n = 1
    while dest.exists():
        n += 1
        dest = folder / f"{path.name}.{n}"
    shutil.copy2(path, dest)
    return dest


def write(path, text, label):
    """Replace a file in one step, after keeping a copy of what was there. Returns the backup path (or None)."""
    path = Path(path)
    kept = backup(path, label)
    part = path.with_name(f".{path.name}.onboard-tmp")
    part.write_text(text)
    if path.exists():
        part.chmod(path.stat().st_mode & 0o777)
    os.replace(part, path)
    return kept


# ---------------------------------------------------------------- the outside: Orca, lark-cli, feishu-push

def orca_bots():
    """What Orca's bots.list says, or None when Orca cannot be asked (not running; a test without a stand-in)."""
    fake = os.environ.get("PARTNER_ORCA_BOTS")
    if fake:
        got = json.loads(Path(fake).read_text())
        return got["bots"] if isinstance(got, dict) else got
    if simulated() or os.environ.get("PARTNER_BOTS"):
        return None                      # a test's own bot folders: never compared with the real Orca
    try:
        r = subprocess.run([str(BIN / "orca-rpc"), "bots.list"], capture_output=True, text=True, timeout=60)
        out = json.loads(r.stdout)
        return out.get("result", out)["bots"] if r.returncode == 0 and out.get("ok", True) else None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def orca(*args, timeout=90):
    """Run the Orca CLI (the shim, never a bare `orca`: outside Orca's terminals that is the screen reader)."""
    cli = os.environ.get("PARTNER_ORCA_CLI")       # a test's stand-in for the CLI
    if not cli and state.fake("orca", args=list(args)):
        return 0, ""
    cli = cli or str(SHIM)
    try:
        r = subprocess.run([cli, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return 1, type(e).__name__
    return r.returncode, (r.stdout if r.returncode == 0 else r.stderr or r.stdout).strip()


def tool(name, *args, timeout=120, env=None):
    """One of the config centre's own scripts, as a child process (so its tables are read fresh from the list)."""
    try:
        r = subprocess.run([sys.executable, str(BIN / name), *args], capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, **(env or {})))
    except subprocess.SubprocessError as e:
        return 1, type(e).__name__
    return r.returncode, (r.stdout + r.stderr).strip()


def model_choice():
    """(model, effort) a Claude bot should run on now. Asked from bin/model-policy (its constants and what quota is
    left); if that cannot answer, config/agent-roles.yaml. No second copy of the model names lives here."""
    if not simulated():
        code, out = tool("model-policy", "pick", timeout=60)
        if code == 0 and len(out.split()) == 2:
            return tuple(out.split())
        if code == 3:
            return None                  # every Claude model is out of quota: model-policy moves the bots itself
    import yaml
    dev = yaml.safe_load((ROOT / "config/agent-roles.yaml").read_text())["agents"]["claude"]["model_policy"]["dev"]
    return dev["prefer"], dev["effort"]


def lark_state():
    path = Path(os.environ.get("PARTNER_LARK_STATE") or Path.home() / ".config/orca/lark-state.json")
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def dm_chat(app_id, owner_open_id):
    """The chat id of the DM between this app and its owner, from what Orca has seen; None until Neal has written to it."""
    for row in lark_state().get("seenPeople") or []:
        if row.get("appId") == app_id and row.get("dmChatId") and (not owner_open_id or row.get("openId") == owner_open_id):
            return row["dmChatId"]
    return None


def push(*args, dry=False):
    """feishu-push as the Assistant. Quiet hours and merging are feishu-push's own business and are not bypassed."""
    return tool("feishu-push", "--as", "assistant", *args, *(["--dry-run"] if dry else []), timeout=150)


def card_of(key):
    """The stored decision card of this bot's onboarding (feishu-push's own state file), or None."""
    path = state_home() / "feishu-push/tasks" / f"assistant__onboard-{key}.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- detect

def default_key(folder):
    key = re.sub(r"[^a-z0-9-]+", "-", folder.lower()).strip("-")
    key = re.sub(r"-assistant$", "", key) or key
    return key[:31]


def purpose_of(folder):
    """The bot's own one-line purpose: the first line of text under the title of its SOUL.md."""
    try:
        lines = (bots_dir() / folder / "SOUL.md").read_text().splitlines()
    except OSError:
        return ""
    return next((ln.strip() for ln in lines if ln.strip() and not ln.startswith(("#", "<!--"))), "")


def detect():
    """(bots that are on no list, whether Orca could be asked). Each: folder, name, orca_id, source, and Orca's record."""
    roster.strict()                                   # a broken list is an error here, not something to work around
    folders, ids = roster.covered()
    found, live = {}, orca_bots()
    for b in live or []:
        folder = b.get("folder") or ""
        if b.get("id") in ids or folder in folders or not folder:
            continue
        found[folder] = {"folder": folder, "name": b.get("name") or folder, "orca_id": b.get("id"), "source": "orca", "orca": b}
    home = bots_dir()
    if home.is_dir():
        for d in sorted(home.iterdir()):
            if d.name.startswith(".") or not d.is_dir() or d.name in folders or d.name in found:
                continue
            if (d / "SOUL.md").is_file() or (d / "bot.json").is_file():
                found[d.name] = {"folder": d.name, "name": d.name, "orca_id": None, "source": "folder", "orca": None}
    return list(found.values()), live is not None


def problems():
    """One Chinese line per bot that is on no list: what `partner-rules check` and `selfcheck` report."""
    found, asked_orca = detect()
    recs = load_state()["bots"]
    out = []
    for b in found:
        rec = recs.get(b["folder"], {})
        where = "Orca 里有" if b["source"] == "orca" else "~/.orca/bots 下有文件夹"
        stage = ("已发卡问 Neal，等他回答" if rec.get("asked") and not rec.get("added")
                 else "自动接入会在 5 分钟内发卡问 Neal" if b["source"] == "orca" else "Orca 里查不到它")
        out.append(f"{b['name']}：{where}，但不在 bot 名单（config/bots.json）上，也没写豁免，共用规则和推卡都没接入（{stage}）；"
                   f"接入用 bin/bot-onboard add {b['folder']} --world … --kind …，不接入用 bin/bot-onboard exempt {b['folder']} --reason …")
    return out, asked_orca


def suggest(purpose):
    """A recommended world and kind from the bot's own purpose line: only a hint on the card, Neal decides."""
    p = purpose.lower()
    if re.search(r"cuhk|博士|课程|学业|学分|论文|导师|实验室|medair|作业|seminar", p):
        world = "study"
    elif re.search(r"公司|项目|开发|业务|产品|研发|康诺|思腾|csr|手术|上线|发布|需求|bug", p):
        world = "company"
    else:
        world = "life"
    kind = "manager" if re.search(r"经理|manager|负责.{0,12}项目|项目.{0,12}(开发|交付|协调)", p) else "assistant"
    return world, kind


# ---------------------------------------------------------------- the safe part, at once

def set_model(bot, dry=False):
    """Put a Claude bot on the model every bot runs on. Returns a line for the result."""
    choice = model_choice()
    if not choice:
        return "模型：Claude 额度都用完了，没改；model-policy 恢复后会统一切"
    model, effort = choice
    launch = (bot.get("launch") or {})
    if bot.get("agent") == "claude" and launch.get("model") == model and (launch.get("options") or {}).get("effort") == effort:
        return f"模型：已经是 {model} · {effort}，没动"
    args = ["bot", "set", "--bot", bot["name"], *(["--agent", "claude"] if bot.get("agent") != "claude" else []),
            "--model", model, "--effort", effort]
    if dry:
        return "模型：会执行 orca " + shlex.join(args)
    code, out = orca(*args)
    if code:
        raise Failed(f"设模型没成功（orca bot set）：{out.splitlines()[-1][:120] if out else code}")
    return f"模型：设为 {model} · {effort}"


def temp_rules(folder, dry=False):
    """Put the marked temporary block into the bot's SOUL.md (in front of 「Never」 when there is one)."""
    path = bots_dir() / folder / "SOUL.md"
    if not path.is_file():
        return "临时规则：它还没有 SOUL.md，没加"
    text = path.read_text()
    if RULES_MARK in text:
        return "临时规则：它已经有共用规则，不用加"
    if TEMP.search(text):
        return "临时规则：已经在了，没动"
    at = re.search(r"^## Never", text, re.M)
    new = (text[:at.start()] + TEMP_BLOCK + "\n" + text[at.start():]) if at else text.rstrip("\n") + "\n\n" + TEMP_BLOCK
    if dry:
        return "临时规则：会加进 SOUL.md（先备份）"
    kept = write(path, new, folder)
    return f"临时规则：已加进 SOUL.md（原文件备份在 {kept}）"


# ---------------------------------------------------------------- the one card

def short(text, n):
    return text if len(text) <= n else text[:n - 1] + "…"


def ask(bot, key, dry=False):
    """One decision card, two questions. Returns the feishu-push output; raises Failed when it was not accepted."""
    name = short(bot["name"], 16)
    purpose = purpose_of(bot["folder"])
    world, kind = suggest(purpose)
    star = lambda yes: "*" if yes else ""  # noqa: E731
    args = ["--to", "dm", "--task", f"onboard-{key}", "--title", f"新助手接入：{name}",
            "--ask", f"{name} 属于哪个世界？", "--ask", f"{name} 是项目经理还是助手？",
            "--about", f"Orca 里新建了 {name}，还没接入共用规则和推卡",
            "--now", "模型已设好，已加临时规则（只读和汇报）；答完自动接入",
            "--option", f"1A{star(world == 'company')}|公司：用公司规则，记忆进飞书多维表格",
            "--option", f"1B{star(world == 'study')}|学习：用学业规则，记忆进 Dropbox 学业",
            "--option", f"1C{star(world == 'life')}|生活：用生活规则，记忆进 Dropbox 个人",
            "--option", f"2A{star(kind == 'manager')}|项目经理：按经理模板补全规则，可派 worker",
            "--option", f"2B{star(kind == 'assistant')}|助手：保留现有规则，只加共用规则和推卡",
            "--verdict", f"建议：{WORLD_CN[world]} · {KIND_CN[kind]}|依据是它自己写的用途，见下面",
            "--details", f"**它自己写的用途**\n{purpose or '（SOUL.md 里还没写）'}\n\n**不想接入**（比如不是工作助手）：告诉助理，"
                         f"助理跑 `bot-onboard exempt {bot['folder']} --reason '…'`"]
    code, out = push(*args, dry=dry)
    if code:
        raise Failed(f"决策卡没发出去：{out.splitlines()[-1][:160] if out else code}")
    if dry:                                # feishu-push rendered it (so its limits are met); show what it asks, not the JSON
        flags = [(args[i], args[i + 1]) for i in range(0, len(args) - 1) if args[i] in ("--title", "--ask", "--option", "--verdict")]
        return "\n".join(f"    {k[2:]}: {v}" for k, v in flags)
    return out


def answer(card):
    """(world, kind) once both questions on the stored card are answered, else None."""
    if not card:
        return None
    picks = {}
    for d in card.get("decisions") or []:
        text = d.get("ask") or ""
        if "哪个世界" in text:
            picks["world"] = {"A": "company", "B": "study", "C": "life"}.get(d.get("letter"))
        elif "项目经理还是助手" in text:
            picks["kind"] = {"A": "manager", "B": "assistant"}.get(d.get("letter"))
    return (picks["world"], picks["kind"]) if picks.get("world") and picks.get("kind") else None


# ---------------------------------------------------------------- rule file

def template(name):
    return (ROOT / "templates" / name).read_text()


def split_soul(text):
    """A SOUL.md as (title line, purpose line, the bot's own sections, its Never items), temporary block removed."""
    text = without_temp(text)
    lines = text.splitlines()
    title = next((ln for ln in lines if ln.startswith("# ")), "")
    rest = lines[lines.index(title) + 1:] if title else lines
    i = next((n for n, ln in enumerate(rest) if ln.strip()), len(rest))
    purpose = rest[i].strip() if i < len(rest) and not rest[i].startswith(("#", "<!--")) else ""
    body = "\n".join(rest[i + 1 if purpose else i:])
    never = ""
    m = re.search(r"^## Never[^\n]*\n(.*?)(?=^## |\Z)", body, re.M | re.S)
    if m:
        never = m.group(1).strip("\n")
        body = body[:m.start()] + body[m.end():]
    return title, purpose, body.strip("\n"), never


def manager_parts(key):
    """templates/project-manager-SOUL.md as (sections, Never items) for a bot that has no repository yet."""
    text = template("project-manager-SOUL.md")
    text = text[text.index("## 我负责的项目"):]
    fixed = [
        ("- 同时最多 {{MAX_WORKERS}} 个 worker。", f"- 同时最多几个 worker：{LATER}，由 Neal 定；没定之前不派 worker。"),
        ("{{PROJECT_SPECIFIC_WORK_RULES}}", f"- 项目特有的工作规则：{LATER}。"),
        ("{{DECISION_POINTS}}", f"动手改任何东西之前（下面「Never」里我原有的限制仍然有效）；其余{LATER}"),
        ("{{NEVER_WITHOUT_CHOICE}}", f"合并、发布、上线、对外发消息、删除；其余{LATER}"),
        ("不在主检出 `{{REPO_PATH}}` 里改代码或切分支", f"不在主检出（路径{LATER}）里改代码或切分支"),
        ("`{{ORCA_PROJECT_NAME}}`（repo id `{{ORCA_REPO_ID}}`）", f"{LATER}（Orca 项目名和 repo id）"),
        ("`{{REPO_PATH}}`（不在主检出里改代码", f"{LATER}（不在主检出里改代码"),
        ("远程：{{REMOTE}}；新工作区默认基于 `{{BASE_REF}}`", f"远程和新工作区的基线分支：{LATER}"),
        ("--repo id:{{ORCA_REPO_ID}}", f"--repo id:<{LATER}>"),
        ("<assistant|ds>", key), ("--as <bot>", f"--as {key}"), ("<dm|patrol>", "dm"),
        ("  - 从巡检群发起的活：由项目 bot 推送到巡检群（`--to patrol`）；\n", ""),
    ]
    for old, new in fixed:
        text = text.replace(old, new)
    text = re.sub(r"^## 代 Neal 发飞书消息\n.*?(?=^## )", NO_SEND + "\n", text, flags=re.M | re.S)
    if "{{" in text:
        raise Failed("templates/project-manager-SOUL.md 里有接入命令不认识的占位：" + "、".join(sorted(set(re.findall(r"\{\{\w+\}\}", text)))))
    body, never = text.split("## Never\n", 1)
    return body.strip("\n"), never.strip("\n")


def helper_parts(key):
    text = re.sub(r"<!--.*?-->\n\n?", "", template("helper-SOUL.md"), flags=re.S).replace("{{AS}}", key)
    body, never = text.split("## Never\n", 1)
    return body.strip("\n"), never.strip("\n")


def build_soul(text, name, key, kind):
    """The usable rule file a command can make: the bot's own words first and untouched, then the template's
    sections, then one Never list (its own items first). The shared rules block is added by partner-rules."""
    title, purpose, own, own_never = split_soul(text)
    body, never = manager_parts(key) if kind == "manager" else helper_parts(key)
    service = template("partner-service-SOUL.md").strip("\n")
    own_sections = {ln.strip() for ln in own.splitlines() if ln.startswith("## ")}
    extra = [part for part in (body, service) if part.splitlines()[0].strip() not in own_sections]
    items = [ln for ln in own_never.splitlines() if ln.strip()]
    items += [ln for ln in never.splitlines() if ln.strip() and ln not in items]
    parts = [title or f"# {name}", purpose, own, *extra, "## Never\n\n" + "\n".join(items)]
    return "\n\n".join(p for p in parts if p).rstrip("\n") + "\n"


def write_soul(entry, dry=False):
    """Generate the rule file when the bot has none of the shared rules yet, then let partner-rules write its block."""
    folder, lines, polish = entry["folder"], [], False
    path = bots_dir() / folder / "SOUL.md"
    if not path.is_file():
        raise Failed(f"{folder} 没有 SOUL.md：先在 Orca 里把 bot 建好")
    text = path.read_text()
    if RULES_MARK in text:
        new = without_temp(text)
        lines.append("规则文件：已经有共用规则，正文没动" + ("，去掉了临时规则" if new != text else ""))
    elif entry.get("soul") == "hand":
        new = without_temp(text)
        lines.append("规则文件：名单里写明是手写的（soul = hand），不套模板，只写共用规则块")
    else:
        new = build_soul(text, entry["name"], entry["key"], entry["kind"])
        polish = True
        which = "templates/project-manager-SOUL.md" if entry["kind"] == "manager" else "templates/helper-SOUL.md"
        lines.append(f"规则文件：按 {which} 生成，它原来的身份、职责、限制原样保留在最前面（{len(text.splitlines())} 行 → {len(new.splitlines())} 行）")
    if dry:
        lines.append("规则文件：（预览，没有写）之后会跑 partner-rules apply --bot " + folder)
        return lines, polish
    if new != text:
        kept = write(path, new, folder)
        lines.append(f"规则文件：原文件备份在 {kept}")
    code, out = tool("partner-rules", "apply", "--bot", folder)
    if code:
        raise Failed(f"共用规则没写进去（partner-rules apply --bot {folder}）：{out.splitlines()[-1][:160] if out else code}")
    lines.append("共用规则：partner-rules apply --bot " + folder + ("，已写入" if "wrote" in out else "，本来就是最新"))
    return lines, polish


# ---------------------------------------------------------------- list entry, profile, docs

def resolve(who):
    """Find the bot a person named: (Orca's record or None, its list entry or None, whether Orca could be asked).
    Orca's own name or folder comes first, and the list entry is then the one with that Orca id, so a new bot called
    like an old one's push key is never mistaken for the old one. Only a name Orca does not have is looked up on the
    list (name, folder or push key)."""
    live = orca_bots()
    low = who.lower()
    listed = roster.read()["bots"]
    rec = next((b for b in live or [] if low in (str(b.get("name", "")).lower(), str(b.get("folder", "")).lower(), b.get("id"))), None)
    if rec:
        return rec, next((b for b in listed if b["orca_id"] == rec.get("id")), None), True
    entry = next((b for b in listed if low in (b["name"].lower(), b["folder"].lower(), b["key"])), None)
    if entry and live:
        rec = next((b for b in live if b.get("id") == entry["orca_id"]), None)
    return rec, entry, live is not None


def app_of(rec, key, name):
    """The list's app entry for the Feishu app Orca has linked to this bot: (app or None, DM still pending, notes).
    None when no app is linked yet: the bot goes on the list all the same, it just cannot push."""
    apps = rec.get("larkApps") or []
    if not apps:
        return None, False, []
    notes = []
    app = next((a for a in apps if a.get("botName") == name), apps[0])
    if len(apps) > 1:
        notes.append(f"它有 {len(apps)} 个飞书应用，名单里只写了「{app.get('botName')}」；另一个要推卡的话手工加进 config/bots.json 的 apps")
    profile = f"orca-{key}"
    if profile in roster.profiles():
        raise Failed(f"lark-cli profile 名 {profile} 已被占用：用 --key 另起一个")
    chat = dm_chat(app["appId"], app.get("ownerOpenId"))
    if not chat and not app.get("ownerOpenId"):
        raise Failed(f"查不到 {name} 的私聊：Neal 先在飞书里给它发一条消息，再接入")
    return {"key": key, "profile": profile, "app_id": app["appId"], "chats": {"dm": chat or app["ownerOpenId"]}}, not chat, notes


def make_entry(rec, world, kind, key=None, project=None):
    """The list entry of a new bot, from what Orca knows about it. Returns (entry, notes for the result)."""
    folder, name = rec.get("folder") or "", rec.get("name") or ""
    key = key or default_key(folder)
    taken = {a["key"] for _, a in roster.apps()} | {b["key"] for b in roster.bots()} | {e.get("key") for e in roster.exempt()} | RESERVED
    if not roster.KEY.fullmatch(key) or key in taken:
        raise Failed(f"推卡 key「{key}」不能用（已被占用或不是小写字母、数字、-）：用 --key 另起一个")
    app, pending, notes = app_of(rec, key, name)
    entry = {"folder": folder, "key": key, "name": name, "orca_id": rec["id"], "world": world, "kind": kind,
             "note": f"{time.strftime('%Y-%m-%d', time.localtime(state.now()))} 由 bin/bot-onboard 接入",
             "apps": [app] if app else [], "memory": roster.MEMORY_OF[world]}
    if pending:
        entry["dm_pending"] = True
    if world == "study":
        entry["rules_extra"] = ["study"]
    if world == "company":
        entry["company_project"] = project or name
        if not project:
            notes.append(f"公司记忆的项目名先用了「{name}」；要换（如「AI 新基建」这种叫法）告诉助理，改 config/bots.json 的 company_project")
    entry["workspaces"] = [f"bots/{folder}"]
    return entry, notes


def refresh_dm(entry):
    """A bot added before Neal ever wrote to it has his open id as DM; swap in the chat id once Orca has seen one."""
    app = entry["apps"][0] if entry["apps"] else None
    if app and entry.get("dm_pending"):
        chat = dm_chat(app["app_id"], app["chats"]["dm"] if app["chats"]["dm"].startswith("ou_") else None)
        if chat:
            app["chats"]["dm"] = chat
            entry.pop("dm_pending")
            return True
    return False


def link_app(entry, rec):
    """A bot that went on the list before it had a Feishu app: write the app in once Orca has one. True when it did."""
    if entry["apps"] or not rec:
        return False, []
    app, pending, notes = app_of(rec, entry["key"], entry["name"])
    if not app:
        return False, []
    entry["apps"] = [app]
    if pending:
        entry["dm_pending"] = True
    return True, notes


def save_roster(data, label):
    roster.check(data)
    kept = write(roster.PATH, roster.text(data), label)
    roster._cache.clear()
    return kept


def lark_profile(profile, dry=False):
    """Create the lark-cli profile from the secret Orca already keeps (bin/lark-bot-profiles: never shown, never on disk)."""
    if dry:
        return f"lark-cli profile：会跑 bin/lark-bot-profiles 建 {profile}（已有就不动）", None
    if state.fake("lark-profile", profile=profile):
        return f"lark-cli profile：{profile} 已建（模拟）", None
    code, out = tool("lark-bot-profiles", timeout=120)
    line = next((ln for ln in out.splitlines() if ln.startswith(profile)), "")
    done = next((ln for ln in out.splitlines() if ln.startswith(profile + ":")), "")
    if "added" in done:
        return f"lark-cli profile：{profile} 已建（密钥从 Orca 的加密库直接传给 lark-cli，没显示、没落盘）", None
    if "exists" in line:
        return f"lark-cli profile：{profile} 已经有了，没动", None
    return (f"lark-cli profile：{profile} 没建成", f"建 lark-cli profile：登录桌面（钥匙串解锁）后跑 bin/lark-bot-profiles；"
            f"它说的是：{(done or out.splitlines()[-1] if out else '无输出')[:120]}")


TABLE = re.compile(r"(<!-- bot 名单：[^\n]*-->\n).*?(<!-- bot 名单结束 -->\n)", re.S)


def roster_table(data=None):
    """The bot table of docs/REBUILD.md, made from the list so it cannot fall behind it."""
    data = data or roster.read()
    rows = ["| bot（Orca 里的名字） | 文件夹 | 推卡 `--as` | 世界 / 类型 | lark-cli profile → appId | 能推到 | 记忆 | 备注 |", "|---|---|---|---|---|---|---|---|"]
    for b in data["bots"]:
        world = WORLD_CN.get(b["world"], "三个世界（前台）")
        memory = f"飞书多维表格，项目「{b.get('company_project', '')}」" if b["memory"] == "feishu" else f"Dropbox「{b['memory']}」"
        notes = [n for n in ("别人的飞书团队，不读它的文件、不给它发 Neal 的卡" if b.get("other_tenant") else "",
                             "私聊 id 待补：Neal 给它发过消息后再跑一次 bot-onboard add" if b.get("dm_pending") else "") if n]
        if not b["apps"]:
            rows.append(f"| {b['name']} | `{b['folder']}` | `{b['key']}`（还不能推） | {world} / {KIND_CN[b['kind']]} | 还没接飞书应用 | — | {memory} | "
                        f"{'；'.join(['Neal 在 Orca 里接好飞书应用后再跑一次 bot-onboard add', *notes])} |")
        for a in b["apps"]:
            second = a["key"] != b["key"]
            rows.append(f"| {b['name']}{'（第二个应用）' if second else ''} | `{b['folder']}` | `{a['key']}` | {world} / {KIND_CN[b['kind']]} | "
                        f"`{a['profile']}` → `{a['app_id']}` | {'、'.join(a['chats'])} | {memory} | {'；'.join(notes)} |")
    for e in data.get("exempt", []):
        rows.append(f"| {e.get('name') or e['folder']} | `{e['folder']}` | 不接入 | — | — | — | — | 豁免：{e['reason']} |")
    return "\n".join(rows) + "\n"


def write_docs(dry=False, label="docs"):
    """Regenerate the marked bot table in docs/REBUILD.md. Returns a line for the result."""
    path = docs_root() / "docs/REBUILD.md"
    try:
        text = path.read_text()
    except OSError:
        return "docs/REBUILD.md：找不到文件，没更新"
    m = TABLE.search(text)
    if not m:
        return "docs/REBUILD.md：里面没有「bot 名单」标记，没更新（手工加一行）"
    new = text[:m.end(1)] + roster_table() + text[m.start(2):]
    if new == text:
        return "docs/REBUILD.md：bot 表已经是最新"
    if not dry:
        write(path, new, label)
    return "docs/REBUILD.md：bot 表" + ("会更新" if dry else "已更新")


def distill_row(entry, dry=False):
    """A company bot's row in automations/company-distill.md (who it is, its --by and --project)."""
    path = docs_root() / "automations/company-distill.md"
    try:
        text = path.read_text()
    except OSError:
        return "automations/company-distill.md：找不到文件，没更新"
    if re.search(rf"^\| {re.escape(entry['name'])} \|", text, re.M):
        return "automations/company-distill.md：已有它的一行"
    row = f"| {entry['name']} | `{entry['key']}` | `{entry['company_project']}` |\n"
    m = re.search(r"^\| Assistant \|", text, re.M) or re.search(r"(?<=\|\n)\n## 步骤", text)
    if not m:
        return "automations/company-distill.md：表格样子变了，没加（手工加一行）"
    if not dry:
        write(path, text[:m.start()] + row + text[m.start():], entry["folder"])
    return "automations/company-distill.md：" + ("会加" if dry else "已加") + "它的一行"


# ---------------------------------------------------------------- company world: the Base's options, the nightly run

def base_field(table, field):
    """A field definition of the company memory Base (read-only), or None when it cannot be read."""
    cli = os.environ.get("PARTNER_LARK_CLI") or LARK_CLI
    env = dict(os.environ, LARKSUITE_CLI_NO_UPDATE_NOTIFIER="1", LARKSUITE_CLI_NO_SKILLS_NOTIFIER="1")
    try:
        r = subprocess.run([cli, "base", "+field-get", "--base-token", COMPANY_BASE, "--table-id", table, "--field-id", field,
                            "--as", "user", "--format", "json"], env=env, capture_output=True, text=True, timeout=60)
        got = json.loads(r.stdout)
        return got["data"]["field"] if got.get("ok") else None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def base_options(entry):
    """What the company memory Base still lacks for this bot: (lines for the result, exact commands for the Assistant).
    Only reads. The command it gives sends the whole field definition back with the option added (the API replaces,
    it does not patch), so it is built from the field as it is now and left for the Assistant to run."""
    if simulated() and not os.environ.get("PARTNER_LARK_CLI"):
        return ["公司记忆表的单选项：（模拟）没查"], []
    want = {"project": entry["company_project"], "name": entry["name"]}
    lines, todo, missing, unread = [], [], [], []
    for table, field, what in BASE_FIELDS:
        got = base_field(table, field)
        if not got or got.get("type") != "select":
            unread.append(f"{table}.{field}")
            continue
        if want[what] in [o.get("name") for o in got.get("options") or []]:
            continue
        missing.append(f"{table}.{field} 缺「{want[what]}」")
        target = {"name": got["name"], "type": "select", "multiple": bool(got.get("multiple")),
                  "options": [*got["options"], {"name": want[what]}]}
        todo.append(f"{LARK_CLI} base +field-update --base-token {COMPANY_BASE} --table-id {table} --field-id {got['id']} "
                    f"--as user --json '{json.dumps(target, ensure_ascii=False)}' --yes")
    if unread:
        lines.append("公司记忆表的单选项：没读到 " + "、".join(unread) + "（lark-cli 用户身份可能过期），请助理核对")
    if missing:
        lines.append("公司记忆表的单选项：" + "；".join(missing) + "。补选项的命令留给助理（见下）")
    if not missing and not unread:
        lines.append(f"公司记忆表的单选项：「{want['project']}」「{want['name']}」四个字段里都有了")
    return lines, todo


def distill_automation(entry, dry=False):
    """The nightly 「公司记忆沉淀」 of a company bot, like DigitalSurgery's and TeleSurgery's: created when missing."""
    prompt = f"公司记忆沉淀时间到了。读 {DISTILL_GUIDE} 并照做（你是 {entry['name']}）。"
    if simulated() and not os.environ.get("PARTNER_ORCA_CLI"):
        return ["每晚的公司记忆沉淀：（模拟）没查也没建"], []
    code, out = orca("automations", "list", "--json")
    try:
        got = json.loads(out)
        autos = got.get("result", got)["automations"] if not code else None
    except (ValueError, KeyError, TypeError):
        autos = None
    if autos is None:
        return ["每晚的公司记忆沉淀：没查到 Orca 的定时任务，没建"], [f"建 {entry['name']} 每晚的公司记忆沉淀（Orca 没答上来，助理稍后再跑一次 bot-onboard add）"]
    mine = [a for a in autos if DISTILL in a.get("name", "") and (a.get("bot") or {}).get("botId") == entry["orca_id"]]
    if mine:
        return [f"每晚的公司记忆沉淀：已经有了（{mine[0]['name']}）"], []
    slots = [int(m.group(1)) * 60 + int(m.group(2)) for a in autos if DISTILL in a.get("name", "")
             for m in [re.search(r"BYHOUR=(\d+);BYMINUTE=(\d+)", a.get("rrule") or "")] if m]
    at = (max(slots) + 10) if slots else 21 * 60 + 30
    if at >= 23 * 60:                                # never into the night: share the last slot before 23:00
        at = 22 * 60 + 50
    hh, mm = divmod(at, 60)
    look = ["automations", "trigger-options", "--bot", entry["name"]]
    make = ["automations", "create", "--name", f"{DISTILL}（每晚 {hh:02d}:{mm:02d}）", "--bot", entry["name"],
            "--trigger", f"FREQ=DAILY;BYHOUR={hh};BYMINUTE={mm}", "--timezone", "Asia/Shanghai", "--prompt", prompt,
            "--runs-in", "new", "--results-to", "none", "--missed-run-grace-minutes", "720"]
    shown = "orca " + shlex.join(look) + "\norca " + shlex.join(make)
    if dry:
        return [f"每晚的公司记忆沉淀：还没有，会建在 {hh:02d}:{mm:02d}：\n{shown}"], []
    code, out = orca(*look)                          # Orca asks for this before an automation is created for a bot
    if code:
        return ["每晚的公司记忆沉淀：没建成（trigger-options 没答上来）"], ["建每晚的公司记忆沉淀：\n" + shown]
    code, out = orca(*make)
    if code:
        return [f"每晚的公司记忆沉淀：没建成（{out.splitlines()[-1][:100] if out else code}）"], ["建每晚的公司记忆沉淀：\n" + shown]
    return [f"每晚的公司记忆沉淀：已建，每晚 {hh:02d}:{mm:02d}"], []


# ---------------------------------------------------------------- add: everything, safe to run again

def add(who, world, kind, key=None, project=None, dry=False):
    """Onboard one bot completely. Every step looks first and changes only what is missing, so a second run changes
    nothing. Returns {"entry", "lines", "neal", "assistant", "polish"}; raises Failed when a step cannot be done."""
    if world not in roster.WORLDS or kind not in roster.KINDS:
        raise Failed(f"世界写 {' / '.join(roster.WORLDS)}，类型写 {' / '.join(roster.KINDS)}")
    rec, entry, asked_orca = resolve(who)
    if not rec and not entry:
        raise Failed(f"找不到 bot「{who}」：" + ("Orca 里没有这个名字或文件夹" if asked_orca else "Orca 没在运行，问不到"))
    if entry and entry.get("other_tenant"):
        raise Failed(f"{entry['name']} 是别人飞书团队里的 bot，接入命令不碰它")
    lines, neal, assistant, data, polish = [], [], [], roster.read(), False
    label = (entry or rec)["folder"]
    if entry:
        if (entry["world"], entry["kind"]) != (world, kind):
            raise Failed(f"{entry['name']} 已在名单上，是 {entry['world'] or '前台'} / {entry['kind']}；要改世界或类型请直接改 config/bots.json")
        entry = next(b for b in data["bots"] if b["folder"] == entry["folder"])
        linked, notes = link_app(entry, rec)
        assistant += notes
        swapped = refresh_dm(entry)
        changed = linked or swapped
        lines.append("名单：已经在 config/bots.json 里" + (f"，补上了飞书应用（profile {entry['apps'][0]['profile']}）" if linked
                                                    else "，私聊换成了 chat id" if swapped else "，没动"))
    else:
        if (rec.get("folder") or "") in {e["folder"] for e in data.get("exempt", [])}:
            raise Failed(f"{rec['name']} 在豁免名单里：要接入先从 config/bots.json 的 exempt 里拿掉")
        entry, notes = make_entry(rec, world, kind, key, project)
        assistant += notes
        data["bots"].append(entry)
        changed = True
        lines.append(f"名单：{'会加' if dry else '已加'}进 config/bots.json（key {entry['key']}，{WORLD_CN[world]} / {KIND_CN[kind]}，"
                     + (f"profile {entry['apps'][0]['profile']}）" if entry["apps"] else "还没接飞书应用）"))
    if not entry["apps"]:
        lines.append("飞书：它还没接飞书应用，先不建 lark-cli profile，也不能以它的名义推卡；规则、partner、记忆照常接入")
        neal.append(f"在 Orca 里给 {entry['name']} 接上飞书应用，并在飞书里给它发一条消息；然后让助理重跑 "
                    f"bin/bot-onboard add {entry['name']} --world {world} --kind {kind}，补上 profile 和私聊")
    if entry.get("dm_pending"):
        neal.append(f"在飞书里给 {entry['name']} 发一条消息（它的私聊 id 还查不到，现在先按你的用户 id 推）")
    if changed and not dry:
        kept = save_roster(data, label)
        lines.append(f"名单：原文件备份在 {kept}")
    if dry and changed:
        # the steps below read the list: let them see the entry without writing anything
        roster._cache["data"] = roster.check(data)
    try:
        soul_lines, polish = write_soul(entry, dry)
        lines += soul_lines
        lines.append(set_model(rec, dry) if rec else "模型：Orca 没在运行，没核对")
        if entry["apps"]:
            line, todo = lark_profile(entry["apps"][0]["profile"], dry)
            lines.append(line)
            if todo:
                assistant.append(todo)
        if world == "company":
            got, todo = base_options(entry)
            lines += got
            assistant += todo
            got, todo = distill_automation(entry, dry)
            lines += got
            assistant += todo
            lines.append(distill_row(entry, dry))
        lines.append(write_docs(dry, label))
    finally:
        if dry:
            roster._cache.clear()
    if not dry:
        code, out = tool("partner-rules", "check")
        lines.append("核对：partner-rules check " + ("通过" if code == 0 else "没过：" + out.splitlines()[0][:120]))
        if entry["apps"]:
            code, out = tool("feishu-push", "--as", entry["key"], "--to", "dm", "--title", "推卡通道接入预览", "--text", "预览，不会发出", "--dry-run")
            lines.append("核对：feishu-push --as " + entry["key"] + " 预览" + ("正常" if code == 0 else "没过：" + out.splitlines()[-1][:120]))
    if polish:
        assistant.append(f"需要助理润色：{entry['name']} 的 SOUL.md 是「原文 + 模板」拼的，把它原来的职责和限制揉进模板的段落"
                         f"（参照 aiinfra 的 SOUL），尤其是「我负责的项目」和各处「{LATER}」；改完跑 partner-rules check")
        if kind == "manager":
            assistant.append("模板里「代 Neal 发飞书消息」没给常设授权（从严）；它派 worker 前要把 skills/multi-agent-collab 链到它的 skills/")
    if changed:
        assistant.append("提交配置中心：config/bots.json、docs/REBUILD.md" + ("、automations/company-distill.md" if world == "company" else "")
                         + "（接入命令不提交、不推送）；docs/V14.md 里 reports.lead 的 --to 名单加上 " + entry["key"])
        assistant.append(f"按需：Assistant 的 SOUL.md 转交表加上 {entry['name']}" + (f"；实发一张测试卡 feishu-push --as {entry['key']} --to dm" if entry["apps"] else ""))
    return {"entry": entry, "lines": lines, "neal": neal, "assistant": assistant, "polish": polish, "changed": changed}


def exempt(who, reason, dry=False):
    """Write a bot down as deliberately not onboarded, with the reason; its temporary rules and open card go away."""
    if not reason.strip():
        raise Failed("豁免要写原因")
    rec, entry, _ = resolve(who)
    if entry:
        raise Failed(f"{entry['name']} 已在名单上，不能豁免")
    folder = (rec or {}).get("folder") or who
    if not rec and not (bots_dir() / folder).is_dir():
        raise Failed(f"找不到 bot「{who}」")
    data = roster.read()
    if folder in {e["folder"] for e in data.get("exempt", [])}:
        return ["豁免：已经在名单里，没动"]
    item = {"folder": folder, "name": (rec or {}).get("name") or folder, "reason": reason.strip()}
    if rec:
        item["orca_id"] = rec["id"]
    data.setdefault("exempt", []).append(item)
    lines = [f"豁免：{'会' if dry else '已'}写进 config/bots.json（{item['name']}：{item['reason']}）"]
    if dry:
        return lines
    save_roster(data, folder)
    path = bots_dir() / folder / "SOUL.md"
    if path.is_file() and TEMP.search(path.read_text()):
        write(path, without_temp(path.read_text()), folder)
        lines.append("临时规则：已从它的 SOUL.md 去掉")
    key = default_key(folder)
    if (card_of(key) or {}).get("state") == "decide":
        code, _ = push("--task", f"onboard-{key}", "--state", "done", "--no-ping")
        lines.append("决策卡：" + ("已收起" if code == 0 else "没收起，助理手工收"))
    lines.append(write_docs(label=folder))
    st = load_state()
    st["bots"].pop(folder, None)
    save_state(st)
    log(f"{folder}: exempt ({reason.strip()[:80]})")
    return lines


# ---------------------------------------------------------------- the tick

def report(rec, dry=False):
    """What Neal was waiting for, on the same task as the question. One card: the question was a lone one, so its task
    closed when he answered, and this call starts the task's (green, finished) card. A new card rings like any new
    message. `--notify` is left out on purpose: on a task without a live card it would send a second card (the result
    card) next to this one, with the same content."""
    name, got = short(rec["name"], 16), rec["result"]
    todo = len(got["assistant"])
    text = "\n".join([
        f"**待你：{got['neal'][0]}**" if got["neal"] else "**不用你动手**",
        f"- 按你的回答接成：{WORLD_CN[rec['world']]} / {KIND_CN[rec['kind']]}，推卡用 `--as {rec['key']}`",
        "- 已做：进名单、规则文件和共用规则、模型、推卡通道、重建文档",
        *([f"- 留给助理 {todo} 件（润色规则文件、提交配置中心等）：对助理说「收尾 {name} 的接入」，清单在 `partner onboard status`"] if todo else []),
    ])
    args = ["--to", "dm", "--task", f"onboard-{rec['key']}", "--title", f"新助手接入：{name}", "--state", "done", "--text", text]
    code, out = push(*args, dry=dry)
    if code:
        raise Failed(f"结果卡没发出去：{out.splitlines()[-1][:160] if out else code}")
    return out


def tell_failure(rec):
    """Once per bot, after LATE failures in a row. If even this card fails, the tick's own status line still shows it."""
    text = (f"❌ **{short(rec['name'], 16)} 的接入连续 {rec['fails']} 次没做成**\n- 原因：{rec.get('why', '')[:80]}\n"
            "- 之后每小时再试一次，做成了会另发结果\n- 手工接入的办法在配置中心的重建文档里")
    code, _ = push("--to", "dm", "--title", "新助手接入没做成", "--text", text)
    return code == 0


def step(bot, rec, say, dry=False):
    """One bot's next step. Returns the stage it is in now: new | asked | added | waiting | closed."""
    key = rec.setdefault("key", default_key(bot["folder"]))
    rec["name"] = bot["name"]
    if not rec.get("safe"):
        made = [set_model(bot["orca"], dry) if bot.get("orca") else "模型：Orca 里查不到它，没设", temp_rules(bot["folder"], dry)]
        for ln in made:
            say(f"{bot['name']}：{ln}")
        if not dry:
            rec["safe"] = state.now()
            log(f"{bot['folder']}: safe part done: " + "; ".join(made))
    card = card_of(key)
    if card is None:
        if rec.get("asked"):
            say(f"{bot['name']}：卡发过了，但它的记录不见了；不重发，请助理手工接入")
            return "closed"
        if bot["source"] != "orca":
            say(f"{bot['name']}：只在 ~/.orca/bots 下有文件夹，Orca 里查不到，不发卡；请助理看是接入还是豁免")
            return "closed"
        out = ask(bot, key, dry)
        say(f"{bot['name']}：{'会' if dry else '已'}发一张决策卡问 Neal（哪个世界、项目经理还是助手）" + (f"\n{out}" if dry else ""))
        if not dry:
            rec["asked"] = state.now()
            log(f"{bot['folder']}: asked Neal (task onboard-{key})")
        return "asked"
    rec.setdefault("asked", card.get("asked_ts") or state.now())
    got = answer(card)
    if not got:
        if card.get("state") == "decide":
            say(f"{bot['name']}：已问 Neal，还没答，不重复发卡")
            return "waiting"
        say(f"{bot['name']}：决策卡已关但没有答案，不重发；请助理手工接入或豁免")
        return "closed"
    world, kind = got
    say(f"{bot['name']}：Neal 定了 {WORLD_CN[world]} / {KIND_CN[kind]}，{'会' if dry else ''}做其余接入")
    result = add(bot["folder"], world, kind, key=key, dry=dry)
    for ln in result["lines"] + ["要 Neal 做：" + x for x in result["neal"]] + ["要助理做：" + x for x in result["assistant"]]:
        say(f"  {ln}")
    if dry:
        return "added"
    rec.update(added=state.now(), world=world, kind=kind, key=result["entry"]["key"],
               result={k: result[k] for k in ("lines", "neal", "assistant")})
    log(f"{bot['folder']}: added as {world}/{kind}; " + " | ".join(result["lines"] + ["NEAL: " + x for x in result["neal"]]
                                                                + ["ASSISTANT: " + x for x in result["assistant"]]))
    return "added"


def check(dry=False, say=print):
    """Every bot that is on no list gets its next step; bots just added get their result card. Never raises: a bot
    that fails is logged and tried again, and does not stop the others. Returns 1 when something failed."""
    state.root().mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state.root() / "onboard.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0                                  # another run is at it
        st, bad = load_state(), 0
        try:
            found, _ = detect()
        except Exception as e:  # noqa: BLE001 - a broken list or a strange reply must not take the tick down
            log(f"detect failed: {type(e).__name__}: {e}")
            print(f"新 bot 接入：查不了（{type(e).__name__}: {str(e)[:120]}）", file=sys.stderr)
            return 1
        todo = [(b, st["bots"].setdefault(b["folder"], {"first_seen": state.now()})) for b in found]
        todo += [(None, r) for f, r in st["bots"].items() if r.get("added") and not r.get("reported") and f not in {b["folder"] for b in found}]
        for bot, rec in todo:
            name = bot["name"] if bot else rec.get("name", "?")
            if rec.get("told_fail") and state.now() - rec.get("tried", 0) < RETRY_AFTER_TOLD:
                continue
            try:
                if bot:
                    step(bot, rec, say, dry)
                if rec.get("added") and not rec.get("reported") and not dry:
                    report(rec)
                    rec["reported"] = state.now()
                    say(f"{name}：结果卡已发给 Neal")
                    log(f"{rec.get('key')}: result card sent")
                if not dry:
                    for k in ("fails", "why", "told_fail", "tried"):
                        rec.pop(k, None)
            except Exception as e:  # noqa: BLE001 - one bot's trouble stays its own; the next tick tries again
                bad = 1
                why = str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {e}"
                print(f"{name}：没做成：{why[:200]}", file=sys.stderr)
                if not dry:
                    rec.update(fails=rec.get("fails", 0) + 1, why=why[:300], tried=state.now())
                    log(f"{name}: FAILED ({rec['fails']}): {why[:300]}")
                    if rec["fails"] >= LATE and not rec.get("told_fail"):
                        with contextlib.suppress(Exception):
                            rec["told_fail"] = tell_failure(rec) and state.now()
            if not dry:
                save_state(st)
        if not todo:
            say("新 bot 接入：Orca 里的 bot 都在名单上或已豁免")
    return bad


def status(say=print):
    found, asked_orca = detect()
    recs = load_state()["bots"]
    if not asked_orca:
        say("Orca 没在运行或问不到：只看了 ~/.orca/bots 下的文件夹")
    for b in found:
        r = recs.get(b["folder"], {})
        stage = "已问 Neal，等回答" if r.get("asked") else "已做安全的部分，还没发卡" if r.get("safe") else "刚发现"
        say(f"{b['name']}（{b['folder']}）：不在名单上；{stage}" + (f"；连续失败 {r['fails']} 次：{r.get('why', '')[:80]}" if r.get("fails") else ""))
    for f, r in recs.items():
        if r.get("added") and f not in {b["folder"] for b in found}:
            say(f"{r.get('name', f)}：已接入（{time.strftime('%m-%d %H:%M', time.localtime(r['added']))}）" + ("" if r.get("reported") else "，结果卡还没发出去"))
            for x in (r.get("result") or {}).get("neal", []):
                say(f"  要 Neal 做：{x}")
            for i, x in enumerate((r.get("result") or {}).get("assistant", []), 1):
                say(f"  留给助理 {i}. {x}")
    if not found:
        say("没有名单外的 bot")
    return 0


def register(sub):
    p = sub.add_parser("onboard", help="new bots: the safe part at once, one card to Neal, the rest once he answered")
    q = p.add_subparsers(dest="cmd", required=True)
    c = q.add_parser("check")
    c.add_argument("--dry-run", action="store_true", help="say what would be done; nothing is written or sent")
    c.set_defaults(run=lambda a: check(a.dry_run))
    q.add_parser("status").set_defaults(run=lambda a: status())
