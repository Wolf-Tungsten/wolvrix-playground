"""Interleave the F64 models with the frozen F63 executables on the same core."""

import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import time

from measure import ENDPOINT, check_noise, host_counters, validate_training, workload
from x3d import sample, save, sha256, stage_binary, topology


CPU = 2
PIN = ["taskset", "-c", str(CPU)]
EVENTS = "cycles:u,instructions:u,branches:u,branch-misses:u,task-clock,duration_time"
ORDER = [
    ("old_sv", "sv", "gsim", "fir", "old_fir"),
    ("old_fir", "fir", "gsim", "sv", "old_sv"),
    ("sv", "old_sv", "gsim", "old_fir", "fir"),
]


def check_placement(exe, checks):
    if len(checks) != 3:
        raise ValueError(f"{exe}: missing placement samples")
    bases = set()
    for check in checks:
        addr, perm, offset, _, ino, path = check["code"].split()
        start = addr.split("-")[0]
        nodes = [v for v in check["numa"].split() if v.startswith("N")]
        if (check["cpu"] != CPU or check["threads"] != 1 or check["affinity"] != [CPU]
                or check["pid"] != checks[0]["pid"] or int(ino) != exe.stat().st_ino
                or path != str(exe) or perm != "r-xp" or not check["numa"].startswith(start + " bind:0 ")
                or len(nodes) != 1 or not nodes[0].startswith("N0=")):
            raise ValueError(f"{exe}: unexpected placement {check}")
        bases.add(hex(int(start, 16) - int(offset, 16)))
    base, = bases
    return base


def run(directory, source, phase, args, reference):
    stage = source / phase
    raw, digest = stage_binary(stage, source.name)
    directory.mkdir()
    exe = directory / "emu"
    subprocess.run(PIN + ["cp", "--reflink=never", "--sparse=never", raw, exe], check=True)
    (directory / "difftest-mma-worker").symlink_to(raw.with_name("difftest-mma-worker"))
    manifest = directory / "binary.sha256"
    manifest.write_text(f"{digest}  {exe}\n")
    subprocess.run(PIN + ["sha256sum", "--quiet", "-c", manifest], check=True)
    (directory / "cpu").write_text(f"{CPU}\n")
    shutil.copy(source.parent / "inputs.sha256", directory)
    shutil.copy(stage / "options", directory)
    if phase == "use":
        shutil.copy(source / "pgo/profile.sha256", directory)
    cmd = PIN + ["perf", "stat", "-x,", "-o", "stat.csv", "-e", EVENTS, exe, *args,
                 "--dramsim3-outdir", directory]
    save(directory / "cmd.json", list(map(str, cmd)))
    print(time.strftime("%T"), "start", directory.name)
    (directory / "before").write_bytes(Path("/proc/stat").read_bytes())
    checks = []
    log = directory / "emu.log"
    with log.open("w") as dest:
        start = time.monotonic()
        with subprocess.Popen(cmd, stdout=dest, stderr=subprocess.STDOUT, cwd=directory) as proc:
            for at in (1, 5, 10):
                time.sleep(max(0, start + at - time.monotonic()))
                if proc.poll() is not None:
                    break
                checks.append(sample(proc.pid, exe))
            status = proc.wait()
        elapsed = time.monotonic() - start
    (directory / "after").write_bytes(Path("/proc/stat").read_bytes())
    save(directory / "placement.json", checks)
    if status or "[error]" in log.read_text(errors="replace").lower():
        raise ValueError(f"{directory}: inspect emu.log, exit {status}")
    result = workload(directory, "emu.log")
    if any(result[k] != reference[k] for k in reference if k != "host_ms"):
        raise ValueError(f"{directory}: unexpected endpoint {result}")
    result.update(phase=phase, elapsed_s=elapsed, image_base=check_placement(exe, checks))
    host_counters(directory, result)
    if abs(result["wall_s"] - elapsed) > 0.25:
        raise ValueError(f"{directory}: timing disagrees with perf")
    print(time.strftime("%T"), directory.name, round(result["simulation_hz"] / 1000, 4), "kHz")
    try:
        check_noise(directory, result)
    except ValueError as error:
        print(error)
        save(directory / "noisy.json", result)
        return None
    save(directory / "result.json", result)
    return result


def benchmark(folder, sources, phase, args, rounds):
    folder.mkdir(exist_ok=True)
    references = {}
    for name, source in sources.items():
        reference = sources["gsim" if name == "gsim" else "old_fir"] / "pgo"
        files = [source / phase / "binary.sha256"]
        options = (source / phase / "options").read_text().split()
        if phase == "use":
            files.append(source / "pgo/profile.sha256")
            if (f"-fprofile-use={source}/pgo/default.profdata" not in options
                    or (source / "train/slp").read_text().strip() != "0"):
                raise ValueError(f"{source}: expected independent LLVM PGO with training SLP off")
            ref = validate_training(source / "pgo", reference)
        elif phase == "fast" and not any("-fprofile" in opt for opt in options):
            ref = workload(reference, "train.log")
        else:
            raise ValueError(f"unexpected phase or flags: {phase} {options}")
        subprocess.run(["sha256sum", "--quiet", "--strict", "-c", *files], check=True)
        if tuple(ref[k] for k in ("instrCnt", "cycleCnt", "guest_cycles", "coremark_ms")) != ENDPOINT[source.name]:
            raise ValueError(f"{source}: wrong CoreMark reference")
        references[name] = ref

    samples = {name: [] for name in sources}
    for index in range(rounds):
        for name in ORDER[index % len(ORDER)]:
            source = sources[name]
            for attempt in range(5):
                directory = folder / f"{index + 1}-{name}-{attempt}"
                saved = directory / "result.json"
                if (directory / "noisy.json").exists():
                    continue
                if saved.exists():
                    result = json.loads(saved.read_text())
                    if (result["binary"] != stage_binary(source / phase, source.name)[1]
                            or result["inputs"] != sha256(source.parent / "inputs.sha256")):
                        raise ValueError(f"{directory}: executable or input changed")
                    check_noise(directory, result)
                else:
                    result = run(directory, source, phase, args, references[name])
                if result is not None:
                    samples[name].append(result)
                    break
            else:
                raise RuntimeError(f"{name}: persistent noise")
    summary = {}
    for name, rows in samples.items():
        if len({row["image_base"] for row in rows}) != 1:
            raise ValueError(f"{name}: image base changed")
        group = {k: [row[k] for row in rows] for k in (
            "simulation_hz", "wall_s", "peak_smt_peer_pct", "peak_l3_peer_pct", "off_cpu_s",
            "cycles_per_tick", "instructions_per_tick", "binary", "image_base")}
        group["khz"] = median(group["simulation_hz"]) / 1000
        summary[name] = group
        print(phase, name, round(group["khz"], 4), "kHz")
    for name in ("sv", "fir"):
        summary[name]["vs_gsim"] = summary[name]["khz"] / summary["gsim"]["khz"]
        summary[name]["vs_old"] = summary[name]["khz"] / summary["old_" + name]["khz"]
    save(folder / f"summary-{rounds}.json", summary)


if __name__ == "__main__":
    root, old_sv, cost = map(Path, sys.argv[1:4])
    count = int(sys.argv[4])
    out = root / "solo"
    out.mkdir(exist_ok=True)
    save(out / "cpu.json", topology())
    ready = cost / "XiangShan-grhsim/ready-to-run"
    emu_args = ["-i", ready / "coremark-2-iteration.bin", "--diff", ready / "riscv64-nemu-interpreter-so",
                "--dramsim3-ini", Path(os.environ["DRAMSIM3_HOME"]) / "configs/XiangShan.ini", "-b", "0", "-e", "0"]
    models = {"sv": root / "sv/grhsim", "fir": root / "fir/grhsim", "old_sv": old_sv / "grhsim",
              "old_fir": cost / "release/grhsim", "gsim": cost / "gsim"}
    for model in models.values():
        subprocess.run(["sha256sum", "--quiet", "--strict", "-c", model.parent / "inputs.sha256",
                        model.parent / "tools.sha256"], check=True)
    for mode in sys.argv[5:]:
        benchmark(out / mode, models, mode, emu_args, count)
