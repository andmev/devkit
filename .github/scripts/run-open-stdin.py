#!/usr/bin/env python3
"""Run a command with stdin attached to an open pipe that never gets data or EOF.

A test that reads the real sys.stdin waits forever in this state (a background agent task
keeps stdin open). CI steps get a closed stdin, so without this wrapper such a test passes in
CI and hangs on the Mac. Usage: run-open-stdin.py SECONDS COMMAND [ARGS...]
Exit code: the command's exit code, or 124 when it is still running after SECONDS.
"""
import subprocess, sys

timeout, cmd = float(sys.argv[1]), sys.argv[2:]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE)    # we keep the write end open, write nothing
try:
    sys.exit(p.wait(timeout=timeout))
except subprocess.TimeoutExpired:
    p.kill()
    p.wait()
    print("run-open-stdin: %s still ran after %.0f s with an open stdin (a test reads the real "
          "stdin?)" % (" ".join(cmd), timeout), file=sys.stderr)
    sys.exit(124)
