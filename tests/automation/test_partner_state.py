#!/usr/bin/python3
"""partner state: transactions, stale writes, once-only outside actions across crashes, and forgetting."""
import os, sys, tempfile
from pathlib import Path
os.environ.update(PARTNER_STATE=tempfile.mkdtemp(), PARTNER_NOW="2027-01-04 09:00", PARTNER_FAKE=tempfile.mktemp())
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from partnerlib import state as st
bad = []
def check(name, ok):
    print("PASS" if ok else "FAIL", name); bad.extend([] if ok else [name])
def refused(f, kind=st.Refused):
    try: f()
    except kind: return True
    return False
with st.Store("company", "t") as s:
    o = s.add("order", "修登录", "draft", goal="g"); o2 = s.update(o, status="ready", goal=None)
    check("rev, status and removed field", (o2["rev"], o2["status"], "goal" in o2) == (2, "ready", False))
    check("stale write refused", refused(lambda: s.update(o, status="x"), st.Stale))
try:
    with st.Store("company") as s:
        s.add("order", "半途", "draft"); raise ValueError
except ValueError: pass
with st.Store("company") as s:
    check("failed block saves nothing", len(s.find("order")) == 1)
    check("history keeps each version", [h["rev"] for h in s.history(o["id"])] == [1, 2])
with st.Store("study") as s:
    check("worlds don't share rows", not s.find())
check("unknown world refused", refused(lambda: st.Store("work")))
n = []
do = lambda: (n.append(1) or True, "om_1")
check("done once", st.once("company", "k", "card", do)[0] == "done" and st.once("company", "k", "card", do)[0] == "already" and len(n) == 1)
def crash(): raise KeyboardInterrupt
try: st.once("company", "k2", "card", crash)
except KeyboardInterrupt: pass
check("crash, no way to check: unknown, not repeated", st.once("company", "k2", "card", do)[0] == "unknown" and len(n) == 1)
check("crash, found on the other side: not repeated", st.once("company", "k2", "card", do, verify=lambda k: True)[0] == "already" and len(n) == 1)
try: st.once("company", "k3", "card", crash)
except KeyboardInterrupt: pass
check("crash, proven not sent: sent now", st.once("company", "k3", "card", do, verify=lambda k: False)[0] == "done" and len(n) == 2)
check("a failure can be tried again", st.once("company", "k4", "c", lambda: (False, "x"))[0] == "failed" and st.once("company", "k4", "c", do)[0] == "done")
with st.Store("company") as s:
    x = s.add("archive", "秘密标题", "open", body="秘密内容"); s.forget(x["id"])
    dump = "\n".join(str(tuple(r)) for t in ("objects", "events") for r in s.db.execute(f"select * from {t}"))
    check("forgotten content is nowhere", "秘密" not in dump and "forget" in dump)
del os.environ["PARTNER_FAKE"]
check("a walkthrough can never touch the real world", refused(lambda: st.fake("card"), RuntimeError))
sys.exit(bool(bad))
