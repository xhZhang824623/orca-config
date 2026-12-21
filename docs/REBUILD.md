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
| Orca 自身设置（飞书入口、连接器） | Orca 应用设置 | 待补：确认 Orca 把飞书 bot 入口配置存在哪个文件 |

## 1. 基础软件

1. 系统包：`git`、`python3`（含 `python-docx`、`pymupdf`）、`libreoffice`（docx → pdf 渲染用）。
2. Node：用 nvm 装 v20.20.1，之后全局装：
   - `lark-cli`（飞书 CLI）
   - `lark-channel-bridge`（飞书 ↔ claude / codex / agy 的聊天桥）
   - `codex`
3. Claude Code（`claude`，本机 alias 为 `claude --effort max`）。
4. Orca 桌面端（`orca.desktop` 在仓库 `systemd/`，放到 `~/.local/share/applications/`，并设开机自启）。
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
| `orca-assistant` | `cli_ab950193c7fa1bf7` | Assistant 的飞书入口 / `feishu-push --as assistant` |
| `orca-ds` | `cli_ab957d04b0b81c16` | DigitalSurgery 的飞书入口 / `feishu-push --as ds` |
| `orca-tele` | `cli_abaa677b30391c2f` | TeleSurgery / `feishu-push --as tele` |
| `orca-cuhk` | `cli_abaa043eb6b91c0d` | CUHK-Assistant（康诺租户）/ `feishu-push --as cuhk` |
| `orca-medair` | `cli_abaa08e62ff95c1a` | MedAir-Assistant / `feishu-push --as medair` |
| `orca-mail` | `cli_aba8ddf7f5781bcb` | Mail-Assistant / `feishu-push --as mail` |
| `orca-juan` | `cli_aba825e87ff85cdc` | Juan-Assistant（Juan 自己的飞书）/ `--as juan`；她的卡片不进 Neal 的早报 |
| `medair` | `cli_abaa0bfc04391bce` | CUHK-Assistant 的 MedAir 租户应用：Neal 在 MedAir 飞书的用户身份（`--profile medair --as user`），也是 `feishu-push --as cuhk-medair` 的 bot 身份 |

新机上：拷旧 `config.json`，或每个 app 重新 `lark-cli config` + `lark-cli auth login`（用户授权 7 天刷新一次）。
bot 用的 8 个 profile 不用手抄密钥：Orca 链接好各 bot 的飞书应用后，跑 `bin/lark-bot-profiles`，它从 Orca 加密保存的 `~/.orca/lark/apps.enc` 里取密钥（只在内存里解密，直接喂给 `lark-cli profile add --app-secret-stdin`），缺哪个补哪个。`--dry-run` 只看缺哪些。
核对：`lark-cli auth status` 两个身份都是 ready。

## 4. 重建 bot

1. 在 Orca 里按原名新建 bot：`assistant`、`digitalsurgery`、`telesurgery`、`cuhk-assistant`、`medair-assistant`、`mail-assistant`、`juan-assistant`（以后新增的也加到这里）。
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
| `model-policy.timer` | 每 10 分钟按 Fable 额度把所有 Claude bot 切到 Fable 5.2 或 Opus 5.5（high） |
| `feishu-push-reap.timer` | 每 10 分钟：发出免打扰时段压着的卡、叫醒到点的默认决策、把超时的实时进度卡标红；再跑 `needs-you-relay`，把没上飞书的 Orca「Needs you」问题转到飞书 |
| `feishu-trigger-morning-brief.timer` | 每天早报 |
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
- 邮箱助手（Mail-Assistant，建好后补）：163 授权码；CUHK / CSE 邮箱的登录方式

## 7. 验证

- [ ] `orca bot list` 能看到所有 bot
- [ ] 在飞书里给 Assistant 发「你是谁」，有回复
- [ ] `bin/feishu-push --as assistant --to dm --text '重建测试'` 能收到
- [ ] `systemctl --user list-timers` 里上面 5 个 timer 都在
- [ ] `bin/slot-lease status` 正常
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

演练核对助手目录、身份、规则、世界记录条数和工作记录库，运行快照中的 `bin/card-render --check` 和 `bin/selfcheck`。缺失、损坏或条数不符都会报错。保留对含 `partner/rebuild.json` 的旧样本的兼容。

## 中断接手和七个助手的共同规则

在新环境用 `bin/quota-recovery scan` 只读核对原话题、工作区和派工关系。先确认原助手的运行时支持带目标模型的消息，备份 SOUL，执行 `bin/partner-rules apply --dry-run` 核对差异。按批准的版本发布共同规则并检查 `bin/partner-rules check`。

定时服务包括 `model-policy.timer`、`quota-recovery.timer`、`partner-tick.timer` 和 `task-relay.timer`，同时安装各自对应的 service。新环境保持只读，直到确认旧协调端停止并核对未决回执。恢复时一并带回 `~/.local/state/quota-recovery/state.json`。用 `bin/quota-recovery brief` 查看巡检是否按时运行。
