"""Scale F47-style frontier samples to F48 CoreMark counter totals."""

import argparse
from collections import Counter
import csv
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
from types import SimpleNamespace

from gate import (ROOT, WORK, hashes, inside, launch_metadata, lock_fd, log_excerpt, paths_for,
                  publish, quiet, run_one, step)
from run_perf import EVENT_GROUPS
from tuning import COMMIT_EVENTS, profile, read, verify_correctness


BASE_EVENTS = EVENT_GROUPS["base"]
CACHE_EVENTS = tuple(event for event in COMMIT_EVENTS if event not in BASE_EVENTS)
EVENTS = BASE_EVENTS + CACHE_EVENTS
CLASS_EVENTS = {
    "ex_ret_brn_misp:u": "Retired branch mispredictions",
    "bp_l1_tlb_miss_l2_tlb_miss.all:u": "L2 iTLB misses that request a page walk",
    "ic_tag_hit_miss.instruction_cache_miss:u": "Instruction cache misses",
    "ls_l1_d_tlb_miss.all:u": "L1 dTLB misses at all page sizes",
    "ls_l1_d_tlb_miss.all_l2_miss:u": "L2 dTLB misses that request a page walk",
}
CLASSES = ("supernode", "supernode_chunk", "compute_dispatch", "commit", "libc_mem", "other")
CLASSES_DESCRIPTION = {
    "supernode": "Unchunked sn_* symbols and any entry wrappers around chunked supernodes",
    "supernode_chunk": "sn_*_chunk* symbols",
    "compute_dispatch": "compute_active_batch_* and p_compute* symbols, including inlined short supernodes",
    "commit": "p_commit* and copy_next_* symbols",
    "libc_mem": "mem* routines and their optimized variants in libc",
    "other": "Remaining and unresolved symbols",
}
SAMPLE = re.compile(r"\s*(\d+)\s+(\S+):\s+([0-9a-f]+)\s+(.+?)\s+\(([^()]*)\)\s*$")
FUNCTIONS = (
    (re.compile(r"\bsn_\w*_chunk\w*"), "supernode_chunk"),
    (re.compile(r"\bsn_\w+"), "supernode"),
    (re.compile(r"\b(?:compute_active_batch_|p_compute)\w*"), "compute_dispatch"),
    (re.compile(r"\b(?:p_commit|copy_next_)\w*"), "commit"),
)
LIBC = re.compile(r"libc(?:[.-]|$)")
MEMORY_FUNCTION = re.compile(r"(?:^|_)mem\w*")


def symbol_class(symbol, dso):
    for pattern, category in FUNCTIONS:
        if pattern.search(symbol):
            return category
    if LIBC.match(Path(dso).name) and MEMORY_FUNCTION.search(symbol):
        return "libc_mem"
    return "other"


def classify_samples(path, events, *, classes=CLASSES, classify=symbol_class):
    counts = {category: Counter() for category in classes}
    totals = Counter()
    samples = Counter()
    with path.open() as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            match = SAMPLE.fullmatch(line)
            if match is None:
                raise ValueError(f"{path}:{line_number}: unreadable perf sample: {line.rstrip()}")
            period, event, _, symbol, dso = match.groups()
            if event in events:
                weight = int(period)
                counts[classify(symbol, dso)][event] += weight
                totals[event] += weight
                samples[event] += 1
    if any(totals[event] <= 0 for event in events):
        raise ValueError(f"{path}: missing events from {events}; weighted totals were {dict(totals)}")
    return counts, totals, samples


def record_profile(run_args, output, name, events, *, workspace=None, launch=None, **profile_options):
    destination = inside(output / "tmp" / name, workspace)
    quiet()
    try:
        profile(run_args, destination, events, sample_fields="period,event,ip,sym,symoff,dso",
                record_options=("--no-buildid-cache",), launch=launch or launch_metadata(),
                **profile_options)
    except (OSError, ValueError, subprocess.CalledProcessError):
        log_excerpt(destination / "make.log", sys.stdout)
        raise
    return {
        "events": events,
        "command": (destination / "command.txt").read_text().strip(),
        "make_log": (destination / "make.log").read_text(errors="replace"),
        "samples": str((destination / "samples.txt").relative_to(output)),
    }


def scale_classes(counts, totals, means, *, categories=CLASSES):
    classes = {}
    for category in categories:
        weights = {event: counts[category][event] for event in means}
        shares = {event: weights[event] / totals[event] for event in means}
        classes[category] = {
            "sample_period": weights,
            "share": shares,
            "estimate": {event: shares[event] * means[event] for event in means},
        }
    return classes


def collect(args, output, paths, baseline, frontier_runs, steps):
    raw = inside(output / "cache-stat")
    scratch = inside(output / "tmp")
    scratch.mkdir(exist_ok=True)
    run_args = SimpleNamespace(root=ROOT, cpu=args.cpu, rtl=args.rtl, grh=paths["frontier"], output=raw)
    if not args.lock.is_file():
        raise ValueError(f"Missing F47 CPU lock: {args.lock}")
    os.environ["TMPDIR"] = str(scratch)
    with args.lock.open("rb") as lock:
        lock_fd(lock.fileno())
        quiet()
        if hashes(paths) != baseline["sha256"]:
            raise ValueError("Simulator binaries differ from the baseline")
        verify_correctness(paths["frontier"].parents[2] / "correctness/comparison.json")
        cache_runs = []
        if any(event not in baseline["summary"]["frontier"] for event in CACHE_EVENTS):
            with step(output, "attribute-cache-stat", steps):
                for ordinal in range(1, frontier_runs + 1):
                    quiet()
                    run = inside(raw / "cache" / f"{ordinal}-frontier")
                    result_path = run / "result.json"
                    if result_path.is_file():
                        result = json.loads(result_path.read_text())
                        if (result.get("design") != "grh" or result.get("group") != "cache"
                                or result.get("endpoint") != [73583, 49997, 50001, "0x8000131c"]
                                or result.get("launch") != launch_metadata()
                                or set(result.get("counts", {})) != set(CACHE_EVENTS)
                                or set(result.get("running_percent", {}).values()) != {100.0}
                                or not (run / "perf.csv").is_file()):
                            raise ValueError(f"Invalid completed cache-stat record: {result_path}")
                        cache_runs.append({"raw_csv": str((run / "perf.csv").relative_to(output)), **result})
                        continue
                    try:
                        result = run_one(run_args, ordinal, "grh", "cache", "frontier", events=CACHE_EVENTS)
                    except (OSError, ValueError, subprocess.CalledProcessError):
                        log_excerpt(run / "make.log", sys.stdout)
                        raise
                    cache_runs.append({"raw_csv": str((run / "perf.csv").relative_to(output)), **result})
        with step(output, "attribute-base-record", steps):
            base_profile = record_profile(run_args, output, "profile-base", BASE_EVENTS)
        with step(output, "attribute-cache-record", steps):
            cache_profile = record_profile(run_args, output, "profile-cache", COMMIT_EVENTS)
        if hashes(paths_for(args)) != baseline["sha256"]:
            raise ValueError("Simulator binaries changed during sampling")
    return cache_runs, base_profile, cache_profile


def attribute(args, output):
    baseline = read(inside(output / "baseline.json"))
    report_path = inside(output / "attribution.json")
    if report_path.exists():
        raise ValueError(f"Attribution already exists: {report_path}")
    runs = [row for batch in baseline["batches"] if batch["complete"]
            for row in batch["runs"] if row["side"] == "frontier"]
    if baseline["cpu"] != args.cpu or not runs:
        raise ValueError("Attribution requires a completed baseline on the same CPU")
    launch = launch_metadata()
    if baseline.get("launch") != launch:
        raise ValueError("Attribution requires a baseline measured under the current F48 launch policy")
    steps = []
    paths = paths_for(args)
    cache_runs, base_profile, cache_profile = collect(args, output, paths, baseline, len(runs), steps)

    with step(output, "attribute-scale", steps):
        base_counts, totals, sample_counts = classify_samples(output / base_profile["samples"], BASE_EVENTS)
        cache_counts, cache_totals, cache_samples = classify_samples(output / cache_profile["samples"], CACHE_EVENTS)
        totals.update(cache_totals)
        sample_counts.update(cache_samples)
        means = {event: baseline["summary"]["frontier"][event]["mean"] for event in BASE_EVENTS}
        total_sources = dict.fromkeys(BASE_EVENTS, "baseline.json")
        for event in CACHE_EVENTS:
            means[event] = (statistics.mean(run["counts"][event] for run in cache_runs) if cache_runs
                            else baseline["summary"]["frontier"][event]["mean"])
            total_sources[event] = "supplemental_cache_stat" if cache_runs else "baseline.json"
        counts = {category: base_counts[category] + cache_counts[category] for category in CLASSES}
        classes = scale_classes(counts, totals, means)
        tsv = inside(output / "attribution.tsv")
        pending_tsv = inside(output / "attribution.tsv.pending")
        with pending_tsv.open("w", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("class", *EVENTS))
            for category, values in classes.items():
                writer.writerow((category, *(f"{values['estimate'][event]:.3f}" for event in EVENTS)))
        pending_tsv.replace(tsv)

    publish(report_path, {
        "binary": str(paths["frontier"]),
        "sha256": baseline["sha256"]["frontier"],
        "cpu": args.cpu,
        "launch": launch,
        "guest_cycle_limit": 50000,
        "events": EVENTS,
        "event_notes": {
            "ls_dmnd_fills_from_sys.all:u": "AMD demand data fills from all sources, an L1D-miss proxy",
            "ls_dmnd_fills_from_sys.local_l2:u": "AMD demand data fills sourced from local L2",
        },
        "method": "For each event, multiply each symbol class's share of total sample periods by the perf-stat mean. "
                  "The two fills events use the cache record. Core counter shares use the base record.",
        "baseline_mean": means,
        "perf_stat_total_sources": total_sources,
        "supplemental_cache_stat": cache_runs,
        "profile": {"base": base_profile, "cache": cache_profile},
        "sample_count": sample_counts,
        "sample_period_total": totals,
        "class_notes": CLASSES_DESCRIPTION,
        "classes": classes,
        "steps": steps,
    })
    print(report_path)


def attribute_class_events(args, output):
    report_path = inside(output / "class-events.json")
    if report_path.exists():
        raise ValueError(f"Class events already exist: {report_path}")
    miss_path = inside(output / "misses.json")
    misses = read(miss_path)
    launch = launch_metadata()
    if misses["cpu"] != args.cpu or misses["launch"] != launch:
        raise ValueError(f"{miss_path}: class events require the same CPU and launch policy")
    events = tuple(CLASS_EVENTS)
    means = {event: misses["events"][event]["grh"]["count"] for event in events}
    paths = paths_for(args)
    scratch = inside(output / "tmp")
    scratch.mkdir(exist_ok=True)
    os.environ["TMPDIR"] = str(scratch)
    run_args = SimpleNamespace(root=ROOT, cpu=args.cpu, rtl=args.rtl, grh=paths["frontier"])
    steps = []
    with step(output, "class-events-record", steps):
        with args.lock.open("rb") as lock:
            lock_fd(lock.fileno())
            quiet()
            if hashes(paths) != misses["sha256"]:
                raise ValueError(f"{miss_path}: simulator binaries differ from the miss inventory")
            verify_correctness(paths["frontier"].parents[2] / "correctness/comparison.json")
            recording = record_profile(run_args, output, "profile-class-events", events)
            if hashes(paths_for(args)) != misses["sha256"]:
                raise ValueError("Simulator binaries changed during event sampling")
    with step(output, "class-events-scale", steps):
        counts, totals, sample_counts = classify_samples(output / recording["samples"], events)
        classes = scale_classes(counts, totals, means)
    publish(report_path, {
        "binary": str(paths["frontier"]),
        "sha256": misses["sha256"]["frontier"],
        "cpu": args.cpu,
        "launch": launch,
        "guest_cycle_limit": 50000,
        "events": events,
        "event_notes": CLASS_EVENTS,
        "method": "Multiply each class's share of observed sample periods by the mean of two perf-stat "
                  "runs for that event. Samples use non-precise PMU interrupts and can skid across symbols.",
        "perf_stat_source": miss_path.name,
        "perf_stat_mean": means,
        "profile": recording,
        "sample_count": sample_counts,
        "sample_period_total": totals,
        "class_notes": CLASSES_DESCRIPTION,
        "classes": classes,
        "steps": steps,
    })
    print(report_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("id")
    parser.add_argument("--cpu", type=int, choices=(2,), required=True)
    for name in ("lock", "rtl", "gsim"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--class-events", action="store_true",
                        help="sample the GRH miss inventory events and publish class-events.json")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.id):
        parser.error("ROUND must be a single directory name")
    fd = os.open(inside(WORK), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        lock_fd(fd)
        output = inside(WORK / "rounds" / args.id)
        if args.class_events:
            attribute_class_events(args, output)
        else:
            attribute(args, output)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
