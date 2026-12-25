#!/usr/bin/python3
"""Exercise apply with fake bots and readings, rendering every notice through feishu-push --dry-run."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[2]
tmp = tempfile.TemporaryDirectory()
home = Path(tmp.name)
os.environ.update(HOME=tmp.name, XDG_STATE_HOME=tmp.name, TZ="Asia/Singapore",
                  PARTNER_FAKE=str(home / "outbox"), PARTNER_STATE=str(home / "partner"))
time.tzset()
loader = importlib.machinery.SourceFileLoader("model_policy", str(root / "bin/model-policy"))
mp = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(mp)
mp.READINGS, mp.STATE, mp.AGY_CACHE = (home / f for f in ("usage", "state", "agy"))
mp.WORKER_HITS, mp.OUTAGE, mp.RUNS = home / "hits", home / "outage", home / "no-runs"
mp.queue_early = Mock(return_value=0)
mp.refusals = Mock(return_value=[])
mp.wake = Mock(return_value=True)
mp.fp_mod().quiet_now = lambda now: False
now = time.mktime(time.strptime("2026-12-21 10:00", "%Y-%m-%d %H:%M"))
reset = now + 3 * 86400 - 3600
names = ["Assistant", "DigitalSurgery", "TeleSurgery", "CUHK-Assistant", "MedAir-Assistant", "Mail-Assistant",
         "Juan-Assistant", "Social-Assistant"]
bad = []


def check(label, ok):
    print("PASS" if ok else "FAIL", label)
    if not ok:
        bad.append(label)


def apply(state, tiers, fable=None, week=None, agy=None, errors=None, cli=""):
    mp.STATE.write_text(json.dumps(state))
    mp.READINGS.write_text(json.dumps({"series": {"local|claude|default|fableWeekly": {"points": fable},
                                                 "local|claude|default|weekly": week}}))
    mp.AGY_CACHE.write_text(json.dumps({"at": now, "usage": agy}))
    fleet = {}
    for name, tier in zip(names, tiers):
        agent, launch = mp.LAUNCH.get(tier, (None, None))
        fleet[name] = dict(id=name, name=name, folder=name, agent=agent, launch=launch)
    mp.bots = lambda: [dict(b) for b in fleet.values()]

    def update(method, params):
        assert method == "bots.update"
        name = params["botId"]
        error = (errors or {}).get(name)
        if isinstance(error, Exception):
            raise error
        if error != "unchanged":
            fleet[name].update(params["updates"])

    mp.orca_rpc = update
    mp.push = Mock(return_value=True)
    with patch.object(sys, "argv", ["model-policy", "apply"]), patch.object(time, "time", return_value=now), \
            patch.object(subprocess, "run", return_value=Mock(stdout=cli)) as run, patch.object(sys, "stderr"):
        rc = mp.main()
    assert rc == int(bool(errors))
    assert run.call_count == int(bool(cli)), "card must not start an extra quota collection"
    mp.push.assert_called_once()
    args = mp.push.call_args.args[0]
    assert args[:4] == ["--as", "assistant", "--to", "dm"]
    result = subprocess.run([root / "bin/feishu-push", "--dry-run", *args], check=True,
                            text=True, capture_output=True, timeout=10)
    card = json.loads(result.stdout)
    bot = mp.fp_mod().BOTS["assistant"]
    assert mp.fp_mod().card_allowed(bot, bot["chats"]["dm"], card)
    title = card["header"]["title"]["content"]
    body = card["body"]["elements"][0]["content"]
    assert title == ("模型切换还没完成" if errors else "助手默认模型已切换")
    assert body == args[args.index("--text") + 1] and "#" not in body and "|" not in body
    assert not (home / "outbox").exists()
    if "--show" in sys.argv:
        print(title, body, sep="\n")
    return body


gemini = {"5h": [67, now + 3600], "week": [38, reset]}
text = apply({}, ["fable"] * 3, [[now, 96, reset]], [[now, 59, reset]], gemini)
check("downgrade shows actual source without state, threshold and return time",
      "Claude Fable 5.2 → Claude Opus 5.6" in text and "已用 96%，达到 95%" in text
      and "预计 12-24 09:00 自动切回 Fable" in text)
check("Claude used and both Gemini balances rendered as remaining",
      all(s in text for s in ("Fable 本周剩 4%", "Claude 总周额度剩 41%", "AGY 5 小时剩 67% · 12-21 11:00 重置",
                              "AGY 本周剩 38%", "Codex 暂无额度读数")))
check("every verified assistant listed", "成功（3）Assistant、DigitalSurgery、TeleSurgery" in text and "失败" not in text)

past = now - 3600
text = apply({"tier": "opus", "until": past}, ["opus"] * 3, [[past - 1, 98, past]], [[now, 3, reset]], gemini)
check("reset returns to Fable without a fictitious new balance or future return",
      "Claude Opus 5.6 → Claude Fable 5.2" in text and "额度已在 12-21 09:00 重置" in text
      and "Fable 本周已于 12-21 09:00 重置" in text and "预计" not in text)

text = apply({"tier": "opus"}, ["opus", "fable", "opus"], [[now, None]], [[now, 97, reset]],
             errors={"DigitalSurgery": RuntimeError("permission denied\n" + "x" * 140000), "TeleSurgery": "unchanged"},
             cli="Gemini\tFive Hour\tbad\nGemini\tWeekly\t12%\n")
check("verified successes separate from RPC error and unconfirmed move",
      "成功（1）Assistant" in text and "失败（2）" in text and "DigitalSurgery（更新权限不足）" in text
      and "TeleSurgery（复查未确认新模型）" in text and "xxx" not in text)
check("a malformed quota window does not obscure the others",
      "Fable 本周暂无读数" in text and "AGY 5 小时暂无读数" in text and "AGY 本周剩 12% · 重置时间未知" in text)
check("partial switch retains the previous tier and retry target", json.loads(mp.STATE.read_text())["move_target"] == "agy")

text = apply({"tier": "agy", "until": reset}, ["agy"], cli="\n")
check("failed collection explains fallback without claiming exhaustion",
      "AGY（Gemini 4 Carbon） → Codex" in text and "未读到 AGY 额度" in text and "额度也不够" not in text)
text = apply({"tier": "opus"}, ["opus"] * 8, week=[[now, 99, reset]], agy={"5h": [4, now + 3600]})
check("Claude and AGY low together, all eight names fit the card",
      "Claude 总周额度已用 99%" in text and "AGY 剩余额度低于 5%" in text
      and "成功（8）" + "、".join(names) in text)
text = apply({"tier": "codex", "until": reset, "why": "AGY 额度也不够"}, ["codex"], agy=gemini)
check("AGY recovery supersedes old failure reason", "AGY 剩余额度已恢复" in text and "也不够" not in text)
text = apply({"tier": "opus"}, [None], [[now, 25, None]])
check("unknown source and recovery without reset time", "未知模型 → Claude Fable 5.2" in text and "低于 90%" in text)
text = apply({}, ["fable"], [[now - 600, 82], [now, 90]], errors={"Assistant": TimeoutError()})
check("projected exhaustion and no verified changes", "预计 15 分钟内用完" in text and "成功（0）" in text
      and "Assistant（更新超时）" in text)
# 2026-12-23: the quota came back a day before its reset time
locked = {"tier": "agy", "until": reset, "why": "Claude 额度用完（12-20 10:44 被拒）",
          "locks": {"claude": {"at": now - 86400, "until": reset}}}
text = apply(locked, ["agy"] * 8, [[now - 1800, 0, reset]], [[now - 1800, 0, reset]], gemini)
check("early return to Fable: transition, measured reason, no future return, all eight",
      "AGY（Gemini 4 Carbon） → Claude Fable 5.2" in text and "Claude 总周额度已用比例降至 0%，低于 90% 恢复线" in text
      and "预计" not in text and "Claude 总周额度剩 100% · 12-24 09:00 重置" in text
      and "成功（8）" + "、".join(names) in text)
text = apply(locked, ["agy"] * 8, [[now - 1800, 98, reset]], [[now - 1800, 10, reset]], gemini)
check("Claude back, Fable still out: Opus, both reasons in full, return time",
      "AGY（Gemini 4 Carbon） → Claude Opus 5.6" in text and "Claude 周额度回到 10%，Fable 周额度已用 98%，达到 95% 切换线" in text
      and "预计 12-24 09:00 自动切回 Fable" in text and "…" not in text and "成功（8）" in text)
sys.exit(bool(bad))
