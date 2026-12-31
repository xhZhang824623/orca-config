# 换主机后重建 Orca 环境

目标：在一台新的 Linux 开发主机上，把 Orca + 各 bot + 飞书推送 + 定时任务恢复到和现在一样。
本文件只写**步骤和位置**，不写任何密钥；密钥只列清单（见「密钥清单」），值从旧主机或各平台重新生成。

> 维护规则：谁新装了一个工具、服务、定时任务或 bot，就在同一次提交里更新本文件。
> 最近核对：2026-12-15（Orca 1.4.309，Node v20.20.1 via nvm，旧主机 Ubuntu）。

## 0. 先从旧主机带走的东西

| 内容 | 位置 | 备注 |
|---|---|---|
| 本仓库（公开） | `git@github.com:xhZhang824623/orca-config.git` | 已在 GitHub，直接 clone |
| bot 的 SOUL / MEMORY / memory/ / skills/、Orca 的 bot 设置和定时任务、全部 systemd 用户单元 | `~/.orca/bots/<bot>/`、Orca 设置 | 私有仓库 `git@github.com:xhZhang824623/orca-backup.git` 的 `bots/`、`orca/`、`systemd/` 有每晚备份（`bin/backup-orca`）；换机前手动跑一次 `bin/backup-orca` 拿最新 |
| 邮箱助手代码（卡片样式等） | `~/dev/mail-assistant` | 私有仓库 `orca-backup` 的 `mail-assistant/`（`backup-orca` 每晚复制）；拷回 `~/dev/mail-assistant` 后按里面的 `REBUILD.md` 恢复 |
| 成绩记录 | `~/.orca/scorecard/<bot>.jsonl` | 不进 git，手动拷 |
| 槽位租约、日志 | `~/.orca/slots/` | 一般不用带，新机重建即可 |
| 实时进度卡状态 | `~/.local/state/feishu-push/tasks/` | 换机前先把所有卡收尾，就不用带 |
| lark-cli 配置 | `~/.lark-cli/config.json` | 含 app 列表和用户授权；新机可重新 `lark-cli auth login`，见第 3 步 |
| systemd 用户单元 | `~/.config/systemd/user/` | 仓库 `systemd/` 里有本项目的那部分，其余见第 5 步 |
| HUB 安装 U 盘的母版（2026-12-30） | `~/Documents/HUB-安装U盘/`；制作脚本仓库 `git@gitlab.csrbtx.com:neal.zhang/hub-install-image.git`（检出在 `制作镜像/`） | 成品 `HUB安装U盘_<版本>/`、大体积原料 `制作镜像/原料/`（约 11 GB，清单在 `原料清单.tsv`）和 `private/wifi.xml` 不进 git，也没有自动备份：整个 `~/Documents/HUB-安装U盘/` 手动拷，或克隆 `制作镜像/` 后把 `原料/`、`private/` 和成品拷过去。出新版本用一条命令 `./做镜像.sh <版本>`（不再依赖 `~/dev/scratch/20261228-HUB镜像/`），用法看 `制作镜像/README.md`；新机要装 `qemu-system-x86`、`qemu-utils`、`ovmf`、`ntfs-3g`、`dosfstools`、`udisks2`、`fdisk`、`python3-pil`；改 `做U盘.exe` 要一台 Windows |
| Orca 自身设置（飞书入口、连接器） | 飞书应用 `~/.orca/lark/apps.enc`，Google 连接 `~/.orca/google/*.enc` 和 OAuth 客户端 JSON | 不用带：都用旧电脑系统密码库（`gnome-keyring`）里的一把钥匙加密，拷到新电脑打不开（同一台电脑上由 `orca-guard` 留备用钥匙并要求关掉自动登录，见「Orca 看护」）。新电脑在 Orca 设置里重新关联飞书应用；Google 要在 **Orca 自带的终端**里做两步：先 `orca google client import <OAuth client_secret JSON>`，再 `orca google connect --account <邮箱> --services gmail` |

## 1. 基础软件

1. 系统包：`git`、`python3`（含 `python-docx`、`pymupdf`）、`libreoffice`（docx → pdf 渲染用）。
2. Node：用 nvm 装 v20.20.1，之后全局装：
   - `lark-cli`（飞书 CLI）
   - `lark-channel-bridge`（飞书 ↔ claude / codex / agy 的聊天桥）
   - `codex`
3. Claude Code（`claude`，本机 alias 为 `claude --effort max`）。
4. Orca 桌面端（`orca.desktop` 在仓库 `systemd/`，放到 `~/.config/autostart/`；它经过 `bin/orca-guard` 打开 Orca，装法见「主机内存」一节）。
5. `gh auth login`（GitHub，bot 用它读写仓库）。

## 2. 克隆仓库和项目

```bash
mkdir -p ~/orca/projects
git clone git@github.com:xhZhang824623/orca-config.git ~/orca/projects/Orca环境搭建
```

项目代码（Orca 里 `orca repo list` 注册的）：

| 项目 | 路径 | 由谁负责 |
|---|---|---|
| sentireecosystemcontainer | `~/dev/sentireecosystemcontainer` | DigitalSurgery |
| telesurgery-platform | `~/dev/TeleSurgery/telesurgery-platform` | TeleSurgery |

克隆后在 Orca 里重新注册项目（Orca › Add project，或 `orca repo add`）。

## 3. 飞书（lark-cli）

`~/.lark-cli/config.json` 里现有的 app（只列名字和 appId，secret 不进 git）：

| profile 名 | appId | 用途 |
|---|---|---|
| （默认） | `cli_aad7775611fadd2d` | Neal 本人身份：读写文档、发消息（`--as user`） |
| `claude-live` | `cli_aa16493068b8dcff` | claude 聊天桥 |
| `codex-live` | `cli_aa164b14a1f8dcd6` | codex 聊天桥 |
| `orca-<key>`（每个 bot 一个） | 见下面「bot 名单」表 | 各 bot 的飞书入口 / `feishu-push --as <key>`；名字和 appId 都在 `config/bots.json` |
| `medair` | `cli_abaa0bfc04391bce` | CUHK-Assistant 的 MedAir 租户应用：Neal 在 MedAir 飞书的用户身份（`--profile medair --as user`），也是 `feishu-push --as cuhk-medair` 的 bot 身份 |

新机上：拷旧 `config.json`，或每个 app 重新 `lark-cli config` + `lark-cli auth login`（用户授权 7 天刷新一次）。
bot 用的 profile（`config/bots.json` 里每个 app 一个）不用手抄密钥：Orca 链接好各 bot 的飞书应用后，跑 `bin/lark-bot-profiles`，它从 Orca 加密保存的 `~/.orca/lark/apps.enc` 里取密钥（只在内存里解密，直接喂给 `lark-cli profile add --app-secret-stdin`），缺哪个补哪个。`--dry-run` 只看缺哪些。
核对：`lark-cli auth status` 两个身份都是 ready。

## 4. 重建 bot

1. 在 Orca 里按原名新建 bot：下面「bot 名单」表里「文件夹」一列的每一个（表由 `config/bots.json` 生成，新 bot 接入时自动加行），加上豁免的 `social-assistant`。
   - `juan-assistant` 和其他 bot 一样整套进备份（SOUL、记忆、skill），换机照常恢复；它的飞书应用在 Juan 自己的飞书团队里，由她的账号管理。工作区 `~/Dropbox/Juan`，和 Neal 共用 `~/Dropbox/Family`，临时目录 `~/dev/scratch/juan/`。
2. `git clone git@github.com:xhZhang824623/orca-backup.git ~/orca/projects/orca-backup`，从它的 `bots/<bot>/` 里的 `SOUL.md`、`MEMORY.md`、`memory/`、`skills/`、`avatar.png` 拷进新建的 `~/.orca/bots/<bot>/`（`skills/` 里指向 orca-config 的链接原样保留）。`CLAUDE.md`、`AGENTS.md`、`bot.json` 由 Orca 生成，不要拷。
   - 每个 bot 的模型、飞书应用（appId 和 bot 名）、通知设置见 orca-backup 的 `orca/bots.json`；模型不用手设，`model-policy.timer` 会自动设。
   - 定时任务（邮件摘要、CSR 日报等）见 `orca/automations.json`，逐个用 `orca automations create` 按里面的名字、时间、bot、prompt 重建。
   - 旧机所有 systemd 用户单元在 orca-backup 的 `systemd/`，开着的是哪些见 `systemd/ENABLED.txt`。
3. 给每个 bot 接飞书入口（Orca 设置里选对应的 app），给需要的 bot 接 GitHub。
4. 链接共享 skill：`skills/multi-agent-collab/`、`skills/feedback-patrol/` 链到各开发经理 bot 的 `skills/` 目录。

## 5. systemd 用户定时任务

本仓库自带（复制到 `~/.config/systemd/user/` 后 `systemctl --user daemon-reload` 再 `enable --now`）：

| 单元 | 作用 |
|---|---|
| `orca-snapshot.timer` | 每晚跑 `bin/backup-orca`：bot、Orca 设置、定时任务、systemd 单元、邮箱助手代码备份到私有仓库 `orca-backup` 并推送 |
| `slot-lease-reap.timer` | 每小时回收孤儿槽位 |
| `model-policy.timer` | 每 2 分钟按 Claude 和 AGY 额度给所有 bot 换档（Fable 5.2 → Opus 5.6 → AGY → Codex），额度重置或提前恢复时切回；规则见 [AGENT-MODELS](AGENT-MODELS.md) |
| `feishu-push-reap.timer` | 每 10 分钟：发出免打扰时段压着的卡、叫醒到点的默认决策、把超时的实时进度卡标红；再跑 `needs-you-relay`，把没上飞书的 Orca「Needs you」问题转到飞书 |
| `feishu-trigger-morning-brief.timer` | 工作日 08:45 早报，周末不发（Neal 2026-12-26 定） |
| `feishu-trigger-feedback-patrol.timer` | 每天 08:30 反馈巡检（结论写进 patrol/<日期>/summary.md 给早报） |
| `feishu-trigger@.service` | 上面两个 trigger 的模板服务 |

不在本仓库、但旧主机上有的（按需迁移，代码各在自己的目录）：

| 单元 | 代码位置 |
|---|---|
| `feishu-live-bridge.service`、`feishu-live-codex.service` | `~/dev/vibecoding/feishu-live-bridge` |
| `lark-channel-bridge.bot.{claude,codex,agy}.service`（claude 有 `effort.conf` drop-in） | 全局 npm 包 `lark-channel-bridge`，`--profile <名>` |
| `teleagent-broker.service` | `~/dev/TeleAgent` |
| 其他（elos、now-sync、sde-media、zellij） | 与 Orca 无关，自行决定 |

crontab：目前只有一条一次性的飞书提醒脚本，与 Orca 无关。

## 6. 密钥清单（只列名字，不写值）

- `GITLAB_TOKEN`（gitlab.csrbtx.com 只读，环境变量）
- 各飞书 app 的 App Secret（在 `~/.lark-cli/config.json`）
- GitHub SSH key（push 本仓库）
- HUB 安装 U 盘：`~/Documents/HUB-安装U盘/private/wifi.xml`（只列名字）
- 邮箱助手（Mail-Assistant，建好后补）：163 授权码；CUHK / CSE 邮箱的登录方式

## AIInfra（2026-12-31）

公司人工智能新基建项目经理，公司世界（`--world company`）。Orca 实例 `5556a332-0a9b-4f82-908f-7973bd6ca31b`，路径 `~/.orca/bots/aiinfra`，飞书应用「AIInfra」（appId `cli_abbcae0f49b95bfd`，lark-cli profile `orca-aiinfra`），推卡用 `feishu-push --as aiinfra`，只有和 Neal 的私聊，没有群。

- 阶段：只读和汇报。实施、真实数据使用、外发、上线四件事各自要 Neal 另行授权，写在它的 `SOUL.md` 里；`SOUL.md` 以 `templates/project-manager-SOUL.md` 为底，共用规则由 `bin/partner-rules apply --bot aiinfra` 写入。
- 没有代码仓库。有仓库后要补：`SOUL.md` 的「我负责的范围」（Orca 项目名、repo id、主检出、远程、基线、交付剧本）、本文件第 2 节的项目表、`config/bots.json` 里它的 `workspaces`（现在只有它自己的文件夹 `bots/aiinfra`；仓库的工作区路径片段没加，不加的话重启后那里被打断的 worker 算到 Assistant 名下）。
- 接手资料在 DigitalSurgery 的 `work/ai-infra-q1/aiinfra-handoff/`，跟着 DigitalSurgery 的备份走。
- 还没做的（要 Neal 定或动手）：
  - 飞书多维表格「伙伴记忆（公司）」的单选项已经有了：2026-12-31 17:17 只读核对（`lark-cli base +field-get`），「记忆」表的「项目」「谁写的」和「决定」表的「项目」「谁记的」四个字段里都有 `AI 新基建` / `AIInfra`。以后核对用 `bin/bot-onboard add AIInfra --world company --kind manager --dry-run`。
  - 每晚的「公司记忆沉淀」定时任务只有 DigitalSurgery（21:30）、TeleSurgery（21:40）、Assistant（21:50）三个；`automations/company-distill.md` 已有 AIInfra 一行，定时任务本身还没建。建法：`bin/bot-onboard add AIInfra --world company --kind manager`（已接入的部分不会动，只补这一条，排在 22:00），或手工：
    ```
    orca automations trigger-options --bot AIInfra
    orca automations create --name '公司记忆沉淀（每晚 22:00）' --bot AIInfra --trigger 'FREQ=DAILY;BYHOUR=22;BYMINUTE=0' --timezone Asia/Shanghai --prompt '公司记忆沉淀时间到了。读 /home/nealzhang/orca/projects/Orca环境搭建/automations/company-distill.md 并照做（你是 AIInfra）。' --runs-in new --results-to none --missed-run-grace-minutes 720
    ```
  - `skills/multi-agent-collab/` 没有链到它的 `skills/`：授权实施、要派 worker 时再链。
  - Assistant 的 `SOUL.md` 转交表里还没有 AIInfra（由 Assistant 自己改）。
  - 没有实发过卡片，只做过 `--dry-run` 预览。

## bot 名单和新 bot 接入（2026-12-31）

起因：AIInfra 建好后没有任何共用规则，也没人发现。那时约 12 个脚本各自按名字列 bot，不在名单上的被悄悄跳过。现在只有一份名单，新 bot 自动接入，只问 Neal 一张卡。

### 一份名单：`config/bots.json`

所有按 bot 区分的脚本都经 `lib/partnerlib/roster.py` 读它，不再各存一份：`bin/feishu-push`（`BOTS`、`LOG_DIRS`）、`bin/partner-rules`（`WHO`、`OWN`）、`bin/lark-bot-profiles` 和 `bin/partner-secrets`（`PROFILES`）、`bin/needs-you-relay`（`BOT_KEYS`）、`bin/progress-board` 和 `bin/overnight`（`NAMES`）、`bin/company-memory`（`WHO`、`PROJECTS`）、`bin/partner-memory`（`WORLDS`、`COMPANY`）、`bin/resume-after-boot`（`WORKSPACE_BOT`）、`lib/partnerlib/state.py`（`BOT_WORLD`）、`review.py`（`FOLDERS`）、`job.py`（`WHO`）。读它们的 `bin/model-policy`、`status-truth`、`day-card`、`feishu-media`、`feishu-send-file`、`brief-card`、`worklog-card`、`dm-panel` 自动跟着走。

每个 bot 一条：

| 字段 | 意思 |
|---|---|
| `folder` | `~/.orca/bots/<folder>` |
| `key` | 推卡 `feishu-push --as <key>`、`partner --by <key>` |
| `name` | Orca 里的名字，要一字不差（`model-policy`、`needs-you-relay` 按名字找对话） |
| `orca_id` | Orca 的 bot id |
| `world` | `company` / `study` / `life`；`null` 只给前台 Assistant（三个世界都管，每件事要写明哪个） |
| `kind` | `manager`（项目经理）/ `assistant`（助手） |
| `apps` | 它的飞书应用，每个一条：`key`（第一个就是 bot 的 key）、`profile`（lark-cli profile 名）、`app_id`、`chats`（能推到哪，`dm` 必有，有群才写群）、`user_profile`（借 Neal 在那个租户的用户身份读消息时写）。一个 bot 两个应用就写两条，第二条有自己的 key（CUHK-Assistant 的 `cuhk-medair`）。还没接飞书应用的 bot 写 `[]`：规则、`partner`、记忆照常，但不能以它的名义推卡（`feishu-push --as <key>` 会说「还没接飞书应用」），转发和总卡悄悄跳过它，重启后它工作区里被打断的 worker 先算到 Assistant 名下；接好后重跑 `bot-onboard add` 自动补上 |
| `other_tenant` | 别人飞书团队里的 bot（Juan-Assistant）：不读它的文件，不给它发 Neal 的卡，不进总卡 |
| `rules_extra` | 共用规则的附加段（`templates/partner-rules-extra.json` 里的名字） |
| `board_name` | 总卡「全部任务进展」里怎么称呼它；不写就用 `name` |
| `memory` | 记忆放哪：`feishu`（公司多维表格，不进 Dropbox）或 Dropbox 的 `个人` / `学业` / `家庭` |
| `company_project` | 公司记忆多维表格里它的「项目」；有这一项的 bot 才能 `company-memory --by <key>` |
| `workspaces` | 工作区路径片段，重启后那里被打断的 worker 算到它名下；没有仓库的只写 `bots/<folder>`，有仓库后把仓库路径片段加进来 |
| `dm_pending` | 接入时还查不到私聊 chat id，先用 Neal 的用户 id 推；Neal 给它发过消息后再跑一次 `bot-onboard add` 会换掉 |
| `soul` | 写 `hand` 表示它的 `SOUL.md` 是手写的：`bot-onboard add` 不按模板重排，只写共用规则块 |
| `repo`、`orca_repo_id` | 它的仓库路径和 Orca 里的仓库 id，给人看的；脚本认工作区靠 `workspaces` |

另外两段：`exempt` 是明确不接入的 bot，每个写明原因（现在只有 `social-assistant`）；`listing_order` 记着几个脚本历来的列出顺序（帮助文字、先匹配先得），没写到的 bot 按文件顺序排在后面，新 bot 不用管它。文件写坏了（不是合法 JSON、重复的 key、缺私聊、世界写错）不会悄悄少一个 bot：`bin/bot-onboard check`、`bin/partner-rules check`、`bin/selfcheck` 和 tick 里「新 bot 接入」一项都报错，接入命令拒绝在坏文件上改；其他脚本（推卡、提醒等）为了不全停，先按 git 里上次提交的那一版跑，并在标准错误里写一行「bot 名单读不了」。git 里也拿不到好的版本时，所有脚本报错停下。`bin/bot-onboard` 自己写名单前先校验、先备份，一步替换，不会写出半个文件。

下面这张表由 `bin/bot-onboard docs` 按名单生成，不要手改：

<!-- bot 名单：由 bin/bot-onboard docs 按 config/bots.json 生成，勿手改 -->
| bot（Orca 里的名字） | 文件夹 | 推卡 `--as` | 世界 / 类型 | lark-cli profile → appId | 能推到 | 记忆 | 备注 |
|---|---|---|---|---|---|---|---|
| Assistant | `assistant` | `assistant` | 三个世界（前台） / 助手 | `orca-assistant` → `cli_ab950193c7fa1bf7` | dm | 飞书多维表格，项目「CSR 通用」 |  |
| DigitalSurgery | `digitalsurgery` | `ds` | 公司 / 项目经理 | `orca-ds` → `cli_ab957d04b0b81c16` | dm、patrol | 飞书多维表格，项目「数字外科」 |  |
| TeleSurgery | `telesurgery` | `tele` | 公司 / 项目经理 | `orca-tele` → `cli_abaa677b30391c2f` | dm | 飞书多维表格，项目「远程手术」 |  |
| AIInfra | `aiinfra` | `aiinfra` | 公司 / 项目经理 | `orca-aiinfra` → `cli_abbcae0f49b95bfd` | dm | 飞书多维表格，项目「AI 新基建」 |  |
| CUHK-Assistant | `cuhk-assistant` | `cuhk` | 学习 / 助手 | `orca-cuhk` → `cli_abaa043eb6b91c0d` | dm | Dropbox「学业」 |  |
| CUHK-Assistant（第二个应用） | `cuhk-assistant` | `cuhk-medair` | 学习 / 助手 | `medair` → `cli_abaa0bfc04391bce` | dm | Dropbox「学业」 |  |
| MedAir-Assistant | `medair-assistant` | `medair` | 学习 / 助手 | `orca-medair` → `cli_abaa08e62ff95c1a` | dm | Dropbox「学业」 |  |
| Mail-Assistant | `mail-assistant` | `mail` | 生活 / 助手 | `orca-mail` → `cli_aba8ddf7f5781bcb` | dm | Dropbox「个人」 |  |
| Juan-Assistant | `juan-assistant` | `juan` | 生活 / 助手 | `orca-juan` → `cli_aba825e87ff85cdc` | dm、family | Dropbox「家庭」 | 别人的飞书团队，不读它的文件、不给它发 Neal 的卡 |
| AIHome | `aihome` | `aihome`（还不能推） | 生活 / 项目经理 | 还没接飞书应用 | — | Dropbox「个人」 | Neal 在 Orca 里接好飞书应用后再跑一次 bot-onboard add |
| Social-Assistant | `social-assistant` | 不接入 | — | — | — | — | 豁免：不是 Neal 的工作助手，没有共用规则；它的飞书应用是自愿开启的（SOCIAL_FEISHU_DM），见 docs/SOCIAL_ASSISTANT.md。Neal 没让动（2026-12-31） |
<!-- bot 名单结束 -->

### 一条接入命令：`bin/bot-onboard`

前提：bot 已在 Orca 里建好、接好飞书应用。Neal 在飞书里给它发过一条消息更好（查得到私聊 chat id）。

```
bin/bot-onboard detect                                             # Orca 里有、名单上没有的 bot，带建议的世界和类型
bin/bot-onboard add <名字或文件夹> --world company|study|life --kind manager|assistant [--project P] [--key K] [--dry-run]
bin/bot-onboard exempt <名字或文件夹> --reason '<为什么不接入>'       # 写进豁免，之后不再报
bin/bot-onboard check                                              # 名单外的 bot 一行一个，有就退出码 1
bin/bot-onboard docs                                               # 重新生成上面的表
```

`add` 依次做下面的事，每一步先看再改，重复运行不出错；改任何已有文件前先备份到 `~/.local/state/bot-onboard/backups/<时间>-<bot>/`；不提交、不推送、不发卡：

1. 写名单条目：key 默认是文件夹名去掉 `-assistant`；飞书应用取 Orca 给它接的那个；还没接飞书应用的照样接入，`apps` 先空着，结果里写明要 Neal 接好后重跑这条命令（重跑时补上应用、profile 和私聊）；私聊 chat id 从 `~/.config/orca/lark-state.json` 的 `seenPeople` 取，取不到就先用 Neal 的用户 id 并标 `dm_pending`，结果里写明要 Neal 先给它发一条消息。
2. 生成规则文件：`manager` 用 `templates/project-manager-SOUL.md`，`assistant` 用 `templates/helper-SOUL.md`，都接上 `templates/partner-service-SOUL.md`。它原来的用途、职责、限制原样保留在最前面，「Never」合成一节、它自己的几条在前；模板里项目特有的地方写「有仓库后再补」；「代 Neal 发飞书消息」默认不给常设授权。已有共用规则的 SOUL 正文不动。命令不调模型，所以结果里会标「需要助理润色」：把原文揉进模板是助理的事（参照 aiinfra 的 SOUL）。
3. `partner-rules apply --bot <文件夹>` 写入共用规则块。
4. `orca bot set --bot <名字> --model … --effort …`：取值问 `bin/model-policy pick`（额度够就是 Fable 5.2 · high），已经是就不动。
5. `bin/lark-bot-profiles` 建 lark-cli profile（密钥从 Orca 的加密库直接传给 lark-cli，不显示、不落盘）。
6. 公司世界的 bot 另外三件：只读核对多维表格「伙伴记忆（公司）」四个单选字段（「记忆」的「项目」「谁写的」，「决定」的「项目」「谁记的」）有没有它的项目名和名字，缺的话给出补选项的确切命令，留给助理执行（这个接口是整体替换，命令不自己写线上表）；先 `orca automations trigger-options --bot <名字>` 再建每晚的「公司记忆沉淀」（排在现有几条之后 10 分钟，不进 23:00 以后）；在 `automations/company-distill.md` 的表里加一行。
7. 重新生成本文件的 bot 表。
8. 核对：`partner-rules check`、`feishu-push --as <key> … --dry-run`。

结果最后列出「需要 Neal 做」和「留给助理」：润色规则文件、提交配置中心（`config/bots.json`、本文件、`automations/company-distill.md`）、`docs/V14.md` 里 `reports.lead` 的 `--to` 名单、Assistant 的 SOUL 转交表、要派 worker 的经理链上 `skills/multi-agent-collab/`、实发一张测试卡。

### 自动发现（每 5 分钟，`partner-tick` 的「新 bot 接入」一项）

不新增定时器：`bin/partner-tick` 的任务表里多了一项，跑 `partner onboard check`（`lib/partnerlib/onboard.py`）。每次比对 Orca 的 `bots.list` 和名单：

1. **新发现**（名单上没有、也没豁免）：立刻做安全的部分。设模型；在它的 `SOUL.md` 里加一小段带标记的临时规则（`<!-- 接入中：… -->` 到 `<!-- 接入中结束 -->`：只读和汇报、不改任何东西，加上开发主机安全那条），正式接入时自动换掉。然后以 Assistant 的名义发**一张**决策卡（`feishu-push --as assistant --task onboard-<key>`），两问：属于哪个世界、是项目经理还是助手，按它自己写的用途给出建议项。
2. **已问未答**：什么都不做，不重发。同一个 bot 只发一次，凭 `feishu-push` 自己的任务记录 `assistant__onboard-<key>.json` 和 `~/.local/state/partner/onboard.json`。
3. **Neal 答了**：Assistant 按现有规则 `feishu-push --as assistant --task onboard-<key> --decided '1A 2B'` 记下；下一次检查读到答案，跑和 `bot-onboard add` 一样的步骤，再在同一个任务上发一张绿色的完成卡（第一行「待你：…」或「不用你动手」）。Assistant 记下答案后可以马上自己跑一次 `bin/partner onboard check`，不用等 5 分钟，输出里有「要助理做」的清单；之后 `bin/partner onboard status` 也能再看到。

出错不影响 tick 里别的事：每个 bot 各自捕获，写进 `~/.local/state/partner/onboard.log`，下次再试；同一个 bot 连续 3 次没做成，给 Neal 发一张「新助手接入没做成」的卡，只发一次，之后每小时再试。免打扰和空档合并由 `feishu-push` 自己管。本机只读（待命）时这一项和其他发卡的项一样暂停。

不接入的 bot：告诉助理，助理跑 `bin/bot-onboard exempt <文件夹> --reason '…'`，临时规则和没答的卡一起收掉。Juan-Assistant 在名单上（`other_tenant`），接入的代码不读它的文件、不给它发卡。

### 检查不再跳过

`bin/partner-rules check` 和 `bin/selfcheck`（`roster` 一行）都会把「Orca 里有或 `~/.orca/bots` 下有、名单上既没有也没豁免」的 bot 报成问题，退出码非零，写明是已发卡等回答还是还没处理。Orca 没在运行时只核对文件夹。

### 出问题时手工接入

1. `bin/bot-onboard detect` 看它被认成什么；`bin/partner onboard status` 看自动接入停在哪；`~/.local/state/partner/onboard.log` 看每一步和失败原因。
2. `bin/bot-onboard add <名字> --world … --kind … --dry-run` 先看会做什么，再去掉 `--dry-run`。失败的那一步修好后重跑整条命令即可。
3. 命令本身坏了：手工在 `config/bots.json` 的 `bots` 里照着同类 bot 加一条（appId 看 `orca bot list` 或飞书开放平台，私聊 chat id 看 `~/.config/orca/lark-state.json` 的 `seenPeople`），然后 `bin/lark-bot-profiles`、照模板写 `SOUL.md`（先备份）、`bin/partner-rules apply --bot <文件夹>`、`bin/bot-onboard docs`、`bin/partner-rules check`、`bin/selfcheck`。
4. 想恢复接入前的文件：`~/.local/state/bot-onboard/backups/` 里按时间找。
5. 验证：`bin/partner-rules check`、`bin/selfcheck`、`bin/feishu-push --as <key> --to dm --title '<标题>' --text '<内容>' --dry-run`（只预览不发）；实发一张测试卡由 Assistant 在 Neal 知道的情况下做。

## Social-Assistant

个人社媒助手只属于 `--world life`。现有 Orca 实例 `c531dc67-1490-41fc-ac7b-2c6dd7ce8bd7`，路径 `~/.orca/bots/social-assistant`。换机按原名恢复，核对新实例和路径。`model-policy` 枚举 bot，无需独立角色规则。具体操作见 [使用手册](SOCIAL_ASSISTANT.md)。

### 运行目录和安装

在经审查的完整 V14 发布目录执行。需要 `bin/partner`、`lib/partnerlib`、`bin/feishu-send-file` 和本次社媒增量。旧分支缺这些依赖时先在发布目录补齐。Ubuntu 使用系统 Python 3.12、python3-venv、Bubblewrap、fonts-noto-cjk、fonts-dejavu-core、Chromium 系统依赖和可用的 X11 或 XWayland 会话。浏览器和 OCR 依赖都放在专用目录。

```bash
runtime="$HOME/.local/share/social-assistant"
/usr/bin/python3 -m venv "$runtime/venv"
"$runtime/venv/bin/python" -m pip install -r config/social-requirements.txt
PLAYWRIGHT_BROWSERS_PATH="$runtime/browsers" "$runtime/venv/bin/python" -m playwright install chromium
bin/social-life --world life init
bin/social-install --dry-run
```

首次使用空目录初始化。恢复旧状态时跳过 init。审查通过并获准安装后执行 `bin/social-install --apply`，只同步 SOUL.md 和 skills/social-ops/SKILL.md，保留 Orca 生成的文件。旧版保存在 `~/.local/state/social-assistant/install/时间戳/`，回滚时还原旧文件并撤去 created.txt 中本次新增的文件。

- 唯一工作区为 `~/.local/state/social-assistant/life`，权限 0700。Orca 只关联该目录与隔离入口，禁挂载公司、学业、科研、课程、其他 bot、工作日志、记忆源和 Dropbox/Juan。不要授予跨库连接器。`bin/social-life` 只读挂载所需代码、系统库、字体、专用运行时，个人状态可写，非 live 环节断网。Bubblewrap 失败直接停止。隔离只覆盖该入口的进程，Orca 的工作区与工具授权需另行核实。
- 保存 `style.json`、`topics.json`、`workspace.json`、`drafts/`、`records/` 和 `metrics/` 的同一份私有快照。`inbox/`、`evidence/` 仅本机使用，定期清理。不要随代码备份浏览器 Cookie。`guard/labels.json` 可由可信管理端提供仅含散列的 partner 索引，更新时只替换散列文件。检查器固定独立 PARTNER_STATE 和空目录列表 PARTNER_MEMORY，不加载原始记忆。无索引时仅有通用规则和本地扫描，无法匹配私有记忆片段。
- 三个独立 Chromium Profile 分别为 `~/.local/state/social-assistant/life/profiles/x`、`profiles/xhs` 和 `profiles/medium`。获准上线后本人依次运行 `bin/social-life login x --live`、`bin/social-life login xhs --live`、`bin/social-life login medium --live`。首次扫码或登录由本人操作。禁止复用日常浏览器或绕过验证。

### 个人飞书和授权

Social-Assistant 已连接「Xianghui家的飞书」，与 Mail-Assistant 同属个人租户。换机在 Orca 关联同一专属应用，确认收件人为 Neal 本人的私聊。禁止借用 Mail、公司或其他应用的身份。变量由管理员在外层受信环境注入，值不写进仓库。

1. 配置 `SOCIAL_FEISHU_APP_ID` 和 `SOCIAL_FEISHU_DM`。后者是本应用下 Neal 的 open_id 或已核验的个人私聊 ID。运行 `bin/lark-bot-profiles --social-only --dry-run`，核实缺失后经授权执行 `bin/lark-bot-profiles --social-only`。沿用第 3 节的 keyring 和 lark-cli 依赖，只补 `orca-social`。已有 profile 人工核对归属。
2. 外层桥使用 `bin/feishu-push --as social --to dm --dry-run --file "$CARD"` 预检中文摘要，`bin/feishu-media --as social --to dm --message "$SOURCE_MESSAGE_ID"` 仅限上线后按本人指令取指定图片。人工审图后送入 inbox。预览图命令由 `preview 编号 --dry-run` 输出。开发期间不连接真实飞书。上线后所有送达先核对专属私聊、权限和 `bin/partner lease may-send`，23:00 至 08:30 暂缓新卡和文件，禁止默认批准。
3. 同一应用私聊入口核对 Neal 原消息。只在需要 API 时向隔离入口注入 `X_OAUTH2_USER_TOKEN` 或 `X_CONSUMER_KEY`、`X_CONSUMER_SECRET`、`X_ACCESS_TOKEN`、`X_ACCESS_TOKEN_SECRET`，可选 `MEDIUM_INTEGRATION_TOKEN`。仅使用本人授权的用户令牌。账号、密钥与平台权限不在代码里保存。

### 定时复盘

审查通过并授权后，在 Orca Automations 选择 Social-Assistant，时区 Asia/Singapore，每天 09:00 对近期已发帖号清单逐个运行 `bin/social-life monitor x 帖号 --api --live`、`bin/social-life monitor xhs 笔记编号 --live`、`bin/social-life monitor medium 文章编号 --live`。没有 X API 时去掉 `--api`。仅用本人核验过的已发布编号，不能把草稿当成已发。逐条失败报人工处理，禁止自动登录重试。采集结束执行 `bin/social-life digest --days 1`，周一 09:15 再执行 `bin/social-life digest --days 7`。只输出私聊摘要，互动回复逐条另等本人确认。此处只给配置方法，安装脚本不注册任务、不发消息。


## 主机内存：Orca 自动重开，测试环境有上限（2026-12-25）

起因：内存用满，内核杀了 Orca 的一个渲染进程，systemd 把同一单元里的其他进程一起停掉，Orca 整个退出，没有东西把它打开。

### 安装、撤销、查看

合并到 master、主检出更新之后运行。不会重启 Orca，也不动任何容器：

```bash
~/orca/projects/Orca环境搭建/bin/host-memory-setup install    # 先看会做什么：加 --dry-run
~/orca/projects/Orca环境搭建/bin/host-memory-setup undo       # 撤销：恢复原来的登录自启项，Orca 继续开着
~/orca/projects/Orca环境搭建/bin/orca-guard status
~/orca/projects/Orca环境搭建/bin/test-copies status
```

装了什么：`orca-guard.service`、`test-copies.service/.timer`、两个 `OOMPolicy=continue` 的 drop-in、登录自启项 `orca.desktop`（原件存在 `~/.local/state/orca-guard/`）。

### Orca 看护（`bin/orca-guard`）

- 登录自启项只叫起看护，由看护打开 Orca，所以不会开出两个；看护起不来时，自启项直接打开 Orca，和以前一样。已经开着的 Orca（包括手动打开的）只看着，不重开。
- 崩溃、被杀、带错误码退出：等 5 秒，确认不是注销或关机，再打开。10 分钟内第 3 次失败就停手，飞书提醒一次；之后有人手动打开，会接着看护。
- 正常退出不重开。怎么区分：看退出码；手动打开的 Orca 没有退出码可看，就看 `~/.config/orca/SingletonLock`，正常退出会删掉它，崩溃会留下。`kill -9` 和内核杀进程分不开，会重开；想关掉它，用 Orca 自己的退出。
- 环境变量继承自 systemd 用户管理器，和登录自启程序拿到的一致（2026-12-25 逐个比对过，只差 GNOME 给自启程序加的几个标记），不写进单元文件，也不写进日志。
- 记录在 `~/.local/state/orca-guard/events.jsonl`。

**系统密码库锁着时不打开 Orca（2026-12-30）。** Orca 存下的飞书、Google 登录都用一把钥匙加密，钥匙在系统密码库（gnome-keyring）里。密码库锁着时打开 Orca，它可能换一把新钥匙，存下的登录就全打不开了：12-28 自动登录之后出过一次。

- 每次打开 Orca 之前先看密码库。开着就直接打开；锁着就弹系统自己的密码框，等到打开为止，等多久都不打开 Orca（屏幕锁着时不弹，框被关掉就 30 秒后再弹）；连续 3 分钟没有回应，飞书提醒一次，照旧打开。
- 没人输密码、Orca 关着满 5 分钟，飞书提醒一次：`bin/resume-after-boot` 的定时器调用 `orca-guard remind`，没人登录时也管用。夜里和勿扰时段先不发，过后还关着才发。
- **自动登录要一直关着**：自动登录没有人输密码，密码库就不会打开。`/etc/gdm3/custom.conf` 里这两行都要是 `false`（要 sudo，本人改；第二行管的是退出桌面以后自己再登录）：

  ```ini
  AutomaticLoginEnable = false
  TimedLoginEnable = false
  ```

- 钥匙有备用，存在同一个密码库里，留最新的 3 把。打开 Orca 之前、打开 1 分钟后、以后每 10 分钟看一次，钥匙变了就多存一把，飞书提醒一次。钥匙本身不会出现在屏幕、日志、文件和消息里。

  ```bash
  ~/orca/projects/Orca环境搭建/bin/orca-guard key status        # 有几把，各是什么时候的，正在用哪一把
  ~/orca/projects/Orca环境搭建/bin/orca-guard key restore       # 换回最新的、和现在不同的那把；后面加数字指定第几把
  ```

  换回之后退出 Orca 再打开，连接就恢复了，不用重新关联。
- 停掉或重启看护时，已经弹出来的密码框会留在屏幕上，输密码或者关掉都行。别用程序去撤它：gnome-keyring 46 收到撤销请求会崩溃，密码库对所有程序都重新锁上（2026-12-30 在独立环境里试出来的）。

### 测试环境副本的上限（`bin/test-copies`）

数字只在 `config/test-copies.json` 一处：完整副本 3 套、测试数据库 1 套、测试容器总内存 12 GB（到 11 GB 开始腾位置）、电脑至少留 4 GB、闲置 30 分钟才算没人用。看板那套（3190 页面的后端，端口 8101）保留，另算，不占 3 套的名额。

- 一套副本 = 同一个 compose 项目（`sde-o<数字>-…`）里连在同一个网络上的容器，和在哪个工作区、怎么起的无关。主栈、GPU 服务和其他项目不在范围内。
- 超了就停「最久没人用、没标保留」的那套，只 `docker stop`。程序只会用 `ps`、`inspect`、`stop`、`start` 四个 docker 命令，删不了东西。
- 「在用」的依据：网关、接口、页面有网络访问（网关关了访问日志，所以看流量计数），容器在用 CPU，有测试在跑，有人 `docker exec`，有别的容器接在它的网络上，刚启动过。读不到数据、刚开始观察、隔太久没观察，都按在用算。
- 都在用时什么都不停，只叫醒负责的 bot 一次；情况不变，6 小时后才再提醒。
- 起新的一套之前跑 `test-copies room`：会先腾位置，没有位置就说明原因（退出码 3）。`slot-lease acquire` 已经自动先跑它。直接 `docker compose up` 不会被拦，一分钟内会被算进去。
- 停掉的重新起来：`test-copies start 名字`；保留：`test-copies keep 名字 原因`；取消：`unkeep`。
- 全量测试一次只跑一份：学苑测试脚本（`be.sh`、`fe.sh`、`full.sh`）本来就排在 `/tmp/five-scratch/test.lock` 这把锁上，直接用，不要再包一层。别处的全量测试用 `test-copies full-test -- 命令`，排的是同一把锁。
- 记录在 `~/.local/state/test-copies/events.jsonl`。

### 所有副本共用的内存总上限（要 sudo，本人运行）

`sdecopies.slice`：到 11 GB 开始回收，12 GB 封顶，交换区最多 1 GB。超了只会在测试容器里面杀进程，不会波及桌面和 Orca。

```bash
sudo systemctl set-property sdecopies.slice MemoryHigh=11G MemoryMax=12G MemorySwapMax=1G
```

撤销：

```bash
sudo systemctl set-property sdecopies.slice MemoryHigh=infinity MemoryMax=infinity MemorySwapMax=infinity && sudo rm -r /etc/systemd/system.control/sdecopies.slice.d
```

- 加了内存条：改 `config/test-copies.json` 的 `tests_max_gb`，再跑 `bin/test-copies limit`，它按新数字打印这两条命令。
- 为什么不影响正在跑的容器：`set-property` 只给这一个分组写上限，立即生效，重启后还在；不重启 docker，也不需要 `daemon-reload`（重载可能让正在跑的 GPU 容器丢掉显卡，所以特意避开）。现有容器都在 `system.slice`，不在这个分组里。
- 现有容器不会自己进去，容器属于哪个分组是创建时定的。下次重建时，在 compose 文件的每个服务里加一行，再照常 `docker compose up -d`：

  ```yaml
      cgroup_parent: sdecopies.slice
  ```

  `test-copies status` 会写每一套「在总上限里」还是「还没进总上限」。全部进去之前，靠 `test-copies` 按实际合计用量（超过 11 GB）腾位置，不依赖这个分组。

## 7. 验证

- [ ] `orca bot list` 能看到所有 bot
- [ ] 在飞书里给 Assistant 发「你是谁」，有回复
- [ ] `bin/feishu-push --as assistant --to dm --text '重建测试'` 能收到
- [ ] `systemctl --user list-timers` 里上面 5 个 timer 都在
- [ ] `bin/slot-lease status` 正常
- [ ] `bin/host-memory-setup status` 两个单元都在跑，`bin/orca-guard status` 显示 Orca 开着，`bin/test-copies status` 能列出副本
- [ ] 自动登录关着（`/etc/gdm3/custom.conf`，见「Orca 看护」）：重启后输一次登录密码，Orca 自己打开，`bin/orca-guard status` 显示系统密码库开着、至少有 1 把备用钥匙
- [ ] 第二天早上收到早报

## 规则和每个助手的说明（核心仓库）

在 Orca 里按原名建好所有 bot 之后：`git clone git@github.com:xhZhang824623/partner-core.git ~/partner`，再跑 `bin/partner-core deploy --dry-run` 看要写哪些，没问题就去掉 `--dry-run`。它把每个助手的 SOUL.md、自带技能和共享技能的链接、Neal 的画像偏好、Claude/Codex 全局规则写回原处；原处已有不同的文件会先存到 `~/.local/state/partner-core/replaced/<时间>/`。记忆不在这里：个人、学业、家庭的在 Dropbox（`partner-memory` 会自动交给助手），公司的在飞书「伙伴记忆（公司）」。

## 机密（age 加密，跟着核心仓库走）

所有 bot 的飞书 App Secret（含 Juan-Assistant）和 Mail-Assistant 的登录文件，加密存在私有仓库 `partner-core` 的 `secrets/secrets.json.age`，每晚 23:30 有变化就重新加密。新机器：

1. 装 age（GitHub 发布页的静态程序放进 `~/.local/bin`，核对 sha256），`git clone git@github.com:xhZhang824623/partner-core.git ~/partner`。
2. `bin/partner-secrets init`：生成这台机器的钥匙，打印一条 `add-device` 命令（它不会自己改钥匙清单）。
3. 批准：在一台已信任的机器上运行那条命令，推送（`partner-core sync` 每晚也会推）。没有旧机器时，就在新机器上用恢复钥匙：把 Bitwarden 里「伙伴机密恢复钥匙」存成一个临时文件（600），运行 `partner-secrets add-device <新机器公钥> <名字> --identity <临时文件>`，看到 approved 后删掉临时文件。新机器自己的 `device.key` 不要动。
4. `git pull` 后 `bin/partner-secrets restore`：写回 Mail-Assistant 的登录文件、补上缺的 lark-cli bot profile。Orca 里每个 bot 的飞书应用要在 Orca 设置里重新关联（appId 见 orca-backup 的 `orca/bots.json`）。

## 从备份恢复（restic，在笔记本上）

`partner-secrets restore` 会写回备份密码 `~/.config/partner/restic.pass`。然后：

```
export RESTIC_REPOSITORY=sftp:Laptop:/home/nealzhang/partner-backup/restic RESTIC_PASSWORD_FILE=~/.config/partner/restic.pass
restic snapshots                                   # 看有哪些
restic restore latest --target /tmp/r --include ~/.orca/bots   # 先恢复到临时目录，核对后再拷回
```

离线硬盘（每月一份，放家里）：在硬盘根目录的 `partner-backup/restic`，同一个密码，`RESTIC_REPOSITORY=/media/nealzhang/PARTNER-OFFLINE/partner-backup/restic`。

Orca 的 SQLite 工作记录在快照的 `~/.cache/partner-backup/db/` 里（一致的拷贝），Orca 停着的时候拷回 `~/.config/orca/` 对应位置。

## 卡片样式

`git config core.hooksPath .githooks`（换机后在本仓库里跑一次），然后 `bin/card-render --check` 应该全部 ok。进度卡的步骤图标是每个飞书应用各自上传的图片：新机器第一次发卡时自动画好并上传（需要 `python3-pil` 和已恢复的 lark-cli profile）。


### 本人双私聊试用

默认关闭。保留同版隔离检出的 `bin/dm-panel`、`lib/dm_panel.py`、原 `bin/feishu-push`、`bin/lark-bot-profiles` 的应用映射和 `lib/partnerlib/`。无需运行 profile 安装脚本。在仓库根用 `/usr/bin/python3 -B tests/automation/test_dm_panel.py` 跑合成回归，再走[沙盒与手动试用步骤](DM_PANEL.md)。示例用到 `jq`。不注册服务、定时任务或回调。

第二轮 live 入口使用 `messages.get`、同聊天号 `chats.get` 和 `lark-cli profile list` 联合核验。单条消息回包缺少 `chat_type` 或 `app_id` 时由聊天详情和 profile 补齐，仍要求内部 `p2p`、`external=false`、本人 `owner_id`、文本未编辑未删除。执行方可属于当前飞书私聊话题，不能用其他 bot 或其他会话。启用既可接收旧五字段事件，也可用 `--since-message om_...` 让程序重新读取并纳管近 24 小时的本人文本消息，消息号未经 API 核实不会改变启用起点。真实演练仍须由总助理在审查后手动执行，工作区内离线测试禁止调用飞书、发卡或 PATCH。

Schema 2.0 卡片读回按 app sender、本人私聊、删除状态、header 摘要和单调 `update_time` 核验，允许 PATCH 后 `updated=true` 的服务端回包。卡片交互只保留 `collapsible_panel` 与受控 `open_url` 跳转，禁止 callback 按钮，因为 Orca 会吞掉未注册的 callback。

旧机先查两侧 `status` 和 `pending`，能读回时由发送方 `verify` 核对原卡，再由总助理停用。旧格式升级时冻结旧批次，停用后的 `pending` 仅用于核对。不要把 `~/.local/state/feishu-push/dm-panel/` 的启用状态带到新机，不重放旧批次。新机分别 `check`，核实当前 Home、既有应用、本人私聊入站事件、按号读回和协调设备资格，经授权再启用。仅接收本期新消息。不能核实时保持关闭，原回复流程照常。

### 方案 B 一事一卡增量

`bin/dm-panel` 与 `lib/dm_panel.py` 通过 `card_mode:"task"` 保留一事一卡路径，旧汇总卡仍以 `summary` 模式运行。任务模式为每题维护独立消息回执和 `card_routes` 历史映射，引用任意旧卡的 `parent_id` 会沿用当前题目版本。`sync` 只 PATCH 当前卡，`recall` 在三分钟内防抖地重发未完结卡并把旧卡缩成指引，完成、失败或停用会取下 Pin。原卡被刷走时使用原消息 reply 发送底部结果卡，旧卡仍保留只读路由。

真实环境的 Pin、reply 和消息列表读取仍需要对应飞书权限，权限不足记录 `unsupported` 并继续交付。所有任务模式回归使用 `Sandbox` 合成传输，未调用真实飞书写接口。

消息读回还区分正文编辑与 reaction 造成的 `updated=true`，live 进程仅在正文 hash 基线或明确 reaction 元数据可核实的情况下接受；无法恢复基线时停在待核对。

复核增量还修正了角色隔离的 Pin 清理、reaction 独立接口核验、同批卡片沉底判断、邮件新版投影、半程 recall/reply 的 verify 安全锁和捕获原文不落盘。`parent_id`/`root_id` 只从真实 `messages.get` 回包取值，外部命令字段不能伪造引用。

### 「全部任务进展」总卡

`bin/progress-board` 在 Assistant 私聊里放一张卡，汇总所有助手未完结（running / decide）的实时任务卡：谁在办、几分之几、进度条、预计时间、当前那一步，等 Neal 定的标黄并写出问题，超时的标红；同一个任务 key 在总助理和别的助手下都有时只显示别的助手那条；不显示 Juan-Assistant。渲染、发送、改卡都复用 `bin/feishu-push`（发送走 `orca-assistant` 这个 lark-cli profile，见第 3、6 节，密钥不另存）。

- 数据：`~/.local/state/feishu-push/tasks/<bot>__<key>.json`（只读）。
- 总卡自己的状态：`~/.local/state/feishu-push/board.json`（消息 id、聊天、内容摘要、`open`、`paused_note`、上次重发时间，处理中可能还有 `pending_send`、`pending_shrink`、`needs_resend`）。换机不用带：新机第一次 `sync` 会发一张新卡。旁边的 `board.lock` 是读写总卡的锁，`board.runner.lock` / `board.dirty` 是后台单实例和「有更新」标记。这三个文件不要删：锁文件在不代表锁没人拿着，删掉正在用的锁会让两个同步同时写，旧内容可能盖掉新内容。
- 用法：`progress-board sync`（第一次发卡，之后原地改同一张，内容没变不发请求；卡已知被撤回、删除或超期时手动 `sync` 会补发一张）、`progress-board resend`（重发到聊天最下面，旧卡缩成「已移到下方」；resend 发出的任何一张卡（首发、替换失效卡、普通重发、中断后补完）成功后 3 分钟内再 resend 都不发；旧卡没缩成功会记下，下次 resend 只补缩、不再发新卡，结果分「已缩」「已消失」「待处理」）、`progress-board show`（终端文字版，不发）；`--dry-run` 打印卡片 JSON，对 pause / resume 只说明会怎么改，不碰 `board.json`。`--state-dir` 指向 feishu-push 自己以外的目录时 sync / resend 只预览（设了 `PARTNER_FAKE` 才走模拟发送）。
- 暂停和恢复自动更新：`progress-board pause --note '为什么停'`、`progress-board resume`。这两个命令和 sync 用同一把锁；不要直接改 `board.json`。当前卡已失效（`needs_resend`）或上一次发送没完成（`pending_send`）时 `resume` 拒绝并提示先跑 `sync`，因为后台只改卡，恢复了也不会更新。并发保证只覆盖这些命令和后台同步之间（都拿同一把锁）；不拿锁直接改文件的外部写入不在保证范围内，程序只做到：当前卡 id、聊天或发送记录的幂等键被换掉时不写回并提示人工核对回执。后台同步写回时只更新自己的字段（摘要、时间、消息 id 等），按写回那一刻的文件逐字段合并，所以暂停、说明不会被覆盖，文件被删也不会被重建。总助理在 2026-12-23 14:22 手工写的 `open=false` 加 `paused_note` 是合法的暂停状态，新代码照样认。
- 安全约束：卡只发到 feishu-push 配置里的总助理私聊；`board.json` 里的聊天对不上、文件损坏、消息 id 不合法时停止一切发送和编辑并报错，要人工修好或删掉再 `sync`。恢复记录在任何请求之前整体校验：`pending_shrink` 必须是不重复的消息 id、不能含当前卡、必须有绑定在总助理私聊的当前卡；`pending_send` 必须是完整的发送记录：幂等键、时间、操作、目标聊天、要替换的卡 `old`、内容摘要 `digest` 一个不能少，类型都要对；首发的 `old` 必须写明为 null 且没有当前卡，替换（replace）必须对应已知失效的当前卡，普通重发（resend）要求当前卡没失效、也没有待缩的旧卡；不合格一律零请求、退出 1、原文件不动。每次写回前，要写的整个对象按同样规则再查一遍（比如新卡 id 和待缩旧卡冲突），不合格就不写。发送记录超过 55 分钟还没回执时不再自动续发（飞书同一幂等键只保证去重 1 小时）：先到总助理私聊看那张卡到了没有，到了就撤回多余的，再用 `sync --forget-pending` 或 `resend --forget-pending` 放弃这条记录后照常处理。有 `board.json` 却没有消息 id 时 `sync` 不自动首发，用 `resend`。新发卡带幂等键，发送前先记下操作和要替换的旧卡，中断后再跑同一命令会用同一个键接着完成；回执里没有合法消息 id 或聊天不对就不记成功；新卡 id 和待缩的旧卡在同一次写入里登记；重试拿回的是第一次发出的旧内容时会立刻改成最新内容。整个 sync / resend 在 `board.lock` 下进行（锁内读任务、渲染、判重、发送、写回）。卡片按发送请求的保守上界（卡片 JSON 作为字符串再转义一次，`<`、`>`、`&` 按 lark-cli 的 `\u003c` 写法算 6 字节，加上目标、类型、幂等键等字段）不超过 28 KB：超了先紧凑排版，再只列前面几件（等你定、超时的排在前面）并写明还有几件，标题里的件数、等你定、超时数始终按全部任务算。单个任务文件坏了、状态不认识或含无法编码的字符，只跳过它并在卡上写「N 件读取失败」，不会误显示「现在没有在办的事」。改卡失败先看飞书返回的主错误码：撤回（230011）、删除（230110）、超期（230031）才补发（没有错误码时，只有明确说是这条消息被删或不存在的文字才算，`chat not found`、`404 Not Found` 之类保留原卡）；限流（429、230020）、5xx、卡片过大（230025）、连接超时等都保留原卡不补发；卡龄不作判断依据。
- 自动更新：`feishu-push` 真正写了任务状态文件时（`--pending` 这类查询不算），退出时检查 `board.json`：只读不超过 64 KB 的普通文件，`open` 必须是布尔 `true`，才用 `posix_spawn` 在后台起 `progress-board sync --background`（输出丢弃，任何异常都吞掉，不影响 feishu-push 的输出和退出码；`--dry-run`、`--demo`、`PARTNER_FAKE` 时不触发）。同一时间只有一个后台执行者，后来的只留「有更新」标记，执行者做完会再看一遍标记；临时故障（限流、5xx、超时）隔 20、60、180 秒重试，最后一次更新不会卡在没人处理的标记上；其它失败或重试用完后留下标记，等下一次保存。旧卡没缩成功时 sync 退出 1（主卡改成功也一样）。后台在锁内复核 `open`、聊天和消息 id，只改卡，从不首发也不补发（卡被撤回或删除时记 `needs_resend`，之后后台不再碰这张卡，等人手动 `sync`），也从不改 `open`。
- 「谁在做、用什么模型」：只来自任务状态里的 `crew` 字段，由助手用 `feishu-push --task <key> --crew '开发：… · 审查：…'` 写入（随卡保存，`--crew ''` 清掉；和 `--progress --task <key>` 一起用时更新后重发，不带 `--task` 会报错）。保存和读取都先去掉内部编号：`ctx_`、`task_`、`dispatch_`、`msg_` 加 8–32 位带数字的十六进制，这种形状明确的编号紧贴在名字上也去掉（`Codexctx_…`、`Codex_task_…`、`5.2msg_…`，连同两边各一个连字符或下划线，大写前缀也算）；别的形状只在独立成词、且后缀含数字或是纯十六进制时才算编号（`task_abc`、`task_xhZhang_824623`、`task_deadbeefcafe`），所以 `multitask_runner_v2`、`LongCtx_128k`、`Code-ctx_face`、`context`、`dispatcher` 都完整保留；`orca_session_id:…` 整段去掉；`br-`/`jo-`/`or-`/`ch-` 只认独立的 8 位十六进制形式，`or-review` 保留。再折叠空白、截到 40 字（不切半个表情）。卡上一律用灰色小号 `plain_text` 显示，星号、反引号、标签、链接都原样显示，不会改卡片样式。位置：进度卡在当前步骤那行下面、预计时间之前；决策卡和结果卡在卡底单独一行；总卡每件事下一行。没有这个字段的老状态文件卡片不变。派工登记（`partner branch … list`）、`partner doing show`、Orca 会话里都没有指向飞书任务 key 的字段，所以不自动匹配，也不猜。共用函数是 `bin/feishu-push` 里的 `crew_text()` / `crew_line()` / `crew_div()`，`bin/progress-board` 直接引用。
- 回归：`/usr/bin/python3 tests/automation/test_progress.py`（卡片上的人员行）。
- 回归：`/usr/bin/python3 tests/automation/test_progress_board.py`（发送打桩，不调飞书）。

## 设备和现场接力

两台机器都装好 age、age-keygen、Git 和 OpenSSH。选一个已获准存放这些世界的专用同步目录。
公司资料不能用个人网盘。首次配对要核对目录来源，两边可以用不同的本地路径。
只同步这个目录里的公钥、申请、签名清单、在线时间和按世界加密的现场。
私钥留在本机 `~/.config/partner/age/device.key`，权限 600，测试可用 `PARTNER_AGE_KEY` 指定路径。

```sh
# 首台设备负责管理，先在本机核对自己的申请
export PARTNER_VIA=/path/to/exchange
bin/partner device join desk --worlds study life
bin/partner device approve desk --code "$CODE"

# 等管理公钥同步后，在第二台设备上使用同一目录
export PARTNER_VIA=/path/to/exchange
bin/partner device join mobile --worlds study

# 在管理设备上输入第二台屏幕显示的核对码
bin/partner device approve mobile --code "$CODE"
bin/partner device list
```

管理设备只能批准自己的世界范围内的申请。清单由它签名，成员会拒绝回退。
普通成员不会自动获得全量机密包。设备遗失时，在管理设备执行
`bin/partner device revoke mobile`，再按清单撤销登录、轮换凭据。
该命令先撤掉授权，重新加密现场，若旧机密包列有该公钥也会移除并重加密。
旧包默认在 `~/partner/secrets`，测试可用 `PARTNER_SECRETS` 指定。
失败时修复文件再重复吊销。旧副本无法远程收回。让其他设备同步到新清单后再写入。

```sh
bin/partner scene save --world study --title 整理草稿 --cwd . \
  --goal 成稿 --fact 有笔记 --open 章节顺序 --files notes.md \
  --running 校对 --external 已交初稿 --next 复核
bin/partner scene list
bin/partner scene open "$ID" --cwd .
bin/partner scene save --id "$ID" --world study --next 定稿
bin/partner scene done "$ID"
```

加入后会记住同步目录，打开即接手，上一台下次同步后只读。
现场包含版本和文件清单，代码仍通过 Git 获取。未加入时可仅在本机使用。
断网时加 `--offline`，恢复后运行 `bin/partner scene push --world study --via "$PARTNER_VIA"`。
只拉取用 `pull`。冲突时两份都保留，先打开对比，再用
`bin/partner scene open "$ID" --choose "$VERSION"` 选一份。

## 启动前核对协调登记

飞书多维表格预建一行，只有文本列 `holder` 和数字列 `number`、`at`，初值为空、0、0。
配置 `PARTNER_BASE_TOKEN`、`PARTNER_BASE_TABLE`、`PARTNER_BASE_RECORD`，用已授权的 lark-cli 用户身份。
离线测试用 `PARTNER_LEASE_FILE` 指向已存在的同结构 JSON 文件。
未配对时用 `PARTNER_DEVICE` 指定唯一设备名，默认本机名。

- 每次启动首次发送前运行 `bin/partner lease may-send`，只有退出码 0 可以发送。
  登记不可达时保留原角色。用 `bin/partner lease show --json` 查看登记。
- 确认原机停发且待发副本已恢复，再执行 `bin/partner lease take --confirmed-by neal`。
  一次只确认一台。交还用 `bin/partner lease give-back`，再由原机确认接管。
- 接管方读取各获准世界中尚无结果的发送回执，动作名为 `card/send/feishu/message/push`。
  发送系统负责同步待发副本和原文。将 `PARTNER_OUTBOX` 指向它的可执行程序。
  `verify WORLD KEY` 输出 `found`、`missing` 或 `unknown`。
  仅确认缺失才调用 `send WORLD KEY`，须沿用原幂等键并在成功时输出 `done`。
  没有程序或无法核验就请你确认。用接管命令的 `--json` 查看逐条结果。

## 从备份隔离演练

```sh
bin/rebuild-drill --sample
bin/rebuild-drill --repo /path/to/local/restic --password-file /path/to/password
```

只用可信的本地 restic 快照。密码文件也可以由 `RESTIC_PASSWORD_FILE` 指定。
脚本先检查 Docker 和本地镜像，不拉镜像，不联网。可提前构建 Ubuntu 镜像。

```sh
docker build -t partner-rebuild:ubuntu - <<'EOF'
FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y python3 python3-pil tzdata git openssh-client restic age
EOF
```

容器以调用者的 UID 运行，需在镜像内有对应用户。仅只读挂载仓库和密码文件。
Docker 或镜像不可用时使用 bubblewrap，临时家目录，网络隔离。
两种隔离方式都不可用则退出 1。

每日备份和离线备份都使用 `partner-backup`。它在 `~/.cache/partner-backup/db/` 下生成 `rebuild.json`、`tools/` 和 `worlds/`。各世界的记录数来自 SQLite 在线备份。换机请优先还原 `worlds/` 下的三份一致副本到 `~/.local/state/partner/`，不要带上旧库的 WAL 和 SHM 文件。

演练核对助手目录、身份、规则、世界记录条数和工作记录库，运行快照中的 `bin/card-render --check` 和 `bin/selfcheck`。缺失、损坏或条数不符都会报错。平时 `bin/selfcheck` 没过，完整输出在 `~/.local/state/partner/selfcheck/`（只留最近 20 份）；`partner version publish` 因此拒绝时，理由里会写没过的是哪一项和文件路径。演练在隔离环境里跑，那里的文件随环境一起删除。保留对含 `partner/rebuild.json` 的旧样本的兼容。

## Claude 额度读数从哪来，能刷新到什么程度

`model-policy` 判断额度看两样：`~/.config/orca/orca-usage-readings.json` 和助手 Claude 聊天记录里的拒绝。Orca 手里的最近一次读取只用来确认「文件里那条旧读数现在还是这个值」，不单独当作恢复的依据。换机或升级 Orca 后按下面核对，对不上就先别指望提前切回。

- 读数由 Orca 写。Orca 用登录凭据对 `https://api.anthropic.com/api/oauth/usage` 发 GET 读取 Claude 用量，不调用模型、不耗 token。
- 数值变了（差 1 个百分点以上，或重置时间变了）才记一条，时间是读取的时刻；写进文件最多晚 5 分钟。所以「最后一条读数很旧」可能只是数值没变，文件里最新的一条也可能比刚发生的拒绝更早。
- Orca 不保证一直在读（和界面上是否显示用量有关；2026-12-23 实测助手全在 AGY 时约 5 到 10 分钟读一次）。锁定期间，Orca 最近一次读取超过 30 分钟时，`model-policy` 请 Orca 重读一次，最多每 30 分钟一次：`bin/orca-rpc accounts.list '{"refreshProvider":"claude"}'`。只想看 Orca 手里的最近一次读取，用 `'{"refreshUsage":false}'`，看返回里的 `rateLimits.claude`（`updatedAt` 是毫秒）。
- 这个刷新接口不在 Orca 的公开命令里，是 2026-12-23 从 Orca 12-22 的安装包里读出来并在本机试过的（1.3 秒返回，读数不变）。Orca 升级后可能改名或消失：那时刷新静默失败，`model-policy` 照常只靠读数文件工作，提前切回会慢到下一次 Orca 自己读数。
- 没有零 token 的刷新可用时，不要用真实对话去探测额度。`accounts.useClaudeResetGrant` 会消耗一次重置机会，自动化不许调用。
- 核对：`bin/model-policy status` 会列出当前的锁（`lock claude: since …, until …`）和下一次 `apply` 打算怎么切；`bin/model-policy apply --dry-run` 只打印不动手。

## 模型换代记录

- 2026-12-25：Opus 档从 Opus 5.5 换成 Opus 5.6（`claude-opus-5-6`，effort 仍是 high；Neal 当天选「都换」）。改在 `bin/model-policy` 的 `OPUS` 常量和 `config/agent-roles.yaml` v7，Fable 5.2 仍排第一，门槛不变。还在 5.5 上的 bot 仍算 Opus 档（`OPUS_IDS`），下次换档才换到 5.6；正在跑的 worker 不打断。重建后在 Opus 档 `bin/model-policy pick` 应输出 `claude-opus-5-6 high`。Codex 不走本策略，默认模型在 `~/.codex/config.toml`（当天核对为 gpt-6.3-astra · xhigh），换机时核对。

## worker 撞额度自动换模型（2026-12-25）

起因：当天 12:20 两个开发 worker 撞到 Fable 上限。一个因为派工对话写了进度备注就被当成已恢复，另一个复用终端，根本没被发现。

- `quota-recovery.timer`（每分钟）停掉以额度拒绝结尾的 worker，选好模型，让派工的对话用 `worker-start --retry-of` 重派。为什么要对话来做：Orca 只认对话自己的身份，服务带 `--from orca_session_id:<bot 对话>` 会被拒（`session_caller_chat_not_declarable`），不带 `--from` 也被拒（`no_active_sender_terminal`）。不要去仿造对话的身份。所以服务把写全的命令发给那个对话（`agentSession.send`），由它运行，服务再绑定登记、告诉新 worker 接手。只有派工的本身是 worker 时，服务才能带 `--from` 直接重派。
- Orca 升级后重新核对三件事：发给对话的消息还能叫醒它；bot 对话派出的 worker 能接上（下面的演练）；`send --to dispatch:<已结束的派工>` 重开时用的是对话里设的模型（`model-policy` 靠它让已结束的 worker 不用锁着的模型重开）。如果以后 Orca 允许服务直接启动，程序会自动走直接启动，不用改。
- 状态文件：`~/.local/state/quota-recovery/state.json`（每一路的经过）、同目录 `early/`（`model-policy` 排队要提前换的）、`~/.orca/model-policy-workers.json`（worker 和 bot 对话撞到的额度）、`~/.orca/model-policy-outage.json`（全部没额度时才有，防止重复发卡）。换机时带第一个即可。
- 演练要用 **bot 对话** 派的 worker，用开发自己的对话派不算数（12-25 上线前就是这样漏掉的）：在 Assistant 开一个一次性对话，让它用 `worker-start` 派一个标题以「演练」开头的一次性 worker，再跑 `bin/quota-recovery drill --dispatch <派工> --kind claude`，每跑一次相当于定时器的一轮，`--kind` 还可以是 fable、antigravity、codex。2026-12-25 实测：叫醒对话 3 秒，新派工 12 秒，第一次工具调用 15 秒；加 `--fail` 走失败路径，飞书卡默认只打印，`--send` 才真发。演练的状态写在 `…/quota-recovery/drill/`，不影响真实额度锁，也拒绝碰标题不带「演练」的任务。
- 复用对话时改模型用 Orca 内部接口 `agentSession.setOption`（`bin/orca-answer` 的 `set_option`），下一轮生效。Orca 升级后若失效，`worker-start` 会改为开新 worker。
- `task-relay` 接力失败时，输出留在 `~/.local/state/task-relay/<名字>-last.err`。

## 中断接手和八个助手的共同规则

在新环境用 `bin/quota-recovery scan` 只读核对原话题、工作区和派工关系。先确认原助手的运行时支持带目标模型的消息，备份 SOUL，执行 `bin/partner-rules apply --dry-run` 核对差异。按批准的版本发布共同规则并检查 `bin/partner-rules check`。

定时服务包括 `model-policy.timer`、`quota-recovery.timer`、`partner-tick.timer` 和 `task-relay.timer`，同时安装各自对应的 service。新环境保持只读，直到确认旧协调端停止并核对未决回执。恢复时一并带回 `~/.local/state/quota-recovery/state.json`。用 `bin/quota-recovery brief` 查看巡检是否按时运行。

### 单模型复核

2026-12-23 起默认不要求另一家模型审查：执行方自测、跑全量测试后 `review --by 执行方` 登记自查结论，再交本人拍板。本节只适用于本人明确要求异模型（`clarify --require-cross`）的工单，以及此前已走过同模型复核的旧工单。高风险本身不再触发异模型审查，但开工前必须请示本人要不要两家审查并记下原话。

只迁移世界库和原回执。工单仍由原协调者按 [V14](V14.md) 核实本人原话、范围、最新要求、隐私和每一路派工。所有命令都只登记或核验证据，只有定时跟进会唤醒原协调对话。不得凭 CLI 身份参数推定本人授权。本人审批、发布、合并和发送限制保持原样。

#### 先用授权演练核实证据来源

以下是代码要求的证据格式。**异模型正式审查（`review`）这一路已按本机 Orca 的真实记录对齐，见下面「真实 Orca 记录的读法」；同模型复测对照、试用和工具回执（retest、compare、trial 各项）仍仅通过合成样本验证，尚未确认本地 Orca 提供这些字段或操作。** 重建时用脱敏演练核实字段来源、单位、实际执行者与调度回执。未能映射真实来源时保持例外关闭，不手工补数据库、不用助手自述或启动配置填空。已授权的开发、测试、修复继续，正式分工保留。

- 只读核对 orchestration 库的 dispatch_contexts、worker_dispatches、tasks、runs，task_id 可在前两表之一。通过派工和任务唯一确定执行会话及原协调对话，后者须对应本领域助手的本地目录。执行记录取本地 session 的 lastTurn 与 journal_items 中唯一匹配的完成轮次，毫秒时间。轮次 `body.execution` 要有实际 provider、model、profileId，工作任务还要有派工 dispatchId 及规范 workspaceId。入口和运行记录不能冲突，路径别名不当作独立工作区。
- 真实 Orca 记录的读法（2026-12-31 按三家真实会话核对，轮次里没有 `body.execution` 时走这一路，规则与合成样本相同）。实际型号：Claude 取该轮 `contextUsage.used`（kind 为 report）的 model，不取启动时请求的 `options.model`；Codex 取本次派工 `worker_dispatches.start_options.runtime`（source 为 admitted）的 model；Antigravity 取 `providerHandleChain` 中与该轮 `launch_account_json.fence` 同一租约的 acp 句柄 `resumeCursor.model`，且 auth 为 agy-login。默认额度池：会话 `accountHome` 为该家默认目录（`CLAUDE_CONFIG_DIR ~/.claude`、`CODEX_HOME ~/.codex`、`GEMINI_HOME ~/.gemini`），会话和该轮的启动账号均为系统默认（Claude、Codex 的 route 为 system；Antigravity 为本机登录 auth:oauth-personal）。工作区：`location.workspaceId` 等于该派工 `worker_dispatches.worktree_id`，形如 `仓库号::绝对路径`，路径须规范且不经符号链接；同一目录挂在别的仓库号下、互相嵌套都不算独立，`folder:` 形式无法核对路径，拒绝。派工：轮次经 `userItemId`（Claude 再经 `journal_item_aliases`）指向开局消息，消息上 Orca 写的 `from.orchestration` 给出派工号，且该派工在 orchestration 库里属于这个会话。任务原文：只有 Orca 标为本派工 task 的消息才去掉派工前言，前言须写明本协调对话、任务号、会话号，`=== TASK ===` 之后须与 `tasks.spec` 逐字节相同；去掉前言后的全文与 formal_packet 逐字节比较，前后多一个字都不算。formal_packet 自带固定审查说明：一行写死的说明（`review.py` 的 `FORMAL_BRIEF`，不含任何工单内容）、一个换行、本版的一行 JSON（order_id、input_rev、artifact、digest、requirement、acceptance）；只发那行 JSON 的旧包、说明改动一个字、说明与 JSON 之间换成别的分隔，都不等于 formal_packet，一律拒绝，不兼容旧格式。结论：正式审查方回复的最后一行单独是含 artifact、reason、verdict 的 JSON 即可，前面可以有说明文字；同一轮出现第二份结论则拒绝。任何一项读不到都拒绝，不用请求值、助手自述或默认值代替。
- 本实现限本机默认额度池。Claude 取 model-policy 默认总周用量，必须有有效过期时间、近期读数及策略记录。只有实际已用 100% 才能排除，95% 或预测用尽都不行。Gemini 要求新鲜 `agy usage` 成功返回五小时和周两窗，其中至少一窗为零，并有同池最新结构化限额失败。限额事件须归属同一可见完成轮次的 session、epoch、turn，不能只按毫秒时间匹配。Codex 不读余额，仅用同池最近成功或结构化 usageLimitReached。近期记录取原协调者或同域绑定分支，窗口 600 秒，其他池、超时、过期、缺失等均不能作耗尽凭据。
- 工具证据要求同 session、epoch、turn 的 tool-call、tool-result，按 observedAt 排序。调用 body 含 name、arguments、callId。成功结果带同 callId、非空 executionId、零 exitCode、outcome、原始 output。复测用 retest，参数为 artifact 和 counterexample，结果为 observed。其余操作均需带本版 scope（order_id、input_rev、artifact、digest），另加下表的参数。执行编号不得在同世界复用。实际工具结果必须与该轮独立一行 JSON 中的 observation 一致。表中名称描述核验协议，不是可以凭空调用的平台工具。

|操作|额外参数|结果|登记命令|
|---|---|---|---|
|rollback-drill|decision、rollback|restored|trial 的 --rollback-proof 填演练任务号|
|trial-run|decision、op_id、epoch|exercised|trial-run --task 实际试用任务|
|trial-stop|decision、op_id、epoch、run_id、run_epoch、run_turn、impact、rollback|restored|trial-stop --impact 影响核实结果 --task 停试回退任务|
|trial-unused|decision、op_id、epoch、impact|not_started|trial-unused --impact 影响核实结果 --task 未启动核实任务|
|acceptance|line|passed|evidence --line 序号 --source 实测结果 --task 验收任务|

#### 工单与复核顺序

以下命令省略前缀 `bin/partner work` 和每单参数 `工单号 --world 所属世界`。每个动作按 `--help` 传参，变更时带上最新 `--rev`。每一路由原助手在同世界登记与绑定 branch，输出行按原文放入 progress 或 done 的 --note。

1. 本人确认时用 `clarify --confirmed-by neal --quote '本人原话' --risk low|medium|high`，明确要求异模型时追加 `--require-cross`。此时 `start` 须用 --reviewer 指定另一厂商作正式审查方；其余工单只填 --executor，由执行方自查。高风险必须先请示本人要不要两家审查，说要加 `--require-cross`、说不要加 `--no-cross`，都带 `--cross-quote '本人原话'`；缺答复或原话时 clarify 和 start 都拒绝。2026-12-23 前已确认未开工的高风险旧单在 start 时补记同样参数，已开工的不追溯。风险未知不能先试。交接时 --commit 用产物提交号或摘要（7 至 64 位小写十六进制），作者完成轮次输出与 branch done 一致且含该摘要。提交审查前后分别 handoff。
2. 要求异模型的工单，多模型可用直接正式审查。只剩作者模型可用，`blind --owner 负责人 --author-task 作者任务` 核实授权范围内的记录。执行 `show --json`，只传 packet 字符串给同模型全新会话及独立工作区。输入只含固定指令、需求、验收标准和产物，核实内容与工作区没有作者结论。没有可信封装边界时拒绝任何额外前后缀。`blind` 拒绝没有 `--require-cross` 的新工单。
3. 复核人首轮先单独输出反例原文，执行复测，再单独输出含 counterexample、retest 的 JSON。保存 branch progress 后执行 `retest --task 复核任务`。随后才传入作者结论原文，后一轮单独输出 comparison、verdict，登记 branch done 和 `compare --task 复核任务`。以输出事件时间核实先后，失败返工，超限等本人。旧路须有 stopped 停止证据，或已确认 done 的对照输入顺序无效，才可另开新会话和新工作区复测。已有有效结论必须先处置，不能跳过 compare 换人。
4. 同模型复核通过保留 review 和待补审记录。以下试用只适用于 2026-12-23 前已有同模型复核、未要求异模型的旧工单，新工单不再登记；要求异模型的工单一律不能试用。仅在本人已授权的低风险、可立即回退的内部试用，按原决定用 `decide record --kind internal_trial --what '工单号@输入版号 产物摘要'` 登记，选项为「允许低风险、可立即回退的内部试用」。`decide choose --by neal` 只记已核实的本人选择。本人选择后在独立工作区对这一决定演练回退。执行 `trial --decision 决定号 --quote '授权原话' --rollback '立即回退步骤' --rollback-proof 演练任务号` 再核额度，trial_state 为 eligible。决定随资格登记一次性消费，撤回、暂停、失效、核实未启动和结束后均不可重用。新决定须在上轮处置完后重新演练。实际执行后另记 trial-run 才为 running。不得把资格当试用、把试用当验收。
5. 本人撤回用 `revoke-trial --confirmed-by neal --quote '原话'`。替换原决定、暂停、取消、父事项停止、返工、正式失败或决定 outcome 为 bad 时，原负责人立即停试，核对影响、按原授权回退，已启动用 trial-stop 登记实际结果，未启动用 trial-unused 核实。bad 表示不良结果，需要暂停核查，不推定本人撤权。工单读取、修改和定时跟进复核外部状态。stop_required 不自动恢复，取消后仍能登记处置。last_same 仅为历史。正常试用也要核实结束后再关闭。
6. `partner-tick` 每五分钟在可写端运行 `work follow-up`。follow_up 只列投递回执。仅明确拒绝后可重试或切换渠道，未知时保留阻塞。原协调者先核实最新要求、执行权和回执，不盲目重派。启动后 `track --task 补审任务` 绑定受理，tracking 区分 delivered、accepted、progress、awaiting_review、completed、blocked。进展用含 artifact 和 finding 的实际输出与 branch progress。受理无进展、租约变化、失败回执或未登记结论都要核实。连续 600 秒没有任务、协调轮次失败、已接手任务超时或执行异常时，限一次独立的核查提醒。已受理不重发原请求。此后仍逐轮核对和提示阻塞。接收端必须重读并核对版本，最后本地检查与远程收件无法原子提交。
7. 正式审查用 show 的 formal_packet 作为任务输入，实际输出含 artifact、reason、verdict 的 JSON，登记 branch done。`show --json` 给出的 formal_packet 是可以原样当任务发的整个字符串，已经自带固定审查说明（异模型正式审查、先读 AGENTS.md、独立只读、对照 requirement 和 acceptance 审 artifact 指向的提交、最后一行单独输出 artifact、reason、verdict 的 JSON、不向协调者提问），协调者不用也不能再补说明；从 JSON 输出里取出后按原字节发送，不重排、不转义、不加结尾换行。审查方因环境原因根本无法审查（工作区仓库里找不到 artifact 这个提交，或仓库无法读取）时，按说明不输出结论 JSON，最后一行单独写「无法审查：」加原因：这不是结论，登记不了，也不触发否决；该会话此后给出的任何结论都不认。修好环境后换全新会话和工作区重派，不在原会话追问。经 Orca 派工时：每个版本、每一家都新开会话和独立工作区，任务内容只放 formal_packet 这一个字符串，不加审查说明、不在旧会话里追加下一轮；等审查方该轮结束后再登记 branch done（收到 worker_done 时该轮往往还没结束），note 用它最后一行的 JSON 原文；登记 `review` 之前不再给作者和审查方的会话发消息，也不删它们的工作区，否则最后一轮不再是结论那一轮，只能换新会话重审。执行 `review --by 指定审查方 --task 审查任务 --reason '原文理由' --verdict pass|fail`。要求异模型且高风险的，通过另需 --second-task，两个家族、两个会话和两个隔离工作区。明确异模型、已走过同模型的工单即使当前无 same 也要实际任务，此时另传 --owner、--author-task。其他工单由执行方或原指定审查方 `review --by` 登记自查结论，不带任务参数。本人拍板后 deliver，按项 evidence，再 verify、close。严格审查工单逐项核实执行回执。
8. 审查、交付、验收均核同一工单、输入版本、摘要和需求范围。换产物按本人要求 `rework --confirmed-by neal --quote '原话'` 后重新交接提审。supersede 使旧审查和交付失效。缺少绑定信息的旧通过记录不能自动放行新版，重新审查。重建先跑 `python3 tests/automation/test_partner_single_review.py` 和按真实 Orca 记录结构写的 `python3 tests/automation/test_partner_review_orca.py`，再检查 `bin/partner-tick list` 的 cross-review 注册项，不运行真实定时任务试探。仅按批准范围逐个预览和检查 Neal 的六个助手，不改其他所有者。

#### 试用、否决与投递恢复

- 从 `show --json` 读取 trial_state 的 decision、op_id 和 epoch。epoch 是该工单取得资格时的修订号，另存的 run.epoch 和 run.turn_id 属于实际执行会话。停试参数 run_id、run_epoch、run_turn 分别取 run.execution.execution_id、run.epoch、run.turn_id。停试调用须晚于运行完成和最近一次停试要求。中断后已运行却未登记，可在 trial-stop 加 `--run-task 实际运行任务` 同时核实两份回执，直接记 stopped。trial-unused 只记 not_started，要求真实的未运行核实结果，发现同操作号运行调用时拒绝。缺原轮次的旧记录由原负责人核实，不自动结清。
- 从已绑定会话的 `journal_items` 核对本版可见的已完成轮次。同模型对照须在独立复测登记后收到作者结论原文，正式审查须由本版 formal_packet 开局。即使未登记 branch done、已停止分支或出现后续轮次，发现有效 fail 仍先冻结本版并要求停试。已形成有效结论的分支不得换人跳过。正式 pass 待登记期间也不能取得或启动试用。日志只用于拦截，仍须按原流程登记正式结论。
- 正式登记或 supersede 换版清掉旧版 pending_formal。已有否决继续保留，原负责人核对否决和处置，按本人原话 `rework --confirmed-by neal --quote '原话'`，交接新摘要、提审并重新独立复核。登记失败已自动转返工时同样需记录处置。否决原摘要不得重复提审。证据不可读时先核实，不能靠换人、调换登记顺序或跨版本继续。
- 对本单的 same.op、alternate_op 或 reminder 执行 `wake-status --op 操作号 --json`，仅核对本地投递状态、尝试次数和平台回执。原协调者核对同号、原派工、租约和实际执行，禁止盲重派。先持久化 intent 和 attempt，再请求。无回执、pending、无效响应、断连、冲突或状态未知均保持锁定，所有渠道暂停。accepted 只证明受理。仅明确拒绝才释放。回执缺少 attempt 标识时，重试后的未知状态不能用旧拒绝解除。须先核实平台状态枚举、拒绝终态和幂等语义，无法核实时保持阻塞，不手改状态或靠超时放行。
