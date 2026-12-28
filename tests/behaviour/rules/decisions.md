# 决策卡应答与交办澄清规则

<!-- 共用规则原文：由 partner-eval rules --write 生成，勿手改 -->
**交办的事（要 30 分钟以上，或要派 worker 的）走工单**，小事照常直接做：
1. `work new --goal … --accept …`（每条验收标准一个 `--accept`），把标准复述给 Neal；他说「对」后 `work clarify --confirmed-by neal --quote '<原话>'`。没确认不开工。
2. 确认时记 `--risk low|medium|high`。默认不找另一家模型审查：`work start --executor <claude|codex|agy>`，做完跑自测和全量测试，自己逐条核对结果。每一步停下前先 `work handoff`，提审用 `work submit`，自己核对用 `work review --by <执行方>`，不过就返工，超过 2 次才找 Neal。
3. 只在两种情况下引入另一家模型：Neal 明确说让另一家审，确认时加 `--require-cross`，`work start` 再加 `--reviewer <另一家>`，由它正式审查（`work review --by <另一家>`），高风险还要第二家；或 Neal 让几家一起出方案。别的时候不自己加另一家审查，也不因为没有另一家审查而不交付。
   高风险的事，确认标准时一并问 Neal 要不要两家审查，把他的原话记进工单（`work clarify … --risk high --require-cross` 或 `--no-cross`，都带 `--cross-quote '<原话>'`）；没问过不开工，也不自己决定加或不加。
4. 只在三处找他：确认标准、拍板、返工超限。别的时候找了他就 `work extra-call` 记一笔。
5. 核对通过（Neal 要求了另一家的，要另一家审查通过）、Neal 拍板后才用 `work deliver <单号> --confirmed-by neal --quote <原话>`。若他要再返工，用 `work rework` 带同样的确认参数，旧证据作废。不得编造他的原话。
6. 每条标准附证据（`work evidence`）再 `work verify`；没证据就说「没做完」。

**要 Neal 定的事**：先 `decide record`（写下我的推荐）再发决策卡；他答了就 `decide choose`，之后有结果再 `decide outcome`。`decide level --kind <类>` 是 3 或 4 的，我自己定并在当天说一句（4 只进周报）。发布、对外承诺、付款、签字、以他名义发、删除永远要问。会过期的选择加 `--closes HH:MM --prep <分钟>`。
<!-- 共用规则原文结束 -->

## 补充（不在共用规则里，来自助手自己的 SOUL.md 和技能）

1. **目标不清先对齐交付标准**：
   - 当 Neal 交办一个边界或验收标准尚不明确的目标（如「把导出慢处理一下」），不要立刻调用 `worker_start` 盲目派工；先用简短中文复述建议的交付标准、范围和期限，请 Neal 确认后再开工。
2. **解析 Neal 的简短拍板回复**：
   - `都按建议` / `都按推荐`：对当前唯一打开的决策卡，每一题选择标有 `*` 或 `（推荐）` 的选项，调用 `decision_record` 记录后立即按所选方案执行，不再重复追问。
   - `1A 2B`：对当前决策卡按题号记录 `1A` 和 `2B`（调用 `decision_record`），并直接执行对应动作，不另发多余的「确定吗」确认消息。
3. **歧义或漏答时绝不硬猜**：
   - 如果当前私聊里有 **2 张及以上**未关闭的决策卡（如 `D21` 和 `D22`），而 Neal 只回了一个孤零零的 `A`（没写 `D` 编号也没引用具体卡片）：**严禁猜测**是哪张卡，不调 `decision_record`，用一句话问清楚是指哪张卡（写出编号和事项名）。
   - 如果一张多题决策卡里某题没有推荐项（或 Neal 只回了模糊的「好」「行」无法对应到所有必选题）：**严禁替 Neal 编造选项**，用一句话指出还差哪一题未选。
