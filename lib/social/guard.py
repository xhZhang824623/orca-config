"""Life-only files, offline image ingestion and public audience checks."""

import hashlib
import html
import io
import json
import os
import re
import subprocess
import tempfile
import unicodedata
from functools import cache
from pathlib import Path
from urllib.parse import unquote

from PIL import Image, ImageOps

REPO = Path(__file__).resolve().parents[2]
RULES = {
    "公司或仓库 (CSR/csrbtx/Sentire/TeleSurgery)": r"(?<![a-z])csr(?![a-z])|csrbtx|sentire|tele[-_ ]?surgery|digital[-_ ]?surgery|康诺|思腾",
    "科研或课程 (CUHK/MedAir)": r"cuhk|med[-_ ]?air|港中文|香港中文大学|(?:csci|engg|cmsc)\s*\d{4}|未公开实验",
    "内部链接或地址 (HoloWAN/内网)": r"holowan|localhost|(?:^|[^\d])(?:10|127|192\.168|169\.254|172\.(?:1[6-9]|2\d|3[01]))\.\d|\[(?:f[cd]|fe80|::1)|\.(?:local|lan|corp|internal|intranet)(?![a-z])|(?:gitlab|intranet|jenkins|jira)\.",
    "私有文件或路径": r"dropbox|feishu\.cn|larksuite\.com|orca[-_]backup|partner[-_]core|worklog|工作日志|(?:^|[\s(])(?:~|[a-z]:)[/\\]|/(?:home|users|mnt|srv|private|tmp|data|lab|experiments?|research|workspace|volumes|opt|root|var|etc)/|\.ssh/|file://",
    "邮箱（已隐藏）": r"[\w.%+\-]+\s*@\s*[\w.-]+\.[a-z]{2,}",
    "个人证件或电话（已隐藏）": r"(?<!\d)(?:\d{17}[\dx]|\d{15}|1[3-9]\d{9}|[stfgm]\d{7}[a-z]|[a-z]{1,2}\d{6}\([a-z0-9]\)|[eg]\d{8})(?!\d)|(?:护照|证件|身份证|passport)\s*[号:=]*\s*[a-z0-9]{4,}",
    "凭据（已隐藏）": r"(?:secret|token|password|api[ _-]?key|密码|密钥)\s*[:=]|bearer\s+\S+|-----BEGIN .*PRIVATE KEY|(?:sk-|ghp_|github_pat_)\w{8,}",
}


class Refused(Exception):
    """Safe to display to the local operator."""


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe_path(path):
    # Reject before opening. The bot's deployment also excludes unrelated mounts.
    require(
        ".." not in path.parts
        and not re.search(
            r"(?i)dropbox|cuhk|medair|sentire|telesurgery|csrbtx|worklog|/csr(?:/|$)|/\.orca/bots/", str(path)
        ),
        "路径不属于个人社媒工作区",
    )
    for part in [*reversed(path.parents), path]:
        require(not part.is_symlink(), "拒绝符号链接")
    if path.is_file():
        require(path.stat().st_nlink == 1, "拒绝硬链接")
    return path


def save(path, obj):
    safe_path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(encoded(obj))
        out.flush()
        os.fsync(out.fileno())
    Path(out.name).replace(path)


def load(path):
    return json.loads(safe_path(path).read_bytes())


def findings(text):
    for _ in range(2):
        text = html.unescape(unquote(text))
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return [name for name, rule in RULES.items() if re.search(rule, text, re.I | re.M)]


def check(root, fields):
    """Only pass text on stdin. Never inherit partner memory paths or platform tokens."""
    hits = [f"{name} · {hit}" for name, value in fields.items() for hit in findings(value)]
    require(not hits, "禁止外发，命中 " + "、".join(hits))
    partner = Path(os.getenv("SOCIAL_PARTNER", REPO / "bin/partner"))
    require(partner.is_absolute() and os.access(partner, os.X_OK), "缺少 partner，禁止外发")
    state = safe_path(root / "guard")
    safe_path(state / "labels.json")
    env = dict(
        HOME=str(root),
        PATH="/usr/bin:/bin",
        PYTHONDONTWRITEBYTECODE="1",
        PARTNER_STATE=str(state),
        PARTNER_MEMORY='{"life":[]}',
    )
    try:
        run = subprocess.run(
            [partner, "egress", "check", "--to", "public", "--json"],
            input="\n\n".join(fields.values()),
            text=True,
            capture_output=True,
            timeout=25,
            cwd=root,
            env=env,
            check=False,
        )
        problems = json.loads(run.stdout)
    except (ValueError, OSError, subprocess.TimeoutExpired):
        raise Refused("partner 检查不可用，禁止外发") from None
    if run.returncode or problems != []:
        reasons = ("密钥", "证件", "患者", "链接", "公司", "学业", "生活", "仅限本人", "不确定")
        labels = [key for key in reasons if key in str(problems)]
        raise Refused("partner 禁止外发，命中 " + ("、".join(labels) or "检查失败"))


@cache
def ocr_engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def photo(root, name):
    """Only accept one regular file in inbox. Decode pixels and strip EXIF/PNG text."""
    inbox = root / "inbox"
    path = inbox / name
    require(
        path.parent == inbox and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"},
        "图片须为 inbox 直属 PNG、JPEG 或 WebP 文件",
    )
    require(safe_path(path).is_file() and path.stat().st_size <= 15_000_000, "图片不存在或过大")
    try:
        with Image.open(io.BytesIO(path.read_bytes()), formats=["JPEG", "PNG", "WEBP"]) as im:
            require(im.width * im.height <= 20_000_000 and not im.is_animated, "仅支持静态小图")
            pixels = ImageOps.exif_transpose(im).convert("RGB")
            pixels.info.clear()
            pixels.thumbnail((1800, 1800))
            output = io.BytesIO()
            pixels.save(output, format="PNG")
        rows, _ = ocr_engine()(output.getvalue())
    except Exception as exc:
        raise Refused("图片解码或本地 OCR 失败，禁止外发") from exc
    lines = [row[1] for row in rows or []]
    check(root, {"图片": path.name + "\n" + "\n".join(lines) + "\n" + "".join(lines)})
    return output.getvalue(), "\n".join(lines)
