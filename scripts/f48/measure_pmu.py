"""Measure Zen 4 pipeline and memory events on the two archived F48 emulators."""

import argparse
import csv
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

import gate
from noise import measurement_locks
from run_perf import EXPECTED, command_for, environment, read_run_endpoint


PIPELINE = {
    "frontend": ("frontend_bound_latency", "frontend_bound_bandwidth"),
    "speculation": ("bad_speculation_mispredicts", "bad_speculation_pipeline_restarts"),
    "backend": ("backend_bound_cpu", "backend_bound_memory"),
    "retiring": ("retiring_fastpath", "retiring_microcode"),
    "smt": ("smt_contention",),
}
MISS_GROUPS = {
    "itlb": ("bp_l1_tlb_miss_l2_tlb_hit", "bp_l1_tlb_miss_l2_tlb_miss.all",
             "bp_l1_tlb_miss_l2_tlb_miss.if4k", "bp_l1_tlb_miss_l2_tlb_miss.if2m"),
    "itlb_other": ("bp_l1_tlb_miss_l2_tlb_miss.if1g", "bp_l1_tlb_miss_l2_tlb_miss.coalesced_4k"),
    "dtlb": ("ls_l1_d_tlb_miss.all", "ls_l1_d_tlb_miss.all_l2_miss",
             "ls_l1_d_tlb_miss.tlb_reload_4k_l2_miss", "ls_l1_d_tlb_miss.tlb_reload_2m_l2_miss"),
    "icache": ("ic_tag_hit_miss.instruction_cache_miss", "ic_cache_fill_l2", "ic_cache_fill_sys"),
    "fills_local": ("ls_dmnd_fills_from_sys.all", "ls_dmnd_fills_from_sys.local_l2",
                    "ls_dmnd_fills_from_sys.local_ccx"),
    "fills_other": ("ls_dmnd_fills_from_sys.dram_io_near", "ls_dmnd_fills_from_sys.dram_io_far",
                    "ls_dmnd_fills_from_sys.near_cache", "ls_dmnd_fills_from_sys.far_cache"),
    "l2": ("l2_cache_req_stat.ic_dc_miss_in_l2", "l2_cache_req_stat.ic_fill_miss",
           "l2_cache_req_stat.ls_rd_blk_c"),
    "branch": ("ex_ret_brn_misp", "ex_ret_brn_ind_misp", "ex_ret_near_ret_mispred"),
    "branch_direction": ("ex_ret_msprd_brnch_instr_dir_msmtch", "ex_ret_uncond_brnch_instr_mispred",
                         "ex_ret_cond"),
    "dispatch": ("de_src_op_disp.all", "de_src_op_disp.op_cache", "de_src_op_disp.decoder",
                 "de_src_op_disp.loop_buffer"),
}
FORMULAS = {
    "frontend_bound_latency": "6 * frontend_cmask6 / slots",
    "frontend_bound_bandwidth": "(frontend_slots - 6 * frontend_cmask6) / slots",
    "bad_speculation_mispredicts": "(dispatch_ops - retired_ops) / slots * mispredicts / redirects",
    "bad_speculation_pipeline_restarts": "(dispatch_ops - retired_ops) / slots * restarts / redirects",
    "backend_bound_cpu": "backend_slots / slots * (1 - load_not_complete / not_complete)",
    "backend_bound_memory": "backend_slots / slots * load_not_complete / not_complete",
    "retiring_fastpath": "(retired_ops - microcode_ops) / slots",
    "retiring_microcode": "microcode_ops / slots",
    "smt_contention": "smt_slots / slots",
}
PARENTS = {
    "frontend_bound": "frontend", "bad_speculation": "speculation",
    "backend_bound": "backend", "retiring": "retiring",
}
DERIVED = {
    "l1_itlb_misses": ("itlb", ("bp_l1_tlb_miss_l2_tlb_hit", "bp_l1_tlb_miss_l2_tlb_miss.all"), ()),
    "l1i_cache_fills": ("icache", ("ic_cache_fill_l2", "ic_cache_fill_sys"), ()),
    "l1d_fills_beyond_local_l2": ("fills_local", ("ls_dmnd_fills_from_sys.all",),
                                ("ls_dmnd_fills_from_sys.local_l2",)),
    "l1d_fills_dram_io": ("fills_other", ("ls_dmnd_fills_from_sys.dram_io_near",
                                        "ls_dmnd_fills_from_sys.dram_io_far"), ()),
}
HUGE_FIELDS = ("AnonHugePages", "FilePmdMapped", "ShmemPmdMapped", "Private_Hugetlb",
               "Shared_Hugetlb", "KernelPageSize", "MMUPageSize", "THPeligible", "VmFlags")


def observe_mapping(stop, observations, binary, sibling_cpus):
    os.sched_setaffinity(0, os.sched_getaffinity(0) - sibling_cpus)
    start = time.monotonic()
    if stop.wait(10):
        return
    argv = ["ps", "-C", "emu", "-o", "pid="]
    processes = subprocess.run(argv, capture_output=True, text=True)
    for pid in processes.stdout.split():
        proc = Path("/proc") / pid
        try:
            if (proc / "exe").readlink() != binary:
                continue
            rollup = (proc / "smaps_rollup").read_text()
            smaps = (proc / "smaps").read_text()
            status = (proc / "status").read_text()
            mappings = []
            for line in smaps.splitlines():
                if re.match(r"^[\da-f]+-[\da-f]+ ", line):
                    mappings.append({"mapping": line})
                else:
                    field, _, value = line.partition(":")
                    if field in HUGE_FIELDS:
                        mappings[-1][field] = value.strip()
            observations.append({
                "pid": int(pid), "sample_at_s": round(time.monotonic() - start, 3),
                "smaps_rollup": rollup, "mappings": mappings,
                "personality": (proc / "personality").read_text().strip(),
                "allowed_cpus": re.search(r"^Cpus_allowed_list:\s*(.*)$", status, re.M)[1],
            })
            return
        except OSError as error:
            observations.append({"pid": int(pid), "error": str(error)})
    observations.append({"command": shlex.join(argv), "error": "no matching emulator found"})


def read_stat(path):
    counts, running, durations, builtin = {}, {}, {}, {}
    with path.open(newline="") as stream:
        for row in csv.reader(stream, delimiter=";"):
            if not row or row[0].startswith("#"):
                continue
            count, _, name, time_ns, percent, *metrics = row
            if name:
                if count.startswith("<"):
                    raise ValueError(f"{path}: {name}: {count} (running {percent}%)")
                counts[name] = int(count)
                running[name] = float(percent)
                durations[name] = int(time_ns)
            if len(metrics) >= 2 and metrics[1].strip().startswith("%"):
                name = metrics[1].strip().removeprefix("%").strip().removesuffix(":u")
                builtin[name] = float(metrics[0]) if metrics[0] else None
    if not counts or min(running.values()) != 100 or max(running.values()) != 100:
        raise ValueError(f"{path}: multiplexed or incomplete counters {running}")
    return counts, running, durations, builtin


def pipeline_shares(group, counts):
    def event(name):
        return counts[f"{name}:u"]

    slots = 6 * event("ls_not_halted_cyc")
    if group == "frontend":
        latency = 6 * counts["cpu/de_no_dispatch_per_slot.no_ops_from_frontend,cmask=0x6/u"]
        values = latency / slots, (event("de_no_dispatch_per_slot.no_ops_from_frontend") - latency) / slots
    elif group == "speculation":
        speculation = (event("de_src_op_disp.all") - event("ex_ret_ops")) / slots
        mispredicts, restarts = event("ex_ret_brn_misp"), event("resyncs_or_nc_redirects")
        values = (speculation * mispredicts / (mispredicts + restarts),
                  speculation * restarts / (mispredicts + restarts))
    elif group == "backend":
        backend = event("de_no_dispatch_per_slot.backend_stalls") / slots
        memory = event("ex_no_retire.load_not_complete") / event("ex_no_retire.not_complete")
        values = backend * (1 - memory), backend * memory
    elif group == "retiring":
        ops, microcode = event("ex_ret_ops"), event("ex_ret_ucode_ops")
        values = (ops - microcode) / slots, microcode / slots
    else:
        values = (event("de_no_dispatch_per_slot.smt_contention") / slots,)
    return dict(zip(PIPELINE[group], values, strict=True))


def run(args, output, paths, group, ordinal, side, siblings, observe, *,
        workspace=None, executable=None, expected_endpoint=None):
    gate.quiet()
    name = f"{ordinal}-{side}"
    scratch = gate.inside(output / "tmp" / group / name, workspace)
    scratch.mkdir(parents=True)
    perf_csv = scratch / "perf.csv"
    perf = ["perf", "stat", "-x;", "--no-scale", "-o", str(perf_csv)]
    if group in PIPELINE:
        perf += ["-M", ",".join(f"{metric}:u" for metric in PIPELINE[group])]
        # The speculation group uses five counters while the watchdog is active.
        # ls_not_halted_cyc is the same PMU event select as cycles on this host.
        if group != "speculation":
            perf += ["-e", "cycles:u"]
    else:
        events = ("instructions:u", *(f"{event}:u" for event in MISS_GROUPS[group]))
        perf += ["-e", "{" + ",".join(events) + "}"]
    launch = gate.launch_metadata()
    if executable is not None:
        launch["prefix"] += ["--exec", str(executable), "--"]
    prefix = ["timeout", "--signal=KILL", "300s", "/usr/bin/time", "-f", "%e",
              "-o", str(scratch / "wall.txt"), "taskset", "-c", str(args.cpu), *perf,
              "--", *launch["prefix"], "stdbuf", "-oL", "-eL"]
    run_args = SimpleNamespace(cpu=args.cpu, rtl=args.rtl, grh=paths["frontier"], gsim=paths["gsim"])
    command = command_for(run_args, scratch, side, group, prefix)
    (scratch / "command.txt").write_text(shlex.join(command) + "\n")
    print(f"START {group}/{name}", flush=True)
    log = scratch / "make.log"
    stop = threading.Event()
    observations = []
    observer = threading.Thread(target=observe_mapping, args=(
        stop, observations, paths["frontier" if side == "grh" else "gsim"], siblings))
    if observe:
        observer.start()
    try:
        with log.open("w") as stream:
            subprocess.run(command, cwd=gate.ROOT, env=environment(), stdout=stream,
                           stderr=subprocess.STDOUT, check=True)
        *endpoint, host_s = read_run_endpoint(log)
        expected = EXPECTED[side] if expected_endpoint is None else expected_endpoint
        if tuple(endpoint) != expected:
            raise ValueError(f"{log}: endpoint {endpoint} differs from {expected}")
        launch_line = re.search(r"^\[F48 launch\].*$", log.read_text(), re.M)
        if not launch_line:
            raise ValueError(f"{log}: missing F48 launch evidence")
        counts, running, durations, builtin = read_stat(perf_csv)
        row = {
            "side": side, "ordinal": ordinal, "endpoint": endpoint, "host_s": host_s,
            "wall_s": float((scratch / "wall.txt").read_text()), "launch_evidence": launch_line[0],
            "command": shlex.join(command), "counts": counts, "running_percent": running,
            "running_ns": durations, "perf_stat_csv": perf_csv.read_text(),
        }
        if group in PIPELINE:
            shares = pipeline_shares(group, counts)
            if set(builtin) != set(shares) or any(
                builtin[metric] is None or abs(builtin[metric] - share * 100) > 0.051
                for metric, share in shares.items()
            ):
                raise ValueError(f"{perf_csv}: metric formulas {shares} do not agree with perf {builtin}")
            cycles = counts.get("cycles:u", counts["ls_not_halted_cyc:u"])
            row.update(perf_metric_pct=builtin, share=shares, user_cycles=cycles,
                       category_cycles={metric: cycles * share for metric, share in shares.items()})
        else:
            missing = set(events) - counts.keys()
            if missing:
                raise ValueError(f"{perf_csv}: missing events {sorted(missing)}")
        print(f"DONE {group}/{name} {row['wall_s']:.2f}s", flush=True)
        return row, observations
    except (OSError, ValueError, subprocess.CalledProcessError):
        gate.log_excerpt(log, sys.stdout)
        gate.log_excerpt(perf_csv, sys.stdout)
        raise
    finally:
        stop.set()
        if observe:
            observer.join()


def compare(grh, gsim):
    return grh / gsim if gsim else None


def summarize_pipeline(report, sides=("grh", "gsim"), runs=2):
    metrics = {}
    for group, rows in report["groups"].items():
        if len(rows) != runs * len(sides):
            continue
        for name in PIPELINE[group]:
            estimates = {}
            for side in sides:
                selected = [row for row in rows if row["side"] == side]
                estimates[side] = {
                    "share": statistics.mean(row["share"][name] for row in selected),
                    "cycles": statistics.mean(row["category_cycles"][name] for row in selected),
                }
            if "gsim" in estimates:
                estimates["grh_minus_gsim_cycles"] = estimates["grh"]["cycles"] - estimates["gsim"]["cycles"]
            metrics[name] = estimates
    for parent, group in PARENTS.items():
        if all(name in metrics for name in PIPELINE[group]):
            names = PIPELINE[group]
            metrics[parent] = {
                side: {field: sum(metrics[name][side][field] for name in names) for field in ("share", "cycles")}
                for side in sides
            }
            if "gsim" in sides:
                metrics[parent]["grh_minus_gsim_cycles"] = sum(
                    metrics[name]["grh_minus_gsim_cycles"] for name in names)
    report["metrics"] = metrics
    if len(metrics) == len(FORMULAS) + len(PARENTS):
        report["level1_share_sum"] = {
            side: sum(metrics[name][side]["share"] for name in (*PARENTS, "smt_contention"))
            for side in sides
        }


def summarize_misses(report):
    events = {}
    for group, rows in report["groups"].items():
        if len(rows) != 4:
            continue
        counters = {f"{event}:u": ((event,), ()) for event in MISS_GROUPS[group]}
        counters.update({key: (add, subtract) for key, (source, add, subtract) in DERIVED.items()
                         if source == group})
        for event, (add, subtract) in counters.items():
            events[event] = {"group": group}
            for side in ("grh", "gsim"):
                selected = [row["counts"] for row in rows if row["side"] == side]
                count = statistics.mean(sum(row[f"{e}:u"] for e in add) - sum(row[f"{e}:u"] for e in subtract)
                                        for row in selected)
                instructions = statistics.mean(row["instructions:u"] for row in selected)
                events[event][side] = {"count": count, "pki": 1000 * count / instructions,
                                       "instructions": instructions}
            grh, gsim = (events[event][side] for side in ("grh", "gsim"))
            for field in ("count", "pki"):
                events[event][f"grh_over_gsim_{field}"] = compare(grh[field], gsim[field])
    report["events"] = events


def binary_sections(executable):
    result = subprocess.run(["size", "-A", "-d", str(executable)], check=True, capture_output=True, text=True)
    return {name: int(re.search(rf"^{re.escape(name)}\s+(\d+)\s", result.stdout, re.M)[1])
            for name in (".text", ".data", ".bss")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round")
    parser.add_argument("--cpu", required=True, type=int, choices=(2,))
    for key in ("lock", "rtl", "gsim"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.round):
        parser.error("ROUND must be a single directory name")
    output = gate.inside(gate.WORK / "rounds" / args.round)
    output.mkdir(exist_ok=True)
    scratch = gate.inside(output / "tmp")
    scratch.mkdir(exist_ok=True)
    os.environ["TMPDIR"] = str(scratch)
    topdown_file, misses_file, env_file = (output / name for name in (
        "topdown.json", "misses.json", "environment.json"))
    with measurement_locks(args.lock):
        gate.quiet()
        paths = gate.paths_for(args)
        checksums = gate.hashes(paths)
        siblings = {int(cpu) for cpu in Path(f"/sys/devices/system/cpu/cpu{args.cpu}/topology/"
                                           "thread_siblings_list").read_text().strip().split(",")}
        metadata = {"cpu": args.cpu, "launch": gate.launch_metadata(), "sha256": checksums,
                    "binaries": {key: str(path) for key, path in paths.items()},
                    "kernel": os.uname().release,
                    "perf": subprocess.check_output(["perf", "--version"], text=True).strip()}
        thp = Path("/sys/kernel/mm/transparent_hugepage")
        host = {**metadata, "siblings": sorted(siblings), "thp": {
            name: (thp / name).read_text().strip() for name in ("enabled", "defrag")},
            "elf_sections_bytes": {side: binary_sections(path) for side, path in paths.items()},
            "observations": {}}
        order = gate.run_order(("grh", "gsim"), 2)
        topdown = {**metadata, "run_order": order, "groups": {},
                   "formulas": FORMULAS, "slots": "6 * ls_not_halted_cyc",
                   "redirects": "ex_ret_brn_misp + resyncs_or_nc_redirects",
                   "conversion": "Mean of per-run (full-precision share * user cycles). "
                                 "Speculation uses ls_not_halted_cyc:u (raw event 0x76), "
                                 "the same Zen 4 counter as cycles:u.",
                   "metric_definitions": subprocess.check_output(
                       ["perf", "list", "--details", "PipelineL1", "PipelineL2"], text=True)}
        misses = {**metadata, "run_order": order, "groups": {}, "derived_events": DERIVED,
                  "event_definitions": subprocess.check_output(
                      ["perf", "list", "--details", *(event for group in MISS_GROUPS.values() for event in group)],
                      text=True)}
        for layout, report, target, summarize in ((PIPELINE, topdown, topdown_file, summarize_pipeline),
                                                  (MISS_GROUPS, misses, misses_file, summarize_misses)):
            for group in layout:
                rows = report["groups"][group] = []
                for ordinal, side in enumerate(order, 1):
                    observe = group == "frontend" and side not in host["observations"]
                    row, observations = run(args, output, paths, group, ordinal, side, siblings, observe)
                    rows.append(row)
                    if observations:
                        host["observations"][side] = observations
                        gate.publish(env_file, host)
                    summarize(report)
                    gate.publish(target, report)
        if gate.hashes(gate.paths_for(args)) != checksums:
            raise ValueError("Simulation binaries changed during measurement")
        for report, target in ((topdown, topdown_file), (misses, misses_file), (host, env_file)):
            report["complete"] = True
            gate.publish(target, report)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
