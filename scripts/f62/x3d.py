"""Run synchronized F62 batches on the 96 MiB CCD of the local 7950X3D."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import time

from measure import ENDPOINT, measure, shared_cpus, workload
from x3d_reference import DEV_PAIRS, INTERLEAVED, SCREEN, check_reference, reference_report


CPUS = range(8)
MONITOR = 10
PAIRS = ["gsim", "grhsim", "grhsim", "gsim", "gsim", "grhsim"]
VERILATOR_BATCHES = ["verilator"] * 3


def save(path, obj):
    if path.exists():
        if json.loads(path.read_text()) != obj:
            raise ValueError(f"{path}: saved report differs from raw measurements")
        return
    path.write_text(json.dumps(obj, indent=2) + "\n")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def topology():
    rows = []
    for cpu in CPUS:
        cache = Path(f"/sys/devices/system/cpu/cpu{cpu}/cache/index3")
        size = (cache / "size").read_text().strip()
        shared = shared_cpus(cpu, "cache/index3/shared_cpu_list")
        siblings = shared_cpus(cpu, "topology/thread_siblings_list")
        if (size != "98304K" or shared != set(CPUS) | set(range(16, 24)) or siblings != {cpu, cpu + 16}):
            raise ValueError(f"cpu{cpu}: expected 7950X3D CCD0 with SMT online")
        rows.append(dict(cpu=cpu, l3=size, shared=sorted(shared), siblings=sorted(siblings)))
    return rows


def find_emu(pid, exe):
    """Only inspect descendants of our own make process."""
    proc = Path("/proc") / str(pid)
    try:
        if os.readlink(proc / "exe") == str(exe):
            return proc
        for child in (proc / "task" / str(pid) / "children").read_text().split():
            found = find_emu(child, exe)
            if found:
                return found
    except (FileNotFoundError, ProcessLookupError):
        pass


def sample(pid, exe):
    proc = find_emu(pid, exe)
    if not proc:
        raise ValueError(f"{exe}: no live simulator under {pid}")
    stat = (proc / "stat").read_text().split()
    code, = [line for line in (proc / "maps").read_text().splitlines()
             if line.endswith(str(exe)) and "r-xp" in line]
    start = code.split("-")[0]
    numa, = [line for line in (proc / "numa_maps").read_text().splitlines() if line.startswith(start + " ")]
    return dict(pid=int(proc.name), cpu=int(stat[38]), threads=int(stat[19]), time_ns=time.time_ns(),
                affinity=sorted(os.sched_getaffinity(int(proc.name))), code=code, numa=numa)


def worker_dir(folder, side, cpu):
    return folder / f"cpu{cpu}" / "measure" / f"full-{side}"


def stage_binary(stage, side):
    # F62 and the early F63 runs used the GSIM adapter for both engines.
    # Follow the recorded layout even if another build exists alongside it.
    digest, recorded = (stage / "binary.sha256").read_text().split()
    allowed = [stage / f"{side}-compile/emu"]
    if side == "grhsim":
        allowed.append(stage / "gsim-compile/emu")
    if recorded not in map(str, allowed):
        raise ValueError(f"{stage}: unexpected {side} executable {recorded}")
    return Path(recorded), digest


def check_command(path, exe, training=None):
    # Check the effective invocation as well as the hashes copied by make.
    manifest = [line.split(maxsplit=1)[1] for line in (path / "inputs.sha256").read_text().splitlines()]

    def entry(name):
        matches = [p for p in manifest if Path(p).name == name]
        if len(matches) != 1:
            raise ValueError(f"{path}: expected one frozen {name}")
        return matches[0]

    image = entry("coremark-2-iteration.bin")
    ref = entry("riscv64-nemu-interpreter-so")
    ini = entry("XiangShan.ini")
    out = training or path
    expected = f"{exe} -i {image} --diff {ref} --dramsim3-ini {ini} -b 0 -e 0 --dramsim3-outdir {out}"
    timing = out / ("train.time" if training else "time.txt")
    lines = [line.strip() for line in timing.read_text().splitlines()]
    commands = [line for line in lines if line.startswith("Command being timed:")]
    prefix = r"taskset -c [0-9]+ " if training else ""
    if (len(commands) != 1 or not re.fullmatch(f'Command being timed: "{prefix}{re.escape(expected)}"', commands[0])
            or "Exit status: 0" not in lines):
        raise ValueError(f"{timing}: unexpected CoreMark command or exit status")


def check_independent_training(root, plan):
    # Equal counters can produce identical profiles. Require separate training
    # records, instrumented executables and raw profiles in the two rounds.
    seen = set()
    for role in ("candidate", "control"):
        source = Path(plan[role]).resolve()
        profile = source / "pgo"
        exe, digest = stage_binary(source / "train", "grhsim")
        for path in (exe, profile / "train.time", profile / "train.log",
                     profile / "train.profraw", profile / "default.profdata"):
            info = path.stat()
            key = info.st_dev, info.st_ino
            if not info.st_size or path.resolve() != path or key in seen:
                raise ValueError(f"{path}: missing or shared training evidence")
            seen.add(key)
        if sha256(exe) != digest:
            raise ValueError(f"{source}: wrong training executable")
        first = plan["order"].index(role) + 1
        path = worker_dir(root / f"{first:02}-{role}", "grhsim", 0)
        check_command(path, exe, profile)


def copy_image(image, side, source):
    original, digest = stage_binary(source / "use", side)
    exe = image / original.relative_to(source)
    exe.parent.mkdir(parents=True)
    for path in ("train", "use/options", "use/slp"):
        (image / path).symlink_to(source / path)
    exe.with_name("difftest-mma-worker").symlink_to(original.with_name("difftest-mma-worker"))
    subprocess.run(["cp", "--reflink=never", "--sparse=never", original, exe], check=True)
    if sha256(exe) != digest:
        raise ValueError(f"{source}: PGO binary changed")
    (image / "use/binary.sha256").write_text(f"{digest}  {exe}\n")
    return exe


def launch(folder, side, source, make):
    # One fresh file for this batch, shared by all eight processes. The existing
    # run recipe hashes the image on each worker's own CPU before the barrier.
    os.sched_setaffinity(0, {2})
    image = folder / "image"
    exe = copy_image(image, side, source)
    os.sched_setaffinity(0, {MONITOR})
    barrier = folder / "barrier"
    workers = {}
    try:
        with barrier.open("x") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for cpu in CPUS:
                cmd = ["taskset", "-c", str(cpu), *make, f"CPU={cpu}", f"SIDE={side}", "LABEL=full",
                       f"RUN={folder}/cpu{cpu}", f"OUT={image}", f"RUN_EXE={exe}", f"X3D_BARRIER={barrier}",
                       f"PROFILE={source}/pgo", f"REFERENCE={source}/pgo",
                       f"PYTHON=taskset -c {MONITOR} {sys.executable}"]
                with (folder / f"cpu{cpu}.log").open("w") as log:
                    workers[cpu] = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 120
            while not all((worker_dir(folder, side, cpu) / "ready").exists() for cpu in CPUS):
                if any(p.poll() is not None for p in workers.values()) or time.monotonic() > deadline:
                    raise RuntimeError(f"{folder}: failed to reach the barrier, see cpu*.log")
                time.sleep(0.01)
            barrier.with_suffix(".go").touch()
        start = time.monotonic()
        snapshots = []
        for delay in (1, 5, 10):
            time.sleep(max(0, start + delay - time.monotonic()))
            snapshots.append([sample(p.pid, exe) for p in workers.values()])
        save(folder / "placement.json", snapshots)
    finally:
        for process in workers.values():
            process.wait()
    if any(p.returncode for p in workers.values()):
        raise RuntimeError(f"{folder}: worker failed, see cpu*.log")


def check_placement(snapshots, exe, spans):
    if len(snapshots) != 3 or any(len(s) != len(CPUS) for s in snapshots):
        raise ValueError("missing placement samples")
    inode = exe.stat().st_ino
    addresses = set()
    for cpu in CPUS:
        before, after = spans[cpu]
        for snap in snapshots:
            m = snap[cpu]
            addr, perm, offset, _, ino, path = m["code"].split()
            start = addr.split("-")[0]
            nodes = [item for item in m["numa"].split() if item.startswith("N")]
            if (m["cpu"] != cpu or m["affinity"] != [cpu] or m["threads"] != 1
                    or m["pid"] != snapshots[0][cpu]["pid"] or not before < m["time_ns"] < after
                    or perm != "r-xp" or int(ino) != inode or path != str(exe)
                    or not m["numa"].startswith(start + " bind:0 ") or len(nodes) != 1
                    or not nodes[0].startswith("N0=") or int(nodes[0][3:]) <= 0):
                raise ValueError(f"{exe}: bad placement on cpu{cpu}")
            addresses.add((addr, hex(int(start, 16) - int(offset, 16))))
            before = m["time_ns"]
    if len({m["pid"] for m in snapshots[0]}) != len(CPUS):
        raise ValueError("duplicate simulator")
    (code, base), = addresses
    return dict(code=code, base=base, inode=inode)


def summarize(side, runs, spans):
    if [r["cpu"] for r in runs] != list(CPUS) or len(spans) != len(CPUS):
        raise ValueError("expected one run per physical core")
    ref = runs[0]
    for run, (begin, end) in zip(runs, spans):
        if (any(run[k] != ref[k] for k in ("inputs", "binary", "profile", "options"))
                or run["train_slp"] != 0 or run["events"].keys() != ref["events"].keys()
                or tuple(run[k] for k in ("instrCnt", "cycleCnt", "guest_cycles", "coremark_ms")) != ENDPOINT[side]):
            raise ValueError(f"cpu{run['cpu']}: incompatible {side} sample")
        # The other seven physical cores deliberately share this L3.
        if (run["peak_smt_peer_pct"] > 5 or abs(run["off_cpu_s"]) > run["wall_s"] * 0.01
                or abs((end - begin) / 1e9 - run["wall_s"]) > 0.2):
            raise ValueError(f"cpu{run['cpu']}: noisy {side} sample")
    begins, ends = zip(*spans)
    duration = (max(ends) - min(begins)) / 1e9
    skew_ms = (max(begins) - min(begins)) / 1e6
    overlap = (min(ends) - max(begins)) / 1e9
    if skew_ms > 100 or overlap <= 0:
        raise ValueError("workers did not start together")
    return dict(side=side, inputs=ref["inputs"], binary=ref["binary"], profile=ref["profile"],
                options=ref["options"], before=min(begins), after=max(ends), skew_ms=skew_ms,
                overlap_pct=100 * overlap / duration, wall_s=duration,
                total_khz=sum(r["guest_cycles"] for r in runs) / duration / 1000,
                worker_khz=median(r["simulation_hz"] for r in runs) / 1000,
                max_smt_pct=max(r["peak_smt_peer_pct"] for r in runs),
                max_off_pct=max(abs(r["off_cpu_s"]) / r["wall_s"] for r in runs) * 100,
                events={k: median(r["events"][k] for r in runs) for k in ref["events"]})


def check_barrier(folder, side, spans):
    # touch can give the last ready and the release the same filesystem tick.
    ready = max((worker_dir(folder, side, cpu) / "ready").stat().st_mtime_ns for cpu in CPUS)
    go = (folder / "barrier.go").stat().st_mtime_ns
    if not ready <= go < min(begin for begin, _ in spans):
        raise ValueError(f"{folder}: workers did not respect the start barrier")


def read_batch(folder, side, source):
    exe, digest = stage_binary(folder / "image/use", side)
    profile = source / "pgo"
    # Historical plans and worker manifests retain their original absolute
    # paths. Only the training evidence may have moved to the archive.
    recorded_profile = profile
    rounds = source.parent.parent
    if rounds.name == "rounds" and not profile.exists():
        profile = rounds.parent / "deps" / profile.relative_to(rounds.parent)
    training = workload(profile, "train.log")
    runs, spans = [], []
    for cpu in CPUS:
        path = worker_dir(folder, side, cpu)
        check_command(path, exe)
        if (path / "profile.sha256").read_text().split()[1:] != [str(recorded_profile / "default.profdata")]:
            raise ValueError(f"{path}: wrong training path")
        run = measure(path, training)
        if run != json.loads((path / "result.json").read_text()):
            raise ValueError(f"{path}: raw run changed")
        runs.append(run)
        spans.append([(path / name).stat().st_mtime_ns for name in ("before", "after")])
    check_barrier(folder, side, spans)
    result = summarize(side, runs, spans)
    if not {"cycles:u", "instructions:u", "branches:u", "branch-misses:u", "ic_cache_fill_sys:u"} <= result["events"].keys():
        raise ValueError(f"{folder}: missing F62 perf counters")
    if (result["binary"] != digest or digest != sha256(exe)
            or result["profile"] != sha256(profile / "default.profdata")):
        raise ValueError(f"{folder}: binary/profile mismatch")
    result.update(check_placement(json.loads((folder / "placement.json").read_text()), exe, spans))
    return result, runs


def save_workers(path, workers):
    # Keep the original breakdown TSV: role, CPU, trials, median kHz, seconds,
    # effective GHz and the range of host instruction counts.
    rows = []
    for (role, cpu), runs in sorted(workers.items()):
        instructions = [r["events"]["instructions:u"] for r in runs]
        row = (role, cpu, len(runs), median(r["simulation_hz"] / 1000 for r in runs),
               median(r["wall_s"] for r in runs),
               median(r["events"]["cycles:u"] / r["events"]["task-clock"] / 1e6 for r in runs),
               max(instructions) - min(instructions))
        rows.append("\t".join(map(str, row)) + "\n")
    data = "".join(rows).encode()
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"{path}: saved worker table differs from raw measurements")
    else:
        with path.open("xb") as stream:
            stream.write(data)


def compare(batches, root=None, plan=None):
    sides = [b.get("role", b["side"]) for b in batches]
    # DEV_PAIRS without GSIM is retained for replaying earlier development logs.
    if sides not in (PAIRS, DEV_PAIRS, INTERLEAVED, SCREEN, VERILATOR_BATCHES, ["gsim"], ["grhsim"]):
        raise ValueError("unexpected X3D batch order")
    for b, role in zip(batches, sides):
        if ("role" in b) != (role in DEV_PAIRS) or b["side"] != ("grhsim" if role in DEV_PAIRS else role):
            raise ValueError("invalid engine for batch role")
    if (len({b["inode"] for b in batches}) != len(batches)
            or any(a["after"] >= b["before"] for a, b in zip(batches, batches[1:]))):
        raise ValueError("reused or overlapping batches")
    result = {"cpus": list(CPUS), "batches": batches}
    first = {}
    for side in dict.fromkeys(sides):
        group = [b for b, key in zip(batches, sides) if key == side]
        first[side] = group[0]
        for b in group:
            if (any(b[k] != group[0][k] for k in ("binary", "profile", "code"))
                    or any(b[k] != batches[0][k] for k in ("base", "inputs", "options"))
                    or b["events"].keys() != batches[0]["events"].keys()):
                raise ValueError("incompatible batches")
        result[side] = {k: median(b[k] for b in group) for k in ("wall_s", "worker_khz", "total_khz")}
        result[side]["events"] = {k: median(b["events"][k] for b in group) for k in group[0]["events"]}
    if len({b["binary"] for b in first.values()}) != len(first):
        raise ValueError("expected independent binaries")
    if "gsim" in first and any(b["profile"] == first["gsim"]["profile"]
                               for role, b in first.items() if role != "gsim"):
        raise ValueError("expected independent GSIM and GRHSIM profiles")
    if sides in (DEV_PAIRS, INTERLEAVED):
        if first["candidate"]["profile"] == first["control"]["profile"]:
            if root is None or plan is None:
                raise ValueError("expected independent training records")
            check_independent_training(root, plan)
        candidate, control = result["candidate"], result["control"]
        result["delta_wall_pct"] = (candidate["wall_s"] / control["wall_s"] - 1) * 100
    if sides in (INTERLEAVED, SCREEN):
        result["reference"] = reference_report(batches)
    if sides == PAIRS:
        gs, grh = result["gsim"], result["grhsim"]
        walls = {s: [b["wall_s"] for b in batches if b["side"] == s] for s in first}
        result.update(wall_speedup=gs["wall_s"] / grh["wall_s"], rate_speedup=grh["total_khz"] / gs["total_khz"],
                      paired_speedups=[g / h for g, h in zip(walls["gsim"], walls["grhsim"])],
                      above_3x=gs["wall_s"] > 3 * grh["wall_s"], target_wall_s=gs["wall_s"] / 3)
    return result


if __name__ == "__main__":
    action, directory, *args = sys.argv[1:]
    root = Path(directory).resolve()
    if action == "x3d-report":
        plan = json.loads((root / "plan.json").read_text())
        if plan["topology"] != topology() or plan["monitor"] != MONITOR:
            raise ValueError("X3D CPU topology or monitor differs from the recorded plan")
    else:
        plan = {"topology": topology(), "monitor": MONITOR}
        if action == "x3d-verilator":
            engine, source, *make = args
            if engine != "verilator":
                raise ValueError("x3d-verilator requires SIDE=verilator")
            plan.update(order=VERILATOR_BATCHES, verilator=str(Path(source).resolve()))
        else:
            engine, grh, gs, *make = args
            plan.update(order=PAIRS if action == "x3d-pairs" else [engine],
                        grhsim=str(Path(grh).resolve()), gsim=str(Path(gs).resolve()))
        if action == "x3d-screen":
            plan["order"] = SCREEN
        if action == "x3d-dev":
            control = Path(make.pop(0)).resolve()
            if control == Path(grh).resolve() or not (control / "use/binary.sha256").is_file():
                raise ValueError("choose a different built GRHSIM round as X3D_CONTROL")
            plan.update(order=INTERLEAVED, candidate=plan.pop("grhsim"), control=str(control))
        if "gsim" in plan["order"]:
            reference = Path(plan["gsim"])
            exe, digest = stage_binary(reference / "use", "gsim")
            if sha256(exe) != digest:
                raise ValueError(f"{reference}: PGO binary changed")
            check_reference(digest, sha256(reference / "pgo/default.profdata"))
        root.mkdir(parents=True)
        save(root / "plan.json", plan)
    results = []
    workers = {}
    for index, role in enumerate(plan["order"], 1):
        side = "grhsim" if role in DEV_PAIRS else role
        folder = root / f"{index:02}-{role}"
        source = Path(plan[role])
        print(f"{folder.name} CPUs 0-7")
        if action != "x3d-report":
            launch(folder, side, source, make)
        batch, runs = read_batch(folder, side, source)
        if side == "gsim":
            check_reference(batch["binary"], batch["profile"])
        for run in runs:
            workers.setdefault((role, run["cpu"]), []).append(run)
        if role != side:
            batch["role"] = role
        results.append(batch)
        save(folder / "batch.json", batch)
        print(f"{batch['wall_s']:.5f} s, {batch['worker_khz']:.5f} kHz/worker, {batch['total_khz']:.5f} kHz total")
    summary = compare(results, root, plan)
    save(root / "comparison.json", summary)
    save_workers(root / "workers.tsv", workers)
    print(json.dumps({k: v for k, v in summary.items() if k != "batches"}))
