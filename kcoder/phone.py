"""kcoder on a phone, through a relay you host. Opt-in, off by default.

The Mac never opens an inbound port: the daemon keeps one outbound websocket
(the tunnel) to the relay (relay/ in the kcoder repo, a Cloudflare Worker),
and every phone opens the relay's /m/<install>/ page, which is kcoder's own
web app served through that tunnel, then a websocket the relay pairs with a
fresh connection to this daemon's own socket. Every frame between the phone
and the daemon is sealed with AES-GCM under a key that rides only in the QR
code's URL fragment, so the relay sees which Mac the bytes are for and
nothing else. The relay token (a hash of the key) is what a phone shows the
relay to be let through; rotating the key cuts every phone off until it
scans again. Push notifications go through the relay to the phones that
asked for them.

The relay cannot read a frame, but it could keep one and send it again: a
phone's sign-in and its "approve" would have been accepted a second time, on
this connection or a later one. So each connection gets a session id the
daemon picks (sealed, in the hello), and every frame after it is sealed with
that id, its direction and a counter as associated data, and written
"2.<session>.<counter>.<sealed>". A frame from another connection, one
already seen, or one in the old unnumbered form is dropped.

<data dir>/phone.json: {"relay", "install_id", "install_token", "key"}
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.request

from . import __version__, compat, paths

log = logging.getLogger("kcoderd")
STATE_PATH = os.path.join(paths.DATA_DIR, "phone.json")
CHUNK = 180_000          # base64 characters per tunnel frame for a file (the relay's frames stay well under its limit)
# The hosted relay. Installs paired before the domain existed keep the address they stored
# (https://kcoder-relay.kyleniedz99.workers.dev, the same Worker), which stays up for them.
DEFAULT_RELAY = "https://relay.kcoder.app"


def normalize_relay(relay: str | None) -> str:
    """The relay URL as typed into the dialog, reduced to its https origin.

    People paste it from everywhere: a bare hostname, wss://, a capital scheme,
    quotes or angle brackets around it, the pair URL with its /m/<id>/ path and
    fragment, a trailing slash, a zero-width space from a chat app. All of those
    mean the same relay, so take the host and use https. Only a plain http:// to
    127.0.0.1 or localhost is let through, for a wrangler dev relay.
    """
    raw = (relay or "").strip().strip("'\"<>`").strip()
    raw = "".join(ch for ch in raw if ch.isprintable() and not ch.isspace())
    if not raw:
        return DEFAULT_RELAY
    m = re.match(r"^([a-zA-Z][a-zA-Z0-9+.-]*)://(.*)$", raw)
    scheme, rest = (m.group(1).lower(), m.group(2)) if m else ("https", raw)
    if scheme == "wss":
        scheme = "https"
    elif scheme == "ws":
        scheme = "http"
    if scheme not in ("https", "http"):
        raise PhoneError(f"the relay URL must be https://, not {scheme}:// (got {raw!r})")
    host = rest.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if not host or not re.match(r"^[A-Za-z0-9.\-]+(:\d+)?$", host):
        raise PhoneError(f"the relay URL needs a host name, like {DEFAULT_RELAY} (got {raw!r})")
    if scheme == "http" and host.split(":")[0] not in ("127.0.0.1", "localhost"):
        raise PhoneError(f"the relay URL must be https:// (got {raw!r}); plain http:// is only for a local 127.0.0.1 relay")
    return f"{scheme}://{host.lower()}"


class PhoneError(Exception):
    pass


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def relay_token(key: bytes) -> str:
    """What a phone shows the relay: derived from the key, reveals nothing of it."""
    return _b64u(hashlib.sha256(b"kcoder-relay-token" + key).digest())


def _aesgcm(key: bytes):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:   # the package is in kcoder's dependencies; an old install may predate it
        raise PhoneError("the phone needs the cryptography package: run the updater (or pip install cryptography) and restart kcoderd") from exc
    return AESGCM(key)


def load_state() -> dict:
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    os.makedirs(paths.DATA_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_PATH)
    os.chmod(STATE_PATH, 0o600)


USER_AGENT = f"kcoder/{__version__}"   # Cloudflare turns the default Python agent away at the door


def _ssl_context():
    """The python.org Python on a Mac ships an often empty trust store: certifi's bundle
    (installed with kcoder's dependencies) is used when it is there, like conditions does."""
    try:
        import certifi  # noqa: PLC0415
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return None


def _call(relay: str, method: str, path: str, token: str | None = None, body: dict | None = None, timeout: int = 20, headers: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(relay.rstrip("/") + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context() if relay.startswith("https://") else None) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        try:
            msg = json.loads(exc.read()).get("error") or f"HTTP {exc.code}"
        except Exception:  # noqa: BLE001
            msg = f"HTTP {exc.code}"
        raise PhoneError(f"relay: {msg}")
    except (urllib.error.URLError, OSError) as exc:
        raise PhoneError(f"relay unreachable: {exc}")


class Phone:
    """Daemon-side: the tunnel and the relay API. `local_connect()` opens a
    websocket to this daemon's own listener (the phone's frames go through it
    like any client's, token and all); `serve_file(path)` returns
    (status, content_type, bytes) for the web app's files."""

    def __init__(self, loop: asyncio.AbstractEventLoop, token: str, local_connect, serve_file, version: str = __version__):
        self.loop = loop
        self.token = token
        self.version = version      # what the relay caches the web app's files under: the release plus a hash of the files, so a checkout's edits are not served stale
        self.local_connect = local_connect
        self.serve_file = serve_file
        self.state = load_state()
        self.connected = False
        self.last_error: str | None = None
        self.phones = 0
        self._task: asyncio.Task | None = None
        self._ws = None
        self._channels: dict[str, object] = {}
        self._pumps: dict[str, asyncio.Task] = {}
        self._sess: dict[str, dict] = {}      # channel -> {sid, rx, tx}: its session id and the frame counters each way
        self.dropped = 0                      # frames refused as old-form, foreign or repeated (tests read it)
        self._woke = False
        self.on_phones = lambda n: None
        self.on_hook = None                   # async (hash, body, headers) -> (status, text): something posted to a hook address (triggers.py)
        self._hooks: list = []                # hashes of the hook addresses that exist; the relay turns every other one away

    # -- setup -----------------------------------------------------------

    @property
    def relay(self) -> str | None:
        return self.state.get("relay")

    def enabled(self) -> bool:
        return bool(self.state.get("install_id") and self.state.get("install_token") and self.state.get("key") and self.relay)

    def _key(self) -> bytes:
        return _unb64u(self.state["key"])

    def enable(self, relay: str | None) -> dict:
        relay = normalize_relay(relay)
        _aesgcm(secrets.token_bytes(32))   # fail now, not on the first phone, if the cipher is missing
        if self.state.get("relay") == relay and self.enabled():
            self.start()
            self._wait_connected()
            return self.status()
        r = _call(relay, "POST", "/v1/installs", body={"name": compat.hostname()})
        before = self.state
        self.state = {"relay": relay, "install_id": r["install_id"], "install_token": r["install_token"], "key": _b64u(secrets.token_bytes(32))}
        try:
            self._register_key()
        except Exception:
            self.state = before        # the relay did not take the key: not enabled, as before
            raise
        save_state(self.state)
        self.restart()   # not start(): a tunnel still retrying an earlier relay would keep its error and its target
        self._wait_connected()
        return self.status()

    def _wait_connected(self, seconds: float = 5.0) -> None:
        """Called off the loop: give the tunnel a moment to make its first connection
        (or fail) so the status handed back right after enable says which."""
        if self.loop.is_running() and threading.current_thread() is threading.main_thread():
            return
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.connected and not self.last_error:
            time.sleep(0.1)

    def _register_key(self) -> None:
        self._api("POST", f"/v1/installs/{self.state['install_id']}/key", body={"rt": relay_token(self._key()), "version": self.version})

    def rotate(self) -> dict:
        """A new key: every phone paired so far is cut off until it scans again."""
        if not self.enabled():
            raise PhoneError("the phone is not enabled")
        old = self.state["key"]
        self.state["key"] = _b64u(secrets.token_bytes(32))
        try:
            self._register_key()
        except Exception:
            self.state["key"] = old    # the relay never heard of the new key: the phones paired so far keep working
            raise
        save_state(self.state)
        return self.status()

    def disable(self) -> None:
        self.stop()
        if self.enabled():
            try:
                self._api("DELETE", f"/v1/installs/{self.state['install_id']}")
            except PhoneError as exc:
                log.info("phone: disable: %s", exc)
        self.state = {}
        try:
            os.remove(STATE_PATH)
        except FileNotFoundError:
            pass

    def _api(self, method: str, path: str, body: dict | None = None) -> dict:
        if not self.state.get("install_token"):
            raise PhoneError("the phone is not enabled")
        return _call(self.relay, method, path, self.state["install_token"], body)

    def pair_url(self) -> str:
        """The QR code's URL: the page on the relay, with the daemon token and the key in the fragment (never sent to the relay)."""
        if not self.enabled():
            raise PhoneError("the phone is not enabled")
        return f"{self.relay}/m/{self.state['install_id']}/#token={self.token}&key={self.state['key']}"

    def revoke(self, device_id: str) -> None:
        self._api("DELETE", f"/v1/installs/{self.state['install_id']}/devices/{device_id}")

    def status(self) -> dict:
        out = {"enabled": self.enabled(), "relay": self.relay, "connected": self.connected, "error": self.last_error, "devices": [], "phones": self.phones, "url": None, "relay_sees_mac": None}
        if self.enabled():
            out["url"] = f"{self.relay}/m/{self.state['install_id']}/"
            task = self._task
            if task is not None and task.done() and not task.cancelled() and task.exception() is not None:
                out["connected"] = False
                out["error"] = f"the tunnel stopped: {task.exception()}"[:300]
                self.last_error = out["error"]
                self.start()
            elif task is None or task.done():
                out["connected"] = False
                out["error"] = out["error"] or "the tunnel is not running"
                self.start()
            try:
                st = self._api("GET", f"/v1/installs/{self.state['install_id']}/status")
                out["devices"] = st.get("devices") or []
                out["phones"] = int(st.get("phones") or 0)
                out["relay_sees_mac"] = bool(st.get("tunnel"))
                if out["connected"] and not out["relay_sees_mac"]:
                    out["error"] = "the relay does not see this Mac's connection; it is being reopened"
                    self.restart()
            except PhoneError as exc:
                out["error"] = str(exc)
        return out

    def push(self, title: str, body: str, url: str = "", tag: str = "kcoder") -> int:
        """A push notification to every phone that asked for them; returns how many were sent."""
        if not self.enabled():
            return 0
        try:
            return int(self._api("POST", f"/v1/installs/{self.state['install_id']}/push", body={"title": title, "body": body, "url": url, "tag": tag}).get("pushed") or 0)
        except PhoneError as exc:
            log.info("phone: push: %s", exc)
            return 0

    # -- the tunnel -------------------------------------------------------

    def start(self) -> None:
        """Start the tunnel task; safe from any thread (enable runs in an executor,
        and a task created from another thread does not wake the loop)."""
        if self._task is not None and not self._task.done():
            return
        if threading.current_thread() is threading.main_thread() or not self.loop.is_running():
            self._task = self.loop.create_task(self._run())
            return
        done = threading.Event()

        def _go() -> None:
            if self._task is None or self._task.done():
                self._task = self.loop.create_task(self._run())
            done.set()
        self.loop.call_soon_threadsafe(_go)
        done.wait(2)

    def stop(self) -> None:
        self.connected = False
        task, self._task = self._task, None
        if task is not None:
            self.loop.call_soon_threadsafe(task.cancel)

    def restart(self) -> None:
        """Drop the connection and make a fresh one (the relay lost it, or a retry from the dialog)."""
        self.stop()
        self.last_error = None
        self.start()

    def _seal(self, text: str) -> str:
        nonce = secrets.token_bytes(12)
        return _b64u(nonce + _aesgcm(self._key()).encrypt(nonce, text.encode(), None))

    def _open(self, data: str) -> str:
        raw = _unb64u(data)
        return _aesgcm(self._key()).decrypt(raw[:12], raw[12:], None).decode()

    def _seal2(self, st: dict, text: str) -> str:
        """A numbered frame to the phone of one connection (see the module's note on replays)."""
        n = st["tx"]
        st["tx"] = n + 1
        nonce = secrets.token_bytes(12)
        aad = f"kcoder2|d|{st['sid']}|{n}".encode()
        return f"2.{st['sid']}.{n}." + _b64u(nonce + _aesgcm(self._key()).encrypt(nonce, text.encode(), aad))

    def _open2(self, st: dict, data: str) -> str | None:
        """The text of a numbered frame from the phone, or None for one to drop: the old form, another
        connection's, or a number already seen. Raises when the key does not open it."""
        parts = data.split(".")
        if len(parts) != 4 or parts[0] != "2" or not parts[2].isdigit():
            return None
        n = int(parts[2])
        if parts[1] != st["sid"] or n <= st["rx"]:
            return None
        raw = _unb64u(parts[3])
        text = _aesgcm(self._key()).decrypt(raw[:12], raw[12:], f"kcoder2|p|{st['sid']}|{n}".encode()).decode()
        st["rx"] = n
        return text

    async def _run(self) -> None:
        # A restart (the dialog's retry, a status that finds the relay blind, the wake below) starts a
        # new task while this one is still unwinding its connection, so only the task that is
        # self._task touches the shared state: an old one finishing late used to mark the new,
        # live tunnel "not connected" and drop its phones.
        me = asyncio.current_task()
        mine = lambda: self._task is me or self._task is None  # noqa: E731   (None: stopped, so this one cleans up)
        backoff = 2.0
        while self.enabled() and self._task is me:
            url = self.relay.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + f"/v1/installs/{self.state['install_id']}/tunnel"
            try:
                try:
                    from websockets.asyncio.client import connect  # noqa: PLC0415
                except ImportError as exc:
                    raise PhoneError("the websockets package is missing or older than 13: run the updater, or pip install -U websockets, then restart kcoderd") from exc
                async with connect(url, additional_headers={"Authorization": f"Bearer {self.state['install_token']}", "User-Agent": USER_AGENT}, ssl=_ssl_context() if url.startswith("wss://") else None, max_size=8 * 1024 * 1024, ping_interval=20, ping_timeout=20, open_timeout=15, close_timeout=2) as ws:
                    self._ws = ws
                    self.connected = True
                    self.last_error = None
                    backoff = 2.0
                    await ws.send(json.dumps({"op": "hello", "version": self.version, "beats": True}))
                    await ws.send(json.dumps({"op": "hooks", "hashes": self._hooks}))      # before anything the relay kept while this computer was away is handed over
                    await ws.send(json.dumps({"op": "hooks_ready"}))
                    watch = self.loop.create_task(self._watch_wake(ws))
                    try:
                        async for raw in ws:
                            try:
                                m = json.loads(raw)
                            except json.JSONDecodeError:
                                continue
                            await self._dispatch(m)
                    finally:
                        watch.cancel()
                if self._woke:
                    raise PhoneError("the Mac woke from sleep")
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                self.last_error = (str(exc) or exc.__class__.__name__)[:300]
                log.warning("phone: tunnel to %s closed (%s); reconnecting in %.0fs", self.relay, self.last_error, backoff)
            finally:
                if mine():
                    self.connected = False
                    self._ws = None
                    try:
                        await self._close_all()
                    except Exception as exc:  # noqa: BLE001
                        log.warning("phone: closing channels: %s", exc)
            if self._woke:   # the old connection died in the sleep: the network is back, so go now
                self._woke = False
                backoff = 2.0
                continue
            try:
                await self._nap(backoff)
            except asyncio.CancelledError:
                break
            backoff = 2.0 if self._woke else min(60.0, backoff * 2)
            self._woke = False
        if mine():
            self.connected = False

    # A Mac that slept stops every clock asyncio waits on, so a retry 60 s away when the lid
    # closed is still 60 s away after it opens, and a tunnel that died in the sleep looks alive
    # until two pings go unanswered. The wall clock does jump: a gap of WAKE_GAP between two
    # looks one second apart means the Mac slept, and the tunnel is reopened right away.
    WAKE_GAP = 8.0

    async def _nap(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        last = time.time()
        while time.monotonic() < end:
            await asyncio.sleep(min(1.0, max(0.05, end - time.monotonic())))
            now = time.time()
            if now - last > self.WAKE_GAP:
                self._woke = True
                return
            last = now

    BEAT = 20.0   # an app-level ping the relay answers without waking: how it tells a live Mac from one that slept

    async def _watch_wake(self, ws) -> None:
        last = time.time()
        beat = 0.0
        while True:
            await asyncio.sleep(1.0)
            now = time.time()
            if time.monotonic() - beat >= self.BEAT:
                beat = time.monotonic()
                try:
                    await ws.send('{"op":"ping"}')   # byte for byte what the relay's auto-response matches
                except Exception:  # noqa: BLE001
                    return
            if now - last > self.WAKE_GAP:
                log.info("phone: the Mac slept for %.0fs; reopening the tunnel", now - last)
                self._woke = True
                await ws.close(1001, "the Mac woke from sleep")
                return
            last = now

    def set_hooks(self, hashes: list) -> None:
        """The hook addresses that exist, as hashes: sent to the relay now and again on every reconnect."""
        self._hooks = list(hashes)[:64]
        if self._ws is not None:
            self.loop.call_soon_threadsafe(lambda: self.loop.create_task(self._send({"op": "hooks", "hashes": self._hooks})))

    async def _hook(self, m: dict) -> None:
        status, text = 404, "no such hook"
        try:
            if self.on_hook is not None:
                status, text = await self.on_hook(str(m.get("hash") or ""), _unb64u(str(m.get("body") or "")), m.get("headers") if isinstance(m.get("headers"), dict) else {})
        except Exception as exc:  # noqa: BLE001
            log.warning("phone: a hook could not be taken: %s", exc)
            status, text = 500, "kcoder could not take it"
        await self._send({"op": "hook", "id": m.get("id"), "status": status, "text": text})

    async def _send(self, obj: dict) -> None:
        ws = self._ws
        if ws is not None:
            try:
                await ws.send(json.dumps(obj))
            except Exception:  # noqa: BLE001
                pass

    async def _dispatch(self, m: dict) -> None:
        op = m.get("op")
        ch = m.get("ch")
        if op == "open" and ch:
            if ch in self._channels:
                return
            try:
                local = await self.local_connect()
            except Exception as exc:  # noqa: BLE001
                log.warning("phone: could not open a local connection: %s", exc)
                await self._send({"op": "close", "ch": ch, "code": 4500, "reason": "kcoderd could not take the connection"})
                return
            self._channels[ch] = local
            self._sess[ch] = {"sid": _b64u(secrets.token_bytes(12)), "rx": -1, "tx": 0}
            self._set_phones()
            # The relay opens a channel for a new phone, and again for every phone that waited through a
            # tunnel reconnect (the Mac slept and woke). That phone's socket never closed, so it believes it
            # is signed in, but this local connection is new and knows nothing of it: its first tap came
            # back "unauthorized". Every channel therefore starts with a hello, and a phone that gets one
            # on a socket it already signed in on signs in again (a new phone ignores it).
            # The hello carries this connection's session id; the phone signs in when it gets it. A page
            # loaded before this protocol existed does not know the id and would never get through, so it
            # is also told the version of the web files: it reloads itself onto the new ones.
            try:
                await self._send({"op": "msg", "ch": ch, "data": self._seal(json.dumps({"type": "hello", "sid": self._sess[ch]["sid"]}))})
                release, _, web = self.version.partition("+")
                await self._send({"op": "msg", "ch": ch, "data": self._seal(json.dumps({"type": "version", "version": release, "installed": release, "web": web}))})
            except Exception as exc:  # noqa: BLE001
                log.debug("phone: hello on %s: %s", ch, exc)
            if self._channels.get(ch) is local:
                self._pumps[ch] = self.loop.create_task(self._pump(ch, local))
        elif op == "msg" and ch:
            local = self._channels.get(ch)
            if local is None:
                await self._send({"op": "close", "ch": ch, "code": 4404, "reason": "no such channel"})
                return
            st = self._sess.get(ch)
            data = str(m.get("data") or "")
            try:
                if st is not None and data.startswith("2."):
                    text = self._open2(st, data)
                else:
                    self._open(data)      # the old form: opened only to tell an old page from a phone with an old key
                    text = None
            except Exception:  # noqa: BLE001  a frame the key does not open: a phone with an old key, or noise
                await self._send({"op": "close", "ch": ch, "code": 4401, "reason": "the pairing key changed: scan the QR code again"})
                await self._drop(ch)
                return
            if text is None:
                self.dropped += 1
                log.debug("phone: dropped a frame on %s (an old page, another connection's frame, or one sent twice)", ch)
                return
            try:
                await local.send(text)
            except Exception:  # noqa: BLE001
                await self._drop(ch)
        elif op == "close" and ch:
            await self._drop(ch)
        elif op == "http":
            await self._http(m)
        elif op == "hook":
            self.loop.create_task(self._hook(m))

    async def _pump(self, ch: str, local) -> None:
        """The daemon's frames for one phone, sealed, to the relay."""
        try:
            async for raw in local:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", "replace")
                st = self._sess.get(ch)
                if st is None:
                    break
                await self._send({"op": "msg", "ch": ch, "data": self._seal2(st, raw)})
        except Exception:  # noqa: BLE001
            pass
        finally:
            if self._channels.get(ch) is local:
                self._channels.pop(ch, None)
                self._pumps.pop(ch, None)
                self._sess.pop(ch, None)
                await self._send({"op": "close", "ch": ch})
                self._set_phones()

    async def _drop(self, ch: str) -> None:
        local = self._channels.pop(ch, None)
        task = self._pumps.pop(ch, None)
        self._sess.pop(ch, None)
        if task is not None:
            task.cancel()
        if local is not None:
            try:
                await local.close()
            except Exception:  # noqa: BLE001
                pass
        self._set_phones()

    async def _close_all(self) -> None:
        for ch in list(self._channels):
            await self._drop(ch)

    def _set_phones(self) -> None:
        n = len(self._channels)
        if n != self.phones:
            self.phones = n
            try:
                self.on_phones(n)
            except Exception:  # noqa: BLE001
                pass

    async def _http(self, m: dict) -> None:
        rid = m.get("id")
        try:
            status, ctype, body = await self.loop.run_in_executor(None, self.serve_file, str(m.get("path") or "/"))
        except Exception as exc:  # noqa: BLE001
            status, ctype, body = 500, "text/plain; charset=utf-8", str(exc).encode()
        data = _b64u(body)
        if not data:
            await self._send({"op": "http", "id": rid, "status": status, "ctype": ctype, "body": "", "more": False})
            return
        for i in range(0, len(data), CHUNK):
            part = data[i:i + CHUNK]
            await self._send({"op": "http", "id": rid, "status": status, "ctype": ctype, "body": part, "more": i + CHUNK < len(data)})
