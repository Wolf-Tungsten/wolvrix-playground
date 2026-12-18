"""Compare fresh native builds using per-stage wall time and cgroup v2 peaks."""

import json
from pathlib import Path
import sys

from alignment import summarize
from native_check import timing


def peak(stage, scopes):
    def read(when):
        path = stage / f"cgroup.{when}.tsv"
        fields = {}
        for line in path.read_text().splitlines():
            key, value = line.split("\t")
            if key == "memory.events":
                key, value = value.split()
            fields[key] = value
        if (int(fields["memory.max"]) != 140 * 2**30 or int(fields["memory.swap.max"]) or
                any(int(fields[k]) for k in ("max", "oom", "oom_kill", "oom_group_kill"))):
            raise ValueError(f"{path}: unexpected memory limits or memory pressure")
        return fields["path"], int(fields["memory.peak"])

    original, start = read("before")
    scope, end = read("after")
    if original != scope or scope in scopes or end <= start:
        raise ValueError(f"{stage}: missing or reused memory measurement")
    scopes.add(scope)
    return end


def collect(root, engine, scopes, cpus, jobs):
    source = root / engine
    pgo = source / "pgo"
    result = {}
    for phase in ("gen", "fast", "train", "use"):
        stage = source / phase
        log = source / "gen.time" if phase == "gen" else stage / "build.time"
        command = log.read_text().splitlines()[0].split()
        if cpus != command[command.index("-c") + 1]:
            raise ValueError(f"{log}: unexpected CPU set")
        if phase != "gen":
            options = (stage / "options").read_text().split()
            flags = [flag for flag in options if flag.startswith("-fprofile-")]
            expected = {"fast": [], "train": [f"-fprofile-generate={pgo}"],
                        "use": [f"-fprofile-use={pgo}/default.profdata"]}
            if (f"-j{jobs}" not in command or flags != expected[phase] or
                    not {"-O3", "-march=native"}.issubset(options) or
                    ("-fno-slp-vectorize" in options) != (phase == "train" or engine == "verilator")):
                raise ValueError(f"{stage}: different optimization or parallelism")
        result[phase] = {**timing(log), "peak_bytes": peak(stage, scopes)}
    result["training"] = timing(pgo / "train.time")
    for name, phases in (("plain_total", ("gen", "fast")), ("pgo_compile", ("train", "use")),
                         ("pgo_total", ("gen", "train", "training", "use"))):
        result[name] = {"wall_s": round(sum(result[p]["wall_s"] for p in phases), 2)}

    # Strip the interleaved commit records before checking the UART output.
    runs = [summarize(root / sub / engine, root / sub / engine / "console.log")
            for sub in ("plain-trace", "trace")]
    if runs[0] != runs[1]:
        raise ValueError(f"{engine}: plain and PGO CoreMark results differ")
    return result


if __name__ == "__main__":
    if sys.argv[1] == "--sv":
        root, cpus, jobs = sys.argv[2:]
        builds = (("grhsim", root), ("verilator", root))
    else:
        grhsim, gsim, cpus, jobs = sys.argv[1:]
        builds = (("grhsim", grhsim), ("gsim", gsim))
    scopes = set()
    results = {engine: collect(Path(root), engine, scopes, cpus, jobs) for engine, root in builds}
    print(json.dumps(results, indent=2))
