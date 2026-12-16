# Orca 环境搭建 · 配置中心

所有项目开发经理 bot 共用的配置。bot 从 master 检出读取：`/home/nealzhang/orca/projects/Orca环境搭建/`。

注意：各 bot 实际读取的 `SOUL.md` / `MEMORY.md` 在 `~/.orca/bots/<bot>/`。仓库里的 `bots/` 是 `bin/snapshot-bots` 每晚从那里复制过来的快照，**改 bot 规则要改 `~/.orca/bots/<bot>/SOUL.md`**，只改仓库副本会在当晚被覆盖。

| 路径 | 内容 |
|---|---|
| `config/agent-roles.yaml` | 角色分配表：哪个 agent/模型担任什么角色。只在主人通过决策卡选择后修改 |
| `skills/multi-agent-collab/` | 多 Agent 协作剧本，链接到各个开发经理 bot 的 `skills/` 目录 |
| `bin/slot-lease` | 本地槽位按需租用工具（acquire / release / status / reap / prep），每小时由 systemd 定时任务 `slot-lease-reap` 回收孤儿槽位 |
| `bin/feishu-push` | bot 推送飞书卡片；`--task` 开一张实时进度卡并原地更新（橙 → 绿/红），需要拍板时 `--ask/--option/--verdict/--fact` 把卡变成黄色决策卡（问题挂在卡住的那一步下，中文和证据折叠），Neal 回字母后 `--decided` 收起；问题单独发成决策卡落在对话底部，任务卡只留一行指向它；`--ask` 可写多次一起问，`--decided` 接受「A」「1A 2B」「都按建议」，`--pending` 列出所有 bot 还没回答的问题；`--repost` 把卡重发到对话底部（问进度时用），旧卡缩成一行指向新卡，这一轮 bot 回复 `NO_REPLY`，Orca 就不再往飞书发一条多余的回复；完成、中止、需要拍板时在卡下补一条提醒；`--default` 到点由定时任务标出；systemd 定时任务 `feishu-push-reap` 每 10 分钟把过了预计时间的卡标成「已超时」 |
| `bin/lark-bot-profiles` | 从 Orca 加密保存的飞书应用密钥补建 `feishu-push` 用的 lark-cli bot profile（换机、重装后用；密钥不落盘、不进 git） |
| `templates/project-manager-SOUL.md` | 开发经理 `SOUL.md` 模板，接入新项目时使用 |
| `docs/REBUILD.md` | 换主机后重建整套 Orca 环境的步骤、位置和密钥清单；新装工具、服务、定时任务或 bot 时同步更新 |

成绩记录不进 git：`~/.orca/scorecard/<bot>.jsonl`。实时进度卡状态：`~/.local/state/feishu-push/tasks/`。槽位租约：`~/.orca/slots/leases.json`，日志在 `~/.orca/slots/logs/`。
