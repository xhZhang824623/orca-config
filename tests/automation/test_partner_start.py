"""Last contiguous time on the right device and the private-time ledger."""
import json
import sys

from partner_time import at, bad, cards, check, cli, event, save, tick
from partnerlib import gate, start, state

rows = [event("09:00", "18:00", free=True, place="office"),
        event("09:00", "17:00", free=True, network=True),
        event("11:00", "12:00"), event("13:00", "14:00"), event("15:00", "15:30", "class")]
save(rows)
check("last contiguous workstation block", start.latest(at("20:00"), 2, "workstation") == at("16:00"))
check("network interval intersects office availability",
      start.latest(at("20:00"), 1.5, "workstation", True) == at("15:30"))
check("fragmented availability insufficient", start.latest(at("20:00"), 2.5, "workstation", True) is None)
check("laptop can continue outside office", start.latest(at("20:00"), 2.5, "laptop") == at("17:30"))
check("high attention stops at 21:00", start.latest(at("22:00"), 2, "any", attention="high") == at("19:00")
      and start.latest(at("22:00"), 2, "any") == at("20:00"))
check("high attention skips short gap even if next meeting starts at due",
      start.latest(at("13:00"), 1, "any", attention="high") == at("10:00")
      and start.latest(at("13:00"), 1, "any") == at("12:00"))
save([event("09:00", "10:00"), event("11:30", "12:30")])
check("90-minute gap allowed", start.latest(at("12:30"), 1, "any", attention="high") == at("10:30"))
save(rows + [event("16:00", "17:00", free=True, network=False)])
check("explicit outage overrides network availability",
      start.latest(at("20:00"), 1.5, "workstation", True) == at("09:30"))

add = ["start", "add", "--world", "company", "--title", "整理资料", "--device", "workstation", "--json"]
cli(*add, "--due", "2027-01-04 16:00", "--hours", "0", rc=3)
cli(*add, "--due", "2027-01-04 08:00", "--hours", "1", rc=3)
none = json.loads(cli(*add, "--due", "2027-01-04 16:00", "--hours", "4", "--network"))
check("no slot alerts now", none == dict(latest=None, reminder="now") and "没有合适" in cards()[0]["text"])
first = json.loads(cli(*add, "--due", "2027-01-04 17:00", "--hours", "1"))
last = json.loads(cli(*add, "--due", "2027-01-04 18:00", "--hours", "1"))
check("reminder waits through earlier gaps", first["latest"] == at("16:00") and last["latest"] == at("17:00")
      and first["reminder"] == last["reminder"] == "held" and not gate.release())
tick("14:00")
check("not in penultimate gap", not gate.release())
tick("15:30")
check("rescheduled reminder in final reachable gap before start",
      gate.release() == 1 and "17:00" in cards()[-1]["text"] and "16:00" not in cards()[-1]["text"]
      and cards()[-1]["at"] < last["latest"] and not gate.release())
tick("09:00", 1)
save([event("10:00", "11:00", day=1), event("12:00", "14:00", day=1)])
cli("start", "add", "--world", "study", "--title", "写作", "--device", "any", "--hours", "2",
    "--due", "2027-01-05 16:00")
tick("11:00", 1)
check("start immediately after a block warned in preceding gap",
      gate.release() == 1 and "14:00" in cards()[-1]["text"])
cli("start", "add", "--world", "study", "--title", "阅读", "--device", "laptop", "--hours", "1",
    "--due", "2027-01-05 12:00")
check("exact fit from now prompts immediately", "现在开工" in cards()[-1]["text"] and "过期" not in cards()[-1]["text"])
tick("09:00", 2)
save([event("11:00", "12:00", day=2)])
cli("start", "add", "--world", "life", "--title", "规划", "--device", "any", "--hours", "2",
    "--due", "2027-01-06 18:00")
save([event("11:00", "12:00", day=2), event("12:00", "18:00", "flight", day=2)])
check("timer replans after calendar changes and voids old reminder",
      json.loads(cli("start", "check", "--json"))["changed"] == 1 and "现在开工" in cards()[-1]["text"]
      and json.loads(cli("start", "check", "--json"))["changed"] == 0 and not gate.release())
cli("start", "missed", "--world", "study", "--why", "迟到")
with state.Store("study") as s:
    check("missed start reason counted", [r["why"] for r in s.history(action="start_missed")] == ["迟到"])

save([{"days": [0, 1, 2, 3, 4], "from": "19:00", "to": "23:00", "why": "私人", "reachable": True},
      {"days": [5, 6], "from": "08:30", "to": "23:00", "why": "私人", "reachable": False}], "windows")
save([event("18:00", "20:00"), event("19:45", "20:15")])
cli("start", "check")
cal = save([event("18:00", "19:00", day=5),
            event("10:00", "11:00", day=5, world="study"), event("11:00", "12:00", day=5, free=True),
            event("08:30", "10:30", day=7)])
before = cal.read_bytes(), len(cards())
tick("20:00", 5)
ledger = json.loads(cli("start", "ledger", "--json"))
check("private overlaps survive cache rotation, exclude free or study time and count once",
      ledger == dict(minutes=135, suggestions=[]))
tick("19:00", 6)
entry = ["start", "ledger", "--from", "2027-01-10 17:00", "--to", "2027-01-10 17:45", "--json"]
sunday = json.loads(cli(*entry))
check("manual work, ledger replay and Sunday blank slot after meeting",
      sunday == json.loads(cli(*entry)) == dict(minutes=180, suggestions=[[at("10:30", 7), at("13:30", 7)]]))
check("suggestion only, no calendar or delivery action", before == (cal.read_bytes(), len(cards())))
sys.exit(bool(bad))
