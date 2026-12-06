"""Measure and compare both event routes on an extracted XiangShan SRAM component."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

from f54 import stage1, stage2, stage3


TOP = "XsReal044SramSramtemplateLarge"


def run(args):
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = args.source.resolve()
    row = {"input": str(source), "route": args.route, "success": False}
    model = output / "model"
    started, cpu = time.perf_counter(), time.process_time()
    try:
        if args.route in ("event-staged", "stage2-replay"):
            with stage3.measure_staged_generation(row, output, started, cpu):
                stage3.generate_staged(source, TOP, output, model, args,
                                       from_stage2=args.route == "stage2-replay")
        elif args.route == "r04":
            with stage3.measure_staged_generation(row, output, started, cpu):
                first, second = output / "stage1", output / "stage2"
                stage1.run_stage1(source, TOP, first, args.threads, project_two_state=True)
                stage2.run_stage2(first / stage1.CHECKPOINT, TOP, second, args.threads, args.capacity, in_memory=False)
                model.mkdir(exist_ok=True)
                stage3.run_stage3(second / stage2.CHECKPOINT, TOP, output, model, args)
        else:
            files, flags = output / "input.f", output / "read-args.txt"
            files.write_text(str(source) + "\n", encoding="utf-8")
            flags.write_text("", encoding="utf-8")
            command = [sys.executable, "-S", str(stage3.ROOT / "scripts/wolvrix_xs_grhsim.py"),
                       str(files), TOP, str(output / "flat.json"), str(output / "event.json"),
                       str(output / "roundtrip.json"), str(flags), "--simulation-model", "event",
                       "--no-roundtrip-verify", "--no-store-grh-checkpoints", "--no-inspection-artifacts",
                       "--emit-cpp-dir", str(model)]
            stage3.require_command(row, "generation", command, output, threads=None)
        row["generated"] = stage3.emitted_sources(model)
        row["generated"]["public_header_bytes"] = (model / f"grhsim_{TOP}.hpp").stat().st_size
        stage3.compile_model(row, model, output, args)
        variables = [f"F54_MODEL_DIR={model}", f"F54_MODEL_ARCHIVE={stage3.model_archive(model)}",
                     f"F54_DRIVER={output / 'driver'}", f"F54_STAGE3_CXX={args.cxx}",
                     f"F54_STAGE3_CXXFLAGS={args.cxxflags}"]
        stage3.require_command(row, "link", ["make", "--no-print-directory", "_f54_medium_driver", *variables],
                               output, threads=1)
        stage3.require_command(row, "trace", ["make", "--no-print-directory", "-s", "_f54_reference_eval", *variables],
                               output, threads=1)
        row["trace_evals"] = sum(1 for _ in (output / "trace.log").open())
        if row["trace_evals"] != 1024:
            raise ValueError("Expected 1024 SRAM component evaluations")
        row["success"] = True
    finally:
        stage1.write_json(output / "summary.json", row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--route", choices=("event", "event-staged", "r04", "stage2-replay"),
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
