"""Build, measure and manage the two F49 frontiers."""

import argparse
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

from f48 import gate as shared
from tuning import binary, read

import gate_check
import lifecycle_check
import metrics
import models
import sampling


ROOT = shared.ROOT
WORK = metrics.WORK
ROUND_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
MODELS = metrics.MODELS


def inside(path):
    return shared.inside(path, WORK)


def publish(path, value):
    shared.publish(path, value, workspace=WORK)


def pairs(name):
    pair = inside(WORK / name)
    builds = inside(WORK / "builds")
    paths = {}
    for model in MODELS:
        link = pair / model
        if not link.exists() and not link.is_symlink():
            continue
        path = link.resolve(strict=True)
        archived = path == builds / "R00" / model
        if not (path == link
                or archived
                or (path.name == model and path.parent.parent == builds
                    and owned_build(path.parent))):
            raise ValueError(f"Invalid {name} {model} build: {path}")
        if not path.is_dir():
            raise ValueError(f"Missing {name} {model} build: {path}")
        if not link.is_symlink() and not binary(path).exists() and not any(path.iterdir()):
            continue
        paths[model] = link
    return paths


def owned_build(build):
    marker = inside(build / "round-id")
    return (build.name != "R00" and ROUND_ID.fullmatch(build.name) is not None
            and marker.is_file() and marker.read_text().strip() == build.name)


def candidate_for(output):
    candidate = inside(WORK / "candidate")
    shared.check_candidate_owner(candidate, output, workspace=WORK)
    return candidate


def round_paths(frontiers, candidate, unchanged, gsim=None):
    paths = {}
    for model, frontier in frontiers.items():
        paths[f"{model}-frontier"] = binary(frontier)
        if model not in unchanged:
            paths[f"{model}-candidate"] = binary(inside(candidate / model))
    if gsim is not None:
        paths["gsim"] = gsim
    return paths


def register(paths):
    return {side: str(path.resolve(strict=True)) for side, path in paths.items()}, sampling.hashes(paths)


def model_evidence(candidate, output, frontiers, unchanged):
    correctness = {"complete": output / "complete/correctness-comparison.json",
                   "single-clock": candidate / "single-clock/correctness/comparison.json"}
    paths = []
    for model in frontiers:
        paths.extend((candidate / model / "partition.json", output / f"{model}-source-comparison.json"))
        if model not in unchanged:
            paths.append(correctness[model])
    return {str(path.relative_to(WORK)): shared.digest(inside(path)) for path in paths}


def check_evidence(candidate, output, frontiers, report):
    if model_evidence(candidate, output, frontiers, report["unchanged"]) != report["evidence_sha256"]:
        raise ValueError("Candidate partition, correctness or source-comparison evidence changed")


def rounds_dir():
    return inside(Path(os.environ.get("F49_ROUNDS_DIR", WORK / "rounds")).absolute())


def latest_baseline():
    paths = list(rounds_dir().glob("*/baseline.json"))
    for path in sorted(paths, key=lambda entry: (entry.stat().st_mtime_ns, entry.parent.name),
                       reverse=True):
        report = read(inside(path))
        if report.get("status") == "complete":
            return path, report
    raise ValueError("No completed, non-void baseline. Run baseline first.")


def sample_baseline(args, output):
    target = inside(output / "baseline.json")
    report = read(target) if target.exists() else {}
    if report.get("status") == "complete":
        raise ValueError(f"Baseline already exists: {target}")
    paths = {model: binary(path) for model, path in pairs("frontier").items()}
    if args.complete_p0 is not None:
        paths.pop("complete", None)
        paths["complete-p0"] = inside(binary(args.complete_p0.absolute()))
    if args.complete_p7 is not None:
        paths["complete-p7"] = inside(binary(args.complete_p7.absolute()))
    paths["gsim"] = args.gsim
    binaries, checksums = register(paths)
    launch = shared.launch_metadata()
    settings = {"cpu": args.cpu, "launch": launch, "runs_per_side": args.runs,
                "binaries": binaries, "sha256": checksums,
                "sentinel_spread_limit_pct": metrics.MACHINE["sentinel_spread_limit_pct"]}
    if report and any(report.get(key) != value for key, value in settings.items()):
        raise ValueError("Baseline retry requires the original inputs and sampling settings")
    report.update(settings, primary_metric=metrics.WALL, fresh_copies_used=True)
    batches = report.setdefault("batches", [])
    steps = report.setdefault("steps", [])
    report.pop("error", None)
    try:
        with shared.step(output, "baseline", steps, workspace=WORK):
            order = sampling.run_order(paths, args.runs, len(batches))
            sampling.measure(args, output, paths, order, checksums, batches, events=metrics.WALL_EVENTS)
            void = metrics.mark_sentinel(batches[-1], settings["sentinel_spread_limit_pct"])
            report.update(metrics.baseline_results(batches, paths), status="void" if void else "complete")
    except Exception as error:
        report.update(status="error", error=str(error))
        raise
    finally:
        publish(target, report)
    print(f"{report['status']} {target}")


def sample_aa(args, output):
    target = inside(output / "aa.json")
    if target.exists():
        raise ValueError(f"A/A already exists: {target}")
    source = args.gsim
    if args.side != "gsim":
        frontier = pairs("frontier").get(args.side)
        if frontier is None:
            raise ValueError(f"A/A side has no frontier: {args.side}")
        source = binary(frontier)
    paths = {"a": source, "b": source}
    designs = dict.fromkeys(paths, args.side)
    checksums = sampling.hashes(paths, models=designs)
    report = {"side": args.side, "cpu": args.cpu, "copy": args.copy,
              "runs_per_side": args.runs, "binary": str(source.resolve()), "sha256": checksums["a"],
              "steps": [], "batches": []}
    try:
        with shared.step(output, "aa", report["steps"], workspace=WORK):
            sampling.measure(args, output, paths, sampling.run_order(paths, args.runs), checksums,
                             report["batches"], models=designs, events=metrics.WALL_EVENTS, copy=args.copy)
            summary = metrics.summarize(report["batches"], paths, events=(metrics.CYCLES,))
            gaps = {}
            for metric in (metrics.WALL, metrics.CYCLES):
                first, second = (summary[side][metric]["median"] for side in paths)
                gaps[metric] = abs(first - second) / first * 100 if first else None
            report.update(status="complete", summary=summary, relative_median_delta_pct=gaps,
                          median_delta_reference="a")
    except Exception as error:
        report.update(status="error", error=str(error))
        raise
    finally:
        publish(target, report)
    print(target)


def screen(args, output, report, paths):
    target = inside(output / "screening.json")
    screen_paths = {side: path for side, path in paths.items()
                    if side == "gsim" or report["model_states"][sampling.side_model(side)] == "changed"}
    checksums = {side: report["sha256"][side] for side in screen_paths}
    batches = []
    with shared.step(output, "screening", report["steps"], workspace=WORK):
        try:
            sampling.measure(args, output, screen_paths, sampling.run_order(screen_paths, 1), checksums,
                             batches, events=metrics.SCREEN_EVENTS, area="screening")
            screening = metrics.screening_results(batches[0], report["expect"], report["model_states"])
        except Exception as error:
            publish(target, {"batches": batches, "error": str(error)})
            raise
        publish(target, screening)
    report["screening"] = target.name
    return screening["reject"]


def run_round(args, output):
    verdict = inside(output / "verdict.json")
    extending = args.action == "extend"
    prepared = [str(path.resolve()) for path in getattr(args, "prepared_f50", None) or ()]
    retry = verdict.exists()
    previous = read(verdict) if retry else {}
    machine = metrics.MACHINE.copy()
    if prepared or previous.get("prepared_f50"):
        baseline_path, baseline = latest_baseline()
        for key in ("noise_floor_pct", "sentinel_spread_limit_pct"):
            if machine[key] is None:
                measured = baseline.get("noise", {}).get("recommend_" + key)
                if not isinstance(measured, (int, float)) or measured <= 0:
                    raise ValueError(f"{baseline_path}: missing F50 calibration for {key}")
                machine[key] = measured
        threshold = metrics.acceptance_threshold(args.stage, machine)
    else:
        threshold = metrics.acceptance_threshold(args.stage, machine)
        baseline_path, baseline = latest_baseline()
    metrics.validate_stage(args.stage, baseline)
    frontiers = pairs("frontier")
    if not frontiers:
        raise ValueError("No GRH model frontier is available")
    settings = {"stage": args.stage, "cpu": args.cpu, "launch": shared.launch_metadata(),
                "runs_per_side": metrics.STAGE_RUNS[args.stage], "acceptance_threshold_pct": threshold,
                "noise_floor_pct": machine["noise_floor_pct"],
                "sentinel_spread_limit_pct": machine["sentinel_spread_limit_pct"]}
    if retry or extending:
        report = previous
        valid = sum(batch["complete"] and not batch.get("void") for batch in report["batches"])
        allowed = report["verdict"] in ("ambiguous", "void") if extending else report["verdict"] == "void"
        if not allowed or valid != int(extending) or not (report["partition_ok"] and report["correctness_ok"]):
            raise ValueError("Use round to retry a void first batch, or extend after one ambiguous valid batch")
        if any(report.get(key) != value for key, value in settings.items()):
            raise ValueError("Retry or extend requires the original CPU, launch policy and decision settings")
        if not extending and (report["expect"] != args.expect or report["driver"] != args.driver):
            raise ValueError("Round retry requires the original EXPECT and DRIVER")
        if not extending and report.get("prepared_f50", []) != prepared:
            raise ValueError("Round retry requires the same prepared F50 models")
        candidate = candidate_for(output)
        check_evidence(candidate, output, frontiers, report)
        paths = round_paths(frontiers, candidate, report["unchanged"], args.gsim)
        binaries, checksums = register(paths)
        if binaries != report["binaries"] or checksums != report["sha256"]:
            raise ValueError("Retry or extend requires the original frontier, candidate and GSIM binaries")
    else:
        candidate = inside(WORK / "candidate")
        if candidate.exists():
            raise ValueError(f"Discard or promote the existing candidate first: {candidate}")
        shared.quiet()
        if shutil.disk_usage(WORK).free < shared.MIN_FREE_BYTES:
            raise ValueError("At least 30 GB of free disk space is required")
        frontier_paths = {model: binary(path) for model, path in frontiers.items()} | {"gsim": args.gsim}
        original = sampling.hashes(frontier_paths)
        report = {**settings, "driver": args.driver, "expect": args.expect,
                  "baseline": str(baseline_path.relative_to(WORK)), "fresh_copies_used": True,
                  "partition_ok": False, "correctness_ok": False, "extend_used": False,
                  "primary_metric": metrics.WALL, "steps": [], "batches": [],
                  "S": {"frontier": None, "candidate": None},
                  "C": {"frontier": None, "candidate": None},
                  "R": {"frontier": None, "candidate": None},
                  "summary": {}, "mann_whitney_vs_gsim": {}, "void_batches": []}
        if prepared:
            report["prepared_f50"] = prepared
        candidate.mkdir()
        (candidate / "round-id").write_text(output.name + "\n")

    try:
        if not retry:
            models.build_candidates(args, output, candidate, frontiers, report)
            unchanged = report["unchanged"]
            paths = round_paths(frontiers, candidate, unchanged, args.gsim)
            binaries, checksums = register(paths)
            if (checksums["gsim"] != original["gsim"]
                    or any(checksums[f"{model}-frontier"] != original[model] for model in frontiers)):
                raise ValueError("Frontier binaries changed during candidate preparation")
            states = {model: "unchanged" if model in unchanged else "changed" for model in frontiers}
            report.update(binaries=binaries, sha256=checksums, model_states=states,
                          evidence_sha256=model_evidence(candidate, output, frontiers, unchanged))
            if screen(args, output, report, paths):
                report.update(verdict="reject", reason="screening_direction")
                publish(verdict, report)
                print(f"{report['verdict']} {verdict}")
                return

        series = "extend" if extending else "perf"
        with shared.step(output, series, report["steps"], workspace=WORK):
            batches = report["batches"]
            order = sampling.run_order(paths, settings["runs_per_side"], len(batches))
            sampling.measure(args, output, paths, order, checksums, batches, events=metrics.WALL_EVENTS)
            void = metrics.mark_sentinel(batches[-1], settings["sentinel_spread_limit_pct"])
        report.update(metrics.results(batches, args.stage, report["model_states"],
                                      report["partition_ok"], report["correctness_ok"], machine))
        if extending and not void:
            report["extend_used"] = True
            if report["verdict"] == "ambiguous":
                report.update(verdict="discard", reason="ambiguous_after_extend")
    except Exception as error:
        report.update(verdict="reject", error=str(error))
        publish(verdict, report)
        raise
    publish(verdict, report)
    print(f"{report['verdict']} {verdict}")


def remove_tree(path):
    path = inside(path)
    if not path.is_dir() or not shutil.rmtree.avoids_symlink_attacks:
        raise ValueError(f"Cannot safely remove directory: {path}")
    shutil.rmtree(path)


def prune_builds():
    retained = set()
    for name in ("frontier", "previous"):
        if inside(WORK / name).exists():
            retained.update(path.resolve(strict=True) for path in pairs(name).values())
    builds = inside(WORK / "builds")
    for build in sorted(builds.iterdir()):
        if build.is_symlink() or not build.is_dir() or not owned_build(build):
            continue
        if not any(build in path.parents for path in retained):
            remove_tree(build)


def make_alias_relative(build):
    alias = inside(build / "emu") / "emu"
    if not alias.is_symlink():
        raise ValueError(f"Expected a simulator alias: {alias}")
    if alias.readlink() == Path("grhsim-compile/emu"):
        return
    pending = inside(alias.with_name(".emu.pending"))
    pending.symlink_to("grhsim-compile/emu")
    pending.replace(alias)


def promote(output):
    report = read(inside(output / "verdict.json"))
    if report["verdict"] != "accept":
        raise ValueError(f"Round {output.name} has verdict {report['verdict']}")
    candidate = candidate_for(output)
    frontier = inside(WORK / "frontier")
    previous = inside(WORK / "previous")
    frontiers = pairs("frontier")
    check_evidence(candidate, output, frontiers, report)
    if previous.exists():
        pairs("previous")
    unchanged = report["unchanged"]
    registered_gsim = report["binaries"].get("gsim")
    paths = round_paths(frontiers, candidate, unchanged,
                        Path(registered_gsim) if registered_gsim else None)
    binaries, checksums = register(paths)
    if binaries != report["binaries"] or checksums != report["sha256"]:
        raise ValueError("Promotion requires the accepted frontier and candidate binaries")
    build = inside(WORK / "builds" / output.name)
    next_pair = inside(WORK / ".next-frontier")
    older_pair = inside(WORK / ".older-previous")
    if output.name == "R00" or any(path.exists() for path in (build, next_pair, older_pair)):
        raise ValueError("Build destination or promotion scratch already exists")

    new_models = [model for model in frontiers if model not in unchanged]
    next_pair.mkdir()
    moved_candidate = moved_previous = moved_frontier = False
    try:
        for path in frontiers.values():
            if not path.is_symlink():
                make_alias_relative(path)
        for model in new_models:
            make_alias_relative(candidate / model)
        for model in frontiers:
            target = build / model if model in new_models else frontiers[model].resolve(strict=True)
            (next_pair / model).symlink_to(target)
        candidate.rename(build)
        moved_candidate = True
        if previous.exists():
            previous.rename(older_pair)
            moved_previous = True
        frontier.rename(previous)
        moved_frontier = True
        next_pair.rename(frontier)
    except Exception:
        if moved_frontier:
            previous.rename(frontier)
        if moved_previous:
            older_pair.rename(previous)
        if moved_candidate:
            build.rename(candidate)
        remove_tree(next_pair)
        raise
    if moved_previous:
        remove_tree(older_pair)
    for model in unchanged:
        remove_tree(build / model)
    remove_tree(build / "tmp")
    prune_builds()
    print(f"Promoted {build}")


def discard(output):
    candidate = candidate_for(output)
    for name in ("frontier", "previous"):
        if inside(WORK / name).exists():
            if any(candidate in path.resolve(strict=True).parents for path in pairs(name).values()):
                raise ValueError(f"A frontier points into {candidate}")
    for model in MODELS:
        model_build = inside(candidate / model)
        evidence = [model_build / "partition.json", model_build / "model/generation-identity.json",
                    model_build / "correctness/comparison.json",
                    *sorted(inside(model_build / "model").glob("*-stats.json"))]
        for source in evidence:
            if inside(source).is_file():
                shutil.copyfile(source, inside(output / f"{model}-{source.name}"))
    remove_tree(candidate)
    print(f"Discarded {candidate}")


def gc():
    if any(inside(WORK / name).exists() for name in (".next-frontier", ".older-previous")):
        raise ValueError("Promotion scratch requires recovery")
    for parent in ("tmp", "pycache"):
        scratch = inside(WORK / parent)
        if scratch.exists():
            remove_tree(scratch)
    prune_builds()
    subprocess.run(["df", "-h", str(WORK)], check=True)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "baseline", "aa", "round", "extend", "promote", "discard", "gc"):
        command = commands.add_parser(action)
        if action not in ("check", "gc"):
            command.add_argument("id")
        if action in ("baseline", "aa", "round", "extend"):
            command.add_argument("--cpu", type=int, required=True)
            for name in ("lock", "rtl", "gsim"):
                command.add_argument(f"--{name}", type=Path, required=True)
        if action in ("baseline", "aa"):
            command.add_argument("--runs", required=True, type=int)
        if action == "baseline":
            command.add_argument("--complete-p0", type=Path)
            command.add_argument("--complete-p7", type=Path)
        if action == "aa":
            command.add_argument("--side", choices=(*MODELS, "gsim"), required=True)
            command.add_argument("--copy", choices=("fresh", "same"), default="fresh")
        if action in ("round", "extend"):
            command.add_argument("--stage", choices=metrics.STAGE_RUNS, required=True)
        if action == "round":
            command.add_argument("--driver", choices=MODELS)
            command.add_argument("--expect", default="")
            command.add_argument("--jobs", type=int, required=True)
            command.add_argument("--prepared-f50", type=Path, nargs=3,
                                 metavar=("COMPLETE", "SINGLE_CLOCK_BEFORE", "SINGLE_CLOCK_AFTER"),
                                 help="F50 event generation and before/after single-clock replay directories")
            for name in ("make", "python", "build-cpus", "compiler-build"):
                command.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    if hasattr(args, "id") and ROUND_ID.fullmatch(args.id) is None:
        parser.error("ROUND must be a single directory name")
    if hasattr(args, "cpu") and args.cpu not in os.sched_getaffinity(0):
        parser.error(f"measurement CPU {args.cpu} is offline or outside the cpuset")
    if hasattr(args, "runs") and args.runs < 1:
        parser.error("RUNS must be positive")
    if args.action == "baseline" and args.complete_p7 is not None and args.complete_p0 is None:
        parser.error("--complete-p7 requires --complete-p0")
    if args.action == "round":
        if args.id == "R00":
            parser.error("ROUND R00 is reserved for the raw generation archive")
        if not 1 <= args.jobs <= 16:
            parser.error("JOBS must be between 1 and 16")
        args.expect = metrics.parse_expect(args.expect)
        args.make = [args.make, "--no-print-directory", "-f", str(ROOT / "scripts/f49/Makefile"),
                     f"PYTHON={args.python}", f"JOBS={args.jobs}", f"BUILD_CPUS={args.build_cpus}",
                     f"CPU={args.cpu}", f"RTL_BUILD={args.rtl}", f"LOCK={args.lock}",
                     f"COMPILER_BUILD={args.compiler_build}"]
    return args


def main():
    args = arguments()
    if args.action == "check":
        gate_check.check(sys.modules[__name__])
        lifecycle_check.check(sys.modules[__name__])
        return
    inside(WORK).mkdir(parents=True, exist_ok=True)
    descriptor = os.open(WORK, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        shared.lock_fd(descriptor)
        if args.action == "gc":
            gc()
            return
        output = inside(rounds_dir() / args.id)
        if args.action != "extend":
            output.mkdir(parents=True, exist_ok=True)
        if args.action == "baseline":
            sample_baseline(args, output)
        elif args.action == "aa":
            sample_aa(args, output)
        elif args.action in ("round", "extend"):
            run_round(args, output)
        elif args.action == "promote":
            promote(output)
        else:
            discard(output)
    finally:
        os.close(descriptor)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(f"{shlex.join(error.cmd)}: {error.stderr or error}", file=sys.stderr)
        sys.exit(1)
    except (KeyError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
