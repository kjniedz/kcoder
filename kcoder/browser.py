"""The session browser: a page Claude can open, click through and photograph
to check its own work.

kcoderd runs one headless Chromium with its own profile (in the data dir, so
sign-ins stay) and gives every session a tab. Claude Code reaches the tab
through the tools in kcoder/browser_mcp.py; the app shows it in the browser
pane, where the user can watch and take over. Everything goes over the
Chrome DevTools Protocol on a loopback port Chrome picks.

Sites: localhost and the user's own domains (config `browser_sites`) open by
themselves. Any other site needs the user's approval for that session; that
part lives in the daemon, this module only answers `site_allowed`.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
import shlex
import subprocess
import threading
import time
from urllib.parse import urlsplit

from . import app as appmod
from . import compat, paths

PROFILE_DIR = os.path.join(paths.DATA_DIR, "browser", "profile")
PID_PATH = os.path.join(paths.DATA_DIR, "browser", "chrome.pid")
DESKTOP = (1280, 800)
PHONE = (390, 844)
LOAD_WAIT = 15.0
MAX_LOG = 200
IDLE_SECONDS = 30 * 60
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


class BrowserError(Exception):
    pass


def available() -> bool:
    return appmod.chromium_binary() is not None


def enabled(cfg: dict | None = None) -> bool:
    if cfg is None:
        from . import config
        cfg = config.load()
    return cfg.get("browser", True) is not False and available()


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def clean_site(text: str) -> str:
    """'https://Example.com/x' or '*.example.com' -> 'example.com' ('' when it is no host name)."""
    t = str(text or "").strip().lower()
    if "://" in t:
        t = host_of(t)
    t = t.split("/")[0].split(":")[0].lstrip("*").lstrip(".")
    return t if re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", t or "") else ""


def site_allowed(url: str, sites=()) -> bool:
    """A page the browser may show without asking: this machine, or a site in `sites`
    (a name there covers its subdomains)."""
    if url in ("", "about:blank"):
        return True
    if "\\" in url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if host in LOCAL_HOSTS or host.endswith(".localhost"):
        return True
    for s in sites or ():
        s = clean_site(s)
        if s and (host == s or host.endswith("." + s)):
            return True
    return False


def normalize_url(url: str) -> str:
    u = str(url or "").strip()
    if not u:
        raise BrowserError("no address given")
    if u == "about:blank":
        return u
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", u):
        local = re.match(r"^(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(:\d+)?(/|$)", u)
        u = ("http://" if local else "https://") + u
    if urlsplit(u).scheme not in ("http", "https"):
        raise BrowserError("only http and https pages open in the session browser")
    u = u.replace(" ", "%20")
    if "\\" in u or any(ord(ch) < 33 for ch in u):
        # Chrome reads a backslash as a slash, this module does not: http://evil.example\\@localhost/ passed as "localhost"
        raise BrowserError("that address has a backslash in it; write it with forward slashes")
    return u


# ---- the page-side scripts ----------------------------------------------------

# Shared by the snapshot and the element finder: every place elements live. The page itself, each open
# shadow root (web components keep their buttons there, out of reach of document.querySelectorAll), and
# each frame of the same site (with where its corner sits in the window, so a click lands on the right
# spot). A frame from another site cannot be read from the page; the snapshot names it instead.
_DEEP_JS = r"""
  const kcOther = [];
  const kcRoots = (() => {
    const out = [];
    const walk = (root, ox, oy, depth) => {
      out.push({ root, ox, oy });
      if (depth > 6 || out.length > 300) return;
      for (const el of root.querySelectorAll('*')) {
        if (el.shadowRoot) walk(el.shadowRoot, ox, oy, depth + 1);
        else if (el.tagName === 'IFRAME' || el.tagName === 'FRAME') {
          let d = null; try { d = el.contentDocument; } catch (e) {}
          const r = el.getBoundingClientRect();
          if (d && d.documentElement) walk(d, ox + r.left + el.clientLeft, oy + r.top + el.clientTop, depth + 1);
          else if (r.width > 1 && r.height > 1) kcOther.push(el);
        }
      }
    };
    walk(document, 0, 0, 0);
    return out;
  })();
  const kcAll = (sel) => { const out = []; for (const r of kcRoots) for (const el of r.root.querySelectorAll(sel)) out.push([el, r]); return out; };
  const kcStyle = (el) => (el.ownerDocument.defaultView || window).getComputedStyle(el);
  const kcAt = (x, y) => {      // the innermost element at a point of the window, through shadow roots and same-site frames
    let doc = document, el = doc.elementFromPoint(x, y), guard = 0;
    while (el && guard++ < 12) {
      if (el.shadowRoot) { const inner = el.shadowRoot.elementFromPoint(x, y); if (!inner || inner === el) break; el = inner; }
      else if (el.tagName === 'IFRAME' || el.tagName === 'FRAME') {
        let d = null; try { d = el.contentDocument; } catch (e) {}
        if (!d) break;
        const r = el.getBoundingClientRect(); x -= r.left + el.clientLeft; y -= r.top + el.clientTop;
        const inner = d.elementFromPoint(x, y); if (!inner) break; el = inner;
      } else break;
    }
    return el;
  };
"""

_SNAPSHOT_JS = r"""
(() => {
  const MAX = %d, TEXT = %d;
""" + _DEEP_JS + r"""
  const vis = (el) => { const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false; const st = kcStyle(el); return st.visibility !== 'hidden' && st.display !== 'none'; };
  const sel = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=tab],[role=checkbox],[role=radio],[role=switch],[role=menuitem],[role=option],[onclick],[contenteditable=""],[contenteditable=true],[tabindex]:not([tabindex="-1"])';
  for (const [e] of kcAll('[data-kc-ref]')) e.removeAttribute('data-kc-ref');
  const items = []; let n = 0, more = 0;
  for (const [el, root] of kcAll(sel)) {
    if (!vis(el)) continue;
    if (el.tagName === 'INPUT' && el.type === 'hidden') continue;
    if (n >= MAX) { more++; continue; }
    n++; el.setAttribute('data-kc-ref', String(n));
    const tag = el.tagName.toLowerCase();
    const secret = tag === 'input' && el.type === 'password';
    const name = (el.getAttribute('aria-label') || (tag === 'input' || tag === 'textarea' || tag === 'select' ? '' : el.innerText) || el.placeholder || el.name || el.title || el.alt || el.id || '').trim().replace(/\s+/g, ' ').slice(0, 80);
    let kind = el.getAttribute('role') || tag; if (tag === 'input') kind = 'input ' + (el.type || 'text');
    const bits = [];
    if (tag === 'a') { try { const u = new URL(el.href); bits.push('to ' + (u.origin === location.origin ? u.pathname + u.search : u.href).slice(0, 80)); } catch (e) {} }
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') bits.push('disabled');
    if (tag === 'input' && (el.type === 'checkbox' || el.type === 'radio')) bits.push(el.checked ? 'checked' : 'not checked');
    else if (tag === 'select') bits.push('chosen: ' + ((el.selectedOptions[0] || {}).text || '').trim().slice(0, 40) + ' of ' + Array.from(el.options).slice(0, 12).map((o) => o.text.trim().slice(0, 30)).join(' | '));
    else if ((tag === 'input' || tag === 'textarea') && el.value) bits.push(secret ? 'filled' : 'value: ' + String(el.value).slice(0, 60));
    if (root.root !== document && root.root.nodeType === 9) bits.push('in a frame');
    const r = el.getBoundingClientRect();
    if (r.bottom + root.oy < 0 || r.top + root.oy > innerHeight) bits.push('off screen');
    items.push('[' + n + '] ' + kind + (name ? ' "' + name + '"' : '') + (bits.length ? ' (' + bits.join(', ') + ')' : ''));
  }
  // the page's text, then what innerText leaves out: the text inside shadow roots and same-site frames
  const clean = (t) => String(t || '').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  let text = clean(document.body ? document.body.innerText : '');
  for (const r of kcRoots.slice(1)) {
    let t = '';
    if (r.root.nodeType === 9) t = clean(r.root.body ? r.root.body.innerText : '');
    else for (const c of r.root.children) { if (!/^(STYLE|SCRIPT|TEMPLATE)$/.test(c.tagName)) t += (c.innerText || '') + '\n'; }
    t = clean(t);
    if (t) text += '\n\n' + (r.root.nodeType === 9 ? '[frame ' + String(r.root.location.pathname + r.root.location.search).slice(0, 80) + ']\n' : '') + t;
  }
  for (const fr of kcOther.slice(0, 8)) { let host = ''; try { host = new URL(fr.src, location.href).host; } catch (e) {} text += '\n\n[frame from ' + (host || 'another site') + ': its content cannot be read from this page' + (fr.src ? '; open ' + String(fr.src).slice(0, 120) + ' to see it' : '') + ']'; }
  return JSON.stringify({ title: document.title, url: location.href, text: text.slice(0, TEXT), cut: Math.max(0, text.length - TEXT), items, more,
    scroll: { y: Math.round(scrollY), page: document.documentElement.scrollHeight, view: innerHeight } });
})()
"""

_FIND_JS = r"""
((ref, text) => {
""" + _DEEP_JS + r"""
  let el = null, at = null;
  if (ref) { const hit = kcAll('[data-kc-ref="' + ref + '"]')[0]; if (hit) [el, at] = hit; }
  else if (text) {
    const want = text.trim().toLowerCase();
    const sel = 'a[href],button,input,select,textarea,summary,label,[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[onclick]';
    let best = null, bestLen = 1e9;
    for (const hit of kcAll(sel)) {
      const c = hit[0];
      const r = c.getBoundingClientRect(); if (r.width < 1 || r.height < 1) continue;
      const name = (c.getAttribute('aria-label') || c.innerText || c.value || c.placeholder || c.title || '').trim().replace(/\s+/g, ' ').toLowerCase();
      if (!name.includes(want)) continue;
      if (name.length < bestLen) { best = hit; bestLen = name.length; }
    }
    if (best) [el, at] = best;
  }
  if (!el) return JSON.stringify({ error: ref ? 'no element [' + ref + '] on the page now: take a new snapshot' : 'nothing on the page is named like that' });
  el.scrollIntoView({ block: 'center', inline: 'center' });
  // where its frame sits may have moved with the scroll: measure again
  let ox = 0, oy = 0;
  for (let w = el.ownerDocument.defaultView; w && w !== window && w.frameElement; w = w.parent) { const fr = w.frameElement.getBoundingClientRect(); ox += fr.left + w.frameElement.clientLeft; oy += fr.top + w.frameElement.clientTop; }
  const r = el.getBoundingClientRect();
  const x = ox + r.left + r.width / 2, y = oy + r.top + r.height / 2;
  const top = kcAt(x, y);
  const hit = !!top && (top === el || el.contains(top) || top.contains(el));
  window.__kcEl = el;
  return JSON.stringify({ x, y, hit, tag: el.tagName.toLowerCase(), type: el.type || '', name: (el.getAttribute('aria-label') || el.innerText || el.value || el.placeholder || el.name || '').trim().replace(/\s+/g, ' ').slice(0, 60),
    disabled: !!el.disabled });
})(%s, %s)
"""

_FILL_JS = r"""
((value) => {
  const el = window.__kcEl; if (!el) return JSON.stringify({ error: 'the element is gone' });
  if (el.tagName === 'SELECT') {
    const want = value.trim().toLowerCase();
    const opt = Array.from(el.options).find((o) => o.value === value || o.text.trim().toLowerCase() === want) || Array.from(el.options).find((o) => o.text.trim().toLowerCase().includes(want));
    if (!opt) return JSON.stringify({ error: 'no such option; the options are: ' + Array.from(el.options).map((o) => o.text.trim()).slice(0, 30).join(' | ') });
    el.value = opt.value; el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true }));
    return JSON.stringify({ done: 'chose ' + opt.text.trim() });
  }
  el.focus();
  if (typeof el.select === 'function') { try { el.select(); } catch (e) {} }
  else if (el.isContentEditable) { const s = getSelection(); s.removeAllRanges(); const r = document.createRange(); r.selectNodeContents(el); s.addRange(r); }
  return JSON.stringify({ focus: true, empty: !(el.value || el.innerText) });
})(%s)
"""

_KEYS = {  # key -> (code, windowsVirtualKeyCode, text)
    "Enter": ("Enter", 13, "\r"), "Tab": ("Tab", 9, ""), "Escape": ("Escape", 27, ""), "Backspace": ("Backspace", 8, ""),
    "Delete": ("Delete", 46, ""), "ArrowUp": ("ArrowUp", 38, ""), "ArrowDown": ("ArrowDown", 40, ""), "ArrowLeft": ("ArrowLeft", 37, ""),
    "ArrowRight": ("ArrowRight", 39, ""), "Home": ("Home", 36, ""), "End": ("End", 35, ""), "PageUp": ("PageUp", 33, ""),
    "PageDown": ("PageDown", 34, ""), " ": ("Space", 32, " "),
}
_KEY_ALIASES = {"return": "Enter", "esc": "Escape", "space": " ", "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight",
                "del": "Delete", "pgup": "PageUp", "pgdn": "PageDown"}


def key_name(key: str) -> str:
    k = str(key or "")
    if k in _KEYS:
        return k
    low = k.strip().lower()
    if low in _KEY_ALIASES:
        return _KEY_ALIASES[low]
    for name in _KEYS:
        if name.lower() == low:
            return name
    return k


# ---- Chrome and its tabs --------------------------------------------------------

class Tab:
    """One session's page."""

    def __init__(self, chrome: "Chrome", sid: str, target: str, session: str):
        self.chrome, self.sid, self.target, self.session = chrome, sid, target, session
        self.lock = threading.RLock()        # one action at a time
        self.console: list = []              # {"level", "text"} since the last open / reload
        self.network: list = []              # {"url", "what"} requests that failed or answered 4xx / 5xx
        self.dialogs: list = []
        self._requests: dict = {}
        self.frame = None
        self.loading = False
        self.loaded = threading.Event()
        self.status = None                   # HTTP status of the page itself
        self.url = "about:blank"
        self.title = ""
        self.mobile = False
        self.size = DESKTOP
        self.used = time.time()
        self.seq = 0                         # bumps on every action, so the pane knows when to look again

    # -- CDP plumbing --
    def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> dict:
        return self.chrome.call(method, params or {}, self.session, timeout)

    def on_event(self, method: str, p: dict) -> None:
        if method == "Runtime.consoleAPICalled":
            if p.get("type") in ("error", "warning", "assert"):
                text = " ".join(str(a.get("value") if "value" in a else a.get("description") or a.get("type") or "") for a in p.get("args") or [])
                self._log(self.console, {"level": "error" if p.get("type") != "warning" else "warning", "text": text[:500]})
        elif method == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            text = ((d.get("exception") or {}).get("description") or d.get("text") or "uncaught error")
            where = f" ({d.get('url')}:{d.get('lineNumber')})" if d.get("url") else ""
            self._log(self.console, {"level": "error", "text": (text.splitlines()[0] if text else "uncaught error")[:400] + where})
        elif method == "Log.entryAdded":
            e = p.get("entry") or {}
            if e.get("level") in ("error", "warning") and e.get("source") != "network":
                self._log(self.console, {"level": e["level"], "text": (str(e.get("text") or "") + (f" ({e['url']})" if e.get("url") else ""))[:500]})
        elif method == "Network.requestWillBeSent":
            r = p.get("request") or {}
            if len(self._requests) > 600:
                self._requests.clear()
            self._requests[p.get("requestId")] = (r.get("method") or "GET", r.get("url") or "")
        elif method == "Network.responseReceived":
            r = p.get("response") or {}
            st = int(r.get("status") or 0)
            if p.get("type") == "Document" and p.get("frameId") == self.frame:
                self.status = st
            if st >= 400:
                m, u = self._requests.get(p.get("requestId"), ("GET", r.get("url") or ""))
                self._log(self.network, {"url": u[:300], "what": f"{m} answered {st}"})
        elif method == "Network.loadingFailed":
            if not p.get("canceled"):
                m, u = self._requests.get(p.get("requestId"), ("GET", ""))
                if u and not u.startswith("data:"):
                    self._log(self.network, {"url": u[:300], "what": f"{m} failed: {p.get('errorText') or 'no answer'}" + (f" ({p['blockedReason']})" if p.get("blockedReason") else "")})
        elif method == "Page.frameStartedLoading":
            if p.get("frameId") == self.frame:
                self.loading = True
                self.loaded.clear()
        elif method in ("Page.frameStoppedLoading",):
            if p.get("frameId") == self.frame:
                self.loading = False
                self.loaded.set()
        elif method == "Page.frameNavigated":
            f = p.get("frame") or {}
            if not f.get("parentId"):
                self.frame = f.get("id") or self.frame
                self.url = f.get("url") or self.url
        elif method == "Page.navigatedWithinDocument":
            if p.get("frameId") == self.frame:
                self.url = p.get("url") or self.url
        elif method == "Page.javascriptDialogOpening":
            # an alert / confirm would freeze the page with nobody to answer it: accept and say so
            self._log(self.dialogs, {"kind": p.get("type"), "text": str(p.get("message") or "")[:300]})
            self.chrome.send("Page.handleJavaScriptDialog", {"accept": True}, self.session)

    @staticmethod
    def _log(rows: list, row: dict) -> None:
        rows.append(row)
        if len(rows) > MAX_LOG:
            del rows[: MAX_LOG // 2]

    def _touch(self) -> None:
        self.used = time.time()
        self.seq += 1

    def _eval(self, expression: str, timeout: float = 15.0):
        r = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True, "userGesture": True}, timeout)
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            raise BrowserError(((d.get("exception") or {}).get("description") or d.get("text") or "script error").splitlines()[0][:400])
        return (r.get("result") or {}).get("value")

    def _settle(self, wait: float = 10.0) -> None:
        """After an action: give a navigation it started time to finish."""
        time.sleep(0.25)
        if self.loading:
            self.loaded.wait(wait)
            time.sleep(0.3)
        self.refresh()

    def refresh(self) -> None:
        try:
            v = self._eval("JSON.stringify([location.href, document.title])", 5.0)
            self.url, self.title = json.loads(v)
        except (BrowserError, ValueError, TypeError):
            pass

    # -- actions --
    def clear_logs(self) -> None:
        del self.console[:], self.network[:], self.dialogs[:]

    def navigate(self, url: str) -> dict:
        with self.lock:
            self.clear_logs()
            self.status = None
            self.loaded.clear()
            r = self.call("Page.navigate", {"url": url})
            err = r.get("errorText")
            if not err and r.get("loaderId"):        # no loader: the same page at another #anchor, nothing to wait for
                self.loaded.wait(LOAD_WAIT)
                time.sleep(0.4)
            self.refresh()
            self._touch()
            return {"error": err} if err else {}

    def reload(self) -> None:
        with self.lock:
            self.clear_logs()
            self.loaded.clear()
            self.call("Page.reload", {})
            self.loaded.wait(LOAD_WAIT)
            time.sleep(0.4)
            self.refresh()
            self._touch()

    def back(self) -> bool:
        with self.lock:
            h = self.call("Page.getNavigationHistory", {})
            i = int(h.get("currentIndex") or 0)
            if i <= 0:
                return False
            self.loaded.clear()
            self.call("Page.navigateToHistoryEntry", {"entryId": h["entries"][i - 1]["id"]})
            self.loaded.wait(LOAD_WAIT)
            self._settle()
            self._touch()
            return True

    def snapshot(self, max_items: int = 150, max_text: int = 6000) -> dict:
        with self.lock:
            self._touch()
            return json.loads(self._eval(_SNAPSHOT_JS % (max_items, max_text)))

    def _find(self, ref=None, text=None) -> dict:
        found = json.loads(self._eval(_FIND_JS % (json.dumps(str(ref)) if ref else "null", json.dumps(str(text)) if text else "null")))
        if found.get("error"):
            raise BrowserError(found["error"])
        return found

    def mouse_click(self, x: float, y: float) -> None:
        with self.lock:
            for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
                self.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "none" if kind == "mouseMoved" else "left",
                                                       "clickCount": 0 if kind == "mouseMoved" else 1})
            self._settle()
            self._touch()

    def click(self, ref=None, text=None) -> str:
        with self.lock:
            el = self._find(ref, text)
            if el.get("disabled"):
                raise BrowserError(f"{el['tag']} \"{el['name']}\" is disabled")
            if el.get("hit"):
                self.mouse_click(el["x"], el["y"])
            else:                            # something lies over it: the element's own click, like assistive tech does
                self._eval("window.__kcEl.click()")
                self._settle()
                self._touch()
            return f"{el['tag']} \"{el['name']}\"" if el.get("name") else el["tag"]

    def type(self, text: str, ref=None, name=None, submit: bool = False) -> str:
        with self.lock:
            what = "the focused field"
            if ref or name:
                el = self._find(ref, name)
                what = f"{el['tag']} \"{el['name']}\"" if el.get("name") else el["tag"]
                r = json.loads(self._eval(_FILL_JS % json.dumps(str(text))))
                if r.get("error"):
                    raise BrowserError(r["error"])
                if r.get("done"):
                    self._settle()
                    self._touch()
                    return f"{what}: {r['done']}"
                if not text and not r.get("empty"):
                    self.press("Backspace")
            if text:
                self.call("Input.insertText", {"text": str(text)})
            if submit:
                self.press("Enter")
            self._settle()
            self._touch()
            return what

    def press(self, key: str) -> None:
        with self.lock:
            k = key_name(key)
            if k in _KEYS:
                code, vk, text = _KEYS[k]
                base = {"key": k, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
                self.call("Input.dispatchKeyEvent", {"type": "keyDown", **base, **({"text": text} if text else {})})
                self.call("Input.dispatchKeyEvent", {"type": "keyUp", **base})
            elif len(k) == 1:
                self.call("Input.insertText", {"text": k})
            else:
                raise BrowserError(f"unknown key {key!r}; use one of {', '.join(sorted(n for n in _KEYS if n != ' '))}, Space, or a single character")
            self._settle(5.0)
            self._touch()

    def scroll(self, dy: float, x: float | None = None, y: float | None = None) -> None:
        with self.lock:
            w, h = self.size
            self.call("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": x if x is not None else w / 2, "y": y if y is not None else h / 2,
                                                   "deltaX": 0, "deltaY": dy})
            time.sleep(0.25)
            self._touch()

    def viewport(self, mobile: bool) -> None:
        with self.lock:
            self.mobile = bool(mobile)
            self.size = PHONE if mobile else DESKTOP
            w, h = self.size
            self.call("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 2 if mobile else 1, "mobile": bool(mobile)})
            self.call("Emulation.setTouchEmulationEnabled", {"enabled": bool(mobile)})
            self._touch()

    def capture(self, full: bool = False, fmt: str = "png", quality: int = 60) -> bytes:
        with self.lock:
            params: dict = {"format": fmt}
            if fmt == "jpeg":
                params["quality"] = quality
            if full:
                m = self.call("Page.getLayoutMetrics", {})
                size = m.get("cssContentSize") or m.get("contentSize") or {}
                w, h = self.size
                params["clip"] = {"x": 0, "y": 0, "width": max(w, min(float(size.get("width") or w), 2400)),
                                  "height": max(h, min(float(size.get("height") or h), 8000)), "scale": 1}
                params["captureBeyondViewport"] = True
            return base64.b64decode(self.call("Page.captureScreenshot", params, 30.0)["data"])

    def evaluate(self, expression: str) -> str:
        with self.lock:
            tail = "return typeof __v === 'string' ? __v : JSON.stringify(__v === undefined ? null : __v, null, 1); })()"
            try:
                v = self._eval(f"(async () => {{ const __v = await (async () => (\n{expression}\n))(); {tail}")
            except BrowserError as exc:
                if "SyntaxError" not in str(exc):
                    raise
                v = self._eval(f"(async () => {{ const __v = await (async () => {{\n{expression}\n}})(); {tail}")     # statements, with their own return
            self._settle(5.0)
            self._touch()
            return "undefined" if v is None else str(v)

    def info(self) -> dict:
        return {"url": self.url, "title": self.title, "status": self.status, "mobile": self.mobile, "width": self.size[0], "height": self.size[1],
                "errors": sum(1 for c in self.console if c["level"] == "error"), "failed": len(self.network), "seq": self.seq}


class Chrome:
    """The one Chromium kcoderd runs for every session's tab."""

    def __init__(self):
        self.proc = None
        self.ws = None
        self.tabs: dict = {}                 # kcoder session id -> Tab
        self._by_session: dict = {}          # CDP session id -> Tab
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()
        self._id = 0
        self._waiters: dict = {}

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self.ws is not None

    def _kill_stale(self) -> None:
        """A Chromium left by a kcoderd that died holds the profile: end it (only if it is ours)."""
        try:
            with open(PID_PATH, encoding="utf-8") as f:
                pid = int(f.read().strip())
        except (OSError, ValueError):
            return
        try:
            if compat.WINDOWS:
                out = subprocess.run(["wmic", "process", "where", f"ProcessId={pid}", "get", "CommandLine"], capture_output=True, text=True, timeout=10).stdout
            else:
                out = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=10).stdout
            if PROFILE_DIR in out:
                compat.kill_tree(pid, force=True)
                time.sleep(0.5)
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            os.remove(PID_PATH)
        except OSError:
            pass

    def start(self) -> None:
        with self._lock:
            if self.alive():
                return
            self.stop()
            exe = appmod.chromium_binary()
            if not exe:
                raise BrowserError("no Chrome, Edge, Brave or Chromium is installed on this machine, and the session browser runs on one of them")
            from websockets.sync.client import connect
            os.makedirs(PROFILE_DIR, mode=0o700, exist_ok=True)
            self._kill_stale()
            port_file = os.path.join(PROFILE_DIR, "DevToolsActivePort")
            for stale in (port_file, os.path.join(PROFILE_DIR, "SingletonLock"), os.path.join(PROFILE_DIR, "SingletonSocket"), os.path.join(PROFILE_DIR, "SingletonCookie")):
                try:
                    os.remove(stale)
                except OSError:
                    pass
            args = [exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={PROFILE_DIR}", "--no-first-run", "--no-default-browser-check",
                    "--hide-scrollbars", "--mute-audio", "--disable-background-networking", "--disable-component-update", "--disable-sync",
                    f"--window-size={DESKTOP[0]},{DESKTOP[1]}", *shlex.split(os.environ.get("KCODER_BROWSER_ARGS") or ""), "about:blank"]
            try:
                self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **compat.own_group())
            except OSError as exc:
                raise BrowserError(f"the browser did not start: {exc}")
            with open(PID_PATH, "w", encoding="utf-8") as f:
                f.write(str(self.proc.pid))
            deadline = time.monotonic() + 20
            lines: list = []
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    raise BrowserError("the browser exited as it started")
                try:
                    with open(port_file, encoding="utf-8") as f:
                        lines = f.read().split()
                    if len(lines) >= 2:
                        break
                except OSError:
                    pass
                time.sleep(0.1)
            if len(lines) < 2:
                self.stop()
                raise BrowserError("the browser did not open its control port in time")
            try:
                self.ws = connect(f"ws://127.0.0.1:{lines[0]}{lines[1]}", max_size=None, open_timeout=10)
            except Exception as exc:  # noqa: BLE001
                self.stop()
                raise BrowserError(f"the browser could not be reached: {exc}")
            threading.Thread(target=self._reader, args=(self.ws,), daemon=True, name="kcoder-browser").start()

    def _reader(self, ws) -> None:
        try:
            for raw in ws:
                try:
                    m = json.loads(raw)
                except ValueError:
                    continue
                if "id" in m:
                    q = self._waiters.pop(m["id"], None)
                    if q is not None:
                        q.put(m)
                    continue
                tab = self._by_session.get(m.get("sessionId"))
                if tab is not None:
                    try:
                        tab.on_event(m.get("method") or "", m.get("params") or {})
                    except Exception:  # noqa: BLE001 - one odd event must not end the reader
                        pass
        except Exception:  # noqa: BLE001 - the socket closed
            pass
        for q in list(self._waiters.values()):
            q.put({"error": {"message": "the browser closed"}})
        self._waiters.clear()
        if self.ws is ws:
            self.ws = None

    def send(self, method: str, params: dict, session: str | None = None, waiter=None) -> int:
        ws = self.ws
        if ws is None:
            raise BrowserError("the browser is not running")
        with self._send_lock:
            self._id += 1
            mid = self._id
            msg = {"id": mid, "method": method, "params": params}
            if session:
                msg["sessionId"] = session
            if waiter is not None:
                self._waiters[mid] = waiter
            try:
                ws.send(json.dumps(msg))
            except Exception as exc:  # noqa: BLE001
                self._waiters.pop(mid, None)
                raise BrowserError(f"the browser closed ({exc})")
        return mid

    def call(self, method: str, params: dict, session: str | None = None, timeout: float = 30.0) -> dict:
        q: queue.Queue = queue.Queue()
        mid = self.send(method, params, session, q)
        try:
            m = q.get(timeout=timeout)
        except queue.Empty:
            self._waiters.pop(mid, None)
            raise BrowserError(f"the page did not answer within {int(timeout)}s ({method})")
        if m.get("error"):
            raise BrowserError(str((m["error"] or {}).get("message") or "the browser refused")[:300])
        return m.get("result") or {}

    def tab(self, sid: str, create: bool = True) -> Tab | None:
        with self._lock:
            t = self.tabs.get(sid)
            if t is not None and self.alive():
                return t
            if not create:
                return None
            if not self.alive():
                for old in list(self.tabs):
                    self._forget(old)
                self.start()
            target = self.call("Target.createTarget", {"url": "about:blank"})["targetId"]
            session = self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
            t = Tab(self, sid, target, session)
            self._by_session[session] = t
            self.tabs[sid] = t
            for domain in ("Page", "Runtime", "Network", "Log"):
                t.call(domain + ".enable", {})
            try:
                t.frame = t.call("Page.getFrameTree", {})["frameTree"]["frame"]["id"]
            except (BrowserError, KeyError):
                pass
            t.viewport(False)
            return t

    def move(self, old: str, new: str) -> None:
        """A session handed its work to a new one: the tab goes with it."""
        with self._lock:
            t = self.tabs.pop(old, None)
            if t is not None:
                t.sid = new
                self.tabs[new] = t

    def _forget(self, sid: str) -> Tab | None:
        t = self.tabs.pop(sid, None)
        if t is not None:
            self._by_session.pop(t.session, None)
        return t

    def close(self, sid: str) -> bool:
        with self._lock:
            t = self._forget(sid)
            if t is None:
                return False
            if self.alive():
                try:
                    self.call("Target.closeTarget", {"targetId": t.target}, timeout=5)
                except BrowserError:
                    pass
            if not self.tabs:
                self.stop()
            return True

    def reap(self, busy=()) -> list:
        """Close tabs nobody used for a while (never one whose session is in a turn). Returns their session ids."""
        now = time.time()
        gone = [sid for sid, t in list(self.tabs.items()) if sid not in busy and now - t.used > IDLE_SECONDS]
        for sid in gone:
            self.close(sid)
        if self.proc is not None and self.proc.poll() is not None:
            self.stop()
        return gone

    def stop(self) -> None:
        with self._lock:
            ws, proc = self.ws, self.proc
            self.ws = self.proc = None
            self.tabs.clear()
            self._by_session.clear()
            if ws is not None:
                try:
                    ws.close()
                except Exception:  # noqa: BLE001
                    pass
            if proc is not None:
                try:
                    compat.kill_tree(proc.pid)
                    proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    try:
                        compat.kill_tree(proc.pid, force=True)
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    os.remove(PID_PATH)
                except OSError:
                    pass


chrome = Chrome()


# ---- what the tools say back ----------------------------------------------------

def problems_text(tab: Tab, limit: int = 12) -> str:
    """Console errors and failed requests since the page was opened, as plain lines ('' when clean)."""
    out = []
    errs = [c for c in tab.console if c["level"] == "error"]
    warns = [c for c in tab.console if c["level"] == "warning"]
    if errs:
        out.append(f"Console errors ({len(errs)}):")
        out += [f"  - {c['text']}" for c in errs[-limit:]]
    if tab.network:
        out.append(f"Failed requests ({len(tab.network)}):")
        out += [f"  - {n['what']}: {n['url']}" for n in tab.network[-limit:]]
    if warns:
        out.append(f"Console warnings ({len(warns)}):")
        out += [f"  - {c['text']}" for c in warns[-min(limit, 6):]]
    if tab.dialogs:
        out.append("Dialogs the page opened (accepted automatically):")
        out += [f"  - {d['kind']}: {d['text']}" for d in tab.dialogs[-5:]]
    return "\n".join(out)


def page_line(tab: Tab) -> str:
    st = f" · HTTP {tab.status}" if tab.status and tab.status != 200 else ""
    return f"{tab.title or '(no title)'} · {tab.url}{st}"


def snapshot_text(snap: dict) -> str:
    lines = [f"Page: {snap.get('title') or '(no title)'}", f"Address: {snap.get('url')}"]
    sc = snap.get("scroll") or {}
    if sc.get("page", 0) > sc.get("view", 0) + 4:
        lines.append(f"Scrolled to {sc.get('y', 0)} of {max(0, sc.get('page', 0) - sc.get('view', 0))} px")
    lines += ["", "Text on the page:", snap.get("text") or "(none)"]
    if snap.get("cut"):
        lines.append(f"… ({snap['cut']} more characters)")
    lines += ["", "What can be clicked or filled (use the number as ref):"]
    lines += snap.get("items") or ["(nothing)"]
    if snap.get("more"):
        lines.append(f"… and {snap['more']} more further down the page")
    return "\n".join(lines)
