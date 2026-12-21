"""Calendar space and the owner's actual time are independent series."""
import json
import sys

from partner_time import bad, check, cli, event, save, tick
from partnerlib import focus, state

cli("focus", "capture", rc=3)
check("missing calendar cannot create a free week", focus.summary(focus.today())["potential"] is None)
for day in range(7):
    tick("21:00", day)
    save([dict(event("10:30", "12:00", day=day), title="private event"),
          event("11:00", "13:00", day=day), event("14:59", "16:00", day=day),
          event("18:00", "21:00", day=day, free=True)])
    focus.capture()
    focus.capture()
day = focus.today()
row = focus.summary(day)
check("seven days, overlap merged, 119 minutes excluded, two-hour boundary counts",
      row["days"] == 7 and row["blocks"] == 14 and row["potential"] == 7 * 540)
with state.Store("life", "test") as store:
    records = store.find("focus_day")
    check("no event titles or duplicate snapshots", len(records) == 7 and
          all(r["rev"] == 1 and "private event" not in str(r) for r in records))
check("calendar never masquerades as savings", row["actual"] is None and row["delta"] is None)
focus.record(day, 300, 60, 20)
focus.record(day, 360, 60, 20)
check("correction with no baseline", focus.summary(day)["actual"] == 360 and focus.summary(day)["delta"] is None)
tick("22:30", 6)
cli("focus", "capture", rc=3)
tick("13:00", 13)
cli("focus", "record", "--actual", "90", "--management", "20", "--maintenance", "0", rc=3)
data = json.loads(cli("focus", "record", "--actual", "540", "--management", "30", "--maintenance", "15", "--json"))
check("compare only consecutive confirmed weeks", data["delta"] == 180 and data["potential"] is None)
save([])
check("visible in owner Sunday card", "+180" in cli("day", "show", "sunday"))
tick("21:00", 27)
focus.record(focus.today(), 120, 45, 0)
check("skip missing week", focus.summary(focus.today())["delta"] is None)
sys.exit(bool(bad))
