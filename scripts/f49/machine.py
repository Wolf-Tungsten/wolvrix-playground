"""Read the F49 machine configuration and select available build CPUs."""

import argparse
import json
import os
from pathlib import Path


def load():
    return json.loads(Path(__file__).with_name("machine.json").read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--exclude", type=int)
    selection.add_argument("--measurement-cpu", action="store_true")
    args = parser.parse_args()
    if args.measurement_cpu:
        print(load()["measurement_cpu"])
        return
    # Linux sched_getaffinity excludes CPUs that are offline or outside the cpuset.
    cpus = os.sched_getaffinity(0)
    if args.exclude not in cpus:
        parser.error(f"measurement CPU {args.exclude} is offline or outside the cpuset")
    build_cpus = sorted(cpus - {args.exclude})
    if not build_cpus:
        parser.error("no CPUs available for builds")
    print(",".join(map(str, build_cpus)))


if __name__ == "__main__":
    main()
