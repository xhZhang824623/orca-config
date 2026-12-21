# 工作站和笔记本如何交接

工作站部署 `systemd/partner-standby.{service,timer}`。它沿用已配置的 SSH 主机 Laptop、已核实的主机密钥和工作站本机的协调登记。每分钟调用 `partner standby sync`。笔记本只需要 `bin/partner-watch`、Python 3 和 cryptography、zenity、notify-send、本机的 `partner-watch.{service,timer}` 和 `templates/partner-watch.desktop`。桌面入口中的路径要对应这台笔记本的安装目录。两台机器都是用户服务。

## 正常使用

1. 在笔记本打开应用「AI 伙伴值守」，或运行 `~/.local/bin/partner-watch view` 查看最近心跳和副本。心跳失联五分钟后下一次检查发本机告警。睡眠、重启或巡检间断后给 135 秒重连。没有图形会话或笔记本关机时不能依赖桌面告警。
2. 核实工作站确实不可用，再选「确认接管」。只显示已核对的截止提醒和收件。没有独立的飞书用户授权，离线阶段不改云端行、不替人发送、不开远程任务。副本超过 24 小时、来源损坏或任务缓存过旧就暂停提醒。若两机仅网络断开，本机提醒可能与仍在工作的远端提醒重合。
3. 「记录待办」选择公司、学业或生活。回连后先写入对应领域的待核对列表，下一轮回执后才从笔记本队列移出。工作站用 `bin/partner standby inbox` 查看，在本人私聊确认归属，合入事项后用 `bin/partner standby filed <编号> --world <领域> --reference <处理依据>` 登记。笔记本记录不自动当作命令执行。
4. 接管状态下回连，工作站在核对原版本后代办登记更新并进入只读。点击「确认交还」才交还，笔记本先停止本地提醒。若离线期间已交还且没有变更过云端登记，则核对原号。工作站用 `bin/partner lease may-send --json`、`bin/partner standby status`、`bin/partner-tick status` 核对。遇到版本冲突保持只读，先对照两机回执和登记号，不删除锁定状态强行切换。

## 数据和边界

- 只复制未来 35 天内的截止时间、标题摘要、提醒节点和用于去重的摘要编号。每领域最多 100 条未决回执的编号摘要和时间。没有把工作区或工作站登录信息复制过去。
- 笔记本 `~/.local/state/partner-watch/standby.enc` 和 `~/.config/partner-watch/device.key` 只允许本人读取。应用加密不抵御已获得该用户权限的进程。不要同步或复制密钥。
- 暂停前先确认无待交还事项。停用只需两端分别停用各自的用户定时器。停用定时器不会自动更改飞书登记、删除记录或交还角色。
- 离线回归运行 `python3 tests/automation/test_partner_standby.py`。测试使用临时副本、文件登记与通知替身，不切换生产角色。
