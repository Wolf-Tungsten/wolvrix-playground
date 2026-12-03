"""Verify F49 artifact hashes and the common SimTop FIRRTL input."""

import argparse
import json
from pathlib import Path
import re

from benchmark_grhsim_ir import digest


SIDES = ("single-clock", "complete", "gsim")


def identity(path):
    return json.loads(path.read_text())


def verify(path):
    records = identity(path)
    root = path.parent
    common = records["simtop_fir"]
    artifacts = records["artifacts"]
    if artifacts[common["path"]]["sha256"] != common["sha256"]:
        raise ValueError("SimTop.fir does not match its artifact registration")
    computed = {}
    for name, record in artifacts.items():
        expected = record["sha256"]
        if re.fullmatch(r"[0-9a-f]{64}", expected) is None:
            raise ValueError(f"{name}: invalid SHA-256 in {path}")
        artifact = root / name
        stat = artifact.stat()
        inode = stat.st_dev, stat.st_ino
        if inode not in computed:
            computed[inode] = digest(artifact)
        actual = computed[inode]
        if actual != expected:
            raise ValueError(f"{artifact}: expected SHA-256 {expected}, got {actual}")

    firrtl = root / common["path"]
    for side in SIDES:
        build = records["builds"][side]
        if build["record"] not in artifacts:
            raise ValueError(f"{side}: {build['record']} lacks an artifact registration")
        record = root / build["record"]
        evidence = identity(record)
        source = evidence["simtop_fir"]
        if source["sha256"] != common["sha256"] or not firrtl.samefile(root / source["path"]):
            raise ValueError(f"{side}: {record} records a different SimTop.fir SHA-256")
        allowed_status = ("planned", "verified") if side == "complete" else ("verified",)
        if evidence["status"] != build["status"] or build["status"] not in allowed_status:
            raise ValueError(f"{side}: invalid build status in {record} or {path}")
        print(f"{side}: SimTop.fir SHA-256 {common['sha256']} ({build['status']}, {record})", flush=True)
    print(f"PASS: verified {len(artifacts)} artifact hashes and {len(SIDES)} FIRRTL input records in {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identity", type=Path)
    args = parser.parse_args()
    try:
        verify(args.identity)
    except (KeyError, OSError, StopIteration, TypeError, ValueError) as error:
        parser.exit(1, f"inputs-check: {error}\n")


if __name__ == "__main__":
    main()
