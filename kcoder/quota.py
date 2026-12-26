"""The weekly plan limit meter: how much of the week's Claude plan allowance is
used, when it resets, the pace, and a forecast of when it runs out.

Two sources, labelled so the app always says which one it is:

- "provider": Claude Code reports the seven-day utilization and reset time
  with every request (rate_limit_event, see providers.plan_usage). This is
  the real number.
- "estimate": no report yet (or none since the window reset): tokens on the
  plan since the window started, against a weekly token limit the user set
  in Settings (config quota.limit_tokens), with the window resetting on
  quota.reset_weekday (0 = Monday) at quota.reset_hour local time.

Pace: used / elapsed. The forecast is linear: at this pace the limit is hit
at window_start + elapsed / utilization. It is marked reliable once six
hours of the window have passed or a fifth of the limit is used.

Quota shift (config quota.shift, on by default): while the forecast says
the limit runs out before the reset, small turns in sessions pinned to the
provider's large tier, or on the plan default, go to the small tier instead
(shift_model). The status bar shows it whenever it is active.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import time

from . import paths, routing

WEEK = 7 * 86400
WARN_LEVELS = (0.75, 0.9)
WARN_PATH = os.path.join(paths.DATA_DIR, "quota-warned.json")
_cache: dict = {}            # account (None: the default one) -> {"at", "status", "key"}
STATUS_TTL = 15.0


def _cfg(cfg: dict | None) -> dict:
    if cfg is None:
        from . import config
        cfg = config.load()
    q = cfg.get("quota") or {}
    try:
        limit = max(0, int(q.get("limit_tokens") or 0))
    except (TypeError, ValueError):
        limit = 0
    try:
        wd = int(q.get("reset_weekday") or 0) % 7
    except (TypeError, ValueError):
        wd = 0
    try:
        hr = max(0, min(23, int(q.get("reset_hour") or 0)))
    except (TypeError, ValueError):
        hr = 0
    return {"limit_tokens": limit, "reset_weekday": wd, "reset_hour": hr, "shift": q.get("shift") is not False}


def estimate_window(cfg: dict | None = None, now: float | None = None) -> tuple[float, float]:
    """(start, end) of the current week as the user defined it."""
    q = _cfg(cfg)
    d = dt.datetime.fromtimestamp(now or time.time())
    base = d.replace(hour=q["reset_hour"], minute=0, second=0, microsecond=0)
    start = base - dt.timedelta(days=(d.weekday() - q["reset_weekday"]) % 7)
    if start > d:
        start -= dt.timedelta(days=7)
    return start.timestamp(), (start + dt.timedelta(days=7)).timestamp()


def _plan_rows_since(start: float, account: str | None = None) -> list:
    """Plan turns since `start` on that Claude account (rows from before accounts carry none: the default one)."""
    from . import stats
    return [r for r in stats.usage_rows() if r.get("plan") and float(r.get("ts") or 0) >= start and (r.get("account") or None) == account]


def _daily(rows: list, start: float, end: float, now: float) -> list:
    from . import stats
    per: dict = {}
    for r in rows:
        d = r.get("date") or stats.local_date(float(r.get("ts") or 0))
        per[d] = per.get(d, 0) + int(r.get("input") or 0) + int(r.get("output") or 0)
    out = []
    day = dt.datetime.fromtimestamp(start).date()
    last = dt.datetime.fromtimestamp(min(end, now)).date()
    while day <= last:
        key = day.isoformat()
        out.append({"date": key, "tokens": per.get(key, 0)})
        day += dt.timedelta(days=1)
    return out


def status(cfg: dict | None = None, now: float | None = None, fresh: bool = False, account: str | None = None) -> dict:
    """Everything the meter shows, for one Claude account (None: the default one). Cached for a few
    seconds; `fresh` recomputes."""
    from . import accounts
    account = accounts.normalize(account)
    now = now or time.time()
    key = json.dumps(_cfg(cfg), sort_keys=True)
    hit = _cache.get(account)
    if not fresh and hit and hit["key"] == key and now - hit["at"] < STATUS_TTL:
        return dict(hit["status"])
    out = compute(cfg, now, account)
    _cache[account] = {"at": now, "status": out, "key": key}
    return dict(out)


def invalidate() -> None:
    _cache.clear()


FABLE = "seven_day_overage_included"     # Claude Code's name for the weekly Fable window


def _tokens(rows: list) -> int:
    return sum(int(r.get("input") or 0) + int(r.get("output") or 0) for r in rows)


def _forecast(start: float, end: float, util: float, now: float) -> dict:
    """Pace and forecast of one window: elapsed fraction, level, when the limit is hit at this pace."""
    total = max(1.0, end - start)
    elapsed = max(60.0, min(total, now - start))
    out = {"elapsed_fraction": elapsed / total,
           "level": "full" if util >= 1 else "warn90" if util >= 0.9 else "warn75" if util >= 0.75 else "ok",
           "forecast_reliable": elapsed >= 6 * 3600 or util >= 0.2}
    if util > 0:
        hit = start + elapsed / util
        out.update(forecast_hit=hit, projected_at_reset=util * total / elapsed, on_track=hit >= end)
    else:
        out["on_track"] = True
    return out


def compute(cfg: dict | None = None, now: float | None = None, account: str | None = None) -> dict:
    """The meter follows the weekly Fable limit while Claude Code reports one, with
    the all-models week alongside (`week`); otherwise the all-models week, or an
    estimate. Quota shift always goes by the all-models week: a cheaper model
    saves that limit, not Fable's."""
    from .providers import plan_usage, _LIMIT_LABEL
    from .stats import normalize_model
    now = now or time.time()
    q = _cfg(cfg)
    out: dict = {"source": "none", "limit": "seven_day", "label": "weekly limit", "shift_enabled": q["shift"], "shift_active": False,
                 "limit_tokens": q["limit_tokens"], "reset_weekday": q["reset_weekday"], "reset_hour": q["reset_hour"], "now": now,
                 "account": account or "default"}
    try:
        usage = plan_usage(account)
    except Exception:  # noqa: BLE001
        usage = []
    live = {u.get("limit"): u for u in usage if not u.get("stale") and u.get("resets_at")}
    week, fable = live.get("seven_day"), live.get(FABLE)
    short = next((u for u in usage if u.get("limit") == "five_hour" and not u.get("stale")), None)
    if short:
        out["five_hour"] = {"utilization": float(short.get("utilization") or 0.0), "resets_at": short.get("resets_at"), "seen": short.get("seen")}
    est_start, est_end = estimate_window(cfg, now)
    prov = fable or week
    if prov:
        end = float(prov["resets_at"])
        start = end - WEEK
        util = max(0.0, min(1.0, float(prov.get("utilization") or 0.0)))
        rows = _plan_rows_since(start, account)
        if prov is fable:
            rows = [r for r in rows if normalize_model(r.get("model")) == "fable"]
            out.update(limit=FABLE, label=_LIMIT_LABEL.get(FABLE, "weekly Fable limit"))
        out.update(source="provider", utilization=util, window_start=start, resets_at=end, seen=prov.get("seen"), used_tokens=_tokens(rows),
                   source_label="from Claude Code's rate-limit reports, updated on every turn")
    elif q["limit_tokens"] > 0:
        start, end = est_start, est_end
        rows = _plan_rows_since(start, account)
        used = _tokens(rows)
        out.update(source="estimate", utilization=used / q["limit_tokens"], window_start=start, resets_at=end, used_tokens=used,
                   source_label=f"estimated from token history against your limit of {q['limit_tokens']:,} tokens a week (Settings)")
    else:
        rows = _plan_rows_since(est_start, account)
        out.update(window_start=est_start, resets_at=est_end, used_tokens=_tokens(rows),
                   source_label="no report from Claude Code yet; set a weekly token limit in Settings for an estimate")
        out["daily"] = _daily(rows, est_start, est_end, now)
        return out
    start, end, util = out["window_start"], out["resets_at"], out["utilization"]
    out["daily"] = _daily(rows, start, end, now)
    out.update(_forecast(start, end, util, now))
    shift_by = out
    if prov is fable and week:
        wend = float(week["resets_at"])
        wutil = max(0.0, min(1.0, float(week.get("utilization") or 0.0)))
        shift_by = {"utilization": wutil, "resets_at": wend, "seen": week.get("seen"), **_forecast(wend - WEEK, wend, wutil, now)}
        out["week"] = shift_by
    if prov is fable and not week:
        return out
    out["shift_active"] = bool(q["shift"] and shift_by["forecast_reliable"] and shift_by["utilization"] < 1 and not shift_by["on_track"])
    return out


def _load_warned() -> dict:
    try:
        with open(WARN_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def check_warnings(st: dict | None = None) -> str | None:
    """Once per window per threshold (75%, 90%): the warning text, else None."""
    from .providers import _when
    st = st or status()
    if st.get("source") == "none" or st.get("utilization") is None:
        return None
    acct = st.get("account") if st.get("account") not in (None, "default") else ""
    mine = f"{acct}|" if acct else ""       # each account is warned on its own; the default one keeps the old key
    key = mine + f"{st['source']}:{int(st['window_start'])}" + (":fable" if st.get("limit") == FABLE else "")
    data = _load_warned()
    done = set(float(x) for x in data.get(key) or [])
    util = float(st["utilization"])
    hit = None
    for level in sorted(WARN_LEVELS, reverse=True):
        if util >= level and level not in done:
            hit = level
            break
    if hit is None:
        return None
    done.update(l for l in WARN_LEVELS if l <= hit)
    try:
        paths.ensure_data_dir()
        with open(WARN_PATH + ".tmp", "w", encoding="utf-8") as f:
            keep = {k: v for k, v in data.items() if (k.partition("|")[0] if "|" in k else "") != acct}   # the other accounts' windows
            json.dump({**keep, key: sorted(done)}, f)
        os.replace(WARN_PATH + ".tmp", WARN_PATH)
    except OSError:
        pass
    pct = int(round(util * 100))
    msg = f"{(st.get('label') or 'weekly plan limit').capitalize()} at {pct}% (resets {_when(st.get('resets_at'))})."
    if st.get("forecast_hit") and not st.get("on_track"):
        msg += f" At this pace you hit it {_when(st['forecast_hit'])}."
    elif st.get("projected_at_reset") is not None:
        msg += f" On pace for about {int(round(min(1.0, st['projected_at_reset']) * 100))}% at the reset."
    if st.get("shift_active"):
        msg += " Small turns are going to the cheaper model."
    return msg


def shift_model(provider, model: str, text: str, context_tokens: int, cfg: dict | None = None, account: str | None = None) -> str | None:
    """The cheaper model a pinned turn should use while the quota shift is
    active on the session's Claude account, or None to leave it alone."""
    st = status(cfg, account=account)
    if not st.get("shift_active"):
        return None
    tiers = routing.tiers_for(provider, cfg)
    small, large = tiers.get("small"), tiers.get("large")
    if not small or not large or model == small:
        return None
    from .providers import model_family
    same = model in (large, routing.PLAN_DEFAULT) or (provider.kind in ("claude", "anthropic") and model_family(model) == model_family(large) and model_family(model) != "other")
    if not same:
        return None
    if routing.classify(text, context_tokens) != "small":
        return None
    return small
