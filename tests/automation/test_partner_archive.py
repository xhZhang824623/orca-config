#!/usr/bin/python3
"""Independent views, evidence and searchable conclusions."""
from partner_work_test import advance, check, finish, refuses, run

new = "archive open --question 选哪条路径 --source 问题单"
check("only important questions", refuses(new) and refuses("archive open --important --question 问题"))
oid = run(new + " --important")["id"]
ai = f"archive ai-view {oid} --view 走北线"
mine = f"archive my-view {oid} --view 走南线"
show = f"archive show {oid}"
diff = f"archive differences {oid} --differences 长度不同"
verify = f"archive verify {oid} --evidence 实测北线短"
conclude = f"archive conclude {oid} --reason 北线更短 --applies-when 晴天 --stops-when 下雨"
check("AI must go first", refuses(mine + " --source 笔记") and refuses(ai))
check("blank source refused", refuses(ai + " --source ' '"))
ack = run(ai + " --source 地图")
check("no sealed content or source in acknowledgement", "北线" not in str(ack) and "地图" not in str(ack))
check("sealed even in JSON", refuses(show) and refuses(show, plain=True) and not run("archive find 北线"))
check("cannot rewrite AI or skip own view", refuses(ai + " --source 片段") and refuses(diff + " --source 记录"))
check("own source required", refuses(mine))
run(mine + " --source 笔记")
o = run(show)
check("both views revealed together", o["ai_view"] == "走北线" and o["my_view"] == "走南线")
check("order enforced after unsealing", refuses(mine + " --source 文档") and refuses(verify + " --source 测量"))
check("difference needs a source", refuses(diff))
run(diff + " --source 对照")
check("verification and source required", refuses(conclude + " --source 结论") and refuses(verify))
run(verify + " --source 实验")
check("conclusion needs source and both boundaries",
      refuses(conclude) and refuses(conclude.replace("晴天", "''") + " --source 记录")
      and refuses(conclude.replace("下雨", "''") + " --source 记录"))
advance(48)
run(conclude + " --source 实验 --source 对照")
hit, = run("archive find 路径 北线")
check("find reason, date, scope and sources", hit["reason"] == "北线更短" and hit["date"] == "2027-01-06"
      and hit["applies_when"] == "晴天" and hit["stops_when"] == "下雨"
      and len(hit["sources"]) == 6 and hit["sources"]["reason"] == ["实验", "对照"])
check("readable answer", all(word in run("archive find 路径", plain=True)
                          for word in ("更短", "晴天", "下雨", "2027-01-06", "实验")))
check("no rewrites, unrelated or cross-world matches", refuses(conclude + " --source 文档")
      and not run("archive find 南北极") and not run("archive find 路径", "life") and refuses(show, "life"))
finish()
