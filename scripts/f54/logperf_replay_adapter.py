#!/usr/bin/env python3
"""Generate drivers for the frozen LogPerfEndpoint input and state layouts."""

import argparse
import csv
from pathlib import Path
import re


MODEL_TYPE = r"(?:bool|(?:std::)?uint(?:8|16|32|64)_t|unsigned _BitInt\(\d+\))"
PORT = re.compile(r"^    input (\w+) : (?:[US]Int<(\d+)>|(Clock|Reset)|\{(.*)\})")
FIELD = re.compile(r"(\w+)\s*:\s*[US]Int<(\d+)>")
STAGED_FIELD = re.compile(rf"^    ({MODEL_TYPE}) (\w+)\{{\}};$", re.MULTILINE)
GSIM_SETTER = re.compile(rf"^void set_(\w+)\(({MODEL_TYPE}) val\);$", re.MULTILINE)
GSIM_STATE = re.compile(r"^uint64_t (\w+)\$NEXT; // width = 64,", re.MULTILINE)


def ports(firrtl):
    result = []
    with firrtl.open() as stream:
        for line in stream:
            if not line.startswith("    input "):
                continue
            match = PORT.match(line)
            if match is None:
                raise ValueError(f"unhandled input: {line.rstrip()}")
            name, width, special, bundle = match.groups()
            if bundle:
                for field, field_width in FIELD.findall(bundle):
                    result.append((f"{name}__DOT__{field}", int(field_width)))
            else:
                result.append((name, 1 if special else int(width)))
    if len(result) != 13202 or [name for name, _ in result[:3]] != ["clock", "reset", "io__DOT__timer"]:
        raise ValueError("unexpected FIRRTL input layout")
    return result


def storage_width(c_type):
    return 1 if c_type == "bool" else int(re.search(r"\d+", c_type).group())


def write_driver(stream, header, layout, gsim):
    if gsim:
        model_types = dict(GSIM_SETTER.findall(header))
    else:
        model_types = {name: c_type for c_type, name in STAGED_FIELD.findall(header)}
    if model_types.keys() != {name for name, _ in layout}:
        raise ValueError("model and FIRRTL input sets differ")

    offsets = []
    offset = 0
    for name, width in layout:
        offsets.append(offset)
        offset += (width + 63) // 64

    stream.write(f"constexpr std::uint32_t input_words = {offset};\n")
    stream.write("\nconstexpr Setter setters[] = {\n")
    widths_reduced = []
    for index, ((name, width), offset) in enumerate(zip(layout, offsets)):
        c_type = model_types[name]
        type_width = storage_width(c_type)
        if type_width < width:
            if not gsim:
                raise ValueError(f"staged input width shrank for {name}")
            widths_reduced.append((name, width, type_width))
        if index == 0:
            stream.write("    [](Dut &, const Word *) {},\n")
            continue
        drive = f"dut.set_{name}" if gsim else f"dut.{name} = "
        words = (min(width, type_width) + 63) // 64
        chunks = [f"static_cast<{c_type}>(values[{part}])" for part in range(words)]
        chunks[1:] = [f"({chunk} << {part * 64})" for part, chunk in enumerate(chunks[1:], 1)]
        expr = " | ".join(chunks)
        assignment = f"{drive}({expr})" if gsim else f"{drive}{expr}"
        stream.write(f"    [](Dut &dut, const Word *values) {{ {assignment}; }},\n")
    stream.write("};\n\nconstexpr InputWord input_layout[] = {\n")
    # The trace starts with one low word per leaf and appends higher words.
    for port_index, ((_, width), offset) in enumerate(zip(layout, offsets)):
        stream.write(f"    {{{port_index}, {offset}, {offset}, {min(64, width)}}},\n")
    for port_index, ((_, width), offset) in enumerate(zip(layout, offsets)):
        for chunk in range(1, (width + 63) // 64):
            stream.write(f"    {{{port_index}, {offset}, {offset + chunk}, {min(64, width - 64 * chunk)}}},\n")
    stream.write("};\n")
    return widths_reduced


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("firrtl", type=Path)
    parser.add_argument("header", type=Path)
    parser.add_argument("registers", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--gsim", action="store_true")
    args = parser.parse_args()
    header = args.header.read_text()
    with args.registers.open() as stream:
        registers = list(csv.DictReader(stream, delimiter="\t"))
    with args.out.open("w") as stream:
        reduced = write_driver(stream, header, ports(args.firrtl), args.gsim)
        if args.gsim:
            available = set(GSIM_STATE.findall(header))
            if missing := {reg["name"] for reg in registers} - available:
                raise ValueError(f"GSIM lacks register next state: {sorted(missing)[:10]}")
            stream.write("\nconstexpr Word Dut::*state_fields[] = {\n")
            for reg in registers:
                name = reg["name"]
                stream.write(f"    &Dut::{name}$NEXT,\n")
            stream.write("};\n")
    if reduced:
        with args.out.with_suffix(".widths.tsv").open("w") as stream:
            stream.write("name\tfirrtl_width\tgsim_storage_width\n")
            for name, source, target in reduced:
                stream.write(f"{name}\t{source}\t{target}\n")


if __name__ == "__main__":
    main()
