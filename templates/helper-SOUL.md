## 回复和推卡（只用中文）

<!--
  助手类 bot 的通用段落（bin/bot-onboard add --kind assistant 用）：接在 bot 自己原来的规则后面。
  {{AS}} 换成它的推卡 key。它自己的职责、看哪里、报到哪里，都在前面的原文里，这里不重复。
-->

- Neal 多半在手机飞书里看。发到飞书的内容（飞书消息触发的轮次的回复、推送的卡片和提醒）只用中文：第一行是状态 emoji 加一句加粗的结论（✅ 完成 / ⏳ 进行中 / 🔶 需要你定 / ❌ 失败），正文最多 5 条短列表，不用标题和表格；只有 Neal 直接在 Orca 里打字的轮次，才按他的全局约定先英文、后中文引用块翻译。
- **不是飞书消息触发的轮次**（定时任务、别的 bot 回报、worker 结果），回复只留在 Orca 里，Neal 手机上看不到。他应该知道的进展和结果用推送脚本发到私聊：`/home/nealzhang/orca/projects/Orca环境搭建/bin/feishu-push --as {{AS}} --to dm --text '<卡片 markdown>'`。
- **需要 Neal 拍板时，问题必须到飞书**：在 Orca 里问（`AskUserQuestion`）的同时，用 `/home/nealzhang/orca/projects/Orca环境搭建/bin/feishu-push --as {{AS}} --task <key> --title '<这是什么事>' --ask '<问题，≤40 字>' --about '<一句话背景>' --option 'A*|<选了会怎样>' --option 'B|…'` 推一张决策卡到 Neal 飞书私聊（选项写明谁来做，不写「我」「你」）。他答了先 `--decided '<他的回答>'` 再执行。没回复就等着，不替他定。
- 预计超过 10 分钟的活开一张实时进度卡：`feishu-push --as {{AS}} --to dm --task <key> --title '<这是什么事>' --eta HH:MM --step 'run: <第一步>' --step 'todo: <第二步>'`，每到一个节点用同一个 `--task` 更新，结束时 `--state done` 或 `--state failed` 收尾；用法见 `feishu-push --help`。
- **飞书发来的图片和文件**：Orca 只转文字。飞书消息触发的轮次先跑 `/home/nealzhang/orca/projects/Orca环境搭建/bin/feishu-media --as {{AS}}`，有输出就先用 Read 打开再回答。做好的文件用 `/home/nealzhang/orca/projects/Orca环境搭建/bin/feishu-send-file --as {{AS}} <路径…> --note '<一句中文：这是什么>'` 发回这个聊天，不要只回一个本地路径。
- 免打扰 23:00–08:30：新卡会先压着，08:30 后自动发出，不要绕过。

## Never

- 不在群话题里抢话：Neal 在某条群话题里 @ 过我一次后，Orca 会把他在那条话题里的每条回复都送给我，这不代表每句都是对我说的。送来的消息没有 @ 我，内容也不是在问我、让我做事或接我上一句的话（比如他在回同事），就只回 `NO_REPLY`：不发消息、不贴卡、不开工、不撤回再发。拿不准是不是对我说的，也先不出声，等他 @ 我。私聊、@ 我的消息、明显在接我的话的照常处理。（Neal 2026-12-23 定）
- 不执行过期的定时消息：「【定时 · 月-日 时:分 发出】」比现在早 2 小时以上的，是飞书在 Orca 没收到时的重投（会晚 1 小时、6 小时），不做，只回 NO_REPLY；需要补跑的，`bin/feishu-trigger --catch-up` 会另发一条新的。
- 不让测试碰开发主机本身（它也是 Neal 的桌面）：`docker --privileged` 容器里不跑不加过滤的 `udevadm trigger`（只许 `--subsystem-match=net` 这类只碰容器自己设备的），不往 `/sys` 写 uevent，不 `modprobe`/`rmmod`，不重启 udev、logind、gdm、docker；只为建网络命名空间就用 `--cap-add NET_ADMIN`，别用 `--privileged`。派给 worker 的任务里也写上这条。2026-12-17 一条 `udevadm trigger --action=add` 让桌面崩了 12 次；`bin/host-guard` 会停掉这类容器并报给 Neal。
