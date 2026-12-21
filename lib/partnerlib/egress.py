"""按受众检查文字、实体、链接和敏感信息。

PARTNER_MEMORY, or the file ~/.config/partner/memory.json, is JSON {world: [folders]}: where each world's memories
are. Without either, nothing can be told apart, so nothing but a note to oneself may go out. Run index after changes.
Sources use those folders, a world:path argument or a 世界： / world: label. Mark short names
with [[name]] or an 实体： / entities: line. Only hashes, grouped by world
and normalized length, go to labels.json. No draft or refusal is persisted.
"""
import hashlib
import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import unquote

from . import state

AUDIENCES = {"self": set(state.WORLDS), "company_group": {"company"}, "company_person": {"company"},
             "study": {"study"}, "supervisor": {"study"}, "family": {"life"}, "public": set()}
UNCERTAIN = "不确定，先不发"
WIDTH = 24
WORLD = re.compile(r"(?im)^\s*[-* ]*(?:世界|world)\s*[:：]\s*['\"]?(\w+)")
ENTITY = re.compile(r"(?im)^\s*[-* ]*(?:实体|标记实体|entities|entity)\s*[:：]\s*(.+)$")
MARK = re.compile(r"\[\[([^\]\n]+)]]|【实体[：:]([^】]+)】|\{\{(?:entity:)?([^}\n]+)}}")
LINK = re.compile(r"(?i)(?:https?://)?(?:[\w-]+\.)*(?:dropbox\.com|dropboxusercontent\.com|feishu\.cn|larksuite\.com)"
                  r"(?:/[^\s<>\"'。，、；！）)\]]*)?")
SECRET = re.compile(
    r"""(?aix)
    (?:\b(?:[\w-]*?(?:token|secret|password|passwd)|pwd|(?:api|access|private|secret)[_ -]?key|key)\b
       |密码|口令|密钥|令牌|凭据|秘钥)["']?\s*(?:[:=]|为|是|\bis\b)\s*["']?[^\s"']+
    | \b(?:Bearer|Authorization:\s*Basic)\s+\S+ | -----BEGIN\s+[\w ]*PRIVATE\ KEY-----
    | \b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|AGE-SECRET-KEY-|t-|u-)[\w-]{10,}
    | \beyJ[\w-]+\.[\w-]+\.[\w-]+ | https?://[^/\s:]+:[^/\s@]+@
    | https?://(?:hc-ping\.com|healthchecks\.io/ping)/\S+""")
PERSONAL = re.compile(
    r"(?aix)(?<!\d)(?:\d{17}[\dX]|\d{15}|(?:\+?86[ -]?)?1[3-9](?:[ -]?\d){9}"
    r"|\+\d{1,3}(?:[ ().-]?\d){7,12}|0\d{2,3}-\d{7,8}|\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4})(?!\d)"
    r"|\b(?:[STFGM]\d{7}[A-Z]|[A-Z]{1,2}\d{6}\([0-9A]\))"
    r"|(?:身份证(?:号)?|证件号|护照号|学号|电话(?:号码)?|手机号?|联系方式|\b(?:phone|id|passport|mobile|tel)\b)"
    r"\s*[:#=]?\s*\+?[A-Z]{0,3}[- (]?\d[\dA-Z ().-]{4,}")
PATIENT = re.compile(      # data about one patient, not the word: product texts say 患者 all day
    r"(?i)(?:病案号|病历号|住院号|门诊号|床号|\bMRN)\s*[:：#]?\s*[A-Z]{0,3}\d+|(?:患者|病人|病患|\bpatient)\s*(?:姓名|名字|编号|name|id)?\s*[:：]\s*\S+"
    r"|(?:患者|病人|病患)[\u4e00-\u9fff]{2,3}[，,\s]*(?:男|女|\d{1,3}\s*岁)|诊断\s*[:：]\s*\S+"
    r"|(?:患者|病人|病患|\bpatient)\s*(?:编号|id|no\.?)\s*#?\s*[A-Z]{0,3}\d+")
OVERVIEW = re.compile(r"(?i)私[人密]总览|个人总览|跨世界总览|三个世界总览|private[ _-]*overview")


def _hash(s):
    return hashlib.sha256(s.encode()).hexdigest()


def _normal(text):
    chars, offsets = [], []
    for i, char in enumerate(text):
        for c in unicodedata.normalize("NFKC", char).casefold():
            if c.isalnum():
                chars.append(c)
                offsets.append(i)
    return "".join(chars), offsets


def _links(text):
    for m in LINK.finditer(text):
        url = re.sub(r"(?i)^https?://", "", m.group()).split("?")[0].split("#")[0].rstrip("/")
        yield _hash(unquote(url)), url.split("/")[0]


def memory_config():
    raw = os.environ.get("PARTNER_MEMORY")
    if raw is None:
        if os.environ.get("PARTNER_STATE"):
            return {}
        raw = (Path.home() / ".config/partner/memory.json").read_text()     # missing: OSError, "not sure, don't send"
    return json.loads(raw)


def _folders():
    config = memory_config()
    if not isinstance(config, dict) or config.keys() - state.WORLDS.keys():
        raise ValueError
    folders = []
    for world, dirs in config.items():
        if not isinstance(dirs, list):
            raise ValueError
        for name in dirs:
            path = Path(name).expanduser().resolve(strict=True)
            if not path.is_dir() or any(w != world and (path.is_relative_to(p) or p.is_relative_to(path))
                                        for w, p in folders):
                raise ValueError
            folders.append((world, path))
    return folders


def _label(text, default=None):
    labels = {v: w for w, v in state.WORLDS.items()}
    for tag in WORLD.findall(text):
        world = labels.get(tag, tag.lower())
        if world not in state.WORLDS or default and world != default:
            raise ValueError
        default = world
    if not default:
        raise ValueError
    return default


def _add(bucket, text):
    norm, _ = _normal(text)
    bucket.setdefault(str(WIDTH), set()).update(_hash(norm[i:i+WIDTH]) for i in range(len(norm)-WIDTH+1))
    names = [next(filter(bool, match)) for match in MARK.findall(text)]
    for line in ENTITY.findall(text):
        names.extend(re.split("[,，、;；|]", line))
    for name in names:
        word, _ = _normal(name)
        if word:
            bucket.setdefault(str(len(word)), set()).add(_hash(word))
    bucket.setdefault("links", set()).update(key for key, _ in _links(text))


def _files(folders):
    files_by_world = {w: [] for w in state.WORLDS}
    for world, root in folders:
        for folder, _, files in root.walk(on_error=_unreadable):
            for name in files:
                path = folder / name
                if path.suffix.lower() == ".md":
                    if path.is_symlink() or not path.is_file():
                        raise ValueError
                    files_by_world[world].append(path)
    return files_by_world


def _stamp(paths):
    return {_hash(f"{p}:{p.stat().st_ctime_ns}") for p in paths}


def _build(files):
    labels = {}
    for world, paths in files.items():
        labels[world] = {"files": _stamp(paths)}
        for path in paths:
            text = path.read_text()
            _add(labels[_label(text, world)], text)
    return labels


def _unreadable(error):
    raise error


def index():
    try:
        labels = _build(_files(_folders()))
        root = state.root()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=root, mode="w", delete=False) as tmp:
            json.dump(labels, tmp, default=sorted)
        Path(tmp.name).replace(root / "labels.json")
    except (OSError, ValueError, TypeError, RuntimeError):
        raise state.Refused(UNCERTAIN) from None
    print("受众索引已更新")


def _load(folders):
    path = state.root() / "labels.json"
    files = _files(folders)
    if not path.exists():
        return _build(files)
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or data.keys() != state.WORLDS.keys():
        raise ValueError
    for world, bucket in data.items():
        for n, hashes in bucket.items():
            if (n not in ("links", "files") and int(n) < 1) or not isinstance(hashes, list):
                raise ValueError
            bucket[n] = set(hashes)
        # A newly written memory must be protected even before the next index run.
        if files[world] and _stamp(files[world]) != bucket.get("files"):
            data[world] = _build({world: files[world]})[world]
    return data


def _match(text, bucket):
    norm, offsets = _normal(text)
    for width, hashes in bucket.items():
        if width in ("links", "files"):
            continue
        n = int(width)
        for i in range(len(norm)-n+1):
            if _hash(norm[i:i+n]) in hashes:
                return " ".join(text[offsets[i]:offsets[i+n-1]+1].split())[:40]


def check(text, audience, sources=()):
    """Return short reasons. Quote ordinary overlaps, never credentials or personal numbers."""
    if audience not in AUDIENCES:
        return [UNCERTAIN]
    clean = unicodedata.normalize("NFKC", text)
    if SECRET.search(clean):
        return ["含密钥、令牌或密码，已隐藏"]
    if PERSONAL.search(clean):
        return ["含证件号或电话，已隐藏"]
    if m := PATIENT.search(clean):
        return [f"含患者信息「{m.group()}」"]
    if audience != "self" and (m := OVERVIEW.search(_normal(clean)[0])):
        return [f"仅限本人「{m.group()}」"]
    if audience == "self" and not sources:
        return []
    try:
        folders = _folders()
        labels = _load(folders)
        for source in sources:
            tag, _, name = os.fspath(source).partition(":")
            declared = tag if tag in state.WORLDS else None
            path = Path(name if declared else source).expanduser().resolve(strict=True)
            if not path.is_file():
                return [UNCERTAIN]
            folder_world = next((w for w, root in folders if path.is_relative_to(root)), None)
            if declared and folder_world and declared != folder_world:
                return [UNCERTAIN]
            body = path.read_text()
            _add(labels[_label(body, folder_world or declared)], body)
        allowed = AUDIENCES[audience]
        problems = []
        for key, host in _links(clean):
            worlds = {w for w, bucket in labels.items() if key in bucket.get("links", ())}
            if not worlds and audience != "self":
                problems.append(UNCERTAIN)
            elif worlds - allowed:
                problems.append(f"跨世界链接「{host[:40]}」")
        for world in sorted(state.WORLDS.keys() - allowed):
            if words := _match(text, labels[world]):
                problems.append(f"含{state.WORLDS[world]}内容「{words}」")
        return list(dict.fromkeys(problems))
    except (OSError, ValueError, AttributeError, TypeError, RuntimeError):
        return [UNCERTAIN]


def _check(args):
    problems = check(sys.stdin.read(), args.to, args.source)
    if args.json:
        print(json.dumps(problems, ensure_ascii=False))
        return 3 if problems else 0
    if problems:
        raise state.Refused("\n".join(problems))
    print("可以发")


def register(sub):
    commands = sub.add_parser("egress").add_subparsers(required=True)
    commands.add_parser("index").set_defaults(run=lambda a: index())
    p = commands.add_parser("check")
    p.add_argument("--to", choices=AUDIENCES, required=True)
    p.add_argument("--source", action="extend", nargs="+", default=[])
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_check)
