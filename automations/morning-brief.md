# 早报（Assistant，每天 08:45）

早报时间到了。给 Neal 写今天的早报，一张卡，严格按 SOUL 的手机格式（状态行 + 每块最多 5 条，先英文后中文引用块）。只读，不派活、不改任何东西。按顺序收集：

1. **等你拍板**：所有下属 bot（DigitalSurgery、TeleSurgery、CUHK-Assistant、MedAir-Assistant，以 `orca bot list` 为准）的 Needs you 事项（再用 `orca bot item` 查看它们的 item），列出 bot、事项和一句话现状。
2. **进行中 / 昨天完成**：各项目 bot 过去 24 小时的工作（`orca bot work list`、orchestration 任务），以及自动任务的运行结果（`orca automations runs`），只写结论。
3. **GitLab**：用环境变量 `GITLAB_TOKEN` 只读调用 gitlab.csrbtx.com 的 API，查 `software/sentireecosystem/sentireecosystemcontainer` 的 open MR（标题、作者、CI 状态、是否在等人审）和 master 最近一次 pipeline 的状态。
4. **CUHK 截止日期**：只读 `/home/nealzhang/Dropbox/Self/AI-Config/NOW.md`，列出 7 天内到期的行（任务名 + 截止日期），没有就写「7 天内无」。不改这个文件。
5. **本地环境**：`/home/nealzhang/orca/projects/Orca环境搭建/bin/slot-lease status` 显示的槽位占用。
6. **额度**：读 `~/.config/orca/orca-usage-readings.json`，报 Claude 周额度、Fable 周额度、Antigravity 的用量。Fable 用到 90% 以上时标 ⚠️，并提醒今天开发改用 Opus。

状态行概括今天最该先看什么（例如「🔶 2 件事等你拍板」或「✅ 没有阻塞」）。某一项拿不到数据就写「取不到：原因」，不要编。
