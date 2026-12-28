"""kcoderd as a service on Linux: a systemd user unit, so it starts at boot and stays up with nobody logged in.

This is how kcoder runs on an always-on machine (a home server, a VPS, a spare
laptop): `kcoder daemon install` writes the unit and starts it, `kcoder phone on`
pairs a phone from the terminal, and from then on routines, hooks and the phone
work whether or not any other computer is awake. On a Mac the login item
(app.py) does the same job.

A user service stops when the user logs out unless lingering is on
(`loginctl enable-linger`), so install turns that on too, or says how.
"""

from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys

from . import paths

UNIT = "kcoderd.service"
UNIT_DIR = os.environ.get("KCODER_SYSTEMD_DIR") or os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "systemd", "user")
UNIT_PATH = os.path.join(UNIT_DIR, UNIT)
SYSTEMCTL = os.environ.get("KCODER_FAKE_SYSTEMCTL") or "systemctl"
LOGINCTL = os.environ.get("KCODER_FAKE_LOGINCTL") or "loginctl"


class ServiceError(Exception):
    pass


def supported() -> bool:
    return bool(os.environ.get("KCODER_FAKE_SYSTEMCTL")) or (sys.platform.startswith("linux") and shutil.which("systemctl") is not None)


def installed() -> bool:
    return os.path.isfile(UNIT_PATH)


def unit_text() -> str:
    from . import app as appmod
    try:
        path = appmod.full_path()
    except Exception:  # noqa: BLE001
        path = os.environ.get("PATH", "")
    env = [f'Environment="PATH={path}"', f'Environment="HOME={os.path.expanduser("~")}"', f'Environment="LANG={os.environ.get("LANG") or "C.UTF-8"}"']
    for k in ("KCODER_DATA_DIR", "KCODER_PORT", "XDG_CONFIG_HOME"):      # an install that lives somewhere else keeps living there
        if os.environ.get(k):
            env.append(f'Environment="{k}={os.environ[k]}"')
    return ("[Unit]\nDescription=kcoder daemon (kcoderd)\nAfter=network-online.target\nWants=network-online.target\n\n"
            "[Service]\nType=simple\n"
            f"ExecStart={sys.executable} -P -m kcoder.daemon --log-file {paths.DAEMON_LOG_PATH}\n"
            f"WorkingDirectory={os.path.expanduser('~')}\n" + "\n".join(env) + "\n"
            "Restart=on-failure\nRestartSec=3\nKillMode=process\n\n"      # KillMode=process: a claude kept for its background work outlives a restart
            "[Install]\nWantedBy=default.target\n")


def _ctl(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run([SYSTEMCTL, "--user", *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ServiceError(f"systemctl: {exc}") from None


def running() -> bool:
    return installed() and _ctl("is-active", "--quiet", UNIT).returncode == 0


def linger() -> tuple:
    """(on, the command to turn it on by hand)."""
    user = getpass.getuser()
    hint = f"sudo loginctl enable-linger {user}"
    try:
        r = subprocess.run([LOGINCTL, "show-user", user, "--property=Linger"], capture_output=True, text=True, timeout=20)
        if "Linger=yes" in (r.stdout or ""):
            return True, hint
        r = subprocess.run([LOGINCTL, "enable-linger", user], capture_output=True, text=True, timeout=20)
        return r.returncode == 0, hint
    except (OSError, subprocess.TimeoutExpired):
        return False, hint


def install() -> dict:
    """Write the unit, enable it and start it. The caller stops a daemon that is already running first."""
    if not supported():
        raise ServiceError("a service needs systemd (Linux); on a Mac `kcoder daemon install` adds the login item")
    os.makedirs(UNIT_DIR, exist_ok=True)
    paths.ensure_data_dir()
    with open(UNIT_PATH, "w", encoding="utf-8") as f:
        f.write(unit_text())
    r = _ctl("daemon-reload")
    if r.returncode != 0:
        raise ServiceError((r.stderr or r.stdout or "").strip()[:300] or "systemctl --user daemon-reload failed (is a user session running? try `loginctl enable-linger` first)")
    r = _ctl("enable", "--now", UNIT)
    if r.returncode != 0:
        raise ServiceError((r.stderr or r.stdout or "").strip()[:300] or "systemctl --user enable failed")
    on, hint = linger()
    return {"unit": UNIT_PATH, "linger": on, "linger_hint": hint}


def uninstall() -> bool:
    if not installed():
        return False
    _ctl("disable", "--now", UNIT)
    try:
        os.remove(UNIT_PATH)
    except OSError:
        pass
    _ctl("daemon-reload")
    return True


def stop() -> None:
    _ctl("stop", UNIT)


def start() -> None:
    r = _ctl("start", UNIT)
    if r.returncode != 0:
        raise ServiceError((r.stderr or r.stdout or "").strip()[:300] or "systemctl --user start failed")
