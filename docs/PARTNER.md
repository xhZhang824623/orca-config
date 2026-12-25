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

## 总管同时接到多件事（S9，N14）

每个事项独立登记原话、负责人、预计时间、补充、状态和核对依据。同一句话里的两件事分开建单，同一件事的追加要求更新原单。两分钟以上的工作交后台，主对话保持可用。用 `partner job receipt` 逐项回执，停止对象不明确时先列出候选。每件事保留一张进度卡，核对成果后只报告一次。未完成的结果写明原因和下一步。

## 额度中断后逐路接手（S10，N15）

**从单路首次额度错误到同一任务有新进展，最多 600 秒。** 三级检查各自保留证据。

| 范围 | 触发和动作 | 验收 |
|---|---|---|
| 默认模型、原会话 | `model-policy` 处理默认档和 Claude 拒绝。独立的一分钟巡检读取本机原助手话题及派工中的结构化额度错误，在 AGY、Codex 上被拒的话题换到能用的最好模型接着做。全部没额度时只发一张卡，写明谁先恢复，到点自动继续 | 送达与执行分开记录。原会话要有对应操作的新工具记录或成功答复 |
| 助手派出的多路任务 | 对话以额度拒绝结尾就算已停。`quota-recovery` 每分钟检查，直接停掉它，选好当前能用的最好模型，把写全的命令发给派工的对话，由它在原工作区以原 Task 和 `--retry-of` 启动（Orca 只允许对话自己启动）；登记和接手说明由服务补。5 分钟没启动就告诉 Neal。进程因别的原因退出的，仍由原协调者核实后接手 | 新派工（或原派工）在中断之后有实际工具调用，或工单完成。进度备注、消息送达都不算。更换派工编号不重新计时 |
| 总管本地后台任务 | `job work` 检查本轮额度错误，在同一目录保留部分结果和追加要求，按可用模型接手 | 重新读取当前事项，只有成功退出且有产出才交总管核对 |
| 登记的长任务 | `task-relay` 识别最新的 Claude 合成额度拒绝，提前接力。普通安静仍按该任务原有的间隔判断 | 以日志、交付和实际回执核对，接力标记防止重复接手 |

任务已取消、已完成或已有人接手时不重派。发出了接手指令和用户侧收到通知都不足以认定恢复。原协调者已结束但仍未接手时，三分钟后复查一次。七分钟仍未核实就汇总预警，夜间遵守免打扰。超时如实记录。没有可用替补，或主人要求了两家审查而只剩另一方的家族时，不自动重派。没接上、换了 5 分钟没动静、或派工对话 5 分钟收不到通知，就给 Neal 发飞书卡并记 `resume-failed`。切回首选时不打断正常执行。

用 `bin/quota-recovery scan` 只读检查，`status` 看本地记录，`brief` 看早报摘要。只有 `apply` 会停掉和重派撞额度的 worker、给对话发消息。`drill` 用一次性的「演练」任务走一遍。发布和恢复步骤见 [重建说明](REBUILD.md)。

离线验收由 `tests/automation/test_walkthrough.py`、`test_quota_recovery.py` 和 `test_quota_workers.py` 覆盖。使用模拟时钟、临时助手和模拟工具，包含原话题同时中断、三路并行、接手消息超时、重复巡检、不同工作区、明确取消和没有进展。真实端到端恢复时长须在部署后另行核实。
