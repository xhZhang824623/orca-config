#!/usr/bin/python3
"""orca-guard's spare keys and its look at the password store, with the real gnome-keyring in a private world: a session
bus of its own that knows only this password store, its own HOME and XDG folders, random stand-in keys. It refuses to run
on the desktop's bus, so the real password store is never read. The stand-in Orca only sleeps; no Feishu message."""
import atexit
import base64
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

PYTHON = "/usr/bin/python3"                       # the one with gi
GUARD = [PYTHON, str(Path(__file__).resolve().parents[2] / "bin/orca-guard")]
BUS = '''<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir={0}/run</listen><servicedir>{0}/services</servicedir>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy>
</busconfig>'''
SERVICE = '''[D-BUS Service]
Name=org.freedesktop.secrets
Exec=/usr/bin/gnome-keyring-daemon --start --foreground --components=secrets
'''
# Loaded by every Python process in there: writes down each program it starts, with arguments and environment, and each
# file it opens for writing. Looking at /proc instead misses a process that is gone after some milliseconds.
HOOK = '''import os, sys
def flat(x):
    x = [*x, *x.values()] if isinstance(x, dict) else x
    if isinstance(x, (list, tuple)):
        return b"\\0".join(map(flat, x))
    return x if isinstance(x, bytes) else str(x).encode(errors="surrogateescape")
def note(event, args):
    writes = event == "open" and args[0] != "{0}/calls" and (args[2] or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)
    if writes or event in ("subprocess.Popen", "os.exec", "os.posix_spawn", "os.system", "os.putenv"):
        f = os.open("{0}/calls", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.write(f, event.encode() + b"\\0" + flat(args) + b"\\0\\x1e")
        os.close(f)
sys.addaudithook(note)
'''


def outside():
    """Make the private world and run this file again inside it."""
    with tempfile.TemporaryDirectory(prefix="orca-key-", ignore_cleanup_errors=True) as tmp:
        d = Path(tmp)
        for x in ("home", "run", "data", "config", "cache", "state", "bin", "services", "hook"):
            (d / x).mkdir(mode=0o700)
        (d / "bus.conf").write_text(BUS.format(d))
        (d / "services/org.freedesktop.secrets.service").write_text(SERVICE)
        (d / "hook/sitecustomize.py").write_text(HOOK.replace("{0}", str(d)))
        for name, text in (("bin/systemctl", "exit 1"), ("bin/journalctl", "exit 0"), ("push", f'echo $* >> {d}/pushed'),
                           ("app", f"echo $$ >> {d}/starts; ln -s host-$$ {d}/SingletonLock; exec sleep 60")):
            (d / name).write_text(f"#!/bin/sh\n{text}\n")
            (d / name).chmod(0o755)
        (d / "session").touch()
        env = dict(HOME=f"{d}/home", PATH=f"{d}/bin:/usr/bin:/bin", LANG="C.UTF-8", XDG_RUNTIME_DIR=f"{d}/run",
                   XDG_DATA_HOME=f"{d}/data", XDG_CONFIG_HOME=f"{d}/config", XDG_CACHE_HOME=f"{d}/cache",
                   XDG_STATE_HOME=f"{d}/state", ORCA_GUARD_APP=f"{d}/app", ORCA_GUARD_DATA=str(d),
                   ORCA_GUARD_STATE=f"{d}/state", ORCA_GUARD_PUSH=f"{d}/push", ORCA_GUARD_SESSION=f"{d}/session",
                   ORCA_GUARD_POLL="0.05", ORCA_GUARD_SETTLE="0.2", ORCA_GUARD_RELAUNCH="0.7", ORCA_GUARD_MINUTE="6",
                   PYTHONPATH=f"{d}/hook", PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run(["/usr/bin/dbus-run-session", f"--config-file={d}/bus.conf", "--", PYTHON, "-B", __file__,
                            "inside", tmp], env=env, capture_output=True, text=True, timeout=120)
        print(r.stdout, end="")
        if r.returncode:                          # the bus and gnome-keyring chat here: only of interest after a failure
            print(r.stderr[-3000:], file=sys.stderr)
        return r.returncode


if sys.argv[1:2] != ["inside"]:
    sys.exit(outside())

D = Path(sys.argv[2])
if not os.environ.get("DBUS_SESSION_BUS_ADDRESS", "").startswith(f"unix:path={D}/run/") or str(Path.home()) != f"{D}/home":
    sys.exit("refused: this is not the private world, and the password store of the desktop is off limits")

import gi  # noqa: E402
gi.require_version("Secret", "1")
from gi.repository import Gio, GLib, Secret  # noqa: E402

bad, heard, keys = [], [], []                     # failed checks; all output of the program; every key made here
PATH = "/org/freedesktop/secrets"
LOGIN = PATH + "/collection/login"
TEXT = Secret.SchemaAttributeType.STRING
# Chromium looks for application=orca alone: the name of the schema does not count for it
CHROMIUM = Secret.Schema.new("chrome_libsecret_os_crypt_password_v2", Secret.SchemaFlags.DONT_MATCH_NAME,
                             {"application": TEXT})
OTHER = Secret.Schema.new("org.example.Password", Secret.SchemaFlags.NONE, {"server": TEXT})
bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)


def check(label, ok):
    print("PASS" if ok else "FAIL", label, flush=True)
    if not ok:
        bad.append(label)


def ask(interface, method, args):
    return bus.call_sync("org.freedesktop.secrets", PATH, interface, method, args, None, 0, 5000, None).unpack()


plain = ask("org.freedesktop.Secret.Service", "OpenSession", GLib.Variant("(sv)", ("plain", GLib.Variant("s", ""))))[1]
MASTER = (plain, b"", secrets.token_hex(8).encode(), "text/plain")
INTERNAL = "org.gnome.keyring.InternalUnsupportedGuiltRiddenInterface"


def lock():
    ask("org.freedesktop.Secret.Service", "Lock", GLib.Variant("(ao)", ([LOGIN],)))


def unlock():
    ask(INTERNAL, "UnlockWithMasterPassword", GLib.Variant("(o(oayays))", (LOGIN, MASTER)))


def new_key():
    """Made like Chromium's: 16 random bytes in base64."""
    keys.append(base64.b64encode(secrets.token_bytes(16)).decode())
    return keys[-1]


def orca_stores(key):
    """What Orca does when it finds no key, or cannot read the one that is there."""
    Secret.password_store_sync(CHROMIUM, {"application": "orca"}, None, "Chromium Safe Storage", key, None)


def items():
    """Everything in the store: path -> (label, attributes, content type, secret, last change)."""
    service = Secret.Service.get_sync(Secret.ServiceFlags.OPEN_SESSION, None)
    login = Secret.Collection.for_alias_sync(service, "login", Secret.CollectionFlags.LOAD_ITEMS, None)
    Secret.Item.load_secrets_sync(login.get_items(), None)
    return {x.get_object_path(): (x.get_label(), x.get_attributes(), x.get_secret().get_content_type(),
                                  x.get_secret().get().decode(), x.get_modified()) for x in login.get_items()}


def orca_finds():
    """Every key Chromium's own lookup would find: it must be one, always."""
    service = Secret.Service.get_sync(Secret.ServiceFlags.OPEN_SESSION, None)
    flags = Secret.SearchFlags.ALL | Secret.SearchFlags.LOAD_SECRETS
    found = service.search_sync(CHROMIUM, {"application": "orca"}, flags, None)
    return [x.get_secret().get_text() for x in found]


def spares():
    """The spare keys, newest first."""
    ours = [x for x in items().values() if x[1].get("xdg:schema") == "orca-guard.spare-key"]
    return [x[3] for x in sorted(ours, key=lambda x: -int(x[1]["number"]))]


def others():
    """Every entry that is neither Orca's nor a spare."""
    return {k: v for k, v in items().items() if v[1].get("application") != "orca" and "number" not in v[1]}


def guard(*args):
    r = subprocess.run([*GUARD, *args], capture_output=True, text=True, timeout=60)
    heard.append(r.stdout + r.stderr)
    return r


def lines(name):
    return (D / name).read_text().splitlines() if (D / name).exists() else []


def until(cond, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(.03)
    return False


def calls(event):
    """What the hook wrote down about the guard, its children and this test: one b"\\0argument\\0argument\\0" per call."""
    found = (D / "calls").read_bytes().split(b"\x1e")
    return [x[len(event):] for x in found if x.startswith(event.encode() + b"\0")]


def ran(command):
    """Was this command of the guard started, by the guard or by this test?"""
    return any(f" {command} ".replace(" ", "\0").encode() in x for x in calls("subprocess.Popen"))


r = subprocess.run([PYTHON, "-B", __file__, "inside", str(D)], capture_output=True, text=True,
                   env=dict(os.environ, DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{os.getuid()}/bus"))
check("this test refuses the bus of the desktop", r.returncode == 1 and "refused" in r.stderr and not r.stdout)

r = guard("status")
check("a store that is not there yet counts as no answer", "系统密码库：没有回应" in r.stdout)
ask(INTERNAL, "CreateWithMasterPassword", GLib.Variant("(a{sv}(oayays))", (
    {"org.freedesktop.Secret.Collection.Label": GLib.Variant("s", "login")}, MASTER)))
Secret.password_store_sync(OTHER, {"server": "example"}, None, "Not Orca's", "not Orca's", None)
Secret.password_store_sync(CHROMIUM, {"application": "chrome"}, None, "Chrome Safe Storage", new_key(), None)
rest = others()

r = [guard("key", x) for x in ("keep", "status", "restore")]
check("no entry of Orca: nothing to keep, nothing to put back, nothing changed",
      [x.returncode for x in r] == [0, 0, 1] and "0 把，密码库里还没有 Orca 的钥匙" in r[1].stdout
      and "先打开一次 Orca" in r[2].stdout and items() == rest and len(rest) == 2)

one = new_key()
orca_stores(one)
check("the first look makes one spare", guard("key", "keep").returncode == 0 and spares() == [one])
before = items()
check("the second look changes nothing", guard("key", "keep").returncode == 0 and items() == before)
spare = next(v for v in before.values() if "number" in v[1])
check("a spare has its own schema, a date, a label, and no `application`",
      set(spare[1]) == {"xdg:schema", "date", "number"} and "Orca" in spare[0] and orca_finds() == [one]
      and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", spare[1]["date"]))

two = new_key()
orca_stores(two)
r = guard("key", "status")
check("a new key is shown as not kept yet", "备用钥匙：1 把，正在用的那把还没有备用" in r.stdout)
check("a replaced key gives a second spare and says so", guard("key", "keep").returncode == 3 and spares() == [two, one])
r = guard("key", "status")
check("status names the one in use", "备用钥匙：2 把，正在用的是第 1 把" in r.stdout and r.stdout.count("正在用") == 2)

path, entry = next((k, v) for k, v in items().items() if v[1].get("application") == "orca")
r = guard("key", "restore")
check("restore brings the first key back into the same entry",
      r.returncode == 0 and "退出 Orca，再打开" in r.stdout and items()[path][:4] == (*entry[:3], one)
      and orca_finds() == [one] and spares() == [one, two])
before = items()
check("and the next look stays quiet", guard("key", "keep").returncode == 0 and items() == before)
check("restore again goes the other way", guard("key", "restore").returncode == 0 and orca_finds() == [two])

three, four = new_key(), new_key()
codes = []
for key in (three, four):
    orca_stores(key)
    codes.append(guard("key", "keep").returncode)
check("never more than 3 spares: the oldest goes", codes == [3, 3] and spares() == [four, three, two])
orca_stores(three)
check("an older spare that is in use again becomes the newest, quietly",
      guard("key", "keep").returncode == 0 and spares() == [three, four, two])

five = new_key()
orca_stores(five)
r = guard("key", "restore", "3")
check("restore N keeps the unknown key in use first, and does not lose the chosen one, the oldest, over it",
      r.returncode == 0 and orca_finds() == [two] and spares() == [two, five, three])
before = items()
r = [guard("key", "restore", x) for x in ("1", "4", "0")]
check("restore of the key in use, or of one that is not there, changes nothing",
      [x.returncode for x in r] == [1, 1, 1] and all("什么都没有动" in x.stdout for x in r) and items() == before)

lock()
files = {f.name: f.read_bytes() for f in (D / "data/keyrings").iterdir()}
r = [guard("key", *x) for x in (["keep"], ["status"], ["restore"], ["restore", "2"])]
check("a locked store: every key command says so in one line and does nothing",
      all(x.returncode == 1 and "系统密码库锁着" in x.stdout and x.stdout.count("\n") == 1 and not x.stderr for x in r)
      and files == {f.name: f.read_bytes() for f in (D / "data/keyrings").iterdir()})
r = guard("status")
check("a locked store: status says so", "系统密码库：锁着" in r.stdout and "密码库打开以后才看得到" in r.stdout)
unlock()
check("a locked store: nothing was changed", items() == before)
check("the other entries were never touched", others() == rest)

# ---- the guard itself, with the real store, bus calls and children; a "minute" is 6 s, its 20 s limit 2 s
active = [True]
info = Gio.DBusNodeInfo.new_for_xml('<node><interface name="org.gnome.ScreenSaver"><method name="GetActive">'
                                    '<arg type="b" direction="out"/></method></interface></node>')
bus.register_object("/org/gnome/ScreenSaver", info.interfaces[0],
                    lambda *a: a[-1].return_value(GLib.Variant("(b)", (active[0],))), None, None)
Gio.bus_own_name_on_connection(bus, "org.gnome.ScreenSaver", Gio.BusNameOwnerFlags.NONE, None, None)
threading.Thread(target=GLib.MainLoop().run, daemon=True).start()


def events():
    return [json.loads(x)["event"] for x in lines("state/events.jsonl")]


lock()
with (D / "output").open("wb") as out:
    run = subprocess.Popen([*GUARD, "run"], stdout=out, stderr=out)
atexit.register(run.kill)                         # also when something below breaks off
ok = until(lambda: events() == ["store locked"])
time.sleep(1.5)
check("guard: a locked store keeps Orca closed, and a locked screen the box away",
      ok and not lines("starts") and not ran("ask"))
active[0] = False
check("guard: with the screen unlocked it asks", until(lambda: ran("ask")) and not lines("starts"))
time.sleep(1)
check("guard: an unanswered box opens nothing", not lines("starts") and events() == ["store locked"])
unlock()
check("guard: the store opens, and Orca with it, once",
      until(lambda: events() == ["store locked", "store opened", "opened"]) and until(lambda: len(lines("starts")) == 1))
six = new_key()
orca_stores(six)                                  # as if Orca had not been able to read its key
check("guard: a replaced key is noticed and kept",
      until(lambda: events()[-1] == "key replaced", 15) and spares() == [six, two, five])
check("guard: one message about it", until(lambda: lines("pushed")) and len(lines("pushed")) == 1
      and "--title 先不要重新关联飞书 --text" in lines("pushed")[0] and "orca-guard key restore" in lines("pushed")[0])
check("status after that", "备用钥匙：3 把，正在用的是第 1 把" in guard("status").stdout)
loaded = Path(f"/proc/{run.pid}/maps").read_text()
check("guard: it never loads libsecret itself", "python" in loaded and "libsecret" not in loaded)
run.terminate()
check("guard: stops at once and leaves Orca open", run.wait(5) == 0 and Path(f"/proc/{lines('starts')[0]}").exists())
os.kill(int(lines("starts")[0]), signal.SIGKILL)

# ---- the keys must be nowhere but in the store
check("the commands were seen running", all(map(ran, ("key keep", "key status", "key restore", "ask", "run"))))
everything = {"output": "\n".join(heard).encode(), **{str(f): f.read_bytes() for f in D.rglob("*") if f.is_file()}}
marks = []
for key in keys:
    raw = [key.encode(), base64.b64decode(key)]
    raw += [hashlib.new(h, x).digest() for h in ("md5", "sha1", "sha256") for x in raw]
    marks += [*raw, *[x.hex().encode() for x in raw], *[base64.b64encode(x) for x in raw]]
found = [where for where, text in everything.items() if any(m in text for m in marks)]
check(f"no key and no hash of one in {len(everything)} outputs and files, one with all command lines and environments",
      len(keys) == 7 and f"{D}/calls" in everything and not found)
written = {x.split(b"\0")[1].decode() for x in calls("open")}
check("nothing was written but the guard's own log", written == {f"{D}/state/events.jsonl", f"{D}/output", "/dev/null"})
print("found in:", found, "written:", sorted(written)) if bad else None
sys.exit(1 if bad else 0)
