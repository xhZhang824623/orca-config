---
name: feedback-patrol
description: 思腾家园 / 思腾学苑飞书反馈表的每日巡检、复现分析、巡检群报告、获批后批量修复到 UAT，以及多维表状态和技术备注回写。用于每天 08:30 的定时巡检、Neal 在巡检群里 @我 要求巡检，或在群里批准修复某几条时。
---

# 每日反馈巡检（DigitalSurgery 版）

业务规则以 `references/feedback-workflow-2026-09-14.md` 为准。那份规则是 2026-09-14 在巡检群里和 Neal 确认的：扫描范围、五组分类、受控标签、报告结构、批次修复、状态回写，**全部原样执行**。

那份规则写的是旧的运行环境（SmarterNeal-2 / lark-channel codex profile / `~/dev/sentireeco` 检出 / `fixes` 槽位 / cron）。下面这一节替换其中和运行环境有关的部分；两边冲突时，以本节为准。

## Orca 适配（覆盖原文的「入口与时间」和「分析与工作区」里与环境有关的部分）

### 身份与入口

- 执行者：我（`bot:DigitalSurgery`）。我在飞书里的应用名是「Neal的DS开发伙伴」，已经在巡检群 `oc_34ef6dec37e974f82e267cd790037b47` 里。
- 触发方式：
  1. 定时任务 `feishu-trigger@feedback-patrol`，每天 08:30（Asia/Shanghai）在巡检群里以 Neal 的名义 @我；
  2. Neal 在巡检群里 @我 要求巡检；
  3. Neal 在群里或私聊里批准修复条目。讨论、提问和审批答复按实际意图处理，不要一律当作新的巡检。
- 多维表读写用本机 `lark-cli` 的**用户身份**（`--as user`，也就是 Neal 本人，和旧流程写入时的身份一致）。不要切换到 lark-channel 的任何 profile，也不要读取它们的密钥。
  - 开始前先跑 `lark-cli auth status`，确认 `identities.user.status=ready`。不是 ready 就停下，在群里报告「飞书用户授权已过期，请在开发机执行 `lark-cli auth login` 重新授权」，本轮不做任何回写。
- 项目：Orca repo `id:c9a8e138-f06c-4325-9181-e1e41c154ff7`，基于 `origin/master`。**不再使用** `/home/nealzhang/dev/sentireeco/sentireecosystemcontainer`，也不碰主检出。

### 工作区与分工

- 巡检分析：派**一个** worker，在新工作区里完成拉取表格、适用性检查、复现和写报告：
  `/home/nealzhang/orca/projects/Orca环境搭建/bin/worker-start --worktree new-top-level --repo id:c9a8e138-f06c-4325-9181-e1e41c154ff7 --name patrol-<YYYYMMDD> ...`（用这个包装脚本，不直接调 `orca orchestration worker-start`：它按 `config/agent-roles.yaml` 自动补 `--model`/`--effort`，不要自己加；它说 Antigravity 额度不够时，按提示改派 Codex）
  agent 和模型按角色分配表的 `author` 角色选（Claude；模型和 effort 用 `bin/model-policy pick` 取）。任务说明里写明：读取并执行本 skill 和 references 里的规则。
- 复现优先在 UAT 上用 Playwright 加测试账号。需要本地栈时按 `multi-agent-collab` 剧本 3.5 节用 `slot-lease` 租槽位（profile 选 `backend` 或 `full`），用完归还。
- 批准后的修复批次：另派一个 worker，在新工作区里 `slot-lease acquire --profile full` 租槽位。租来的检出带有 `env.slot.local`，满足 `.claude/commands/bot-fix.md` 的槽位机器闸。之后按原文「用户批准后的每日修复批次」执行，一直做到 UAT。
  - 审查分工按角色分配表的 medium / high 风险规则执行（作者和审查者不能是同一个模型家族）。
- 同一时间只跑一轮巡检；已经有在跑的巡检或批次时，复用它的上下文，不重复开工。

### 报告怎么发

- **先写结论文件**（不管有没有问题）：`~/.orca/bots/digitalsurgery/patrol/<YYYY-MM-DD>/summary.md`，3–5 行中文大白话：有没有新反馈、几条要 Neal 批准（每条一句说清是什么问题）、报告链接。08:45 的早报读这个文件；巡检还没做完时先写一行「巡检进行中，预计 HH:MM 出结果」，做完再覆盖。
- **没有新问题就不发**：没有新反馈、也没有要 Neal 批准的条目时，群里不发卡，这一轮回复只写 `NO_REPLY`（单独一行），结论只留在 summary.md 里由早报带出。
- 有新反馈或要批准的条目时，巡检群里发**一张总结卡**（遵守 SOUL 的手机格式）：
  - 「先看这里」摘要：日期、master SHA、UAT 版本、五组各多少条、需要 Neal 批准的修复候选（每条一句话说清是什么问题，编号放括号里）；
  - 一个完整报告的链接。
- 完整的图文报告写成一篇**飞书云文档**（用 `lark-doc` 技能，以用户身份创建）。结构、分组、每条必须有的字段、受控标签，全部按原文「每次只交一份完整分析报告」那一节执行；截图和录屏帧插在文档里。
  - 这是对原文「群里发图文卡片流」的唯一形式调整：卡片放不下长报告和图片，文档更方便翻看和转发。
- 状态回写和技术备注按原文执行。技术备注里的「报告链接」填云文档链接。

### 批准修复

- Neal 在群里 @我 写明要修的编号或 record_id，或者在私聊里点按钮卡，都算批准。批准的范围、授权的含义（批内连续执行到 UAT，不重复索要确认）、一天一个 MR、批准范围之外的事要重新报告，全部按原文执行。
- PROD 不在这个 skill 的范围内，一律走 SOUL 里的决策卡。

### 状态文件

- 账本、报告素材和回写记录放在 `~/.orca/bots/digitalsurgery/patrol/<YYYY-MM-DD>/`（ledger.json、写入前后快照）。
- 旧流程的历史记录在 `~/.config/sde-bugfix/codex/`（`inspection-ledgers/`、`reports/`、`batches/`），只读参考，可以用来查某条记录以前的结论。不要往里面写东西。
