#!/usr/bin/env python3
"""Aggregate the final GSIM group, member, and data-read exports for F56."""

import argparse
from array import array
from collections import Counter
import csv
from dataclasses import dataclass, field
import gzip
import io
import json
from pathlib import Path


NODE_TYPES = (
    "NODE_INVALID", "NODE_REG_SRC", "NODE_REG_DST", "NODE_SPECIAL", "NODE_INP",
    "NODE_OUT", "NODE_MEMORY", "NODE_READER", "NODE_WRITER", "NODE_READWRITER",
    "NODE_INFER", "NODE_OTHERS", "NODE_REG_RESET", "NODE_EXT_IN", "NODE_EXT_OUT",
    "NODE_EXT",
)
WRITE_TYPES = ("NODE_REG_DST", "NODE_WRITER", "NODE_READWRITER", "NODE_REG_RESET")
PHASE_COLUMNS = ("phase", "supernodes", "reset_groups")
GROUP_COLUMNS = ("supernode_id", "is_reset_group", "is_emitted")
NODE_COLUMNS = (
    "id", "supernode_id", "type", "width", "name", "module_def", "is_reset_group",
    "instance_path", "is_emitted",
)
EDGE_COLUMNS = ("producer_node_id", "reader_supernode_id", "is_state_read")
MODULE_COLUMNS = (
    "member_nodes", "supernodes", "cross_instance_supernodes", "xv",
    "xv_including_state_read", "xv_excluding_state_read", "xv_state_read", "final_graph_member_nodes",
    "final_graph_supernodes", "final_graph_cross_instance_supernodes", "emitted_xv",
    "emitted_xv_including_state_read", "emitted_xv_excluding_state_read", "emitted_xv_state_read",
)


def read_tsv(path, header):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream, delimiter="\t", strict=True)
        actual_header = tuple(next(rows, ()))
        if actual_header != header:
            raise ValueError(f"{path}: expected columns {header}, got {actual_header}")
        for row in rows:
            if len(row) != len(header):
                raise ValueError(f"{path}:{rows.line_num}: expected {len(header)} columns")
            yield row


def read_phases(path):
    phases = {}
    for phase, ordinary, reset in read_tsv(path, PHASE_COLUMNS):
        if phase in phases:
            raise ValueError(f"{path}: duplicate phase {phase}")
        phases[phase] = {"supernodes": int(ordinary), "dedicated_reset_groups": int(reset)}
    if not phases:
        raise ValueError(f"{path}: missing phases")
    return phases


def flag(value):
    if value not in ("0", "1"):
        raise ValueError(f"Expected 0 or 1, got {value!r}")
    return value == "1"


@dataclass
class Group:
    reset: bool
    emitted: bool
    types: Counter = field(default_factory=Counter)
    scopes: Counter = field(default_factory=Counter)


@dataclass
class Scope:
    path: str
    module: str
    counts: Counter = field(default_factory=Counter)


def read_groups(path):
    groups = [None]
    group_indexes = {}
    for group, reset, emitted in read_tsv(path, GROUP_COLUMNS):
        group_id = int(group)
        if group_id in group_indexes:
            raise ValueError(f"{path}: duplicate supernode {group}")
        group_indexes[group_id] = len(groups)
        groups.append(Group(flag(reset), flag(emitted)))
    return groups, group_indexes


def read_members(path, groups, group_indexes, member_output, snapshot):
    node_groups = array("I", [0])
    node_scopes = array("I", [0])
    scopes = [None]
    scope_indexes = {}
    rows = read_tsv(path, NODE_COLUMNS)
    if member_output is not None:
        writer = csv.writer(member_output, delimiter="\t", lineterminator="\n")
        writer.writerow(NODE_COLUMNS)
    for row in rows:
        node, group, node_type, width, name, module, reset, instance, emitted = row
        node_id = int(node)
        if node_id <= 0:
            raise ValueError(f"Invalid Node ID {node_id} for {name}")
        int(width)
        group_index = group_indexes[int(group)]
        owner = groups[group_index]
        if flag(reset) != owner.reset or flag(emitted) != owner.emitted:
            raise ValueError(f"Inconsistent flags for Node {node_id} in supernode {group}")
        missing = node_id + 1 - len(node_groups)
        if missing > 0:
            node_groups.extend(array("I", [0]) * missing)
            if member_output is not None:
                node_scopes.extend(array("I", [0]) * missing)
        if node_groups[node_id]:
            raise ValueError(f"Duplicate Node ID {node_id}")
        node_groups[node_id] = group_index
        if member_output is None:
            continue
        if node_type not in NODE_TYPES:
            raise ValueError(f"Unknown GSIM Node type {node_type!r} for {name}")
        owner.types[node_type] += 1
        if instance not in scope_indexes:
            scope_indexes[instance] = len(scopes)
            scopes.append(Scope(instance, module))
        scope_index = scope_indexes[instance]
        scope = scopes[scope_index]
        if scope.module != module:
            raise ValueError(f"Inconsistent module definition for instance {instance!r}")
        node_scopes[node_id] = scope_index
        owner.scopes[scope_index] += 1
        if not owner.reset:
            scope.counts["final_graph_member_nodes"] += 1
            if owner.emitted or snapshot:
                scope.counts["member_nodes"] += 1
        writer.writerow(row)
    return node_groups, node_scopes, scopes


def histogram_bin(size):
    if size <= 15:
        return str(size)
    if size <= 20:
        return "16-20"
    if size <= 35:
        return "21-35"
    if size <= 64:
        return "36-64"
    if size <= 128:
        return "65-128"
    return "129+"


def member_summary(groups):
    histogram_values = [str(n) for n in range(16)] + ["16-20", "21-35", "36-64", "65-128", "129+"]
    histogram = dict.fromkeys(histogram_values, 0)
    types = Counter(dict.fromkeys(NODE_TYPES, 0))
    summary = {
        "supernodes": 0,
        "total_nodes": 0,
        "singleton_supernodes": 0,
        "supernodes_with_write": 0,
        "supernodes_with_special": 0,
        "max_members": 0,
        "member_histogram": histogram,
        "nodes_by_type": types,
    }
    for group in groups:
        size = sum(group.types.values())
        histogram[histogram_bin(size)] += 1
        types.update(group.types)
        summary["supernodes"] += 1
        summary["total_nodes"] += size
        summary["singleton_supernodes"] += size == 1
        summary["supernodes_with_write"] += any(group.types[node_type] for node_type in WRITE_TYPES)
        summary["supernodes_with_special"] += bool(group.types["NODE_SPECIAL"])
        summary["max_members"] = max(summary["max_members"], size)
    return summary


def record_group_ownership(groups, scopes, snapshot):
    unattributed = Scope("(unattributed)", "")
    for group in groups:
        if group.reset:
            continue
        scope = unattributed
        if group.scopes:
            scope_index = min(group.scopes, key=lambda idx: (-group.scopes[idx], scopes[idx].path))
            scope = scopes[scope_index]
        counts = scope.counts
        cross_instance = len(group.scopes) > 1
        counts["final_graph_supernodes"] += 1
        counts["final_graph_cross_instance_supernodes"] += cross_instance
        if group.emitted or snapshot:
            counts["supernodes"] += 1
            counts["cross_instance_supernodes"] += cross_instance
    if unattributed.counts:
        scopes.append(unattributed)


def xv_summary(masks):
    counts = Counter(masks)
    return {
        "state_read": counts[2] + counts[3],
        "excluding_state_read": counts[1] + counts[3],
        "including_state_read": counts[1] + counts[2] + counts[3],
    }


class Crossings:
    def __init__(self, node_count, group_count, minimal):
        self.value_masks = bytearray(node_count)
        self.value_reader_masks = {} if not minimal else None
        self.directed_group_masks = {} if not minimal else None
        self.group_count = group_count

    def add(self, node, source, target, mask):
        self.value_masks[node] |= mask
        if self.value_reader_masks is None:
            return
        value_reader = node * self.group_count + target
        directed_group = source * self.group_count + target
        self.value_reader_masks[value_reader] = self.value_reader_masks.get(value_reader, 0) | mask
        self.directed_group_masks[directed_group] = self.directed_group_masks.get(directed_group, 0) | mask

    def summarize(self):
        report = {"unique_values": xv_summary(self.value_masks)}
        if self.value_reader_masks is not None:
            report["value_reader_supernode_pairs"] = xv_summary(self.value_reader_masks.values())
            report["directed_supernode_pairs"] = xv_summary(self.directed_group_masks.values())
        return report


def read_crossings(path, node_groups, groups, group_indexes, minimal):
    emitted = Crossings(len(node_groups), len(groups), minimal)
    graph = Crossings(len(node_groups), len(groups), minimal)
    for producer, reader, state in read_tsv(path, EDGE_COLUMNS):
        node = int(producer)
        if not 0 < node < len(node_groups) or not node_groups[node]:
            raise ValueError(f"Read of Node {node} without exported membership")
        source = node_groups[node]
        target = group_indexes[int(reader)]
        if source == target or groups[source].reset or groups[target].reset:
            continue
        mask = 2 if flag(state) else 1
        graph.add(node, source, target, mask)
        if groups[source].emitted and groups[target].emitted:
            emitted.add(node, source, target, mask)
    return emitted, graph


def record_value_ownership(crossings, node_scopes, scopes, prefix):
    for node, mask in enumerate(crossings.value_masks):
        if not mask:
            continue
        counts = scopes[node_scopes[node]].counts
        counts[f"{prefix}xv"] += True
        counts[f"{prefix}xv_excluding_state_read"] += bool(mask & 1)
        counts[f"{prefix}xv_state_read"] += bool(mask & 2)
        counts[f"{prefix}xv_including_state_read"] += 1


def module_buckets(scopes, depth, required_instance):
    totals = {}
    for scope in scopes:
        if not scope.counts:
            continue
        path = scope.path
        if required_instance and (path == required_instance or path.startswith(required_instance + ".")):
            prefix = required_instance
        else:
            prefix = ".".join(path.split(".")[:depth]) if path else "(top)"
        totals.setdefault(prefix, Counter()).update(scope.counts)
    return totals


def write_module_rows(path, header, rows):
    temporary = path.with_name(path.name + ".partial")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow([header, *MODULE_COLUMNS])
        for owner, counts in sorted(rows.items(), key=lambda item: (-item[1]["supernodes"], item[0])):
            writer.writerow([owner, *(counts[column] for column in MODULE_COLUMNS)])
    temporary.replace(path)


def reference_path(path):
    absolute = path.resolve()
    if absolute.is_relative_to(Path.cwd()):
        return str(absolute.relative_to(Path.cwd()))
    return str(absolute)


def section_phases(args, raw):
    phases = read_phases(raw / "phases.tsv")
    result = {"phases": [{"phase": phase, **counts} for phase, counts in phases.items()]}
    if args.native_phase_counts:
        native_phases = read_phases(args.native_phase_counts)
        common = [phase for phase in phases if phase in native_phases]
        if not common:
            raise ValueError("No common phases for comparison")
        if not args.snapshot_stage and len(common) != len(phases):
            raise ValueError(f"Missing native counts for stages {set(phases) - set(native_phases)}")
        result["phase_comparison"] = {
            "path": reference_path(args.native_phase_counts),
            "phases": [{"phase": phase, "native": native_phases[phase], "with_stats": phases[phase]}
                       for phase in common],
            "identical": all(native_phases[phase] == phases[phase] for phase in common),
        }
        if not result["phase_comparison"]["identical"]:
            raise ValueError(f"Phase counts diverge from {args.native_phase_counts}")
    return phases, result


def read_timing(path, snapshot):
    if path.exists():
        for line in reversed(path.read_text(encoding="utf-8").splitlines()):
            if "\t" in line:
                seconds, max_rss = line.split("\t")
                return {"wall_seconds": float(seconds), "max_rss_kib": int(max_rss)}
    if snapshot:
        return {"wall_seconds": None, "max_rss_kib": None}
    raise ValueError(f"Missing GNU time counters in {path}")


def aggregate(args):
    raw = args.raw_dir
    output = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    suffix = f"cap{args.capacity}"
    timing = read_timing(args.timing, args.snapshot_stage)
    phases, phase_results = section_phases(args, raw)
    graph_phase = phases[args.snapshot_stage or "cppEmitter.graph"]
    emitted_phase = phases.get("cppEmitter.emitted")
    groups, group_indexes = read_groups(raw / "groups.tsv")
    graph_groups = [group for group in groups[1:] if not group.reset]
    emitted_groups = [group for group in graph_groups if group.emitted]
    reset_groups = [group for group in groups[1:] if group.reset]
    if len(graph_groups) != graph_phase["supernodes"] or len(reset_groups) != graph_phase["dedicated_reset_groups"]:
        raise ValueError("Exported groups disagree with the final graph phase counts")
    emitted_reset = sum(group.emitted for group in reset_groups)
    if not args.snapshot_stage and (len(emitted_groups) != emitted_phase["supernodes"]
                                   or emitted_reset != emitted_phase["dedicated_reset_groups"]):
        raise ValueError("Exported groups disagree with the cppEmitter emission phase counts")
    members_path = output / f"members-{suffix}.tsv.gz"
    member_temporary = members_path.with_name(members_path.name + ".partial")
    if args.minimal:
        node_groups, node_scopes, scopes = read_members(raw / "nodes.tsv", groups, group_indexes,
                                                       None, args.snapshot_stage)
    else:
        with member_temporary.open("wb") as binary:
            with gzip.GzipFile(filename="", fileobj=binary, mode="wb", compresslevel=1, mtime=0) as compressed:
                with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as stream:
                    node_groups, node_scopes, scopes = read_members(raw / "nodes.tsv", groups, group_indexes,
                                                                   stream, args.snapshot_stage)
    emitted_xv, graph_xv = read_crossings(raw / "edges.tsv", node_groups, groups, group_indexes, args.minimal)
    report = {
        "schema_version": 1,
        "input": reference_path(args.input),
        "input_sha256": args.input_sha256,
        "top": args.top,
        "gsim_revision": args.gsim_revision,
        "command_line": args.command_line,
        "capacity": args.capacity,
        "timing": timing,
        **phase_results,
        "sn": {"main_stage": args.snapshot_stage or "cppEmitter.emitted",
               "main": len(graph_groups) if args.snapshot_stage else len(emitted_groups),
               "emitted": len(emitted_groups) if not args.snapshot_stage else None,
               "final_graph": len(graph_groups), "dedicated_reset_groups": len(reset_groups),
               "dedicated_reset_groups_emitted": emitted_reset if not args.snapshot_stage else None},
        "xv": graph_xv.summarize(),
        "xv_emitted": emitted_xv.summarize() if not args.snapshot_stage else None,
        "xv_main": "xv.unique_values.including_state_read",
    }
    if not args.minimal:
        record_group_ownership(groups[1:], scopes, args.snapshot_stage)
        record_value_ownership(graph_xv, node_scopes, scopes, "")
        if not args.snapshot_stage:
            record_value_ownership(emitted_xv, node_scopes, scopes, "emitted_")
        scope_list = scopes[1:]
        if args.required_instance and not any(scope.path == args.required_instance for scope in scope_list):
            raise ValueError(f"Required instance {args.required_instance!r} is absent from the member export")
        depth, instance_rows = min(
            ((depth, module_buckets(scope_list, depth, args.required_instance)) for depth in range(4, 7)),
            key=lambda item: (abs(len(item[1]) - 300), item[0]),
        )
        if args.required_instance and args.required_instance not in instance_rows:
            raise ValueError(f"Required instance {args.required_instance!r} has no ordinary graph attribution")
        definition_rows = {}
        for scope in scope_list:
            if scope.counts:
                definition_rows.setdefault(scope.module or "(unknown)", Counter()).update(scope.counts)
        modules_path = output / f"modules-{suffix}.tsv"
        definitions_path = output / f"module-definitions-{suffix}.tsv"
        write_module_rows(modules_path, "instance_path", instance_rows)
        write_module_rows(definitions_path, "module_definition", definition_rows)
        member_temporary.replace(members_path)
        report.update({
            "members": member_summary(graph_groups if args.snapshot_stage else emitted_groups),
            "members_final_graph": member_summary(graph_groups),
            "members_dedicated_reset": member_summary(reset_groups),
            "modules": {
                "prefix_depth": depth,
                "retained_instance": args.required_instance,
                "instance_rows": len(instance_rows),
                "definition_rows": len(definition_rows),
                "cross_instance_supernodes": sum(row["cross_instance_supernodes"] for row in instance_rows.values()),
                "final_graph_cross_instance_supernodes": sum(
                    row["final_graph_cross_instance_supernodes"] for row in instance_rows.values()),
            },
            "artifacts": {"members": reference_path(members_path), "modules": reference_path(modules_path),
                          "module_definitions": reference_path(definitions_path)},
        })
    report_path = output / f"structure-{suffix}.json"
    temporary = report_path.with_name(report_path.name + ".partial")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(report_path)
    print(report_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--capacity", type=int, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--gsim-revision", required=True)
    parser.add_argument("--command-line", required=True)
    parser.add_argument("--timing", type=Path, required=True)
    parser.add_argument("--top", required=True)
    parser.add_argument("--native-phase-counts", type=Path)
    parser.add_argument("--snapshot-stage", help="Use this graph snapshot if cppEmitter did not complete")
    parser.add_argument("--required-instance")
    parser.add_argument("--minimal", action="store_true", help="Keep only phase and unique-value counts")
    aggregate(parser.parse_args())


if __name__ == "__main__":
    main()
