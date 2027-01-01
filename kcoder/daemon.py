"""kcoderd - the kcoder session daemon.

Owns every chat session, runs them concurrently, persists them to disk, and
streams their events to clients (the terminal CLI and the web app) over a
token-authenticated WebSocket bound to 127.0.0.1.

Wire protocol (JSON text frames):

  client -> daemon   {"type": <request>, "id": <n>, ...}
  daemon -> client   {"type": "reply", "id": <n>, "ok": true, ...}
                     {"type": "reply", "id": <n>, "ok": false, "error": "..."}
                     {"type": "event", "sid": <session>, "seq": <n>, "ev": {...}}
                     {"type": "sessions", "sessions": [<meta>, ...], "stats": {...}}
                     {"type": "chats", "chats": [<meta>, ...], "projects": [...]}
                     {"type": "shell", "sid": ..., "data": <base64>}   (phase 6)

The first frame a client sends must be {"type": "auth", "token": "..."}.

A "chat" is any session on disk (active or archived); a "session" is a chat
with a running engine. Archived chats are resumed on demand.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import collections
import datetime as dt
import hashlib
import http
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from types import SimpleNamespace

from websockets.asyncio.server import serve, unix_serve
from websockets.datastructures import Headers
from websockets.http11 import Response

from . import __version__, auth, chatlog, compat, conditions, config, identity, paths, pricing, projects, repos, setup, stats, updater
from . import checkpoints, hooks, review, routing
from . import app as appmod
from . import pr as prmod
from . import preview as previewmod
from . import phone as phonemod
from . import awake as awakemod
from . import bgtasks as bgmod
from . import storage as storagemod
from . import fanout as fanoutmod
from . import browser as browsermod
from . import schedules as schedmod
from . import business as bizmod
from . import signals as sigmod
from . import proof as proofmod
from . import wtenv as wtenvmod
from . import peers as peersmod
from . import triggers as trigmod
from . import secrets as secretsmod
from . import tasks as tasksmod
from . import uninstall as uninstaller
from . import worktree as wt
from . import jobs as jobsmod
from . import accounts as accountsmod
from . import notices as noticesmod
from . import rules as rulesmod
from . import issues as issuesmod
from . import brief as briefmod
from . import quota as quotamod
from . import deploys as deploysmod
from . import wrapped as wrappedmod
from . import recap as recapmod
from . import search as searchmod
from . import providers as providersmod
from .providers import close_all_claude, plan_usage as providers_plan_usage, claude_auth as providers_claude_auth
from .errors import RequestError
from .engine import DEFAULT_COMPACT_AT, TRUST_LEVELS, Engine, EngineBusy
from .providers import PROVIDERS, supports_images

log = logging.getLogger("kcoderd")

EVENT_TAIL = 2000          # events kept in memory per session for replay
PERSISTED_EVENTS = {       # streamed text deltas are rebuilt from assistant_end
    "turn_start", "assistant_start", "assistant_end", "usage", "tool_call",
    "approval_request", "approval_result", "tool_result", "notice", "info",
    "error", "status", "turn_end", "user", "system", "retry", "compaction_start",
    "compaction", "history_reset", "queue", "git", "fallback", "job", "handoff", "handoff_start", "shot",
}
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
mimetypes.add_type("application/manifest+json", ".webmanifest")


def _today() -> str:
    return dt.date.today().strftime("%Y-%m-%d")


def _atomic_write(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


# ----------------------------------------------------------------------
# sessions
# ----------------------------------------------------------------------

class Session:
    def __init__(self, manager: "Manager", meta: dict, engine: Engine):
        self.manager = manager
        self.id: str = meta["id"]
        self.meta = meta
        self.engine = engine
        self.seq = int(meta.get("seq", 0))
        self.events: collections.deque = collections.deque(maxlen=EVENT_TAIL)
        self.dir = session_dir(self.id)
        self._events_file = None
        self.shell = None   # phase 6: attached pty
        engine.sid = self.id          # for the connector-approval hook's command line
        engine.background_busy = lambda: self.bg.running() > 0   # a handoff would end that work: it waits
        self.pending_review = None
        self.jobs: dict = {}          # background jobs (kcoder.jobs.Job) by id   # a push/commit waiting for approval: {rid, kind, trees, description, ts, future}
        self.preview = None  # running dev server (kcoder.preview.Preview)
        self.bg = bgmod.Tracker()   # agents and commands Claude Code left running in the background (_bgtasks_loop)
        self.proof_calls: dict = {}   # check commands in flight, by tool call id (proof.py)
        self.closed = False         # archived or deleted: nothing that ends later (a job, a thread) may write it back to disk

    def background_work(self) -> int:
        """Things still running in the background: Claude Code's agents, commands and workflows, and kcoder jobs."""
        return self.bg.running() + sum(1 for j in self.jobs.values() if j.status == "running")

    @property
    def meta_path(self) -> str:
        return os.path.join(self.dir, "meta.json")

    def snapshot(self) -> dict:
        """Public view of the session, sent to clients."""
        m = dict(self.meta)
        m["status"] = "paused" if (self.meta.get("interrupted") and self.engine.status == "idle") else self.engine.status
        if self.pending_review:
            m["status"] = "waiting"
        m["pending_review"] = {k: self.pending_review[k] for k in ("rid", "kind", "description")} if self.pending_review else None
        m["jobs"] = jobsmod.jobs_info(self) if self.jobs else [j for j in (self.meta.get("jobs") or []) if j.get("status") in ("running", "stopping", "lost")][-5:]
        m["model"] = self.engine.model
        m["doing"] = list(dict(self.engine.open_tools).values()) if self.engine.busy else []   # copied: the turn thread writes it
        m["turn_started_at"] = self.engine.turn_started_at if self.engine.busy else None
        m["bg_tasks"] = self.bg.view() if self.engine.provider.kind == "claude" else []
        m["cwd"] = self.engine.cwd
        m["trust"] = self.engine.trust
        m["account"] = getattr(self.engine, "claude_account", None) or accountsmod.DEFAULT   # which Claude account it runs on
        m["auto_approve"] = self.engine.auto_approve
        m["pending_approval"] = self.engine.pending_approval() or (self.pending_review["rid"] if self.pending_review else None)
        m["seq"] = self.seq
        m["context_tokens"] = self.engine.last_input_tokens
        m["compact_at"] = self.engine.compact_at
        m["messages"] = len(self.engine.messages)
        m["archived"] = False
        m["queue"] = list(self.meta.get("queue") or [])
        m["shell"] = self.shell is not None
        m["plan"] = self.engine.provider.kind == "claude"
        m["plan_share"] = self.meta.get("plan_share")
        m["plan_cap"] = self.meta.get("plan_cap") or 0
        m["plan_capped"] = plan_capped(self.meta) is not None
        m["issue"] = self.meta.get("issue")
        info = self.meta.get("worktree")
        m["worktree_attached"] = bool(info and wt.is_attached(info))
        root = (self.meta.get("project") or {}).get("path") or self.engine.cwd
        m["instructions"] = [os.path.basename(p) for p in projects.instruction_files(root)]
        m["rules"] = len(rulesmod.load(root, self.engine.cwd))
        m["review_policy"] = self.manager.cfg.get("review_required", "push")
        m["active_model"] = self.engine.active_label()
        m["fallback"] = self.meta.get("fallback")
        m["preview"] = self.preview.info() if self.preview is not None else None
        tab = browsermod.chrome.tabs.get(self.id)
        m["browser"] = {"url": tab.url, "title": tab.title} if tab is not None else None
        m["deploy"] = self.manager.deploy_summary(root)
        m["proven"] = proofmod.verdict(self.meta)      # what stands behind its "done": a check on exactly these files, or not
        m["overlap"] = peersmod.overlaps(self.manager, self)      # files another session of this repository changed too
        m["peer_notes"] = len(self.meta.get("peer_notes") or [])
        return m

    def save_meta(self) -> None:
        if self.closed:
            return
        os.makedirs(self.dir, exist_ok=True)
        data = self.snapshot()
        _atomic_write(self.meta_path, json.dumps(data, indent=2))
        self.manager.chats[self.id] = data

    def save_messages(self) -> None:
        if self.closed:
            return
        os.makedirs(self.dir, exist_ok=True)
        _atomic_write(os.path.join(self.dir, "messages.json"), json.dumps(self.engine.messages))

    def append_event(self, event: dict) -> None:
        if event["t"] not in PERSISTED_EVENTS or self.closed:
            return
        os.makedirs(self.dir, exist_ok=True)
        if self._events_file is None:
            self._events_file = open(os.path.join(self.dir, "events.jsonl"), "a", encoding="utf-8")
        self._events_file.write(json.dumps(event) + "\n")
        self._events_file.flush()

    def rewrite_events(self, events: list) -> None:
        """Replace the persisted event log (after an edit truncates history)."""
        self.close_files()
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, "events.jsonl"), "w", encoding="utf-8") as f:
            for e in events:
                if e["t"] in PERSISTED_EVENTS:
                    f.write(json.dumps(e) + "\n")
        self.events.clear()
        self.events.extend(events)

    def close_files(self) -> None:
        if self._events_file is not None:
            self._events_file.close()
            self._events_file = None

    def all_events(self) -> list:
        return load_events(self.dir, 1_000_000)


def plan_capped(meta: dict) -> tuple | None:
    """(used, cap) when a session has reached its own cap on the weekly plan limit, else None.

    The cap is a fraction of the weekly limit (meta `plan_cap`, set with /cap); what the session used
    is its share of the weekly windows that have not reset yet (the largest, when Claude Code reports
    several weekly limits)."""
    try:
        cap = float(meta.get("plan_cap") or 0)
    except (TypeError, ValueError):
        cap = 0
    if cap <= 0:
        return None
    share = meta.get("plan_share") or {}
    windows = share.get("window") or {}
    now = time.time()
    used = 0.0
    for k, v in share.items():
        if not k.startswith("seven_day") or not isinstance(v, (int, float)):
            continue
        if windows.get(k) and float(windows[k]) < now:
            continue                   # that week is over: its share no longer counts
        used = max(used, float(v))
    return (used, cap) if used >= cap else None


def session_dir(sid: str) -> str:
    return os.path.join(paths.SESSIONS_DIR, sid)


_handoff_cache: dict = {}     # sid -> (mtime, size, [handoff events])


def handoff_list(sid: str | None = None) -> list:
    """The handoff events of every session (or of one, either end of its
    handoff), newest first: {ts, from, from_name, to, name, tokens, summary}.
    A session's events are scanned again only when its file changed."""
    try:
        sids = os.listdir(paths.SESSIONS_DIR)
    except OSError:
        return []
    out = []
    for s in sids:
        path = os.path.join(paths.SESSIONS_DIR, s, "events.jsonl")
        try:
            st = os.stat(path)
        except OSError:
            continue
        hit = _handoff_cache.get(s)
        if not hit or hit[0] != st.st_mtime or hit[1] != st.st_size:
            found = []
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if '"t": "handoff"' not in line:
                            continue
                        try:
                            e = json.loads(line)
                        except ValueError:
                            continue
                        if e.get("t") == "handoff" and e.get("summary"):
                            found.append(e)
            except OSError:
                continue
            name = ""
            try:
                with open(os.path.join(paths.SESSIONS_DIR, s, "meta.json"), "r", encoding="utf-8") as f:
                    name = json.load(f).get("name") or ""
            except (OSError, ValueError):
                pass
            hit = (st.st_mtime, st.st_size, [{"ts": e.get("ts"), "from": s, "from_name": name, "to": e.get("to"), "name": e.get("name") or "",
                                              "tokens": e.get("tokens"), "summary": e.get("summary")} for e in found])
            _handoff_cache[s] = hit
        out.extend(h for h in hit[2] if not sid or sid in (h["from"], h["to"]))
    out.sort(key=lambda h: -float(h.get("ts") or 0))
    return out


def load_events(sdir: str, limit: int) -> list:
    path = os.path.join(sdir, "events.jsonl")
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = collections.deque(f, maxlen=limit)
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def load_messages(sdir: str) -> list:
    try:
        with open(os.path.join(sdir, "messages.json"), "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


class Client:
    def __init__(self, ws):
        self.ws = ws
        self.subs: set = set()
        self.all = False
        self.phone = False      # connected through the phone relay
        self.focused = False    # its window is in front (the app says so): a toast there is enough
        self.queue: asyncio.Queue = asyncio.Queue()

    def wants(self, sid: str) -> bool:
        return self.all or sid in self.subs


class Manager:
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.sessions: dict[str, Session] = {}   # active (engine loaded)
        self.chats: dict[str, dict] = {}         # every chat's meta, incl. archived
        self._held_names: set = set()            # names of sessions being created (create_async)
        self._archiving: set = set()             # chats whose worktree is being freed right now (archive_async)
        self.clients: set[Client] = set()
        self._cond_wake = asyncio.Event()   # set by a conditions settings change; the loop refreshes at once
        self._cond_at = 0.0
        self.stop = asyncio.Event()
        self._usage_file = None
        self.today = {"date": _today(), "input": 0, "output": 0, "cost": 0.0, "calls": 0}
        self.cfg = {}
        self.restarting = False
        self.tasks = tasksmod.TaskQueue()
        self.schedules = schedmod.Schedules()
        self.business = bizmod.Businesses()
        self.signals = sigmod.Signals()        # what each project's own services say (errors, money, uptime)
        self.triggers = trigmod.Triggers()     # hooks, and what already started work by itself
        self.desk = noticesmod.Desk(appmod.desktop_notify)     # Notification Center: once, in batches, never from a test
        self.phone: phonemod.Phone | None = None   # set in main once the token and the listener exist
        self.awake: dict = {"supported": False, "mode": "off", "held": False}   # keep awake with the lid closed (awake.py), refreshed by _awake_loop
        self._awake_wake = asyncio.Event()

    # -- lifecycle -----------------------------------------------------

    def load_from_disk(self) -> None:
        paths.ensure_data_dir()
        self.cfg = config.load()
        self._load_today()
        failed = 0
        for sid in sorted(os.listdir(paths.SESSIONS_DIR)):
            sdir = session_dir(sid)
            meta_path = os.path.join(sdir, "meta.json")
            if not os.path.isfile(meta_path) or sid in self.chats:
                continue
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                meta.setdefault("id", sid)
                if meta.get("deleted"):
                    continue
                if meta.get("closed"):          # v0.2 field
                    meta["archived"] = True
                if "project" not in meta:
                    meta["project"] = projects.project_info(projects.project_root(meta.get("cwd", os.getcwd())))
                if meta.get("archived"):
                    meta["status"] = "archived"
                    self.chats[sid] = meta
                    continue
                messages = load_messages(sdir)
                was_busy = meta.get("status") in ("working", "waiting", "paused") or bool(meta.get("interrupted"))
                resume_text = None
                if messages and chatlog.is_user_turn(messages[-1]):
                    # the daemon died mid-turn: the last user message never got
                    # an answer. Never re-run it silently - offer a resume.
                    resume_text = chatlog.user_text(messages.pop())
                    was_busy = True
                orphan = meta.pop("turn_pid", None)
                owner = meta.pop("turn_daemon", None)
                if orphan and _turn_owner_alive(owner):
                    # another kcoderd (a test instance, or one we are replacing) is still running
                    # that turn: it is not an orphan, leave it alone
                    log.info("turn process %d of %s belongs to running kcoderd %s; not touching it", int(orphan), meta.get("name"), owner)
                elif orphan:
                    self._kill_orphan(int(orphan), meta.get("name"))
                info = meta.get("worktree")
                back = False
                if info and not wt.is_attached(info):
                    try:
                        meta["worktree"] = wt.reattach_worktree(info)
                        meta["cwd"] = info["path"]
                        meta.pop("wtenv", None)
                        back = True
                    except wt.GitError as exc:
                        log.warning("session %s: worktree not reattached: %s", sid, exc)
                        if not os.path.isdir(meta.get("cwd") or ""):
                            meta["cwd"] = info.get("root") if os.path.isdir(info.get("root") or "") else os.path.expanduser("~")
                session = self._build_session(meta, messages)
                self._install_hooks(session.meta)
                if back:
                    self.sessions[sid] = session
                    self.wtenv_up(session)
                try:       # jobs the last kcoderd left running carry on; the ones that ended meanwhile report now
                    kept = jobsmod.adopt(self, session)
                    if kept:
                        log.info("session %s: picked up %d background job(s)", sid, kept)
                except Exception as exc:  # noqa: BLE001
                    log.warning("session %s: could not pick up its jobs: %s", sid, exc)
                    jobsmod.mark_lost(session.meta)
                session.events.extend(load_events(sdir, EVENT_TAIL))
                if was_busy:
                    session.meta["interrupted"] = True
                    session.meta["resume_text"] = resume_text or session.meta.get("resume_text")
                    if not session.meta.get("paused_noted"):
                        self._record(session, {
                            "t": "system", "ts": time.time(), "kind": "interrupted",
                            "text": "kcoderd restarted while this session was working; the unfinished "
                                    "turn was not re-run. It is paused - resume to send it again.",
                        })
                        session.meta["paused_noted"] = True
                    session.save_messages()
                session.save_meta()
                log.info("loaded session %s (%s) in %s", sid, meta.get("name"), meta.get("cwd"))
            except Exception as exc:  # noqa: BLE001 - one bad session must not stop the daemon
                failed += 1
                log.exception("failed to load session %s: %s", sid, exc)
        # A session that did not load is in no list at all until the next start. The usual cause passes by
        # itself (Claude Code replacing its own binary for a second or two as kcoderd starts), so try again.
        tries = getattr(self, "_load_tries", 0)
        if failed and tries < 5:
            self._load_tries = tries + 1

            def again():
                before = len(self.sessions)
                self.load_from_disk()
                if len(self.sessions) != before:
                    self.broadcast_sessions()
                    self.broadcast_chats()
            try:
                self.loop.call_later(5 * (tries + 1), again)
            except Exception:  # noqa: BLE001
                pass

    def start_backfill(self) -> None:
        """Fill usage/commit history from session logs so stats never start at zero."""
        def run():
            try:
                if identity.account():
                    identity.ensure_credential_helper()
            except Exception as exc:  # noqa: BLE001
                log.warning("git credential setup failed: %s", exc)
            try:
                stats.backfill_all()
            except Exception as exc:  # noqa: BLE001
                log.warning("stats backfill failed: %s", exc)
            self._hdr_at = 0
        threading.Thread(target=run, name="stats-backfill", daemon=True).start()

    def _load_today(self) -> None:
        """Sum today's calls from usage.jsonl so fleet stats survive restarts."""
        today = _today()
        self.today = {"date": today, "input": 0, "output": 0, "cost": 0.0, "calls": 0}
        try:
            with open(paths.USAGE_LOG_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if row.get("date") != today:
                        continue
                    self.today["input"] += int(row.get("input", 0))
                    self.today["output"] += int(row.get("output", 0))
                    self.today["cost"] += float(row.get("cost", 0.0))
                    self.today["calls"] += 1
        except FileNotFoundError:
            pass

    def daily_cap(self) -> float:
        try:
            return float(self.cfg.get("daily_cap_usd") or 0)
        except (TypeError, ValueError):
            return 0.0

    def cap_reached(self) -> bool:
        cap = self.daily_cap()
        if self.today["date"] != _today():
            self._load_today()
        return cap > 0 and self.today["cost"] >= cap

    def _header_stats(self) -> dict:
        now = time.time()
        if now - getattr(self, "_hdr_at", 0) > 5:
            try:
                self._hdr = stats.header_stats()
            except Exception as exc:  # noqa: BLE001
                log.warning("header stats failed: %s", exc)
                self._hdr = {}
            self._hdr_at = now
        return getattr(self, "_hdr", {})

    def stats(self) -> dict:
        if self.today["date"] != _today():
            self._load_today()
        by_status = collections.Counter(s.engine.status for s in self.sessions.values())
        pending = [
            {"sid": s.id, "name": s.meta["name"], "rid": s.engine.pending_approval() or s.pending_review["rid"]}
            for s in self.sessions.values() if s.engine.pending_approval() or s.pending_review
        ]
        return {
            "sessions": len(self.sessions),
            "chats": len(self.chats),
            "working": by_status.get("working", 0),
            "waiting": by_status.get("waiting", 0),
            "idle": by_status.get("idle", 0),
            "error": by_status.get("error", 0),
            "pending_approvals": pending,
            "phone": {"enabled": bool(self.phone and self.phone.enabled()), "connected": bool(self.phone and self.phone.connected), "phones": self.phone.phones if self.phone else 0},
            "awake": {k: self.awake.get(k) for k in ("supported", "mode", "held", "ac", "pct", "battery")},
            "today": dict(self.today),
            **self._header_stats(),
            "daily_cap_usd": self.daily_cap(),
            "cap_reached": self.cap_reached(),
            "quota": self._quota_summary(),
            "quotas": self._quota_summaries(),
            "version": __version__,
            "update": self._update_summary(),
            "restarting": self.restarting,
            "tasks": {"paused": self.tasks.paused, "counts": self.tasks.summary()["counts"],
                      "max_concurrent": self.cfg.get("max_concurrent", 3)},
        }

    # ---- deploy status per repo (kcoder/deploys.py): read-only, polled, refreshed after turns ----
    def deploy_entry(self, root: str | None) -> dict | None:
        if not root:
            return None
        cache = getattr(self, "_deploys", None)
        if cache is None:
            cache = self._deploys = deploysmod.all_entries()
        return cache.get(root)

    def deploy_summary(self, root: str | None) -> dict | None:
        """The short form for panes and sidebar rows: state, time, one line per target."""
        e = self.deploy_entry(root)
        if not e or not e.get("targets"):
            return None
        return {"state": e.get("state"), "at": e.get("at"), "checked": e.get("checked"), "root": root,
                "targets": [{"provider": t["provider"], "kind": t.get("kind"), "name": t.get("name"), "state": t["status"].get("state"),
                             "at": t["status"].get("at"), "detail": t["status"].get("detail"), "url": t["status"].get("url"), "dashboard": t["status"].get("dashboard"),
                             "domains": t.get("domains") or []} for t in e["targets"]]}

    def folder_deploys(self, folder: str, check: bool = True) -> dict | None:
        """One line for a business's project: every deploy target in the folder and one step inside it.
        Read from what the deploy loop last saw; a folder never asked about is asked soon."""
        targets, checked = [], None
        for root in deploysmod.folders_with_targets(folder):
            s = self.deploy_summary(root)
            if s is None:
                if check and self.deploy_entry(root) is None:
                    self.deploy_soon(root, 1.0)
                continue
            targets += s["targets"]
            checked = max(checked or 0, s.get("checked") or 0) or None
        if not targets:
            return None
        states = [t.get("state") for t in targets]
        state = next((x for x in ("failed", "building", "live", "error") if x in states), "none")
        return {"state": state, "at": max((t.get("at") or 0 for t in targets), default=0) or None, "checked": checked, "targets": targets}

    def deploy_roots(self) -> list:
        roots = []
        for m in list(self.chats.values()):
            if m.get("archived") and m["id"] not in self.sessions:
                continue
            root = (m.get("project") or {}).get("path")
            if root and root not in roots and os.path.isdir(root) and deploysmod.has_targets(root):
                roots.append(root)
        for b in list(self.business.items):      # a business's projects, with or without a session open in them
            for folder in b.get("folders") or []:
                for root in deploysmod.folders_with_targets(folder):
                    if root not in roots:
                        roots.append(root)
        return roots

    def deploy_refresh(self, root: str) -> dict:
        """Runs in a worker thread: ask the CLIs, note state changes on the repo's sessions."""
        before = self.deploy_entry(root) or {}
        entry = deploysmod.refresh(root)
        self._deploys[root] = entry
        self.loop.call_soon_threadsafe(self._deploy_changed, root, before, entry)
        return entry

    def _deploy_changed(self, root: str, before: dict, entry: dict) -> None:
        old = {t["name"]: t["status"].get("state") for t in before.get("targets") or []}
        changed = [t for t in entry.get("targets") or [] if old.get(t["name"]) != t["status"].get("state")]
        if changed:
            for s in self.sessions.values():
                if ((s.meta.get("project") or {}).get("path")) == root:
                    for t in changed:
                        self._record(s, {"t": "git", "ts": time.time(), "kind": "deploy",
                                         "text": f"deploy: {t['provider']} {t.get('kind') or ''} {t['name']} is {t['status'].get('state')}" + (f" · {t['status'].get('detail')}" if t["status"].get("detail") else "")})
            for t in changed:
                if t["status"].get("state") == "failed":
                    self.notify(f"{os.path.basename(root)}: deploy failed", f"{t['provider']} {t['name']}: {t['status'].get('detail') or ''}")
                    biz = next((b for b in self.business.items if root in (b.get("folders") or []) and (b.get("auto") or {}).get("deploy")), None)
                    if biz:
                        self.loop.create_task(self.deploy_failed(biz, root, t))
        self.broadcast_sessions()
        self.broadcast_chats()

    def deploy_soon(self, root: str, delay: float = 45.0) -> None:
        """After a turn in a repo with deploy targets: check again shortly (a push usually starts a build)."""
        pending = self.__dict__.setdefault("_deploy_timers", {})
        if root in pending:
            return
        def fire():
            pending.pop(root, None)
            self.loop.run_in_executor(None, self.deploy_refresh, root)
        pending[root] = self.loop.call_later(delay, fire)

    def _quota_summary(self, account: str | None = None) -> dict:
        """The weekly meter for the status bar (the daily series stays out of the sessions frame)."""
        try:
            st = quotamod.status(self.cfg, account=account)
        except Exception as exc:  # noqa: BLE001
            log.warning("quota status failed: %s", exc)
            return {"source": "none"}
        st.pop("daily", None)
        return st

    def _quota_summaries(self) -> dict:
        """The same meter for every added Claude account a live session runs on: each account has its
        own week, and the status bar shows the one of the session in front."""
        out = {}
        for s in self.sessions.values():
            acct = getattr(s.engine, "claude_account", None)
            if acct and acct not in out:
                out[acct] = self._quota_summary(acct)
        return out

    def _quota_warn(self, account: str | None = None) -> None:
        """After usage or a plan report: say so once per window at 75% and 90%, for the account it was on."""
        try:
            quotamod.invalidate()
            msg = quotamod.check_warnings(quotamod.status(self.cfg, fresh=True, account=account))
        except Exception as exc:  # noqa: BLE001
            log.warning("quota warning failed: %s", exc)
            return
        if msg:
            title = "Weekly plan limit"
            if account:
                try:
                    who = providers_claude_auth(account=account).get("email") or account
                except Exception:  # noqa: BLE001
                    who = account
                title += f" · {who}"
            self.notify(title, msg)

    def _update_summary(self) -> dict:
        now = time.time()
        if now - getattr(self, "_upd_at", 0) > 5:
            try:
                self._upd = updater.status_summary()
            except Exception as exc:  # noqa: BLE001
                log.warning("update status failed: %s", exc)
                self._upd = {}
            self._upd_at = now
        return getattr(self, "_upd", {})

    def all_idle(self) -> bool:
        return not any(s.engine.busy for s in self.sessions.values())

    def clients_idle(self) -> bool:
        return not any(s.engine.pending_approval() for s in self.sessions.values())

    def busy_names(self) -> list:
        return [s.meta["name"] for s in self.sessions.values() if s.engine.busy]

    def start_job(self, session: Session, cmd: str, name: str = "") -> dict:
        jid = int(session.meta.get("job_seq") or 0) + 1
        session.meta["job_seq"] = jid
        env = dict(os.environ)
        try:
            env.update(identity.git_env())
        except Exception:  # noqa: BLE001
            pass
        env.update({k: str(v) for k, v in (getattr(session.engine, "extra_env", None) or {}).items()})      # the worktree's own ports and settings
        env.update(KCODER_SESSION=session.id, KCODER_DATA_DIR=paths.DATA_DIR, KCODER_PORT=str(paths.DEFAULT_PORT), FORCE_COLOR="0", CI="1")
        env.pop("KCODER_SOCKET", None)
        job = jobsmod.Job(self, session, jid, cmd, name, session.engine.cwd, env)
        job.start()
        session.jobs[jid] = job
        session.meta["jobs"] = jobsmod.jobs_info(session)
        session.save_meta()
        self._record(session, {"t": "job", "ts": time.time(), "id": jid, "name": job.name, "cmd": cmd, "status": "running",
                               "text": f"job {jid} started: {job.name}"})
        self.broadcast_sessions()
        return job.info()

    def on_job_end(self, session: Session, job) -> None:
        """Runs on the event loop when a job's process exits."""
        if session.closed or self.sessions.get(session.id) is not session:
            # its session was archived or deleted meanwhile: nothing here may bring it back. An archived
            # chat keeps the job's end in its saved list; that is all.
            for fut in job.waiters:
                if not fut.done():
                    fut.set_result(True)
            job.waiters = []
            meta = self.chats.get(session.id)
            if meta is not None and meta.get("archived") and os.path.isdir(session.dir):
                meta["jobs"] = jobsmod.jobs_info(session)
                try:
                    _atomic_write(os.path.join(session.dir, "meta.json"), json.dumps(meta, indent=2))
                except OSError:
                    pass
            return
        session.meta["jobs"] = jobsmod.jobs_info(session)
        session.save_meta()
        self.broadcast_sessions()      # the background tab lists every job by its snapshot
        secs = round((job.ended or time.time()) - job.started)
        tail = job.tail_text(40)
        if getattr(job, "wtenv", False) and isinstance(session.meta.get("wtenv"), dict):      # the worktree's setup command ended
            rec = session.meta["wtenv"]
            rec["state"] = "done" if job.exit == 0 else "failed"
            session.engine.env_note = self._wtenv_note(rec)
            if job.exit != 0:
                self._record(session, {"t": "notice", "ts": time.time(), "text": f"the worktree's setup failed (exit {job.exit}): {tail[-400:]}"})
            session.save_meta()
        own = bool(getattr(job, "proof_own", False))
        if (own or proofmod.check_kind(job.cmd)) and job.status != "stopped" and job.exit is not None:
            self.loop.run_in_executor(None, self.proof_check, session, job.cmd, job.exit == 0, None, job.exit, own)
        self._record(session, {"t": "job", "ts": time.time(), "id": job.id, "name": job.name, "cmd": job.cmd, "status": job.status,
                               "exit": job.exit, "seconds": secs, "text": f"job {job.id} {job.status}: {job.name} (exit {job.exit}, {secs}s)"})
        for fut in job.waiters:
            if not fut.done():
                fut.set_result(True)
        job.waiters = []
        if job.notify:
            how = "ended without an exit code (it was killed, or the machine restarted)" if job.status == "lost" else f"{job.status} with exit code {job.exit}"
            text = (f"Background job {job.id} ({job.name}) {how} after {secs}s. "
                    f"Last lines of its output:\n```\n{tail[-3000:]}\n```\nFull log: {job.log_path}")
            if session.engine.busy:
                session.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
            else:
                try:
                    self.record_user(session, text, [])
                    session.engine.send(text, [])
                except EngineBusy:
                    session.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
            session.save_meta()
        if job.status != "done":
            # a job the session is told about is the session's to deal with: a toast is enough
            self.notify(f"{session.meta['name']}: job {job.status}", f"{job.name} (exit {job.exit})", session.id,
                        desk=job.status == "failed" and not job.notify)
        self.broadcast_sessions()

    def resolve_review(self, session: Session, approved: bool, reason: str = "") -> None:
        """Answer a push/commit waiting for review (from the inbox, the pane,
        the phone, or the changes view's approve). Records the trees as
        reviewed when approved; if the git hook has already given up waiting,
        tells the session to try again (or that it was declined)."""
        pr = session.pending_review
        if not pr:
            return
        session.pending_review = None
        verb = pr["kind"]
        if approved:
            for tree in pr["trees"]:
                review.approve_tree(session.dir, tree)
            if pr.get("trees"):
                session.meta["needs_review"] = False
            if verb == "connector" and pr.get("key"):
                grants = [g for g in (session.meta.get("tool_grants") or []) if float(g.get("until") or 0) > time.time()]
                grants.append({"key": pr["key"], "until": time.time() + 600, "description": pr["description"][:200]})
                session.meta["tool_grants"] = grants[-20:]
        self._record(session, {"t": "approval_result", "ts": time.time(), "id": pr["rid"], "approved": bool(approved)})
        self._record(session, {"t": "system", "ts": time.time(), "text": (f"{pr['description'].split(' (')[0][:120]}: " if pr.get("name") == "browser" else f"connector: {pr['description'][:120]} " if verb == "connector" else f"review: {verb} ") + ('approved' if approved else 'declined') + (f" ({reason})" if reason else "")})
        fut = pr.get("future")
        if fut is not None and not fut.done():
            fut.set_result({"approved": bool(approved), "reason": reason})
        else:
            # the hook stopped waiting: close the loop with a message to the session
            if verb == "connector":
                if pr.get("name") == "browser":
                    site = pr["description"].split(" (")[0].replace("Browser: open ", "")
                    text = (f"The user approved {site} for this session's browser. Open it again now; it goes through without asking." if approved
                            else f"The user declined opening {site} in the session browser{(': ' + reason) if reason else ''}. Do not retry; ask what they would like instead.")
                else:
                  text = (f"Your connector request ({pr['description'][:200]}) was approved in kcoder. Do it again now; it will go through without asking." if approved
                          else f"Your connector request ({pr['description'][:200]}) was declined in kcoder{(': ' + reason) if reason else ''}. Do not retry it; ask what the user would like instead.")
            else:
                text = (f"Your git {verb} was approved in kcoder. Run the same git {verb} again now." if approved
                        else f"Your git {verb} was declined in kcoder{(': ' + reason) if reason else ''}. Do not {verb}; ask what should change.")
            if session.engine.busy:
                session.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
            else:
                try:
                    self.record_user(session, text, [])
                    session.engine.send(text, [])
                except EngineBusy:
                    session.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
        session.save_meta()
        self.broadcast_sessions()

    def _kill_orphan(self, pid: int, name: str | None = None) -> None:
        """A turn's subprocess (the claude CLI or a shell) that outlived the
        previous daemon. Kill it so it cannot keep editing files unattended."""
        if not _pid_alive(pid):
            return
        try:
            if compat.WINDOWS:
                cmd = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                     text=True, timeout=5).stdout.lower()
            else:
                cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            cmd = ""
        if not any(k in cmd for k in ("claude", "kcoder", "/bin/sh", "bash", "zsh", "node.exe", "python")):
            log.warning("pid %d (noted for %s) is now %r; not touching it", pid, name, cmd.strip()[:60])
            return
        log.warning("killing orphaned turn process %d of %s: %s", pid, name, cmd.strip()[:80])
        for force in (False, True):
            compat.kill_tree(pid, force=force)
            for _ in range(20):
                if not _pid_alive(pid):
                    return
                time.sleep(0.1)

    def _note_proc(self, sid: str, pid: int | None) -> None:
        session = self.sessions.get(sid)
        if session is None:
            return
        if pid:
            session.meta["turn_pid"] = pid
            session.meta["turn_daemon"] = os.getpid()     # so a later daemon can tell an orphan from a live turn
        else:
            session.meta.pop("turn_pid", None)
            session.meta.pop("turn_daemon", None)
        session.save_meta()

    def fallbacks(self, sid: str, tier: str) -> list:
        """[(provider, backend, model)] to try after the session's provider
        fails: configured providers in config `fallback.order` (or registry
        order). Never from a subscription (Claude Code) to a pay-per-token key
        (plan only, no setting); never to a paid provider under the daily cap."""
        session = self.sessions.get(sid)
        fb = self.cfg.get("fallback") or {}
        if session is None or not fb.get("enabled", True):
            return []
        primary = session.engine.provider
        order = [p for p in (fb.get("order") or []) if p in PROVIDERS] or [p for p in PROVIDERS if p != primary.id]
        out = []
        capped = self.cap_reached()
        for pid in order:
            p = PROVIDERS.get(pid)
            if p is None or pid == primary.id:
                continue
            if p.kind == "cli" or primary.kind == "cli":
                continue          # agent programs take over only at a plan limit and only when the owner turned it on (other_agents)
            paid = p.kind != "claude"
            if primary.kind == "claude" and paid:
                continue
            if paid and capped:
                continue
            try:
                resolved = auth.resolve_backend(pid)
            except Exception:  # noqa: BLE001
                resolved = None
            if not resolved:
                continue
            prov, backend = resolved
            out.append((prov, backend, routing.model_for(prov, tier, self.cfg)))
        return out

    # -- waking the Mac for routines (awake.py) ------------------------------------------

    def routine_busy(self) -> bool:
        """A routine or a triggered piece of work is queued or running: what the Mac was woken for."""
        for t in self.tasks.tasks:
            if t.get("status") in ("queued", "running") and (t.get("schedule_id") or t.get("trigger") or t.get("report")):
                if t["status"] == "queued":
                    return True
                s = self.sessions.get(t.get("sid") or "")
                if s is not None and s.engine.busy:
                    return True
        return any(s.get("enabled") and (s.get("next_run") or 0) <= time.time() + 75 for s in self.schedules.items)

    def wake_state(self, on: bool) -> dict:
        """Worker thread. Keeps macOS's wake in step with the next routine; {"on", "can", "at"} for the app."""
        if not awakemod.supported():
            return {"on": False, "can": False, "at": None}
        can = awakemod.can_wake()
        at = None
        if on and can:
            due = [s.get("next_run") or 0 for s in self.schedules.items if s.get("enabled") and (s.get("next_run") or 0) > time.time() + 150]
            at = awakemod.set_wake(min(due) - 60 if due else None)
        elif can:
            awakemod.set_wake(None)
        return {"on": on, "can": can, "at": at}

    def other_agents(self, sid: str) -> list:
        """[(provider, backend, model)]: the agent programs a session may go on with when its plan reached its limit.
        Empty unless the owner turned `agent_fallback` on. Only programs on their own sign-in: never a pay-per-token key."""
        session = self.sessions.get(sid)
        if session is None or not self.cfg.get("agent_fallback"):
            return []
        from . import agents as agentsmod
        kept = session.__dict__.setdefault("agent_backends", {})      # one backend per agent, so its conversation carries on
        out = []
        order = [p for p in (self.cfg.get("agent_order") or []) if p in PROVIDERS] or [p for p in PROVIDERS if PROVIDERS[p].kind in ("cli", "claude")]
        for pid in order:
            p = PROVIDERS.get(pid)
            if p is None or p.kind not in ("cli", "claude"):
                continue
            try:
                if p.kind == "cli":
                    if not agentsmod.ready(pid):
                        continue
                    backend = kept.get(pid) or providersmod.make_backend(p, None)
                else:
                    resolved = auth.resolve_backend(pid)
                    if not resolved or providersmod.plan_block_for(None):
                        continue
                    backend = kept.get(pid) or resolved[1]
            except Exception:  # noqa: BLE001
                continue
            kept[pid] = backend
            out.append((p, backend, p.default_model))
        return out

    # -- previews ----------------------------------------------------------

    def preview_start(self, session: Session) -> dict:
        if session.preview is not None and session.preview.alive():
            return session.preview.info()
        spec = previewmod.detect(session.engine.cwd)
        if not spec:
            raise ValueError("no dev server found: this does not look like a web project (package.json scripts, index.html, Django or Flask), "
                             "or add .kcoder/preview.json {\"command\": \"...\"}")
        taken = {s.preview.port for s in self.sessions.values() if s.preview is not None}
        port = previewmod.free_port(taken)
        pv = previewmod.Preview(session.engine.cwd, spec, port, os.path.join(session.dir, "preview.log"))
        pv.start()
        session.preview = pv
        return pv.info()

    def preview_stop(self, session: Session, why: str = "") -> None:
        if session.preview is None:
            return
        session.preview.stop()
        session.preview = None
        session.meta.pop("preview", None)
        self._record(session, {"t": "system", "ts": time.time(), "text": f"preview stopped{(' (' + why + ')') if why else ''}"})
        self.broadcast_sessions()

    # -- remote approvals ------------------------------------------------

    def local_clients(self) -> int:
        """Apps connected on this machine (not through the phone relay)."""
        return sum(1 for c in self.clients if not c.phone)

    def phone_push(self, title: str, body: str, url: str = "", tag: str = "kcoder") -> None:
        """A push notification to the paired phones, when the Mac's own app is not open: with
        kcoder open on the desk the toast and the inbox already say it; away, the phone should."""
        if self.phone is None or not self.phone.enabled() or self.local_clients():
            return
        self.loop.run_in_executor(None, self.phone.push, title, body[:240], url, tag)

    def notify(self, title: str, body: str, sid: str | None = None, desk: bool = True) -> None:
        """A toast in every connected app, and for what needs the user (desk) a Mac notification
        too, unless kcoder is the window in front: there the toast already said it."""
        self.broadcast_raw(json.dumps({"type": "notice", "title": title, "body": body, "sid": sid}))
        if desk:
            self.desk_post(title, body)

    def desk_post(self, title: str, body: str, force: bool = False) -> None:
        if sys.platform != "darwin" or (not force and any(c.focused for c in self.clients if not c.phone)):
            return
        self.loop.run_in_executor(None, self.desk.post, title, body)

    def shutdown(self) -> None:
        for session in self.sessions.values():
            if session.preview is not None:
                session.preview.stop()
        try:
            browsermod.chrome.stop()          # the session browser and every tab in it
        except Exception:  # noqa: BLE001
            pass
        self.desk.stop()
        if self.phone is not None:
            self.phone.stop()
        try:
            awakemod.release()
        except Exception as exc:  # noqa: BLE001
            log.warning("keep awake: %s", exc)
        busy = [s for s in self.sessions.values() if s.engine.busy]
        for session in busy:
            # come back paused, with the turn's text ready to resend
            session.meta["interrupted"] = True
            text = session.engine.current_user_text
            if text:
                session.meta["resume_text"] = text
            session.engine.interrupt()
        # a stopped turn of a session with background work ends by itself (its claude process stays up
        # for that work), which takes a moment longer than ending the process
        deadline = time.monotonic() + (4.0 + providersmod.STOP_SECONDS if any(s.bg.running() for s in busy) else 4.0)
        for session in busy:
            t = session.engine._thread
            if t is not None and t.is_alive():
                t.join(max(0.05, deadline - time.monotonic()))
            session.meta.pop("turn_pid", None)
        for session in self.sessions.values():
            # background work (agents, workflows) lives inside the session's claude process: that one stays
            # with its holder and the next kcoderd picks it up (ClaudeCodeBackend.adopt)
            detach = getattr(session.engine.backend, "detach", None)
            try:
                still = session in busy and session.engine._thread is not None and session.engine._thread.is_alive()
                if detach and not still and session.bg.running() and detach():
                    log.info("session %s: its claude process stays up for %d background task(s)", session.id, session.bg.running())
            except Exception as exc:  # noqa: BLE001
                log.warning("session %s: could not leave its claude process running: %s", session.id, exc)
        close_all_claude()                # the other sessions' long-lived claude processes
        for session in self.sessions.values():
            if session.shell is not None:
                try:
                    session.shell.close()
                except Exception:  # noqa: BLE001
                    pass
            session.save_messages()
            session.save_meta()
            session.close_files()
        if self._usage_file is not None:
            self._usage_file.close()

    # -- session management --------------------------------------------

    def _build_session(self, meta: dict, messages: list) -> Session:
        provider_id = meta["provider"]
        if provider_id not in PROVIDERS:
            raise ValueError(f"unknown provider: {provider_id}")
        resolved = auth.resolve_backend(provider_id)
        if resolved is None:
            raise ValueError(
                f"no credentials for {PROVIDERS[provider_id].label}; "
                f"run `kcoder --provider {provider_id}` in a terminal to set it up"
            )
        provider, backend = resolved
        sid = meta["id"]
        trust = meta.get("trust")
        if trust not in TRUST_LEVELS:
            trust = "auto" if meta.get("auto_approve") else "read"
        engine = Engine(
            provider=provider,
            backend=backend,
            model=meta.get("model") or provider.default_model,
            cwd=meta["cwd"],
            trust=trust,
            project_root=(meta.get("project") or {}).get("path") or meta["cwd"],
            messages=messages,
            emit=lambda ev, sid=sid: self._emit_threadsafe(sid, ev),
            compact_at=int(self.cfg.get("compact_at") or DEFAULT_COMPACT_AT),
        )
        engine.last_input_tokens = int(meta.get("context_tokens", 0) or 0)
        engine.claude_account = accountsmod.normalize(meta.get("account")) if provider.kind == "claude" else None
        engine.on_proc = lambda p, sid=sid: self.loop.call_soon_threadsafe(self._note_proc, sid, getattr(p, "pid", None))
        engine.scope = (meta.get("worktree") or {}).get("path")
        engine.extra_dirs = list(meta.get("extra_dirs") or [])     # folders beside its own that it may read (a business routine's projects)
        if isinstance(meta.get("wtenv"), dict) and meta.get("worktree"):      # the worktree's own ports and settings
            engine.extra_env = dict(meta["wtenv"].get("env") or {})
            engine.env_note = self._wtenv_note(meta["wtenv"])
        engine.before_turn = lambda idx, sid=sid: self._checkpoint(sid, idx)
        engine.pre_send = lambda sid=sid: self._take_peer_notes(sid)
        engine.router = lambda text, ctx, prov=provider: routing.pick(prov, text, ctx, self.cfg)
        # by the weekly meter and forecast of the Claude account the session runs on
        engine.quota_shift = lambda model, text, ctx, prov=provider: quotamod.shift_model(prov, model, text, ctx, self.cfg, account=getattr(engine, "claude_account", None))
        engine.fallback_candidates = lambda tier, sid=sid: self.fallbacks(sid, tier)
        engine.limit_candidates = lambda sid=sid: self.other_agents(sid)
        if provider.kind == "claude":
            engine.next_account = lambda model, tried: self.next_account(model, tried)
        if self.cfg.get("handoff", True) is not False:
            engine.on_handoff = lambda summary, text, images, sid=sid: self.loop.call_soon_threadsafe(self._handoff, sid, summary, text, images)
        if hasattr(backend, "session_id"):
            backend.session_id = meta.get("claude_session")
        meta["archived"] = False
        session = Session(self, meta, engine)
        self.sessions[sid] = session
        self.chats[sid] = meta
        if provider.kind == "claude" and hasattr(backend, "adopt"):
            try:       # a claude process the last kcoderd left running for its background work
                if backend.adopt(providersmod.hold_dir(sid)):
                    log.info("session %s: picked up its running claude process (pid %s)", sid, getattr(backend._proc, "pid", "?"))
            except Exception as exc:  # noqa: BLE001
                log.warning("session %s: could not pick up its claude process: %s", sid, exc)
        return session

    def create(self, *, cwd: str, provider: str, model: str | None, name: str | None,
               trust: str = "read", worktree: bool | None = None, title: str | None = None,
               start: str | None = None, account: str | None = None, _prep: dict | None = None) -> Session:
        """`worktree` None means the default: a worktree whenever the folder
        is a git repo (config `worktrees`). `start` is the branch/commit the
        session branch begins from (forks pass the parent's branch).
        `_prep` is create_async's: the name it reserved and the git work it already did."""
        cwd = os.path.abspath(os.path.expanduser(cwd))
        if not os.path.isdir(cwd):
            raise ValueError(f"no such directory: {cwd}")
        sid = uuid.uuid4().hex[:8]
        if _prep is None:
            name = self._unique_name(name or os.path.basename(cwd.rstrip("/")) or "session")
            _prep = self._prepare(cwd, name, worktree, start)
        now = time.time()
        root = _prep["root"]
        wt_note = None
        meta = {
            "id": sid,
            "name": name,
            "title": title or "",
            "cwd": cwd,
            "project": _prep["project"],
            "provider": provider,
            "model": model or routing.default_model(PROVIDERS[provider], self.cfg),
            "trust": trust if trust in TRUST_LEVELS else "read",
            # the Claude account it runs on: the one asked for, else the one new sessions start on (None: the default)
            "account": accountsmod.normalize(account or self.cfg.get("claude_account")) if PROVIDERS[provider].kind == "claude" else None,
            "pinned": False,
            "archived": False,
            "created": now,
            "last_activity": now,
            "usage": {"input": 0, "output": 0, "cost": 0.0, "calls": 0, "turns": 0},
            "queue": [],
        }
        if _prep.get("worktree"):
            info = _prep["worktree"]
            meta["worktree"] = info
            meta["cwd"] = info["path"]
            self._install_hooks({**meta, "id": sid})
        elif _prep.get("error"):
            wt_note = f"no worktree for this session ({_prep['error']}); working directly in {cwd}"
            log.warning("session %s: %s", name, wt_note)
        session = self._build_session(meta, [])
        session.save_meta()
        session.save_messages()
        where = f"{meta['cwd']} (branch {meta['worktree']['branch']})" if meta.get("worktree") else meta["cwd"]
        self._record(session, {"t": "system", "ts": now, "text": f"session {name} created in {where}"})
        if wt_note:
            self._record(session, {"t": "notice", "ts": now, "text": wt_note})
        self.wtenv_up(session)
        self.broadcast_sessions()
        self.broadcast_chats()
        return session

    # -- what a worktree needs besides the code (wtenv.py) ------------------------------

    @staticmethod
    def _wtenv_note(rec: dict) -> str:
        """What the session's agent is told about its worktree's own settings."""
        names = [f"{k}={v}" for k, v in (rec.get("ports") or {}).items()] + [k for k in (rec.get("env") or {}) if k not in (rec.get("ports") or {}) and not k.startswith("KCODER_")]
        out = []
        if names:
            out.append("kcoder gave this worktree ports and settings of its own, already set in your environment: " + ", ".join(names)
                       + ". Use them instead of the project's defaults when you run the app, its tests or its database, so that sessions working side by side do not collide.")
        if rec.get("setup") and rec.get("state") in ("running", "done", "failed"):
            out.append(f"Its setup command (`{rec['setup'][:200]}`) " + ("is running as a background job: wait for it with `kcoder job wait " + str(rec.get("job") or 1) + "` before you run the app or its tests."
                                                                   if rec["state"] == "running" else "has run." if rec["state"] == "done" else "failed: read `kcoder job tail " + str(rec.get("job") or 1) + "` before you rely on installed dependencies."))
        elif rec.get("setup"):
            out.append(f"Its setup command (`{rec['setup'][:200]}`) has not run: the owner has not approved it yet. Dependencies may be missing; say so rather than installing them yourself in another way.")
        return " ".join(out)

    def wtenv_up(self, session: Session) -> None:
        """A worktree was made, or attached again: give it what the project's .kcoder/worktree.json says it needs
        (secret files, linked folders, ports and env of its own), then run its setup when the owner has approved it."""
        info = session.meta.get("worktree")
        if not info or not wt.is_attached(info):
            return
        try:
            cfg = wtenvmod.load(info["root"])
            if cfg is None:
                return
            others = [s.meta.get("wtenv") or {} for s in self.sessions.values() if s is not session]
            ports = {int(p) for o in others for p in (o.get("ports") or {}).values()}
            ns = {o.get("n") for s, o in ((s, s.meta.get("wtenv") or {}) for s in self.sessions.values() if s is not session) if (s.meta.get("worktree") or {}).get("root") == info["root"]}
            rec = wtenvmod.prepare(info["root"], info, cfg, ports, ns)
        except (wtenvmod.WtEnvError, OSError) as exc:
            self._record(session, {"t": "notice", "ts": time.time(), "text": f"worktree settings were not applied: {exc}"})
            return
        session.meta["wtenv"] = rec
        session.engine.extra_env = dict(rec["env"])
        if session.preview is not None:
            session.preview.extra_env = dict(rec["env"])
        said = wtenvmod.summary(rec)
        if said:
            self._record(session, {"t": "system", "ts": time.time(), "text": f"worktree settings: {said}"})
        for n in rec.get("notes") or []:
            self._record(session, {"t": "notice", "ts": time.time(), "text": f"worktree settings: {n}"})
        self.wtenv_run(session)
        session.engine.env_note = self._wtenv_note(rec)
        session.save_meta()

    def wtenv_run(self, session: Session) -> None:
        rec = session.meta.get("wtenv") or {}
        if not rec.get("setup") or rec.get("state") in ("running", "done"):
            return
        if not rec.get("approved"):
            rec["state"] = "waiting"
            self._record(session, {"t": "notice", "ts": time.time(), "text": f"this project's worktree setup has not run: it waits for your approval (`{rec['setup'][:200]}`)"})
            return
        info = self.start_job(session, rec["setup"], "setup")
        job = session.jobs.get(info["id"])
        if job is not None:
            job.wtenv = True
        rec.update(state="running", job=info["id"])
        session.engine.env_note = self._wtenv_note(rec)

    def wtenv_down(self, session_or_meta) -> None:
        """Before a worktree goes (archive, delete, discard, merge and delete): run its teardown. Safe on any thread."""
        meta = session_or_meta.meta if isinstance(session_or_meta, Session) else session_or_meta
        rec, info = meta.get("wtenv"), meta.get("worktree")
        if not rec or not info:
            return
        try:
            env = dict(os.environ)
            env["PATH"] = appmod.full_path()
            bad = wtenvmod.teardown(info, rec, env)
            if bad:
                log.warning("worktree teardown for %s: %s", meta.get("name"), bad)
        except Exception as exc:  # noqa: BLE001  the worktree goes whether or not its teardown worked
            log.warning("worktree teardown for %s failed: %s", meta.get("name"), exc)
        meta.pop("wtenv", None)
        if isinstance(session_or_meta, Session):
            session_or_meta.engine.extra_env = {}
            session_or_meta.engine.env_note = ""

    def _prepare(self, cwd: str, name: str, worktree: bool | None, start: str | None) -> dict:
        """The git part of creating a session: which repo the folder is in, and its worktree.
        Touches nothing of the manager's, so create_async runs it on a worker thread."""
        root = projects.project_root(cwd)
        is_git = projects.git_toplevel(root) == root
        want = (bool(self.cfg.get("worktrees", True)) if worktree is None else bool(worktree)) and is_git
        out = {"root": root, "project": projects.project_info(root), "worktree": None, "error": None}
        if want:
            try:
                out["worktree"] = wt.create_worktree(root, name, start)
            except wt.GitError as exc:
                out["error"] = str(exc)
        return out

    async def create_async(self, **kw) -> Session:
        """create() for a request: adding a worktree to a large repo takes seconds, and done on the
        event loop it froze every window, approval and phone for that long. The name is held while
        the git work runs on a worker thread, so two sessions started together cannot share it."""
        cwd = os.path.abspath(os.path.expanduser(kw["cwd"]))
        if not os.path.isdir(cwd):
            raise ValueError(f"no such directory: {cwd}")
        name = self._unique_name(kw.get("name") or os.path.basename(cwd.rstrip("/")) or "session")
        self._held_names.add(name)
        try:
            prep = await asyncio.get_running_loop().run_in_executor(None, self._prepare, cwd, name, kw.get("worktree"), kw.get("start"))
            return self.create(**{**kw, "name": name}, _prep=prep)
        finally:
            self._held_names.discard(name)

    def _unique_name(self, base: str) -> str:
        taken = {m.get("name") for m in self.chats.values()} | self._held_names
        if base not in taken:
            return base
        n = 2
        while f"{base}-{n}" in taken:
            n += 1
        return f"{base}-{n}"

    def find_chat(self, ref: str) -> dict:
        """Chat meta by id, unique id prefix, or name (active or archived)."""
        if ref in self.chats:
            return self.chats[ref]
        matches = [m for m in self.chats.values() if m["id"].startswith(ref) or m.get("name") == ref]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise KeyError(f"no session {ref!r}")
        active = [m for m in matches if not m.get("archived")]
        if len(active) == 1:
            return active[0]
        raise KeyError(f"ambiguous session {ref!r}")

    def successor(self, sid: str) -> Session | None:
        """The live session an archived, handed-off chat's work went on in, if there is one."""
        seen = set()
        while sid in self.chats and sid not in self.sessions and sid not in seen:
            seen.add(sid)
            sid = self.chats[sid].get("handed_off_to") or ""
        return self.sessions.get(sid) if seen else None

    def get(self, ref: str, follow: bool = True) -> Session:
        """Active session by ref, resuming an archived chat if needed. A chat that handed its work
        off answers through the session that work continues in: a pane's git status check, a second
        after the handoff, used to bring the archived one back to sit beside it. `follow` False is
        for opening the old chat itself."""
        meta = self.find_chat(ref)
        session = self.sessions.get(meta["id"])
        if session is None and follow:
            session = self.successor(meta["id"])
        if session is None:
            session = self.resume(meta["id"])
        return session

    def resume(self, sid: str) -> Session:
        meta = self.chats[sid]
        if sid in self.sessions:
            return self.sessions[sid]
        if sid in self._archiving:
            raise ValueError("this chat is being archived; try again in a moment")
        sdir = session_dir(sid)
        messages = load_messages(sdir)
        meta = dict(meta)
        meta["archived"] = False
        meta.pop("closed", None)
        meta.pop("turn_pid", None)       # a turn that was running when it was archived: its pid may be anyone's by now
        meta.pop("turn_daemon", None)
        cwd = meta.get("cwd") or os.getcwd()
        info = meta.get("worktree")
        note = None
        back = False
        if info and not wt.is_attached(info):
            try:
                meta["worktree"] = wt.reattach_worktree(info)
                meta["cwd"] = cwd = info["path"]
                note = f"worktree restored from branch {info['branch']}"
                self._install_hooks(meta)
                meta.pop("wtenv", None)
                back = True
            except wt.GitError as exc:
                note = f"worktree could not be restored ({exc})"
        if not os.path.isdir(cwd):
            # worktree or folder gone: fall back to the project root
            root = (meta.get("project") or {}).get("path")
            meta["cwd"] = root if root and os.path.isdir(root) else os.path.expanduser("~")
        session = self._build_session(meta, messages)
        events = load_events(sdir, EVENT_TAIL)
        if not events and messages:
            events = chatlog.events_from_messages(messages, ts=meta.get("created"))
            session.rewrite_events(events)
        else:
            session.events.extend(events)
        session.save_meta()
        self._record(session, {"t": "system", "ts": time.time(), "text": "chat resumed" + (f"; {note}" if note else "")})
        if back or (session.meta.get("worktree") and not session.meta.get("wtenv")):
            self.wtenv_up(session)      # its ports, its secret files and its setup again
        self.broadcast_sessions()
        self.broadcast_chats()
        return session

    def archive(self, sid: str, delete: bool = False, force: bool = False) -> int:
        """Archive (or delete) a chat. A session with work still running in the background is not
        archived at once: that work lives in the session (its claude process, its worktree), so the
        session is marked and archives itself when the work is done (_bgtasks_loop). Archiving it a
        second time, `force`, or deleting, stops the work. Returns how many things it waits for."""
        waiting, meta = self._archive_begin(sid, delete, force)
        if meta is not None:
            self._archive_git(sid, meta, delete)
            self._archive_end(sid, meta, delete)
        return waiting

    async def archive_async(self, sid: str, delete: bool = False, force: bool = False) -> int:
        """archive() for a request: freeing the worktree (a checkpoint commit of whatever is
        uncommitted, then removing the checkout) and deleting a chat's files run on a worker thread,
        not on the event loop. The chat cannot be opened again until that is done."""
        waiting, meta = self._archive_begin(sid, delete, force)
        if meta is not None:
            self._archiving.add(sid)
            try:
                await asyncio.get_running_loop().run_in_executor(None, self._archive_git, sid, meta, delete)
            finally:
                self._archiving.discard(sid)
                self._archive_end(sid, meta, delete)
        return waiting

    def _archive_begin(self, sid: str, delete: bool, force: bool) -> tuple:
        """Stop and close the session. (how many things it now waits for, None) when it archives
        itself later; (0, its meta) when the caller goes on with _archive_git and _archive_end."""
        if sid in self._archiving:
            raise ValueError("this chat is being archived; try again in a moment")
        session = self.sessions.get(sid)
        meta = self.chats.get(sid)
        if session is not None and not delete and not force and not session.meta.get("archive_when_done"):
            n = session.background_work()
            if n:
                session.meta["archive_when_done"] = time.time()
                session.save_meta()
                self._record(session, {"t": "system", "ts": time.time(), "kind": "archive_wait",
                                       "text": f"{n} thing{'' if n == 1 else 's'} still running in the background: this session archives itself when "
                                               f"{'it finishes' if n == 1 else 'they finish'}. Archive it again to stop that work and archive now."})
                self.broadcast_sessions()
                return n, None
        if session is not None:
            session.meta.pop("archive_when_done", None)
            for job in session.jobs.values():      # its jobs end with it (their folder may be about to go)
                job.stop()
            if session.engine.busy:
                session.engine.interrupt()
            if session.preview is not None:
                session.preview.stop()
                session.preview = None
            if session.id in browsermod.chrome.tabs:
                threading.Thread(target=browsermod.chrome.close, args=(session.id,), daemon=True).start()
            if session.shell is not None:
                try:
                    session.shell.close()
                except Exception:  # noqa: BLE001
                    pass
            session.save_messages()
            meta = session.snapshot()
            session.close_files()
            session.closed = True
            _close_backend(session.engine)
            del self.sessions[sid]
        if meta is None:
            raise KeyError(f"no session {sid!r}")
        meta = dict(meta)
        meta["archived"] = True
        meta["status"] = "archived"
        if delete:
            meta["deleted"] = True
            self.chats.pop(sid, None)
        else:
            self.chats[sid] = meta
        return 0, meta

    def _archive_git(self, sid: str, meta: dict, delete: bool) -> None:
        """The slow part, safe on a worker thread: free the checkout, or remove everything."""
        wt_info = meta.get("worktree")
        if wt_info and wt.is_attached(wt_info):
            self.wtenv_down(meta)      # its database, its containers: gone before the folder is
        if delete:
            self._remove_chat_files(sid, wt_info, True)
        elif wt_info:
            # free the checkout; the branch (with a checkpoint of any
            # uncommitted work) stays and comes back on resume
            try:
                meta["worktree"] = wt.detach_worktree(wt_info)
            except Exception as exc:  # noqa: BLE001
                log.warning("worktree for %s left in place: %s", sid, exc)

    def _archive_end(self, sid: str, meta: dict, delete: bool) -> None:
        if not delete:
            _atomic_write(os.path.join(session_dir(sid), "meta.json"), json.dumps(meta, indent=2))
            self.chats[sid] = meta
        self.broadcast_sessions()
        self.broadcast_chats()
        self.loop.create_task(self.schedule_tasks())

    def _remove_chat_files(self, sid: str, wt_info: dict | None, delete_branch: bool) -> int:
        """Everything kcoder keeps for a chat: its undo points, its worktree (and branch, when asked)
        and its folder. Returns the bytes its folder took."""
        size = storagemod._tree_size(session_dir(sid))
        if wt_info:
            try:
                checkpoints.remove_all(wt_info.get("path") if os.path.isdir(wt_info.get("path") or "") else wt_info.get("root"), sid)
            except Exception as exc:  # noqa: BLE001
                log.warning("checkpoint cleanup failed: %s", exc)
            if delete_branch:
                try:
                    wt.remove_worktree(wt_info, delete_branch=True)
                except Exception as exc:  # noqa: BLE001
                    log.warning("worktree cleanup failed: %s", exc)
        shutil.rmtree(session_dir(sid), ignore_errors=True)
        _handoff_cache.pop(sid, None)
        searchmod.forget(sid)
        return size

    async def purge(self, sids: list) -> dict:
        """A storage cleanup: delete these archived chats. Unlike the delete button it keeps each
        chat's branch in the repo, and it skips a chat that was opened, pinned or un-archived since
        it was picked, or whose worktree folder is still there (it may hold work that was never
        committed). The slow part runs off the event loop, one chat at a time."""
        loop = asyncio.get_running_loop()
        done = freed = 0
        for sid in sids:
            meta = self.chats.get(sid)
            if meta is None or sid in self.sessions or not meta.get("archived") or meta.get("pinned"):
                continue
            wt_info = meta.get("worktree")
            if wt_info and os.path.isdir(wt_info.get("path") or ""):
                continue
            self.chats.pop(sid, None)
            freed += await loop.run_in_executor(None, self._remove_chat_files, sid, wt_info, False)
            done += 1
        if done:
            self.broadcast_chats()
        return {"chats": done, "bytes": freed}

    def archive_done(self) -> None:
        """Sessions archived while work ran in the background: archive the ones whose work is done
        (and whose report on it, a turn Claude Code starts by itself, has been written)."""
        now = time.time()
        for session in list(self.sessions.values()):
            if not session.meta.get("archive_when_done") or session.engine.busy or session.background_work():
                continue
            ended = [float(t.get("ended") or 0) for t in session.bg.tasks.values()] + [float(j.ended or 0) for j in session.jobs.values()]
            if ended and now - max(ended) < ARCHIVE_GRACE:
                continue               # the report on what just finished is about to start
            try:
                self._record(session, {"t": "system", "ts": now, "text": "its background work is done: archived"})
                self.archive(session.id, force=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("archive of %s after its background work: %s", session.id, exc)

    # -- automatic handoff -----------------------------------------------

    def _handoff(self, sid: str, summary: str, text: str, images: list) -> None:
        """The session reached its compaction point: continue in a fresh
        session (same folder, same worktree and branch, same settings) that
        starts from the handoff summary plus the message that was pending.
        The old session is archived; its queue moves over."""
        old = self.sessions.get(sid)
        if old is None:
            return
        meta = old.meta
        info = meta.get("worktree")
        base = re.sub(r"-\d+$", "", meta["name"]) or meta["name"]
        try:
            new = self.create(cwd=info["root"] if info else meta["cwd"], provider=meta["provider"], model=old.engine.model,
                              name=base, trust=old.engine.trust, worktree=False,
                              title="" if chatlog.name_title(meta.get("title"), meta["name"]) else meta.get("title") or "",
                              account=meta.get("account") or accountsmod.DEFAULT)
        except Exception as exc:  # noqa: BLE001
            # the message that set the handoff off must still be answered, here, and the next one must not
            # run into the same failure: this session compacts in place from now on
            self._record(old, {"t": "error", "ts": time.time(), "text": f"handoff failed, continuing here: {exc}"})
            old.engine.on_handoff = None
            try:
                old.engine.send(text, images)
            except EngineBusy:
                old.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
                old.save_meta()
            except Exception as exc2:  # noqa: BLE001
                log.warning("session %s: could not continue after the failed handoff: %s", sid, exc2)
            return
        if meta.get("browser_sites"):
            new.meta["browser_sites"] = list(meta["browser_sites"])     # sites approved for the work stay approved
        if meta.get("plan_cap"):       # a cap is on the work, not on one of its sessions: it and what was used so far carry on
            new.meta["plan_cap"] = meta["plan_cap"]
            new.meta["plan_share"] = json.loads(json.dumps(meta.get("plan_share") or {}))
        browsermod.chrome.move(sid, new.id)                               # and its browser tab goes along, page and all
        if info:                       # the worktree moves to the new session
            meta.pop("worktree", None)
            new.meta["worktree"] = info
            new.meta["cwd"] = info["path"]
            new.engine.cwd = info["path"]
            new.engine.scope = info["path"]
            new.meta["project"] = meta.get("project") or new.meta.get("project")
            self._install_hooks(new.meta)
        new.meta["handed_off_from"] = {"sid": sid, "name": meta["name"], "tokens": old.engine.last_input_tokens}
        meta["handed_off_to"] = new.id          # messages sent here from now on go to the new session
        moved = self.tasks.by_sid(sid)     # a task or scheduled run goes on in the new session and finishes there
        if moved:
            self.tasks.update(moved["id"], sid=new.id)
        old.engine.on_handoff = None
        new.meta["queue"] = list(meta.get("queue") or [])
        meta["queue"] = []
        for k in ("pinned", "instructions_note", "step", "business", "extra_dirs"):   # what the work is for goes with the work
            if k in meta:
                new.meta[k] = meta[k]
        if meta.get("extra_dirs"):
            new.engine.extra_dirs = list(meta["extra_dirs"])
        tokens = old.engine.last_input_tokens
        self._record(old, {"t": "handoff", "ts": time.time(), "to": new.id, "name": new.meta["name"], "tokens": tokens, "summary": summary,
                           "text": f"context reached {tokens:,} tokens: handed off to {new.meta['name']} with a summary; this session is archived"})
        self._record(new, {"t": "system", "ts": time.time(), "kind": "handoff", "from": sid,
                           "text": f"continued from {meta['name']} (context was {tokens:,} tokens); the first message is its handoff summary"})
        new.save_meta()
        old.save_meta()
        first = ("[Handoff from an earlier session of this same task. Its summary of the work so far:]\n\n" + summary.strip() +
                 "\n\n---\n\nContinue with this request:\n\n" + (text.strip() or "Carry on with the next steps from the summary."))
        try:
            self.record_user(new, first, images)
            new.engine.send(first, images)
        except EngineBusy:
            new.meta.setdefault("queue", []).insert(0, {"text": first, "added": time.time()})
            new.save_meta()
        self.notify(f"{meta['name']}: handed off", f"continuing as {new.meta['name']} with a fresh context", new.id, desk=False)
        self.broadcast_sessions()
        self.broadcast_chats()

        def finish():
            if old.engine.busy:
                self.loop.call_later(1.0, finish)
                return
            try:
                self.archive(sid, force=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("handoff: archive of %s failed: %s", sid, exc)
        self.loop.call_later(0.5, finish)

    # -- a reply to a report becomes work ----------------------------------

    def report_project(self, session: Session) -> dict | None:
        """The project of a routine's run that has ended. Such a session only reads, and sits in the
        notes folder: a reply that asks for work cannot be done in it."""
        task = self.tasks.get(session.meta.get("task") or "")
        if not task or not task.get("report") or task.get("status") == "running" or session.meta.get("handed_off_to"):
            return None
        sched = self.schedules.get(task.get("schedule_id") or "") or {}
        biz = self.business.get(session.meta.get("business") or task.get("business") or sched.get("business") or "")
        if biz is None or not [p for p in biz.get("folders") or [] if os.path.isdir(p)]:
            return None
        return biz

    def work_from_report(self, old: Session, biz: dict, text: str) -> tuple:
        """The owner answered a report with something to do. A session that can edit and use git is
        started in the project's folder, the report session points at it (as after a handoff) and is
        archived. Returns the new session and its first message: the report, then the request."""
        meta = old.meta
        folders = [p for p in biz.get("folders") or [] if os.path.isdir(p)]
        low = text.lower()
        cwd = next((p for p in folders if os.path.basename(p.rstrip("/")).lower() in low), folders[0])   # the folder the reply names, else the first
        new = self.create(cwd=cwd, provider=meta["provider"], model=old.engine.model, name=os.path.basename(cwd.rstrip("/")) or None,
                          trust=self.cfg.get("default_trust") if self.cfg.get("default_trust") in TRUST_LEVELS else "write",
                          worktree=None, title="", account=meta.get("account") or accountsmod.DEFAULT)
        new.meta["business"] = biz["id"]
        new.meta["from_report"] = {"sid": old.id, "name": meta.get("title") or meta["name"]}
        extra = [p for p in folders if p != cwd] + ([biz["notes"]] if os.path.isdir(biz.get("notes") or "") else [])
        if extra:
            new.meta["extra_dirs"] = extra
            new.engine.extra_dirs = list(extra)
        said = [e["text"].strip() for e in (list(old.events) or load_events(old.dir, 400)) if e.get("t") == "assistant_end" and (e.get("text") or "").strip()]
        first = (bizmod.REPLY_PREFIX + f" \"{meta.get('title') or meta['name']}\" for {biz['name']}. That session could only read. "
                 f"This one works in {cwd} and can edit files and use git there.]\n\n# The report\n\n" + (said[0][:12000] if said else "(the report could not be read)"))
        if len(said) > 1:
            first += "\n\n# What the report session answered last\n\n" + said[-1][:12000]
        if os.path.isdir(biz.get("notes") or ""):
            first += f"\n\nThe project's notes and earlier reports are in {biz['notes']}."
        first += chatlog.HANDOFF_ASK + text.strip()
        meta["handed_off_to"] = new.id          # messages sent to the report from now on go to the work
        where = f"{new.meta['cwd']} (branch {new.meta['worktree']['branch']})" if new.meta.get("worktree") else new.meta["cwd"]
        self._record(old, {"t": "handoff", "ts": time.time(), "to": new.id, "name": new.meta["name"],
                           "text": f"a report only reads: your reply is being worked on in {new.meta['name']}, in {where}"})
        self._record(new, {"t": "system", "ts": time.time(), "text": f"started from a reply to the report \"{meta.get('title') or meta['name']}\"; the first message carries the report"})
        new.save_meta()
        old.save_meta()
        self.notify(f"{new.meta['name']}: working on your reply", f"the report only reads, so the work is in {os.path.basename(cwd.rstrip('/'))}", new.id, desk=False)
        self.broadcast_sessions()
        self.broadcast_chats()

        def finish():
            try:
                self.archive(old.id, force=True)
            except Exception as exc:  # noqa: BLE001
                log.warning("report reply: archive of %s failed: %s", old.id, exc)
        self.loop.call_later(0.5, finish)
        return new, first

    def _install_hooks(self, meta: dict) -> None:
        info = meta.get("worktree")
        if not info or not wt.is_attached(info):
            return
        try:
            hooks.install(info["path"], info["root"], meta["id"], paths.DATA_DIR)
        except Exception as exc:  # noqa: BLE001
            log.warning("hooks not installed for %s: %s", meta.get("name"), exc)

    def _checkpoint(self, sid: str, turn_start: int) -> None:
        """Runs on the turn thread right before the model sees the new turn."""
        session = self.sessions.get(sid)
        if session is None:
            return
        info = session.meta.get("worktree")
        if not info or not wt.is_attached(info):
            return
        msgs = session.engine.messages
        turn = len(chatlog.user_turn_indices(msgs[:turn_start]))
        checkpoints.snapshot(info["path"], sid, session.dir, turn=turn, messages=turn_start, seq=session.seq)

    # -- task queue ------------------------------------------------------

    async def schedule_tasks(self) -> None:
        """Start queued tasks while there are free slots (config max_concurrent)."""
        if self.tasks.paused or self.cap_reached():
            return
        try:
            maxc = max(1, int(self.cfg.get("max_concurrent") or 3))
        except (TypeError, ValueError):
            maxc = 3
        loop = asyncio.get_running_loop()
        while True:
            running = sum(1 for s in self.sessions.values() if s.engine.busy)
            if running >= maxc:
                return
            task = self.tasks.next_queued()
            if task is None:
                return
            self.tasks.update(task["id"], status="running", started=time.time())   # claim it first
            try:
                cwd = task["repo"]
                spec = repos.parse_spec(cwd)
                if spec:
                    cwd = await loop.run_in_executor(None, repos.clone, spec, None)
                root = projects.project_root(cwd)
                if not task.get("report") and not projects.git_toplevel(root) and self.cfg.get("worktrees", True):
                    await loop.run_in_executor(None, repos.init_repo, root)
                provider = task.get("provider") or auth.default_provider()
                if provider not in PROVIDERS:
                    raise ValueError(f"unknown provider: {provider}")
                session = self.create(cwd=cwd, provider=provider, model=task.get("model"),
                                      name=task.get("name") or f"task-{task['id']}",
                                      trust=task.get("trust") or self.cfg.get("default_trust") or "write",
                                      worktree=task.get("worktree"), title=(task.get("title") or task["text"])[:80])
                session.meta["task"] = task["id"]
                if task.get("business"):       # a routine's session belongs to its project, though it works in the notes folder
                    session.meta["business"] = task["business"]
                if task.get("extra_dirs"):
                    session.meta["extra_dirs"] = [d for d in task["extra_dirs"] if os.path.isdir(d)]
                    session.engine.extra_dirs = list(session.meta["extra_dirs"])
                if task.get("issue"):
                    session.meta["issue"] = task["issue"]
                    session.meta["title"] = f"#{task['issue']['number']} {task['issue'].get('title') or ''}"[:80]
                if task.get("step"):           # the projects page follows it from the row that started it
                    session.meta["step"] = task["step"]
                if task.get("trigger"):
                    session.meta["trigger"] = task["trigger"]
                images = _save_images(session, task.get("images") or [])   # files saved when the task was queued
                self.record_user(session, task["text"], images)
                session.engine.send(task["text"], images)
                session.save_meta()
                self.tasks.update(task["id"], sid=session.id)
                self._record(session, {"t": "system", "ts": time.time(), "text": f"task {task['id']} started from the queue"})
            except Exception as exc:  # noqa: BLE001
                log.warning("task %s failed to start: %s", task["id"], exc)
                self.tasks.update(task["id"], status="failed", finished=time.time(), error=f"{type(exc).__name__}: {exc}")
            self.broadcast_sessions()

    def finish_task(self, session: Session, result: str) -> None:
        if result == "handoff":      # not an ending: the work carries on in the session it was handed to
            return
        task = self.tasks.by_sid(session.id)
        if task is None:
            return
        if task.get("schedule_id"):
            self.loop.run_in_executor(None, self._finish_scheduled, session, task, result)
            return
        if result == "ok" and task.get("look"):      # a run that only looked into something: its answer is the product, there is nothing to review
            self.tasks.update(task["id"], status="done", finished=time.time())
            text = next((e["text"] for e in reversed(list(session.events)) if e.get("t") == "assistant_end" and (e.get("text") or "").strip()), "")
            self.notify(f"{session.meta.get('title') or session.meta['name']}", bizmod.first_line(text) or "the answer is in the session", session.id)
        elif result == "ok":
            self.tasks.update(task["id"], status="review", finished=time.time())
            session.meta["needs_review"] = True
            session.save_meta()
            self._record(session, {"t": "notice", "ts": time.time(),
                                   "text": "task finished; its changes are waiting for review (nothing was pushed)"})
        else:
            self.tasks.update(task["id"], status="failed", finished=time.time(), error=result)
        self.loop.create_task(self.schedule_tasks())

    def _finish_scheduled(self, session: Session, task: dict, result: str) -> None:
        """Worker thread. A scheduled run opens a draft PR only when something
        changed; otherwise it just logs. Failures notify."""
        sched = self.schedules.get(task["schedule_id"]) or {}
        name = sched.get("name") or task.get("name") or "scheduled task"
        outcome = ""
        if task.get("report"):
            self._finish_report(session, task, sched, name, result)
            return
        try:
            if result != "ok":
                raise RuntimeError(f"run ended with {result}")
            info = session.meta.get("worktree")
            changed = []
            if info and wt.is_attached(info):
                changed = review.changes(info["path"], info.get("base")).get("files") or []
            if not changed:
                outcome = "no changes"
                self.loop.call_soon_threadsafe(self.archive, session.id)
            elif sched.get("pr", True) and _git_has_remote(info["path"]):
                r = prmod.open_pr(self, session, info, title=f"{name}: {time.strftime('%Y-%m-%d')}", draft=True, auto=True)
                outcome = f"draft PR {r.get('url') or 'opened'}"
                self.loop.call_soon_threadsafe(self._record, session, {"t": "git", "ts": time.time(), "text": outcome})
            else:
                outcome = f"{len(changed)} file(s) changed; waiting for review"
                session.meta["needs_review"] = True
            status = "review" if "review" in outcome else "done"
            self.tasks.update(task["id"], status=status, finished=time.time())
            self.schedules.update(sched["id"], last_result={"ok": True, "text": outcome, "ts": time.time(), "sid": session.id}) if sched else None
            if "review" in outcome:
                self.loop.call_soon_threadsafe(self.notify, f"{name} needs your review", outcome, session.id)
        except Exception as exc:  # noqa: BLE001
            outcome = f"failed: {exc}"[:400]
            self.tasks.update(task["id"], status="failed", finished=time.time(), error=outcome)
            if sched:
                self.schedules.update(sched["id"], last_result={"ok": False, "text": outcome, "ts": time.time(), "sid": session.id})
            self.loop.call_soon_threadsafe(self.notify, f"{name} failed", outcome, session.id)
        def finish():
            if session.id in self.sessions:      # not when the run was archived as "no changes"
                session.save_meta()
            self.broadcast_sessions()
            self.loop.create_task(self.schedule_tasks())
        self.loop.call_soon_threadsafe(finish)

    def _finish_report(self, session: Session, task: dict, sched: dict, name: str, result: str) -> None:
        """Worker thread. A business routine's run ended: its final reply is the report. It is filed
        (the list and the notes folder), the owner is told, and the session is archived."""
        try:
            if result != "ok":
                raise RuntimeError(f"run ended with {result}")
            biz = self.business.get(sched.get("business") or "")
            if biz is None:
                raise RuntimeError("its project was removed")
            text = ""
            for e in reversed(list(session.events) or load_events(session.dir, 400)):
                if e.get("t") == "assistant_end" and (e.get("text") or "").strip():
                    text = e["text"].strip()
                    break
            if not text:
                raise RuntimeError("the run ended without writing a report")
            if task.get("draft") in bizmod.DRAFT_KINDS:
                # a run that drafts a text (release notes, a post): it waits for the owner, who edits and approves it
                kind, title, body = bizmod.parse_text_draft(text)
                if not kind:
                    raise RuntimeError("the run ended without a draft in the agreed form")
                what = bizmod.DRAFT_KINDS[task["draft"]]
                line = f"{what} to approve: {title or name}" if kind == "draft" else f"no {what} this time: {body}"
                if kind == "draft":
                    self.business.add_text_draft(biz, sched, task["draft"], title, body, session.id)
                self.tasks.update(task["id"], status="done", finished=time.time())
                self.schedules.update(sched["id"], last_result={"ok": True, "text": line[:300], "ts": time.time(), "sid": session.id})

                def texted():
                    if kind == "draft":
                        self.notify(line, f"{biz['name']}: read it, edit it, approve it")
                        self.phone_push(line, f"{biz['name']}: read it, edit it, approve it", "?open=today", f"drafts:{sched['id']}")
                    self.archive(session.id)
                    self.broadcast_sessions()
                    self.broadcast_business()
                    self.loop.create_task(self.schedule_tasks())
                self.loop.call_soon_threadsafe(texted)
                return
            if task.get("draft"):
                # an issue-replies run: its final reply holds one draft per issue; each waits for the owner
                asked = {(i["repo"].lower(), i["number"]): i for i in task.get("issues") or []}
                made = skipped = 0
                for kind, repo, number, body in bizmod.parse_drafts(text):
                    issue = asked.pop((repo.lower(), number), None)
                    if issue is None or (kind == "draft" and not body):      # an issue nobody asked about, or twice the same
                        continue
                    self.business.add_draft(biz, sched, issue, body, session.id, state="open" if kind == "draft" else "skipped")
                    made, skipped = made + (kind == "draft"), skipped + (kind == "skip")
                if not made and not skipped:
                    raise RuntimeError("the run ended without a draft in the agreed form")
                line = (f"{made} repl{'y' if made == 1 else 'ies'} to approve" if made else "no reply needed") + (f", {skipped} skipped" if skipped and made else "")
                self.tasks.update(task["id"], status="done", finished=time.time())
                self.schedules.update(sched["id"], last_result={"ok": True, "text": line, "ts": time.time(), "sid": session.id})
                log.info("issue replies for %s: %s", biz["name"], line)

                def drafted():
                    if made:
                        self.notify(line, f"{biz['name']}: drafts for GitHub issues are waiting")
                        self.phone_push(line, f"{biz['name']}: drafts for GitHub issues are waiting", "?open=today", f"drafts:{sched['id']}")
                    self.archive(session.id)
                    self.broadcast_sessions()
                    self.broadcast_business()
                    self.loop.create_task(self.schedule_tasks())
                self.loop.call_soon_threadsafe(drafted)
                return
            rep = self.business.add_report(biz, {**sched, "name": name}, text, session.id)
            self.tasks.update(task["id"], status="done", finished=time.time())
            self.schedules.update(sched["id"], last_result={"ok": True, "text": bizmod.first_line(text) or "report ready", "ts": time.time(),
                                                            "sid": session.id, "report": rep["id"]})
            log.info("report %s (%s) filed for %s", rep["id"], name, biz["name"])

            def landed():
                title, body = f"{name} is ready", f"{biz['name']}: {bizmod.first_line(text)}"
                self.notify(title, body)
                self.phone_push(title, body, "?open=today", f"report:{rep['id']}")
                self.archive(session.id)
            self.loop.call_soon_threadsafe(landed)
        except Exception as exc:  # noqa: BLE001
            outcome = f"failed: {exc}"[:400]
            self.tasks.update(task["id"], status="failed", finished=time.time(), error=outcome)
            if sched:
                self.schedules.update(sched["id"], last_result={"ok": False, "text": outcome, "ts": time.time(), "sid": session.id})
            self.loop.call_soon_threadsafe(self.notify, f"{name} failed", outcome, session.id)

        def finish():
            self.broadcast_sessions()
            self.broadcast_business()
            self.loop.create_task(self.schedule_tasks())
        self.loop.call_soon_threadsafe(finish)

    def _business_waiting(self, biz: dict) -> str:
        """What waits on the owner in kcoder, in this business's folders: a fact for its reports."""
        folders = set(biz.get("folders") or [])
        rows = []
        for s in self.sessions.values():
            proj = s.meta.get("project") or {}
            if proj.get("path") not in folders:
                continue
            what = ("asks to run a tool" if s.engine.pending_approval() or s.pending_review else "its changes wait for review" if s.meta.get("needs_review")
                    else "asked a question" if s.engine.status == "waiting" else "its last turn failed" if s.engine.status == "error" else "")
            if what:
                rows.append(f"- session {s.meta['name']} ({proj.get('name')}): {what}" + (f" ({s.meta['title']})" if s.meta.get("title") else ""))
        return ("## Waiting on the owner in kcoder\n\n" + "\n".join(rows)) if rows else ""

    def add_routines(self, biz: dict) -> None:
        """The preset routines a business does not have yet."""
        have = {s.get("preset") for s in self.schedules.items if s.get("business") == biz["id"]}
        for p in bizmod.PRESETS:
            if p["preset"] in have:
                continue
            s = self.schedules.add(name=p["name"], repo=biz["notes"], text=p["ask"], trust="read", every=p["every"], at=p["at"], weekday=p["weekday"], pr=False)
            self.schedules.update(s["id"], business=biz["id"], preset=p["preset"], report=True)

    def add_issue_routine(self, biz: dict) -> None:
        """The routine that drafts replies to GitHub issues. Added only when the owner asks for it."""
        if any(s.get("business") == biz["id"] and s.get("preset") == "issues" for s in self.schedules.items):
            return
        p = bizmod.ISSUES_PRESET
        s = self.schedules.add(name=p["name"], repo=biz["notes"], text=p["ask"], trust="read", every=p["every"], at=p["at"], weekday=p["weekday"], pr=False)
        self.schedules.update(s["id"], business=biz["id"], preset=p["preset"], report=True, draft="issues")

    def hook_base(self) -> str:
        """Where this install's hooks are posted: an address on the phone relay, while sharing with a phone is on."""
        ph = self.phone
        if ph is None or not ph.enabled():
            return ""
        return f"{ph.relay}/h/{ph.state['install_id']}"

    def sync_hooks(self) -> None:
        """Tells the relay which hook addresses exist (as hashes), so it turns strangers away without waking this computer."""
        if self.phone is not None:
            self.phone.set_hooks(self.triggers.hashes())

    def start_triggered(self, biz: dict, kind: str, key: str, text: str, *, title: str, name: str, look: bool = False, step: dict | None = None) -> dict:
        """Queues the session a trigger starts (triggers.py): in the project's first folder, as an ordinary task.
        `look`: a run that only reads and whose answer is the product. Raises TriggerError when a limit says no."""
        why = self.triggers.allow(biz["id"], kind, key)
        if why:      # a service that sends the same thing twice is told "fine", so it stops; a project over its day's limit is told to wait
            raise trigmod.TriggerError(why, 200 if why == trigmod.ALREADY else 429)
        folders = [p for p in biz.get("folders") or [] if os.path.isdir(p)]
        if not folders:
            raise trigmod.TriggerError("the project has no folder to work in", 409)
        task = self.tasks.add(text, folders[0], provider=None, model=None, trust="read" if look else None, name=bizmod.slug(name)[:32])
        extra = folders[1:] + ([biz["notes"]] if os.path.isdir(biz.get("notes") or "") else [])
        self.tasks.update(task["id"], business=biz["id"], title=title[:80], trigger={"kind": kind, "key": key[:120]}, look=look,
                          worktree=False if look else None, step=step, extra_dirs=extra)
        self.triggers.note(biz["id"], kind, key, task["id"])
        log.info("trigger %s (%s) for %s: queued task %s", kind, key[:60], biz["name"], task["id"])
        self.loop.create_task(self.schedule_tasks())
        return task

    async def error_task_text(self, src: dict, err: dict) -> str:
        detail = ""
        if src["kind"] == "sentry":
            try:
                detail = await self.loop.run_in_executor(None, sigmod.sentry_detail, src, err["key"])
            except sigmod.SignalError as exc:
                log.info("no detail for %s: %s", err["key"], exc)
        return sigmod.fix_task(src, err, detail)

    async def signal_changed(self, src: dict, change: dict) -> None:
        """One source was read and something turned: an address went down or came back, or errors appeared that were not there before."""
        biz = self.business.get(src.get("business") or "")
        if biz is None:
            return
        auto = biz.get("auto") or {}
        st = self.signals.state.get(src["id"]) or {}
        name = sigmod.source_name(src)
        if change.get("down"):
            why = (st.get("up") or {}).get("why") or "no answer"
            self.notify(f"{name} is down", f"{biz['name']}: {why}")
            self.phone_push(f"{name} is down", f"{biz['name']}: {why}", "?open=today", f"down:{src['id']}")
            if auto.get("down"):
                try:
                    facts = await self.loop.run_in_executor(None, lambda: bizmod.facts_text([dict(bizmod.folder_facts(p, 2), deploy=self.folder_deploys(p, check=False)) for p in biz.get("folders") or []]))
                    self.start_triggered(biz, "down", f"{src['id']}:{int(st.get('down_since') or 0)}", trigmod.down_task(biz, src.get("url") or name, why, st.get("down_since") or time.time(), facts),
                                         title=f"{name} is down", name=f"down-{name}", look=True)
                except trigmod.TriggerError as exc:
                    log.info("%s is down; no session started: %s", name, exc)
        if change.get("up"):
            wd = st.get("was_down") or {}
            mins = max(1, int(((wd.get("to") or 0) - (wd.get("from") or 0)) / 60))
            self.notify(f"{name} is back up", f"{biz['name']}: it was down for {mins} minute{'s' if mins != 1 else ''}", desk=False)
            self.phone_push(f"{name} is back up", f"{biz['name']}: down for {mins} min", "?open=today", f"down:{src['id']}")
        fresh = change.get("fresh") or []
        if fresh:
            title = f"new error in {biz['name']}" if len(fresh) == 1 else f"{len(fresh)} new errors in {biz['name']}"
            body = fresh[0]["title"] + (f" (and {len(fresh) - 1} more)" if len(fresh) > 1 else "")
            self.notify(title, body)
            self.phone_push(title, body, "?open=today", f"errors:{src['id']}")
            if auto.get("errors"):
                for err in fresh[:2]:      # the loudest two of one pass: the day's limit holds the rest back anyway
                    try:
                        if self.triggers.allow(biz["id"], "error", err["key"]):
                            continue
                        text = await self.error_task_text(src, err)
                        self.start_triggered(biz, "error", err["key"], text, title=f"fix: {err['title']}", name=f"fix-{err.get('ref') or 'error'}",
                                             step={"report": f"err:{err['key']}"[:64], "n": 0, "text": err["title"][:300]})
                    except trigmod.TriggerError as exc:
                        log.info("new error %s; no session started: %s", err["key"], exc)

    async def deploy_failed(self, biz: dict, root: str, target: dict) -> None:
        st = target.get("status") or {}
        key = f"{root}:{target.get('name')}:{st.get('at') or st.get('id') or st.get('detail') or ''}"
        if self.triggers.allow(biz["id"], "deploy", key):
            return
        try:
            log_text = await self.loop.run_in_executor(None, deploysmod.failure_log, target, st, root)
        except Exception as exc:  # noqa: BLE001
            log_text = ""
            log.info("no deploy log for %s: %s", root, exc)
        try:
            folder_first = dict(biz, folders=[root] + [p for p in biz.get("folders") or [] if p != root])
            self.start_triggered(folder_first, "deploy", key, trigmod.deploy_task(biz, root, target, log_text or ""),
                                 title=f"deploy failed: {target.get('name')}", name=f"deploy-{target.get('name') or 'fix'}")
        except trigmod.TriggerError as exc:
            log.info("deploy of %s failed; no session started: %s", root, exc)

    async def fire_hook(self, hook: dict | None, body: bytes, headers: dict | None = None, local: bool = False) -> dict:
        """Something posted to a hook (or `kcoder trigger` named it). Returns {"task"}; raises TriggerError with the
        status the poster gets."""
        if hook is None or not hook.get("enabled"):
            raise trigmod.TriggerError("no such hook", 404)
        biz = self.business.get(hook.get("business") or "")
        if biz is None:
            raise trigmod.TriggerError("no such hook", 404)
        headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}

        def last(ok: bool, text: str) -> None:
            self.triggers.update(hook["id"], last={"ts": time.time(), "ok": ok, "text": text[:200]})
            self.broadcast_business()
        if hook.get("secret") and not local and not trigmod.verify(hook["secret"], headers, body):
            last(False, "refused: the body was not signed with this hook's secret")
            raise trigmod.TriggerError("the body is not signed with this hook's secret", 401)
        if self.cap_reached():
            last(False, "not started: the daily spend cap is reached")
            raise trigmod.TriggerError("the daily spend cap is reached", 429)
        text = trigmod.body_text(body, headers.get("content-type") or "")
        key = f"{hook['id']}:{hashlib.sha256(body).hexdigest()[:16]}"
        sender = "this computer" if local else (headers.get("user-agent") or "")
        try:
            task = self.start_triggered(biz, "hook", key, trigmod.hook_task(hook, biz, text, sender), title=f"{hook['name']}: {trigmod.summary(body) or 'fired'}", name=hook["name"])
        except trigmod.TriggerError as exc:
            last(False, f"not started: {exc}")
            raise
        with self.triggers.lock:
            hook["count"] = int(hook.get("count") or 0) + 1
        last(True, "started a session")
        return {"task": task["id"]}

    def add_extra_routine(self, biz: dict, preset: str, name: str = "", text: str = "") -> dict:
        """One of the routines offered beside the three (business.EXTRAS), or the owner's own report ("custom")."""
        p = next((x for x in bizmod.EXTRAS if x["preset"] == preset), None)
        if p is None:
            if preset != "custom" or not name.strip() or not text.strip():
                raise ValueError("a routine of your own needs a name and what the report must answer")
            p = {"preset": "custom", "name": name.strip()[:60], "every": "week", "at": "09:00", "weekday": 0, "ask": text.strip()[:6000]}
        elif any(s.get("business") == biz["id"] and s.get("preset") == preset for s in self.schedules.items):
            raise ValueError(f"this project already has the {p['name']} routine")
        s = self.schedules.add(name=p["name"], repo=biz["notes"], text=p["ask"], trust="read", every=p["every"], at=p["at"], weekday=p["weekday"], pr=False)
        return self.schedules.update(s["id"], business=biz["id"], preset=p["preset"], report=True, **({"draft": p["draft"]} if p.get("draft") else {}))

    def business_state(self) -> dict:
        base = self.hook_base()
        return {"businesses": list(self.business.items), "reports": self.business.summaries(),
                "routines": [s for s in self.schedules.items if s.get("business")], "drafts": self.business.open_drafts(),
                "signals": self.signals.public(), "hooks": self.triggers.public(base), "hook_ready": bool(base)}

    def broadcast_business(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            self.loop.call_soon_threadsafe(self.broadcast_business)
            return
        self.broadcast_raw(json.dumps({"type": "business", **self.business_state()}))

    async def run_due_schedules(self) -> None:
        loop = asyncio.get_running_loop()
        for s in self.schedules.due():
            self.schedules.mark_started(s["id"], "")      # claimed before anything waits: it cannot be queued twice
            text, repo, trust, extra = s["text"], s["repo"], s.get("trust"), {}
            if s.get("business"):
                # a business routine: kcoder gathers the facts, a read-only session in the notes folder writes the report
                biz = self.business.get(s["business"])
                if biz is None:
                    self.schedules.remove(s["id"])
                    continue
                issues = None
                try:
                    bizmod.Businesses.ensure_notes(biz)
                    if s.get("draft") == "issues":
                        def find(b=biz):
                            me = bizmod.gh_login()
                            if not me:
                                raise RuntimeError("gh (the GitHub command line tool) is not signed in on this computer")
                            found = [i for p in b.get("folders") or [] if os.path.isdir(p) for i in bizmod.waiting_issues(p, me)]
                            return [i for i in found if not self.business.drafted(i["repo"], i["number"], i["updated"])][:bizmod.MAX_ISSUES]
                        issues = await loop.run_in_executor(None, find)
                        if not issues:      # nothing to answer: no session, no plan usage
                            self.schedules.update(s["id"], last_result={"ok": True, "text": "no issue is waiting for a reply", "ts": time.time()})
                            continue
                        text = bizmod.issues_prompt(biz, s, issues)
                    else:
                        days = bizmod.routine_days(s)
                        facts = await loop.run_in_executor(None, lambda b=biz, d=days: [bizmod.folder_facts(p, d, prs=True) for p in b.get("folders") or []])
                        for f in facts:
                            f["deploy"] = self.folder_deploys(f["path"])
                        if s.get("draft") in bizmod.DRAFT_KINDS:
                            text = bizmod.draft_prompt(biz, s, facts)
                        else:
                            said = await loop.run_in_executor(None, self.signals.facts_text, biz["id"], days)      # errors, money, uptime: asked now
                            deps = ""
                            if (bizmod.preset_of(s) or {}).get("facts") == "deps":      # the package managers' own audits, run by kcoder
                                deps = await loop.run_in_executor(None, lambda b=biz: "\n\n".join(bizmod.deps_facts(p) for p in b.get("folders") or [] if os.path.isdir(p)))
                            text = bizmod.routine_prompt(biz, s, facts, "\n\n".join(x for x in (deps, said, self._business_waiting(biz)) if x))
                except Exception as exc:  # noqa: BLE001
                    log.warning("routine %s (%s) could not start: %s", s["id"], s.get("name"), exc)
                    self.schedules.update(s["id"], last_result={"ok": False, "text": f"failed: {exc}"[:400], "ts": time.time()})
                    continue
                repo, trust = biz["notes"], "read"
                extra = {"report": True, "worktree": False, "extra_dirs": [p for p in biz.get("folders") or [] if os.path.isdir(p)],
                         "title": f"{s.get('name') or 'report'} · {biz['name']}", "business": biz["id"],
                         "name": f"{bizmod.slug(biz['name'])[:24]}-{bizmod.slug(s.get('name') or 'report')}"}
                if issues:
                    extra.update(draft="issues", issues=issues)
                elif s.get("draft") in bizmod.DRAFT_KINDS:
                    extra.update(draft=s["draft"])
            task = self.tasks.add(text, repo, provider=s.get("provider"), model=s.get("model"), trust=trust,
                                  name=extra.pop("name", None) or bizmod.slug(s.get("name") or "report") if extra else s.get("name"), schedule_id=s["id"])
            if extra:
                self.tasks.update(task["id"], **extra)
            self.schedules.update(s["id"], last_task=task["id"])
            log.info("schedule %s (%s) due: queued task %s", s["id"], s.get("name"), task["id"])
        if self.business.items:
            self.broadcast_business()
        await self.schedule_tasks()

    def update_chat_meta(self, sid: str, **fields) -> dict:
        session = self.sessions.get(sid)
        if session is not None:
            session.meta.update(fields)
            session.save_meta()
            meta = session.snapshot()
        else:
            meta = self.chats[sid]
            meta.update(fields)
            _atomic_write(os.path.join(session_dir(sid), "meta.json"), json.dumps(meta, indent=2))
        self.broadcast_chats()
        return meta

    # -- history / projects / search ------------------------------------

    def project_list(self) -> list:
        by_id: dict[str, dict] = {}
        for m in self.chats.values():
            p = m.get("project") or {}
            if not p.get("id"):
                continue
            entry = by_id.setdefault(p["id"], {**p, "chats": 0, "active": 0, "last_activity": 0})
            entry["chats"] += 1
            if not m.get("archived"):
                entry["active"] += 1
            entry["last_activity"] = max(entry["last_activity"], m.get("last_activity", 0))
            if "deploy" not in entry:
                d = self.deploy_summary(p.get("path"))
                entry["deploy"] = {"state": d["state"], "at": d["at"]} if d else None
        return sorted(by_id.values(), key=lambda p: p["last_activity"], reverse=True)

    def history(self, project: str | None = None, include_archived: bool = True, limit: int = 200) -> list:
        out = []
        for m in self.chats.values():
            if m.get("deleted"):
                continue
            if not include_archived and m.get("archived"):
                continue
            if project and (m.get("project") or {}).get("id") != project \
                    and (m.get("project") or {}).get("path") != project:
                continue
            out.append(self.chat_summary(m))
        out.sort(key=lambda m: (not m.get("pinned"), -m.get("last_activity", 0)))
        return out[:limit]

    def chat_summary(self, meta: dict) -> dict:
        session = self.sessions.get(meta["id"])
        m = session.snapshot() if session else dict(meta)
        m.setdefault("status", "archived")
        m["title"] = m.get("title") or m.get("name")
        return m

    def search(self, query: str, project: str | None = None, limit: int = 50) -> list:
        q = query.strip()
        if not q:
            return []
        results = []
        for m in self.chats.values():
            if m.get("deleted"):
                continue
            if project and (m.get("project") or {}).get("id") != project:
                continue
            sid = m["id"]
            session = self.sessions.get(sid)
            messages = session.engine.messages if session else load_messages(session_dir(sid))
            hits = chatlog.search_messages(messages, q)
            title_hit = q.lower() in (m.get("title") or m.get("name") or "").lower()
            if hits or title_hit:
                results.append({**self.chat_summary(m), "hits": hits})
            if len(results) >= limit:
                break
        results.sort(key=lambda r: -r.get("last_activity", 0))
        return results

    # -- events --------------------------------------------------------

    def _emit_threadsafe(self, sid: str, event: dict) -> None:
        try:
            self.loop.call_soon_threadsafe(self._on_engine_event, sid, event)
        except RuntimeError:
            pass  # loop already closed (daemon shutting down mid-turn)

    def _on_engine_event(self, sid: str, event: dict) -> None:
        """Runs on the event loop (via call_soon_threadsafe)."""
        session = self.sessions.get(sid)
        if session is None:
            return
        t = event["t"]
        if t == "usage":
            uncached = max(0, event["input"] - event.get("cache_read", 0) - event.get("cache_write", 0))
            if "cost" not in event:
                event["cost"] = round(pricing.cost(
                    event.get("model") or session.engine.model, uncached, event["output"],
                    event.get("cache_read", 0), event.get("cache_write", 0),
                ), 6)
            used = PROVIDERS.get(event.get("provider") or session.meta["provider"])
            if (used.kind if used else session.engine.provider.kind) in ("claude", "cli"):
                # covered by the user's Claude plan: keep the API-equivalent for
                # reference, but it is not money spent
                event["api_equivalent"] = event["cost"]
                event["cost"] = 0.0
                event["plan"] = True
            u = session.meta.setdefault("usage", {"input": 0, "output": 0, "calls": 0, "turns": 0})
            u.setdefault("cost", 0.0)
            u["input"] += event["input"]
            u["output"] += event["output"]
            u["cost"] = round(u["cost"] + event["cost"], 6)
            u["calls"] += 1
            if self.today["date"] != _today():
                self._load_today()
            self.today["input"] += event["input"]
            self.today["output"] += event["output"]
            self.today["cost"] += event["cost"]
            self.today["calls"] += 1
            self._log_usage(session, event)
            self._quota_warn(getattr(session.engine, "claude_account", None))
        elif t == "plan":
            share = session.meta.get("plan_share") or {}     # a saved None is a missing one
            session.meta["plan_share"] = share
            was = plan_capped(session.meta)
            old_reset = (share.get("window") or {}).get(event["limit"])
            if old_reset and event.get("resets_at") and time.time() >= float(old_reset) and float(event["resets_at"]) > float(old_reset) + 3600:
                share[event["limit"]] = 0.0        # a new window began: the share of the last one is not this one's
            if event.get("delta"):
                share[event["limit"]] = round(float(share.get(event["limit"]) or 0.0) + float(event["delta"]), 4)
            share["seen"] = time.time()
            share["window"] = {**(share.get("window") or {}), event["limit"]: event.get("resets_at")}
            now_capped = plan_capped(session.meta)
            if now_capped and not was:
                used, cap = now_capped
                self._record(session, {"t": "notice", "ts": time.time(), "kind": "plan_cap",
                                       "text": f"This session reached its cap: it has used {used:.0%} of the weekly plan limit, and its cap is {cap:.0%}. "
                                               "The turn was stopped and its queue waits. /cap with a higher number (or /cap off) lets it go on."})
                self.notify(f"{session.meta['name']} reached its plan cap", f"{used:.0%} of the weekly limit used, cap {cap:.0%}", session.id)
                if session.engine.busy:
                    session.engine.interrupt()
                self.broadcast_sessions()
            acct = getattr(session.engine, "claude_account", None)
            frame = {"type": "plan_usage", "usage": providers_plan_usage()}
            if acct:                 # a report from an added account: its own meters, beside the default account's
                frame.update(account=acct, account_usage=providers_plan_usage(acct))
            self.broadcast_raw(json.dumps(frame))
            self._quota_warn(acct)
        elif t == "account":
            # the automatic account switch moved the session at a plan limit
            session.meta["account"] = accountsmod.normalize(event.get("account"))
            session.save_meta()
            from .providers import _LIMIT_LABEL
            label = _LIMIT_LABEL.get(event.get("limit") or "", "plan limit")
            self._record(session, {"t": "system", "ts": time.time(), "kind": "account_switch",
                                   "text": f"The {label} is reached on this session's Claude account, so the session moved to {event.get('email')} and the message runs again there "
                                           "(automatic account switch, Settings)."})
            self.broadcast_sessions()
        elif t == "fallback":
            session.meta["fallback"] = None if event.get("restored") else {
                "provider": event.get("provider"), "model": event.get("model"), "since": event.get("since"), "reason": event.get("reason")}
        elif t == "approval_request":
            self.phone_push(f"{session.meta['name']} asks to run {event.get('name') or 'a tool'}", event.get("description") or "", "?open=inbox", f"approval:{event.get('id')}")
        elif t == "turn_start":
            session.meta["last_model"] = event.get("model")
            if event.get("shifted_from"):
                self._record(session, {"t": "info", "ts": time.time(), "kind": "quota_shift",
                                       "text": f"quota shift: this small turn runs on {event.get('model')} instead of {event.get('shifted_from')} "
                                               "(the weekly limit is on pace to run out early; Settings → weekly limit)"})
            session.meta.pop("interrupted", None)
            session.meta.pop("resume_text", None)
            session.save_messages()      # so a crash mid-turn keeps the user's message
            if (session.meta.get("project") or {}).get("git") or session.meta.get("worktree"):
                session.head_at_turn_start = stats.head(session.engine.cwd)
        elif t == "turn_model":
            session.meta["last_model"] = event.get("model")    # the plan default's actual pick, for the pane and the session list
        elif t == "turn_end":
            session.meta.pop("turn_pid", None)
            session.meta.setdefault("usage", {}).setdefault("turns", 0)
            session.meta["usage"]["turns"] += 1
            self.phone_push(f"{session.meta['name']} finished", (session.meta.get("title") or "the turn is done")[:200], f"?sid={session.id}&focus=1", f"done:{session.id}")
            if hasattr(session.engine.backend, "session_id"):
                session.meta["claude_session"] = session.engine.backend.session_id
            session.save_messages()
            if not session.meta.get("title") or chatlog.name_title(session.meta["title"], session.meta["name"]):
                # no title yet (a first turn that failed leaves none: the next one names it), or one that is
                # only an old session name, which handoffs used to copy forward
                session.meta["title"] = chatlog.auto_title(session.engine.messages, "")
        self._record(session, event)
        if t == "tool_call":
            if event.get("name") in proofmod.EDIT_TOOLS:
                proofmod.note_edit(session.meta)
                inp = event.get("input") or {}
                rel = peersmod.rel_path(session.meta, str(inp.get("file_path") or inp.get("path") or inp.get("notebook_path") or ""))
                if rel and peersmod.note_changed(session.meta, [rel]):
                    self.peer_overlap_check(session)
            elif event.get("name") in proofmod.SHELL_TOOLS:
                cmd = str((event.get("input") or {}).get("command") or "")
                kind = proofmod.check_kind(cmd)
                if kind and not proofmod.is_job_launch(cmd):      # a check sent off as a job is filed when the job ends
                    session.proof_calls[event.get("id")] = (cmd, kind)
        elif t == "tool_result" and event.get("id") in session.proof_calls:
            cmd, kind = session.proof_calls.pop(event.get("id"))
            self.loop.run_in_executor(None, self.proof_check, session, cmd, not event.get("is_error"), kind)
        if t in ("tool_call", "tool_result"):
            self._doing_changed()
        if t in ("status", "turn_start", "turn_model", "turn_end", "usage", "compaction", "fallback"):
            session.save_meta()
            self.broadcast_sessions()
        if t == "turn_end":
            self.broadcast_chats()
            self.finish_task(session, event.get("result") or "error")
            session.proof_calls.clear()
            # where the session stands now; work that just landed in review is checked by kcoder itself
            self.loop.run_in_executor(None, self.proof_stand, session, bool(session.meta.get("needs_review")) and event.get("result") == "ok")
            if (session.meta.get("project") or {}).get("git") or session.meta.get("worktree"):
                self.loop.run_in_executor(None, self._track_commits, session)
            root_ = (session.meta.get("project") or {}).get("path")
            if root_ and deploysmod.has_targets(root_):
                self.deploy_soon(root_)
            if event.get("result") == "ok":
                self.loop.call_later(0.2, self._advance_queue, sid)
            if self.cap_reached():
                self._record(session, {"t": "notice", "ts": time.time(),
                                       "text": f"daily spend cap of {pricing.fmt_usd(self.daily_cap())} reached; "
                                               "sessions are paused until the cap is raised or tomorrow"})

    # -- proof: what stands behind "done" (proof.py) ---------------------------------

    def _proof_tree(self, session: Session) -> str | None:
        try:
            return review.worktree_tree(session.engine.cwd)
        except Exception:  # noqa: BLE001  not a git repository, or git failed: there is no tree to file a check under
            return None

    def proof_check(self, session: Session, cmd: str, ok: bool, kind: str | None = None, exit_code: int | None = None, own: bool = False) -> None:
        """Worker thread. A check finished: file it under the tree it ran on."""
        tree = self._proof_tree(session)

        def keep():
            if session.closed or self.sessions.get(session.id) is not session:
                return
            c = proofmod.add_check(session.meta, cmd, ok, tree, kind, exit_code, own)
            if own:
                proofmod.record(session.meta)["tree"] = tree
                self._record(session, {"t": "system", "ts": time.time(), "text": f"check {'passed' if ok else 'failed'}: {c['cmd']}" + ("" if ok else f" (exit {exit_code})")})
                if session.pending_review and session.pending_review.get("kind") != "connector":      # the owner is deciding on a push right now
                    said = f"{c['cmd']} {'passed' if ok else 'FAILED'} on what {session.meta['name']} wants to {session.pending_review.get('kind')}"
                    self.notify(f"{session.meta['name']}: check {'passed' if ok else 'failed'}", said, session.id, desk=not ok)
                    self.phone_push(f"{session.meta['name']}: check {'passed' if ok else 'failed'}", said, "?open=inbox", f"check:{session.id}")
            session.save_meta()
            self.broadcast_sessions()
        self.loop.call_soon_threadsafe(keep)

    def proof_stand(self, session: Session, auto: bool = False) -> None:
        """Worker thread, at the end of a turn: which files the session stands on, and whether it changed any."""
        tree = self._proof_tree(session)
        info = session.meta.get("worktree")
        changed = bool((session.meta.get("proof") or {}).get("dirty"))
        try:
            if info and wt.is_attached(info):
                changed = bool(review.changes(info["path"], info.get("base")).get("files"))
            elif tree and not changed:
                changed = bool(subprocess.run(["git", "status", "--porcelain"], cwd=session.engine.cwd, capture_output=True, text=True, timeout=20).stdout.strip())
        except Exception:  # noqa: BLE001
            pass
        text = next((e.get("text") or "" for e in reversed(list(session.events)) if e.get("t") == "assistant_end"), "")
        files = None      # the files it changed, for the sessions working beside it (peers.py)
        try:
            if info and wt.is_attached(info):
                files = [f["path"] for f in review.changes(info["path"], info.get("base")).get("files") or []]
            elif tree:
                out = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=session.engine.cwd, capture_output=True, text=True, timeout=20).stdout
                top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=session.engine.cwd, capture_output=True, text=True, timeout=20).stdout.strip()
                files = [peersmod.rel_path(session.meta, os.path.join(top, line[3:].split(" -> ")[-1].strip().strip('"'))) for line in out.splitlines() if len(line) > 3] if top else None
        except Exception:  # noqa: BLE001
            files = None

        def keep():
            if session.closed or self.sessions.get(session.id) is not session:
                return
            if files is not None and peersmod.note_changed(session.meta, [f for f in files if f], replace=True):
                session.save_meta()
                self.peer_overlap_check(session)
                self.broadcast_sessions()
            if not changed and not (session.meta.get("proof") or {}).get("checks"):
                return
            proofmod.stand(session.meta, tree, changed, text)
            session.save_meta()
            self.broadcast_sessions()
            if auto:
                self.proof_run(session, auto=True)
        self.loop.call_soon_threadsafe(keep)

    # -- sessions of one repository know about each other (peers.py) -------------------

    def _take_peer_notes(self, sid: str) -> str:
        session = self.sessions.get(sid)
        if session is None:
            return ""
        text = peersmod.take_notes(session.meta)
        if text:
            self.loop.call_soon_threadsafe(self.broadcast_sessions)
        return text

    def peer_overlap_check(self, session: Session) -> None:
        """Loop thread. Two sessions changed the same file: both hear it once, before the merge does."""
        for other, files in peersmod.new_overlaps(self, session):
            for a, b in ((session, other), (other, session)):
                branch = (b.meta.get("worktree") or {}).get("branch") or ""
                peersmod.add_note(a, "kcoder", "kcoder", peersmod.overlap_note(b.meta.get("name") or b.id, branch, files))
                self._record(a, {"t": "notice", "ts": time.time(), "kind": "overlap", "peer": b.id,
                                 "text": f"{b.meta.get('name') or b.id} changed {peersmod.files_text(files)} too: the two sets of changes can conflict when they merge. Both agents are told with their next message."})
                a.save_meta()
            log.info("sessions %s and %s both changed %s", session.meta.get("name"), other.meta.get("name"), ", ".join(files[:6]))
        self.broadcast_sessions()

    def peer_tell(self, sender: Session | None, target_name: str, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            raise peersmod.PeerError("the note is empty")
        if len(text) > peersmod.MAX_NOTE:
            raise peersmod.PeerError(f"the note is longer than {peersmod.MAX_NOTE} characters: say it shorter")
        target = peersmod.find(self, sender, target_name)
        sender_id = sender.id if sender is not None else "owner"
        sender_name = (sender.meta.get("name") or sender.id) if sender is not None else "you"
        if not peersmod.allow(sender_id):
            raise peersmod.PeerError("too many notes in the last hour from this session")
        peersmod.add_note(target, sender_id, sender_name, text)
        self._record(target, {"t": "notice", "ts": time.time(), "kind": "peer", "peer": sender_id, "text": f"note from {sender_name}: {text}"})
        if sender is not None:
            self._record(sender, {"t": "system", "ts": time.time(), "kind": "peer", "peer": target.id, "text": f"note left for {target.meta.get('name') or target.id}: {text}"})
        target.save_meta()
        self.broadcast_sessions()
        busy = target.engine.busy
        return {"to": target.meta.get("name") or target.id, "sid": target.id, "busy": busy,
                "message": f"note left for {target.meta.get('name') or target.id}. " + ("It is working: its agent reads the note with its next message, not during this turn." if busy
                                                                                      else "It is idle: its agent reads the note with its next message, and its owner sees it in the chat now.")}

    def proof_run(self, session: Session, auto: bool = False, pushing: bool = False) -> dict | None:
        """kcoder runs the project's own check in the session's folder, as a job. With `auto` only when the setting
        allows it, something changed and no passing check stands behind these files already."""
        if any(getattr(j, "proof_own", False) and j.status in ("running", "stopping") for j in session.jobs.values()):
            return None
        if auto and not self.cfg.get("auto_check", True):
            return None
        if auto and not pushing:      # (a push waits inside the session's own turn: the files stand still while it does)
            v = proofmod.verdict(session.meta)
            if v is None or v["state"] == "checked" or session.engine.busy:
                return None
        cmd = proofmod.detect_check(session.engine.cwd)
        if not cmd:
            if auto:
                return None
            raise RequestError("kcoder could not tell how this project is checked: put the command in .kcoder/check (one line, like: npm test)")
        info = self.start_job(session, cmd, "check")
        job = session.jobs.get(info["id"])
        if job is not None:
            job.proof_own = True
        return info

    def _advance_queue(self, sid: str) -> None:
        session = self.sessions.get(sid)
        if session is None or session.engine.busy:
            return
        queue = session.meta.get("queue") or []
        if not queue:
            return
        if self.cap_reached() or plan_capped(session.meta):
            return
        task = queue.pop(0)
        session.meta["queue"] = queue
        text = task.get("text") if isinstance(task, dict) else str(task)
        images = [p for p in (task.get("images") or []) if isinstance(p, str) and os.path.isfile(p)] if isinstance(task, dict) else []
        files = [p for p in (task.get("files") or []) if isinstance(p, str) and os.path.isfile(p)] if isinstance(task, dict) else []
        try:
            self.record_user(session, text, images, files)
            session.engine.send(_with_files(text, files), images)
            self._record(session, {"t": "queue", "ts": time.time(), "remaining": len(queue), "started": text[:200]})
        except EngineBusy:
            queue.insert(0, task)
        session.save_meta()
        self.broadcast_sessions()

    def _record(self, session: Session, event: dict) -> None:
        """Assign a sequence number, persist, and fan out to subscribers.
        Safe to call from worker threads: it hops onto the event loop."""
        if threading.current_thread() is not threading.main_thread():
            self.loop.call_soon_threadsafe(self._record, session, event)
            return
        session.seq += 1
        event = secretsmod.mask_event(event) if event.get("t") != "text" else dict(event)
        event["seq"] = session.seq
        session.meta["last_activity"] = event.get("ts", time.time())
        if event["t"] in PERSISTED_EVENTS:
            session.events.append(event)
            session.append_event(event)
        frame = json.dumps({"type": "event", "sid": session.id, "seq": session.seq, "ev": event})
        for client in list(self.clients):
            if client.wants(session.id):
                client.queue.put_nowait(frame)

    def record_user(self, session: Session, text: str, images: list, files: list | None = None) -> None:
        ev = {
            "t": "user", "ts": time.time(), "text": text,
            "images": [os.path.basename(p) for p in images],
        }
        if files:
            ev["files"] = [os.path.basename(p) for p in files]
        self._record(session, ev)

    def _track_commits(self, session: Session) -> None:
        """Runs in a worker thread after a turn (and after explicit git actions)."""
        try:
            rows = stats.record_new_commits(session.id, session.engine.cwd,
                                            getattr(session, "head_at_turn_start", None), session.meta)
            session.head_at_turn_start = stats.head(session.engine.cwd)
        except Exception as exc:  # noqa: BLE001
            log.warning("commit tracking failed for %s: %s", session.id, exc)
            return
        if rows:
            def announce():
                for r in rows:
                    self._record(session, {"t": "git", "ts": time.time(), "commit": r["sha"][:7],
                                           "text": f"commit {r['sha'][:7]}: {r['subject']}"})
                self._hdr_at = 0
                self.broadcast_sessions()
            self.loop.call_soon_threadsafe(announce)

    def _log_usage(self, session: Session, event: dict) -> None:
        try:
            if self._usage_file is None:
                self._usage_file = open(paths.USAGE_LOG_PATH, "a", encoding="utf-8")
            self._usage_file.write(json.dumps({
                "ts": event["ts"],
                "date": dt.datetime.fromtimestamp(event["ts"]).strftime("%Y-%m-%d"),
                "sid": session.id,
                "provider": event.get("provider") or session.meta["provider"],
                "model": event.get("model"),
                "input": event["input"],
                "output": event["output"],
                "cache_read": event.get("cache_read", 0),
                "cache_write": event.get("cache_write", 0),
                "cost": event.get("cost", 0.0),
                "api_equivalent": event.get("api_equivalent", 0.0),
                "plan": bool(event.get("plan")),
                **({"account": session.engine.claude_account} if getattr(session.engine, "claude_account", None) else {}),   # an added Claude account: its own week
            }) + "\n")
            self._usage_file.flush()
            self._hdr_at = 0
        except OSError as exc:
            log.warning("usage log write failed: %s", exc)

    def sessions_frame(self) -> str:
        return json.dumps({
            "type": "sessions",
            "sessions": [s.snapshot() for s in self.sessions.values()],
            "stats": self.stats(),
        })

    def chats_frame(self) -> str:
        return json.dumps({"type": "chats", "chats": self.history(), "projects": self.project_list()})

    def _doing_changed(self) -> None:
        """A tool call started or returned somewhere: the background tab shows what every
        session is doing, so send a sessions frame, at most one every 1.5 s across all sessions."""
        if getattr(self, "_doing_timer", None) is not None:
            return

        def fire():
            self._doing_timer = None
            self.broadcast_sessions()
        self._doing_timer = self.loop.call_later(1.5, fire)

    def next_account(self, model: str, tried: list):
        """(account, email) of another Claude account of the user's that is signed in and has no limit
        reached for this model, or None. Only with the automatic account switch turned on."""
        if not self.cfg.get("account_switch") or not accountsmod.supported():
            return None
        from .providers import plan_block_for
        seen = {(providers_claude_auth(account=a).get("email") or "").lower() for a in tried}
        for acct in [None] + accountsmod.ids():
            if acct in tried:
                continue
            who = providers_claude_auth(account=acct)
            email = who.get("email")
            if not who.get("on_plan") or not email or email.lower() in seen:     # the same plan signed in twice is no help
                continue
            if plan_block_for(model, email):
                continue
            return acct, email
        return None

    def broadcast_sessions(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            self.loop.call_soon_threadsafe(self.broadcast_sessions)
            return
        frame = self.sessions_frame()
        for client in list(self.clients):
            client.queue.put_nowait(frame)

    def broadcast_chats(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            self.loop.call_soon_threadsafe(self.broadcast_chats)
            return
        frame = self.chats_frame()
        for client in list(self.clients):
            client.queue.put_nowait(frame)

    def broadcast_raw(self, frame: str, sid: str | None = None) -> None:
        for client in list(self.clients):
            if sid is None or client.wants(sid):
                client.queue.put_nowait(frame)


# ----------------------------------------------------------------------
# request handling
# ----------------------------------------------------------------------

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES = 12


def _write_uploads(updir: str, images: list) -> list:
    """Accept image paths (local clients) or {name, data_url} uploads (browser);
    uploads are written into `updir`. Returns the file paths."""
    out = []
    for img in (images or [])[:MAX_IMAGES]:
        if isinstance(img, str):
            if os.path.isfile(img):
                out.append(img)
            continue
        if isinstance(img, dict) and str(img.get("data_url") or "").startswith("data:image/"):
            header, _, b64 = img["data_url"].partition(",")
            mime = header[5:].split(";")[0]
            ext = mimetypes.guess_extension(mime) or ".png"
            if ext == ".jpe":
                ext = ".jpg"
            try:
                data = base64.b64decode(b64)
            except ValueError:
                continue
            if not data or len(data) > MAX_IMAGE_BYTES:
                continue
            os.makedirs(updir, exist_ok=True)
            name = f"{int(time.time() * 1000)}-{secrets.token_hex(3)}{ext}"
            path = os.path.join(updir, name)
            try:
                with open(path, "wb") as f:
                    f.write(data)
                out.append(path)
            except OSError:
                continue
    return out


def _save_images(session: Session, images: list) -> list:
    """Images for a message live with the session: <session dir>/uploads/."""
    paths_ = _write_uploads(os.path.join(session.dir, "uploads"), images)
    # a task's images were written elsewhere; copy them in so they survive with the session
    out = []
    updir = os.path.join(session.dir, "uploads")
    for p in paths_:
        if os.path.dirname(p) != updir:
            try:
                os.makedirs(updir, exist_ok=True)
                dest = os.path.join(updir, f"{int(time.time() * 1000)}-{secrets.token_hex(3)}{os.path.splitext(p)[1] or '.png'}")
                shutil.copyfile(p, dest)
                out.append(dest)
                continue
            except OSError:
                pass
        out.append(p)
    return out


MAX_FILE_BYTES = 64 * 1024 * 1024     # one attached file
MAX_FILES = 12
_PUT_PIECE = 1024 * 1024              # the most one "upload_put" piece may carry
_PUT_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")


def _upload_name(name: str) -> str:
    """A safe file name for an attachment that keeps what the user called it."""
    import unicodedata
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", base).strip("-.") or "file"
    stem, ext = os.path.splitext(base)
    return f"{int(time.time() * 1000)}-{secrets.token_hex(3)}-{stem[:60].strip('-.') or 'file'}{ext[:12]}"


def _upload_put(sid: str, req: dict) -> dict:
    """One piece of a file a client is attaching: written to <session dir>/uploads/<name>.part and
    renamed on the last piece. In pieces so a phone can send a large file through the relay, sealed."""
    updir = os.path.join(session_dir(sid), "uploads")
    try:
        data = base64.b64decode(str(req.get("data") or ""), validate=True)
    except ValueError:
        raise RequestError("that piece of the file did not arrive whole")
    if len(data) > _PUT_PIECE:
        raise RequestError("that piece of the file is too big")
    name = str(req.get("up") or "")
    if not name:
        os.makedirs(updir, exist_ok=True)
        for old in os.listdir(updir):      # uploads that never finished
            full = os.path.join(updir, old)
            try:
                if old.endswith(".part") and time.time() - os.path.getmtime(full) > 3600:
                    os.remove(full)
            except OSError:
                pass
        name = _upload_name(req.get("name"))
        open(os.path.join(updir, name + ".part"), "wb").close()
    elif not _PUT_NAME_RE.match(name) or ".." in name or name.endswith(".part"):
        raise RequestError("no such upload")
    part = os.path.join(updir, name + ".part")
    if not os.path.isfile(part):
        raise RequestError("no such upload")
    size = os.path.getsize(part) + len(data)
    if size > MAX_FILE_BYTES:
        try:
            os.remove(part)
        except OSError:
            pass
        raise RequestError(f"too big to attach ({MAX_FILE_BYTES // (1024 * 1024)} MB max)")
    with open(part, "ab") as f:
        f.write(data)
    if req.get("last"):
        os.replace(part, os.path.join(updir, name))
    return {"up": name, "size": size}


def _claim_uploads(from_sid: str, session: Session, names) -> list:
    """Paths of finished uploads named by a client. They were sent to `from_sid`; when that session
    has handed off, they move to the session the message really goes to."""
    out = []
    src = os.path.join(session_dir(from_sid), "uploads")
    dest = os.path.join(session.dir, "uploads")
    for name in (names or [])[:MAX_FILES]:
        name = str(name or "")
        if not _PUT_NAME_RE.match(name) or ".." in name or name.endswith(".part"):
            continue
        full = os.path.join(src, name)
        if not os.path.isfile(full):
            continue
        if src != dest:
            try:
                os.makedirs(dest, exist_ok=True)
                shutil.move(full, os.path.join(dest, name))
                full = os.path.join(dest, name)
            except OSError:
                pass
        out.append(full)
    return out


def _with_files(text: str, files: list) -> str:
    """The message as the model gets it: attached files are named by path, for it to read."""
    if not files:
        return text
    note = "(attached file" + ("" if len(files) == 1 else "s") + ", saved on this machine: " + ", ".join(files) + " - read as needed)"
    return f"{text}\n\n{note}" if text.strip() else note


def _save_task_images(tid: str, images: list) -> list:
    return _write_uploads(os.path.join(paths.DATA_DIR, "task-uploads", tid), images)


async def _dispatch(manager: Manager, client: Client, req: dict) -> dict:
    t = req.get("type")

    if t == "ping":
        return {"pong": time.time(), "version": __version__}

    if t == "upload":
        # an image a message carried, in pieces over the socket: through the relay the socket is sealed,
        # so a phone reads its images without the relay seeing them (or the daemon token in a URL)
        sid, name = str(req.get("sid") or ""), str(req.get("name") or "")
        if not _UPLOAD_RE.match(f"/uploads/{sid}/{name}") or ".." in name:
            raise RequestError("no such image")
        full = os.path.join(session_dir(sid), "uploads", name)
        ctype = mimetypes.guess_type(full)[0] or ""
        if not os.path.isfile(full) or not ctype.startswith("image/"):
            raise RequestError("no such image")
        offset = max(0, int(req.get("offset") or 0))
        size = os.path.getsize(full)
        with open(full, "rb") as f:
            f.seek(offset)
            part = f.read(_UPLOAD_PIECE)
        return {"data": base64.b64encode(part).decode("ascii"), "ctype": ctype, "size": size, "more": offset + len(part) < size}

    if t == "upload_put":
        return _upload_put(_session(manager, req.get("sid")).id, req)

    if t == "list":
        return {"sessions": [s.snapshot() for s in manager.sessions.values()], "stats": manager.stats()}

    if t == "stats":
        return {"stats": manager.stats()}

    if t == "brief":
        # the morning brief: what every session did since `since` (default 24h), what waits on you, what is in review
        since = req.get("since")
        try:
            since = float(since) if since else None
        except (TypeError, ValueError):
            since = None
        data = await asyncio.get_running_loop().run_in_executor(None, briefmod.build, manager, since)
        return {"brief": data, "markdown": briefmod.to_markdown(data)}

    if t == "templates":
        # session templates: one-click starts with repo, provider, model, trust, first task and queue
        action = req.get("action") or "list"
        tpls = [x for x in (manager.cfg.get("templates") or []) if isinstance(x, dict) and x.get("name")]
        if action == "save":
            tpl = {k: req.get(k) for k in ("name", "cwd", "provider", "model", "trust", "task", "queue", "worktree")}
            tpl["name"] = str(tpl.get("name") or "").strip()[:60]
            if not tpl["name"]:
                raise RequestError("a template needs a name")
            tpl["queue"] = [str(x).strip() for x in (tpl.get("queue") or []) if str(x).strip()]
            tpl["id"] = str(req.get("template") or uuid.uuid4().hex[:8])     # "id" is the request id on the wire
            tpls = [x for x in tpls if x.get("id") != tpl["id"] and x.get("name") != tpl["name"]] + [tpl]
            manager.cfg["templates"] = tpls
            config.save({"templates": tpls})
        elif action == "remove":
            tpls = [x for x in tpls if x.get("id") != str(req.get("template")) and x.get("name") != str(req.get("template"))]
            manager.cfg["templates"] = tpls
            config.save({"templates": tpls})
        elif action == "run":
            key = str(req.get("template") or req.get("name") or "")
            tpl = next((x for x in tpls if x.get("id") == key or x.get("name") == key), None)
            if tpl is None:
                raise RequestError(f"no template named {key!r}")
            fields = {"type": "create", "cwd": tpl.get("cwd") or req.get("cwd") or os.getcwd(), "provider": tpl.get("provider") or None,
                      "model": tpl.get("model") or None, "trust": tpl.get("trust") or None, "task": tpl.get("task") or "", "queue": tpl.get("queue") or [],
                      "worktree": tpl.get("worktree"), "name": req.get("session_name") or None, "title": None}
            fields = {k: v for k, v in fields.items() if v is not None}
            return await _dispatch(manager, client, fields)
        elif action != "list":
            raise RequestError(f"unknown templates action: {action}")
        return {"templates": sorted(tpls, key=lambda x: x.get("name", "").lower())}

    if t == "config":
        if "daily_cap_usd" in req:
            try:
                cap = max(0.0, float(req["daily_cap_usd"] or 0))
            except (TypeError, ValueError):
                raise RequestError("daily_cap_usd must be a number")
            manager.cfg["daily_cap_usd"] = cap
            config.save({"daily_cap_usd": cap})
            manager.broadcast_sessions()
        if req.get("default_trust") in TRUST_LEVELS:
            manager.cfg["default_trust"] = req["default_trust"]
            config.save({"default_trust": req["default_trust"]})
        if "fun" in req:
            manager.cfg["fun"] = bool(req["fun"])
            config.save({"fun": bool(req["fun"])})
        if "auto_publish" in req:
            manager.cfg["auto_publish"] = bool(req["auto_publish"])
            config.save({"auto_publish": bool(req["auto_publish"])})
        if "connector_approvals" in req:
            manager.cfg["connector_approvals"] = bool(req["connector_approvals"])
            config.save({"connector_approvals": bool(req["connector_approvals"])})
        if "plan_price_usd" in req:
            try:
                price = max(0.0, float(req["plan_price_usd"] or 0))
            except (TypeError, ValueError):
                raise RequestError("plan_price_usd must be a number")
            manager.cfg["plan_price_usd"] = price
            config.save({"plan_price_usd": price})
        if "claude_account" in req:
            acct = accountsmod.normalize(str(req["claude_account"] or ""))
            manager.cfg["claude_account"] = acct
            config.save({"claude_account": acct})
        if "storage_keep_days" in req:
            try:
                keep = int(float(req["storage_keep_days"] or 0))
            except (TypeError, ValueError):
                raise RequestError("days must be a number")
            if keep and keep < 7:
                raise RequestError("keep archived chats for at least 7 days (0 keeps them for ever)")
            manager.cfg["storage_keep_days"] = keep
            config.save({"storage_keep_days": keep})
            if keep:      # the first cleanup now, not at the next six-hourly pass
                task = asyncio.create_task(manager.purge(storagemod.old_chats(dict(manager.chats), set(manager.sessions), keep)))
                manager._purging = task      # held so the task is not collected mid-run
        if "ci_autofix" in req:
            manager.cfg["ci_autofix"] = bool(req["ci_autofix"])
            config.save({"ci_autofix": bool(req["ci_autofix"])})
        if "agent_fallback" in req:
            manager.cfg["agent_fallback"] = bool(req["agent_fallback"])
            config.save({"agent_fallback": bool(req["agent_fallback"])})
        if "auto_check" in req:
            manager.cfg["auto_check"] = bool(req["auto_check"])
            config.save({"auto_check": bool(req["auto_check"])})
        if "account_switch" in req:
            manager.cfg["account_switch"] = bool(req["account_switch"])
            config.save({"account_switch": bool(req["account_switch"])})
        if "browser" in req:
            manager.cfg["browser"] = bool(req["browser"])
            config.save({"browser": bool(req["browser"])})
        if "browser_sites" in req:
            raw = req["browser_sites"] if isinstance(req["browser_sites"], list) else re.split(r"[\s,]+", str(req["browser_sites"] or ""))
            sites = []
            for x in raw:
                c = browsermod.clean_site(x)
                if c and c not in sites:
                    sites.append(c)
            manager.cfg["browser_sites"] = sites[:100]
            config.save({"browser_sites": sites[:100]})
        if "handoff" in req:
            manager.cfg["handoff"] = bool(req["handoff"])
            config.save({"handoff": bool(req["handoff"])})
            for s_ in manager.sessions.values():
                s_.engine.on_handoff = (lambda summary, text, images, sid=s_.id: manager.loop.call_soon_threadsafe(manager._handoff, sid, summary, text, images)) if req["handoff"] else None
        if req.get("commit_email") in ("noreply", "public"):
            manager.cfg["commit_email"] = req["commit_email"]
            config.save({"commit_email": req["commit_email"]})
        if "ai_trailer" in req:
            manager.cfg["ai_trailer"] = str(req["ai_trailer"] or "").strip()[:200]
            config.save({"ai_trailer": manager.cfg["ai_trailer"]})
        if req.get("review_required") in ("push", "commit", "none"):
            manager.cfg["review_required"] = req["review_required"]
            config.save({"review_required": req["review_required"]})
            manager.broadcast_sessions()
        if "max_concurrent" in req:
            try:
                n = max(1, min(20, int(req["max_concurrent"])))
            except (TypeError, ValueError):
                raise RequestError("max_concurrent must be a number")
            manager.cfg["max_concurrent"] = n
            config.save({"max_concurrent": n})
            asyncio.get_running_loop().create_task(manager.schedule_tasks())
        if "effort" in req:
            from .providers import EFFORT_LEVELS
            level = str(req["effort"] or "").strip().lower()
            if level not in EFFORT_LEVELS:
                raise RequestError("effort must be one of " + ", ".join(EFFORT_LEVELS))
            manager.cfg["effort"] = level
            config.save({"effort": level})
        if "routing_enabled" in req:
            r = dict(manager.cfg.get("routing") or {}); r["enabled"] = bool(req["routing_enabled"])
            manager.cfg["routing"] = r
            config.save({"routing": r})
        if "fallback_enabled" in req:
            fb = dict(manager.cfg.get("fallback") or {})
            fb.pop("to_api", None)
            if "fallback_enabled" in req:
                fb["enabled"] = bool(req["fallback_enabled"])
            manager.cfg["fallback"] = fb
            config.save({"fallback": fb})
        if "pr_screenshots" in req:
            manager.cfg["pr_screenshots"] = bool(req["pr_screenshots"])
            config.save({"pr_screenshots": bool(req["pr_screenshots"])})
        if any(k in req for k in ("quota_limit_tokens", "quota_reset_weekday", "quota_reset_hour", "quota_shift")):
            qc = dict(manager.cfg.get("quota") or {})
            try:
                if "quota_limit_tokens" in req:
                    qc["limit_tokens"] = max(0, int(float(req["quota_limit_tokens"] or 0)))
                if "quota_reset_weekday" in req:
                    qc["reset_weekday"] = int(req["quota_reset_weekday"]) % 7
                if "quota_reset_hour" in req:
                    qc["reset_hour"] = max(0, min(23, int(req["quota_reset_hour"])))
            except (TypeError, ValueError):
                raise RequestError("quota settings must be numbers")
            if "quota_shift" in req:
                qc["shift"] = bool(req["quota_shift"])
            manager.cfg["quota"] = qc
            config.save({"quota": qc})
            quotamod.invalidate()
            manager.broadcast_sessions()
        if "preview_idle_minutes" in req:
            try:
                manager.cfg["preview_idle_minutes"] = max(1, int(req["preview_idle_minutes"]))
            except (TypeError, ValueError):
                raise RequestError("preview_idle_minutes must be a number")
            config.save({"preview_idle_minutes": manager.cfg["preview_idle_minutes"]})
        if any(k in req for k in ("conditions_enabled", "conditions_snow", "conditions_btc", "conditions_moon", "conditions_follow", "conditions_place", "conditions_latlon")):
            cc = conditions.settings(manager.cfg)
            for k in ("enabled", "snow", "btc", "moon", "follow"):
                if "conditions_" + k in req:
                    cc[k] = bool(req["conditions_" + k])
            if "conditions_place" in req:
                cc["place"]["name"] = str(req["conditions_place"] or "").strip()[:40] or conditions.DEFAULT_PLACE["name"]
            if "conditions_latlon" in req:
                try:
                    lat, lon = (float(x) for x in str(req["conditions_latlon"]).replace(";", ",").split(",")[:2])
                except ValueError:
                    raise RequestError("lat, lon must be two numbers, for example 40.5884, -111.6386")
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise RequestError("lat must be within -90..90 and lon within -180..180")
                cc["place"]["lat"], cc["place"]["lon"] = lat, lon
            manager.cfg["conditions"] = cc
            config.save({"conditions": cc})
            manager._cond_wake.set()
        return {"config": {k: v for k, v in manager.cfg.items() if k != "pricing"}, "stats": manager.stats()}

    if t == "projects":
        return {"projects": manager.project_list()}

    if t == "repos":
        return {"local": repos.local_repos(), "github": repos.github_repos() if req.get("github", True) else [],
                "projects_dir": repos.projects_dir()}

    if t == "clone":
        spec = repos.parse_spec(req.get("spec") or "")
        if not spec:
            raise RequestError("expected owner/name or a GitHub URL")
        try:
            path = await asyncio.get_running_loop().run_in_executor(None, repos.clone, spec, req.get("dest_dir"))
        except Exception as exc:  # noqa: BLE001
            raise RequestError(f"clone failed: {exc}")
        return {"path": path, "spec": spec}

    if t == "providers":
        loop = asyncio.get_running_loop()
        if req.get("refresh"):      # "check again" in the setup dialog: ask each agent program now
            from . import agents as agentsmod
            agentsmod._status_cache.clear()
        return {"providers": await loop.run_in_executor(None, setup.providers_info),
                "github": await loop.run_in_executor(None, setup.github_status)}

    if t == "github":
        return {"github": await asyncio.get_running_loop().run_in_executor(None, setup.github_status, bool(req.get("refresh")))}

    if t == "connect":
        # first-run sign-in from the app: API key providers are validated and
        # saved here; Claude Code install / sign-in run in the user's Terminal
        pid = str(req.get("provider") or "")
        action = str(req.get("action") or "")
        loop = asyncio.get_running_loop()
        try:
            if pid == "github":
                if action in ("login", "switch"):
                    cmd = setup.gh_login_command() if action == "login" else setup.gh_switch_command()
                    if await loop.run_in_executor(None, setup.open_terminal, cmd):
                        msg = "A Terminal window opened and your browser will follow. Sign in there, then click Check again."
                    else:
                        msg = f"Could not open a terminal. Run this yourself: {cmd}"
                    return {"message": msg}
                st = await loop.run_in_executor(None, setup.github_status, True)
                if st["connected"]:
                    await loop.run_in_executor(None, identity.ensure_credential_helper)
                    st = await loop.run_in_executor(None, setup.github_status, False)
                return {"message": f"GitHub connected as @{st['login']}" if st["connected"] else "GitHub is not connected yet", "github": st}
            if pid == "claude" and action in ("install", "login"):
                from .providers import forget_claude_auth
                forget_claude_auth()
                cmd = setup.claude_install_command() if action == "install" else setup.claude_login_command()
                if await loop.run_in_executor(None, setup.open_terminal, cmd):
                    msg = "A Terminal window opened. Follow the steps there, then click Check again."
                else:
                    msg = f"Could not open a terminal. Run this yourself: {cmd}"
                return {"message": msg}
            if action == "default":
                setup.make_default(pid)
                msg = f"{PROVIDERS[pid].label} is now the default provider" if pid in PROVIDERS else "unknown provider"
            elif pid == "claude":
                msg = await loop.run_in_executor(None, setup.use_claude)
            else:
                msg = await loop.run_in_executor(None, setup.connect_api_key, pid, str(req.get("api_key") or ""))
        except ValueError as exc:
            raise RequestError(str(exc))
        return {"message": msg, "providers": await loop.run_in_executor(None, setup.providers_info)}

    if t == "claude_login":
        # sign in to the Claude plan from the page: kcoderd runs `claude auth login` under a pty and the
        # page shows the link and takes the code (start | status | code | cancel)
        from .providers import forget_claude_auth
        action = str(req.get("action") or "status")
        if action == "start":
            forget_claude_auth()
        r = await asyncio.get_running_loop().run_in_executor(None, setup.claude_login, action, str(req.get("code") or ""),
                                                             str(req.get("account") or "") or None)
        if r.get("done"):
            r["claude"] = await asyncio.get_running_loop().run_in_executor(None, setup.claude_status)
        return r

    if t == "skills":
        # the custom agents kcoder hands to Claude Code: list, turn one on or off, add a folder of them
        from . import skills as skillsmod
        action = req.get("action") or "list"
        try:
            if action in ("enable", "disable"):
                items = skillsmod.set_enabled(str(req.get("skill") or ""), action == "enable")
            elif action == "add_dir":
                items = skillsmod.add_dir(str(req.get("path") or ""))
            else:
                items = skillsmod.list_skills()
        except KeyError:
            raise RequestError("no such skill")
        except FileNotFoundError as exc:
            raise RequestError(f"no such folder: {exc}")
        return {"skills": items, "dirs": skillsmod.dirs()}

    if t == "claude_plan":
        # the Claude account kcoder runs on: status, and clearing limits the user reset themselves
        from .providers import clear_plan_limits, forget_claude_auth
        action = req.get("action")
        if action == "clear_limits":
            clear_plan_limits(str(req.get("email") or "") or None)
        elif action == "remove_account":
            acct = accountsmod.normalize(str(req.get("account") or ""))
            if not acct:
                raise RequestError("no such account")
            busy = [s.meta["name"] for s in manager.sessions.values() if getattr(s.engine, "claude_account", None) == acct and s.engine.busy]
            if busy:
                raise RequestError(f"{', '.join(busy[:3])} {'is' if len(busy) == 1 else 'are'} working on this account; stop or wait first")
            for s in manager.sessions.values():       # its sessions go back to the default account
                if getattr(s.engine, "claude_account", None) == acct:
                    s.engine.claude_account = None
                    s.meta["account"] = None
                    s.save_meta()
            if manager.cfg.get("claude_account") == acct:
                manager.cfg["claude_account"] = None
                config.save({"claude_account": None})
            await asyncio.get_running_loop().run_in_executor(None, accountsmod.remove, acct)
            forget_claude_auth()
            manager.broadcast_sessions()
        elif action == "new_sessions":
            acct = accountsmod.normalize(str(req.get("account") or ""))
            manager.cfg["claude_account"] = acct
            config.save({"claude_account": acct})
        return {"claude": await asyncio.get_running_loop().run_in_executor(None, setup.claude_status)}

    if t == "connectors":
        # the MCP servers Claude Code knows (claude.ai connectors and servers added by hand) and their health;
        # add a server by URL or remove one; the claude.ai ones are managed on claude.ai (Settings > Connectors)
        from .providers import claude_path, CLAUDE_BIN, _claude_env
        action = str(req.get("action") or "list")
        exe = claude_path() or CLAUDE_BIN
        if not shutil.which(exe) and not os.path.exists(exe):
            return {"connectors": [], "error": "Claude Code is not installed"}

        def run(args, timeout=60):
            try:
                r = subprocess.run([exe, "mcp", *args], capture_output=True, text=True, timeout=timeout, env=_claude_env())
                return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
            except subprocess.TimeoutExpired:
                return 1, "timed out"

        def listing():
            code, out = run(["list"])
            rows = []
            for line in out.splitlines():
                m = re.match(r"^(.+?): (\S+)(?: \((\w+)\))? - (.+)$", line.strip())
                if not m:
                    continue
                name, target, kind, health = m.groups()
                ok = "Connected" in health
                rows.append({"name": name, "target": target, "kind": kind or ("http" if target.startswith("http") else "stdio"), "health": health.strip(" ✔✗✘!"),
                             "ok": ok, "auth": "auth" in health.lower(), "claude_ai": name.startswith("claude.ai ")})
            return rows, (out if code else "")

        if action == "add":
            name = re.sub(r"[^A-Za-z0-9._ -]", "", str(req.get("name") or "")).strip()[:60]
            url = str(req.get("url") or "").strip()
            if not name or not re.match(r"^https?://\S+$", url):
                return {"error": "a name and an http(s) URL are needed"}
            # off the event loop, like the listing: `claude mcp` can take seconds, and every session stood still meanwhile
            code, out = await asyncio.get_running_loop().run_in_executor(None, run, ["add", "--transport", "http", "--scope", "user", name, url])
            if code:
                return {"error": out[-300:] or "claude mcp add failed"}
        elif action == "remove":
            name = str(req.get("name") or "").strip()
            if not name or name.startswith("claude.ai "):
                return {"error": "claude.ai connectors are removed on claude.ai, under Settings > Connectors"}
            code, out = await asyncio.get_running_loop().run_in_executor(None, run, ["remove", "--scope", "user", name])
            if code:
                code, out = await asyncio.get_running_loop().run_in_executor(None, run, ["remove", name])
            if code:
                return {"error": out[-300:] or "claude mcp remove failed"}
        rows, err = await asyncio.get_running_loop().run_in_executor(None, listing)
        return {"connectors": rows, "error": err[-300:] if err and not rows else ""}

    if t == "quota":
        # the weekly plan limit meter in full (the daily series of the window included)
        loop = asyncio.get_running_loop()
        data = await loop.run_in_executor(None, quotamod.status, manager.cfg, None, True, accountsmod.normalize(req.get("account")))
        return {"quota": data}

    if t == "handoffs":
        # every handoff summary written so far (archived sessions included), newest first
        sid_ = str(req.get("sid") or "")
        rows = await asyncio.get_running_loop().run_in_executor(None, handoff_list, sid_ or None)
        return {"handoffs": rows}

    if t == "conditions":
        if req.get("refresh") and time.time() - getattr(manager, "_cond_at", 0) > 60 and not conditions.disabled():
            manager._cond_at = time.time()
            pl = await asyncio.get_running_loop().run_in_executor(None, conditions.refresh, manager.cfg)
            manager.broadcast_raw(json.dumps({"type": "conditions", **pl}))
            return {"conditions": pl}
        return {"conditions": conditions.payload(manager.cfg)}

    if t == "stats_full":
        return await asyncio.get_running_loop().run_in_executor(None, stats.full, int(req.get("days") if req.get("days") is not None else 30), req.get("date") or None,
                                                                req.get("start") or None, req.get("end") or None)

    if t == "wrapped":
        # kcoder Wrapped: due cards (a finished week on Monday, a finished month on the 1st), any period on demand, the archive
        action = req.get("action") or "due"
        loop = asyncio.get_running_loop()
        if action == "due":
            return {"due": wrappedmod.due(), "keys": wrappedmod.current_keys()}
        if action == "keys":
            return {"keys": wrappedmod.current_keys()}
        if action == "list":
            return {"cards": wrappedmod.archive(), "keys": wrappedmod.current_keys()}
        if action == "seen":
            wrappedmod.mark_seen(str(req.get("key") or ""))
            return {"ok": True}
        if action == "get":
            try:
                card = await loop.run_in_executor(None, wrappedmod.get, str(req.get("key") or ""), req.get("verb") or None, bool(req.get("fresh")))
            except ValueError as exc:
                raise RequestError(str(exc))
            return {"card": card}
        raise RequestError(f"unknown wrapped action: {action}")

    if t == "deploys":
        # deploy status per repo: list (cached), refresh (ask the CLIs now), open (the failed log into a session)
        action = req.get("action") or "list"
        loop = asyncio.get_running_loop()
        root = req.get("root")
        if not root and req.get("sid"):
            root = ((_session(manager, req.get("sid")).meta.get("project") or {}).get("path"))
        if root:
            root = os.path.realpath(os.path.expanduser(str(root)))   # project paths are real paths (macOS: /tmp is /private/tmp)
        if action == "list":
            roots = [root] if root else manager.deploy_roots()
            return {"deploys": {r: manager.deploy_summary(r) for r in roots}, "targets": {r: deploysmod.detect(r) for r in roots}}
        if not root or not os.path.isdir(root):
            raise RequestError("no repo for that")
        if action == "refresh":
            entry = await loop.run_in_executor(None, manager.deploy_refresh, root)
            return {"deploy": manager.deploy_summary(root), "entry": entry}
        if action == "open":
            entry = manager.deploy_entry(root) or await loop.run_in_executor(None, manager.deploy_refresh, root)
            name = req.get("target")
            targets = [t for t in entry.get("targets") or [] if not name or t.get("name") == name]
            failed = [t for t in targets if t["status"].get("state") == "failed"] or targets
            if not failed:
                raise RequestError("no deploy target in this repo")
            tgt = failed[0]
            report = await loop.run_in_executor(None, deploysmod.failure_log, tgt, tgt["status"], root)
            # the session: the one asked for, else a live idle session of this repo, else a new one
            sess = manager.sessions.get(req.get("sid")) if req.get("sid") else None
            if sess is None:
                cands = [s_ for s_ in manager.sessions.values() if ((s_.meta.get("project") or {}).get("path")) == root]
                cands.sort(key=lambda s_: (s_.engine.busy, -(s_.meta.get("last_activity") or 0)))
                sess = cands[0] if cands else None
            if sess is None:
                prov = auth.default_provider()
                sess = await manager.create_async(cwd=root, provider=prov, model=None, name=None, trust=manager.cfg.get("default_trust") or "write", worktree=None,
                                      title=f"deploy failed: {tgt['name']}")
            text = (f"The {tgt['provider']} deploy of `{tgt['name']}` is {tgt['status'].get('state')}.\n\n{report}\n\n"
                    "Find the cause in this repo, fix it, run the relevant checks or build locally, and commit. Do not deploy from here: "
                    "the next push triggers the deploy. If the failure is not caused by this repo, say so and stop.")
            manager._record(sess, {"t": "git", "ts": time.time(), "kind": "deploy", "text": f"deploy log of {tgt['provider']} {tgt['name']} ({tgt['status'].get('state')}) sent to this session"})
            if sess.engine.busy:
                sess.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
                sess.save_meta()
                manager.broadcast_sessions()
                return {"sid": sess.id, "queued": True}
            try:
                manager.record_user(sess, text, [])
                sess.engine.send(text, [])
            except EngineBusy:
                sess.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
                sess.save_meta()
                return {"sid": sess.id, "queued": True}
            return {"sid": sess.id, "queued": False}
        raise RequestError(f"unknown deploys action: {action}")

    if t == "stats_csv":
        # the daily table as CSV for the range the stats page shows (the app saves it through the native dialog)
        return await asyncio.get_running_loop().run_in_executor(None, stats.csv_export, int(req.get("days") if req.get("days") is not None else 30), req.get("date") or None,
                                                                req.get("start") or None, req.get("end") or None)

    if t == "notify":
        # a desktop notification on behalf of a client that has no Notification
        # API of its own (the native window); macOS only, best effort
        title = str(req.get("title") or "kcoder")[:120]
        body = str(req.get("body") or "")[:240]
        if sys.platform == "darwin" and not client.phone:      # a phone gets pushes; it does not ring the Mac
            manager.desk_post(title, body, force=True)         # the app asked because its window is not in front
            return {"sent": True}
        return {"sent": False}

    if t == "focus":
        # the app says whether its window is in front, so a notice can stay a toast there
        client.focused = bool(req.get("on")) and not client.phone
        return {}

    if t == "ui_state":
        # the app's layout (panes, order, view), so it survives a wiped
        # browser profile and follows the user to another window
        if "state" in req:
            data = req["state"]
            if not isinstance(data, dict):
                raise RequestError("state must be an object")
            text = json.dumps(data)
            if len(text) > 200_000:
                raise RequestError("ui state too large")
            _atomic_write(paths.UI_STATE_PATH, text)
            return {"saved": True}
        try:
            with open(paths.UI_STATE_PATH, "r", encoding="utf-8") as f:
                return {"state": json.load(f)}
        except (FileNotFoundError, json.JSONDecodeError):
            return {"state": None}

    if t == "update":
        action = req.get("action") or "status"
        if action == "check":
            await asyncio.get_running_loop().run_in_executor(None, updater.check)
            manager._upd_at = 0
            manager.broadcast_sessions()
        elif action == "apply":
            return _begin_restart(manager, apply=True, force=bool(req.get("force")))
        return {"update": updater.status_summary()}

    if t == "restart":
        return _begin_restart(manager, force=bool(req.get("force")))

    if t == "uninstall":
        busy = manager.busy_names()
        if busy and not req.get("force"):
            raise RequestError(f"{len(busy)} session(s) are still working ({', '.join(busy[:3])})")
        uninstaller.run(bool(req.get("delete_history")), bool(req.get("delete_keys")), wait_pid=os.getpid())
        manager.restarting = True
        manager.loop.call_later(0.5, manager.stop.set)
        return {"uninstalling": True, "delete_history": bool(req.get("delete_history")), "delete_keys": bool(req.get("delete_keys"))}

    if t == "history":
        return {"chats": manager.history(req.get("project"), not req.get("active_only"), int(req.get("limit") or 200)),
                "projects": manager.project_list()}

    if t == "storage":
        cleaned = None
        if (req.get("action") or "get") == "clean":
            try:
                days = float(req.get("days") or 0)
            except (TypeError, ValueError):
                days = 0
            if days < 7:
                raise RequestError("a cleanup takes archived chats last used at least 7 days ago")
            cleaned = await manager.purge(storagemod.old_chats(dict(manager.chats), set(manager.sessions), days))
            log.info("storage: removed %d archived chats older than %d days (%s)", cleaned["chats"], days, storagemod.human(cleaned["bytes"]))
        got = await asyncio.get_running_loop().run_in_executor(None, storagemod.measure, dict(manager.chats), set(manager.sessions))
        out = {"storage": got, "keep_days": int(manager.cfg.get("storage_keep_days") or 0)}
        if cleaned is not None:
            out["cleaned"] = cleaned
        return out

    if t == "search":
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: searchmod.run(manager, req.get("q") or "", req.get("project"), int(req.get("limit") or 50),
                                        repo=req.get("repo"), since=req.get("since"), until=req.get("until"), who=req.get("who")))

    if t == "create":
        provider = req.get("provider") or auth.default_provider()
        if provider not in PROVIDERS:
            raise RequestError(f"unknown provider: {provider}")
        if manager.cap_reached():
            raise RequestError("daily spend cap reached")
        default_trust = manager.cfg.get("default_trust") if manager.cfg.get("default_trust") in TRUST_LEVELS else "write"
        trust = req.get("trust") or ("auto" if req.get("auto_approve") else default_trust)
        cwd = req.get("cwd") or os.getcwd()
        issue = None
        if issuesmod.find(str(req.get("task") or "")):     # an issue URL as the first task
            try:
                req["task"], cwd2, issue = await asyncio.get_running_loop().run_in_executor(None, issuesmod.expand, str(req["task"]), (cwd or "").strip() or None)
            except Exception as exc:  # noqa: BLE001
                raise RequestError(str(exc))
            cwd = cwd2 or cwd
        spec = repos.parse_spec(cwd)
        pulled = None
        if spec:  # a GitHub repo: clone it, or reuse the existing clone and pull it
            try:
                cwd = await asyncio.get_running_loop().run_in_executor(None, repos.clone, spec, None)
            except Exception as exc:  # noqa: BLE001
                raise RequestError(f"clone failed: {exc}")
            if req.get("pull", True):
                pulled = await asyncio.get_running_loop().run_in_executor(None, repos.update, cwd)
        # a local folder: make it a git repo now (every session works in its
        # own worktree) and, with gh signed in, create + push the GitHub repo
        # in the background
        publish_root = None
        if not spec:
            root = projects.project_root(cwd)
            if not projects.git_toplevel(root) and manager.cfg.get("worktrees", True):
                try:
                    await asyncio.get_running_loop().run_in_executor(None, repos.init_repo, root)
                except Exception as exc:  # noqa: BLE001
                    log.warning("not initialising a repo in %s: %s", root, exc)
            if manager.cfg.get("auto_publish", False) and shutil.which("gh") and projects.git_toplevel(root) and not repos.github_spec(root):
                publish_root = root
        try:
            session = await manager.create_async(
                cwd=cwd,
                provider=provider,
                model=req.get("model"),
                name=req.get("name"),
                trust=trust,
                account=str(req.get("account") or "") or None,
                worktree=None if req.get("worktree") is None else bool(req.get("worktree")),
                title=req.get("title"),
            )
        except ValueError as exc:
            raise RequestError(str(exc))
        except Exception as exc:  # noqa: BLE001 (git failures etc.)
            raise RequestError(f"{type(exc).__name__}: {exc}")
        client.subs.add(session.id)
        if pulled:
            manager._record(session, {"t": "git", "ts": time.time(), "text": f"{spec}: {pulled}"})
        if publish_root:
            asyncio.get_running_loop().create_task(_auto_publish(manager, session, publish_root))
        task = (req.get("task") or "").strip()
        if issue:
            session.meta["issue"] = issue
            if not req.get("title"):
                session.meta["title"] = f"#{issue['number']} {issue.get('title') or ''}"[:80]
            manager._record(session, {"t": "system", "ts": time.time(), "text": f"working on GitHub issue #{issue['number']}: {issue.get('title') or ''} ({issue['url']})"})
        step = req.get("step")
        if isinstance(step, dict) and step.get("report"):     # started from a report's next step: the projects page follows it
            try:
                session.meta["step"] = {"report": str(step["report"])[:64], "n": int(step.get("n") or 0), "text": str(step.get("text") or "")[:300]}
            except (TypeError, ValueError):
                pass
        if task:
            manager.record_user(session, task, [])
            session.engine.send(task, [])
        for extra in req.get("queue") or []:
            if str(extra).strip():
                session.meta.setdefault("queue", []).append({"text": str(extra).strip(), "added": time.time()})
        session.save_meta()
        return {"session": session.snapshot()}

    if t == "attach":
        sid = req.get("sid")
        if sid == "*":
            client.all = True
            return {"sessions": [s.snapshot() for s in manager.sessions.values()], "stats": manager.stats()}
        session = _session(manager, sid, follow=False)       # opening a chat opens that chat, handed off or not
        replay = int(req.get("replay", 0) or 0)
        if replay < 0:
            # the whole log, read and parsed on a worker thread (tens of megabytes for a long chat),
            # then whatever was recorded while that ran, so nothing falls between the file and the stream
            events = await asyncio.get_running_loop().run_in_executor(None, session.all_events)
            last = max((int(e.get("seq") or 0) for e in events[-50:]), default=0)
            events += [e for e in list(session.events) if int(e.get("seq") or 0) > last]
        else:
            events = list(session.events)[-replay:] if replay else []
        client.subs.add(session.id)
        return {"session": session.snapshot(), "events": events}

    if t == "detach":
        sid = req.get("sid")
        if sid == "*":
            client.all = False
        else:
            client.subs.discard(sid)
        return {}

    if t == "files":
        root = req.get("root")
        if not root:
            meta = manager.find_chat(str(req.get("sid")))
            root = (meta.get("project") or {}).get("path") or meta.get("cwd")
        if not root or not os.path.isdir(root):
            raise RequestError("no such project")
        allf = projects.list_files(root)
        return {"files": projects.fuzzy_filter(allf, req.get("q") or "", int(req.get("limit") or 30)), "total": len(allf)}

    if t == "instructions":
        meta = manager.find_chat(str(req.get("sid")))
        root = (meta.get("project") or {}).get("path") or meta.get("cwd")
        wt_path = (meta.get("worktree") or {}).get("path")
        if "text" in req:
            name = str(req.get("name") or "KCODER.md")
            if name not in projects.INSTRUCTIONS_FILES + projects.AGENT_FILES:
                raise RequestError("name must be KCODER.md, AGENTS.md or CLAUDE.md")
            text = str(req["text"])
            targets = [os.path.join(root, name)]
            if wt_path and os.path.isdir(wt_path):
                targets.append(os.path.join(wt_path, name))   # takes effect in this session now
            for p in targets:
                with open(p, "w", encoding="utf-8") as f:
                    f.write(text if text.endswith("\n") or not text else text + "\n")
            manager.broadcast_sessions()
        files = [{"path": p, "name": os.path.basename(p), "text": open(p, "r", encoding="utf-8", errors="replace").read(60_000)}
                 for p in projects.instruction_files(root)]
        return {"root": root, "files": files, "names": list(projects.INSTRUCTIONS_FILES[:1] + projects.AGENT_FILES),
                "path": projects.instructions_path(root), "text": projects.load_instructions(root, meta.get("cwd")),
                "rules": rulesmod.summary(root, meta.get("cwd"))}

    if t == "schedules":
        action = req.get("action") or "list"
        S = manager.schedules
        if action == "add":
            text, repo = (req.get("text") or "").strip(), (req.get("repo") or "").strip()
            if not text or not repo:
                raise RequestError("a schedule needs text and a repo")
            if not repos.parse_spec(repo) and not os.path.isdir(os.path.expanduser(repo)):
                raise RequestError(f"no such folder or GitHub repo: {repo}")
            S.add(name=req.get("name"), repo=repo if repos.parse_spec(repo) else os.path.abspath(os.path.expanduser(repo)), text=text,
                  provider=req.get("provider") or None, model=req.get("model") or None,
                  trust=req.get("trust") if req.get("trust") in TRUST_LEVELS else None,
                  every=req.get("every"), at=req.get("at"), weekday=req.get("weekday"), pr=req.get("pr", True))
        elif action in ("update", "enable", "disable"):
            s = S.get(str(req.get("sched") or req.get("id")))
            if not s:
                raise RequestError("no such schedule")
            fields = {k: req[k] for k in ("name", "text", "every", "at", "weekday", "pr", "model", "trust") if k in req}
            if action == "enable":
                fields["enabled"] = True
            elif action == "disable":
                fields["enabled"] = False
            S.update(s["id"], **fields)
        elif action == "remove":
            if not S.remove(str(req.get("sched") or req.get("id"))):
                raise RequestError("no such schedule")
        elif action == "run":
            s = S.get(str(req.get("sched") or req.get("id")))
            if not s:
                raise RequestError("no such schedule")
            S.update(s["id"], next_run=time.time() - 1)
            await manager.run_due_schedules()
        elif action != "list":
            raise RequestError(f"unknown schedules action: {action}")
        if action != "list" and manager.business.items:
            manager.broadcast_business()
        return {"schedules": list(S.items)}

    if t == "business":
        # businesses, their routines and the reports those write (business.py)
        action = req.get("action") or "list"
        B = manager.business
        try:
            if action == "add":
                b = B.add(req.get("name") or "", req.get("about") or "", req.get("folders") or [], req.get("notes"),
                          manager.cfg.get("projects_dir") or "~/kcoder-projects")
                if req.get("routines", True):
                    manager.add_routines(b)
            elif action == "update":
                B.update(str(req.get("business")), **{k: req[k] for k in ("name", "about", "folders") if k in req})
            elif action == "remove":
                bid = str(req.get("business"))
                if not B.remove(bid):
                    raise RequestError("no such project")
                for s in [s for s in manager.schedules.items if s.get("business") == bid]:
                    manager.schedules.remove(s["id"])
                B.reports = [r for r in B.reports if r.get("business") != bid]      # the copies in the notes folder stay
                B.save_reports()
                B.drafts = [d for d in B.drafts if d.get("business") != bid]
                B.save_drafts()
                manager.signals.remove_business(bid)
                manager.triggers.remove_business(bid)
                manager.sync_hooks()
            elif action == "routines":
                b = B.get(str(req.get("business")))
                if not b:
                    raise RequestError("no such project")
                if req.get("preset") == "issues":
                    manager.add_issue_routine(b)
                elif req.get("preset"):
                    manager.add_extra_routine(b, str(req["preset"]), str(req.get("name") or ""), str(req.get("text") or ""))
                else:
                    manager.add_routines(b)
            elif action in ("draft_save", "draft_discard", "draft_send"):
                d = B.draft(str(req.get("draft")))
                if not d or d.get("state") != "open":
                    raise RequestError("that draft is gone: it was posted or discarded already")
                if "text" in req:
                    if not str(req.get("text") or "").strip():
                        raise RequestError("the reply is empty")
                    B.set_draft(d["id"], text=req.get("text"))
                if action == "draft_discard":
                    B.set_draft(d["id"], state="discarded", done_ts=time.time())
                elif action == "draft_send" and d.get("kind") in bizmod.DRAFT_KINDS:
                    # a text of the owner's own: approving it files it in the notes folder; publishing stays the owner's act
                    biz = B.get(d.get("business") or "")
                    if not biz:
                        raise RequestError("its project was removed")
                    try:
                        path = bizmod.Businesses.file_draft(B, biz, B.draft(d["id"]))
                    except OSError as exc:
                        raise RequestError(f"not saved: {exc}") from None
                    B.set_draft(d["id"], state="sent", sent_url=path, done_ts=time.time())
                    manager.broadcast_business()
                    return {"saved": path, **manager.business_state()}
                elif action == "draft_send":
                    B.set_draft(d["id"], state="sending")      # a second press while GitHub answers finds it gone
                    try:
                        url = await asyncio.get_running_loop().run_in_executor(None, bizmod.post_issue_reply, d["repo"], d["number"], d["text"])
                    except Exception as exc:  # noqa: BLE001
                        B.set_draft(d["id"], state="open")
                        raise RequestError(f"not posted: {exc}") from None
                    B.set_draft(d["id"], state="sent", sent_url=url or d.get("url"), done_ts=time.time())
                    manager.broadcast_business()
                    return {"sent": url or d.get("url"), **manager.business_state()}
            elif action in ("source_add", "source_remove", "source_check", "error_hide", "error_task", "auto",
                            "hook_add", "hook_update", "hook_remove", "hook_fire"):
                got = await _business_signals(manager, action, req)
                if got is not None:
                    return {**got, **manager.business_state()}
            elif action == "report":
                r = B.report(str(req.get("report")))
                if not r:
                    raise RequestError("no such report")
                if req.get("read", True) and not r.get("read"):
                    B.mark(r["id"], True)
                    manager.broadcast_business()
                return {"report": r, **manager.business_state()}
            elif action == "unread":
                if not B.mark(str(req.get("report")), False):
                    raise RequestError("no such report")
            elif action == "report_remove":
                if not B.remove_report(str(req.get("report"))):
                    raise RequestError("no such report")
            elif action == "today":
                # what moved in each business's folders this week: read from git on a worker thread
                def gather():
                    return [{"id": b["id"], "folders": [bizmod.folder_facts(p, 7) for p in b.get("folders") or []]} for b in list(B.items)]
                today = await asyncio.get_running_loop().run_in_executor(None, gather)
                for b in today:
                    for f in b["folders"]:
                        f["deploy"] = manager.folder_deploys(f["path"])
                return {"today": today, **manager.business_state()}
            elif action != "list":
                raise RequestError(f"unknown business action: {action}")
        except ValueError as exc:
            raise RequestError(str(exc)) from None
        if action != "list":
            manager.broadcast_business()
        return manager.business_state()

    if t == "awake":
        action = req.get("action") or "status"
        loop = asyncio.get_running_loop()
        try:
            if action == "set":
                mode = str(req.get("mode") or "off")
                if mode not in awakemod.MODES:
                    raise RequestError("mode must be off, plugged or always")
                if mode != "off" and not awakemod.helper_installed():
                    await loop.run_in_executor(None, awakemod.install_helper)
                manager.cfg["keep_awake"] = mode
                config.save({"keep_awake": mode})
            elif action == "remove":
                manager.cfg["keep_awake"] = "off"
                config.save({"keep_awake": "off"})
                await loop.run_in_executor(None, awakemod.remove_helper)
            elif action == "wake":
                # wake the Mac for routines: the same rule with two more lines, so an older rule is written again
                on = bool(req.get("on"))
                if on and not await loop.run_in_executor(None, awakemod.can_wake):
                    await loop.run_in_executor(None, awakemod.install_helper)
                manager.cfg["wake_for_routines"] = on
                config.save({"wake_for_routines": on})
            wake_on = bool(manager.cfg.get("wake_for_routines"))
            manager.awake = await loop.run_in_executor(None, awakemod.tick, manager.cfg.get("keep_awake") or "off", wake_on and manager.routine_busy())
            manager.awake["wake"] = await loop.run_in_executor(None, manager.wake_state, wake_on)
        except awakemod.AwakeError as exc:
            raise RequestError(str(exc))
        manager.broadcast_sessions()
        return {"awake": manager.awake}

    if t in ("phone", "remote"):
        action = req.get("action") or "status"
        P = manager.phone
        if P is None:
            raise RequestError("the phone is not available yet")
        loop = asyncio.get_running_loop()
        try:
            if action == "enable":
                st = await loop.run_in_executor(None, P.enable, str(req.get("relay") or ""))
                return {"phone": st, "pair_url": P.pair_url()}
            if action == "disable":
                await loop.run_in_executor(None, P.disable)
                return {"phone": P.status()}
            if action == "rotate":
                st = await loop.run_in_executor(None, P.rotate)
                return {"phone": st, "pair_url": P.pair_url()}
            if action == "pair":
                return {"phone": await loop.run_in_executor(None, P.status), "pair_url": P.pair_url()}
            if action == "retry":
                await loop.run_in_executor(None, P.restart)
                await loop.run_in_executor(None, P._wait_connected)
                return {"phone": await loop.run_in_executor(None, P.status), "pair_url": P.pair_url()}
            if action == "revoke":
                await loop.run_in_executor(None, P.revoke, str(req.get("device") or ""))
            if action == "test":
                n = await loop.run_in_executor(None, P.push, "kcoder", "a test notification from your Mac", "", "test")
                return {"pushed": n, "phone": await loop.run_in_executor(None, P.status)}
            return {"phone": await loop.run_in_executor(None, P.status), "default_relay": phonemod.DEFAULT_RELAY}
        except phonemod.PhoneError as exc:
            raise RequestError(str(exc))

    if t == "tasks":
        action = req.get("action") or "list"
        q = manager.tasks
        if action == "add":
            text = (req.get("text") or "").strip()
            repo = (req.get("repo") or "").strip()
            issue = None
            if issuesmod.find(text):          # an issue URL as the task: fetch it, the repo defaults to the issue's
                try:
                    text, repo, issue = await asyncio.get_running_loop().run_in_executor(None, issuesmod.expand, text, repo or None)
                except Exception as exc:  # noqa: BLE001
                    raise RequestError(str(exc))
            if not text or not repo:
                raise RequestError("a task needs text and a repo (path or owner/name), or a GitHub issue URL")
            if not repos.parse_spec(repo) and not os.path.isdir(os.path.expanduser(repo)):
                raise RequestError(f"no such folder or GitHub repo: {repo}")
            trust = req.get("trust") if req.get("trust") in TRUST_LEVELS else None
            prov_id = req.get("provider") or auth.default_provider()
            if req.get("images") and not supports_images(prov_id, req.get("model") or (PROVIDERS.get(prov_id).default_model if prov_id in PROVIDERS else None)):
                raise RequestError(f"{req.get('model') or prov_id} can't take images; pick a model that can, or drop the images")
            task = q.add(text, os.path.abspath(os.path.expanduser(repo)) if not repos.parse_spec(repo) else repo,
                         provider=req.get("provider") or None, model=req.get("model") or None, trust=trust, name=req.get("name") or None)
            if req.get("images"):
                q.update(task["id"], images=_save_task_images(task["id"], req.get("images") or []))
            if issue:
                q.update(task["id"], issue=issue)
            asyncio.get_running_loop().create_task(manager.schedule_tasks())
        elif action in ("remove", "cancel"):
            # "id" on the wire is the request's own number, so the task is named by "task"
            task = q.get(str(req.get("task") or req.get("id")))
            if task is None:
                raise RequestError("no such task")
            if task["status"] == "running" and task.get("sid") in manager.sessions:
                s = manager.sessions[task["sid"]]
                if s.engine.busy:
                    s.engine.interrupt()
                q.update(task["id"], status="cancelled", finished=time.time())
                manager._record(s, {"t": "system", "ts": time.time(), "text": "task cancelled from the queue"})
            elif task["status"] == "queued":
                q.update(task["id"], status="cancelled", finished=time.time()) if action == "cancel" else q.remove(task["id"])
            else:
                q.remove(task["id"])
            asyncio.get_running_loop().create_task(manager.schedule_tasks())
        elif action == "reorder":
            q.reorder([str(x) for x in req.get("ids") or []])
        elif action == "pause":
            q.paused = True
            q.save()
        elif action == "resume":
            q.paused = False
            q.save()
            asyncio.get_running_loop().create_task(manager.schedule_tasks())
        elif action == "clear":
            q.clear_finished()
        elif action != "list":
            raise RequestError(f"unknown tasks action: {action}")
        manager.broadcast_sessions()
        return {**q.summary(), "max_concurrent": manager.cfg.get("max_concurrent", 3)}

    if t == "export":
        meta = manager.find_chat(str(req.get("sid")))
        session = manager.sessions.get(meta["id"])
        messages = session.engine.messages if session else load_messages(session_dir(meta["id"]))
        if req.get("format") == "html":
            commits = [c for c in stats.commit_rows() if c.get("sid") == meta["id"]]
            html = await asyncio.get_running_loop().run_in_executor(None, lambda: chatlog.export_html(manager.chat_summary(meta), messages, commits))
            return {"html": secretsmod.mask(html), "title": meta.get("title") or meta.get("name")}
        return {"markdown": secretsmod.mask(chatlog.export_markdown(manager.chat_summary(meta), messages)),
                "title": meta.get("title") or meta.get("name")}

    if t in ("pin", "title", "rename", "archive", "unarchive", "delete", "close"):
        meta = manager.find_chat(str(req.get("sid")))
        sid = meta["id"]
        if t == "pin":
            return {"session": manager.update_chat_meta(sid, pinned=bool(req.get("pinned", True)))}
        if t == "title":
            title = (req.get("title") or "").strip()
            if not title:
                raise RequestError("empty title")
            return {"session": manager.update_chat_meta(sid, title=title)}
        if t == "rename":
            name = (req.get("name") or "").strip()
            if not name:
                raise RequestError("empty name")
            return {"session": manager.update_chat_meta(sid, name=name)}
        if t in ("archive", "close"):
            return {"waiting": await manager.archive_async(sid, force=bool(req.get("force")))}
        if t == "unarchive":
            live = manager.sessions.get(sid)
            if live is not None and live.meta.pop("archive_when_done", None):     # undo of an archive that was still waiting
                live.save_meta()
                manager._record(live, {"t": "system", "ts": time.time(), "text": "stays open: it no longer archives itself when its background work finishes"})
                manager.broadcast_sessions()
            return {"session": manager.resume(sid).snapshot()}
        if t == "delete":
            await manager.archive_async(sid, delete=True)
            return {}

    if t == "resume":
        session = _session(manager, req.get("sid"), follow=False)
        return {"session": session.snapshot()}

    if t == "fanout":
        # plan, then fan out (fanout.py): "plan" hands back the prompt to send, "read" the parts in the
        # session's latest answer, "start" queues the chosen parts as sessions of their own
        session = _session(manager, req.get("sid"))
        action = req.get("action") or "read"
        if action == "plan":
            return {"prompt": fanoutmod.plan_prompt(str(req.get("goal") or ""))}
        if action == "read":
            for m in reversed(session.engine.messages):
                if m.get("role") == "assistant":
                    parts = fanoutmod.parse(chatlog.assistant_text(m))
                    if parts:
                        return {"tasks": parts, "max_concurrent": int(manager.cfg.get("max_concurrent") or 3)}
            return {"tasks": [], "max_concurrent": int(manager.cfg.get("max_concurrent") or 3)}
        if action == "start":
            parts = []
            for r in (req.get("tasks") or [])[:fanoutmod.MAX_TASKS]:
                if isinstance(r, dict) and str(r.get("prompt") or "").strip():
                    parts.append({"title": str(r.get("title") or "").strip()[:80] or str(r["prompt"]).strip()[:60], "prompt": str(r["prompt"]).strip()[:20000]})
            if not parts:
                raise RequestError("no parts to start")
            info = session.meta.get("worktree") or {}
            repo = info.get("root") or (session.meta.get("project") or {}).get("path") or session.meta.get("cwd")
            if not repo or not os.path.isdir(repo):
                raise RequestError("this session's project folder is gone")
            goal = str(req.get("goal") or "")
            made = []
            for p in parts:
                others = [o["title"] for o in parts if o is not p]
                task = manager.tasks.add(fanoutmod.task_text(p, others, goal), repo, provider=session.meta.get("provider"), model=session.meta.get("model"),
                                         trust=session.engine.trust if session.engine.trust != "dry" else None, name=fanoutmod.slug(p["title"]))
                manager.tasks.update(task["id"], fanout=session.id, title=p["title"])
                made.append({"id": task["id"], "title": p["title"]})
            manager._record(session, {"t": "system", "ts": time.time(), "kind": "fanout",
                                      "text": f"{len(made)} part{'' if len(made) == 1 else 's'} of this plan queued as sessions of their own: "
                                              + "; ".join(m["title"] for m in made) + ". Each works in its own worktree and branch, and its changes wait for review."})
            asyncio.get_running_loop().create_task(manager.schedule_tasks())
            return {"started": made, "max_concurrent": int(manager.cfg.get("max_concurrent") or 3)}
        raise RequestError("fanout: plan, read or start")

    if t == "plan_cap":
        # a session's own cap on the weekly plan limit, in percent (0 or nothing: no cap)
        session = _session(manager, req.get("sid"))
        if "percent" in req:
            try:
                pct = float(req.get("percent") or 0)
            except (TypeError, ValueError):
                raise RequestError("the cap is a number of percent of the weekly plan limit, for example 10")
            if pct < 0 or pct > 100:
                raise RequestError("the cap is between 0 (none) and 100 percent")
            if pct:
                session.meta["plan_cap"] = round(pct / 100.0, 4)
            else:
                session.meta.pop("plan_cap", None)
            session.save_meta()
            manager.broadcast_sessions()
            if pct and not plan_capped(session.meta):
                manager.loop.call_later(0.2, manager._advance_queue, session.id)
            elif not pct:
                manager.loop.call_later(0.2, manager._advance_queue, session.id)
        share = session.meta.get("plan_share") or {}
        used = max([float(v) for k, v in share.items() if k.startswith("seven_day") and isinstance(v, (int, float))] or [0.0])
        return {"cap": session.meta.get("plan_cap") or 0, "used": used, "capped": plan_capped(session.meta) is not None, "session": session.snapshot()}

    # everything below needs an active session
    if t == "send":
        # a message for a session that was handed off goes to its successor. Looked up before the
        # session is: asking for the archived one brought it back to life first.
        seen_ = set()
        sid_ = str(req.get("sid") or "")
        while sid_ not in manager.sessions and sid_ in manager.chats and sid_ not in seen_ \
                and (manager.chats[sid_].get("handed_off_to") in manager.sessions):
            seen_.add(sid_)
            sid_ = manager.chats[sid_]["handed_off_to"]
        if seen_:
            req = dict(req, sid=sid_)
    session = _session(manager, req.get("sid"))
    engine = session.engine

    if t == "send":
        seen = set()
        while session.meta.get("handed_off_to") in manager.sessions and session.id not in seen:   # a handed-off session forwards to its successor
            seen.add(session.id)
            session = manager.sessions[session.meta["handed_off_to"]]
            engine = session.engine
        text = req.get("text") or ""
        # a reply to a finished report asks for work, and a report session only reads: the work starts in the project's folder
        biz_ = None if engine.busy or not (text.strip() or req.get("images") or req.get("files")) else manager.report_project(session)
        if biz_:
            if manager.cap_reached():
                raise RequestError(f"daily spend cap of {pricing.fmt_usd(manager.daily_cap())} reached")
            try:
                session, text = manager.work_from_report(session, biz_, text)
            except Exception as exc:  # noqa: BLE001
                raise RequestError(f"could not start a session in the project's folder for this reply: {exc}")
            engine = session.engine
        if req.get("images") and not supports_images(engine.provider.id, engine.turn_model if engine.model == routing.AUTO else engine.model):
            raise RequestError(f"{engine.model} can't take images; switch the model (/model) or send without them")
        # an image sent in pieces first (a phone, through the relay) is named here as {"upload": name}
        sent, piecewise = [], []
        for img in (req.get("images") or []) if isinstance(req.get("images"), list) else []:
            (piecewise if isinstance(img, dict) and img.get("upload") else sent).append(img)
        images = _save_images(session, sent)
        for path_ in _claim_uploads(str(req.get("sid") or ""), session, [i.get("upload") for i in piecewise]):
            if mimetypes.guess_type(path_)[0] in _IMAGE_TYPES and os.path.getsize(path_) <= MAX_IMAGE_BYTES and len(images) < MAX_IMAGES:
                images.append(path_)
        files = _claim_uploads(str(req.get("sid") or ""), session, req.get("files") if isinstance(req.get("files"), list) else [])
        if not text.strip() and not images and not files:
            raise RequestError("empty message")
        if conditions.note_session_turn():
            log.info("full-moon session: badge unlocked")
        if manager.cap_reached():
            raise RequestError(f"daily spend cap of {pricing.fmt_usd(manager.daily_cap())} reached")
        capped = plan_capped(session.meta)
        if capped:
            raise RequestError(f"this session reached its plan cap ({capped[0]:.0%} of the weekly limit used, cap {capped[1]:.0%}). /cap with a higher number, or /cap off, lets it go on")
        if engine.busy:
            if req.get("queue_if_busy"):
                item = {"text": text, "added": time.time()}
                if images:
                    item["images"] = images      # saved under the session's uploads: they go with the follow-up
                if files:
                    item["files"] = files
                session.meta.setdefault("queue", []).append(item)
                session.save_meta()
                manager.broadcast_sessions()
                return {"queued": True, "position": len(session.meta["queue"])}
            raise RequestError("session is busy; wait for the current turn to finish")
        try:
            manager.record_user(session, text, images, files)
            engine.send(_with_files(text, files), images)
        except EngineBusy:
            raise RequestError("session is busy; wait for the current turn to finish")
        return {}

    if t == "recap":
        # where we left off: cached unless the session has new activity; "refresh" rewrites it; "dismiss" hides the card
        action = req.get("action") or "get"
        loop = asyncio.get_running_loop()
        if action == "dismiss":
            return {"recap": recapmod.dismiss(session)}
        if action == "peek":
            return {"recap": recapmod.peek(session)}
        if len(engine.messages) < 2:
            raise RequestError("nothing to recap yet")
        lock = session.__dict__.setdefault("_recap_lock", asyncio.Lock())
        async with lock:
            try:
                data = await loop.run_in_executor(None, recapmod.build, session, action == "refresh")
            except Exception as exc:  # noqa: BLE001
                raise RequestError(f"recap failed: {type(exc).__name__}: {exc}")
        if not data.get("cached") and data.get("usage"):
            u = data["usage"]
            manager._on_engine_event(session.id, {"t": "usage", "ts": time.time(), "input": u.get("input", 0), "output": u.get("output", 0), "cache_read": 0, "cache_write": 0,
                                                  "model": (data.get("model") or "").split("/")[-1], "provider": engine.provider.id, "elapsed": u.get("elapsed", 0), "recap": True})
        return {"recap": data}

    if t == "preview":
        action = req.get("action") or "status"
        loop = asyncio.get_running_loop()
        if action == "start":
            try:
                info = await loop.run_in_executor(None, manager.preview_start, session)
            except (ValueError, previewmod.PreviewError) as exc:
                raise RequestError(str(exc))
            ready = await loop.run_in_executor(None, session.preview.wait_ready, 60.0)
            if not ready:
                tail = previewmod.tail_log(session.preview.log_path, 15)
                manager.preview_stop(session, "did not start")
                raise RequestError("the dev server did not answer within 60s:\n" + tail[-800:])
            session.meta["preview"] = session.preview.info()
            session.meta["last_activity"] = time.time()
            manager._record(session, {"t": "system", "ts": time.time(), "text": f"preview: {info['label']} on {info['url']}"})
            manager.broadcast_sessions()
            return {"preview": session.preview.info()}
        if action == "stop":
            manager.preview_stop(session, "stopped")
            return {"preview": None}
        if action == "signature":
            return {"signature": await loop.run_in_executor(None, previewmod.tree_signature, engine.cwd)}
        if action == "log":
            return {"log": previewmod.tail_log(os.path.join(session.dir, "preview.log"), 80)}
        return {"preview": session.preview.info() if session.preview is not None else None,
                "detected": previewmod.detect(engine.cwd)}

    if t == "browser":
        return await _browser_request(manager, client, session, req)

    if t == "changes":
        info = session.meta.get("worktree")
        if not info or not wt.is_attached(info):
            raise RequestError("this session has no worktree; the changes view needs one")
        loop = asyncio.get_running_loop()
        try:
            ch = await loop.run_in_executor(None, review.changes, engine.cwd, info.get("base"))
        except review.ReviewError as exc:
            raise RequestError(str(exc))
        approved = ch["tree"] in (review.load_state(session.dir).get("approved") or {})
        if ch.get("tree") and isinstance(session.meta.get("proof"), dict):
            session.meta["proof"]["tree"] = ch["tree"]      # the files as they are now, which the view is showing
        return {**ch, "approved": approved, "policy": manager.cfg.get("review_required", "push"),
                "needs_review": bool(session.meta.get("needs_review")), "proof": proofmod.verdict(session.meta),
                "check_cmd": proofmod.detect_check(engine.cwd)}

    if t == "peers":
        # `kcoder peers` and `kcoder peers tell`: run by an agent from its session's shell, or by the owner from any terminal
        if req.get("action") == "tell":
            try:
                return manager.peer_tell(session, str(req.get("to") or ""), str(req.get("text") or ""))
            except peersmod.PeerError as exc:
                raise RequestError(str(exc)) from None
        return peersmod.listing(manager, session)

    if t == "wtenv":
        # the worktree's setup and teardown commands come from a file in the repository: they run once the owner said yes
        info = session.meta.get("worktree")
        rec = session.meta.get("wtenv")
        if not info or not isinstance(rec, dict):
            raise RequestError("this session's worktree has no settings of its own")
        if req.get("action") == "approve":
            try:
                cfg = wtenvmod.load(info["root"])
            except wtenvmod.WtEnvError as exc:
                raise RequestError(str(exc)) from None
            if cfg is None:
                raise RequestError("the project no longer has a .kcoder/worktree.json")
            wtenvmod.approve(info["root"], cfg)
            for other in manager.sessions.values():      # every session of this project that was waiting for the same yes
                orec = other.meta.get("wtenv")
                if isinstance(orec, dict) and (other.meta.get("worktree") or {}).get("root") == info["root"] and not orec.get("approved"):
                    orec["approved"] = True
                    manager.wtenv_run(other)
                    other.save_meta()
            manager.broadcast_sessions()
        return {"wtenv": session.meta.get("wtenv")}

    if t == "proof":
        # run the project's own check now (a job in the session's folder); its result is filed under the files it ran on
        if req.get("action") == "run":
            return {"job": manager.proof_run(session)}
        return {"proof": proofmod.verdict(session.meta), "check_cmd": proofmod.detect_check(engine.cwd)}

    if t == "review":
        info = session.meta.get("worktree")
        if not info or not wt.is_attached(info):
            raise RequestError("this session has no worktree")
        if engine.busy:
            raise RequestError("the session is working; review when it is idle")
        action = req.get("action")
        loop = asyncio.get_running_loop()
        try:
            if action == "reject":
                await loop.run_in_executor(None, review.reject_hunk, engine.cwd, req.get("hunk") or {})
                manager._record(session, {"t": "system", "ts": time.time(), "text": f"review: rejected a hunk in {(req.get('hunk') or {}).get('path')}"})
            elif action == "edit":
                await loop.run_in_executor(None, review.edit_hunk, engine.cwd, req.get("hunk") or {}, str(req.get("text") or ""))
                manager._record(session, {"t": "system", "ts": time.time(), "text": f"review: edited a hunk in {(req.get('hunk') or {}).get('path')}"})
            elif action == "approve":
                tree = await loop.run_in_executor(None, review.approve, session.dir, engine.cwd, req.get("base"))
                session.meta["needs_review"] = False
                if session.pending_review:
                    manager.resolve_review(session, True, "approved in the changes view")
                session.save_meta()
                manager._record(session, {"t": "system", "ts": time.time(), "text": f"review: changes approved (tree {tree[:10]})"})
                manager.broadcast_sessions()
            else:
                raise RequestError("review action must be reject, edit or approve")
        except review.ReviewError as exc:
            raise RequestError(str(exc))
        ch = await loop.run_in_executor(None, review.changes, engine.cwd, info.get("base"))
        return {**ch, "approved": ch["tree"] in (review.load_state(session.dir).get("approved") or {}),
                "policy": manager.cfg.get("review_required", "push")}

    if t == "secrets_allow":
        entry = str(req.get("entry") or "").strip()
        if not entry or ":" not in entry or entry.split(":", 1)[0] not in ("secret", "path", "kind"):
            raise RequestError("entry must look like secret:<fingerprint>, path:<glob> or kind:<kind>")
        p = secretsmod.add_allow(engine.cwd, entry)
        manager._record(session, {"t": "system", "ts": time.time(), "text": f"secret scan allowlist: added {entry} ({os.path.relpath(p, engine.cwd)})"})
        return {"path": p}

    if t == "checkpoints":
        return {"checkpoints": checkpoints.load(session.dir)}

    if t == "turn_diff":
        # the timeline: what turn k changed = checkpoint before turn k vs the one before turn k+1 (or the worktree now)
        k = int(req.get("turn", -1))
        items = checkpoints.load(session.dir)
        cur = next((c for c in items if c.get("turn") == k), None)
        if cur is None:
            raise RequestError("no checkpoint for that turn (checkpoints need a worktree session)")
        nxt = next((c for c in items if c.get("turn") == k + 1), None)
        try:
            d = await asyncio.get_running_loop().run_in_executor(None, checkpoints.diff_trees, engine.cwd, cur["tree"], nxt["tree"] if nxt else None)
        except checkpoints.CheckpointError as exc:
            raise RequestError(f"diff failed: {exc}")
        d["hunks"] = review.split_hunks(d["diff"])
        d["turn"] = k
        d["partial"] = nxt is None and engine.busy      # the turn is still running: the diff grows
        d["through_now"] = nxt is None
        d["checkpoint"] = {kk: cur.get(kk) for kk in ("n", "ts", "turn", "head")}
        return d

    if t == "undo":
        info = session.meta.get("worktree")
        if not info or not wt.is_attached(info):
            raise RequestError("undo needs a worktree session")
        if engine.busy:
            raise RequestError("the session is working; interrupt it first")
        k = int(req.get("turn", -1))
        items = [c for c in checkpoints.load(session.dir) if c.get("turn") == k]
        if not items:
            raise RequestError("no checkpoint for that turn")
        item = items[0]
        try:
            await asyncio.get_running_loop().run_in_executor(None, checkpoints.restore, engine.cwd, item)
        except checkpoints.CheckpointError as exc:
            raise RequestError(f"could not restore files: {exc}")
        try:
            engine.truncate(min(item["messages"], len(engine.messages)))
        except EngineBusy as exc:
            raise RequestError(str(exc))
        if hasattr(engine.backend, "session_id"):
            engine.backend.session_id = None
            session.meta.pop("claude_session", None)
            _close_backend(engine)
        _truncate_events(session, k)
        checkpoints.drop_after(session.dir, engine.cwd, session.id, item["n"] - 1)
        session.meta["needs_review"] = False
        session.save_messages()
        manager._record(session, {"t": "history_reset", "ts": time.time(), "turn": k,
                                  "text": f"undone to before message {k + 1}: files in the worktree and the conversation were restored"})
        session.save_meta()
        manager.broadcast_sessions()
        manager.broadcast_chats()
        return {"restored": item}

    if t == "resume_turn":
        if req.get("discard"):
            session.meta.pop("interrupted", None)
            session.meta.pop("resume_text", None)
            session.meta.pop("paused_noted", None)
            session.save_meta()
            manager._record(session, {"t": "system", "ts": time.time(), "text": "interrupted turn discarded"})
            manager.broadcast_sessions()
            return {}
        text = session.meta.get("resume_text") or (req.get("text") or "")
        if not text.strip():
            raise RequestError("nothing to resume")
        if engine.busy:
            raise RequestError("session is busy")
        manager.record_user(session, text, [])
        engine.send(text, [])
        return {}

    if t == "approve":
        if session.pending_review and req.get("rid") == session.pending_review["rid"]:
            out = {}
            key = str(session.pending_review.get("key") or "")
            site = browsermod.clean_site(key[5:]) if key.startswith("site:") else ""
            if req.get("approved") and req.get("always") and site:
                # "always" on a browser request: the site joins the user's own sites, for every session
                sites = [x for x in (manager.cfg.get("browser_sites") or []) if x != site] + [site]
                manager.cfg["browser_sites"] = sites[-100:]
                config.save({"browser_sites": manager.cfg["browser_sites"]})
                out = {"site": site, "sites": manager.cfg["browser_sites"]}
            manager.resolve_review(session, bool(req.get("approved")), str(req.get("reason") or ""))
            return out
        ok = engine.approve(req.get("rid"), bool(req.get("approved")))
        if not ok:
            raise RequestError("no such pending approval")
        return {}

    if t == "review_wait":
        # a git hook asking whether this push/commit may go ahead. Posts an approval
        # request like a tool call (pane, inbox, phone) and waits up to `wait` seconds.
        kind = {"commit": "commit", "connector": "connector"}.get(str(req.get("kind")), "push")
        trees = [str(x) for x in (req.get("trees") or []) if x]
        if kind != "connector" and not trees:
            raise RequestError("no trees to review")
        key = str(req.get("key") or "")
        if kind == "connector" and key:
            # approved a moment ago (a late approval told the session to try again): let it through
            now = time.time()
            grants = [g for g in (session.meta.get("tool_grants") or []) if float(g.get("until") or 0) > now]
            session.meta["tool_grants"] = grants
            if any(g.get("key") == key for g in grants):
                return {"approved": True, "granted": True}
        if session.pending_review:
            manager.resolve_review(session, False, "superseded by a newer request")
        rid = ("con-" if kind == "connector" else "rev-") + uuid.uuid4().hex[:12]
        fut = asyncio.get_running_loop().create_future()
        desc = str(req.get("description") or f"git {kind}")[:600]
        name = str(req.get("name") or f"git {kind}")
        proven = proofmod.verdict(session.meta, trees) if kind != "connector" else None
        if proven:      # said with the request, on the desk and on the phone: is there a passing check on what is being pushed
            desc = (desc + " · " + ("✓ " if proven["state"] == "checked" else "no check: " if proven["state"] in ("none", "stale") else "✗ ") + proven["text"].replace("`", ""))[:800]
        session.pending_review = {"rid": rid, "kind": kind, "trees": trees, "description": desc, "ts": time.time(), "future": fut, "key": key, "name": name}
        ev = {"t": "approval_request", "ts": time.time(), "id": rid, "name": name, "description": desc,
              "kind": "connector" if kind == "connector" else "review", "input": req.get("input") if kind == "connector" else {"trees": trees}}
        if proven:
            ev["proof"] = proven["state"]
            if proven["state"] != "checked":
                try:
                    manager.proof_run(session, auto=True, pushing=True)
                except Exception as exc:  # noqa: BLE001  the request must reach the owner whether or not the check could start
                    log.info("no check for %s: %s", session.meta.get("name"), exc)
        manager._record(session, ev)
        manager.broadcast_sessions()
        manager.notify(f"{session.meta['name']} asks to {'open a site in its browser' if name == 'browser' else 'use a connector' if kind == 'connector' else kind}", desc[:200], session.id)
        manager.phone_push(f"{session.meta['name']} asks to {'open a site in its browser' if name == 'browser' else 'use a connector' if kind == 'connector' else kind}", desc, "?open=inbox", f"approval:{rid}")
        try:
            result = await asyncio.wait_for(asyncio.shield(fut), timeout=max(1, min(int(req.get("wait") or 90), 600)))
        except asyncio.TimeoutError:
            if session.pending_review and session.pending_review["rid"] == rid:
                session.pending_review["future"] = None     # the hook has given up: a late answer messages the session instead
            return {"approved": False, "pending": True, "rid": rid}
        return {"approved": bool(result.get("approved")), "reason": result.get("reason") or "", "rid": rid}

    if t == "interrupt":
        return {"interrupted": engine.interrupt()}

    if t == "queue":
        action = req.get("action", "add")
        queue = session.meta.setdefault("queue", [])
        if action == "add":
            text = (req.get("text") or "").strip()
            if not text:
                raise RequestError("empty task")
            queue.append({"text": text, "added": time.time()})
        elif action == "remove":
            idx = int(req.get("index", -1))
            if 0 <= idx < len(queue):
                queue.pop(idx)
        elif action == "clear":
            queue.clear()
        session.save_meta()
        manager.broadcast_sessions()
        if not engine.busy:
            manager._advance_queue(session.id)
        return {"queue": session.meta["queue"]}

    if t == "edit":
        # edit-and-resend: drop everything from user turn `turn` on, then send
        turns = chatlog.user_turn_indices(engine.messages)
        k = int(req.get("turn", -1))
        if not (0 <= k < len(turns)):
            raise RequestError("no such turn")
        text = (req.get("text") or "").strip()
        if not text:
            raise RequestError("empty message")
        try:
            engine.truncate(turns[k])
            if hasattr(engine.backend, "session_id"):
                engine.backend.session_id = None   # Claude Code can't rewind; it restarts from our history summary
                session.meta.pop("claude_session", None)
                _close_backend(engine)
        except EngineBusy as exc:
            raise RequestError(str(exc))
        _truncate_events(session, k)
        session.save_messages()
        manager._record(session, {"t": "history_reset", "ts": time.time(), "turn": k,
                                  "text": f"edited message {k + 1}; later history discarded"})
        manager.record_user(session, text, [])
        engine.send(text, [])
        return {}

    if t == "fork":
        turns = chatlog.user_turn_indices(engine.messages)
        k = int(req.get("turn", len(turns) - 1))
        if not turns:
            raise RequestError("nothing to fork")
        k = max(0, min(k, len(turns) - 1))
        end = turns[k + 1] if k + 1 < len(turns) else len(engine.messages)
        messages = json.loads(json.dumps(engine.messages[:end]))
        parent_wt = session.meta.get("worktree")
        if parent_wt and not engine.busy:
            try:
                wt.checkpoint(parent_wt["path"], f"kcoder: checkpoint before forking {parent_wt['branch']}")
            except Exception as exc:  # noqa: BLE001
                log.warning("fork: parent checkpoint skipped: %s", exc)
        new = await manager.create_async(
            cwd=parent_wt["root"] if parent_wt else engine.cwd, provider=session.meta["provider"], model=engine.model,
            name=f"{session.meta['name']}-fork", trust=engine.trust,
            title=f"{session.meta.get('title') or session.meta['name']} (fork)",
            start=parent_wt["branch"] if parent_wt else None,
            account=session.meta.get("account") or accountsmod.DEFAULT,
        )
        new.engine.messages[:] = messages
        new.engine.last_input_tokens = engine.last_input_tokens
        new.meta["forked_from"] = {"sid": session.id, "turn": k}
        new.rewrite_events(chatlog.events_from_messages(messages, ts=time.time()))
        new.seq = len(new.events)
        new.save_messages()
        new.save_meta()
        client.subs.add(new.id)
        manager.broadcast_chats()
        return {"session": new.snapshot()}

    if t == "compact":
        if engine.busy:
            raise RequestError("session is busy")
        try:       # as a turn would: the session shows working and stop reaches it; what was queued meanwhile goes next
            engine.compact_now(done=lambda sid=session.id: manager.loop.call_soon_threadsafe(manager._advance_queue, sid))
        except EngineBusy:
            raise RequestError("session is busy")
        return {}

    if t == "set":
        changed = {}
        if req.get("model"):
            engine.model = str(req["model"])
            session.meta["model"] = engine.model
            changed["model"] = engine.model
        if req.get("cwd"):
            cwd = os.path.abspath(os.path.expanduser(req["cwd"]))
            if not os.path.isdir(cwd):
                raise RequestError(f"no such directory: {cwd}")
            engine.cwd = cwd
            session.meta["cwd"] = cwd
            if not session.meta.get("worktree"):
                root = projects.project_root(cwd)
                session.meta["project"] = projects.project_info(root)
                engine.project_root = root
            changed["cwd"] = cwd
        if "auto_approve" in req:
            engine.auto_approve = bool(req["auto_approve"])
            session.meta["trust"] = engine.trust
            changed["auto_approve"] = engine.auto_approve
            changed["trust"] = engine.trust
        if req.get("trust"):
            if req["trust"] not in TRUST_LEVELS:
                raise RequestError(f"trust must be one of {', '.join(TRUST_LEVELS)}")
            engine.trust = req["trust"]
            session.meta["trust"] = engine.trust
            changed["trust"] = engine.trust
        if req.get("account"):
            # which Claude account the session runs on, from its next turn: the conversation carries over,
            # since every account reads the same transcripts
            if engine.provider.kind != "claude":
                raise RequestError("only Claude sessions run on a Claude account")
            if not accountsmod.known(str(req["account"])):
                raise RequestError("no such Claude account")
            acct = accountsmod.normalize(str(req["account"]))
            if acct != getattr(engine, "claude_account", None):
                engine.claude_account = acct
                session.meta["account"] = acct
                who = await asyncio.get_running_loop().run_in_executor(None, lambda: providers_claude_auth(account=acct))
                manager._record(session, {"t": "system", "ts": time.time(),
                                          "text": f"Claude account: {who.get('email') or ('the default sign-in' if not acct else 'not signed in yet')}"
                                                  + (" (from the next turn)" if engine.busy else "")})
            changed["account"] = acct or accountsmod.DEFAULT
        if req.get("provider"):
            pid = req["provider"]
            if pid not in PROVIDERS:
                raise RequestError(f"unknown provider: {pid}")
            resolved = auth.resolve_backend(pid)
            if resolved is None:
                raise RequestError(
                    f"no credentials for {PROVIDERS[pid].label}; "
                    f"run `kcoder --provider {pid}` in a terminal to set it up"
                )
            provider, backend = resolved
            had_history = bool(engine.messages)
            # back on Claude Code: its own conversation (kept in the session while another provider ran) carries on
            if hasattr(backend, "session_id") and session.meta.get("claude_session"):
                backend.session_id = session.meta["claude_session"]
            try:
                engine.switch_provider(provider, backend, req.get("model"))
            except EngineBusy as exc:
                raise RequestError(str(exc))
            session.meta["provider"] = pid
            session.meta["model"] = engine.model
            changed["provider"] = pid
            changed["model"] = engine.model
            changed["cleared"] = had_history
            if had_history:
                session.save_messages()
        session.save_meta()
        manager._record(session, {"t": "system", "ts": time.time(), "text": "settings changed", "changed": changed})
        manager.broadcast_sessions()
        return {"session": session.snapshot(), "changed": changed}

    if t == "clear":
        try:
            engine.clear()
            if hasattr(engine.backend, "session_id"):
                engine.backend.session_id = None
                session.meta.pop("claude_session", None)
                _close_backend(engine)
        except EngineBusy as exc:
            raise RequestError(str(exc))
        session.save_messages()
        session.rewrite_events([])
        manager._record(session, {"t": "history_reset", "ts": time.time(), "turn": 0, "text": "conversation cleared"})
        return {}

    if t in ("git", "pull", "merge", "pr", "discard", "commit"):
        # merge / PR can take minutes (screenshots, a model-written description): keep the loop free
        if t in ("pr", "merge", "pull", "discard"):      # (a discard may run the worktree's teardown first)
            result = await asyncio.get_running_loop().run_in_executor(None, wt.handle_request, manager, session, t, req)
        else:
            result = wt.handle_request(manager, session, t, req)
        if t in ("git", "merge", "commit", "pr"):
            asyncio.get_running_loop().run_in_executor(None, manager._track_commits, session)
        return result


    if t in ("shell_open", "shell_input", "shell_resize", "shell_close", "shell_kill_tool"):
        from . import shell
        return shell.handle_request(manager, session, t, req)

    if t == "job_start":
        cmd = str(req.get("cmd") or "").strip()
        if not cmd:
            raise RequestError("empty command")
        running = [j for j in session.jobs.values() if j.status == "running"]
        if len(running) >= 8:
            raise RequestError("8 jobs are already running in this session; wait for or stop one")
        job = manager.start_job(session, cmd, str(req.get("name") or ""))
        manager.broadcast_sessions()
        return {"job": job}
    if t == "job_list":
        return {"jobs": jobsmod.jobs_info(session)}
    if t == "bg_task":
        # an agent Claude Code sent off (in the background, or inside the turn: tool=<its Task call id>)
        # or a backgrounded command: the agent's whole workflow from step `from` on, or the command's output
        tid = str(req.get("task") or "")
        tool = str(req.get("tool") or "")
        task = session.bg.tasks.get(tid) if tid else None
        if tool:
            path = await asyncio.get_running_loop().run_in_executor(None, session.bg.agent_for_tool, tool)
            if not path:
                raise RequestError("this agent has not written anything yet")
            open_call = next((d for d in session.engine.open_tools.values() if d.get("id") == tool), None)
            meta = bgmod.agent_meta(session.bg, "", path)
            view = {"id": tool, "kind": "agent", "description": meta.get("description") or (open_call or {}).get("description") or "agent",
                    "status": "running" if open_call else "completed", "since": (open_call or {}).get("since"), "inturn": True}
        elif task is None:
            raise RequestError("no such background task in this session")
        elif task["kind"] == "workflow":
            # a workflow: its agents, or (agent=<id>) one of them step by step like any other agent
            wview = next((v for v in session.bg.view() if v["id"] == tid), None) or {k: task.get(k) for k in ("id", "kind", "description", "status", "since", "ended", "summary", "about", "agents")}
            aid = str(req.get("agent") or "")
            if not aid:
                if task["status"] != "running":      # ended: the agents as the journal left them, none still at work
                    agents = await asyncio.get_running_loop().run_in_executor(None, bgmod.workflow_agents, task.get("dir") or "")
                    for a in agents:
                        if a["status"] == "running":
                            a["status"] = "stopped"
                    wview = dict(wview, agents=agents)
                return {"task": wview}
            path = bgmod.workflow_agent_path(task, aid)
            if not path:
                raise RequestError("this agent has not written anything yet")
            meta = bgmod.agent_meta(session.bg, "", path)
            a = next((x for x in (wview.get("agents") or task.get("agents") or []) if x.get("id") == aid), {})
            status = a.get("status") or "completed"
            if status == "running" and task["status"] != "running":
                status = "stopped"
            view = {"id": tid, "kind": "agent", "description": a.get("label") or meta.get("description") or "agent", "status": status,
                    "since": None, "ended": None, "summary": "", "workflow": task.get("description") or "workflow", "agent": aid}
        else:
            view = next((v for v in session.bg.view() if v["id"] == tid), None) or {k: task.get(k) for k in ("id", "kind", "description", "status", "since", "ended", "summary")}
            path = session.bg.agent_path(tid) if task["kind"] == "agent" else None
            meta = bgmod.agent_meta(session.bg, tid) if path else {}
        out = {"task": view}
        if view.get("kind") == "agent":
            out["meta"] = meta
            frm = max(0, int(req.get("from") or 0))
            if path:
                wf = await asyncio.get_running_loop().run_in_executor(None, bgmod.agent_workflow, path)
                steps = wf["steps"]
                out.update(total=len(steps), tools=sum(1 for x in steps if x["kind"] == "tool"), steps=steps[frm:], **({"prompt": wf["prompt"]} if frm == 0 else {}))
            else:
                out.update(total=0, tools=0, steps=[], prompt="")
            out["from"] = frm
        else:
            out["output"] = bgmod.command_output(task.get("output_file"))
        return out
    if t in ("job_tail", "job_wait", "job_stop"):
        job = session.jobs.get(int(req.get("job") or 0))     # "id" is the request id on the wire
        if job is None:
            raise RequestError("no such job in this session")
        if t == "job_stop":
            job.stop()
            return {"job": job.info()}
        if t == "job_wait" and job.status in ("running", "stopping"):
            fut = asyncio.get_running_loop().create_future()
            job.waiters.append(fut)
            try:
                await asyncio.wait_for(asyncio.shield(fut), timeout=max(1, min(int(req.get("wait") or 60), 600)))
            except asyncio.TimeoutError:
                job.notify = True     # the caller moved on: message the session when it ends
                if fut in job.waiters:
                    job.waiters.remove(fut)
        return {"job": job.info(), "done": job.status not in ("running", "stopping"), "tail": job.tail_text(int(req.get("lines") or 60))}

    raise RequestError(f"unknown request type: {t}")


async def _business_signals(manager: Manager, action: str, req: dict) -> dict | None:
    """The business requests about a project's services (signals.py) and what starts work by itself (triggers.py).
    Returns extra fields for the reply, or None. ValueError becomes the request's error."""
    loop = asyncio.get_running_loop()
    B, S, T = manager.business, manager.signals, manager.triggers
    if action == "source_add":
        biz = B.get(str(req.get("business")))
        if not biz:
            raise RequestError("no such project")
        src = S.build(biz["id"], str(req.get("kind") or ""), req)
        try:      # asked once before it is kept: a wrong key is said now, not in tomorrow's report
            first = await loop.run_in_executor(None, S.read, src)
        except sigmod.SignalError as exc:
            if src["kind"] != "url":
                raise RequestError(f"{sigmod.LABELS[src['kind']]}: {exc}") from None
            first = None
        S.add(src, first)
        return None
    if action in ("source_remove", "source_check"):
        src = S.get(str(req.get("source")))
        if not src:
            raise RequestError("that service is not connected any more")
        if action == "source_remove":
            S.remove(src["id"])
        else:
            change = await loop.run_in_executor(None, S.refresh, src["id"])
            await manager.signal_changed(src, change)
        return None
    if action == "error_hide":
        S.hide(str(req.get("source")), str(req.get("key") or ""))
        return None
    if action == "error_task":
        src, err = S.find_error(str(req.get("key") or ""), str(req.get("business") or "") or None)
        if not err:
            raise RequestError("that error is not in the list any more")
        biz = B.get(src["business"]) or {}
        return {"task": await manager.error_task_text(src, err), "cwd": next((p for p in biz.get("folders") or [] if os.path.isdir(p)), ""),
                "step": {"report": f"err:{err['key']}"[:64], "n": 0, "text": err["title"][:300]}}
    if action == "auto":
        biz = B.get(str(req.get("business")))
        if not biz:
            raise RequestError("no such project")
        biz["auto"] = {k: bool(req.get(k)) for k in ("errors", "down", "deploy")}
        B.save()
        return None
    if action == "hook_add":
        biz = B.get(str(req.get("business")))
        if not biz:
            raise RequestError("no such project")
        h = T.add(biz["id"], str(req.get("name") or ""), str(req.get("text") or ""), bool(req.get("signed")))
        manager.sync_hooks()
        return {"hook": h["id"]}
    hook = T.hook(str(req.get("hook") or "")) or (T.by_name(str(req.get("name") or ""), str(req.get("business") or "") or None) if action == "hook_fire" else None)
    if not hook:
        raise RequestError("no such hook" + (": name it as it is called on the projects page" if action == "hook_fire" else ""))
    if action == "hook_update":
        T.update(hook["id"], **{k: req[k] for k in ("name", "text", "enabled", "signed") if k in req})
        manager.sync_hooks()
        return None
    if action == "hook_remove":
        T.remove(hook["id"])
        manager.sync_hooks()
        return None
    try:
        return await manager.fire_hook(hook, str(req.get("text") or "").encode(), {"content-type": "text/plain"}, local=True)
    except trigmod.TriggerError as exc:
        raise RequestError(str(exc)) from None


def _truncate_events(session: Session, turn: int) -> None:
    """Keep persisted events up to (not including) user turn `turn`."""
    events = session.all_events()
    seen = 0
    cut = len(events)
    for i, e in enumerate(events):
        if e["t"] == "user":
            if seen == turn:
                cut = i
                break
            seen += 1
    # the turn_start right before the user event belongs to it too
    if cut > 0 and events[cut - 1]["t"] == "turn_start":
        cut -= 1
    session.rewrite_events(events[:cut])


# ---- the session browser (kcoder/browser.py): Claude's tool calls and the browser pane ----

def _browser_sites(manager: Manager, session: Session) -> list:
    return list(manager.cfg.get("browser_sites") or []) + list(session.meta.get("browser_sites") or [])


def _browser_grant(session: Session, url: str) -> None:
    host = browsermod.host_of(url)
    sites = [x for x in (session.meta.get("browser_sites") or []) if x != host]
    if host:
        session.meta["browser_sites"] = (sites + [host])[-50:]
        session.save_meta()


async def _browser_site_ok(manager: Manager, client, session: Session, url: str) -> str | None:
    """None when Claude may open this address in the session's tab; otherwise what to tell it.
    A site outside this machine and the user's own sites waits for the user's yes, once per session."""
    if browsermod.site_allowed(url, _browser_sites(manager, session)):
        return None
    host = browsermod.host_of(url)
    if not host or not url.lower().startswith(("http://", "https://")):
        return "Only http and https pages open in the session browser."
    reply = await _dispatch(manager, client, {"type": "review_wait", "sid": session.id, "kind": "connector", "name": "browser", "key": "site:" + host, "wait": 240,
                                              "description": f"Browser: open {host} ({url[:160]}). Claude's browser asks before any site that is not on this machine or in your own sites.",
                                              "input": {"url": url[:500]}})
    if reply.get("approved"):
        _browser_grant(session, url)
        return None
    if reply.get("pending"):
        return (f"The user has not answered kcoder's request to open {host} yet. Do not retry on your own: say it is waiting in the kcoder inbox and carry on "
                "with what does not need that site. When they approve it, kcoder tells you to open it again.")
    return f"The user declined opening {host} in the session browser" + (f": {reply.get('reason')}" if reply.get("reason") else "") + ". Do not retry; ask what they would like instead."


async def _browser_dev_url(manager: Manager, session: Session, path: str = "") -> str:
    """The address of this session's dev server, started if it is not running."""
    loop = asyncio.get_running_loop()
    fresh = session.preview is None or not session.preview.alive()
    try:
        info = await loop.run_in_executor(None, manager.preview_start, session)
    except (ValueError, previewmod.PreviewError) as exc:
        raise RequestError(f"{exc} Pass a url to open something else.")
    if fresh:
        if not await loop.run_in_executor(None, session.preview.wait_ready, 60.0):
            tail = previewmod.tail_log(session.preview.log_path, 15)
            manager.preview_stop(session, "did not start")
            raise RequestError("the dev server did not answer within 60s:\n" + tail[-800:])
        session.meta["preview"] = session.preview.info()
        manager._record(session, {"t": "system", "ts": time.time(), "text": f"preview: {info['label']} on {info['url']}"})
        manager.broadcast_sessions()
    session.meta["last_activity"] = time.time()
    return info["url"].rstrip("/") + ("/" + path.lstrip("/") if path else "/")


def _browser_save_shot(manager: Manager, session: Session, tab, png: bytes, label: str, by: str = "claude") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:40] or "page"
    name = f"shot-{int(time.time() * 1000)}-{slug}.png"
    updir = os.path.join(session.dir, "uploads")
    os.makedirs(updir, exist_ok=True)
    path = os.path.join(updir, name)
    with open(path, "wb") as f:
        f.write(png)
    proofmod.note_shot(session.meta)
    manager._record(session, {"t": "shot", "ts": time.time(), "name": name, "label": label[:160], "url": tab.url[:500], "title": tab.title[:160],
                              "mobile": tab.mobile, "by": by})
    return path


async def _browser_agent(manager: Manager, client, session: Session, action: str, args: dict) -> dict:
    """One tool call from Claude Code (kcoder/browser_mcp.py). Always answers with text; `failed` marks an error."""
    br = browsermod
    loop = asyncio.get_running_loop()

    def run(fn, *a, **kw):
        return loop.run_in_executor(None, lambda: fn(*a, **kw))

    def fail(text: str) -> dict:
        return {"text": text, "failed": True}

    if not br.enabled(manager.cfg):
        return fail("The session browser is turned off in kcoder's settings, or no Chrome-family browser is installed on this machine.")
    session.meta["last_activity"] = time.time()
    try:
        if action == "open":
            url = str(args.get("url") or "").strip()
            if not url or url.startswith("/"):
                url = await _browser_dev_url(manager, session, url)
            url = br.normalize_url(url)
            no = await _browser_site_ok(manager, client, session, url)
            if no:
                return fail(no)
            had = session.id in br.chrome.tabs
            tab = await run(br.chrome.tab, session.id)
            nav = await run(tab.navigate, url)
            if not had:
                manager.broadcast_sessions()
            if nav.get("error"):
                return fail(f"{url} did not load: {nav['error']}." + (" Nothing answers at that address; if it is the dev server, check its log." if "REFUSED" in nav["error"] else ""))
            text = "Opened " + br.page_line(tab)
        else:
            tab = br.chrome.tab(session.id, create=False)
            if tab is None:
                return fail("No page is open in this session's browser yet. Use open first.")
            # the page may have moved by itself since the last action (a timer, a late redirect): nothing
            # is read from, or done on, a site the user has not approved
            if not br.site_allowed(tab.url, _browser_sites(manager, session)):
                host = br.host_of(tab.url) or tab.url[:80]
                await run(tab.navigate, "about:blank")
                return fail(f"The page moved to {host}, a site the user has not approved for this session, so the tab was cleared. Use open with the address if the task needs that site; the user is asked first.")
            before = (len(tab.console), len(tab.network))
            text = ""
            if action == "snapshot":
                return {"text": br.snapshot_text(await run(tab.snapshot))}
            if action == "console":
                return {"text": br.page_line(tab) + "\n" + (br.problems_text(tab, 40) or "No console errors, warnings or failed requests since the page was opened.")}
            if action == "screenshot":
                label = str(args.get("label") or "page").strip() or "page"
                png = await run(tab.capture, bool(args.get("full_page")))
                path = _browser_save_shot(manager, session, tab, png, label)
                return {"text": f"Screenshot \"{label}\" of {br.page_line(tab)} is saved and shown to the user. File: {path}", "image": path}
            if action == "click":
                if not args.get("ref") and not args.get("name"):
                    return fail("Give ref (a number from the last snapshot) or name.")
                text = "Clicked " + await run(tab.click, args.get("ref"), args.get("name"))
            elif action == "type":
                what = await run(tab.type, str(args.get("text") or ""), args.get("ref"), args.get("name"), bool(args.get("submit")))
                text = f"Filled {what}" + (" and pressed Enter" if args.get("submit") else "")
            elif action == "press":
                await run(tab.press, str(args.get("key") or ""))
                text = f"Pressed {br.key_name(str(args.get('key') or ''))}"
            elif action == "scroll":
                d = str(args.get("direction") or "down")
                if d in ("top", "bottom"):
                    await run(tab.evaluate, "window.scrollTo(0, 0)" if d == "top" else "window.scrollTo(0, document.documentElement.scrollHeight)")
                else:
                    px = abs(int(args.get("pixels") or tab.size[1] * 0.8))
                    await run(tab.scroll, px if d == "down" else -px)
                text = f"Scrolled {d}"
            elif action == "evaluate":
                out = await run(tab.evaluate, str(args.get("script") or ""))
                text = "Result:\n" + (out if len(out) <= 6000 else out[:6000] + f"\n… ({len(out) - 6000} more characters)")
            elif action == "viewport":
                await run(tab.viewport, str(args.get("device") or "desktop") == "phone")
                text = f"The tab is now {'a phone (390 x 844, touch)' if tab.mobile else 'a desktop window (1280 x 800)'}"
            elif action == "back":
                text = "Went back" if await run(tab.back) else "There is no earlier page in this tab"
            elif action == "reload":
                await run(tab.reload)
                before = (0, 0)
                text = "Reloaded"
            else:
                return fail(f"unknown browser action: {action}")
            if action != "evaluate":
                text += ". Now on " + br.page_line(tab)
            else:
                text += "\nPage: " + br.page_line(tab)
            if (len(tab.console), len(tab.network)) != before or action == "reload":
                probs = br.problems_text(tab)
                if probs:
                    text += "\n" + probs
            # wherever a click or a script took the tab, it must be a page Claude may be on
            if not br.site_allowed(tab.url, _browser_sites(manager, session)):
                host = br.host_of(tab.url) or tab.url[:80]
                await run(tab.navigate, "about:blank")
                return fail(f"That went to {host}, a site the user has not approved for this session, so the tab was cleared. Use open with the address if the task needs that site; the user is asked first.")
            return {"text": text}
        # after open
        if not br.site_allowed(tab.url, _browser_sites(manager, session)):
            host = br.host_of(tab.url) or tab.url[:80]
            await run(tab.navigate, "about:blank")
            return fail(f"{url} redirected to {host}, a site the user has not approved for this session, so the tab was cleared. Open that address directly if the task needs it; the user is asked first.")
        probs = br.problems_text(tab)
        return {"text": text + "\n" + (probs or "No console errors or failed requests while it loaded.")}
    except br.BrowserError as exc:
        return fail(str(exc))
    except RequestError as exc:
        return fail(str(exc))


async def _browser_request(manager: Manager, client, session: Session, req: dict) -> dict:
    br = browsermod
    action = str(req.get("action") or "view")
    if req.get("agent"):
        return await _browser_agent(manager, client, session, action, req.get("args") if isinstance(req.get("args"), dict) else {})
    # the browser pane: the user watching, or taking over
    loop = asyncio.get_running_loop()

    def run(fn, *a, **kw):
        return loop.run_in_executor(None, lambda: fn(*a, **kw))

    if not br.available():
        return {"open": False, "available": False}
    try:
        tab = br.chrome.tab(session.id, create=False)
        if action == "open":
            url = str(req.get("url") or "").strip()
            if not url:
                url = await _browser_dev_url(manager, session)
            url = br.normalize_url(url)
            if not br.site_allowed(url, _browser_sites(manager, session)):
                _browser_grant(session, url)      # the user typed it: that is their yes for this session
            had = tab is not None
            tab = await run(br.chrome.tab, session.id)
            nav = await run(tab.navigate, url)
            if not had:
                manager.broadcast_sessions()
            if nav.get("error"):
                raise RequestError(f"{url} did not load: {nav['error']}")
        elif action == "close":
            if await run(br.chrome.close, session.id):
                manager.broadcast_sessions()
            return {"open": False, "available": True}
        elif tab is None:
            return {"open": False, "available": True, "enabled": br.enabled(manager.cfg)}
        elif action == "mouse":
            await run(tab.mouse_click, float(req.get("x") or 0), float(req.get("y") or 0))
        elif action == "scroll":
            await run(tab.scroll, float(req.get("dy") or 0), req.get("x"), req.get("y"))
        elif action == "key":
            await run(tab.press, str(req.get("key") or ""))
        elif action == "text":
            await run(tab.type, str(req.get("text") or ""))
        elif action == "back":
            await run(tab.back)
        elif action == "reload":
            await run(tab.reload)
        elif action == "viewport":
            await run(tab.viewport, bool(req.get("mobile")))
        elif action == "shot":
            png = await run(tab.capture, bool(req.get("full_page")))
            _browser_save_shot(manager, session, tab, png, str(req.get("label") or "page")[:160] or "page", by="you")
        elif action != "view":
            raise RequestError(f"unknown browser action: {action}")
        tab.used = time.time()
        if action in ("mouse", "key", "text", "back") and not br.site_allowed(tab.url, _browser_sites(manager, session)):
            _browser_grant(session, tab.url)      # the user clicked their way there
        out = {"open": True, "available": True, **tab.info(), "problems": br.problems_text(tab, 20)}
        if req.get("seq") != tab.seq or action != "view" or req.get("fresh"):
            out["shot"] = base64.b64encode(await run(tab.capture, False, "jpeg", 55)).decode("ascii")
        return out
    except br.BrowserError as exc:
        raise RequestError(str(exc))


def _computer_name() -> str:
    """What a phone paired with several computers calls this one."""
    import socket
    try:
        name = socket.gethostname().split(".")[0]
    except OSError:
        name = ""
    return (name or "computer")[:40]


def _session(manager: Manager, sid, follow: bool = True) -> Session:
    if not sid:
        raise RequestError("missing sid")
    try:
        return manager.get(str(sid), follow)
    except KeyError as exc:
        raise RequestError(str(exc))
    except ValueError as exc:
        raise RequestError(str(exc))


# ----------------------------------------------------------------------
# server
# ----------------------------------------------------------------------

async def _auto_publish(manager, session, root: str) -> None:
    """Create a private GitHub repo for `root` and push it; report in the session log."""
    try:
        spec = await asyncio.get_running_loop().run_in_executor(None, repos.publish, root)
    except Exception as exc:  # noqa: BLE001
        log.warning("auto-publish failed for %s: %s", root, exc)
        manager._record(session, {"t": "system", "ts": time.time(), "text": f"GitHub publish skipped: {exc}"})
        return
    session.meta["project"] = projects.project_info(root)
    session.meta["github"] = spec
    session.save_meta()
    manager._record(session, {"t": "system", "ts": time.time(), "text": f"published to https://github.com/{spec} (private)"})
    manager.broadcast_sessions()


def _begin_restart(manager: Manager, *, apply: bool = False, force: bool = False) -> dict:
    """Hand off to the detached updater helper and stop. The helper waits for
    this process to exit, pulls + rebuilds (apply), starts a fresh daemon,
    health-checks it and rolls the checkout back if that fails."""
    busy = manager.busy_names()
    if busy and not force:
        raise RequestError(f"{len(busy)} session(s) are working ({', '.join(busy[:3])}); "
                           "they would be interrupted and come back paused - wait, or confirm")
    try:
        if apply:
            why = updater.can_apply()
            if why:
                raise RequestError(why)
            updater.spawn_helper("apply", previous=updater.head())
        else:
            updater.spawn_helper("restart")
    except updater.UpdateError as exc:
        raise RequestError(str(exc))
    manager.restarting = True
    log.info("restarting kcoderd (%s)", "pull + rebuild" if apply else "restart")
    manager.broadcast_sessions()
    manager.loop.call_later(0.5, manager.stop.set)
    return {"restarting": True, "apply": apply}


# every static response: never framed, never sniffed, never shared cross-origin
_SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", "frame-ancestors 'none'"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-cache"),
]


def _response(status: int, reason: str, body: bytes, ctype: str = "text/plain; charset=utf-8") -> Response:
    return Response(status, reason, Headers([("Content-Type", ctype), ("Content-Length", str(len(body)))] + _SECURITY_HEADERS), body)


_UPLOAD_PIECE = 384 * 1024     # bytes of an image per reply to an "upload" request
_UPLOAD_RE = re.compile(r"^/uploads/([0-9a-f]{8})/([A-Za-z0-9_.-]+)$")


def _serve_upload(sid: str, name: str, query: str, token: str | None):
    """An image a message carried: <session dir>/uploads/<name>, only with the daemon token."""
    from urllib.parse import parse_qs
    given = (parse_qs(query).get("token") or [""])[0]
    if not token or not given or not secrets.compare_digest(given, token):
        return _response(403, "Forbidden", b"forbidden\n")
    full = os.path.join(session_dir(sid), "uploads", name)
    if ".." in name or not os.path.isfile(full):
        return _response(404, "Not Found", b"not found\n")
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    if not ctype.startswith("image/"):
        return _response(404, "Not Found", b"not found\n")
    with open(full, "rb") as f:
        body = f.read()
    resp = _response(200, "OK", body, ctype)
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


def _serve_static(request, token: str | None = None):
    path, _, query = request.path.partition("?")
    if path in ("/", ""):
        path = "/index.html"
    if path == "/health":
        return _response(200, "OK", b"ok\n")
    up = _UPLOAD_RE.match(path)
    if up:
        return _serve_upload(up.group(1), up.group(2), query, token)
    rel = os.path.normpath(path.lstrip("/"))
    if rel.startswith("..") or os.path.isabs(rel):
        return _response(404, "Not Found", b"not found\n")
    full = os.path.join(WEB_DIR, rel)
    if not os.path.isfile(full):
        return _response(404, "Not Found", b"not found\n")
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
        ctype += "; charset=utf-8"
    with open(full, "rb") as f:
        body = f.read()
    return _response(200, "OK", body, ctype)


def _web_hash() -> str:
    """A short hash of the web app's files (names, sizes, mtimes): the relay caches them under it."""
    h = hashlib.sha1()
    for root, _dirs, files in os.walk(WEB_DIR):
        for name in sorted(files):
            full = os.path.join(root, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            h.update(f"{os.path.relpath(full, WEB_DIR)}:{st.st_size}:{int(st.st_mtime)}\n".encode())
    return h.hexdigest()[:10]


_PHONE_VERSIONED = re.compile(r"^/v/[0-9a-f]{6,40}(/.*)$")


def _phone_file(path: str, token: str) -> tuple:
    """A web app file for a phone, through the tunnel: the same files the loopback listener serves.

    The relay lets a phone keep scripts and styles for an hour, by URL, so after an update a phone ran
    the old app.js for up to that long. The page (never cached) therefore names them under
    v/<hash of the web files>/: new files are new URLs, fetched at once, and the hash is dropped here."""
    m = _PHONE_VERSIONED.match(path)
    if m:
        path = m.group(1)
    r = _serve_static(SimpleNamespace(path=path), token)
    body = bytes(r.body or b"")
    if r.status_code == 200 and path.partition("?")[0].rstrip("/") in ("", "/index.html"):
        tag = _web_hash().encode()
        body = re.sub(rb'\b(href|src)="(?![a-z]+:|/|#|v/)([^"?#]+\.(?:js|css))"', lambda x: x.group(1) + b'="v/' + tag + b"/" + x.group(2) + b'"', body)
    # The phone's page carries no manifest: a Home Screen install on the iPhone keeps its own storage, so the
    # pairing has to ride in the URL iOS saves, and that is the page's own URL (fragment and all) only when
    # there is no manifest start_url to take its place. apple-mobile-web-app-capable still opens it standalone.
    if r.status_code == 200 and path.rstrip("/") in ("", "/index.html"):
        body = re.sub(rb'<link rel="manifest"[^>]*>\n?', b"", body)
    return r.status_code, r.headers.get("Content-Type") or "application/octet-stream", body


def _phone_local_connect(host: str, port: int):
    """A fresh connection to this daemon's own listener for one phone: the user-only socket where
    there is one, loopback TCP otherwise. The phone's auth frame carries the token like any client's."""
    from websockets.asyncio.client import connect, unix_connect
    sock_path = paths.SOCKET_PATH if hasattr(socket, "AF_UNIX") and not compat.WINDOWS else None

    async def open_local():
        if sock_path and os.path.exists(sock_path):
            try:
                return await unix_connect(sock_path, uri="ws://localhost/ws", max_size=64 * 1024 * 1024)
            except OSError as exc:
                # a dead socket file (another kcoderd start replaced ours and then failed): loopback TCP still answers
                log.warning("phone: the socket %s refused (%s); using loopback TCP", sock_path, exc)
        return await connect(f"ws://127.0.0.1:{port}/ws", max_size=64 * 1024 * 1024)
    return open_local


def allowed_hosts(port: int) -> set:
    return {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}


def allowed_origins(port: int) -> set:
    return {f"http://{h}" for h in allowed_hosts(port)}


def _make_process_request(port: int, token: str | None = None):
    """The loopback listener. Anything on this machine can open a TCP
    connection to it, so every request must look like it came from our own
    page: a loopback Host (no DNS rebinding) and, for browsers, our own
    Origin. Non-browser clients send no Origin and prove themselves with the
    token in their first frame."""
    hosts = allowed_hosts(port)
    origins = allowed_origins(port)

    def process_request(connection, request):
        host = request.headers.get("Host", "")
        if host not in hosts:
            log.warning("refused request with Host %r", host[:80])
            return _response(403, "Forbidden", b"forbidden\n")
        if request.headers.get("Upgrade", "").lower() != "websocket":
            return _serve_static(request, token)
        origin = request.headers.get("Origin")
        if origin is not None and origin not in origins:
            log.warning("refused websocket from Origin %r", origin[:80])
            return _response(403, "Forbidden", b"forbidden\n")
        return None
    return process_request


def _unix_process_request(connection, request):
    # the socket file is user-only; still, only websocket upgrades are served here
    if request.headers.get("Upgrade", "").lower() != "websocket":
        return _response(404, "Not Found", b"websocket only\n")
    return None


async def _client_sender(client: Client) -> None:
    while True:
        frame = await client.queue.get()
        await client.ws.send(frame)


async def _handle(ws, manager: Manager, token: str) -> None:
    try:
        raw = await asyncio.wait_for(ws.recv(), timeout=10)
        hello = json.loads(raw)
        if hello.get("type") != "auth" or not secrets.compare_digest(str(hello.get("token", "")), token):
            await asyncio.sleep(0.5)   # no fast guessing
            await ws.send(json.dumps({"type": "reply", "id": hello.get("id"), "ok": False, "error": "unauthorized"}))
            await ws.close(4401, "unauthorized")
            return
    except Exception:  # noqa: BLE001
        await ws.close(4400, "expected auth frame")
        return

    client = Client(ws)
    client.phone = hello.get("via") == "phone"
    manager.clients.add(client)
    sender = asyncio.create_task(_client_sender(client))
    await ws.send(json.dumps({"type": "reply", "id": hello.get("id"), "ok": True, "version": __version__,
                              "installed": updater.installed_version(), "dev": updater.is_dev_install(),
                              "web": _web_hash(), "computer": _computer_name()}))
    client.queue.put_nowait(manager.sessions_frame())
    client.queue.put_nowait(manager.chats_frame())
    slow_locks: dict = {}
    slow_tasks: set = set()
    client.queue.put_nowait(json.dumps({"type": "conditions", **conditions.payload(manager.cfg)}))
    try:
        async for raw in ws:
            try:
                req = json.loads(raw)
            except json.JSONDecodeError:
                continue
            rid = req.get("id")
            if req.get("type") == "shutdown":
                await ws.send(json.dumps({"type": "reply", "id": rid, "ok": True}))
                manager.stop.set()
                continue
            if req.get("type") in _SLOW_REQUESTS:
                # a request that can take a while (a recap is a model call, a pull or a clone is the network)
                # runs beside the connection: send, stop and approve from the same window are not held up
                # behind it. Slow requests of one kind for one session still run one after the other.
                key = (_SLOW_REQUESTS[req["type"]], str(req.get("sid") or ""))
                lock = slow_locks.setdefault(key, asyncio.Lock())
                task = asyncio.create_task(_answer(manager, client, ws, req, lock))
                slow_tasks.add(task)
                task.add_done_callback(slow_tasks.discard)
                continue
            await _answer(manager, client, ws, req)
    finally:
        manager.clients.discard(client)
        for session in manager.sessions.values():
            if session.shell is not None and getattr(session.shell, "owner", None) is client:
                session.shell.detach()
        sender.cancel()


# request types answered beside the connection, and the group whose members wait for each other per session
_SLOW_REQUESTS = {"repos": "repos", "recap": "recap", "brief": "brief", "clone": "clone", "preview": "preview", "deploys": "deploys",
                  "pull": "git", "merge": "git", "pr": "git", "job_wait": "job_wait", "review_wait": "review_wait",
                  "search": "search", "storage": "storage", "browser": "browser", "wrapped": "stats", "stats_full": "stats", "handoffs": "handoffs", "export": "export"}


async def _answer(manager, client, ws, req: dict, lock=None) -> None:
    """Run one request and send its reply (a connection that closed meanwhile is not an error)."""
    rid = req.get("id")
    try:
        if lock is not None:
            async with lock:
                result = await _dispatch(manager, client, req)
        else:
            result = await _dispatch(manager, client, req)
        reply = {"type": "reply", "id": rid, "ok": True, **result}
    except RequestError as exc:
        reply = {"type": "reply", "id": rid, "ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        log.exception("request failed: %s", req.get("type"))
        reply = {"type": "reply", "id": rid, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if rid is None:
        return
    if lock is None:
        await ws.send(json.dumps(reply))
        return
    try:
        await ws.send(json.dumps(reply))
    except Exception:  # noqa: BLE001
        pass


def _load_or_create_token() -> str:
    paths.ensure_data_dir()
    try:
        with open(paths.TOKEN_PATH, "r", encoding="utf-8") as f:
            token = f.read().strip()
        if token:
            return token
    except FileNotFoundError:
        pass
    token = secrets.token_urlsafe(32)
    with open(paths.TOKEN_PATH, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    os.chmod(paths.TOKEN_PATH, 0o600)
    return token


def read_daemon_info() -> dict | None:
    try:
        with open(paths.DAEMON_INFO_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None



def _close_backend(engine) -> None:
    """End a Claude session's long-lived claude process (its session was reset or closed)."""
    close = getattr(engine.backend, "close", None)
    if close:
        try:
            close()
        except Exception:  # noqa: BLE001
            pass

def _pid_alive(pid: int) -> bool:
    return compat.pid_alive(pid)


def _turn_owner_alive(owner) -> bool:
    """True when the kcoderd that recorded a turn pid is still running and is not us."""
    try:
        owner = int(owner or 0)
    except (TypeError, ValueError):
        return False
    return owner > 0 and owner != os.getpid() and _pid_alive(owner)


def _port_open(host: str, port: int) -> bool:
    """True if kcoderd answers /health on host:port."""
    try:
        with socket.create_connection((host, port), timeout=0.5) as s:
            s.sendall(f"GET /health HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode())
            s.settimeout(1.0)
            data = s.recv(256)
        return data.startswith(b"HTTP/1.1 200")
    except OSError:
        return False


def _socket_answers(path: str) -> bool:
    """True when a process accepts connections on the Unix socket file."""
    if not os.path.exists(path):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            s.connect(path)
        return True
    except OSError:
        return False


def already_running() -> dict | None:
    info = read_daemon_info()
    if info and _pid_alive(int(info.get("pid", 0))) and _port_open(info["host"], info["port"]):
        return info
    return None


async def _serve(host: str, port: int) -> None:
    loop = asyncio.get_running_loop()
    token = _load_or_create_token()
    manager = Manager(loop)
    manager.load_from_disk()
    manager.start_backfill()
    manager.phone = phonemod.Phone(loop, token, _phone_local_connect(host, port), lambda path: _phone_file(path, token), version=f"{__version__}+{_web_hash()}")
    manager.phone.on_phones = lambda n: manager.loop.call_soon_threadsafe(manager.broadcast_sessions)

    async def on_hook(hash_: str, body: bytes, headers: dict) -> tuple:
        hook = next((h for h in manager.triggers.hooks if trigmod.token_hash(h["token"]) == hash_), None)
        try:
            await manager.fire_hook(hook, body, headers)
            return 202, "started a session"
        except trigmod.TriggerError as exc:
            return exc.status, str(exc)
    manager.phone.on_hook = on_hook
    manager.phone.set_hooks(manager.triggers.hashes())
    if manager.phone.enabled():
        manager.phone.start()

    stop = manager.stop
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (RuntimeError, NotImplementedError):
            pass  # not the main thread (embedded/tests) or Windows

    origins = [None] + sorted(allowed_origins(port))
    # a user-only Unix socket where the platform has them (not Windows: loopback TCP only). The TCP
    # port is bound first: a second kcoderd started by hand next to a running one then fails on the
    # port before it has touched the socket file (one that got there first used to replace the live
    # socket and then die on the port, leaving a dead socket file that refused every phone and
    # terminal client until the daemon restarted). A socket file something still answers on is
    # never removed.
    sock_path = paths.SOCKET_PATH if hasattr(socket, "AF_UNIX") and not compat.WINDOWS else None
    unix_server = None
    async with serve(
        lambda ws: _handle(ws, manager, token),
        host, port,
        origins=origins,
        process_request=_make_process_request(port, token),
        max_size=64 * 1024 * 1024,
        server_header=None,
    ) as server:
        if sock_path:
            if _socket_answers(sock_path):
                raise SystemExit(f"another kcoderd answers on {sock_path}; not starting")
            try:
                os.remove(sock_path)
            except FileNotFoundError:
                pass
            old_umask = os.umask(0o177)   # the socket is created user-only
            try:
                unix_server = await unix_serve(
                    lambda ws: _handle(ws, manager, token), path=sock_path,
                    process_request=_unix_process_request, max_size=64 * 1024 * 1024, server_header=None,
                ).__aenter__()
            finally:
                os.umask(old_umask)
            try:
                os.chmod(sock_path, 0o600)
            except OSError:
                pass
        info = {"host": host, "port": port, "pid": os.getpid(), "started": time.time(), "version": __version__,
                "socket": sock_path}
        _atomic_write(paths.DAEMON_INFO_PATH, json.dumps(info))
        os.chmod(paths.DAEMON_INFO_PATH, 0o600)
        log.info("kcoderd %s listening on ws://%s:%d/ws%s (pid %d)", __version__, host, port,
                 f" and {sock_path}" if sock_path else "", os.getpid())
        updates = asyncio.create_task(_update_loop(manager))
        prs = asyncio.create_task(_kept("pull requests", _pr_loop, manager))
        sched = asyncio.create_task(_schedule_loop(manager))
        pv = asyncio.create_task(_kept("previews", _preview_loop, manager))
        dp = asyncio.create_task(_kept("deploys", _deploy_loop, manager))
        sg = asyncio.create_task(_kept("signals", _signals_loop, manager))
        cond = asyncio.create_task(_conditions_loop(manager))
        awk = asyncio.create_task(_awake_loop(manager))
        bgt = asyncio.create_task(_bgtasks_loop(manager))
        hk = asyncio.create_task(_kept("housekeeping", _housekeeping_loop, manager))
        await stop.wait()
        log.info("shutting down")
        for task in (updates, prs, sched, pv, dp, sg, cond, awk, bgt, hk):
            task.cancel()
        manager.shutdown()
        server.close()
        if unix_server is not None:
            unix_server.close()
    for p in (paths.DAEMON_INFO_PATH, sock_path):
        try:
            if p:
                os.remove(p)
        except FileNotFoundError:
            pass


def _git_has_remote(path: str) -> bool:
    return bool(subprocess.run(["git", "-C", path, "remote"], capture_output=True, text=True).stdout.strip())


async def _schedule_loop(manager: Manager) -> None:
    """Every 30s: queue due scheduled jobs (once each, even after sleep)."""
    while not manager.stop.is_set():
        try:
            await asyncio.wait_for(manager.stop.wait(), timeout=float(os.environ.get("KCODER_SCHEDULE_TICK", "30")))
            return
        except asyncio.TimeoutError:
            pass
        try:
            if manager.schedules.due():
                await manager.run_due_schedules()
                manager.broadcast_sessions()
        except Exception as exc:  # noqa: BLE001
            log.warning("schedule loop: %s", exc)


async def _kept(name: str, loop_fn, manager: Manager) -> None:
    """Run one of the daemon's background loops, and start it again if it ever fails: an error in one
    pass (a session saved mid-archive, a tab that went away) used to end the loop until the next restart."""
    while not manager.stop.is_set():
        try:
            await loop_fn(manager)
            return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("%s loop failed; starting it again", name)
            try:
                await asyncio.wait_for(manager.stop.wait(), timeout=5)
                return
            except asyncio.TimeoutError:
                pass


async def _preview_loop(manager: Manager) -> None:
    """Stop dev servers of sessions that have been idle for a while."""
    while not manager.stop.is_set():
        try:
            await asyncio.wait_for(manager.stop.wait(), timeout=60)
            return
        except asyncio.TimeoutError:
            pass
        idle_s = float(manager.cfg.get("preview_idle_minutes") or 20) * 60
        for session in list(manager.sessions.values()):
            pv = session.preview
            if pv is None:
                continue
            if not pv.alive():
                manager.preview_stop(session, "the dev server exited")
            elif not session.engine.busy and time.time() - float(session.meta.get("last_activity") or 0) > idle_s:
                manager.preview_stop(session, f"idle for {int(idle_s // 60)} minutes")
        if browsermod.chrome.tabs:
            busy = {s_.id for s_ in manager.sessions.values() if s_.engine.busy}
            gone = await asyncio.get_running_loop().run_in_executor(None, browsermod.chrome.reap, busy)
            if gone:
                manager.broadcast_sessions()


async def _pr_loop(manager: Manager) -> None:
    """Keep PR state + CI status fresh for the pane headers."""
    loop = asyncio.get_running_loop()
    while not manager.stop.is_set():
        try:
            await asyncio.wait_for(manager.stop.wait(), timeout=float(os.environ.get("KCODER_PR_POLL") or 90))
            return
        except asyncio.TimeoutError:
            pass
        changed = False
        for session in list(manager.sessions.values()):
            pr = session.meta.get("pr")
            if not pr or pr.get("state") not in (None, "OPEN"):
                continue
            try:
                fresh = await loop.run_in_executor(None, prmod.refresh_status, pr, session.engine.cwd)
            except Exception as exc:  # noqa: BLE001
                log.warning("pr status failed for %s: %s", session.meta.get("name"), exc)
                continue
            if fresh and {k: fresh.get(k) for k in ("state", "draft", "checks")} != {k: pr.get(k) for k in ("state", "draft", "checks")}:
                session.meta["pr"] = fresh
                session.save_meta()
                manager._record(session, {"t": "git", "ts": time.time(),
                                          "text": f"PR #{fresh.get('number')}: {fresh.get('state', '').lower()}, checks {fresh.get('checks')}"})
                changed = True
            if fresh and fresh.get("checks") == "failure" and manager.cfg.get("ci_autofix", True) is not False:
                changed = await _ci_autofix(manager, session, fresh) or changed
        if changed:
            manager.broadcast_sessions()


async def _ci_autofix(manager: Manager, session: Session, fresh: dict) -> bool:
    """A red check on the session's PR: fetch the failing log once per head
    commit (at most three times per PR) and ask the session to fix it. Its
    push goes through the usual review gate, so the fix lands in review."""
    pr = session.meta.get("pr") or fresh
    head = fresh.get("head") or ""
    if not head or pr.get("autofix_head") == head or int(pr.get("autofix_count") or 0) >= 3:
        return False
    try:
        report = await asyncio.get_running_loop().run_in_executor(None, prmod.failure_report, fresh, session.engine.cwd)
    except Exception as exc:  # noqa: BLE001
        log.warning("ci autofix: log fetch failed for %s: %s", session.meta.get("name"), exc)
        return False
    pr = {**fresh, "autofix_head": head, "autofix_count": int(pr.get("autofix_count") or 0) + 1}
    session.meta["pr"] = pr
    session.save_meta()
    if not report:
        return False
    text = (f"CI failed on PR #{pr.get('number')} ({pr.get('title') or ''}) at commit {head[:7]}.\n\n{report}\n\n"
            "Fix the cause (not the test, unless the test is wrong), run the relevant tests here, commit, and push to the same branch; "
            "the PR updates itself. If the failure is unrelated to this change, say so and stop.")
    manager._record(session, {"t": "git", "ts": time.time(), "text": f"PR #{pr.get('number')}: a check failed at {head[:7]}; the failing log was sent to this session to fix"})
    if session.engine.busy:
        session.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
    else:
        try:
            manager.record_user(session, text, [])
            session.engine.send(text, [])
        except EngineBusy:
            session.meta.setdefault("queue", []).insert(0, {"text": text, "added": time.time()})
    session.save_meta()
    manager.notify(f"{session.meta['name']}: CI failed", f"PR #{pr.get('number')}: fixing the failing check", session.id)
    return True


async def _deploy_loop(manager: Manager) -> None:
    """Deploy status for every repo with targets: a light interval, faster while something builds."""
    loop = asyncio.get_running_loop()
    await asyncio.sleep(float(os.environ.get("KCODER_DEPLOY_DELAY", "20")))
    while not manager.stop.is_set():
        roots = manager.deploy_roots()
        for root in roots:
            if manager.stop.is_set():
                return
            try:
                await loop.run_in_executor(None, manager.deploy_refresh, root)
            except Exception as exc:  # noqa: BLE001
                log.warning("deploy status failed for %s: %s", root, exc)
        building = any((manager.deploy_entry(r) or {}).get("state") == "building" for r in roots)
        wait = float(os.environ.get("KCODER_DEPLOY_POLL") or (60 if building else 300))
        try:
            await asyncio.wait_for(manager.stop.wait(), timeout=wait)
            return
        except asyncio.TimeoutError:
            pass


async def _signals_loop(manager: Manager) -> None:
    """Asks each project's services when they are due (signals.py): numbers and errors every quarter of an hour,
    a watched address every five minutes. No model is involved; a change is told and may start work (triggers.py)."""
    loop = asyncio.get_running_loop()
    try:
        await asyncio.wait_for(manager.stop.wait(), timeout=float(os.environ.get("KCODER_SIGNALS_DELAY", "25")))
        return
    except asyncio.TimeoutError:
        pass
    while not manager.stop.is_set():
        read = False
        for src in manager.signals.due():
            if manager.stop.is_set():
                return
            change = await loop.run_in_executor(None, manager.signals.refresh, src["id"])
            read = True
            try:
                await manager.signal_changed(src, change)
            except Exception:  # noqa: BLE001
                log.exception("signal change for %s", src.get("id"))
        if read:
            manager.broadcast_business()
        try:
            await asyncio.wait_for(manager.stop.wait(), timeout=float(os.environ.get("KCODER_SIGNALS_TICK", "20")))
            return
        except asyncio.TimeoutError:
            pass


ARCHIVE_GRACE = float(os.environ.get("KCODER_ARCHIVE_GRACE") or 45)   # seconds between the end of background work and the archive that waited for it


def _bgtasks_scan(manager: Manager) -> bool:
    changed = False
    for session in list(manager.sessions.values()):
        engine = session.engine
        if engine.provider.kind != "claude":
            continue
        backend = engine.backend
        sid = getattr(backend, "session_id", None) or session.meta.get("claude_session")
        try:
            if session.bg.refresh(sid, bool(getattr(backend, "process_alive", False)), getattr(backend, "_proc_started", None)):
                changed = True
            if session.bg.lost:
                _note_lost(manager, session)
            if session.bg.running() and hasattr(backend, "_bg_until"):
                backend._bg_until = max(backend._bg_until, time.monotonic() + 300)   # the idle reaper leaves it up while they run
        except Exception as exc:  # noqa: BLE001 - one odd transcript must not stop the others
            log.debug("background tasks of %s: %s", session.id, exc)
    return changed


def _note_lost(manager: Manager, session: Session) -> None:
    """Background work that went down with its Claude Code process (replaced after a change of model,
    trust or instructions, killed by a stop that had to fall back, or gone over a restart) used to end
    without a word: the background tab said "stopped" and the chat said nothing. Say it in the chat,
    once per task (the ids are kept in the session's meta: a later start reads the same transcript)."""
    lost, session.bg.lost = session.bg.lost, []
    noted = list(session.meta.get("bg_lost_noted") or [])
    fresh = [t for t in lost if t.get("id") not in noted]
    if not fresh:
        return
    session.meta["bg_lost_noted"] = (noted + [t.get("id") for t in fresh])[-200:]
    names = [str(t.get("description") or t.get("id") or "a task")[:80] for t in fresh]
    what = f'"{names[0]}"' + (f" and {len(names) - 1} more" if len(names) > 1 else "")
    manager._record(session, {"t": "notice", "ts": time.time(), "kind": "bg_lost",
                              "text": f"Background work stopped before it finished: {what}. It ended with its Claude Code process "
                                      "(the process was replaced or exited). Nothing will report back on it; ask again to run it again."})
    manager.loop.call_soon_threadsafe(session.save_meta)


HOUSEKEEPING_SECONDS = 6 * 3600


async def _housekeeping_loop(manager: Manager) -> None:
    """A minute after start and every six hours: cut the logs back to their newest part, and, when
    the user set "keep archived chats for N days" (off by default), delete the archived chats older
    than that (storage.py says which ones are never taken)."""
    loop = asyncio.get_running_loop()
    wait = float(os.environ.get("KCODER_HOUSEKEEPING_DELAY") or 60)
    while not manager.stop.is_set():
        try:
            await asyncio.wait_for(manager.stop.wait(), timeout=wait)
            return
        except asyncio.TimeoutError:
            pass
        wait = HOUSEKEEPING_SECONDS
        for path in (paths.DAEMON_LOG_PATH, paths.UPDATE_LOG_PATH, os.path.join(paths.DATA_DIR, "app.log")):
            await loop.run_in_executor(None, storagemod.trim_log, path)
        keep = int(manager.cfg.get("storage_keep_days") or 0)
        if keep >= 7:
            done = await manager.purge(storagemod.old_chats(dict(manager.chats), set(manager.sessions), keep))
            if done["chats"]:
                log.info("storage: removed %d archived chats older than %d days (%s)", done["chats"], keep, storagemod.human(done["bytes"]))


async def _bgtasks_loop(manager: Manager) -> None:
    """Every 3 seconds: read what Claude Code wrote about the agents and commands it left running in
    the background (bgtasks.py), so the background tab lists them and a session stays yellow while they
    run; a change sends a sessions frame."""
    loop = asyncio.get_running_loop()
    while not manager.stop.is_set():
        try:
            if await loop.run_in_executor(None, _bgtasks_scan, manager):
                manager.broadcast_sessions()
            manager.archive_done()
        except Exception as exc:  # noqa: BLE001
            log.warning("background tasks: %s", exc)
        try:
            await asyncio.wait_for(manager.stop.wait(), timeout=3)
            return
        except asyncio.TimeoutError:
            pass


async def _awake_loop(manager: Manager) -> None:
    """Every 30 seconds: hold the Mac awake with the lid closed, or let it sleep,
    as config keep_awake and the power source say (awake.py). Tells the phones
    before a low battery lets the Mac sleep."""
    loop = asyncio.get_running_loop()
    if not awakemod.supported():
        return
    while not manager.stop.is_set():
        manager._awake_wake.clear()
        try:
            before = bool(manager.awake.get("held"))
            wake_on = bool(manager.cfg.get("wake_for_routines"))
            st = await loop.run_in_executor(None, awakemod.tick, manager.cfg.get("keep_awake") or "off", wake_on and manager.routine_busy())
            st["wake"] = await loop.run_in_executor(None, manager.wake_state, wake_on)
            changed = {k: st.get(k) for k in ("held", "ac", "pct")} != {k: manager.awake.get(k) for k in ("held", "ac", "pct")}
            manager.awake = st
            if before and not st.get("held") and st.get("mode") != "off":
                manager.phone_push("your Mac sleeps when its lid is closed now", str(st.get("why") or ""), "", "awake")
            if changed:
                manager.broadcast_sessions()
        except Exception as exc:  # noqa: BLE001
            log.warning("keep awake: %s", exc)
        stopper = asyncio.ensure_future(manager.stop.wait())
        waker = asyncio.ensure_future(manager._awake_wake.wait())
        done, _ = await asyncio.wait({stopper, waker}, timeout=30, return_when=asyncio.FIRST_COMPLETED)
        for f in (stopper, waker):
            if not f.done():
                f.cancel()
        if stopper in done:
            return


async def _conditions_loop(manager: Manager) -> None:
    """Every 30 minutes (and right after a settings change): fetch the
    snow and bitcoin readings and push them to every client. Off with
    KCODER_CONDITIONS=off; a failed fetch keeps the last reading."""
    loop = asyncio.get_running_loop()
    await asyncio.sleep(2)
    while not manager.stop.is_set():
        manager._cond_wake.clear()
        try:
            if conditions.disabled() or not conditions.settings(manager.cfg)["enabled"]:
                pl = conditions.payload(manager.cfg)
            else:
                manager._cond_at = time.time()
                pl = await loop.run_in_executor(None, conditions.refresh, manager.cfg)
            manager.broadcast_raw(json.dumps({"type": "conditions", **pl}))
        except Exception as exc:  # noqa: BLE001
            log.warning("conditions refresh failed: %s", exc)
        stopper = asyncio.ensure_future(manager.stop.wait())
        waker = asyncio.ensure_future(manager._cond_wake.wait())
        done, _ = await asyncio.wait({stopper, waker}, timeout=conditions.REFRESH, return_when=asyncio.FIRST_COMPLETED)
        for f in (stopper, waker):
            if not f.done():
                f.cancel()
        if stopper in done:
            return


async def _update_loop(manager: Manager) -> None:
    """On start and once a day: fetch the checkout's upstream and count new
    commits. Nothing is installed here; the app offers the pull."""
    loop = asyncio.get_running_loop()
    await asyncio.sleep(float(os.environ.get("KCODER_UPDATE_DELAY", "5")))
    while not manager.stop.is_set():
        try:
            before = updater.status_summary()
            summary = await loop.run_in_executor(None, updater.check)
            if summary != before:
                manager._upd_at = 0
                manager.broadcast_sessions()
        except Exception as exc:  # noqa: BLE001
            log.warning("update check failed: %s", exc)
        try:
            await asyncio.wait_for(manager.stop.wait(), timeout=updater.CHECK_INTERVAL)
            return
        except asyncio.TimeoutError:
            pass


def main(argv: list | None = None) -> None:
    parser = argparse.ArgumentParser(prog="kcoderd", description="kcoder session daemon")
    parser.add_argument("--host", default=paths.DEFAULT_HOST, help="bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=paths.DEFAULT_PORT)
    parser.add_argument("--log-file", default=None, help="log to this file instead of stderr")
    args = parser.parse_args(argv)

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        parser.error("kcoderd runs shell commands; it only binds to loopback addresses")

    paths.ensure_data_dir()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        filename=args.log_file,
    )
    # one "connection open" per window, page load and health check told nobody anything
    logging.getLogger("websockets.server").setLevel(logging.WARNING)
    storagemod.trim_log(paths.DAEMON_LOG_PATH)
    running = already_running()
    if running:
        # Exit 0: the login item restarts kcoderd after any other exit, so with a daemon the app had
        # started already running, launchd started a second one every ten seconds for as long as the
        # first lived, each adding this line to the log.
        print(f"kcoderd is already running (pid {running['pid']}, port {running['port']})", file=sys.stderr)
        sys.exit(0)
    asyncio.run(_serve(args.host, args.port))


if __name__ == "__main__":
    main()
