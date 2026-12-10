#!/usr/bin/env python3

import argparse
import os
from pathlib import Path
import subprocess


TOP = "top_module"
REPO_ROOT = Path(__file__).resolve().parents[1]
HDLBITS_ROOT = REPO_ROOT / "testcase" / "hdlbits"
DEFAULT_NATIVE = REPO_ROOT / "wolvrix" / "build" / "bin" / "hdlbits-grhsim"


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

    native = Path(os.environ.get("HDLBITS_GRHSIM_NATIVE", DEFAULT_NATIVE)).resolve()
    if not native.is_file():
        parser.error(f"GrhSIM emitter missing at {native}. Run make build_hdlbits_grhsim.")
    output = args.out_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result = subprocess.run([native, dut, output, args.waveform, args.perf], check=False)
    if result.returncode:
        return result.returncode
    write_header_alias(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
