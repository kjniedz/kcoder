"""Headless agent engine for kcoder.

An `Engine` owns one conversation: provider backend, model, working directory,
message history, and approval policy. It never touches a terminal. Everything
it does is reported through `emit(event)` as plain dicts, and everything it
needs from a human arrives through `send()`, `approve()`, and `interrupt()`.

Events (all carry "t" = type and "ts" = unix time):

    turn_start        {}
    assistant_start   {}                       a streamed reply is beginning
    text              {delta}                  streamed text (not persisted)
    assistant_end     {text, elapsed}          full text of that reply segment
    usage             {input, output, cache_read, cache_write, model, elapsed}
    tool_call         {id, name, input, description}
    approval_request  {id, name, description, input}
    retry             {attempt, max, delay, reason}   backing off before retrying
    compaction_start  {tokens}
    compaction        {summary, messages_before, tokens_before}
    handoff_start     {tokens}            the daemon then records `handoff` {to, name, summary}
    plan              {limit, utilization, resets_at, status, delta}   Claude plan limit use (not persisted)
    approval_result   {id, approved}
    tool_output       {id, delta}                  live output of a running command (not persisted)
    tool_result       {id, name, content, is_error, elapsed}
    notice            {text}                   something the user must see
    info              {text}                   low-key informational line
    error             {text}                   the turn failed
    status            {status}                 idle | working | waiting | error
    turn_end          {result, elapsed}        result: ok | interrupted | error

A turn runs on its own thread so the owner (the daemon) stays responsive;
`emit` is therefore called from that thread and must be thread-safe.
"""

from __future__ import annotations

import base64
import logging
import mimetypes
import os
import random
import threading
import time
import uuid

from .lazylibs import anthropic, openai
from . import projects, routing, rules as repo_rules
from .providers import ModelUnavailable, NotOnPlan, PlanLimitReached, ProviderOutage
from .agents import AgentError
from .tools import DANGEROUS_TOOLS, DRY_RUN_NOTE, READ_ONLY_TOOLS, describe_tool_call, dry_run_allowed, execute_tool

# after a fallback, keep using the fallback provider this long before trying the primary again
FALLBACK_STICKY_SECONDS = 600
# test hook: comma-separated provider ids that must fail as if rate limited
_SIMULATED_OUTAGE = {p for p in os.environ.get("KCODER_SIMULATE_OUTAGE", "").split(",") if p}


def _fallback_errors() -> tuple:
    """The errors that send a call to the fallback provider (looked up per use: the libraries load lazily)."""
    return (anthropic.RateLimitError, openai.RateLimitError, anthropic.APIConnectionError, openai.APIConnectionError,
            anthropic.InternalServerError, openai.InternalServerError, ProviderOutage)


SYSTEM_PROMPT = """\
You are kcoder, a terminal coding agent developed by Kyle Niedzwiecki.

You help with software engineering tasks in the user's current working
directory: {cwd}

You have tools to read, write, and edit files, list directories, and run
bash commands. Use them to get things done rather than just describing
what the user could do. Read files before editing them. When a task needs
multiple steps, work through them with tool calls until it's complete,
then summarize what you did.

Keep responses concise and terminal-friendly. Use markdown for structure
and code blocks for code.

# Long-running commands

A shell command is killed after ten minutes. For builds, test suites,
installs, deploys, or anything that may run longer than a minute, run it as
a background job instead:

    kcoder job run -- <command>

It returns the output when the command finishes, or, after a minute, says
the job is still running and shows the output so far; keep working on other
things and kcoder sends you the result as a message when the job ends.
`kcoder job tail <id>`, `kcoder job wait <id>` and `kcoder job stop <id>`
check on it, wait for it, or stop it.

# Other sessions

Other kcoder sessions may be working in this project at the same time, each
in its own checkout. `kcoder peers` lists them, what each is doing and which
files it changed. `kcoder peers tell <name> <text>` leaves a note for one of
them (it reads it with its next message; it does not answer at once). Use
them when kcoder says another session changed the same files, or before a
change that reaches far (a rename, a shared type, a migration).\
"""

# Tool results are stored in history in full, but events carry a bounded
# preview so a chatty command can't flood the UI or the event log.
TOOL_RESULT_PREVIEW = 4000

STATUS_IDLE = "idle"
STATUS_WORKING = "working"
STATUS_WAITING = "waiting"
STATUS_ERROR = "error"

# Trust levels: which tools run without asking.
TRUST_AUTO = "auto"     # everything
TRUST_WRITE = "write"   # reads + file writes/edits; shell is gated
TRUST_READ = "read"     # reads only; writes, edits and shell are gated (default)
TRUST_NONE = "none"     # everything is gated
TRUST_DRY = "dry"       # dry run: reads only, writes come back unexecuted; the reply carries the plan and the diff
TRUST_LEVELS = (TRUST_AUTO, TRUST_WRITE, TRUST_READ, TRUST_NONE, TRUST_DRY)

DRY_RUN_PROMPT = """\
# Dry run

This session is a dry run. You may read files and run commands that only
read (ls, cat, grep, git status / log / diff and the like). Do not change
anything: no file writes or edits, no commands that build, install, commit,
push or otherwise change state; such calls come back unexecuted. Instead,
investigate, then reply with (1) a short plan and (2) the exact change as
unified diffs in ```diff blocks, one per file, plus the commands you would
run. The user reads the plan and turns it into a real run when ready."""

MAX_RETRIES = 5
RETRY_BASE_SECONDS = 2.0
RETRY_MAX_SECONDS = 30.0

# Context compaction: when the last prompt reached this many tokens, the
# history is summarised before the next turn.
DEFAULT_COMPACT_AT = 150_000

SUMMARY_WAIT_SECONDS = float(os.environ.get("KCODER_SUMMARY_WAIT") or 300)   # a second read for a summary that came back empty

COMPACT_PROMPT = """We are about to compact this conversation to free up context. Write a
thorough handoff summary for a fresh instance of yourself that will continue
the work with no other memory. Do not use any tools. Include, in markdown:

1. The user's overall goal and any standing instructions or preferences.
2. What has been done so far, with the exact file paths that were read,
   created, or changed, and what changed in them.
3. Decisions made and why, and anything tried that did not work.
4. Current state: what is in progress, what is verified, what is not.
5. Precise next steps.

Be concrete. Prefer exact names, paths, commands, and error text over prose."""


# the user side of a turn Claude Code started by itself (background work it launched finished): the
# history keeps alternating user / assistant, and a handoff summary reads what happened
REPORT_NOTE = "(background work from an earlier turn finished; Claude Code reported back on its own)"


class Interrupted(Exception):
    """Raised inside a turn when the user interrupts it."""


class EngineBusy(Exception):
    """Raised by send() while a turn is already running."""


def build_user_content(text: str, image_paths: list, kind: str):
    """Message `content` for a user turn: a plain string when there are no
    images, otherwise text + image blocks in the provider's format."""
    if not image_paths:
        return text
    blocks: list = []
    if text.strip():
        blocks.append({"type": "text", "text": text})
    for path in image_paths:
        media_type = mimetypes.guess_type(path)[0] or "image/png"
        with open(path, "rb") as f:
            data = base64.standard_b64encode(f.read()).decode()
        if kind == "cli":                       # an agent program reads the image as a file
            blocks.append({"type": "text", "text": f"[Attached image, saved at {path}: open that file to see it]"})
        elif kind in ("anthropic", "claude"):     # Claude Code takes the same blocks over stream-json
            blocks.append({
                "type": "image",
                "source": {"type": "base64", "media_type": media_type, "data": data},
            })
        else:  # openai-compatible
            blocks.append({
                "type": "image_url",
                "image_url": {"url": f"data:{media_type};base64,{data}"},
            })
    return blocks


class _Approval:
    def __init__(self, request_id: str):
        self.id = request_id
        self.decided = threading.Event()
        self.approved = False


class _CaptureHooks:
    """Hooks that collect streamed text and refuse tools (used for compaction)."""

    def __init__(self, check=None):
        self.text = ""
        self.usage_in = 0
        self.usage_out = 0
        # the engine's stop check: the backends poll _check_interrupt while they wait on the model,
        # so stop works while a summary is being written too
        self._check_interrupt = check or (lambda: None)

    def on_stream(self, it):
        for piece in it:
            self._check_interrupt()
            self.text += piece or ""

    def reset_text(self):
        """What was read so far was not the answer (Claude Code was reporting on background work first)."""
        self.text = ""

    def usage(self, i, o, **kw):
        self.usage_in += int(i or 0)
        self.usage_out += int(o or 0)

    def handle_tool_call(self, name, tool_input, call_id=None):
        return "Tools are unavailable while compacting; write the summary instead.", True

    def notice(self, m):
        pass

    def info(self, m):
        pass


def _retryable(exc: Exception) -> str | None:
    """Reason string if the error is worth retrying with backoff."""
    if isinstance(exc, (anthropic.RateLimitError, openai.RateLimitError)):
        return "rate limited"
    if isinstance(exc, (anthropic.APIConnectionError, openai.APIConnectionError)):
        return "connection error"
    if isinstance(exc, ProviderOutage):
        return "outage"
    status = getattr(exc, "status_code", None)
    if status in (500, 502, 503, 529):
        return "overloaded" if status == 529 else f"server error {status}"
    return None


class Engine:
    def __init__(
        self,
        *,
        provider,
        backend,
        model: str,
        cwd: str,
        auto_approve: bool = False,
        trust: str | None = None,
        project_root: str | None = None,
        messages: list | None = None,
        emit=None,
        compact_at: int = DEFAULT_COMPACT_AT,
    ):
        self.provider = provider
        self.backend = backend
        self.model = model
        self.cwd = cwd
        self.trust = trust if trust in TRUST_LEVELS else (TRUST_AUTO if auto_approve else TRUST_READ)
        self.project_root = project_root or cwd
        self.compact_at = compact_at
        self.messages: list = messages if messages is not None else []
        self._emit = emit or (lambda ev: None)

        self.status = STATUS_IDLE
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._interrupt = threading.Event()
        self._pending: _Approval | None = None
        self._turn_started = 0.0
        self.turn_started_at = 0.0     # wall clock of the running turn's start (the background tab's elapsed)
        self.open_tools: dict = {}     # tool calls in flight, id -> {name, description, since}: what the session is doing right now
        self.turn_in = 0               # tokens so far in the current turn (for the live status line)
        self.turn_out = 0
        self._turn_progress = False    # a backend reports cumulative progress itself (Claude Code)
        self.last_input_tokens = 0
        self._proc = None              # running subprocess (run_bash, or the claude CLI), if any
        self.on_proc = None            # callback(proc | None), e.g. so the daemon can note the pid
        self.kill_requested = False
        self.current_user_text = None  # text of the turn in flight (for resume after a crash)
        self.before_turn = None        # callback(turn_start_index) run before the model sees a turn (checkpoints)
        self.scope = None              # directory the built-in write tools must stay inside (the worktree)
        self.router = None             # callback(text, context_tokens) -> (model, tier) when model is "auto"
        self.quota_shift = None        # callback(model, text, context_tokens) -> cheaper model or None (weekly quota shift)
        self.on_handoff = None         # callback(summary, text, image_paths): start a fresh session instead of compacting in place
        self._last_send = ("", [])
        self.fallback_candidates = None  # callback(tier) -> [(provider, backend, model), ...]
        self.limit_candidates = None     # callback() -> the same, for a plan that reached its limit (other agents, opt-in)
        self.next_account = None       # callback(model, tried) -> (account or None, email) or None: another Claude account of the user's to move to at a plan limit
        self.active = None             # (provider, backend, model) while running on a fallback provider
        self.fallback_since = 0.0
        self.fallback_reason = None
        self.turn_model = None         # the concrete model of the current / last turn
        self._current = None           # (provider, backend, model) the running call is using
        self._watch(backend)

    @property
    def proc(self):
        return self._proc

    @proc.setter
    def proc(self, value) -> None:
        self._proc = value
        cb = self.on_proc
        if cb is not None:
            try:
                cb(value)
            except Exception:  # noqa: BLE001 - bookkeeping must never break a turn
                pass

    # ------------------------------------------------------------------
    # public API (called from any thread)
    # ------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self.status in (STATUS_WORKING, STATUS_WAITING)

    @property
    def auto_approve(self) -> bool:
        return self.trust == TRUST_AUTO

    @auto_approve.setter
    def auto_approve(self, value: bool) -> None:
        self.trust = TRUST_AUTO if value else TRUST_READ

    def active_label(self) -> str:
        if self.active:
            return f"{self.active[0].id}/{self.active[2]}"
        return f"{self.provider.id}/{self.turn_model or self.model}"

    def needs_approval(self, tool_name: str) -> bool:
        if self.trust == TRUST_AUTO:
            return False
        if self.trust == TRUST_WRITE:
            return tool_name == "run_bash"
        if self.trust == TRUST_NONE:
            return True
        if self.trust == TRUST_DRY:
            return False                    # nothing to approve: writes are refused outright
        return tool_name in DANGEROUS_TOOLS  # TRUST_READ

    def _rule_block(self, name: str, tool_input: dict) -> str | None:
        """The repo's KCODER.md rules (kcoder.rules): a refusal message or None."""
        try:
            rs = repo_rules.load(self.project_root, self.cwd)
            if not rs:
                return None
            if name in ("write_file", "edit_file"):
                path = str((tool_input or {}).get("path") or "")
                return repo_rules.check_write(rs, os.path.join(self.cwd, path) if not os.path.isabs(path) else path, self.scope or self.project_root or self.cwd)
            if name == "run_bash":
                return repo_rules.check_command(rs, str((tool_input or {}).get("command") or ""))
        except Exception as exc:  # noqa: BLE001 - a broken rules file must not stop work
            logging.getLogger("kcoderd").warning("rules check failed: %s", exc)
        return None

    def session_env(self) -> dict:
        """Environment that lets `kcoder job` (and hooks) find this session and the daemon."""
        from . import paths
        sid = getattr(self, "sid", None)
        own = dict(getattr(self, "extra_env", None) or {})      # the worktree's own ports and settings (wtenv.py)
        return {**own, "KCODER_SESSION": sid, "KCODER_DATA_DIR": paths.DATA_DIR, "KCODER_PORT": str(paths.DEFAULT_PORT)} if sid else own

    def system_prompt(self) -> str:
        from . import identity
        base = SYSTEM_PROMPT.format(cwd=self.cwd)
        base += "\n\n# Commits\n\n" + identity.prompt_note()
        skip = ("CLAUDE.md",) if self.provider.kind == "claude" else ("AGENTS.md",) if self.provider.kind == "cli" else ()
        extra = projects.load_instructions(self.project_root, self.cwd, skip=skip)
        if extra:
            base += "\n\n# Project instructions\n\n" + extra
        if self.trust == TRUST_DRY:
            base += "\n\n" + DRY_RUN_PROMPT
        note = getattr(self, "env_note", "")
        if note:
            base += "\n\n# This worktree\n\n" + note
        return base

    def truncate(self, index: int) -> None:
        """Drop history from message `index` on (for edit-and-resend)."""
        if self.busy:
            raise EngineBusy("can't edit history while a turn is running")
        del self.messages[index:]

    def send(self, text: str, image_paths: list | None = None) -> None:
        """Start a turn with a user message. Raises EngineBusy if one is running."""
        with self._lock:
            if self.busy:
                raise EngineBusy("a turn is already running")
            before = ""
            if getattr(self, "pre_send", None) is not None:      # notes other sessions left since the last message (peers.py)
                try:
                    before = self.pre_send() or ""
                except Exception:  # noqa: BLE001
                    before = ""
            content = build_user_content(before + text, image_paths or [], self.provider.kind)
            self.current_user_text = text
            self._last_send = (text, list(image_paths or []))
            self._interrupt.clear()
            self._set_status(STATUS_WORKING)
            self._thread = threading.Thread(
                target=self._run_turn, args=(content,), daemon=True, name="kcoder-turn"
            )
            self._thread.start()

    def _watch(self, backend) -> None:
        if hasattr(backend, "on_unprompted"):
            backend.on_unprompted = self.report

    def report(self) -> bool:
        """Claude Code is reporting on background work it started in an earlier turn (an agent or a job
        finished after the turn ended): run a turn that streams that report into the chat. Called from the
        backend's reader thread. When a turn is already running it picks the report up itself."""
        with self._lock:
            if self.busy:
                return False
            self._interrupt.clear()
            self._set_status(STATUS_WORKING)
            self._thread = threading.Thread(target=self._run_report, daemon=True, name="kcoder-report")
            self._thread.start()
        return True

    def _run_report(self) -> None:
        self._turn_started = time.monotonic()
        self.turn_started_at = time.time()
        self.turn_in = self.turn_out = 0
        self._turn_progress = False
        turn_start = len(self.messages)
        self.messages.append({"role": "user", "content": REPORT_NOTE})
        model = self.turn_model or self.model
        self._current = (self.provider, self.backend, model)
        self.emit("turn_start", model=model, tier=None, report=True)
        self.emit("info", text="background work finished · Claude is reporting back")
        result = "ok"
        try:
            self.backend.continue_turn(self.messages, model, self)
        except Interrupted:
            result = "interrupted"
            self.emit("info", text="interrupted")
        except PlanLimitReached as exc:
            result = "error"
            self.emit("error", text=str(exc), fix="plan-limit", resets_at=exc.resets_at, scope=exc.scope)
        except NotOnPlan as exc:
            result = "error"
            self.emit("error", text=f"{exc} Type /login in the chat (or click Reconnect Claude) and sign in again.", fix="claude-login")
        except Exception as exc:  # noqa: BLE001 - never let a turn thread die silently
            result = "error"
            logging.getLogger("kcoderd").exception("report turn failed: %s: %s", type(exc).__name__, exc)
            self.emit("error", text=f"{type(exc).__name__}: {exc}")
        finally:
            if len(self.messages) == turn_start + 1:      # nothing came of it: no empty exchange in the history
                del self.messages[turn_start:]
            self._current = None
            with self._lock:
                self._set_status(STATUS_ERROR if result == "error" else STATUS_IDLE)
            self.emit("turn_end", result=result, elapsed=round(time.monotonic() - self._turn_started, 2))

    def compact_now(self, done=None) -> None:
        """/compact between turns. It runs like a turn, on a thread with the session marked working,
        so the stop button reaches it (it used to run outside any turn, where nothing could stop it).
        `done` is called when it is over. Raises EngineBusy if a turn is running."""
        with self._lock:
            if self.busy:
                raise EngineBusy("a turn is already running")
            self._interrupt.clear()
            self._set_status(STATUS_WORKING)
            self._thread = threading.Thread(target=self._run_compact, args=(done,), daemon=True, name="kcoder-compact")
            self._thread.start()

    def _run_compact(self, done) -> None:
        self._turn_started = time.monotonic()
        self.turn_started_at = time.time()
        self.turn_in = self.turn_out = 0
        try:
            self.compact()
        except Interrupted:
            self.emit("notice", text="stopped: the context was not compacted")
        except Exception as exc:  # noqa: BLE001
            self.emit("notice", text=f"compaction failed: {exc}")
        finally:
            with self._lock:
                self._set_status(STATUS_IDLE)
            if done is not None:
                try:
                    done()
                except Exception:  # noqa: BLE001
                    pass

    def approve(self, request_id: str, approved: bool) -> bool:
        """Answer a pending approval. Returns False if no such request is pending."""
        pending = self._pending
        if pending is None or pending.id != request_id or pending.decided.is_set():
            return False
        pending.approved = approved
        pending.decided.set()
        return True

    def interrupt(self) -> bool:
        """Ask the running turn to stop. Takes effect at the next streamed
        token or approval check; a tool already executing runs to completion."""
        if not self.busy:
            return False
        self._interrupt.set()
        pending = self._pending
        if pending is not None:
            pending.decided.set()
        return True

    def clear(self) -> None:
        if self.busy:
            raise EngineBusy("can't clear while a turn is running")
        self.messages.clear()

    def switch_provider(self, provider, backend, model: str | None = None) -> None:
        """Swap backends. History is cleared because message formats differ."""
        if self.busy:
            raise EngineBusy("can't switch provider while a turn is running")
        close = getattr(self.backend, "close", None)
        if close and self.backend is not backend:
            close()                 # a Claude session's long-lived process goes with it
        self.provider = provider
        self.backend = backend
        self._watch(backend)
        self.model = model or provider.default_model
        self.messages.clear()

    def kill_tool(self) -> bool:
        """Kill the shell command a tool is currently running (if any)."""
        proc = self.proc
        if proc is None:
            return False
        self.kill_requested = True
        try:
            from . import compat
            compat.kill_tree(proc.pid, force=True)
        except (ProcessLookupError, PermissionError, AttributeError):
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        return True

    def pending_approval(self) -> str | None:
        pending = self._pending
        if pending is not None and not pending.decided.is_set():
            return pending.id
        return None

    # ------------------------------------------------------------------
    # turn thread
    # ------------------------------------------------------------------

    def _run_turn(self, content) -> None:
        self._turn_started = time.monotonic()
        self.turn_started_at = time.time()
        self.turn_in = self.turn_out = 0
        self._turn_progress = False
        try:
            if self._maybe_handoff():
                return
            self._maybe_compact()
        except Interrupted:
            with self._lock:
                self._set_status(STATUS_IDLE)
            self.emit("turn_end", result="interrupted", elapsed=0.0)
            return
        except Exception as exc:  # noqa: BLE001 - compaction failure shouldn't block the turn
            self.emit("notice", text=f"Context compaction failed ({type(exc).__name__}: {exc}); continuing without it.")
        turn_start = len(self.messages)
        self.messages.append({"role": "user", "content": content})
        if self.before_turn is not None:
            try:
                self.before_turn(turn_start)
            except Exception as exc:  # noqa: BLE001 - a failed checkpoint must not block the turn
                self.emit("notice", text=f"checkpoint skipped: {exc}")
        text = content if isinstance(content, str) else " ".join(b.get("text", "") for b in content if isinstance(b, dict))
        model, tier = self.model, None
        shifted_from = None
        if model == routing.AUTO:
            if self.router is not None:
                model, tier = self.router(text, self.last_input_tokens)
            else:
                model, tier = routing.pick(self.provider, text, self.last_input_tokens)
        elif self.quota_shift is not None:
            try:
                cheaper = self.quota_shift(model, text, self.last_input_tokens)
            except Exception:  # noqa: BLE001 - the shift is advisory
                cheaper = None
            if cheaper and cheaper != model:
                shifted_from, model, tier = model, cheaper, "small"
        self.turn_model = model
        self.emit("turn_start", model=model, tier=tier, **({"shifted_from": shifted_from} if shifted_from else {}))
        result = "ok"
        try:
            tried: list = []
            moved: list = []
            while True:
                try:
                    self._run_turn_with_fallback(turn_start, model, tier or routing.classify(text, self.last_input_tokens))
                    break
                except PlanLimitReached as exc:
                    if not self._next_account(exc, model, tried, turn_start) and not self._other_agent(exc, turn_start, moved):
                        raise
                except ProviderOutage as exc:      # an agent program at its own limit: the same opt-in applies
                    if getattr((self._current or (self.provider,))[0], "kind", None) != "cli" or not self._other_agent(exc, turn_start, moved):
                        raise
        except Interrupted:
            result = "interrupted"
            del self.messages[min(turn_start, len(self.messages)):]
            self.emit("info", text="interrupted")
        except (anthropic.AuthenticationError, openai.AuthenticationError):
            result = "error"
            del self.messages[turn_start:]
            self.emit(
                "error",
                text="Authentication failed. Run `kcoder --logout` then restart kcoder to reconnect.",
            )
        except getattr(anthropic, "WorkloadIdentityError", anthropic.AuthenticationError):
            # the `ant auth login` sign-in on this computer is missing, expired or cannot renew itself
            result = "error"
            del self.messages[turn_start:]
            self.emit("error", text="This session is set to the Anthropic API (paid per use with an API sign-in), not your Claude plan, and that "
                                    "sign-in on this computer has expired. Nothing ran and nothing was billed. To go back to your plan, type "
                                    "/model and pick Claude Code, then send again.")
        except (anthropic.NotFoundError, openai.NotFoundError):
            result = "error"
            del self.messages[turn_start:]
            self.emit("error", text=f"Model not found: {self.model}. Move the session to the provider's default model and send again.", pinned=self._pinned())
        except PlanLimitReached as exc:
            # plan only: stop here, never retry or fall back onto credits / an API key
            result = "error"
            del self.messages[min(turn_start, len(self.messages)):]
            self.emit("error", text=str(exc), fix="plan-limit", resets_at=exc.resets_at, scope=exc.scope,
                      pinned=self._pinned() if exc.scope != "all" else None)
        except NotOnPlan as exc:
            result = "error"
            del self.messages[min(turn_start, len(self.messages)):]
            self.emit("error", text=f"{exc} kcoder only runs Claude on your Claude plan, so nothing ran and nothing was billed. "
                                    "Type /login in the chat (or click Reconnect Claude), sign in with your Claude account, and send again.",
                      fix="claude-login")
        except ModelUnavailable as exc:
            result = "error"
            del self.messages[min(turn_start, len(self.messages)):]
            self.emit("error", text=str(exc), pinned=self._pinned())
        except (anthropic.RateLimitError, openai.RateLimitError, ProviderOutage) as exc:
            result = "error"
            del self.messages[min(turn_start, len(self.messages)):]
            msg = str(exc)
            if getattr(self.provider, "kind", None) == "cli":
                msg = f"{msg}. Nothing else took over, so the session is paused. Send again when the limit resets, or move the session to another agent with /model."
            elif "credit balance" in msg.lower() or "limit" in msg.lower():
                msg = (f"{msg}. Your Claude plan limit is used up; nothing was billed and the session is paused. "
                       "Try again after the limit resets (or turn extra usage on in claude.ai settings if you want to pay).")
            else:
                msg = f"Rate limited or provider unavailable ({msg}) - no other provider could take over. Wait a moment and try again."
            self.emit("error", text=msg)
        except (anthropic.APIConnectionError, openai.APIConnectionError):
            result = "error"
            del self.messages[turn_start:]
            self.emit("error", text="Couldn't reach the API - check your internet connection.")
        except (anthropic.APIError, openai.APIError) as exc:
            result = "error"
            del self.messages[turn_start:]
            self.emit("error", text=f"API error: {getattr(exc, 'message', exc)}")
        except AgentError as exc:      # another agent program said why it stopped: its words, not a stack trace
            result = "error"
            del self.messages[turn_start:]
            self.emit("error", text=str(exc))
        except Exception as exc:  # noqa: BLE001 - never let a turn thread die silently
            result = "error"
            del self.messages[turn_start:]
            logging.getLogger("kcoderd").exception("turn failed: %s: %s", type(exc).__name__, exc)
            self.emit("error", text=f"{type(exc).__name__}: {exc}")
        finally:
            self._pending = None
            self.current_user_text = None
            with self._lock:
                self._set_status(STATUS_ERROR if result == "error" else STATUS_IDLE)
            self.emit("turn_end", result=result, elapsed=round(time.monotonic() - self._turn_started, 2))

    def _next_account(self, exc, model: str, tried: list, turn_start: int) -> bool:
        """A plan limit stopped the turn. With the automatic account switch on (off unless the user
        turned it on) and another Claude account of theirs free, the session moves there and the same
        message runs again. Still plan only: never credits, never an API key."""
        if self.next_account is None or getattr(self.provider, "kind", None) != "claude" or self._interrupt.is_set():
            return False
        tried.append(getattr(self, "claude_account", None))
        try:
            nxt = self.next_account(model, list(tried))
        except Exception:  # noqa: BLE001 - no switch, the limit is reported as usual
            nxt = None
        if not nxt:
            return False
        account, email = nxt
        del self.messages[turn_start + 1:]          # the message itself stays; whatever the stopped turn added goes
        self.claude_account = account
        self.emit("account", account=account or "default", email=email, limit=exc.limit, scope=exc.scope, resets_at=exc.resets_at)
        return True

    def _other_agent(self, exc, turn_start: int, moved: list) -> bool:
        """The plan reached its limit and no other account took over. When the owner turned it on, the session goes on
        with another agent program they are signed in to (Codex, Antigravity, OpenCode): same folder, the chat so far
        as text. Never a pay-per-token key."""
        if self.limit_candidates is None or self._interrupt.is_set():
            return False
        failed = (self._current or (self.provider,))[0]
        moved.append(failed.id)          # each agent gets one try per message
        try:
            cands = [c for c in (self.limit_candidates() or []) if c[0].id not in moved]
        except Exception:  # noqa: BLE001
            cands = []
        if not cands:
            return False
        prov, backend, mdl = cands[0]
        moved.append(prov.id)
        del self.messages[turn_start + 1:]
        self.emit("notice", text=f"{failed.label} reached its limit: this session goes on with {prov.label} for now, in the same folder. It gets the chat so far as text.")
        self.fallback_reason = f"{failed.id}: plan limit"
        self.active = (prov, backend, mdl)
        self.fallback_since = time.time()
        self.emit("fallback", provider=prov.id, model=mdl, reason=self.fallback_reason, since=self.fallback_since, resets_at=getattr(exc, "resets_at", None))
        return True

    def _run_turn_with_fallback(self, turn_start: int, model: str, tier: str) -> None:
        """Run the turn on the primary provider; on a rate limit or outage
        (after retries) move to the next configured provider, and say so."""
        primary = (self.provider, self.backend, model)
        candidates = [primary]
        if self.active is not None and time.time() - self.fallback_since < FALLBACK_STICKY_SECONDS:
            candidates = [self.active, primary]       # stay on the fallback for a while, primary as backup
        extra = self.fallback_candidates(tier) if self.fallback_candidates is not None else []
        seen = {c[0].id for c in candidates}
        for c in extra:
            if c[0].id not in seen:
                candidates.append(c)
                seen.add(c[0].id)
        for i, (prov, backend, mdl) in enumerate(candidates):
            self._current = (prov, backend, mdl)
            try:
                self._run_with_retries(turn_start, prov, backend, mdl)
            except _fallback_errors() as exc:
                reason = _retryable(exc) or str(exc)
                if i == len(candidates) - 1:
                    raise
                nxt = candidates[i + 1]
                self.emit("notice", text=f"{prov.id}/{mdl}: {reason} - falling back to {nxt[0].id}/{nxt[2]}")
                self.fallback_reason = f"{prov.id}: {reason}"[:160]
                self._prepare_history_for(prov, nxt[0], turn_start)
                continue
            if prov.id != self.provider.id:
                if self.active is None or self.active[0].id != prov.id:
                    self.active = (prov, backend, mdl)
                    self.fallback_since = time.time()
                    self.emit("fallback", provider=prov.id, model=mdl, reason=self.fallback_reason, since=self.fallback_since)
                else:
                    self.active = (prov, backend, mdl)
            elif self.active is not None:
                self.active = None
                self.fallback_since = 0.0
                self.emit("fallback", restored=True, provider=prov.id, model=mdl)
            self.turn_model = mdl
            return

    def _prepare_history_for(self, from_prov, to_prov, turn_start: int) -> None:
        """Message formats differ between provider kinds. Anthropic-style
        histories (Claude Code, Anthropic API) are interchangeable; anything
        else gets a flattened text transcript, which is lossy but lets the
        turn continue."""
        from . import chatlog
        compatible = {("claude", "anthropic"), ("anthropic", "claude"), ("anthropic", "anthropic"), ("openai", "openai"), ("claude", "claude"),
                      ("claude", "cli"), ("anthropic", "cli"), ("cli", "cli"), ("cli", "claude"), ("cli", "anthropic")}      # an agent program takes the chat as text itself
        if (from_prov.kind, to_prov.kind) in compatible:
            return
        current = self.messages[turn_start]
        lines = []
        for m in self.messages[:turn_start]:
            if m.get("role") == "user" and chatlog.is_user_turn(m):
                lines.append("User: " + chatlog.user_text(m))
            elif m.get("role") == "assistant":
                t = chatlog.assistant_text(m)
                if t:
                    lines.append("Assistant: " + t)
        text = chatlog.user_text(current) if chatlog.is_user_turn(current) else str(current.get("content"))
        if lines:
            text = "[Earlier conversation, carried over from another provider]\n" + "\n\n".join(lines)[-30_000:] + "\n\n[Current request]\n" + text
        self.messages[:] = [{"role": "user", "content": text}]
        # nothing before the current turn exists any more; keep indices valid for the caller
        self._flattened = turn_start

    def _run_with_retries(self, turn_start: int, provider=None, backend=None, model: str | None = None) -> None:
        """Call the backend, retrying with backoff on rate limits and
        overloads. The history is only ever appended by the backend after a
        complete model call, so a retry never replays a tool call."""
        provider = provider or self.provider
        backend = backend or self.backend
        model = model or self.model
        if provider.id in _SIMULATED_OUTAGE:
            raise ProviderOutage(f"simulated outage of {provider.id} (KCODER_SIMULATE_OUTAGE)")
        attempt = 0
        while True:
            try:
                backend.run_turn(self.messages, model, self.system_prompt(), self)
                return
            except (anthropic.APIError, openai.APIError) as exc:
                reason = _retryable(exc)
                if reason is None or attempt >= MAX_RETRIES:
                    raise
                attempt += 1
                delay = min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2 ** (attempt - 1))) + random.uniform(0, 1)
                retry_after = getattr(getattr(exc, "response", None), "headers", {}) or {}
                try:
                    delay = max(delay, float(retry_after.get("retry-after", 0)))
                except (TypeError, ValueError):
                    pass
                self.emit("retry", attempt=attempt, max=MAX_RETRIES, delay=round(delay, 1), reason=reason)
                end = time.monotonic() + delay
                while time.monotonic() < end:
                    self._check_interrupt()
                    time.sleep(0.25)

    def _due_for_compaction(self) -> bool:
        if not (bool(self.compact_at) and self.last_input_tokens >= self.compact_at and len(self.messages) >= 4):
            return False
        busy = getattr(self, "background_busy", None)
        try:
            waiting = bool(busy and busy())
        except Exception:  # noqa: BLE001
            waiting = False
        if waiting:
            # agents, commands or a workflow Claude Code left running belong to this session's process:
            # a handoff archives the session and would end them, so it waits until they are done
            if not getattr(self, "_handoff_waits", False):
                self._handoff_waits = True
                self.emit("notice", text=f"Context is at {self.last_input_tokens:,} tokens. The handoff to a fresh session waits until "
                                         "the background work here has finished, so that work is not cut off.")
            return False
        self._handoff_waits = False
        return True

    def _maybe_compact(self) -> None:
        if self._due_for_compaction():
            self.compact()

    def _maybe_handoff(self) -> bool:
        """At the compaction point, with a handoff callback set: write the
        handoff summary and hand the pending message to a fresh session
        (the daemon creates it). Returns True when this turn is over."""
        if self.on_handoff is None or not self._due_for_compaction():
            return False
        self.emit("handoff_start", tokens=self.last_input_tokens)
        try:
            summary, hooks = self.summarize()
        except Interrupted:
            raise
        except Exception as exc:  # noqa: BLE001 - fall back to compacting in place
            self.emit("notice", text=f"Handoff summary failed ({type(exc).__name__}: {exc}); compacting in place instead.")
            return False
        self.emit("usage", input=hooks.usage_in, output=hooks.usage_out, cache_read=0, cache_write=0,
                  model=self.model, elapsed=round(time.monotonic() - self._turn_started, 2))
        text, images = self._last_send
        with self._lock:
            self._set_status(STATUS_IDLE)
        self.emit("turn_end", result="handoff", elapsed=round(time.monotonic() - self._turn_started, 2))
        try:
            self.on_handoff(summary, text, images)
        except Exception as exc:  # noqa: BLE001
            self.emit("error", text=f"handoff failed: {exc}")
        return True

    def summarize(self):
        """One model call that writes the handoff summary of the history so far (no tools)."""
        hooks = _CaptureHooks(self._check_interrupt)
        hooks.claude_account = getattr(self, "claude_account", None)     # the summary runs on the session's own Claude account
        # The same folder, trust, session id and environment as the session's turns. Claude Code keys its
        # process on these: with anything else the summary restarted the session's Claude process in the
        # daemon's folder, which ended whatever that process had running in the background and left a
        # "stopped" report in the queue whose (empty) result was then read as the summary.
        hooks.cwd = self.cwd
        hooks.trust = self.trust
        hooks.sid = getattr(self, "sid", None)
        hooks.extra_dirs = getattr(self, "extra_dirs", None)
        hooks.session_env = self.session_env
        temp = list(self.messages) + [{"role": "user", "content": COMPACT_PROMPT}]
        model = self.turn_model or (routing.model_for(self.provider, "large") if self.model == routing.AUTO else self.model)
        self.backend.run_turn(temp, model, self.system_prompt(), hooks)
        self._check_interrupt()      # stopped as the summary finished: nothing is handed off or compacted
        if not hooks.text.strip() and getattr(self.backend, "process_alive", False) and hasattr(self.backend, "continue_turn"):
            # Claude Code closed a turn of its own first (a report on background work that ended as the
            # question went in): the answer to the question is the next result, so read that one
            deadline = time.monotonic() + SUMMARY_WAIT_SECONDS
            check = self._check_interrupt

            def bounded():
                check()
                if time.monotonic() > deadline:
                    raise RuntimeError("no summary came back")
            hooks._check_interrupt = bounded
            self.backend.continue_turn(temp, model, hooks)
            self._check_interrupt()
        summary = hooks.text.strip()
        if not summary:
            raise RuntimeError("empty summary")
        return summary, hooks

    def compact(self) -> None:
        """Summarise the history into a single handoff message."""
        self.emit("compaction_start", tokens=self.last_input_tokens)
        summary, hooks = self.summarize()
        before = len(self.messages)
        user_msg = {
            "role": "user",
            "content": "[Context was compacted. Summary of the conversation so far:]\n\n" + summary,
        }
        ack = "Understood - continuing from that summary."
        if self.provider.kind == "anthropic":
            assistant_msg = {"role": "assistant", "content": [{"type": "text", "text": ack}]}
        else:
            assistant_msg = {"role": "assistant", "content": ack}
        self.messages[:] = [user_msg, assistant_msg]
        self.last_input_tokens = hooks.usage_out
        self.emit("compaction", summary=summary, messages_before=before,
                  tokens_before=hooks.usage_in, input=hooks.usage_in, output=hooks.usage_out)
        self.emit("usage", input=hooks.usage_in, output=hooks.usage_out, cache_read=0, cache_write=0,
                  model=self.model, elapsed=round(time.monotonic() - self._turn_started, 2))

    # ------------------------------------------------------------------
    # hooks used by the backends (run on the turn thread)
    # ------------------------------------------------------------------

    def on_stream(self, text_iterator) -> None:
        self._check_interrupt()
        self.emit("assistant_start")
        started = time.monotonic()
        text = ""
        for piece in text_iterator:
            self._check_interrupt()
            if not piece:
                continue
            text += piece
            self.emit("text", delta=piece)
        self.emit("assistant_end", text=text, elapsed=round(time.monotonic() - started, 2))

    def on_external_tool_call(self, call_id: str, name: str, tool_input: dict, description: str) -> None:
        """A tool the provider ran itself (Claude Code): mirror it as events."""
        self.emit("tool_call", id=call_id, name=name, input=tool_input, description=description, external=True)

    def on_external_tool_result(self, call_id: str, name: str, content: str, is_error: bool) -> None:
        self.emit("tool_result", id=call_id, name=name, content=content[:TOOL_RESULT_PREVIEW],
                  truncated=len(content) > TOOL_RESULT_PREVIEW, is_error=is_error, external=True)

    def model_used(self, name: str) -> None:
        """The backend learned which model the turn runs on (a Claude Code session on
        the plan default): the pane, the usage log and the stats show that name."""
        if not name or name == self.turn_model:
            return
        self.turn_model = name
        if self._current is not None:
            self._current = (self._current[0], self._current[1], name)
        self.emit("turn_model", model=name)

    def usage(self, input_tokens: int, output_tokens: int, cache_read: int = 0,
              cache_write: int = 0, cost: float | None = None, context: int | None = None) -> None:
        """`input_tokens` is the full prompt size (cached portions included);
        cache_read/cache_write break out the parts billed at cache rates.
        `context` is the prompt size of the last model call when `input_tokens`
        covers several calls (Claude Code reports the turn's total); it is what
        the compaction / handoff threshold and the context meter go by."""
        self.last_input_tokens = int(context if context is not None else (input_tokens or 0))
        fields = dict(
            input=int(input_tokens or 0),
            output=int(output_tokens or 0),
            cache_read=int(cache_read or 0),
            cache_write=int(cache_write or 0),
            context=self.last_input_tokens,
            model=self._current[2] if self._current else (self.turn_model or self.model),
            provider=self._current[0].id if self._current else self.provider.id,
            elapsed=round(time.monotonic() - self._turn_started, 2),
        )
        if cost is not None:
            fields["cost"] = round(float(cost), 6)
        if not self._turn_progress:
            self.turn_in += fields["input"]
            self.turn_out += fields["output"]
            self.emit("progress", input=self.turn_in, output=self.turn_out)
        self.emit("usage", **fields)

    def progress(self, input_tokens: int, output_tokens: int) -> None:
        """Cumulative token counts for the current turn, from a backend that
        sees them before the final usage (Claude Code's per-message usage).
        Not persisted; it only feeds the live status line."""
        self._turn_progress = True
        self.turn_in, self.turn_out = int(input_tokens or 0), int(output_tokens or 0)
        self.emit("progress", input=self.turn_in, output=self.turn_out)

    def handle_tool_call(self, name: str, tool_input: dict, call_id: str | None = None):
        """Returns (result_content, is_error)."""
        self._check_interrupt()
        call_id = call_id or uuid.uuid4().hex[:12]
        description = describe_tool_call(name, tool_input)
        self.emit("tool_call", id=call_id, name=name, input=tool_input, description=description)

        blocked = self._rule_block(name, tool_input)
        if blocked:
            self.emit("tool_result", id=call_id, name=name, content=blocked, truncated=False, is_error=True, elapsed=0.0, rule=True)
            return blocked, True

        if self.trust == TRUST_DRY and not dry_run_allowed(name, tool_input):
            self.emit("tool_result", id=call_id, name=name, content=DRY_RUN_NOTE, truncated=False, is_error=True, elapsed=0.0, dry_run=True)
            return DRY_RUN_NOTE, True

        if self.needs_approval(name):
            if not self._request_approval(call_id, name, description, tool_input):
                return "The user declined to allow this tool call.", True

        started = time.monotonic()
        last_emit = [0.0]
        buf = [""]

        def on_output(chunk: str) -> None:
            buf[0] += chunk
            now = time.monotonic()
            if now - last_emit[0] > 0.15 or len(buf[0]) > 2000:
                self.emit("tool_output", id=call_id, delta=buf[0][-8000:])
                buf[0] = ""
                last_emit[0] = now

        try:
            content = execute_tool(name, tool_input, self.cwd, on_output=on_output, proc_slot=self, scope=self.scope, env_extra=self.session_env())
            is_error = False
        except Exception as exc:  # noqa: BLE001 - tool errors go back to the model
            content = f"Error: {exc}"
            is_error = True
        self.emit(
            "tool_result",
            id=call_id,
            name=name,
            content=content[:TOOL_RESULT_PREVIEW],
            truncated=len(content) > TOOL_RESULT_PREVIEW,
            is_error=is_error,
            elapsed=round(time.monotonic() - started, 2),
        )
        return content, is_error

    def plan_usage(self, limit: str, utilization: float, resets_at: float | None, status: str | None, prev_global: float | None = None) -> None:
        """Claude Code's per-request plan utilization (0..1). The increase since the
        last report (this session's, or kcoder's last known value for a first
        report) is this session's share; approximate when sessions run in parallel."""
        seen = getattr(self, "_plan_seen", None)
        if seen is None:
            seen = self._plan_seen = {}
        prev = seen.get(limit, prev_global)
        seen[limit] = utilization
        delta = max(0.0, utilization - prev) if prev is not None and utilization >= prev else 0.0
        self.emit("plan", limit=limit, utilization=round(utilization, 4), resets_at=resets_at, status=status or "", delta=round(delta, 4))

    def notice(self, message: str) -> None:
        self.emit("notice", text=message)

    def info(self, message: str) -> None:
        self.emit("info", text=message)

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    def _request_approval(self, call_id: str, name: str, description: str, tool_input: dict) -> bool:
        approval = _Approval(call_id)
        self._pending = approval
        with self._lock:
            self._set_status(STATUS_WAITING)
        self.emit("approval_request", id=call_id, name=name, description=description, input=tool_input)
        try:
            while not approval.decided.wait(0.25):
                self._check_interrupt()
            self._check_interrupt()
        finally:
            self._pending = None
            with self._lock:
                self._set_status(STATUS_WORKING)
        self.emit("approval_result", id=call_id, approved=approval.approved)
        return approval.approved

    def _check_interrupt(self) -> None:
        if self._interrupt.is_set():
            raise Interrupted()

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self.emit("status", status=status)

    def _pinned(self) -> str | None:
        """The model this session is pinned to, or None when the provider's default decides (the plan default for Claude)."""
        m = self.model
        return m if m and m not in (routing.PLAN_DEFAULT, routing.AUTO) and m != self.provider.default_model else None

    def emit(self, t: str, **fields) -> None:
        event = {"t": t, "ts": round(time.time(), 3)}
        event.update(fields)
        self._track_doing(event)
        self._emit(event)

    def _track_doing(self, event: dict) -> None:
        """Keep `open_tools` current: the tool calls that have started and not
        returned (a Claude Code subagent is a `Task` call that stays open for as
        long as the agent works). The background tab lists them per session."""
        t = event["t"]
        if t == "tool_call":
            self.open_tools[event.get("id")] = {"id": event.get("id"), "name": event.get("name"), "description": (event.get("description") or "")[:200], "since": event["ts"]}
            if len(self.open_tools) > 20:
                self.open_tools.pop(next(iter(self.open_tools)), None)
        elif t == "tool_result":
            self.open_tools.pop(event.get("id"), None)
        elif t in ("turn_start", "turn_end", "history_reset"):
            self.open_tools.clear()
