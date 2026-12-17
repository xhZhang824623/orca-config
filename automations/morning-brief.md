# 早报（Assistant，每天 08:45）

早报时间到了。给 Neal 写今天的早报：先收集下面 7 项，再用 `bin/brief-card` 发成一张排好版的卡（见最后「怎么发」），只用中文。只读，不派活、不改任何东西（`feishu-push --pending` 会记下当天的编号，这是允许的）。

**说人话**：每一条都要让一个一天没看这些项目的人看得懂——写这是什么事（「视频进度条修复」），不写编号（「#15」「D12」「M1-01」只放括号里）。

按顺序收集：

1. **等你定**：跑 `/home/nealzhang/orca/projects/Orca环境搭建/bin/feishu-push --pending`。它给每张还没回答的决策卡一个编号 #1 #2 …（当天不变），列出 bot、决策编号、问题和选项、这是什么、等了多久。每件写成「#k bot · 问题（一句话这是什么）· 建议 X · 等了多久」；最后一行写「可直接在这里回「#1 A #2 A」」——Neal 回了就按 SOUL 里的规则跑 `feishu-push --answer`。再补上各下属 bot（以 `orca bot list` 为准）在 Orca 里的 Needs you 事项（`orca bot item`），这些没有编号，写明去哪个 bot 那里回答。
2. **昨天的结果和在跑的活**：跑 `feishu-push --recent`，列出过去 24 小时完成（✅）、中止（❌）的任务和还在跑（⏳，超时的 ⚠️）的任务。中止的、带「待你」的逐条写；例行完成的合成一行（「✅ 昨天完成 3 件：A、B、C」）。再补上自动任务的运行结果（`orca automations runs`），只写结论。
3. **反馈巡检**：读 `~/.orca/bots/digitalsurgery/patrol/<今天日期>/summary.md`（DigitalSurgery 08:30 的巡检写的）。没有新问题就写一行「巡检：没有新问题」；有要批准的，一句话一条写清是什么问题，并说「去巡检群看报告」。文件不存在就写「巡检：今天还没出结果」。
4. **GitLab**：用环境变量 `GITLAB_TOKEN` 只读调用 gitlab.csrbtx.com 的 API，查 `software/sentireecosystem/sentireecosystemcontainer` 的 open MR（标题、作者、CI 状态、是否在等人审）和 master 最近一次 pipeline 的状态。
5. **CUHK 截止日期**：只读 `/home/nealzhang/Dropbox/Self/AI-Config/NOW.md`，列出 7 天内到期的行（任务名 + 截止日期），没有就写「7 天内无」。不改这个文件。
6. **本地环境**：`/home/nealzhang/orca/projects/Orca环境搭建/bin/slot-lease status` 显示的槽位占用。
7. **额度**：读 `~/.config/orca/orca-usage-readings.json`，报 Claude 周额度、Fable 周额度、Antigravity 的用量。Fable 用到 98% 以上时标 ⚠️，并写明「bot 和开发已自动切到 Opus 5.5，额度 <重置时间> 重置后切回」（`bin/model-policy status` 看当前用哪个）。Antigravity 一行写它现在用哪个模型（同一个 `status` 里有），Gemini 额度剩不到 20% 时标 ⚠️。

状态行概括今天最该先看什么，写成人话（例如「☀️ 2 件事等你定，最急：视频进度条修复要不要先标已发布」或「☀️ 没有要你定的事」）。某一项拿不到数据就写「取不到：原因」，不要编。

## 怎么发

把收集到的内容写成 JSON 存到 `/tmp/brief-<YYYYMMDD>.json`，字段和例子见 `/home/nealzhang/orca/projects/Orca环境搭建/bin/brief-card --help`：

- `status`：上面那句状态行（≤40 字，放在卡片标题下面）。
- `decide`：`--pending` 的每一件：`n` 编号、`bot`、`what`（这是什么事，≤40 字）、`detail`（问的是什么，≤120 字）、`suggest`（建议的选项，如 `1A 2A`）、`why`（建议的理由，一句）、`waited_h`（等了几小时，整数）。
- `ask_elsewhere`：Orca 里没编号的 Needs you：`bot`、`what`、`how`（要 Neal 做什么）。
- `reply_hint`：可直接回的一整句，如 `#1 1A 2A #2 A`。
- `done` / `failed` / `overdue` / `you`：昨天完成的（每件一个短名字）、中止的、超时的、要 Neal 动手的。
- `tiles`：最多 4 个数字块，`value`、`label`、`tone`（ok / warn / bad）：本地槽位、Fable 周额度、Gemini 额度这类。
- `warn`：要提醒的一两句（额度快用完、某个服务挂了）。
- `more`：次要的放折叠区：`[["巡检","…"],["GitLab","…"],["master","…"],["CUHK","…"],["自动任务","…"]]`。
- `today`：助理今天自己会做的事（`HH:MM 事情`）。

然后跑 `/home/nealzhang/orca/projects/Orca环境搭建/bin/brief-card --as assistant --file /tmp/brief-<YYYYMMDD>.json`。看到 `OK brief card …` 就发出去了，不要再跑，这一轮回复只写 `NO_REPLY`。脚本报错（某段太长、不是中文）就按提示改 JSON 再跑；实在发不出去才退回用文字回复，第一行写「卡片没发出去：原因」。

