"""Singapore wall time, overlap, calendar freshness, and ten-minute boundaries."""
import json
import os
import sys

from partner_time import at, bad, check, cli, event, save
from partnerlib import windows as w

check("missing calendar disclosed, unknown daytime reachable",
      json.loads(cli("windows", "show", "--json"))["warning"] and w.reachable(at("09:00")))
save([{"days": [0], "from": "22:30", "to": "09:00", "why": "休息", "reachable": False},
      {"days": [0], "from": "20:00", "to": "23:30", "why": "私人", "reachable": True}], "windows")
check("overnight rule, positive permission cannot override quiet or fixed block",
      w.reachable(at("22:29")) and not w.reachable(at("22:30")) and not w.reachable(at("08:59", 1))
      and w.reachable(at("09:00", 1)))
check("23:00 and 08:30 boundaries at UTC+8 in winter and summer",
      all(w.reachable(at("22:59", d)) and not w.reachable(at("23:00", d))
          and not w.reachable(at("08:29", d)) and w.reachable(at("08:30", d)) for d in (2, 184)))
rows = [event("10:00", "11:00"), event("11:09", "12:00"), event("12:10", "13:00"),
        event("13:00", "14:00", free=True), event("00:00", "23:59", all_day=True)]
rows += [event("09:00", "10:00", kind, day) for day, kind in enumerate(("class", "exam", "surgery", "talk", "flight"))]
path = save(rows)
check("classes, exams, surgery, talks, flights", all(not w.reachable(at("09:30", d)) for d in range(5)))
check("ordinary meetings bridge nine but not ten minutes",
      w.busy(at("10:00"), at("13:00")) == [(at("10:00"), at("12:00"), "会议", False),
                                          (at("12:10"), at("13:00"), "会议", False)])
check("ten minute next gap, free and all-day markers ignored",
      w.next_gap(at("09:01")) == (at("12:00"), at("12:10"))
      and w.next_gap(at("12:01")) == (at("13:00"), at("22:30")))
check("no warning through six hours", not json.loads(cli("windows", "show", "--json"))["warning"])
os.utime(path, (at("02:59"),) * 2)
check("stale cache warns, still protects known events and leaves unknown slots reachable",
      "超过 6 小时" in cli("windows", "show") and w.reachable(at("14:00")) and not w.reachable(at("09:00")))
save([dict(start=at("09:00"), end=at("09:00", 12), kind="flight")])
check("look past a long absence", w.next_gap(at("09:00"))[0] == at("09:00", 12))
sys.exit(bool(bad))
