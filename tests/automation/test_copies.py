#!/usr/bin/python3
"""test-copies on simulated containers: counts copies, not workspaces; idle ones are stopped, never deleted; kept and
used ones, the main stack and other projects are left alone; when all are used it only tells the owner, once."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import types
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
os.environ["TEST_COPIES_STATE"] = tmp.name + "/none"
os.environ.pop("TEST_COPIES_CONFIG", None)
loader = importlib.machinery.SourceFileLoader("test_copies_bin", str(ROOT / "bin/test-copies"))
tc = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(tc)
REAL_DOCKER = tc.docker
FIVE, BOARD = "sde-o2-feat-five", "sde-o1-feat-board"
GB = tc.GB
bad = []


def check(label, ok):
    print("PASS" if ok else "FAIL", label)
    if not ok:
        bad.append(label)


class Machine:
    """A pretend Docker host and clock."""
    n = 0

    def __init__(self):
        Machine.n += 1
        self.now, self.free, self.box, self.calls, self.told, self.told_ok = 1_800_000_000.0, 9 * GB, {}, [], [], True
        tc.STATE = Path(tmp.name) / str(Machine.n)
        tc.docker = self.docker
        tc.docker_get, tc.host_free = self.get, lambda: self.free
        tc.tell = lambda where, text: self.told.append((where, text)) or self.told_ok
        tc.time = types.SimpleNamespace(time=lambda: self.now, sleep=lambda s: None, strftime=time.strftime)

    def add(self, project, service, net, gb=0.1, port=None, up=True, oneoff=False, age=86400, cmd="serve", name=None, **host):
        name = name or f"{project}-{service}"
        labels = {"com.docker.compose.project": project, "com.docker.compose.service": service,
                  "com.docker.compose.oneoff": str(oneoff), "com.docker.compose.project.working_dir": f"/w/digitalsurgery/{project}"}
        self.box[name] = {"Id": f"id-{name}", "Name": "/" + name, "State": {"Status": "running" if up else "exited"},
                          "born": self.now - age, "gb": gb, "cpu": 100.0, "packets": 1000, "bytes": 10 ** 6, "execs": {},
                          "Config": {"Labels": labels if project else {}, "Cmd": cmd.split()},
                          "HostConfig": {"PortBindings": {"80/tcp": [{"HostPort": str(port)}]} if port else {}, **host},
                          "NetworkSettings": {"Networks": {f"{project}_{net}": {}}}}

    def full(self, project, prefix, port, gb=1.2, **kw):
        for part in ("gw", "api", "worker", "pg"):
            self.add(project, f"{prefix}-{part}", prefix, gb / 4, port if part == "gw" else None, **kw)

    def testdb(self, name="t"):
        self.add(FIVE, f"{name}-pg", f"{name}net", 1.2)
        self.add(FIVE, f"{name}-redis", f"{name}net", 0.01)

    def docker(self, verb, *args):
        self.calls.append((verb, *args))
        if verb == "ps":
            return "\n".join(b["Id"] for b in self.box.values())
        if verb == "inspect":
            return json.dumps([{**b, "State": {**b["State"], "StartedAt": datetime.fromtimestamp(b["born"], timezone.utc)
                                               .strftime("%Y-%m-%dT%H:%M:%S.123456789Z")},
                                "ExecIDs": list(b["execs"])} for b in self.box.values()])
        for b in self.box.values():
            if b["Id"] in args:
                if verb == "stop":
                    b["State"]["Status"] = "exited"
                    self.free += b["gb"] * GB
                else:
                    b["State"]["Status"], b["born"] = "running", self.now
        return ""

    def get(self, path):
        for b in self.box.values():
            if path.startswith(f"/containers/{b['Id']}/"):
                if b.get("unreadable"):
                    return None
                return {"memory_stats": {"usage": b["gb"] * GB + 5, "stats": {"inactive_file": 5}},
                        "cpu_stats": {"cpu_usage": {"total_usage": b["cpu"] * 1e9}},
                        "networks": {"eth0": {"rx_packets": b["packets"], "rx_bytes": b["bytes"]}}}
            for i, e in b["execs"].items():
                if path == f"/exec/{i}/json":
                    return e

    def tick(self, minutes=1, busy=()):
        """Let time pass with the background noise measured on real idle copies; `busy` containers are being used."""
        for _ in range(minutes):
            self.now += 60
            for name, b in self.box.items():
                b["cpu"] += 0.2
                b["packets"] += 400 if name in busy else 12
                b["bytes"] += 90000 if name in busy else 1700
            self.sweep()

    def sweep(self, dry=False):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            tc.cmd_sweep(Namespace(dry_run=dry))
        return out.getvalue()

    def run(self, fn, **a):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                code = fn(Namespace(**a)) or 0
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def up(self, prefix, project=FIVE):
        return all(b["State"]["Status"] == "running" for n, b in self.box.items() if n.startswith(f"{project}-{prefix}-"))

    def stopped(self):
        return sorted({i for c in self.calls if c[0] == "stop" for i in c[3:]})


# --- counting ---
m = Machine()
m.full(FIVE, "pt", 8300)
m.full(FIVE, "cl", 8320)
m.full(FIVE, "pr", 8310)
m.add(BOARD, "sde-api", "network", 0.5, 8101)
m.add(BOARD, "sde-postgres", "network", 0.5, 5433)
m.testdb()
m.full(FIVE, "old", 8330, up=False)
m.add("sentireecosystemcontainer", "sde-api", "main", 1, 8001, name="sde-api")
m.add("structure", "gpu", "gpu", 6)
with tc.state() as s:
    w = tc.World(s)
by = {c.short: c for c in w.copies}
check("copies are counted, not workspaces", w.count("full") == 3 and w.count("db") == 1 and len(w.copies) == 6)
check("the board is kept and takes no place", by["main"].keep and by["main"].extra and not by["main"].counted)
check("8300 and 8320 are kept from the start", by["pt"].keep and by["cl"].keep and not by["pr"].keep)
check("test memory leaves the main stack and GPU services out", abs(w.total() / GB - (3 * 1.2 + 1 + 1.21)) < 0.01)
check("within the limits: nothing over", w.over() == {})
code, out = m.run(tc.cmd_status)
check("status shows places, memory and who is kept", "完整副本 3/3" in out and "pt（8300）" in out and "学苑试用环境" in out and "five/old" in out)

# --- a fourth copy: the longest unused one goes ---
m.full(FIVE, "aa", 8340)
m.full(FIVE, "bb", 8350)
m.tick(5, busy=[f"{FIVE}-aa-gw", f"{FIVE}-pr-gw", f"{FIVE}-bb-gw"])
m.tick(10, busy=[f"{FIVE}-pr-gw", f"{FIVE}-bb-gw"])     # aa unused from minute 5, bb from 15, pr always used
check("nothing is stopped before it was idle long enough", not m.stopped())
m.tick(19, busy=[f"{FIVE}-pr-gw"])
check("still nothing at 29 minutes", not m.stopped())
m.tick(2, busy=[f"{FIVE}-pr-gw"])
check("the copy unused for longest is stopped first, alone", not m.up("aa") and m.up("bb") and m.up("pr"))
order = [c[3:] for c in m.calls if c[0] == "stop"]
check("its database is stopped last", len(order) == 2 and order[1] == (f"id-{FIVE}-aa-pg",))
m.tick(15, busy=[f"{FIVE}-pr-gw"])
check("the next one goes when it is idle too; kept and used ones stay",
      not m.up("bb") and m.up("pr") and m.up("pt") and m.up("cl") and m.up("sde", BOARD))
check("main stack, GPU services and stopped copies untouched", all(i.startswith(f"id-{FIVE}-") for i in m.stopped())
      and m.box["sde-api"]["State"]["Status"] == "running")
check("only ps, inspect, stop and start were used", {c[0] for c in m.calls} <= {"ps", "inspect", "stop", "start"})
check("containers are all still there", len(m.box) == 5 * 4 + 4 + 2 + 4)

# --- bring it back ---
code, out = m.run(tc.cmd_start, name="aa", force=False)
check("no place for it now: says so and starts nothing", code == 3 and not m.up("aa") and "上限 3 套" in out and "--force" in out)
code, out = m.run(tc.cmd_start, name="aa", force=True)
check("one command brings a stopped copy back", code == 0 and m.up("aa"))
starts = [c[1:] for c in m.calls if c[0] == "start"]
check("its database starts first", starts[0] == (f"id-{FIVE}-aa-pg",))

# --- everything in use ---
m = Machine()
for prefix, port in (("pt", 8300), ("cl", 8320), ("x1", 8401), ("x2", 8402)):
    m.full(FIVE, prefix, port)
use = [f"{FIVE}-{p}-gw" for p in ("x1", "x2")]
m.tick(45, busy=use)
check("all used or kept: nothing is stopped", not m.stopped())
check("the owner is told once, not every minute", len(m.told) == 1)
check("the message names the limit, the copies and what to do", all(x in m.told[0][1] for x in (
    "上限 3 套", "x1（8401）", "什么都没停", "test-copies stop", "数据都会留着")))
m.tick(330, busy=use)
check("and again only after six hours", len(m.told) == 2)
code, out = m.run(tc.cmd_room)
check("room says no and why", code == 3 and "没有位置" in out and "x2" in out)

# --- keep, unkeep, manual stop ---
m = Machine()
m.full(FIVE, "x1", 8401)
m.full(FIVE, "x2", 8402)
m.tick(1)
m.run(tc.cmd_keep, name="8401", why="演示用")
m.tick(40)
m.free = 2 * GB
m.tick(1)
check("low memory stops idle copies even below the count", not m.up("x2"))
check("a kept copy is never stopped", m.up("x1"))
code, out = m.run(tc.cmd_stop, name="x1", force=True)
check("not even by hand with --force", "保留" in str(code) and m.up("x1"))
m.run(lambda a: tc.cmd_keep(a, False), name="x1")
code, out = m.run(tc.cmd_stop, name="x1", force=False)
check("after unkeep it can be stopped", code == 0 and not m.up("x1"))

# --- signs of use, each alone ---
def survives(change, minutes=45):
    m = Machine()
    m.full(FIVE, "x1", 8401)
    m.free = 2 * GB
    change(m)
    m.tick(minutes)
    return m.up("x1")


check("control: idle and low on memory is stopped", not survives(lambda m: None))
check("a running test keeps it", survives(lambda m: m.add(
    FIVE, "x1-test", "x1", 1, oneoff=True, cmd="python manage.py test", name=f"{FIVE}-x1-run-1", AutoRemove=True)))
check("another container on its network keeps it", survives(lambda m: (
    m.add("", "browser", "", name="walk"), m.box["walk"]["NetworkSettings"].update(Networks={f"{FIVE}_x1": {}}))))
check("somebody inside with docker exec keeps it", survives(lambda m: m.box[f"{FIVE}-x1-api"]["execs"].update(
    e1={"Running": True, "ProcessConfig": {"entrypoint": "bash", "arguments": []}})))
def health(m):
    m.box[f"{FIVE}-x1-pg"]["Config"]["Healthcheck"] = {"Test": ["CMD-SHELL", "pg_isready -U x"]}
    m.box[f"{FIVE}-x1-pg"]["execs"]["h"] = {"Running": True, "ProcessConfig": {"entrypoint": "/bin/sh", "arguments": ["-c", "pg_isready -U x"]}}
check("its own health check does not", not survives(health))
check("counters that cannot be read keep it", survives(lambda m: m.box[f"{FIVE}-x1-api"].update(unreadable=True)))
check("a container that a stop would delete keeps it", survives(lambda m: m.box[f"{FIVE}-x1-api"]["HostConfig"].update(AutoRemove=True)))
m = Machine()
m.full(FIVE, "x1", 8401)
m.free = 2 * GB
for _ in range(45):
    m.box[f"{FIVE}-x1-worker"]["cpu"] += 20
    m.tick(1)
check("a worker busy in the background keeps it", m.up("x1"))
m.now += 3600                                    # suspended laptop, or the timer was off
m.sweep()
check("a long gap without samples keeps it", m.up("x1"))
m = Machine()
m.full(FIVE, "x1", 8401)
m.free = 2 * GB
m.sweep()
m.sweep()
check("a copy never watched before is not judged by its age", m.up("x1"))

# --- memory of all test containers together, before any slice exists ---
m = Machine()
m.full(FIVE, "pt", 8300, gb=5)
m.full(FIVE, "x1", 8401, gb=4)
m.add("", "", "", 2.5, name="five-fe-run-1")
m.tick(40)
check("together over 11 GB: the idle copy goes although host and count are fine", not m.up("x1") and m.up("pt"))
m = Machine()
m.testdb("t")
m.testdb("u")
m.tick(40)
check("a second test database goes when idle", len(m.stopped()) == 2)
m = Machine()
for prefix, port in (("x1", 8401), ("x2", 8402), ("x3", 8403), ("x4", 8404)):
    m.full(FIVE, prefix, port)
m.tick(30)
m.now += 60
for b in m.box.values():
    b["cpu"] += 0.2
out = m.sweep(dry=True)
check("dry run names the copy and stops nothing", "会停" in out and not m.stopped())
check("one too many while one falls idle: nobody is bothered", not m.told)

# --- two full tests at once; the message fails first ---
m = Machine()
m.add(FIVE, "five-test", "tnet", 2, oneoff=True, cmd="python manage.py test --parallel 6", name=f"{FIVE}-five-t-full")
for i in range(3):
    m.add(BOARD, "sde-api", "network", 0.4, oneoff=True, cmd="python manage.py test Usage", name=f"{BOARD}-run-{i}")
m.told_ok = False
m.tick(3)
check("two full tests at once are pointed out, the parts of one run counted once",
      len(m.told) == 1 and "2 份全量测试" in m.told[0][1])
m.told_ok = True
m.tick(12)
check("a message that did not go out is tried again, later", len(m.told) == 2)

# --- the program cannot delete ---
for verb in ("rm", "kill", "volume", "system", "compose"):
    try:
        REAL_DOCKER(verb, "x")
        refused = False
    except ValueError:
        refused = True
    check(f"docker {verb} is refused", refused)

# --- full tests take turns with the kit's own lock ---
conf = json.loads((ROOT / "config/test-copies.json").read_text())
lock = Path(tmp.name) / "five/test.lock"
conf.update(full_test_lock=str(lock), project="^no-such-project$", test_containers="^no-such$", host_free_gb=0)
(Path(tmp.name) / "conf.json").write_text(json.dumps(conf))
lock.parent.mkdir()
env = dict(os.environ, TEST_COPIES_CONFIG=tmp.name + "/conf.json", TEST_COPIES_STATE=tmp.name + "/ft", PATH=tmp.name + ":" + os.environ["PATH"])
(Path(tmp.name) / "docker").write_text("#!/bin/sh\nexit 0\n")
(Path(tmp.name) / "docker").chmod(0o755)
log = Path(tmp.name) / "order"
kit = subprocess.Popen(["bash", "-c", f"exec 9>{lock}; flock 9; echo kit-on >> {log}; sleep 1; echo kit-off >> {log}"])
while not log.exists():
    time.sleep(.02)
r = subprocess.run([sys.executable, str(ROOT / "bin/test-copies"), "full-test", "--", "sh", "-c", f"echo mine $HELD >> {log}; exit 4"],
                   env=env, capture_output=True, text=True)
kit.wait()
check("full-test waits for the kit's lock, then runs, and returns the exit status",
      log.read_text().split("\n")[:3] == ["kit-on", "kit-off", "mine 1"] and r.returncode == 4 and "排队" in r.stdout)
sys.exit(1 if bad else 0)
