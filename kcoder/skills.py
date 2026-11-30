"""Skills: custom agents kcoder hands to Claude Code.

A skill is one Markdown file with YAML-ish frontmatter (name, description,
alias, emoji...) and a prompt body, the format of the agency-agents
collection (see agents/ATTRIBUTION.md). kcoder bundles a marketing set
(kcoder/agents/*.md) and reads any folders named in config `skills.dirs`.
Every enabled skill goes to Claude Code on each turn as a custom agent
(`--agents <file>`), so a session can be asked "use the Reddit Community
Builder agent for this", and the app's `/reddit ...` style slash commands do
exactly that. Skills are on by default; `skills.off` in config.json lists
the ids turned off.
"""

from __future__ import annotations

import hashlib
import json
import os
import re

from . import config, paths

BUNDLED_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agents")
_FM = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.S)


def _frontmatter(text: str) -> tuple[dict, str]:
    m = _FM.match(text)
    if not m:
        return {}, text
    fields = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t", "-")):
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip().strip('"').strip("'")
    return fields, text[m.end():]


def _cfg() -> dict:
    c = config.load().get("skills")
    return c if isinstance(c, dict) else {}


def dirs() -> list:
    out = [BUNDLED_DIR]
    for d in _cfg().get("dirs") or []:
        p = os.path.expanduser(str(d))
        if os.path.isdir(p) and p not in out:
            out.append(p)
    return out


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def list_skills(with_prompt: bool = False) -> list:
    """Every skill found, bundled first, with its enabled flag."""
    off = set(_cfg().get("off") or [])
    seen = set()
    out = []
    for d in dirs():
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for fn in names:
            if not fn.endswith(".md") or fn.upper().startswith(("README", "ATTRIBUTION", "LICENSE")):
                continue
            path = os.path.join(d, fn)
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            fields, body = _frontmatter(text)
            if not fields.get("name"):
                continue
            sid = fn[:-3] if d == BUNDLED_DIR else _slug(fields["name"])
            if sid in seen:
                continue
            seen.add(sid)
            alias = _slug(fields.get("alias") or "") or None
            item = {"id": sid, "name": fields["name"], "description": fields.get("description", ""), "emoji": fields.get("emoji", ""),
                    "vibe": fields.get("vibe", ""), "alias": alias, "enabled": sid not in off, "path": path, "bundled": d == BUNDLED_DIR,
                    "source": fields.get("source", "")}
            if with_prompt:
                item["prompt"] = body.strip()
            out.append(item)
    return out


def set_enabled(sid: str, on: bool) -> list:
    ids = {s["id"] for s in list_skills()}
    if sid not in ids:
        raise KeyError(sid)
    c = dict(_cfg())
    off = [x for x in (c.get("off") or []) if x in ids and x != sid]
    if not on:
        off.append(sid)
    c["off"] = sorted(off)
    config.save({"skills": c})
    return list_skills()


def add_dir(path: str) -> list:
    p = os.path.expanduser(path)
    if not os.path.isdir(p):
        raise FileNotFoundError(p)
    c = dict(_cfg())
    ds = [d for d in (c.get("dirs") or []) if d]
    if p not in ds:
        ds.append(p)
    c["dirs"] = ds
    config.save({"skills": c})
    return list_skills()


def agents_file() -> str | None:
    """Write the enabled skills as Claude Code's `--agents` JSON and return the
    path, or None when nothing is enabled. The file is named by its content
    hash, so a changed set gives a new path (the provider's process key
    changes with its arguments, and a fresh Claude Code process picks it up),
    and an unchanged one costs nothing but a stat."""
    agents = {}
    for s in list_skills(with_prompt=True):
        if s["enabled"] and s.get("prompt"):
            agents[s["id"]] = {"description": s["description"] or s["name"], "prompt": f"You are the {s['name']}.\n\n{s['prompt']}"}
    if not agents:
        return None
    data = json.dumps(agents, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]
    d = os.path.join(paths.DATA_DIR, "agents")
    path = os.path.join(d, f"agents-{digest}.json")
    if os.path.exists(path):
        return path
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
    os.replace(tmp, path)
    for fn in os.listdir(d):      # older sets: Claude Code read them at start, nothing needs them now
        if fn.startswith("agents-") and fn.endswith(".json") and fn != os.path.basename(path):
            try:
                os.remove(os.path.join(d, fn))
            except OSError:
                pass
    return path


def use_text(skill: dict, ask: str) -> str:
    """The message a `/reddit <ask>` style command sends: Claude Code runs the named custom agent."""
    ask = (ask or "").strip()
    return (f"Use the \"{skill['name']}\" agent (one of your custom agents) for this: {ask}" if ask
            else f"Use the \"{skill['name']}\" agent (one of your custom agents): read this project's CLAUDE.md and README, then propose what you would do first for it and ask me what to go deeper on.")
