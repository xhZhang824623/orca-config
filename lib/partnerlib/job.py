"""总管的事项单：每个要求从收到到有结果，一件不混、一件不丢、只报一次

  job take --world W --name 发票 --quote '…' --who @WHO@ [--eta 10m] [--brief TEXT|@FILE]
            one line per request, also when one message holds several. bg: a background worker starts right away
  job receipt                      the one short reply for everything taken or changed since the last receipt
  job amend [REF] --quote '…' [--change]    Neal added something (or, with --change, changed his mind) halfway
  job stop [REF] --quote '…'       「停掉那个」: without REF it works only when one job is open; else it lists them
  job told REF                     the assistant doing it has been told about the addition / change / stop
  job wait REF --for '…'           it now waits for Neal;  job go REF: it goes on;  job eta REF 30m: new estimate
  job back REF --text '…'          a result came in from whoever did it: check it before telling Neal
  job end REF --as done|notdone --checked '…' [--text '…']   the only way to report a result, and only once
  job list [--json]                「在忙什么」: everything open, then what ended today
  job check                        timer: wakes the assistant for jobs that went quiet or came back unread
REF is the job's name or id. Names of open jobs differ, so a name always means one job.
"""
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import roster, state

ROOT = Path(__file__).resolve().parents[2]
# who a request can go to: the front desk itself, a background worker, or any other bot of Neal's (config/bots.json)
WHO = {"me": "我来办", "bg": "后台在办", **{k: f"交给 {name}" for k, name in roster.hand_over().items()}}
__doc__ = __doc__.replace("@WHO@", "|".join(WHO))
OPEN = ("doing", "waiting", "stopping", "checking")
WORD = {"doing": "在办", "waiting": "等你", "stopping": "正在停", "checking": "有结果了，我在核对",
        "done": "做完了", "notdone": "没做完", "stopped": "停了"}
SLACK, HOUR = 15 * 60, 3600


def minutes(raw):
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m?)?", raw or "")
    if not m or not (m[1] or m[2]):
        raise state.Refused("预计时间写成 10m、2h 或 1h30m")
    return int(m[1] or 0) * 60 + int(m[2] or 0)


def about(n):
    return f"约 {n} 分钟" if n < 60 else f"约 {n / 60:.1f} 小时".replace(".0 ", " ")


def everything(status=None):
    out = []
    for w in state.WORLDS:
        with state.Store(w, "job") as s:
            out += s.find("job", status)
    return sorted(out, key=lambda j: j["created"])


def titles(jobs):
    return "、".join(f"「{j['title']}」" for j in jobs)


def pick(ref=None):
    """The one open job meant. Never a guess: with several candidates the caller has to ask Neal one question."""
    jobs = everything(OPEN)
    if ref:
        hit = [j for j in jobs if ref in (j["id"], j["title"])]
        if len(hit) == 1:
            return hit[0]
        ended = [j for j in everything() if ref in (j["id"], j["title"]) and j["status"] not in OPEN]
        if ended:
            j = ended[-1]
            raise state.Refused(f"「{j['title']}」{hm(j['ended'])} 已经{WORD[j['status']]}、告诉过 Neal 了，不再报第二次。"
                                "他又有新要求就用 job take 另开一件")
        raise state.Refused(f"没有这件在办的事：{ref}。" + (f"在办的有 {titles(jobs)}" if jobs else "现在没有在办的事"))
    if len(jobs) == 1:
        return jobs[0]
    raise state.Refused("现在没有在办的事" if not jobs else f"在办的有 {titles(jobs)}，分不清是哪件：问 Neal 一句，不要猜")


def write(j, action, **changes):
    with state.Store(j["world"], "job") as s:
        cur = s.get(j["id"])
        if action in ("change","add","back","done","notdone","stopped","told"):
            if cur["rev"]!=j["rev"]:
                raise state.Stale("事项已经更新，重读后再操作")
            branches=s.find("branch",job=j["id"])
            if action in ("done","stopped") and any(b["status"] not in ("stopped","done") for b in branches):
                raise state.Refused("先核验各分支的交付或停止凭据")
            if action in ("change","add"):
                for b in branches:
                    if b["status"] not in ("done","stopped","stopping"):
                        s.update(b,"requirement",version=b["version"]+1,instruction=changes["changes"][-1]["quote"],
                                 status="changed",proof=None)
        return s.update(cur, action, **changes)


def hm(t):
    return time.strftime("%H:%M" if state.now() - t < 72000 else "%m-%d %H:%M", time.localtime(t))


def need_quote(q):
    if not (q or "").strip():
        raise state.Refused("要附上 Neal 的原话")
    return q.strip()


def folder(j):
    base = Path(os.environ.get("PARTNER_JOBS") or Path.home() / "dev/scratch")
    return base / f"{time.strftime('%Y%m%d', time.localtime(j['created']))}-{re.sub(r'[^0-9A-Za-z一-鿿-]+', '-', j['title'])}-{j['id'][-4:]}"


def take(world, name, quote, who, eta=None, brief=None):
    name = name.strip()
    if not 2 <= len(name) <= 16:
        raise state.Refused("事情的名字写 2 到 16 个字，Neal 一看就知道是哪件，比如「发票」「视频进度条」")
    if who not in WHO:
        raise state.Refused(f"交给谁写成 {'、'.join(WHO)} 之一")
    need_quote(quote)
    mins = minutes(eta) if eta else None
    if who == "me" and (mins is None or mins > 2):
        raise state.Refused("主对话只做 2 分钟以内的事，要随时能听 Neal 说话。更久的用 --who bg，或交给项目助手")
    if who == "bg" and not (brief or "").strip():
        raise state.Refused("后台执行的人看不到这个对话：用 --brief 写清背景、要什么、做到哪算完")
    same = [j for j in everything(OPEN) if j["title"] == name]
    if same:
        raise state.Refused(f"已经有一件「{name}」在办。是补充就用 job amend；真是另一件事，换个分得开的名字")
    with state.Store(world, "job") as s:
        if any(x["title"] == name for x in s.find("job",OPEN)):
            raise state.Refused("其他入口已经登记，请继续原事项")
        j = s.add("job", name, "doing", who=who, quote=quote.strip(), eta=mins and state.now() + mins * 60, mins=mins,
                  say=["new"], untold=[], moved=state.now())
    if who == "bg":
        d = folder(j)
        d.mkdir(parents=True, exist_ok=True)
        (d / "BRIEF.md").write_text(f"# {name}\n\nNeal 的原话：{quote.strip()}\n\n{brief.strip()}\n")
        j = write(j, "start", dir=str(d))
        launch(j)
    return j


def receipt():
    """What Neal reads first: each thing understood, who does it, how long. Then it counts as said."""
    news, changed = [], []
    for j in everything():
        say = j.get("say") or []
        if not say:
            continue
        if "new" in say and j["status"] in OPEN:
            news.append(f"**{j['title']}**：{WHO[j['who']]}" + (f"，{about(j['mins'])}" if j.get("mins") else ""))
        for x in say:
            if x != "new":
                changed.append(f"**{j['title']}**：{x}")
        write(j, "said", say=[])
    if len(news) == 1 and not changed:
        return "收到。" + news[0]
    lines = ([f"收到 {len(news)} 件："] if len(news) > 1 else ["收到："] if news else [])
    return "\n".join(lines + [f"{i}. {n}" if len(news) > 1 else n for i, n in enumerate(news, 1)] + changed)


def amend(ref, quote, change=False):
    j, quote = pick(ref), need_quote(quote)
    if j["status"] == "stopping":
        raise state.Refused(f"「{j['title']}」正在停。Neal 又想做，先等它停下，再用 job take 重开")
    word = "改成" if change else "加上"
    j = write(j, "change" if change else "add", status="doing", back=None, moved=state.now(),
              changes=[*j.get("changes", []), {"at": state.now(), "quote": quote, "change": change}],
              say=[*j.get("say", []), f"{word}「{quote[:40]}」"],
              untold=[*j.get("untold", []), quote] if j["who"] != "me" else [])
    if j["who"] == "bg":
        launch(j)                    # a worker that already finished starts again with the addition
    return j


def stop(ref, quote):
    j = pick(ref)
    need_quote(quote)
    if j["who"] == "me":
        return finish(j, "stopped", text="按你说的停了")
    with state.Store(j["world"],"job") as s:
        obj=s.get(j["id"])
        if obj["status"] not in OPEN or obj["status"]=="stopping":
            return obj
        for b in s.find("branch", job=obj["id"]):
            if b["status"] not in ("done","stopped","stopping"):
                s.update(b,"stop",status="stopping",version=b["version"]+1,instruction=quote)
        return s.update(obj,"stop",status="stopping",moved=state.now(),stop_quote=quote,
                        untold=[*obj.get("untold", []), "停下"])


def finish(j, status, **data):
    return write(j, status, status=status, ended=state.now(), untold=[], say=[], **data)


def told(ref):
    j = pick(ref)
    if j["who"] == "bg":
        raise state.Refused("后台执行的人会自己收到，不用转告")
    if j["status"] == "stopping":
        with state.Store(j["world"],"job") as s:
            if any(b["status"] not in ("done","stopped") for b in s.find("branch",job=j["id"])):
                raise state.Refused("原执行者尚未核实停止")
        return finish(j, "stopped", text="已让对方停下")
    return write(j, "told", untold=[], moved=state.now())


def end(ref, how, checked, text=None):
    j = pick(ref)
    if how not in ("done", "notdone"):
        raise state.Refused("结果只有 done（做完了）和 notdone（没做完）")
    if j["status"] == "stopping":
        raise state.Refused(f"Neal 让停「{j['title']}」：停下后说「停了」，不报成做完")
    if how == "done" and j.get("untold"):
        raise state.Refused(f"Neal 中途说的「{j['untold'][-1][:30]}」还没让执行的人知道，这个结果不算数")
    if how == "done" and not (checked or "").strip():
        raise state.Refused("先自己核对结果，用 --checked 写怎么核对的")
    if how == "notdone" and not (text or "").strip():
        raise state.Refused("没做完要用 --text 写原因和下一步")
    return finish(j, how, checked=checked, text=text)


def line(j):
    extra = {"waiting": f"：{j.get('need')}", "doing": f"，预计 {hm(j['eta'])}" if j.get("eta") else ""}.get(j["status"], "")
    late = "，比预计晚了" if j["status"] == "doing" and j.get("eta") and state.now() > j["eta"] else ""
    return f"**{j['title']}**：{WORD[j['status']]}{extra}{late}" + (f"（{WHO[j['who']]}）" if j["who"] != "me" and j["status"] == "doing" else "")


def listing():
    jobs = everything()
    going = [j for j in jobs if j["status"] in OPEN]
    today = time.strftime("%F", time.localtime(state.now()))
    ended = [j for j in jobs if j["status"] not in OPEN and time.strftime("%F", time.localtime(j["ended"])) == today]
    return sorted(going, key=lambda j: j["status"] != "waiting"), ended


def show(a):
    going, ended = listing()
    if a.json:
        print(json.dumps({"open": going, "ended": ended}, ensure_ascii=False))
        return
    print("\n".join(line(j) for j in going) or "现在没有在办的事。")
    if ended:
        print("今天结束的：" + "、".join(f"{j['title']}（{WORD[j['status']]}）" for j in ended))


# --- the background worker: one process per job, started outside the chat

def wake(text):
    """Put a note in the Assistant's own chat (not Feishu)."""
    if state.fake("wake", bot="assistant", text=text):
        return True
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("needs_you_relay", str(ROOT / "bin/needs-you-relay"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("needs_you_relay", loader))
    loader.exec_module(mod)
    return mod.tell("assistant", text)


def launch(j):
    if state.fake("worker", job=j["id"], name=j["title"]):
        return
    unit = f"partner-job-{j['id']}"
    if subprocess.run(["systemctl", "--user", "is-active", "-q", unit]).returncode == 0:
        return                       # still running: it picks the change up by itself
    subprocess.run(["systemd-run", "--user", "--collect", "-q", f"--unit={unit}", "--property=MemoryMax=6G",
                    f"--setenv=PATH={os.environ['PATH']}", str(ROOT / "bin/partner"), "job", "work", j["id"]], check=True)


def agent(out, prompt, excluded=()):
    """The model that has quota now, as decided by model-policy. Files in its folder only: anything that leaves this
    machine (sending, deleting, publishing) stays with the Assistant, after checking."""
    if os.environ.get("PARTNER_JOB_AGENT"):
        return [os.environ["PARTNER_JOB_AGENT"], str(out), prompt]
    policy = str(ROOT / "bin/model-policy")
    tier = subprocess.check_output([policy, "tier"], text=True, timeout=10).strip()
    if tier in ("fable", "opus") and "claude" not in excluded:
        model, effort = subprocess.run([policy, "pick"], capture_output=True, text=True, timeout=120).stdout.split()
        return ["claude", "-p", prompt, "--model", model, "--effort", effort, "--permission-mode", "acceptEdits",
                "--allowedTools", "WebSearch,WebFetch,Bash(python3:*),Bash(ls:*),Bash(rg:*)"]
    if "agy" not in excluded and (tier != "codex" or "codex" in excluded):
        model = subprocess.check_output([policy, "pick", "antigravity"], text=True, timeout=75).strip()
    else:
        model = "codex"
    if model and model != "codex":
        return ["agy", "-p", prompt, "--model", model, "--mode", "accept-edits", "--sandbox", "--print-timeout", "0s"]
    if "codex" in excluded:
        return None
    return ["codex", "exec", "--skip-git-repo-check", "-s", "workspace-write", "-c", "sandbox_workspace_write.network_access=true", prompt]


def get(oid):
    for w in state.WORLDS:
        with state.Store(w, "job") as s:
            for j in s.find("job"):
                if j["id"] == oid:
                    return j
    raise state.Refused(f"没有这件事：{oid}")


def kill(p):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
            p.wait(10)
            return
        except subprocess.TimeoutExpired:
            continue
        except ProcessLookupError:
            return


LIMIT = re.compile(r"^(?:error: )?(?:you(?:'ve| have) hit your (?:\w+ )?(?:usage )?limit|"
                   r"individual quota reached|antigravity hit its usage limit|usage limit reached)\b", re.I | re.M)


def work(oid, poll=2.0):
    d = Path(get(oid)["dir"])
    with (d / ".worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        return _work(oid, poll)


def _work(oid, poll):
    """Run the worker until its result covers everything Neal said. An addition is worked in after the current pass; a
    change of mind or a stop ends the pass at once."""
    j = get(oid)
    d = Path(j["dir"])
    fails = 0
    while True:
        j = get(oid)
        if j["status"] == "stopping":
            finish(j, "stopped", text="已停下")
            wake(f"「{j['title']}」已经停下。告诉 Neal 一句：停了，做到哪、留了什么（在 {d}）。")
            return
        if j["status"] != "doing":
            return
        seen = len(j.get("changes", []))
        said = "\n".join(f"- {'改主意' if c['change'] else '补充'}：{c['quote']}" for c in j.get("changes", []))
        (d / "CHANGES.md").write_text(said or "（没有）")
        result = d / "RESULT.md"
        if result.exists():
            result.replace(d / "PREVIOUS.md")
        prompt = (f"你是 Neal 的总管派的后台执行者。读 {d}/BRIEF.md 和 {d}/CHANGES.md（后说的优先），在 {d} 里把事做完。"
                  "先核对目录里已有的进度及 PREVIOUS.md（若有），保留有用产出，不重复执行已完成的操作。"
                  "只在这个文件夹里写文件；不发消息、不删别处的东西、不提交、不付款，需要这些就写在结果里由总管做。"
                  "不要提问：拿不准就选最稳妥的做法并写明。"
                  f"最后把结果写进 {result}：先一句结论，再列产出文件的完整路径、你怎么核对的、没做成的和原因。用中文。")
        excluded = j.get("excluded", [])
        cmd = agent(result, prompt, excluded)
        if not cmd:
            with state.Store(j["world"], "job") as store:
                cur = store.get(oid)
                if cur["status"] != "doing":
                    continue
                store.update(cur, "blocked", status="checking", back="", moved=state.now())
            wake(f"「{j['title']}」可用模型均已耗尽，未恢复。立即说明阻塞并检查替补，保留原任务和目录。")
            return
        with state.Store(j["world"], "job") as store:
            cur = store.get(oid)
            if cur["status"] != "doing" or len(cur.get("changes", [])) != seen:
                continue
            j = store.update(cur, "pass", untold=[], pid=os.getpid(), moved=state.now())
        limited = False
        with (d / "worker.log").open("a+b") as log:
            start = log.tell()
            p = subprocess.Popen(cmd, cwd=d, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
            again = False
            while True:
                running = p.poll() is None
                if running:
                    time.sleep(poll)
                j = get(oid)
                fresh = j.get("changes", [])[seen:]
                if j["status"] != "doing" or any(c["change"] for c in fresh):
                    kill(p)
                    again = j["status"] == "doing"
                    break
                # Only this pass's output. A historical limit must never cancel a later pass.
                end = os.fstat(log.fileno()).st_size
                tail = os.pread(log.fileno(), min(end - start, 4096), max(start, end - 4096))
                if LIMIT.search(tail.decode(errors="replace")) and (p.poll() != 0):
                    limited = True
                    if p.poll() is None:
                        kill(p)
                    break
                if not running:
                    break
        j = get(oid)
        if j["status"] != "doing":
            continue                 # settled at the top of the loop
        if limited:
            provider = Path(cmd[0]).name
            write(j, "quota", excluded=[*excluded, provider], interrupted=j.get("interrupted") or state.now())
            if provider not in excluded:
                continue
        if again or len(j.get("changes", [])) > seen:
            continue
        good = p.returncode == 0 and result.is_file() and result.read_text().strip()
        if not good and fails < 1:
            fails += 1
            continue
        with state.Store(j["world"], "job") as s:        # one transaction: an addition lands before it or after it
            cur = s.get(oid)
            if len(cur.get("changes", [])) > seen or cur["status"] != "doing":
                continue
            s.update(cur, "back", status="checking", back=str(result) if good else "", moved=state.now(), excluded=[], interrupted=None)
        wake(f"「{j['title']}」后台" + (f"做完了，结果在 {result}。先自己核对，再用 job end 报给 Neal，只报一次。" if good else
             f"没做成，日志在 {d}/worker.log。查清原因，换办法，或用 job end --as notdone 告诉 Neal。"))
        if get(oid)["status"] != "doing":
            return


def check():
    """Nothing disappears: a job that went quiet, was never acknowledged, or came back unread wakes the Assistant once."""
    now, bad = state.now(), []
    for j in everything(("doing", "stopping")):
        if j["who"] == "bg":
            launch(j)                # does nothing while it runs; brings it back after a crash or a reboot
    if time.localtime(now).tm_hour >= 23 or time.localtime(now).tm_hour < 8:
        return bad
    for j in everything(OPEN):
        quiet = now - j["moved"]
        why = ""
        if j["status"] == "checking" and quiet > SLACK:
            why = "有结果了，还没核对、没告诉 Neal"
        elif j["status"] == "stopping" and quiet > 600:
            why = "Neal 让停，还没停下来"
        elif j.get("untold") and quiet > 600:
            why = "Neal 中途说的还没告诉执行的人"
        elif j["status"] == "doing" and now > (j.get("eta") or j["moved"] + 2 * HOUR) + SLACK and quiet > SLACK:
            why = "过了预计时间，没有新消息"
        if why and j.get("nudged") != why:
            bad.append((j, why))
    if bad and wake("这些事要你跟一下，查清后更新或收尾（job list 看全部）：" + "；".join(f"「{j['title']}」{w}" for j, w in bad)):
        for j, w in bad:
            with state.Store(j["world"], "job") as s:
                s.update(s.get(j["id"]), "nudge", nudged=w)
    return bad


def moved(ref, action, **changes):
    return write(pick(ref), action, moved=state.now(), nudged=None, **changes)


def set_eta(ref, raw):
    n = minutes(raw)
    return moved(ref, "eta", mins=n, eta=state.now() + n * 60)


def back(ref, text):
    j = pick(ref)
    if j["status"] == "stopping":
        raise state.Refused(f"Neal 已经让停「{j['title']}」，这个结果不报成做完")
    return moved(j["id"], "back", status="checking", back=text)


def register(sub):
    p = sub.add_parser("job", help=__doc__.splitlines()[0]).add_subparsers(dest="cmd", required=True)
    t = p.add_parser("take")
    for f in ("world", "name", "quote", "who"):
        t.add_argument(f"--{f}", required=True)
    t.add_argument("--eta")
    t.add_argument("--brief")

    def taken(x):
        brief = Path(x.brief[1:]).read_text() if (x.brief or "").startswith("@") else x.brief
        j = take(x.world, x.name, x.quote, x.who, x.eta, brief)
        print(f"{j['id']}　{j['title']}：{WHO[j['who']]}。都记下后跑 job receipt，把那段话回给 Neal")
    t.set_defaults(run=taken)
    p.add_parser("receipt").set_defaults(run=lambda x: print(receipt() or "没有新的要说"))
    m = p.add_parser("amend")
    m.add_argument("ref", nargs="?")
    m.add_argument("--quote", required=True)
    m.add_argument("--change", action="store_true")

    def amended(x):
        j = amend(x.ref, x.quote, x.change)
        print(f"「{j['title']}」记下了。" + ("现在转告对方，再跑 job told。" if j["who"] not in ("me", "bg") else ""))
    m.set_defaults(run=amended)
    st = p.add_parser("stop")
    st.add_argument("ref", nargs="?")
    st.add_argument("--quote", required=True)

    def stopped(x):
        j = stop(x.ref, x.quote)
        print(f"「{j['title']}」" + ("停了。" if j["status"] == "stopped" else "正在停，停下会叫你。" if j["who"] == "bg" else "现在让对方停下，再跑 job told。"))
    st.set_defaults(run=stopped)
    for name, fn in (("told", lambda x: told(x.ref)), ("go", lambda x: moved(x.ref, "go", status="doing", need=None))):
        q = p.add_parser(name)
        q.add_argument("ref")
        q.set_defaults(run=lambda x, fn=fn: print(line(fn(x))))
    w = p.add_parser("wait")
    w.add_argument("ref")
    w.add_argument("--for", dest="need", required=True)

    def waits(x):
        j = pick(x.ref)
        if j["status"] == "stopping" or (j["who"] == "bg" and j["status"] == "doing"):
            raise state.Refused("它还在跑：等它的结果，或先 job stop")
        print(line(moved(j["id"], "wait", status="waiting", need=x.need)))
    w.set_defaults(run=waits)
    e = p.add_parser("eta")
    e.add_argument("ref")
    e.add_argument("time")
    e.set_defaults(run=lambda x: print(line(set_eta(x.ref, x.time))))
    b = p.add_parser("back")
    b.add_argument("ref")
    b.add_argument("--text", required=True)
    b.set_defaults(run=lambda x: print(line(back(x.ref, x.text))))
    f = p.add_parser("end")
    f.add_argument("ref")
    f.add_argument("--as", dest="how", required=True)
    f.add_argument("--checked")
    f.add_argument("--text")

    def ended(x):
        j = end(x.ref, x.how, x.checked, x.text)
        print(f"可以告诉 Neal 了，只说这一次，开头写「**{j['title']}**：{WORD[j['status']]}」。他刚发了飞书消息：直接回复；否则："
              f"feishu-push --as assistant --title '{j['title']}：{WORD[j['status']]}' --text '…'")
    f.set_defaults(run=ended)
    li = p.add_parser("list")
    li.add_argument("--json", action="store_true")
    li.set_defaults(run=show)
    p.add_parser("check").set_defaults(run=lambda x: print("\n".join(f"{j['title']}：{w}" for j, w in check()) or "都有着落"))
    r = p.add_parser("work")
    r.add_argument("id")
    r.set_defaults(run=lambda x: work(x.id))
