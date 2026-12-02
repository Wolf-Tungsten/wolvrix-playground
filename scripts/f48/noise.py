"""Compare frontier launch conditions without changing the F48 gate."""

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import shlex
import statistics
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import gate
import run_perf


# Interleave the conditions so elapsed time and predecessor are not fixed by condition.
ORDER = ("aslr", "fixed", "stack16", "fixed", "aslr", "stack16",
         "aslr", "fixed", "stack16", "aslr", "fixed", "stack16")
THP = Path("/sys/kernel/mm/transparent_hugepage")
FILLS = "ls_dmnd_fills_from_sys.all:u"
HARDWARE_EVENTS = (*gate.EVENTS, FILLS)
SOFTWARE_EVENTS = ("minor-faults", "major-faults", "context-switches", "cpu-migrations")
EVENTS = (*HARDWARE_EVENTS, *SOFTWARE_EVENTS)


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


def process(cpu, binary, siblings):
    snapshot = hardware(cpu, siblings)
    argv = ["ps", "-C", "emu", "-o", "pid="]
    result = subprocess.run(argv, capture_output=True, text=True)
    for pid in result.stdout.split():
        proc = Path("/proc") / pid
        try:
            if (proc / "exe").readlink() != binary:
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


def observe(stop, samples, args, binary, siblings):
    os.sched_setaffinity(0, os.sched_getaffinity(0) - {int(cpu[3:]) for cpu in siblings})
    start = time.monotonic()
    for offset in (3, 12, 21):
        if stop.wait(max(0, start + offset - time.monotonic())):
            break
        samples.append({"launch_elapsed_s": round(time.monotonic() - start, 3),
                        **process(args.cpu, binary, siblings)})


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
def measurement_locks(lock):
    fd = os.open(gate.WORK, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        gate.lock_fd(fd)
        with lock.open("rb") as cpu_lock:
            gate.lock_fd(cpu_lock.fileno())
            yield
    finally:
        os.close(fd)


def measure(args, output, report, binary, gsimbin, siblings):
    command_for = run_perf.command_for
    run_perf.EVENT_GROUPS["noise"] = HARDWARE_EVENTS
    run_args = SimpleNamespace(root=gate.ROOT, output=output / "noise-raw", cpu=args.cpu,
                               rtl=args.rtl, gsim=gsimbin, grh=binary)
    completed = len(report["runs"])
    previous = ORDER[completed - 1] if completed else None
    for ordinal, condition in enumerate(ORDER[completed:], completed + 1):
        gate.quiet()
        wrapper = ["prlimit", "--stack=" + str((16 if condition == "stack16" else 8) * 1024 ** 2) + ":",
                   "setarch", os.uname().machine]
        if condition != "aslr":
            wrapper.append("-R")

        def command_with_condition(run_args, run, design, group):
            command = command_for(run_args, run, design, group)
            index = next(i for i, arg in enumerate(command) if arg.startswith("XS_EMU_PREFIX="))
            prefix = shlex.split(command[index].split("=", 1)[1])
            prefix[prefix.index("-e") + 1] = ",".join(EVENTS)
            after_perf = prefix.index("--") + 1
            prefix[after_perf:after_perf] = wrapper
            command[index] = "XS_EMU_PREFIX=" + shlex.join(prefix)
            return command

        samples = []
        stop = threading.Event()
        observer = threading.Thread(target=observe, args=(stop, samples, args, binary, siblings))
        row = {"position": ordinal, "condition": condition, "predecessor": previous,
               "wrapper": wrapper, "before": hardware(args.cpu, siblings), "samples": samples,
               "raw": f"noise-raw/noise/{ordinal}-{condition}"}
        report["runs"].append(row)
        observer.start()
        try:
            with patch.object(run_perf, "command_for", command_with_condition):
                row.update(gate.run_one(run_args, ordinal, "grh", "noise", condition))
            # A process can finish with no migrations or major faults.
            csv = (output / row["raw"] / "perf.csv").read_text()
            row["counts"].update(run_perf.parse_perf_stat(csv, SOFTWARE_EVENTS))
            running = run_perf.running_percent(csv, SOFTWARE_EVENTS)
            if any(percent != 100.0 for percent in running.values()):
                raise ValueError(f"{row['raw']}: incomplete software counter run {running}")
            row["running_percent"].update(running)
            run_perf.save(output / row["raw"] / "result.json",
                          {key: row[key] for key in ("design", "group", "endpoint", "host_s", "wall_s",
                                                    "rss_kib", "counts", "running_percent")})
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
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.id):
        parser.error("ROUND must be a single directory name")
    output = gate.inside(gate.WORK / "rounds" / args.id)
    cpu_dir = Path(f"/sys/devices/system/cpu/cpu{args.cpu}")
    siblings = {"cpu" + cpu for cpu in (cpu_dir / "topology/thread_siblings_list").read_text().strip().split(",")}
    report = {
        "cpu": args.cpu, "order": ORDER, "events": EVENTS, "runs": [], "historical": historical(),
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
        if any(source["sha256"]["frontier"] != report["sha256"]["frontier"] for source in report["historical"]):
            raise ValueError("Frontier binary differs from the archived runs")
        output.mkdir(exist_ok=True)
        if args.resume:
            saved = gate.read(gate.inside(output / "noise.json"))
            if (saved.get("complete") or saved["sha256"] != report["sha256"] or saved["cpu"] != args.cpu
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
