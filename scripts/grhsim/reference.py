#!/usr/bin/env python3
"""Compare generated GRHSIM models against the partition schedule interpreter."""

import argparse
from copy import copy
import difflib
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import time

from grhsim import simplify, emit, partition


ROOT = emit.ROOT
FIRRTL = ROOT / "wolvrix/tests/ingest/data/firrtl"
DIRECTED = ("schedule", "exchange", "activity-words", "word-dispatch", "publish-masks", "large-task", "array-write-batch", "round-trip",
            "array-reads", "decoder-families", "partial-flat-array-read", "signed-index-read", "inner-array-bounds",
            "activity-outputs", "guarded-construction", "fixed-point", "oscillating", "wide", "native-wide-concat", "very-wide",
            "wide-shift", "over-bitint-limit", "latch-transparent", "state-write-change", "local-rewrites", "local-coverage",
            "shared-write-guards", "shared-write-guards-split", "segmented-nodes",
            "round-register-chain", "round-event-chain")
FIRRTL_FIXTURES = ("comb/basic.fir", "state/priority.fir", "memory/multi-clock.fir", "effects/ordered.fir")
PRECISE_ROUND_FIXTURES = ("fixed-point", "word-dispatch", "round-register-chain", "round-event-chain",
                          "state-write-change", "state-write-memory", "activity-outputs", "segmented-nodes")
THREAD_COMPARISON_FIXTURES = ("round-trip", "guarded-construction", "state-write-change", "state-write-memory",
                              "publish-masks", "word-dispatch", "local-rewrites", "local-coverage", "shared-write-guards",
                              "shared-write-guards-split", "round-register-chain", "round-event-chain", "array-reads",
                              "decoder-families", "activity-outputs", "segmented-nodes")


def normalize(content):
    lines = content.splitlines(keepends=True)
    normalized = []
    state_lines = None
    outputs = []
    for line in lines:
        if line.startswith(b"@output "):
            outputs.append(line)
            continue
        if line == b"@state\n":
            # Match the interpreter's lexicographic port-name order. Sorting
            # whole records puts e.g. port_10 ahead of port_1.
            normalized.extend(sorted(outputs, key=lambda record: record.split(b"=", 1)[0]))
            outputs.clear()
            normalized.append(line)
            state_lines = []
            continue
        if line == b"@end\n":
            normalized.extend(sorted(state_lines, key=lambda record: record.split(b"=", 1)[0]))
            state_lines = None
        if state_lines is not None:
            name, value = line.rstrip(b"\n").split(b"=", 1)
            state_lines.append(name + b"=" + (value.lstrip(b"0") or b"0") + b"\n")
            continue
        if line.lower().startswith(b"@error ") and b"fixed-point unit did not converge" in line.lower():
            message = line.split(b"did not converge", 1)[1].strip()
            if not message or len(message.strip(b": ()")) == 0:
                raise ValueError("Fixed-point diagnostic does not identify a unit")
            line = b"@error fixed-point unit did not converge\n"
        normalized.append(line)
    return b"".join(normalized)


def write_reference(args, checkpoint, output, name, counters):
    with (output / "reference.log").open("w", encoding="utf-8") as log:
        subprocess.run([args.oracle, "compare", checkpoint, output, name, args.round_continuation or "legacy",
                        "counters" if counters else "no-counters"],
                       check=True, stdout=log, stderr=subprocess.STDOUT)


def check_execution_counts(output):
    executions = [int(line) for line in (output / "node-executions.txt").read_text().splitlines()]
    snapshot = (output / "counts.latest.bin").read_bytes()
    counts = struct.unpack(f"=7Q{len(executions)}Q{len(executions)}Q", snapshot)
    if counts[:3] != (1, len(executions), 1) or list(counts[7:7 + len(executions)]) != executions:
        raise ValueError(f"Per-node execution counts differ from the schedule interpreter in {output}")


def run_reference(args):
    fixtures = args.work / "fixtures"
    with (args.work / "fixtures.log").open("w", encoding="utf-8") as log:
        subprocess.run([args.oracle, "fixtures", fixtures], check=True, stdout=log, stderr=subprocess.STDOUT)
    cases = [(name, fixtures / f"{name}.json", "directed") for name in DIRECTED]
    cases += [(Path(path).stem, FIRRTL / path, "firrtl") for path in FIRRTL_FIXTURES]
    cases.append(("state-write-memory", FIRRTL / "memory/multi-clock.fir", "firrtl"))
    cases += [(name, source, "precise") for name, source, _ in cases if name in PRECISE_ROUND_FIXTURES]
    cases += [("word-dispatch", fixtures / "word-dispatch.json", group) for group in ("switch", "switch-counts")]
    cases.append(("segmented-nodes", fixtures / "segmented-nodes.json", "switch"))
    cases.append(("decoder-families", fixtures / "decoder-families.json", "decoder-counts"))
    if args.word_dispatch_counts_only:
        cases = [case for case in cases if case[2] == "switch-counts"]
    if args.decoder_families_only:
        cases = [case for case in cases if case[0] == "decoder-families"]
    if args.activity_outputs_only:
        cases = [case for case in cases if case[0] == "activity-outputs"]
    rows = []
    for name, source, group in cases:
        if name == "shared-write-guards-split":
            source = fixtures / "shared-write-guards.json"
        if group == "decoder-counts":
            source = args.work / "directed/decoder-families/partition/partition.json"
        output = args.work / group / name
        output.mkdir(parents=True, exist_ok=True)
        model = output / "model"
        row = {"name": name, "group": group, "input": str(source), "success": False}
        rows.append(row)
        started = time.perf_counter()
        try:
            replay = name in ("exchange", "activity-words", "word-dispatch", "publish-masks", "local-rewrites",
                              "local-coverage", "round-register-chain", "round-event-chain") or group == "decoder-counts"
            case_args = copy(args)
            case_args.round_continuation = "precise" if group in ("precise", "switch") else None
            case_args.dynamic_counts = (name in PRECISE_ROUND_FIXTURES and group != "switch") or group == "decoder-counts"
            case_args.dispatch = None
            if group == "switch":
                if case_args.activity_word_registers is None:
                    case_args.activity_word_registers = 1
                if case_args.elide_perf_counters is None:
                    case_args.elide_perf_counters = 1
            if name == "word-dispatch":
                case_args.dispatch = "switch" if group in ("switch", "switch-counts") else "straight"
            if name in ("shared-write-guards", "shared-write-guards-split"):
                case_args.capacity = 8 if name == "shared-write-guards-split" else 64
            if name == "decoder-families":
                case_args.capacity = 1
            if name == "array-write-batch":
                # The fixture exists to cover both the table-driven and the irregular
                # array-write emit path, so it needs the private computes kept out of
                # the write node; pin the capacity it was authored against instead of
                # tracking the whole-machine default.
                case_args.capacity = 3072
            if name == "activity-outputs":
                case_args.activity_driven_outputs = 1
            if name == "segmented-nodes":
                case_args.partition_mode = "equal"
                case_args.unbounded_same_source = True
                case_args.unbounded_writes = True
                case_args.segment_large_supernodes = 1
                case_args.max_function_ops = 4
                case_args.activity_driven_outputs = 1
            emit.generate_staged(source, "top", output, model, case_args, from_partition=replay)
            row["generate_wall_s"] = time.perf_counter() - started
            row["generated"] = emit.emitted_sources(model)
            if name == "over-bitint-limit":
                emit.require_command(row, "width_guard", [
                    "make", "--no-print-directory", "_grhsim_reference_bitint_guard",
                    f"GRHSIM_TEST_MODEL_DIR={model}", f"GRHSIM_TEST_CXX={args.cxx}",
                    f"GRHSIM_TEST_CXXFLAGS={args.cxxflags}"], output, threads=1)
                row["success"] = True
                print(f"PASS {group}/{name} (header guard)", flush=True)
                continue
            if name == "decoder-families":
                rewrites = json.loads((output / "model.json").read_text(encoding="utf-8"))["rewrites"]
                if rewrites["decode_families"] != 2 or rewrites["decode_comparisons"] != 16:
                    raise ValueError(f"Expected two emitted eight-row decoder families in {output}")
                if group == "directed":
                    stats = json.loads((output / "partition/model.json").read_text(encoding="utf-8"))
                    oversized = {int(size): count for size, count in stats["size_distribution"].items()
                                 if int(size) > case_args.capacity}
                    if stats["capacity"] != 1 or oversized != {8: 2}:
                        raise ValueError(f"Expected only the two decoder families above capacity 1 in {output}")
            if name in ("shared-write-guards", "shared-write-guards-split"):
                rewrites = json.loads((output / "model.json").read_text(encoding="utf-8"))["rewrites"]
                if rewrites["write_groups"] != 2 or rewrites["grouped_writes"] != 16:
                    raise ValueError(f"Missing shared write guards in {output}")
                if name == "shared-write-guards" and rewrites["guarded_values"] < 2:
                    raise ValueError(f"Missing guarded private computations in {output}")
            markers = {
                "local-rewrites": ("const auto grh_load_", "const bool grh_condition_"),
                "segmented-nodes": ("_segment_0(", "frame.grh_l_", "frame.grh_write_enabled_"),
            }.get(name)
            if name == "activity-words":
                dispatch_mode = os.environ.get("GRHSIM_ACTIVITY_WORD_DIRECT_DISPATCH")
                if dispatch_mode == "2":
                    markers = ("compute_word_0(", "while (const auto pending = active_[0] & remaining) {",
                               "const auto bit = __builtin_ctzll(pending);", "active_[0] &= ~selected;",
                               "if (bit < 32) {")
                elif dispatch_mode == "1":
                    markers = ("compute_word_0(", "if (active_[0] & remaining & 0x1ULL) {",
                               "if (active_[0] & remaining & 0x2ULL) {")
                else:
                    markers = ("compute_word_0(", "switch (")
            if name == "word-dispatch" and case_args.dispatch == "straight":
                markers = ("compute_word_0_part_0(", "compute_word_0_part_1(", "if (active_[0] & 0xffULL) {")
            if markers:
                sources = "\n".join(file.read_text(encoding="utf-8") for file in model.glob("*.cpp"))
                if any(marker not in sources for marker in markers):
                    raise ValueError(f"Missing expected generated statements in {output}")
            if name in THREAD_COMPARISON_FIXTURES:
                other = copy(case_args)
                other.threads = 1 if args.threads > 1 else 4
                comparison = output / "thread-comparison"
                emit.generate_staged(source, "top", comparison, comparison / "model", other,
                                       from_partition=replay)
                if emit_hashes(model) != emit_hashes(comparison / "model"):
                    raise ValueError(f"Thread count changed generated code in {output}")
                row["deterministic_threads"] = [args.threads, other.threads]
            emit.compile_model(row, model, output, args)
            checkpoint = source if replay else output / "partition/partition.json"
            counters = case_args.dynamic_counts or case_args.elide_perf_counters == 0
            if case_args.elide_perf_counters is None and not case_args.dynamic_counts:
                header = (model / "grhsim_top_internal.hpp").read_text(encoding="utf-8")
                counters = "PerfCounters perf_{};" in header
            write_reference(case_args, checkpoint, output, name, counters)
            if name == "activity-outputs":
                baseline = output / "baseline"
                baseline_args = copy(case_args)
                baseline_args.activity_driven_outputs = 0
                emit.generate_staged(source, "top", baseline, baseline / "model", baseline_args)
                write_reference(baseline_args, baseline / "partition/partition.json", baseline, "activity-outputs-baseline", False)
                expected = (output / "expected.txt").read_bytes()
                observed = b"".join(line for line in expected.splitlines(keepends=True) if not line.startswith(b"@compute "))
                if observed != (baseline / "expected.txt").read_bytes():
                    raise ValueError(f"Activity-driven output publication changed the reference trace in {output}")
                if (baseline / "inputs.txt").read_bytes() != (output / "inputs.txt").read_bytes():
                    raise ValueError(f"Output activity reference fixtures use different inputs in {output}")
            if name in ("round-trip", "array-reads", "decoder-families"):
                baseline = output / "baseline"
                baseline.mkdir(exist_ok=True)
                baseline_name = f"{name}-baseline"
                write_reference(case_args, fixtures / f"{baseline_name}.json", baseline, baseline_name, counters)
                for file in ("inputs.txt", "expected.txt"):
                    if (baseline / file).read_bytes() != (output / file).read_bytes():
                        raise ValueError(f"Simplify rewrite changed the schedule interpreter {file} in {output}")
            variables = [f"GRHSIM_TEST_MODEL_DIR={model}", f"GRHSIM_TEST_MODEL_ARCHIVE={emit.model_archive(model)}",
                         f"GRHSIM_TEST_DRIVER={output / 'driver'}", f"GRHSIM_TEST_CXX={args.cxx}",
                         f"GRHSIM_TEST_CXXFLAGS={args.cxxflags}"]
            emit.require_command(row, "link", ["make", "--no-print-directory", "_grhsim_reference_driver", *variables],
                                   output, threads=1)
            actual = output / "actual.txt"
            env = os.environ.copy()
            if group in ("switch-counts", "decoder-counts"):
                (output / "counts.latest.bin").unlink(missing_ok=True)
                evals = len((output / "inputs.txt").read_text().splitlines())
                offset = evals - 1 if group == "switch-counts" else 15
                env.update(WOLVRIX_GRHSIM_COUNTS_PATH=str(output / "counts"),
                           WOLVRIX_GRHSIM_COUNTS_EVAL_OFFSET=str(offset), WOLVRIX_GRHSIM_COUNTS_EVALS_PER_CYCLE="1")
            with actual.open("wb") as stream, (output / "simulate.log").open("wb") as log:
                subprocess.run(["make", "--no-print-directory", "-s", "_grhsim_reference_eval", *variables],
                               check=True, stdout=stream, stderr=log, env=env)
            expected = (output / "expected.txt").read_bytes()
            actual = normalize(actual.read_bytes())
            (output / "normalized.txt").write_bytes(actual)
            if actual != expected:
                diff = difflib.diff_bytes(difflib.unified_diff, expected.splitlines(keepends=True),
                                          actual.splitlines(keepends=True), b"partition", b"event-staged")
                (output / "trace.diff").write_bytes(b"".join(diff))
                raise ValueError(f"Reference mismatch in {output / 'trace.diff'}")
            if group in ("switch-counts", "decoder-counts"):
                check_execution_counts(output)
            row["evals"] = actual.count(b"@eval ")
            row["success"] = True
        except Exception as error:
            row["error"] = str(error)
        print(f"{'PASS' if row['success'] else 'FAIL'} {group}/{name} {row.get('error', '')}", flush=True)
    result = {"cases": rows, "passed": sum(row["success"] for row in rows), "total": len(rows)}
    simplify.write_json(args.work / "summary.json", result)
    return 0 if result["passed"] == result["total"] else 1


def emit_hashes(path):
    return {str(file.relative_to(path)): hashlib.sha256(file.read_bytes()).hexdigest()
            for file in sorted(path.rglob("*")) if file.is_file()}


def run_determinism(args):
    inputs = ((ROOT / "testcase/hdlbits/dut/dut_118.v", "top_module"),
              (ROOT / "testcase/hdlbits/dut/dut_026.v", "top_module"),
              (ROOT / "testcase/hdlbits/dut/dut_126.v", "top_module"),
              (ROOT / "wolvrix/tests/transform/data/grhsim-simplify-feedback.sv", "top_module"),
              (FIRRTL / "memory/multi-clock.fir", "top"))
    rows = []
    multiple = max(2, args.threads)
    for source, top in inputs:
        for threads in (1, multiple):
            output = args.work / source.stem / str(threads)
            args.threads = threads
            emit.generate_staged(source, top, output, output / "model", args)
        hashes = [emit_hashes(args.work / source.stem / str(threads) / "model") for threads in (1, multiple)]
        rows.append({"case": source.stem, "threads": [1, multiple], "pass": hashes[0] == hashes[1], "hashes": hashes})
        print(f"{source.stem}: {'equal' if hashes[0] == hashes[1] else 'different'} with 1 and {multiple} threads")
    simplify.write_json(args.work / "summary.json", {"cases": rows})
    return 0 if all(row["pass"] for row in rows) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("compare", "determinism"))
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--oracle", type=Path)
    parser.add_argument("--word-dispatch-counts-only", action="store_true")
    parser.add_argument("--decoder-families-only", action="store_true")
    parser.add_argument("--activity-outputs-only", action="store_true")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--capacity", type=int, default=partition.DEFAULT_CAPACITY)
    emit.add_partition_options(parser)
    parser.add_argument("--compile-jobs", type=int, default=1)
    parser.add_argument("--cxx", default="clang++")
    parser.add_argument("--cxxflags", default="-std=c++20 -O2 -Wno-psabi")
    for switch in emit.GENERATION_SWITCHES:
        parser.add_argument(f"--{switch}", type=int, choices=(0, 1))
    parser.set_defaults(max_function_ops=64, max_tu_functions=32, max_eval_rounds=256)
    args = parser.parse_args()
    if args.capacity < 1:
        parser.error("--capacity must be positive")
    args.work = args.work.resolve()
    args.work.mkdir(parents=True, exist_ok=True)
    return run_reference(args) if args.command == "compare" else run_determinism(args)


if __name__ == "__main__":
    raise SystemExit(main())
