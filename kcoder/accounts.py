"""More than one Claude account on the same computer.

Claude Code keeps its sign-in per config folder (CLAUDE_CONFIG_DIR): on macOS
in a Keychain entry named after the folder, elsewhere in a .credentials.json
inside it. The account Claude Code is signed in to by itself is "default" and
is left exactly as it is. Every account added in kcoder gets its own folder
under the data dir, <data>/claude-accounts/<id>, and a session runs on an
account by getting that folder as its CLAUDE_CONFIG_DIR.

An account folder holds only what belongs to the account (the sign-in and
Claude Code's own .claude.json). Everything else is a link to the default
folder: the settings, the skills and agents, and above all projects/, the
transcripts. So a session moved to another account resumes the same
conversation, and the background tab reads one set of transcripts.

Not on Windows: links need a privilege there and the in-app sign-in needs a
pty.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

from . import compat, paths

DEFAULT = "default"
ACCOUNTS_DIR = os.path.join(paths.DATA_DIR, "claude-accounts")
REGISTRY = os.path.join(paths.DATA_DIR, "claude-accounts.json")
MAX_ACCOUNTS = 8
# what an account folder shares with the default one; anything not named here stays per account
SHARED = ("projects", "file-history", "todos", "tasks", "plans", "session-env", "shell-snapshots",
          "settings.json", "CLAUDE.md", "skills", "agents", "commands", "plugins", "rules", "output-styles", "keybindings.json")
_SHARED_DIRS = ("projects",)        # made in the default folder when missing, so the link is there from the first turn
_ID = re.compile(r"^a[0-9]{1,3}$")


def base_dir() -> str:
    """The default account's Claude Code folder."""
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def supported() -> bool:
    return not compat.WINDOWS


def _load() -> list:
    try:
        with open(REGISTRY, encoding="utf-8") as f:
            data = json.load(f)
        rows = data.get("accounts") if isinstance(data, dict) else None
        return [r for r in (rows or []) if isinstance(r, dict) and _ID.match(str(r.get("id") or ""))]
    except (OSError, ValueError):
        return []


def _save(rows: list) -> None:
    paths.ensure_data_dir()
    tmp = REGISTRY + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"accounts": rows}, f, indent=2)
    os.replace(tmp, REGISTRY)


def ids() -> list:
    return [r["id"] for r in _load()]


def known(account: str | None) -> bool:
    return not account or account == DEFAULT or account in ids()


def normalize(account: str | None) -> str | None:
    """None for the default account (and for one that no longer exists)."""
    return account if account and account != DEFAULT and account in ids() else None


def config_dir(account: str | None) -> str | None:
    """The account's Claude Code folder; None for the default account."""
    account = normalize(account)
    return os.path.join(ACCOUNTS_DIR, account) if account else None


def prepare(account: str | None) -> str | None:
    """Make the account's folder ready for a claude process and return it (None: default)."""
    d = config_dir(account)
    if not d:
        return None
    os.makedirs(d, mode=0o700, exist_ok=True)
    base = base_dir()
    for name in SHARED:
        src, dst = os.path.join(base, name), os.path.join(d, name)
        if not os.path.lexists(src):
            if name not in _SHARED_DIRS:
                if os.path.islink(dst):
                    os.unlink(dst)       # the default folder lost it: no dangling link
                continue
            os.makedirs(src, exist_ok=True)
        if os.path.islink(dst):
            if os.readlink(dst) == src:
                continue
            os.unlink(dst)
        elif os.path.lexists(dst):
            continue                     # Claude Code made its own here before the link existed: left alone
        try:
            os.symlink(src, dst)
        except OSError:
            pass
    try:
        _sync_mcp(d)
    except Exception:  # noqa: BLE001 - a session must start even when a state file is unreadable
        pass
    return d


def env(account: str | None) -> dict:
    d = prepare(account)
    return {"CLAUDE_CONFIG_DIR": d} if d else {}


def add() -> str:
    """A new, empty account folder; the sign-in comes next. Returns its id."""
    if not supported():
        raise ValueError("more than one Claude account is not available on Windows yet")
    rows = _load()
    # an account that was added but never signed in to is used again
    for r in rows:
        if not r.get("email"):
            prepare(r["id"])
            return r["id"]
    if len(rows) >= MAX_ACCOUNTS:
        raise ValueError(f"at most {MAX_ACCOUNTS} extra Claude accounts")
    n = 2
    while f"a{n}" in {r["id"] for r in rows}:
        n += 1
    aid = f"a{n}"
    rows.append({"id": aid, "added": time.time(), "email": None})
    _save(rows)
    d = prepare(aid)
    _seed(d)
    return aid


def _default_state_path() -> str:
    return os.path.join(base_dir(), ".claude.json") if os.environ.get("CLAUDE_CONFIG_DIR") else os.path.join(os.path.expanduser("~"), ".claude.json")


_mcp_seen: dict = {}       # account folder -> signature of the two state files at the last sync


def _sync_mcp(d: str) -> None:
    """Keep an added account's own MCP servers in step with the default account's.

    They were copied once, when the account was made, so a server added to the default account later
    never reached the others. Before each claude process of the account: a server the default has and
    this account lacks is added; one kcoder copied here follows a change or a removal in the default.
    A server added to this account by hand, or one it already had, is never touched. Which names are
    kcoder's is kept beside the state file, in .kcoder-mcp.json. (A server that signs in keeps that
    sign-in per account: it has to be authorised once in each.)"""
    src, target, side = _default_state_path(), os.path.join(d, ".claude.json"), os.path.join(d, ".kcoder-mcp.json")
    if not os.path.exists(target):
        return               # not made yet: _seed copies them all
    sig = tuple((st.st_mtime_ns, st.st_size) for st in (os.stat(src), os.stat(target)))
    if _mcp_seen.get(d) == sig:
        return
    with open(src, encoding="utf-8") as f:
        default = json.load(f).get("mcpServers")
    default = default if isinstance(default, dict) else {}
    with open(target, encoding="utf-8") as f:
        state = json.load(f)
    if not isinstance(state, dict):
        return
    have = state.get("mcpServers") if isinstance(state.get("mcpServers"), dict) else {}
    try:
        with open(side, encoding="utf-8") as f:
            ours = set(json.load(f))
    except (OSError, ValueError, TypeError):
        ours = set()
    new = dict(have)
    for name, cfg in default.items():
        if name not in new:
            new[name] = cfg
            ours.add(name)
        elif name in ours:
            new[name] = cfg
    for name in list(ours):
        if name not in default:
            new.pop(name, None)
            ours.discard(name)
    if new != have:
        state["mcpServers"] = new
        tmp = target + ".kcoder-tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    with open(side, "w", encoding="utf-8") as f:
        json.dump(sorted(ours), f)
    _mcp_seen[d] = tuple((st.st_mtime_ns, st.st_size) for st in (os.stat(src), os.stat(target)))


def _seed(d: str) -> None:
    """Claude Code's own state file for a new account folder: onboarding done, and the MCP servers
    added by hand to the default account (they live in ~/.claude.json, which is per folder)."""
    target = os.path.join(d, ".claude.json")
    if os.path.exists(target):
        return
    seed = {"hasCompletedOnboarding": True}
    try:
        with open(_default_state_path(), encoding="utf-8") as f:
            mine = json.load(f)
        if isinstance(mine.get("mcpServers"), dict) and mine["mcpServers"]:
            seed["mcpServers"] = mine["mcpServers"]
    except (OSError, ValueError):
        pass
    try:
        with open(target, "w", encoding="utf-8") as f:
            json.dump(seed, f, indent=2)
        os.chmod(target, 0o600)
        with open(os.path.join(d, ".kcoder-mcp.json"), "w", encoding="utf-8") as f:
            json.dump(sorted(seed.get("mcpServers") or {}), f)      # copied by kcoder: they follow the default from here on
    except OSError:
        pass


def note(account: str, **fields) -> None:
    """Remember what the sign-in said about an account (email, plan)."""
    rows = _load()
    for r in rows:
        if r["id"] == account:
            r.update(fields)
            _save(rows)
            return


def info(account: str | None) -> dict:
    account = normalize(account)
    for r in _load():
        if r["id"] == account:
            return dict(r)
    return {"id": DEFAULT}


def keychain_service(d: str) -> str:
    """The Keychain entry Claude Code uses for a config folder (macOS)."""
    return "Claude Code-credentials-" + hashlib.sha256(d.encode()).hexdigest()[:8]


def remove(account: str) -> None:
    """Forget an added account: its sign-in and its folder. The shared folders are links and stay."""
    d = config_dir(account)
    if not d:
        raise ValueError("no such account")
    if sys.platform == "darwin":
        try:
            subprocess.run(["security", "delete-generic-password", "-s", keychain_service(d)], capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if os.path.isdir(d):
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if os.path.islink(p):
                os.unlink(p)             # never follow a link into the default folder
        shutil.rmtree(d, ignore_errors=True)
    _save([r for r in _load() if r["id"] != account])
