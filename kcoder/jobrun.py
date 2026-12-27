"""The runner of one background job (see kcoder/jobs.py).

kcoderd starts it detached, as `python -P jobrun.py <log> <exit file> <command>`
in the job's folder with the job's environment. It runs the command with its
output going straight into the log file, waits for it, and writes the exit
code to the exit file. Nothing here talks to kcoderd, so the job carries on
when kcoderd stops or restarts: the next kcoderd reads the log and the exit
file (jobs.adopt).

Standard library only: it runs as a plain script, not as part of the package.
"""

import json
import os
import signal
import subprocess
import sys
import time


def main() -> int:
    if len(sys.argv) != 4:
        return 2
    log_path, exit_path, cmd = sys.argv[1:4]

    def stay(signum, frame):      # a stop reaches the whole group: the command ends, and this still writes its exit code
        pass
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, stay)
            except (OSError, ValueError):
                pass
    try:
        with open(log_path, "ab") as log:
            proc = subprocess.Popen(cmd, shell=True, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            code = proc.wait()
    except OSError as exc:
        try:
            with open(log_path, "ab") as log:
                log.write(f"kcoder job: could not start the command: {exc}\n".encode())
        except OSError:
            pass
        code = 127
    tmp = exit_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"exit": code, "ended": time.time()}, f)
    os.replace(tmp, exit_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
