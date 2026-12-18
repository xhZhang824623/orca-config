#!/usr/bin/python3
"""model-policy: a quota-refused bot turn is resumed once, by one message, reported only when it worked, and
never lost or repeated across crashes; nothing rings at night. Orca, Feishu and the bots are stubbed."""
import os, tempfile
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()   # before feishu-push loads: nothing touches real state
from pathlib import Path
BIN = Path(__file__).resolve().parents[2] / "bin"
import importlib.machinery, importlib.util, json, tempfile, time, sys, types
from pathlib import Path
L=importlib.machinery.SourceFileLoader("mp",str(BIN/"model-policy"))
sp=importlib.util.spec_from_loader("mp",L); mp=importlib.util.module_from_spec(sp); L.exec_module(mp)
now=time.time(); iso=lambda t: time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(t))
def setup(sender="someone (your owner)", msg="把测线页改成手机优先", tier="opus"):
    root=Path(tempfile.mkdtemp()); mp.CLAUDE_LOGS=root; mp.STATE=root/'state.json'
    d=root/'-home-nealzhang--orca-bots-telesurgery'; d.mkdir()
    lines=[{"type":"user","timestamp":iso(now-60),"message":{"content":f"[Orca: Feishu / Lark · direct message · from {sender}]\nx\n[Orca: their message]\n<<<\n{msg}\n>>>"}},
           {"type":"assistant","timestamp":iso(now-30),"message":{"model":"<synthetic>","content":[{"type":"text","text":"You've hit your limit · resets 9am (Asia/Shanghai)"}]}}]
    (d/'s1.jsonl').write_text("\n".join(json.dumps(x,ensure_ascii=False) for x in lines)+"\n")
    mp.STATE.write_text(json.dumps({"tier":tier,"scanned":now-120,"until":now+86400}))
calls=[]; SEND_OK=[True]; MOVE_FAIL=[False]
mp.bots=lambda:[{"name":"TeleSurgery","folder":"telesurgery","agent":"claude","launch":{"model":mp.OPUS}}]
def move(target,why,every_bot):
    calls.append(("move",target))
    if MOVE_FAIL[0]: return ([],["TeleSurgery"],{})
    return (["TeleSurgery"],[],{"TeleSurgery":("opus",target,why)} if target in("agy","codex") else {})
mp.move=move
mp.push=lambda args:calls.append(("push",args[args.index("--title")+1])) or True
mp.pick_agy=lambda:("gemini-4-carbon-high","ok")
mp.quota=lambda k,n: None
class R: pass
def run(cmd,**k):
    calls.append(("send",cmd[cmd.index("--subject")+1],cmd[cmd.index("--body")+1]))
    r=R(); r.returncode=0 if SEND_OK[0] else 1; r.stderr="boom"; r.stdout=""; return r
mp.subprocess.run=run
mp.push_key=lambda n:"tele"
sys.argv=["model-policy","apply"]
def go(): calls.clear(); rc=mp.main(); return rc, list(calls)
def check(name, ok, info=""): print("PASS" if ok else "FAIL", name, "" if ok else info)

setup(); rc,c=go()
sends=[x for x in c if x[0]=="send"]
check("claude refusal → move to agy, ONE wake with handover+resume", len(sends)==1 and "【模型切换】" in sends[0][2] and "额度打断后自动接着做" in sends[0][2], c)
check("Neal gets 不用重发 card", ("push","额度打断，已自动续上") in c, c)
rc,c=go(); check("second run: nothing repeated", not [x for x in c if x[0]=="send"], c)

setup(); SEND_OK[0]=False; rc,c=go()
check("wake fails → no 已续上 card", ("push","额度打断，已自动续上") not in c, c)
st=json.loads(mp.STATE.read_text()); check("failed resume kept for retry", len(st["retry"])==1, st)
SEND_OK[0]=True; rc,c=go()
check("retry next run succeeds and tells Neal", ("push","额度打断，已自动续上") in c, c)
rc,c=go(); check("then done", not [x for x in c if x[0]=="send"], c)

setup(); MOVE_FAIL[0]=True; rc,c=go()
check("model change failed → no resume on refused model", not [x for x in c if x[0]=="send" and "额度打断" in x[1]], c)
st=json.loads(mp.STATE.read_text()); check("kept for retry", len(st["retry"])==1, st)
MOVE_FAIL[0]=False

setup(sender="someone else"); rc,c=go()
s=[x for x in c if x[0]=="send"]
check("non-owner message not presented as Neal's", s and "Neal 的这条消息" not in s[0][2] and ("push","额度打断，已自动续上") not in c, c)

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
mp.fp_mod().quiet_now=lambda n: True
setup(); rc,c=go()
check("night: resume still wakes bot", any(x[0]=="send" for x in c), c)
check("night: no push at all (no switch card, no 已续上 card)", not [x for x in c if x[0]=="push"], c)
evs=[__import__('json').loads(l)["kind"] for l in mp.fp_mod().EVENTS.read_text().splitlines()]
check("night: events logged (resume + switch)", "resume" in evs and "switch" in evs, evs)
# --- second review: crash safety ---
mp.fp_mod().quiet_now=lambda n: False
setup()
real_push=mp.push
def crash_push(args):
    if "额度打断，已自动续上" in args: raise RuntimeError("crash after wake")
    return True
mp.push=crash_push
try: go()
except RuntimeError: pass
st=json.loads(mp.STATE.read_text()); check("#3 crash after wake: refusal kept as pending", len(st["retry"])==1 and st["retry"][0].get("pending"), st)
mp.push=real_push
mp.fp_mod().orca_activity=lambda k,n: {"ts": time.time()+5, "what":"", "helpers":0, "idle":False}
rc,c=go(); check("#3 bot journal moved after pending → no second wake", not [x for x in c if x[0]=="send"], c)
st=json.loads(mp.STATE.read_text()); check("#3 then marked resumed", not st["retry"] and st["resumed"], st)
# 3 bots refused together, crash on second wake
setup()
root=mp.CLAUDE_LOGS
for folder in ("digitalsurgery","assistant"):
    d=root/f'-home-nealzhang--orca-bots-{folder}'; d.mkdir()
    (d/f'{folder}.jsonl').write_text((root/'-home-nealzhang--orca-bots-telesurgery'/'s1.jsonl').read_text())
mp.bots=lambda:[{"name":n,"folder":f,"agent":"claude","launch":{"model":mp.OPUS}} for n,f in (("TeleSurgery","telesurgery"),("DigitalSurgery","digitalsurgery"),("Assistant","assistant"))]
mp.move=lambda target,why,every_bot:(["TeleSurgery","DigitalSurgery","Assistant"],[],{})
n=[0]
def run2(cmd,**k):
    n[0]+=1
    if n[0]==2: raise KeyboardInterrupt("crash")
    calls.append(("send",cmd[cmd.index("--subject")+1],cmd[cmd.index("--body")+1])); r=R(); r.returncode=0; return r
mp.subprocess.run=run2
mp.fp_mod().orca_activity=lambda k,n: None
try: go()
except KeyboardInterrupt: pass
st=json.loads(mp.STATE.read_text())
check("#8 crash mid-queue: the other refusals are still queued", len(st["retry"])==2 and len(st["resumed"])==1, st)
mp.subprocess.run=run
rc,c=go(); check("#8 next run resumes the two left", len([x for x in c if x[0]=="send"])==2, c)
