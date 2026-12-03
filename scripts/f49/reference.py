"""Freeze the event-model CoreMark 50k Difftest reference."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from benchmark_grhsim_ir import FAILURE, digest
from coremark_trace import first_mismatch, read_run


F41_ENDPOINT = {
    "instructions": 73580,
    "design_cycle": 49996,
    "simulator_cycle": 50001,
    "pc": "0x80001312",
}


def summarize(metadata, commits):
    return {
        "endpoint": {
            "instructions": metadata["instructions"],
            "design_cycle": metadata["cycles"],
            "simulator_cycle": metadata["guest_cycles"],
            "pc": metadata["pc"],
        },
        "commit_records": len(commits),
        "uart_observations": len(metadata["uart"]["events"]),
        "difftest": metadata["difftest"],
        "image": metadata["image"],
        "reference_model": metadata["reference_model"].removeprefix("The reference model is "),
    }


def read_coremark(path):
    metadata, traces = read_run(path, F41_ENDPOINT["simulator_cycle"])
    commits = [trace for trace in traces if trace.event == "commit"]
    summary = summarize(metadata, commits)
    if (Path(summary["image"]).name != "coremark-2-iteration.bin"
            or Path(summary["reference_model"]).name != "riscv64-nemu-interpreter-so"):
        raise ValueError(f"{path}: unexpected CoreMark image or NEMU reference")
    log = path.read_text(errors="replace")
    for line in log.splitlines():
        if not line.startswith("[PERF ]") and (failure := FAILURE.search(line)):
            raise ValueError(f"{path}: simulator failure marker {failure[0]!r}")
    if "[CYCLE_LIMIT] cycles=50000 max_cycles=50000" not in log:
        raise ValueError(f"{path}: missing CoreMark 50k cycle-limit marker")
    return metadata, traces, commits, summary


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def keep_commit_content(commit):
    return commit.index, commit.event, commit.pc, commit.inst, commit.detail


def compare_gsim(path, event_commits):
    _, _, gsim_commits, gsim_summary = read_coremark(path)
    return {
        "log": str(path),
        **gsim_summary,
        "first_commit_difference_ignoring_cycles": first_mismatch(
            gsim_commits, event_commits, keep_commit_content),
        "first_architectural_commit_difference": first_mismatch(
            gsim_commits, event_commits, lambda commit: commit.architectural()),
    }


def freeze(log, output, evidence):
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".reference-", dir=output.parent) as directory:
        staging = Path(directory)
        log_path = staging / "coremark-50k.log"
        evidence_path = staging / "coremark-50k.json"
        shutil.copyfile(log, log_path)
        write_json(evidence_path, evidence)
        with (staging / "SHA256SUMS").open("w") as checksums:
            for path in (log_path, evidence_path):
                checksums.write(f"{digest(path)}  {path.name}\n")
        staging.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event-log", type=Path, required=True)
    parser.add_argument("--gsim-log", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--comparison", type=Path, required=True)
    args = parser.parse_args()

    metadata, traces, event_commits, summary = read_coremark(args.event_log)
    comparison = {
        "event": {"log": str(args.event_log), **summary},
        "f41_endpoint": F41_ENDPOINT,
        "f41_endpoint_matches": summary["endpoint"] == F41_ENDPOINT,
    }
    try:
        comparison["gsim"] = compare_gsim(args.gsim_log, event_commits)
    except (OSError, ValueError) as error:
        comparison["gsim"] = {"log": str(args.gsim_log), "error": str(error)}
    write_json(args.comparison, comparison)
    if not comparison["f41_endpoint_matches"]:
        raise SystemExit(f"{args.event_log}: event endpoint differs from F41: {summary['endpoint']}")

    freeze(args.event_log, args.output, {
        **summary,
        "trace": [asdict(trace) for trace in traces],
        "uart": metadata["uart"],
    })
    print(f"Validated {len(event_commits):,} commit records and "
          f"{summary['uart_observations']} UART observations")
    print(json.dumps(comparison, indent=2))


if __name__ == "__main__":
    main()
