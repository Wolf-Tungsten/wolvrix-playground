"""Compare paired, unbounded CoreMark runs. Never pool different builds."""

import json
from pathlib import Path
from statistics import median
import sys


def compare(root, labels):
    samples = {side: [] for side in ("grhsim", "gsim")}
    if not labels or len(labels) != len(set(labels)):
        raise ValueError("provide distinct pair labels")
    for label in labels:
        for side, runs in samples.items():
            path = root / "measure" / f"{label}-{side}" / "result.json"
            result = json.loads(path.read_text())
            l3 = result.get("peak_l3_peer_pct", result["peak_peer_pct"])
            smt = result.get("peak_smt_peer_pct", result["peak_peer_pct"])
            off_cpu = result["off_cpu_s"] / result["wall_s"] * 100
            if l3 > 10 or smt > 5 or abs(off_cpu) > 1:
                raise ValueError(f"{path}: noisy sample (L3 {l3:.2f}%, SMT {smt:.2f}%, off CPU {off_cpu:.2f}%)")
            if runs and any(result[key] != runs[0][key] for key in (
                    "profile", "binary", "guest_cycles", "cycleCnt", "instrCnt", "coremark_ms")):
                raise ValueError(f"{path}: binary, profile or endpoint changed")
            runs.append(result)
    reference = samples["grhsim"][0]
    if any(reference[key] == samples["gsim"][0][key] for key in ("binary", "profile")):
        raise ValueError("expected separate simulator binaries and LLVM profiles")
    for runs in samples.values():
        for run in runs:
            if run.get("train_slp", 1) != reference.get("train_slp", 1):
                raise ValueError("incompatible LLVM training options")
            if run["events"].keys() != reference["events"].keys():
                raise ValueError("incompatible perf events")
            if run.get("options") != reference.get("options"):
                raise ValueError("incompatible compiler flags")
            if any(run[key] != reference[key] for key in (
                    "cpu", "inputs", "pc", "crc", "dram_reads", "dram_writes")):
                raise ValueError("incompatible pair")
    summary = {"labels": labels, "train_slp": reference.get("train_slp", 1),
               "cpu": reference["cpu"], "inputs": reference["inputs"]}
    if "options" in reference:
        summary["options"] = reference["options"]
    for side, runs in samples.items():
        summary[side] = {
            "binary": runs[0]["binary"],
            "profile": runs[0]["profile"],
            "wall_s": median(run["wall_s"] for run in runs),
            "simulation_hz": median(run["simulation_hz"] for run in runs),
            "instructions": median(run["events"]["instructions:u"] for run in runs),
            "cycles": median(run["events"]["cycles:u"] for run in runs),
            "branches": median(run["events"]["branches:u"] for run in runs),
            "branch_misses": median(run["events"]["branch-misses:u"] for run in runs),
            "max_off_cpu_s": max(abs(run["off_cpu_s"]) for run in runs),
            "max_peer_pct": max(run["peak_peer_pct"] for run in runs),
            "max_l3_peer_pct": max(run.get("peak_l3_peer_pct", run["peak_peer_pct"]) for run in runs),
            "max_smt_peer_pct": max(run.get("peak_smt_peer_pct", run["peak_peer_pct"]) for run in runs),
        }
        for event in ("ic_cache_fill_sys:u", "ic_cache_fill_l2:u"):
            if all(event in run["events"] for run in runs):
                summary[side][event] = median(run["events"][event] for run in runs)
    grh, gsim = summary["grhsim"], summary["gsim"]
    summary.update(
        wall_speedup=gsim["wall_s"] / grh["wall_s"],
        rate_speedup=grh["simulation_hz"] / gsim["simulation_hz"],
        cycles_speedup=gsim["cycles"] / grh["cycles"],
        instruction_reduction=1 - grh["instructions"] / gsim["instructions"],
        target_wall_s=gsim["wall_s"] / 3,
        above_3x=gsim["wall_s"] > 3 * grh["wall_s"],
        paired_speedups=[base["wall_s"] / candidate["wall_s"]
                         for base, candidate in zip(samples["gsim"], samples["grhsim"])],
    )
    return summary


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    report = compare(directory, sys.argv[2:])
    (directory / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))
