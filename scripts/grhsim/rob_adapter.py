#!/usr/bin/env python3
"""Generate standalone ROB replay adapters using the shared trace record."""

from __future__ import annotations

import argparse
from collections import defaultdict
from itertools import product
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "testcase/xs-components/scripts"))
from gen_rob_bench import (GrhsimMember, build_leaves, is_excluded_output,
                           parse_grhsim_header, parse_gsim_header, parse_sv_ports,
                           subscript, sv_port_leaves)


def frozen_sv_namespace(sv):
    ports = parse_sv_ports(sv, "Rob")
    leaves = sv_port_leaves(sv, "Rob")
    # Reuse the historical aggregate SV-to-GSIM pairing independently of
    # when the Wolvrix emitter produces its native FIRRTL port declarations.
    members = {leaf.member_name: GrhsimMember(leaf.member_name, "", (), leaf.width)
               for group in leaves.values() for leaf in group}
    return ports, leaves, members


def matching_leaves(gsim, sv):
    gsim_ports, gsim_members = parse_gsim_header(gsim.read_text())
    ports, leaves, members = frozen_sv_namespace(sv)
    return build_leaves(gsim_ports, gsim_members, members, ports, leaves)


def native_name(name):
    if name == "io_error":
        return "io_error_0"
    # Aggregate SV names the sole redirect attribute field attribute_0.
    return name.replace("_attribute_0_", "_attribute_")


def generate_layout(args):
    leaves = matching_leaves(args.gsim_header, args.sv)
    layout = {"top": "Rob", "inputs": [], "outputs": [], "in_words": 0, "out_words": 0}
    pairing = ["logical_name\tdirection\twidth\tgsim_accessor\tgsim_elem\tgrhsim_member\tstatus"]
    coverage = defaultdict(int)
    for leaf in leaves:
        if not leaf.sv_width or leaf.name in ("clock", "reset"):
            continue
        if leaf.direction not in ("input", "output"):
            raise ValueError(f"no direction for {leaf.name}")
        width = leaf.sv_width
        words = (width + 63) // 64
        role = leaf.direction
        key = "in_words" if role == "input" else "out_words"
        entry = {
            "name": leaf.name, "width": width, "words": words, "offset": layout[key],
            "sv_port": leaf.sv_port, "sv_offset": leaf.sv_offset,
            "trace_signal": (native_name(leaf.name) if leaf.grhsim_bit_offset is None else
                             leaf.name.rsplit("_", 1)[0]),
            "trace_bit_offset": leaf.grhsim_bit_offset or 0,
            "gsim_live": bool(leaf.gsim and leaf.gsim.has_member),
            "sv_member": leaf.grhsim_name,
            "sv_row": leaf.grhsim_row,
            "sv_member_bit_offset": leaf.grhsim_bit_offset,
        }
        if role == "output":
            entry["excluded"] = is_excluded_output(leaf.name)
        else:
            entry["kind"] = "pool"
        layout[role + "s"].append(entry)
        layout[key] += words
        coverage[(role, bool(leaf.gsim))] += 1
        accessor = leaf.gsim.name if leaf.gsim else "-"
        element = "_".join(map(str, leaf.gsim_index)) if leaf.gsim_index else "-"
        status = "paired" if leaf.gsim else "grhsim_only"
        pairing.append(f"{leaf.name}\t{role}\t{width}\t{accessor}\t{element}\t"
                       f"{leaf.grhsim_name}\t{status}")
    if not layout["in_words"] or not layout["out_words"]:
        raise ValueError("ROB layout is empty")
    write_text(args.layout, json.dumps(layout, indent=1) + "\n")
    write_text(args.pairing, "\n".join(pairing) + "\n")
    print(f"layout in_words={layout['in_words']} out_words={layout['out_words']} "
          f"input_leaves={len(layout['inputs'])} output_leaves={len(layout['outputs'])} "
          f"unpaired_inputs={coverage[('input', False)]} unpaired_outputs={coverage[('output', False)]}")


def read_fir_type(tokens):
    """Read the concrete ground, bundle, vector and probe types in Rob.fir."""
    token = tokens.pop(0)
    if token == "const":
        token = tokens.pop(0)
    fields = []
    width = 0
    if token == "{":
        while tokens[0] != "}":
            name = tokens.pop(0)
            flip = name == "flip"
            if flip:
                name = tokens.pop(0)
            if tokens.pop(0) != ":":
                raise ValueError(f"malformed FIRRTL port field {name}")
            fields.append((name, flip, read_fir_type(tokens)))
            if tokens[0] == ",":
                tokens.pop(0)
        tokens.pop(0)
    elif token in ("Probe", "RWProbe"):
        if tokens.pop(0) != "<":
            raise ValueError(f"malformed {token}")
        field = read_fir_type(tokens)
        if tokens.pop(0) != ">":
            raise ValueError(f"malformed {token}")
        fields, width, _ = field
    elif token in ("Clock", "Reset", "AsyncReset"):
        width = 1
    elif token in ("UInt", "SInt"):
        if tokens and tokens[0] == "<":
            del tokens[0]
            width = int(tokens.pop(0))
            if tokens.pop(0) != ">":
                raise ValueError(f"malformed {token}")
    else:
        raise ValueError(f"unsupported FIRRTL port type {token}")
    dimensions = []
    while tokens and tokens[0] == "[":
        dimensions.append(int(tokens[1]))
        if tokens[2] != "]":
            raise ValueError("malformed FIRRTL vector")
        del tokens[:3]
    return fields, width, dimensions[::-1]


def fir_elements(path):
    elements = {}

    def expand(node, fields, logical, indices, direction):
        children, width, dimensions = node
        for rows in product(*(range(size) for size in dimensions)):
            leaf_path = (*logical, *(str(row) for row in rows))
            leaf_indices = (*indices, *rows)
            for name, flip, child in children:
                expand(child, (*fields, name), (*leaf_path, name), leaf_indices, direction ^ flip)
            if width:
                name = "_".join(leaf_path)
                if name in elements:
                    raise ValueError(f"scalarized FIRRTL port collision for {name}")
                elements[name] = ("__DOT__".join(fields), leaf_indices, width,
                                  "output" if direction else "input")

    module = False
    with path.open() as stream:
        for line in stream:
            if line.startswith("  module Rob "):
                module = True
            elif module:
                declaration = re.match(r"^    (input|output) (\w+)\s*:\s*(.*)", line)
                if declaration is None:
                    if elements:
                        break
                    continue
                direction, name, type_source = declaration.groups()
                tokens = re.findall(r"[\w$]+|[{}:\[\],<>]", type_source.split(" @[", 1)[0])
                node = read_fir_type(tokens)
                if tokens:
                    raise ValueError(f"unparsed FIRRTL port type for {name}: {tokens}")
                expand(node, (name,), (name,), (), direction == "output")
    if not elements:
        raise ValueError(f"module Rob ports not found in {path}")
    return elements


def native_element(elements, name):
    return elements.get(name) or elements.get(native_name(name))


def read_value(ctype, width, offset):
    if match := re.fullmatch(r"unsigned _BitInt\((\d+)\)", ctype):
        return f"load_wide<{match[1]}>(record + {offset + 1}, {width})"
    if width > 64:
        raise ValueError(f"unsupported input width {width} for {ctype}")
    return f"static_cast<{ctype}>(mask_word(record[{offset + 1}], {width}))"


def output_lines(entry, expr, width, bit=0):
    if bit is None:
        bit = 0
    lines = []
    for index in range(entry["words"]):
        offset = entry["offset"] + index
        shift = index * 64 + bit
        remaining = min(width, entry["width"]) - index * 64
        if remaining <= 0:
            lines.append(f"    outputs[{offset}] = 0;")
        else:
            word = f"({expr} >> {shift})" if shift else expr
            lines.append(f"    outputs[{offset}] = mask_word(static_cast<std::uint64_t>({word}), {remaining});")
    return lines


def gsim_body(args, layout):
    leaves = {leaf.name: leaf for leaf in matching_leaves(args.header, args.sv)}
    input_groups = defaultdict(list)
    supported = set()
    for entry in layout["inputs"]:
        leaf = leaves[entry["name"]]
        if leaf.gsim is not None and leaf.gsim.has_member:
            input_groups[leaf.gsim.name].append((leaf, entry))
    drives = ["    dut.set_reset(record[0] & 1u);"]
    for name, group in input_groups.items():
        port = group[0][0].gsim
        by_index = {leaf.gsim_index: entry for leaf, entry in group}
        if port.dims:
            drives += ["    {", f"        {port.ctype} values[{port.element_count}];"]
            for index, indices in enumerate(port.element_indices()):
                entry = by_index.get(indices)
                value = "0" if entry is None else read_value(
                    port.ctype, min(entry["width"], port.width), entry["offset"])
                drives.append(f"        values[{index}] = {value};")
            drives += [f"        dut.set_{name}(values);", "    }"]
        else:
            entry = group[0][1]
            value = read_value(port.ctype, min(entry["width"], port.width), entry["offset"])
            drives.append(f"    dut.set_{name}({value});")
    reads = []
    for entry in layout["outputs"]:
        leaf = leaves[entry["name"]]
        port = leaf.gsim
        if port is None:
            continue
        supported.add(entry["name"])
        if port.has_member:
            indices = subscript(leaf.gsim_index or ())
            value = f"dut.{port.name}{indices}"
        else:
            value = f"dut.get_{port.name}()"
        reads.extend(output_lines(entry, value, port.width or entry["width"]))
    body = ["    auto &dut = *static_cast<SRob *>(state);", *drives, "    dut.step();", *reads]
    return body, supported


def event_body(args, layout):
    header = re.sub(r"\bstd::int(8|16|32|64)_t\b", r"std::uint\1_t", args.header.read_text())
    members = parse_grhsim_header(header, "Rob")
    elements = fir_elements(args.fir)
    used = set()
    driven_elements = set()

    def locate(entry, direction):
        name = entry["name"]
        native = native_element(elements, name)
        if native:
            member, indices, width, member_direction = native
            if member_direction != direction:
                raise ValueError(f"direction mismatch at FIRRTL port {name}")
            if member in members:
                shape = members[member].shape
                if (len(shape) == len(indices) and all(i < size for i, size in zip(indices, shape))
                        and width <= members[member].width):
                    return member, indices, None, width
        member = entry["sv_member"]
        indices = entry["sv_row"]
        bit = entry["sv_member_bit_offset"]
        width = entry["width"]
        if member in members:
            shape = members[member].shape
            if (len(shape) == len(indices) and all(i < size for i, size in zip(indices, shape))
                    and (bit or 0) + width <= members[member].width):
                return member, indices, bit, width
        return None

    drives = ["    dut.reset = (record[0] & 1u) != 0;"]
    packed_inputs = defaultdict(list)
    missing_inputs = []
    for entry in layout["inputs"]:
        target = locate(entry, "input")
        if target is None:
            missing_inputs.append(entry["name"])
            continue
        member, indices, bit, width = target
        used.add(member)
        driven_elements.add((member, tuple(indices)))
        expr = f"dut.{member}{subscript(indices)}"
        if bit is not None:
            packed_inputs[(expr, members[member].ctype)].append((bit, entry))
        else:
            drives.append(f"    {expr} = {read_value(members[member].ctype, min(width, entry['width']), entry['offset'])};")
    if missing_inputs:
        raise ValueError(f"{len(missing_inputs)} input leaves absent from {args.route} model: "
                         f"{', '.join(missing_inputs[:10])}")
    for (expr, ctype), entries in packed_inputs.items():
        terms = [f"(static_cast<{ctype}>(record[{entry['offset'] + 1}] & 1u) << {bit})"
                 for bit, entry in entries]
        drives.append(f"    {expr} = static_cast<{ctype}>({' | '.join(terms)});")
    reads = []
    supported = set()
    for entry in layout["outputs"]:
        target = locate(entry, "output")
        if target is None:
            continue
        member, indices, bit, width = target
        used.add(member)
        supported.add(entry["name"])
        reads.extend(output_lines(entry, f"dut.{member}{subscript(indices)}", width, bit))
    uncaptured = [name for name, (member, indices, _, role) in elements.items()
                  if role == "input" and member in members and name not in ("clock", "reset")
                  and (member, indices) not in driven_elements]
    print(f"event adapter route={args.route} checked_members={len(used)} "
          f"absent_outputs={len(layout['outputs']) - len(supported)} "
          f"unrecorded_firrtl_inputs={len(uncaptured)}")
    body = ["    auto &dut = *static_cast<GrhSIM_Rob *>(state);", *drives,
            "    dut.clock = false;", "    dut.eval();", *reads,
            "    dut.clock = true;", "    dut.eval();"]
    return body, supported


def write_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text() != content:
        path.write_text(content)


def generate_adapter(args):
    layout = json.loads(args.layout.read_text())
    cpp = ['#include "rob_replay.hpp"', "#include <algorithm>", "#include <cstring>", "#include <new>"]
    route = args.route
    if route == "gsim":
        body, supported = gsim_body(args, layout)
        cpp += ['#include "Rob.h"']
        create = [
            "    constexpr std::align_val_t alignment{alignof(SRob)};",
            "    void *storage = ::operator new(sizeof(SRob), alignment);",
            "    std::memset(storage, 0, sizeof(SRob));",
            "    return new (storage) SRob();",
        ]
        destroy = [
            "    static_cast<SRob *>(state)->~SRob();",
            "    ::operator delete(state, std::align_val_t(alignof(SRob)));",
        ]
    elif route == "empty":
        input_words = layout["in_words"]
        create = [f"    return new std::uint64_t[{input_words + 1}]{{}};"]
        destroy = ["    delete[] static_cast<std::uint64_t *>(state);"]
        body = [f"    std::copy_n(record, {input_words + 1}, static_cast<std::uint64_t *>(state));",
                f"    std::copy_n(record + {input_words + 1}, {layout['out_words']}, outputs);"]
        supported = {entry["name"] for entry in layout["outputs"]}
    else:
        body, supported = event_body(args, layout)
        cpp += ['#include "grhsim_Rob.hpp"']
        create = ["    auto *dut = new GrhSIM_Rob;", "    dut->init();", "    return dut;"]
        destroy = ["    delete static_cast<GrhSIM_Rob *>(state);"]
    cpp += ["", "namespace rob_replay {", "namespace {", "", "void *create() {",
            *create, "}", "", "void destroy(void *state) {", *destroy, "}", "",
            "void eval(void *state, const std::uint64_t *record, std::uint64_t *outputs) {",
            *body, "}", "", "constexpr Output outputs[] = {"]
    for entry in layout["outputs"]:
        excluded = str(entry["excluded"]).lower()
        available = str(entry["name"] in supported).lower()
        for _ in range(entry["words"]):
            cpp.append(f'    {{{json.dumps(entry["name"])}, {excluded}, {available}}},')
    cpp += ["};", "", "} // namespace", "",
            f'const Model model{{"{route}", {layout["in_words"]}, outputs, create, destroy, eval}};',
            "", "} // namespace rob_replay", ""]
    write_text(args.output, "\n".join(cpp))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    layout = commands.add_parser("layout")
    layout.add_argument("--gsim-header", type=Path, required=True)
    layout.add_argument("--sv", type=Path, required=True)
    layout.add_argument("--layout", type=Path, required=True)
    layout.add_argument("--pairing", type=Path, required=True)
    adapter = commands.add_parser("adapter")
    adapter.add_argument("--route", choices=("gsim", "event-staged", "event", "empty"), required=True)
    adapter.add_argument("--layout", type=Path, required=True)
    adapter.add_argument("--header", type=Path)
    adapter.add_argument("--sv", type=Path)
    adapter.add_argument("--fir", type=Path)
    adapter.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "layout":
        generate_layout(args)
    else:
        if args.route == "gsim" and not (args.header and args.sv):
            parser.error("the gsim adapter requires --header and --sv")
        if args.route.startswith("event") and not (args.header and args.fir):
            parser.error("the event adapter requires --header and --fir")
        generate_adapter(args)


if __name__ == "__main__":
    main()
