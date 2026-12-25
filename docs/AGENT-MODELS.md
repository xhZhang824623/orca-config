# Agent 模型使用与调度策略

> 唯一来源是 `config/agent-roles.yaml`（当前 v8）。本文是它的说明版；两者不一致时以 yaml 为准，改了 yaml 要同步本文。
> 最后更新：2026-12-25（所有人用同一个换模型的环；Codex、AGY 被拒也会记住；高风险和疑难 Bug 用 xhigh）

## 一句话

能用最好的模型就用最好的；额度快用完时自动降一档，不等报错；主人要求另一家审查时，写代码的和审代码的来自不同公司。

## 一、三家 Agent 和各自的模型

| Agent | 干什么 | 默认模型 | 额度紧张时 | 额度来源 | 谁来切 |
|---|---|---|---|---|---|
| **bot 本身**（7 个） | 开发经理、前台、各助理 | Claude Fable 5.2 · high | Opus 5.6 → AGY（Gemini 4 Carbon）→ Codex，见下 | Fable 周额度、Claude 总周额度、`agy usage`、bot 聊天记录里的拒绝 | `model-policy apply`，systemd 定时器每 2 分钟 |
| **Claude worker** | 写代码、修复、发布、出方案、赛马 | Fable 5.2 · high；高风险和疑难 Bug 用 xhigh | Opus 5.6 → AGY → Codex | 同上，加 worker 自己的拒绝 | `bin/worker-start` 派活时选；跑到一半由 `quota-recovery` 换 |
| **Codex** | 审查、对抗测试、第二方案、赛马 | gpt-6.3-astra · xhigh（`~/.codex/config.toml`） | 回到环的顶端：Fable → Opus → AGY | 读不到，靠被拒的记录 | 同上 |
| **Antigravity** | 和 Codex 轮流审查、对抗测试、第二方案、赛马 | Gemini 4 Carbon (High) | Neon (XHigh)；再低就回到环的顶端 | `agy usage` 的 Gemini 额度，加被拒的记录 | 同上 |

7 个 bot：TeleSurgery、DigitalSurgery、Assistant、CUHK-Assistant、MedAir-Assistant、Mail-Assistant、Juan-Assistant。

## 二、动态切换规则

### 一个环，所有人都用（2026-12-25 起）

Neal：「Fable 5.2 → Opus 5.6 → Antigravity（Gemini 4）→ Codex GPT 6.3 Astra —> 能用的最好的？所以应该时刻保持的是一个能用的最小环？」

- 每次选模型或换模型，都从头看：Fable 5.2 → Opus 5.6 → AGY（Carbon，剩余低时 Neon）→ Codex，取第一个现在能用的。Codex 之后回到顶端。原来用什么不影响顺序，bot 和 worker 一样。
- 谁被拒都记住，到重置时间为止；拒绝里没写重置时间就算 1 小时。Codex、AGY 的拒绝记在 `~/.orca/model-policy-workers.json`，来源是 worker 和 bot 对话。`model-policy pick worker`、`bin/worker-start`、bot 的档位都跳过它。
- 唯一的例外：主人要求另一家审查的工单，审查方永远不换成写代码的那一家（`model-policy pick worker --not <家族>`）。没有别家可用就等，并告诉 Neal 原因。没登记进工单的审查程序认不出来，换到 Claude 时会提醒「不算另一家审查」。
- AGY 额度读不到、别的又都用完时，直接试 AGY，不停在那里。
- **全都用完**：给 Neal 发一张飞书卡，写明最先恢复的是哪个、几点。整次断档只发这一张。被打断的对话和 worker 排队等，不限次数，到点自动接着做。

### bot：Fable → Opus → AGY → Codex（2026-12-17 起）

只用两个 Claude 模型：Fable 5.2 和 Opus 5.6（2026-12-25 起替换 Opus 5.5）；Sonnet、Haiku 一律不用。还在 Opus 5.5 上的 bot 算 Opus 档，下次换档时换到 5.6。

| 情况 | bot 用什么 |
|---|---|
| 平时 | Claude · Fable 5.2 · high（bot 一律 high） |
| Fable 周额度 ≥ 95%，或照最近两次读数的趋势 15 分钟内到 100%，或 bot 被拒「hit your Fable limit」 | 还在用 Fable 的 bot 切 Claude · Opus 5.6 · high |
| Claude 总周额度同上，或 bot 被拒「hit your limit」（非 Fable） | 切 Antigravity · Gemini 4 Carbon |
| 该切 AGY，但 Gemini 剩余 < 5% 或 AGY 刚被拒 | 切 Codex（默认模型） |
| 正在用 AGY 或 Codex，它被拒 | 切到环里现在能用的最好的 |
| 额度重置时刻（读数或拒绝消息里的 resets 时间） | **所有** bot 不论当时用什么，一律切回 Claude · Fable 5.2 · high |
| 额度提前恢复：最后一次拒绝或 95%+ 读数之后 10 分钟以上，出现一条低于 90% 的新读数 | 不等重置时刻，立即切回。Claude 总周额度和 Fable 都恢复切 Fable；只有 Claude 总周额度恢复、Fable 仍受限切 Opus |

- 每 2 分钟检查一次。Orca 写读数不规律（12-17 18:58 到 20:39 没有任何读数），所以另外扫 bot 的 Claude 聊天记录，一出现「hit your … limit」就立刻切，这是兜底。bot 在 AGY、Codex 上被拒由 `quota-recovery` 每分钟从 Orca 的对话记录里发现，原对话换到能用的最好模型，接着做被打断的那条消息。
- 提前恢复只认「限额之后」的读数。Orca 最多晚 5 分钟才把读数写进文件，所以文件里最新的一条可能比拒绝还早，这种读数不算（例：10:00 读数 20%，10:05 被拒，之后看到的仍是 10:00 那条，继续留在 AGY）。
- 提前切回后又被拒，照常降档并接手。这把新锁要等读数比被拒时更低（真的重置过）或到重置时刻才解开，避免来回切换。
- Orca 不保证一直在读 Claude 用量。锁定期间如果 Orca 自己的最近一次读取超过 30 分钟，`model-policy` 请 Orca 重读一次（`accounts.list` 带 `refreshProvider`，是对 Anthropic 用量接口的一次 GET，不调用模型、不耗 token），最多每 30 分钟一次。不会为了探测额度去发真实对话。
- 只在换档时动 bot；中间手动改的模型保留到下一次换档。
- 换模型只改变默认选择。新助手先读工作现场、原进度卡和已执行动作。切换提示只报告默认配置，消息送达只报告已请求接手。
- 额度中断按每一路首次失败时间计时，上限 **10 分钟**。原话题由原助手接手，后台派工由 `quota-recovery` 自动换模型接上（见下）。健康的任务继续，用户不用另开话题。详细流程见 [伙伴方案](PARTNER.md)。
- `model-policy` 每两分钟处理默认档和 Claude 的合成拒绝记录，`quota-recovery` 每分钟核对已有话题和当前派工。Gemini 额度读不到时先选 Codex，Codex 也不能用才试 AGY。
- 完整角色和（主人要求时的）独立审查约束始终有效。没有合规替补时标明受阻，超过时限照记超时。

### Claude worker：看 Fable 周额度「已用」

| 情况 | 用什么 |
|---|---|
| Fable 有额度 | Fable 5.2 |
| Fable 锁着 | Opus 5.6 |
| Claude 总额度锁着 | `bin/worker-start` 改派 AGY，AGY 也不够就派 Codex，并在输出里说明 |
| 要派 AGY 或 Codex，但它没额度 | 从环的顶端取能用的最好的，并在输出里说明；一个都没有就退出码 3，写明谁先恢复 |
| 指定的模型正锁着（`--model claude-fable-5-2`），或重派时会沿用旧模型 | 换成上面的结果 |
| 复用已有对话（`--terminal`） | 先把那个对话改成上面的模型，对话内容保留；改不了又没额度，就在同一工作区开新的 |
| 给已结束的 worker 追加消息（`orchestration send --to dispatch:<旧派工>`） | Orca 会用那个对话原来的模型重开它，`send` 没有换模型的参数。所以某个 Claude 模型一上锁，`model-policy` 就把最近 7 天已结束的 worker 对话改成 Opus，额度回来再改回去。正在跑的不碰。2026-12-25 16:41 Tele 的 worker 就是这样用锁着的 Fable 重开、2 秒后撞墙的 |

**思考强度**（Neal 2026-12-25：「高风险和疑难 Bug 用 xhigh，或者我指定了具体的任务要用特殊模式，再特殊对待」）：

- 默认 high。`--risk high` 或 `--risk hard_bug` 用 xhigh；任务说明里写了工单号（or-…）、或任务已登记在工单上时，风险直接从工单读。
- 主人给某个任务指定的模型、强度优先（`--model`、`--effort`）。那个模型没额度就换能用的最好的，保留指定的强度；换到的模型没有这一档会在输出里说明。
- 额度中断换模型时保留这个任务原来在 Claude 上的强度，中间换过 AGY、Codex 也不丢。
- Codex 固定 xhigh，AGY 固定 Carbon High / Neon XHigh。

### worker 撞额度或快撞额度：自动换（2026-12-25 起）

Neal：「不让模型用量阻挡开发任务，任何时候都用当前能用的最好的模型」。`quota-recovery` 每分钟查一次所有本机 worker：

- **撞上了**：对话最后一条是额度拒绝就算已停，不看终端和活动状态。停掉它，用同一个 Task、同一个工作区重派，没提交的文件保留。
- **谁来启动接手的 worker**：Orca 只让派工的对话自己启动，后台服务不能替它（报错 `session_caller_chat_not_declarable`：「a chat is identified only by the Orca session ID its own environment sends」）。所以分两种：
  - 派工的是 bot 的对话（几乎都是这种）：服务停掉旧 worker、选好模型，立刻把一条写全的 `worker-start` 命令发给那个对话，由它运行；接手说明和分支登记由服务补。对话要有空处理这条消息，正在跑很长的命令时会等它跑完。2026-12-25 演练：从撞额度到叫醒对话 3 秒，新派工启动 12 秒，第一次工具调用 15 秒。
  - 派工的本身是 worker（带帮手的开发）：Orca 允许指名，服务直接启动，再通知它。
- **快撞上了**：Fable 或 Claude 总额度一上锁（95%、或照趋势快用完），`model-policy` 就把还在用它的 worker 排队，在两次工具调用之间提前换。空闲或在等回答的不动；派工的对话正忙时也先不动，免得停了没人启动。
- **换成什么**：按上面的环，从顶端取现在能用的最好的，不看原来是哪家。AGY、Codex worker 换到 Claude 时，通知里提醒：如果它在审 Claude 写的代码，这次不算另一家审查。
- **怎样算接上**：新派工（或原派工）在中断后有工具调用。进度备注不算。
- **没接上**：没有模型能启动、换了 5 分钟没动静、派工的对话 5 分钟收不到通知或没运行接手命令，就给 Neal 发飞书卡，之后每 5 分钟再试，12 次后每小时一次，不会停。全部没额度不算失败，见上面的「全都用完」。
- worker 的拒绝也会给 bot 上锁，bot 不用自己再撞一次。

### Antigravity：看 Gemini 额度「剩余」

剩余额度取 Gemini 5 小时额度和周额度里**剩得少**的那个；某个额度的重置时间已过就当作 100%。`agy usage` 的结果缓存 5 分钟。

| Gemini 剩余 | 用什么 | `pick antigravity` 输出 |
|---|---|---|
| ≥ 20% | Gemini 4 Carbon (High)：Gemini 4 里最强 | `gemini-4-carbon-high` |
| 5%–20% | Gemini 4 Neon (XHigh)：接近 Carbon，每个任务约省 32% | `gemini-4-neon-xhigh` |
| < 5%，或刚被拒 | 不派 Antigravity | `codex` |
| 用 Carbon 启动失败（额度/限流） | 用 Neon (XHigh) 重派一次；再失败按「< 5%」处理 | — |

不派 Antigravity 时：

- `bin/worker-start --agent antigravity` 从环的顶端取能用的最好的。审查类任务写明工单号，程序才知道不能换成写代码的那一家；这时会给 Codex。
- 主人要了两家审查的高风险，需要两个不同家族的审查者：Codex 不能顶两份。立即报告缺独立审查者，不能把等待重置当作恢复。
- 疑难 Bug 赛马：少一路，Claude 和 Codex 继续。

Antigravity 里虽然也能选 Claude 模型、Claude 额度也常常充足，但它主要审 Claude 写的代码，**永远不用 Claude 模型**。

### Codex：没有读数，靠被拒的记录

Codex 没有可读的额度，固定用它自己的默认（`~/.codex/config.toml`：gpt-6.3-astra · xhigh）。它被拒一次，所有人就跳过它，到重置时间（没写就 1 小时）为止。别的原因启动失败，按 `orchestration` 的恢复流程换同角色的下一个候选，并在汇报里说明。

### 为什么这样选

- Fable 5.2 是最强的 Claude 模型；Opus 5.6 是额度用完后的最强替补。
- Gemini 4 三个系列：Carbon 推理最重、最强；Neon 居中、更省；Hydrogen 最快最轻，不用于审查。Carbon 最高档就是 High（没有 XHigh）。
- 切换点设在额度用完之前（95% 或照趋势 15 分钟内用完、Gemini 剩 5%），因为读数有延迟，等到报错再切会让正在跑的活中断；报错兜底只用来补漏。
- 趋势最多只往最后一次读数之后推 15 分钟，再加 15 分钟的提前量。读数更旧、照趋势又会用完时，先让 Orca 重读一次用量（不花 token），不直接换。起因：12-24 02:33（68%）和 12-25 02:40（76%）把 10 分钟的涨幅推了 5 个小时，所有 bot 白换到 Opus 8 分钟。

## 三、按风险分工

默认（2026-12-23 起）：作者自测、跑全量测试，经理核对 diff、用例和 CI 后交主人拍板，不派另一家审查。下表「主人要求时」一栏只在主人明确说让另一家审查、或让几家一起出方案时才用；高风险开工前先问主人要不要两家审查。

| 风险 | 例子 | 写代码 | 默认审查 | 主人要求时 | 其他角色 |
|---|---|---|---|---|---|
| 低 | 小 Bug、文案、样式 | Claude | 只用 `/ship` 自带审查 | — | — |
| 中 | 普通功能、多文件修改 | Claude | 作者自测 + 经理核对 | Codex / Antigravity 轮流审 | 修复、发布同作者 |
| 高 | 大需求、权限/数据安全、数据迁移、兼容红线 | Claude（主人要求时分模块可加第二作者） | 开工前先问主人要不要两家审；他说不要就作者自测 + 经理核对 | 审查：Codex **和** Antigravity 都审，Codex/Antigravity 轮流写对抗用例；出方案：Claude 和 Codex/Antigravity 之一各出一份，另一个评审 | 修复、发布同作者 |
| 疑难 Bug | 原因不明 | Claude、Codex、Antigravity 各自并行排查 | — | — | Claude 发布胜出的修复 |

`rotate` = 查成绩记录里这个角色上次是谁，这次换另一个。

## 四、硬约束（任何调整都不能违反）

1. 派了审查者时，作者和审查者不能是同一个 agent。
2. 作者和审查者的模型不能来自同一公司（Claude 写的代码不能由跑 Claude 模型的任何 agent 审）。
3. 默认不派另一家的审查者或对手；只有主人明确要求另一家审查、或让几家一起出方案时才派（2026-12-23 起）。高风险开工前必须先问主人要不要两家审查，他说要，就至少 2 个来自不同公司的审查者。
4. 试用（trial）的 agent/模型不当作者、修复者、发布者，审查意见只做对照。
5. 合并、热修、`/ship auto`、UAT/PROD 一律由 Neal 在决策卡上选，和本表无关。

## 五、在哪里、怎么查

| 东西 | 位置 / 命令 |
|---|---|
| 规则本身 | `config/agent-roles.yaml` |
| 切换脚本 | `bin/model-policy`（`pick`、`pick antigravity`、`apply`、`status`）；换 Agent 用 `bin/orca-rpc bots.update`（`orca bot set` 只能改模型） |
| 派 worker | `bin/worker-start`：bot 一律用它，自动补模型；直接调 `orca orchestration worker-start` 不带 `--model` 时，Orca 会用默认的 opus + medium，绕过本策略 |
| 定时器 | `systemd/model-policy.timer`（装在 `~/.config/systemd/user`，每 2 分钟跑 `apply`） |
| 当前状态 | `bin/model-policy status`：Claude 选了什么、为什么，Antigravity 现在用什么，每个 bot 的模型 |
| 状态文件 | `~/.orca/model-policy.json`（当前档位、为什么、何时切回、上次扫描时间；`locks` 记 Claude 总额度和 Fable 各自从何时起受限、何时重置）、`~/.orca/model-policy-agy.json`（Antigravity 额度缓存） |
| Claude 额度读数 | `~/.config/orca/orca-usage-readings.json` → `series["local|claude|default|fableWeekly"]` 和 `["…|weekly"]` |
| Antigravity 额度 | `agy usage` |
| 派 worker 的剧本 | `skills/multi-agent-collab/SKILL.md` 第 2 节 |
| 早报 | 每天报 Fable 额度、Claude 当前模型、Antigravity 当前模型，紧张时标 ⚠️ |

## 六、怎么改

- 改门槛或模型：改 `config/agent-roles.yaml`（版本号 +1，changelog 写原因）和 `bin/model-policy` 里的常量，同步本文。
- 手动 `orca bot set` 改的模型会保留到下一次换档（额度紧张或重置时），那时按本表统一切。
- 月度复盘：按成绩记录出决策卡；每个组合样本不到 10 次不调整。
