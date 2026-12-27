"""Git hooks installed in every kcoder worktree (per-worktree core.hooksPath):

    pre-commit   block when staged changes contain secrets or secret files;
                 with review policy "commit", block until the index tree was
                 approved in the changes view
    pre-push     block when the commits being pushed contain secrets; with
                 review policy "push" (the default), block until the pushed
                 tree was approved in the changes view

Run as `python -m kcoder.hooks <hook> --sid S --data-dir D --root R [--chain DIR]`.
Messages are plain text for whoever ran git (the agent or the user). The
repo's own hooks (DIR) run afterwards when they exist.
"""

from __future__ import annotations

import argparse
import os
import shlex
import stat
import subprocess
import sys
import time


def hooks_dir_for(worktree_path: str) -> str:
    return worktree_path.rstrip("/") + ".hooks"


def install(worktree_path: str, root: str, sid: str, data_dir: str) -> str:
    """Write the hook scripts for one worktree and point its core.hooksPath at them."""
    d = hooks_dir_for(worktree_path)
    os.makedirs(d, exist_ok=True)
    # the repo's own hooks, so they keep running inside kcoder worktrees
    prev = subprocess.run(["git", "-C", root, "config", "--get", "core.hooksPath"], capture_output=True, text=True).stdout.strip()
    chain = os.path.abspath(os.path.join(root, prev)) if prev else os.path.join(root, ".git", "hooks")
    for hook in ("pre-commit", "pre-push"):
        script = (
            "#!/bin/bash\n"
            "# kcoder hook (secret scan + review policy); generated, do not edit\n"
            f"exec {shlex.quote(sys.executable)} -P -m kcoder.hooks {hook} --sid {shlex.quote(sid)} "
            f"--data-dir {shlex.quote(data_dir)} --root {shlex.quote(root)} --chain {shlex.quote(chain)} \"$@\"\n"
        )
        p = os.path.join(d, hook)
        with open(p, "w", encoding="utf-8") as f:
            f.write(script)
        os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    subprocess.run(["git", "-C", root, "config", "extensions.worktreeConfig", "true"], capture_output=True)
    subprocess.run(["git", "-C", worktree_path, "config", "--worktree", "core.hooksPath", d], capture_output=True)
    return d


def _git(cwd: str, *args: str) -> str:
    # quotePath off: a path with non-ASCII letters comes as it is, not as "caf\\303\\251/.env" (which no check matched)
    return subprocess.run(["git", "-C", cwd, "-c", "core.quotePath=false", *args], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def _names(out: str) -> list:
    """The paths of a `-z` file list (names with spaces stay whole)."""
    return [p for p in out.split("\0") if p.strip()]


def _policy(data_dir: str) -> str:
    from . import config
    pol = config.load().get("review_required", "push")
    return pol if pol in ("push", "commit", "none") else "push"


def _block(title: str, body: str) -> int:
    print(f"\nkcoder: {title}\n{body}\n", file=sys.stderr)
    return 1


REVIEW_WAIT_SECONDS = int(os.environ.get("KCODER_REVIEW_WAIT") or 480)   # inside the Bash tool's 10-minute timeout


def ask_daemon(sid: str, payload: dict, wait_s: int) -> dict | None:
    """Send one request to kcoderd on behalf of a hook and wait for the reply
    (up to wait_s + 15s). None when kcoderd is unreachable or refuses."""
    import json
    try:
        from websockets.sync.client import connect as ws_connect, unix_connect
        from . import paths
        with open(paths.DAEMON_INFO_PATH, "r", encoding="utf-8") as f:
            info = json.load(f)
        with open(paths.TOKEN_PATH, "r", encoding="utf-8") as f:
            token = f.read().strip()
        sock = info.get("socket")
        ws = unix_connect(sock, uri="ws://kcoderd/ws", open_timeout=5) if sock and os.path.exists(sock) else ws_connect(f"ws://{info['host']}:{info['port']}/ws", open_timeout=5)
        with ws:
            ws.send(json.dumps({"type": "auth", "token": token, "id": 0}))
            hello = json.loads(ws.recv(timeout=10))
            if not hello.get("ok"):
                return None
            ws.send(json.dumps({**payload, "id": 1, "sid": sid}))
            deadline = time.monotonic() + wait_s + 15
            while time.monotonic() < deadline:
                m = json.loads(ws.recv(timeout=max(1, deadline - time.monotonic())))
                if m.get("type") == "reply" and m.get("id") == 1:
                    return m if m.get("ok", True) else None
    except Exception:  # noqa: BLE001 - any failure falls back to the plain block
        return None
    return None


def _ask_review(a, kind: str, trees: list, description: str, wait_s: int = REVIEW_WAIT_SECONDS) -> dict | None:
    """Post an approval request for this push/commit in kcoder and wait for the answer."""
    return ask_daemon(a.sid, {"type": "review_wait", "kind": kind, "trees": trees, "description": description, "wait": wait_s}, wait_s)


def _gate(a, kind: str, trees: list, description: str) -> int:
    """The review gate: 0 to let the git operation through, 1 to stop it."""
    reply = _ask_review(a, kind, trees, description)
    verb = "push" if kind == "push" else "commit"
    if reply is None:
        return _block(f"{verb} blocked: review required before {verb}",
                      f"Open this session's changes view in kcoder, accept or reject each hunk, and approve; then {verb} again.\n"
                      "(review_required in ~/.config/kcoder/config.json: push | commit | none)")
    if reply.get("approved"):
        return 0
    if reply.get("pending"):
        return _block(f"{verb} paused: waiting for approval in kcoder",
                      f"The {verb} is in the kcoder inbox (and on the paired phone, if any). Do not retry on your own: "
                      f"when it is approved, kcoder sends this session a message to {verb} again; if it is declined you will be told.")
    return _block(f"{verb} declined in kcoder", reply.get("reason") or f"The {verb} was not approved. Ask what should change, or stop here.")


def pre_commit(a) -> int:
    from . import secrets as sec
    cwd = os.getcwd()
    staged = _names(_git(cwd, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"))
    findings = []
    for p in staged:
        kind = sec.scan_path(p)
        if kind:
            findings.append({"kind": kind, "path": p, "line": 1, "match": p, "redacted": p, "fingerprint": sec.fingerprint(p)})
    findings += sec.scan_diff(_git(cwd, "diff", "--cached", "-U0", "--diff-filter=ACMR"))
    findings = sec.filter_allowed(findings, cwd)
    if findings:
        return _block("commit blocked: this commit would add secrets",
                      sec.describe(findings) + f"\nRemove them (or add an entry to {sec.ALLOWLIST_REL} for a false positive) and commit again.")
    from . import rules as R
    rs = R.load(cwd)
    if rs:
        msg = R.check_commit_paths(rs, staged)
        if msg:
            return _block("commit blocked by this repo's rules", msg + "\nUnstage them and commit again, or ask the user to change the rule.")
        if not os.environ.get("KCODER_SKIP_RULES"):
            msg = R.run_before(rs, R.BEFORE_COMMIT, cwd)
            if msg:
                return _block("commit blocked by this repo's rules", msg)
    if _policy(a.data_dir) == "commit" and not os.environ.get("KCODER_SKIP_REVIEW"):
        from . import review
        tree = _git(cwd, "write-tree").strip()
        if not review.is_approved(a.sid, a.data_dir, tree, cwd):
            stat = _git(cwd, "diff", "--cached", "--shortstat").strip() or "no changes"
            return _gate(a, "commit", [tree], f"commit: {stat}")
    return 0


def pre_push(a, stdin_text: str) -> int:
    from . import secrets as sec
    cwd = os.getcwd()
    ranges = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, remote_ref, remote_sha = parts
        if set(local_sha) == {"0"}:
            continue   # a delete
        if set(remote_sha) == {"0"}:
            remotes = _git(cwd, "for-each-ref", "--format=%(objectname)", "refs/remotes/").split()
            ranges.append((local_sha, [local_sha, "--not", *remotes] if remotes else [local_sha]))
        else:
            ranges.append((local_sha, [f"{remote_sha}..{local_sha}"]))
    findings = []
    for _, rng in ranges:
        diff = _git(cwd, "log", "-p", "--format=", "-U0", "--diff-filter=ACMR", *rng)
        findings += sec.scan_diff(diff)
        for p in set(_names(_git(cwd, "log", "--format=", "--name-only", "-z", "--diff-filter=ACMR", *rng))):
            kind = sec.scan_path(p)
            if kind:
                findings.append({"kind": kind, "path": p, "line": 1, "match": p, "redacted": p, "fingerprint": sec.fingerprint(p)})
    findings = sec.filter_allowed(findings, cwd)
    if findings:
        return _block("push blocked: these commits contain secrets",
                      sec.describe(findings) + "\nRewrite the commits without them (or allowlist a false positive) and push again.")
    from . import rules as R
    rs = R.load(cwd)
    if rs and ranges:
        pushed = set()
        for _, rng in ranges:
            pushed |= set(_names(_git(cwd, "log", "--format=", "--name-only", "-z", "--diff-filter=ACMRD", *rng)))
        msg = R.check_commit_paths(rs, sorted(pushed))
        if msg:
            return _block("push blocked by this repo's rules", msg + "\nRewrite the commits without them, or ask the user to change the rule.")
        if not os.environ.get("KCODER_SKIP_RULES"):
            msg = R.run_before(rs, R.BEFORE_PUSH, cwd)
            if msg:
                return _block("push blocked by this repo's rules", msg)
    if _policy(a.data_dir) == "push" and not os.environ.get("KCODER_SKIP_REVIEW"):
        from . import review
        unapproved = []
        parts = []
        for sha, rng in ranges:
            tree = _git(cwd, "rev-parse", f"{sha}^{{tree}}").strip()
            if review.is_approved(a.sid, a.data_dir, tree, cwd):
                continue
            unapproved.append(tree)
            subjects = [l for l in _git(cwd, "log", "--format=%h %s", *rng).splitlines() if l.strip()]
            stat = _git(cwd, "diff", "--shortstat", *([rng[0]] if len(rng) == 1 and ".." in rng[0] else [])).strip()
            parts.append(f"{len(subjects)} commit{'s' if len(subjects) != 1 else ''}" + (f" ({stat})" if stat else "") + ": " +
                         "; ".join(s[:70] for s in subjects[:4]) + (" …" if len(subjects) > 4 else ""))
        if unapproved:
            remote = (a.rest[0] if a.rest else "origin")
            return _gate(a, "push", unapproved, f"push to {remote}: " + " | ".join(parts)[:600])
    return 0


def main(argv: list | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m kcoder.hooks")
    p.add_argument("hook", choices=["pre-commit", "pre-push"])
    p.add_argument("--sid", required=True)
    p.add_argument("--data-dir", required=True)
    p.add_argument("--root", required=True)
    p.add_argument("--chain", default=None)
    p.add_argument("rest", nargs="*")
    a = p.parse_args(argv)
    os.environ["KCODER_DATA_DIR"] = a.data_dir     # before kcoder.paths is imported
    stdin_text = sys.stdin.read() if a.hook == "pre-push" and not sys.stdin.isatty() else ""
    try:
        code = pre_commit(a) if a.hook == "pre-commit" else pre_push(a, stdin_text)
    except Exception as exc:  # noqa: BLE001 - never let a hook crash silently
        print(f"\nkcoder: {a.hook} hook failed ({type(exc).__name__}: {exc}); refusing to continue\n", file=sys.stderr)
        return 1
    if code:
        return code
    chained = os.path.join(a.chain, a.hook) if a.chain else None
    if chained and os.path.isfile(chained) and os.access(chained, os.X_OK):
        r = subprocess.run([chained, *a.rest], input=stdin_text, text=True)
        return r.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
