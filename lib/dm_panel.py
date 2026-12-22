"""Two private projections of one ordered batch. No transport or session access here."""
import hashlib
import json
import re
import time
import unicodedata

from partnerlib import egress

ASSISTANT, MAIL = "assistant", "mail"
ROLES = (ASSISTANT, MAIL)
NAMES = {ASSISTANT: "总助理", MAIL: "邮件助手"}
ACTIONS = {
    "start": {"items", "source"}, "assign": set(), "accept": {"ticket"},
    "progress": {"seq", "text"}, "answer": {"text"}, "fail": {"text"},
    "follow": {"question", "source"},
}


class Refused(ValueError):
    pass


def require(ok, reason="请核对来源、批次、题号和交办凭据"):
    if not ok:
        raise Refused(reason)


def digest(*parts):
    data = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def number(n):
    return type(n) is int and 0 < n <= 999999


def summary(value, limit):
    require(isinstance(value, str))
    text = " ".join(value.split())
    clean = unicodedata.normalize("NFKC", text)
    require(0 < len(text) <= limit and re.search("[㐀-鿿]", text),
            f"请用不超过 {limit} 字的中文摘要")
    require(not egress.check(clean, "self") and not re.search(
        r"(?i)@|(?:https?|file)://|(?:ou|oc|om|on|cli|uid)_[a-z0-9_-]+|"
        r"[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}|"
        r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", clean),
        "摘要疑含敏感内容，请先脱敏")
    return text


def step(item, now, label):
    item["updated"] = max(item["updated"], now)
    # Never put earlier answers or free-form work notes in the shared history.
    item["steps"] = (item["steps"] + [[item["updated"], label]])[-6:]


def capture(state, role, scope, mid, at_ms, target, now_ms, *, parent_id=None, root_id=None, text=None):
    """Only the receiving Home registers an original. Relays use the same opaque reference."""
    require(scope == state["scope"] and type(at_ms) is int and
            state["since"][role] < at_ms <= now_ms, "待核对，来源时间不在本次启用范围内")
    require(isinstance(mid, str) and re.fullmatch(r"om_[a-zA-Z0-9_-]{1,100}", mid)
            and isinstance(target, str), "待核对，缺少原消息或原目标")
    if target != "new":
        match = re.fullmatch(r"(P[0-9A-F]{8})/([1-5])/([1-9][0-9]{0,5})", target)
        require(match, "待核对，原话须明确批次、题号和版本")
        batch = active(state, match[1])
        q = int(match[2])
        require(q <= len(batch["items"]) and batch["items"][q - 1] in visible(batch, role))
    ref = digest("source", role, mid)
    origin = dict(scope=scope, role=role, at_ms=at_ms, target=target, message_id=mid)
    if parent_id:
        origin["parent_id"] = parent_id
    if root_id:
        origin["root_id"] = root_id
    require(state["sources"].setdefault(ref, origin) == origin, "待核对，原消息元数据冲突")
    return {"source": ref, "target": target}


def new_item(i, spec, now, origin, issued_ms):
    require(isinstance(spec, dict) and spec.keys() == {"title", "question"})
    return dict(q=i, title=summary(spec["title"], 24), question=summary(spec["question"], 120),
                owner=ASSISTANT, v=1, accepted=0, seq=0, text="", done=False, eta=None,
                failed=False, source_ms=origin["at_ms"], issued_ms=issued_ms, started=now, updated=now,
                needs_decision=False, origin_message_id=origin.get("message_id"),
                steps=[[now, "收到问题"]])


def split_specs(specs):
    """Accept an already structured list or split a natural multi-question sentence."""
    if isinstance(specs, str):
        parts = [part.strip(" \t\r\n，,；;。.!！？?")
                 for part in re.split(r"[，,；;。！？?!\n]+", specs)]
        parts = [part for part in parts if part]
        require(1 <= len(parts) <= 5, "一句话最多拆成 5 个问题")
        return [{"title": part[:24], "question": part[:120]} for part in parts]
    return specs


def visible(batch, role):
    return [item for item in batch["items"] if role == ASSISTANT or
            (item["owner"] == MAIL and item["accepted"])]


def change(item, role, action, data, now, next_ticket):
    delegated = item["owner"] == MAIL
    if action == "assign":
        require(role == ASSISTANT)
    elif action == "accept":
        require(role == MAIL and delegated)
    elif action == "follow":
        require(role == ASSISTANT or item["accepted"] == item["v"])
    else:
        require(item["owner"] == role)
    if data["v"] < item["v"]:
        return "stale"
    require(data["v"] == item["v"], "版本超前，请核实")
    if role == MAIL:
        require(delegated and data["ticket"] == item["ticket"])

    if action == "accept":
        if item["accepted"] == item["v"]:
            return "ignored"
        item["accepted"] = item["v"]
        step(item, now, f"邮件助手确认接手第 {item['v']} 版")
    elif action == "follow":
        # Keep the subject visible, while removing an obsolete time when no replacement title was supplied.
        if data.get("title"):
            item["title"] = summary(data["title"], 24)
        else:
            subject = re.sub(r"(?<!\d)\d{1,2}:\d{2}(?!\d)", "", item["title"]).strip(" ··,，:：")
            suffix = " · 已更新"
            subject = (subject or "原题")[:24 - len(suffix)].rstrip()
            item["title"] = summary(subject + suffix, 24)
        item.update(v=item["v"] + 1, question=summary(data["question"], 120),
                    started=now, done=False, failed=False, needs_decision=False, seq=0, eta=None, text="")
        if delegated:
            item["ticket"] = next_ticket
        step(item, now, f"收到追问，更新至第 {item['v']} 版")
    elif item["done"] or item.get("failed"):
        return "ignored"
    elif action == "assign":
        require(not delegated, "已经交办，请沿用原凭据")
        item.update(owner=MAIL, ticket=next_ticket, text="", eta=None, seq=0)
        step(item, now, "交给邮件助手")
    elif action == "progress":
        require(not delegated or item["accepted"] == item["v"], "请先回执接手")
        require(number(data["seq"]) and ("eta" not in data or number(data["eta"])))
        if data["seq"] <= item["seq"]:
            return "stale"
        item.update(seq=data["seq"], text=summary(data["text"], 100), eta=data.get("eta"),
                    needs_decision=bool(data.get("needs_decision", False)))
        step(item, now, f"第 {item['seq']} 次进度更新")
    elif action == "fail":
        item.update(done=True, failed=True, needs_decision=False, text=summary(data["text"], 500), eta=None)
        step(item, now, "执行失败")
    else:
        # The answer and the receipt may arrive in either order. Independent fields
        # keep the result terminal while the mail projection still waits for its receipt.
        require(action == "answer")
        item.update(done=True, failed=False, needs_decision=False, text=summary(data["text"], 500), eta=None)
        step(item, now, "提交答复")
    return "applied"


def apply(state, role, action, batch_id, data, now):
    """Caller commits the entire state only after validation. An event has one immutable payload."""
    require(role in ROLES and action in ACTIONS and isinstance(data, dict))
    issued_ms, now = int(now * 1000), int(now)
    fields = ACTIONS[action] | {"event"}
    if action == "start":
        require(role == ASSISTANT and batch_id is None)
        if "card_mode" in data:
            require(data["card_mode"] in ("summary", "task"), "卡片模式无效")
    else:
        fields |= {"q", "v"}
        require(number(data.get("q")) and number(data.get("v")))
    if role == MAIL:
        fields.add("ticket")
        require(isinstance(data.get("ticket"), str) and re.fullmatch(r"[0-9a-f]{16}", data["ticket"]))
    if action == "progress" and "eta" in data:
        fields.add("eta")
    if action == "progress" and "needs_decision" in data:
        require(type(data["needs_decision"]) is bool, "需拍板状态无效")
        fields.add("needs_decision")
    if action == "follow" and "title" in data:
        fields.add("title")
    if action == "start" and "card_mode" in data:
        fields.add("card_mode")
    require(fields == data.keys(), "待核对，缺少来源或字段不匹配，请查阅试用说明")
    source = data["event"]
    require(isinstance(source, str) and re.fullmatch(r"[a-zA-Z0-9_:.-]{1,160}", source))
    event = digest(role, source)
    payload = digest(action, batch_id, data)
    local_id, local_payload = event, payload
    require(state["seen"].get(local_id, local_payload) == local_payload, "事件编号已用于其他内容")
    if action in ("start", "follow"):
        ref = data["source"]
        origin = state["sources"].get(ref) if isinstance(ref, str) else None
        require(origin and origin["scope"] == state["scope"] and origin["at_ms"] <= issued_ms,
                "待核对，找不到本期原消息或时间有冲突")
        expected = "new" if action == "start" else f"{batch_id}/{data['q']}/{data['v']}"
        require(origin["target"] == expected, "待核对，请保留消息发出时的原题和原版")
        # The same instruction can reach both Homes under different local event IDs.
        event = ref
        payload = digest(action, batch_id, {k: v for k, v in data.items() if k not in ("event", "ticket")})
    if action == "start":
        batch_id = "P" + event[:8].upper()
    if event in state["seen"]:
        require(state["seen"][event] == payload, "事件编号已用于其他内容")
        state["seen"][local_id] = local_payload
        return {"batch": batch_id, "result": "duplicate"}

    batches = state["batches"]
    if action == "start":
        item = None
        specs = split_specs(data["items"])
        require(isinstance(specs, list) and 1 <= len(specs) <= 5, "一批可放 1 至 5 题")
        require(batch_id not in batches, "批次编号冲突")
        batches[batch_id] = dict(id=batch_id, generation=state["generation"],
                                 card_mode=data.get("card_mode", "task"), delivery={},
                                 items=[new_item(i, spec, now, origin, issued_ms) for i, spec in enumerate(specs, 1)])
        result = "applied"
    else:
        batch = active(state, batch_id)
        require(data["q"] <= len(batch["items"]))
        item = batch["items"][data["q"] - 1]
        require(item["q"] == data["q"])
        if action == "assign":
            require(MAIL in state["bindings"], "邮件助手尚未启用")
        if action == "follow":
            require(max(item["issued_ms"], item["source_ms"]) < origin["at_ms"] <= issued_ms
                    and item["v"] == data["v"],
                    "待核对，来源较早、同毫秒或版本已变化，保留原值")
        next_ticket = digest(batch_id, item["q"], data["v"], event)[:16]
        result = change(item, role, action, data, now, next_ticket)
        if action == "follow":
            item.update(source_ms=origin["at_ms"], issued_ms=issued_ms)
    state["seen"][event] = payload
    state["seen"][local_id] = local_payload
    out = {"batch": batch_id, "result": result}
    if item and action in ("assign", "follow") and result == "applied":
        out.update(q=item["q"], v=item["v"])
        if item.get("ticket"):
            out["ticket"] = item["ticket"]
    return out


def active(state, batch_id):
    batch = state["batches"].get(batch_id)
    require(batch and batch["id"] == batch_id and batch["generation"] == state["generation"])
    return batch


def phase(item):
    if item.get("failed"):
        return "失败"
    if item["done"]:
        return "已答复"
    if item.get("needs_decision"):
        return "需拍板"
    if item["owner"] == MAIL and item["accepted"] != item["v"]:
        return "待接手" if item["v"] == 1 else "待确认新版"
    if item["text"]:
        return "处理中"
    return "已接手" if item["owner"] == MAIL else "待处理"


def plain(content, size="normal"):
    return {"tag": "div", "text": {"tag": "plain_text", "content": content, "text_size": size}}


def clock(ts):
    return time.strftime("%m/%d %H:%M", time.localtime(ts))


DM_CHATS = {ASSISTANT: "oc_49880fda30810a9e2affd9839fa01431",
            MAIL: "oc_b1b09b0093e4914ffd653d08fe890438"}


def _text_tag(label, color):
    return {"tag": "markdown", "content": f"<text_tag color='{color}'>{label}</text_tag>"}


def _step_text(item):
    return "\n".join(f"{clock(ts)}  {label}" for ts, label in item["steps"])


def _action_button(role):
    target = MAIL if role == ASSISTANT else ASSISTANT
    return {"tag": "button", "type": "default", "size": "tiny",
            "text": {"tag": "plain_text", "content": f"↗ 打开{NAMES[target]}私聊"},
            "behaviors": [{"type": "open_url", "default_url":
                           "https://applink.feishu.cn/client/chat/open?openChatId=" + DM_CHATS[target]}]}


def _item_title(item):
    title = f"{item['q']} · {item['title']}"
    if item["v"] > 1:
        title += f" · 已改期/第 {item['v']} 版"
    return title


def _item_details(fp, item, role, include_actions=True):
    q, done = item["q"], item["done"]
    owner = NAMES[item["owner"]]
    elapsed = max(0, item["updated"] - item["started"])
    minutes, seconds = divmod(elapsed, 60)
    used = (f"{minutes} 分 " if minutes else "") + f"{seconds} 秒"
    timing = f"已用 {used}"
    if item["eta"]:
        timing += f"  |  预计还需 {item['eta']} 分钟"
    waiting = item["owner"] == MAIL and item["accepted"] != item["v"]
    answer = item["text"] or ("等邮件助手确认这版要求" if waiting else f"{owner}将核对要求")
    label = "待接手" if waiting else ("已完成" if done else ("处理中" if item["text"] else "待处理"))
    color = "green" if done else ("orange" if waiting else "blue")
    head = {"tag": "column_set", "flex_mode": "none", "horizontal_spacing": "8px",
            "columns": [{"tag": "column", "width": "weighted", "weight": 1,
                         "elements": [fp.md(f"**{_item_title(item)}**"),
                                      fp.md(f"<font color='grey'>{owner} · {clock(item['updated'])}</font>")]},
                        {"tag": "column", "width": "auto", "elements": [_text_tag(label, color)]}]}
    elements = [head, plain(answer), fp.footer("⏱ " + timing)]
    if include_actions and not done:
        elements.append(_action_button(role))
        elements.append(fp.folded_panel("💬 追问 / 改要求", [plain(
            f"直接在本私聊发送「第 {q} 题改到新的时间」或引用本卡回复新要求，本卡将原位更新")]))
    elements.append(fp.folded_panel(f"原问题 · {len(item['steps'])} 步记录",
                                    [plain(item["question"]), plain(_step_text(item), "notation")]))
    return elements


def subcard(fp, item, role):
    details = _item_details(fp, item, role, include_actions=True)
    if item["done"]:
        summary = summary_text = item["text"] or "已完成"
        summary_text = " ".join(summary_text.split())[:80]
        panel = fp.folded_panel(f"✅ {item['q']} · {item['title']} — {summary_text}", details)
        panel["element_id"] = f"item{item['q']}"
        return panel
    bg = "yellow-50" if item["owner"] == MAIL and item["accepted"] != item["v"] else "blue-50"
    return dict(fp.boxed(details, bg), element_id=f"item{item['q']}")


def task_pointer_card(fp, item, role, pointer):
    """The old card becomes one compact line after a recall or sink reply."""
    title = item["title"] + (f" · 第 {item['v']} 版" if item["v"] > 1 else "")
    return {"schema": "2.0", "config": {"update_multi": True, "enable_forward": False,
                                             "summary": {"content": pointer}},
            "header": {"template": "grey", "title": {"tag": "plain_text", "content": title},
                       "subtitle": {"tag": "plain_text", "content": pointer}},
            "body": {"direction": "vertical", "elements": [fp.footer(pointer)]}}


def task_card(fp, batch, item, role, pointer=None):
    """Render one stable task card for the B layout.

    The aggregate renderer remains available for old batches.  A task card never
    exposes batch/q/v command syntax.  Its message id is the routing key stored
    by the transport after send, and each historical id remains routable.
    """
    if pointer:
        return task_pointer_card(fp, item, role, pointer)
    waiting = item["owner"] == MAIL and item["accepted"] != item["v"]
    failed = bool(item.get("failed"))
    done = bool(item.get("done")) and not failed
    if failed:
        label, colour = "失败", "red"
    elif done:
        label, colour = "已完成", "green"
    elif item.get("needs_decision"):
        label, colour = "需拍板", "yellow"
    elif waiting:
        label, colour = "已转交 · 待邮件助手接手", "grey"
    elif item["owner"] == MAIL and item["accepted"] == item["v"] and not item.get("text"):
        label, colour = "已接手", "blue"
    elif item.get("text"):
        label, colour = "邮件助手处理中" if item["owner"] == MAIL else "处理中", "blue"
    else:
        label, colour = "待处理", "orange"
    owner = NAMES[item["owner"]]
    status = label if owner in label else f"{label} · {owner}"
    title = item["title"] + (f" · 第 {item['v']} 版" if item["v"] > 1 else "")
    header = {"title": {"tag": "plain_text", "content": title},
              "subtitle": {"tag": "plain_text", "content": status},
              "template": colour}
    elapsed = max(0, item["updated"] - item["started"])
    minutes, seconds = divmod(elapsed, 60)
    used = (f"{minutes} 分 " if minutes else "") + f"{seconds} 秒"
    timing = f"⏱ 已用 {used}"
    if item.get("eta") and not done and not failed:
        timing += f"  |  预计还需 {item['eta']} 分钟"
    answer = item.get("text") or ("等邮件助手确认这版要求" if waiting else f"{owner}将核对要求")
    elements = [plain(answer), fp.footer(timing)]
    if item["owner"] != role and not done and not failed:
        elements.append(_action_button(role))
    if not done and not failed:
        elements.append(fp.folded_panel("💬 追问 / 改要求", [plain(
            "回复本卡即可补充新要求，系统会沿用本卡的原消息和当前版本")]))
    elements.append(fp.folded_panel(f"原问题 · {len(item.get('steps') or [])} 步处理记录",
                                    [plain(item["question"]), plain(_step_text(item), "notation")]))
    elements.append(fp.footer("手机左滑或长按本卡 / 电脑点右上角『↩ 回复』，即可补充或修改要求"))
    return {"schema": "2.0", "config": {"update_multi": True, "enable_forward": False,
                                             "summary": {"content": title}},
            "header": header, "body": {"direction": "vertical", "elements": elements}}


def projected(item, role):
    # Keep the original slot but withhold the new question and answer until this version is accepted.
    if role == MAIL and item["accepted"] != item["v"]:
        return dict(item, title="新版待接手", done=False, failed=False, needs_decision=False, text="", eta=None,
                    question="请核对本版交办",
                    updated=item["started"], steps=[[item["started"], "等待本版回执"]])
    return item


def render(fp, batch, role):
    items = [projected(i, role) for i in visible(batch, role)]
    require(items, "尚无已接手的问题")
    done = sum(item["done"] for item in items)
    waiting = sum(item["owner"] == MAIL and item["accepted"] != item["v"] for item in items)
    running = len(items) - done - waiting
    heading = "总助理总览" if role == ASSISTANT else "邮件助手队列"
    title = f"任务面板 · {heading}"
    subtitle = f"进行中 {running} · 待接手 {waiting} · 已完成 {done} · {batch['id']}"
    stats = {"tag": "column_set", "flex_mode": "none", "horizontal_spacing": "8px",
             "columns": [{"tag": "column", "width": "weighted", "weight": 1,
                          "elements": [fp.md(f"<text_tag color='blue'>进行中 {running}</text_tag> "
                                             f"<text_tag color='turquoise'>待接手 {waiting}</text_tag> "
                                             f"<text_tag color='green'>已完成 {done}</text_tag>")]},
                         {"tag": "column", "width": "auto", "elements": [fp.md(f"**已完成 {done} / {len(items)}**")]}]}
    colours = [("green" if item["done"] else
                "grey-300" if item["owner"] == MAIL and item["accepted"] != item["v"] else "blue")
               for item in items]
    progress = {"tag": "column_set", "flex_mode": "none", "horizontal_spacing": "3px",
                "columns": [{"tag": "column", "width": "weighted", "weight": 1,
                             "background_style": colour, "padding": "3px", "elements": [plain(" ")]}
                            for colour in colours]}
    timeline = []
    for item in items:
        timeline.extend((ts, item["q"], label) for ts, label in item["steps"])
    timeline.sort(key=lambda row: (row[0], row[1]))
    records = fp.folded_panel(f"📋 全部执行记录（共 {len(timeline)} 步）",
                              [plain("\n".join(f"{clock(ts)}  第 {q}  {label}" for ts, q, label in timeline), "notation")])
    records["element_id"] = "records"
    card = {"schema": "2.0",
            "config": {"update_multi": True, "enable_forward": False, "width_mode": "default",
                       "summary": {"content": title}},
            "header": {"template": "green" if done == len(items) else "blue",
                       "title": {"tag": "plain_text", "content": title},
                       "subtitle": {"tag": "plain_text", "content": subtitle}},
            "body": {"direction": "vertical", "elements":
                     [stats, progress] + [subcard(fp, item, role) for item in items] + [records]}}
    require(len(json.dumps(card, ensure_ascii=False).encode()) <= 28 * 1024,
            "卡片过长，请精简摘要")
    return card
