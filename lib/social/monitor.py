"""Read metrics from selected posts. Store local snapshots, never comment online."""

import re
import time
from collections import defaultdict
from urllib.parse import urlsplit

from .adapters import API, browser, guarded, wait_for
from .guard import Refused, check, encoded, load, require, save, sha
from .store import create, identifier

NAMES = {"x": "X", "medium": "Medium", "xhs": "小红书"}
COUNTS = ("views", "likes", "saves", "replies")
SELECTORS = {
    "views": '.view-count, .read-count, [aria-label*="views" i], [data-testid="views"]',
    "likes": '.like-wrapper .count, .like-count, [data-testid="like"], [aria-label*="clap" i], [data-testid="clapCount"]',
    "saves": '.collect-wrapper .count, .collect-count, [data-testid="bookmark"], [aria-label*="bookmark" i]',
    "replies": '.chat-wrapper .count, .comments-count, [data-testid="reply"], [aria-label*="response" i]',
}


def count(raw):
    match = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*([km万亿]?)", raw, re.I)
    if match:
        unit = {"k": 1000, "m": 10**6, "万": 10000, "亿": 10**8, "": 1}
        return int(float(match[1].replace(",", "")) * unit[match[2].lower()])


def via_api(base, post):
    require(post.isdigit(), "X 需要数字帖号")
    api = API(base)
    data = api.call(f"/2/tweets/{post}", **{"tweet.fields": "public_metrics"})["public_metrics"]
    fields = ["impression_count", "like_count", "bookmark_count", "reply_count"]
    result = {name: data.get(key) for name, key in zip(COUNTS, fields, strict=True)}
    comments = []
    if result["replies"]:
        entries = api.call(
            "/2/tweets/search/recent", query=f"conversation_id:{post} is:reply", max_results=50
        )
        comments = [(str(item["id"]), item["text"]) for item in entries]
    return result, comments


def via_page(root, base, platform, post):
    origin, pattern = {
        "x": ("https://x.com", "/i/status/{}"),
        "xhs": ("https://www.xiaohongshu.com", "/explore/{}"),
        "medium": ("https://medium.com", "/p/{}"),
    }[platform]
    path = pattern.format(post)
    with browser(root, platform, base, path, readonly=True, origin=origin) as (page, host):
        wait_for(
            page,
            host,
            lambda: page.locator("[data-metric], " + ", ".join(SELECTORS.values())).count(),
            "页面没有可见指标，请核对登录态和页面结构",
        )
        page.wait_for_timeout(400)
        guarded(page, host)
        require(post in urlsplit(page.url).path, "帖子跳转错误")
        result = {}
        for key, selector in SELECTORS.items():
            field = page.locator(f'[data-metric="{key}"], {selector}').first
            result[key] = (
                count(field.inner_text() or field.get_attribute("aria-label") or "")
                if field.count()
                else None
            )
        require(any(v is not None for v in result.values()), "没有可解析指标")
        comments = page.locator(
            '[data-comment], .comment-item .content, [data-testid="responseContent"], '
            'article[data-testid="tweet"] [data-testid="tweetText"]'
        ).all_inner_texts()
        if platform == "x" and page.locator('article[data-testid="tweet"]').count():
            comments = comments[1:]
        return result, [(sha(t.encode())[:16], t) for t in comments[:50]]


def response(text):
    if not re.search(r"[?？]|请教|怎么|如何|可以分享|求教程|\b(?:how|why|could you)\b", text, re.I):
        return None
    if re.search(r"https?://|加群|私聊|抽奖|free money", text, re.I):
        return None
    zh = re.search("[一-龥]", text)
    if re.search(r"隐私|privacy|离线|offline", text, re.I):
        return (
            "我会先用虚构样本断网试跑，再检查缓存和导出文件。你最担心哪一步？"
            if zh
            else "I’d try a synthetic example offline and inspect the cache and export. Which step concerns you most?"
        )
    return (
        "可以先挑一个小例子，对照原文逐条核对。你卡在哪一步？"
        if zh
        else "I’d start with one small example and check each result against the original. Where did you get stuck?"
    )


def monitor(root, a, base):
    post = identifier(a.post)
    require(a.platform == "x" or not a.api, "只有 X 支持 API 监控")
    metrics, comments = via_api(base, post) if a.api else via_page(root, base, a.platform, post)
    rows = []
    for cid, text in comments:
        try:
            check(root, {"评论": text})
        except Refused:
            rows.append({"hidden": True})
            continue
        row = {"text": text[:1000]}
        draft = response(text)
        if draft:
            name = "reply-" + sha(encoded([a.platform, post, cid]))[:16]
            if not (root / "records" / f"{name}.json").exists():
                payload = dict(platform=a.platform, post=post, comment=sha(cid.encode()), text=draft)
                create(root, name, {"reply.json": encoded(payload)}, kind="reply")
            row["draft"] = name
        rows.append(row)
    stamp = time.time_ns()
    snapshot = dict(platform=a.platform, post=post, metrics=metrics, comments=rows, time=stamp / 1e9)
    save(root / "metrics" / f"{stamp}.json", snapshot)
    return digest(root, 1)


def digest(root, days):
    latest = {}
    for path in sorted((root / "metrics").glob("*.json")):
        item = load(path)
        if item["time"] >= time.time() - 86400 * days:
            latest[item["platform"], item["post"]] = item
    totals = defaultdict(lambda: defaultdict(list))
    pending = set()
    for (platform, _), item in latest.items():
        for key in COUNTS:
            totals[platform][key].append(item["metrics"].get(key))
        for row in item["comments"]:
            if (
                "draft" in row
                and load(root / "records" / (identifier(row["draft"]) + ".json"))["state"]
                == "awaiting_approval"
            ):
                pending.add(row["draft"])
    lines = [f"✅ **社媒{'周' if days == 7 else '日'}报 · {len(latest)} 篇最新快照**"]
    for key, values in sorted(totals.items()):
        counts = [sum(values[k]) if None not in values[k] else "—" for k in COUNTS]
        lines.append(
            f"- {NAMES[key]} · 阅读 {counts[0]} · {'鼓掌' if key == 'medium' else '赞'} {counts[1]}"
            f" · 收藏 {counts[2]} · 评论 {counts[3]}"
        )
    lines.append(f"- 待确认回复 {len(pending)} 条 · 未自动发送")
    text = "\n".join(lines)
    check(root, {"摘要": text})
    return text
