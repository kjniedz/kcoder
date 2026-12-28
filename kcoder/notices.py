"""Notification Center, kept quiet.

Everything kcoderd wants to put in the Mac's Notification Center goes through one
`Desk`, which holds three rules:

- the same notice (title and body) is posted once in ten minutes;
- after a post nothing else is posted for half a minute; what arrives meanwhile is
  held and posted as one notification when the half minute ends ("3 things need a
  look", with their titles);
- a kcoderd that is not the user's own (a data folder named with KCODER_DATA_DIR,
  which is how tests and demos run) posts nothing unless KCODER_NOTIFY=on says so,
  and KCODER_NOTIFY=off turns the Mac notifications off anywhere. The toasts in the
  app and the pushes to the phone are not affected.
"""

from __future__ import annotations

import os
import threading
import time

GAP_SECONDS = 30.0
SAME_SECONDS = 600.0


def allowed() -> bool:
    """Whether this process may post to the user's Notification Center at all."""
    said = (os.environ.get("KCODER_NOTIFY") or "").strip().lower()
    if said in ("off", "0", "no", "false"):
        return False
    if said in ("on", "1", "yes", "true"):
        return True
    return not os.environ.get("KCODER_DATA_DIR")


def fold(held: list) -> tuple:
    """Several held notices as one: (title, body)."""
    if len(held) == 1:
        return held[0]
    titles = []
    for title, _body in held:
        if title not in titles:
            titles.append(title)
    shown = titles[:3]
    more = len(titles) - len(shown)
    return (f"{len(held)} things need a look", " · ".join(shown) + (f" · and {more} more" if more > 0 else ""))


class Desk:
    def __init__(self, post, gap: float = GAP_SECONDS, same: float = SAME_SECONDS, clock=time.monotonic):
        self._post = post              # post(title, body): blocking, about a second
        self.gap, self.same, self._clock = gap, same, clock
        self._lock = threading.Lock()
        self._last = None              # when the last notification went out
        self._seen: dict = {}          # (title, body) -> when it was last taken
        self._held: list = []
        self._timer = None

    def post(self, title: str, body: str = "") -> str:
        """'posted', 'held' (goes out with the next batch), 'same' (said already) or 'off'."""
        if not allowed():
            return "off"
        item = (str(title or "kcoder")[:120], str(body or "")[:240])
        with self._lock:
            now = self._clock()
            self._seen = {k: t for k, t in self._seen.items() if now - t < self.same}
            if item in self._seen:
                return "same"
            self._seen[item] = now
            if self._last is not None and now - self._last < self.gap:
                self._held.append(item)
                if self._timer is None:
                    self._timer = threading.Timer(max(0.05, self.gap - (now - self._last)), self.flush)
                    self._timer.daemon = True
                    self._timer.start()
                return "held"
            self._last = now
        self._send(*item)
        return "posted"

    def flush(self) -> None:
        """Post what was held, as one notification."""
        with self._lock:
            held, self._held, self._timer = self._held, [], None
            if not held:
                return
            self._last = self._clock()
        self._send(*fold(held))

    def stop(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer, self._held = None, []

    def _send(self, title: str, body: str) -> None:
        try:
            self._post(title, body)
        except Exception:  # noqa: BLE001  a notification is never worth an error
            pass
