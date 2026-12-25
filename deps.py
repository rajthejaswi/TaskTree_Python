""""Waits for" links: a task can't start until the tasks it waits for are finished.

Links are rows of the task_waits table (task_id waits for waits_for, made at created_at), shared with
the phone app, which follows the same rules (data/Waits.kt) and is checked against the same cases
(tests/waits_cases.json).

A link is satisfied when the task it waits for
- is done, or
- repeats and has been ticked done (last_done) since the link was made (ticking a repeating task moves
  it to its next date instead of finishing it), or
- no longer exists (deleting a task also deletes its links).
A task that isn't done is blocked while any of its links isn't satisfied.
"""
from __future__ import annotations


def satisfied(created_at: str, blocker: dict | None) -> bool:
    if blocker is None or blocker.get("done"):
        return True
    last = blocker.get("last_done") or ""
    return bool(blocker.get("recur")) and bool(last) and last >= (created_at or "")


def blocked_by(tasks: dict, links) -> dict:
    """task id -> ids of the tasks it still waits for (only tasks that are blocked, and not done)."""
    out: dict = {}
    for task_id, waits_for, created_at in links:
        t = tasks.get(task_id)
        if t is None or t.get("done"):
            continue
        if not satisfied(created_at, tasks.get(waits_for)):
            out.setdefault(task_id, []).append(waits_for)
    return out


def blocks(links) -> dict:
    """task id -> ids of the tasks waiting for it (whether or not they're still blocked)."""
    out: dict = {}
    for task_id, waits_for, _ in links:
        out.setdefault(waits_for, []).append(task_id)
    return out


def would_cycle(links, task_id: int, waits_for: int) -> bool:
    """True if "task_id waits for waits_for" would close a loop (or is the task itself)."""
    if task_id == waits_for:
        return True
    nxt: dict = {}
    for a, b, _ in links:
        nxt.setdefault(a, []).append(b)
    seen, stack = set(), [waits_for]
    while stack:
        cur = stack.pop()
        if cur == task_id:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(nxt.get(cur, []))
    return False
