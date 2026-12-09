#!/usr/bin/env python3

import argparse
from pathlib import Path

import wolvrix


TOP = "top_module"
DESIGN = "design.main"
HDLBITS_ROOT = Path(__file__).resolve().parents[1] / "testcase" / "hdlbits"


def write_header_alias(output: Path) -> None:
    library = next(line.removeprefix("LIB := ") for line in
                   (output / "Makefile").read_text().splitlines() if line.startswith("LIB := "))
    model = library.removeprefix("libgrhsim_").removesuffix(".a")
    if model != TOP:
        (output / f"grhsim_{TOP}.hpp").write_text(
            f'#pragma once\n#include "grhsim_{model}.hpp"\n'
            f"using GrhSIM_{TOP} = GrhSIM_{model};\n",
            encoding="ascii",
        )


def run_pipeline(dut: Path, output: Path, waveform: str, perf: str) -> None:
    with wolvrix.Session() as session:
        session.log_level = "info"
        session.read_sv(str(dut), out_design=DESIGN, slang_args=["--top", TOP])
        session.run_pass("xmr-resolve", design=DESIGN)
        session.run_pass("multidriven-guard", design=DESIGN)
        session.run_pass("latch-transparent-read", design=DESIGN)
        session.run_pass("hier-flatten", design=DESIGN, sym_protect="hierarchy")
        session.run_pass("comb-lane-pack", design=DESIGN, semantics="2state")
        session.run_pass("comb-loop-elim", design=DESIGN)
        session.run_pass("slice-index-const", design=DESIGN)
        session.run_pass("simplify", design=DESIGN, semantics="2state")
        session.run_pass("memory-init-check", design=DESIGN)
        session.run_pass("stats", design=DESIGN)
        session.run_pass("activity-schedule", design=DESIGN, path=TOP, max_op_in_commit_supernode=8192)
        session.run_pass("grh.verify", design=DESIGN)
        session.store_json(design=DESIGN, output=str(output / f"{dut.stem}.json"), top=[TOP])
        session.emit_grhsim_cpp(design=DESIGN, output=str(output), top=[TOP], waveform=waveform, perf=perf)
    write_header_alias(output)


def main() -> int:
    parser = argparse.ArgumentParser(description="Emit a single-partition GrhSIM model for an HDLBits DUT.")
    parser.add_argument("dut")
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--waveform", choices=("off", "declared-symbols"), default="off")
    parser.add_argument("--perf", choices=("off", "eval"), default="off")
    args = parser.parse_args()

    dut = HDLBITS_ROOT / "dut" / f"dut_{args.dut}.v"
    if not dut.is_file():
        parser.error(f"DUT not found: {dut}")

    output = args.out_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_pipeline(dut, output, args.waveform, args.perf)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
