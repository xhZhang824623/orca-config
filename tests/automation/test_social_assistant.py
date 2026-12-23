"""Offline integration tests. No credentials, real social sites or Feishu clients."""

import base64
import contextlib
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

RUNTIME = Path.home() / ".local/share/social-assistant"
try:
    import PIL  # noqa: F401
    import playwright  # noqa: F401
    import regex  # noqa: F401
except ImportError:
    # bin/selfcheck and a bare python3 use the system Python. The social stack has its own venv (docs/REBUILD.md).
    if os.getenv("SOCIAL_TEST_VENV"):
        raise  # already inside the venv: it is incomplete, so fail loudly
    python = RUNTIME / "venv/bin/python"
    direct = __name__ == "__main__"
    runner = getattr(sys.modules["__main__"].__spec__, "name", "") == "unittest.__main__"
    if not python.is_file() or not (direct or runner):
        if not direct:
            raise unittest.SkipTest("social runtime is not installed, see docs/REBUILD.md") from None
        print("SKIP social runtime is not installed, see docs/REBUILD.md")
        raise SystemExit(0) from None
    env = {**os.environ, "SOCIAL_TEST_VENV": "1", "PATH": f"{python.parent}:{os.environ['PATH']}"}
    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(RUNTIME / "browsers"))
    os.execve(python, [str(python), *(sys.argv if direct else ["-m", "unittest", *sys.argv[1:]])], env)

from PIL import Image, ImageDraw, ImageFont, ImageStat

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))
from social import store
from social.adapters import API
from social.compose import parse_tweet, split_posts
from social.guard import Refused, check, findings, load, photo


class Target(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, body):
        is_html = isinstance(body, str)
        self.send_response(200)
        self.send_header("Content-Type", ("text/html" if is_html else "application/json") + "; charset=utf-8")
        self.end_headers()
        self.wfile.write((body if is_html else json.dumps({"data": body})).encode())

    def do_GET(self):
        self.server.gets.append(self.path)
        if self.server.challenge:
            return self.respond(self.server.challenge)
        if self.path.startswith("/2/tweets/search"):
            return self.respond(
                [{"id": "985", "text": "Can I run this offline?"}, {"id": "986", "text": "Nice!"}]
            )
        if self.path.startswith("/2/tweets/"):
            return self.respond(
                {
                    "public_metrics": {
                        "impression_count": 752,
                        "like_count": 24,
                        "bookmark_count": 13,
                        "reply_count": 2,
                    }
                }
            )
        if self.path == "/v1/me":
            return self.respond({"id": "author"})
        if self.path.startswith("/explore/"):
            return self.respond(
                '<div class="view-count">1.2万</div><div class="like-wrapper">'
                '<b class="count">88</b></div><div class="collect-wrapper"><b class="count">'
                '42</b></div><div class="chat-wrapper"><b class="count">2</b></div>'
                '<div class="comment-item"><div class="content">请教如何核对原文？</div></div>'
                "<div data-comment>private@example.org?</div>"
            )
        if self.path.startswith(("/p/", "/i/status/")):
            return self.respond(
                '<span data-metric="views">320</span><span data-testid="clapCount">38</span>'
                '<div data-metric="replies">1</div><div data-comment>How do you score it?</div>'
            )
        if self.path.startswith("/publish/"):
            form = """<input placeholder="输入标题"><textarea name="body"></textarea>
                      <button onclick="record()">暂存离开</button>"""
        elif self.path.startswith("/new-story"):
            form = """<textarea placeholder="Title"></textarea><article>
                      <div contenteditable data-testid="storyBody" onblur="record()"></div></article>"""
        elif self.path.startswith("/compose/"):
            form = """<div contenteditable data-testid="tweetTextarea_0"></div>
                      <button data-testid="addButton" onclick="add()">Add</button>
                      <button onclick="record()">Save draft</button>"""
        else:
            return self.respond("")
        self.respond(
            form
            + """
          <input id="images" type="file" multiple accept="image/*"
            onchange="document.querySelector('article')?.appendChild(new Image());">
          <button onclick="fetch('/forbidden',{method:'POST',body:'{}'})">发布</button>
          <span id="ack"></span>
          <script>
          function add(){
            let el=document.createElement('div');
            el.dataset.testid="tweetTextarea_"+document.querySelectorAll('[contenteditable]').length;
            el.contentEditable=true;
            document.body.append(el);
          }
          async function record(){
            let payload={text:Array.from(document.querySelectorAll('input[placeholder],textarea,[contenteditable]'),
              el=>el.value??el.innerText), images:Array.from(images.files, f=>[f.name,f.size])};
            await fetch('/saved',{method:'POST',body:JSON.stringify(payload)});
            if(document.querySelector('article')) history.replaceState({},'', '/p/fixture/edit');
            ack.textContent='Saved';
          }
          </script>"""
        )

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.posts.append((self.path, payload, self.headers.get("Authorization")))
        if self.path == "/v1/users/author/posts":
            return self.respond({"id": "fixture", "publishStatus": "draft"})
        if self.server.fail_second and len(self.server.posts) == 2:
            return self.send_error(503)
        return self.respond({"id": str(800 + len(self.server.posts))})


@contextlib.contextmanager
def target():
    with ThreadingHTTPServer(("127.0.0.1", 0), Target) as server:
        server.gets, server.posts, server.challenge, server.fail_second = [], [], "", False
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class SocialTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.work = Path(work.name)
        cls.root = cls.work / "life"
        partner = Path(os.getenv("SOCIAL_PARTNER", REPO / "bin/partner"))
        if not partner.is_file():
            # Historical worktrees predate partner. Use the unmodified local Git objects.
            archive = subprocess.check_output(
                ["git", "archive", "master", "bin/partner", "lib/partnerlib"], cwd=REPO
            )
            subprocess.run(["tar", "-x", "-C", cls.work], input=archive, check=True)
            partner = cls.work / "bin/partner"
        env = patch.dict(os.environ, SOCIAL_PARTNER=str(partner))
        env.start()
        cls.addClassCleanup(env.stop)
        store.init(cls.root, True)
        server = target()
        cls.server = server.__enter__()
        cls.addClassCleanup(server.__exit__, None, None, None)
        cls.port = ["--local-port", str(cls.server.server_port)]
        cls.files = None

    def setUp(self):
        self.server.challenge = ""
        self.server.fail_second = False
        self.server.gets.clear()
        self.server.posts.clear()

    def ctl(self, *args, code=0, **env):
        run = subprocess.run(
            [REPO / "bin/socialctl", "--root", self.root, *args],
            capture_output=True,
            text=True,
            timeout=65,
            check=False,
            env={**os.environ, "X_OAUTH2_USER_TOKEN": "mock-must-not-inherit", **env},
        )
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return run.stdout if not code else run.stderr

    def draft(self, name):
        if self.files is None:
            Image.new("RGB", (450, 320), "#356122").save(self.root / "inbox/test.png")
            preview = self.ctl(
                "draft",
                "fixture",
                "--transcript",
                "用合成笔记测试模型，" * 3,
                "--background",
                "没有具体日期就保留空值。",
                "--thread",
                "--english",
                "A missing date is a useful test.\nCheck the quote.\nTry again.",
                "--image",
                "test.png",
            )
            self.assertIn("--dry-run", preview)
            m, files = store.read(self.root, "fixture")
            type(self).files = {k: files[k] for k in m["files"]}
        return store.create(self.root, name, self.files)

    def approve(self, m, action, by="neal", mid=None, quote=None, code=0):
        return self.ctl(
            "approve",
            m["id"],
            action,
            "--confirmed-by",
            by,
            "--source-message-id",
            mid or f"om_mock_{m['id']}_{action}",
            "--quote",
            quote or store.prompt(m, action),
            code=code,
        )

    def test_cards_and_formats(self):
        m = self.draft("cards")
        self.assertEqual(m["history"], ["drafted", "egress_checked", "awaiting_approval"])
        folder = self.root / "drafts/cards"
        cards = list(folder.glob("card-*.png"))
        self.assertTrue(3 <= len(cards) <= 6)
        for path in cards:
            with Image.open(path) as im:
                self.assertEqual(im.size, (1080, 1440))
                self.assertGreater(min(ImageStat.Stat(im).stddev), 15)
        self.assertLessEqual(len((folder / "xhs.txt").read_text().splitlines()[0]), 20)
        self.assertIn("## ", (folder / "medium.md").read_text())
        self.assertLessEqual(len(load(folder / "medium.json")["tags"]), 5)
        self.assertIn("feishu-send-file", self.ctl("preview", "cards", "--dry-run"))
        self.assertFalse(self.server.posts)

    def test_weight(self):
        self.assertEqual(parse_tweet("A中👨‍👩‍👧‍👦 https://example.com/path").weightedLength, 29)
        for text in ["中" * 140, "a" * 280, "test", "AI " * 40]:
            self.assertEqual(split_posts(text), [text.strip()])
        for text in ["中" * 141, "👨‍👩‍👧‍👦" * 142, "AI " * 160, "x" * 1200]:
            posts = split_posts(text)
            self.assertGreater(len(posts), 1)
            for i, post in enumerate(posts, 1):
                self.assertTrue(post.startswith(f"{i}/{len(posts)} "))
                self.assertTrue(parse_tweet(post).valid)

    def test_numeric_preview_version(self):
        # Reproduce the review fixture without changing partner's phone-number rules.
        prefix = "ba4427603348"
        with self.assertRaisesRegex(Refused, "证件"):
            check(self.root, {"预览": prefix})
        files = {"reply.json": store.encoded({"text": "请核对原文。"})}
        real_sha = store.sha

        def fixture_sha(data):
            digest = real_sha(data)
            return prefix + digest[12:] if b'"files":' in data else digest

        with patch.object(store, "sha", fixture_sha):
            m = store.create(self.root, "numeric", files, kind="reply")
            _, saved = store.read(self.root, "numeric")
            self.assertIn("ba44·2760·3348", saved["preview.md"].decode())
            self.assertEqual(store.prompt(m, "reply").split()[-1], prefix)

    def test_egress(self):
        for word in (
            "CSR",
            "CUHK",
            "MedAir",
            "HoloWAN",
            "foo@bar.com",
            "Ｓｅｎｔｉｒｅ",
            "gitlab.csrbtx.com",
            "https://10.1.2.3",
            "/home/person/lab",
            "Dropbox/Juan",
            "110101199001010011",
            "C%55HK",
            "C\u200bSR",
            "teleSurgery-platform",
            "未公开实验",
        ):
            self.assertTrue(findings(word), word)
        error = self.ctl(
            "draft",
            "leak",
            "--idea",
            "个人照片",
            "--point",
            "CSR 资料",
            "--background",
            "CUHK foo@bar.com",
            code=3,
        )
        self.assertIn("邮箱", error)
        self.assertNotIn("foo@", error)
        self.assertFalse((self.root / "drafts/leak").exists())
        with self.assertRaisesRegex(Refused, "partner"):
            check(self.root, {"test": "私人总览"})
        self.ctl("topics", "--add", "test", SOCIAL_PARTNER="/does-not-exist", code=3)

    def test_ocr_and_paths(self):
        canvas = Image.new("RGB", (640, 160), "white")
        font = ImageFont.truetype("DejaVuSans.ttf", 70)
        ImageDraw.Draw(canvas).text((24, 24), "SENTIRE", font=font, fill="black")
        path = self.root / "inbox/note.png"
        canvas.save(path)
        with self.assertRaisesRegex(Refused, "图片.*公司"):
            photo(self.root, path.name)
        (self.root / "inbox/link.png").symlink_to(path)
        for name in ("link.png", "../note.png", "/home/user/Dropbox/Juan/note.png"):
            with self.assertRaises(Refused):
                photo(self.root, name)
        self.ctl("--world", "study", "digest", code=2)

    def test_authorization(self):
        m = self.draft("auth")
        for action in store.actions(m):
            self.ctl("execute", "auth", action, *self.port, code=3)
        self.approve(m, "x-browser", by="other", code=3)
        self.approve(m, "x-browser", quote="不用发", code=3)
        self.approve(m, "x-browser", mid=" ", code=3)
        self.approve(m, "x-browser", mid="om_once")
        self.approve(m, "xhs-browser", mid="om_once", code=3)
        self.ctl("execute", "auth", "x-api", *self.port, code=3)
        self.ctl("execute", "auth", "x-browser", "--live", code=3)
        self.ctl("execute", "auth", "x-browser", "--dry-run")
        self.ctl("execute", "auth", "x-browser", *self.port, SOCIAL_PARTNER="/bin/true", code=3)
        for name in ("x.json", "photo.png", "card-01.png", "medium.md", "preview.md"):
            path = self.root / "drafts/auth" / name
            data = path.read_bytes()
            path.write_bytes(data + b"!")
            self.ctl("execute", "auth", "x-browser", *self.port, code=3)
            self.ctl("preview", "auth", "--dry-run", code=3)
            path.write_bytes(data)
        self.assertFalse(self.server.gets or self.server.posts)

    def test_api_thread(self):
        m = self.draft("thread")
        self.approve(m, "x-api")
        result = self.ctl("execute", "thread", "x-api", *self.port)
        self.assertIn("published", result)
        self.ctl("execute", "thread", "x-api", *self.port, code=3)
        media, *posts = self.server.posts
        self.assertEqual(media[0], "/2/media/upload")
        self.assertEqual(base64.b64decode(media[1]["media"]), self.files["photo.png"])
        self.assertEqual(posts[0][1]["media"]["media_ids"], ["801"])
        self.assertEqual(len(posts), 3)
        for i, (path, data, auth) in enumerate(posts):
            self.assertEqual(path, "/2/tweets")
            self.assertIsNone(auth)
            if i:
                self.assertEqual(data["reply"]["in_reply_to_tweet_id"], str(801 + i))

    def test_interrupted_thread(self):
        files = {**self.draft_files(), "x.json": self.files["x.json"].replace(b'"photo.png"', b"null")}
        m = store.create(self.root, "partial", files)
        self.approve(m, "x-api")
        self.server.fail_second = True
        for _ in range(2):
            self.ctl("execute", "partial", "x-api", *self.port, code=3)
        self.assertEqual(len(self.server.posts), 2)
        receipt = load(self.root / "records/partial.json")["receipts"]["x"]
        self.assertEqual(receipt["posted_ids"], ["801"])

    def draft_files(self):
        if self.files is None:
            self.draft("initial")
        return self.files

    def test_browsers(self):
        m = self.draft("browser")
        for action in ["xhs-browser", "medium-browser", "x-browser"]:
            self.approve(m, action)
            self.ctl("execute", "browser", action, "--dry-run")
            response = self.ctl("execute", "browser", action, *self.port)
            self.assertIn("draft_filled", response)
            path, saved, _ = self.server.posts[-1]
            self.assertEqual(path, "/saved")
            if action == "xhs-browser":
                self.assertEqual(len(saved["images"]), 3)
                self.assertIn("#实践笔记", saved["text"][1])
                self.assertEqual(saved["text"][0], self.files["xhs.txt"].decode().splitlines()[0])
            elif action == "medium-browser":
                self.assertIn("/p/fixture/edit", response)
                self.assertIn("smallest part", saved["text"][1])
                self.assertEqual(saved["images"][0][0], "photo.png")
            else:
                self.assertEqual(saved["text"], [x["text"] for x in json.loads(self.files["x.json"])])
        self.assertTrue({"x", "medium", "xhs"} <= {p.name for p in (self.root / "profiles").iterdir()})
        self.assertNotIn("/forbidden", [p[0] for p in self.server.posts])

    def test_login_and_challenge(self):
        m = self.draft("challenge")
        for action, html in [
            ("xhs-browser", "请先登录"),
            ("medium-browser", "<div>验证码</div>"),
            ("x-browser", "<div data-testid='captcha'>check</div>"),
        ]:
            self.server.challenge = html
            self.approve(m, action)
            error = self.ctl("execute", "challenge", action, *self.port, code=3)
            self.assertIn("现场", error)
        self.assertEqual(len(list((self.root / "evidence").glob("*.png"))), 3)
        self.assertFalse(self.server.posts)

    def test_medium_legacy(self):
        files = self.draft_files().copy()
        meta = json.loads(files["medium.json"])
        meta["image"] = None
        files["medium.json"] = json.dumps(meta).encode()
        m = store.create(self.root, "legacy", files)
        self.approve(m, "medium-legacy")
        self.ctl("execute", "legacy", "medium-legacy", *self.port)
        self.assertEqual(self.server.posts[0][1]["publishStatus"], "draft")

    def test_monitor(self):
        for args in [("x", "123", "--api"), ("x", "123", "--api"), ("xhs", "fixture"), ("medium", "fixture")]:
            self.ctl("monitor", *args, *self.port)
        output = self.ctl("digest", "--days", "7")
        self.assertIn("周报 · 3 篇", output)
        self.assertIn("阅读 12000", output)
        self.assertIn("阅读 752", output)
        self.assertIn("鼓掌 38", output)
        self.assertIn("待确认回复 3 条", output)
        self.assertEqual(len(list((self.root / "metrics").glob("*.json"))), 4)
        self.assertFalse(any("private@" in p.read_text() for p in (self.root / "metrics").glob("*.json")))
        draft = next((self.root / "drafts").glob("reply-*"))
        m = load(draft / "manifest.json")
        self.ctl("execute", draft.name, "reply", *self.port, code=3)
        self.approve(m, "reply")
        self.ctl("execute", draft.name, "reply", *self.port)
        self.assertFalse(self.server.posts)

    def test_install(self):
        home = self.work / "mock-home"
        bot = home / ".orca/bots/social-assistant"
        bot.mkdir(parents=True)
        soul = bot / "SOUL.md"
        soul.write_text("original")
        for mode in ("--dry-run", "--apply", "--apply"):
            subprocess.run(
                [REPO / "bin/social-install", mode],
                env={"HOME": str(home), "PATH": os.environ["PATH"]},
                capture_output=True,
                check=True,
            )
            if mode == "--dry-run":
                self.assertEqual(soul.read_text(), "original")
        self.assertIn("--world life", soul.read_text())
        backups = list((home / ".local/state/social-assistant/install").glob("*/SOUL.md"))
        self.assertEqual([b.read_text() for b in backups], ["original"])

    def test_auth_clients_offline(self):
        with patch.dict(os.environ, {"X_OAUTH2_USER_TOKEN": "synthetic"}, clear=True):
            self.assertTrue(API(None).http.headers["Authorization"].startswith("Bearer "))
        keys = ("X_CONSUMER_KEY", "X_CONSUMER_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")
        with patch.dict(os.environ, dict.fromkeys(keys, "synthetic"), clear=True):
            self.assertIsNotNone(API(None).http.auth)

    def test_held_social_without_profile(self):
        with patch.dict(os.environ, {"SOCIAL_FEISHU_DM": "", "XDG_STATE_HOME": str(self.work / "queue")}):
            module = runpy.run_path(str(REPO / "bin/feishu-push"))
        held = module["held_dir"]()
        held.mkdir(parents=True)
        social, other = held / "1-social.json", held / "2-assistant.json"
        for path, bot in [(social, "social"), (other, "assistant")]:
            path.write_text(json.dumps({"bot": bot, "chat": "dm", "card": {}, "key": bot}))
        send = Mock(return_value=({"ok": True}, ""))
        flush = module["flush_held"]
        with (
            patch.dict(flush.__globals__, send=send, quiet_now=lambda *_: False),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()) as errors,
        ):
            flush(0)
            self.assertIn("social", errors.getvalue())
            self.assertTrue(social.exists())
            self.assertFalse(other.exists())
            send.assert_called_once_with(module["BOTS"]["assistant"], "dm", {}, "assistant")
            with patch.dict(module["BOTS"], social={"profile": "orca-social"}):
                flush(0)
                send.assert_called_with(module["BOTS"]["social"], "dm", {}, "social")
                self.assertFalse(social.exists())

    def test_personal_profile_offline(self):
        with patch.dict(
            os.environ, {"SOCIAL_FEISHU_APP_ID": "cli_synthetic", "SOCIAL_FEISHU_DM": "ou_synthetic"}
        ):
            bots = runpy.run_path(str(REPO / "bin/feishu-push"))["BOTS"]
            self.assertEqual(bots["social"]["profile"], "orca-social")
            self.assertEqual(bots["social"]["chats"], {"dm": "ou_synthetic"})
            with (
                patch.object(sys, "argv", ["profiles", "--social-only", "--dry-run"]),
                patch("subprocess.run") as fake,
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                fake.return_value.stdout = "[]"
                self.assertEqual(runpy.run_path(str(REPO / "bin/lark-bot-profiles"))["main"](), 0)
                self.assertEqual(output.getvalue().split(), ["orca-social", "missing"])
                fake.assert_called_once()


if __name__ == "__main__":
    unittest.main()
