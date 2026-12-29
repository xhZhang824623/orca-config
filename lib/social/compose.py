"""Deterministic editorial formats. No model, no remote image loads."""

import base64
import re
import unicodedata
import warnings
from html import escape

import regex
from playwright.sync_api import sync_playwright

from .guard import check, encoded, load, photo, require

with warnings.catch_warnings():
    warnings.filterwarnings("ignore", message="pkg_resources is deprecated.*")
    from twitter_text import parse_tweet

STYLE = {
    "series": "日常实验室",
    "question": "换成你，会先试哪一步？",
    "topics": ["实践笔记", "生活实验"],
    "tags": ["Learning", "Personal Development"],
    "subtitle": "A small experiment and a way to tell whether it helped",
    "footer": "",
    "canonical": "",
    "x_signoff": "",
}


def split_posts(text, thread=False):
    text = unicodedata.normalize("NFC", text.strip())
    if not thread and parse_tweet(text).valid:
        return [text]
    # Keep URLs, grapheme clusters and words intact. Reserve space for the final numbering.
    parts = []
    for para in text.splitlines():
        line = ""
        for word in regex.findall(r"https?://\S+|[a-zA-Z0-9']{1,100}|\X", para.strip()):
            if parse_tweet(line + word).weightedLength > 265:
                parts.append(line.rstrip())
                line = ""
            line += word.lstrip() if not line else word
        if line.strip():
            parts.append(line.rstrip())
    posts = [f"{i}/{len(parts)} {body}" if len(parts) > 1 else body for i, body in enumerate(parts, 1)]
    require(posts and all(parse_tweet(p).valid for p in posts), "X 权重或字符非法，请缩短内容")
    return posts


def short(text, size):
    text = " ".join(text.split())
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


def essay(title, lead, background, sections, style):
    body = [lead]
    if background:
        body.append(background)
    if sections:
        for part in sections:
            heading, separator, content = part.partition("|")
            require(separator and heading and content, "章节使用 小标题|段落")
            body.extend(["## " + heading, content])
    else:
        body += [
            "## Where the idea meets an ordinary day",
            f"Take the smallest part of “{short(lead, 82)}” that could change one decision today. "
            "For example, imagine trying a new way to take notes. A neat page feels satisfying in the "
            "moment. The useful test comes tomorrow, when you need to find the reason behind a decision "
            "and the person who offered an alternative. Would the new page help you do that?",
            "## Design a comparison you can lose",
            "Choose a familiar task and write down what usually takes the most effort. Keep one copy "
            "of the starting material. Work through it once as usual, then try the change with a fresh "
            "copy. On a second example, reverse the order. Seeing the same material twice can make "
            "almost any method look faster.",
            "For the notes example I would hide the original page, wait a day, and ask someone to "
            "reconstruct the decision. A confident answer with the wrong reason would count as a miss. "
            "I would also keep the time spent checking the answer in the total.",
            "## Keep the awkward example",
            "Pick an interruption, an incomplete input or a change of plan. Which assumption breaks "
            "first? Saving that one example makes a useful test case for the next attempt. If the "
            "process needs constant repairs, a smaller change may be worth trying.",
        ]
    body += [
        "## A note to keep for the next run",
        "- What did I expect to happen?\n- Which detail changed the decision?\n"
        "- What evidence would make me switch back?",
        "I would keep one example alongside the answers. A week from now, that example will "
        "make it much easier to decide whether the change deserves a permanent place in the routine.",
    ]
    if style["footer"]:
        body.append(style["footer"])
    return "\n\n".join(["# " + title, "### " + style["subtitle"], *body]) + "\n"


def compose(root, a):
    style = load(root / "style.json")
    source = "\n".join(filter(None, [a.idea, a.transcript])).strip()
    require(source or a.image, "需要想法、语音转写或图片")
    fields = {
        "想法": source,
        "背景": a.background,
        "文风": encoded(style).decode(),
        "标题": a.title + "\n" + a.medium_title,
        "英文": a.english,
        "X": a.x_copy,
        "章节": "\n".join(a.section),
        "要点": "\n".join(a.point),
    }
    check(root, fields)
    files = {}
    if a.image:
        pixels, words = photo(root, a.image)
        files["photo.png"] = pixels
        fields["图片识别"] = words
        source = source or words or a.background
    require(source.strip(), "图片中没有可识别文字，请补充背景")
    title = a.title.strip() or short(source.splitlines()[0], 20)
    require(0 < len(title) <= 20 and "\n" not in title, "小红书标题限一行 20 字")
    points = a.point or [
        s.strip() for s in re.split(r"[\n。！？]+", source + "\n" + a.background) if s.strip()
    ]
    if len(points) == 1:
        points.append(style["question"])
    require(2 <= len(points) <= 5 or not a.point, "请给出 2 到 5 个要点")
    points = [short(s, 103) for s in points[:5]]
    paragraphs = list(dict.fromkeys([source, a.background, *a.point, style["question"]]))
    tags = " ".join("#" + tag for tag in style["topics"])
    body = "\n\n".join(filter(None, [*(short(p, 180) for p in paragraphs), tags]))
    require(len(body) <= 1000 and tags, "小红书正文或标签需调整")
    lead = a.english.strip() or source
    posts = split_posts(
        "\n".join(
            filter(
                None,
                [a.x_copy or lead, a.background if not (a.english or a.x_copy) else "", style["x_signoff"]],
            )
        ),
        a.thread,
    )
    long_title = a.medium_title or short(lead.splitlines()[0], 88)
    article = essay(long_title, lead, a.background if not a.english else "", a.section, style)
    require(0 < len(style["tags"]) <= 5, "Medium 标签限 1 到 5 个")
    require(
        not style["canonical"] or re.fullmatch(r"https://[^\s]+", style["canonical"]),
        "Canonical 必须是 HTTPS 链接",
    )
    files.update(
        {
            "source.json": encoded(fields),
            "xhs.txt": (title + "\n\n" + body).encode(),
            "x.json": encoded(
                [
                    {
                        "text": p,
                        "weight": parse_tweet(p).weightedLength,
                        "image": "photo.png" if not i and a.image else None,
                    }
                    for i, p in enumerate(posts)
                ]
            ),
            "medium.md": article.encode(),
            "medium.json": encoded(
                dict(
                    title=long_title,
                    tags=style["tags"],
                    canonical=style["canonical"],
                    image="photo.png" if a.image else None,
                )
            ),
        }
    )
    check(
        root,
        {
            **fields,
            "小红书": title + "\n" + body,
            "Medium": article,
            **{f"X {i}": p for i, p in enumerate(posts)},
        },
    )
    files.update(render(title, points, style["series"], files.get("photo.png")))
    return files


CSS = """
*{box-sizing:border-box}body{margin:0;color:#113531;background:#f5f1e5;font-family:'Noto Sans CJK SC',sans-serif}
main{width:1080px;height:1440px;padding:74px 80px;display:flex;flex-direction:column}
header,footer{display:flex;align-items:center;justify-content:space-between;font-size:30px;font-weight:700}
header{border-bottom:3px solid;padding-bottom:28px}b{font:700 28px monospace;letter-spacing:3px}
h1{font-size:114px;letter-spacing:-4px;line-height:1.22;overflow-wrap:anywhere;margin:auto 0;text-wrap:balance}
em{font:700 120px monospace;color:#f06b45;margin-top:54px}
article{margin:auto 0;display:flex;flex-direction:column}
p{font-size:58px;line-height:1.48;font-weight:600;overflow-wrap:anywhere;margin:36px 0 0;text-wrap:pretty}
section{height:458px;width:920px;background:#e0eadc;border-radius:42px;overflow:hidden}
img{width:100%;height:100%;object-fit:contain}footer{border-top:2px solid;padding-top:24px;margin-top:50px}
i{height:13px;width:58px;border-radius:10px;background:#90a59b;display:inline-block;margin:0 5px}
.active{background:#f06b45;width:98px}.cover{background:#103c37;color:#fff7e7}
.cover section{background:#c2efd1}.cover footer,.cover header{color:#c2efd1}
"""


def illustration(index):
    # Keep the geometry and colours consistent across the reading sequence.
    if 1 <= index <= 4:
        motifs = [
            """<rect x="212" y="70" width="496" height="318" rx="28"/>
            <path d="M332 155h287m-287 76h196m-196 76h246" stroke-width="13"/>
            <path stroke="#ef6d47" stroke-width="14" d="M252 146l17 18 31-41m-48 104 17 18 31-41"/>
            <circle cx="274" cy="307" r="17" fill="#c2efd1"/>""",
            """<rect x="223" y="94" width="430" height="272" rx="18"/>
            <path d="M224 165h428m-333-98v54m243-54v54" stroke-width="16"/>
            <path d="M275 224h49m59 0h49m59 0h49m-265 68h49m59 0h49" stroke-width="14"/>
            <circle cx="656" cy="276" r="90" fill="#f06b45"/>
            <path d="M626 248a31 31 0 1 1 43 27q-13 4-13 20m0 22v1" stroke-width="14" fill="none"/>""",
            """<g transform="rotate(-7 420 224)"><rect x="199" y="104" width="455" height="271" rx="24"/>
            <path d="M260 177h185m-185 59h114m-114 59h265" stroke-width="14"/>
            <rect x="413" y="215" width="171" height="46" rx="7" fill="#c2efd1"/></g>
            <g transform="rotate(41 622 201)"><path fill="#f06b45" d="M572 28h100v247l-50 73-50-73Z"/>
            <path d="M572 83h100m-100 191h100m-50-190v190"/></g>""",
            """<rect x="123" y="89" width="269" height="284" rx="24"/>
            <rect x="526" y="89" width="269" height="284" rx="24"/>
            <path stroke-width="12" d="M174 159h120m-120 53h172m231-53h120m-120 53h172"/>
            <rect x="174" y="261" width="172" height="56" rx="8" stroke-dasharray="9 14"/>
            <rect x="577" y="261" width="172" height="56" rx="8" fill="#f06b45"/>
            <path d="M429 231h58m-27-29 29 29-29 29" fill="none" stroke-width="10"/>""",
        ]
        return (
            '<svg viewBox="0 0 920 458"><g stroke="#113531" stroke-width="6" '
            'fill="#fff9e9" stroke-linecap="round" stroke-linejoin="round">'
            + motifs[index - 1]
            + "</g></svg>"
        )
    shapes = []
    for n in range(7):
        x = 80 + n * 103
        y = 92 + (n - 3) ** 2 * 6
        fill = "#f06b45" if n == (index + 3) % 7 else "#fff9e9"
        shapes.append(
            f'<g transform="translate({x} {y}) rotate({(n - 3) * 8} 70 110)">'
            f'<rect width="146" height="220" rx="18" fill="{fill}" stroke="#113531" stroke-width="5"/>'
            '<circle cx="38" cy="42" r="12" fill="#113531"/>'
            '<path stroke="#113531" stroke-width="6" d="M26 146h78m-78 24h58"/></g>'
        )
    return '<svg viewBox="0 0 920 458">' + "".join(shapes) + "</svg>"


def render(title, points, series, photo):
    files = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1440}, offline=True)
        page.route("**/*", lambda route: route.abort())
        total = len(points) + 1
        for i, text in enumerate([title, *points]):
            bars = "".join(f'<i class="{"active" if n == i else ""}"></i>' for n in range(total))
            graphic = illustration(i)
            if photo and not i:
                graphic = '<img src="data:image/png;base64,' + base64.b64encode(photo).decode() + '">'
            content = f"<em>{i:02}</em><p>{escape(text)}</p>" if i else f"<h1>{escape(text)}</h1>"
            page.set_content(f"""<!doctype html><meta charset="utf-8"><style>{CSS}</style>
                <main class="{"cover" if not i else ""}"><header>{escape(series)}<b>FIELD NOTES</b></header>
                <article>{content}</article><section>{graphic}</section>
                <footer><div>{bars}</div><b>{i + 1:02} / {total:02}</b></footer></main>""")
            require(
                page.evaluate("""async () => {
              await document.fonts.ready;
              const el=document.querySelector('p,h1'), box=document.querySelector('section');
              box.style.flexShrink='0';
              for(let size=parseInt(getComputedStyle(el).fontSize); size>=36; size-=2){
                el.style.fontSize=size+'px';
                if(document.querySelector('footer').getBoundingClientRect().bottom<=1368 &&
                   el.scrollWidth<=920 && document.querySelector('header').offsetHeight<110){
                  // Drawn once: Chromium refuses a screenshot of a page it has not painted yet.
                  await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
                  return true;
                }
              }
              return false;
            }"""),
                "卡片溢出，请缩短要点或栏目名",
            )
            files[f"card-{i + 1:02}.png"] = page.screenshot()
        browser.close()
    return files
