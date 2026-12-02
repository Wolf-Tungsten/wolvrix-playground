"""Attribute retired-instruction and cycle samples to generated Compute constructs."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
from types import SimpleNamespace

import gate
from noise import measurement_locks
from run_perf import command_for, environment, read_run_endpoint


SAMPLE = re.compile(r"\s*(\d+)\s+(\S+):\s+([0-9a-f]+)\s+(.*?)\s+\(([^()]*)\)\s*$")
LINE = re.compile(r"([^\s:]+\.cpp|[^\s:]+\.hpp):(\d+)(?:\s+.*)?$")
EVENTS = ("instructions:u", "cycles:u")
CATEGORIES = (
    "scalar_write_data_expression", "scalar_write_numeric_select_store", "scalar_dirty_bit_update",
    "array_write_index_bounds", "array_write_row_dirty", "array_write_group_dirty",
    "array_write_select_store", "boundary_change_detection", "boundary_value_publication",
    "successor_activation", "system_task_dpi", "function_prologue_epilogue",
    "dispatch_word_guard", "dispatch_byte_test", "dispatch_bit_test", "dispatch_call",
    "scalar_commit_scan", "scalar_commit_copy", "scalar_commit_activation", "generated_array_commit",
    "array_memory_read", "combinational_numeric_select", "combinational_other", "other_unmapped",
)


def classify(file_name, line_number, function, sources):
    name = Path(file_name).name
    lines = sources.get(name)
    if lines is None or not 0 < line_number <= len(lines):
        return "other_unmapped"
    raw_source = lines[line_number - 1]
    source = raw_source.strip()
    method = function.rsplit("::", 1)[-1].split("(", 1)[0]
    if not source or source.startswith(("//", "#")):
        return "other_unmapped"
    if "system_task(" in source or "dpi" in source.lower() or "systemTask" in source:
        return "system_task_dpi"
    if "compute_boundary_value." in source and re.search(r"=", source):
        return "boundary_value_publication"
    if "_boundary_changed_" in source or "_publication_changed_" in source:
        return "boundary_change_detection"
    if "compute_partition_pending_bits[" in source and "|=" in source:
        return "successor_activation"
    if "scalar_next_dirty_[" in source and "=" in source:
        return "scalar_dirty_bit_update"
    if "next_state." in source and "=" in source:
        return "scalar_write_numeric_select_store" if "numeric_select(" in source else "scalar_write_data_expression"
    if "next_array_rows." in source and (".dirty[" in source or ".mark_row(" in source):
        return "array_write_row_dirty"
    if "next_array_rows." in source and re.search(r"(?:group|full).*dirty", source):
        return "array_write_group_dirty"
    if "next_array_rows." in source and "=" in source:
        return "array_write_select_store" if "numeric_select(" in source else "array_write_index_bounds"
    if "_leaf_index" in source or "write_enabled" in source and "registerWriteArrayPort" in source:
        return "array_write_index_bounds"
    if "registerReadArrayPort" in source or "memoryRead" in source or "grh.registerReadArrayPort" in source:
        return "array_memory_read"
    if method == "p_commit_scalars":
        if any(token in source for token in ("scalar_next_dirty_.data()", "scalar_next_dirty_.size()", "first +=")):
            return "scalar_commit_scan"
        if any(token in source for token in ("activation_targets", "activation_masks", "desc.activation")):
            return "scalar_commit_activation"
        return "scalar_commit_copy"
    if method.startswith(("p_commit", "copy_next_")):
        return "generated_array_commit"
    if method.startswith(("compute_active_batch_", "p_compute", "compute_pending_word")):
        if "compute_pending_word(" in source:
            return "dispatch_word_guard"
        if "compute_partition_pending_bits[" in source and "UINT8_C(" not in source:
            return "dispatch_byte_test"
        if " & UINT8_C(" in source:
            return "dispatch_bit_test"
        if "sn_" in source or "p_compute" in source or source.startswith(("compute_active_batch_", "return ")):
            return "dispatch_call"
        return "dispatch_bit_test"
    if source.startswith("val_") and "=" in source:
        return "combinational_numeric_select" if "numeric_select(" in source else "combinational_other"
    generated_function = method.startswith(("sn_", "p_compute", "compute_active_batch_",
                                            "p_commit", "copy_next_"))
    if source.startswith(("void GrhSIM_SimTop::", "inline ")) or (
            generated_function and source in ("{", "}") and raw_source == source):
        return "function_prologue_epilogue"
    return "other_unmapped"


def parse_samples(path, event, sources):
    weights = Counter()
    samples = 0
    with path.open() as stream:
        pending = None
        for raw in stream:
            line = raw.rstrip()
            match = SAMPLE.fullmatch(line)
            if match:
                period, sample_event, _, symbol, dso = match.groups()
                pending = (int(period), sample_event, dso, symbol)
            elif pending and (location := LINE.search(line)):
                period, sample_event, dso, symbol = pending
                if sample_event == event:
                    source_file, line_number = location.groups()
                    function = symbol.split("+", 1)[0]
                    category = classify(source_file, int(line_number), function, sources)
                    weights[category] += period
                    samples += 1
                pending = None
            elif line:
                pending = None
    return weights, samples


def run_event(args, output, binary, event):
    run = output / "tmp" / event.replace(":", "-")
    run.mkdir(parents=True, exist_ok=True)
    data = run / "perf.data"
    prefix = ["timeout", "--signal=KILL", "300s", "taskset", "-c", str(args.cpu),
              "perf", "record", "--no-buildid", "--no-buildid-cache", "-e", event,
              "-F", "997", "-o", str(data), "--", *gate.launch_metadata()["prefix"],
              "stdbuf", "-oL", "-eL"]
    run_args = SimpleNamespace(cpu=args.cpu, rtl=args.rtl, grh=binary)
    command = command_for(run_args, run, "grh", "base", prefix)
    log = run / "make.log"
    (run / "command.txt").write_text(shlex.join(command) + "\n")
    gate.quiet()
    with log.open("w") as stream:
        subprocess.run(command, cwd=gate.ROOT, env=environment(), stdout=stream,
                       stderr=subprocess.STDOUT, check=True)
    *endpoint, _ = read_run_endpoint(log)
    if tuple(endpoint) != (73583, 49997, 50001, "0x8000131c") or not data.is_file():
        raise ValueError(f"{command}\n{log}: unexpected endpoint {endpoint} or missing perf.data")
    samples = run / "samples.txt"
    with samples.open("w") as stream:
        subprocess.run(["perf", "script", "-i", str(data), "-F", "period,event,ip,sym,srcline,dso"],
                       env=environment(), stdout=stream, check=True)
    return run, samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round")
    parser.add_argument("--cpu", type=int, required=True, choices=(2,))
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--rtl", type=Path, required=True)
    parser.add_argument("--reclassify", action="store_true")
    args = parser.parse_args()
    output = gate.inside(gate.WORK / "rounds" / args.round)
    binary = gate.frontier_build() / "emu/grhsim-compile/emu"
    line_build = output / "tmp/line-table-build/emu/grhsim-compile/emu"
    if not args.reclassify and not line_build.is_file():
        raise ValueError(f"Missing line-table emulator: {line_build}")
    sources = {path.name: path.read_text(errors="replace").splitlines()
               for path in (gate.frontier_build() / "model").glob("grhsim_SimTop_tu*.cpp")}
    report_path = gate.inside(output / "constructs.json")
    if report_path.exists() and not args.reclassify:
        raise ValueError(f"Construct report already exists: {report_path}")
    from mispredict_constructs import text_section
    if not args.reclassify and text_section(binary) != text_section(line_build):
        raise ValueError("Line-table build has different ELF .text bytes from frontier")
    baseline = json.loads((output / "baseline.json").read_text())
    totals = {"instructions:u": baseline["summary"]["frontier"]["instructions:u"]["mean"],
              "cycles:u": baseline["summary"]["frontier"]["cycles:u"]["mean"]}
    raw = {}
    if args.reclassify:
        metadata = json.loads(report_path.read_text())
        metadata["classification_revision"] = "R17 generated source function names are normalized to unqualified method names, and samples outside generated Compute/dispatch/commit functions are assigned other_unmapped."
    else:
        metadata = {"cpu": args.cpu, "launch": gate.launch_metadata(), "line_table_binary": str(line_build),
                    "frontier_text": text_section(binary), "line_table_text": text_section(line_build),
                    "perf_version": subprocess.check_output(["perf", "--version"], text=True).strip(),
                    "sample_frequency_hz": 997,
                    "sampling": "Separate non-precise perf record runs for instructions:u and cycles:u."}
    for event in EVENTS:
        samples = output / "tmp" / event.replace(":", "-") / "samples.txt"
        if not args.reclassify:
            with measurement_locks(args.lock):
                gate.quiet()
                run, samples = run_event(args, output, line_build, event)
            metadata.setdefault("runs", []).append({"event": event, "run": str(run.relative_to(output))})
        event_weights, sample_count = parse_samples(samples, event, sources)
        observed = sum(event_weights.values())
        if observed <= 0:
            raise ValueError(f"{samples}: no source-line samples for {event}")
        raw[event] = {"weights": event_weights, "sample_count": sample_count, "observed_weight": observed}
        for record in metadata.get("runs", []):
            if record.get("event") == event:
                record.update(samples=sample_count, observed_weight=observed)
    rows = {}
    for category in CATEGORIES:
        instructions_weight = raw["instructions:u"]["weights"][category]
        cycles_weight = raw["cycles:u"]["weights"][category]
        instructions = instructions_weight / raw["instructions:u"]["observed_weight"] * totals["instructions:u"]
        cycles = cycles_weight / raw["cycles:u"]["observed_weight"] * totals["cycles:u"]
        rows[category] = {"instruction_sample_weight": instructions_weight,
                          "cycle_sample_weight": cycles_weight,
                          "instructions": instructions, "cycles": cycles,
                          "cycles_per_instruction": cycles / instructions if instructions else None}
    report = {**metadata, "frontier_binary": str(binary), "scaled_to_perf_stat_mean": totals,
              "method": "For each event, source-line sample-period share is multiplied by the mean perf-stat total from baseline.json. PMU interrupt IPs are non-precise and may skid across source statements.",
              "sample_counts": {event: raw[event]["sample_count"] for event in EVENTS},
              "observed_sample_weights": {event: raw[event]["observed_weight"] for event in EVENTS},
              "constructs": rows,
              "attribution_coverage": {event: sum(raw[event]["weights"].values()) / raw[event]["observed_weight"]
                                       for event in EVENTS}}
    gate.publish(report_path, report)
    print(report_path)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))
