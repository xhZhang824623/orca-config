#!/usr/bin/python3
"""Only local stubs are executable on the child PATH. Never resolve the desktop's screen reader."""
import json
import sqlite3
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

BIN = Path(__file__).resolve().parents[2] / "bin"
failures = []


def check(name, condition, info=""):
    print("PASS" if condition else "FAIL", name, "" if condition else info)
    if not condition:
        failures.append(name)


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    shim = home / ".config/orca/linux-orca-cli-shim/orca"
    shim.parent.mkdir(parents=True)
    for path in (shim, home / "orca"):
        path.write_text('#!/bin/sh\necho "$0 $*"\n')
        path.chmod(0o700)

    def worker():
        return subprocess.run([sys.executable, str(BIN / "worker-start"), "--agent", "codex"],
                              env=dict(HOME=tmp, PATH=tmp), text=True, capture_output=True)

    result = worker()
    check("worker uses explicit shim", result.returncode == 0 and
          result.stdout.strip() == str(shim) + " orchestration worker-start --agent codex")

    # 2026-12-25: every launch, also into an existing chat, uses a model that still has quota.
    policy = home / "bin/model-policy"
    policy.parent.mkdir()
    for name in ("worker-start", "orca-answer"):
        (home / "bin" / name).write_text((BIN / name).read_text())
    (home / "lib").symlink_to(BIN.parent / "lib")
    policy.write_text("""#!/bin/sh
case "$1 $2" in
 "pick worker") [ -n "$BEST" ] || exit 3; echo "$BEST";; "pick antigravity") echo "$AGY";; "locked ") echo "$LOCKED";; status*) echo "antigravity: 3% left";;
esac
""")
    policy.chmod(0o700)
    (home / "bin/orca-rpc").write_text("""#!/usr/bin/python3
import json, os, sys
p = json.loads(sys.argv[2])
open(os.environ["HOME"] + "/rpc", "a").write(f"{sys.argv[1]} {p['key']}={p['value']}\\n")
print(json.dumps({"ok": True, "result": {"ok": os.environ["SET"] == "yes", "value": {"options": {p["key"]: p["value"]}}}}))
""")
    (home / "bin/orca-rpc").chmod(0o700)
    with sqlite3.connect(home / ".config/orca/orchestration.db") as db:
        db.executescript("""CREATE TABLE dispatch_contexts(id, assignee_handle, assignee_orca_session_id);
          CREATE TABLE worker_dispatches(dispatch_id, worktree_id, start_options);
          INSERT INTO dispatch_contexts VALUES ('d1','h1','s1'),('d2','h2','s2'),('d3','h3','gone'),('d4','h4','s4');
          INSERT INTO worker_dispatches VALUES ('d1','repo::/w','{"launch":{"effective":{"agent":"claude"}}}'),
            ('d2','folder:f','{}'),('d4','repo::/w4','{}'),
            ('d3','repo::/w3','{"launch":{"effective":{"agent":"claude"}},"runtime":{"model":"claude-fable-5-2"}}');""")
    with sqlite3.connect(home / ".config/orca/agent-session-domain.db") as db:
        db.execute("CREATE TABLE agent_session_records(session_id, record_json)")
        for sid, provider, model in (("s1", "claude", "claude-fable-5-2"), ("s2", "antigravity", "gemini-4-carbon"),
                                     ("s4", "codex", "gpt-6.3-astra")):
            db.execute("INSERT INTO agent_session_records VALUES (?,?)", (sid, json.dumps(
                {"provider": provider, "options": {"model": model, "effort": "high"}, "lease": {"runtimeFence": 1}}, separators=(",", ":"))))

    def start(*args, best="claude claude-opus-5-6 high", locked="fable", agy="gemini-4-carbon-high", can_set="yes"):
        (home / "rpc").unlink(missing_ok=True)
        r = subprocess.run([sys.executable, str(home / "bin/worker-start"), *args], text=True, capture_output=True,
                           env=dict(HOME=tmp, PATH="/usr/bin:/bin", BEST=best, LOCKED=locked, AGY=agy, SET=can_set))
        rpc = (home / "rpc").read_text().split("\n")[:-1] if (home / "rpc").exists() else []
        return r.returncode, r.stdout.strip().partition(" orchestration worker-start ")[2], rpc, r.stderr

    opus = "--agent claude --model claude-opus-5-6 --effort high"
    check("new Claude worker: the policy model", start("--agent", "claude")[1] == opus)
    check("an alias is replaced, a given effort kept", start("--agent", "claude", "--model", "opus", "--effort", "low")[1]
          == "--agent claude --model claude-opus-5-6 --effort low")
    check("a full id that is out of quota is overridden", start("--agent", "claude", "--model", "claude-fable-5-2")[1] == opus)
    check("a full id with quota is kept", start("--agent", "claude", "--model", "claude-opus-5-6")[1] == opus
          and start("--agent", "claude", "--model", "claude-fable-5-2", locked="")[1]
          == "--agent claude --model claude-fable-5-2 --effort high")
    code, cmd, _, err = start("--agent", "claude", "--spec", "a b", locked="claude", best="antigravity gemini-4-carbon-high -")
    check("no Claude quota at all: the next agent, and it says so", cmd ==
          "--spec a b --agent antigravity --model gemini-4-carbon-high" and "out of quota" in err)
    check("... down to Codex on its own default", start("--agent", "claude", locked="claude", best="codex - -")[1] == "--agent codex")
    check("a retry without --agent does not carry the old model over", start("--task", "t", "--retry-of", "d1")[1]
          == "--task t --retry-of d1 " + opus)
    code, cmd, rpc, _ = start("--terminal", "h1")
    check("reused chat: switched to the policy model, conversation kept", cmd == "--terminal h1"
          and rpc == ["agentSession.setOption model=claude-opus-5-6"], (cmd, rpc))
    code, cmd, rpc, _ = start("--terminal", "h1", best="claude claude-fable-5-2 high", locked="")
    check("reused chat already on it: nothing to change", cmd == "--terminal h1" and not rpc)
    check("reused chat out of quota that can't be switched: fresh worker in the same workspace",
          start("--terminal", "h1", can_set="no")[1] == "--worktree id:repo::/w " + opus)
    check("same for a terminal agent without a chat", start("--terminal", "h3")[1] == "--worktree id:repo::/w3 " + opus)
    check("it can't be switched but has quota: reused as it is", start("--terminal", "h3", locked="")[1] == "--terminal h3")
    check("reused Claude chat, no Claude quota: the next agent", start("--terminal", "h1", locked="claude", best="codex - -")[1]
          == "--worktree id:repo::/w --agent codex")
    code, cmd, rpc, _ = start("--terminal", "h2", agy="gemini-4-neon-xhigh")
    check("reused Antigravity chat: set to the policy model", cmd == "--terminal h2" and rpc ==
          ["agentSession.setOption model=gemini-4-neon", "agentSession.setOption effort=xhigh"], rpc)
    code, cmd, _, err = start("--agent", "antigravity", agy="codex")
    check("Antigravity out: the best model left, with a warning about reviews", cmd == opus and "不算另一家审查" in err, err)
    check("a reused Antigravity chat too, in its workspace", start("--terminal", "h2", agy="codex")[1]
          == "--worktree folder:f " + opus and start("--agent", "antigravity")[1] == "--agent antigravity --model gemini-4-carbon-high")
    check("Codex out: the best model left, new or reused", start("--agent", "codex", locked="codex")[1] == opus
          and start("--terminal", "h4", locked="codex")[1] == "--worktree id:repo::/w4 " + opus)
    code, cmd, _, err = start("--agent", "codex", locked="codex", best="")
    check("nothing left: exit 3, nothing started", code == 3 and not cmd and "nothing can take over" in err, err)

    # 2026-12-25: 「高风险和疑难 Bug 用 xhigh」; what Neal names for a task wins while it has quota
    xhigh = "--agent claude --model claude-opus-5-6 --effort xhigh"
    check("high risk and hard bugs: xhigh, and Orca never sees --risk", start("--agent", "claude", "--risk", "high")[1]
          == xhigh and start("--agent", "claude", "--risk", "hard_bug")[1] == xhigh
          and start("--agent", "claude", "--risk", "medium")[1] == opus)
    check("an unknown risk is refused", start("--agent", "claude", "--risk", "hgih")[0] != 0)
    check("an explicit effort beats the risk", start("--agent", "claude", "--risk", "high", "--effort", "max")[1]
          == "--agent claude --model claude-opus-5-6 --effort max")
    check("a named model out of quota: the best one left keeps the requested effort", start("--agent", "claude", "--model",
          "claude-fable-5-2", "--effort", "xhigh")[1] == xhigh)
    code, cmd, _, err = start("--agent", "claude", "--effort", "xhigh", locked="claude", best="codex - -")
    check("an agent without that effort says so", cmd == "--agent codex" and "xhigh is not available" in err, err)
    code, cmd, rpc, _ = start("--terminal", "h1", "--risk", "high")
    check("a reused chat gets the effort too", cmd == "--terminal h1" and rpc[-1].endswith("effort=xhigh"), (cmd, rpc))
    sys.path.insert(0, str(BIN.parent / "lib"))
    import os
    os.environ.update(HOME=tmp, PARTNER_STATE=str(home / "partner"))
    from partnerlib import state
    with state.Store("company", "ds") as st:
        order = st.add("order", "权限改造", "doing", risk="high", require_cross=True, executor="claude", reviewer="agy")
    (home / "spec.md").write_text(f"按工单 {order['id']} 做")
    picks = home / "picks"
    policy.write_text(policy.read_text().replace("#!/bin/sh", f'#!/bin/sh\necho "$*" >> {picks}', 1))
    env, real_run = os.environ, subprocess.run
    subprocess.run = lambda *a, env=None, **k: real_run(*a, env=dict(env, PARTNER_STATE=str(home / "partner")), **k)
    check("the risk is read from the order named in the instructions", start("--agent", "claude", "--spec-file",
          str(home / "spec.md"))[1] == f"--spec-file {home}/spec.md " + xhigh)
    start("--agent", "antigravity", "--spec-file", str(home / "spec.md"), agy="codex")
    check("a reviewer Neal asked for is never replaced by the author's family", "pick worker --not claude" in picks.read_text(),
          picks.read_text())
    subprocess.run = real_run
    check("reused Codex chat or unknown terminal: unchanged", start("--terminal", "h4")[1] == "--terminal h4"
          and start("--terminal", "nobody")[1] == "--terminal nobody")

    shim.unlink()
    result = worker()
    check("missing shim fails closed", result.returncode != 0 and "shim" in result.stderr and not result.stdout)

    lint = runpy.run_path(str(BIN / "selfcheck"))["run_lint"]
    lint.__globals__["BIN"] = home
    (home / "mixed").write_text('#!/usr/bin/python3\n# linux-orca-cli-shim\n'
                                'subprocess.run(["orca", "version"])\nos.execvp("orca", args)\n')
    check("lint checks each call, even alongside a shim", len(lint()) == 2)

    # Exercise just the settings export. No access to real profile data or backup destinations.
    (home / "out").mkdir()
    export = runpy.run_path(str(BIN / "backup-orca"))["orca_settings"]
    db_path = home / "profile.db"
    with sqlite3.connect(db_path) as db:
        db.execute("create table profile_state_documents(domain, payload)")
        db.execute("insert into profile_state_documents values ('bots', '[]')")
    calls = []
    export.__globals__.update(HOME=home, DEST=home / "out", PROFILE_DB=db_path,
                              sh=lambda args: calls.append(args) or "{}", lark_profiles=lambda p: None)
    export()
    check("backup lists automations only through explicit shim",
          calls == [[str(shim), "automations", "list", "--json"]])

sys.exit(bool(failures))
