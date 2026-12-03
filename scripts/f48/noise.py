"""Measure frontier run-to-run variation under the F48 launch policy."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import gate


CONDITION = "fixed"
ORDER = (CONDITION,) * 12
THP = Path("/sys/kernel/mm/transparent_hugepage")
FILLS = "ls_dmnd_fills_from_sys.all:u"
SOFTWARE_EVENTS = ("minor-faults", "major-faults", "context-switches", "cpu-migrations")
EVENTS = (*gate.EVENTS, FILLS, *SOFTWARE_EVENTS)


def text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


def hardware(cpu, siblings):
    cpufreq = Path(f"/sys/devices/system/cpu/cpu{cpu}/cpufreq")
    hwmon = Path("/sys/class/hwmon")
    return {
        "freq_khz": {name: text(cpufreq / name)
                     for name in ("scaling_cur_freq", "cpuinfo_avg_freq")},
        "temperature_millicelsius": {
            text(sensor.with_name(sensor.name.replace("_input", "_label"))) or str(sensor): text(sensor)
            for hw in hwmon.glob("hwmon*") if text(hw / "name") == "k10temp"
            for sensor in hw.glob("temp*_input")
        },
        "cpu_jiffies": {line.split()[0]: list(map(int, line.split()[1:]))
                        for line in Path("/proc/stat").read_text().splitlines()
                        if line.split()[0] in siblings},
    }


def process(cpu, siblings):
    snapshot = hardware(cpu, siblings)
    argv = ["ps", "-C", "emu", "-o", "pid="]
    result = subprocess.run(argv, capture_output=True, text=True)
    for pid in result.stdout.split():
        proc = Path("/proc") / pid
        try:
            binary = (proc / "exe").readlink()
            if binary.parent.parent != gate.WORK / "tmp" or not binary.parent.name.startswith("run-"):
                continue
            snapshot["pid"] = int(pid)
            for name in ("smaps_rollup", "personality", "limits", "status"):
                snapshot[name] = text(proc / name)
            snapshot["mappings"] = [line for line in (proc / "maps").read_text().splitlines()
                                    if any(label in line for label in (str(binary), "[heap]", "[stack]",
                                                                       "libc.so", "nemu"))]
        except OSError as error:
            snapshot["process_error"] = str(error)
        break
    return snapshot


def observe(stop, samples, args, siblings):
    os.sched_setaffinity(0, os.sched_getaffinity(0) - {int(cpu[3:]) for cpu in siblings})
    start = time.monotonic()
    for offset in (3, 12, 21):
        if stop.wait(max(0, start + offset - time.monotonic())):
            break
        samples.append({"launch_elapsed_s": round(time.monotonic() - start, 3),
                        **process(args.cpu, siblings)})


def historical():
    reports = []
    for round_id, filename in (("R00c", "baseline.json"), ("R01", "verdict.json")):
        report = gate.read(gate.WORK / "rounds" / round_id / filename)
        runs = []
        for batch_id, batch in enumerate(report["batches"], 1):
            previous = None
            for position, row in enumerate(batch["runs"], 1):
                runs.append({**row, "batch": batch_id, "position": position, "predecessor": previous})
                previous = row["side"]
        reports.append({"round": round_id, "source": filename, "sha256": report["sha256"], "runs": runs})
    return reports


@contextmanager
def measurement_locks(lock, workspace=gate.WORK):
    fd = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        gate.lock_fd(fd)
        with lock.open("rb") as cpu_lock:
            gate.lock_fd(cpu_lock.fileno())
            yield
    finally:
        os.close(fd)


def measure(args, output, report, binary, gsimbin, siblings):
    run_args = SimpleNamespace(root=gate.ROOT, output=output / "noise-raw", cpu=args.cpu,
                               rtl=args.rtl, gsim=gsimbin, grh=binary)
    completed = len(report["runs"])
    previous = ORDER[completed - 1] if completed else None
    for ordinal, condition in enumerate(ORDER[completed:], completed + 1):
        gate.quiet()
        samples = []
        stop = threading.Event()
        observer = threading.Thread(target=observe, args=(stop, samples, args, siblings))
        row = {"position": ordinal, "condition": condition, "predecessor": previous,
               "before": hardware(args.cpu, siblings), "samples": samples,
               "raw": f"noise-raw/noise/{ordinal}-{condition}"}
        report["runs"].append(row)
        observer.start()
        try:
            row.update(gate.run_one(run_args, ordinal, "grh", "noise", condition, events=EVENTS,
                                    fresh_copy=True))
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            row["error"] = str(error)
            gate.log_excerpt(output / row["raw"] / "make.log", sys.stdout)
            raise
        finally:
            stop.set()
            observer.join()
            row["after"] = hardware(args.cpu, siblings)
            gate.publish(output / "noise.json", report)
        previous = condition


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("id")
    parser.add_argument("--cpu", required=True, type=int, choices=(2,))
    for name in ("lock", "rtl", "gsim"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--placement", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.id):
        parser.error("ROUND must be a single directory name")
    if args.placement:
        import placement

        placement.main(args, measurement_locks, hardware)
        return
    output = gate.inside(gate.WORK / "rounds" / args.id)
    cpu_dir = Path(f"/sys/devices/system/cpu/cpu{args.cpu}")
    siblings = {"cpu" + cpu for cpu in (cpu_dir / "topology/thread_siblings_list").read_text().strip().split(",")}
    report = {
        "cpu": args.cpu, "launch": gate.launch_metadata(), "order": ORDER, "events": EVENTS,
        "fresh_copies_used": True,
        "runs": [], "historical": historical(),
        "host": {"aslr": text(Path("/proc/sys/kernel/randomize_va_space")),
                 "thp": {name: text(THP / name) for name in ("enabled", "defrag", "shmem_enabled")},
                 "cpu_policy": {name: text(cpu_dir / "cpufreq" / name) for name in
                                ("scaling_driver", "scaling_governor", "energy_performance_preference")},
                 "siblings": sorted(siblings), "numa_online": text(Path("/sys/devices/system/node/online"))},
    }
    with measurement_locks(args.lock):
        gate.quiet()
        paths = gate.paths_for(args)
        report["sha256"] = gate.hashes(paths)
        output.mkdir(exist_ok=True)
        if args.resume:
            saved = gate.read(gate.inside(output / "noise.json"))
            if (saved.get("complete") or saved["sha256"] != report["sha256"] or saved["cpu"] != args.cpu
                    or saved.get("launch") != report["launch"]
                    or saved.get("fresh_copies_used") is not True
                    or tuple(saved["order"]) != ORDER or tuple(saved["events"]) != EVENTS
                    or any(row.get("error") or set(row.get("counts", {})) != set(EVENTS)
                           for row in saved["runs"])):
                raise ValueError(f"Cannot resume noise report: {output / 'noise.json'}")
            report = saved
        elif (output / "noise.json").exists() or (output / "noise-raw").exists():
            raise ValueError(f"Noise report or raw runs already exist: {output}")
        measure(args, output, report, paths["frontier"], paths["gsim"], siblings)
        if gate.hashes(paths) != report["sha256"] or gate.binary(gate.frontier_build()) != paths["frontier"]:
            raise ValueError("Simulator inputs changed during measurement")
        report["complete"] = True
        report["summary"] = {}
        for condition in dict.fromkeys(ORDER):
            rows = [row for row in report["runs"] if row["condition"] == condition]
            summary = report["summary"][condition] = {}
            for event in EVENTS:
                values = [row["counts"][event] for row in rows]
                summary[event] = [min(values), statistics.median(values), max(values)]
        report["summary_statistic_order"] = ["min", "median", "max"]
        gate.publish(output / "noise.json", report)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
