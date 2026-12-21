"""记忆体检、补背景原因、查出处和按世界导出。

One fact per Markdown file under PARTNER_MEMORY ({world: [folders]}).
Fields can be Markdown lines or simple front matter. Example:
事实：周五复习
来源：课程表
记下：2026-12-03 · 最近确认：12-17
用途：周计划
有效期：2027-01-31
"""
import json
import os
import re
import tempfile
import unicodedata
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from . import egress, state

FIELDS = {
    "fact": ("事实", "fact"), "source": ("来源", "出处", "source"),
    "date": ("记下", "日期", "记录日期", "date", "created"),
    "confirmed": ("最近确认", "最后确认", "确认", "confirmed", "last_confirmed"),
    "expires": ("有效期", "有效至", "过期", "expires", "valid_until"),
    "use": ("用途", "用处", "使用", "use", "purpose", "used_for"),
}
CAUSES = ("not_recorded", "not_recalled")


def _date(raw, recorded=None):
    try:
        if recorded and re.fullmatch(r"\d\d-\d\d", raw):
            year = recorded.year + (raw < recorded.isoformat()[5:])
            raw = f"{year}-{raw}"
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _parse(body):
    fields = {}
    prose = []
    for line in re.split(r"\n|\s+·\s+", body):
        line = line.strip(" \t#*-")
        if not line:
            continue
        parts = re.split(r"[：:]", line, maxsplit=1)
        if len(parts) == 2:
            fields[parts[0].lower().strip("* ")] = parts[1].strip(" \t*'\"")
        else:
            prose.append(line)
    data = {key: next((fields[k] for k in names if k in fields), "") for key, names in FIELDS.items()}
    data["fact"] = data["fact"] or " ".join(prose)
    return data


def _unreadable(error):
    raise error


def _memories(only=None):
    try:
        config = json.loads(os.environ.get("PARTNER_MEMORY", "{}"))
        if not isinstance(config, dict) or config.keys() - state.WORLDS.keys():
            raise ValueError
        for world, folders in config.items():
            if only and world != only:
                continue
            if not isinstance(folders, list):
                raise ValueError
            for folder in folders:
                root = Path(folder).expanduser().resolve(strict=True)
                for parent, _, files in root.walk(on_error=_unreadable):
                    for name in sorted(files):
                        p = parent / name
                        if p.suffix.lower() != ".md":
                            continue
                        if p.is_symlink():
                            raise ValueError
                        body = p.read_text()
                        yield dict(world=world, path=str(p), body=body, **_parse(body))
    except (OSError, ValueError, TypeError, RuntimeError):
        raise state.Refused("记忆目录或文件读不到，请检查配置") from None


def _safe(value, field=""):
    # Check the original lines, before JSON escaping changes word boundaries.
    if isinstance(value, dict):
        return all(_safe(v, k) for k, v in value.items())
    if isinstance(value, list):
        return all(_safe(v, field) for v in value)
    if isinstance(value, (float, int)) and field in {"at", "created", "updated"}:
        return True
    if field == "id" and re.fullmatch(r"[a-z]{1,2}-[0-9a-f]{8}", str(value)):
        return True  # Store-generated object ID
    return not egress.check(f"{field}: {value}", "self")


def _fact(m):
    text = unicodedata.normalize("NFKC", m["fact"]).casefold()
    return m["world"], "".join(c for c in text if c.isalnum())


def report(month=None):
    now = datetime.fromtimestamp(state.now())
    month = month or now.strftime("%Y-%m")
    try:
        start = datetime.strptime(month, "%Y-%m")
        end = start.replace(year=start.year + (start.month == 12), month=start.month % 12 + 1)
    except ValueError:
        raise state.Refused("月份请写成年月，如 2027-01") from None
    counts = dict.fromkeys(CAUSES, 0)
    for world in state.WORLDS:
        with state.Store(world, "health") as s:
            for event in s.history(action="asked_background", since=start.timestamp()):
                if event["at"] < end.timestamp():
                    counts[event["why"]] += 1

    memories = list(_memories())
    facts = Counter(_fact(m) for m in memories)
    problems, expired = [], 0
    for m in memories:
        issues = []
        recorded = _date(m["date"])
        last = _date(m["confirmed"], recorded) or recorded
        expires = _date(m["expires"])
        if not m["source"]:
            issues.append("缺来源")
        if not recorded:
            issues.append("缺日期")
        if last and (now.date() - last).days >= 180:
            issues.append("180 天未确认")
        if _fact(m)[1] and facts[_fact(m)] > 1:
            issues.append("事实重复")
        if expires and expires < now.date():
            expired += 1
            issues.append("已过期")
        if issues:
            problems.append(dict(world=m["world"], path=m["path"] if _safe(m["path"]) else "已隐藏", issues=issues))
    return dict(month=month, total=len(memories), expired=expired,
                expired_share=expired / len(memories) if memories else None,
                problems=problems, asked_background=sum(counts.values()), causes=counts)


def _print_report(a):
    r = report(a.month)
    if a.json:
        print(json.dumps(r, ensure_ascii=False))
        return
    share = "没有样本" if not r["total"] else f"{r['expired_share']:.1%}"
    print(f"记忆 {r['total']} 条，过期占比{share}")
    print(f"{r['month']} 补背景 {r['asked_background']} 次，没记下 {r['causes']['not_recorded']} 次，"
          f"没调出 {r['causes']['not_recalled']} 次")
    for item in r["problems"]:
        print(f"{state.WORLDS[item['world']]} · {Path(item['path']).name[:24]}，{'、'.join(item['issues'])}"[:60])


def _asked(a):
    if not _safe(a.what):
        raise state.Refused("补背景记录里有敏感信息")
    with state.Store(a.world, "health") as s:
        s.log("asked_background", what=a.what, why=a.why)
    print("已记下补背景的原因")


def _where(a):
    hits = [{k: m[k] for k in ("world", "path", "fact", "source", "use")} for m in _memories()
            if all(word.casefold() in m["body"].casefold() for word in a.words) and _safe(m)]
    if a.json:
        print(json.dumps(hits, ensure_ascii=False))
        return
    if not hits:
        print("没找到可显示的记忆")
    for m in hits:
        print(f"{state.WORLDS[m['world']]} · {Path(m['path']).name[:24]} · {m['fact'][:24]}")
        print("来源 " + (m["source"][:55] or "没记下"))
        print("用途 " + (m["use"][:55] or "没记下"))


def export(world, out):
    with state.Store(world, "health") as s:
        objects = s.find()
        events = [e for e in s.history() if e["action"] != "receipt"]
    data = {"world": world}
    skipped = 0
    for key, records in (("memories", _memories(world)), ("objects", objects), ("events", events)):
        data[key] = []
        for rec in records:
            if _safe(rec):
                data[key].append(rec)
            else:
                skipped += 1
    try:
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=out, delete=False) as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        Path(f.name).replace(out / f"{world}.json")
    except OSError:
        raise state.Refused("导出目录写不进去") from None
    print(f"已导出{state.WORLDS[world]}记录，跳过敏感记录 {skipped} 条")


def register(sub):
    commands = sub.add_parser("health").add_subparsers(required=True)
    p = commands.add_parser("report")
    p.add_argument("--month", nargs="?", metavar="YYYY-MM")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_print_report)
    p = commands.add_parser("asked-background")
    p.add_argument("--world", choices=state.WORLDS, required=True)
    p.add_argument("--what", required=True)
    p.add_argument("--why", choices=CAUSES, required=True)
    p.set_defaults(run=_asked)
    p = commands.add_parser("where")
    p.add_argument("words", nargs="+")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=_where)
    p = commands.add_parser("export")
    p.add_argument("--world", choices=state.WORLDS, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(run=lambda a: export(a.world, a.out))
