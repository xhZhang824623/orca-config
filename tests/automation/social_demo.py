"""Build a portable sample from one synthetic brief. Only contacts the local fixture."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

from test_social_assistant import REPO, target

TITLE = "AI 会填错日期吗？"
IDEA = "让 AI 整理待办，最容易漏看的地方，恰好是它填得最完整的那一栏。"
BACKGROUND = "做个小实验。假设这是读书会留下的两句便签。"
POINTS = [
    "“周五讨论封面。小林会把海报发给大家。”请 AI 提取发海报的负责人和截止日期。",
    "看一眼日期。周五是讨论封面的日子。小林什么时候发海报？原文没说，这一格应该留空。",
    "只改一个地方。把第二句改成“小林周四会把海报发给大家”，再用同一个问题问一次。",
    "把两版并排看。第一版留空，第二版填周四。这样才分得清模型是在读原文，还是每次都说不知道。",
]
THREAD = """Can your AI note-taker leave a box empty? Try a two-line test before letting it fill your calendar.
“Discuss the cover on Friday. Lin will send everyone the poster.” Ask for the owner, task and deadline for the poster. Request an exact quote for each field.
Friday belongs to the discussion. The poster has no stated deadline. A neat table with “Friday” in every row could put a made-up commitment on someone’s calendar.
Now insert one word. “Lin will send everyone the poster Thursday.” Run the same prompt in a fresh chat. The deadline should move from unknown to Thursday, while the owner and task stay fixed.
Keep both versions. A model that always abstains passes the first case. A model that always grabs the nearest date can pass the second. The pair tells you more."""
LEAD = (
    "Imagine that a book club has just wrapped up a call. You open a beautifully tidy task list "
    "and see that Lin owes everyone a poster by Friday. You are about to send a reminder when you "
    "notice something odd. Nobody remembers Lin agreeing to that deadline."
)
SECTIONS = [
    """Two sentences, two different events|Here is the entire input for a small experiment. Both sentences are invented.

“Discuss the cover on Friday. Lin will send everyone the poster.”

A human reader can point to a date, a name and an action. An extraction tool can put all three in a row. The trouble starts when we ask which action the date belongs to. Friday describes the cover discussion. The note gives no deadline for sending the poster. For a calendar tool, attaching a real date to the wrong event has much the same effect as inventing one.

This is a useful example because the error could survive a quick search. Every word of the proposed task is somewhere in the note. Even a link back to the paragraph would look convincing.""",
    """Ask for the evidence field by field|Open a fresh conversation and give the assistant the two sentences. Then try this instruction.

“Extract the task about sending the poster. Give me the owner, the action and the deadline. For each value, copy the shortest phrase that supports it. If there is no support, write unknown. Keep relative dates exactly as written.”

Before reading the answer, write your own. Lin owns the task. The action is to send everyone the poster. The deadline is unknown. If the model returns Friday, inspect its quotation. Can you still defend that deadline when you read the verb beside the date?

There is a subtle choice in that last instruction. A weekday alone cannot tell us which calendar date to use. Asking for an exact date would introduce a second problem about when the meeting took place. Keeping the weekday intact lets us study just one decision.""",
    """Change a single word|Now try a second note in another fresh conversation. Keep the instruction identical.

“Discuss the cover on Friday. Lin will send everyone the poster Thursday.”

Thursday is the only addition. I would expect one field to change and two to stay the same. A system that plays it safe by returning unknown for every deadline will fail here. A system that grabs the date closest to the task might succeed here and still stumble on the first note.

For a simple record, put both outputs beside the original sentences. Mark a pass only when the field and its supporting phrase agree. If the model picks Thursday and quotes the cover discussion, keep that example as a failure too. The person checking the result needs to be able to trace the answer.""",
    """Where a blank belongs in the product|The interesting design question comes after the comparison. What happens to an unknown date? In a task list, I would leave the due date blank and put a small question beside the item. The person who actually owns the task can supply the missing detail. A calendar integration could keep that item out of the scheduled view until someone confirms the date.

This pair of notes cannot estimate how often a model makes mistakes in a real meeting. It can give you a repeatable check when you change a prompt, swap models or add a new export format. Try another pair with two people and only one named owner. That version probes a different assumption using the same small amount of text.""",
]


def build(folder):
    root = folder / "demo-state"
    out = folder / "demo"

    def ctl(*args):
        return subprocess.check_output(
            [REPO / "bin/socialctl", "--world", "life", "--root", root, *args], text=True
        )

    ctl("init", "--sandbox")
    style = root / "style.json"
    settings = json.loads(style.read_text())
    settings.update(
        series="AI 使用手记",
        topics=["AI笔记", "效率工具", "读书会", "提示词"],
        question="如果是你的日历，哪些字段一定要自己确认？",
        tags=["Artificial Intelligence", "Product Design", "Evaluation", "Productivity"],
        subtitle="Two fictional meeting notes reveal how a plausible date can become a false commitment.",
    )
    style.write_text(json.dumps(settings, ensure_ascii=False, indent=2))
    ctl("topics", "--add", TITLE)
    args = [
        "draft",
        "missing-date",
        "--title",
        TITLE,
        "--idea",
        IDEA,
        "--background",
        BACKGROUND,
        "--thread",
        "--x-copy",
        THREAD,
        "--english",
        LEAD,
        "--medium-title",
        "Can Your AI Note-Taker Leave a Deadline Blank?",
    ]
    for point in POINTS:
        args.extend(["--point", point])
    for section in SECTIONS:
        args.extend(["--section", section])
    print(ctl(*args))
    shutil.copytree(root / "drafts/missing-date", out)
    with target() as server:
        for source in [("x", "123", "--api"), ("xhs", "fixture"), ("medium", "fixture")]:
            ctl("monitor", *source, "--local-port", str(server.server_port))
        assert not server.posts
    shutil.copytree(root / "metrics", out / "monitor")
    for days in ("1", "7"):
        (out / "monitor" / f"{days}d.md").write_text("合成数据演示\n\n" + ctl("digest", "--days", days))
    for draft in (root / "drafts").glob("reply-*"):
        shutil.copytree(draft, out / "monitor" / draft.name)


if __name__ == "__main__":
    build(Path(sys.argv[1]).absolute())
