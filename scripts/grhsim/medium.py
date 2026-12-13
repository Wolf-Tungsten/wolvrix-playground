"""Measure and compare both event routes on an extracted XiangShan SRAM component."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

from grhsim import simplify, partition, emit


TOP = "XsReal044SramSramtemplateLarge"


def run(args):
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = args.source.resolve()
    row = {"input": str(source), "route": args.route, "success": False}
    model = output / "model"
    started, cpu = time.perf_counter(), time.process_time()
    try:
        if args.route in ("event-staged", "partition-replay"):
            with emit.measure_staged_generation(row, output, started, cpu):
                emit.generate_staged(source, TOP, output, model, args,
                                       from_partition=args.route == "partition-replay")
        elif args.route == "r04":
            with emit.measure_staged_generation(row, output, started, cpu):
                first, second = output / "simplify", output / "partition"
                is_checkpoint = source.suffix.lower() == ".json"
                simplify.run_simplify(source, TOP, first, args.threads, project_two_state=True,
                                      keep_declared_symbols=is_checkpoint)
                partition.run_partition(first / simplify.CHECKPOINT, TOP, second, args.threads, args.capacity,
                                        in_memory=False, keep_declared_symbols=is_checkpoint)
                model.mkdir(exist_ok=True)
                emit.run_emit(second / partition.CHECKPOINT, TOP, output, model, args)
        else:
            files, flags = output / "input.f", output / "read-args.txt"
            files.write_text(str(source) + "\n", encoding="utf-8")
            flags.write_text("", encoding="utf-8")
            command = [sys.executable, "-S", str(emit.ROOT / "scripts/wolvrix_xs_grhsim.py"),
                       str(files), TOP, str(output / "flat.json"), str(output / "event.json"),
                       str(output / "roundtrip.json"), str(flags), "--simulation-model", "event",
                       "--no-roundtrip-verify", "--no-store-grh-checkpoints", "--no-inspection-artifacts",
                       "--emit-cpp-dir", str(model)]
            emit.require_command(row, "generation", command, output, threads=None)
        row["generated"] = emit.emitted_sources(model)
        row["generated"]["public_header_bytes"] = (model / f"grhsim_{TOP}.hpp").stat().st_size
        emit.compile_model(row, model, output, args)
        variables = [f"GRHSIM_TEST_MODEL_DIR={model}", f"GRHSIM_TEST_MODEL_ARCHIVE={emit.model_archive(model)}",
                     f"GRHSIM_TEST_DRIVER={output / 'driver'}", f"GRHSIM_TEST_CXX={args.cxx}",
                     f"GRHSIM_TEST_CXXFLAGS={args.cxxflags}"]
        emit.require_command(row, "link", ["make", "--no-print-directory", "_grhsim_medium_driver", *variables],
                               output, threads=1)
        emit.require_command(row, "trace", ["make", "--no-print-directory", "-s", "_grhsim_reference_eval", *variables],
                               output, threads=1)
        row["trace_evals"] = sum(1 for _ in (output / "trace.log").open())
        if row["trace_evals"] != 1024:
            raise ValueError("Expected 1024 SRAM component evaluations")
        row["success"] = True
    finally:
        simplify.write_json(output / "summary.json", row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--route", choices=("event", "event-staged", "r04", "partition-replay"),
                        required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--capacity", type=int, default=64)
    parser.add_argument("--compile-jobs", type=int, default=8)
    parser.add_argument("--cxx", default="clang++")
    parser.add_argument("--cxxflags", default="-std=c++20 -O2 -Wno-psabi")
    parser.set_defaults(max_function_ops=64, max_tu_functions=32, max_eval_rounds=256)
    for key in ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"):
        os.environ.pop(key, None)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
