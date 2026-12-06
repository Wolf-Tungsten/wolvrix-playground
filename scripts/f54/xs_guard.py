"""Stop an over-budget simulation as soon as its first 20-second window ends."""

import argparse
import json
from pathlib import Path
import re
import selectors
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[0] == "--" else args.command
    progress = re.compile(rb"host_cycles=(\d+).*host_ms=(\d+)")
    child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    started = time.monotonic()
    cycles = 0
    checked = False
    report = {}
    pending = b""
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        while True:
            for key, _ in selector.select(timeout=0.1):
                chunk = key.fileobj.read1(65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    break
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                pending += chunk
                lines = pending.split(b"\n")
                pending = lines.pop()
                for line in lines:
                    match = progress.search(line)
                    if match:
                        cycles = int(match[1])
            elapsed = time.monotonic() - started
            if not checked and elapsed >= 20:
                checked = True
                projected = 50001 * elapsed / cycles if cycles else None
                report = {"seconds": elapsed, "cycles": cycles,
                          "cycles_per_second": cycles / elapsed,
                          "projected_seconds": projected,
                          "killed": projected is None or projected > 300}
                args.evidence.write_text(json.dumps(report, indent=2) + "\n")
                if report["killed"]:
                    child.kill()
            if not selector.get_map():
                break
    status = child.wait()
    report.update(exit_status=status, elapsed_seconds=time.monotonic() - started,
                  last_progress_cycles=cycles)
    args.evidence.write_text(json.dumps(report, indent=2) + "\n")
    return status if status >= 0 else 128 - status


if __name__ == "__main__":
    sys.exit(main())
