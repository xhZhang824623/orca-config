#!/usr/bin/python3
"""feishu-push reap + orca_activity: an overdue card is redrawn when its look changes and rings once when it
turns 'maybe stuck'; a running tool in a dead session stops counting as activity."""
import os, tempfile
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()   # before feishu-push loads: nothing touches real state
from pathlib import Path
BIN = Path(__file__).resolve().parents[2] / "bin"
import importlib.machinery, importlib.util, json, tempfile, time, sqlite3
from pathlib import Path
L=importlib.machinery.SourceFileLoader("fp",str(BIN/"feishu-push"))
sp=importlib.util.spec_from_loader("fp",L); fp=importlib.util.module_from_spec(sp); L.exec_module(fp)
root=Path(tempfile.mkdtemp()); fp.STATE_DIR=root/'tasks'; fp.STATE_DIR.mkdir()
calls=[]
fp.publish=lambda bot,t,now,path: calls.append(("publish",fp.late_look(t,now)[1])) or True
fp.ping=lambda bot,mid,text: calls.append(("ping",text[:30]))
fp.quiet_now=lambda n: False
fp.flush_held=lambda n: None
now=time.time()
p=fp.STATE_DIR/'assistant__t1.json'
def put(**kw):
    t=json.loads(p.read_text()) if p.exists() else {"title":"示例任务","state":"running","steps":[{"text":"x","state":"run"}],
       "message_id":"om_x","chat":"oc_x","started_ts":now-7200,"updated_ts":now-3600,"sent_ts":now-7200,"eta_ts":now-1800}
    t.update(kw); p.write_text(json.dumps(t))
def ok(name,cond): print("PASS" if cond else "FAIL", name, "" if cond else calls)
put(alive_ts=now-60, alive_what="跑命令"); calls.clear(); fp.reap()
ok("overdue but working → silent orange edit", calls==[("publish","超时 · 还在干活")])
calls.clear(); fp.reap(); ok("same look → nothing", calls==[])
put(alive_ts=now-3000); calls.clear(); fp.reap()
ok("bot then stops → red + one ring", [c[0] for c in calls]==["publish","ping"])
calls.clear(); fp.reap(); ok("no repeat ring", calls==[])
put(alive_ts=now-30, alive_what="跑命令"); calls.clear(); fp.reap(); 
put(alive_ts=now-4000); calls.clear(); fp.reap(); ok("stuck again later in same lateness → redraw, no second ring", [c[0] for c in calls]==["publish"])

# orca_activity stale running tool
db=root/'orca.db'; c=sqlite3.connect(db)
c.executescript("create table agent_session_records(session_id, record_json); create table journal_events(session_id, saved_at);"
                "create table journal_items(session_id, kind, lifecycle_state, payload_json, sequence);")
c.execute("insert into agent_session_records values('s1', ?)", (json.dumps({"launchDirectory":f"{Path.home()}/.orca/bots/assistant"}).replace(' ',''),))
c.execute("insert into journal_items values('s1','tool-call','running',?,1)", (json.dumps({"body":{"name":"Bash"}}),))
c.execute("insert into journal_items values('s1','turn','running','{}',0)")
c.commit(); fp.ORCA_DB=db
def ev(age): c.execute("delete from journal_events"); c.execute("insert into journal_events values('s1',?)",((now-age)*1000,)); c.commit()
ev(300); a=fp.orca_activity('assistant',now); ok("running tool, journal 5 min old → active now", a and a["ts"]>=now-61 and a["what"])
ev(4000); a=fp.orca_activity('assistant',now); ok("running tool, journal 67 min old → not invented", a and a["ts"]<=now-3999 and not a["what"])
