"""Collect F49 simulator measurements and evidence about neighboring CPUs."""

from contextlib import ExitStack, nullcontext
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

from f48 import gate as shared
from inputs_check import identity, verify
from load_metadata import observe_load, text_section


WORK = Path(os.environ.get("F49_WORK", shared.ROOT / "ptmp/firrtl-ingest/F49")).resolve()
IDENTITY = Path(os.environ.get("F49_IDENTITY", WORK / "identity.json")).absolute()
REFERENCES = {
    "complete": Path(os.environ.get("F49_REFERENCE", WORK / "reference/complete")) / "coremark-50k.json",
    "single-clock": Path(os.environ.get("F49_SINGLE_CLOCK_REFERENCE", WORK / "reference/single-clock"))
    / "coremark-50k.json",
    "gsim": Path(os.environ.get("F49_GSIM_REFERENCE", WORK / "gsim/coremark-50k.json")),
}


def reference_endpoint(model):
    endpoint = identity(REFERENCES[model])["endpoint"]
    return tuple(endpoint[key] for key in ("instructions", "design_cycle", "simulator_cycle", "pc"))


def side_model(side, models=None):
    if models is not None:
        return models[side]
    for model in REFERENCES:
        if side == model or side.startswith(model + "-"):
            return model
    raise ValueError(f"Unknown measurement side: {side}")


def hashes(paths, *, models=None):
    checksums = {}
    digests = {}
    gsim_paths = {}
    for side, path in paths.items():
        model = side_model(side, models)
        executable = path.resolve(strict=True)
        if not executable.is_file() or not os.access(executable, os.X_OK):
            raise ValueError(f"{side} emulator is missing or non-executable: {executable}")
        if model != "gsim" and (executable.parents[1] / "emu").resolve(strict=True) != executable:
            raise ValueError(f"{side} harness points to a different emulator: {executable}")
        if executable not in digests:
            digests[executable] = shared.digest(executable)
        checksums[side] = digests[executable]
        if model == "gsim":
            gsim_paths[side] = executable
    if gsim_paths:
        records = identity(IDENTITY)
        registered = identity(IDENTITY.parent / records["builds"]["gsim"]["record"])["emulator"]
        binary = IDENTITY.parent / registered["path"]
        archive_sha256 = records["artifacts"][binary.relative_to(IDENTITY.parent).as_posix()]["sha256"]
        for side, executable in gsim_paths.items():
            if (not binary.samefile(executable) or checksums[side] != registered["sha256"]
                    or checksums[side] != archive_sha256):
                raise ValueError(f"{executable}: differs from the registered GSIM SHA-256")
    return checksums


def run_order(sides, runs, batch_index=0):
    """Use F48's forward/reverse order, rotating the starting side between batches."""
    sides = tuple(sides)
    if not sides or runs < 1:
        raise ValueError("Sampling requires at least one side and one run per side")
    offset = batch_index % len(sides)
    return shared.run_order(sides[offset:] + sides[:offset], runs)


def l3_cpus(cpu, cpu_root=Path("/sys/devices/system/cpu")):
    for cache in (cpu_root / f"cpu{cpu}" / "cache").glob("index*"):
        if (cache / "level").read_text().strip() == "3":
            cpus = []
            for item in (cache / "shared_cpu_list").read_text().strip().split(","):
                first, separator, last = item.partition("-")
                cpus.extend(range(int(first), int(last if separator else first) + 1))
            return sorted(set(cpus))
    raise ValueError(f"CPU {cpu} has no L3 shared_cpu_list in {cpu_root}")


def host_snapshot(cpus):
    # /proc/stat guest and guest_nice are already counted in user and nice.
    try:
        labels = {f"cpu{cpu}" for cpu in cpus}
        ticks = {}
        with Path("/proc/stat").open() as stream:
            for line in stream:
                label, _, fields = line.partition(" ")
                if label in labels:
                    values = [int(field) for field in fields.split()[:8]]
                    ticks[label[3:]] = {"total": sum(values), "idle": sum(values[3:5])}
        stat_error = None
    except (OSError, ValueError) as error:
        ticks, stat_error = {}, str(error)
    try:
        who = subprocess.run(["who"], capture_output=True, text=True, check=True)
        users = len({line.split()[0] for line in who.stdout.splitlines() if line.strip()})
        who_error = None
    except (OSError, subprocess.CalledProcessError) as error:
        users, who_error = None, str(error)
    return {"monotonic_ns": time.monotonic_ns(), "cpu_ticks": ticks, "who_users": users,
            "proc_stat_error": stat_error, "who_error": who_error}


def host_evidence(cpus, before, after):
    utilization = {}
    for cpu in map(str, cpus):
        utilization[cpu] = None
        if cpu in before["cpu_ticks"] and cpu in after["cpu_ticks"]:
            old, new = before["cpu_ticks"][cpu], after["cpu_ticks"][cpu]
            total, idle = new["total"] - old["total"], new["idle"] - old["idle"]
            if total > 0 and 0 <= idle <= total:
                utilization[cpu] = 100 * (total - idle) / total
    return {"l3_shared_cpus": cpus, "before": before, "after": after, "cpu_utilization_pct": utilization}


def position_schedule(order, repeats):
    """Keep distinct copies alive and interleave repeat launches across sides."""
    if not order or len(order) != len(repeats) or any(count < 1 for count in repeats):
        raise ValueError("Each load position needs a positive repeat count")
    positions = list(enumerate(order))
    return [(position, side) for repeat in range(max(repeats))
            for position, side in (positions if repeat % 2 == 0 else reversed(positions))
            if repeat < repeats[position]]


def measure(args, output, paths, order, checksums, batches, *, models=None, events=None, copy="fresh",
            area="perf", all_host_cpus=False, position_repeats=None, load_policy=None, warmup=False):
    """Measure a serial batch through the F48 launcher and F47 run targets."""
    if copy not in ("fresh", "same"):
        raise ValueError(f"Unknown executable copy policy: {copy}")
    if position_repeats is not None and copy != "fresh":
        raise ValueError("Load positions require distinct executable copies")
    if warmup and position_repeats is None:
        raise ValueError("Warmup needs retained executable copies")
    rtl = args.rtl / "rtl/SimTop.sv"
    if not rtl.is_file():
        raise ValueError(f"Missing prebuilt XiangShan RTL: {rtl}")
    resolved = {side: path.resolve(strict=True) for side, path in paths.items()}
    if copy == "same" and len(set(resolved.values())) != 1:
        raise ValueError("COPY=same requires both sides to use one binary")
    designs = {side: side_model(side, models) for side in paths}
    endpoints = {side: reference_endpoint(design) for side, design in designs.items()}

    def verify_binaries():
        if any(path.resolve(strict=True) != resolved[side] for side, path in paths.items()):
            raise ValueError("Simulator paths changed during measurement")
        if hashes(resolved, models=models) != checksums:
            raise ValueError("Simulator binaries differ from the registered measurement inputs")

    root = shared.inside(output / area, WORK)
    root.mkdir(exist_ok=True)
    order = list(order)
    placed = position_repeats is not None
    schedule = position_schedule(order, position_repeats) if placed else list(enumerate(order))
    batch = {"order": [side for _, side in schedule], "runs": [], "complete": False,
             "launch": shared.launch_metadata(), "copy": copy, "fresh_copies_used": copy == "fresh"}
    if placed:
        batch.update(copy="positions", fresh_copies_used=all(count == 1 for count in position_repeats),
                     position_order=order, position_repeats=list(position_repeats),
                     load_policy=load_policy, warmups=[])
    launches = [(position, side, False) for position, side in schedule]
    if warmup:
        first = {}
        for position, side in schedule:
            first.setdefault(side, position)
        launches = [(position, side, True) for side, position in first.items()] + launches
    batches.append(batch)
    if not args.lock.is_file():
        raise ValueError(f"Missing F49 CPU lock: {args.lock}")
    with args.lock.open("rb") as lock:
        shared.lock_fd(lock.fileno())
        shared.quiet()
        verify(IDENTITY)
        batch["inputs_checked"] = str(IDENTITY)
        verify_binaries()
        previous_batches = [int(path.name.removeprefix("batch-")) for path in root.glob("batch-*")
                            if path.name.removeprefix("batch-").isdigit()]
        raw_batch = root / f"batch-{max(previous_batches, default=0) + 1}"
        raw_batch.mkdir()
        batch["raw"] = str(raw_batch.relative_to(output))
        try:
            cpus = l3_cpus(args.cpu)
        except (OSError, ValueError) as error:
            cpus = []
            batch["l3_lookup_error"] = str(error)
        observed_cpus = cpus
        if all_host_cpus:
            with Path("/proc/stat").open() as stream:
                observed_cpus = [int(label[3:]) for line in stream
                                 if (label := line.partition(" ")[0]).startswith("cpu")
                                 and label[3:].isdigit()]
        common_copy = (shared.private_executable(next(iter(resolved.values())), WORK)
                       if copy == "same" else nullcontext())
        sections = {path: text_section(path) for path in set(resolved.values())} if placed else {}
        with common_copy as common, ExitStack() as retained:
            copies = {}
            for ordinal, (position, side, preheat) in enumerate(launches, 1):
                shared.quiet()
                design = "gsim" if designs[side] == "gsim" else "grh"
                run_args = SimpleNamespace(root=shared.ROOT, output=raw_batch, cpu=args.cpu, rtl=args.rtl,
                                           gsim=resolved[side], grh=resolved[side])
                raw = raw_batch / "base" / f"{ordinal}-{side}"
                loading = None
                try:
                    fresh = copy == "fresh"
                    if placed:
                        fresh = position not in copies
                        if fresh:
                            copies[position] = retained.enter_context(shared.private_executable(resolved[side], WORK))
                        run_copy = nullcontext(copies[position])
                    else:
                        run_copy = (shared.private_executable(resolved[side], WORK)
                                    if common is None else nullcontext(common))
                    with run_copy as executable:
                        copy_stat = executable.stat()
                        observer = (observe_load(raw, executable, sections[resolved[side]], args.cpu, cpus)
                                    if placed else nullcontext())
                        before = host_snapshot(observed_cpus)
                        try:
                            with observer as loading:
                                row = shared.run_executable(run_args, ordinal, design, "base", side, events,
                                                            executable, {}, fresh,
                                                            expected_endpoint=endpoints[side])
                        finally:
                            after = host_snapshot(observed_cpus)
                            noise = host_evidence(observed_cpus, before, after)
                            noise["l3_shared_cpus"] = cpus
                            if raw.is_dir():
                                shared.save(raw / "host.json", noise)
                except (OSError, ValueError, subprocess.CalledProcessError) as error:
                    if loading is not None:
                        batch["failed_load"] = {"side": side, "position": position, "warmup": preheat, **loading}
                    shared.log_excerpt(raw / "make.log", sys.stdout)
                    raise ValueError(f"{error}\nRaw log: {raw / 'make.log'}") from error
                row["host"] = noise
                row["executable_copy"] = {"device": copy_stat.st_dev, "inode": copy_stat.st_ino}
                if loading is not None:
                    row["load"] = {"position": position, **loading}
                shared.save(raw / "result.json", row)
                readings = batch["warmups"] if preheat else batch["runs"]
                readings.append({"side": side, "raw": str(raw.relative_to(output)), **row})
        verify_binaries()
    batch["complete"] = True
