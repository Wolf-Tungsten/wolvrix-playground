"""Prepare and summarize count-only standalone LogPerfEndpoint builds."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import struct


START = 8000
END = 20000
RESET_EDGES = 49
COUNT = END - START
PREFIX = "[LOGPERF_GSIM_COUNTS] "


def replace_once(text, original, replacement):
    if text.count(original) != 1:
        raise ValueError(f"expected one occurrence of {original!r}")
    return text.replace(original, replacement, 1)


def prepare_event(model):
    """Count changed persistent combinational results at native change probes."""
    api = model / "grhsim_LogPerfEndpoint_api.cpp"
    source = api.read_text()
    # The historical workflows can also instrument models from a frozen build.
    prefix = "grh" if "{1, grh_count_exec_.size(), evals / stride," in source else "f54"
    counter = f"{prefix}_count_"
    source = replace_once(source, f"{{1, {counter}exec_.size(), evals / stride,",
                          f"{{2, {counter}exec_.size(), evals / stride,")
    source = replace_once(source, f"{counter}transitions_}};",
                          f"{counter}transitions_, {counter}publications_}};")
    api.write_text(source)

    header = model / "grhsim_LogPerfEndpoint_internal.hpp"
    source = header.read_text()
    source = replace_once(source, f"{counter}attempts_{{}}, {counter}transitions_{{}};",
                          f"{counter}attempts_{{}}, {counter}transitions_{{}}, {counter}publications_{{}};")
    header.write_text(source)

    # The first two forms appear only on combinational result stores. The third
    # also appears on state writes, which lack a nearby `next` declaration.
    mask_probe = "f54_count_changed |= change_mask != 0;"
    decode_probe = "const auto publish = [&](std::size_t row, std::uint8_t value) {"
    patterns = (
        (mask_probe, f"{counter}changed |= change_mask != 0;", f"{counter}publications_ += change_mask != 0;"),
        (decode_probe, decode_probe, f"++{counter}publications_;"),
    )
    probes = Counter()
    for path in model.glob("grhsim_LogPerfEndpoint_tu*.cpp"):
        statements = path.read_text().splitlines(keepends=True)
        result = []
        previous = []
        for line in statements:
            stripped = line.strip()
            if stripped == f"{counter}exec_.fill(0);":
                result.append(line.replace(stripped, f"{counter}publications_ = 0;"))
                probes["initialization"] += 1
            if stripped.startswith(f"{counter}changed |= next != "):
                result.append(line.replace(f"{counter}changed |= ", f"{counter}publications_ += "))
                probes["plain_result"] += 1
            if (stripped == f"{counter}changed = true;" and len(previous) >= 2
                    and previous[-1].startswith("if (next != ")
                    and previous[-2].startswith("const auto& next = ")):
                result.append(line.replace(stripped, f"++{counter}publications_;"))
                probes["guarded_result"] += 1
            result.append(line)
            for label, statement, addition in patterns:
                if stripped == statement:
                    result.append(line.replace(stripped, addition))
                    probes[label] += 1
            if stripped and not stripped.startswith("#line "):
                previous = [*previous[-1:], stripped]
        if result != statements:
            path.write_text("".join(result))
    if probes["initialization"] != 1 or not probes[mask_probe]:
        raise ValueError(f"missing expected staged publication probes: {probes}")
    (model / "dynamic-count-publications.json").write_text(json.dumps(probes, indent=2) + "\n")


def read_snapshot(path, nodes, cycle):
    payload = path.read_bytes()
    header_size = 8 * 8
    if len(payload) != header_size + 16 * nodes:
        raise ValueError(f"bad snapshot size {len(payload)} in {path}")
    version, size, observed_cycle, evals, rounds, attempts, transitions, publications = struct.unpack_from("=8Q", payload)
    if (version, size, observed_cycle, evals) != (2, nodes, cycle, (cycle + RESET_EDGES) * 2):
        raise ValueError(f"bad snapshot boundary or schema in {path}")
    counters = struct.unpack_from(f"={2 * nodes}Q", payload, header_size)
    return (evals, rounds, attempts, transitions, publications), counters[:nodes], counters[nodes:]


def write_json(path, records):
    path.write_text(json.dumps(records, indent=2) + "\n")


def summarize_event(model, output):
    with (model / "dynamic-count-nodes.tsv").open(newline="") as source:
        reader = csv.DictReader(source, delimiter="\t")
        type_field = "kind" if "kind" in (reader.fieldnames or ()) else "event"
        if not {"node", type_field, "operations"}.issubset(reader.fieldnames or ()):
            raise ValueError("dynamic-count-nodes.tsv must contain node, kind/event, and operations columns")
        nodes = list(reader)
    start, start_exec, start_changed = read_snapshot(output / "counts.8000.bin", len(nodes), START)
    end, end_exec, end_changed = read_snapshot(output / "counts.latest.bin", len(nodes), END)
    evals, rounds, attempts, transitions, publications = (b - a for a, b in zip(start, end))
    if not (evals == COUNT * 2 and rounds >= evals and 0 <= transitions <= attempts and publications >= 0):
        raise ValueError(f"inconsistent event counter deltas: {start} to {end}")

    columns = ("node", type_field, "members", "executions", "changed", "executed_members")
    groups = defaultdict(Counter)
    with (output / "nodes.tsv").open("w", newline="") as destination:
        writer = csv.writer(destination, delimiter="\t", lineterminator="\n")
        writer.writerow(columns)
        for index, node in enumerate(nodes):
            if int(node["node"]) != index:
                raise ValueError(f"out-of-order staged node {index}")
            executions = end_exec[index] - start_exec[index]
            changed = end_changed[index] - start_changed[index]
            members = int(node["operations"])
            if not (members >= 1 and 0 <= changed <= executions):
                raise ValueError(f"invalid counts for staged node {index}")
            writer.writerow((index, node[type_field], members, executions, changed, members * executions))
            for group in ("all", node[type_field]):
                groups[group].update(nodes=1, members=members, executions=executions, changed=changed,
                                     executed_members=members * executions, unchanged=executions - changed)
    for row in groups.values():
        for field in ("executions", "changed", "unchanged", "executed_members"):
            row[field + "_per_cycle"] = row[field] / COUNT
        row["unchanged_share"] = row["unchanged"] / row["executions"] if row["executions"] else None
    write_json(output / "summary.json", {
        "window": [START, END], "cycles": COUNT, "evals_per_cycle": evals / COUNT,
        "rounds_per_cycle": rounds / COUNT, "activity_bit_attempts_per_cycle": attempts / COUNT,
        "activity_bit_transitions_per_cycle": transitions / COUNT,
        "changed_persistent_combinational_publications_per_cycle": publications / COUNT,
        "publication_probes": json.loads((model / "dynamic-count-publications.json").read_text()),
        "groups": groups,
    })


def fields(line, prefix):
    result = {}
    for field in line.removeprefix(prefix).split():
        key, value = field.split("=", 1)
        result[key] = int(value)
    return result


def summarize_gsim(model, output):
    runtime_prefix = "[GSIM_RUNTIME_PROFILE] "
    log = (output / "run.log").read_text().splitlines()
    windows = [fields(line, PREFIX) for line in log if line.startswith(PREFIX)]
    counters = [fields(line, runtime_prefix) for line in log if line.startswith(runtime_prefix)]
    if windows != [{"first_step": RESET_EDGES + START, "last_step": RESET_EDGES + END}] or len(counters) != 1:
        raise ValueError(f"bad GSIM run window or runtime profile: {windows}, {counters}")

    weights = defaultdict(dict)
    weight_names = {"Node": "members", "RefENode": "ref_enodes", "NonRefENode": "non_ref_enodes"}
    pattern = re.compile(r"\s*runtimeProfile(Node|RefENode|NonRefENode)Weight\[(\d+)\] = (\d+);")
    for path in model.glob("LogPerfEndpoint*.cpp"):
        with path.open() as stream:
            for line in stream:
                if match := pattern.fullmatch(line.rstrip("\n")):
                    key, node, value = match.groups()
                    weights[int(node)][weight_names[key]] = int(value)
    stats = json.loads((model / "LogPerfEndpoint_supernode_stats.json").read_text())
    with (output / "fires.tsv").open(newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    if len(rows) != len(weights) or len(rows) != stats["supernodes"]:
        raise ValueError(f"inconsistent GSIM firing, weight, and emitted node counts: {len(rows)}, {len(weights)}, {stats['supernodes']}")

    totals = Counter()
    columns = ("supernode_id", "fires", "members", "ref_enodes", "non_ref_enodes")
    with (output / "nodes.tsv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, columns, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for index, row in enumerate(rows):
            node, fires = int(row["supernode_id"]), int(row["f"])
            if node != index or not 0 <= fires <= COUNT:
                raise ValueError(f"invalid GSIM firing row: {row}")
            weight = weights[node]
            writer.writerow({"supernode_id": node, "fires": fires, **weight})
            totals.update(active_supernodes=fires, nodes=fires * weight["members"],
                          ref_enodes=fires * weight["ref_enodes"], non_ref_enodes=fires * weight["non_ref_enodes"])
    totals["total_enodes"] = totals["ref_enodes"] + totals["non_ref_enodes"]
    if totals != counters[0]:
        raise ValueError(f"GSIM generated weights disagree with its runtime totals: {totals}, {counters}")
    write_json(output / "summary.json", {
        "window": [START, END], "cycles": COUNT, "emitted_supernodes": len(rows),
        "emitted_members": sum(row["members"] for row in weights.values()),
        "totals": totals, "per_cycle": {key: value / COUNT for key, value in totals.items()},
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = {"prepare-event": prepare_event,
               "summarize-event": summarize_event, "summarize-gsim": summarize_gsim}
    parser.add_argument("action", choices=actions)
    parser.add_argument("model", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if args.action.startswith("summarize-") and args.output is None:
        parser.error("summary requires an output directory")
    paths = (args.model, args.output) if args.output is not None else (args.model,)
    actions[args.action](*paths)


if __name__ == "__main__":
    main()
