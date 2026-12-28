"""First-run setup used by the app: which providers are ready, connecting an
API key without a terminal, and getting Claude Code installed and signed in
for people who use their Claude plan.

The daemon never has a terminal of its own, so anything interactive (the
Claude Code installer, `claude auth login`) is opened in the user's Terminal
app where they can see it and follow along."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys

from . import auth, compat, identity
from . import providers as _prov
from .providers import PROVIDERS, claude_path, make_backend

CLAUDE_INSTALL_URL = "https://claude.ai/install.sh"


def _account_status(account: str | None, refresh: bool = True) -> dict:
    info = _prov.claude_auth(refresh=refresh, account=account)
    info["problem"] = _prov.not_on_plan_reason(info)
    info["limits"] = [{**v, "scope": k} for k, v in _prov.plan_limits(info.get("email")).items()] if info.get("email") or not account else []
    info["usage"] = _prov.plan_usage(account)
    return info


def claude_status() -> dict:
    """Is Claude Code installed, signed in, and signed in with a Claude plan
    (not an API key)? Plus any plan limits kcoder is waiting out. This is the
    default account; `accounts` lists it and every account added in kcoder."""
    from . import accounts, config
    info = _account_status(None)
    info["path"] = claude_path()
    rows = [dict(info, id=accounts.DEFAULT, label=info.get("email") or "Claude Code's sign-in")]
    for aid in accounts.ids():
        saved = accounts.info(aid)
        if not saved.get("email"):
            continue                   # added but never signed in to: not an account yet (the next add uses its folder)
        st = _account_status(aid)
        if st.get("email") and (saved.get("email") != st["email"] or saved.get("plan") != st.get("plan")):
            accounts.note(aid, email=st["email"], plan=st.get("plan"))
        st.update(id=aid, label=st.get("email") or saved.get("email") or "not signed in yet", email=st.get("email") or saved.get("email"))
        rows.append(st)
    for r in rows:
        r.pop("path", None)
    info["accounts"] = rows
    info["accounts_supported"] = accounts.supported()
    info["new_sessions"] = accounts.normalize(config.load().get("claude_account")) or accounts.DEFAULT
    return info


def providers_info() -> list:
    """What the app shows in the provider pickers and the setup dialog."""
    default = auth.load_config().get("default_provider")
    rows = []
    for p in PROVIDERS.values():
        from . import routing
        row = {"id": p.id, "label": p.label, "kind": p.kind, "key_url": p.key_url, "models": p.models,
               "default_model": p.default_model, "configured": auth.has_credentials(p.id), "default": p.id == default,
               "auto": routing.has_tiers(p), "tiers": routing.tiers_for(p), "vision": _prov.vision_models(p)}
        if p.kind == "claude":
            st = claude_status()
            row.update(installed=st["installed"], logged_in=st["logged_in"], email=st["email"], on_plan=st["on_plan"],
                       method=st["method"], problem=st["problem"], limits=st["limits"], usage=st.get("usage") or [],
                       accounts=st.get("accounts") or [], accounts_supported=st.get("accounts_supported"), new_sessions=st.get("new_sessions"))
            row["configured"] = st["on_plan"]
        if p.kind == "cli":      # another agent program: installed? signed in? what to run when not
            from . import agents
            st = agents.status(p.id)
            row.update(installed=st["installed"], logged_in=st["signed_in"], problem=st["problem"], install=st["install"], login=st["login"],
                       configured=st["installed"] and st["signed_in"] is not False, auto=False)
        rows.append(row)
    return rows


def connect_api_key(provider_id: str, key: str) -> str:
    """Validate `key` against the provider and save it. Returns a message;
    raises ValueError with a plain-language reason when it does not work."""
    import anthropic
    import openai

    provider = PROVIDERS.get(provider_id)
    if provider is None:
        raise ValueError(f"unknown provider: {provider_id}")
    if provider.kind == "claude":
        raise ValueError("Claude Code signs in with your Claude account, not an API key")
    if provider.kind == "cli":
        raise ValueError(f"{provider.label} signs in with its own command, not an API key")
    key = (key or "").strip().strip("'\"")
    if not key:
        raise ValueError("paste the API key first")
    try:
        make_backend(provider, key).validate()
    except (anthropic.AuthenticationError, openai.AuthenticationError):
        raise ValueError(f"{provider.label} rejected that key. Check it and try again.")
    except (anthropic.APIConnectionError, openai.APIConnectionError):
        raise ValueError("could not reach the API. Check your internet connection and try again.")
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{provider.label} returned an error: {str(exc)[:200]}")
    auth._save_provider(provider_id, {"auth": "api_key", "api_key": key})
    return f"Connected to {provider.label}."


def use_claude() -> str:
    st = claude_status()
    if not st["installed"]:
        raise ValueError("Claude Code is not installed yet")
    if not st["logged_in"]:
        raise ValueError("Claude Code is installed but not signed in yet")
    if not st["on_plan"]:
        raise ValueError(st["problem"] + " Click Reconnect and sign in with your Claude account.")
    cfg = auth.load_config()
    if not cfg.get("default_provider"):
        auth.set_default_provider("claude")
    return f"Using your Claude plan{(' (' + st['email'] + ')') if st.get('email') else ''}."


def make_default(provider_id: str) -> None:
    if provider_id in PROVIDERS:
        auth.set_default_provider(provider_id)


# ----------------------------------------------------------------------
# running interactive steps in the user's terminal app
# ----------------------------------------------------------------------

def open_terminal(command: str, title: str = "kcoder setup") -> bool:
    """Run `command` in a new terminal window the user can see. False when
    no terminal app could be opened (the caller shows the command instead)."""
    if sys.platform == "darwin":
        script = f'tell application "Terminal"\n  activate\n  do script {_as_quote(command)}\nend tell'
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=20)
        return r.returncode == 0
    if sys.platform == "win32":
        # a new PowerShell window (the command strings are PowerShell on Windows)
        try:
            subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-NoExit", "-Command", command],
                             creationflags=0x00000010, close_fds=True)   # CREATE_NEW_CONSOLE
            return True
        except OSError:
            return False
    for term in ("x-terminal-emulator", "gnome-terminal", "konsole", "xterm"):
        exe = shutil.which(term)
        if exe:
            try:
                subprocess.Popen([exe, "-e", f"bash -lc {shlex.quote(command + '; exec bash')}"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 **compat.detached())
                return True
            except OSError:
                continue
    return False


def _as_quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _ps(text: str) -> str:
    """A PowerShell single-quoted string."""
    return "'" + text.replace("'", "''") + "'"


_PS_DONE = "Write-Host ''; Write-Host 'Done. You can close this window; kcoder picks it up by itself.'"


def claude_install_command() -> str:
    """Install Claude Code with Anthropic's installer, then sign in."""
    if compat.WINDOWS:
        claude = os.path.expanduser(r"~\.local\bin\claude.exe")
        return ("Clear-Host; Write-Host 'Installing Claude Code...'; irm https://claude.ai/install.ps1 | iex; "
                "Write-Host ''; Write-Host 'Claude Code is installed. Signing you in: a browser window will open.'; "
                f"Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue; & {_ps(claude)} auth login --claudeai; {_PS_DONE}")
    claude = os.path.expanduser("~/.local/bin/claude")
    return (f"clear; echo 'Installing Claude Code...'; curl -fsSL {CLAUDE_INSTALL_URL} | bash && "
            f"echo && echo 'Claude Code is installed. Signing you in: a browser window will open.' && "
            f"{shlex.quote(claude)} auth login --claudeai; echo; echo 'Done. You can close this window; kcoder picks it up by itself.'")


def github_status(refresh: bool = False) -> dict:
    return identity.status(refresh=refresh)


def gh_login_command() -> str:
    """Install gh if needed (Homebrew, else the release zip), sign in with the
    browser, and point git's https credentials at that account."""
    if compat.WINDOWS:
        return ("Clear-Host; Write-Host 'Connecting GitHub: your browser will open to sign in.'; "
                "if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { Write-Host 'Installing the GitHub CLI...'; "
                "winget install --id GitHub.cli -e --accept-source-agreements --accept-package-agreements; "
                "$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User') }; "
                "gh auth login --hostname github.com --git-protocol https --web --scopes user:email; gh auth setup-git --hostname github.com; "
                "Write-Host ''; Write-Host 'GitHub connected. Go back to the kcoder app and click Check again.'")
    arch = "arm64" if compat.machine() in ("arm64", "aarch64") else "amd64"
    install = (
        "if ! command -v gh >/dev/null 2>&1 && [ ! -x /opt/homebrew/bin/gh ] && [ ! -x \"$HOME/.local/bin/gh\" ]; then "
        "echo 'Installing the GitHub CLI...'; "
        "if command -v brew >/dev/null 2>&1; then brew install gh; else "
        "mkdir -p \"$HOME/.local/bin\" && cd /tmp && "
        f"URL=$(curl -fsSL https://api.github.com/repos/cli/cli/releases/latest | grep browser_download_url | grep 'macOS_{arch}.zip' | head -1 | cut -d '\"' -f 4) && "
        "curl -fsSL \"$URL\" -o gh.zip && rm -rf gh-cli && unzip -q -o gh.zip -d gh-cli && cp gh-cli/*/bin/gh \"$HOME/.local/bin/gh\" && chmod +x \"$HOME/.local/bin/gh\"; "
        "fi; fi; "
    )
    pick = "GH=$(command -v gh 2>/dev/null); [ -x \"$GH\" ] || GH=/opt/homebrew/bin/gh; [ -x \"$GH\" ] || GH=\"$HOME/.local/bin/gh\"; "
    return ("clear; echo 'Connecting GitHub: your browser will open to sign in.'; " + install + pick +
            "\"$GH\" auth login --hostname github.com --git-protocol https --web --scopes user:email && \"$GH\" auth setup-git --hostname github.com && "
            "echo && echo 'GitHub connected. Go back to the kcoder app and click Check again.'")


def gh_switch_command() -> str:
    if compat.WINDOWS:
        return ("Clear-Host; Write-Host 'Switching GitHub account: your browser will open to sign in.'; "
                "gh auth login --hostname github.com --git-protocol https --web --scopes user:email; gh auth setup-git --hostname github.com; "
                "Write-Host ''; Write-Host 'Done. Go back to the kcoder app and click Check again.'")
    return ("clear; echo 'Switching GitHub account: your browser will open to sign in.'; "
            "gh auth login --hostname github.com --git-protocol https --web --scopes user:email && gh auth setup-git --hostname github.com && "
            "echo && echo 'Done. Go back to the kcoder app and click Check again.'")


def claude_login_command() -> str:
    """Sign in (or back in) with the Claude subscription, never an API key."""
    path = claude_path() or "claude"
    if compat.WINDOWS:
        return ("Clear-Host; Write-Host 'Connecting your Claude plan: a browser window will open. Sign in with your Claude account.'; "
                "Remove-Item Env:ANTHROPIC_API_KEY, Env:ANTHROPIC_AUTH_TOKEN -ErrorAction SilentlyContinue; "
                f"& {_ps(path)} auth login --claudeai; {_PS_DONE}")
    return (f"clear; echo 'Connecting your Claude plan: a browser window will open. Sign in with your Claude account.'; "
            f"env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN {shlex.quote(path)} auth login --claudeai; "
            f"echo; echo 'Done. You can close this window; kcoder picks it up by itself.'")


# ----------------------------------------------------------------------
# signing in to the Claude plan from inside the app: kcoderd runs
# `claude auth login --claudeai` itself, under a pseudo-terminal, and hands the
# page the sign-in link and a place to paste the code, so no Terminal window
# is needed (and the phone can do it too)
# ----------------------------------------------------------------------

import re as _re
import threading as _threading
import time as _time

_ANSI = _re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]|\r")
LOGIN_TIMEOUT = 600


class _ClaudeLogin:
    def __init__(self, account: str | None = None):
        self.account = account         # None: the default account, Claude Code's own sign-in
        self.proc = None
        self.fd = None
        self.text = ""
        self.url = ""              # the link Claude Code prints: sign in there, paste the code it shows
        self.browser_url = ""      # the link it would hand the browser: finishes by itself on this Mac
        self.started = 0.0
        self.code = None           # exit code when done
        self.lock = _threading.RLock()     # start() and cancel() call status() while holding it
        self.browser_file = os.path.join(_data_dir(), "claude-login-browser.txt")

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> dict:
        import pty
        with self.lock:
            if self.running():
                return self.status()
            path = claude_path()
            if not path:
                return {"error": "Claude Code is not installed"}
            self.limits_cleared = False
            env = _prov._claude_env()
            for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
                env.pop(k, None)
            env["TERM"] = "xterm-256color"
            env.setdefault("HOME", os.path.expanduser("~"))
            from . import accounts
            env.update(accounts.env(self.account))     # an added account signs in inside its own folder
            # the browser Claude Code opens is a script that notes the link for us instead
            try:
                os.remove(self.browser_file)
            except OSError:
                pass
            hook = os.path.join(_data_dir(), "claude-login-browser.sh")
            with open(hook, "w", encoding="utf-8") as f:
                f.write("#!/bin/sh\nprintf '%s\\n' \"$1\" >> " + shlex.quote(self.browser_file) + "\n")
            os.chmod(hook, 0o755)
            env["BROWSER"] = hook
            master, slave = pty.openpty()
            try:
                self.proc = subprocess.Popen([path, "auth", "login", "--claudeai"], stdin=slave, stdout=slave, stderr=slave,
                                             env=env, close_fds=True, start_new_session=True)
            except OSError as exc:
                os.close(master); os.close(slave)
                return {"error": f"could not start claude auth login: {exc}"}
            os.close(slave)
            self.fd, self.text, self.url, self.browser_url, self.code = master, "", "", "", None
            self.started = _time.time()
            _threading.Thread(target=self._read, daemon=True, name="claude-login").start()
        # the link shows up within a second or two
        for _ in range(100):
            if self.url or not self.running():
                break
            _time.sleep(0.1)
        return self.status()

    def _read(self):
        fd, proc = self.fd, self.proc
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            with self.lock:
                self.text = (self.text + chunk.decode("utf-8", "replace"))[-20000:]
                self._parse()
        try:
            os.close(fd)
        except OSError:
            pass
        proc.wait()
        with self.lock:
            self.code = proc.returncode
        _prov.forget_claude_auth()

    def _parse(self):
        plain = _ANSI.sub("", self.text)
        if not self.url:
            m = _re.search(r"https://\S+", plain)
            if m:
                self.url = m.group(0).rstrip(".,)")
        if not self.browser_url:
            try:
                with open(self.browser_file, encoding="utf-8") as f:
                    first = f.readline().strip()
                if first.startswith("http"):
                    self.browser_url = first
            except OSError:
                pass

    def status(self) -> dict:
        with self.lock:
            running = self.running()
            if running and _time.time() - self.started > LOGIN_TIMEOUT:
                self._kill(); running = False
            plain = _ANSI.sub("", self.text)
            tail = [ln.strip() for ln in plain.split("\n")
                    if ln.strip() and "https://" not in ln and not ln.strip().startswith("Paste code")][-3:]
            self._parse()
            done = self.proc is not None and not running
            return {"running": running, "done": done, "signed_in": done and self.code == 0, "url": self.url,
                    "browser_url": self.browser_url, "waiting_code": running and "paste code" in plain.lower(),
                    "text": " · ".join(tail)[-400:]}

    def send_code(self, code: str) -> dict:
        code = (code or "").strip()
        with self.lock:
            if not self.running():
                return {"error": "the sign-in is not running; start it again"}
            if not code:
                return {"error": "paste the code first"}
            try:
                os.write(self.fd, (code + "\n").encode())
            except OSError as exc:
                return {"error": f"could not hand the code to Claude Code: {exc}"}
        for _ in range(150):          # claude exchanges the code and exits within a few seconds
            if not self.running():
                break
            _time.sleep(0.1)
        return self.status()

    def _kill(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.kill()
            except OSError:
                pass

    def cancel(self) -> dict:
        with self.lock:
            self._kill()
            if self.proc is not None:
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        return self.status()


def _data_dir() -> str:
    from . import paths
    os.makedirs(paths.DATA_DIR, exist_ok=True)
    return paths.DATA_DIR


_login = None


def claude_login(action: str = "status", code: str = "", account: str | None = None) -> dict:
    """The in-app sign-in: start it (returns the link), ask how it is going,
    hand it the code the page showed, or cancel it. Not on Windows (no pty):
    the app falls back to a PowerShell window there. `account` is the Claude
    account being signed in to: None for the default one, the id of an added
    one, or "new" (with start) to add one."""
    global _login
    if compat.WINDOWS:
        return {"error": "the in-app sign-in needs a terminal on Windows"}
    from . import accounts
    if action == "start":
        if _login is not None and _login.running():
            _login.cancel()               # one sign-in at a time
        try:
            aid = accounts.add() if account == "new" else accounts.normalize(account)
        except ValueError as exc:
            return {"error": str(exc)}
        _login = _ClaudeLogin(aid)
        _login.was_new = account == "new"
        _login.default_before = _prov.claude_auth(refresh=True).get("email") if aid else None
        return _finish(_login.start())
    if _login is None:
        _login = _ClaudeLogin()
    if action == "code":
        return _finish(_login.send_code(code))
    if action == "cancel":
        return _finish(_login.cancel())
    return _finish(_login.status())


def _finish(st: dict) -> dict:
    """What a sign-in that just ended means for the account it was for."""
    from . import accounts
    aid = _login.account
    st["account"] = aid or accounts.DEFAULT
    if not st.get("signed_in") or getattr(_login, "limits_cleared", False):
        return st
    _login.limits_cleared = True
    _prov.forget_claude_auth()
    info = _prov.claude_auth(refresh=True, account=aid)
    # a fresh sign-in: the next turn on this account checks its limit again
    _prov.clear_plan_limits(info.get("email") if aid else None)
    if aid:
        if not info.get("logged_in"):
            st.update(signed_in=False, error="Claude Code finished, but this account's folder holds no sign-in. Try again.")
            return st
        accounts.note(aid, email=info.get("email"), plan=info.get("plan"))
        now_default = _prov.claude_auth(refresh=True).get("email")
        before = getattr(_login, "default_before", None)
        if before and now_default and now_default != before:
            # this Claude Code keeps one sign-in for every folder: the new account replaced the first one
            st["warning"] = (f"This version of Claude Code keeps a single sign-in: the first account ({before}) was replaced by {now_default}. "
                             "Two accounts cannot be kept side by side here; sign in to the first one again to go back.")
        same = [a for a in accounts.ids() if a != aid and (accounts.info(a).get("email") or "").lower() == (info.get("email") or "").lower()]
        if (before or "").lower() == (info.get("email") or "").lower() or same:
            st["warning"] = f"{info.get('email')} is already one of your accounts here: to add a second one, sign out of claude.ai in the browser first, then sign in with the other account."
            if getattr(_login, "was_new", False):
                accounts.remove(aid)          # the same account twice is not a second account
                _prov.forget_claude_auth()
    return st
