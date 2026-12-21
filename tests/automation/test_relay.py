#!/usr/bin/python3
"""needs-you-relay answers: Neal's Feishu replies answer the right relayed Orca question, once, against the
question that was shown. Offline: Orca, Feishu and the bots are stubbed; state lives in a temp folder."""
import os, tempfile
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()   # before feishu-push loads: nothing touches real state
import importlib.machinery, importlib.util, json, time, itertools, sys
from pathlib import Path
BIN = Path(__file__).resolve().parents[2] / "bin"
L=importlib.machinery.SourceFileLoader("r",str(BIN/"needs-you-relay"))
sp=importlib.util.spec_from_loader("r",L); r=importlib.util.module_from_spec(sp); L.exec_module(r)
qs=[{"id":f"q{i}","header":h,"question":h+"？","options":[{"id":f"q{i}:choice-1","label":"示例甲（推荐）"},{"id":f"q{i}:choice-2","label":"示例乙"}]}
    for i,h in enumerate(("整体方向","主力设备","自动上传","把关口径"),1)]
row=("s1","item-1",1)
FAILS=[]
now=time.time()
tmp=Path(tempfile.mkdtemp()); r.QSTATE=tmp/'q.json'; r.STATE=tmp/'relayed.json'; r.ITEMS_DB=tmp/'none.sqlite'
r.fp.STATE_DIR=tmp/'fp'; r.fp.STATE_DIR.mkdir()
t=r.card_task(r.fp.BOTS['tele'], qs, now-400)
calls=[]
r.tell_bot=lambda k,t: calls.append(("tell",t))
def ans(s,i,text,dry=False,revision=None):
    calls.append(("answer",text,revision))
    if revision!=PENDING_REV[0]: raise r.oa.Changed("changed")
r.oa.answer=ans
PENDING_REV=[1]
r.fp.patch=lambda bot,mid,card: calls.append(("patch",card['header']['title']['content'])) or (True,"")
r.fp.ping=lambda bot,mid,text: calls.append(("ping",mid,text))
r.oa.pending=lambda session=None:[{"session":row[0],"item":row[1],"revision":PENDING_REV[0],"single":False,"questions":qs}]
def reset(extra=None):
    st={row[1]:{"bot":"tele","session":row[0],"msg":"om_card","sent":now-300,"t":t,"rev":1}}
    st.update(extra or {})
    r.QSTATE.write_text(json.dumps(st,ensure_ascii=False)); calls.clear()
def msgs(*ms, card_pos=10):
    cards=[{"message_id":"om_card","sender":{"sender_type":"app"},"message_position":str(card_pos)},
           {"message_id":"om_card2","sender":{"sender_type":"app"},"message_position":str(card_pos+1)}]
    pos=itertools.count(card_pos+2)
    lst=cards+[dict({"sender":{"sender_type":"user"},"message_position":str(next(pos)),"create_time":time.strftime("%Y-%m-%d %H:%M")},**m) for m in ms]
    r.fp.dm_messages=lambda key,since,until=None,newest_first=False: lst
r.fp.quiet_now=lambda n, *_: False
def case(name, expect):
    r.answers(); ok = expect(calls); print(("PASS" if ok else "FAIL"), name, calls if not ok else "")
    ok or FAILS.append(name)
reset(); msgs({"content":"你看下这个","message_id":"m1"},{"content":"1A 2B 3A 4A","message_id":"m2"})
case("full answer", lambda c: ("answer","1A 2B 3A 4A",1) in c and any(x[0]=="tell" for x in c))
reset(); msgs({"content":"ok","message_id":"m1"},{"content":"好","message_id":"m1b"})
case("ok/好 are not answers", lambda c: c==[])
reset(); msgs({"content":"都按推荐","message_id":"m3"})
case("都按推荐", lambda c: any(x[0]=="answer" for x in c))
reset(); msgs({"content":"1A 2B","message_id":"m4"},{"content":"1A 2B","message_id":"m4"})
case("partial → one hint per message", lambda c: [x[0] for x in c]==["ping"] and "还差" in c[0][2])
reset(); msgs({"content":"1A 2A 3A 4A","message_id":"m5","reply_to":"om_other"})
case("reply to another card ignored", lambda c: c==[])
reset({"other":{"bot":"tele","session":"s2","msg":"om_card2","sent":now-200,"t":t,"rev":1}})
r.oa.pending=lambda session=None:[{"session":row[0],"item":row[1],"revision":1,"single":False,"questions":qs},
                                  {"session":"s2","item":"other","revision":1,"single":False,"questions":qs}]
msgs({"content":"1A 2A 3A 4A","message_id":"m6"})
case("two cards open, bare answer → ask to reply under card, nothing answered", lambda c: [x[0] for x in c]==["ping"] and "长按" in c[0][2])
reset({"other":{"bot":"tele","session":"s2","msg":"om_card2","sent":now-200,"t":t,"rev":1}})
msgs({"content":"1A 2A 3A 4A","message_id":"m7","reply_to":"om_card2"})
case("two cards, reply under the second → only second answered", lambda c: sum(1 for x in c if x[0]=="answer")==1 and ("patch","✅ 已回答 4 个问题") in c)
st=json.loads(r.QSTATE.read_text()); print("   first still open:", not st[row[1]].get("closed"), "second closed:", bool(st["other"].get("closed")))
r.oa.pending=lambda session=None:[{"session":row[0],"item":row[1],"revision":PENDING_REV[0],"single":False,"questions":qs}]
# decision card from feishu-push open in same chat
reset(); (r.fp.STATE_DIR/"tele__x.json").write_text(json.dumps({"state":"decide","ask_msg":"om_d","chat":r.fp.BOTS['tele']['chats']['dm']}))
msgs({"content":"1A 2A 3A 4A","message_id":"m8"})
case("feishu-push decision card open → bare answer not taken", lambda c: [x[0] for x in c]==["ping"])
(r.fp.STATE_DIR/"tele__x.json").unlink()
PENDING_REV[0]=2; reset(); msgs({"content":"1A 2A 3A 4A","message_id":"m9"})
case("revision changed → card greyed, entry dropped for resend", lambda c: ("patch","问题改过了，看下面的新卡") in c)
print("   entry dropped:", row[1] not in json.loads(r.QSTATE.read_text()))
PENDING_REV[0]=1
def boom(*a,**k): calls.append(("answer",)); raise SystemExit("refused")
r.oa.answer=boom; reset(); msgs({"content":"1A 2A 3A 4A","message_id":"m10"})
r.answers(); n1=len([x for x in calls if x[0]=="ping"]); r.answers(); n2=len([x for x in calls if x[0]=="ping"])
print("PASS" if (n1,n2)==(1,1) else "FAIL", "failure notice once, not every 2 min", (n1,n2))
r.oa.answer=ans; reset(); r.oa.pending=lambda session=None:[]; msgs()
case("answered in Orca → green", lambda c: c==[("patch","✅ 已在 Orca 里回答")])
# recommended regex
R=r.oa.RECOMMENDED
print("PASS" if (R.search("A (Recommended)") and R.search("用这个（推荐）") and not R.search("不推荐") and not R.search("Not recommended") and not R.search("推荐系统")) else "FAIL", "RECOMMENDED marker")

# --- second review cases ---
r.oa.answer=ans; PENDING_REV[0]=1
r.oa.pending=lambda session=None:[{"session":row[0],"item":row[1],"revision":1,"single":False,"questions":qs}]
reset(); lst=[{"message_id":"m_before","sender":{"sender_type":"user"},"message_position":"9","content":"1A 2A 3A 4A","create_time":"x"},
              {"message_id":"om_card","sender":{"sender_type":"app"},"message_position":"10"}]
r.fp.dm_messages=lambda key,since,until=None,newest_first=False: lst
case("#1 bare answer sent BEFORE the card is not taken", lambda c: c==[])
reset(); r.fp.dm_messages=lambda key,since,until=None,newest_first=False: [{"message_id":"m_x","sender":{"sender_type":"user"},"message_position":"12","content":"1A 2A 3A 4A"}]
case("#1 card not in listing → bare answer not taken", lambda c: c==[])
st={row[1]:{"bot":"tele","session":row[0],"msg":"om_card","sent":now-300,"t":t,"told":["m_old"]}}  # legacy: no rev
r.QSTATE.write_text(json.dumps(st,ensure_ascii=False)); calls.clear(); msgs({"content":"1A 2A 3A 4A","message_id":"m11"}); r.answers()
st2=json.loads(r.QSTATE.read_text())
print("PASS" if (("patch","问题改过了，看下面的新卡") in calls and row[1] not in st2 and not any(x[0]=="answer" for x in calls)
                 and st2[row[1]+"#rNone"]["used"]==["m_old"]) else "FAIL", "#2 legacy card without rev retired (told→used kept), not answered", calls)
r.fp.quiet_now=lambda n, *_: True
reset(); msgs({"content":"1A 2A 3A 4A","message_id":"m12"})
case("#12 night: answered silently (green card, no ping)", lambda c: any(x[0]=="answer" for x in c) and not any(x[0]=="ping" for x in c))
reset(); msgs({"content":"1A 2B","message_id":"m13","create_time":"2026-12-18 00:00"})
case("#12 night: partial answer from long ago → no ping", lambda c: c==[])
reset(); msgs({"content":"1A 2B","message_id":"m14"})
case("night: recent partial answer stays quiet", lambda c: c==[])
for failure in (r.oa.Changed, SystemExit):
    def refuse(*args, **kwargs):
        raise failure("测试")
    r.oa.answer=refuse
    reset(); msgs({"content":"都按推荐","message_id":"recent"})
    case("night: no ping on "+failure.__name__, lambda c: not any(x[0]=="ping" for x in c))
r.oa.answer=ans
reset(); msgs({"content":"都按推荐","message_id":"cross"})
r.fp.quiet_now=lambda n, *_: any(x[0]=="answer" for x in calls)
case("quiet hours start during answer: silent success", lambda c: any(x[0]=="answer" for x in c)
     and not any(x[0]=="ping" for x in c))

r.fp.quiet_now=lambda n, *_: True
def flaky(bot, mid, card):
    calls.append(("edit",card["header"]["template"]))
    return (calls.count(("edit","green"))>1, "network")
r.fp.patch=flaky
reset(); msgs({"content":"都按推荐","message_id":"retry"})
r.answers(); r.answers(); r.answers()
case("after success retry only the failed green edit", lambda c: [x[0] for x in c].count("answer")==1
     and [x[0] for x in c].count("tell")==1 and c.count(("edit","green"))==2 and not any(x[0]=="ping" for x in c))
r.fp.patch=lambda *args: (True,"")
r.oa.pending=lambda session=None:[{"session":"s1","item":"item-1","revision":2,"questions":qs},
                                 {"session":"s2","item":"other","revision":1,"questions":qs}]
for night,reverse in itertools.product((False,True),repeat=2):
    r.fp.quiet_now=lambda n, *_: night
    reset({"other":{"bot":"tele","session":"s2","msg":"om_card2","sent":now-200,"t":t,"rev":1}})
    if reverse:
        st=json.loads(r.QSTATE.read_text())
        r.QSTATE.write_text(json.dumps(dict(reversed(list(st.items())))))
    msgs({"content":"都按推荐","message_id":"ambiguous"})
    r.answers()
    case(f"changed sibling, reverse={reverse}, night={night}: ambiguous once", lambda c:
         [x[0] for x in c]==([] if night else ["ping"]) and
         "ambiguous" in json.loads(r.QSTATE.read_text())["other"].get("used",[]))

sys.exit(1 if FAILS else 0)
