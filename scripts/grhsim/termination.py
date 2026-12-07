"""Check ordered printing, exit status, and state at FIRRTL termination."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

from grhsim import simplify


STATE = re.compile(rb"^(?:state/)?q=([0-9a-f]+)$", re.MULTILINE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    reference = {}
    for stimulus in ("stop", "assert"):
        status, published, state, *effects = (args.work / f"{stimulus}.reference").read_text().splitlines()
        reference[stimulus] = {"exit_status": int(status), "published": int(published, 16),
                               "state": int(state, 16), "effects": effects}
    results = {}
    for route in ("event", "event-staged"):
        directory = args.work / route
        for stimulus, expected_code in (("stop", 7), ("assert", 1)):
            process = subprocess.run([str(directory / "driver"), stimulus], cwd=directory,
                                     capture_output=True, check=False)
            (directory / f"{stimulus}.stdout").write_bytes(process.stdout)
            (directory / f"{stimulus}.stderr").write_bytes(process.stderr)
            state = STATE.search(process.stdout)
            expected = reference[stimulus]
            expected_print = f"commit-old={expected['published']}"
            expected_effects = [expected_print]
            if stimulus == "assert":
                expected_effects.append("assertion failed")
            row = {"exit_status": process.returncode, "state": int(state[1], 16) if state else None,
                   "stdout_prefix": process.stdout.splitlines()[:3], "stderr": process.stderr}
            row["success"] = process.returncode == expected_code and row["stdout_prefix"] == [
                b"published=33", b"commit-old=33", b"last-public-value=33"
            ] and b"after-terminal=" not in process.stdout and (
                (b"assertion failed" in process.stderr) == (stimulus == "assert")) and (
                expected["exit_status"] == process.returncode and expected["published"] == 33 and
                expected["state"] == row["state"] == 91 and expected["effects"] == expected_effects)
            row["stdout_prefix"] = [line.decode() for line in row["stdout_prefix"]]
            row["stderr"] = row["stderr"].decode()
            results[f"{route}/{stimulus}"] = row
    same_state = all(results[f"event/{case}"]["state"] == results[f"event-staged/{case}"]["state"]
                     and results[f"event/{case}"]["state"] is not None for case in ("stop", "assert"))
    success = same_state and all(row["success"] for row in results.values())
    simplify.write_json(args.work / "summary.json", {"success": success, "same_commit_state": same_state,
                                                  "schedule_interpreter": reference, "cases": results})
    print(json.dumps(results, indent=2), file=sys.stdout)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
