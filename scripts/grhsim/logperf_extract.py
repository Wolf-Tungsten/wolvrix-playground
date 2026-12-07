#!/usr/bin/env python3
"""Extract the frozen SimTop.logEndpoint and record its complete boundary."""

import argparse
import csv
from functools import cache
import hashlib
import io
import json
from pathlib import Path
import re

from provenance import FIR_STATEMENT


TOP = "LogPerfEndpoint"
PARENT = "SimTop"
INSTANCE = "logEndpoint"
MODULE = re.compile(rb"^  (?:public )?(?:module|extmodule|intmodule) ([\w$]+)\s*:")
PORT = re.compile(r"^    (input|output) ([\w$]+)\s*:\s*(.*)")
REGISTER = re.compile(r"^reg(?:reset)? ([\w$]+)\s*:\s*([^,]+),")
DRIVER = re.compile(r"^    connect logEndpoint\.([\w.$\[\]]+), (.+)$")
INSTANCE_DECLARATION = re.compile(rb"^ +inst ([\w$]+) of ([\w$]+)(?:\s|$)")
SCALAR = re.compile(r"(?:UInt|SInt)<([0-9]+)>")
UNSIZED_INTEGER = re.compile(r"\b(?:UInt|SInt)(?![\w<])")
TYPED_DECLARATION = re.compile(r"^(wire|reg|regreset|cmem|smem) ([\w$]+)\s*:\s*(.+)")
ALIAS_CONNECT = re.compile(r"^connect ([\w$]+), ([\w$]+)$")
NODE = re.compile(r"^node ([\w$]+) = (.+)$")
ALIAS_PRIMITIVE = re.compile(r"^(div|mux)\(([\w$]+), ([\w$]+)(?:, ([\w$]+))?\)$")


def width(type_string):
    if type_string in ("Clock", "Reset", "AsyncReset"):
        return 1
    if match := SCALAR.fullmatch(type_string):
        return int(match[1])
    if type_string in ("UInt", "SInt"):
        return None
    raise ValueError(f"unexpected scalar type {type_string!r}")


def without_location(line):
    return line.split(" @[", 1)[0].rstrip()


def frozen_endpoint(source):
    modules = {}
    layers = bytearray()
    layer = False
    current = None
    with source.open("rb", buffering=1024 * 1024) as stream:
        version = stream.readline()
        circuit = stream.readline()
        if not version.startswith(b"FIRRTL version ") or not circuit.startswith(b"circuit SimTop :"):
            raise ValueError(f"unexpected FIRRTL header in {source}")
        offset = len(version) + len(circuit)
        for number, line in enumerate(stream, start=3):
            if line.startswith(b"  ") and not line.startswith(b"   "):
                if match := MODULE.match(line):
                    if current:
                        modules[current[0]] = (*current[1:], offset)
                    current = (match[1].decode(), number, offset)
                    layer = False
                elif current is None:
                    layer = line.startswith(b"  layer ")
            if layer:
                layers.extend(line)
            offset += len(line)
        if current:
            modules[current[0]] = (*current[1:], offset)

        def read_module(name):
            _, start, end = modules[name]
            stream.seek(start)
            body = stream.read(end - start)
            if len(body) != end - start:
                raise ValueError(f"short read for module {name}")
            return body

        bodies = {}
        pending = [TOP]
        while pending:
            name = pending.pop()
            if name in bodies:
                continue
            if name not in modules:
                raise ValueError(f"missing module dependency {name} in {source}")
            body = read_module(name)
            bodies[name] = body
            for line in io.BytesIO(body):
                if match := INSTANCE_DECLARATION.match(line):
                    pending.append(match[2].decode())

        parent = read_module(PARENT)
        instances = []
        connections = {}
        parent_reset_type = None
        for line in io.BytesIO(parent):
            if line.startswith(b"    connect logEndpoint."):
                reference, value = DRIVER.fullmatch(without_location(line.decode())).groups()
                if reference in connections:
                    raise ValueError(f"duplicate driver for {reference}")
                connections[reference] = value
            elif line.startswith(b"    input reset :"):
                parent_reset_type = PORT.fullmatch(without_location(line.decode()))[3]
            elif line.startswith(b"    inst ") and (match := INSTANCE_DECLARATION.match(line)):
                if match[2].decode() == TOP:
                    instances.append(match[1].decode())
        if instances != [INSTANCE]:
            raise ValueError(f"expected one {INSTANCE} instance in {PARENT}")
        if connections.get("reset") != "reset" or parent_reset_type != "UInt<1>":
            raise ValueError("could not prove synchronous endpoint reset in SimTop")

    source_line, source_offset, _ = modules[TOP]
    return version, bytes(layers).rstrip(b"\n"), bodies, connections, source_line, source_offset


def inspect(body, connections, fst_widths, sv_widths):
    ports = []
    registers = []
    resolved = []
    declarations = {}
    alias_drivers = {}
    nodes = {}
    pending_widths = []
    counts = dict(input_ports=0, output_ports=0, statements=0, memories=0)
    result = io.BytesIO()

    def resolve_type(reference, type_string, declaration):
        name = reference.replace(".", "_")
        fir_width = width(type_string)
        fst_width = fst_widths.get(name)
        sv_width = sv_widths.get(name)
        if fir_width is not None:
            for observed in (fst_width, sv_width):
                if observed is not None and fir_width != observed:
                    raise ValueError(f"width mismatch for {reference}: {fir_width} != {observed}")
            return type_string, fir_width
        for source, inferred_width in (("fst", fst_width), ("firtool-sv", sv_width)):
            if inferred_width is not None:
                resolved.append((reference, inferred_width, declaration, source))
                return f"{type_string}<{inferred_width}>", inferred_width
        raise ValueError(f"no whole-design width for {reference}")

    input_lines = io.BytesIO(body)
    result.write(input_lines.readline())
    for raw_line in input_lines:
        raw_text = raw_line.decode()
        line = without_location(raw_text)
        if match := PORT.fullmatch(line):
            direction, name, type_string = match.groups()
            counts[f"{direction}_ports"] += 1
            if direction != "input":
                raise ValueError(f"new endpoint output {name} requires a trace mapping")

            def port_type(reference, leaf_type):
                new_type, new_width = resolve_type(reference, leaf_type, "port")
                ports.append((reference.replace(".", "_"), new_width, reference, connections[reference]))
                declarations[reference] = new_type
                return new_type

            if type_string.startswith("{") and type_string.endswith("}"):
                # The endpoint's only aggregate is a flat control bundle.
                fields = []
                for field in type_string[1:-1].split(","):
                    field_name, field_type = (part.strip() for part in field.split(":", 1))
                    if not re.fullmatch(r"[\w$]+", field_name):
                        raise ValueError(f"unexpected bundle field {field_name!r}")
                    fields.append(f"{field_name} : {port_type(f'{name}.{field_name}', field_type)}")
                new_type = "{ " + ", ".join(fields) + "}"
            else:
                new_type = port_type(name, type_string)
            if UNSIZED_INTEGER.search(type_string):
                raw_line = (raw_text[:match.start(3)] + new_type + raw_text[match.end(3):]).encode()
            result.write(raw_line)
            continue

        statement = line.lstrip()
        counts["statements"] += bool(FIR_STATEMENT.match(statement))
        if match := TYPED_DECLARATION.match(statement):
            declaration, name, type_string = match.groups()
            if register := REGISTER.match(statement):
                type_string = register[2]
            declarations[name] = type_string
            if UNSIZED_INTEGER.search(type_string):
                type_start = len(line) - len(statement) + match.start(3)
                pending_widths.append((result.tell(), type_start, name, type_string, declaration))
                if declaration == "wire":
                    alias_drivers[name] = []
            if declaration in ("reg", "regreset"):
                registers.append((name, width(type_string), type_string))
            if declaration in ("cmem", "smem"):
                counts["memories"] += 1
        elif statement.startswith("connect ") and (match := ALIAS_CONNECT.fullmatch(statement)):
            if match[1] in alias_drivers:
                alias_drivers[match[1]].append(match[2])
        elif statement.startswith("node ") and (match := NODE.fullmatch(statement)):
            if primitive := ALIAS_PRIMITIVE.fullmatch(match[2]):
                nodes[match[1]] = primitive.groups()
        elif statement.startswith("mem "):
            counts["memories"] += 1
        elif statement.startswith("data-type => ") and UNSIZED_INTEGER.search(statement):
            raise ValueError(f"unresolved endpoint memory type {statement!r}")
        result.write(raw_line)

    if {port[2] for port in ports} != connections.keys():
        raise ValueError("endpoint declarations and parent drivers differ")
    if len({port[0] for port in ports}) != len(ports):
        raise ValueError("duplicated scalar port name")
    @cache
    def alias_width(name):
        if name in declarations:
            type_string = declarations[name]
            if not type_string.startswith("UInt"):
                raise ValueError(f"expected an unsigned payload alias driver: {name} : {type_string}")
            if (declared_width := width(type_string)) is not None:
                return declared_width
        if name in nodes:
            primitive, first, second, third = nodes[name]
            if primitive == "div" and third is None:
                alias_width(second)  # Prove both operands are unsigned.
                return alias_width(first)
            if primitive == "mux" and third is not None:
                return max(alias_width(second), alias_width(third))
        if len(drivers := alias_drivers.get(name, [])) == 1:
            return alias_width(drivers[0])
        raise ValueError(f"no single width-preserving connection for unsigned payload {name}")

    old_body = result.getvalue()
    result = io.BytesIO()
    previous = 0
    for line_start, type_start, name, type_string, declaration in pending_widths:
        if name in fst_widths or name in sv_widths:
            new_type, _ = resolve_type(name, type_string, declaration)
        elif declaration == "wire" and type_string == "UInt":
            inferred_width = alias_width(name)
            new_type = f"UInt<{inferred_width}>"
            resolved.append((name, inferred_width, declaration, "firrtl-alias"))
        else:
            raise ValueError(f"no whole-design width for {declaration} {name}")
        declarations[name] = new_type
        # All changes start at a declaration type, after its ASCII name and prefix.
        position = line_start + type_start
        result.write(old_body[previous:position])
        result.write(new_type.encode())
        previous = position + len(type_string)
    result.write(old_body[previous:])
    registers = [(name, width(declarations[name]), declarations[name]) for name, _, _ in registers]
    counts.update(input_leaves=len(ports), output_leaves=0, input_bits=sum(p[1] for p in ports),
                  registers=len(registers), register_bits=sum(r[1] for r in registers))
    return result.getvalue(), ports, registers, resolved, counts


def write_if_changed(path, data):
    if not path.is_file() or path.read_bytes() != data:
        partial = path.with_suffix(path.suffix + ".partial")
        partial.write_bytes(data)
        partial.replace(path)


def table(path, header, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
    writer.writerow(("index", *header))
    writer.writerows((index, *row) for index, row in enumerate(rows))
    write_if_changed(path, stream.getvalue().encode())


def verilog_port_widths(path):
    module = re.compile(r"^module\s+LogPerfEndpoint\s*\(")
    declaration = re.compile(r"^\s*input\s+(?:\[(\d+):(\d+)\]\s*)?([\w$]+)\s*,?\s*$")
    widths = {}
    with path.open() as stream:
        for line in stream:
            if module.match(line):
                break
        for line in stream:
            if line.strip() == ");":
                break
            if port := declaration.fullmatch(line):
                width = abs(int(port[1]) - int(port[2])) + 1 if port[1] else 1
                if port[3] in widths:
                    raise ValueError(f"duplicate firtool port {port[3]}")
                widths[port[3]] = width
        else:
            raise ValueError(f"missing firtool module interface in {path}")
    return widths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("frozen_manifest", type=Path)
    parser.add_argument("identity", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("verilator_sv", type=Path)
    args = parser.parse_args()
    identity = json.loads(args.identity.read_bytes())
    identity_root = args.identity.resolve().parent
    source_key = str(args.source.resolve().relative_to(identity_root))
    source_record = identity["artifacts"][source_key]
    if source_key != identity["simtop_fir"]["path"] or args.source.stat().st_size != source_record["bytes"]:
        raise ValueError(f"frozen FIRRTL path or size mismatch for {args.source}")
    version, layers, bodies, connections, source_line, source_offset = frozen_endpoint(args.source)
    body = bodies.pop(TOP)
    widths_by_name = {}
    with args.inventory.open() as stream:
        for line in stream:
            try:
                _, width_string, path = line.split(None, 2)
            except ValueError as error:
                raise ValueError(f"malformed FST inventory record {line!r}") from error
            marker = "TOP.SimTop.logEndpoint."
            path = path.strip()
            if path.endswith("$"):
                path = path[:-1]
            if path.startswith(marker):
                name = path[len(marker):]
                if name in widths_by_name:
                    raise ValueError(f"duplicate FST inventory signal {name}")
                widths_by_name[name] = int(width_string)
    sv_key = str(args.verilator_sv.resolve().relative_to(identity_root))
    sv_hash = hashlib.sha256(args.verilator_sv.read_bytes()).hexdigest()
    if identity["artifacts"][sv_key]["sha256"] != sv_hash:
        raise ValueError(f"frozen firtool width source SHA-256 mismatch for {args.verilator_sv}")
    sv_widths = verilog_port_widths(args.verilator_sv)
    for name, sv_width in sv_widths.items():
        if name in widths_by_name and widths_by_name[name] != sv_width:
            raise ValueError(f"firtool/FST width mismatch for {name}: {sv_width} != {widths_by_name[name]}")
    resolved_body, ports, registers, resolved, counts = inspect(body, connections, widths_by_name, sv_widths)
    counts["fst_inventory_signals"] = len(widths_by_name)
    counts["fst_inventory_sha256"] = hashlib.sha256(args.inventory.read_bytes()).hexdigest()
    args.out.mkdir(parents=True, exist_ok=True)
    prefix = version + f"circuit {TOP} :\n".encode() + layers + b"\n\n"
    dependencies = b"".join(bodies.values())
    event_input = args.out.resolve() / f"{TOP}.fir"
    standalone = prefix + resolved_body + dependencies
    write_if_changed(event_input, standalone)
    gsim_body, reset_count = re.subn(rb"(?m)^(    input reset : )Reset(?= )", rb"\g<1>UInt<1>", resolved_body)
    if reset_count != 1:
        raise ValueError(f"expected one abstract reset declaration, found {reset_count}")
    gsim = prefix + gsim_body + dependencies
    write_if_changed(args.out / f"{TOP}_gsim.fir", gsim)
    manifest = json.loads(args.frozen_manifest.read_bytes())
    manifest.update(input_root=str(args.out.resolve()), tops=[TOP], sources=[
        {"language": "firrtl", "path": str(event_input), "unit": "xiangshan"}
    ])
    write_if_changed(args.out / "event-sources.json", (json.dumps(manifest, indent=2) + "\n").encode())
    table(args.out / "ports.tsv", ("name", "width", "firrtl_ref", "parent_driver"), ports)
    table(args.out / "registers.tsv", ("name", "width", "firrtl_type"), registers)
    table(args.out / "resolved-widths.tsv", ("firrtl_ref", "width", "declaration", "source"), resolved)
    resolved_ports = sum(declaration == "port" for _, _, declaration, _ in resolved)
    source_counts = {source: sum(row[3] == source for row in resolved)
                     for source in ("fst", "firtool-sv", "firrtl-alias")}
    summary = dict(source=str(args.source.resolve()), source_sha256=source_record["sha256"],
                   source_validation="frozen identity path and size; SHA-256 scoped to extracted modules",
                   instance=f"{PARENT}.{INSTANCE}",
                   fst_inventory=str(args.inventory.resolve()),
                   verilator_sv=str(args.verilator_sv.resolve()),
                   firtool_sv_sha256=sv_hash,
                   module=TOP, module_line=source_line, module_byte_offset=source_offset,
                   module_bytes=len(body), module_sha256=hashlib.sha256(body).hexdigest(),
                   dependency_sha256={name: hashlib.sha256(data).hexdigest() for name, data in bodies.items()},
                   resolved_input_widths=resolved_ports,
                   resolved_other_widths=len(resolved) - resolved_ports,
                   resolved_width_sources=source_counts,
                   standalone_sha256=hashlib.sha256(standalone).hexdigest(),
                   gsim_sha256=hashlib.sha256(gsim).hexdigest(),
                   gsim_reset="UInt<1> from SimTop.reset", **counts)
    write_if_changed(args.out / "manifest.json", (json.dumps(summary, indent=2) + "\n").encode())
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
