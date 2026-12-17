"""Collect source execution counts on an independent, unscored eight-core run."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "f62"))
import x3d
from measure import ENDPOINT, host_counters, workload


def main(directory, probe, *worker):
    folder, source = Path(directory).resolve(), Path(probe).resolve()
    side = "grhsim"
    if worker:
        folder.mkdir(parents=True)
    elif not all((folder / name).is_file() for name in ("plan.json", "coverage.json")):
        raise ValueError(f"{folder}: missing original coverage metadata")
    x3d.save(folder / "plan.json", dict(topology=x3d.topology(), source=str(source), monitor=x3d.MONITOR))
    if worker:
        x3d.launch(folder, side, source, worker)
    exe = folder / "image/use/gsim-compile/emu"
    digest = x3d.sha256(exe)
    if digest != x3d.sha256(source / "use/gsim-compile/emu"):
        raise ValueError("coverage executable changed")
    spans, profiles, inputs, smt, off = [], [], set(), [], []
    for cpu in x3d.CPUS:
        path = x3d.worker_dir(folder, side, cpu)
        x3d.check_command(path, exe)
        run = workload(path, "emu.log")
        if tuple(run[k] for k in ("instrCnt", "cycleCnt", "guest_cycles", "coremark_ms")) != ENDPOINT[side]:
            raise ValueError(f"cpu{cpu}: unexpected endpoint")
        host_counters(path, run)
        smt.append(run["peak_smt_peer_pct"])
        off.append(100 * abs(run["off_cpu_s"]) / run["wall_s"])
        if (run["binary"] != digest or run["cpu"] != cpu or smt[-1] > 5 or off[-1] > 1
                or not (path / "coverage.profraw").stat().st_size):
            raise ValueError(f"cpu{cpu}: invalid diagnostic worker")
        spans.append([(path / name).stat().st_mtime_ns for name in ("before", "after")])
        profiles.append(x3d.sha256(path / "coverage.profraw"))
        inputs.add(run["inputs"])
    starts, ends = zip(*spans)
    if max(starts) - min(starts) > 100_000_000 or min(ends) <= max(starts) or len(inputs) != 1:
        raise ValueError("incompatible coverage workers")
    x3d.check_barrier(folder, side, spans)
    placement = x3d.check_placement(json.loads((folder / "placement.json").read_text()), exe, spans)
    if placement["base"] != "0x555555554000":
        raise ValueError("unexpected executable mapping")
    summary = dict(profiles=profiles, placement=placement, binary=digest, inputs=inputs.pop(),
                   skew_ms=(max(starts) - min(starts)) / 1e6, max_smt_pct=max(smt), max_off_pct=max(off),
                   overlap_pct=100 * (min(ends) - max(starts)) / (max(ends) - min(starts)))
    x3d.save(folder / "coverage.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main(*sys.argv[1:])
