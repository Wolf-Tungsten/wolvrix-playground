"""Measure executable inode, path, environment and allocator effects."""

from collections import defaultdict
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace

import gate


INSTRUCTIONS = "instructions:u"
L1I = "ic_tag_hit_miss.instruction_cache_miss:u"
L2I = "l2_cache_req_stat.ic_fill_miss:u"
EVENTS = (gate.CYCLES, INSTRUCTIONS, L1I, L2I)
COPY_COUNTS = {"grh": 5, "gsim": 3}
ENVIRONMENTS = {
    "pad-1024": {"F48_ENV_PADDING": "x" * 1024},
    "pad-4096": {"F48_ENV_PADDING": "x" * 4096},
    "mmap-4k": {"MALLOC_MMAP_THRESHOLD_": "4096"},
    "brk-128m": {"MALLOC_MMAP_THRESHOLD_": "134217728"},
}


def schedule():
    copies = [[(design, f"copy-{index}") for design, count in COPY_COUNTS.items() if index <= count]
              for index in range(1, max(COPY_COUNTS.values()) + 1)]
    copies = [entry for pair in copies for entry in pair]
    originals = [("grh", "original"), ("gsim", "original")] * 2
    variants = [(design, condition) for condition in ("short", "long", "pad-1024", "pad-4096")
                for design in COPY_COUNTS]
    return {
        "copy": originals + copies + copies[::-1] + originals[::-1],
        "path-env": variants + variants[::-1],
        "heap": [(design, condition) for design in COPY_COUNTS
                 for condition in ("mmap-4k", "brk-128m", "brk-128m", "mmap-4k")],
    }


@contextmanager
def link(source, target):
    target.hardlink_to(source)
    try:
        yield
    finally:
        target.unlink()


@contextmanager
def heap_sample(executable, cpu, siblings, enabled):
    sample = {}
    if not enabled:
        yield sample
        return
    cancelled = threading.Event()

    def observe():
        if cancelled.wait(5):
            return
        try:
            affinity = os.sched_getaffinity(0) - {int(sibling[3:]) for sibling in siblings} - {cpu}
            if affinity:
                os.sched_setaffinity(0, affinity)
            pids = subprocess.run(["ps", "-C", "emu", "-o", "pid="], capture_output=True,
                                  text=True, check=True).stdout.split()
            for pid in pids:
                proc = Path("/proc") / pid
                if (proc / "exe").readlink() == executable:
                    sample["pid"] = int(pid)
                    sample["maps"] = (proc / "maps").read_text().splitlines()
                    sample["status"] = (proc / "status").read_text().splitlines()
                    break
        except (OSError, subprocess.CalledProcessError) as error:
            sample["error"] = str(error)

    observer = threading.Thread(target=observe)
    observer.start()
    try:
        yield sample
    finally:
        cancelled.set()
        observer.join()


def measure(args, output, report, paths, stage, group, order, siblings, hardware):
    run_args = SimpleNamespace(root=gate.ROOT, output=output / "placement-raw", cpu=args.cpu,
                               rtl=args.rtl, grh=paths["frontier"], gsim=paths["gsim"])
    for design, condition in order:
        gate.quiet()
        ordinal = len(report["runs"]) + 1
        run_id = f"{ordinal:02}"
        label = f"{design}-{condition}".ljust(16, "_")
        source = paths["frontier" if design == "grh" else "gsim"]
        private = condition.startswith("copy-")
        if private:
            source = stage / f"{design}-{condition}"
        executable = stage / "emu"
        if condition == "long":
            executable = stage / ("long-" + "x" * 160) / "emu"
        env = ENVIRONMENTS.get(condition, {})
        inode = source.stat().st_ino
        fresh = private and not any(row["inode"] == inode for row in report["runs"])
        raw = f"placement-raw/placement/{run_id}-{label}"
        row = {"position": ordinal, "factor": group, "design": design, "condition": condition,
               "raw": raw, "inode": inode, "source": str(source), "executable": str(executable),
               "argv0_bytes": len(os.fsencode(executable)), "private_copy": private,
               "fresh_copy": fresh, "environment": {key: (len(value) if key == "F48_ENV_PADDING"
                                                            else value) for key, value in env.items()},
               "before": hardware(args.cpu, siblings)}
        report["runs"].append(row)
        try:
            with link(source, executable), heap_sample(executable, args.cpu, siblings, group == "heap") as sample:
                row.update(gate.run_one(run_args, run_id, design, "placement", label, events=EVENTS,
                                        executable=executable, env_overrides=env, fresh_copy=False))
            if group == "heap":
                row["process"] = sample
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            row["error"] = str(error)
            gate.log_excerpt(output / raw / "make.log", sys.stdout)
            raise
        finally:
            row.update(fresh_copy=fresh, after=hardware(args.cpu, siblings))
            gate.publish(output / "placement-noise.json", report)


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["factor"], row["design"], row["condition"]].append(row)
    result = {}
    for (factor, design, condition), samples in groups.items():
        detail = {event: [row["counts"][event] for row in samples] for event in EVENTS}
        detail["wall_s"] = [row["wall_s"] for row in samples]
        detail["cycles_median"] = statistics.median(detail[gate.CYCLES])
        detail["cycles_repeat_range_pct"] = 100 * (max(detail[gate.CYCLES]) - min(detail[gate.CYCLES])) / detail["cycles_median"]
        result.setdefault(factor, {}).setdefault(design, {})[condition] = detail
    return result


def effects(summary):
    result = {}
    for design in COPY_COUNTS:
        copies = summary["copy"][design]
        original = copies["original"]["cycles_median"]
        medians = [row["cycles_median"] for condition, row in copies.items() if condition != "original"]
        variants = summary["path-env"][design]
        short = variants["short"]["cycles_median"]
        detail = {
            "copy_median_span_pct": 100 * (max(medians) - min(medians)) / original,
            "copy_vs_original_pct": [100 * (median / original - 1) for median in medians],
            "long_vs_short_pct": 100 * (variants["long"]["cycles_median"] / short - 1),
            "pad_1024_vs_short_pct": 100 * (variants["pad-1024"]["cycles_median"] / short - 1),
            "pad_4096_vs_short_pct": 100 * (variants["pad-4096"]["cycles_median"] / short - 1),
        }
        if "heap" in summary:
            heap = summary["heap"][design]
            detail["brk_vs_mmap_pct"] = 100 * (heap["brk-128m"]["cycles_median"] / heap["mmap-4k"]["cycles_median"] - 1)
        result[design] = detail
    return result


def markdown(report):
    lines = ["# F48 R19 placement measurements", "",
             f"CPU {report['cpu']}, ASLR disabled, 8 MiB stack. Elapsed {report['elapsed_s']:.1f} s.", "",
             "The copy block uses a byte-identical original and independent private inodes at one launch path.",
             "The path/environment blocks reuse each design's original inode.", ""]
    for factor, designs in report["summary"].items():
        lines.extend([f"## {factor}", "", "| Design | Condition | Cycles (G) | Instructions (G) | L1I misses (M) | L2I misses (M) | Wall (s) |",
                      "|---|---|---:|---:|---:|---:|---:|"])
        for design, conditions in designs.items():
            for condition, detail in conditions.items():
                counts = [", ".join(f"{value / scale:.3f}" for value in detail[event])
                          for event, scale in zip((*EVENTS, "wall_s"), (1e9, 1e9, 1e6, 1e6, 1))]
                lines.append(f"| {design} | {condition} | {' | '.join(counts)} |")
        lines.append("")
    lines.extend(["## Effect sizes", ""])
    for design, detail in report["effects"].items():
        lines.append(f"{design.upper()} copy-to-copy cycle median span {detail['copy_median_span_pct']:.3f}%. "
                     f"Long path {detail['long_vs_short_pct']:+.3f}%, "
                     f"+1 KiB {detail['pad_1024_vs_short_pct']:+.3f}%, "
                     f"+4 KiB {detail['pad_4096_vs_short_pct']:+.3f}% vs short path.")
        if "brk_vs_mmap_pct" in detail:
            lines.append(f"The 128 MiB allocator threshold moved cycle medians "
                         f"{detail['brk_vs_mmap_pct']:+.3f}% vs the 4 KiB threshold.")
        lines.append("")
    lines.append(report["heap_status"])
    return "\n".join(lines) + "\n"


def main(args, measurement_locks, hardware):
    if args.resume:
        raise ValueError("Placement runs require the private inodes from one live session")
    started = time.monotonic()
    output = gate.inside(gate.WORK / "rounds" / args.id)
    report_path = output / "placement-noise.json"
    cpu_dir = Path(f"/sys/devices/system/cpu/cpu{args.cpu}")
    siblings = {"cpu" + cpu for cpu in (cpu_dir / "topology/thread_siblings_list").read_text().strip().split(",")}
    order = schedule()
    with measurement_locks(args.lock):
        gate.quiet()
        paths = gate.paths_for(args)
        checksums = gate.hashes(paths)
        output.mkdir(exist_ok=True)
        if report_path.exists() or (output / "placement-raw").exists():
            raise ValueError(f"Placement report or raw runs already exist: {output}")
        scratch = gate.inside(gate.WORK / "tmp")
        scratch.mkdir(exist_ok=True)
        report = {"cpu": args.cpu, "launch": gate.launch_metadata(), "binaries": {key: str(path) for key, path in paths.items()},
                  "sha256": checksums, "events": EVENTS, "order": order, "runs": [], "complete": False,
                  "fresh_copies_used": True}
        with TemporaryDirectory(prefix="placement-", dir=scratch) as directory:
            stage = Path(directory)
            (stage / ("long-" + "x" * 160)).mkdir()
            for design, count in COPY_COUNTS.items():
                side = "frontier" if design == "grh" else "gsim"
                for index in range(1, count + 1):
                    private = stage / f"{design}-copy-{index}"
                    shutil.copy2(paths[side], private)
                    if gate.digest(private) != checksums[side]:
                        raise ValueError(f"Copy differs from registered binary: {private}")
            phases = report["phase_elapsed_s"] = {}
            for group in ("copy", "path-env"):
                start = time.monotonic()
                measure(args, output, report, paths, stage, group, order[group], siblings, hardware)
                phases[group] = round(time.monotonic() - start, 3)
            summary = summarize(report["runs"])
            if max(abs(value) for detail in effects(summary).values() for value in (
                    detail["copy_median_span_pct"], detail["long_vs_short_pct"],
                    detail["pad_1024_vs_short_pct"], detail["pad_4096_vs_short_pct"])) < 2.0:
                start = time.monotonic()
                measure(args, output, report, paths, stage, "heap", order["heap"], siblings, hardware)
                phases["heap"] = round(time.monotonic() - start, 3)
                report["heap_status"] = "Heap allocation policy tested using glibc mmap thresholds of 4 KiB and 128 MiB."
            else:
                report["heap_status"] = "Heap allocation policy skipped because an inode, path or environment contrast reached 2%."
        if gate.hashes(paths) != checksums or gate.binary(gate.frontier_build()) != paths["frontier"]:
            raise ValueError("Simulator inputs changed during placement measurement")
        report["summary"] = summarize(report["runs"])
        report["effects"] = effects(report["summary"])
        report["elapsed_s"] = round(time.monotonic() - started, 3)
        report["complete"] = True
        gate.publish(report_path, report)
        gate.inside(report_path.with_suffix(".md")).write_text(markdown(report))
    print(report_path)
