#!/bin/bash
# task-relay: no round while the agent (or its transcript) is busy, one round when quiet, none after
# TASK COMPLETE / done, and none for a task marked done while another round runs. Sandbox HOME, stub agent.
set -u
HERE=$(cd "$(dirname "$0")/../.." && pwd)
export TR=$HERE/bin/task-relay
S=$(mktemp -d); mkdir -p $S/home $S/work; export HOME=$S/home
cat > $S/agent.sh <<'A'
#!/bin/bash
# stub Codex: record that it ran and whether the relaying marker existed
ls $HOME/.local/state/task-relay/*.relaying >/dev/null 2>&1 && echo "marker-present" >> $S_LOG || echo "marker-missing" >> $S_LOG
echo "ran" >> $S_LOG
A
chmod +x $S/agent.sh; export TASK_RELAY_AGENT=$S/agent.sh S_LOG=$S/agent.log; touch $S/agent.log
echo "brief" > $S/brief.md; echo "j" > $S/journal.md; echo "t" > $S/transcript.jsonl
pass() { if eval "$2"; then echo "PASS $1"; else echo "FAIL $1"; fi; }
old() { touch -d "-$1 minutes" "$2"; }
python3 $TR add night --journal $S/journal.md --brief $S/brief.md --cwd $S/work --until $(( $(date +%s) + 7200 )) --watch $S/transcript.jsonl >/dev/null
echo '{"type":"user","message":{"content":"You have hit your limit"}}' > "$S/transcript.jsonl"
python3 "$TR" check >/dev/null
pass "quoted limit in user message ignored" '[ ! -s "$S/agent.log" ]'
sleep 0.05
echo '{"type":"assistant","message":{"model":"<synthetic>","content":[{"text":"You have hit your limit"}]}}' >> "$S/transcript.jsonl"
python3 "$TR" check >/dev/null
python3 "$TR" check >/dev/null
pass "explicit final quota error takes one round without the quiet wait" '[ "$(grep -c ran "$S/agent.log")" = 1 ]'
: > "$S/agent.log"
echo 'next' >> "$S/transcript.jsonl"
old 40 $S/journal.md; old 1 $S/transcript.jsonl
python3 $TR check >/dev/null; pass "quiet journal but transcript busy → no round" '[ ! -s $S/agent.log ]'
old 40 $S/transcript.jsonl; old 40 $S/journal.md
python3 $TR check >/dev/null; pass "both quiet → one round, marker present during it" 'grep -q marker-present $S/agent.log && [ $(grep -c ran $S/agent.log) = 1 ]'
pass "marker removed after round" '! ls $HOME/.local/state/task-relay/*.relaying 2>/dev/null'
echo "TASK COMPLETE" >> $S/journal.md; old 40 $S/journal.md
python3 $TR check | grep -q finished; pass "TASK COMPLETE → removed, no round" '[ $(grep -c ran $S/agent.log) = 1 ] && [ -z "$(python3 $TR list)" ]'
python3 $TR add t2 --journal $S/journal.md --brief $S/brief.md --cwd $S/work --until 23:59 >/dev/null; python3 $TR done t2 >/dev/null
pass "done command" '[ -z "$(python3 $TR list)" ]'
# --- second review #9: done while another task's round runs ---
cat > $S/agent2.sh <<'A'
#!/bin/bash
echo "ran $*" >> $S_LOG
python3 $TR done b >/dev/null
A
chmod +x $S/agent2.sh; export TASK_RELAY_AGENT=$S/agent2.sh; : > $S/agent.log
echo j > $S/ja.md; echo j > $S/jb.md
python3 $TR add a --journal $S/ja.md --brief $S/brief.md --cwd $S/work --until $(( $(date +%s) + 7200 )) >/dev/null
python3 $TR add b --journal $S/jb.md --brief $S/brief.md --cwd $S/work --until $(( $(date +%s) + 7200 )) >/dev/null
old 40 $S/ja.md; old 40 $S/jb.md
python3 $TR check >/dev/null
pass "#9 task marked done during an earlier round gets no round" '[ $(grep -c ran $S/agent.log) = 1 ] && grep -q "ja.md" $S/agent.log'

# Replace an expired registration after check has enumerated it.
cat > $S/agent3.sh <<'A'
#!/bin/bash
python3 "$TR" add b --journal "$TEST_DIR/jb.md" --brief "$TEST_DIR/brief.md" --cwd "$TEST_DIR/work" --until $(( $(date +%s) + 7200 ))
exit 7
A
chmod +x $S/agent3.sh; export TASK_RELAY_AGENT=$S/agent3.sh TEST_DIR=$S
echo fresh > $S/jb.md
python3 "$TR" add b --journal $S/jb.md --brief $S/brief.md --cwd $S/work --until 1600000000 >/dev/null
old 40 $S/ja.md
python3 "$TR" check >/dev/null
pass "new registration survives expired predecessor" 'python3 "$TR" list | grep -q "^b[[:space:]]"'
pass "failed round recorded separately" 'tail -1 "$HOME/.local/state/partner-events.jsonl" | grep -q relay-round-failed'

# 2026-12-25: a failed round's output is kept (the rounds only said "exit 1").
printf '#!/bin/bash\necho "half an answer"; echo "usage limit reached" >&2; exit 1\n' > $S/agent4.sh; chmod +x $S/agent4.sh
export TASK_RELAY_AGENT=$S/agent4.sh; E=$HOME/.local/state/task-relay/a-last.err
old 40 $S/ja.md; python3 "$TR" check >/dev/null
pass "failed round keeps stdout and stderr" 'grep -q "exit 1" $E && grep -q "usage limit reached" $E && grep -q "half an answer" $E'
pass "only its owner can read it" '[ "$(stat -c %a $E)" = 600 ]'
printf '#!/bin/bash\necho fine\n' > $S/agent4.sh
old 40 $S/ja.md; python3 "$TR" check >/dev/null
pass "a good round leaves the last failure alone" 'grep -q "usage limit reached" $E'
