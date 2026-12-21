# 伙伴核心：对象、规则和模块约定

`bin/partner <area> <command>` 是唯一入口。规则都是固定代码，不靠模型；bot 只负责理解和起草。

## Contracts（写模块的人必须遵守）

- One file per module: `lib/partnerlib/<area>.py`, first docstring line = one-line summary, `register(sub)` adds an
  argparse parser `<area>` whose commands set `run=lambda a: …`. Stdlib only, Python 3.12+. Tests in
  `tests/automation/test_partner_<area>.py` in the PASS/FAIL style of `test_partner_state.py`.
- All state goes through `state.Store(world, actor)`; time only through `state.now()`; a rule that says no raises
  `state.Refused("中文原因")`. Never open the DB files directly, never call `time.time()`.
- Every outside action (Feishu, calendar, HTTP, SSH) goes through `state.once(...)` with a stable dedup key, and its
  `do()` starts with `if state.fake("<kind>", …): return True, "fake"`. Tests never touch the network.
- Text Neal sees is plain short Chinese (title ≤24 chars, one line ≤60), no internal ids unless he must type them.
- `--json` on every read command prints a JSON list/object, one line.
- Modules may import `state` and the functions listed here from each other, nothing else:

| module | functions others may use |
|---|---|
| work | `turn_items(world) -> [{id,title,why,world}]` orders waiting for Neal |
| commit | `mine(world) -> [...]`, `due(world, until) -> [...]` commitments whose turn is Neal's / to review |
| decide | `level(world, kind) -> 1..4`, `record(world, kind, what, recommended, options) -> id`, `choose(id, choice)` |
| windows | `busy(start, end) -> [(start,end,why,reachable)]`, `reachable(t) -> bool`, `next_gap(t) -> (start,end)` |
| modes | `current() -> {"name","until","now","defer"}` |
| gate | `offer(world, key, text, *, kind, bot, urgent=False, closes=None, prep_min=0, cost=None) -> "now"|"held"|"dropped"` |
| egress | `check(text, audience, sources=()) -> [problems]` (empty = may go out) |
| deadlines | `upcoming(until) -> [{key,title,at,world,source}]` |

Worlds: `company` 公司, `study` 学业, `life` 生活. Content never moves between worlds; an overview shown only to
Neal may read all three and is never stored in any of them.
