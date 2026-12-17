"""Check native DiffTest training and commit logs before scoring a CCD run."""

import json
from pathlib import Path
import sys

from measure import ENDPOINT, workload
from trace import trace
from x3d import check_command, stage_binary


def timing(path):
    lines = path.read_text().splitlines()
    if "Exit status: 0" not in map(str.strip, lines):
        raise ValueError(f"{path}: unsuccessful stage")
    elapsed, = [line.split()[-1] for line in lines if "Elapsed (wall clock)" in line]
    rss, = [int(line.split()[-1]) for line in lines if "Maximum resident set size" in line]
    seconds = 0
    for value in elapsed.split(":"):
        seconds = 60 * seconds + float(value)
    return {"wall_s": round(seconds, 2), "peak_rss_kib": rss}


def verify(root, engine):
    source = root / engine
    profile = source / "pgo"
    for phase in ("train", "use"):
        stage = source / phase
        exe, _ = stage_binary(stage, engine)
        if exe != stage / f"{engine}-compile/emu":
            raise ValueError(f"{exe}: expected native {engine} layout")
        if phase == "train":
            check_command(root, exe, profile)
    run = workload(profile, "train.log")
    if tuple(run[k] for k in ("instrCnt", "cycleCnt", "guest_cycles", "coremark_ms")) != ENDPOINT[engine]:
        raise ValueError(f"{profile}: unexpected CoreMark endpoint")
    folder = root / "trace" / engine
    if trace(folder / "emu.log") != json.loads((folder / "trace.json").read_text()):
        raise ValueError(f"{folder}: changed commit trace")
    stages = ["gen.time", "train/build.time", "pgo/train.time", "use/build.time"]
    return {name: timing(source / name) for name in stages}


if __name__ == "__main__":
    print(sys.argv[2], json.dumps(verify(Path(sys.argv[1]), sys.argv[2])))
