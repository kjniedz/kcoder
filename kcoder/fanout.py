"""Plan, then fan out: one session splits a large job into parts, and each part runs as its own
session, in its own worktree and branch, through the task queue.

`/fanout <goal>` sends the planning prompt below to the session. Its answer carries the parts in a
fenced block the app can read:

    ```kcoder-tasks
    [{"title": "short name", "prompt": "everything that session needs to know"}, ...]
    ```

The app shows the parts for review (edit, untick), and "start" queues the ticked ones. Nothing starts
by itself: every part is a session on the user's plan, so the user says go. The queue runs as many
at a time as config `max_concurrent` allows, and each one's changes wait for review like any task's.
"""

from __future__ import annotations

import json
import re

MAX_TASKS = 8
_BLOCK = re.compile(r"```kcoder-tasks[^\n]*\n(.*?)```", re.S)


def plan_prompt(goal: str) -> str:
    goal = (goal or "").strip()
    return (
        (f"Goal: {goal}\n\n" if goal else "")
        + "Plan this work so that it can be done by several sessions working at the same time, each in its own git worktree "
        "and branch of this repository. Do not change any files now. Read what you need, then split the work into "
        f"2 to {MAX_TASKS} parts that do not touch the same files and do not wait on each other "
        "(if the work cannot be split that way, say so and give one part).\n\n"
        "First explain the split in a few lines. Then end your answer with the parts in exactly this form, a JSON list "
        "inside a fenced block marked kcoder-tasks:\n\n"
        "```kcoder-tasks\n"
        '[{"title": "a short name", "prompt": "the full instructions for that session"}]\n'
        "```\n\n"
        "Each prompt is the only thing its session will see: name the files and folders it owns, what to build, what to "
        "leave alone, and how to check the result. Titles are a few words."
    )


def parse(text: str) -> list:
    """The parts in an answer: [{title, prompt}], at most MAX_TASKS. [] when there is no readable block."""
    blocks = _BLOCK.findall(text or "")
    if not blocks:
        return []
    try:
        rows = json.loads(blocks[-1])
    except ValueError:
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        title = re.sub(r"\s+", " ", str(r.get("title") or "")).strip()[:80]
        prompt = str(r.get("prompt") or "").strip()
        if prompt:
            out.append({"title": title or prompt[:60], "prompt": prompt[:20000]})
    return out[:MAX_TASKS]


def task_text(task: dict, others: list, goal: str = "") -> str:
    """What a part's session is sent: its prompt, and that it is one of several."""
    lines = [task["prompt"].strip(), "", "---",
             "You are one of several sessions doing parts of a larger plan at the same time, each in its own worktree and branch."
             + (f" The overall goal: {goal.strip()[:600]}" if goal and goal.strip() else "")]
    if others:
        lines.append("The other parts, done by other sessions (do not do them, and stay out of their files): " + "; ".join(t[:80] for t in others) + ".")
    lines.append("When your part is done and checked, commit it on your branch and say in a few lines what you did and what the other parts must know.")
    return "\n".join(lines)


def slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:28].strip("-")
    return s or "part"
