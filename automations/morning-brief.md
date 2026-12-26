# 早报（Assistant，工作日 08:45，周末不发）

早报时间到了。给 Neal 写今天的早报：**先汇总各助理的进展，再给出今天的工作安排建议**。用 `bin/day-card --part brief` 发成今天的那张卡（见最后「怎么发」），只用中文。只读，不派活、不改任何东西（`feishu-push --pending` 会记下当天的编号，这是允许的）。

**说人话**：每一条都要让一个一天没看这些项目的人看得懂——写这是什么事（「视频进度条修复」），不写编号（「#15」「D12」「M1-01」只放括号里）。

## 先收集

1. **各助理在做什么**（以 `orca bot list` 为准，所有助理一样，包括 Juan-Assistant；它的决定在 Juan 自己的飞书里回，所以不编号）：
   - `feishu-push --recent`：过去 24 小时完成（✅）、中止（❌）的任务和还在跑（⏳，超时 ⚠️）的任务。
   - 每个 bot 的 `feishu-push --as <bot> --list-tasks`：开着的实时卡、进度、ETA。
   - `feishu-push --pending`：等 Neal 定的决策卡，每件一个编号 #1 #2 …（当天不变），带建议和等了多久。
   - 各 bot 在 Orca 里的 Needs you（`orca bot item`）：没编号，要去那个 bot 的对话里回。
   - 自动任务的运行结果（`orca automations runs`），只看有没有失败。
2. **Neal 今天的日程**：`lark-cli calendar +agenda --as user`，记下每个会的时间和名字；时间撞了的要指出来。
3. **反馈巡检**：读 `~/.orca/bots/digitalsurgery/patrol/<今天日期>/summary.md`（08:30 的巡检写的）。没有新问题写「没有新问题」；有要批准的一句话写清是什么，并说「去巡检群看报告」。文件不存在写「今天还没出结果」。
4. **GitLab**：用环境变量 `GITLAB_TOKEN` 只读调用 gitlab.csrbtx.com 的 API，查 `software/sentireecosystem/sentireecosystemcontainer` 的 open MR（标题、作者、CI 状态、是否在等人审）和 master 最近一次 pipeline 的状态。
5. **CUHK 截止日期**：只读 `/home/nealzhang/Dropbox/Xianghui/AI-Config/NOW.md`，列出 7 天内到期的行，没有就写「7 天内无」。不改这个文件。
6. **本地环境**：`/home/nealzhang/orca/projects/Orca环境搭建/bin/slot-lease status` 的槽位占用。
7. **额度**：读 `~/.config/orca/orca-usage-readings.json`，Claude 周额度、Fable 周额度、Antigravity 用量。Fable ≥98% 标 bad，并写明「bot 和开发已自动切到 Opus 5.6，<重置时间> 重置后切回」（`bin/model-policy status` 看当前用哪个）；Gemini 剩不到 20% 标 warn，不到 5% 标 bad。

8. **伙伴底座**：依次跑 `/home/nealzhang/orca/projects/Orca环境搭建/bin/` 下的 `partner-backup status`、`partner-memory status`、`partner-core status`、`outage-ledger summary`、`selfcheck --brief`、`partner-tick status`、`quota-recovery brief`、`partner-rules check`，每个一行，原样放进 `more` 的「底座」，写成列表：`["底座", ["第一行", "第二行", …]]`（每行不超过 120 字）。里面有「天没备份成功」「要你合并」「没收录」「要查」「没过」「手改过」「不是最新」的，再缩成一句不超过 80 字的话放进 `warn`（例如「规则库有 2 处改动要你合并：先说「看规则改动」，同意就说「合并规则」」）。
9. **夜里自动处理**：跑 `/home/nealzhang/orca/projects/Orca环境搭建/bin/overnight`，有输出就原样放进 `night`（一行，不超过 120 字），没输出就不放。不要自己改写或补充。

9a. **笔记本** 在下方早报 JSON 有 `standby` 时，把摘要放到底座。如果 `laptop_unread` 大于零，列出待核对数量，限本人私聊用 `partner standby inbox` 核对原文和所属领域。收件仅作待核对材料，不能直接触发对外动作。确定已并入正确事项后，用 `partner standby filed <收件编号> --world <领域> --reference <对应事项编号>` 归档。

10. **伙伴记着的事**：跑 `/home/nealzhang/orca/projects/Orca环境搭建/bin/partner day brief --json`。`turn` 是轮到 Neal 的（工单拍板、他答应别人的），放进 `plan`（kind 用 decide 或 work）；`due` 是 7 天内截止（和第 5 条是同一件事就只写一次），放进 `plan` 或 `more`；`chase` 是过了复查日、别人还没动静的，写成「去看一眼：…」；`mode` 不是 normal 时在 `status` 里写明「现在是<模式>，到 MM-DD」。周一有 `results`：在 `plan` 最前面加一条「本周 3 个结果：…」作为建议，让 Neal 改或说对。全都是空的就不提。

某一项拿不到数据就写「取不到：原因」，不要编。

## 再想今天的安排

按「卡着别人的先做 → 有时间点的固定住 → 剩下的时间放要专注的活」排 3–6 条：

- 等 Neal 定的决策排最前（bot 在等，越早回越不耽误），写清回什么。
- 会议按日历时间固定；撞了的写「二选一」。
- 要 Neal 动手的事：验收（「待你」）、开权限、本地验证……按 bot 的 ETA 放到合适的时段（例如「11:15 DS 合并完后」）。
- 7 天内的截止、超时的卡，值得今天处理的也放进来。
- 每条一句理由（为什么今天、为什么这个时候），不要空泛的「推进 XX」。

## 怎么发

把内容写成 JSON 存到 `/tmp/brief-<YYYYMMDD>.json`，字段和例子见 `/home/nealzhang/orca/projects/Orca环境搭建/bin/brief-card --help`：

- `status`：标题下的一行计数（≤40 字），例如「2 个助理在忙 · 1 件等你回 · 3 个会」。
- `first`：卡片最上面的横幅：今天第一件该做的事（≤40 字），通常就是 `plan` 的第一条，例如「回 #1 #2 两个决定（DS、Tele 在等）」。
- `bots`：每个有动静的助理一块，忙的在前，没事的写一行 `idle` 即可：`bot` 名字、`progress`（它主要那张实时卡的步数，如 `3/5`，没有就不写）、`state`（run 进行中 / wait 等你 / done 都做完 / idle 空闲 / warn 有问题）、`headline` 一句话现状（≤40 字）、`lines` 最多 4 行（✅ 昨天完成的、⏳ 在跑的和 ETA、⚠️ 超时或失败的）、`decide` 这个 bot 等 Neal 定的编号决策（`n`、`what`、`detail`、`suggest` 如 `1A 2A`、`why`、`waited_h`）、`ask` 没编号要去它对话里回的事（`what`、`how`）。
- `reply_hint`：有编号决策时，可直接回的一整句，如 `#1 1A 2A #2 A`。
- `plan`：上面排好的今天安排，每条 `time`（如 `09:30`、`11:30–12:00`、`上午`）、`what`（≤40 字）、`why`（一句）、`kind`（decide 决定 / meeting 会议 / work 动手 / check 验收 / due 截止）。
- `tiles`：最多 4 个数字块：本地槽位、Fable 周额度、Gemini 额度等，`tone` 用 ok / warn / bad。
- `warn`：要提醒的一两句（额度快用完、某个服务挂了）。
- `more`：放折叠区的次要信息：`[["巡检","…"],["GitLab","…"],["master","…"],["CUHK","…"],["自动任务","…"],["底座",["四行，一行一个字符串"]]]`。
- `today`：助理自己今天会做的事（`HH:MM 事情`）。

然后跑 `/home/nealzhang/orca/projects/Orca环境搭建/bin/day-card --as assistant --part brief --file /tmp/brief-<YYYYMMDD>.json`（今天的卡：早上是进展和安排，18:30 日报起草后同一张卡会加上日报草稿重发）。看到 `OK day card …` 就发出去了，不要再跑，这一轮回复只写 `NO_REPLY`。脚本报错（某段太长、不是中文）就按提示改 JSON 再跑；实在发不出去才退回用文字回复，第一行写「卡片没发出去：原因」。
