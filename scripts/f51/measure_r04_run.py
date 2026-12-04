"""Run serial Zen 5 perf passes against the retained F51 and F49 binaries."""

import argparse
import csv
import json
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import gate
from noise import measurement_locks
from run_perf import command_for, environment, read_run_endpoint
from sampling import host_evidence, host_snapshot, l3_cpus, reference_endpoint


SIDES = ("single-clock", "complete", "gate", "gsim")
EVENTS = {
    "frontend": ("cycles:u", "instructions:u", "de_no_dispatch_per_slot.no_ops_from_frontend:u",
                 "cpu/de_no_dispatch_per_slot.no_ops_from_frontend,cmask=0x8/u",
                 "de_no_dispatch_per_slot.smt_contention:u"),
    "backend": ("cycles:u", "de_no_dispatch_per_slot.backend_stalls:u", "ex_no_retire.not_complete:u",
                "ex_no_retire.load_not_complete:u", "ls_bad_status2.stli_other:u"),
    "retire": ("cycles:u", "ex_ret_ops:u", "de_src_op_disp.all:u", "ex_ret_ucode_ops:u"),
    "fetch-stat": ("cycles:u", "ic_cache_fill_sys:u", "ic_cache_fill_l2:u",
                   "ex_ret_brn_misp:u", "bp_redirects.resync:u"),
    "data-stat": ("cycles:u", "ls_dmnd_fills_from_sys.all:u", "l2_cache_req_stat.ls_rd_blk_c:u",
                  "ls_dmnd_fills_from_sys.dram_io_all:u", "ls_dispatch.ld_dispatch:u"),
    "data-extra": ("cycles:u", "ls_any_fills_from_sys.all:u", "ls_dmnd_fills_from_sys.local_l2:u",
                   "ls_dmnd_fills_from_sys.local_ccx:u", "ls_stlf:u"),
}
PHASES = ("sample", "sample-quiet", "frontend-repeat", *EVENTS)
RECORDED_EVENTS = ("ibs_fetch/", "ibs_op/", "cycles/")


def binary_path(args, side):
    if side == "gsim":
        return args.gsim / "gsim-compile/emu"
    if side == "complete" and args.complete_binary is not None:
        return args.complete_binary
    if side == "single-clock":
        build = args.single_clock
    else:
        kind = "frontier/complete" if side == "complete" else "candidate/gate"
        build = args.round.parents[1] / kind
    return build / "emu/grhsim-compile/emu"


def save(path, value):
    temporary = path.with_suffix(".pending")
    temporary.write_text(json.dumps(value, indent=2) + "\n")
    temporary.replace(path)


def perf_command(phase, output):
    if phase.startswith("sample"):
        return ["perf", "record", "-R", "--no-buildid-cache", "-o", str(output / "perf.data"),
                "-e", "ibs_fetch/rand_en,swfilt,period=1048576/u",
                "-e", "ibs_op/cnt_ctl,swfilt,period=1048576/u",
                "-e", "cycles/freq=997/u"]
    events = EVENTS[phase.removesuffix("-repeat")]
    return ["perf", "stat", "--no-scale", "-x;", "-o", str(output / "perf.csv"),
            "-e", ",".join(events)]


def validate_perf(phase, output):
    if phase.startswith("sample"):
        proc = subprocess.run(["perf", "evlist", "-v", "-i", str(output / "perf.data")],
                              text=True, capture_output=True, check=True)
        (output / "evlist.txt").write_text(proc.stdout)
        evlist = proc.stdout.splitlines()
        if any(not any(line.startswith(prefix) and "|RAW|" in line for line in evlist)
               for prefix in RECORDED_EVENTS):
            raise ValueError(f"{output}: expected IBS and cycle events with raw sample payloads")
        return
    counts = stat_rows(output / "perf.csv")
    events = EVENTS[phase.removesuffix("-repeat")]
    failed = [name for name in events if counts.get(name, {}).get("running_percent") != 100]
    if failed:
        raise ValueError(f"{output}: counters absent or multiplexed: {', '.join(failed)}")


def run(args, side, phase):
    output = args.round / "codex" / side / phase
    output.mkdir(parents=True, exist_ok=True)
    original = binary_path(args, side).resolve(strict=True)
    sha256 = gate.digest(original)
    result = output / "run.json"
    if result.exists():
        last = json.loads(result.read_text())
        if last["sha256"] != sha256 or last["cpu"] != args.cpu:
            raise ValueError(f"Measurement identity changed for {output}")
        validate_perf(phase, output)
        return

    gate.quiet()
    if phase.startswith("sample"):
        # Keep the fresh inode available for offline perf symbolization.
        archive = output / "profile-emu"
    else:
        archive = None
    with gate.private_executable(original, args.round) as executable, \
            TemporaryDirectory(dir=output, prefix="tmp-") as scratch:
        if archive is not None:
            archive.unlink(missing_ok=True)
            executable.rename(archive)
            executable = archive
        design = "gsim" if side == "gsim" else "grh"
        prefix = ["timeout", "--signal=KILL", "300s", "taskset", "-c", str(args.cpu),
                  *perf_command(phase, output), "--", *gate.launch_prefix(), "--exec",
                  str(executable), "--", "stdbuf", "-oL", "-eL"]
        run_args = SimpleNamespace(cpu=args.cpu, rtl=args.rtl, gsim=original, grh=original)
        command = command_for(run_args, output, design, "base", prefix)
        command.extend([f"XS_WAVEFORM_DIR={output}", "XS_WAVEFORM_PATH="])
        env = environment()
        env["TMPDIR"] = scratch
        (output / "command.txt").write_text(shlex.join(command) + "\n")
        log = output / "make.log"
        cpus = l3_cpus(args.cpu)
        before = host_snapshot(cpus)
        print(f"{side}/{phase} started", flush=True)
        with log.open("w") as stream:
            subprocess.run(command, cwd=gate.ROOT, env=env, stdout=stream,
                           stderr=subprocess.STDOUT, check=True)
        after = host_snapshot(cpus)
        *endpoint, host_s = read_run_endpoint(log, ignore_perf_lines=True)
        expected = reference_endpoint("complete" if side == "gate" else side)
        if tuple(endpoint) != expected:
            raise ValueError(f"{log}: endpoint {endpoint} differs from {expected}")
        validate_perf(phase, output)
        save(result, {"binary": str(original), "sha256": sha256, "cpu": args.cpu,
                      "endpoint": endpoint, "host_s": host_s,
                      "host": host_evidence(cpus, before, after)})
        print(f"{side}/{phase} finished ({host_s:.3f}s)", flush=True)


def stat_rows(path):
    if not path.exists():
        return {}
    counts = {}
    with path.open(newline="") as stream:
        for row in csv.reader(stream, delimiter=";"):
            if len(row) < 5 or not row[0].isdigit():
                continue
            count, _, event, runtime, running, *_ = row
            counts[event] = {"count": int(count), "runtime_ns": int(runtime),
                             "running_percent": float(running.rstrip("%"))}
    return counts


def pipeline(phases):
    parts = {}

    def measurements(phase):
        return {name.removesuffix(":u"): row["count"] for name, row in phases[phase].items()
                if row["running_percent"] == 100}

    front = measurements("frontend")
    try:
        cycles = front["cycles"]
        slots = 8 * cycles
        empty = front["de_no_dispatch_per_slot.no_ops_from_frontend"]
        full = 8 * front["cpu/de_no_dispatch_per_slot.no_ops_from_frontend,cmask=0x8/u"]
        parts.update(frontend=empty / slots, frontend_latency=full / slots,
                     frontend_bandwidth=(empty - full) / slots,
                     smt=front["de_no_dispatch_per_slot.smt_contention"] / slots)
    except KeyError:
        pass
    back = measurements("backend")
    try:
        backend = back["de_no_dispatch_per_slot.backend_stalls"] / (8 * back["cycles"])
        memory = back["ex_no_retire.load_not_complete"] / back["ex_no_retire.not_complete"]
        parts.update(backend=backend, backend_memory=backend * memory,
                     backend_core=backend * (1 - memory))
    except KeyError:
        pass
    retire = measurements("retire")
    branch = measurements("fetch-stat")
    try:
        slots = 8 * retire["cycles"]
        ops = retire["ex_ret_ops"]
        micro = retire["ex_ret_ucode_ops"]
        spec = (retire["de_src_op_disp.all"] - ops) / slots
        parts.update(retiring=ops / slots, retiring_fastpath=(ops - micro) / slots,
                     retiring_microcode=micro / slots, speculation=spec)
        m = branch["ex_ret_brn_misp"]
        r = branch["bp_redirects.resync"]
        parts.update(speculation_mispredict=spec * m / (m + r), speculation_restart=spec * r / (m + r))
    except KeyError:
        pass
    top = ("frontend", "backend", "retiring", "speculation", "smt")
    if all(term in parts for term in top):
        parts["residual"] = 1 - sum(parts[term] for term in top)
    return parts


def summarize(output):
    report = {}
    for side in SIDES:
        evidence = output / side
        phases = {phase: stat_rows(evidence / phase / "perf.csv") for phase in (*EVENTS, "frontend-repeat")
                  if (evidence / phase / "run.json").exists()}
        runs = {}
        for phase in PHASES:
            path = evidence / phase / "run.json"
            if not path.exists():
                continue
            run_details = json.loads(path.read_text())
            host = run_details.get("host")
            if host is None:
                before, after = run_details["before"], run_details["after"]
                host = host_evidence(before["cpu_ticks"], before, after)
            runs[phase] = {"endpoint": run_details["endpoint"], "host_s": run_details["host_s"],
                           "sha256": run_details["sha256"], "cpu": run_details["cpu"],
                           "cpu_utilization_pct": host["cpu_utilization_pct"]}
        groups = {phase: phases.get(phase, {}) for phase in EVENTS}
        parts = pipeline(groups)
        reference_cycles = groups["frontend"].get("cycles:u", {}).get("count")
        report[side] = {"runs": runs, "stats": phases, "slot_shares": parts,
                        "cycle_equivalent_from_frontend_run": {
                            term: share * reference_cycles for term, share in parts.items()
                        } if reference_cycles is not None else {}}
    save(output / "topdown.json", report)
    save(output / "noise.json", {
        side: {phase: run["cpu_utilization_pct"] for phase, run in values["runs"].items()}
        for side, values in report.items()
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("round", "lock", "rtl", "single-clock", "gsim"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--complete-binary", type=Path, help="Use this complete-model executable for the complete side")
    parser.add_argument("--phase", choices=("all", "confirm", "summarize", *PHASES), default="all")
    parser.add_argument("--side", choices=("all", *SIDES), default="all")
    args = parser.parse_args()
    if args.phase == "summarize":
        summarize(args.round / "codex")
        return
    if args.phase == "confirm":
        phases = ("sample-quiet", "frontend-repeat")
        default_sides = ("complete", "gate")
    else:
        phases = ("sample", *EVENTS) if args.phase == "all" else (args.phase,)
        default_sides = SIDES
    sides = default_sides if args.side == "all" else (args.side,)
    locks = args.round.parents[1] / "locks"
    with (locks / "build.lock").open("rb") as build, (locks / "bigmem.lock").open("rb") as memory:
        gate.lock_fd(build.fileno())
        gate.lock_fd(memory.fileno())
        with measurement_locks(args.lock, args.round):
            for index, phase in enumerate(phases):
                order = sides if index % 2 == 0 else tuple(reversed(sides))
                for side in order:
                    run(args, side, phase)


if __name__ == "__main__":
    main()
