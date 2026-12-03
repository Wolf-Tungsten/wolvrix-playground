"""Build and verify the complete and single-clock F49 candidates."""

import argparse
import filecmp
from pathlib import Path
import shlex
import subprocess
import time

from coremark_trace import Trace, compare_uart, first_mismatch
from reference import F41_ENDPOINT, read_coremark
from run_perf import EXPECTED, digest, environment, save
from tuning import partition, read, verify_correctness


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "ptmp/firrtl-ingest/F49"
FROZEN = WORK / "frozen"
SINGLE_CLOCK_FROZEN = WORK.parent / "F48/frozen-cap64"
CHECKPOINT = "xiangshan_grhsim.json"
GENERATION_IDENTITY = "generation-identity.json"
PARTITION_STATS = ("compute_supernodes", "compute_data_dag_edges", "compute_dependency_dag_edges")
PARTITION_MEMBERS = ("ordinal", "partition", "operation_symbols")


def generated_files(path):
    return {
        file.relative_to(path) for file in path.rglob("*")
        if file.is_file() and file.name != GENERATION_IDENTITY
        and file.suffix not in (".o", ".a", ".pch")
    }


def compare_sources(frontier, candidate):
    """Compare generation output while excluding identity and compiled artifacts."""
    if not ((frontier / "manifest.json").is_file() and (candidate / "manifest.json").is_file()):
        raise ValueError("Both models must contain a generated manifest")
    old_files, new_files = generated_files(frontier), generated_files(candidate)
    added = sorted(str(file) for file in new_files - old_files)
    removed = sorted(str(file) for file in old_files - new_files)
    changed = [str(file) for file in sorted(old_files & new_files)
               if not filecmp.cmp(frontier / file, candidate / file, shallow=False)]
    return {"identical": not (added or removed or changed), "added": added,
            "removed": removed, "changed": changed, "files_compared": len(old_files & new_files)}


def verify_complete_partition(frontier, candidate):
    """Check the frozen checkpoint identity and the ordered Compute membership."""
    sha256, name = (FROZEN / "SHA256SUMS").read_text().split()
    if name != CHECKPOINT:
        raise ValueError(f"Invalid checkpoint checksum entry: {name}")
    control = frontier / "model"
    trial = candidate / "model"
    for model in (control, trial):
        identity = read(model / GENERATION_IDENTITY)
        if identity["inputs"]["checkpoint"]["sha256"] != sha256:
            raise ValueError(f"{model}: wrong complete checkpoint")
    old_manifest, new_manifest = (read(model / "manifest.json") for model in (control, trial))
    counts = []
    for model in (control, trial):
        activation = read(model / "activation-stats.json")
        counts.append({key: activation[key] for key in PARTITION_STATS})
    old_members, new_members = ([tuple(row[key] for key in PARTITION_MEMBERS)
                                 for row in manifest["compute_functions"]]
                                for manifest in (old_manifest, new_manifest))
    report = {**counts[1], "same_ordered_compute_members": old_members == new_members,
              "same_compute_graph_statistics": counts[0] == counts[1],
              "checkpoint_sha256": sha256,
              "reference_manifest_sha256": digest(control / "manifest.json"),
              "candidate_manifest_sha256": digest(trial / "manifest.json"),
              "generation_identity_sha256": digest(trial / GENERATION_IDENTITY)}
    save(candidate / "partition.json", report)
    if not report["same_ordered_compute_members"] or not report["same_compute_graph_statistics"]:
        raise ValueError(f"{candidate}: complete partition differs from {frontier}")
    print(f"Verified {len(new_members):,} ordered Compute memberships against {frontier}")
    return report


def verify_complete(log, reference, evidence):
    """Compare every commit and UART observation with the frozen event run."""
    accepted = read(reference / "coremark-50k.json")
    metadata, traces, _, summary = read_coremark(log)
    difference = first_mismatch([Trace(**row) for row in accepted["trace"]], traces,
                                lambda row: row)
    uart = compare_uart(accepted["uart"], metadata["uart"])
    endpoint = [summary["endpoint"][key] for key in F41_ENDPOINT]
    matches = (all(summary[key] == accepted[key] for key in summary)
               and summary["endpoint"] == F41_ENDPOINT
               and summary["commit_records"] == 72349
               and summary["uart_observations"] == 35
               and summary["difftest"] is True
               and difference is None and uart["text_matches"]
               and uart["first_observation_difference"] is None)
    report = {**summary, "endpoint_values": endpoint, "log": str(log),
              "reference": str(reference), "first_trace_difference": difference,
              "uart_comparison": uart, "correctness_ok": matches}
    save(evidence, report)
    if not matches:
        raise ValueError(f"{log}: complete model differs from the frozen CoreMark reference; see {evidence}")
    print(f"Verified {summary['commit_records']:,} commit records and "
          f"{summary['uart_observations']} UART observations; endpoint {endpoint}")
    return report


def run_target(args, output, report, target, variables, logs):
    log = output / f"{target.removeprefix('_f49-')}.log"
    command = [*args.make, target, *(f"{key}={value}" for key, value in variables.items())]
    entry = {"step": target, "log": str(log), "logs": [str(path) for path in logs]}
    report["steps"].append(entry)
    start = time.monotonic()
    print(f"{output.name}: {target}", flush=True)
    env = environment()
    scratch = variables["F49_CANDIDATE"] / "tmp"
    scratch.mkdir(exist_ok=True)
    env.update(CCACHE_READONLY="true", CCACHE_NOSTATS="true",
               TMPDIR=str(scratch), CCACHE_TEMPDIR=str(scratch / "compiler/install/tmp"))
    try:
        with log.open("x", buffering=1) as stream:
            print(shlex.join(command), file=stream)
            result = subprocess.run(command, cwd=ROOT, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT)
            if result.returncode:
                raise ValueError(f"{target} failed with exit {result.returncode}; see {log} and {logs}")
    finally:
        entry["elapsed_s"] = round(time.monotonic() - start, 3)


def build_candidates(args, output, candidate, frontiers, report):
    """Emit both models, then compile and verify the sides requiring measurement."""
    complete = candidate / "complete"
    single_clock = candidate / "single-clock"
    compiler = candidate / "tmp/compiler"
    complete_logs = output / "complete"
    complete_logs.mkdir()
    common = {"F49_CANDIDATE": candidate}
    complete_args = {**common, "F49_COMPLETE_BUILD": complete, "F49_COMPLETE_LOG": complete_logs,
                     "F49_COMPLETE_PACKAGE": compiler / "compiler-package"}
    validation = report.setdefault("validation", {"complete": {}, "single-clock": {}})

    run_target(args, output, report, "_f49-candidate-compiler", common, (compiler / "install.log",))
    run_target(args, output, report, "complete-emit", complete_args, (complete_logs / "reemit.make.log",))
    validation["complete"]["partition"] = verify_complete_partition(frontiers["complete"], complete)

    run_target(args, output, report, "_f49-single-clock-emit", common, (single_clock / "generate.log",))
    partition(frontiers["single-clock"], single_clock, SINGLE_CLOCK_FROZEN / CHECKPOINT)
    validation["single-clock"]["partition"] = read(single_clock / "partition.json")
    comparison = compare_sources(frontiers["single-clock"] / "model", single_clock / "model")
    save(output / "single-clock-source-comparison.json", comparison)
    validation["single-clock"]["sources"] = comparison
    report["partition_ok"] = True
    report["single_clock_unchanged"] = comparison["identical"]
    print(f"{output.name}: single-clock generated sources are "
          f"{'unchanged' if comparison['identical'] else 'changed'}", flush=True)

    run_target(args, output, report, "complete-compile", complete_args, (complete_logs / "compile.make.log",))
    evidence = complete_logs / "correctness-comparison.json"
    run_target(args, output, report, "complete-verify", complete_args,
               (complete_logs / "correctness.make.log", evidence))
    validation["complete"]["correctness"] = read(evidence)

    if not comparison["identical"]:
        run_target(args, output, report, "_f49-single-clock-compile", common, (single_clock / "compile.log",))
        single_correctness = single_clock / "correctness"
        run_target(args, output, report, "_f49-single-clock-verify", common, (single_correctness / "grh.make.log",))
        evidence = single_correctness / "comparison.json"
        verify_correctness(evidence)
        _, _, _, summary = read_coremark(single_correctness / "xs_grhsim_f47-grh.log")
        endpoint = [summary["endpoint"][key] for key in F41_ENDPOINT]
        if (tuple(endpoint) != EXPECTED["grh"] or summary["commit_records"] != 72349
                or summary["uart_observations"] != 35 or summary["difftest"] is not True):
            raise ValueError(f"{evidence}: invalid single-clock CoreMark endpoint or record count")
        validation["single-clock"]["correctness"] = {
            **summary, "correctness_ok": True, "evidence": str(evidence), "endpoint_values": endpoint,
        }
    report["correctness_ok"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    verify = commands.add_parser("verify-complete")
    verify.add_argument("log", type=Path)
    verify.add_argument("reference", type=Path)
    verify.add_argument("evidence", type=Path)
    compare = commands.add_parser("compare-sources")
    compare.add_argument("frontier", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.add_argument("evidence", type=Path)
    args = parser.parse_args()
    if args.action == "verify-complete":
        verify_complete(args.log, args.reference, args.evidence)
    else:
        save(args.evidence, compare_sources(args.frontier, args.candidate))


if __name__ == "__main__":
    main()
