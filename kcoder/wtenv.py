"""What a worktree needs besides the code, so that sessions running the same app side by side do not collide.

A git worktree gets the tracked files and nothing else: no `.env`, no
dependencies, and the same ports and the same local database as every other
checkout. A project says what each of its worktrees needs in
`.kcoder/worktree.json` (committed with the project):

    {
      "copy":  [".env", ".env.local"],              files copied from the project folder (the secrets git does not track)
      "link":  ["node_modules"],                    folders linked from the project folder instead of installed again
      "ports": ["PORT", "API_PORT"],                each name gets a free port of this worktree's own
      "env":   {"DATABASE_URL": "postgres://localhost/shop_{name}"},
      "write": ".env.local",                        a dotenv file in the worktree that gets the ports and the env too
      "setup": "npm ci && createdb shop_{name}",    run once when the worktree is made (a kcoder job in it)
      "teardown": "dropdb --if-exists shop_{name}"  run before the worktree is removed
    }

In values and commands `{name}` is the worktree's name in letters, digits and
underscores (safe in a database name), `{n}` a small number unique among this
project's live worktrees, `{path}` the worktree, `{root}` the project folder,
`{port}` the first port and `{PORT}`, `{API_PORT}` ... each named one.

The ports and the env reach everything the session runs: its shell tool, its
jobs, its dev server. Copying and linking stay inside the project folder and
the worktree. `setup` and `teardown` are commands from a file in the
repository, so they run only after the owner has approved them once for this
project; a changed command asks again (approved.json in the data folder).

session.meta["wtenv"]: {"n", "ports": {NAME: port}, "env": {...}, "copied": [...], "linked": [...], "setup": cmd, "teardown": cmd,
                         "approved": bool, "state": "none|waiting|running|done|failed", "error": str}
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import threading

from . import paths

CONFIG = os.path.join(".kcoder", "worktree.json")
APPROVED_PATH = os.path.join(paths.DATA_DIR, "wtenv-approved.json")
PORT_RANGE = (4400, 4999)        # preview.py hands out 4300-4399
MAX_COPY_BYTES = 5_000_000       # a file larger than this is not a secret file: it is skipped and said
TEARDOWN_TIMEOUT = 180
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_lock = threading.Lock()


class WtEnvError(Exception):
    pass


def load(root: str) -> dict | None:
    """The project's worktree needs, cleaned; None when it has no file. Raises WtEnvError when the file cannot be read."""
    path = os.path.join(root, CONFIG)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as exc:
        raise WtEnvError(f"{CONFIG} cannot be read: {exc}") from None
    if not isinstance(raw, dict):
        raise WtEnvError(f"{CONFIG} must hold one object")
    strs = lambda v: [str(x) for x in v if isinstance(x, str) and x.strip()][:50] if isinstance(v, list) else []      # noqa: E731
    env = {str(k): str(v) for k, v in (raw.get("env") or {}).items() if _NAME.match(str(k)) and isinstance(v, (str, int, float))} if isinstance(raw.get("env"), dict) else {}
    return {"copy": strs(raw.get("copy")), "link": strs(raw.get("link")), "ports": [p for p in strs(raw.get("ports")) if _NAME.match(p)][:20], "env": env,
            "write": str(raw.get("write") or "").strip(), "setup": str(raw.get("setup") or "").strip(), "teardown": str(raw.get("teardown") or "").strip()}


def commands_hash(cfg: dict) -> str:
    return hashlib.sha256(json.dumps([cfg.get("setup") or "", cfg.get("teardown") or ""]).encode()).hexdigest()[:24]


def _approved() -> dict:
    try:
        with open(APPROVED_PATH, "r", encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def is_approved(root: str, cfg: dict) -> bool:
    """Has the owner said yes to exactly these commands for this project? A project without commands needs no yes."""
    if not cfg.get("setup") and not cfg.get("teardown"):
        return True
    return _approved().get(os.path.realpath(root)) == commands_hash(cfg)


def approve(root: str, cfg: dict) -> None:
    with _lock:
        got = _approved()
        got[os.path.realpath(root)] = commands_hash(cfg)
        os.makedirs(os.path.dirname(APPROVED_PATH), exist_ok=True)
        tmp = APPROVED_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(got, f, indent=1)
        os.replace(tmp, APPROVED_PATH)


def _inside(base: str, rel: str) -> str | None:
    """`rel` under `base`, or None when it points outside it (.., an absolute path, a link that leaves)."""
    if os.path.isabs(rel) or rel.startswith("~"):
        return None
    base_real = os.path.realpath(base)
    full = os.path.realpath(os.path.join(base_real, rel))
    return full if full == base_real or full.startswith(base_real + os.sep) else None


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def pick_ports(names: list, taken: set) -> dict:
    out, port = {}, PORT_RANGE[0]
    for name in names:
        while port <= PORT_RANGE[1] and (port in taken or not _port_free(port)):
            port += 1
        if port > PORT_RANGE[1]:
            raise WtEnvError("no free port left between 4400 and 4999")
        out[name] = port
        taken.add(port)
        port += 1
    return out


def db_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")[:40] or "wt"


def fill(text: str, values: dict) -> str:
    return re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


def prepare(root: str, info: dict, cfg: dict, taken_ports: set, taken_n: set) -> dict:
    """Everything but the setup command, for a worktree that was just made (or attached again): copies, links, ports,
    env, the dotenv file. Returns the session's wtenv record. Never raises for one bad entry: it is noted in "notes"."""
    path, notes = info["path"], []
    n = next(i for i in range(1, 10_000) if i not in taken_n)
    ports = pick_ports(cfg.get("ports") or [], taken_ports)
    values = {"name": db_name(os.path.basename(path.rstrip("/"))), "n": n, "path": path, "root": root, "port": next(iter(ports.values()), ""), **ports}
    env = {k: str(v) for k, v in ports.items()}
    env.update({k: fill(v, values) for k, v in (cfg.get("env") or {}).items()})
    env.update(KCODER_WORKTREE=path, KCODER_WORKTREE_NAME=values["name"], KCODER_PROJECT_ROOT=root)
    copied, linked = [], []
    for rel in cfg.get("copy") or []:
        src, dst = _inside(root, rel), _inside(path, rel)
        if not src or not dst:
            notes.append(f"{rel}: not copied, it points outside the project")
            continue
        if not os.path.isfile(src):
            continue      # a secret file this checkout does not have: nothing to copy
        if os.path.exists(dst):
            continue      # tracked by git, or copied before: the worktree's own stays
        if os.path.getsize(src) > MAX_COPY_BYTES:
            notes.append(f"{rel}: not copied, it is larger than 5 MB")
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rel)
        except OSError as exc:
            notes.append(f"{rel}: not copied ({exc})")
    for rel in cfg.get("link") or []:
        src, dst = _inside(root, rel), os.path.join(path, rel)
        if not src or _inside(path, os.path.dirname(rel) or ".") is None or ".." in rel.split("/"):
            notes.append(f"{rel}: not linked, it points outside the project")
            continue
        if not os.path.isdir(src) or os.path.lexists(dst):
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.symlink(src, dst, target_is_directory=True)
            linked.append(rel)
        except OSError as exc:
            notes.append(f"{rel}: not linked ({exc})")
    if cfg.get("write") and (ports or cfg.get("env")):
        dst = _inside(path, cfg["write"])
        if not dst:
            notes.append(f"{cfg['write']}: not written, it points outside the worktree")
        else:
            try:
                write_dotenv(dst, {k: v for k, v in env.items() if not k.startswith("KCODER_")})
            except OSError as exc:
                notes.append(f"{cfg['write']}: not written ({exc})")
    if copied or linked or cfg.get("write"):
        _exclude(path, copied + linked + ([cfg["write"]] if cfg.get("write") else []))
    return {"n": n, "ports": ports, "env": env, "copied": copied, "linked": linked, "notes": notes,
            "setup": fill(cfg.get("setup") or "", values), "teardown": fill(cfg.get("teardown") or "", values),
            "approved": is_approved(root, cfg), "state": "none"}


def write_dotenv(path: str, values: dict) -> None:
    """Sets the values in a dotenv file, keeping every other line: a name that is there is replaced, a new one is added."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    left = dict(values)
    for i, line in enumerate(lines):
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if m and m.group(1) in left:
            lines[i] = f"{m.group(1)}={_quote(left.pop(m.group(1)))}"
    lines += [f"{k}={_quote(v)}" for k, v in left.items()]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _quote(v: str) -> str:
    v = str(v)
    return v if re.fullmatch(r"[A-Za-z0-9_./:@%+,=-]*", v) else '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _exclude(path: str, rels: list) -> None:
    """What kcoder put into the worktree must not show up as the session's changes: it goes into the worktree's own
    git exclude list (never into a tracked .gitignore). A file git already tracks or ignores is unaffected."""
    try:
        out = subprocess.run(["git", "-C", path, "rev-parse", "--git-path", "info/exclude"], capture_output=True, text=True, timeout=20)
        target = out.stdout.strip()
        if out.returncode != 0 or not target:
            return
        target = target if os.path.isabs(target) else os.path.join(path, target)
        try:
            with open(target, "r", encoding="utf-8") as f:
                have = f.read().splitlines()
        except OSError:
            have = []
        add = [f"/{r.strip('/')}" for r in rels if f"/{r.strip('/')}" not in have]
        if add:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "a", encoding="utf-8") as f:
                f.write(("\n" if have and have[-1] else "") + "\n".join(add) + "\n")
    except (OSError, subprocess.TimeoutExpired):
        pass


def teardown(info: dict, record: dict | None, base_env: dict | None = None) -> str | None:
    """Runs the worktree's teardown before it goes (drop its database, stop its containers). Returns what went wrong, or None."""
    rec = record or {}
    cmd, path = rec.get("teardown") or "", info.get("path") or ""
    if not cmd or not rec.get("approved") or not os.path.isdir(path):
        return None
    env = dict(base_env or os.environ)
    env.update({k: str(v) for k, v in (rec.get("env") or {}).items()})
    try:
        out = subprocess.run(cmd, shell=True, cwd=path, env=env, capture_output=True, text=True, timeout=TEARDOWN_TIMEOUT, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return f"the teardown did not finish in {TEARDOWN_TIMEOUT} seconds"
    except OSError as exc:
        return f"the teardown could not start: {exc}"
    if out.returncode != 0:
        return f"the teardown ended with exit code {out.returncode}: {((out.stderr or out.stdout) or '').strip()[-300:]}"
    return None


def summary(rec: dict) -> str:
    """One line for the session's log about what the worktree got."""
    parts = []
    if rec.get("ports"):
        parts.append("ports " + ", ".join(f"{k}={v}" for k, v in rec["ports"].items()))
    extra = [k for k in (rec.get("env") or {}) if k not in (rec.get("ports") or {}) and not k.startswith("KCODER_")]
    if extra:
        parts.append("env " + ", ".join(extra))
    if rec.get("copied"):
        parts.append("copied " + ", ".join(rec["copied"]))
    if rec.get("linked"):
        parts.append("linked " + ", ".join(rec["linked"]))
    return "; ".join(parts)
