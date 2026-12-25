#!/usr/bin/python3
"""model-policy: a quota-refused bot turn is resumed once, by one message, reported only when it worked, and
never lost or repeated across crashes; nothing rings at night. Orca, Feishu and the bots are stubbed."""
import os, sqlite3, tempfile
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()   # before feishu-push loads: nothing touches real state
from pathlib import Path
BIN = Path(__file__).resolve().parents[2] / "bin"
import importlib.machinery, importlib.util, json, time, sys
L=importlib.machinery.SourceFileLoader("mp",str(BIN/"model-policy"))
sp=importlib.util.spec_from_loader("mp",L); mp=importlib.util.module_from_spec(sp); L.exec_module(mp)
now=time.time(); iso=lambda t: time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(t))
def setup(sender="someone (your owner)", msg="把测线页改成手机优先", tier="opus"):
    root=Path(tempfile.mkdtemp()); mp.CLAUDE_LOGS=root; mp.STATE=root/'state.json'
    mp.AGY_CACHE=root/'agy.json'; mp.READINGS=root/'readings.json'   # never the real readings
    mp.fp_mod().EVENTS=root/'events.jsonl'
    mp.oa_mod().DB=root/'orca.db'
    with sqlite3.connect(mp.oa_mod().DB) as db:
        db.execute('create table agent_session_command_receipts(operation_id text, method text, status text)')
        db.execute('create table agent_session_records(session_id text, record_json text)')
        db.executemany('insert into agent_session_records values (?,?)',
                       [(f'home-{n}', '{"lease":{"runtimeFence":7}}') for n in ("telesurgery","digitalsurgery","assistant")])
    fleet[:] = [bot("TeleSurgery", "telesurgery", tier)]
    d=root/'-home-nealzhang--orca-bots-telesurgery'; d.mkdir()
    lines=[{"type":"user","timestamp":iso(now-60),"message":{"content":f"[Orca: Feishu / Lark · direct message · from {sender}]\nx\n[Orca: their message]\n<<<\n{msg}\n>>>"}},
           {"type":"assistant","timestamp":iso(now-30),"message":{"model":"<synthetic>","content":[{"type":"text","text":"You've hit your limit · resets 9am (Asia/Shanghai)"}]}}]
    (d/'s1.jsonl').write_text("\n".join(json.dumps(x,ensure_ascii=False) for x in lines)+"\n")
    mp.STATE.write_text(json.dumps({"tier":tier,"scanned":now-120,"until":now+86400}))
calls=[]; SEND_OK=[True]; MOVE_FAIL=[False]
fleet=[]
def bot(name, folder, tier):
    agent, launch=mp.LAUNCH[tier]
    return {"id":folder,"name":name,"folder":folder,"agent":agent,"launch":launch,"chatSessionId":f"home-{folder}"}
mp.bots=lambda: [dict(b) for b in fleet]
def update(method, params):
    assert method=="bots.update"
    b=next(b for b in fleet if b["id"]==params["botId"])
    calls.append(("move",b["name"]))
    if MOVE_FAIL[0]==True or MOVE_FAIL[0]==b["name"]:
        raise RuntimeError("stub failure")
    if MOVE_FAIL[0]!="unchanged":
        b.update(params["updates"])
mp.orca_rpc=update
mp.WORKER_HITS=Path(tempfile.mkdtemp())/"hits.json"; mp.EARLY=mp.WORKER_HITS.parent/"early"   # never the real ones
mp.OUTAGE=mp.WORKER_HITS.parent/"outage.json"; mp.RUNS=mp.WORKER_HITS.parent/"no-runs"
real_queue_early=mp.queue_early; EARLY_ASKED=[]
mp.queue_early=lambda kinds,n: EARLY_ASKED.append(sorted(kinds)) or 0
mp.fp_mod().quiet_now=lambda n, *_: False
mp.push=lambda args:calls.append(("push",args[args.index("--title")+1])) or True
real_agy_usage=mp.agy_usage
mp.agy_usage=lambda:{"week":(60, None)}
real_quota=mp.quota; real_claude_live=mp.claude_live
mp.quota=lambda k,n: None
mp.claude_live=lambda refresh=False: None   # Orca's own usage sample: stubbed, asked for only in the tests below
class R: pass
def sent(cmd):
    """The stub sits at the process boundary: this is the exact call the real Orca accepted on 2026-12-21.
    (An older stub took any command, so a route Orca always refused from a service looked fine for three days.)"""
    assert cmd[0].endswith("/bin/orca-rpc") and cmd[1]=="agentSession.send" and len(cmd)==3, cmd
    p=json.loads(cmd[2]); env=p["envelope"]
    assert set(env)=={"sessionId","clientOperationId","expectedRuntimeFence","payloadFingerprint"} and env["expectedRuntimeFence"]==7
    assert __import__("re").fullmatch(r"\d{13}-[0-9a-f]{32}", env["clientOperationId"]) and len(env["payloadFingerprint"])==64
    text=p["body"]["blocks"][0]["text"]
    assert p["body"]["role"]=="user" and text.startswith("【伙伴服务】")
    return env["clientOperationId"], text, env["sessionId"]
def run(cmd,**k):
    calls.append(("send",*sent(cmd)))
    r=R(); r.returncode=0; r.stderr=""
    r.stdout=json.dumps({"ok":True,"result":{"ok":True} if SEND_OK[0] else {"ok":False,"refusal":{"code":"boom"}}}); return r
real_run=mp.subprocess.run
mp.subprocess.run=run

sys.argv=["model-policy","apply"]
def go(): calls.clear(); rc=mp.main(); return rc, list(calls)
failures=[]
def check(name, ok, info=""):
    print("PASS" if ok else "FAIL", name, "" if ok else info)
    if not ok:
        failures.append(name)

def events():
    return [json.loads(line) for line in mp.fp_mod().EVENTS.read_text().splitlines()]

setup(); rc,c=go()
sends=[x for x in c if x[0]=="send"]
check("claude refusal → move to agy, ONE wake with handover+resume", len(sends)==1 and "【模型切换】" in sends[0][2] and "额度打断后自动接着做" in sends[0][2], c)
check("Neal gets 不用重发 card", ("push","额度打断，正在接手") in c, c)
rc,c=go(); check("second run: nothing repeated", not [x for x in c if x[0]=="send"], c)

setup(); SEND_OK[0]=False; rc,c=go()
check("wake fails → no 已续上 card", ("push","额度打断，正在接手") not in c, c)
st=json.loads(mp.STATE.read_text()); check("failed resume kept for retry", len(st["retry"])==1, st)
SEND_OK[0]=True; rc,c=go()
check("retry next run succeeds and tells Neal", ("push","额度打断，正在接手") in c, c)
rc,c=go(); check("then done", not [x for x in c if x[0]=="send"], c)

setup(); MOVE_FAIL[0]=True; rc,c=go()
check("model change failed → no resume on refused model", not [x for x in c if x[0]=="send" and "额度打断" in x[2]], c)
st=json.loads(mp.STATE.read_text()); check("kept for retry", len(st["retry"])==1, st)
check("failed switch recorded as failure only", [e["kind"] for e in events()]==["switch-failed"])
rc,c=go()
check("no readings: failed move retried before waking", ("move","TeleSurgery") in c and not any(x[0]=="send" for x in c))
MOVE_FAIL[0]=False
rc,c=go()
check("move recovered: one resume on actual tier", mp.tier_of(fleet[0])=="agy" and sum(x[0]=="send" and mp.NAMES["agy"] in x[2] for x in c)==1)

setup(); MOVE_FAIL[0]="unchanged"; rc,c=go()
check("successful RPC with stale tier does not wake or report a switch",
      not any(x[0]=="send" for x in c) and not any(e["kind"]=="switch" for e in events()))
setup(); MOVE_FAIL[0]="Assistant"; fleet.append(bot("Assistant","assistant","opus"))
rc,c=go()
check("partial switch: report the successful bot's actual model",
      any(x[0]=="send" and "现在已换到 "+mp.NAMES["agy"] in x[2] for x in c)
      and {e["kind"] for e in events()}=={"switch","switch-failed","resume"})
MOVE_FAIL[0]=False
rc,c=go()
check("partial switch: only the outstanding bot moves next", ("move","Assistant") in c and ("move","TeleSurgery") not in c)

setup(); fleet[0]["name"]="Juan-Assistant"
rc,c=go()
check("other tenant: switch and internal resume only, no quoted DM",
      mp.tier_of(fleet[0])=="agy" and any(x[0]=="send" for x in c)
      and any(e["kind"]=="resume" for e in events()) and ("push","额度打断，正在接手") not in c)

setup(sender="someone else"); rc,c=go()
s=[x for x in c if x[0]=="send"]
check("non-owner message not presented as Neal's", s and "Neal 的这条消息" not in s[0][2] and ("push","额度打断，正在接手") not in c, c)

long="开头"+"啊"*400+"，但是不要发给任何人"
setup(msg=long); rc,c=go()
s=[x for x in c if x[0]=="send"]
check("long message keeps its tail restriction", s and "不要发给任何人" in s[0][2], s)

# fable refusal on fable tier → opus, same agent: resume only, no handover
root=None
setup(tier="fable")
p=list(mp.CLAUDE_LOGS.glob('*/*.jsonl'))[0]; p.write_text(p.read_text().replace("hit your limit","hit your Fable limit"))
rc,c=go(); s=[x for x in c if x[0]=="send"]
check("fable→opus: one resume, no handover text", len(s)==1 and "【模型切换】" not in s[0][2], c)
# night: no cards, events logged
mp.fp_mod().quiet_now=lambda n, *_: True
setup(); rc,c=go()
check("night: resume still wakes bot", any(x[0]=="send" for x in c), c)
check("night: no push at all (no switch card, no 已续上 card)", not [x for x in c if x[0]=="push"], c)
evs=[__import__('json').loads(l)["kind"] for l in mp.fp_mod().EVENTS.read_text().splitlines()]
check("night: events logged (resume + switch)", "resume" in evs and "switch" in evs, evs)
# Kill the sender on both sides of the durable Orca write, before model-policy gets its return code.
mp.fp_mod().quiet_now=lambda n, *_: False
def crash(cmd, **kwargs):
    if accepted:
        with sqlite3.connect(mp.oa_mod().DB) as db:
            db.execute("insert into agent_session_command_receipts values (?,?,?)", (sent(cmd)[0],"agentSession.send","accepted"))
    raise KeyboardInterrupt("crash")
for accepted in (True,False):
    setup()
    mp.subprocess.run=crash
    try: go()
    except KeyboardInterrupt: pass
    st=json.loads(mp.STATE.read_text())
    check("crash: refusal kept as pending", len(st["retry"])==1 and st["retry"][0].get("pending"), st)
    st["retry"][0]["pending"]-=180
    mp.STATE.write_text(json.dumps(st))
    mp.subprocess.run=run
    mp.fp_mod().orca_activity=lambda k,n: None if accepted else {"ts": n-60, "what":"忙", "helpers":0, "idle":False}
    if not accepted:
        dbpath=mp.oa_mod().DB
        mp.oa_mod().DB=dbpath.with_name("unreadable.db")
        rc,c=go(); st=json.loads(mp.STATE.read_text())
        check("no mail evidence: unrelated activity cannot confirm delivery",
              st["retry"] and not st["resumed"] and not any(x[0]=="send" for x in c))
        mp.oa_mod().DB=dbpath
        with sqlite3.connect(dbpath) as db:
            db.execute("insert into agent_session_command_receipts values ('别的消息','agentSession.send','accepted')")
    rc,c=go()
    check("crash after acceptance: no repeat" if accepted else "crash before acceptance: exactly one retry",
          sum(x[0]=="send" for x in c)==int(not accepted), c)
    st=json.loads(mp.STATE.read_text())
    check("then marked resumed", not st["retry"] and st["resumed"], st)
# Daytime crash after Orca acceptance but before the Feishu notice.
setup()
real_push=mp.push
def crash_push(args):
    if "额度打断，正在接手" in args:
        raise RuntimeError("crash in notice")
    return True
mp.push=crash_push
try: go()
except RuntimeError: pass
mp.push=real_push
rc,c=go()
check("notice crash never repeats an accepted wake", not any(x[0]=="send" for x in c))

setup()
def timeout(cmd, **kwargs):
    raise mp.subprocess.TimeoutExpired(cmd, 60)
mp.subprocess.run=timeout
rc,c=go()
mp.subprocess.run=run
st=json.loads(mp.STATE.read_text())
check("timeout keeps wake pending without a success card", st["retry"][0].get("pending")
      and ("push","额度打断，正在接手") not in c)
rc,c=go()
check("recent pending wake gets a grace period", not any(x[0]=="send" for x in c))

# 3 bots refused together, crash on second wake
setup()
root=mp.CLAUDE_LOGS
for folder in ("digitalsurgery","assistant"):
    d=root/f'-home-nealzhang--orca-bots-{folder}'; d.mkdir()
    (d/f'{folder}.jsonl').write_text((root/'-home-nealzhang--orca-bots-telesurgery'/'s1.jsonl').read_text())
fleet.extend([bot("DigitalSurgery","digitalsurgery","opus"),bot("Assistant","assistant","opus")])
n=[0]
def run2(cmd,**k):
    n[0]+=1
    if n[0]==2: raise KeyboardInterrupt("crash")
    return run(cmd,**k)
mp.subprocess.run=run2
mp.fp_mod().orca_activity=lambda k,n: None
try: go()
except KeyboardInterrupt: pass
st=json.loads(mp.STATE.read_text())
check("#8 crash mid-queue: the other refusals are still queued", len(st["retry"])==2 and len(st["resumed"])==1, st)
st["retry"][0]["pending"]-=180
mp.STATE.write_text(json.dumps(st))
mp.subprocess.run=run
rc,c=go(); check("#8 next run resumes the two left", len([x for x in c if x[0]=="send"])==2, c)

# a bot moved with no refused turn still gets its hand-over (never arrived from 12-18 to 12-21)
setup(); mp.STATE.write_text(json.dumps({"tier":"opus","scanned":now,"until":now+86400}))
mp.quota=lambda k,n: {"pct":96,"projected":97,"at":n,"reset":n+86400} if k=="weekly" else None
rc,c=go(); s=[x for x in c if x[0]=="send"]
check("switch alone: one hand-over to the Home chat", len(s)==1 and "【模型切换】" in s[0][2] and s[0][3]=="home-telesurgery", c)
mp.quota=lambda k,n: None

# a chat that restarts between reading the fence and sending is tried once more, with the same message id
oa=mp.oa_mod(); ops=[]
def stale(cmd,**k):
    ops.append(sent(cmd)[0]); r=R(); r.returncode=0; r.stderr=""
    r.stdout=json.dumps({"ok":True,"result":{"ok":len(ops)>1,"refusal":{"code":"stale-fence"}}}); return r
mp.subprocess.run=stale
check("stale fence: one retry, same id", oa.say("home-telesurgery","【伙伴服务】x") is True and len(ops)==2 and ops[0]==ops[1])
def down(cmd,**k):
    r=R(); r.returncode=1; r.stderr="orca-rpc: Orca is not running"; r.stdout=""; return r
mp.subprocess.run=down
check("Orca down: refused, not lost silently", oa.say("home-telesurgery","x") is False)
mp.subprocess.run=run


# ---- 事项 87 (2026-12-23): a quota that comes back before its reset time ends the lock; an older reading never does
from unittest.mock import patch
import contextlib, io
T=lambda s: time.mktime(time.strptime("2026-"+s, "%Y-%m-%d %H:%M:%S"))
RESET=T("12-24 09:00:00")
EIGHT=[("TeleSurgery","telesurgery"),("DigitalSurgery","digitalsurgery"),("Assistant","assistant"),
       ("CUHK-Assistant","cuhk-assistant"),("MedAir-Assistant","medair-assistant"),("Mail-Assistant","mail-assistant"),
       ("Juan-Assistant","juan-assistant"),("Social-Assistant","social-assistant")]
LIVE=[]                                  # (refresh,) for every time the policy asked Orca for its own sample
def world(state, tier, weekly, fable):
    """Eight bots on `tier`, a saved state and the readings file, all in a fresh folder."""
    root=Path(tempfile.mkdtemp()); mp.CLAUDE_LOGS=root/'logs'; mp.STATE=root/'state.json'
    mp.AGY_CACHE=root/'agy.json'; mp.READINGS=root/'readings.json'
    mp.fp_mod().EVENTS=root/'events.jsonl'; mp.oa_mod().DB=root/'orca.db'
    with sqlite3.connect(mp.oa_mod().DB) as db:
        db.execute('create table agent_session_command_receipts(operation_id text, method text, status text)')
        db.execute('create table agent_session_records(session_id text, record_json text)')
        db.executemany('insert into agent_session_records values (?,?)',
                       [(f'home-{folder}', '{"lease":{"runtimeFence":7}}') for _, folder in EIGHT])
    fleet[:]=[bot(name, folder, tier) for name, folder in EIGHT]
    mp.STATE.write_text(json.dumps(state)); readings(weekly, fable)
    mp.quota=real_quota; mp.agy_usage=lambda:{"week":(60, None)}; mp.subprocess.run=run
    mp.fp_mod().quiet_now=lambda n, *_: False; MOVE_FAIL[0]=False; SEND_OK[0]=True; LIVE.clear()
    mp.claude_live=lambda refresh=False: LIVE.append(refresh)
def readings(weekly, fable):
    """What Orca has written: [time, percent used, reset time] points, only when the value changed."""
    mp.READINGS.write_text(json.dumps({"version":1,"series":{
        "local|claude|default|weekly":{"windowMinutes":10080,"points":weekly},
        "local|claude|default|fableWeekly":{"windowMinutes":10080,"points":fable}}}))
def refuse(folder, when, what="weekly limit"):
    d=mp.CLAUDE_LOGS/f'-home-nealzhang--orca-bots-{folder}'; d.mkdir(parents=True, exist_ok=True)
    lines=[{"type":"user","timestamp":iso(when-30),"message":{"content":"[Orca: Feishu / Lark · direct message · from someone (your owner)]\nx\n[Orca: their message]\n<<<\n继续\n>>>"}},
           {"type":"assistant","timestamp":iso(when),"message":{"model":"<synthetic>","content":[{"type":"text","text":f"You've hit your {what} · resets Dec 24, 9am (Asia/Singapore)"}]}}]
    with (d/f's-{int(when)}.jsonl').open("a") as f:
        f.write("\n".join(json.dumps(x,ensure_ascii=False) for x in lines)+"\n")
    os.utime(d/f's-{int(when)}.jsonl', (when, when))
def at(when, *args):
    """One timer run at `when`: (return code, calls, saved state)."""
    calls.clear(); LIVE.clear()
    with patch.object(time,"time",return_value=T(when) if isinstance(when,str) else when), \
            patch.object(sys,"argv",["model-policy","apply",*args]):
        rc=mp.main()
    return rc, list(calls), json.loads(mp.STATE.read_text())
def tiers(): return sorted({mp.tier_of(b) for b in fleet})
def moves(c): return sorted(x[1] for x in c if x[0]=="move")

# ① the day itself. The state is the one the old policy left behind: no locks, one `until`.
OLD={"tier":"agy","why":"Claude 周额度 100%，AGY 额度也不够","until":RESET,"scanned":T("12-23 10:51:00"),
     "at":T("12-23 10:51:00"),"model":mp.OPUS,"retry":[],
     "resumed":{f"s-old:{T('12-22 10:44:57')}":T("12-22 10:45:30"), f"s-fable:{T('12-17 19:18:06')}":T("12-17 19:19:00")}}
W=[[T("12-21 15:39:55"),96,RESET],[T("12-22 09:50:29"),100,RESET]]
F=[[T("12-17 18:58:26"),91,RESET],[T("12-17 20:39:01"),100,RESET]]
world(OLD, "agy", W, F)
rc,c,st=at("12-23 10:52:00")
check("①a 12-23 10:52, no new reading: stays on AGY", tiers()==["agy"] and not moves(c) and st["tier"]=="agy", (c, st))
check("①a the old state becomes two locks dated at the 12-22 10:44:57 refusal",
      st["locks"]=={"claude":{"at":T("12-22 10:44:57"),"until":RESET},"fable":{"at":T("12-22 10:44:57"),"until":RESET}}, st)
readings(W+[[T("12-23 10:53:16"),0,RESET]], F+[[T("12-23 10:53:16"),0,RESET]])
rc,c,st=at("12-23 10:59:00")
check("①b 10:53 readings 0% / 0%, reset still 12-24 09:00: all eight back on Fable at once",
      rc==0 and tiers()==["fable"] and moves(c)==sorted(n for n,_ in EIGHT) and st["tier"]=="fable"
      and st["locks"]=={} and st["until"] is None, (c, st))
check("①b Neal is told, every bot gets its hand-over", ("push","助手默认模型已切换") in c
      and sum(x[0]=="send" and "【模型切换】" in x[2] and mp.NAMES["fable"] in x[2] for x in c)==8, c)
check("①b reason on record", st["why"]=="Claude 周额度回到 0%" and set(st["early"])=={"claude","fable"}, st)
rc,c,st=at("12-23 11:01:00")
check("①b next run: nothing more", not moves(c) and not [x for x in c if x[0] in ("send","push")], c)
# ①c what the upgrade meets on the real machine: old state, the 0% readings already in the file
world(OLD, "agy", W+[[T("12-23 10:53:16"),0,RESET]], F+[[T("12-23 10:53:16"),0,RESET]])
out=io.StringIO()
with contextlib.redirect_stdout(out), patch.object(time,"time",return_value=T("12-23 11:24:00")), patch.object(sys,"argv",["model-policy","status"]):
    mp.main()
check("①c status shows the lock and what the next run does", "lock claude: since 12-22 10:44, until 12-24 09:00" in out.getvalue()
      and "next apply: agy -> fable (Claude 周额度回到 0%)" in out.getvalue(), out.getvalue())
before=mp.STATE.read_text()
with contextlib.redirect_stdout(out):
    rc,c,st=at("12-23 11:24:00","--dry-run")
check("①c dry run: says so, changes nothing", out.getvalue().count("[dry-run]")>=8 and not moves(c)
      and not [x for x in c if x[0]=="send"] and mp.STATE.read_text()==before and tiers()==["agy"] and True not in LIVE, (c, LIVE))
rc,c,st=at("12-23 11:24:00")
check("①c first run of the new policy at 11:24: straight back to Fable", tiers()==["fable"] and st["tier"]=="fable" and len(moves(c))==8, (c, st))

# ② a reading from before the refusal never ends the lock
NEW={"tier":"fable","scanned":T("12-23 10:04:00"),"at":T("12-23 10:04:00"),"until":None,"locks":{},"retry":[],"resumed":{}}
W=[[T("12-23 10:00:00"),20,RESET]]; F=[[T("12-23 10:00:00"),15,RESET]]
world(NEW, "fable", W, F)
refuse("telesurgery", T("12-23 10:05:00"), "limit")
rc,c,st=at("12-23 10:06:00")
check("② 10:00 reading 20%, 10:05 refusal: down to AGY, lock dated 10:05", tiers()==["agy"] and len(moves(c))==8
      and st["locks"]["claude"]=={"at":T("12-23 10:05:00"),"until":RESET}, st)
check("② the refused turn is continued on AGY", sum(x[0]=="send" and "额度打断后自动接着做" in x[2] and x[3]=="home-telesurgery" for x in c)==1, c)
for when in ("12-23 10:08:00","12-23 10:16:00","12-23 11:30:00","12-23 15:59:00"):
    rc,c,st=at(when)
    check(f"② {when[6:11]}: newest reading is still the 10:00 one, stays on AGY", tiers()==["agy"] and not moves(c) and st["tier"]=="agy", (c, st))
readings(W+[[T("12-23 10:04:40"),21,RESET]], F)     # taken before the refusal, written after it (Orca writes up to 5 min late)
rc,c,st=at("12-23 10:30:00")
check("② a reading taken at 10:04:40 and written after the refusal: stays on AGY", tiers()==["agy"] and not moves(c), c)
readings(W+[[T("12-23 10:05:00"),21,RESET]], F)     # the same second as the refusal
rc,c,st=at("12-23 10:30:00")
check("② a reading of the same second as the refusal: stays on AGY", tiers()==["agy"] and not moves(c), c)
readings(W+[[T("12-23 10:14:59"),21,RESET]], F)     # inside the 10 minutes after the refusal
rc,c,st=at("12-23 13:00:00")
check("② a reading 9:59 after the refusal, however long ago: stays on AGY", tiers()==["agy"] and not moves(c), c)
readings([[T("12-23 10:20:00"),91,RESET]], F)       # late enough, not low enough
rc,c,st=at("12-23 10:30:00")
check("② a later reading at 91%: stays on AGY, lock still dated 10:05", tiers()==["agy"] and not moves(c)
      and st["locks"]["claude"]["at"]==T("12-23 10:05:00"), (c, st))
readings(W+[[T("12-23 10:20:00"),22,RESET]], F)
rc,c,st=at("12-23 10:30:00")
check("② only a low reading from after the refusal ends it", tiers()==["fable"] and st["locks"]=={} and st["early"]=={"claude":RESET}, st)
# ④ (after ②) refused again: down as usual, continued, and this time the unchanged kind of reading is not believed
refuse("assistant", T("12-23 11:00:00"))
rc,c,st=at("12-23 11:01:00")
check("④ refused again after the early return: down to AGY again", tiers()==["agy"] and len(moves(c))==8 and st["tier"]=="agy"
      and st["locks"]["claude"]=={"at":T("12-23 11:00:00"),"until":RESET,"floor":22}, st)
check("④ Neal is told and the refused bot is continued", ("push","助手默认模型已切换") in c and ("push","额度打断，正在接手") in c
      and sum(x[0]=="send" and "额度打断后自动接着做" in x[2] and x[3]=="home-assistant" for x in c)==1, c)
readings(W+[[T("12-23 10:20:00"),22,RESET],[T("12-23 11:40:00"),23,RESET]], F)
rc,c,st=at("12-23 11:45:00")
check("④ no ping-pong: a reading that again does not show the limit keeps AGY", tiers()==["agy"] and not moves(c), c)
readings(W+[[T("12-23 10:20:00"),22,RESET],[T("12-23 11:40:00"),23,RESET],[T("12-23 12:30:00"),0,RESET]], F)
rc,c,st=at("12-23 12:35:00")
check("④ a real drop (23% → 0%) ends that lock too", tiers()==["fable"] and st["locks"]=={}, st)
# ④ on the day itself: back on Fable since 10:59, then the limit again
world(OLD, "agy", [[T("12-22 09:50:29"),100,RESET],[T("12-23 10:53:16"),0,RESET]], [[T("12-17 20:39:01"),100,RESET],[T("12-23 10:53:16"),0,RESET]])
at("12-23 10:59:00")
refuse("digitalsurgery", T("12-23 14:00:00"))
mp.agy_usage=lambda:{"week":(2, None)}
rc,c,st=at("12-23 14:01:00")
check("④ refused after the early return, AGY low too: Codex", tiers()==["codex"] and st["tier"]=="codex"
      and st["why"].endswith("AGY 额度也不够") and st["until"]==RESET, st)
mp.agy_usage=lambda:{"week":(60, None)}
rc,c,st=at("12-23 14:03:00")
check("④ AGY has quota again: AGY, still locked", tiers()==["agy"] and "claude" in st["locks"], st)
rc,c,st=at(RESET+60)
check("④ at the reset time every lock ends, with or without readings", tiers()==["fable"] and st["locks"]=={} and st["early"]=={}, st)
world(OLD, "agy", [[T("12-22 09:50:29"),100,RESET],[T("12-23 10:53:16"),0,RESET]], [[T("12-17 20:39:01"),100,RESET],[T("12-23 10:53:16"),0,RESET]])
at("12-23 10:59:00")
readings([[T("12-23 10:53:16"),0,RESET],[T("12-23 16:00:00"),96,RESET]], [[T("12-23 10:53:16"),0,RESET],[T("12-23 16:00:00"),40,RESET]])
rc,c,st=at("12-23 16:02:00")
check("④ 96% reading after the early return: down again, dated at that reading", tiers()==["agy"]
      and st["locks"]=={"claude":{"at":T("12-23 16:00:00"),"until":RESET}}, st)

# ③ Claude is back, Fable is not: Opus
LOCKED={"tier":"agy","why":"Claude 额度用完（12-22 10:44 被拒）","until":RESET,"scanned":T("12-23 10:51:00"),"at":T("12-23 10:51:00"),
        "retry":[],"resumed":{},"locks":{"claude":{"at":T("12-22 10:44:57"),"until":RESET}}}
world(LOCKED, "agy", [[T("12-22 09:50:29"),100,RESET],[T("12-23 10:53:16"),10,RESET]],
      [[T("12-17 20:39:01"),100,RESET],[T("12-23 10:53:16"),98,RESET]])
rc,c,st=at("12-23 10:59:00")
check("③ Claude weekly 10%, new Fable reading 98%: Opus, not Fable", tiers()==["opus"] and len(moves(c))==8 and st["tier"]=="opus"
      and st["locks"]=={"fable":{"at":T("12-23 10:53:16"),"until":RESET}} and st["until"]==RESET, st)
check("③ the reason names both", st["why"]=="Claude 周额度回到 10%，Fable 周额度 98%", st["why"])
readings([[T("12-23 10:53:16"),10,RESET]], [[T("12-23 10:53:16"),98,RESET],[T("12-23 12:00:00"),5,RESET]])
rc,c,st=at("12-23 12:02:00")
check("③ then Fable comes back as well: Fable", tiers()==["fable"] and st["locks"]=={} and st["why"]=="Fable 周额度回到 5%", st)
# ③ the Fable lock is newer than the last Fable reading: a refusal on Fable at 10:57, Fable readings low
LOCKED2=dict(LOCKED, locks={"claude":{"at":T("12-22 10:44:57"),"until":RESET},"fable":{"at":T("12-23 10:57:00"),"until":RESET}})
world(LOCKED2, "agy", [[T("12-22 09:50:29"),100,RESET],[T("12-23 10:53:16"),10,RESET]], [[T("12-23 10:53:16"),30,RESET]])
rc,c,st=at("12-23 10:59:00")
check("③ Fable lock newer than its reading: Opus", tiers()==["opus"] and set(st["locks"])=={"fable"}
      and st["why"]=="Claude 周额度回到 10%，Fable 额度还没恢复", st)
# ③ old state, Fable's last reading is the 100% of 12-17 and nothing newer
world(OLD, "agy", [[T("12-22 09:50:29"),100,RESET],[T("12-23 10:53:16"),10,RESET]], [[T("12-17 20:39:01"),100,RESET]])
rc,c,st=at("12-23 10:59:00")
check("③ old state, no new Fable reading: Opus", tiers()==["opus"] and set(st["locks"])=={"fable"}, st)

# readings that Orca cannot write: it stores a value only when it changes, so 0% that stays 0% looks stale after 6 hours
world(OLD, "agy", [[T("12-22 09:50:29"),100,RESET],[T("12-23 10:53:16"),0,RESET]], [[T("12-17 20:39:01"),100,RESET],[T("12-23 10:53:16"),0,RESET]])
rc,c,st=at("12-23 18:00:00")
check("7-hour-old 0% and Orca silent: not believed", tiers()==["agy"] and LIVE==[False,True] and st["refreshed"]==T("12-23 18:00:00"), (LIVE, st))
rc,c,st=at("12-23 18:02:00")
check("Orca is asked to read again at most every 30 minutes", LIVE==[False], LIVE)
mp.claude_live=lambda refresh=False: LIVE.append(refresh) or {"at":T("12-23 18:03:00"),"weekly":(40,RESET),"fableWeekly":(0,RESET)}
rc,c,st=at("12-23 18:04:00")
check("Orca's own sample differs from the file (40%): wait for the file", tiers()==["agy"] and LIVE==[False], LIVE)
mp.claude_live=lambda refresh=False: LIVE.append(refresh) or {"at":T("12-23 18:05:00"),"weekly":(0,RESET),"fableWeekly":(0,RESET)}
rc,c,st=at("12-23 18:06:00")
check("Orca's own sample from 18:05 still says 0%: the 10:53 reading counts, back to Fable", tiers()==["fable"] and LIVE==[False], (LIVE, st))
rc,c,st=at("12-23 18:08:00")
check("not locked: Orca is not asked at all", LIVE==[], LIVE)
world(NEW, "fable", W, F); refuse("telesurgery", T("12-23 10:05:00"), "limit"); at("12-23 10:06:00")
mp.claude_live=lambda refresh=False: LIVE.append(refresh) or {"at":T("12-23 17:00:00"),"weekly":(20,RESET),"fableWeekly":(15,RESET)}
rc,c,st=at("12-23 17:01:00")
check("Orca's sample only vouches for a reading; one from before the refusal stays too old", tiers()==["agy"] and not moves(c), c)
def reply(claude): return lambda method, params=None, timeout=60: RPC.append((method, params)) or {"rateLimits":{"claude":claude}}
RPC=[]; live_fn=real_claude_live
src=(BIN/"model-policy").read_text()
check("the only usage call is accounts.list (a read); the policy never spends a reset grant", src.count('orca_rpc("accounts.list"')==1
      and "useClaudeResetGrant" not in src)
mp.orca_rpc=reply({"status":"ok","updatedAt":1797996500309,"weekly":{"usedPercent":0,"resetsAt":1798074000000},"fableWeekly":{"usedPercent":3,"resetsAt":None},"session":None})
check("Orca's reply is read as {at, weekly, fableWeekly}", live_fn()=={"at":1797996500.309,"weekly":(0,1798074000.0),"fableWeekly":(3,None)}
      and RPC==[("accounts.list",{"refreshUsage":False})], RPC)
RPC.clear(); live_fn(refresh=True)
check("a refresh asks for Claude only", RPC==[("accounts.list",{"refreshProvider":"claude"})], RPC)
mp.orca_rpc=reply({"status":"error","updatedAt":1797996500309,"weekly":None,"error":"Claude usage is rate limited right now."})
check("Orca could not read the usage: no sample", live_fn(refresh=True) is None)
def broken(*a, **k): raise RuntimeError("orca-rpc: Orca is not running")
mp.orca_rpc=broken
check("Orca down: no sample, no error", live_fn() is None and live_fn(refresh=True) is None)
mp.orca_rpc=update; mp.quota=lambda k,n: None; mp.claude_live=lambda refresh=False: None

# agy is found without PATH (the unit's PATH has no ~/.local/bin); no reading falls back to a recent cached one
check("agy CLI resolved by full path", mp.AGY_BIN.startswith("/"), mp.AGY_BIN)
import json as _j, time as _t, tempfile as _tf
mp.AGY_CACHE = Path(_tf.mkdtemp()) / "agy.json"
mp.AGY_CACHE.write_text(_j.dumps({"at": _t.time() - 3600, "usage": {"week": [1.0, None]}}))
mp.AGY_BIN = "/nonexistent/agy"; mp.subprocess.run=real_run
mp.agy_usage=real_agy_usage
check("CLI fails → 1-hour-old reading still says give it to Codex", mp.pick_agy()[0] == "codex", mp.pick_agy())

# 2026-12-25: Opus 5.6 replaced 5.5. A bot still on 5.5 counts as Opus, so a move to AGY still takes it.
mp.orca_rpc=update; mp.DRY_RUN=False; MOVE_FAIL[0]=False
legacy={"id":"l","name":"Legacy","folder":"l","agent":"claude","launch":{"model":"claude-opus-5-5","options":{"effort":"high"}}}
fleet[:]=[legacy, bot("New","n","opus")]
check("Opus tier is 5.6; a bot left on 5.5 is Opus too",
      mp.LAUNCH["opus"][1]["model"]=="claude-opus-5-6" and [mp.tier_of(b) for b in fleet]==["opus","opus"])
moved,failed,_=mp.move("agy","test",False)
check("a bot left on Opus 5.5 still moves to AGY", set(moved)=={"Legacy","New"} and not failed
      and {mp.tier_of(b) for b in fleet}=={"agy"}, (moved, failed))

# 2026-12-25: workers. A lock that starts asks quota-recovery to move the workers on it; `pick` never names a model
# that is out of quota; a limit that hits a worker first locks the bots' quota as well.
class P:
    def __init__(self, result): self.returncode=0; self.stderr=""; self.stdout=json.dumps({"ok":True,"result":result})
def row(name, model, provider="claude", outcome="in_progress", host="local"):
    return {"dispatchId":name,"projection":{"host":{"kind":host},"outcome":outcome,"provider":{"id":provider,"model":model}}}
def pick(*args, when="12-25 12:00:00"):
    out=io.StringIO()
    with patch.object(time,"time",return_value=T(when)), patch.object(sys,"argv",["model-policy",*args]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        rc=mp.main()
    return rc, out.getvalue().strip()
import contextlib, io
NEXT=T("12-31 09:00:00")
FREE={"tier":"fable","locks":{},"scanned":T("12-25 11:58:00")}
world(FREE, "fable", [[T("12-25 11:50:00"),50,NEXT]], [[T("12-25 11:50:00"),90,NEXT]])
check("nothing locked: pick gives Fable", pick("pick")==(0,"claude-fable-5-2 high") and pick("pick","worker")==(0,"claude claude-fable-5-2 high")
      and pick("locked")==(0,""))
EARLY_ASKED.clear()
at("12-25 12:00:00"); check("no lock, nothing to move", not EARLY_ASKED)
readings([[T("12-25 11:50:00"),50,NEXT]], [[T("12-25 11:50:00"),90,NEXT],[T("12-25 12:01:00"),95,NEXT]])
rc,c,st=at("12-25 12:02:00")
check("Fable reaches 95%: the workers on it are queued in the same run", EARLY_ASKED==[["fable"]] and "fable" in st["locks"], EARLY_ASKED)
check("pick follows at once: Opus", pick("pick",when="12-25 12:03:00")==(0,"claude-opus-5-6 high") and pick("locked",when="12-25 12:03:00")==(0,"fable"))
at("12-25 12:04:00"); check("only when the lock starts, not on every run", len(EARLY_ASKED)==1)
def no_list(kinds, n): EARLY_ASKED.append("down"); raise ValueError("Orca is not running")
world(FREE, "fable", [[T("12-25 11:50:00"),50,NEXT]], [[T("12-25 12:01:00"),96,NEXT]]); EARLY_ASKED.clear()
good_queue, mp.queue_early = mp.queue_early, no_list
rc,c,st=at("12-25 12:02:00"); mp.queue_early=good_queue
rc,c,st2=at("12-25 12:04:00")
check("Orca can't list the workers: asked again on the next run", st["workers_pending"]==["fable"]
      and EARLY_ASKED==["down",["fable"]] and "workers_pending" not in st2, (st, EARLY_ASKED))
pages=[{"workers":[row("w1",mp.FABLE),row("w2",mp.OPUS),row("w3","gemini-4-carbon","antigravity")],"page":{"hasMore":True,"nextCursor":"n"}},
       {"workers":[row("w4",mp.FABLE),row("w5",mp.FABLE,host="ssh"),row("w6",mp.FABLE,outcome="succeeded")],"page":{"hasMore":False}}]
todo=list(pages); mp.subprocess.run=lambda cmd,**k: P(todo.pop(0))
check("queued: running local workers on the locked model, across pages", real_queue_early({"fable"},1.0)==2
      and sorted(f.name for f in mp.EARLY.iterdir())==["w1.json","w4.json"])
todo=list(pages)
check("the whole Claude quota: Opus workers too", real_queue_early({"claude"},1.0)==3)
mp.subprocess.run=run

world(FREE, "fable", [[T("12-25 11:50:00"),50,NEXT]], [[T("12-25 11:50:00"),90,NEXT]]); EARLY_ASKED.clear()
mp.note_worker_hit("fable", T("12-25 12:00:10"), NEXT, T("12-25 12:01:00"))
check("a worker was refused: pick avoids Fable before the next apply", pick("pick",when="12-25 12:01:10")==(0,"claude-opus-5-6 high"))
rc,c,st=at("12-25 12:02:00")
check("the next apply locks Fable and moves the bots too", tiers()==["opus"] and st["locks"]["fable"]["until"]==NEXT
      and EARLY_ASKED==[["fable"]] and st["retry"]==[], st)
readings([[T("12-25 11:50:00"),50,NEXT]], [[T("12-25 12:30:00"),3,NEXT]])
rc,c,st=at("12-25 12:32:00")
check("quota back early: the old refusal does not lock again", tiers()==["fable"] and not st["locks"]
      and pick("pick",when="12-25 12:33:00")==(0,"claude-fable-5-2 high"), st)
mp.WORKER_HITS.unlink()
world(dict(FREE,locks={"claude":{"at":T("12-25 11:00:00"),"until":NEXT}},tier="agy"), "agy", [], [])
check("Claude gone: pick refuses, pick worker gives Antigravity", pick("pick")[0]==3 and pick("pick","worker")==(0,"antigravity gemini-4-carbon-high -"))
mp.agy_usage=lambda:{"week":(3, None)}
check("Antigravity gone too: Codex on its default", pick("pick","worker")==(0,"codex - -"))
mp.note_worker_hit("antigravity", T("12-25 11:59:00"), None, T("12-25 11:59:30")); mp.agy_usage=lambda:{"week":(60, None)}
check("Antigravity refused a worker a minute ago: not picked, whatever its reading says", pick("pick","antigravity")==(0,"codex"))
check("a refusal without a reset time counts for an hour", pick("pick","antigravity",when="12-25 13:00:00")==(0,"gemini-4-carbon-high"))
mp.WORKER_HITS.unlink()
check("limit_kind reads the text, then Orca's scope", [mp.limit_kind("claude","You've hit your Fable limit · resets 9am"),
      mp.limit_kind("claude","You've hit your limit · resets 9pm"), mp.limit_kind("claude",None,["fableWeekly"]),
      mp.limit_kind("codex","x")]==["fable","claude","fable","codex"])

# --- a trend is not carried on through hours without readings (2026-12-24 02:33 and 12-25 02:40)
R1, R2 = T("12-24 09:00:00"), T("12-31 09:00:00")
def moved_at(when, tier, weekly, fable, live=None):
    """(tier after apply, how often Orca was asked for a fresh reading) with a state free of locks."""
    asked = []
    world({"tier": tier, "scanned": T(when) - 120, "at": T(when) - 120, "until": None, "locks": {}, "retry": [],
           "resumed": {}}, tier, weekly, fable)
    mp.WORKER_HITS.unlink(missing_ok=True)
    mp.claude_live = lambda refresh=False: (asked.append(refresh) or live) if refresh else None
    rc, c, st = at(when)
    return st["tier"], len(asked), st
night1 = [[T("12-23 21:29:15"),66,R1],[T("12-23 21:34:47"),67,R1],[T("12-23 21:44:15"),68,R1]]
night2 = [[T("12-24 19:24:40"),70,R2],[T("12-24 19:44:40"),71,R2],[T("12-24 20:58:41"),76,R2]]
got = moved_at("12-24 02:33:00", "fable", [], night1, {"at": T("12-24 02:33:05"), "fableWeekly": (86, R1)})
check("68% read 5 hours ago: a fresh reading is asked for, no switch", got[:2] == ("fable", 1), got)
got = moved_at("12-25 02:40:00", "fable", [], night2, {"at": T("12-25 02:40:05"), "fableWeekly": (89, R2)})
check("76% read 6 hours ago: a fresh reading is asked for, no switch", got[:2] == ("fable", 1), got)
got = moved_at("12-24 02:33:00", "fable", [], night1)
check("Orca can't read it: still no switch on a guess", got[:2] == ("fable", 1), got)
got = moved_at("12-24 02:33:00", "fable", [], night1, {"at": T("12-24 02:33:05"), "fableWeekly": (96, R1)})
check("the fresh reading is at 96%: switch at once", got[0] == "opus", got)
steep = [[T("12-17 18:48:26"),85,R1],[T("12-17 18:58:26"),91,R1]]
got = moved_at("12-17 18:59:00", "fable", [], steep)
check("a steep rise, 85% to 91% in ten minutes, still switches early", got[:2] == ("opus", 0), got)
got = moved_at("12-25 09:37:30", "fable", [], [[T("12-25 02:42:08"),89,R2],[T("12-25 09:36:49"),95,R2]])
check("95% still switches", got[0] == "opus", got)
mp.claude_live = lambda refresh=False: None

# --- one ring (2026-12-25): the bots skip a refused Antigravity or Codex until it is back
def ring(tier, locks, hits, when="12-25 12:00:00", agy=60):
    """The tiers of the bots, the state and the calls after one apply."""
    mp.WORKER_HITS.unlink(missing_ok=True)
    world({"tier": tier, "scanned": T(when) - 60, "at": T(when) - 60, "until": None, "retry": [], "resumed": {},
           "locks": {k: {"at": T(when) - 600, "until": u} for k, u in locks.items()}}, tier, [], [])
    mp.agy_usage = lambda: {"week": (agy, None)}
    for kind, reset in hits.items():
        mp.note_worker_hit(kind, T(when) - 30, reset, T(when) - 20)
    rc, c, st = at(when)
    return tiers(), st, c
OUT = T("12-31 09:00:00")
got = ring("agy", {"claude": OUT}, {"antigravity": T("12-25 13:00:00")})
check("bots on Antigravity, it refuses: Codex", got[0] == ["codex"], got)
got = ring("codex", {"claude": OUT}, {"codex": None})
check("bots on Codex, it refuses: Antigravity", got[0] == ["agy"], got)
rc, c, st = at("12-25 13:30:00")
check("and they stay there when Codex is back, it is lower on the ladder", tiers() == ["agy"], st)
got = ring("fable", {}, {"codex": None})
check("a refused Codex does not move a bot that isn't on it", got[0] == ["fable"] and not [x for x in got[2] if x[0] == "move"], got)
fleet[0].update(agent="codex", launch={})
rc, c, st = at("12-25 12:02:00")
check("one bot put on Codex by hand is taken off it", tiers() == ["fable"], (tiers(), c))
got = ring("codex", {"claude": T("12-25 15:00:00")}, {"codex": T("12-26 12:00:00"), "antigravity": T("12-25 14:00:00")})
cards = [x for x in got[2] if x[0] == "push"]
check("nothing usable: the bots stay, one card", got[0] == ["codex"] and len(cards) == 1 and mp.OUTAGE.exists(), got)
check("it knows who is back first", mp.first_back(got[1], T("12-25 12:01:00")) == ("agy", T("12-25 14:00:00")))
rc, c, st = at("12-25 12:30:00")
check("no second card for the same outage", not [x for x in c if x[0] == "push"], c)
rc, c, st = at("12-25 14:01:00")
check("the first one is back: the bots move there by themselves", tiers() == ["agy"] and not mp.OUTAGE.exists(), (tiers(), c))
check("a new outage later gets its own card", len([x for x in ring("codex", {"claude": OUT}, {"codex": None,
      "antigravity": OUT}, "12-26 12:00:00")[2] if x[0] == "push"]) == 1)
mp.OUTAGE.unlink()
mp.WORKER_HITS.unlink()
world({"tier": "opus", "scanned": T("12-25 12:00:00"), "locks": {}}, "opus", [], [])
check("pick worker --not leaves a family out", pick("pick", "worker", "--not", "claude,agy") == (0, "codex - -"))

# --- a finished worker that gets a follow-up must not start on a model that is out (2026-12-25 16:41)
mp.RUNS = Path(tempfile.mkdtemp()) / "runs"
with sqlite3.connect(mp.RUNS) as db:
    db.execute("create table dispatch_contexts(assignee_orca_session_id, status, created_at)")
    db.executemany("insert into dispatch_contexts values (?,?,?)", [
        ("done", "completed", "2026-12-25"), ("busy", "completed", "2026-12-25"), ("busy", "dispatched", "2026-12-25"),
        ("old", "completed", "2026-12-01"), ("agy", "completed", "2026-12-25")])
with sqlite3.connect(mp.oa_mod().DB) as db:
    for sid in ("done", "busy", "old", "agy"):
        db.execute("insert into agent_session_records values (?,?)", (sid, json.dumps(
            {"provider": "antigravity" if sid == "agy" else "claude", "options": {"model": mp.FABLE}})))
sets = []
def set_option(sid, key, value):
    sets.append((sid, key, value))
    with sqlite3.connect(mp.oa_mod().DB) as db:
        db.execute("update agent_session_records set record_json=json_set(record_json,'$.options.model',?) where session_id=?",
                   (value, sid))
    return True
real_set, mp.oa_mod().set_option = mp.oa_mod().set_option, set_option
when = T("12-25 12:00:00")
fable_out = {"locks": {"fable": {"at": when, "until": OUT}}, "scanned": when}
known = mp.set_ended_workers(fable_out, when, {})
check("Fable is out: only the finished Claude worker's chat is put on Opus", sets == [("done", "model", mp.OPUS)]
      and known == {"done": mp.FABLE}, sets)
check("once", mp.set_ended_workers(fable_out, when, known) == known and len(sets) == 1)
check("Fable is back: so is the chat", mp.set_ended_workers({"locks": {}, "scanned": when}, when, known) == {}
      and sets[1:] == [("done", "model", mp.FABLE)], sets)
mp.oa_mod().set_option = real_set

sys.exit(bool(failures))
