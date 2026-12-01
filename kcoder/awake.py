"""Keep the Mac awake with the lid closed, so kcoder stays reachable from the phone.

A MacBook goes to sleep when its lid closes ("Clamshell Sleep" in `pmset -g log`),
and an asleep Mac runs nothing: kcoderd stops, the relay tunnel drops and the phone
says the Mac is offline. The only switch macOS has that holds a closed laptop awake
without an external display is `pmset -a disablesleep 1`, and pmset needs root.

So turning this on installs one sudoers rule, once, behind the Mac's own admin
password prompt: it lets this user run exactly `/usr/bin/pmset -a disablesleep 0`
and `... 1` without a password, nothing else. kcoderd then holds the setting while
the mode asks for it (config keep_awake: off | plugged | always) and lets go when it
does not: on battery for "plugged", below FLOOR percent for "always", when kcoderd
stops. A small guard process puts sleep back if kcoderd dies without stopping, so a
crash never leaves the Mac unable to sleep. A disablesleep someone set by hand is
left alone.

<data dir>/awake.json: {"held": bool, "guard": pid}
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import signal
import subprocess
import sys

from . import paths

log = logging.getLogger("kcoderd")
MODES = ("off", "plugged", "always")
FLOOR = 20                      # "always" lets the Mac sleep below this battery percentage
STATE_PATH = os.path.join(paths.DATA_DIR, "awake.json")
PMSET = os.environ.get("KCODER_FAKE_PMSET") or "/usr/bin/pmset"
SUDOERS = os.environ.get("KCODER_FAKE_SUDOERS") or "/etc/sudoers.d/kcoder-awake"
_FAKE = bool(os.environ.get("KCODER_FAKE_PMSET"))   # tests: no sudo, no admin prompt


class AwakeError(Exception):
    pass


def supported() -> bool:
    return _FAKE or (sys.platform == "darwin" and os.path.exists(PMSET))


def _user() -> str:
    import pwd  # noqa: PLC0415
    name = pwd.getpwuid(os.getuid()).pw_name
    if not re.match(r"^[A-Za-z0-9._-]+$", name):
        raise AwakeError(f"the user name {name!r} cannot go in a sudoers rule")
    return name


def _cmd(on: bool) -> list[str]:
    c = [PMSET, "-a", "disablesleep", "1" if on else "0"]
    return c if _FAKE else ["/usr/bin/sudo", "-n"] + c


def helper_installed() -> bool:
    return os.path.exists(SUDOERS)


def _rule() -> str:
    return f"{_user()} ALL=(root) NOPASSWD: {PMSET} -a disablesleep 0, {PMSET} -a disablesleep 1\n"


def _admin(script: str, prompt: str) -> None:
    """Run a shell script as root behind the Mac's own password dialog."""
    osa = f"do shell script {json.dumps(script)} with prompt {json.dumps(prompt)} with administrator privileges"
    try:
        r = subprocess.run(["/usr/bin/osascript", "-e", osa], capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise AwakeError("the password prompt was left open; try again")
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip()
        if "-128" in err or "canceled" in err.lower() or "cancelled" in err.lower():
            raise AwakeError("the password prompt was cancelled, so nothing changed")
        raise AwakeError(f"could not install the rule: {err[:300]}")


def install_helper() -> None:
    if not supported():
        raise AwakeError("keeping the lid closed awake works on a Mac only")
    rule = _rule()
    if _FAKE:
        with open(SUDOERS, "w", encoding="utf-8") as f:
            f.write(rule)
        return
    q = shlex.quote
    script = ("set -e; f=$(/usr/bin/mktemp /tmp/kcoder-awake.XXXXXX); "
              f"/usr/bin/printf '%s' {q(rule)} > \"$f\"; "
              "/usr/sbin/visudo -cf \"$f\" >/dev/null; /usr/sbin/chown root:wheel \"$f\"; /bin/chmod 0440 \"$f\"; "
              f"/bin/mv -f \"$f\" {q(SUDOERS)}")
    _admin(script, "kcoder wants to keep this Mac awake with the lid closed. This lets it switch sleep off and on (pmset disablesleep) and nothing else.")
    if not helper_installed():
        raise AwakeError("the rule did not land in /etc/sudoers.d")


def remove_helper() -> None:
    release()
    if not helper_installed():
        return
    if _FAKE:
        os.remove(SUDOERS)
        return
    _admin(f"/bin/rm -f {shlex.quote(SUDOERS)}; {PMSET} -a disablesleep 0",
           "kcoder is removing its rule for keeping this Mac awake with the lid closed.")


def sleep_disabled() -> bool:
    """Whether macOS has sleep switched off now (by kcoder or by hand)."""
    try:
        out = subprocess.run([PMSET, "-g"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    m = re.search(r"^\s*SleepDisabled\s+(\d)", out, re.M)
    return bool(m and m.group(1) == "1")


def power() -> dict:
    """{"ac": bool, "pct": int | None, "battery": bool} from pmset -g batt."""
    try:
        out = subprocess.run([PMSET, "-g", "batt"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {"ac": True, "pct": None, "battery": False}
    m = re.search(r"(\d+)%", out)
    return {"ac": "AC Power" in out, "pct": int(m.group(1)) if m else None, "battery": bool(m)}


def _load() -> dict:
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save(d: dict) -> None:
    os.makedirs(paths.DATA_DIR, exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f)


def _set(on: bool) -> None:
    try:
        r = subprocess.run(_cmd(on), capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AwakeError(f"pmset: {exc}")
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip()
        if "password" in msg.lower():
            raise AwakeError("the sudoers rule is missing or was changed: turn keep awake off and on again")
        raise AwakeError(f"pmset: {msg[:200] or 'exit ' + str(r.returncode)}")


def _kill_guard(state: dict) -> None:
    pid = int(state.get("guard") or 0)
    if pid > 0:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    state.pop("guard", None)


def _start_guard() -> int:
    """A detached shell that puts sleep back once this kcoderd is gone, however it went."""
    back = " ".join(shlex.quote(c) for c in _cmd(False))
    sh = f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 15; done; {back} >/dev/null 2>&1"
    p = subprocess.Popen(["/bin/sh", "-c", sh], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    return p.pid


def hold() -> None:
    state = _load()
    _set(True)
    _kill_guard(state)
    state["held"] = True
    state["guard"] = _start_guard()
    _save(state)


def release() -> None:
    """Let the Mac sleep again, if kcoder was the one holding it awake."""
    state = _load()
    _kill_guard(state)
    if state.get("held"):
        try:
            _set(False)
        except AwakeError as exc:
            log.warning("keep awake: could not let the Mac sleep again: %s", exc)
        state["held"] = False
    _save(state)


def held() -> bool:
    return bool(_load().get("held"))


def want(mode: str, pw: dict) -> tuple[bool, str]:
    """Whether the mode asks for the Mac to stay awake now, and why (or why not)."""
    if mode not in MODES or mode == "off":
        return False, "off"
    if pw.get("ac") or not pw.get("battery"):
        return True, "plugged in"
    if mode == "plugged":
        return False, "on battery: the Mac sleeps when the lid closes until it is plugged in"
    pct = pw.get("pct")
    if pct is not None and pct <= FLOOR:
        return False, f"battery at {pct}%: below {FLOOR}% the Mac is let sleep"
    return True, f"on battery ({pct}%)"


def tick(mode: str) -> dict:
    """Hold or release to match the mode; returns the status."""
    if not supported():
        return status(mode)
    pw = power()
    on, why = want(mode, pw)
    is_held = held()
    if on and helper_installed() and not (is_held and sleep_disabled()):
        hold()
    elif not on and is_held:
        release()
    return status(mode, pw, why)


def status(mode: str, pw: dict | None = None, why: str | None = None) -> dict:
    if not supported():
        return {"supported": False, "mode": mode, "held": False}
    pw = pw or power()
    if why is None:
        why = want(mode, pw)[1]
    return {"supported": True, "mode": mode if mode in MODES else "off", "helper": helper_installed(),
            "held": held() and sleep_disabled(), "sleep_disabled": sleep_disabled(), "why": why, "floor": FLOOR, **pw}
