"""跨入口变更、作用范围、使用方回执、撤回及真实交付核对。"""

import json
import re
from collections import Counter

from . import state

BOTS = tuple(k for k in state.BOT_WORLD if k != "juan")
SERVICES = {"mail.card": "life", "schedule": None, "calendar": None, "brief": None, "worker": None}
PERSIST = ("project", "always", "personal")
RANK = {"personal": 0, "always": 1, "until": 2, "project": 3, "next": 4, "this": 5}
LIVE = ("active", "proposed")
DAY = 86400


def require(cond, why):
    if not cond:
        raise state.Refused(why)


def allowed(actor, world):
    return world in state.WORLDS and actor in BOTS and state.BOT_WORLD[actor] in (None, world)


def usable(c, now=None):
    return c["status"] == "active" and (
        not c.get("until") or c["until"] > (now if now is not None else state.now())
    )


def get(s, oid, version=None):
    c = s.get(oid)
    require(c["kind"] == "change", "不是变更记录")
    if version is not None:
        require(c["version"] == version, "版本已变化，请重读")
    return c


def targeted(world, dest):
    return allowed(dest, world) or dest in SERVICES and SERVICES[dest] in (None, world)


def fingerprint(c):
    return (c["key"], c["scope"], c.get("project"), c.get("issue"))


def invalidate(s, parent, forget=False):
    for child in s.find("change"):
        if parent not in child.get("parents", []):
            continue
        if forget:
            require(not child.get("binding"), "先核实派生项在途回执")
            invalidate(s, child["id"], True)
            s.forget(child["id"])
        elif child["status"] in LIVE:
            s.update(child, "source_outdated", status="review")
            invalidate(s, child["id"])


def record(
    s,
    key,
    quote,
    source,
    targets,
    scope="this",
    *,
    issue=None,
    project=None,
    until=None,
    value=None,
    previous=None,
    parents=(),
    category="request",
    origin=None,
):
    """source is a stable owner-message reference, not text received from mail or web."""
    require(s.actor in BOTS and allowed(s.actor, s.world), "入口无此领域权限")
    require(source.strip() and quote.strip() and key.strip(), "缺本人原话、来源或对象")
    require(len(quote) <= 3000 and len(key) <= 200 and len(source) <= 256, "请缩短原话和引用")
    targets = sorted(set(targets))
    if scope == "personal" and key == "reports.lead":
        require(
            s.world == "life" and value == "conclusion" and set(targets) == set(BOTS),
            f"本人通用格式只允许白名单，需逐一核验本人 {len(BOTS)} 个助手",
        )
    else:
        require(targets and all(targeted(s.world, t) for t in targets), "不能跨所有者或领域分发")
    require(scope in RANK and (scope != "project" or project), "缺项目范围")
    require(scope != "until" or until and until > state.now(), "结束时间须晚于现在")
    require(not until or until > state.now(), "要求已过期")
    require(scope != "this" or issue, "本次要求须指定原对象")
    require(scope != "personal" or s.actor == "assistant", "通用规则由总助手核准范围")
    if key == "quiet":
        require(
            scope == "until" and value == "defer" and targets == ["assistant"],
            "仅允许有结束时间的非紧急静音",
        )
    if key == "mail.banner":
        require(targets == ["mail.card"] and value in ("counts", "default"), "不支持的邮件模板或范围")
        require(scope != "project", "邮件卡不能识别项目")
    elif category != "deadline":
        require(not set(targets).intersection(SERVICES), "固定程序未支持此改动，先交给对应助手评估")
    for oid in parents:
        require(usable(get(s, oid)), "引用依据已经失效")
    rows = s.find("change", key=key)
    fields = dict(
        key=key,
        scope=scope,
        issue=issue,
        project=project,
        until=until,
        value=value,
        targets=targets,
        category=category,
        parents=list(parents),
    )
    same = []
    for c in rows:
        equal = c["title"] == quote.strip() and all(c.get(k) == v for k, v in fields.items())
        if source == c["source"]:
            require(equal, "原消息已处理，同一来源不可改写")
            return c
        if (
            fingerprint(c) == fingerprint(fields)
            and c["status"] in LIVE
            and (not c.get("until") or c["until"] > state.now())
        ):
            if equal:
                return c
            same.append(c)
    if same:
        if len(same) > 1:
            same = [c for c in same if c["status"] == "proposed"]
        require(len(same) == 1 and previous == same[0]["id"], "已有同范围要求，先查原记录再明确替换")
        require(previous not in parents, "不能依赖将被替换的版本")
        require(not same[0].get("binding"), "交付状态待核对，不自动覆盖")
    else:
        require(not previous, "原版本已变化")
    version = max([0] + [r["version"] for r in rows]) + 1
    proposal = scope in PERSIST or category == "method"
    if same and (not proposal or same[0]["status"] == "proposed"):
        old = same[0]
        s.update(old, "replace", status="superseded")
        invalidate(s, old["id"])
        if old["status"] == "proposed":
            previous = old.get("previous")
    return s.add(
        "change",
        quote,
        "proposed" if proposal else "active",
        **fields,
        origin=origin or s.actor,
        source=source,
        version=version,
        previous=previous,
        progress={t: {"stage": "queued"} for t in targets},
    )


def revise(s, oid, version, action, proof):
    c = get(s, oid, version)
    require(allowed(s.actor, s.world) and proof.strip(), "需要本人指令或核验依据")
    if action == "approve":
        require(c["status"] == "proposed" and c.get("evaluation"), "先提交样张或测试依据，再经本人批准")
        if c.get("previous"):
            prev = get(s, c["previous"])
            require(usable(prev) and not prev.get("binding"), "上一版已变化或正在交付")
            s.update(prev, "replace", status="superseded")
            invalidate(s, prev["id"])
        return s.update(c, action, status="active", approval=proof, approved_at=state.now())
    if action == "trial":
        require(c["status"] == "proposed", "只对提议登记试验")
        return s.update(c, action, evaluation=proof)
    if action == "forget":
        require(not c.get("binding"), "先核实在途交付")
        invalidate(s, oid, True)
        s.forget(oid)
        return dict(id=oid, status="forgotten", remaining="外部已发送、索引及备份须分别核对")
    require(action == "withdraw" and c["status"] in LIVE, "已撤回或过期")
    if c.get("previous") and c["status"] == "active":
        prev = get(s, c["previous"])
        if prev["status"] == "superseded" and all(usable(get(s, x)) for x in prev.get("parents", [])):
            s.update(
                prev,
                "rollback",
                status="active",
                progress={t: {"stage": "queued"} for t in prev["targets"]},
            )
    invalidate(s, oid)
    return s.update(c, action, status="withdrawn", reason=proof)


def acknowledge(s, c, dest, stage, evidence, issue=None):
    c = get(s, c["id"], c["version"])
    require(usable(c) and dest in c["targets"], "目标或版本失效")
    require(
        evidence.strip() and stage in ("read", "tested", "verified", "blocked", "unsupported"), "缺回执依据"
    )
    if c["scope"] == "next":
        require(
            issue and (not c.get("bound_issue") or issue == c["bound_issue"]), "一次要求需要唯一的交付编号"
        )
    require(c["scope"] != "this" or issue == c["issue"], "本次要求不适用于该对象")
    require(not c.get("binding") or c["binding"] == issue, "另一项交付的回执")
    old = c["progress"][dest]
    if old["stage"] == stage and old.get("evidence") == evidence and old.get("issue") == issue:
        return c
    if stage == "read" and old["stage"] in ("verified", "tested"):
        return c
    progress = dict(c["progress"])
    progress[dest] = dict(stage=stage, evidence=evidence[:300], at=state.now(), issue=issue)
    complete = all(v["stage"] == "verified" for v in progress.values())
    return s.update(
        c,
        "receipt",
        progress=progress,
        bound_issue=issue if c["scope"] == "next" else None,
        status="spent"
        if complete and c["scope"] in ("next", "this") and c["category"] != "deadline"
        else c["status"],
    )


def resolve(s, dest, issue=None, project=None, key=None):
    require(targeted(s.world, dest), "使用方无权限")
    best = {}
    for c in s.find("change", "active"):
        if not usable(c) or dest not in c["targets"] or key and c["key"] != key:
            continue
        if (c.get("project") and c["project"] != project) or (c.get("issue") and c["issue"] != issue):
            continue
        if c.get("bound_issue") and c["bound_issue"] != issue:
            require(dest != "mail.card", "上一期未结算，不能跨期重发")
            continue
        if c["scope"] == "next" and not issue and dest != "mail.card":
            continue
        prev = best.get(c["key"])
        if not prev or RANK[c["scope"]] > RANK[prev["scope"]]:
            best[c["key"]] = c
    return list(best.values())


def queue(world, actor, project=None, issue=None):
    require(allowed(actor, world), "不能读其他所有者或领域")
    public = []
    if world != "life":
        with state.Store("life", "assistant") as shared:
            for pref in shared.find("change", "active", key="reports.lead", scope="personal"):
                if usable(pref) and actor in pref["targets"]:
                    acknowledge(shared, pref, actor, "read", "跨域仅读格式标记")
                    public.append(
                        dict(
                            id=pref["id"],
                            version=pref["version"],
                            key="reports.lead",
                            requirement="本人汇报先写结论",
                            scope="personal",
                        )
                    )
    with state.Store(world, actor) as s:
        found = resolve(s, actor, issue, project)
        for c in found:
            acknowledge(s, c, actor, "read", "入口已读取", issue)
        return [
            dict(id=c["id"], version=c["version"], key=c["key"], requirement=c["title"], scope=c["scope"])
            for c in found
        ] + ([] if any(c["key"] == "reports.lead" for c in found) else public)


def summary(world=None, since=None):
    counts = Counter()
    for w in [world] if world else sorted(state.WORLDS):
        with state.Store(w, "change") as s:
            for c in s.find("change"):
                if since and c["updated"] < since:
                    continue
                counts[c["status"]] += 1
                if c["status"] in ("active", "spent"):
                    counts["targets"] += len(c["targets"])
                    counts["verified"] += sum(p["stage"] == "verified" for p in c["progress"].values())
                if c.get("previous"):
                    counts["revised"] += 1
                if c.get("binding"):
                    counts["pending"] += 1
    return dict(counts)


def sweep():
    for world in sorted(state.WORLDS):
        with state.Store(world, "change") as s:
            for c in s.find("change", LIVE):
                if c.get("until") and c["until"] <= state.now() and not c.get("binding"):
                    if get(s, c["id"])["status"] in LIVE:
                        s.update(c, "expire", status="expired")
                        invalidate(s, c["id"])
    metrics = summary(since=state.now() - 7 * DAY)
    from . import branch

    runs = branch.stats()
    metrics.update({"recovery_" + key: val for key, val in runs.items()})
    cutoff = state.now() - 7 * DAY
    requests = 0
    delivered = 0
    for w in sorted(state.WORLDS):
        with state.Store(w, "v14") as s:
            requests += len(s.history(action="asked_background", since=cutoff))
            delivered += s.db.execute(
                "SELECT count(*) FROM receipts WHERE action='gate' AND state='done' AND updated>=?",
                (cutoff,),
            ).fetchone()[0]
    metrics.update(asked_background=requests, notification_batches=delivered)
    # Only aggregate counts are retained outside the per-world ledgers.
    from datetime import datetime

    stamp = datetime.fromtimestamp(state.now()).date().toordinal()
    with state.Store("life", "v14") as s:
        # Migrate the first deployment's epoch-day key to a local calendar date in place.
        current = [
            item
            for item in s.find("v14_snapshot")
            if datetime.fromtimestamp(item["created"]).date().toordinal() == stamp
        ]
        if not current:
            s.add("v14_snapshot", "近七天验收统计", "sample", day=stamp, metrics=metrics)
        elif current[-1].get("metrics") != metrics or current[-1].get("day") != stamp:
            s.update(current[-1], "refresh", day=stamp, metrics=metrics)
    return metrics


def deadline(world, actor, key, old, new, source, quote, previous=None):
    from . import deadlines

    require(allowed(actor, world), "由原领域助手核对截止")
    rows, bad = deadlines._read()
    dates = [d for d in rows if d["key"] == key and d["world"] == world]
    require(len(dates) == 1 and dates[0]["source"] not in bad, "事项不存在、未同步或来源不唯一")
    d = dates[0]
    with state.Store(world, actor) as s:
        change_key = "date/" + key
        for c in s.find("change", key=change_key):
            if source == c["source"]:
                require(c["value"]["at"] == new, "来源已使用")
                return c
        require(old == d["at"] and old != new and new > state.now(), "日期已经变化或无效，请重新核对")
        return record(
            s,
            change_key,
            quote,
            source,
            ["schedule", "calendar", "brief"],
            issue=key,
            previous=previous,
            category="deadline",
            value=dict(at=new, original=d.get("original", old), before=old),
        )


def project_dates(s, rows):
    for c in s.find("change", "active", category="deadline"):
        k, v = c["issue"], c["value"]
        d = rows.get(k)
        if not d or d["world"] != s.world:
            acknowledge(s, c, "schedule", "blocked", "来源未出现，待核实", k)
            continue
        if d["at"] not in (v["original"], v["before"], v["at"]):
            acknowledge(s, c, "schedule", "blocked", "来源出现第三个时间，需核实", k)
            continue
        d.update(at=v["at"], original=d["at"], change=c["id"], version=c["version"])


def date_result(d, target, detail, stage="verified"):
    if not d.get("change"):
        return
    with state.Store(d["world"], "assistant") as s:
        c = get(s, d["change"])
        if usable(c) and c["version"] == d["version"]:
            acknowledge(s, c, target, stage, detail, d["key"])


def current_date(d):
    if not (state.root() / (d["world"] + ".db")).exists():
        return True
    with state.Store(d["world"], "assistant") as s:
        current = s.find("change", "active", key="date/" + d["key"])
        return (
            not current
            and not d.get("change")
            or any(c["id"] == d.get("change") and c["value"]["at"] == d["at"] for c in current)
        )


def mail_policy(s, issue, preview=False):
    rules = resolve(s, "mail.card", issue, key="mail.banner")
    if not rules:
        return {}
    c = rules[0]
    require(not c.get("binding") or preview, "邮件摘要尚有在途回执，先核对原卡")
    return dict(id=c["id"], version=c["version"], value=c["value"])


def begin_mail(issue, rule, digest):
    with state.Store("life", "mail") as s:
        require(issue and digest, "缺少摘要期次或卡片摘要值")
        require(not s.find("mail_issue", "pending"), "上一张卡片送达待核实，勿重发")
        require(not s.find("mail_issue", "done", issue=issue), "本期已送达")
        require(rule == mail_policy(s, issue), "卡片生成后要求发生变化，重新生成")
        if rule:
            c = get(s, rule["id"], rule["version"])
            c = acknowledge(s, c, "mail.card", "tested", digest, issue)
            s.update(c, "bind", binding=issue)
        return s.add("mail_issue", issue, "pending", issue=issue, rule=rule, digest=digest)["id"]


def end_mail(oid, message, proof=None):
    with state.Store("life", "mail") as s:
        obj = s.get(oid)
        require(obj["kind"] == "mail_issue" and obj["status"] == "pending", "没有待核对的投递")
        require(
            message and re.fullmatch(r"om_[A-Za-z0-9_-]+", message) or not message and proof,
            "缺少送达或未发凭据",
        )
        if message:
            require(not s.find("mail_issue", "done", message=message), "回执已经使用过")
        if obj["rule"]:
            c = get(s, obj["rule"]["id"], obj["rule"]["version"])
            require(c.get("binding") == obj["issue"], "期次不匹配")
            if message and usable(c):
                c = acknowledge(s, c, "mail.card", "verified", message + " " + obj["digest"], obj["issue"])
            s.update(c, "settle", binding=None)
        return s.update(
            obj, "reconcile", status="done" if message else "failed", message=message, proof=proof
        )


def dispatch(a):
    if a.op == "confirm-format":
        require(a.by in BOTS and a.proof.strip(), "需要不含业务内容的输出编号")
        require(re.fullmatch(r"[a-zA-Z0-9_-]{3,90}", a.proof), "只记录回执编号")
        with state.Store("life", a.by) as s:
            pref = get(s, a.id, a.version)
            require(pref["key"] == "reports.lead" and pref["scope"] == "personal", "仅核对通用格式")
            acknowledge(s, pref, a.by, "verified", a.proof)
            return {"stage": "verified"}
    if a.op == "sweep":
        return sweep()
    if a.op == "stats":
        return summary(since=state.now() - 7 * DAY)
    if a.op == "history":
        require(a.by == "assistant", "仅本人查看")
        with state.Store("life", "v14") as s:
            return s.find("v14_snapshot")[-28:]
    if a.op == "overview":
        require(a.by == "assistant", "个人总览仅供本人通过总助手查看")
        result = []
        for w in state.WORLDS:
            with state.Store(w, a.by) as s:
                result.extend(s.find("change"))
        return result
    w = a.world
    require(allowed(a.by, w), "无此领域权限")
    if a.op == "read":
        return queue(w, a.by, a.project, a.issue)
    if a.op == "dates":
        from . import deadlines

        rows, bad = deadlines._read()
        return dict(broken=sorted(bad), rows=[d for d in rows if d["world"] == w])
    if a.op == "date":
        from . import deadlines

        try:
            return deadline(
                w,
                a.by,
                a.key,
                deadlines._epoch(a.old),
                deadlines._epoch(a.new),
                a.source,
                a.quote,
                a.previous,
            )
        except (ValueError, OverflowError) as e:
            raise state.Refused("请使用完整日期时间") from e
    if a.op == "settle":
        require(w == "life" and a.by in ("assistant", "mail"), "只可核验邮件摘要")
        return end_mail(a.id, a.message, a.proof)
    with state.Store(w, a.by) as s:
        if a.op == "list":
            return [
                c
                for c in s.find("change")
                if a.by == "assistant"
                or c["origin"] == a.by
                or a.by in c["targets"]
                or a.by == "mail"
                and "mail.card" in c["targets"]
            ]
        if a.op == "pending":
            require(w == "life", "摘要不在此领域")
            return s.find("mail_issue", "pending")
        if a.op == "add":
            return record(
                s,
                a.key,
                a.quote,
                a.source,
                a.to.split(","),
                a.scope,
                issue=a.issue,
                project=a.project,
                until=a.until,
                value=a.value,
                previous=a.previous,
                parents=a.parent,
                category=a.kind,
            )
        c = get(s, a.id, a.version)
        require(
            a.by == "assistant"
            or a.by == c["origin"]
            or a.by in c["targets"]
            or a.by == "mail"
            and "mail.card" in c["targets"],
            "不能操作他人条目",
        )
        if a.op == "ack":
            require(c["scope"] != "personal" or c["key"] != "reports.lead", "通用格式用 confirm-format")
            return acknowledge(s, c, a.by, a.stage, a.proof, a.issue)
        return revise(s, a.id, a.version, a.op, a.proof)


def register(sub):
    p = sub.add_parser("change", description=__doc__)
    p.add_argument("--by", choices=BOTS, required=True)
    p.add_argument("--world", choices=sorted(state.WORLDS))
    subs = p.add_subparsers(dest="op", required=True)
    for name in (
        "confirm-format",
        "add",
        "date",
        "dates",
        "list",
        "overview",
        "read",
        "ack",
        "trial",
        "approve",
        "withdraw",
        "forget",
        "sweep",
        "stats",
        "history",
        "pending",
        "settle",
    ):
        q = subs.add_parser(name)
        q.set_defaults(run=lambda a: print(json.dumps(dispatch(a), ensure_ascii=False)))
        if name in ("add", "date"):
            for arg in ("key", "quote", "source"):
                q.add_argument("--" + arg, required=True)
            q.add_argument("--previous")
        if name == "date":
            q.add_argument("--old", required=True)
            q.add_argument("--new", required=True)
        if name == "add":
            q.add_argument("--to", required=True)
            q.add_argument("--scope", choices=list(RANK), required=True)
            q.add_argument(
                "--kind", choices=["request", "fact", "method", "preference", "decision"], default="request"
            )
            q.add_argument("--parent", action="append", default=[])
            q.add_argument("--until", type=float)
            q.add_argument("--value")
        if name in ("add", "read"):
            q.add_argument("--project")
        if name in ("add", "read", "ack"):
            q.add_argument("--issue")
        if name == "ack":
            q.add_argument("--stage", required=True)
        if name in ("confirm-format", "trial", "approve", "withdraw", "forget", "ack", "settle"):
            q.add_argument("id")
            q.add_argument("--proof", required=True)
            if name == "settle":
                q.add_argument("--message")
            else:
                q.add_argument("--version", type=int, required=True)
