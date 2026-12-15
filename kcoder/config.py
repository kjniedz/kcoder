"""User-editable settings: ~/.config/kcoder/config.json

    {
      "banner": true,              // show the big banner on launch
      "animation": true,           // animated banner reveal (also off when
                                   //   not a TTY or reduce-motion is on)
      "taglines": ["...", "..."],  // one is picked at random under the credit
      "pricing": {"model": {"input": $/M, "output": $/M}}
    }

Credentials stay in credentials.json; nothing secret lives here.
"""

from __future__ import annotations

import json
import os

from . import pricing
from .paths import CONFIG_DIR

CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULT_TAGLINES = [
    "ten agents, one keyboard.",
    "ship it before the coffee cools.",
    "the factory floor is quiet. that's the point.",
    "parallel by default.",
    "reads the code so you don't have to. mostly.",
    "less typing, more shipping.",
    "every session earns its keep.",
    "built in the mountains, runs anywhere.",
    "your turn to approve, its turn to build.",
    "small commits, big days.",
]

DEFAULTS = {
    "banner": True,
    "animation": True,
    "taglines": DEFAULT_TAGLINES,
    "pricing": {},
    "daily_cap_usd": 0,        # 0 = no cap; sessions pause when today's spend reaches it
    "compact_at": 150000,      # compact history when the last prompt reached this many tokens
    "handoff": True,           # at that point: write the handoff summary and continue in a fresh session (False: compact in place)
    "worktrees": True,         # every session in a git repo gets its own worktree + branch
    "review_required": "push", # push | commit | none - when the changes view must have approved the work
    "max_concurrent": 3,       # task queue: how many sessions it keeps running at once
    "routing": {"enabled": True, "tiers": {}},   # model "auto": cheaper model for small turns, stronger for large ones
    "fallback": {"enabled": True, "order": []},  # next provider on rate limit / outage; never from the Claude plan to a paid API
    "preview_idle_minutes": 20,   # stop a session's dev server after this long idle
    "pr_screenshots": True,       # attach desktop + mobile screenshots to PRs of web projects
    "ci_autofix": True,           # a red check on a session's PR sends the failing log to that session to fix (the push lands in review)
    "default_trust": "auto",   # auto | write | read | none | dry - what new sessions run without asking (dry = plan only)
    "projects_dir": "~/kcoder-projects",   # where GitHub repos are cloned
    "auto_publish": False,
    "connector_approvals": True,   # connector reads run by themselves; sends and changes wait for approval     # opt in: new sessions on local folders with no GitHub remote get a private repo created + pushed
    "commit_email": "noreply",  # noreply | public - which email of the signed-in GitHub account commits use
    "ai_trailer": "",          # extra trailer for commits kcoder makes (e.g. "Co-Authored-By: ..."); empty = none
    "templates": [],           # session templates: {id, name, cwd, provider, model, trust, task, queue, worktree}
    "plan_price_usd": 200,     # what the Claude plan costs per month; the "paid for itself" badges compare API-equivalent usage against it
    # weekly plan limit meter: Claude Code's own numbers when it reports them; otherwise an estimate from
    # token history against limit_tokens (0 = no estimate), with the window resetting on reset_weekday
    # (0 = Monday) at reset_hour local time. shift: route small turns to the cheap tier when the
    # forecast says the limit runs out before the reset (off by default; always shown when active).
    "quota": {"limit_tokens": 0, "reset_weekday": 0, "reset_hour": 0, "shift": True},
    "skills": {"off": [], "dirs": []},   # custom agents handed to Claude Code (kcoder/agents + these folders); ids turned off
    "keep_awake": "off",       # hold the Mac awake with the lid closed (awake.py): off | plugged (on AC only) | always (on battery too, down to 20%)
    "effort": "medium",        # Claude Code --effort on every turn: default (its own) | low | medium | high | xhigh | max
    # the header's conditions accent: fresh snow at a fixed place (Alta), bitcoin's day, the full moon;
    # one master switch and one per condition (see conditions.py)
    "conditions": {"enabled": True, "snow": True, "btc": True, "moon": True,
                   "place": {"name": "Alta", "lat": 40.5884, "lon": -111.6386}},
}

_cache: dict | None = None


def load(create: bool = True) -> dict:
    """Read the config, writing the defaults file the first time so the
    user has something to edit."""
    global _cache
    if _cache is not None:
        return _cache
    data = {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except FileNotFoundError:
        if create:
            try:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                    json.dump(DEFAULTS, f, indent=2)
                    f.write("\n")
            except OSError:
                pass
    except json.JSONDecodeError:
        data = {}
    merged = dict(DEFAULTS)
    merged.update(data)
    if not isinstance(merged.get("taglines"), list) or not merged["taglines"]:
        merged["taglines"] = DEFAULT_TAGLINES
    pricing.set_overrides(merged.get("pricing") or {})
    _cache = merged
    return merged


def save(updates: dict) -> dict:
    """Merge `updates` into the config file (keeps unknown keys)."""
    global _cache
    data = {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except FileNotFoundError:
        pass
    except (json.JSONDecodeError, UnicodeDecodeError):
        # a hand edit left the file unreadable: the settings in it are kept beside it, not written over
        try:
            os.replace(CONFIG_PATH, CONFIG_PATH + ".unreadable")
        except OSError:
            pass
        data = {}
    data.update(updates)
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"       # written whole, then swapped in: a crash mid-write cannot leave half a file
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)
    _cache = None
    return load()
