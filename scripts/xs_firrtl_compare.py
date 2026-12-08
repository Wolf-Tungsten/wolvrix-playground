#!/usr/bin/env python3
"""Capture XiangShan component GRH and compare FIRRTL and SV port geometry."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
from itertools import product
import json
from pathlib import Path
import re
import struct
import sys
import tempfile
from types import SimpleNamespace

import wolvrix

from artifact_identity import capture_identity, file_identity, write_identity
from xs_grh import GRH_PIPELINE, checked, firrtl_canonical_pipeline, store_checkpoint, timed
from xs_firrtl_inputs import create_manifest, normalize_manifest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "testcase/xs-components/scripts"))
# Reuse only ABI parsers. The old ROB benchmark's exclusions and assertion
# stubs are deliberately outside this workflow.
from gen_rob_bench import (element_name, find_positions, norm_name,
                           parse_sv_ports, sv_port_leaves)

MEMORY = "sram_array_1p128x138m69s1h0l1b_icache_meta"
LAYERS = ["Verification.Assert", "Verification.Assume", "Verification.Cover"]

# Frozen firtool removed this unused module output, but retained its exact
# expression as the data input of this register. Expose that existing value;
# do not reconstruct the expression or alter any state/effect.
SV_OBSERVATIONS = {"Rob": [{
    "firrtl_port": "io__DOT__isVsetFlushPipe", "reg_symbol": "isVsetFlushPipeReg",
    "sv_port": "f10_observe_isVsetFlushPipe", "width": 1,
    "equivalence": "FIRRTL io.isVsetFlushPipe and isVsetFlushPipeReg nextValue both connect to isVsetFlushPipe = rawInfo[0].commit_w & deqHasFlushed & exceptionGen.io.state.bits.isVset; frozen SV register nextValue is _GEN_455.commit_w & deqHasFlushed & _exceptionGen_io_state.bits.isVset",
    "firrtl_statements": [
        "node _isVsetFlushPipe_T = and(rawInfo[0].commit_w, deqHasFlushed)",
        "node isVsetFlushPipe = and(_isVsetFlushPipe_T, exceptionGen.io.state.bits.isVset)",
        "connect isVsetFlushPipeReg, isVsetFlushPipe",
        "connect io.isVsetFlushPipe, isVsetFlushPipe"],
    "sv_statement": "isVsetFlushPipeReg <= _GEN_455.commit_w & deqHasFlushed & _exceptionGen_io_state.bits.isVset;",
}]}


def firrtl_abi_name(member):
    # Frozen SV preserves this field as attribute_0; source FIRRTL uses
    # attribute. Use the SV spelling when matching logical leaf names.
    return norm_name(member.replace("__DOT__attribute__DOT__", "__DOT__attribute_0__DOT__"))

def observation_source_evidence(firrtl, sv, top, specifications):
    expected = {statement: [] for spec in specifications for statement in spec["firrtl_statements"]}
    module = re.compile(rf"^  (?:public )?module {re.escape(top)} :")
    selected = False
    with firrtl.open() as stream:
        for number, line in enumerate(stream, 1):
            if not selected:
                selected = bool(module.match(line))
                continue
            if re.match(r"^  (?:public )?(?:ext)?module ", line):
                break
            statement = line.split(" @[", 1)[0].strip()
            if statement in expected and line.startswith("    " + statement):
                expected[statement].append({"line": number, "source": line.rstrip()})
    if any(len(matches) != 1 for matches in expected.values()):
        raise ValueError(f"FIRRTL observation source evidence changed: {expected}")
    registers = {spec["reg_symbol"]: spec for spec in specifications}
    assignments = {symbol: [] for symbol in registers}
    with sv.open() as stream:
        lines = iter(enumerate(stream, 1))
        for number, line in lines:
            symbol = next((name for name in registers if re.search(rf"\b{re.escape(name)}\s*<=", line)), None)
            if symbol is None:
                continue
            snippet = line
            for _ in range(8):
                if ";" in snippet:
                    break
                snippet += next(lines)[1]
            if "".join(snippet.split()) != "".join(registers[symbol]["sv_statement"].split()):
                raise ValueError(f"SV observation source expression changed: {snippet}")
            assignments[symbol].append({"line": number, "source": snippet.rstrip()})
    if any(len(matches) != 1 for matches in assignments.values()):
        raise ValueError(f"SV observation requires one matching assignment: {assignments}")
    return {"firrtl": expected, "sv": assignments}


def observe_register_data_checkpoint(source, destination, specifications, *, top):
    """Add output views of existing scalar register nextValue operands only.

    grh.registerWritePort operands are [updateCond, nextValue, events...]. The
    checkpoint is streamed so the large ROB graph need not be duplicated in
    Python. Every operation, state declaration and existing port stays intact.
    """
    if source.resolve() == destination.resolve():
        raise ValueError("observation checkpoint must preserve its source")
    matches = {spec["reg_symbol"]: [] for spec in specifications}
    selected_graph = False
    with source.open() as stream:
        for line in stream:
            symbol = graph_symbol(line)
            if symbol is not None:
                selected_graph = symbol == top
            if not selected_graph or '"kind": "grh.registerWritePort"' not in line:
                continue
            op = json.loads(line.strip().removesuffix(","))
            symbol = op.get("attrs", {}).get("regSymbol", {}).get("v")
            if symbol in matches:
                matches[symbol].append(op)
    observations = []
    for spec in specifications:
        writes = matches[spec["reg_symbol"]]
        if len(writes) != 1:
            raise ValueError(f"observation requires one register write: {spec['reg_symbol']}: {len(writes)}")
        write = writes[0]
        if len(write["in"]) != 3 or write["attrs"].get("eventEdge", {}).get("vs") != ["posedge"]:
            raise ValueError(f"observation requires a single posedge write: {write}")
        observations.append({**spec, "write_operation": write,
                             "source_value": write["in"][1], "operand_index": 1})
    selected = {item["source_value"]: item for item in observations}
    if len(selected) != len(observations):
        raise ValueError("observation values must be distinct")
    changed, output_lists, in_ports = set(), 0, False
    selected_graph = False
    output = tempfile.NamedTemporaryFile(mode="w", dir=destination.parent, prefix=f".{destination.name}.",
                                         suffix=".pending", delete=False)
    pending = Path(output.name)
    try:
        with output, source.open() as stream:
            for line in stream:
                symbol = graph_symbol(line)
                if symbol is not None:
                    selected_graph = symbol == top
                    in_ports = False
                if not selected_graph:
                    output.write(line)
                    continue
                if line.startswith('      "ports": {'):
                    in_ports = True
                if in_ports and line.startswith('        "out": ['):
                    if line.strip() != '"out": [':
                        raise ValueError("observation requires a nonempty output port list")
                    output_lists += 1
                    output.write(line)
                    for item in observations:
                        output.write("          " + json.dumps({"name": item["sv_port"],
                            "val": item["source_value"]}) + ",\n")
                    continue
                if line.startswith('        {"id":') and '"kind":' not in line:
                    value = json.loads(line.strip().removesuffix(","))
                    if value["id"] in selected:
                        item = selected[value["id"]]
                        if (value["w"] != item["width"] or value.get("shape") or
                                value["in"] or value["out"] or value.get("inout")):
                            raise ValueError(f"incompatible observation value: {value}")
                        item["source_geometry"] = dict(value)
                        value["out"] = True
                        output.write("        " + json.dumps(value) + ("," if line.rstrip().endswith(",") else "") + "\n")
                        changed.add(value["id"])
                        continue
                output.write(line)
        if changed != set(selected) or output_lists != 1:
            raise ValueError(f"incomplete observation adapter: values={changed}, output_lists={output_lists}")
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
    return {"source_checkpoint": file_identity(source), "adapted_checkpoint": file_identity(destination),
            "observations": observations,
            "mutation": "existing nextValue value out flag plus output port entry only; all operations and existing ports preserved"}


def observe_sv(args, top):
    work = args.output / top
    specifications = SV_OBSERVATIONS.get(top, [])
    if not specifications:
        raise ValueError(f"no audited SV observation specification for {top}")
    source = work / "sv-base.json"
    adapted = work / "sv-observed-base.json"
    evidence = observation_source_evidence(args.firrtl, args.sv_dir / f"{top}.sv", top, specifications)
    report = observe_register_data_checkpoint(source, adapted, specifications, top=top)
    report["source_evidence"] = evidence
    report["firrtl"] = file_identity(args.firrtl)
    report["sv"] = file_identity(args.sv_dir / f"{top}.sv")
    with wolvrix.Session() as session:
        checked(session.read_json_file(str(adapted)), "load SV observation")
        checked(session.run_pass("grh.verify", design="design.main"), "verify SV observation")
    write_identity(work / "sv-observation.json", report)


def audit_retained_inputs(args, top, ports, extras):
    """Require source context evidence for every live input absent from SV."""
    expected, data_targets, rows = {}, {}, []

    def require(module, statement):
        expected.setdefault(module, {}).setdefault(statement, [])

    def track_data(module, path):
        data_targets.setdefault(module, set()).add(path)

    for extra in extras:
        port = ports[extra["name"]]
        users = len(port.get("users", []))
        row = {**extra, "source_user_count": users, "initialized_value": 0}
        if not users:
            row["policy"] = "unused in ordinary optimized native graph"
        else:
            match = re.fullmatch(r"io__DOT__exuWriteback__DOT__(\d+)__DOT__bits__DOT__data", extra["name"])
            if top != "Rob" or not match or extra["width"] != 64 or extra["shape"] or extra["matched"]:
                raise ValueError(f"live unmatched FIRRTL input requires source context proof: {extra}")
            lane = match[1]
            field = f"`{lane}`"
            require("WbDataPath", f"connect io.toCtrlBlock.writeback.{field}.bits.data, UInt<64>(0h0)")
            require("Region", "inst intWBDataPath of WbDataPath")
            require("Region", f"connect io.wbDataPathToCtrlBlock.writeback.{field}, intWBDataPath.io.toCtrlBlock.writeback.{field}")
            require("BackendInlined", "inst intRegion of Region")
            require("BackendInlined", "inst ctrlBlock of CtrlBlock")
            require("BackendInlined", f"connect ctrlBlock.io.fromWB.wbData.{field}.bits.data, intRegion.io.wbDataPathToCtrlBlock.writeback.{field}.bits.data")
            require("CtrlBlock", f"connect delayedNotFlushedWriteBack_delayed_bits_r_{lane}, io.fromWB.wbData.{field}.bits")
            require("CtrlBlock", f"connect delayedNotFlushedWriteBack_{lane}.bits, delayedNotFlushedWriteBack_delayed_bits_r_{lane}")
            require("CtrlBlock", f"connect delayedWriteBack.{field}.bits.data, delayedNotFlushedWriteBack_{lane}.bits.data")
            require("CtrlBlock", f"connect rob.io.exuWriteback.{field}.bits.data, delayedWriteBack.{field}.bits.data")
            track_data("WbDataPath", f"io.toCtrlBlock.writeback.{field}.bits.data")
            track_data("Region", f"io.wbDataPathToCtrlBlock.writeback.{field}.bits.data")
            track_data("BackendInlined", f"ctrlBlock.io.fromWB.wbData.{field}.bits.data")
            for path in (f"delayedNotFlushedWriteBack_delayed_bits_r_{lane}.data",
                         f"delayedNotFlushedWriteBack_{lane}.bits.data",
                         f"delayedWriteBack.{field}.bits.data", f"rob.io.exuWriteback.{field}.bits.data"):
                track_data("CtrlBlock", path)
            row.update(policy="whole-design source context constant", source_constant="UInt<64>(0h0)", lane=int(lane))
        rows.append(row)
    if expected:
        module = None
        with args.firrtl.open() as source:
            for number, line in enumerate(source, 1):
                match = re.match(r"^  (?:public )?(?:ext)?module (\S+) :", line)
                if match:
                    module = match[1]
                if module not in expected:
                    continue
                statement = line.split(" @[", 1)[0].strip()
                if statement.startswith("connect "):
                    destination = statement.removeprefix("connect ").split(",", 1)[0]
                    if any(target == destination or target.startswith(destination + ".")
                           or destination.startswith(target + ".") for target in data_targets[module]):
                        if statement not in expected[module]:
                            raise ValueError(f"retained input data path has another assignment: {module}:{number}: {statement}")
                if statement in expected[module]:
                    expected[module][statement].append({"line": number, "source": line.rstrip()})
        missing = {f"{module}: {statement}": len(matches)
                   for module, statements in expected.items() for statement, matches in statements.items()
                   if len(matches) != 1}
        if missing:
            raise ValueError(f"retained input source context proof changed: {missing}")
    return {"firrtl": file_identity(args.firrtl), "inputs": rows,
            "source_evidence": expected,
            "source_context": "Clocked input delays receive the upstream zero data.",
            "unused_inputs": sum(row["source_user_count"] == 0 for row in rows),
            "context_constant_inputs": sum(row["source_user_count"] != 0 for row in rows)}

def retained_input_audit(args, top):
    work = args.output / top
    mapping = json.loads((work / "bindings.json").read_text())
    ports = port_values(work / "firrtl-base.json", top)
    report = audit_retained_inputs(args, top, ports, mapping["retained_extra_inputs"])
    report["source_checkpoint"] = file_identity(work / "firrtl-base.json")
    write_identity(work / "retained-input-audit.json", report)


def rob_trace_activity(args):
    """Inspect the captured trace before paying for the real component build."""
    layout = json.loads(args.rob_layout.read_text())
    groups = {
        "enqueue": [1 + row["offset"] for row in layout["inputs"]
                    if re.fullmatch(r"io_enq_req_\d+_valid", row["name"])],
        "writeback": [1 + row["offset"] for row in layout["inputs"]
                      if re.fullmatch(r"io_writeback_\d+_valid", row["name"])],
        "commit": [1 + layout["in_words"] + row["offset"] for row in layout["outputs"]
                   if re.fullmatch(r"io_commits_commitValid_\d+", row["name"])],
    }
    counts, first = Counter(), {}
    with args.rob_trace.open("rb") as trace:
        magic, records, ins, outs = struct.unpack("<8sQII", trace.read(24))
        if magic != b"RobTrc01" or args.cycles > records or (ins, outs) != (
                layout["in_words"], layout["out_words"]):
            raise ValueError("invalid or insufficient original ROB trace")
        record = struct.Struct(f"<{1 + ins + outs}Q")
        for cycle in range(args.cycles):
            values = record.unpack(trace.read(record.size))
            for name, indices in groups.items():
                active = sum(bool(values[i]) for i in indices)
                counts[name] += active
                if active and name not in first:
                    first[name] = cycle
    result = {"cycles": args.cycles, "valid_lanes": dict(counts), "first_cycle": first}
    print(json.dumps(result, sort_keys=True), flush=True)
    return result


def sv_closure(directory, top):
    pending, paths = [top], {}
    instances = re.compile(r"^  ([A-Za-z_][\w$]*)\s+[A-Za-z_][\w$]*\s*\(", re.MULTILINE)
    while pending:
        name = pending.pop()
        if name in paths:
            continue
        path = directory / f"{name}.sv"
        text = path.read_text()
        if not re.search(rf"^module\s+{re.escape(name)}\s*\(", text, re.MULTILINE):
            raise ValueError(f"not a split module source: {path}")
        paths[name] = path
        pending.extend(instances.findall(text))
    return [paths[name] for name in sorted(paths)]


def graph_symbol(line):
    prefix = '      "symbol": '
    if line.startswith(prefix):
        return json.loads(line.removeprefix(prefix).strip().removesuffix(","))
    return None


def port_values(path, top):
    """Read graph-local port geometry from a pretty-compact GRH checkpoint."""
    values, ports = {}, []
    selected, in_ports, direction = False, False, None
    with path.open() as stream:
        for line in stream:
            symbol = graph_symbol(line)
            if symbol is not None:
                selected = symbol == top
            if not selected:
                continue
            if line.startswith('        {"id":') and any(
                    f'"{flag}": true' in line for flag in ("in", "out", "inout")):
                value = json.loads(line.strip().removesuffix(","))
                values[value["id"]] = value
            if line.startswith('      "ports": {'):
                in_ports = True
            elif in_ports and line.startswith('      },'):
                break
            elif in_ports and re.match(r'^        "(?:in|out|inout)":', line):
                direction = line.split('"')[1]
            elif in_ports and line.startswith('          {"name":'):
                ports.append((direction, json.loads(line.strip().removesuffix(","))))
    if not in_ports:
        raise ValueError(f"no port inventory for graph {top}: {path}")
    # A shared value may drive multiple ABI names with different directions.
    result = {}
    for direction, port in ports:
        value = values[port["in"] if direction == "inout" else port["val"]]
        result[port["name"]] = {**value, "sym": port["name"], "value_symbol": value.get("sym"),
                                **{flag: flag == direction for flag in ("in", "out", "inout")}}
    return result


def canonical_leaves(args, top, fir_ports):
    path = args.sv_dir / f"{top}.sv"
    ports = parse_sv_ports(path, top)
    leaves = {}
    fir_by_name = {firrtl_abi_name(name): value for name, value in fir_ports.items()}
    for name, values in sv_port_leaves(path, top).items():
        for leaf in values:
            geometry = fir_by_name.get(norm_name(leaf.member_name))
            shape = geometry.get("shape", []) if geometry else []
            rows = 1
            for extent in shape:
                rows *= extent
            bool_vector = (geometry and shape and geometry["w"] == rows and
                           len(shape) == len(leaf.row_indices) + 1 and shape[-1] == leaf.width)
            if bool_vector:
                for i in range(leaf.width):
                    item = replace(leaf, name_parts=leaf.name_parts + (str(i),),
                        width=1, offset=leaf.offset + i,
                        member_bit_offset=i, member_row_indices=leaf.row_indices)
                    leaves[item.logical_name] = (ports[name].direction, item)
            else:
                leaves[leaf.logical_name] = (ports[name].direction, leaf)
    observation_path = args.output / top / "sv-observation.json"
    if observation_path.exists():
        report = json.loads(observation_path.read_text())
        for item in report["observations"]:
            name = firrtl_abi_name(item["firrtl_port"])
            if name in leaves:
                raise ValueError(f"SV observation collides with an existing port: {name}")
            leaves[name] = ("output", SimpleNamespace(width=item["width"], member_name=item["sv_port"],
                row_indices=(), member_row_indices=None, member_bit_offset=0, sv_internal=True))
    # firtool resolves passive probes through hierarchical references and can
    # remove their module ports. Include those views in the FIRRTL ABI.
    module = re.compile(rf"^  (?:public )?module {re.escape(top)} :")
    probes, selected = set(), False
    with args.firrtl.open() as stream:
        for line in stream:
            if not selected:
                selected = bool(module.match(line))
                continue
            if not line.strip():
                break
            match = re.match(r"^    output (\w+) : (?:RW)?Probe<", line)
            if match:
                probes.add(match[1])
    for member, value in fir_ports.items():
        if member.split("__DOT__")[0] not in probes or norm_name(member) in leaves:
            continue
        shape = value.get("shape", ())
        indices = list(product(*(range(d) for d in shape))) if shape else [()]
        for idx in indices:
            name = "_".join([norm_name(member), *map(str, idx)])
            if name not in leaves:
                leaves[name] = ("probe", SimpleNamespace(width=value["w"] // len(indices)))
    return leaves


def bindings(ports, leaves):
    result, extra = {}, []
    for member, value in ports.items():
        shape = tuple(value.get("shape", ()))
        indices = list(product(*(range(d) for d in shape))) if shape else [()]
        comps = firrtl_abi_name(member).split("_")
        positions, count = find_positions(comps, shape, indices, set(leaves))
        if not shape:
            positions, count = (), int(firrtl_abi_name(member) in leaves)
        port_direction = next(direction for direction in ("in", "out", "inout")
                              if value.get(direction))
        port_direction = {"in": "input", "out": "output", "inout": "inout"}[port_direction]
        if count != len(indices):
            extra.append({"name": member, "direction": port_direction,
                          "width": value["w"], "shape": shape, "matched": count})
        for idx in indices:
            name = element_name(comps, positions, idx) if positions is not None else firrtl_abi_name(member)
            if name not in leaves:
                continue
            width = value["w"] // len(indices)
            direction, leaf = leaves[name]
            expected_direction = "output" if direction == "probe" else direction
            if width != leaf.width or port_direction != expected_direction:
                raise ValueError(f"incompatible port {name}: FIRRTL {width}, SV {leaf.width}")
            if name in result:
                raise ValueError(f"ambiguous FIRRTL port binding: {name}")
            result[name] = (member + "".join(f"[{i}]" for i in idx), 0, width, direction)
    unmatched_outputs = [port for port in extra if port["direction"] != "input"]
    if unmatched_outputs:
        raise ValueError(f"unmatched FIRRTL outputs: {json.dumps(unmatched_outputs, sort_keys=True)}")
    missing = set(leaves) - set(result)
    if missing:
        raise ValueError(f"unbound SV ports: {sorted(missing)}")
    return result, extra


def word_layout(leaves):
    result, offset = [], 0
    for name, width in leaves:
        words = (width + 63) // 64
        result.append({"name": name, "width": width, "words": words, "offset": offset})
        offset += words
    return result

def words_in(leaves):
    return sum(leaf["words"] for leaf in leaves)


def packed_words(leaves, values):
    return [((values.get(leaf["name"], 0) & ((1 << leaf["width"]) - 1)) >> (64 * i)) & ((1 << 64) - 1)
            for leaf in leaves for i in range(leaf["words"])]


def generate(args, top, *, work):
    work.mkdir(parents=True, exist_ok=True)
    design = "design.main"
    sv = sv_closure(args.sv_dir, top)
    sv.insert(0, ROOT / "testcase/xiangshan/difftest/src/test/vsrc/common/assert.v")
    if args.sources_manifest:
        mixed = normalize_manifest(args.sources_manifest, top=top, firrtl=args.firrtl)
    else:
        mixed = create_manifest(args.firrtl, top=top, enabled_layers=LAYERS,
            include_dirs=args.include_dir, resource_roots=args.include_dir, defines=["DIFFTEST"])
    write_identity(work / "sources.json", mixed)
    paths = {f"sv_{index}": path for index, path in enumerate(sv)}
    paths.update({f"mixed_{index}": source["path"] for index, source in enumerate(mixed["sources"])})
    identity = capture_identity("xs-firrtl-component-ingest", inputs=paths,
                                configuration={"top": top, "mixed": mixed})
    ports = {}
    for language in ("firrtl", "sv"):
        with wolvrix.Session() as session:
            session.log_level = "info"
            if language == "firrtl":
                request = {key: value for key, value in mixed.items() if key != "schema"}
                timed(f"{top} FIRRTL", lambda: session.read_sources(**request), check_diagnostics=True)
                metadata = session.graph_metadata(design=design, top=top)["metadata"]
                identity["ingest_dependencies"] = metadata.get("ingest.dependencies", [])
                pipeline = firrtl_canonical_pipeline()
            else:
                slang_args = [str(path) for path in sv] + ["--top", top, "-D", "DIFFTEST"]
                slang_args += [arg for directory in args.include_dir for arg in ("-I", str(directory))]
                timed(f"{top} SV", lambda: session.read_sv(None, slang_args=slang_args),
                      check_diagnostics=True)
                pipeline = GRH_PIPELINE
            for name, options in pipeline:
                if name == "simplify" and args.dump_pre_simplify:
                    store_checkpoint(session, work / f"{language}-pre-simplify.json", design=design, top=top)
                timed(f"{top}/{language} {name}", lambda: session.run_pass(name, design=design, **options),
                      check_diagnostics=True)
            base = work / f"{language}-base.json"
            store_checkpoint(session, base, design=design, top=top, emit_def_users=language == "firrtl")
            ports[language] = port_values(base, top)
            write_identity(work / f"{language}-ports.json", ports[language])
    write_identity(work / "identity.json", identity)
    if top in SV_OBSERVATIONS:
        observe_sv(args, top)
    leaves = canonical_leaves(args, top, ports["firrtl"])
    mapping, extras = bindings(ports["firrtl"], leaves)
    write_identity(work / "bindings.json", {"firrtl": mapping, "retained_extra_inputs": extras})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("generate", "observe-sv", "audit-inputs", "trace-activity"))
    parser.add_argument("--firrtl", required=True, type=Path)
    parser.add_argument("--sv-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--top", action="append")
    parser.add_argument("--include-dir", action="append", default=[], type=Path)
    parser.add_argument("--cycles", type=int, default=10000)
    parser.add_argument("--dump-pre-simplify", action="store_true")
    parser.add_argument("--rob-trace", type=Path, default=ROOT / "ptmp/xs-components-rob/trace/rob_trace.bin")
    parser.add_argument("--rob-layout", type=Path, default=ROOT / "ptmp/xs-components-rob/trace/layout.json")
    parser.add_argument("--sources-manifest", type=Path)
    args = parser.parse_args()
    args.firrtl, args.sv_dir, args.output = args.firrtl.resolve(), args.sv_dir.resolve(), args.output.resolve()
    if args.action == "trace-activity":
        rob_trace_activity(args)
        return
    tops = args.top or ["RenameTable", MEMORY, "Rob"]
    for top in tops:
        if args.action == "generate":
            generate(args, top, work=args.output / top)
        elif args.action == "observe-sv":
            observe_sv(args, top)
        else:
            retained_input_audit(args, top)


if __name__ == "__main__":
    main()
