"""Starts one command, waits, and writes what the system says about it. `measure.py` runs this file in its own process.

It stays this small for a reason. On Linux the peak memory of a new process is never below that of the process that
started it, so the starter has to be smaller than the command. It writes its own size too, as the lower limit.

Usage: python -I -S _run_one.py REPORT_FD COMMAND [ARGUMENT ...]
Report: exit code, start and end on the monotonic clock in ns, CPU time in ns, peak and lower limit in bytes.
"""

import os
import sys
import time


def main() -> None:
    report, command = int(sys.argv[1]), sys.argv[2:]
    os.set_inheritable(report, False)
    unit = 1 if sys.platform == "darwin" else 1024
    try:
        with open("/proc/self/statm") as file:
            floor = int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except OSError:
        floor = 0
    started = time.monotonic_ns()
    try:
        pid = os.posix_spawnp(command[0], command, os.environ)
    except OSError:
        os.write(report, b"not_started")
        return
    _, status, used = os.wait4(pid, 0)
    ended = time.monotonic_ns()
    cpu = int((used.ru_utime + used.ru_stime) * 1e9)
    numbers = (os.waitstatus_to_exitcode(status), started, ended, cpu, used.ru_maxrss * unit, floor)
    os.write(report, " ".join(map(str, numbers)).encode())


main()
