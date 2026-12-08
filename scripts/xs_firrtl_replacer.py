#!/usr/bin/env python3
"""Capture AheadBtbReplacer inputs, GRH port geometry, and reference evidence."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import shutil
import struct
import subprocess

from artifact_identity import capture_identity, file_identity, generated_identity, write_identity
from xs_firrtl_compare import ROOT, generate as capture_component, packed_words, word_layout, words_in

TOP = "AheadBtbReplacer"
INPUT_WIDTHS = [("clock", 1), ("reset", 1), ("io_readValid", 1),
                ("io_readSetIdx", 5), *[(f"io_readWayMask_{i}", 1) for i in range(8)],
                ("io_writeValid", 1), ("io_writeSetIdx", 5),
                ("io_writeWayIdx", 3), ("io_replaceSetIdx", 5)]


def touch(state, way):
    """Point each node on the accessed leaf's path toward its sibling subtree.

    Nodes use the RTL's postorder numbering, with bit 6 at the root. This
    iterative interval walk is independent of the RTL's recursive bit slices.
    """
    low, size, node = 0, 8, 6
    while size > 1:
        half = size // 2
        upper = way >= low + half
        state = (state & ~(1 << node)) | (int(not upper) << node)
        if upper:
            low += half
            node -= 1
        else:
            node -= half
        size = half
    return state

def victim(state):
    low, size, node = 0, 8, 6
    while size > 1:
        half = size // 2
        if state & (1 << node):
            low += half
            node -= 1
        else:
            node -= half
        size = half
    return low

def update(states, values):
    if values["reset"]:
        states[:] = [0] * 32
        return
    read_set, write_set = values["io_readSetIdx"], values["io_writeSetIdx"]
    if values["io_readValid"] and not (values["io_writeValid"] and read_set == write_set):
        state = states[read_set]
        for way in range(8):
            if values[f"io_readWayMask_{way}"]:
                state = touch(state, way)
        states[read_set] = state
    if values["io_writeValid"]:
        states[write_set] = touch(states[write_set], values["io_writeWayIdx"])

def operations():
    """Yield directed traffic; scans observe every set between each mask sweep."""
    def op(kind, set_idx=0, mask=0, way=0, write_set=None, valid=1):
        return {"kind": kind, "reset": int(kind == "reset"),
                "io_readValid": int(kind in ("read", "same", "different", "invalid") and valid),
                "io_readSetIdx": set_idx, "io_readWayMask": mask,
                "io_writeValid": int(kind in ("write", "same", "different", "check")),
                "io_writeSetIdx": set_idx if write_set is None else write_set,
                "io_writeWayIdx": way, "io_replaceSetIdx": set_idx}

    for _ in range(4):
        yield op("reset")
    for set_idx in range(32):
        yield op("scan", set_idx)
    for kind in ("read", "same", "different", "invalid"):
        for set_idx in range(32):
            for mask in range(256):
                for way in (range(8) if kind in ("same", "different") else (0,)):
                    write_set = (set_idx + way + 1) % 32 if kind == "different" else set_idx
                    yield op(kind, set_idx, mask, way, write_set, valid=kind != "invalid")
                    if kind == "different":
                        # Observe the independently updated write set as well.
                        yield op("scan", write_set)
                if kind in ("read", "invalid"):
                    # Trigger the unmodified duplicate-state assertion after
                    # every mask, without changing the observed read set.
                    yield op("check", set_idx, way=mask % 8, write_set=(set_idx + 1) % 32)
            for observed in range(32):
                yield op("scan", observed)
    for set_idx in range(32):
        for way in range(8):
            yield op("write", set_idx, way=way)
    rng = random.Random(0xAB7BF10)
    for _ in range(8192):
        set_idx, write_set = rng.randrange(32), rng.randrange(32)
        kind = rng.choice(("read", "write", "same", "different", "invalid", "scan"))
        if kind == "same":
            write_set = set_idx
        if kind == "different" and write_set == set_idx:
            write_set = (write_set + 1) % 32
        yield op(kind, set_idx, rng.randrange(256), rng.randrange(8), write_set,
                 valid=kind != "invalid")
    for set_idx in range(32):
        yield op("check", set_idx, way=set_idx % 8)

def stimulus(args, layout, selected_ops=None):
    work = args.output
    states, coverage, state_values, victim_values = [0] * 32, Counter(), set(), set()
    ops = list(operations()) if selected_ops is None else selected_ops
    in_record = struct.Struct(f"<{words_in(layout['inputs'])}Q")
    with (work / "inputs.bin").open("wb") as source, (work / "expected.bin").open("wb") as expected:
        source.write(struct.pack("<8sQII", b"FirXio01", len(ops) * 2,
                                 words_in(layout["inputs"]), words_in(layout["outputs"])))
        for cycle, operation in enumerate(ops):
            values = dict(operation)
            mask = values.pop("io_readWayMask")
            for way in range(8):
                values[f"io_readWayMask_{way}"] = (mask >> way) & 1
            coverage[values["kind"]] += 1
            coverage["zero_mask_read"] += bool(values["io_readValid"] and not mask)
            coverage["multiple_mask_read"] += bool(values["io_readValid"] and mask.bit_count() > 1)
            for clock in (0, 1):
                values["clock"] = clock
                source.write(in_record.pack(*packed_words(layout["inputs"], values)))
                # All state starts under source reset. Both clock levels are
                # fully checked, including reset, with no comparison masks.
                if values["reset"] or clock:
                    update(states, values)
                selected = states[values["io_replaceSetIdx"]]
                state_values.add(selected)
                result = victim(selected)
                victim_values.add(result)
                expected.write(struct.pack("<Q", result))
    write_identity(work / "stimulus-identity.json", {
        "cycles": len(ops), "records": len(ops) * 2, "seed": "0xAB7BF10",
        "coverage": dict(coverage), "observed_plru_states": sorted(state_values),
        "observed_victims": sorted(victim_values), "sets": 32,
        "directed": ({"read_set_mask_combinations": 32 * 256,
                     "same_set_mask_way_combinations": 32 * 256 * 8,
                     "different_set_mask_way_combinations": 32 * 256 * 8,
                     "invalid_read_set_mask_combinations": 32 * 256} if selected_ops is None else {"minimal_original_module": ops}),
        "observations": "Tree-PLRU victim at both clock levels",
        "inputs": file_identity(work / "inputs.bin"), "scoreboard": file_identity(work / "expected.bin")})

def minimal(args):
    work = args.output / "minimal"
    work.mkdir(parents=True, exist_ok=True)
    layout = {"inputs": word_layout(INPUT_WIDTHS), "outputs": word_layout([("io_victimWayIdx", 3)])}
    (work / "layout.json").write_text(json.dumps(layout, indent=2) + "\n")
    def op(kind, reset=0, read=0, mask=0, write=0, write_set=9, way=0):
        return {"kind": kind, "reset": reset, "io_readValid": read,
                "io_readSetIdx": 9, "io_readWayMask": mask, "io_writeValid": write,
                "io_writeSetIdx": write_set, "io_writeWayIdx": way, "io_replaceSetIdx": 9}
    ops = [op("reset", reset=1), op("reset", reset=1),
           op("write", write=1, way=6), op("write", write=1, way=4),
           op("different", read=1, mask=4, write=1, write_set=10, way=0),
           op("check", write=1, write_set=11, way=1)]
    stimulus(argparse.Namespace(output=work), layout, ops)
    (work / "operations.json").write_text(json.dumps(ops, indent=2) + "\n")


def reference_identity(args):
    """Record the frozen RTL, current harness/macros and tools before a build."""
    files = {"firrtl": args.firrtl, "filelist": args.sv_dir / "filelist.f"}
    for name in files["filelist"].read_text().splitlines():
        if name.strip():
            files[f"rtl/{name}"] = args.sv_dir / name
    difftest = ROOT / "testcase/xiangshan/difftest"
    roots = [difftest / "src/test", difftest / "config", *args.include_dir]
    for directory in roots:
        for path in sorted(directory.rglob("*")):
            if path.is_file() and path.suffix in (".v", ".sv", ".svh", ".cpp", ".h", ".hpp"):
                files[str(path.relative_to(ROOT))] = path
    for path in [difftest / "Makefile", *difftest.glob("*.mk")]:
        files[str(path.relative_to(ROOT))] = path
    for name in ("coremark-2-iteration.bin", "riscv64-nemu-interpreter-so"):
        files[name] = ROOT / "testcase/xiangshan/ready-to-run" / name
    tools = {}
    for name in ("verilator", "verilator_bin", "clang", "clang++", "make"):
        path = shutil.which(name)
        if path:
            tools[name] = {**file_identity(path),
                "version": subprocess.check_output([path, "--version"], text=True).splitlines()[0]}
    identity = capture_identity("xs-firrtl-original-sv-reference-noopt", inputs=files,
        configuration={"top": "SimTop", "rtl": args.sv_dir, "build": args.output,
                       "EMU_OPTIMIZE": "-O0", "XS_SIM_VFLAGS": (args.reference_vflags or "+define+DIFFTEST") +
                           (f" --language {args.reference_language}" if args.reference_language else ""),
                       "EMU_RANDOMIZE": 0, "XS_ZERO_INIT": 0, "NUM_CORES": 1,
                       "EMU_THREADS": 2, "VM_BUILD_JOBS": 4, "XS_WAVEFORM": 0,
                       "assertions": "--assert; original xs_assert_v2 DPI; no SYNTHESIS/TB_NO_DPIC/STOP_COND override",
                       "runtime": "fixed 100000 cycles with original CoreMark and NEMU"})
    identity["tools"] = tools
    identity["source_scope"] = "all frozen filelist RTL; actual common/generated SV, macros, harness C++/headers and difftest Makefiles"
    write_identity(args.output / "reference-input-identity.json", identity)
    print(f"reference identity: {len(files)} input files; {args.output / 'reference-input-identity.json'}", flush=True)

def reference_result(args):
    work = args.output
    identity = json.loads((work / "reference-input-identity.json").read_text())
    changed, controls = [], {}
    for name, original in identity["inputs"].items():
        current = file_identity(original["path"])
        is_control = Path(original["path"]).name == "Makefile" or Path(original["path"]).suffix == ".mk"
        if is_control:
            controls[name] = {"before": original, "after": current,
                              "changed": current["sha256"] != original["sha256"]}
        elif current["sha256"] != original["sha256"]:
            changed.append(name)
    root_before = identity["sources"]["files_sha256"]["Makefile"]
    root_after = file_identity(ROOT / "Makefile")
    controls["root/Makefile"] = {"before": {"sha256": root_before}, "after": root_after,
        "changed": root_before != root_after["sha256"],
        "authorized_changes": "reference pipefail and native harness/default-freshness/test rules; actual hardware and compiler flags are bound by input identities and build logs"}
    generated = work / "verilator-compile"
    result = {"kind": "xs-firrtl-original-sv-reference-noopt-result",
              "inputs": file_identity(work / "reference-input-identity.json"),
              "changed_hardware_harness_inputs": changed, "build_controls": controls,
              "binary": file_identity(work / "emu"),
              "generated_sources": generated_identity(generated),
              "build_records": {name: file_identity(generated / name) for name in
                  ("VSimTop.mk", "VSimTop__verFiles.dat", "VSimTop__ver.d") if (generated / name).exists()},
              "logs": {path.name: file_identity(path) for path in work.glob("*.log")},
              "runtime_result": "read the fixed-cycle NEMU run log; artifact capture alone does not imply pass"}
    write_identity(work / "reference-output-identity.json", result)
    if changed:
        raise RuntimeError(f"reference build inputs changed: {changed}")
    print(f"reference artifact identity: {result['binary']['sha256']}; hardware/harness/CoreMark/NEMU inputs unchanged; build controls recorded separately", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "minimal", "reference-identity", "reference-result"))
    parser.add_argument("--firrtl", type=Path, default=ROOT / "ptmp/xs/rtl/rtl/SimTop.fir")
    parser.add_argument("--sv-dir", type=Path, default=ROOT / "ptmp/xs/rtl/rtl")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--include-dir", action="append", default=[], type=Path)
    parser.add_argument("--sources-manifest", type=Path)
    parser.add_argument("--dump-pre-simplify", action="store_true")
    parser.add_argument("--reference-language")
    parser.add_argument("--reference-vflags")
    args = parser.parse_args()
    args.firrtl, args.sv_dir, args.output = args.firrtl.resolve(), args.sv_dir.resolve(), args.output.resolve()
    if args.action == "generate":
        capture_component(args, TOP, work=args.output)
    else:
        {"minimal": minimal, "reference-identity": reference_identity,
         "reference-result": reference_result}[args.action](args)


if __name__ == "__main__":
    main()
