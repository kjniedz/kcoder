"""Background work a Claude Code session started and left running: agents sent off with
run_in_background, Bash commands backgrounded the same way, and workflows (the Workflow tool always
runs in the background: its result names a task id and the folder its agents write to).

Claude Code ends the turn as soon as they are launched ("I'll report back"), so kcoder's own
turn bookkeeping (open tool calls) loses sight of them. Claude Code writes everything down,
though, and this module reads it:

- the session's transcript, ~/.claude/projects/<project>/<session>.jsonl: the launch (a tool_use
  with run_in_background, then its toolUseResult naming an agentId or a backgroundTaskId) and the
  end (a <task-notification> with the task's id and a status: completed, failed, stopped ...);
- each agent's own transcript, <session>/subagents/agent-<id>.jsonl (with a .meta.json), for what
  the agent is doing right now and its recent steps.

The transcript is read incrementally (an offset per file); an agent's transcript only from its
tail. Nothing here writes anything.
"""

from __future__ import annotations

import glob
import json
import os
import re
import time
from datetime import datetime

from .providers import describe_claude_tool

TAIL_BYTES = 96 * 1024
KEEP_FINISHED = 6            # finished tasks a session keeps showing
FINISHED_FOR = 3600          # ... for this long after they ended
_NOTE_ID = re.compile(r"<task-id>([^<]+)</task-id>")
_NOTE_STATUS = re.compile(r"<status>([^<]+)</status>")
_NOTE_SUMMARY = re.compile(r"<summary>([^<]*)</summary>")
_OUTPUT_FILE = re.compile(r"Output is being written to: (\S+)")


def claude_home() -> str:
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def _ts(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return time.time()


def _content(row: dict):
    m = row.get("message")
    if isinstance(m, dict):
        return m.get("content")
    return row.get("content")


class Tracker:
    """The background tasks of one Claude Code session (kcoder keeps one per kcoder session)."""

    def __init__(self) -> None:
        self.claude_session: str | None = None
        self.path: str | None = None       # the session's transcript
        self.offset = 0
        self.size = -1
        self.launches: dict = {}           # tool_use_id -> {kind, description, command}
        self.tasks: dict = {}              # task id -> task (see _task)
        self.lost: list = []               # tasks that just went down with their process, for the chat notice (the daemon empties it)
        self._missing_since = 0.0

    # ---- reading ---------------------------------------------------------------

    def _find(self, sid: str) -> str | None:
        hits = glob.glob(os.path.join(claude_home(), "projects", "*", sid + ".jsonl"))
        return max(hits, key=os.path.getmtime) if hits else None

    def refresh(self, claude_session: str | None, process_alive: bool, started: float | None = None) -> bool:
        """Read what is new. Returns True when something a client would see changed. `started`: when
        the session's Claude Code process began."""
        if not claude_session:
            return False
        if claude_session != self.claude_session:
            # a new Claude session (a reset, a handoff): what ran before is no longer this session's work
            self.__init__()
            self.claude_session = claude_session
        if not self.path or not os.path.exists(self.path):
            now = time.monotonic()
            if now - self._missing_since < 10:      # the glob runs at most every 10 s while the file is missing
                return False
            self._missing_since = now
            self.path = self._find(claude_session)
            if not self.path:
                return False
        before = self.view()
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return False
        if size < self.offset:              # rewritten: start over
            self.offset = 0
        if size != self.size:
            self.size = size
            self._read_new()
        for t in self.tasks.values():
            if t["status"] == "running":
                if not process_alive:       # the Claude Code process is gone, and its background work with it
                    t["status"], t["ended"] = "stopped", time.time()
                    t["summary"] = t.get("summary") or "Claude Code exited before it finished"
                    self.lost.append(t)
                elif started and t.get("since") and float(t["since"]) < started - 5:
                    # launched under an earlier process (replaced when the model, the trust level or the
                    # instructions changed, or gone before a restart): it went with that one. Nothing would
                    # ever say so, and the task stayed "running" for good, which held back the handoff.
                    t["status"], t["ended"] = "stopped", time.time()
                    t["summary"] = t.get("summary") or "Claude Code was restarted before it finished"
                    self.lost.append(t)
                elif t["kind"] == "agent":
                    self._agent_now(t)
                elif t["kind"] == "workflow":
                    self._workflow_now(t)
        return self.view() != before

    def _read_new(self) -> None:
        try:
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                data = f.read()
        except OSError:
            return
        end = data.rfind(b"\n")
        if end < 0:
            return
        self.offset += end + 1
        for raw in data[: end + 1].splitlines():
            if b"run_in_background" not in raw and b"toolUseResult" not in raw and b"task-notification" not in raw:
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            self._row(row)

    def _new_launch(self, tid: str, row: dict) -> bool:
        """A launch row starts a task, unless that same launch is already known (an id seen again with a
        later time is a new launch under that id)."""
        t = self.tasks.get(tid)
        return t is None or _ts(row.get("timestamp")) > float(t.get("since") or 0)

    def _row(self, row: dict) -> None:
        content = _content(row)
        text = content if isinstance(content, str) else ""
        if isinstance(content, list):
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and (b.get("input") or {}).get("run_in_background"):
                    inp = b.get("input") or {}
                    kind = "agent" if b.get("name") in ("Agent", "Task") else "command"
                    self.launches[b.get("id")] = {
                        "kind": kind,
                        "description": inp.get("description") or (inp.get("command") or "")[:120] or b.get("name"),
                        "command": inp.get("command") or "",
                        "agent_type": inp.get("subagent_type") or "",
                    }
                elif b.get("type") == "text" and "<task-notification>" in (b.get("text") or ""):
                    text += b.get("text") or ""
                elif b.get("type") == "tool_result":
                    res = row.get("toolUseResult")
                    launch = self.launches.get(b.get("tool_use_id"))
                    if isinstance(res, dict) and res.get("taskType") == "local_workflow" and res.get("taskId"):
                        tid = str(res["taskId"])
                        if self._new_launch(tid, row):      # a workflow: several agents under one task, in its own folder
                            self.tasks[tid] = {"id": tid, "kind": "workflow", "description": str(res.get("workflowName") or "workflow"),
                                               "command": "", "agent_type": "", "status": "running", "since": _ts(row.get("timestamp")),
                                               "ended": None, "summary": "", "doing": "", "steps": 0, "active": None, "output_file": None,
                                               "about": str(res.get("summary") or ""), "run": str(res.get("runId") or ""),
                                               "dir": str(res.get("transcriptDir") or ""), "agents": []}
                    elif launch and isinstance(res, dict):
                        tid = res.get("agentId") if res.get("isAsync") else res.get("backgroundTaskId")
                        if tid and self._new_launch(str(tid), row):
                            body = b.get("content")
                            body = body if isinstance(body, str) else " ".join(x.get("text", "") for x in body or [] if isinstance(x, dict))
                            m = _OUTPUT_FILE.search(body or "")
                            self.tasks[tid] = {"id": tid, **launch, "status": "running", "since": _ts(row.get("timestamp")),
                                               "ended": None, "summary": "", "doing": "", "steps": 0, "active": None,
                                               "output_file": m.group(1).rstrip(".") if m else None}
        if "<task-notification>" in text:
            ids = _NOTE_ID.findall(text)
            status = (_NOTE_STATUS.findall(text) or ["completed"])[0].strip()
            summary = (_NOTE_SUMMARY.findall(text) or [""])[0].strip()
            for tid in ids:
                t = self.tasks.get(tid.strip())
                if t is not None:
                    t["status"] = status
                    t["ended"] = _ts(row.get("timestamp"))
                    t["summary"] = summary

    # ---- an agent's own transcript -------------------------------------------

    def agent_path(self, tid: str) -> str | None:
        if not self.path:
            return None
        p = os.path.join(self.path[:-len(".jsonl")], "subagents", f"agent-{tid}.jsonl")
        return p if os.path.exists(p) else None

    def agent_for_tool(self, tool_use_id: str) -> str | None:
        """The transcript of the agent a Task/Agent call started (one that runs inside the turn too):
        its .meta.json names the call's toolUseId."""
        if not self.path or not tool_use_id:
            return None
        for meta in glob.glob(os.path.join(self.path[:-len(".jsonl")], "subagents", "agent-*.meta.json")):
            try:
                with open(meta, encoding="utf-8") as f:
                    if json.load(f).get("toolUseId") == tool_use_id:
                        p = meta[:-len(".meta.json")] + ".jsonl"
                        return p if os.path.exists(p) else None
            except (OSError, ValueError):
                continue
        return None

    def _agent_now(self, t: dict) -> None:
        p = self.agent_path(t["id"])
        if not p:
            return
        try:
            st = os.stat(p)
        except OSError:
            return
        mtime = st.st_mtime
        stamp = (mtime, st.st_size)      # the size too: two writes can fall into one tick of the file clock
        if t.get("_mtime") == stamp:
            return
        t["_mtime"] = stamp
        t["active"] = mtime
        steps = agent_steps(p, limit=1)
        if steps:
            t["doing"] = steps[-1]["text"]
        t["steps"] = _count_tools(p, t)

    def _workflow_now(self, t: dict) -> None:
        """A running workflow: which of its agents are at work, and what the busiest one is doing."""
        agents = workflow_agents(t.get("dir") or "")
        offs = t.setdefault("_offs", {})
        latest, latest_at, steps = None, 0.0, 0
        for a in agents:
            p = workflow_agent_path(t, a["id"])
            if not p:
                continue
            try:
                mtime = os.path.getmtime(p)
            except OSError:
                continue
            o = offs.setdefault(a["id"], {"steps": 0})
            if o.get("_mtime") != mtime:
                o["_mtime"] = mtime
                o["steps"] = _count_tools(p, o)
            a["steps"] = o["steps"]
            a["active"] = mtime
            steps += o["steps"]
            if a["status"] == "running" and mtime > latest_at:
                latest, latest_at = a, mtime
        t["agents"] = agents
        t["steps"] = steps
        if latest is not None:
            t["active"] = latest_at
            if t.get("_doing_at") != (latest["id"], latest_at):
                t["_doing_at"] = (latest["id"], latest_at)
                last = agent_steps(workflow_agent_path(t, latest["id"]), limit=1)
                on = sum(1 for a in agents if a["status"] == "running")
                t["doing"] = f"{on} agent{'' if on == 1 else 's'} at work · {latest['label']}" + (": " + last[-1]["text"] if last else "")

    # ---- what clients get ------------------------------------------------------

    def view(self) -> list:
        now = time.time()
        running = [t for t in self.tasks.values() if t["status"] == "running"]
        done = [t for t in self.tasks.values() if t["status"] != "running" and (t.get("ended") or 0) > now - FINISHED_FOR]
        done.sort(key=lambda t: t.get("ended") or 0, reverse=True)
        out = []
        for t in sorted(running, key=lambda t: t["since"]) + done[:KEEP_FINISHED]:
            out.append({k: t.get(k) for k in ("id", "kind", "description", "command", "agent_type", "status", "since", "ended",
                                                "summary", "doing", "steps", "active")})
            if t["kind"] == "workflow":
                out[-1]["about"] = t.get("about") or ""
                out[-1]["agents"] = [{k: a.get(k) for k in ("id", "label", "phase", "status", "steps", "active")} for a in t.get("agents") or []]
        return out

    def running(self) -> int:
        return sum(1 for t in self.tasks.values() if t["status"] == "running")


_AGENT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def workflow_agents(folder: str) -> list:
    """The agents of a workflow run, in the order they started, from its journal.jsonl: a "started"
    line opens one (label, phase), a later line with the same agent id (its result) closes it."""
    agents: dict = {}
    try:
        with open(os.path.join(folder, "journal.jsonl"), encoding="utf-8") as f:
            for raw in f:
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                aid = row.get("agentId")
                if not aid or not _AGENT_ID.match(str(aid)):
                    continue
                a = agents.setdefault(aid, {"id": aid, "label": "", "phase": "", "status": "running", "steps": 0, "active": None})
                if row.get("type") == "started":
                    a.update(label=str(row.get("label") or a["label"] or aid), phase=str(row.get("phase") or a["phase"]), status="running")
                else:
                    a["status"] = "failed" if row.get("type") in ("error", "failed") else "completed"
    except OSError:
        pass
    return list(agents.values())


def workflow_agent_path(t: dict, aid: str) -> str | None:
    if not t.get("dir") or not _AGENT_ID.match(str(aid or "")):
        return None
    p = os.path.join(t["dir"], f"agent-{aid}.jsonl")
    return p if os.path.exists(p) else None


def _count_tools(path: str, t: dict) -> int:
    """Tool calls the agent has made so far (read on from where the last count stopped)."""
    off = t.get("_off", 0)
    n = t.get("steps") or 0
    try:
        with open(path, "rb") as f:
            f.seek(off)
            data = f.read()
    except OSError:
        return n
    end = data.rfind(b"\n")
    if end < 0:
        return n
    t["_off"] = off + end + 1
    return n + data[: end + 1].count(b'"type":"tool_use"')


def agent_steps(path: str, limit: int = 20) -> list:
    """The agent's latest steps, oldest first: [{ts, kind: tool|text, text}] from the tail of its transcript."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - TAIL_BYTES))
            data = f.read()
    except OSError:
        return []
    lines = data.splitlines()
    if size > TAIL_BYTES:
        lines = lines[1:]                   # the first line is cut
    steps = []
    for raw in lines:
        if b'"assistant"' not in raw:
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if row.get("type") != "assistant":
            continue
        for b in _content(row) or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                steps.append({"ts": _ts(row.get("timestamp")), "kind": "tool", "text": describe_claude_tool(b.get("name"), b.get("input") or {})[:300]})
            elif b.get("type") == "text" and (b.get("text") or "").strip():
                steps.append({"ts": _ts(row.get("timestamp")), "kind": "text", "text": b["text"].strip()[:600]})
    return steps[-limit:]


def agent_meta(tracker: Tracker, tid: str, path: str | None = None) -> dict:
    p = path or tracker.agent_path(tid)
    if not p:
        return {}
    try:
        with open(p[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ---- an agent's whole workflow ----------------------------------------------------

DETAIL_CHARS = 4000          # a tool call's input, shown when its step is opened
RESULT_CHARS = 3000          # ... and what came back
_workflows: dict = {}        # transcript path -> {"off", "prompt", "steps", "by_id"}


def _clip_mid(text: str, n: int) -> str:
    """Long text cut in the middle, so its start and its end both show."""
    if len(text) <= n:
        return text
    head = n * 2 // 3
    return text[:head] + f"\n… {len(text) - n:,} characters left out …\n" + text[-(n - head):]


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for x in content or []:
        if not isinstance(x, dict):
            continue
        if x.get("type") == "text":
            parts.append(x.get("text") or "")
        elif x.get("type") == "image":
            parts.append("[image]")
        else:
            parts.append(f"[{x.get('type')}]")
    return "\n".join(parts)


def _detail(name: str, inp: dict) -> str:
    """A tool call's input as a person would read it."""
    inp = inp or {}
    if name == "Bash":
        return inp.get("command") or ""
    if name == "Edit":
        return f"{inp.get('file_path', '')}\n--- old\n{inp.get('old_string', '')}\n+++ new\n{inp.get('new_string', '')}"
    if name == "MultiEdit":
        return inp.get("file_path", "") + "".join(f"\n--- old\n{e.get('old_string', '')}\n+++ new\n{e.get('new_string', '')}" for e in inp.get("edits") or [] if isinstance(e, dict))
    if name == "Write":
        return f"{inp.get('file_path', '')}\n{inp.get('content', '')}"
    if name in ("Task", "Agent"):
        return inp.get("prompt") or ""
    if name == "WebFetch":
        return f"{inp.get('url', '')}\n{inp.get('prompt', '')}".strip()
    if name == "TodoWrite":
        mark = {"completed": "[x]", "in_progress": "[~]"}
        return "\n".join(f"{mark.get(t.get('status'), '[ ]')} {t.get('content', '')}" for t in inp.get("todos") or [] if isinstance(t, dict))
    return json.dumps(inp, indent=1, ensure_ascii=False)


def agent_workflow(path: str) -> dict:
    """Everything an agent has done, oldest first: the prompt it was given, then every note it wrote,
    every tool call with its input and what came back. Read on from where the last read stopped."""
    wf = _workflows.get(path)
    if wf is None:
        if len(_workflows) > 24:
            _workflows.pop(next(iter(_workflows)))
        wf = _workflows[path] = {"off": 0, "prompt": "", "steps": [], "by_id": {}}
    try:
        if os.path.getsize(path) < wf["off"]:
            wf.update(off=0, prompt="", steps=[], by_id={})
        with open(path, "rb") as f:
            f.seek(wf["off"])
            data = f.read()
    except OSError:
        return wf
    end = data.rfind(b"\n")
    if end < 0:
        return wf
    wf["off"] += end + 1
    steps = wf["steps"]
    for raw in data[: end + 1].splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        ts = _ts(row.get("timestamp"))
        content = _content(row)
        if row.get("type") == "user":
            if isinstance(content, str):
                if not wf["prompt"] and not steps:
                    wf["prompt"] = _clip_mid(content, 12000)
                continue
            for b in content or []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_result":
                    i = wf["by_id"].pop(b.get("tool_use_id"), None)
                    if i is None:
                        continue
                    text = _result_text(b.get("content"))
                    steps[i].update(done=ts, error=bool(b.get("is_error")), size=len(text), result=_clip_mid(text, RESULT_CHARS))
                elif b.get("type") == "text" and not wf["prompt"] and not steps:
                    wf["prompt"] = _clip_mid(b.get("text") or "", 12000)
        elif row.get("type") == "assistant":
            for b in content or []:
                if not isinstance(b, dict):
                    continue
                kind = b.get("type")
                if kind == "tool_use":
                    name = b.get("name") or "tool"
                    inp = b.get("input") or {}
                    wf["by_id"][b.get("id")] = len(steps)
                    steps.append({"i": len(steps), "ts": ts, "kind": "tool", "name": name,
                                  "text": describe_claude_tool(name, inp)[:300], "detail": _clip_mid(_detail(name, inp), DETAIL_CHARS)})
                elif kind == "text" and (b.get("text") or "").strip():
                    steps.append({"i": len(steps), "ts": ts, "kind": "text", "text": b["text"].strip()[:8000]})
                elif kind == "thinking" and (b.get("thinking") or "").strip():
                    steps.append({"i": len(steps), "ts": ts, "kind": "thinking", "text": _clip_mid(b["thinking"].strip(), DETAIL_CHARS)})
    return wf


def command_output(path: str | None, limit: int = 16 * 1024) -> str:
    """The end of a backgrounded command's output file."""
    if not path:
        return ""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - limit))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""
