#!/usr/bin/python3
"""A real encrypted replica, two roles and a simulated clock. No network, no desktop."""
import json
import os
import runpy
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

base = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(base/"lib"))
from partnerlib import state, lease, standby

watch = runpy.run_path(str(base/"bin/partner-watch"))["Watch"]


def check(name, ok):
    assert ok, name
    print("PASS",name)


def refused(fn):
    try:
        fn()
    except (ValueError,state.Refused):
        return True
    return False


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    desk, laptop = root/"desk",root/"laptop"
    laptop.mkdir()
    desk.mkdir()
    key=root/"config"/"device.key"
    t = 1800000000
    os.environ.update(PARTNER_STATE=str(desk),PARTNER_FAKE=str(root/"fake"),PARTNER_NOW=str(t))
    registry=lease.FileRecord(root/"role.json")
    registry.path.write_text(json.dumps(dict(holder="workstation",number=1,at=t)))
    lease.local("workstation",1,True)
    w=watch(laptop,key)
    notes=[]
    def alert(s):
        notes.append(s)
        return True
    row=dict(key="order:test",world="study",at=t+3600,title="SYNTHETIC")
    for f in ["tick","tasks"]:
        path=desk/(f+".json")
        path.write_text("[]")
        os.utime(path,(t,t))
    with patch.object(standby.deadlines,"_read",return_value=([row],set())):
        def link(n):
            os.environ["PARTNER_NOW"]=str(t+n)
            standby.sync(lambda frame:w.accept(frame,t+n),registry)
        link(0)
        frame,index=standby.snapshot(t,{})
        check("deadline replicated and encrypted", b"SYNTHETIC" not in (laptop/"standby.enc").read_bytes()
              and w.status(t)["deadlines"]==1 and not key.stat().st_mode & 0o077)
        check("duplicate snapshot rejected",refused(lambda:w.accept(frame,t)))
        check("healthy workstation cannot be displaced",refused(lambda:w.switch("take",t,True)))
        w.tick(t+299,alert)
        check("no early alert",not notes)
        w.tick(t+300,alert)
        w.tick(t+301,alert)
        check("single alert at five minutes",len(notes)==1)
        check("takeover always needs owner consent",refused(lambda:w.switch("take",t+310,False)))
        w.switch("take",t+320,True)
        w.tick(t+320,alert)
        w.tick(t+345,alert)
        check("one notification at the latest eligible node",len(notes)==2 and len(w.s["sent"])==1)
        w.note("SYNTHETIC", "study", t+350)
        w=watch(laptop,key)
        check("encrypted queue survives restart",w.status(t+370)["queued"]==1)
        link(400)
        check("desk stops before transfer",registry.read()["holder"]=="laptop" and
              lease.local("workstation")["status"]=="reader" and (desk/"laptop.hold").exists())
        with state.Store("study") as s:
            check("matched local receipt reconciled",s.receipt(index[next(iter(w.s["sent"]))][1])["state"]=="done")
        with patch.object(lease,"config",return_value={"device":"workstation"}):
            check("send check fenced",not lease.sending_allowed())
        standby.record_items(dict(queue=w.s["queue"],sent={}),{})
        link(460)
        check("queue committed once before ack",len(standby.inbox())==1 and w.status(t+460)["queued"]==0)
        check("repeat link keeps original term",registry.read()["number"]==2)
        w.switch("return",t+500,True)
        link(520)
        link(580)
        check("explicit return and acknowledgement",registry.read()["holder"]=="workstation" and
              registry.read()["number"]==3 and not (desk/"laptop.hold").exists() and w.s["mode"]=="standby")
        check("expired snapshots not used",not w.status(t+90000)["valid"])
        bad=frame.copy()
        bad["time"]=t+600
        check("older coordination number rejected",refused(lambda:w.accept(bad,t+600)))
        check("no real delivery adapter", not (root/"fake").exists())
        check("old action never displaces a newer coordinator",refused(lambda:standby.reconcile(
            dict(mode="active",base=1,seq=5),{},registry)) and registry.read()["number"]==3)
