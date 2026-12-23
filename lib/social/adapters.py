"""Transport adapters. A sandbox never receives production credentials or origins."""

import base64
import contextlib
import json
import os
import re
import time
from urllib.parse import urlsplit

import requests
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from .guard import Refused, require, safe_path

SITES = {"x": "https://x.com", "xhs": "https://creator.xiaohongshu.com", "medium": "https://medium.com"}
EDITORS = {"x": "/compose/post", "xhs": "/publish/publish?target=image", "medium": "/new-story"}


class API:
    def __init__(self, base, medium=False):
        self.base = base or ("https://api.medium.com" if medium else "https://api.x.com")
        self.http = requests.Session()
        self.http.trust_env = False
        if base:
            return
        token = os.getenv("MEDIUM_INTEGRATION_TOKEN" if medium else "X_OAUTH2_USER_TOKEN")
        if token:
            self.http.headers["Authorization"] = "Bearer " + token
        elif not medium:
            from requests_oauthlib import OAuth1

            keys = [
                os.getenv(k)
                for k in ("X_CONSUMER_KEY", "X_CONSUMER_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")
            ]
            require(all(keys), "缺少 X 用户授权，请使用单独批准的浏览器草稿通路")
            self.http.auth = OAuth1(*keys)
        else:
            raise Refused("缺少 Medium 旧令牌")

    def call(self, path, payload=None, **params):
        try:
            response = self.http.request(
                "GET" if payload is None else "POST",
                self.base + path,
                json=payload,
                params=params,
                allow_redirects=False,
                timeout=20,
            )
            require(200 <= response.status_code < 300, f"接口 HTTP {response.status_code}，请人工核验")
            result = response.json()
            require(not result.get("errors"), "接口返回部分失败，请人工核验")
            if path.endswith("/search/recent") and result.get("meta", {}).get("result_count") == 0:
                return []
            return result["data"]
        except (ValueError, requests.RequestException, KeyError) as exc:
            raise Refused("接口回执不明，请人工核验") from exc

    def upload(self, image):
        require(len(image) <= 5_000_000, "X 图片超过 5 MB")
        data = self.call(
            "/2/media/upload", {"media_category": "tweet_image", "media": base64.b64encode(image).decode()}
        )
        require(
            data.get("processing_info", {}).get("state", "succeeded") == "succeeded",
            "媒体尚未处理完成，停止发帖",
        )
        return self.numeric_id(data)

    @staticmethod
    def numeric_id(data):
        require(re.fullmatch(r"\d{1,24}", str(data["id"])), "接口编号异常")
        return str(data["id"])

    def publish(self, files, progress):
        ids = []
        for post in json.loads(files["x.json"]):
            payload = {"text": post["text"]}
            if ids:
                payload["reply"] = {"in_reply_to_tweet_id": ids[-1]}
            if post["image"]:
                payload["media"] = {"media_ids": [self.upload(files[post["image"]])]}
            ids.append(self.numeric_id(self.call("/2/tweets", payload)))
            progress(ids)
        return ids

    def legacy(self, files):
        meta = json.loads(files["medium.json"])
        require(not meta["image"], "有配图请走浏览器草稿")
        uid = self.call("/v1/me")["id"]
        require(re.fullmatch(r"[A-Za-z0-9_-]+", uid), "Medium 用户编号异常")
        payload = dict(
            title=meta["title"],
            contentFormat="markdown",
            tags=meta["tags"],
            content=files["medium.md"].decode(),
            publishStatus="draft",
        )
        if meta["canonical"]:
            payload["canonicalUrl"] = meta["canonical"]
        result = self.call(f"/v1/users/{uid}/posts", payload)
        require(result.get("publishStatus") == "draft", "Medium 未返回草稿回执")
        return {"id": result["id"]}


CHALLENGE = re.compile(
    r"扫码登录|请先登录|登录后继续|验证码|安全验证|滑块验证|人机验证|captcha|verify (?:you|your)|"
    r"sign in to (?:continue|medium|x)|log in to x|^sign in$|^log in$|^登录$|"
    r"扫码登陆|请登录|登录后|请完成验证|access denied|unusual activity",
    re.I | re.M,
)


def guarded(page, origin):
    url = urlsplit(page.url)
    challenge = (
        f"{url.scheme}://{url.netloc}" != origin
        or re.search(r"/(?:login|signin|sign-in|challenge|captcha|i/flow/)", url.path, re.I)
        or page.locator(
            'input[type=password]:visible, [data-testid="captcha"]:visible, '
            'iframe[src*="captcha"]:visible, [class*="captcha"]:visible, '
            '[class*="login-container"]:visible'
        ).count()
        or CHALLENGE.search(page.locator("body").inner_text(timeout=2000))
    )
    require(not challenge, "登录失效、页面跳转或验证挑战，已停止，请本人扫码或处理")


@contextlib.contextmanager
def browser(root, platform, base, path, *, login=False, readonly=False, origin=None):
    profile = safe_path(root / "profiles" / platform)
    origin = base or origin or SITES[platform]
    env = {
        key: os.environ[key]
        for key in ("PATH", "LANG", "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "TMPDIR")
        if key in os.environ
    }
    env["HOME"] = str(root)
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            str(profile),
            headless=bool(base) or readonly,
            env=env,
            accept_downloads=False,
            service_workers="block",
            args=["--disable-background-networking", "--disable-sync"]
            + (
                ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--no-proxy-server"]
                if base
                else []
            ),
        )
        try:
            if base:
                context.route(
                    "**/*",
                    lambda route: (
                        route.continue_() if route.request.url.startswith(base + "/") else route.abort()
                    ),
                )
                context.route_web_socket("**/*", lambda socket: socket.close())
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(4000 if base else 15000)
            page.goto(origin + path, wait_until="domcontentloaded")
            if not login:
                guarded(page, origin)
            yield page, origin
        except (BrowserError, Refused) as exc:
            evidence = root / "evidence" / f"{platform}-{time.time_ns()}.png"
            with contextlib.suppress(BrowserError):
                page.screenshot(path=evidence, timeout=3000)
            reason = str(exc) if isinstance(exc, Refused) else "编辑器或回执无法核实，停止操作"
            raise Refused(reason + (f"；现场见 {evidence.name}" if evidence.exists() else "")) from exc
        finally:
            context.close()


def wait_for(page, origin, condition, message):
    deadline = time.monotonic() + (3 if origin.startswith("http:") else 20)
    while time.monotonic() < deadline:
        guarded(page, origin)
        if condition():
            return
        page.wait_for_timeout(150)
    raise Refused(message)


def input_text(page, origin, selector, text):
    locator = page.locator(selector).first
    wait_for(page, origin, lambda: locator.is_visible(), "未找到编辑框")
    require(
        not (locator.evaluate("el => el.value ?? el.innerText") or "").strip(),
        "编辑器已有内容，请本人处理旧稿",
    )
    locator.fill(text)
    guarded(page, origin)
    actual = locator.evaluate("el => el.value ?? el.innerText")
    require(actual.split() == text.split(), "编辑框内容不符，已停止")


def upload(page, origin, files, names):
    locator = page.locator(
        'input[type="file"]:not([accept*="video"]), input[type="file"][accept*="image"]'
    ).first
    wait_for(page, origin, lambda: locator.count(), "没有可用图片上传框")
    locator.set_input_files([{"name": n, "mimeType": "image/png", "buffer": files[n]} for n in names])
    guarded(page, origin)


def save_draft(page, origin, base, platform):
    # Only exact draft controls are eligible. Never click a publish confirmation.
    if platform == "x":
        close = page.locator('[data-testid="app-bar-close"]').first
        if close.is_visible():
            guarded(page, origin)
            close.click()
            guarded(page, origin)
    labels = r"^(Save draft|Save|保存草稿|保存)$" if platform == "x" else r"^(暂存离开|存草稿|保存草稿)$"
    button = page.locator("button, [role=button], .save-draft").filter(has_text=re.compile(labels)).first
    if not base and not button.is_visible():
        require(os.isatty(0), "未找到草稿按钮，请使用交互终端")
        require(
            input("请本人仅保存草稿，完成后输入「已存草稿」关闭页面。") == "已存草稿", "未收到本人存稿回执"
        )
        guarded(page, origin)
        return {"manual": True}
    wait_for(page, origin, lambda: button.is_visible() and button.is_enabled(), "未找到可用的存草稿按钮")
    button.click()
    saved = page.get_by_text(
        re.compile(r"^(Saved|Draft saved|已保存|暂存成功|已存草稿|保存成功|已保存至草稿箱)$", re.I)
    )
    wait_for(page, origin, lambda: saved.first.is_visible(), "未核实存稿回执，请人工检查草稿箱")
    return {"saved": True}


def medium_story(page, origin, files):
    title, body = files["medium.md"].decode().split("\n\n", 1)
    input_text(
        page,
        origin,
        '[data-testid="storyTitle"], h3[contenteditable], '
        '.postArticle-content h3, textarea[placeholder="Title"]',
        title.removeprefix("# "),
    )
    selector = (
        '[data-testid="storyBody"], .postArticle-content p, article p[contenteditable], [data-contents=true]'
    )
    editor = page.locator(selector).first
    wait_for(page, origin, lambda: editor.is_visible(), "未找到正文编辑器")
    require(not editor.inner_text().strip(), "正文已有内容，请本人处理旧稿")
    editor.click()
    for i, paragraph in enumerate(body.strip().split("\n\n")):
        guarded(page, origin)
        if i:
            page.keyboard.press("Enter")
        page.keyboard.insert_text(paragraph.removeprefix("### ").removeprefix("## "))
    actual = " ".join(page.locator("body").inner_text().split())
    for paragraph in body.strip().split("\n\n"):
        clean = paragraph.removeprefix("### ").removeprefix("## ")
        require(" ".join(clean.split()) in actual, "正文不完整，请人工核对")
    if "photo.png" in files:
        page.keyboard.press("Enter")
        upload(page, origin, files, ["photo.png"])
        wait_for(
            page,
            origin,
            lambda: page.locator("article img, .postArticle-content img").count(),
            "图片未确认上传",
        )
    page.keyboard.press("Tab")
    saved = page.get_by_text(re.compile(r"^(Saved|Draft saved|已保存)$", re.I)).first

    def saved_story():
        return (
            re.fullmatch(r"/p/[\w-]+/edit/?", urlsplit(page.url).path)
            and saved.is_visible()
            and not page.locator("[aria-busy=true]:visible").count()
        )

    wait_for(page, origin, saved_story, "Medium 云端存稿或网址未确认，请人工核验")
    page.wait_for_timeout(550)
    guarded(page, origin)
    require(saved_story(), "Medium 保存中，未核实")
    return {"draft_url": origin + urlsplit(page.url).path}


def deliver(root, action, files, base, progress):
    if action == "x-api":
        return API(base).publish(files, progress)
    if action == "medium-legacy":
        return API(base, medium=True).legacy(files)
    platform = action.split("-")[0]
    with browser(root, platform, base, EDITORS[platform]) as (page, origin):
        if platform == "medium":
            return medium_story(page, origin, files)
        if platform == "xhs":
            tab = page.get_by_text("上传图文", exact=True).first
            if tab.is_visible():
                guarded(page, origin)
                tab.click()
            upload(page, origin, files, sorted(key for key in files if key.startswith("card-")))
            title, body = files["xhs.txt"].decode().split("\n\n", 1)
            input_text(page, origin, 'input[placeholder*="标题"], input[name="title"]', title)
            input_text(
                page,
                origin,
                ".tiptap[contenteditable], .ql-editor[contenteditable], "
                "[role=textbox][contenteditable], textarea[name=body]",
                body,
            )
        else:
            for i, post in enumerate(json.loads(files["x.json"])):
                if i:
                    add = page.locator('[data-testid="addButton"], [aria-label="Add post"]').first
                    wait_for(page, origin, add.is_visible, "未找到增加串推按钮")
                    add.click()
                input_text(page, origin, f'[data-testid="tweetTextarea_{i}"]', post["text"])
                if post["image"]:
                    upload(page, origin, files, [post["image"]])
        return save_draft(page, origin, base, platform)
