"""Build and verify the complete and single-clock F49 candidates."""

import argparse
import filecmp
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import time

from coremark_trace import Trace, compare_uart, first_mismatch
from metrics import WORK
from reference import F41_ENDPOINT, read_coremark
from run_perf import digest, environment, save
from tuning import partition, read


ROOT = Path(__file__).resolve().parents[2]
FROZEN = Path(os.environ.get("F49_FROZEN", WORK / "frozen/complete"))
SINGLE_CLOCK_FROZEN = Path(os.environ.get("F49_SINGLE_CLOCK_FROZEN", WORK / "frozen/single-clock"))
CHECKPOINT = "xiangshan_grhsim.json"
GENERATION_IDENTITY = "generation-identity.json"
PARTITION_STATS = ("compute_supernodes", "compute_data_dag_edges", "compute_dependency_dag_edges")
PARTITION_MEMBERS = ("ordinal", "partition", "operation_symbols")
NO_PGO = {"PGO_WORKLOAD": "", "PGO_CFLAGS": "", "PGO_LDFLAGS": "", "PGO_BOLT": "0"}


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


def verify_complete_partition(frontier, candidate, nba_checkpoint=None):
    """Check the supplied checkpoint identity and the ordered Compute membership."""
    control = frontier / "model"
    trial = candidate / "model"
    old_manifest, new_manifest = (read(model / "manifest.json") for model in (control, trial))
    control_identity, trial_identity = (read(model / GENERATION_IDENTITY) for model in (control, trial))
    if nba_checkpoint:
        if any(manifest.get("nba_stats") != "nba-stats.json" for manifest in (old_manifest, new_manifest)):
            raise ValueError("An NBA checkpoint requires an NBA complete frontier and candidate")
        sha256 = digest(nba_checkpoint)
        # The first accepted F50 model is generated from FIRRTL. Later F49
        # frontiers publish a checkpoint hash and must use that exact input.
        if control_identity["kind"] != "original-firrtl-mixed":
            if control_identity["inputs"]["checkpoint"]["sha256"] != sha256:
                raise ValueError(f"{control}: wrong complete checkpoint")
    else:
        sha256, name = (FROZEN / "SHA256SUMS").read_text().split()
        if name != CHECKPOINT:
            raise ValueError(f"Invalid checkpoint checksum entry: {name}")
        if control_identity["inputs"]["checkpoint"]["sha256"] != sha256:
            raise ValueError(f"{control}: wrong complete checkpoint")
    if trial_identity["inputs"]["checkpoint"]["sha256"] != sha256:
        raise ValueError(f"{trial}: wrong complete checkpoint")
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


def prepare_f50_models(prepared, candidate, frontiers):
    """Bind the F50 event model to the frozen inputs and verify the single-clock replay."""
    complete, single_before, single_after = (path.resolve(strict=True) for path in prepared)
    if set(frontiers) != set(("complete", "single-clock")):
        raise ValueError("The F50 round requires both F49 frontiers")
    trial = complete / "model"
    identity = read(trial / GENERATION_IDENTITY)
    reference = read(FROZEN / "xiangshan_grhsim.generation-identity.json")
    if identity["kind"] != "original-firrtl-mixed" or identity["emit"]["model"] != "event":
        raise ValueError(f"{trial}: expected a fresh event model from FIRRTL")
    def input_hashes(record):
        return {name: item["sha256"] for name, item in record["inputs"].items()}

    if input_hashes(identity) != input_hashes(reference):
        raise ValueError(f"{trial}: FIRRTL inputs differ from the frozen reference")
    manifest = read(trial / "manifest.json")
    if (manifest["top"] != reference["configuration"]["arguments"]["top"]
            or manifest["emitter"] != "grhsim-cpu-st-cpp"
            or manifest.get("nba_stats") != "nba-stats.json" or manifest.get("shadow_commit")
            or not any(function["name"] == "p_nba" for function in manifest["functions"])):
        raise ValueError(f"{trial}: expected an F50 NBA model")
    nba = read(trial / "nba-stats.json")
    count = read(frontiers["complete"] / "model/commit-stats.json")["writers"]
    if nba["in_place_writers"] <= 0 or nba["in_place_writers"] + nba["nba_writers"] != count:
        raise ValueError(f"{trial}: F50 writer count differs from the frozen model")
    activation = read(trial / "activation-stats.json")
    nodes = manifest["compute_functions"]
    if (len(nodes) != activation["compute_supernodes"]
            or not any(node["kind"] == "write" for node in nodes)):
        raise ValueError(f"{trial}: invalid F50 Compute schedule in emitted artifacts")

    baseline = single_before / "model"
    single = single_after / "model"
    source_check = compare_sources(baseline, single)
    if not source_check["identical"]:
        raise ValueError(f"{single}: single-clock sources differ from the baseline checkpoint replay")
    sha256 = read(SINGLE_CLOCK_FROZEN / "partition.json")["checkpoint_sha256"]
    for model in (baseline, single):
        if read(model / GENERATION_IDENTITY)["inputs"]["checkpoint"]["sha256"] != sha256:
            raise ValueError(f"{model}: wrong single-clock checkpoint")

    complete_model = candidate / "complete/model"
    complete_model.mkdir(parents=True)
    for name in generated_files(trial) | {Path(GENERATION_IDENTITY)}:
        destination = complete_model / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(trial / name, destination)
    complete_evidence = {
        **{key: activation[key] for key in PARTITION_STATS},
        "input_sha256": input_hashes(identity), "nba": nba,
        "candidate_manifest_sha256": digest(complete_model / "manifest.json"),
        "generation_identity_sha256": digest(complete_model / GENERATION_IDENTITY),
    }
    single_evidence = {"checkpoint_sha256": sha256, "identical": True,
                       "files_compared": source_check["files_compared"],
                       "baseline_manifest_sha256": digest(baseline / "manifest.json"),
                       "baseline_generation_identity_sha256": digest(baseline / GENERATION_IDENTITY),
                       "candidate_manifest_sha256": digest(single / "manifest.json"),
                       "generation_identity_sha256": digest(single / GENERATION_IDENTITY)}
    (candidate / "single-clock").mkdir()
    save(candidate / "complete/partition.json", complete_evidence)
    save(candidate / "single-clock/partition.json", single_evidence)
    return {"complete": complete_evidence, "single-clock": single_evidence}, source_check


def verify_model(log, reference, evidence):
    """Compare every trace record, UART observation and endpoint with the frozen run."""
    accepted = read(reference / "coremark-50k.json")
    metadata, traces, _, summary = read_coremark(log)
    reference_trace = accepted.get("trace")
    reference_uart = accepted.get("uart")
    if reference_trace is None:
        reference_trace = read(reference / "commits.json")
    if reference_uart is None:
        reference_uart = read(reference / "uart.json")
    difference = first_mismatch([Trace(**row) for row in reference_trace], traces, lambda row: row)
    uart = compare_uart(reference_uart, metadata["uart"])
    endpoint = [summary["endpoint"][key] for key in F41_ENDPOINT]
    matches = (all(summary[key] == accepted[key] for key in summary)
               and summary["difftest"] is True
               and difference is None and uart["text_matches"]
               and uart["first_observation_difference"] is None)
    report = {**summary, "endpoint_values": endpoint, "log": str(log),
              "reference": str(reference), "first_trace_difference": difference,
              "uart_comparison": uart, "correctness_ok": matches}
    save(evidence, report)
    if not matches:
        raise ValueError(f"{log}: model differs from the frozen CoreMark reference; see {evidence}")
    print(f"Verified {summary['commit_records']:,} commit records and "
          f"{summary['uart_observations']} UART observations; endpoint {endpoint}")
    return report


def run_target(args, output, report, target, variables, logs):
    log = output / f"{target.removeprefix('_f49-')}.log"
    command = [*args.make, target, *(f"{key}={value}" for key, value in (variables | NO_PGO).items())]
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
    """Emit the available models, then compile and verify each changed side."""
    complete = candidate / "complete"
    single_clock = candidate / "single-clock"
    compiler = candidate / "tmp/compiler"
    complete_logs = output / "complete"
    common = {"F49_CANDIDATE": candidate}
    complete_args = {**common, "F49_COMPLETE_BUILD": complete, "F49_COMPLETE_LOG": complete_logs,
                     "F49_COMPLETE_PACKAGE": compiler / "compiler-package"}
    validation = report.setdefault("validation", {model: {} for model in frontiers})

    single_replay = None
    if args.prepared_f50:
        complete_logs.mkdir()
        evidence, single_replay = prepare_f50_models(args.prepared_f50, candidate, frontiers)
        for model, record in evidence.items():
            validation[model]["partition"] = record
    else:
        run_target(args, output, report, "_f49-candidate-compiler", common, (compiler / "install.log",))
        if "complete" in frontiers:
            configured_checkpoint = os.environ.get("F49_NBA_CHECKPOINT")
            nba_checkpoint = Path(configured_checkpoint).resolve(strict=True) if configured_checkpoint else None
            if nba_checkpoint:
                complete_args["F49_NBA_CHECKPOINT"] = nba_checkpoint
            complete_logs.mkdir()
            run_target(args, output, report, "complete-emit", complete_args, (complete_logs / "reemit.make.log",))
            validation["complete"]["partition"] = verify_complete_partition(
                frontiers["complete"], complete, nba_checkpoint)
        if "single-clock" in frontiers:
            run_target(args, output, report, "_f49-single-clock-emit", common, (single_clock / "generate.log",))
            partition(frontiers["single-clock"], single_clock, SINGLE_CLOCK_FROZEN / CHECKPOINT)
            validation["single-clock"]["partition"] = read(single_clock / "partition.json")

    unchanged = []
    for model, frontier in frontiers.items():
        if single_replay and model == "single-clock":
            comparison = single_replay
        else:
            comparison = compare_sources(frontier / "model", candidate / model / "model")
        save(output / f"{model}-source-comparison.json", comparison)
        validation[model]["sources"] = comparison
        if comparison["identical"]:
            unchanged.append(model)
        print(f"{output.name}: {model} generated sources are "
              f"{'unchanged' if comparison['identical'] else 'changed'}", flush=True)
    report["partition_ok"] = True
    report["unchanged"] = unchanged

    if "complete" in frontiers and "complete" not in unchanged:
        run_target(args, output, report, "complete-compile", complete_args,
                   (complete_logs / "compile.make.log",))
        evidence = complete_logs / "correctness-comparison.json"
        run_target(args, output, report, "complete-verify", complete_args,
                   (complete_logs / "correctness.make.log", evidence))
        validation["complete"]["correctness"] = read(evidence)
    if "single-clock" in frontiers and "single-clock" not in unchanged:
        run_target(args, output, report, "_f49-single-clock-compile", common, (single_clock / "compile.log",))
        single_correctness = single_clock / "correctness"
        run_target(args, output, report, "_f49-single-clock-verify", common, (single_correctness / "grh.make.log",))
        evidence = single_correctness / "comparison.json"
        validation["single-clock"]["correctness"] = read(evidence)
    report["correctness_ok"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("verify-complete", "verify-single-clock"):
        verify = commands.add_parser(action)
        verify.add_argument("log", type=Path)
        verify.add_argument("reference", type=Path)
        verify.add_argument("evidence", type=Path)
    compare = commands.add_parser("compare-sources")
    compare.add_argument("frontier", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.add_argument("evidence", type=Path)
    args = parser.parse_args()
    if args.action.startswith("verify-"):
        verify_model(args.log, args.reference, args.evidence)
    else:
        save(args.evidence, compare_sources(args.frontier, args.candidate))


if __name__ == "__main__":
    main()
