"""Profile one simulator within an eight-worker F62 batch. No speed scores."""

import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "f62"))
import x3d
from measure import measure, workload
from x3d_reference import check_reference


V146 = ("659b29d8311cf1b6eff7ff9991dd0d1d77287737ecbfba6461d5f0946628dada",
        "0453ae57e57c509a8d90102c858539d2ad7b2b9ec55a2efbe2c7c0a63daad7a6")


def identity(source, side):
    pair = x3d.sha256(source / "use/gsim-compile/emu"), x3d.sha256(source / "pgo/default.profdata")
    if side == "gsim":
        check_reference(*pair)
    elif side != "grhsim" or pair != V146:
        raise ValueError("expected F62 V146src or the fixed GSIM")
    return pair


def audit(folder, source):
    side = folder.name
    exe = folder / "image/use/gsim-compile/emu"
    binary, profile = identity(source, side)
    if x3d.sha256(exe) != binary:
        raise ValueError("unexpected executable")
    training = workload(source / "pgo", "train.log")
    runs, spans = [], []
    for cpu in x3d.CPUS:
        path = x3d.worker_dir(folder, side, cpu)
        x3d.check_command(path, exe)
        run = measure(path, training)
        if run != json.loads((path / "result.json").read_text()):
            raise ValueError(f"{path}: measurement changed")
        if (run["binary"], run["profile"]) != (binary, profile):
            raise ValueError(f"{path}: mismatched PGO inputs")
        events = {"task-clock", "duration_time", "cycles:u", "instructions:u"}
        rows = csv.reader((path / "stat.csv").read_text().splitlines())
        times = {int(r[3]) for r in rows if r and not r[0].startswith("#") and r[2] != "duration_time"}
        if run["events"].keys() != events or len(times) != 1:
            raise ValueError(f"{path}: unexpected or multiplexed counters")
        spans.append([(path / name).stat().st_mtime_ns for name in ("before", "after")])
        runs.append(run)
    x3d.check_barrier(folder, side, spans)
    batch = x3d.summarize(side, runs, spans)
    snapshots = json.loads((folder / "placement.json").read_text())
    placement = x3d.check_placement(snapshots, exe, spans)
    if placement["base"] != "0x555555554000" or not (folder / "cpu2/perf.data").stat().st_size:
        raise ValueError("unexpected image base or missing CPU 2 recording")
    return dict(side=side, binary=binary, profile=profile, pid=snapshots[0][2]["pid"],
                inputs=batch["inputs"], cpu2=runs[2]["events"], placement=placement,
                **{k: batch[k] for k in ("skew_ms", "overlap_pct", "max_smt_pct", "max_off_pct")})


def main(action, directory, grh, gs, *worker):
    folder = Path(directory).resolve()
    source = Path({"grhsim": grh, "gsim": gs}[folder.name]).resolve()
    identity(source, folder.name)
    if action == "record":
        folder.mkdir(parents=True)
    elif action != "verify":
        raise ValueError(action)
    elif not all((folder / name).is_file() for name in ("plan.json", "capture.json")):
        raise ValueError(f"{folder}: missing original capture metadata")
    x3d.save(folder / "plan.json", dict(topology=x3d.topology(), source=str(source), cpu=2, monitor=x3d.MONITOR))
    if action == "record":
        x3d.launch(folder, folder.name, source, worker)
    report = audit(folder, source)
    x3d.save(folder / "capture.json", report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main(*sys.argv[1:])
