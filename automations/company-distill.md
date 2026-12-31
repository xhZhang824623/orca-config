# 公司记忆沉淀（DigitalSurgery / TeleSurgery / Assistant，每晚）

把今天学到的公司背景写进飞书多维表格「伙伴记忆（公司）」，让明天的新事不用 Neal 再交代一遍背景。只写这张表，不发飞书消息，不改代码，不派活。

工具：`/home/nealzhang/orca/projects/Orca环境搭建/bin/company-memory`（`--help` 看用法）。你的身份和项目：

| bot | `--by` | `--project` |
|---|---|---|
| DigitalSurgery | `ds` | `数字外科` |
| TeleSurgery | `tele` | `远程手术` |
| AIInfra | `aiinfra` | `AI 新基建` |
| Assistant | `assistant` | `CSR 通用`（只记 CSR 公司的事；个人、CUHK、家里的事不进这张表） |

## 步骤

1. **看今天发生了什么**：你今天在 Orca 里和 Neal 的对话、`memory/journal/<本月>.md` 里今天的行、今天 `MEMORY.md` 和 `memory/` 的改动、今天结束的实时卡（`feishu-push --as <你> --list-tasks`、`feishu-push --recent`）。
2. **第一次跑**（`company-memory recent --days 3650 --by <你的 --by>` 什么都没列出）：先把 `MEMORY.md` 和 `memory/*.md` 里属于公司的内容逐条导进去，一条一件事，`来源` 写文件名。
3. **挑值得记的**：Neal 补的背景、他做的决定（谁定、为什么）、他的纠正、踩过的坑和教训、项目现状的变化（进行中的事）。
   - 不记：一次性的操作过程；已经写进仓库 `CLAUDE.md` / `AGENTS.md` 的项目知识；密码、令牌、密钥；权限受限的飞书文档内容（只在 `来源` 放链接）。
   - 每条一句话、只写一件事、一个一天没看这个项目的人也看得懂。
4. **写之前先查**：`company-memory search <两三个关键词> --project <你的项目>`。已有同样的就跳过；旧的说法变了，先 `company-memory outdated <id> --why "<什么变了>"`，再写新的。决定用 `decide`，其余用 `add`（`--kind` 关于你 / 关于事 / 教训 / 进行中）。
5. **回复**：写了东西就回一行「沉淀 N 条（记忆 a、决定 b、标过时 c）」；什么都没写就只回 `NO_REPLY`。
