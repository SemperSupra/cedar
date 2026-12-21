"""One Linux subreaper per fixed offline test. Report only after shutdown."""
import ctypes
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import tempfile
import time

engine, = sys.argv[1:]
if engine not in ("driver", "offscreen"):
    sys.exit("unknown engine")
if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):  # PR_SET_CHILD_SUBREAPER
    sys.exit("cannot observe descendants")
start = time.monotonic()
with tempfile.TemporaryDirectory() as work:
    child = subprocess.Popen([sys.executable, Path(__file__).resolve().with_name(engine + ".py")],
                             stdout=subprocess.PIPE, start_new_session=True, cwd=work,
                             env=dict(os.environ, TMPDIR=work))
    try:
        data, _ = child.communicate(timeout=28)
    except subprocess.TimeoutExpired:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait()
        sys.exit("child deadline")
    reaped = 0
    while True:
        try:
            pid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            break
        if pid:
            reaped += 1
        elif time.monotonic() - start > 29:
            sys.exit("live descendants after grace period")
        else:
            time.sleep(.02)
    if child.returncode:
        sys.exit("bad child exit " + str(child.returncode))
    report = json.loads(data)
    if report["status"] != "passed":
        sys.exit("unexpected child report")
print(json.dumps(dict(report=report, reaped=reaped, remaining=0,
                      seconds=round(time.monotonic()-start, 3),
                      maxrss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)))
