"""Local, immutable draft packages and single-use owner receipts."""

import json
import re
import shlex
import tempfile
import time
from pathlib import Path

from .compose import STYLE, parse_tweet
from .guard import REPO, check, encoded, load, require, safe_path, save, sha

ACTIONS = {
    "x-api": "发布 X",
    "x-browser": "填写 X 草稿",
    "medium-browser": "填写 Medium 草稿",
    "medium-legacy": "保存 Medium 接口草稿",
    "xhs-browser": "填写小红书草稿",
    "reply": "仅导出回复草稿",
}
FOLDERS = ("guard", "inbox", "drafts", "records", "profiles", "evidence", "metrics", "bot/skills/social-ops")


def init(root, sandbox):
    require(not root.exists() or not any(root.iterdir()), "请使用新的个人线目录")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    for folder in FOLDERS:
        (root / folder).mkdir(parents=True)
    (root / "bot/SOUL.md").write_bytes((REPO / "templates/social-assistant-SOUL.md").read_bytes())
    skill = "skills/social-ops/SKILL.md"
    (root / "bot" / skill).write_bytes((REPO / skill).read_bytes())
    save(root / "style.json", STYLE)
    save(root / "topics.json", [])
    save(
        root / "workspace.json",
        dict(world="life", sandbox=sandbox, bot="social-assistant", mounts=[], quiet=["23:00", "08:30"]),
    )


def verify_root(root):
    require(root.is_dir() and root.stat().st_mode & 0o077 == 0, "请先 init 并保证目录权限 0700")
    cfg = load(root / "workspace.json")
    require(
        cfg["world"] == "life" and cfg["mounts"] == [] and type(cfg["sandbox"]) is bool,
        "仅允许无其他挂载的 life 工作区",
    )
    for folder in FOLDERS:
        require(safe_path(root / folder).is_dir(), "工作区不完整")
    return cfg["sandbox"]


def identifier(name):
    require(re.fullmatch("[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name), "无效编号")
    return name


def actions(m):
    return ["reply"] if m["kind"] == "reply" else [a for a in ACTIONS if a != "reply"]


def prompt(m, action):
    return "确认" + ACTIONS[action] + " " + m["sha256"][:12]


def inspect_text(root, files):
    fields = {}
    for name, data in files.items():
        if name.endswith(".json"):
            # Scan decoded values (including escaped unicode) and each full platform copy.
            obj = json.loads(data)
            fields[name] = encoded(obj).decode()
            if name == "x.json":
                for i, tweet in enumerate(obj):
                    result = parse_tweet(tweet["text"])
                    require(result.valid and result.weightedLength == tweet["weight"], "X 权重异常")
                    fields[f"X {i}"] = tweet["text"]
        elif not name.endswith(".png"):
            fields[name] = data.decode()
    check(root, fields)


def create(root, name, files, kind="post"):
    folder = root / "drafts" / identifier(name)
    record = root / "records" / (name + ".json")
    require(not folder.exists() and not record.exists(), "编号已使用，改稿须换新编号")
    inspect_text(root, files)
    manifest = dict(
        id=name,
        kind=kind,
        world="life",
        sandbox=verify_root(root),
        files={key: sha(data) for key, data in files.items()},
    )
    manifest["sha256"] = sha(encoded(manifest))
    if kind == "post":
        title = files["xhs.txt"].decode().splitlines()[0]
        count = sum(key.startswith("card-") for key in files)
        posts = json.loads(files["x.json"])
        summary = (
            f"🔶 **三端样稿待确认**\n- 小红书《{title}》 · {count} 张图\n"
            f"- X 共 {len(posts)} 条 · 最高权重 {max(p['weight'] for p in posts)}\n"
            f"- Medium 长文 · {len(files['medium.md'].decode().split())} 词"
        )
    else:
        summary = f"🔶 **互动草稿待确认**\n- {json.loads(files['reply.json'])['text']}"
    # Group only the display label so a numeric prefix cannot resemble a phone number.
    version = "·".join(manifest["sha256"][i : i + 4] for i in range(0, 12, 4))
    summary += f"\n- 版本 `{version}` · 请核对全文和图片后逐项确认\n"
    check(root, {"预览": summary})
    manifest["preview_sha256"] = sha(summary.encode())
    manifest["history"] = ["drafted", "egress_checked", "awaiting_approval"]
    manifest["state"] = "awaiting_approval"
    manifest["receipts"] = {}
    with tempfile.TemporaryDirectory(dir=root / "drafts") as tmp:
        for key, data in files.items():
            (Path(tmp) / key).write_bytes(data)
        (Path(tmp) / "preview.md").write_text(summary)
        save(Path(tmp) / "manifest.json", manifest)
        Path(tmp).rename(folder)
    persist(root, manifest)
    return manifest


def persist(root, m):
    save(root / "records" / (m["id"] + ".json"), m)
    save(root / "drafts" / m["id"] / "manifest.json", m)


def read(root, name):
    folder = safe_path(root / "drafts" / identifier(name))
    m = load(root / "records" / (name + ".json"))
    require(
        m == load(folder / "manifest.json")
        and m["id"] == name
        and m["world"] == "life"
        and m["sandbox"] == verify_root(root),
        "清单或环境变化，停止执行",
    )
    require(
        {p.name for p in folder.iterdir()} == set(m["files"]) | {"manifest.json", "preview.md"},
        "草稿文件增减，需重新确认",
    )
    files = {}
    for key, digest in {**m["files"], "preview.md": m["preview_sha256"]}.items():
        require(Path(key).name == key, "草稿目录异常")
        data = safe_path(folder / key).read_bytes()
        require(sha(data) == digest, "草稿已改动，旧确认无效，请重新出稿")
        files[key] = data
    content = {key: m[key] for key in ("id", "kind", "world", "sandbox", "files")}
    require(m["sha256"] == sha(encoded(content)), "内容摘要不匹配")
    inspect_text(root, files)
    return m, files


def preview(root, name):
    m, files = read(root, name)
    lines = [files["preview.md"].decode()]
    lines += [f"{a}  {prompt(m, a)}" for a in actions(m)]
    cards = sorted(str(root / "drafts" / name / key) for key in files if key.startswith("card-"))
    if cards:
        lines.append(
            shlex.join(["bin/feishu-send-file", "--as", "social", "--to", "dm", "--dry-run", *cards])
        )
    return "\n".join(lines)


def credential(m, action, by, mid, quote):
    require(
        action in actions(m)
        and by == "neal"
        and re.fullmatch(r"om_[a-zA-Z0-9_-]{4,128}", mid)
        and quote == prompt(m, action),
        "需 Neal 本人飞书消息号和该版本、动作的完整确认原话",
    )
    return dict(confirmed_by=by, source_message_id=mid, quote=quote, sha256=m["sha256"], action=action)


def approve(root, a):
    m, _ = read(root, a.name)
    proof = credential(m, a.action, a.confirmed_by, a.source_message_id, a.quote)
    platform = a.action.split("-")[0]
    require(platform not in m["receipts"], "该平台已授权或执行，请勿重复")
    marker = root / "records" / ("message-" + sha(a.source_message_id.encode()))
    require(not marker.exists(), "此消息已用于确认")
    with marker.open("xb") as out:
        out.write(encoded(proof))
    m["receipts"][platform] = dict(proof=proof, state="approved", approved_at=time.time())
    m["history"].append("approved")
    m["state"] = "approved"
    persist(root, m)


def execute(root, a, base):
    from .adapters import deliver

    m, files = read(root, a.name)
    platform = a.action.split("-")[0]
    receipt = m["receipts"].get(platform, {})
    require(
        receipt.get("state") == "approved" and "intent" not in receipt, "尚未确认或已有执行记录，禁止重复操作"
    )
    proof = receipt["proof"]
    expected = credential(m, a.action, proof["confirmed_by"], proof["source_message_id"], proof["quote"])
    require(
        expected == proof == load(root / "records" / ("message-" + sha(proof["source_message_id"].encode()))),
        "确认凭据与执行动作不符",
    )
    if a.dry_run:
        return dict(dry_run=True, action=a.action, sha256=m["sha256"])
    if a.action == "reply":
        return json.loads(files["reply.json"])  # Local handoff only, no reply transport.
    receipt["intent"] = time.time()
    persist(root, m)  # Any interruption from here leaves an unreplayable intent.

    def progress(ids):
        receipt["posted_ids"] = ids.copy()
        persist(root, m)

    result = deliver(root, a.action, files, base, progress)
    state = "published" if a.action == "x-api" else "draft_filled"
    receipt.update(state=state, result=result)
    m["history"].append(state)
    m["state"] = state
    persist(root, m)
    return dict(state=state, result=result)
