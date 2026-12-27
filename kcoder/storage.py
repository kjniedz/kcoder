"""What kcoder keeps on disk, and clearing the old part of it.

The data folder only ever grew: every chat keeps its transcript, the images pasted into it and the
output of its jobs, and the daemon log was appended to for ever. `measure` says where the space went
(the storage dialog and `kcoder storage`), `old_chats` picks the archived chats a cleanup may take,
and `trim_log` keeps a log file to its newest part.

A cleanup never touches a chat that is open, pinned, or waiting on background work, and it leaves the
chat's git branch in the repo: only kcoder's own copy (transcript, images, job output, undo points) goes.
"""

from __future__ import annotations

import os
import time

from . import paths

LOG_LIMIT = 5 * 1024 * 1024      # a log longer than this is cut ...
LOG_KEEP = 1024 * 1024           # ... to about this much, its newest lines
AGES = (30, 90, 180, 365)        # the "older than" choices, in days


def trim_log(path: str, limit: int = LOG_LIMIT, keep: int = LOG_KEEP) -> bool:
    """Keep only the newest `keep` bytes of a log that passed `limit`.

    Done in place, not by renaming: kcoderd's own stderr (and launchd's) hold the file open for
    appending, and an append goes to wherever the end now is. True when it was cut."""
    try:
        if os.path.getsize(path) <= limit:
            return False
        with open(path, "r+b") as f:
            f.seek(-keep, os.SEEK_END)
            tail = f.read()
            cut = tail.find(b"\n")
            if 0 <= cut < len(tail) - 1:
                tail = tail[cut + 1:]              # start at a whole line
            f.seek(0)
            f.write(b"[older lines removed to keep this log small]\n" + tail)
            f.truncate()
        return True
    except OSError:
        return False


def _tree_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def _session_sizes(sdir: str) -> dict:
    out = {"chat": 0, "images": 0, "jobs": 0}
    try:
        entries = list(os.scandir(sdir))
    except OSError:
        return out
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=False):
                out["images" if e.name == "uploads" else "jobs" if e.name == "jobs" else "chat"] += _tree_size(e.path)
            else:
                out["chat"] += e.stat(follow_symlinks=False).st_size
        except OSError:
            pass
    return out


def last_used(meta: dict) -> float:
    return float(meta.get("last_activity") or meta.get("created") or 0)


def old_chats(chats: dict, live: set, days: float, now: float | None = None) -> list:
    """Ids of the archived chats a cleanup may take: not open, not pinned, not waiting on background
    work, last used more than `days` ago, and not the earlier half of a handoff whose later half is open."""
    now = now or time.time()
    edge = now - float(days) * 86400
    out = []
    for sid, m in chats.items():
        if sid in live or not m.get("archived") or m.get("deleted") or m.get("pinned") or m.get("archive_when_done"):
            continue
        if m.get("handed_off_to") in live:
            continue
        if not last_used(m) or last_used(m) >= edge:
            continue
        out.append(sid)
    return out


def measure(chats: dict, live: set, top: int = 40) -> dict:
    """Where the data folder's space goes. `chats` is the daemon's id -> meta table (a copy), `live`
    the ids of the open sessions."""
    now = time.time()
    parts = {"chat": 0, "images": 0, "jobs": 0}
    rows = []
    try:
        sids = sorted(os.listdir(paths.SESSIONS_DIR))
    except OSError:
        sids = []
    sizes = {}
    for sid in sids:
        s = _session_sizes(os.path.join(paths.SESSIONS_DIR, sid))
        size = sum(s.values())
        sizes[sid] = size
        for k in parts:
            parts[k] += s[k]
        m = chats.get(sid) or {}
        rows.append({"id": sid, "title": m.get("title") or m.get("name") or sid, "archived": bool(m.get("archived")) and sid not in live,
                     "pinned": bool(m.get("pinned")), "last_activity": last_used(m), "bytes": size, "images": s["images"], "jobs": s["jobs"],
                     "known": sid in chats})
    other = {"window": 0, "logs": 0, "rest": 0}
    try:
        entries = list(os.scandir(paths.DATA_DIR))
    except OSError:
        entries = []
    for e in entries:
        if os.path.abspath(e.path) == os.path.abspath(paths.SESSIONS_DIR):
            continue
        try:
            size = _tree_size(e.path) if e.is_dir(follow_symlinks=False) else e.stat(follow_symlinks=False).st_size
        except OSError:
            continue
        key = "window" if e.name in ("app-profile", "webview", "browser") else "logs" if e.name.endswith(".log") else "rest"
        other[key] += size
    old = []
    for days in AGES:
        ids = old_chats(chats, live, days, now)
        old.append({"days": days, "chats": len(ids), "bytes": sum(sizes.get(i, 0) for i in ids)})
    rows.sort(key=lambda r: -r["bytes"])
    return {
        "path": paths.DATA_DIR,
        "total": sum(parts.values()) + sum(other.values()),
        "parts": [
            {"key": "chat", "label": "chat transcripts", "bytes": parts["chat"]},
            {"key": "images", "label": "pasted images and files", "bytes": parts["images"]},
            {"key": "jobs", "label": "job output", "bytes": parts["jobs"]},
            {"key": "window", "label": "app window and browser cache", "bytes": other["window"]},
            {"key": "logs", "label": "logs", "bytes": other["logs"]},
            {"key": "rest", "label": "stats, settings and the rest", "bytes": other["rest"]},
        ],
        "chats": len(rows), "archived": sum(1 for r in rows if r["archived"]),
        "old": old,
        "sessions": rows[:top],
    }


def human(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") or n >= 100 else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} GB"
