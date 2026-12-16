"""Validate a complete CoreMark run and its training run, then report host counters."""

import csv
import hashlib
import json
from pathlib import Path
import re
import sys


def workload(directory, log_name):
    log = (directory / log_name).read_text(errors="replace")

    def capture(pattern):
        match = re.search(pattern, log)
        if not match:
            raise ValueError(f"{directory}: missing {pattern}")
        return match.group(1)

    def number(pattern):
        return int(capture(pattern).replace(",", ""))

    required = ("DRAMsim3 memory system initialized.", "Running CoreMark for 2 iterations",
                "Difftest enabled.", "Seed=0 Guest cycle spent:")
    if not all(message in log for message in required):
        raise ValueError(f"{directory}: expected DRAMsim3, Difftest, seed 0 and full CoreMark")
    if capture(r"HIT GOOD TRAP at pc = (0x[0-9a-f]+)") != "0x80001ca0":
        raise ValueError(f"{directory}: unexpected exit PC")
    if number(r"Iterations\s*:\s*(\d+)") != 2:
        raise ValueError(f"{directory}: wrong iteration count")
    expected = {"seedcrc": "e9f5", "crclist": "e714", "crcmatrix": "1fd7", "crcstate": "8e3a", "crcfinal": "72be"}
    for key, crc in expected.items():
        if capture(rf"{key}\s*:\s*0x([a-fA-F0-9]+)").lower() != crc:
            raise ValueError(f"{directory}: {key} mismatch")
    dram = json.loads((directory / "dramsim3.json").read_text())
    reads = sum(channel["num_reads_done"] for channel in dram.values())
    writes = sum(channel["num_writes_done"] for channel in dram.values())
    if {key: channel["num_reads_done"] for key, channel in dram.items()} != {"0": 141, "1": 136} or writes:
        raise ValueError(f"{directory}: unexpected DRAM traffic")
    return {
        "pc": "0x80001ca0",
        "instrCnt": number(r"Core-0 instrCnt = ([\d,]+)"),
        "cycleCnt": number(r"cycleCnt = ([\d,]+)"),
        "guest_cycles": number(r"Guest cycle spent: ([\d,]+)"),
        "coremark_ms": number(r"Total time \(ms\)\s*:\s*([\d,]+)"),
        "dram_reads": reads,
        "dram_writes": writes,
        "crc": expected,
        "host_ms": number(r"Host time spent: ([\d,]+)ms"),
    }


def peer_load(directory, cpu):
    def read(name):
        counters = {}
        for line in (directory / name).read_text().splitlines():
            label, *fields = line.split()
            if label.startswith("cpu") and label[3:].isdigit():
                counters[int(label[3:])] = tuple(map(int, fields[:8]))
        return counters

    before, after = read("before"), read("after")
    if before.keys() != after.keys() or cpu not in before:
        raise ValueError("online CPU set changed")
    peers = {}
    for index in before:
        if index == cpu:
            continue
        delta = [end - start for end, start in zip(after[index], before[index])]
        peers[index] = 100 * (1 - (delta[3] + delta[4]) / sum(delta))
    return peers


def shared_cpus(cpu, resource):
    path = Path(f"/sys/devices/system/cpu/cpu{cpu}") / resource
    if not path.is_file():
        return None
    cpus = set()
    for entry in path.read_text().strip().split(","):
        first, _, last = entry.partition("-")
        cpus.update(range(int(first), int(last or first) + 1))
    return cpus


def validate_training(profile, reference):
    training = workload(profile, "train.log")
    if profile != reference:
        baseline = workload(reference, "train.log")
        if any(training[key] != baseline[key] for key in training if key != "host_ms"):
            raise ValueError(f"{profile}: training differs from R00 {training} vs {baseline}")
    return training


def measure(directory, training):
    sample = workload(directory, "emu.log")
    if any(sample[key] != training[key] for key in sample if key != "host_ms"):
        raise ValueError(f"{directory}: run differs from training {sample} vs {training}")
    events = {}
    for row in csv.reader((directory / "stat.csv").read_text().splitlines()):
        if not row or row[0].startswith("#"):
            continue
        count, unit, event, runtime, percent = row[:5]
        if float(percent) < 99.99:
            raise ValueError(f"{directory}: multiplexed {event}")
        events[event] = float(count) if unit == "msec" else int(count)
    wall = events["duration_time"] / 1e9
    instructions = events["instructions:u"]
    cycles = events["cycles:u"]
    cpu = int((directory / "cpu").read_text())
    peers = peer_load(directory, cpu)

    def peak(resource):
        group = shared_cpus(cpu, resource)
        return max((busy for peer, busy in peers.items() if group is None or peer in group), default=0)

    slp = directory / "train-slp"
    profile_file = (directory / "profile.sha256").read_text().split(maxsplit=1)[1].strip()
    options = {}
    for stage in ("train", "use"):
        path = directory / f"{stage}-options"
        if path.is_file():
            options[stage] = path.read_text().strip().replace(str(Path(profile_file).parent), "@PGO")
    if options:
        if ("-fprofile-generate=@PGO" not in options.get("train", "").split()
                or "-fprofile-use=@PGO/default.profdata" not in options.get("use", "").split()):
            raise ValueError(f"{directory}: expected independent LLVM profile generation and use")
        sample["options"] = options
    sample.update(
        cpu=cpu,
        train_slp=int(slp.read_text()) if slp.exists() else 1,
        peak_peer_pct=max(peers.values(), default=0),
        peak_l3_peer_pct=peak("cache/index3/shared_cpu_list"),
        peak_smt_peer_pct=peak("topology/thread_siblings_list"),
        inputs=hashlib.sha256((directory / "inputs.sha256").read_bytes()).hexdigest(),
        binary=(directory / "binary.sha256").read_text().split()[0],
        profile=(directory / "profile.sha256").read_text().split()[0],
        events=events,
        wall_s=wall,
        off_cpu_s=wall - events["task-clock"] / 1e3,
        cycles_per_instruction=cycles / instructions,
        cycles_per_tick=cycles / sample["guest_cycles"],
        instructions_per_tick=instructions / sample["guest_cycles"],
        simulation_hz=sample["guest_cycles"] / wall,
    )
    return sample


if __name__ == "__main__":
    pgo, baseline, *sample = map(Path, sys.argv[1:])
    result = validate_training(pgo, baseline)
    if sample:
        run, = sample
        result = measure(run, result)
        (run / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
