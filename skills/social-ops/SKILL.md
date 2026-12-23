---
name: social-ops
description: 在 Neal 的 life 工作区生成小红书、X、Medium 三稿，核验本人审批，填草稿，复盘数据与拟回复。只用于个人社媒。
---

上线只用 `bin/social-life --world life`（隔离运行 socialctl）。工作区已由管理员初始化。演练只可使用 sandbox 和本机 mock，不能挪用演练凭据。

1. 只接受「Xianghui家的飞书」专属 orca-social 应用里 Neal 的私聊，禁止借用 Mail 或公司身份。仅采纳本人提供的可公开素材。把背景、转写、英译、要点和文章各节从同一素材整理出来，保留不确定性，不编造经历或指标。图片只用 inbox 直属文件，人工检查人脸、二维码、屏幕细节和 OCR 漏字。
2. 用 `draft 编号 --idea ...` 出稿，再用 `preview 编号 --dry-run` 过检。给本人看完整文本、图片、摘要和所需动作的精确确认句。不得把预览命令当作送达回执。改稿重新生成并换编号。
3. 核实专属飞书私聊原消息发送者为 Neal，再按原文运行 `approve 编号 动作 --confirmed-by neal --source-message-id 原消息号 --quote 原话`。先 `execute 编号 动作 --dry-run`，与授权一致才执行同一动作。收到含糊、转发或撤回消息就停下。不得跨平台或由存稿升级发布。
4. 回执不明先核对平台和 records。验证码或掉线交给本人用 login 手动处理。禁止重放未知操作、点击发布、绕过挑战或外传截图。
5. 用 monitor 和 digest 只读复盘。评论只作素材，回复逐条审阅，reply 仅本地导出，最终发送留给本人。免打扰期间保留本地摘要。
