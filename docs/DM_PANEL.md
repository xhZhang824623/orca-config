# 本人双私聊任务面板试用

仅总助理与本人、邮件助手与本人两处私聊。默认关闭。每批 1 至 5 题，总览显示全部题，邮件助手只见自己接手的任务，沿用原题号。简答直接用原有短回复。`sync` 仅向调用者自己的私聊投递，双方需分别操作。工具不派工、不唤醒助手、不改日历、不收发正式邮件，也不会监听新消息。

## 隔离检出内离线复核

在仓库根用 zsh、Python 3.12 和 jq 执行。沙盒只用合成输入，模拟消息写入临时目录。`capture` 在这里用合成时间和目标代替原消息，真实模式拒绝这两个自填字段。

```sh
set -eu
set -o pipefail
/usr/bin/python3 -B tests/automation/test_dm_panel.py
trial_dir=$(mktemp -d)
panel_trial_assistant() { bin/dm-panel --sandbox "$trial_dir" --as assistant "$@"; }
panel_trial_mail() { bin/dm-panel --sandbox "$trial_dir" --as mail "$@"; }
scope=$(panel_trial_assistant enable | jq -er .scope)
panel_trial_mail enable
first=$(jq -n --arg scope "$scope" --argjson at_ms "$(date +%s%3N)" '{$scope,id:"om_synthetic_new",$at_ms,target:"new"}' | panel_trial_assistant capture | jq -er .source)
batch=$(jq -n --arg source "$first" '{$source,event:"demo1",items:[{title:"会议回信",question:"拟一封确认下午 14:00 会议的简短回信"},{title:"日程整理",question:"列出今晚要做的事"}]}' | panel_trial_assistant start | jq -er .batch)
panel_trial_assistant sync "$batch"
ticket=$(printf '%s\n' '{"event":"handoff1","q":1,"v":1}' | panel_trial_assistant assign "$batch" | jq -er .ticket)
panel_trial_assistant sync "$batch"
jq -n --arg ticket "$ticket" '{event:"receipt1",q:1,v:1,$ticket}' | panel_trial_mail accept "$batch"
panel_trial_mail sync "$batch"
panel_trial_assistant sync "$batch"
jq -n --arg ticket "$ticket" '{event:"step1",q:1,v:1,$ticket,seq:1,eta:8,text:"正核对会议时间"}' | panel_trial_mail progress "$batch"
panel_trial_mail sync "$batch"
panel_trial_assistant sync "$batch"
change=$(jq -n --arg scope "$scope" --arg target "$batch/1/1" --argjson at_ms "$(date +%s%3N)" '{$scope,id:"om_synthetic_change",$at_ms,$target}' | panel_trial_mail capture | jq -er .source)
ticket=$(jq -n --arg source "$change" '{$source,event:"relay1",q:1,v:1,title:"会议回信",question:"改到 15:30，重拟回信"}' | panel_trial_assistant follow "$batch" | jq -er .ticket)
jq -n --arg ticket "$ticket" '{event:"receipt2",q:1,v:2,$ticket}' | panel_trial_mail accept "$batch"
jq -n --arg ticket "$ticket" '{event:"draft2",q:1,v:2,$ticket,text:"拟回复同意 15:30 开会，待你确认"}' | panel_trial_mail answer "$batch"
panel_trial_mail sync "$batch"
printf '%s\n' '{"event":"plan1","q":2,"v":1,"text":"今晚先备课，再整理笔记"}' | panel_trial_assistant answer "$batch"
panel_trial_assistant sync "$batch"
panel_trial_assistant status "$batch" | jq .
panel_trial_mail preview "$batch" | jq .
jq -c '{role,op,message_id}' "$trial_dir/dm-panel-sandbox/outbox.jsonl"
panel_trial_assistant disable
panel_trial_assistant pending
```

预期总助理一次首发、四次更新，邮件助手一次首发、两次更新，两条消息各自编号固定。每题一组标题、状态、负责人、时间与答复。已用时间从本版开始算到最近更新，预计还需由最近一次进度提供。展开折叠区可看本版问题和最近六次动作。没有模拟点击按钮。整卡更新后的展开状态要由真实客户端验证。

## 审查和授权后，两位助手手动操作

### 第二轮真实接口和会话入口

真实 `messages.get` 的单条回包可能没有 `chat_type` 和 `app_id`。live 校验会用同一 `chat_id` 读取 `chats.get`，要求 `chat_mode=p2p`、`external=false` 且 `owner_id` 是本人 `open_id`，并用 `lark-cli profile list` 核对当前助手的应用身份。总助理应用必须是 `cli_ab950193c7fa1bf7`，邮件助手应用必须是 `cli_aba8ddf7f5781bcb`。群聊、外部会话、他人发送、删除或编辑过的消息、profile 不匹配均会停止。

live 命令可在当前飞书私聊话题会话中运行，不要求 `ORCA_AGENT_SESSION_ID` 指向 Home。执行方仍须属于对应 Orca bot，聊天、本人 `open_id` 和应用 profile 必须完全匹配。以下两个命令只在总助理审查通过后由总助理执行，邮件助手命令由邮件助手在自己的当前话题执行。它们会读取已捕获的本人消息，但不会在本说明或日志中保存消息正文。

```sh
panel_bin='/隔离检出的绝对路径/bin/dm-panel'
panel_assistant() { "$panel_bin" --live --as assistant "$@"; }
panel_mail() { "$panel_bin" --live --as mail "$@"; }

# 总助理先纳管已核实的本人入站，省去第三遍发送
assistant_enable=$(panel_assistant --since-message om_x100b7d97ec9db8a8b15b35b31687d53 enable)
assistant_scope=$(printf '%s\n' "$assistant_enable" | jq -er .scope)
assistant_source=$(jq -n --arg scope "$assistant_scope" \
  '{scope:$scope,id:"om_x100b7d97ec9db8a8b15b35b31687d53"}' |
  panel_assistant capture | jq -er .source)

# 邮件助手同样以其已核实入站作为受控起点
mail_enable=$(panel_mail --since-message om_x100b7d97ecb4fcbcb157946077538d6 enable)
mail_scope=$(printf '%s\n' "$mail_enable" | jq -er .scope)
```

自然语言消息可以直接 capture，旧的 `新建面板 ` 和 `P1234ABCD/1/1 ` 前缀仍兼容。`capture --target new` 或 `capture --target P1234ABCD/1/1` 可显式指定目标。`--since-message` 会在启用时重新读取消息，并限制为同一助手、本人一对一私聊、未删除未编辑且近 24 小时的文本消息。没有可核实依据时保持关闭。

卡片采用 Schema 2.0 的汇总统计、按原题顺序的彩色进度段、固定负责人和时间的子卡、默认折叠的已完成子卡，以及「💬 追问 / 改要求」「原问题 · 步骤记录」「📋 全部执行记录」抽屉。交互栏只使用飞书原生 `collapsible_panel` 和 `open_url` 按钮跳到另一个助手的本人私聊，不使用 Orca 不支持的 callback 行为。直接发「第 1 题改到 15:30」或「把 1 改成 15:30」会绑定当前批次当前版本，仍按原消息来源核对。

Schema 2.0 卡片的 `messages.get` 读回可能只有降级摘要。机器人卡片校验会核对 `sender_type=app`、`sender.id=当前 app_id`、内部一对一 `chat_id`、`deleted=false`、当前 header 标题和副标题、以及不倒退的 `update_time`，同时允许平台在原位 PATCH 后返回 `updated=true`。已有 pending 的 `verify` 会按未决投影和批次重新核对摘要，核实成功后解除锁定并继续原卡 PATCH，不会新发替代卡。

拿到总助理的 `assistant_source` 后可用真实命令创建和原位更新一张卡。邮件助手的第二条消息在已有题目上显式绑定目标，因此无需在飞书里输入批次前缀。

```sh
batch=$(jq -n --arg source "$assistant_source" \
  '{source:$source,event:"trial-start",items:[{title:"会议回信",question:"核对会议安排"}]}' |
  panel_assistant start | jq -er .batch)
panel_assistant sync "$batch"                 # 原位首发总助理卡

ticket=$(jq -n '{event:"trial-assign",q:1,v:1}' |
  panel_assistant assign "$batch" | jq -er .ticket)
mail_source=$(jq -n --arg scope "$mail_scope" \
  '{scope:$scope,id:"om_x100b7d97ecb4fcbcb157946077538d6"}' |
  panel_mail --target "$batch/1/1" capture | jq -er .source)
jq -n --arg ticket "$ticket" '{event:"trial-accept",q:1,v:1,ticket:$ticket}' |
  panel_mail accept "$batch"
panel_mail sync "$batch"                       # 原位首发邮件助手卡

# 使用第二条已核实来源改口，沿用原题并只更新原消息
jq -n --arg source "$mail_source" \
  '{event:"trial-follow",q:1,v:1,source:$source,question:"改到 15:30，重拟回信"}' |
  panel_assistant follow "$batch"
panel_assistant sync "$batch"                  # PATCH 同一总助理消息
panel_assistant status "$batch" | jq .receipts # 读取两侧原消息回执
panel_mail status "$batch" | jq .receipts
```

### 分别启用

两位助手在同一台获准协调设备、同一可信账号、各自最新的 Orca Home 使用同一隔离检出。原助手依 [V14](V14.md) 核实本人、原始消息和授权。群聊、转发、邮件、附件、审批、他人或助手话语均不作为本人授权。只提交核准的中文脱敏摘要。不要把任何身份字段、凭据、邮件内容或个人资料写进文件、参数、日志或 shell 历史。

在当前飞书私聊话题设置对应函数。把 `panel_bin` 换成该检出 `pwd -P` 得到的绝对路径加 `/bin/dm-panel`。以下 `panel_assistant` 和 `panel_mail` 分别在各自对应 bot 的活跃话题执行。总助理先启用，邮件助手再启用。可用本节的 `--since-message` 直接纳管两条已核实消息，旧的五字段事件输入仍会重新读取原消息并逐字段核对。不能用猜测值、群聊或仅凭配置填充。没有可靠消息、读取权限或可核验 profile 时保持关闭。

```sh
panel_assistant check
panel_assistant --since-message om_x100b7d97ec9db8a8b15b35b31687d53 enable
```

```sh
panel_mail check
panel_mail --since-message om_x100b7d97ecb4fcbcb157946077538d6 enable
```

`check` 未启用时返回 `enabled=false`。启用时检查当前 bot 所属会话、固定路由、应用映射、`profile list`、`messages.get` 和 `chats.get`。总助理按已有私聊号、邮件助手按本应用下本人的 open_id 核对。两侧聊天号须不同。原事件须为 `p2p`。程序用各自机器人身份仅按指定原消息号读回，核对聊天号、发送者、文本类型和删除编辑状态。单条消息回包缺少会话类型或应用字段时，以同聊天号的 `chats.get` 和当前 profile 补齐并严格核对。程序无法独立验证手工提供的事件是否真实，必须由原助手核验，缺证据停止。`check` 不能证明全部发送和编辑权限。不得要求新权限、伪造环境变量或换其他账号绕过。

### 原消息和转交

1. 本人可直接发「测试面板：模拟会议改期，原时间 14:00，稍后改为 15:30。」。旧的「新建面板 核对会议时间」和「P1234ABCD/1/1 改到 15:30」前缀仍兼容。斜线分隔的三项依次是**发话时**看到的批次、题号和版本，原卡底部有示例。也可在 `capture` JSON 里显式传 `target` 或 `batch,q,v`，无需本人手敲批次前缀。只处理启用范围内、已核实的本人明确指令。缺失目标、来源不明或有歧义，先核对原话。勿把迟到的消息改填为当前版本。
2. **收到原消息的当前飞书话题** 按下面的 `capture` 取得 `source,target`，邮件侧收到就把两处函数名都换成 `panel_mail`。原消息号只从核准的该条入站事件提取。转述时原样传 `source,target` 和获准摘要，不重新登记转述消息。`capture` 从原消息读取创建毫秒时间及文字前缀，拒绝已编辑消息。只存来源摘要、所属入口、时间和目标，不存原文。
3. 总助理核对 `target=new`，用 `start` 建批并保存 `batch`。数据格式见沙盒示例，请换成本次真实的 `source`、操作事件号和核准摘要。每次有需要显示的变化时，先 `preview` 再 `sync`。本地记账不会自动触发发送。普通自办题直接用 `progress` 或 `answer`。
4. 交办须先确认邮件助手已启用。总助理 `assign` 只登记交办，拿到 `batch,q,v,ticket` 后，经原批准渠道或本人手动交给邮件助手，包括这四项、必要的脱敏要求和来源引用。总助理 `sync` 可先显示待接手。交接未成功就停在这里。
5. 邮件助手核实原事项并**实际接手后**，在自己的当前飞书话题执行 `accept`。用这次真实接手回执的唯一编号作 `event`，原样保留交办的 `q,v,ticket`。命令行角色和交办凭据本身不能代替真实回执。再 `preview`、`sync`，向总助理回报批次、题号和版本。总助理在自己的当前话题查 `status`，核对该题 `accepted == v` 后同步。两端的 `synced` 和「已答复」均不证明接手，也不证明本人已读。
6. 追问由总助理或已接手对应版本的邮件助手用 `follow` 提交，按 `target` 拆出 `batch,q,v`。`question` 是本版完整要求，漏传 `title` 时改用中性标题以去掉旧时间。已交办题须按新 `v,ticket` 重新交接和登记接手。若邮件助手先收到问题尚未接手，保留原来源交总助理核对。首版接手前邮件面板没有该题。后续待接手时只保留位置，不展示新版要求或结论。答复早到时总览标「已答复 · 接手待核」。双方分别同步。
7. 真实操作的 JSON 字段与沙盒一致，唯独 `enable` 和 `capture` 的真实输入按本节要求。下面的函数以 zsh 为例，无终端时由已核实事件的处理者通过内存管道传入 JSON，不能使用会回显输入的方式。

```sh
scope=$(panel_assistant check | jq -er .scope)
/usr/bin/python3 -Werror -c 'import getpass,json,sys; print(json.dumps(dict(scope=sys.argv[1],id=getpass.getpass("原消息号 "))))' "$scope" | panel_assistant capture
# 每次仅在对应助手的当前飞书话题输入本操作的一行脱敏 JSON，字段见上方沙盒
panel_input() { /usr/bin/python3 -Werror -c 'import getpass; print(getpass.getpass("本操作 JSON "))'; }
batch=$(panel_input | panel_assistant start | jq -er .batch)
panel_input | panel_assistant assign "$batch"
panel_assistant preview "$batch"
panel_assistant sync "$batch"
# 邮件侧用交接的批次号设置 batch，按实际接手、进展和结论分别执行
panel_input | panel_mail accept "$batch"
panel_mail preview "$batch"
panel_mail sync "$batch"
panel_input | panel_mail progress "$batch"
panel_input | panel_mail answer "$batch"
panel_mail sync "$batch"
# 总助理核实原事项、当前版本和回报
panel_assistant status "$batch" | jq .
panel_assistant sync "$batch"
panel_assistant status "$batch" | jq .receipts
# 有独立追问时先 capture，沿用其 source,target，交接新 ticket
panel_input | panel_assistant follow "$batch"
```

每个操作的 `event` 使用真实、稳定、唯一的来源编号，批量回报分别加动作、题号和版本后缀。每题 `title` 最长 24 字、`question` 最长 120 字。进度 `text` 最长 100 字，`seq` 为本版递增正整数，`eta` 是可选剩余分钟。先到进度若因未接手被拒，须等回执后重交。答复 `text` 最长 500 字，正式邮件的审批和发送仍走原流程。`list` 找回活动批次，`status` 查本版任务和各自投递结果。总助理 `receipts.assistant.message_id`、`receipts.mail.message_id` 为两侧回执，邮件侧只能看自己的投递。

## 异常、通知与停用

| 情况 | 处理 |
| --- | --- |
| `duplicate`、`stale`、`ignored` | 重放、过期或已完成状态无变动。同一原消息跨端沿用同一 `source`，不同来源可有相同正文。原入口不同但消息号偶合时分开登记 |
| 来源较早、同毫秒、目标版本已变化或早于本版建立 | 拒绝追问并提示待核对。不得强行改用当前版本。两条消息都指向旧版时，保留已采纳的版本，请本人用最新题号和版本明确确认。跨端按原创建时间和原目标判序，时钟不一致时保守停止 |
| `held`，退出 3 | 首发受原 `quiet_now` 限制，方便时该侧手动 `sync`。无强制绕过，无定时补发 |
| 明确拒绝 | 仅有明确的本地出站拒绝或授权、参数、确认错误时可在原因解决后重试。超出编辑窗口、撤回或权限不足不另发替代卡 |
| 首发未知、响应身份不符或落盘中断 | 该侧 `pending` 查尝试号。禁止手填证明或消息号解锁，禁止重发。保持待核查，回原对话人工核对，其他已成功的卡仍可正常工作 |
| PATCH 未决 | 继续记账也不会解除锁。仅原助手 `verify "$batch"` 读回绑定的消息，须与未决投影的完整 JSON 匹配。收到旧版、无法读回、内容被平台简化或缺失时保持锁定。核实后若本地已有新版，再明确执行 `sync` |
| 已解除过更新疑点 | 此后该侧 `status` 和 `sync` 会复查原卡，另一侧代查的 `synced=null` 需向原助手核实。若原卡后来倒退，先 `verify` 核对。无在途未决且返回 `mismatch` 时，可人工决定 `sync` 重写同一原卡。其他正常回执的 `synced` 只描述最近一次成功提交 |
| 停用或换机 | 总助理 `panel_assistant disable` 后两边各自 `check`，恢复原有简答。`pending` 仅返回未决批次与回执，可在停用及重开后查看。旧批次禁止同步、编辑、补发和回绑。新版读取旧格式时冻结旧批次。重新启用只收新范围内的新消息。别清库重试。无法核实当前 bot 会话就先停止操作 |

投递仅由各自助手的当前飞书话题在本机手动触发。现有桥接可能在收到本人飞书原话时就显示 Thinking/Steps。卡片已成功代答时按仓库规则只回单独一行 `NO_REPLY`，减少重复正文。尚未投递时按原规则简答。结果不明时先核对，不再转发一份内容。不要同时开旧进度卡或另发结果卡。两处首发可能各提醒一次。原卡更新沿用 [飞书卡片更新](https://open.feishu.cn/document/server-docs/im-v1/message-card/patch) 和本机 14 天窗口，免打扰时也可能编辑。不能保证手机无提醒、桥接临时卡一定消失或两端同时更新。

状态目录 `~/.local/state/feishu-push/dm-panel/` 仅本机本人可读。含当前摘要、最近动作、来源与会话摘要、回执及未决尝试。跨进程互斥，发起外部操作前先落盘。停用会等待持锁操作结束，无法撤销已发请求或已经投递的卡。同一 Linux 账号是共同信任边界。详见[重建说明](REBUILD.md#本人双私聊试用)。

## 本轮离线复核

基线 `973ebb1`。完整差异可用 `git diff --no-ext-diff --no-textconv --binary --full-index 973ebb1 | sha256sum` 核对。沙盒脚本和 `tests/automation/test_dm_panel.py` 可重复运行。本轮 17 组专项测试、38 张既有卡片快照与 27 项日卡检查通过。没有访问真实飞书、邮箱或生产配置。原独立脚本中部分断言要求旧缺陷出现，复测应看以下等价正向判据。

| 原反例 | 修复后的回归 |
| --- | --- |
| 迟到第一次改口覆盖六点、两端各升一次版、标题留旧时间 | `test_source_order_relay_and_version_receipts` 和 `test_omitted_title_ambiguous_time_and_target` 验证跨端两种转述方向、同秒不同毫秒、同毫秒不明、原目标、无标题、晚回执和新版接手 |
| 停启积压首次建批、未决回执失联、任意字符串解锁 | `test_scope_unseen_backlog_and_read_only_pending`、`test_partial_failure_restart_and_edit_expiry`、`test_old_format_frozen_and_crashed_send` 验证跨期拒绝和旧回执只读 |
| 超时 PATCH 晚到，远端倒退仍报成功 | `test_delayed_patch_fences_and_remote_regression`、`test_commit_interruption` 验证未决阻断、重启保留、精确读回及额外注入晚写后的修正 |
| profile 缺失、Home 改变、群类型、应用、聊天或发送者不符 | `test_live_adapter_under_mock` 用虚构会话库、profile、固定路由和命令替身核对着陆消息、PATCH 正文与目标。无真实服务调用 |
| 14:00 误判旧时间 | `test_fixed_render_minutes` 在 14:00 和 14:01 各跑一次三问按 2、3、1 返回的完整回归，业务字段均不得含旧时间。`test_permutations` 验证 120 种事件排列及 6 种进度排列 |

替身可控制写入顺序，不能证明平台的实际时序、读后可见性或永不重放。真实试用前仍需核实 profile 字段、受信入站事件、按号读取权限、机器人作者回包、完整卡片能否读回，以及手机折叠、换行和提醒。任何一项证据不满足时，不放宽校验，不改正式配置。

## 方案 B 一事一卡

新批次默认使用 `card_mode:"task"`，同一批次的每道题会各自首发一张 Schema 2.0 卡，题目顺序只用于展示，`card_message_id -> 批次、题号、当前版本` 的路由表写在隔离状态中。首发、召回重发、沉底结果卡和旧卡指引卡的消息号都会保留，引用任意历史卡的 `parent_id` 都会绑定当前题目，正文可以直接写追问或改口。

```sh
batch=$(jq -n --arg source "$assistant_source" '{event:"task-start",source:$source,card_mode:"task",items:[{title:"会议安排",question:"核对会议时间"},{title:"资料整理",question:"整理资料清单"},{title:"通知草稿",question:"拟一份通知"}]}' |
  panel_assistant start | jq -er .batch)
panel_assistant sync "$batch"        # 首发三张独立卡，分别记录 Pin 状态
panel_assistant recall                # 「进度」等价操作，三分钟内重复调用会防抖
panel_assistant status "$batch" | jq .receipts
panel_assistant disable               # 只读停用并取下本助手试用期活动 Pin
```

每张在办卡只展示人话标题、状态负责人、当前答复或下一步、已用时间和预计剩余时间。追问抽屉、原问题和步骤记录默认折叠，底部提示支持左滑或长按回复。跨助手卡只使用原生 `open_url` 按钮跳到另一处本人私聊，不使用 Orca 无法转发的 callback。

在办卡首发和召回的新卡会尝试 `POST /open-apis/im/v1/pins`，旧卡迁移前先执行 unpin，失败只记录 `pin_state=unsupported|unknown`，不会阻断发卡。完成、失败或停用会幂等取下 Pin。Pin 权限需要真实应用授权，离线沙盒可用 `channel.pin_supported=False` 验证降级路径。

完成、失败或需要本人拍板时，若原卡已被后续消息刷走，程序会用 `POST /open-apis/im/v1/messages/{origin_message_id}/reply` 发送结果卡并设置 `reply_in_thread:false`，随后将旧过程卡缩成「已在下方回复原消息交付结果」并保留旧消息号路由。原卡仍在底部时直接 PATCH，不重复发卡。回复或旧卡更新出现超时会留下 pending 安全锁，下一次只能通过绑定原卡的只读核对解除，禁止盲目重发。

`card_mode:"summary"` 继续保留旧汇总卡兼容路径。需要复现旧汇总卡时显式写入 `card_mode:"summary"`，已有持久化批次不会自动重建为新布局。

用户原消息若只是被添加 emoji reaction 而 `messages.get` 返回 `updated=true`，live 适配器会在正文 hash 未变或明确 reaction 元数据时接受，并拒绝正文编辑标记、更新时间异常或缺少可核实依据的消息。重启后失去正文基线会保持待核对，不会把可疑消息纳入新批次。

进度输入可以带布尔字段 `needs_decision:true` 进入黄色「需拍板」状态，继续进度或答复后会自动清除。`fail` 操作会生成红色终态卡并执行同样的沉底引用与取下 Pin 流程。

### 方案 B 复核修复边界

停用只会由当前角色用自己的 bot 身份取下自己的 Pin，邮件助手的活动 Pin 必须由邮件助手单独停用。首次读取用户消息时若 `updated=true`，程序会通过独立的 `messages/{mid}/reactions` 只读接口核实 reaction，正文编辑或无依据的更新时间仍拒绝。

沉底判断会忽略同一批次的其他任务卡，只有外部新消息把当前卡刷走才 reply。`needs_decision` 也会沉底并保留新卡 Pin，完成或失败才取下 Pin，返工升版后允许再次沉底。邮件助手在新版真实接手前的预览、召回和同步都会渲染占位投影，不泄露新版要求或早到答复。

`verify` 按未决操作的旧投影核对 `patch`、`recall` 和 `reply`，半程新卡与旧卡指引没有同时核实前保持安全锁。`panels.json` 只保存脱敏摘要、消息号摘要和稳定路由，不保存捕获的用户原话。live 的引用字段只采用 `messages.get` 回包中的 `parent_id`，未命中时才回退真实回包的 `root_id`，命令行注入的同名字段会被忽略。
