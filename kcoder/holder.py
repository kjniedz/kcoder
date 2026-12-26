"""The keeper of one session's claude process, so that process outlives kcoderd.

A session's claude process holds whatever it left running in the background: agents, backgrounded
commands, workflows. As a child of kcoderd, talking over pipes, it died with every restart (an
update, a crash), and that work with it. So kcoderd starts this small process instead; it starts
claude with ordinary pipes (nothing changes for Claude Code) and listens on a loopback port:

    kcoderd  <-- TCP 127.0.0.1, token -->  holder  <-- pipes -->  claude

kcoderd -> holder, one line each:   <token>            first, or the connection is dropped
                                    I<line>            a line for claude's stdin
                                    C                  close claude's stdin (it finishes and exits)
                                    K                  stop claude and everything it started
holder -> kcoderd, one line each:   O<line>            a line claude wrote to stdout
                                    E<line>            ... to stderr
                                    X<code>            claude exited

While nobody is connected (kcoderd is restarting) what claude writes is kept and handed to the
next connection. A holder nobody connects to for ORPHAN_SECONDS, or whose session folder is gone,
stops claude and exits; so does one that gets SIGTERM.

Started as `python -P -m kcoder.holder`, with one JSON line on stdin: {args, cwd, dir, key}. It
answers with one JSON line on stdout, the record it also writes to <dir>/holder.json:
{pid, claude_pid, port, token, key, started}, or {error}.
"""

from __future__ import annotations

import collections
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time

from . import compat

RECORD = "holder.json"
ORPHAN_SECONDS = 6 * 3600        # nobody connected for this long: stop
BACKLOG_BYTES = 32 * 1024 * 1024  # kept for the next connection at most
LINGER_SECONDS = 60               # after claude exited with nobody connected


def record_path(folder: str) -> str:
    return os.path.join(folder, RECORD)


def read_record(folder: str) -> dict | None:
    """The record of a holder that is still running, or None."""
    try:
        with open(record_path(folder), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or not compat.pid_alive(int(rec.get("pid") or 0)):
        return None
    return rec


def stop(folder: str) -> None:
    """Stop the holder of this folder, and its claude, if one is running."""
    rec = read_record(folder)
    if rec:
        compat.terminate(int(rec["pid"]))
    try:
        os.remove(record_path(folder))
    except OSError:
        pass


class Holder:
    def __init__(self, spec: dict):
        self.spec = spec
        self.folder = spec["dir"]
        self.token = secrets.token_hex(24)
        self.proc = None
        self.lock = threading.Condition()
        self.backlog: collections.deque = collections.deque()
        self.backlog_bytes = 0
        self.client = None                 # the connected socket
        self.alone_since = time.monotonic()
        self.exited = False
        self.told = False                  # the exit reached kcoderd

    # ---- claude --------------------------------------------------------------

    def spawn(self) -> None:
        args = list(self.spec["args"])
        last = None
        for attempt in range(4):           # Claude Code replaces its binary in place when it updates
            try:
                self.proc = subprocess.Popen(args, cwd=self.spec.get("cwd") or None, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, **compat.own_group())
                return
            except FileNotFoundError as exc:
                last = exc
                time.sleep(1.5)
                try:
                    from .providers import CLAUDE_BIN, claude_path
                    args[0] = claude_path() or CLAUDE_BIN
                except Exception:  # noqa: BLE001
                    pass
        raise RuntimeError(f"the `claude` CLI could not be started (not on PATH, or Claude Code was mid-update). Try again in a moment. ({last})")

    def put(self, frame: bytes) -> None:
        with self.lock:
            self.backlog.append(frame)
            self.backlog_bytes += len(frame)
            while self.client is None and self.backlog_bytes > BACKLOG_BYTES and len(self.backlog) > 1:
                self.backlog_bytes -= len(self.backlog.popleft())
            self.lock.notify_all()

    def pump(self, stream, mark: bytes) -> None:
        try:
            for line in stream:
                self.put(mark + (line if line.endswith(b"\n") else line + b"\n"))
        except (OSError, ValueError):
            pass

    def watch(self) -> None:
        out = threading.Thread(target=self.pump, args=(self.proc.stdout, b"O"), daemon=True)
        err = threading.Thread(target=self.pump, args=(self.proc.stderr, b"E"), daemon=True)
        out.start()
        err.start()
        code = self.proc.wait()
        out.join(5)
        err.join(5)
        self.put(b"X%d\n" % code)
        with self.lock:
            self.exited = True
            self.lock.notify_all()

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            compat.kill_tree(self.proc.pid)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                compat.kill_tree(self.proc.pid, force=True)

    # ---- the connection --------------------------------------------------------

    def sender(self) -> None:
        """Hands the backlog to whoever is connected, in order; a frame that did not go out stays first."""
        while True:
            with self.lock:
                while self.client is None or not self.backlog:
                    self.lock.wait(1.0)
                conn, frame = self.client, self.backlog[0]
            try:
                conn.sendall(frame)
            except OSError:
                self.drop(conn)
                continue
            with self.lock:
                if self.backlog and self.backlog[0] is frame:
                    self.backlog.popleft()
                    self.backlog_bytes -= len(frame)
                if frame[:1] == b"X":
                    self.told = True
                self.lock.notify_all()

    def drop(self, conn) -> None:
        with self.lock:
            if self.client is conn:
                self.client = None
                self.alone_since = time.monotonic()
        try:
            conn.close()
        except OSError:
            pass

    def receive(self, conn) -> None:
        try:
            f = conn.makefile("rb")
            first = f.readline().strip()
            if not secrets.compare_digest(first, self.token.encode()):
                conn.close()
                return
            with self.lock:
                old, self.client = self.client, conn
                self.lock.notify_all()
            if old is not None:
                try:
                    old.close()
                except OSError:
                    pass
            for line in f:
                kind, data = line[:1], line[1:]
                try:
                    if kind == b"I":
                        self.proc.stdin.write(data)
                        self.proc.stdin.flush()
                    elif kind == b"C":
                        self.proc.stdin.close()
                    elif kind == b"K":
                        self.kill()
                except (BrokenPipeError, OSError, ValueError):
                    pass
        except OSError:
            pass
        self.drop(conn)

    def accept(self, server) -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self.receive, args=(conn,), daemon=True).start()

    # ---- life ------------------------------------------------------------------

    def run(self) -> int:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(4)
        self.spawn()
        record = {"pid": os.getpid(), "claude_pid": self.proc.pid, "port": server.getsockname()[1], "token": self.token,
                  "key": self.spec.get("key") or "", "started": time.time()}
        os.makedirs(self.folder, exist_ok=True)
        path = record_path(self.folder)
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f)
        os.replace(path + ".tmp", path)
        sys.stdout.write(json.dumps(record) + "\n")
        sys.stdout.flush()
        _leave_stdio()
        for target, args in ((self.watch, ()), (self.sender, ()), (self.accept, (server,))):
            threading.Thread(target=target, args=args, daemon=True).start()
        done_at = None
        while True:
            time.sleep(0.2 if done_at else 2.0)
            with self.lock:
                alone = self.client is None
                exited = self.exited
            if exited:
                done_at = done_at or time.monotonic()
                if self.told or time.monotonic() - done_at > LINGER_SECONDS or not os.path.isdir(self.folder):
                    break                  # the exit was told, or nobody came to hear it
            elif alone and (time.monotonic() - self.alone_since > ORPHAN_SECONDS or not os.path.isdir(self.folder)):
                self.kill()                # nobody is coming back for this one
        time.sleep(0.2)                    # let the last frame leave
        try:
            with open(path, encoding="utf-8") as f:
                if json.load(f).get("pid") == os.getpid():
                    os.remove(path)
        except (OSError, ValueError):
            pass
        return 0


def _leave_stdio() -> None:
    """kcoderd read the record and closed its end: nothing of ours may write to those pipes again."""
    try:
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        os.close(null)
    except OSError:
        pass


def main() -> int:
    import signal
    try:
        spec = json.loads(sys.stdin.readline())
        holder = Holder(spec)
    except Exception as exc:  # noqa: BLE001
        sys.stdout.write(json.dumps({"error": f"bad spec: {exc}"}) + "\n")
        return 2

    def on_term(*_):
        holder.kill()
        try:
            os.remove(record_path(holder.folder))
        except OSError:
            pass
        os._exit(0)

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, on_term)
        except (ValueError, OSError):
            pass
    try:
        return holder.run()
    except Exception as exc:  # noqa: BLE001
        try:
            sys.stdout.write(json.dumps({"error": str(exc)}) + "\n")
            sys.stdout.flush()
        except Exception:  # noqa: BLE001
            pass
        holder.kill()
        return 1


if __name__ == "__main__":
    sys.exit(main())
