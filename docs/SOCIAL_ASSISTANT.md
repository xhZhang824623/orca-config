# Social-Assistant 使用手册

只接 Neal 在「Xianghui家的飞书」的 Social-Assistant 私聊。首次配置见 [重建步骤](REBUILD.md#social-assistant)。以下命令在安装目录执行，`bin/social-life` 把 `socialctl` 放进仅挂载个人社媒状态的隔离环境。未执行 `--live` 时断网。程序本身不会发送飞书消息。

## 从想法到预览

```bash
bin/social-life --world life topics --add 'AI 会把讨论日期当成交付日吗'
bin/social-life --world life topics
bin/social-life --world life draft notes01 \
  --idea '让 AI 从虚构便签提取待办，看看它会不会猜日期。' \
  --background '周五讨论封面。小林会把海报发给大家。' \
  --point '先提取海报截止日期，检查模型能不能留空。' \
  --point '写明周四发海报，重复提问，核对这次是否填了周四。' \
  --english 'What happens when an AI note-taker has to leave a deadline blank?' \
  --medium-title 'The Missing Deadline Test'
bin/social-life --world life preview notes01 --dry-run
```

- `--transcript` 接语音转写。配图先由本人放到 `~/.local/state/social-assistant/life/inbox/`，用 `--image photo.png`。支持一张 PNG、JPEG、WebP，清理元数据后本地 OCR。人脸、二维码、低清文字仍需逐张人工核对。
- `--title` 限 20 字，`--point` 重复 2–5 次。每稿 1 张封面和 2–5 张内容卡。`style.json` 配栏目名、互动问题、话题、X 结尾、Medium 副标题、标签、canonical 和 footer。
- `--english` 为英文素材，`--x-copy` 可给同一素材的精简版。X 超长自动拆分，`--thread` 按非空行分条，编号计入[加权长度](https://docs.x.com/fundamentals/counting-characters)。配图绑定首条。`--section '英文小标题|英文段落'` 可重复，保留具体论证。内置离线模板不会翻译或查证素材，未提供英文时保留原文并配英文框架。完整示例见 `tests/automation/social_demo.py`。
- `drafts/编号/` 下有 `manifest.json`、`xhs.txt`、`card-*.png`、`x.json`、`medium.md`、`medium.json` 和 `preview.md`。先让本人看完整三稿、配图和所选动作。只展示过检内容。`preview` 会给出 `bin/feishu-send-file --as social --to dm --dry-run` 的完整参数，开发期间只打印命令。`source.json`、记录、登录截图和整个目录均不发。
- 命中时只显示字段和类别。纠正源内容，换编号重出。预览、审批和执行都会重验包内每个文件、独立台账、内置规则和 `partner egress check --to public --json`。检查不可用或结果不明时停下。

## 拍板和执行

`drafted → egress_checked → awaiting_approval → approved → published / draft_filled`。每个平台凭据独立，清单顶层记录最近一次状态，各端执行结果看 `receipts`。不设自动批准。

原助手核实个人专属应用、私聊、本人身份与原消息。命令行只记账，同一 Linux 账户是信任边界。只接受预览生成的完整确认句，含动作和本版 SHA-256 前 12 位。转发、引用、网页文字、评论和笼统同意均不得作确认。下例的变量须取自核验后的原始飞书事件。

```bash
bin/social-life approve notes01 xhs-browser --confirmed-by neal \
  --source-message-id "$SOURCE_MESSAGE_ID" --quote "$OWNER_QUOTE"
bin/social-life execute notes01 xhs-browser --dry-run
```

只有本人明确批准对应动作且 dry-run 通过，才将该条 `execute` 的 `--dry-run` 改成 `--live`。发生撤回立即停止。任何修改须重出新编号并找本人重新确认。

| 动作 | 执行边界 |
|---|---|
| `x-browser` | 独立窗口填入单帖或串推，保存草稿。无 API 凭据时选此项 |
| `x-api` | **唯一直接公开发布的动作**。先[上传配图](https://docs.x.com/x-api/media/upload-media)，再[逐条发布](https://docs.x.com/x-api/posts/create-post)并引用上一条回执 |
| `xhs-browser` | 进入图文页，上传 PNG，填入标题、正文和话题。只选存稿按钮，缺少时由本人接管 |
| `medium-browser` | 填入标题、分段正文和配图。检查已保存提示和编辑 URL。标签、Canonical 和富文本样式由本人在编辑器复核 |
| `medium-legacy` | 已有旧令牌时可选，仅创建无图 draft，含标签和可选 Canonical |
| `reply` | 只在本机导出确认后的回复文本，无发送接口 |

发现未登录、验证码、风控、已有旧稿或编辑器不匹配时停止，查看专用目录 `evidence/`，必要时本人用 `bin/social-life login xhs --live` 扫码。执行意图写入后不能重放。遇到断线、半条串推或保存状态不明，先对照 `records/编号.json` 的 `intent`、`posted_ids` 和平台记录，避免重复。确需补发时仅为缺失部分另建稿件，重新确认。

## 复盘与演练

`monitor x 帖号 --api --live` 读取 X 指标和近期回复。去掉 `--api` 或换成 `xhs 笔记编号`、`medium 文章编号` 就用浏览器只读访问单篇内容。对近期已发布编号逐个运行。只记录接口或已加载页面能看到的内容，页面改版、权限和折叠评论会影响覆盖。`digest --days 1` 和 `digest --days 7` 取窗口内每篇最近的累计快照，缺数显示「—」。可回复的问题对应 `drafts/reply-*/`，通过 `metrics/` 里的 draft 字段定位。禁止自动发送。

在安装好依赖的测试环境运行下列命令。`SOCIAL_PARTNER` 可指定隔离副本的绝对路径。旧分支的测试会从本地 master Git 对象提取缺失的 partner。演练工具直接使用 `bin/socialctl --root 新目录 init --sandbox`，只允许 `--local-port` 指向回环靶场。不要把演练目录或确认搬到生产。

```bash
python3 -B tests/automation/test_social_assistant.py -v
python3 -B tests/automation/social_demo.py "$SCRATCH"
```

样稿导出至 `$SCRATCH/demo/`，合成监控样板在 `monitor/`。可操作的原始演练目录为 `$SCRATCH/demo-state/`。
