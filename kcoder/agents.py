"""Other coding agents, driven the way kcoder drives Claude Code: as a program on the user's own sign-in.

Three of them, each through its documented non-interactive mode:

    codex        `codex exec --json`                         OpenAI Codex CLI, the user's ChatGPT plan
    antigravity  `agy -p ... --output-format stream-json`    Google Antigravity CLI (it replaced Gemini CLI in June 2026)
    opencode     `opencode run --format json`                OpenCode, whatever providers the user connected in it

kcoder never holds a key for any of them. Each agent keeps its own sign-in,
its own sandbox and its own conversation; kcoder starts it in the session's
folder, maps the session's trust to the agent's own permission mode, reads its
event stream into the chat, and keeps its conversation id so the next message
resumes it.

What kcoder cannot do for them: its repository rules that block an edit as it
happens (KCODER.md `protect`) run inside kcoder's own tools and Claude Code's
hook. The rules that run in git hooks (never commit, run before commit, review
before push) hold for every agent, because they are in the worktree.

One class per agent says how to build the command line and how to read one
line of its output. Everything else (the process, stopping it, errors, usage)
is shared in CliAgentBackend.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

log = logging.getLogger("kcoderd")

STATUS_SECONDS = 60          # how long "installed and signed in" is believed
LONG_PROMPT = 24_000 if os.name == "nt" else 120_000     # beyond this a prompt goes in a file, not on the command line
_LIMIT = re.compile(r"usage limit|rate limit|rate_limit|quota|too many requests|\b429\b|limit reached|out of credits|resource[_ ]exhausted|insufficient[_ ]quota", re.I)
_AUTH = re.compile(r"not logged in|not signed in|authentication required|unauthorized|\b401\b|login required|please (log|sign) in|no credentials|invalid api key", re.I)
_PAID_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_BEDROCK_BASE_URL", "ANTHROPIC_VERTEX_PROJECT_ID", "AWS_BEARER_TOKEN_BEDROCK")
_status_cache: dict = {}


class AgentError(Exception):
    pass


class Agent:
    """One agent program: where it is, whether it is signed in, how to call it, how to read it."""
    id = ""
    label = ""
    bins: tuple = ()
    install = ""             # the command that installs it, shown when it is missing
    login = ""               # the command that signs in, shown when it is not signed in
    site = ""
    fallbacks: tuple = ()    # usual install spots, for a daemon whose PATH is short

    def path(self) -> str | None:
        override = os.environ.get(f"KCODER_{self.id.upper()}_BIN")
        if override:
            return override if os.path.isfile(override) else shutil.which(override)
        from . import app as appmod
        try:
            search = appmod.full_path()
        except Exception:  # noqa: BLE001
            search = os.environ.get("PATH", "")
        for name in self.bins:
            found = shutil.which(name, path=search)
            if found:
                return found
        for cand in self.fallbacks:
            cand = os.path.expanduser(cand)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        return None

    def signed_in(self, path: str) -> bool | None:
        """True / False, or None when the program has no way to say."""
        return None

    def argv(self, path: str, prompt: str, *, model: str | None, trust: str, cwd: str, session: str | None, extra_dirs: list) -> tuple:
        """(command line, text for stdin or None)."""
        raise NotImplementedError

    def read(self, d: dict, st: dict) -> list:
        """One line of output as actions: ("session", id) ("model", name) ("text", str) ("tool", id, name, input, description)
        ("result", id, name, text, is_error) ("usage", in, out, cache_read) ("error", message) ("failed", message)."""
        raise NotImplementedError

    # -- shared helpers ---------------------------------------------------------------

    def _run(self, args: list, timeout: int = 12) -> subprocess.CompletedProcess | None:
        from . import compat
        try:
            return subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=child_env(), **_quiet(compat))
        except (OSError, subprocess.SubprocessError):
            return None


def _quiet(compat) -> dict:
    return {"creationflags": getattr(compat, "_CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}


def child_env(extra: dict | None = None) -> dict:
    """The environment an agent runs in: the user's, with commits signed as their GitHub account, the usual tool
    folders on PATH, and never an Anthropic key (an agent that found one would bill it per token)."""
    from . import app as appmod
    from . import identity
    env = identity.git_env()
    for k in _PAID_ENV:
        env.pop(k, None)
    for k in list(env):
        if k.startswith("CLAUDE_CODE") or k in ("CLAUDECODE", "CLAUDE_PID"):
            env.pop(k, None)
    try:
        env["PATH"] = appmod.full_path()
    except Exception:  # noqa: BLE001
        pass
    env.update({k: str(v) for k, v in (extra or {}).items() if v})
    return env


def _git_common_dir(cwd: str) -> str | None:
    """A git worktree keeps its index and objects outside its own folder: an agent whose sandbox only lets it write
    inside the folder could not commit. This is the folder to add."""
    marker = os.path.join(cwd, ".git")
    if not os.path.isfile(marker):
        return None
    try:
        with open(marker, encoding="utf-8") as f:
            line = f.read().strip()
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    gitdir = os.path.normpath(os.path.join(cwd, line[7:].strip()))
    parent = os.path.dirname(gitdir)
    return os.path.dirname(parent) if os.path.basename(parent) == "worktrees" else gitdir


def _short(text, n: int = 160) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


class Codex(Agent):
    id = "codex"
    label = "Codex (your ChatGPT plan)"
    bins = ("codex",)
    install = "npm install -g @openai/codex"
    login = "codex login"
    site = "https://developers.openai.com/codex"
    fallbacks = ("~/.local/bin/codex", "/opt/homebrew/bin/codex", "/usr/local/bin/codex", "~/.npm-global/bin/codex")

    def signed_in(self, path):
        r = self._run([path, "login", "status"])
        return None if r is None else r.returncode == 0

    def argv(self, path, prompt, *, model, trust, cwd, session, extra_dirs):
        # read: nothing is written. write: the folder (and the worktree's git folder, so it can commit), no network.
        # auto: the owner said yes to everything, so no sandbox, like every other agent at that level.
        sandbox = {"auto": "danger-full-access", "write": "workspace-write"}.get(trust, "read-only")
        args = [path, "exec", "--json", "--skip-git-repo-check", "--color", "never", "-C", cwd, "--sandbox", sandbox]
        if model:
            args += ["-m", model]
        dirs = list(extra_dirs)
        common = _git_common_dir(cwd)
        if common and sandbox == "workspace-write":
            dirs.append(common)
        for d in dirs:
            if os.path.isdir(d):
                args += ["--add-dir", d]
        if session:
            args += ["resume", session]
        return args + ["-"], prompt          # "-": the prompt is read from stdin, so its length and its dashes do not matter

    def read(self, d, st):
        t = d.get("type") or ""
        if t == "thread.started":
            return [("session", d.get("thread_id"))]
        if t == "turn.completed":
            u = d.get("usage") or {}
            return [("usage", int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0) + int(u.get("reasoning_output_tokens") or 0), int(u.get("cached_input_tokens") or 0))]
        if t == "turn.failed":
            return [("failed", str((d.get("error") or {}).get("message") or "the turn failed"))]
        if t == "error":
            return [("error", str(d.get("message") or ""))]
        if not t.startswith("item."):
            return []
        it = d.get("item") or {}
        kind, iid = it.get("type") or "", str(it.get("id") or "")
        done = t == "item.completed"
        if kind == "agent_message":
            return [("text", it.get("text") or "")] if done else []
        if kind == "command_execution":
            cmd = str(it.get("command") or "")
            out = []
            if iid not in st["open"]:
                st["open"].add(iid)
                out.append(("tool", iid, "Bash", {"command": cmd}, _short(cmd)))
            if done:
                code = it.get("exit_code")
                out.append(("result", iid, "Bash", str(it.get("aggregated_output") or ""), it.get("status") == "failed" or code not in (0, None)))
            return out
        if kind == "file_change" and done:
            out = []
            for i, ch in enumerate(it.get("changes") or []):
                path = str((ch or {}).get("path") or "")
                cid = f"{iid}-{i}"
                out.append(("tool", cid, "Edit", {"file_path": path, "kind": (ch or {}).get("kind")}, f"{(ch or {}).get('kind') or 'edit'} {path}"))
                out.append(("result", cid, "Edit", "done", it.get("status") == "failed"))
            return out
        if kind == "mcp_tool_call":
            name = ".".join(x for x in (str(it.get("server") or ""), str(it.get("tool") or "")) if x) or "mcp"
            out = []
            if iid not in st["open"]:
                st["open"].add(iid)
                out.append(("tool", iid, name, it.get("arguments") if isinstance(it.get("arguments"), dict) else {}, name))
            if done:
                err = it.get("error")
                out.append(("result", iid, name, _short(json.dumps(it.get("result")) if it.get("result") is not None else (err or {}).get("message") if isinstance(err, dict) else "done", 4000), bool(err) or it.get("status") == "failed"))
            return out
        if kind == "web_search" and done:
            q = str(it.get("query") or "")
            return [("tool", iid, "WebSearch", {"query": q}, _short(q)), ("result", iid, "WebSearch", "done", False)]
        if kind == "error" and done:
            return [("error", str(it.get("message") or ""))]
        return []      # reasoning, plan updates: the agent's own notes, not shown


class Antigravity(Agent):
    id = "antigravity"
    label = "Antigravity (your Google plan)"
    bins = ("agy",)
    install = "curl -fsSL https://antigravity.google/cli/install.sh | bash"
    login = "agy login"
    site = "https://antigravity.google/docs/cli"
    fallbacks = ("~/.local/bin/agy",)

    def signed_in(self, path):
        r = self._run([path, "login", "--status"])
        return None if r is None else r.returncode == 0

    def argv(self, path, prompt, *, model, trust, cwd, session, extra_dirs):
        args = [path, "-p", prompt, "--output-format", "stream-json"]
        if trust == "auto":
            args += ["--dangerously-skip-permissions"]
        elif trust == "write":
            args += ["--mode", "accept-edits"]
        else:
            args += ["--mode", "plan"]       # reads and plans; what it is not allowed to do is refused, and the run goes on
        if model:
            args += ["--model", model]
        if session:
            args += ["--conversation", session]
        return args, None

    def read(self, d, st):
        ev = d.get("event") or ""
        if ev == "init":
            init = d.get("init") or {}
            return [("model", init["model"])] if init.get("model") else []
        if ev == "step_update":
            s = d.get("step_update") or {}
            out = [("session", s["conversation_id"])] if s.get("conversation_id") else []
            idx, kind, done = s.get("step_index"), s.get("step_type") or "", s.get("state") == "DONE"
            if kind == "agent_response":
                if s.get("text_delta"):
                    st["said"] = True
                    out.append(("delta", str(s["text_delta"])))
                if done:
                    out.append(("flush",))
            elif kind == "tool":
                info = s.get("tool_info") or {}
                name, cid = str(info.get("name") or s.get("tool_name") or "tool"), f"step-{idx}"
                if cid not in st["open"]:
                    st["open"].add(cid)
                    params = info.get("parameters") if isinstance(info.get("parameters"), dict) else {}
                    out.append(("tool", cid, name, params, _short(params.get("command") or params.get("path") or params.get("file_path") or name)))
                if done:
                    err = info.get("error") if isinstance(info.get("error"), dict) else None
                    out.append(("result", cid, name, str((err or {}).get("message") or info.get("output") or "done"), bool(err)))
            return out
        if ev == "result":
            r = d.get("result") or {}
            out = [("session", r["conversation_id"])] if r.get("conversation_id") else []
            u = r.get("usage") or {}
            if u:
                out.append(("usage", int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0) + int(u.get("thinking_tokens") or 0), int(u.get("cache_read_tokens") or 0)))
            if r.get("response") and not st.get("said"):
                out.append(("text", str(r["response"])))
            if str(r.get("status") or "SUCCESS").upper() not in ("SUCCESS", "DONE"):
                err = r.get("error")
                out.append(("failed", str((err.get("message") if isinstance(err, dict) else err) or f"the run ended as {r.get('status')}")))
            return out
        return []


class OpenCode(Agent):
    id = "opencode"
    label = "OpenCode (the providers you connected in it)"
    bins = ("opencode",)
    install = "npm install -g @opencode/cli"
    login = "opencode, then /connect"
    site = "https://opencode.ai/docs"
    fallbacks = ("~/.opencode/bin/opencode", "~/.local/bin/opencode", "/opt/homebrew/bin/opencode")

    def argv(self, path, prompt, *, model, trust, cwd, session, extra_dirs):
        args = [path, "run", "--format", "json", "--agent", "build" if trust in ("write", "auto") else "plan"]
        if trust == "auto":
            args += ["--auto"]               # approve what is not explicitly denied; without it a question is not answered
        if model:
            args += ["--model", model]
        if session:
            args += ["--session", session]
        if prompt.lstrip().startswith("-"):   # the message is a plain argument: it must not read as a flag
            prompt = "Request: " + prompt.lstrip()
        return args + [prompt], None

    def read(self, d, st):
        out = [("session", d["sessionID"])] if d.get("sessionID") else []
        t, part = d.get("type") or "", d.get("part") if isinstance(d.get("part"), dict) else {}
        if t == "text":
            if part.get("text"):
                out.append(("text", str(part["text"])))
        elif t == "tool_use":
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            name, cid = str(part.get("tool") or "tool"), str(part.get("id") or part.get("partID") or len(st["open"]))
            inp = state.get("input") if isinstance(state.get("input"), dict) else {}
            shown = {"bash": "Bash", "shell": "Bash", "edit": "Edit", "write": "Write", "patch": "Edit"}.get(name.lower(), name)
            if shown in ("Edit", "Write") and "file_path" not in inp:
                inp = dict(inp, file_path=inp.get("filePath") or inp.get("path") or "")
            st["open"].add(cid)
            out.append(("tool", cid, shown, inp, _short(inp.get("command") or inp.get("file_path") or state.get("title") or name)))
            bad = state.get("status") == "error"
            text = state.get("error") if bad else state.get("output")
            out.append(("result", cid, shown, text if isinstance(text, str) else json.dumps(text) if text is not None else "done", bad))
        elif t == "step_finish":
            tok = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
            cache = tok.get("cache") if isinstance(tok.get("cache"), dict) else {}
            if tok:
                read = int(cache.get("read") or 0)
                out.append(("usage", int(tok.get("input") or 0) + read, int(tok.get("output") or 0) + int(tok.get("reasoning") or 0), read))
        elif t == "error":
            err = d.get("error") if isinstance(d.get("error"), dict) else {}
            data = err.get("data") if isinstance(err.get("data"), dict) else {}
            out.append(("failed", str(err.get("message") or data.get("message") or err.get("type") or "the run failed")))
        return out


AGENTS = {a.id: a for a in (Codex(), Antigravity(), OpenCode())}


def status(agent_id: str, refresh: bool = False) -> dict:
    """{"installed", "path", "signed_in": True | False | None, "problem", "install", "login", "site"}; cached for a minute."""
    agent = AGENTS[agent_id]
    hit = _status_cache.get(agent_id)
    if hit and not refresh and time.time() - hit[0] < STATUS_SECONDS:
        return hit[1]
    path = agent.path()
    signed = agent.signed_in(path) if path else None
    problem = None
    if not path:
        problem = f"not installed: {agent.install}"
    elif signed is False:
        problem = f"not signed in: run `{agent.login}` in a terminal"
    out = {"installed": bool(path), "path": path, "signed_in": signed, "problem": problem, "install": agent.install, "login": agent.login, "site": agent.site}
    _status_cache[agent_id] = (time.time(), out)
    return out


def available(agent_id: str) -> bool:
    return AGENTS[agent_id].path() is not None


def ready(agent_id: str) -> bool:
    """Installed and not known to be signed out: a session can start on it."""
    st = status(agent_id)
    return st["installed"] and st["signed_in"] is not False


class CliAgentBackend:
    """A session's turns on one of the agents above. One process per turn; the agent's own conversation id carries
    the session from one turn to the next."""

    def __init__(self, provider):
        self.provider = provider
        self.agent = AGENTS[provider.id]
        self.session_id: str | None = None      # the agent's conversation: kept in the session's meta, like Claude Code's
        self._proc = None

    def validate(self) -> None:
        st = status(self.agent.id, refresh=True)
        if st["problem"]:
            raise AgentError(f"{self.agent.label}: {st['problem']}")

    def process_alive(self) -> bool:
        p = self._proc
        return p is not None and p.poll() is None

    def close(self) -> None:
        p, self._proc = self._proc, None
        if p is not None and p.poll() is None:
            from .providers import _kill
            _kill(p)

    def run_turn(self, messages: list, model: str, system: str, hooks) -> None:
        from . import compat, routing
        from .providers import ProviderOutage, _carried_history, _kill, _prompt_text
        agent = self.agent
        path = agent.path()
        if not path:
            raise AgentError(f"{agent.label} is not installed. Install it ({agent.install}), sign in ({agent.login}), then send again.")
        prompt = _prompt_text(messages[-1])
        if not self.session_id:
            # a new conversation for the agent: it gets kcoder's standing instructions once, and the chat so far as text
            # when the chat is older than this agent (a session that moved here from another one)
            earlier = _carried_history(messages[:-1]).replace("a new Claude Code session", "a new conversation for you")
            head = f"<kcoder-instructions>\n{system.strip()}\n</kcoder-instructions>\n\n" if system and system.strip() else ""
            prompt = head + earlier + prompt
        cwd = getattr(hooks, "cwd", None) or os.getcwd()
        trust = getattr(hooks, "trust", "read")
        pinned = model if model and model not in ("default", routing.PLAN_DEFAULT, routing.AUTO) else None
        note = None
        # Codex reads stdin; the others take the message as an argument. On Windows such a program is often a .cmd
        # shim, and cmd.exe cuts an argument at its first line break: there the message always goes in a file.
        if agent.id != "codex" and (len(prompt) > LONG_PROMPT or (os.name == "nt" and ("\n" in prompt or len(prompt) > 2000 or any(ch in prompt for ch in '%^&|<>"')))):
            note = _prompt_file(getattr(hooks, "sid", None), prompt)
            if note:
                prompt = f"Your full instructions for this turn are in the file {note}. Read that file first, then do what it says."
        extra = [d for d in (getattr(hooks, "extra_dirs", None) or []) if os.path.isdir(d)]
        args, stdin_text = agent.argv(path, prompt, model=pinned, trust=trust, cwd=cwd, session=self.session_id, extra_dirs=extra)
        env = child_env(hooks.session_env() if getattr(hooks, "session_env", None) else None)
        popen = dict(cwd=cwd, env=env, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     text=True, encoding="utf-8", errors="replace", bufsize=1)
        if os.name == "nt":
            popen["creationflags"] = getattr(compat, "_CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            popen["start_new_session"] = True      # its own group: stopping the turn stops what it started too
        try:
            proc = subprocess.Popen(args, **popen)
        except OSError as exc:
            raise AgentError(f"{agent.label} could not start: {exc}") from None
        self._proc = proc
        if getattr(hooks, "on_proc", None):
            try:
                hooks.on_proc(proc)
            except Exception:  # noqa: BLE001
                pass
        lines: queue.Queue = queue.Queue()
        errs: list = []

        def read_out():
            try:
                for line in proc.stdout:
                    lines.put(line)
            except (OSError, ValueError):
                pass
            lines.put(None)

        def read_err():
            try:
                for line in proc.stderr:
                    errs.append(line)
                    del errs[:-200]
            except (OSError, ValueError):
                pass

        def feed():
            try:
                proc.stdin.write(stdin_text)
                proc.stdin.close()
            except (OSError, ValueError):
                pass
        threading.Thread(target=read_out, daemon=True, name=f"kcoder-{agent.id}-out").start()
        threading.Thread(target=read_err, daemon=True, name=f"kcoder-{agent.id}-err").start()
        if stdin_text is not None:
            threading.Thread(target=feed, daemon=True, name=f"kcoder-{agent.id}-in").start()

        st = {"open": set(), "said": False}
        said: list = []          # every piece of text the agent wrote this turn
        buf: list = []           # streamed pieces of the message being written
        failed = None
        noted: list = []
        names: dict = {}
        used = None
        check = getattr(hooks, "_check_interrupt", None)

        def flush():
            if buf:
                text = "".join(buf)
                buf.clear()
                if text.strip():
                    said.append(text)
                    hooks.on_stream(iter([text]))

        try:
            while True:
                if check is not None:
                    check()
                try:
                    line = lines.get(timeout=0.25)
                except queue.Empty:
                    continue
                if line is None:
                    break
                line = line.strip()
                if not line or line[0] != "{":
                    continue          # a banner or a progress line: not an event
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                try:
                    actions = agent.read(d, st)
                except Exception as exc:  # noqa: BLE001 - one odd line must not end the turn
                    log.warning("%s: a line was not understood (%s): %s", agent.id, exc, line[:300])
                    continue
                for a in actions:
                    k = a[0]
                    if k == "delta":
                        buf.append(a[1])
                        continue
                    if k == "flush":
                        flush()
                        continue
                    if k not in ("session", "model", "usage"):
                        flush()
                    if k == "session" and a[1]:
                        self.session_id = str(a[1])
                    elif k == "model" and a[1] and getattr(hooks, "model_used", None):
                        hooks.model_used(str(a[1]))
                    elif k == "text" and str(a[1]).strip():
                        said.append(str(a[1]))
                        hooks.on_stream(iter([str(a[1])]))
                    elif k == "tool":
                        names[a[1]] = a[2]
                        hooks.on_external_tool_call(a[1], a[2], a[3] if isinstance(a[3], dict) else {}, a[4])
                    elif k == "result":
                        hooks.on_external_tool_result(a[1], names.get(a[1], a[2]), str(a[3] if a[3] is not None else ""), bool(a[4]))
                    elif k == "usage":
                        used = (a[1], a[2], a[3])
                    elif k == "error" and a[1]:
                        noted.append(str(a[1]))
                    elif k == "failed":
                        failed = str(a[1] or "the run failed")
            flush()
            try:
                code = proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                _kill(proc)
                code = proc.wait(timeout=10)
        except BaseException:
            _kill(proc)      # stopped by the owner, or kcoderd is going down: the agent and what it started go too
            raise
        finally:
            self._proc = None
            if note:
                try:
                    os.unlink(note)
                except OSError:
                    pass
        if used:
            # the agent keeps and compacts its own conversation: kcoder's context meter and handoff stay out of it
            hooks.usage(used[0], used[1], cache_read=used[2], context=0)
        if failed or code != 0:
            tail = "".join(errs)[-1500:].strip()
            why = failed or (noted[-1] if noted else "") or tail or f"it ended with exit code {code}"
            every = " ".join([why] + noted + [tail])
            if said:
                messages.append({"role": "assistant", "content": [{"type": "text", "text": "\n\n".join(said)}]})
            if _AUTH.search(every):
                self.session_id = self.session_id      # the conversation is still there once signed in
                _status_cache.pop(agent.id, None)
                raise AgentError(f"{agent.label} is not signed in ({_short(why, 300)}). Run `{agent.login}` in a terminal, then send again.")
            if _LIMIT.search(every):
                raise ProviderOutage(f"{agent.label} reached its usage limit: {_short(why, 300)}")
            if self.session_id and re.search(r"(session|conversation|thread).{0,40}(not found|does not exist|no such|unknown)|no (session|conversation|rollout) found", every, re.I):
                self.session_id = None      # its conversation is gone (cleaned up, another computer): the next message starts a new one with the chat as text
                raise AgentError(f"{agent.label} no longer has this conversation. Send the message again: it starts a new one and gets the chat so far as text.")
            raise AgentError(f"{agent.label} stopped: {_short(why, 600)}")
        if noted and not said:
            raise AgentError(f"{agent.label} stopped: {_short(noted[-1], 600)}")
        messages.append({"role": "assistant", "content": [{"type": "text", "text": "\n\n".join(said)}]})


def _prompt_file(sid, prompt: str) -> str | None:
    """A prompt too long for a command line, as a file the agent is told to read."""
    from . import paths
    try:
        folder = os.path.join(paths.SESSIONS_DIR, str(sid), "uploads") if sid else paths.DATA_DIR
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"instructions-{int(time.time() * 1000)}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(prompt)
        return path
    except OSError:
        return None
