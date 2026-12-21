#!/bin/bash
# partner-core review/apply: only the reviewed commit, only merged files, no symlinks, new devices need
# --devices, shared-skill links only when their list changed. Sandbox HOME with a local bare "GitHub".
set -u
HERE=$(cd "$(dirname "$0")/../.." && pwd)
PC=$HERE/bin/partner-core
S=$(mktemp -d); mkdir -p $S/home; export HOME=$S/home
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@x GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@x
mkdir -p $HOME/.orca/bots/assistant $HOME/Dropbox/Xianghui/AI-Config $HOME/.claude $HOME/.codex
echo "soul v1" > $HOME/.orca/bots/assistant/SOUL.md; echo "profile" > $HOME/Dropbox/Xianghui/AI-Config/PROFILE.md
echo "claude rules" > $HOME/.claude/CLAUDE.md; echo "PRIVATE KEY MATERIAL" > $HOME/private.txt
git init -q --bare -b main $S/origin.git
git init -q -b main $HOME/partner; git -C $HOME/partner remote add origin $S/origin.git
touch $HOME/partner/README.md $HOME/partner/CHANGELOG.md; git -C $HOME/partner add -A; git -C $HOME/partner commit -qm init
python3 $PC sync >/dev/null
git clone -q $S/origin.git $S/laptop
lap() { git -C $S/laptop "$@"; }
pass() { if eval "$2"; then echo "PASS $1"; else echo "FAIL $1"; fi; }

echo "soul v2" > $S/laptop/assistants/assistant/SOUL.md; lap commit -qam "soul v2"; lap push -q
out=$(python3 $PC apply --yes 2>&1); pass "apply without review refused" '[[ "$out" == *"还没看过"* ]]'
python3 $PC review >/dev/null
echo "soul v3 sneaked" > $S/laptop/assistants/assistant/SOUL.md; lap commit -qam "sneak"; lap push -q
out=$(python3 $PC apply --yes 2>&1); pass "new commit after review → refused" '[[ "$out" == *"不一样"* ]] && grep -q "soul v1" $HOME/.orca/bots/assistant/SOUL.md'
python3 $PC review >/dev/null
rm $HOME/Dropbox/Xianghui/AI-Config/PROFILE.md   # vanished live file; repo keeps it
out=$(python3 $PC apply --yes 2>&1); pass "reviewed version applies" 'grep -q "soul v3" $HOME/.orca/bots/assistant/SOUL.md'
pass "unmerged vanished file NOT resurrected" '[ ! -e $HOME/Dropbox/Xianghui/AI-Config/PROFILE.md ]'
out=$(python3 $PC apply --yes 2>&1); pass "approval used once" '[[ "$out" == *"还没看过"* ]]'

lap pull -q --no-rebase; mkdir -p $S/laptop/assistants/assistant/skills/x; ln -s $HOME/private.txt $S/laptop/assistants/assistant/skills/x/notes.md
lap add -A; lap commit -qm "skill with link"; lap push -q
r=$(python3 $PC review 2>&1); pass "review flags symlink" '[[ "$r" == *"符号链接"* ]]'
out=$(python3 $PC apply --yes 2>&1); pass "apply refuses symlink" '[[ "$out" == *"符号链接"* ]] && [ ! -e $HOME/.orca/bots/assistant/skills/x/notes.md ]'
lap rm -q -r assistants/assistant/skills/x; lap commit -qm "drop link"; lap push -q

mkdir -p $S/laptop/secrets; echo "age1qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq # 设备 evil-laptop" > $S/laptop/secrets/recipients.txt
lap add -A; lap commit -qm "add device"; lap push -q
r=$(python3 $PC review 2>&1); pass "review warns new device" '[[ "$r" == *"evil-laptop"* && "$r" == *"--devices"* ]]'
out=$(python3 $PC apply --yes 2>&1); pass "apply without --devices refused" '[[ "$out" == *"--devices"* ]] && [ ! -e $HOME/partner/secrets/recipients.txt ]'
python3 $PC review >/dev/null
out=$(python3 $PC apply --yes --devices 2>&1); pass "apply --devices merges" '[ -e $HOME/partner/secrets/recipients.txt ]' || echo "$out"

ln -s $HOME/private.txt $HOME/partner/zz-link.md
python3 $PC sync >/dev/null 2>&1
D="$HOME/Dropbox/Xianghui/AI伙伴/核心规则（只读副本）"
pass "Dropbox export skips links" '[ -d "$D" ] && [ ! -e "$D/zz-link.md" ] && ! grep -rq "PRIVATE KEY" "$D"'
# --- second review: shared-skill links ---
mkdir -p $HOME/shared/skillA $HOME/.orca/bots/assistant/skills; echo s > $HOME/shared/skillA/SKILL.md
ln -s $HOME/shared/skillA $HOME/.orca/bots/assistant/skills/skillA
python3 $PC sync >/dev/null 2>&1
pass "skills.txt records the shared link" 'grep -q skillA $HOME/partner/assistants/assistant/skills.txt'
lap pull -q --no-rebase 2>/dev/null
rm $HOME/.orca/bots/assistant/skills/skillA       # Neal removed the link on purpose (sync not yet run)
echo "laptop rules v2" > $S/laptop/rules/claude-global.md; lap commit -qam "rules only"; lap push -q
python3 $PC review >/dev/null; python3 $PC apply --yes >/dev/null 2>&1
pass "unrelated merge does not recreate a removed shared link" '[ ! -e $HOME/.orca/bots/assistant/skills/skillA ] && grep -q "laptop rules v2" $HOME/.claude/CLAUDE.md'
lap pull -q --no-rebase 2>/dev/null
printf 'evil\t~/../../etc\n' >> $S/laptop/assistants/assistant/skills.txt; lap add -A; lap commit -qam "evil link"; lap push -q
python3 $PC review >/dev/null; out=$(python3 $PC apply --yes 2>&1)
pass "link pointing outside home is skipped" '[ ! -e $HOME/.orca/bots/assistant/skills/evil ] && [[ "$out" == *"outside the home"* ]]'
# --- rollback to a published version ---
python3 $PC sync --no-push >/dev/null 2>&1; git -C $HOME/partner tag v2.4
echo "soul v9, a rule Neal regrets" > $HOME/.orca/bots/assistant/SOUL.md
mkdir -p $HOME/.orca/bots/assistant/skills/newskill; echo n > $HOME/.orca/bots/assistant/skills/newskill/SKILL.md
out=$(python3 $PC rollback v2.4 2>&1); pass "rollback without --yes changes nothing" 'grep -q regrets $HOME/.orca/bots/assistant/SOUL.md'
out=$(python3 $PC rollback v9.9 --yes 2>&1); pass "rollback to an unknown version refused" '[[ "$out" == *"没有这个版本"* ]]'
out=$(python3 $PC rollback v2.4 --yes 2>&1)
pass "rollback puts the live rule back" '! grep -q regrets $HOME/.orca/bots/assistant/SOUL.md && grep -q "soul v" $HOME/.orca/bots/assistant/SOUL.md'
pass "rollback removes a skill added since" '[ ! -e $HOME/.orca/bots/assistant/skills/newskill/SKILL.md ]'
pass "the regretted rule is still in the history" 'git -C $HOME/partner log --all -p -- assistants/assistant/SOUL.md | grep -q regrets'
