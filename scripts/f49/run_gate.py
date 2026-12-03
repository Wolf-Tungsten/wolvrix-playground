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

import lifecycle_check
import metrics
import models


ROOT = shared.ROOT
WORK = metrics.WORK
ARCHIVED_SINGLE = WORK.parent / "F48/builds/R21"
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
        path = link.resolve(strict=True)
        archived = model == "single-clock" and path == ARCHIVED_SINGLE
        if not (path == link
                or archived
                or (path.name == model and path.parent.parent == builds
                    and owned_build(path.parent))):
            raise ValueError(f"Invalid {name} {model} build: {path}")
        if not path.is_dir():
            raise ValueError(f"Missing {name} {model} build: {path}")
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


def round_paths(frontiers, candidate, unchanged):
    paths = {f"{model}-frontier": binary(frontiers[model]) for model in MODELS}
    for model in MODELS:
        if model != "single-clock" or not unchanged:
            paths[f"{model}-candidate"] = binary(inside(candidate / model))
    return paths


def register(paths):
    return {side: str(path.resolve(strict=True)) for side, path in paths.items()}, metrics.hashes(paths)


def model_evidence(candidate, output, unchanged):
    paths = [candidate / model / "partition.json" for model in MODELS]
    paths += [output / "complete/correctness-comparison.json",
              output / "single-clock-source-comparison.json"]
    if not unchanged:
        paths.append(candidate / "single-clock/correctness/comparison.json")
    return {str(path.relative_to(WORK)): shared.digest(inside(path)) for path in paths}


def check_evidence(candidate, output, report):
    if model_evidence(candidate, output, report["single_clock_unchanged"]) != report["evidence_sha256"]:
        raise ValueError("Candidate partition, correctness or source-comparison evidence changed")


def run_round(args, output):
    verdict = inside(output / "verdict.json")
    extending = args.action == "extend"
    frontiers = pairs("frontier")
    if extending:
        report = read(verdict)
        if (report["verdict"] != "ambiguous" or report.get("extend_used")
                or not (report["partition_ok"] and report["correctness_ok"])
                or len(report["batches"]) != 1 or not report["batches"][0]["complete"]):
            raise ValueError("Extend requires an ambiguous, verified round with one completed batch")
        if report["cpu"] != args.cpu or report["launch"] != shared.launch_metadata():
            raise ValueError("Extend requires the original CPU and launch policy")
        candidate = candidate_for(output)
        check_evidence(candidate, output, report)
        paths = round_paths(frontiers, candidate, report["single_clock_unchanged"])
        binaries, checksums = register(paths)
        if binaries != report["binaries"] or checksums != report["sha256"]:
            raise ValueError("Extend requires the original frontier and candidate binaries")
        report["extend_used"] = True
        publish(verdict, report)
    else:
        if verdict.exists():
            raise ValueError(f"Round already exists: {verdict}")
        candidate = inside(WORK / "candidate")
        if candidate.exists():
            raise ValueError(f"Discard or promote the existing candidate first: {candidate}")
        shared.quiet()
        if shutil.disk_usage(WORK).free < shared.MIN_FREE_BYTES:
            raise ValueError("At least 30 GB of free disk space is required")
        checksums = metrics.hashes({model: binary(path) for model, path in frontiers.items()})
        report = {"stage": args.stage, "driver": args.driver, "cpu": args.cpu,
                  "launch": shared.launch_metadata(), "fresh_copies_used": True,
                  "partition_ok": False, "correctness_ok": False, "extend_used": False,
                  "primary_metric": metrics.WALL, "steps": [], "batches": []}
        candidate.mkdir()
        (candidate / "round-id").write_text(output.name + "\n")

    try:
        if not extending:
            models.build_candidates(args, output, candidate, frontiers, report)
            unchanged = report["single_clock_unchanged"]
            paths = round_paths(frontiers, candidate, unchanged)
            binaries, registered = register(paths)
            if any(registered[f"{model}-frontier"] != checksums[model] for model in MODELS):
                raise ValueError("Frontier binaries changed during candidate preparation")
            checksums = registered
            report.update(binaries=binaries, sha256=checksums,
                          evidence_sha256=model_evidence(candidate, output, unchanged))

        stage = report["stage"]
        changed = not report["single_clock_unchanged"]
        series = "extend" if extending else "perf"
        with shared.step(output, series, report["steps"], workspace=WORK):
            metrics.measure(args, output, paths, metrics.round_order(stage, changed),
                            checksums, report["batches"])
        report.update(metrics.results(report["batches"], stage, report["driver"], changed,
                                      report["partition_ok"], report["correctness_ok"]))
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
    check_evidence(candidate, output, report)
    frontier = inside(WORK / "frontier")
    previous = inside(WORK / "previous")
    frontiers = pairs("frontier")
    if previous.exists():
        pairs("previous")
    unchanged = report["single_clock_unchanged"]
    paths = round_paths(frontiers, candidate, unchanged)
    binaries, checksums = register(paths)
    if binaries != report["binaries"] or checksums != report["sha256"]:
        raise ValueError("Promotion requires the accepted frontier and candidate binaries")
    build = inside(WORK / "builds" / output.name)
    next_pair = inside(WORK / ".next-frontier")
    older_pair = inside(WORK / ".older-previous")
    if output.name == "R00" or any(path.exists() for path in (build, next_pair, older_pair)):
        raise ValueError("Build destination or promotion scratch already exists")

    new_models = [model for model in MODELS if model != "single-clock" or not unchanged]
    next_pair.mkdir()
    moved_candidate = moved_previous = moved_frontier = False
    try:
        for path in frontiers.values():
            if not path.is_symlink():
                make_alias_relative(path)
        for model in new_models:
            make_alias_relative(candidate / model)
        for model in MODELS:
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
    if unchanged:
        remove_tree(build / "single-clock")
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
    for action in ("check", "baseline", "round", "extend", "promote", "discard", "gc"):
        command = commands.add_parser(action)
        if action not in ("check", "gc"):
            command.add_argument("id")
        if action in ("baseline", "round", "extend"):
            command.add_argument("--cpu", type=int, required=True, choices=(2,))
            for name in ("lock", "rtl", "gsim"):
                command.add_argument(f"--{name}", type=Path, required=True)
        if action == "baseline":
            command.add_argument("--runs", required=True, type=int)
        if action == "round":
            command.add_argument("--stage", choices=metrics.STAGE_RUNS, required=True)
            command.add_argument("--driver", choices=MODELS, required=True)
            for name in ("make", "python", "jobs", "build-cpus", "compiler-build"):
                command.add_argument(f"--{name}", required=True)
    args = parser.parse_args()
    if hasattr(args, "id") and ROUND_ID.fullmatch(args.id) is None:
        parser.error("ROUND must be a single directory name")
    if args.action == "round":
        if args.id == "R00":
            parser.error("ROUND R00 is reserved for the raw generation archive")
        args.make = [args.make, "--no-print-directory", "-f", str(ROOT / "scripts/f49/Makefile"),
                     f"PYTHON={args.python}", f"JOBS={args.jobs}", f"BUILD_CPUS={args.build_cpus}",
                     f"CPU={args.cpu}", f"RTL_BUILD={args.rtl}", f"COMPILER_BUILD={args.compiler_build}"]
    return args


def main():
    args = arguments()
    if args.action == "check":
        metrics.check()
        lifecycle_check.check(sys.modules[__name__])
        return
    inside(WORK).mkdir(parents=True, exist_ok=True)
    descriptor = os.open(WORK, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        shared.lock_fd(descriptor)
        if args.action == "gc":
            gc()
            return
        output = inside(WORK / "rounds" / args.id)
        output.mkdir(parents=True, exist_ok=True)
        if args.action == "baseline":
            paths = {model: binary(path) for model, path in pairs("frontier").items()}
            metrics.baseline(args, output, {**paths, "gsim": args.gsim})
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
