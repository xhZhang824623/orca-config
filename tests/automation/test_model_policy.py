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
    mp.AGY_CACHE=root/'agy.json'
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
mp.fp_mod().quiet_now=lambda n, *_: False
mp.push=lambda args:calls.append(("push",args[args.index("--title")+1])) or True
real_agy_usage=mp.agy_usage
mp.agy_usage=lambda:{"week":(60, None)}
mp.quota=lambda k,n: None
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

# agy is found without PATH (the unit's PATH has no ~/.local/bin); no reading falls back to a recent cached one
check("agy CLI resolved by full path", mp.AGY_BIN.startswith("/"), mp.AGY_BIN)
import json as _j, time as _t, tempfile as _tf
mp.AGY_CACHE = Path(_tf.mkdtemp()) / "agy.json"
mp.AGY_CACHE.write_text(_j.dumps({"at": _t.time() - 3600, "usage": {"week": [1.0, None]}}))
mp.AGY_BIN = "/nonexistent/agy"; mp.subprocess.run=real_run
mp.agy_usage=real_agy_usage
check("CLI fails → 1-hour-old reading still says give it to Codex", mp.pick_agy()[0] == "codex", mp.pick_agy())

sys.exit(bool(failures))
