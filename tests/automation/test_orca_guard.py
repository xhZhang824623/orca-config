#!/usr/bin/python3
"""orca-guard with a stand-in Orca: a quit stays closed, a crash reopens, never two at once, stop after three failures.
The stand-in keeps Electron's single-instance lock the way Orca does. No real Orca, systemd unit or Feishu message."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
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


class World:
    def __init__(self, mode="stay"):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "app").write_text(STUB)
        (self.d / "app").chmod(0o755)
        (self.d / "push").write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" | tr "\\n" " " >> {self.d}/pushed; echo >> {self.d}/pushed\n')
        (self.d / "push").chmod(0o755)
        (self.d / "mode").write_text(mode)
        (self.d / "session").touch()
        self.env = dict(os.environ, ORCA_GUARD_APP=str(self.d / "app"), ORCA_GUARD_DATA=str(self.d), MARK="login-env",
                        ORCA_GUARD_STATE=str(self.d / "state"), ORCA_GUARD_PUSH=str(self.d / "push"),
                        ORCA_GUARD_SESSION=str(self.d / "session"), ORCA_GUARD_POLL="0.05", ORCA_GUARD_SETTLE="0.2",
                        ORCA_GUARD_RELAUNCH="0.7")
        self.guard = None

    def go(self):
        self.guard = subprocess.Popen([sys.executable, str(ROOT / "bin/orca-guard"), "run"], env=self.env,
                                      stdout=subprocess.DEVNULL)
        return self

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


CASES = [(quit_stays_closed, "stay"), (killed_reopens, "stay"), (error_exit_reopens, "stay"),
         (update_restart_is_followed, "stay"), (open_orca_is_watched_not_doubled, "stay"),
         (hand_opened_quit_stays_closed, "stay"), (quit_then_hand_open_is_guarded, "stay"), (crash_loop_stops, "crash"),
         (missing_app_stops, "stay"), (logout_does_not_reopen, "stay"), (stopping_the_guard_leaves_orca, "stay"),
         (reused_pid_is_not_orca, "stay")]


def one(case):
    fn, mode = case
    w = World(mode)
    try:
        return fn.__name__, bool(fn(w)), w.events()
    finally:
        w.close()


bad = 0
with ThreadPoolExecutor(12) as pool:
    for name, ok, events in pool.map(one, CASES):
        print("PASS" if ok else "FAIL", name.replace("_", " "), "" if ok else events)
        bad += not ok
sys.exit(1 if bad else 0)
