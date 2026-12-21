"""Test plan 4.10, including an unended mode and urgent override at night."""
import json
import sys

from partner_time import at, bad, cards, check, cli, event, save, tick
from partnerlib import gate, modes


def offer(key, kind="info", world="company", **kw):
    return gate.offer(world, key, key, kind=kind, bot="assistant", **kw)


save([event("15:30", "18:30", "class")])
cli("mode", "start", "sprint", rc=2)
cli("mode", "start", "sprint", "--until", "2027-01-03", rc=3)
cli("mode", "start", "sprint", "--until", "bad", rc=3)
check("requires future end", modes.current()["name"] == "normal")
cli("mode", "start", "sprint", "--scope", "deploy", "--until", "2027-01-05")
cli("mode", "start", "holiday", "--until", "2027-01-06", rc=3)
check("one active mode, scoped sprint", json.loads(cli("mode", "show", "--json"))["name"] == "sprint"
      and offer("上线", "deploy") == "now" and offer("其他工作") == "held")
check("sprint allows supervisor and hard deadlines, defers other study",
      offer("来信", "supervisor", "study") == offer("硬截止", "hard_deadline", "study") == "now"
      and offer("选读", "info", "study") == "held")
tick("15:45")
check("priority inside class still waits", offer("部署进度", "deploy") == "held" and not gate.release())
tick("18:31")
check("scoped work at first gap", gate.release() == 1 and "部署进度" in cards()[-1]["text"])
tick("20:00")
check("sprint evening batch", gate.release() == 1 and "其他工作" in cards()[-1]["text"])
check("manual end lists remaining messages", json.loads(cli("mode", "end", "--json")) == ["选读"]
      and gate.release() == 1)
modes.start("deadline", "2027-01-04", "submit")
check("deadline scope and inclusive day", offer("提交", "submit") == "now" and offer("等明天") == "held"
      and modes.current()["until"] == at("00:00", 1) and not gate.release())
tick("00:01", 1)
check("forgotten mode expires even overnight", not gate.release() and modes.current()["name"] == "normal")
tick("08:30", 1)
check("automatic end delivers deferred list", gate.release() == 1 and "等明天" in cards()[-1]["text"])

modes.start("research", "2027-01-06")
check("research school milestones and supervisor", offer("学校节点", "school", "study") == "now"
      and offer("导师回复", "supervisor", "study") == "now" and offer("工作甲") == offer("工作乙") == "held")
tick("19:55", 1)
check("research holds until evening", not gate.release())
tick("20:00", 1)
check("research evening delivery once", gate.release() == 2 and not gate.release()
      and all(key in cards()[-1]["text"] for key in ("工作甲", "工作乙")))
modes.end()
modes.start("holiday", "2027-01-06")
check("holiday keeps only deadlines, study checks, alerts",
      all(offer(k, k) == "now" for k in ("deadline", "study_check", "alert"))
      and offer("例行卡") == "held" and not gate.release() and modes.end() == ["例行卡"])
gate.release()
modes.start("travel", "2027-01-06")
check("travel holds routine proposals", offer("提议", "proposal") == "held" and not gate.release())
check("a later deadline is not urgent", offer("后天截止", "deadline_24h", closes=at("22:00", 2)) == "held")
modes.end()
gate.release()

tick("23:30", 1)
for name in ("research", "holiday", "travel", "sprint", "deadline"):
    modes.start(name, "2027-01-07")
    check(f"true urgency passes {name} even at night",
          all(offer(name + k, k, urgent=True, closes=at("23:30", 2)) == "now"
              for k in ("incident_prod", "incident_safety", "deadline_24h"))
          and offer("例行" + name, urgent=True) == "held")
    modes.end()
sys.exit(bool(bad))
