"""Judge single-clock GRH changes using the F47 XiangShan workflow."""

import argparse
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from itertools import groupby
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

import run_perf
from run_perf import EVENT_GROUPS, digest, environment, save
from tuning import binary, code_size, percent_change, read, verify_correctness


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "ptmp/firrtl-ingest/F48"
FRONTIER = WORK / "frontier"
CANDIDATE = WORK / "candidate"
INITIAL_FRONTIER = WORK.parent / "F47/tuning/tiered-work/array-512"
GSIM_SHA256 = "9af3d4e086ea46c2a337689a8e60e3d02a45b772983dd381693aced9c399927d"
STAGE_RUNS = {"A": 4, "B": 6, "C": 8}
STAGE_IMPROVEMENT_PCT = {"A": 1.5, "B": 1.0, "C": 0.5}
MIN_FREE_BYTES = 30_000_000_000
# Linux's initial PID namespace has a fixed nsfs inode. A nested ps can succeed
# while showing only sandbox children, which cannot establish host idleness.
INITIAL_PID_NAMESPACE = "pid:[4026531836]"
EVENTS = EVENT_GROUPS["base"]
CYCLES = "cycles:u"
STACK_LIMIT_BYTES = 8 * 1024 ** 2
SIM_OR_BUILD = re.compile(
    r"^(?:emu(?:[-_.].*)?|(?:xs_)?(?:grhsim|gsim)[-_.].*|verilator(?:_bin)?|"
    r"(?:.*-)?(?:clang(?:\+\+)?(?:-\d+)?|gcc(?:-\d+)?|g\+\+(?:-\d+)?|cc|c\+\+)|"
    r"cc1(?:plus)?|ccache|as|ld(?:\.lld)?|lld|collect2|cmake|ninja|wolvrix)$"
)
BUILD_JOB = re.compile(
    r"(?:^|[ /])(?:reemit_grhsim\.py|wolvrix_xs_grhsim\.py|firrtl-opt|"
    r"tuning-(?:compiler|emit|compile)|reemit_grhsim|py_install|"
    r"(?:run_)?xs_\w*emu|_xs_\w*build_emu)(?: |$)"
)


def inside(path, workspace=None):
    workspace = WORK if workspace is None else workspace
    if not path.is_relative_to(workspace) or path.resolve() != path:
        raise ValueError(f"Unsafe F48 path: {path}")
    return path


def lock_fd(fd):
    command = ["flock", "--nonblock", str(fd)]
    result = subprocess.run(command, pass_fds=(fd,), capture_output=True, text=True)
    if result.returncode:
        error = result.stderr.strip() or f"lock busy (exit {result.returncode})"
        raise ValueError(f"{shlex.join(command)}: {error}")


def active_work(line, own_pid):
    pid, state, name, *args = line.split(maxsplit=3)
    if int(pid) == own_pid or state.startswith("Z"):
        return False
    return bool(SIM_OR_BUILD.fullmatch(name) or (
        args and name.startswith(("python", "make", "gmake")) and BUILD_JOB.search(args[0])
    ))


def quiet():
    command = ["ps", "-ww", "-eo", "pid=,stat=,comm=,args="]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    namespace = os.readlink("/proc/self/ns/pid")
    if namespace != INITIAL_PID_NAMESPACE:
        pid_one = next((line.split()[2] for line in result.stdout.splitlines()
                        if line.split()[0] == "1"), "unavailable")
        raise ValueError(f"{shlex.join(command)}: host processes are not visible "
                         f"(PID namespace {namespace}, PID 1 is {pid_one})")
    own_pid = os.getpid()
    busy = [line.strip() for line in result.stdout.splitlines() if active_work(line, own_pid)]
    if busy:
        raise ValueError("Machine is busy:\n" + "\n".join(busy))
    print("No other simulator, compiler or emitter processes are running")


def frontier_build():
    if not FRONTIER.is_symlink():
        if FRONTIER.exists():
            raise ValueError(f"Expected a frontier symlink: {FRONTIER}")
        FRONTIER.symlink_to(INITIAL_FRONTIER)
    build = FRONTIER.resolve(strict=True)
    if build != INITIAL_FRONTIER and build.parent != inside(WORK / "builds"):
        raise ValueError(f"Unexpected frontier build: {build}")
    return build


def publish(path, value, *, workspace=None):
    pending = inside(path.with_suffix(".pending"), workspace)
    save(pending, value)
    pending.replace(inside(path, workspace))


@contextmanager
def step(output, name, steps, *, workspace=None):
    start = time.monotonic()
    log = output / f"{name}.log"
    entry = {"step": name, "log": log.name}
    steps.append(entry)
    print(f"{output.name}: {name}", flush=True)
    try:
        with inside(log, workspace).open("a", buffering=1) as stream, redirect_stdout(stream):
            yield stream
    except Exception as error:
        entry["error"] = str(error)
        if log.resolve() == log:
            with log.open("a") as stream:
                print(error, file=stream)
        raise
    finally:
        entry["elapsed_s"] = round(time.monotonic() - start, 3)


def paths_for(args, candidate=False):
    paths = {"frontier": binary(frontier_build()), "gsim": args.gsim.resolve(strict=True)}
    if candidate:
        paths["candidate"] = inside(binary(CANDIDATE))
    for name, executable in paths.items():
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError(f"{name} emulator is missing or non-executable: {executable}")
        if name != "gsim" and (executable.parents[1] / "emu").resolve(strict=True) != executable:
            raise ValueError(f"{name} harness points to a different emulator: {executable}")
    # The F47 root targets can generate RTL when this prerequisite is absent.
    if not (args.rtl / "rtl/SimTop.sv").is_file():
        raise ValueError(f"Missing prebuilt XiangShan RTL: {args.rtl / 'rtl/SimTop.sv'}")
    return paths


def hashes(paths):
    result = {name: digest(path) for name, path in paths.items()}
    if result["gsim"] != GSIM_SHA256:
        raise ValueError(f"{paths['gsim']}: differs from the archived GSIM SHA-256")
    return result


def launch_prefix():
    return ["prlimit", f"--stack={STACK_LIMIT_BYTES}:", "setarch", os.uname().machine, "-R",
            "sh", str(Path(__file__).with_name("launch.sh").resolve())]


def launch_metadata():
    return {"prefix": launch_prefix(), "personality": "ADDR_NO_RANDOMIZE",
            "stack_limit_bytes": STACK_LIMIT_BYTES}


@contextmanager
def private_executable(source, workspace=None):
    workspace = WORK if workspace is None else workspace
    scratch = inside(workspace / "tmp", workspace)
    scratch.mkdir(exist_ok=True)
    if scratch.stat().st_dev != source.stat().st_dev:
        raise ValueError(f"Simulator and {workspace.name} scratch must share a filesystem: {source}, {scratch}")
    with TemporaryDirectory(prefix="run-", dir=scratch) as directory:
        executable = Path(directory) / "emu"
        with source.open("rb") as original, executable.open("xb") as copy:
            shutil.copyfileobj(original, copy, length=1024 * 1024)
        shutil.copymode(source, executable)
        yield executable


def run_one(args, ordinal, design, group, label=None, *, events=None,
            executable=None, env_overrides=None, fresh_copy=False, workspace=None,
            expected_endpoint=None):
    if fresh_copy:
        if executable is not None or env_overrides:
            raise ValueError("Fresh-copy runs use the gate's executable and environment")
        source = args.gsim if design == "gsim" else args.grh
        with private_executable(source, workspace) as private:
            return run_executable(args, ordinal, design, group, label, events, private, {}, True,
                                  expected_endpoint=expected_endpoint)
    return run_executable(args, ordinal, design, group, label, events,
                          executable, env_overrides or {}, False,
                          expected_endpoint=expected_endpoint)


def run_executable(args, ordinal, design, group, label, events, executable, env_overrides, fresh_copy,
                   *, expected_endpoint=None):
    launch = launch_metadata()
    if executable is not None:
        overrides = [f"{key}={value}" for key, value in env_overrides.items()]
        launch["prefix"] += ["--exec", str(executable), *overrides, "--"]
        launch["executable"] = str(executable)
        launch["fresh_copy"] = fresh_copy
    elif env_overrides:
        raise ValueError("Environment overrides require an execution path")
    return run_perf.run_one(args, ordinal, design, group, label, events=events,
                            launch_prefix=launch["prefix"], launch=launch,
                            expected_endpoint=expected_endpoint)


def run_order(sides, runs):
    return (sides + sides[::-1]) * (runs // 2) + sides * (runs % 2)


def log_excerpt(path, stream, limit=32_768):
    if path.is_file():
        with path.open("rb") as source:
            source.seek(max(path.stat().st_size - limit, 0))
            print(f"\n--- {path} ---\n{source.read().decode(errors='replace')}", file=stream)


def measure(args, output, paths, sides, runs, expected_hashes, batches):
    def verify_hashes():
        if hashes(paths) != expected_hashes:
            raise ValueError("Simulator binaries differ from the registered measurement inputs")

    def verify_final_inputs():
        if hashes(paths) != expected_hashes or binary(frontier_build()) != paths["frontier"]:
            raise ValueError("Simulator inputs changed during measurement")

    measure_order(args, output, paths, run_order(sides, runs), batches,
                  verify_hashes, verify_final_inputs)


def measure_order(args, output, paths, order, batches, verify_initial_inputs, verify_final_inputs,
                  *, workspace=None, endpoints=None):
    root = inside(output / "perf", workspace)
    root.mkdir(exist_ok=True)
    raw_batch = root / f"batch-{len(list(root.iterdir())) + 1}"
    batch = {"order": order, "runs": [], "complete": False, "launch": launch_metadata(),
             "fresh_copies_used": True}
    batches.append(batch)
    if not args.lock.is_file():
        raise ValueError(f"Missing F47 CPU lock: {args.lock}")
    with args.lock.open("rb") as lock:
        lock_fd(lock.fileno())
        quiet()
        verify_initial_inputs()
        raw_batch.mkdir()
        for ordinal, side in enumerate(order, 1):
            quiet()
            design = "gsim" if side == "gsim" else "grh"
            run_args = SimpleNamespace(root=ROOT, output=raw_batch, cpu=args.cpu, rtl=args.rtl,
                                       gsim=paths.get("gsim"), grh=paths.get(side))
            raw = raw_batch / "base" / f"{ordinal}-{side}"
            try:
                row = run_one(run_args, ordinal, design, "base", side, fresh_copy=True,
                              workspace=workspace,
                              expected_endpoint=None if endpoints is None else endpoints[side])
            except (OSError, ValueError, subprocess.CalledProcessError) as error:
                log_excerpt(raw / "make.log", sys.stdout)
                raise ValueError(f"{error}\nRaw log: {raw / 'make.log'}") from error
            batch["runs"].append({"side": side, "raw": str(raw.relative_to(output)), **row})
        verify_final_inputs()
    batch["complete"] = True


def summarize(batches, sides):
    summary = {}
    for side in sides:
        rows = [row for batch in batches if batch["complete"]
                for row in batch["runs"] if row["side"] == side]
        values = {event: [row["counts"][event] for row in rows] for event in EVENTS}
        values["wall_s"] = [row["wall_s"] for row in rows]
        summary[side] = {}
        for key, numbers in values.items():
            mean, low, high = statistics.mean(numbers), min(numbers), max(numbers)
            summary[side][key] = {"mean": mean, "median": statistics.median(numbers),
                                  "min": low, "max": high,
                                  "spread_pct": 100 * (high - low) / mean if mean else 0.0}
    return summary


def ratio(summary, lhs, rhs, metric):
    return summary[lhs][metric]["mean"] / summary[rhs][metric]["mean"]


def mann_whitney(candidate, frontier):
    n, m = len(candidate), len(frontier)
    pooled = sorted((value, is_candidate) for is_candidate, values in (
        (True, candidate), (False, frontier)) for value in values)
    # Use integer doubled midranks so ties remain exact.
    ranks, observed, start = [], 0, 1
    for _, group in groupby(pooled, key=lambda sample: sample[0]):
        tied = list(group)
        rank = 2 * start + len(tied) - 1
        ranks.extend([rank] * len(tied))
        observed += rank * sum(is_candidate for _, is_candidate in tied)
        start += len(tied)

    # Count candidate labelings by rank sum, including each tied observation.
    sums = [Counter({0: 1})] + [Counter() for _ in candidate]
    for index, rank in enumerate(ranks, 1):
        for size in range(min(index, n), 0, -1):
            for subtotal, count in sums[size - 1].items():
                sums[size][subtotal + rank] += count
    center = n * (n + m + 1)
    distance = abs(observed - center)
    extreme = sum(count for total, count in sums[n].items() if abs(total - center) >= distance)
    return {"u_candidate": (observed - n * (n + 1)) / 2,
            "p_two_sided": extreme / math.comb(n + m, n), "method": "exact permutation"}


def judge(frontier, candidate, stage, partition_ok, correctness_ok, p_value):
    if (not (partition_ok and correctness_ok)
            or candidate["mean"] >= frontier["mean"]
            or candidate["median"] >= frontier["median"]):
        return "reject"
    threshold = STAGE_IMPROVEMENT_PCT[stage]
    if (candidate["mean"] * 100 <= frontier["mean"] * (100 - threshold)
            and candidate["median"] * 100 <= frontier["median"] * (100 - threshold)
            and p_value <= 0.01):
        return "accept"
    return "ambiguous"


def baseline(args, output):
    steps, batches = [], []
    report = inside(output / "baseline.json")
    if report.exists():
        raise ValueError(f"Baseline already exists: {report}")
    with step(output, "baseline", steps):
        paths = paths_for(args)
        quiet()
        checksums = hashes(paths)
        sides = ("frontier", "gsim")
        measure(args, output, paths, sides, args.runs, checksums, batches)
        summary = summarize(batches, sides)
    publish(report, {"cpu": args.cpu, "launch": launch_metadata(), "sha256": checksums,
                     "fresh_copies_used": True,
                     "batches": batches, "summary": summary,
                     "grh_over_gsim": {key: ratio(summary, "frontier", "gsim", key)
                                       for key in (CYCLES, "wall_s")}, "steps": steps})
    print(report)


def run_f47(args, output, report):
    compiler = CANDIDATE / "tmp/compiler"
    logs = {
        "tuning-compiler": (compiler / "install.log",),
        "tuning-emit": (CANDIDATE / "generate.log", CANDIDATE / "generation-resources.log"),
        "tuning-compile": (CANDIDATE / "compile.log", CANDIDATE / "compile-resources.log"),
        "tuning-verify": (CANDIDATE / "correctness/grh.make.log",),
    }
    for target in args.steps:
        with step(output, target, report["steps"]) as stream:
            command = [*args.f47, target]
            print(shlex.join(command), file=stream, flush=True)
            env = environment()
            # F47 points ccache at a shared cache outside the round directory.
            env.update(CCACHE_READONLY="true", CCACHE_NOSTATS="true",
                       CCACHE_TEMPDIR=str(compiler / "install/tmp"))
            try:
                subprocess.run(command, cwd=ROOT, env=env, stdout=stream,
                               stderr=subprocess.STDOUT, check=True)
            finally:
                for log in logs[target]:
                    log_excerpt(log, stream)
            if target == "tuning-emit":
                partition = read(CANDIDATE / "partition.json")
                report["partition_ok"] = partition["same_ordered_compute_members"] is True
                if not report["partition_ok"]:
                    raise ValueError("Frozen partition membership differs")
                publish(output / "partition.json", partition)
            if target == "tuning-verify":
                evidence = CANDIDATE / "correctness/comparison.json"
                verify_correctness(evidence)
                publish(output / "comparison.json", read(evidence))
                report["correctness_ok"] = True


def run_round(args, output):
    verdict_path = inside(output / "verdict.json")
    extending = args.action == "extend"
    if extending:
        report = read(verdict_path)
        if not (any(batch["complete"] for batch in report["batches"])
                and report["partition_ok"] and report["correctness_ok"]):
            raise ValueError("Extend requires a completed, verified measurement batch")
        if report["cpu"] != args.cpu:
            raise ValueError("Extend requires the original measurement CPU")
        if (report.get("launch") != launch_metadata() or report.get("fresh_copies_used") is not True
                or any(batch["complete"] and batch.get("fresh_copies_used") is not True
                       for batch in report["batches"])):
            raise ValueError("Extend requires measurements under the current launch policy")
    else:
        if verdict_path.exists():
            raise ValueError(f"Round already exists: {verdict_path}")
        report = {"stage": args.stage, "cpu": args.cpu, "launch": launch_metadata(),
                  "fresh_copies_used": True,
                  "steps": [], "batches": [],
                  "partition_ok": False, "correctness_ok": False,
                  "thresholds": {"mean_improvement_pct": STAGE_IMPROVEMENT_PCT[args.stage],
                                 "median_improvement_pct": STAGE_IMPROVEMENT_PCT[args.stage],
                                 "mann_whitney_p_max": 0.01,
                                 "strict_non_overlap_required": False,
                                 "runs_per_side": STAGE_RUNS[args.stage]}}
    report.pop("failed_step", None)
    steps = report["steps"]
    try:
        with step(output, "extend-preflight" if extending else "preflight", steps):
            quiet()
            candidate = inside(CANDIDATE)
            if extending:
                check_candidate_owner(candidate, output)
                verify_correctness(CANDIDATE / "correctness/comparison.json")
                if read(CANDIDATE / "partition.json") != read(output / "partition.json"):
                    raise ValueError("Candidate partition evidence changed")
            else:
                if min(shutil.disk_usage(path).free for path in (Path("/"), WORK)) < MIN_FREE_BYTES:
                    raise ValueError("At least 30 GB of free disk space is required")
                if candidate.exists():
                    raise ValueError(f"Candidate directory already exists: {candidate}")
                hashes(paths_for(args))
                candidate.mkdir()
                (candidate / "round-id").write_text(output.name + "\n")
        if not extending:
            run_f47(args, output, report)
        with step(output, "perf", steps):
            paths = paths_for(args, candidate=True)
            checksums = hashes(paths)
            binaries = {name: str(path) for name, path in paths.items()}
            if extending and (checksums != report["sha256"] or binaries != report["binaries"]):
                raise ValueError("Extend requires the original frontier, candidate and GSIM binaries")
            report.update(sha256=checksums, binaries=binaries)
            report["text_bytes"] = {side: code_size(paths[side].parents[2])["text_bytes"]
                                    for side in ("frontier", "candidate")}
            sides = ("frontier", "candidate", "gsim")
            measure(args, output, paths, sides, STAGE_RUNS[report["stage"]], checksums, report["batches"])
        with step(output, "verdict", steps):
            summary = summarize(report["batches"], sides)
            report["summary"] = summary
            frontier, candidate = ({key: value["mean"] for key, value in summary[side].items()}
                                   for side in ("frontier", "candidate"))
            report["candidate_minus_frontier"] = {key: candidate[key] - frontier[key] for key in frontier}
            report["candidate_vs_frontier_pct"] = percent_change(candidate, frontier)
            reference_median = summary["frontier"][CYCLES]["median"]
            median_delta = summary["candidate"][CYCLES]["median"] - reference_median
            observations = {side: [row["counts"][CYCLES] for batch in report["batches"] if batch["complete"]
                                   for row in batch["runs"] if row["side"] == side]
                            for side in ("frontier", "candidate")}
            report["informational_cycles"] = {
                "candidate_minus_frontier_median": median_delta,
                "candidate_vs_frontier_median_pct": 100 * median_delta / reference_median,
                "strict_non_overlap": max(observations["candidate"]) < min(observations["frontier"]),
                "mann_whitney": mann_whitney(observations["candidate"], observations["frontier"]),
            }
            report["grh_over_gsim_cycles"] = {side: ratio(summary, side, "gsim", CYCLES) for side in sides[:2]}
            report["verdict"] = judge(summary["frontier"][CYCLES], summary["candidate"][CYCLES],
                                      report["stage"], report["partition_ok"], report["correctness_ok"],
                                      report["informational_cycles"]["mann_whitney"]["p_two_sided"])
    except Exception:
        report.update(verdict="reject", failed_step=steps[-1]["step"])
        publish(verdict_path, report)
        raise
    publish(verdict_path, report)
    print(f"{report['verdict']} {verdict_path}")


def remove_scratch(path):
    inside(path.parent)
    if path.is_symlink():
        path.unlink()
    elif inside(path).is_dir():
        if not shutil.rmtree.avoids_symlink_attacks:
            raise ValueError("Symlink-safe directory removal is unavailable")
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def replace_link(link, target):
    inside(link.parent)
    if link.exists() and not link.is_symlink():
        raise ValueError(f"Expected a symlink: {link}")
    pending = link.with_name(f".{link.name}.pending")
    if pending.is_symlink():
        pending.unlink()
    pending.symlink_to(target)
    pending.replace(link)


def check_candidate_owner(build, output, *, workspace=None):
    if inside(build / "round-id", workspace).read_text().strip() != output.name:
        raise ValueError(f"{build} belongs to another round")


def promote(output):
    report = read(inside(output / "verdict.json"))
    if report["verdict"] != "accept":
        raise ValueError(f"Round {output.name} has verdict {report['verdict']}")
    build = inside(WORK / "builds" / output.name)
    candidate = inside(CANDIDATE)
    if candidate.exists() and build.exists():
        raise ValueError(f"Both candidate and destination exist: {candidate}, {build}")
    source = candidate if candidate.exists() else build
    check_candidate_owner(source, output)
    if digest(inside(binary(source))) != report["sha256"]["candidate"]:
        raise ValueError(f"{source}: candidate binary differs from the accepted run")
    current = frontier_build()
    previous = Path(report["binaries"]["frontier"]).parents[2]
    if current != build:
        if current != previous or digest(binary(current)) != report["sha256"]["frontier"]:
            raise ValueError(f"{current}: frontier binary differs from the accepted run")
        if source == candidate:
            # The harness creates this alias with an absolute target.
            replace_link(source / "emu/emu", Path("grhsim-compile/emu"))
            build.parent.mkdir(exist_ok=True)
            candidate.rename(build)
        replace_link(FRONTIER, build)
    if previous != build and previous.parent == inside(WORK / "builds"):
        for name in ("model", "emu", "tmp"):
            remove_scratch(previous / name)
    print(f"Promoted {build}")


def discard(output):
    candidate = inside(CANDIDATE)
    check_candidate_owner(candidate, output)
    if FRONTIER.resolve() == candidate:
        raise ValueError(f"Candidate is the active frontier: {candidate}")
    model = inside(candidate / "model")
    evidence = [candidate / "partition.json", model / "generation-identity.json",
                candidate / "correctness/comparison.json", *sorted(model.glob("*-stats.json"))]
    for path in evidence:
        source = inside(path)
        if source.is_file():
            shutil.copyfile(source, inside(output / source.name))
    remove_scratch(candidate)
    print(f"Discarded {candidate}")


def gc():
    scratch = {"tmp", "pycache", "__pycache__", "perf.data"}
    for directory, subdirectories, files in os.walk(WORK, followlinks=False):
        for name in sorted(scratch.intersection(subdirectories + files)):
            remove_scratch(Path(directory) / name)
            if name in subdirectories:
                subdirectories.remove(name)
    subprocess.run(["df", "-h", "/"], check=True)


def check():
    frontier = {"mean": 1000, "median": 1000, "min": 990, "max": 1010}
    tests = (
        ("reject", "A", 1000, 1000, True, True, 0.0001),
        ("reject", "A", 1001, 1001, True, True, 0.0001),
        ("reject", "A", 900, 900, False, True, 0.0001),
        ("reject", "A", 900, 900, True, False, 0.0001),
        ("ambiguous", "A", 985, 996, True, True, 0.0001),
        ("ambiguous", "A", 990, 990, True, True, 0.0001),
        ("ambiguous", "A", 985, 985, True, True, 0.02),
        ("accept", "A", 984, 984, True, True, 0.01),
        ("accept", "B", 1980, 1980, True, True, 0.001),
        ("accept", "C", 1990, 1990, True, True, 0.001),
    )
    for expected, stage, mean, median, partition_ok, correctness_ok, p_value in tests:
        reference = frontier if stage == "A" else {
            "mean": 2000, "median": 2000, "min": 1992, "max": 2008,
        }
        actual = judge(reference, {"mean": mean, "median": median}, stage,
                       partition_ok, correctness_ok, p_value)
        if actual != expected:
            raise ValueError(f"Stage {stage}: expected {expected}, got {actual}")
    r20_frontier = (94.824, 94.756, 94.828, 94.742, 94.657, 94.662, 94.649, 94.877,
                    94.713, 94.698, 94.693, 94.681, 94.613, 94.704, 94.596, 94.688)
    r20_candidate = (94.642, 94.972, 94.293, 91.852, 93.642, 93.239, 92.714, 92.245,
                     94.873, 91.873, 91.737, 91.741, 93.248, 93.450, 93.426, 93.287)
    r20_frontier_summary = {"mean": statistics.mean(r20_frontier),
                            "median": statistics.median(r20_frontier),
                            "min": min(r20_frontier), "max": max(r20_frontier)}
    r20_candidate_summary = {"mean": statistics.mean(r20_candidate),
                             "median": statistics.median(r20_candidate),
                             "min": min(r20_candidate), "max": max(r20_candidate)}
    r20_p_value = mann_whitney(r20_candidate, r20_frontier)["p_two_sided"]
    if not (r20_candidate_summary["max"] >= r20_frontier_summary["min"]
            and (r20_frontier_summary["mean"] - r20_candidate_summary["mean"])
            / r20_frontier_summary["mean"] >= 0.015
            and 0.00001 <= r20_p_value <= 0.001
            and judge(r20_frontier_summary, r20_candidate_summary, "C", True, True,
                      r20_p_value) == "accept"):
        raise ValueError(f"R20-shaped overlapping improvement should accept: p={r20_p_value}")
    if run_order(("F", "C", "G"), 3) != tuple("FCGGCFFCG"):
        raise ValueError("Unexpected three-way order")
    if run_order(("F", "G"), 5) != tuple("FGGFFGGFFG"):
        raise ValueError("Unexpected baseline order")
    active = [active_work(line, own_pid=100) for line in (
        "100 S python python gate.py round --steps tuning-compiler tuning-emit",
        "101 S make make -f scripts/f47/Makefile tuning-compiler",
        "102 R emu ./emu -C 50000",
        "103 Z emu [emu] <defunct>",
    )]
    if active != [False, True, True, False]:
        raise ValueError(f"Unexpected busy process results: {active}")
    launch = launch_metadata()
    expected_prefix = ["prlimit", "--stack=8388608:", "setarch", os.uname().machine, "-R",
                       "sh", str(ROOT / "scripts/f48/launch.sh")]
    if launch != {"prefix": expected_prefix, "personality": "ADDR_NO_RANDOMIZE",
                  "stack_limit_bytes": 8388608}:
        raise ValueError(f"Unexpected launch policy: {launch}")
    probe = subprocess.run([*launch["prefix"], "true"], capture_output=True, text=True, check=True)
    if not re.fullmatch(r"\[F48 launch\] pid=\d+ personality=[0-9a-f]{8} stack_soft_kib=8192\n",
                        probe.stderr):
        raise ValueError(f"Missing launch evidence: {probe.stderr}")
    with TemporaryDirectory(dir=WORK) as directory:
        fixture = Path(directory)
        source = fixture / "emu"
        source.write_text("#!/bin/sh\nprintf '%s\\n' \"$0\" \"$F48_CHECK_PADDING\" \"$@\"\n")
        source.chmod(0o700)
        with private_executable(source) as first, private_executable(source) as second:
            identities = {path.stat().st_ino for path in (source, first, second)}
            if (len(identities) != 3 or any(path.read_bytes() != source.read_bytes()
                                            for path in (first, second))):
                raise ValueError("Expected independent byte-identical executable copies")
            command = [*launch["prefix"], "--exec", str(first), "F48_CHECK_PADDING=pad", "--",
                       "stdbuf", "-oL", "-eL", "./emu", "argument"]
            result = subprocess.run(command, capture_output=True, text=True, check=True)
            if result.stdout.splitlines() != [str(first), "pad", "argument"]:
                raise ValueError(f"Unexpected private launch arguments: {result.stdout!r}")
        if first.exists() or second.exists() or not source.exists():
            raise ValueError("Private simulator copies were not cleaned up")
        csv = fixture / "perf.csv"
        csv.write_text("0,,major-faults,123,100.00,\n0,,cpu-migrations,123,100.00,\n")
        events = ("major-faults", "cpu-migrations")
        counts, running = run_perf.read_run_counts(csv, events)
        if counts != dict.fromkeys(events, 0) or running != dict.fromkeys(events, 100.0):
            raise ValueError(f"Expected valid zero perf counts, got {counts}, {running}")
    rows = [{"side": "frontier", "wall_s": wall, "counts": dict.fromkeys(EVENTS, 0)}
            for wall in (1, 2, 6)]
    summary = summarize([{"complete": True, "runs": rows}], ("frontier",))["frontier"]
    if summary["wall_s"]["median"] != 2 or summary["wall_s"]["mean"] != 3:
        raise ValueError(f"Unexpected wall summary: {summary['wall_s']}")
    if summary[CYCLES]["spread_pct"] != 0.0:
        raise ValueError(f"Unexpected zero counter summary: {summary[CYCLES]}")
    if STAGE_RUNS != {"A": 4, "B": 6, "C": 8}:
        raise ValueError(f"Unexpected stage run counts: {STAGE_RUNS}")
    for candidate, frontier, u, p in (
        ((1, 2), (3, 4), 0, 1 / 3),
        ((1, 4), (2, 3), 2, 1),
        ((1, 1, 2), (2, 3, 3), 0.5, 0.2),
        ((2, 3, 3), (1, 1, 2), 8.5, 0.2),
        ((7,) * 8, (7,) * 8, 32, 1),
        ((1,) * 16, (2,) * 16, 0, 2 / 601080390),
    ):
        result = mann_whitney(candidate, frontier)
        if result["u_candidate"] != u or result["p_two_sided"] != p:
            raise ValueError(f"Unexpected Mann–Whitney result: {result}")
    print(f"PASS: {len(tests) + 1} verdict, stage counts, interleaving, process, launch, fresh-copy, "
          "zero-count, median and Mann–Whitney cases")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("check", "baseline", "round", "extend", "promote", "discard", "gc"):
        command = commands.add_parser(action)
        if action not in ("check", "gc"):
            command.add_argument("id")
        if action in ("baseline", "round", "extend"):
            command.add_argument("--cpu", required=True, type=int, choices=(2,))
            for name in ("lock", "rtl", "gsim"):
                command.add_argument(f"--{name}", required=True, type=Path)
        if action == "baseline":
            command.add_argument("--runs", required=True, type=int)
        if action == "round":
            command.add_argument("--stage", required=True, choices=STAGE_RUNS)
            command.add_argument("--steps", required=True, nargs=4)
            command.add_argument("--f47", required=True, nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.action == "check":
        check()
        return
    if args.action != "gc" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.id):
        parser.error("ROUND must be a single directory name")
    if args.action == "baseline" and args.runs < 1:
        parser.error("RUNS must be positive")
    inside(WORK).mkdir(parents=True, exist_ok=True)
    fd = os.open(WORK, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        lock_fd(fd)
        if args.action == "gc":
            gc()
            return
        output = inside(WORK / "rounds" / args.id)
        output.mkdir(parents=True, exist_ok=True)
        if args.action == "baseline":
            baseline(args, output)
        elif args.action in ("round", "extend"):
            run_round(args, output)
        elif args.action == "promote":
            promote(output)
        else:
            discard(output)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        print(f"{shlex.join(error.cmd)}: {error.stderr or error}", file=sys.stderr)
        sys.exit(1)
    except (KeyError, OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
