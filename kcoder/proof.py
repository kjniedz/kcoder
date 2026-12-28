"""Proof: what stands behind a session's "done".

An agent that says "all tests pass" may have run them before its last edit,
or not at all. kcoder watches what a session actually runs and ties each
result to the exact files it ran on:

- a **check** is a test, build, lint or type-check command the session ran
  (its Bash tool or a kcoder job), with its exit status;
- every check is filed under the **tree** it ran on: git's hash of the whole
  working tree, tracked and untracked, so an edit made by any means (an
  editor tool, sed, a generator) makes it a different tree;
- kcoder can run the project's check itself (`own`): the command in
  `.kcoder/check`, or the one its manifests imply. That result does not
  depend on what the agent chose to run or to say.

The verdict for a session compares the tree it stands on now with the trees
its checks ran on:

    checked    a check passed on exactly these files
    failed     the last check on these files failed
    stale      checks ran, but the files changed afterwards
    none       files changed and nothing was run
    (nothing)  no file was changed: there is nothing to prove

and `claimed` marks a final reply that says it was tested when no passing
check stands behind these files. The same record answers a push: the git
hook names the trees being pushed, and a passing check on one of them is
shown with the request ("checks passed on what is being pushed").

session.meta["proof"]:
    {"tree", "dirty", "checks": [{"cmd", "kind", "ok", "exit", "ts", "tree", "own"}], "shots": n, "claim": bool, "ts"}
"""

from __future__ import annotations

import json
import os
import re
import time

MAX_CHECKS = 20
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "write_file", "edit_file"}
SHELL_TOOLS = {"Bash", "run_bash"}

# what counts as a check, by the command's words. Order matters: the first kind that matches names it.
_KINDS = [
    ("test", re.compile(r"(^|[\s;&|(/])(pytest|py\.test|unittest|tox|nox|jest|vitest|mocha|ava|playwright\s+test|cypress\s+run|rspec|phpunit|ctest|gotestsum|smoke_test\S*|"
                        r"(npm|pnpm|yarn|bun)\s+(run\s+)?(test|t)\b\S*|(npm|pnpm|yarn|bun)\s+run\s+\S*(test|e2e|spec)\S*|cargo\s+(test|nextest)|go\s+test|dotnet\s+test|"
                        r"mvn\s+(-\S+\s+)*(test|verify)|gradlew?\s+(-\S+\s+)*(test|check)|make\s+(-\S+\s+)*(test|check)\S*|swift\s+test|xcodebuild\s+.*\btest\b|deno\s+test|bun\s+test|mix\s+test|rake\s+(test|spec)|flutter\s+test|zig\s+build\s+test)\b")),
    ("types", re.compile(r"(^|[\s;&|(/])(tsc(\s|$)|mypy|pyright|flow\s+check|(npm|pnpm|yarn|bun)\s+run\s+\S*(typecheck|type-check|tsc)\S*|cargo\s+check|go\s+vet|svelte-check|vue-tsc)")),
    ("lint", re.compile(r"(^|[\s;&|(/])(eslint|ruff\s+(check|format\s+--check)|ruff\s|flake8|pylint|rubocop|golangci-lint|clippy|cargo\s+clippy|biome\s+(check|lint|ci)|stylelint|shellcheck|"
                        r"(npm|pnpm|yarn|bun)\s+run\s+\S*lint\S*|prettier\s+.*--check|node\s+--check|compileall|py_compile)")),
    ("build", re.compile(r"(^|[\s;&|(/])((npm|pnpm|yarn|bun)\s+run\s+\S*build\S*|(npm|pnpm|yarn)\s+build|cargo\s+build|go\s+build|make(\s+(all|build))?\s*$|make\s+build|vite\s+build|next\s+build|"
                         r"webpack|rollup\s+-c|esbuild|swift\s+build|xcodebuild\s+(?!.*\btest\b)|dotnet\s+build|mvn\s+(-\S+\s+)*(package|compile)|gradlew?\s+(-\S+\s+)*(build|assemble)|docker\s+build|node\s+build\.m?js)")),
]
_NOT_A_RUN = re.compile(r"^\s*(cat|less|head|tail|grep|rg|ls|echo|which|type|man|git\s+(log|diff|show|status|add|commit|blame)|sed\s+-n|open|code)\b")
_CLAIM = re.compile(r"\b(all\s+(the\s+)?(\d+\s+)?tests?\s+(now\s+)?pass|tests?\s+(all\s+)?(now\s+)?pass(es|ed|ing)?|test suite (passes|is green)|verified (that|it|the)|i(?:'ve| have)\s+(tested|verified|confirmed)|"
                    r"confirmed (that )?(it|the|this) works|builds? (successfully|cleanly|passes)|smoke test (passes|passed)|0 failures|everything (works|passes))\b", re.I)
_NO_CLAIM = re.compile(r"\b(not|n't|un)(\s+yet)?\s*(been\s+)?(tested|verified|run)|did not run|have not run|haven't run|could not run|couldn't run|untested|not verified\b", re.I)


def check_kind(cmd: str) -> str | None:
    """test | types | lint | build when the command runs a check, else None. A command that only reads
    (cat, grep, git log) is never one, whatever words it carries."""
    cmd = (cmd or "").strip()
    if not cmd:
        return None
    m = re.match(r"^\s*kcoder\s+job\s+run\b.*?--\s+(.*)$", cmd, re.S)
    if m:
        cmd = m.group(1)
    for part in re.split(r"&&|\|\||;|\n", cmd):
        part = re.sub(r"^\s*(cd\s+\S+|[A-Z_][A-Z0-9_]*=\S*|time|sudo|npx\s+(--\S+\s+)*|uv\s+run|poetry\s+run|pipenv\s+run|python3?\s+-m|bundle\s+exec|env)\s+", " ", part.split("|")[0])
        part = re.sub(r"^\s*([A-Z_][A-Z0-9_]*=\S*\s+)+", " ", part)
        if _NOT_A_RUN.match(part):
            continue
        for kind, rx in _KINDS:
            if rx.search(part):
                return kind
    return None


def is_job_launch(cmd: str) -> bool:
    return bool(re.match(r"^\s*kcoder\s+job\s+run\b", cmd or ""))


def claims_tested(text: str) -> bool:
    """Does a final reply say the work was tested or verified?"""
    text = text or ""
    return bool(_CLAIM.search(text)) and not _NO_CLAIM.search(text)


def detect_check(root: str) -> str | None:
    """The command that checks this project: its own `.kcoder/check` (first line that is not a comment), else
    what its manifests imply. None when nothing can be told."""
    own = os.path.join(root, ".kcoder", "check")
    try:
        with open(own, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    has = lambda f: os.path.exists(os.path.join(root, f))      # noqa: E731
    if has("package.json"):
        try:
            with open(os.path.join(root, "package.json"), "r", encoding="utf-8") as f:
                scripts = (json.load(f) or {}).get("scripts") or {}
        except (OSError, ValueError, AttributeError):
            scripts = {}
        test = str(scripts.get("test") or "")
        if test and "no test specified" not in test:
            pm = "pnpm" if has("pnpm-lock.yaml") else "yarn" if has("yarn.lock") else "bun" if has("bun.lockb") or has("bun.lock") else "npm"
            return f"{pm} test"
    if has("Cargo.toml"):
        return "cargo test"
    if has("go.mod"):
        return "go test ./..."
    if has("pytest.ini") or has("conftest.py") or has("tox.ini") or os.path.isdir(os.path.join(root, "tests")) and (has("pyproject.toml") or has("setup.py") or has("requirements.txt")):
        return "python3 -m pytest -q"
    try:
        with open(os.path.join(root, "Makefile"), "r", encoding="utf-8") as f:
            if re.search(r"^test:", f.read(200_000), re.M):
                return "make test"
    except OSError:
        pass
    return None


def blank() -> dict:
    return {"tree": None, "dirty": False, "checks": [], "shots": 0, "claim": False, "ts": None}


def record(meta: dict) -> dict:
    p = meta.get("proof")
    if not isinstance(p, dict):
        p = meta["proof"] = blank()
    p.setdefault("checks", [])
    return p


def add_check(meta: dict, cmd: str, ok: bool, tree: str | None, kind: str | None = None, exit_code: int | None = None, own: bool = False) -> dict:
    p = record(meta)
    c = {"cmd": re.sub(r"\s+", " ", (cmd or "").strip())[:200], "kind": kind or check_kind(cmd) or "test", "ok": bool(ok), "exit": exit_code, "ts": time.time(), "tree": tree, "own": bool(own)}
    p["checks"] = (p["checks"] + [c])[-MAX_CHECKS:]
    return c


def note_edit(meta: dict) -> None:
    record(meta)["dirty"] = True


def note_shot(meta: dict) -> None:
    p = record(meta)
    p["shots"] = int(p.get("shots") or 0) + 1


def stand(meta: dict, tree: str | None, changed: bool, last_text: str = "") -> dict:
    """At the end of a turn: where the session stands. `tree` is the working tree now (None outside git),
    `changed` whether the session's files differ from where it started."""
    p = record(meta)
    p.update(tree=tree, dirty=bool(changed), ts=time.time())
    p["claim"] = claims_tested(last_text)
    return p


def verdict(meta: dict, trees: list | None = None) -> dict | None:
    """{"state", "text", "check", "claim", "shots"} for the page, or None when there is nothing to prove.
    With `trees` (a push): judged against what is being pushed instead of the working tree."""
    p = meta.get("proof")
    if not isinstance(p, dict):
        return None
    checks = [c for c in p.get("checks") or [] if isinstance(c, dict)]
    now = set(t for t in (trees or [p.get("tree")]) if t)
    if not trees and not p.get("dirty") and not checks:
        return None
    here = [c for c in checks if c.get("tree") and c["tree"] in now] if now else []
    what = "what is being pushed" if trees else "these files"
    name = lambda c: f"`{c['cmd'][:80]}`" + (" (run by kcoder)" if c.get("own") else "")      # noqa: E731
    last = here[-1] if here else None
    if last is not None and last["ok"] and not any(not c["ok"] and c["kind"] == last["kind"] and c["ts"] > last["ts"] for c in here):
        state, text = "checked", f"{name(last)} passed on exactly {what}"
        others = sorted({c["kind"] for c in here if c["ok"]} - {last["kind"]})
        if others:
            text += f" (also: {', '.join(others)})"
    elif last is not None:
        state, text = "failed", f"{name(last)} failed on {what}, and nothing passed since"
    elif checks:
        c = checks[-1]
        state, text = "stale", f"{name(c)} {'passed' if c['ok'] else 'failed'} earlier, but the files changed after it ran"
    else:
        state, text = "none", "files changed and no test, build or lint was run"
    claim = bool(p.get("claim")) and state != "checked"
    if claim:
        text += ". The reply says it was tested"
    return {"state": state, "text": text, "check": last or (checks[-1] if checks else None), "claim": claim, "shots": int(p.get("shots") or 0), "ts": p.get("ts")}
