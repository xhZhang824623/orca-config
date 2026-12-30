#!/usr/bin/python3
"""orca-guard with a stand-in Orca: a quit stays closed, a crash reopens, never two at once, stop after three failures,
and it never opens while the password store is locked. The stand-in keeps Electron's single-instance lock the way Orca
does. No real Orca, systemd unit, Feishu message, session bus or password store (test_orca_guard_key.py has the last two)."""
import json
import os
import random
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GUARD = [sys.executable, str(ROOT / "bin/orca-guard")]
STUB = '''#!/usr/bin/python3
import os, signal, sys, time
from pathlib import Path
d = Path(os.environ["ORCA_GUARD_DATA"]); lock = d / "SingletonLock"
def alive(p):
    try: return Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z" and sys.argv[0] in Path(f"/proc/{p}/cmdline").read_text()
    except OSError: return False
if lock.is_symlink() and alive(int(os.readlink(lock).rsplit("-", 1)[1])):
    with (d / "second").open("a") as f: f.write("x\\n")
    sys.exit(0)
with (d / "starts").open("a") as f: f.write(f"{os.getpid()} {os.environ.get('MARK', '')}\\n")
mode = (d / "mode").read_text().strip()
if mode == "early": sys.exit(5)
lock.unlink(missing_ok=True); lock.symlink_to(f"host-{os.getpid()}")
def leave(code):
    lock.unlink(missing_ok=True); os._exit(code)
signal.signal(signal.SIGTERM, lambda *_: leave(0))
if mode == "crash": time.sleep(.1); os.kill(os.getpid(), signal.SIGTRAP)
while True:
    time.sleep(.03)
    if (d / "do").exists():
        what = (d / "do").read_text().strip()
        if not what: continue
        (d / "do").unlink()
        if what == "relaunch":
            lock.unlink()
            import subprocess; subprocess.Popen([sys.argv[0]], start_new_session=True); os._exit(0)
        leave(int(what))
'''
HELPER = '''#!/bin/sh
# in place of `orca-guard ask` and `orca-guard key …`: writes down that it ran, then does what the test wants
cd "$(dirname "$0")"
echo "$$ $*" >> helped
[ -e starts ] || echo "$*" >> before_orca
case "$*" in
ask) [ -e box ] && kill -0 "$(cat box)" 2>/dev/null && echo x >> two_boxes
     echo $$ > box
     trap 'echo x >> box_closed; exit' TERM
     while [ ! -e dismiss ] && kill -0 $PPID 2>/dev/null; do sleep .03; done
     rm -f dismiss;;
"key keep") [ -e keep_hangs ] && exec sleep 9
     echo "the reason" >&2
     exit "$(cat keep 2>/dev/null || echo 0)";;
"key status") echo "备用钥匙：2 把";;
esac
'''
PUSH = '''#!/bin/sh
cd "$(dirname "$0")"
[ -e no_network ] && echo x >> not_pushed && exit 1
printf "%s\\n" "$*" | tr "\\n" " " >> pushed; echo >> pushed
'''


def alive(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in "ZX"
    except OSError:
        return False


class World:
    def __init__(self, mode="stay"):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.d = Path(self.tmp.name)
        (self.d / "bin").mkdir()
        for name, text in (("app", STUB), ("push", PUSH), ("store-helper", HELPER),
                           ("bin/systemctl", "#!/bin/sh\nexit 1\n"),
                           ("bin/busctl", f"#!/bin/sh\necho x >> {self.d}/bus\nexit 1\n")):   # one() looks for this
            (self.d / name).write_text(text)
            (self.d / name).chmod(0o755)
        (self.d / "mode").write_text(mode)
        (self.d / "session").touch()
        self.store("open")
        live = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "DISPLAY", "WAYLAND_DISPLAY")
        self.env = dict({k: v for k, v in os.environ.items() if k not in live}, MARK="login-env",
                        PATH=f"{self.d}/bin:{os.environ['PATH']}", ORCA_GUARD_APP=str(self.d / "app"),
                        ORCA_GUARD_DATA=str(self.d), ORCA_GUARD_STATE=str(self.d / "state"),
                        ORCA_GUARD_PUSH=str(self.d / "push"), ORCA_GUARD_SESSION=str(self.d / "session"),
                        ORCA_GUARD_STORE=str(self.d / "store"), ORCA_GUARD_POLL="0.05", ORCA_GUARD_SETTLE="0.2",
                        ORCA_GUARD_RELAUNCH="0.7", ORCA_GUARD_MINUTE="1")
        self.guard = None

    def go(self, command="run", **env):
        self.guard = subprocess.Popen([*GUARD, command], env=dict(self.env, **env), stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL if command == "start" else None)
        return self

    def call(self, *args, **env):
        return subprocess.run([*GUARD, *args], env=dict(self.env, **env), capture_output=True, text=True, timeout=30)

    def store(self, word):
        (self.d / "word").write_text(word)
        (self.d / "word").replace(self.d / "store")

    def asked(self):
        """The pid of every password box so far."""
        return [int(x.split()[0]) for x in self.lines("helped") if x.endswith(" ask")]

    def kept(self):
        return sum(x.endswith("key keep") for x in self.lines("helped"))

    def lines(self, name):
        p = self.d / name
        return p.read_text().splitlines() if p.exists() else []

    def starts(self):
        return self.lines("starts")

    def pid(self):
        return int(os.readlink(self.d / "SingletonLock").rsplit("-", 1)[1])

    def events(self):
        return [json.loads(x)["event"] for x in self.lines("state/events.jsonl")]

    def until(self, cond, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            try:
                if cond():
                    return True
            except OSError:
                pass
            time.sleep(.03)
        return False

    def up(self, n=1):
        return self.until(lambda: len(self.starts()) == n and self.pid() == int(self.starts()[-1].split()[0]))

    def close(self):
        if self.guard:
            self.guard.terminate()
            self.guard.wait(5)
        (self.d / "no_network").unlink(missing_ok=True)
        for x in self.starts():
            try:
                os.kill(int(x.split()[0]), signal.SIGKILL)
            except OSError:
                pass
        self.tmp.cleanup()


def quit_stays_closed(w):
    w.go()
    ok = w.up()
    (w.d / "do").write_text("0")
    ok = ok and w.until(lambda: "quit" in w.events())
    time.sleep(.8)
    return ok and len(w.starts()) == 1


def killed_reopens(w):
    w.go()
    ok = w.up()
    began = time.time()
    os.kill(w.pid(), signal.SIGKILL)
    return ok and w.up(2) and time.time() - began < 10 and w.starts()[1].endswith("login-env")


def error_exit_reopens(w):
    w.go()
    ok = w.up()
    (w.d / "do").write_text("1")        # an orderly exit with an error status, like Orca's own app.exit(1)
    return ok and w.up(2)


def update_restart_is_followed(w):
    w.go()
    ok = w.up()
    (w.d / "do").write_text("relaunch")
    ok = ok and w.up(2) and w.until(lambda: w.events().count("watching") == 1)
    os.kill(w.pid(), signal.SIGKILL)    # the one Orca started itself is guarded as well
    return ok and w.up(3) and not w.lines("second")


def open_orca_is_watched_not_doubled(w):
    hand = subprocess.Popen([str(w.d / "app")], env=w.env)
    ok = w.up()
    w.go()
    ok = ok and w.until(lambda: w.events() == ["watching"])
    time.sleep(.5)
    ok = ok and len(w.starts()) == 1 and not w.lines("second")
    hand.kill()
    hand.wait()
    return ok and w.up(2)


def hand_opened_quit_stays_closed(w):
    hand = subprocess.Popen([str(w.d / "app")], env=w.env)
    ok = w.up()
    w.go()
    ok = ok and w.until(lambda: w.events() == ["watching"])
    (w.d / "do").write_text("0")
    hand.wait()
    ok = ok and w.until(lambda: "quit" in w.events())
    time.sleep(.8)
    return ok and len(w.starts()) == 1


def quit_then_hand_open_is_guarded(w):
    w.go()
    ok = w.up()
    (w.d / "do").write_text("0")
    ok = ok and w.until(lambda: "quit" in w.events())
    hand = subprocess.Popen([str(w.d / "app")], env=w.env)
    ok = ok and w.up(2) and w.until(lambda: "watching" in w.events())
    hand.kill()
    hand.wait()
    return ok and w.up(3)


def crash_loop_stops(w):
    w.go()
    ok = w.until(lambda: "gave up" in w.events())
    time.sleep(.8)
    return ok and len(w.starts()) == 3 and len(w.lines("pushed")) == 1 and w.guard.poll() is None


def missing_app_stops(w):
    (w.d / "app").unlink()
    w.go()
    return w.until(lambda: "gave up" in w.events()) and w.guard.poll() is None and len(w.lines("pushed")) == 1


def logout_does_not_reopen(w):
    w.go()
    ok = w.up()
    (w.d / "session").unlink()
    os.kill(w.pid(), signal.SIGKILL)    # X went away and took Orca along
    ok = ok and w.until(lambda: "desktop session ended" in w.events())
    time.sleep(.6)
    return ok and len(w.starts()) == 1


def stopping_the_guard_leaves_orca(w):
    w.go()
    ok = w.up()
    w.guard.terminate()
    return ok and w.guard.wait(5) == 0 and w.pid() and Path(f"/proc/{w.pid()}").exists()


def reused_pid_is_not_orca(w):
    other = subprocess.Popen(["sleep", "30"])
    lock = w.d / "SingletonLock"
    lock.symlink_to(f"host-{other.pid}")
    os.utime(lock, (1, 1), follow_symlinks=False)   # the lock is older than the process that has its pid now
    w.go()
    ok = w.until(lambda: len(w.starts()) == 1)
    other.kill()
    other.wait()
    return ok


# ---- the password store. A "minute" lasts one second here (ORCA_GUARD_MINUTE).

def locked_then_opened_starts_once(w):
    w.store("locked")
    w.go()
    ok = w.until(lambda: len(w.asked()) == 1)
    time.sleep(1)
    ok = ok and not w.starts() and alive(w.asked()[0])
    w.store("open")                                 # by the box or by the lock screen: the box goes, Orca opens
    ok = ok and w.up() and w.until(lambda: not alive(w.asked()[0])) and w.lines("box_closed")
    time.sleep(.5)
    return (ok and len(w.starts()) == 1 and len(w.asked()) == 1 and not w.lines("pushed")
            and w.events() == ["store locked", "store opened", "opened"])


def open_store_asks_nothing(w):
    w.go()
    return w.up() and not w.asked() and not w.lines("pushed") and w.events() == ["opened"]


def locked_for_long_never_starts(w):
    w.store("locked")
    w.go()
    ok = w.until(lambda: len(w.asked()) == 1)
    for n in (2, 3, 4):                             # dismissed: asked again after half a minute, never two at once
        (w.d / "dismiss").touch()
        gone = time.time()
        ok = ok and w.until(lambda: len(w.asked()) == n) and .5 <= time.time() - gone < 1.5
    time.sleep(2)                                   # by now more than the 3 minutes a silent store gets
    return (ok and not w.starts() and w.events() == ["store locked"] and not w.lines("two_boxes")
            and not w.lines("pushed"))


def no_box_while_the_screen_is_locked(w):
    (w.d / "store-screen-locked").touch()
    w.store("locked")
    w.go()
    time.sleep(1)
    ok = w.events() == ["store locked"] and not w.asked()
    (w.d / "store-screen-locked").unlink()
    ok = ok and w.until(lambda: len(w.asked()) == 1, 1)
    (w.d / "store-screen-locked").touch()           # the screen locks and takes the box away
    (w.d / "dismiss").touch()
    time.sleep(1.5)
    ok = ok and len(w.asked()) == 1 and not alive(w.asked()[0])
    w.store("open")                                 # the password at the lock screen opens the store too
    return ok and w.up()


def silent_store_starts_late_and_tells_once(w):
    w.store("unreachable")
    began = time.time()
    w.go()
    ok = w.up() and time.time() - began >= 3 and w.until(lambda: len(w.lines("pushed")) == 1)
    os.kill(w.pid(), signal.SIGKILL)                # again, but Neal knows by now
    ok = ok and w.up(2) and w.events().count("store does not answer") == 2
    time.sleep(.5)
    return ok and len(w.lines("pushed")) == 1 and "系统密码库连不上" in w.lines("pushed")[0] and not w.asked()


def silent_then_locked_never_starts(w):
    w.store("unreachable")
    w.go()
    for _ in range(3):                              # 6 minutes in all, but never 3 in a row
        time.sleep(2)
        w.store("locked")
        time.sleep(.3)
        w.store("unreachable")
    w.store("locked")
    time.sleep(3.5)
    return w.asked() and not w.starts() and not w.lines("pushed") and w.events() == ["store locked"]


def crash_while_locked_waits(w):
    w.go()
    ok = w.up()
    w.store("locked")
    os.kill(w.pid(), signal.SIGKILL)
    ok = ok and w.until(lambda: w.events()[-2:] == ["went away", "store locked"])
    time.sleep(1.5)
    ok = ok and len(w.starts()) == 1
    w.store("open")
    return ok and w.up(2)


def opened_by_hand_while_waiting_is_watched(w):
    w.store("locked")
    w.go()
    ok = w.until(lambda: len(w.asked()) == 1)
    hand = subprocess.Popen([str(w.d / "app")], env=w.env)
    ok = ok and w.until(lambda: w.events() == ["store locked", "watching"]) and w.until(lambda: not alive(w.asked()[0]))
    w.store("open")
    time.sleep(.8)
    ok = ok and len(w.starts()) == 1 and not w.lines("second")
    hand.kill()
    hand.wait()
    return ok and w.up(2)


def session_gone_while_waiting(w):
    w.store("locked")
    w.go()
    ok = w.until(lambda: len(w.asked()) == 1)
    (w.d / "session").unlink()
    ok = ok and w.until(lambda: not alive(w.asked()[0]))
    w.store("open")
    time.sleep(.8)
    ok = ok and not w.starts()
    (w.d / "session").touch()
    return ok and w.up()


def stopped_while_waiting_takes_the_box_along(w):
    w.store("locked")
    w.go()
    ok = w.until(lambda: len(w.asked()) == 1)
    time.sleep(.1)
    w.guard.terminate()
    began = time.time()
    ok = ok and w.guard.wait(5) == 0 and w.until(lambda: not alive(w.asked()[0])) and time.time() - began < 1
    return ok and w.lines("box_closed") and not w.starts()


def stopped_at_any_moment(w):
    ok = True
    for word in ("locked", "unreachable") * 6:      # (-15: before the program is up)
        w.store(word)
        w.go()
        time.sleep(random.uniform(0, .7))
        w.guard.terminate()
        began = time.time()
        ok = ok and w.guard.wait(5) in (0, -signal.SIGTERM) and time.time() - began < 1
        ok = ok and w.until(lambda: not any(map(alive, w.asked())), 1)
    return ok and w.asked() and not w.starts()


def stopped_while_keeping(w):
    (w.d / "keep_hangs").touch()
    w.go(ORCA_GUARD_MINUTE="60")
    ok = w.until(lambda: w.kept() == 1)
    w.guard.terminate()
    began = time.time()
    child = int(w.lines("helped")[0].split()[0])
    return ok and w.guard.wait(5) == 0 and time.time() - began < 1 and not alive(child) and not w.starts()


def start_without_the_service_waits_too(w):
    w.store("locked")
    w.go("start")                                   # systemctl always fails in this world
    ok = w.until(lambda: len(w.asked()) == 1)
    time.sleep(1)
    ok = ok and not w.starts()
    w.store("open")
    return ok and w.up() and w.pid() == w.guard.pid and w.kept() == 1 and w.events()[-1] == "opened"


def start_without_the_service_or_a_desktop_stays_closed(w):
    w.store("locked")
    (w.d / "session").unlink()
    w.go("start")
    return w.guard.wait(5) == 0 and not w.starts() and not w.asked()


def spare_is_kept_before_and_while_open(w):
    w.go(ORCA_GUARD_MINUTE=".5")                    # before it opens, half a second later, then every 5 s
    ok = w.up() and w.lines("before_orca") == ["key keep"]
    ok = ok and w.until(lambda: w.kept() == 2, 2)
    time.sleep(3)
    ok = ok and w.kept() == 2 and w.until(lambda: w.kept() == 3, 4)
    w.store("locked")
    time.sleep(6)                                   # not while it is locked, and an open Orca stays open
    return ok and w.kept() == 3 and len(w.starts()) == 1 and w.events() == ["opened"] and not w.lines("pushed")


def failing_keep_is_logged_once(w):
    (w.d / "keep").write_text("1")
    w.go(ORCA_GUARD_MINUTE=".5")
    ok = w.up() and w.until(lambda: w.kept() == 3)
    time.sleep(.3)
    return (ok and w.events() == ["no spare key made", "opened"] and len(w.starts()) == 1 and w.guard.poll() is None
            and json.loads(w.lines("state/events.jsonl")[0])["reason"] == "the reason")


def hanging_keep_delays_orca_by_its_limit(w):
    (w.d / "keep_hangs").touch()
    began = time.time()
    w.go(ORCA_GUARD_MINUTE="3")                     # so the 20 s are 1 s
    return w.up() and 1 <= time.time() - began < 3 and w.events() == ["no spare key made", "opened"]


def locked_again_while_keeping_waits(w):
    (w.d / "keep_hangs").touch()
    w.go(ORCA_GUARD_MINUTE="3")
    ok = w.until(lambda: w.kept() == 1)
    w.store("locked")
    ok = ok and w.until(lambda: len(w.asked()) == 1) and not w.starts()
    (w.d / "keep_hangs").unlink()
    w.store("open")
    return ok and w.up()


def replaced_key_is_told_once(w):
    (w.d / "keep").write_text("3")
    (w.d / "no_network").touch()                    # opening does not wait for the message, which is tried again later
    w.go(ORCA_GUARD_MINUTE=".6")
    ok = w.until(lambda: w.lines("not_pushed"))
    (w.d / "keep").write_text("0")
    ok = ok and w.up() and not w.lines("pushed")
    (w.d / "no_network").unlink()
    ok = ok and w.until(lambda: len(w.lines("pushed")) == 1)
    time.sleep(3.5)
    return (ok and len(w.lines("pushed")) == 1 and "先不要重新关联飞书" in w.lines("pushed")[0]
            and w.events().count("key replaced") == 1)


# ---- remind: real minutes, and a made-up time the computer started (ORCA_GUARD_BOOT)

def remind(w, up, *args, minute=60):
    """How many messages there are after a call, `up` minutes after the computer started."""
    r = w.call("remind", *args, ORCA_GUARD_BOOT=str(round(time.time()) - up * 60), ORCA_GUARD_MINUTE=str(minute))
    assert r.returncode == 0, r.stderr
    return len(w.lines("pushed"))


def note(w, event, ago):
    """An event the guard wrote so many minutes ago."""
    (w.d / "state").mkdir(exist_ok=True)
    with (w.d / "state/events.jsonl").open("a") as f:
        at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - ago * 60))
        f.write(json.dumps({"at": at, "event": event}) + "\n")


def reminds_once_after_a_boot(w):
    (w.d / "session").unlink()
    (w.d / "store").unlink()                        # nobody logged in: not even a look at the store
    note(w, "quit", 50)                             # before this boot: says nothing about now
    boot = str(round(time.time()) - 6 * 60)
    dry = w.call("remind", "--dry-run", ORCA_GUARD_BOOT=boot, ORCA_GUARD_MINUTE="60")
    ok = "重启过" in dry.stdout and not w.lines("pushed") and not (w.d / "state/reminded.json").exists()
    ok = ok and remind(w, 4) == 0
    for _ in range(2):
        w.call("remind", ORCA_GUARD_BOOT=boot, ORCA_GUARD_MINUTE="60")
    text = f"电脑 {time.strftime('%H:%M', time.localtime(int(boot)))} 重启过，现在停在登录界面。"
    ok = ok and len(w.lines("pushed")) == 1 and "Orca 在等你输密码" in w.lines("pushed")[0] and text in w.lines("pushed")[0]
    return ok and remind(w, 5.5) == 2               # another boot, another time


def reminds_again_after_orca_was_open(w):
    (w.d / "session").unlink()
    note(w, "opened", 30)
    boot = dict(ORCA_GUARD_BOOT=str(round(time.time()) - 3600), ORCA_GUARD_MINUTE=".2")     # 5 minutes are 1 s
    got = []
    for _ in range(2):
        for pause in (0, 1.2, 1.2):                 # first seen closed, 5 minutes later, and once more
            time.sleep(pause)
            w.call("remind", **boot)
            got.append(len(w.lines("pushed")))
        note(w, "watching", 0)
    return got == [0, 1, 1, 1, 2, 2] and "电脑退出了桌面，现在停在登录界面。" in w.lines("pushed")[0]


def reminds_when_logged_in_but_locked(w):
    w.store("locked")
    note(w, "quit", 5)                              # he quit it, then opened it again: it is waiting for him
    note(w, "store locked", 4)
    return remind(w, 6) == 1 and "你已经登录，但系统密码库还锁着。" in w.lines("pushed")[0]


def nothing_to_remind(w):
    ok = remind(w, 60) == 0                         # logged in, store open: about to be opened
    w.store("unreachable")
    ok = ok and remind(w, 60) == 0                  # the guard opens it after 3 minutes and says so
    w.store("locked")
    hand = subprocess.Popen([str(w.d / "app")], env=w.env)
    ok = ok and w.up() and remind(w, 60) == 0       # it is open
    hand.kill()
    hand.wait()
    (w.d / "session").unlink()
    for event in ("quit", "gave up"):
        note(w, "opened", 30)
        note(w, event, 20)
        ok = ok and remind(w, 60) == 0
    return ok and not (w.d / "state/reminded.json").exists()


def reminder_without_network_is_sent_later(w):
    (w.d / "session").unlink()
    (w.d / "no_network").touch()
    boot = dict(ORCA_GUARD_BOOT=str(round(time.time()) - 3600), ORCA_GUARD_MINUTE="60")
    w.call("remind", **boot)
    ok = len(w.lines("not_pushed")) == 1
    (w.d / "no_network").unlink()
    w.call("remind", **boot)
    w.call("remind", **boot)
    return ok and len(w.lines("pushed")) == 1


def resume_after_boot_calls_remind(w):
    """The real resume-after-boot, with Orca closed: one call, passed on as a dry run, and none in quiet hours."""
    (w.d / "driver").write_text('''
import importlib.machinery, importlib.util, sys, types
path, quiet, *sys.argv[1:] = sys.argv[1:]
loader = importlib.machinery.SourceFileLoader("rb", path)
rb = importlib.util.module_from_spec(importlib.util.spec_from_loader("rb", loader))
loader.exec_module(rb)
rb.orca_start, rb.fp.quiet_now = (lambda: None), (lambda now, bot: quiet == "quiet")
rb.subprocess = types.SimpleNamespace(run=lambda cmd, **kw: print("ran", *[x.rsplit("/", 1)[-1] for x in cmd[1:]]))
sys.exit(rb.main())
''')
    def ran(*args):
        env = dict(w.env, HOME=str(w.d), XDG_STATE_HOME=str(w.d / "xdg"))
        r = subprocess.run([sys.executable, "-B", str(w.d / "driver"), str(ROOT / "bin/resume-after-boot"), *args], env=env,
                           capture_output=True, text=True)
        return [x for x in r.stdout.splitlines() if x.startswith("ran orca-guard")]
    return (ran("awake") == ["ran orca-guard remind"] and ran("quiet") == []
            and ran("awake", "--dry-run") == ["ran orca-guard remind --dry-run"])


def status_names_store_and_spares(w):
    a = w.call("status").stdout
    w.store("locked")
    b = w.call("status").stdout
    return "系统密码库：开着\n备用钥匙：2 把\n" in a and "系统密码库：锁着" in b and "备用钥匙：2 把" not in b


def key_commands_refuse_in_a_test(w):
    """With ORCA_GUARD_STORE set, the real key commands do not get as far as a password store."""
    calls = [w.call(*x.split()) for x in ("ask", "key keep", "key status", "key restore", "key restore 2")]
    return all(r.returncode == 1 and "must not touch a real password store" in r.stderr for r in calls)


def wrong_words_print_the_help(w):
    calls = [w.call(*x) for x in ([], ["key"], ["key", "restore", "x"], ["key", "status", "2"], ["remind", "now"])]
    return all(r.returncode == 1 and "orca-guard key restore [N]" in r.stderr for r in calls)


CASES = [(quit_stays_closed, "stay"), (killed_reopens, "stay"), (error_exit_reopens, "stay"),
         (update_restart_is_followed, "stay"), (open_orca_is_watched_not_doubled, "stay"),
         (hand_opened_quit_stays_closed, "stay"), (quit_then_hand_open_is_guarded, "stay"), (crash_loop_stops, "crash"),
         (missing_app_stops, "stay"), (logout_does_not_reopen, "stay"), (stopping_the_guard_leaves_orca, "stay"),
         (reused_pid_is_not_orca, "stay")] + [(x, "stay") for x in (
             locked_then_opened_starts_once, open_store_asks_nothing, locked_for_long_never_starts,
             no_box_while_the_screen_is_locked, silent_store_starts_late_and_tells_once, silent_then_locked_never_starts,
             crash_while_locked_waits, opened_by_hand_while_waiting_is_watched, session_gone_while_waiting,
             stopped_while_waiting_takes_the_box_along, stopped_at_any_moment, stopped_while_keeping,
             start_without_the_service_waits_too, start_without_the_service_or_a_desktop_stays_closed,
             spare_is_kept_before_and_while_open, failing_keep_is_logged_once, hanging_keep_delays_orca_by_its_limit,
             locked_again_while_keeping_waits, replaced_key_is_told_once, reminds_once_after_a_boot,
             reminds_again_after_orca_was_open, reminds_when_logged_in_but_locked, nothing_to_remind,
             reminder_without_network_is_sent_later, resume_after_boot_calls_remind, status_names_store_and_spares,
             key_commands_refuse_in_a_test, wrong_words_print_the_help)]


def one(case):
    fn, w = case
    try:
        return fn.__name__, bool(fn(w)) and not w.lines("bus"), w.events()
    finally:
        w.close()


bad = 0
# all worlds first: a program file still being written while another thread starts a process cannot be run ("busy")
WORLDS = [(fn, World(mode)) for fn, mode in CASES]
with ThreadPoolExecutor(12) as pool:
    for name, ok, events in pool.map(one, WORLDS):
        print("PASS" if ok else "FAIL", name.replace("_", " "), "" if ok else events)
        bad += not ok
sys.exit(1 if bad else 0)
