"""Background jobs: long-running commands a session starts and gets back to.

A shell tool call is killed after ten minutes. Builds, test suites, installs
and deploys can outlive that, so an agent runs them as `kcoder job run --
<command>` instead. The daemon starts the command in the session's folder,
streams its output to the pane (with a stop button), and either returns the
result to the waiting `kcoder job` call or, when the agent has moved on,
sends the session a message with the result when the job ends.

Jobs live on the Session (`session.jobs`), their logs under
<session dir>/jobs/<id>.log, and a persisted `job` event marks each start
and end so the transcript shows them.

A job does not run under kcoderd itself. kcoderd starts a small runner
(kcoder/jobrun.py) detached; the runner starts the command with its output
going straight into the log file and writes the exit code to
<session dir>/jobs/<id>.exit when it ends. kcoderd only follows the log
file. So a job carries on while kcoderd restarts or updates, and the next
kcoderd picks it up from the saved job list (adopt): it follows the log from
where it now stands, or, when the job ended meanwhile, reads the exit code,
and either way the session gets the result as a message.
"""

from __future__ import annotations

import collections
import json
import os
import subprocess
import sys
import threading
import time

from . import compat

TAIL_BYTES = 64_000
KEEP_JOBS = 20
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jobrun.py")


class Job:
    def __init__(self, manager, session, jid: int, cmd: str, name: str, cwd: str, env: dict | None):
        self.manager = manager
        self.session = session
        self.id = jid
        self.cmd = cmd
        self.name = name or cmd[:60]
        self.cwd = cwd
        self.env = env
        self.started = time.time()
        self.ended: float | None = None
        self.exit: int | None = None
        self.status = "running"
        self.pid: int | None = None        # the runner's pid; the command runs in its process group
        self.proc = None                   # the runner, when this kcoderd started it
        self.tail: collections.deque = collections.deque()
        self.tail_len = 0
        self.waiters: list = []            # asyncio futures from job_wait
        self.notify = False                # a waiter gave up: message the session when it ends
        os.makedirs(os.path.join(session.dir, "jobs"), exist_ok=True)
        self.log_path = os.path.join(session.dir, "jobs", f"{jid}.log")
        self.exit_path = os.path.join(session.dir, "jobs", f"{jid}.exit")

    def start(self) -> None:
        with open(self.log_path, "ab") as log:
            log.write(f"$ {self.cmd}\n".encode())
        try:
            os.remove(self.exit_path)
        except OSError:
            pass
        offset = os.path.getsize(self.log_path)
        self.proc = subprocess.Popen([sys.executable, "-P", RUNNER, self.log_path, self.exit_path, self.cmd], cwd=self.cwd, env=self.env,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **compat.own_group())
        self.pid = self.proc.pid
        threading.Thread(target=self._follow, args=(offset,), daemon=True, name=f"kcoder-job-{self.id}").start()

    def _runner_alive(self) -> bool:
        if self.proc is not None:
            return self.proc.poll() is None
        return compat.pid_alive(self.pid or 0)

    def _keep(self, chunk: bytes) -> None:
        self.tail.append(chunk)
        self.tail_len += len(chunk)
        while self.tail_len > TAIL_BYTES and len(self.tail) > 1:
            self.tail_len -= len(self.tail.popleft())

    def _follow(self, offset: int) -> None:
        """Read the log as the command writes it, until the runner has written the exit code (or is
        gone without one: killed, or the machine restarted)."""
        code = None
        gone = 0.0
        try:
            with open(self.log_path, "rb") as f:
                f.seek(offset)
                while True:
                    over = os.path.exists(self.exit_path)       # looked at before the read: what is read after it is everything
                    chunk = f.read(65536)
                    if chunk:
                        self._keep(chunk)
                        self.manager.loop.call_soon_threadsafe(self.manager._record, self.session,
                                                               {"t": "job_output", "ts": time.time(), "id": self.id, "delta": chunk.decode("utf-8", "replace")[-8000:]})
                        continue
                    if over:
                        break
                    if not self._runner_alive():
                        gone = gone or time.monotonic()
                        if time.monotonic() - gone > 1.0:       # no exit code is coming
                            break
                    time.sleep(0.15)
        except (OSError, ValueError):
            pass
        ended = None
        try:
            with open(self.exit_path, "r", encoding="utf-8") as f:
                d = json.load(f)
            code, ended = int(d.get("exit")), float(d.get("ended") or 0) or None
        except (OSError, ValueError, TypeError):
            code = None
        if self.proc is not None:
            try:
                self.proc.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                pass
        try:
            self.manager.loop.call_soon_threadsafe(self._finished, code, ended)
        except RuntimeError:       # kcoderd is going down: the next one reads the exit file
            pass

    def _finished(self, code: int | None, ended: float | None = None) -> None:
        self.ended = ended or time.time()
        self.exit = code if code is not None else -9
        if self.status == "stopping":
            self.status = "stopped"
        elif code is None:
            self.status = "lost"          # the runner went without an exit code
        else:
            self.status = "done" if code == 0 else "failed"
        self.manager.on_job_end(self.session, self)

    def stop(self) -> None:
        if self.status != "running" or not self.pid:
            return
        self.status = "stopping"
        compat.kill_tree(self.pid)
        pid = self.pid

        def later():
            time.sleep(5)
            if self.status == "stopping" and self._runner_alive():
                compat.kill_tree(pid, force=True)
        threading.Thread(target=later, daemon=True).start()

    def tail_text(self, lines: int = 60) -> str:
        text = b"".join(self.tail).decode("utf-8", "replace")
        return "\n".join(text.splitlines()[-max(1, lines):])

    def info(self) -> dict:
        now = time.time()
        return {"id": self.id, "name": self.name, "cmd": self.cmd, "status": self.status, "exit": self.exit, "pid": self.pid,
                "started": self.started, "ended": self.ended, "seconds": round((self.ended or now) - self.started, 1),
                "log": self.log_path, "runner": True}


def _is_runner(pid: int) -> bool:
    """Is `pid` still a job runner? A pid can be handed to another program after a restart of the machine."""
    if not compat.pid_alive(pid):
        return False
    if compat.WINDOWS:
        return True
    try:
        out = subprocess.run(["ps", "-o", "command=", "-p", str(int(pid))], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    return "jobrun.py" in out


def adopt(manager, session) -> int:
    """kcoderd started: pick up the jobs the last one left running. A job still running is followed
    from where its log now stands; one that ended meanwhile is finished from its exit file. Both tell
    the session how they ended (nobody is waiting on them any more). A job with neither a runner nor an
    exit code (the machine restarted, or it was started by a kcoder without runners) is marked lost."""
    n = 0
    for j in session.meta.get("jobs") or []:
        if j.get("status") not in ("running", "stopping"):
            continue
        try:
            jid, pid = int(j.get("id") or 0), int(j.get("pid") or 0)
        except (TypeError, ValueError):
            jid = pid = 0
        exit_path = os.path.join(session.dir, "jobs", f"{jid}.exit")
        log_path = os.path.join(session.dir, "jobs", f"{jid}.log")
        if not (jid and j.get("runner") and os.path.exists(log_path) and (os.path.exists(exit_path) or _is_runner(pid))):
            j["status"] = "lost"
            j["ended"] = j.get("ended") or time.time()
            continue
        job = Job(manager, session, jid, str(j.get("cmd") or ""), str(j.get("name") or ""), "", None)
        job.started = float(j.get("started") or time.time())
        job.pid = pid
        job.status = j["status"]
        job.notify = j["status"] == "running"
        offset = 0
        try:
            offset = os.path.getsize(log_path)
            with open(log_path, "rb") as f:
                f.seek(max(0, offset - TAIL_BYTES))
                job._keep(f.read(TAIL_BYTES))
        except OSError:
            pass
        session.jobs[jid] = job
        threading.Thread(target=job._follow, args=(offset,), daemon=True, name=f"kcoder-job-{jid}").start()
        n += 1
    return n


def jobs_info(session) -> list:
    jobs = getattr(session, "jobs", None) or {}
    return [j.info() for j in sorted(jobs.values(), key=lambda j: j.id)][-KEEP_JOBS:]


def mark_lost(meta: dict) -> None:
    """Mark the running jobs of a saved list as gone (a session that is not being loaded)."""
    for j in meta.get("jobs") or []:
        if j.get("status") in ("running", "stopping"):
            j["status"] = "lost"
            j["ended"] = j.get("ended") or time.time()
