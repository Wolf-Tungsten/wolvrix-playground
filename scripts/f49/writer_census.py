"""Census clock and reset sources of Commit writers in a pretty-compact GRHSIM checkpoint."""

import argparse
from collections import Counter, defaultdict
import csv
from functools import cache
import json
from pathlib import Path
import re


REGISTER_WRITERS = {
    "grhsim.registerWritePort",
    "grhsim.registerWriteMaskPort",
    "grhsim.registerWriteArrayPort",
    "grhsim.registerWriteArrayMaskPort",
    "grhsim.registerFillPort",
}
LATCH_WRITER = "grhsim.latchWritePort"
PARTITION = "grhsim.partition"
AND = {"grh.bitAnd", "grh.logicAnd"}
NOT = {"grh.bitNot", "grh.logicNot"}
REGISTER_READERS = {"grh.registerReadPort", "grh.registerReadArrayPort"}
CLOCK_GATE_LATCH = re.compile(r"\$(?:CG|ClockGate(?:_\d+)?)\$implementation\$EN$")
FUNCTION = re.compile(rb"^void GrhSIM_\w+::(commit_block_(\d+)(?:_chunk\d+)?)\(")
SITE = re.compile(rb"/\* commit writer; op o(\d+) (\w+\.\w+) symbol=([^;]+);")


def attr(op, key):
    value = op.get("attrs", {}).get(key, {})
    return value.get("v", value.get("vs"))


def root_ports_and_ops(source):
    # The snapshot has one graph. Pretty-compact storage places each operation
    # on a line so loading the entire 5 GB JSON and semantic tree is avoidable.
    for line in source:
        if line == b'      "ports": {\n':
            break
    ports = {}
    for line in source:
        if line == b'        "out": [\n':
            break
        if line.startswith(b'          {'):
            port = json.loads(line.strip().removesuffix(b","))
            ports[port["val"]] = port["name"]
    for line in source:
        if line == b'      "ops": [\n':
            return ports
    raise ValueError("The graph has no operation table")


def load_operations(path):
    definitions = {}
    latch_enables = defaultdict(list)
    writers = []
    with path.open("rb") as source:
        ports = root_ports_and_ops(source)
        for line in source:
            if line == b'      ]\n':
                break
            if b'"vs": ["event"' in line or b'"kind": "grhsim.' in line:
                op = json.loads(line.strip().removesuffix(b","))
                kind = op["kind"]
                if kind in REGISTER_WRITERS or kind == LATCH_WRITER:
                    op_id = op["id"]
                    order = attr(op, "writerOrder")
                    reset_writer = attr(op, "firrtl.resetWriter") or ""
                    target = attr(op, "latchSymbol" if kind == LATCH_WRITER else "regSymbol")
                    if kind == LATCH_WRITER:
                        latch_enables[target].append(op["in"][0])
                    writers.append((op_id, kind, op["sym"], target, order, reset_writer, op["in"][0]))
                if attr(op, PARTITION) == ["event"]:
                    for value in op["out"]:
                        if value in definitions:
                            raise ValueError(f"Value {value} has multiple definitions")
                        definitions[value] = op
        else:
            raise ValueError("Unterminated operation table")
    return ports, definitions, latch_enables, writers


def load_definitions(path, values, definitions, ports):
    """Complete event clock/latch dependencies outside the Event partition."""
    while values:
        missing = set()
        with path.open("rb") as source:
            root_ports_and_ops(source)
            for line in source:
                if not values or line == b'      ]\n':
                    break
                start = line.find(b'"out": [')
                if start < 0:
                    continue
                start += len(b'"out": [')
                end = line.index(b"]", start)
                outputs = line[start:end]
                if not outputs:
                    continue
                for value in map(int, outputs.split(b", ")):
                    if value in values:
                        op = json.loads(line.strip().removesuffix(b","))
                        definitions[value] = op
                        values.remove(value)
                        missing.update(op["in"])
            unresolved = values.copy()
            values = missing.difference(definitions, ports)
        if unresolved:
            raise ValueError(f"Unresolved dependency values {sorted(unresolved)}")


def generated_sites(model, writers):
    wanted = {writer[0]: (writer[1], writer[2]) for writer in writers}
    sites = {}
    for path in sorted(model.glob("grhsim_*_tu*.cpp")):
        function = None
        with path.open("rb") as source:
            for line_number, line in enumerate(source, 1):
                if match := FUNCTION.match(line):
                    function = match[1].decode(), int(match[2])
                if b"/* commit writer;" not in line:
                    continue
                match = SITE.search(line)
                if match is None or function is None:
                    raise ValueError(f"Unrecognized writer site at {path}:{line_number}")
                op_id = int(match[1])
                identity = match[2].decode(), match[3].decode()
                if wanted.get(op_id) != identity or op_id in sites:
                    raise ValueError(f"Unexpected generated writer {op_id} at {path}:{line_number}")
                sites[op_id] = (path.name, line_number, *function)
    missing = set(wanted).difference(sites)
    if missing:
        raise ValueError(f"Missing {len(missing)} writer sites; first IDs {sorted(missing)[:10]}")
    return sites


def clock_tracers(ports, definitions, latch_enables):
    roots = [key for key, port in ports.items() if port == "clock"]
    if len(roots) != 1:
        raise ValueError(f"Expected one root port clock, got {roots}")
    root = roots[0]

    @cache
    def unwrap(value):
        op = definitions.get(value)
        return unwrap(op["in"][0]) if op and op["kind"] == "grh.assign" else value

    @cache
    def events(value):
        value = unwrap(value)
        op = definitions[value]
        kind = op["kind"]
        if kind == "grhsim.edgeDetect":
            return ((op["id"], op["in"][0], attr(op, "edge")),)
        if kind == "grh.bitOr":
            return events(op["in"][0]) + events(op["in"][1])
        if kind == "grh.constant":
            return ()
        raise ValueError(f"Unsupported fire operation {op['id']} ({kind})")

    @cache
    def clock_source(value):
        value = unwrap(value)
        if value == root:
            return "root_clock_direct", ports[value]
        if value in ports:
            return "external_input_clock", ports[value]
        op = definitions.get(value)
        if not op:
            return "unresolved_clock", str(value)
        kind = op["kind"]
        if kind in REGISTER_READERS:
            return "register_derived_clock", attr(op, "regSymbol")
        if kind == "grh.eq":
            for signal, constant in (op["in"], reversed(op["in"])):
                comparison = definitions.get(unwrap(constant))
                if comparison and comparison["kind"] == "grh.constant" and attr(comparison, "constValue") == "1'h0":
                    source, detail = clock_source(signal)
                    if source == "register_derived_clock":
                        return "register_derived_clock_inverted", detail
        if kind in AND:
            left, right = op["in"]
            for clock, enable in ((left, right), (right, left)):
                clock = unwrap(clock)
                latch = definitions.get(unwrap(enable))
                if not latch or latch["kind"] != "grh.latchReadPort":
                    continue
                latch_symbol = attr(latch, "latchSymbol")
                if not CLOCK_GATE_LATCH.search(latch_symbol):
                    continue
                write_enables = latch_enables[latch_symbol]
                if not write_enables:
                    raise ValueError(f"ClockGate latch {latch_symbol} has no write enables")
                for write_enable in write_enables:
                    gate = definitions.get(unwrap(write_enable))
                    if not gate or gate["kind"] not in NOT or unwrap(gate["in"][0]) != clock:
                        raise ValueError(f"ClockGate latch {latch_symbol} is not transparent low")
                source, detail = clock_source(clock)
                if source in {"root_clock_direct", "clockgate_latch_and"}:
                    return "clockgate_latch_and", latch_symbol
                return source, detail
        if kind == "grh.constant":
            return "constant_clock", attr(op, "constValue")
        return "other_clock_expression", f"{kind} op {op['id']}"

    return events, clock_source


def report(args, ports, definitions, latch_enables, writers, sites):
    events, clock_source = clock_tracers(ports, definitions, latch_enables)
    fieldnames = (
        "op_id", "clock_class", "clock_edge", "async_reset_event", "target",
        "op_kind", "op_symbol", "writer_order", "reset_writer", "fire_or_enable_value",
        "clock_event_op", "clock_event_value", "clock_source", "extra_event_ops",
        "extra_event_values", "extra_event_edges", "translation_unit", "generated_line",
        "generated_function", "commit_block",
    )
    groups = Counter()
    kinds = Counter()
    reset_tags = Counter()
    reset_events = Counter()
    clock_values = set()
    clock_gates = set()
    register_clocks = set()
    with (args.output / "writers.tsv").open("w") as destination:
        table = csv.writer(destination, delimiter="\t", lineterminator="\n")
        table.writerow(fieldnames)
        for op_id, kind, symbol, target, order, reset_tag, fire in writers:
            edge_op, clock_value, clock_edge = None, None, "level"
            extra_events = ()
            if kind == LATCH_WRITER:
                clock_class, detail = "level_sensitive_latch", target
            else:
                pulses = events(fire)
                if pulses:
                    (edge_op, clock_value, clock_edge), *extra_events = pulses
                    clock_class, detail = clock_source(clock_value)
                else:
                    clock_class, detail = "constant_fire", ""
                    clock_edge = "none"
            reset = bool(extra_events)
            if reset_tag == "async" and not reset:
                raise ValueError(f"Reset writer {op_id} has no asynchronous reset pulse")
            reset_events.update(extra_events)
            groups[clock_class, clock_edge, reset] += 1
            kinds[kind] += 1
            reset_tags[reset_tag] += 1
            if clock_value is not None:
                clock_values.add(clock_value)
            if clock_class == "clockgate_latch_and":
                clock_gates.add(detail)
            if clock_class.startswith("register_derived_clock"):
                register_clocks.add(detail)
            extras = [",".join(map(str, values)) for values in zip(*extra_events)] if extra_events else ("", "", "")
            table.writerow((op_id, clock_class, clock_edge, int(reset), target, kind, symbol, order,
                            reset_tag, fire, edge_op, clock_value, detail, *extras, *sites[op_id]))
    manifest = json.loads((args.model / "commit-stats.json").read_text())
    expected = manifest["writers"]
    if len(writers) != expected:
        raise ValueError(f"Checkpoint writer count {len(writers)} differs from generated count {expected}")
    summary = {
        "graph": str(args.graph),
        "model": str(args.model),
        "root_clock_value": next(value for value, name in ports.items() if name == "clock"),
        "total_writers": len(writers),
        "clocked_writers": len(writers) - kinds[LATCH_WRITER],
        "generated_writer_sites": len(sites),
        "generated_commit_blocks_with_writers": len({site[3] for site in sites.values()}),
        "clocked_writer_signal_ids": len(clock_values),
        "clock_gate_latches": sorted(clock_gates),
        "register_derived_clock_sources": sorted(register_clocks),
        "by_writer_kind": dict(sorted(kinds.items())),
        "by_firrtl_reset_writer_tag": dict(sorted(reset_tags.items())),
        "async_reset_events": [
            {"event_op": op_id, "value_id": value, "edge": edge, "writer_count": count}
            for (op_id, value, edge), count in sorted(reset_events.items())
        ],
        "by_clock_source": [
            {"clock_class": clock, "clock_edge": edge, "async_reset_event": reset,
             "count": count, "share": count / len(writers)}
            for (clock, edge, reset), count in sorted(groups.items())
        ],
    }
    (args.output / "writers.json").write_text(json.dumps(summary, indent=2) + "\n")
    with (args.output / "clock-summary.tsv").open("w") as destination:
        table = csv.DictWriter(destination, fieldnames=list(summary["by_clock_source"][0]),
                               delimiter="\t", lineterminator="\n")
        table.writeheader()
        table.writerows(summary["by_clock_source"])
    print(f"{len(writers):,} writers, {len(sites):,} generated sites, {len(clock_values):,} distinct clock value IDs")


def weighted_report(output, executions_path):
    with executions_path.open() as source:
        executions_by_id = {}
        for row in csv.DictReader(source, delimiter="\t"):
            op_id = row["op_id"]
            if op_id in executions_by_id:
                raise ValueError(f"Duplicate execution count for writer {op_id}")
            executions_by_id[op_id] = row
    counts = Counter()
    executions = Counter()
    with (output / "writers.tsv").open() as source:
        for writer in csv.DictReader(source, delimiter="\t"):
            op_id = writer["op_id"]
            execution = executions_by_id.pop(op_id)
            if (execution["source_file"], execution["source_line"], execution["kind"]) != (
                    writer["translation_unit"], writer["generated_line"], writer["op_kind"]):
                raise ValueError(f"Static and counting build sites differ for writer {op_id}")
            key = writer["clock_class"], writer["clock_edge"], writer["async_reset_event"] == "1"
            counts[key] += 1
            executions[key] += int(execution["executions"])
    if executions_by_id:
        raise ValueError(f"{len(executions_by_id)} execution counters have no matching static writer")
    total_count = counts.total()
    total_executions = executions.total()
    summary = {
        "static_writers": total_count,
        "writer_body_executions": total_executions,
        "execution_counts": str(executions_path),
        "by_clock_source": [
            {"clock_class": clock, "clock_edge": edge, "async_reset_event": reset, "count": count,
             "static_share": count / total_count, "execution_count": executions[clock, edge, reset],
             "execution_share": executions[clock, edge, reset] / total_executions if total_executions else None}
            for (clock, edge, reset), count in sorted(counts.items())
        ],
    }
    (output / "writers-weighted.json").write_text(json.dumps(summary, indent=2) + "\n")
    with (output / "clock-weighted.tsv").open("w") as destination:
        table = csv.DictWriter(destination, fieldnames=list(summary["by_clock_source"][0]),
                               delimiter="\t", lineterminator="\n")
        table.writeheader()
        table.writerows(summary["by_clock_source"])
    print(f"{total_executions:,} writer body executions across {total_count:,} Commit writers")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--executions", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.executions:
        weighted_report(args.output, args.executions)
        return
    if not args.graph or not args.model:
        parser.error("--graph and --model are required for the static census")
    ports, definitions, latch_enables, writers = load_operations(args.graph)
    gate_enables = {enable for latch, enables in latch_enables.items()
                    if CLOCK_GATE_LATCH.search(latch) for enable in enables}
    # The latch enable is in Compute. The fire and clock paths are in Event.
    load_definitions(args.graph, gate_enables.difference(definitions, ports), definitions, ports)
    sites = generated_sites(args.model, writers)
    report(args, ports, definitions, latch_enables, writers, sites)


if __name__ == "__main__":
    main()
