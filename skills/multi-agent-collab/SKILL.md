---
name: multi-agent-collab
description: 项目开发经理的多 Agent 协作剧本：按风险等级定协作模式，按角色分配表（agent-roles.yaml）给 Claude / Codex / Antigravity 派角色和模型。默认作者自测、经理核对后交主人拍板，不派另一家审查；主人明确要求时才组织方案会审、交叉审、对抗测试；另有分模块、赛马，汇总裁决审查意见，并记录成绩。开发经理接到需求或 Bug、要派 worker 之前使用。
---

# 多 Agent 协作剧本

机制细节（worker-start、ask/reply、worker_done、恢复流程）以 Orca 自带的 `orchestration` skill 为准；本剧本只规定**怎么分工、怎么协作、怎么裁决、怎么记录**。仓库自己的规则（CLAUDE.md / AGENTS.md / .claude/commands/）始终优先。

## 0. 两份共享文件

- 角色分配表（只读，唯一来源）：`/home/nealzhang/orca/projects/Orca环境搭建/config/agent-roles.yaml`
- 成绩记录（只追加）：`/home/nealzhang/.orca/scorecard/<bot 名小写>.jsonl`

角色分配表**只能由主人在决策卡上选择后修改**。我可以在月度复盘时提出修改建议，不能自己改。

## 0.5 默认不派另一家审查（主人 2026-12-23 定）

- 默认只派 author（以及 fixer、shipper；疑难 Bug 的 racer 照常）：作者自测、跑全量测试，我核对 diff、用例和 CI 后交主人拍板。不因为没有另一家审查而卡住。
- 只有两种情况才按表里的 `on_request` 派另一家：主人明确说让另一家审查（`on_request.review`：reviewer、adversary），或主人让几家一起出方案（`on_request.plans`：planner、plan_review）。
- **高风险开工前先请示主人**：「这件事要不要找两家审查？」主人说要，就按 `high.on_request.review` 派两个不同家族的审查者；主人说不要，就按默认走。把主人的原话写进计划，不自己决定加或不加。

## 1. 定风险等级

按 `assignments` 的四档判断：`low` / `medium` / `high` / `hard_bug`。

- 依据：改动范围、是否涉及权限/数据安全/数据库迁移/存量兼容红线、是否用户可见主流程、根因是否明确。
- 在计划里写一行：「风险：medium，因为……」。
- 拿不准就按高一档处理，或出决策卡让主人选。

## 2. 解析角色 → agent/模型

逐个角色按表取候选：

- `pick: one` 取第一个可用；`pick: all` 全派；`pick: rotate` 在候选里轮换——查成绩记录里该角色上一次用的是谁，这次换另一个。
- **派 worker 一律用 `/home/nealzhang/orca/projects/Orca环境搭建/bin/worker-start`**（参数和 `orca orchestration worker-start` 完全一样），它按角色分配表自动补模型，不要自己加 `--model`/`--effort`。**高风险加 `--risk high`，疑难 Bug 加 `--risk hard_bug`**（Claude 用 xhigh，其余 high）；有工单的在任务说明里写工单号（or-…），风险和「要求另一家审查」会从工单读。主人给这个任务指定了模型或强度，才显式写 `--model`/`--effort`。任何一家没额度，都从 Fable → Opus → Antigravity → Codex 里取现在能用的最好的，并在输出里说明；一个都没有时退出码 3：
  - `--agent claude`：补上当前能用的最好模型（Fable 5.2；Fable 锁着时是 Opus 5.6）。显式写的 `--model` 有额度才保留。跑到一半撞额度的由 `quota-recovery` 停掉并选好模型，你会收到【额度中断，请马上运行这条命令】，立刻原样运行，别的不用做。
  - `--agent codex`：不加，用 Codex 自己的默认。
  - `--agent antigravity`：补上 `model-policy pick antigravity` 的结果（Gemini 剩余 ≥20% 是 `gemini-4-carbon-high`，5–20% 是 `gemini-4-neon-xhigh`）。剩不到 5% 或刚被拒时换别的：审查类任务说明里要有工单号，脚本才不会换成写代码的那一家；输出说「不算另一家审查」就停掉它改派 `--agent codex`。主人要了两家审查的高风险需要两个不同家族审查者时，不能用 Codex 顶两份，等 Gemini 额度重置或出决策卡问 Neal；赛马就少一路。用 Carbon 启动失败就加 `--model gemini-4-neon-xhigh` 重派一次。Antigravity 永远不用 Claude 模型。
- 逐条检查 `constraints`：派了审查者时，作者 ≠ 审查者（agent 和模型家族都不能相同）；主人要了两家审查的高风险，至少 2 个不同家族的审查者；trial 不担任 author/fixer/shipper。
- 某个 agent 启动失败（额度、限流、未登录）：按 `orchestration` skill 的恢复流程处理，换同角色的下一个候选，并在汇报里说明。

计划里每个任务写成：`T3 审查 [codex/默认] ← 表 medium.on_request.review.reviewer（主人要求另一家审查；rotate，上次是 antigravity）`。

## 3. 五种协作模式

### ① 方案会审（主人让几家一起出方案时）
1. `orca orchestration run-create --objective "<需求>"`
2. 为每个 planner 建任务并派发，任务说明里写明「独立完成，不参考其他方案」，产出方案文档（影响面、拆分、接口约定、风险、回退）。
3. plan_review 任务依赖两份方案（`--deps`），对比评审，指出各自漏洞。
4. 我整理成对比表，`gate-create` 挂在实现任务上，同时给主人发决策卡；主人选择后 `gate-resolve`，实现任务才开始。

### ② 主写 + 交叉审（主人要求另一家审查时；默认只有第 1 步，作者交付后我核对再交主人）
1. author 在新工作区实现并同步用例，完成后 `worker_done`，附分支名。
2. reviewer 在基于作者分支的新工作区里审查（`--worktree new-top-level --repo id:<repo> --base-branch <作者分支>`），**只读不改**。任务说明给：需求原文、作者的分支、审查重点、问题分级要求（严重 / 一般 / 不影响运行时）。不给作者的思路，也不给其他审查者的意见。
3. 进入第 4 节「裁决」，然后让 fixer（原作者）一次修完。

### ③ 分模块协作（high、跨模块）
1. 方案阶段先定**接口约定**，写进任务说明。
2. 建需求主分支；每个模块的作者在基于主分支的子分支上开发。
3. 我把子分支合进主分支（只做合并，冲突交给相关作者解决），整体只走一次 `/ship`（仓库规定一个需求一个 MR）。
4. 主人要求另一家审查时才交叉审：每个作者审另一个作者的模块，再加表里 `on_request.review` 的独立审查者。

### ④ 对抗测试（主人要求另一家审查、且逻辑复杂或边界多时）
- adversary 只拿到需求和接口约定，**拿不到实现**；先写反例用例，再拉作者分支来跑。
- 跑出的失败按审查发现处理：是实现错了还是用例理解错了，由我裁决。

### ⑤ 赛马（hard_bug）
- 每个 racer 一个工作区，独立排查；交付根因、修复方案和证据（复现用例由红变绿）。
- 我比较之后选一个方案或者组合几个方案，选中的走正常交付；没选中的工作区释放。
- 根因结论差异大、选不出来时，出决策卡。

## 3.5 本地运行环境（槽位）

大多数任务靠 CI 判定，不需要本地栈。只有需要本地起服务验证的任务，才通过 `slot-lease` 临时租一个槽位：

- 工具：`/home/nealzhang/orca/projects/Orca环境搭建/bin/slot-lease`，在 worker 自己的工作区里执行。
- profile：`tests`（只跑 `./run-tests.sh`，默认）/ `backend`（加刷库，用真实数据复现）/ `full`（再加 `npm ci`，可用 `./start-dev.sh -f` 在页面上验证）。按需要选最轻的。
- 全机同时最多 2 个活跃槽位。`acquire` 返回退出码 3 表示满了：worker 先做不需要本地栈的部分，或者 `ask` 经理；经理决定排队或请另一个 worker 先归还。
- **用完必须 `slot-lease release`**。worker 在 `worker_done` 之前归还；任务说明里写明这一条。
- 子仓：任何需要子仓内容的任务，先执行 `slot-lease prep`（从主检出本地引用初始化，几秒钟）。`acquire` 会自动执行它。
- `slot-lease status` 查看谁占着槽位；工作区被删掉后遗留的槽位，下次 `acquire` 或 `slot-lease reap` 会自动回收。
- 不要手动执行 `init-slot.sh` 或自己挑序号，统一走 `slot-lease`，否则会再次出现序号重复。
- **删除工作区之前必须先 release。** 槽位运行时，数据库文件属主是 root，Orca 删除工作区会卡在一半（worktree 登记已删、目录还在）。万一发生，每小时的 `slot-lease-reap` 定时任务会拆掉槽位并补完目录删除。
- PG 18：主栈是 PG 18，`slot-lease` 会自动给槽位用本地派生镜像 `postgres:18-slot`（只改了 PGDATA 以适配仓库 compose 的挂载布局），不需要手动处理。

## 4. 裁决审查意见

所有审查意见先到我这里，**不让 agent 之间直接争论**。

1. 合并去重，逐条判定：**采纳 / 驳回 / 记下一批**（不影响运行时的一律记下一批，不为它重推）。每条写一句理由。
2. 同一族的问题按 `/ship` 的「按族修复」规则：先画出条件矩阵，再一起修。
3. 审查者之间有实质分歧、而且我裁决不了的，出决策卡。
4. 采纳的意见一次性 `send` 给 fixer；修完后，原审查者针对这些修改再审一轮。**最多 2 轮**，超过就停下，给主人决策卡。

## 5. 交付

shipper 按仓库 `/ship` 执行（默认模式）。终审、合并、热修、UAT/PROD 一律走 `SOUL.md` 里的决策卡规则。

## 6. 记录成绩（每个 worker 任务结束时追加一行 JSON）

```json
{"ts":"2026-12-14T16:00:00+08:00","bot":"digitalsurgery","project":"sentireecosystemcontainer",
 "run":"<run_id>","task":"<task_id>","risk":"medium","mode":"②","role":"reviewer",
 "agent":"codex","model":"<实际模型>","author_agent":"claude",
 "outcome":"succeeded","rework_rounds":0,"ci_first_pass":null,
 "findings_total":5,"findings_accepted":3,"findings_rejected":1,"findings_deferred":1,
 "rule_violations":[],"duration_min":18,"notes":"一句话"}
```

- author/fixer/shipper 填 `ci_first_pass`、`rework_rounds`；reviewer/adversary 填 findings 系列字段；不适用的填 null。
- **漏检**：之后修 Bug 时，如果根因源自之前的某个 MR，追加一条 `{"type":"escape","mr":"!<iid>","author_agent":...,"reviewer_agents":[...],"severity":...}`。
- 文件和目录不存在就创建；只追加，不改历史记录。

## 7. 月度复盘

每月第一个工作日（或主人要求时）：按「agent × 模型 × 角色」汇总成绩。任何组合样本 ≥ 10 且差异明显时，给主人发决策卡，建议修改 `agent-roles.yaml`，附数据。样本不够就只报告，不提建议。
