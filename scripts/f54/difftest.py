"""Build and audit the F54 SimTop-shaped difftest link fixture."""

import argparse
import hashlib
import json
import re
from pathlib import Path


DIFF_DECL = re.compile(r'extern "C" void (v_difftest_\w+)\s*\((.*?)\);', re.S)
SV_DECL = re.compile(r'(import "DPI-C" function \w+(?: unsigned)?\s+(\w+)\s*\((.*?)\);)', re.S)
SV_ARG = re.compile(r'(input|output)\s+(bit|byte|shortint|int|longint)(?:\s+unsigned)?\s+(\w+)')
SV_WIDTH = {"bit": 1, "byte": 8, "shortint": 16, "int": 32, "longint": 64}
DEVICES = ("difftest_ram_read", "difftest_ram_write", "flash_read", "sd_setaddr", "sd_read", "jtag_tick")
PACKED = ("r05_packed_bit", "r05_packed_logic")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def split_args(args):
    return [arg.strip() for arg in args.split(",") if arg.strip()]


def diff_imports(frozen):
    rtl = frozen / "rtl-build/rtl"
    frozen_header = frozen / "harness-inputs/generated-src/difftest-dpic.h"
    frozen_cpp = frozen_header.with_suffix(".cpp")
    for path in [frozen_header, frozen_cpp]:
        if path.read_bytes() != (frozen / "generated-src/grh" / path.name).read_bytes():
            raise ValueError(f"Frozen GRH and harness disagree for {path.name}")
    host = dict(DIFF_DECL.findall(frozen_header.read_text()))
    imports = {}
    for source in sorted(rtl.glob("DiffExt*.v")):
        for declaration, name, args in SV_DECL.findall(source.read_text()):
            if name in imports:
                raise ValueError(f"Duplicate frozen DPI import {name}")
            imports[name] = (declaration, split_args(args))
    if len(host) != 27 or host.keys() != imports.keys():
        raise ValueError(f"Frozen SV and C function sets differ: {host.keys() ^ imports.keys()}")
    return host, imports


def generate(frozen, difftest, fixtures, output):
    host, imports = diff_imports(frozen)
    rtl = frozen / "rtl-build/rtl"
    devices = {}
    for path in [rtl / "Mem1R1WHelper.v", rtl / "FlashHelper.v",
                 difftest / "src/test/vsrc/common/SimJTAG.v"]:
        for declaration, name, args in SV_DECL.findall(path.read_text()):
            if name in DEVICES:
                devices[name] = declaration
    if devices.keys() != set(DEVICES) - {"sd_setaddr", "sd_read"}:
        raise ValueError("Frozen device declarations did not match the fixture")

    calls = []
    for name, (_, args) in imports.items():
        values = []
        for arg in args:
            match = SV_ARG.fullmatch(arg)
            if match is None or match[1] != "input":
                raise ValueError(f"Unexpected frozen parameter for {name}: {arg}")
            width = SV_WIDTH[match[2]]
            parameter = match[3]
            if parameter.endswith(("coreid", "index")):
                value = 0
            else:
                value = (1 << (width - 1)) | (0x35 & ((1 << width) - 1))
            values.append(f"{width}'h{value:x}")
        calls.append(f"    {name}({', '.join(values)});")

    top = (fixtures / "difftest_simtop.sv").read_text().replace("    /* DIFFTEST_CALLS */", "\n".join(calls))
    output.mkdir(parents=True, exist_ok=True)
    declarations = [value[0] for value in imports.values()] + list(devices.values())
    declarations += [(rtl / "SDCardHelper.v").read_text()]
    (output / "SimTop.sv").write_text("\n".join([*declarations, top]))
    (output / "sd.img").write_bytes(bytes.fromhex("78563412 efcdab89 0df0adba"))
    (output / "fixture-inputs.json").write_text(json.dumps({
        "frozen_dpic_h_sha256": digest(frozen / "harness-inputs/generated-src/difftest-dpic.h"),
        "frozen_dpic_cpp_sha256": digest(frozen / "harness-inputs/generated-src/difftest-dpic.cpp"),
        "frozen_harness_identity_sha256": digest(frozen / "harness-inputs/build-identity.json"),
        "real_driver_h_sha256": digest(difftest / "src/test/csrc/grhsim/grhsim.h"),
        "real_driver_cpp_sha256": digest(difftest / "src/test/csrc/grhsim/grhsim.cpp"),
        "frozen_sd_helper_sha256": digest(rtl / "SDCardHelper.v"),
    }, indent=2) + "\n")


def audit(frozen, output):
    host, imports = diff_imports(frozen)
    model = output / "model"
    declared = {}
    for path in sorted(model.glob("*.hpp")):
        for line in path.read_text().splitlines():
            match = re.fullmatch(r'extern "C" (.+?) (\w+)\((.*?)\);', line)
            if match:
                returned, name, args = match.groups()
                signature = (returned, args)
                if name in declared and declared[name] != signature:
                    raise ValueError(f"Conflicting generated DPI declarations for {name}")
                declared[name] = signature
    if declared.keys() != host.keys() | set(DEVICES) | set(PACKED):
        raise ValueError(f"Generated DPI function-set mismatch: {declared.keys() ^ (host.keys() | set(DEVICES) | set(PACKED))}")

    includes = ['#include "simulator.h"', '#include "difftest-dpic.h"', '#include "ram.h"',
                '#include "flash.h"', '#include "sdcard.h"', '#include "SimJTAG.h"',
                '#include "difftest_packed.h"']
    prototypes = [f'extern "C" {ret} {name}({args});' for name, (ret, args) in sorted(declared.items())]
    # Compile all generated declarations in the same TU as the host headers.
    (output / "abi_check.cpp").write_text("\n".join([*includes, "", *prototypes, ""]))

    width_counts = []
    for name in sorted(host):
        returned, args = declared[name]
        expected = [arg.split()[0] for arg in split_args(host[name])]
        actual = [arg.removeprefix("std::") for arg in split_args(args)]
        if returned != "void" or actual != expected:
            raise ValueError(f"{name}: host void({', '.join(expected)}), emitted {returned}({args})")
        signed = sum(" unsigned " not in arg and SV_ARG.fullmatch(arg)[2] != "bit"
                     for arg in imports[name][1])
        width_counts.append((name, len(actual), *(actual.count(f"uint{width}_t")
                            for width in (8, 16, 32, 64)), signed, f"{returned}({args})"))
    (output / "difftest-abi.tsv").write_text(
        "name\targs\tu8\tu16\tu32\tu64\tsigned_sv_args\tgenerated_signature\n" +
        "".join("\t".join(map(str, row)) + "\n" for row in width_counts))
    (output / "device-abi.tsv").write_text("name\tgenerated_signature\n" +
        "".join(f"{name}\t{declared[name][0]}({declared[name][1]})\n" for name in (*DEVICES, *PACKED)))
    print(f"Audited {len(host)} frozen difftest declarations, {len(DEVICES)} devices and {len(PACKED)} packed probes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("generate", "audit"))
    parser.add_argument("--frozen", type=Path, required=True)
    parser.add_argument("--difftest", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "generate":
        generate(args.frozen, args.difftest, args.fixtures, args.output)
    else:
        audit(args.frozen, args.output)


if __name__ == "__main__":
    main()
