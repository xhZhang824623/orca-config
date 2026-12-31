# Orca 环境搭建 · 配置中心

所有项目开发经理 bot 共用的配置。bot 从 master 检出读取：`/home/nealzhang/orca/projects/Orca环境搭建/`。

注意：各 bot 实际读取的 `SOUL.md` / `MEMORY.md` 在 `~/.orca/bots/<bot>/`。**改 bot 规则要改 `~/.orca/bots/<bot>/SOUL.md`**。两个仓库：本仓库（**公开**）只放脚本、文档、模板和共享 skill；隐私和公司内部的东西由 `bin/backup-orca` 每晚备份到**私有**仓库 `xhZhang824623/orca-backup`：`bots/`（各 bot 的说明、记忆、自带 skill）、`orca/`（Orca 里的 bot 设置、定时任务、飞书 profile 的 appId）、`systemd/`（本机全部 systemd 用户单元）、`mail-assistant/`（邮箱助手代码）。两边都不含密钥。换机恢复见 `docs/REBUILD.md`。

| 路径 | 内容 |
|---|---|
| `config/agent-roles.yaml` | 角色分配表：哪个 agent/模型担任什么角色。只在主人通过决策卡选择后修改 |
| `config/bots.json` | bot 名单：每个 bot 的文件夹、推卡的 key、飞书应用、所属世界、类型，以及豁免的 bot 和原因。推卡、共用规则、进展看板、记忆、换机补建等脚本都从这里读（`lib/partnerlib/roster.py`），不再各记一份。只通过 `bin/bot-onboard` 改；字段说明见 `docs/REBUILD.md` |
| `skills/multi-agent-collab/` | 多 Agent 协作剧本，链接到各个开发经理 bot 的 `skills/` 目录 |
| `bin/slot-lease` | 本地槽位按需租用工具（acquire / release / status / reap / prep），能不能再起一套由 `test-copies` 按实际副本数和内存决定；每小时由 systemd 定时任务 `slot-lease-reap` 回收孤儿槽位 |
| `bin/test-copies` | 本地测试环境副本的上限（每分钟由 `test-copies.timer` 检查）：按副本数和内存算，直接用 `docker compose` 起的也算；超了先停最久没人用、没标保留的，只停不删；都在用就只提醒负责的 bot。`status` 看全貌，`start` / `stop` / `keep` / `room` / `full-test` / `limit`。数字都在 `config/test-copies.json` |
| `bin/feishu-push` | bot 推送飞书卡片，只用中文、说人话（脚本拦英文、超长和只写编号的标题）。`--task` 开一张实时进度卡并原地更新（改卡不响铃）；需要拍板时 `--ask/--about/--now/--option` 单独发一张黄色决策卡到对话底部，卡头就是问题、每个 bot 固定编号 D12，锁屏预览带问题和选项；`--decided` 接受「A」「1A 2B」「D12 A」「都按建议」。完成默认静默，`--notify --headline --you` 发结果卡，失败自动发红色结果卡。`--pending` 给所有待定问题编号 #1 #2，`--answer '#1 A'` 在早报里代答并叫醒 bot；`--recent` 列 24 小时内的结果。免打扰 23:00–08:30 新卡压到 08:30 再发（`--urgent` 例外）。没回复默认等着，`--default` 只用于 `config/feishu-defaults.json` 里预先授权的动作，到点由定时任务叫醒 bot。`--demo` 用单独的状态目录发演示卡。systemd 定时任务 `feishu-push-reap` 每 10 分钟：发出压着的卡、叫醒到点的默认、按助手最近的活动更新超时卡，可能卡住时才标红并提醒一次 |
| `config/feishu-defaults.json` | Neal 预先授权的「没回复就按默认做」的动作（只放可撤回的）；空表示 bot 一律等回复 |
| `bin/partner-core` | 每晚 23:30（`partner-core.timer`）把各助手的 SOUL 和自带技能、Neal 的画像偏好、全局规则从原处收进私有仓库 `~/partner`（GitHub `partner-core`），每处改动都提交；推到 GitHub，刷新 Dropbox 里的只读副本。`drift` 只看不改；`status` 给早报一句话。Juan-Assistant 和其他助手一样收。第二阶段：别处（笔记本、GitHub 网页）推上来的规则改动，`sync` 只取不合，早报提示「要你合并」；`review` 列出改动并查密钥，Neal 同意后 `apply --yes` 先收本机改动、再合并、查密钥、写回原处（被替换的文件先备份）、推送；有冲突或像密钥就整个撤销。`apply` 只合 `review` 记下的那个版本（之后又有新提交就要重看），一次同意只合一次；只写回这次合并改到的文件，且原处文件在这几秒里被改过就不动；符号链接一律不收，Dropbox 副本也不跟链接；改到 `secrets/recipients.txt`（新设备能开机密）要另加 `--devices` |
| `bin/partner-secrets` | 机器机密（所有 bot 的飞书 App Secret 含 Juan 的、Mail-Assistant 登录文件）用 age 加密进 `~/partner/secrets/`；每台设备一把钥匙，加设备要在已信任设备上批准，另有一把只在 Bitwarden 的恢复钥匙。每晚随 `partner-core.timer` 有变化就重新加密；`check` 只核对不显示值；`restore` 用于新机器 |
| `bin/partner-memory` | 每 15 分钟（`partner-memory.timer`）把助手的记忆和 Dropbox 双向同步，按世界分：个人（Mail-Assistant）、学业（CUHK、MedAir）、家庭（Juan-Assistant），放 `Dropbox/Xianghui/AI伙伴/<世界>/`，历史在 Dropbox 外的 `~/.partner/history/<世界>.git`。助手改的推到 Dropbox，Neal 在 Dropbox 改的交回助手；两边都改就两份都留并报告；从不删除。公司世界（Assistant、DigitalSurgery、TeleSurgery）不进 Dropbox，走飞书 |
| `bin/partner-backup` | 每晚 02:30（`partner-backup.timer`，错过的开机后补）用 restic 经 SSH 备份到笔记本 `Laptop:~/partner-backup/restic`：核心仓库和记忆历史、所有助手（含 Juan 的）、Orca 工作记录（SQLite 先做一致的拷贝）、`~/.local/state`、Dropbox、Claude/Codex 规则和记忆、Mail-Assistant 配置、systemd 单元。不备份设备钥匙和缓存。保留 14 天/8 周/12 月，周日清理并校验。笔记本 3 天连不上，`status` 在早报里提醒。密码在 `~/.config/partner/restic.pass`，也在 age 加密的机密里。每月离线一份：插上卷标为 PARTNER-OFFLINE 的硬盘，`partner-backup-offline.timer`（每 15 分钟看一次）发现超过 25 天没备份就自动备份到硬盘；超过 35 天早报提醒 |
| `bin/company-memory` | 公司世界的记忆：飞书多维表格「伙伴记忆（公司）」（我的文档库 / AgentGenerated / Private / CSR），两张表「记忆」「决定」，不删只标过时。DigitalSurgery、TeleSurgery、AIInfra、Assistant（只管 CSR 的事）接新事前 `search` 查背景，Neal 补背景或拍板时 `add` / `decide`；每晚 21:30 / 21:40 / 21:50 的「公司记忆沉淀」自动化按 `automations/company-distill.md` 把当天的补齐 |
| `bin/card-render` | 所有飞书卡片（早报、日报、今日卡、实时进度卡、决策卡、已定卡、完成卡）的统一入口：agent 只填 JSON，卡片样式由本仓库的脚本画，换机器、换模型、换 agent 都一样。`--check` 用 `tests/cards/` 里的示例数据渲染每种卡，检查结构（schema 2.0、标题中文、大小不超限）并和快照比对；提交改到卡片脚本时 pre-commit 钩子（`.githooks/`，`git config core.hooksPath .githooks`）自动跑；有意改样式就 `--check --update` 后连快照一起提交 |
| `bin/backup-orca` | 每晚（`orca-snapshot.timer`）把 bot 的说明/记忆/skill、Orca 的 bot 设置和定时任务、全部 systemd 用户单元、邮箱助手代码备份到私有仓库 `orca-backup` 并推送；Juan 的 bot 只备份 SOUL |
| `bin/needs-you-relay` | 兜底：Orca 里「Needs you」的事项 3 分钟内没有飞书决策卡，就把 bot 写的问题拆成题目和选项，发成黄色提问卡（背景折叠），并告诉 bot「1A 2B」对应哪几个选项，Neal 直接回卡即可；bot 停在 Orca 的提问框上（Orca 会话日志里有待答的问题），就发一张和 `feishu-push --ask` 一样的黄色提问卡。Neal 在那个对话里回「1A 2B」或「都按建议」，`status-truth` 两分钟内用 `orca-answer` 替他在 Orca 里答掉，卡片变绿；回得不全会提示还差哪题；对话里同时有几张问题卡时，只认长按这张卡「回复」的答案，一条消息只答一张卡；Orca 里的问题改过了就不按旧卡答，换发新卡。每个问题一次，免打扰时段等到 08:30；Juan-Assistant 不转。由 `feishu-push-reap.service` 每 10 分钟跑 |
| `bin/orca-answer` | 从 Orca 外面回答 Orca 对话里待答的问题（`agentSession.respondToQuestion`，和 Orca 聊天界面同一个调用）：`pending` 列出待答问题，`answer --session … --item … '1A 2B'` 作答；Orca 按版本号拒绝过期的回答 |
| `bin/task-relay` | 长任务的接力：任务把进度写进日志（journal），日志超过设定时间没动静（额度用完、崩溃、合上电脑），`task-relay.timer` 每 10 分钟查一次，让 Codex 按任务说明（brief）和日志接着做一轮；原来的 Agent 回来后从日志接着做。`add` 登记（`--journal --brief --cwd --until`；`--watch` 让 Agent 自己的对话记录也算「还在干」，避免它埋头干活时被抢），`list` / `done` / `remove`；日志里写 `TASK COMPLETE` 也算完成。接力时有 `<名字>.relaying` 标记，回来的 Agent 先看它；拿到锁后再确认一次确实没动静，一次检查总共不超过 52 分钟。bot 自己的额度打断由 `model-policy` 自动续上 |
| `bin/overnight` | 夜里自动处理了什么：各自动化替 Neal 做事时（Orca 提问转飞书、按飞书回复替他答掉、额度误报更正、额度打断后续上、模型切换、Codex 接力一轮）往 `~/.local/state/partner-events.jsonl` 记一行，它把 23:00 以来的汇成一句（≤120 字），早报放在「今天先做」下面；没事就不显示 |
| `bin/selfcheck` | 伙伴自己的测试，一条命令跑完（全部离线，不发任何东西）：脚本语法、卡片快照、`tests/automation/` 里的场景（飞书回复答对卡和题、问题解析、额度打断续上不丢不重、超时卡什么时候响、长任务接力、规则仓库合并），评测用的规则摘录和共用规则一致，再查没有脚本直接调用 `orca`（工作站上那是屏幕朗读器）。有没过的，就把没过的每一项的完整输出、返回码、用时和当时负载存进 `~/.local/state/partner/selfcheck/`（只留最近 20 份），最后一行写路径。`--brief` 给早报底座一行。改自动化之后、合并之前先跑它 |
| `bin/card-preview` | 把飞书卡片 JSON 画成手机宽度的 HTML，不发任何东西就能比较版本：`card-preview out.html 之前=a.json 之后=b.json`，`--snapshots` 画出全部测试卡 |
| `bin/status-truth` | 让飞书上看到的状态是真的：Orca 发的「额度用完」卡片如果和额度读数、bot 当前模型对不上，就在卡片下面回复一条更正（误报、真实额度、bot 在做什么、没回就重发）；23:00–08:30 不回复（不让它半夜再响一次），只记一笔，早报的 🌙 行会说；顺带跑 `feishu-push --heartbeat`：进度卡顶部显示助手最近的活动，首屏列出当前步骤和预计完成时间，底部保留任务更新时间。助手有提问时标黄，引导回复对应的问题卡。超时后助手仍有活动就保持橙色，可能卡住时才标红，可发「进度」询问。`status-truth.timer` 每 2 分钟 |
| `bin/feishu-media` | Orca 的飞书入口只转文字：bot 用它取 Neal 最近发来的图片和文件（用 bot 自己的飞书应用下载到 `/tmp/feishu-media/<bot>/`，输出本地路径） |
| `bin/feishu-send-file` | 反方向：bot 把做好的文件（文档、表格、图片、文件夹自动压缩）用自己的飞书应用发回聊天，可带一句中文说明、可引用回复；30 MB 上限，同一文件 24 小时内不重发，密钥/凭据/数据库文件拒发 |
| `bin/day-card` | 每天一张卡：08:45 早报（各助理进展 + 今日安排），18:30 日报起草后同一张卡加上「今日日报草稿」（早上的内容折叠在下面）整张重发到最下面，早上那份缩成一行指向下面；内容没变不重发。早报和日报的自动任务都用它发 |
| `bin/brief-card` | 早报部分的排版（day-card 调用；也能单独发）：先「① 各助理进展」（每个 bot 一块：状态标签、一句现状、昨天结果和在跑的活，它等你定的决策嵌在下面），再「② 今日建议安排」（结合日历排好的 3–6 条，带时间和类型标签），然后数字块和折叠区；30 分钟内同样内容不重发 |
| `bin/worklog-card` | 日报部分的排版（day-card 调用；也能单独发）：每个 KR 一个模块，下面【项目】和编号事项，行末状态变彩色标签（完成绿、进行中橙、观察灰），明日计划和问题并排，折叠区放纯文本供复制粘贴 |
| `bin/resume-after-boot` | Orca 重新启动后（timer 每 3 分钟查一次；电脑重启、桌面崩溃后重新登录都算，每次 Orca 启动只跑一次）：找出被打断的 worker（进程没了但还是进行中）和还在「进行中」的实时卡，按 bot 分组，在各 bot 私聊里发一条「【重启续跑】」让它检查、接着做；Juan 的不发。Orca 关着时调用 `orca-guard remind`，提醒 Neal 去输密码 |
| `bin/host-guard` | 常驻（`systemd/host-guard.service`）：盯着 Xorg 日志，桌面一崩（「removing GPU device」/ signal 11）就停掉崩溃前 5 分钟内启动的 `--privileged` 容器，并在助理私聊发一张卡说明；`--check --dry-run` 试跑。起因：2026-12-17 测试容器里一条不加过滤的 `udevadm trigger` 让桌面崩了 12 次 |
| `bin/orca-guard` | 常驻（`systemd/orca-guard.service`，登录时由自启项拉起）：Orca 崩溃、被杀、报错退出就约 10 秒内重开；正常退出不重开；注销关机不重开；10 分钟内连续失败 3 次停手并在飞书提醒一次。系统密码库锁着时不打开 Orca，先弹框要密码；给 Orca 的钥匙留备用，被换掉时用 `orca-guard key restore` 换回。`orca-guard status` 看最近发生了什么 |
| `bin/host-memory-setup` | 一条命令安装或撤销上面的 `orca-guard` 和 `test-copies`（`install` / `undo` / `status`，可加 `--dry-run`），不影响正在开着的 Orca 和容器 |
| `bin/lock-after-autologin` | 登录自启动：GDM 自己登录的（开机自动登录，或桌面崩溃后的定时登录）45 秒后锁屏；手动输密码登录的不锁 |
| `bin/worker-start` | bot 派 worker 的唯一入口：参数同 `orca orchestration worker-start`，按 `model-policy` 自动补 `--model`/`--effort`（不补时 Orca 会用默认的 opus + medium）；锁着的模型一律换掉，按 Fable → Opus → AGY → Codex 取能用的最好的；`--risk high|hard_bug` 用 xhigh；复用终端时先把那个对话改成当前模型；Antigravity 额度不够时拒绝并提示改派 Codex |
| `bin/quota-recovery` | 每分钟检查：worker 撞额度就停掉、选好当前最好的模型，叫醒派工的对话原样运行接手命令，没接上给 Neal 发飞书卡；被打断的话题和意外退出的 worker 交回原对话。`drill` 演练，见 `docs/REBUILD.md` |
| `bin/model-policy` | 按额度给 agent 选模型（全貌见 `docs/AGENT-MODELS.md`）：bot 按 Fable 5.2 → Opus 5.6 → AGY（Gemini 4 Carbon）→ Codex 自动换档，95% 或照趋势快用完就切，bot 被拒「hit your limit」时立即切，额度重置或提前恢复后切回 Fable；被打断的飞书消息发卡片请 Neal 重发；`pick` / `pick antigravity` 给 worker 选模型；`apply` 由 systemd `model-policy.timer` 每 2 分钟执行 |
| `bin/orca-rpc` | 调 `orca` CLI 没有命令的 Orca 接口（如 `bots.update` 换 bot 的 Agent），用当前运行的 Orca 自带的客户端 |
| `bin/lark-bot-profiles` | 从 Orca 加密保存的飞书应用密钥补建 `feishu-push` 用的 lark-cli bot profile（换机、重装后用；密钥不落盘、不进 git） |
| `bin/bot-onboard` | 新 bot 接入：`detect` 列出 Orca 里有、名单上没有的 bot；`add <名字> --world … --kind …` 一条命令接入（名单、SOUL.md、共用规则、模型、lark-cli profile、私聊 chat id、文档里的 bot 表），可重复跑，改文件前先备份到 `~/.local/state/bot-onboard/backups/`；`exempt <名字> --reason …` 写豁免；`check` 有名单外的 bot 就返回非零。`partner-tick` 每 5 分钟自动查一次：新 bot 先设模型、加临时规则，再发一张决策卡问 Neal 两件事，答完自动接入 |
| `templates/project-manager-SOUL.md` | 开发经理 `SOUL.md` 模板，接入新项目时使用 |
| `docs/REBUILD.md` | 换主机后重建整套 Orca 环境的步骤、位置和密钥清单；新装工具、服务、定时任务或 bot 时同步更新 |

成绩记录不进 git：`~/.orca/scorecard/<bot>.jsonl`。实时进度卡状态：`~/.local/state/feishu-push/tasks/`。槽位租约：`~/.orca/slots/leases.json`，日志在 `~/.orca/slots/logs/`。
