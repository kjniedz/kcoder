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
    "hold_claude": True,       # a session's claude process runs under a keeper (holder.py) so background work outlives a kcoderd restart
    "account_switch": False,   # at a plan limit, move the session to another of the user's Claude accounts that is free (off: wait for the reset)
    "worktrees": True,         # every session in a git repo gets its own worktree + branch
    "review_required": "push", # push | commit | none - when the changes view must have approved the work
    "max_concurrent": 3,       # task queue: how many sessions it keeps running at once
    "routing": {"enabled": True, "tiers": {}},   # model "auto": cheaper model for small turns, stronger for large ones
    "fallback": {"enabled": True, "order": []},  # next provider on rate limit / outage; never from the Claude plan to a paid API
    "preview_idle_minutes": 20,   # stop a session's dev server after this long idle
    "pr_screenshots": True,       # attach desktop + mobile screenshots to PRs of web projects
    "storage_keep_days": 0,       # delete archived chats last used more than this many days ago (0 = keep them for ever)
    "wake_for_routines": False,   # the Mac is woken a minute before a routine is due and held awake while it runs (awake.py)
    "agent_fallback": False,      # when a plan reaches its limit, go on with another agent program the owner is signed in to (agents.py)
    "auto_check": True,           # kcoder runs the project's own check (proof.py) when work lands in review or a push waits for approval
    "ci_autofix": True,           # a red check on a session's PR sends the failing log to that session to fix (the push lands in review)
    "default_trust": "write",  # auto | write | read | none | dry - what new sessions run without asking (dry = plan only); auto never asks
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
    # the extras, off on a new install and turned on in settings. fun: the fun tab (the token mine and
    # the arcade). conditions: the header's accent (fresh snow at the nearest mountain, bitcoin's day,
    # the full moon), which reads public weather, price and IP-location services; one master switch
    # and one per condition (see conditions.py)
    "fun": False,
    # the look a window starts in until someone picks one under customize: rounded (Poppins, soft
    # corners), classic (monospace, square) or montserrat. An install from before this keeps classic.
    "style": "rounded",
    "conditions": {"enabled": False, "snow": True, "btc": True, "moon": True,
                   "place": {"name": "Alta", "lat": 40.5884, "lon": -111.6386}},
}

# what these settings were before they changed for new installs. A config file written before the
# change does not name them, and that install keeps what it had (see _keep_legacy).
_LEGACY = {"default_trust": "auto", "fun": True, "style": "classic", "auto_check": False}


def _keep_legacy(data: dict) -> dict:
    """The settings an install from before the new defaults must have written down so that nothing
    changes for it: trust auto, the fun tab on, the classic look, conditions on. Returns only what is missing."""
    add = {k: v for k, v in _LEGACY.items() if k not in data}
    cond = data.get("conditions")
    if not isinstance(cond, dict):
        add["conditions"] = dict(DEFAULTS["conditions"], enabled=True)
    elif "enabled" not in cond:
        add["conditions"] = dict(cond, enabled=True)
    return add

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
        legacy = _keep_legacy(data)
        if legacy:
            data.update(legacy)
            try:
                _write(data)
            except OSError:
                pass
    except FileNotFoundError:
        if create:
            try:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                    json.dump(DEFAULTS, f, indent=2)
                    f.write("\n")
            except OSError:
                pass
    except (json.JSONDecodeError, UnicodeDecodeError):
        data = _keep_legacy({})      # an existing install whose file cannot be read: as it was, nothing written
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
        # a new install saving before anything read the config: name the new defaults, so the next read
        # does not take the file for one from before them
        data = {"default_trust": DEFAULTS["default_trust"], "fun": DEFAULTS["fun"], "conditions": dict(DEFAULTS["conditions"])}
    except (json.JSONDecodeError, UnicodeDecodeError):
        # a hand edit left the file unreadable: the settings in it are kept beside it, not written over
        try:
            os.replace(CONFIG_PATH, CONFIG_PATH + ".unreadable")
        except OSError:
            pass
        data = {}
        data = _keep_legacy({})
    data.update(updates)
    _write(data)
    _cache = None
    return load()


def _write(data: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"       # written whole, then swapped in: a crash mid-write cannot leave half a file
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)
