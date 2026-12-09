from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import re
from statistics import median

from scripts.grhsim.compare_semantic_ownership import read_ownership_rows


SIDECAR = "semantic-ownership.tsv"
CHECKS = ("ownership", "rule1", "rule2", "rule3", "activation", "two_layer")
CHECK_SUMMARY = re.compile(
    r"event verification summary: "
    + " ".join(rf"{check}=(\d+)" for check in CHECKS)
    + r"(?:\s|$)"
)
RULE_LABELS = {
    "a2_same_state": "A2 同状态",
    "a2_same_guard": "A2 同守卫",
    "a2_call": "A2 调用",
    "a2_absorb": "A2 私有锥",
    "a3": "A3 归属",
    "decode_family": "解码族",
    "fixed_point": "不动点",
    "sample": "采样",
    "external": "外部函数",
}
KIND_LABELS = {"effect": "效果", "expression": "表达式", "indivisible": "不可拆"}


@dataclass(slots=True)
class Node:
    kind: bytes
    rules: bytes
    is_effect: bool
    operations: int = 0
    write_ports: int = 0
    absorbed: int = 0


def load_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def count_ownership(path, top_count):
    nodes = {}
    omitted = Counter()
    with path.open("rb") as stream:
        for op_id, node_id, kind, rules, role, state_id in read_ownership_rows(stream):
            if kind in (b"unscheduled", b"nba"):
                omitted[kind] += 1
                continue
            node = nodes.get(node_id)
            if node is None:
                node = nodes[node_id] = Node(kind, rules, kind == b"effect")
            elif (node.kind, node.rules) != (kind, rules):
                raise ValueError(f"{path}: inconsistent metadata for node {node_id} at operation {op_id}")
            if (role == b"write") != (state_id != 0):
                raise ValueError(f"{path}: inconsistent write state for operation {op_id}")
            node.operations += 1
            node.is_effect |= role == b"effect"
            node.write_ports += role == b"write"
            node.absorbed += role == b"a2_absorbed"

    sizes = [node.operations for node in nodes.values()]
    effects = sum(node.is_effect for node in nodes.values())
    kinds = Counter(node.kind.decode("ascii") for node in nodes.values())
    counts = {
        "nodes": len(nodes),
        "effect_nodes": effects,
        "expression_nodes": len(nodes) - effects,
        "node_kinds": {kind: kinds[kind] for kind in KIND_LABELS},
        "scheduled_operations": sum(sizes),
        "unscheduled_operations": omitted[b"unscheduled"],
        "nba_operations": omitted[b"nba"],
        "absorbed_operations": sum(node.absorbed for node in nodes.values()),
        "op_per_node": {
            "median": median(sizes) if sizes else 0,
            "max": max(sizes, default=0),
            "over_1000": sum(size > 1000 for size in sizes),
        },
    }
    if top_count:
        counts["largest_nodes"] = largest_nodes(path, nodes, top_count)
    return counts, Counter(sizes)


def largest_nodes(path, nodes, limit):
    ranked = sorted(nodes, key=lambda node_id: (-nodes[node_id].operations, node_id))[:limit]
    states = {node_id: set() for node_id in ranked}
    if any(nodes[node_id].write_ports for node_id in ranked):
        with path.open("rb") as stream:
            for _, node_id, _, _, role, state_id in read_ownership_rows(stream):
                if role == b"write" and node_id in states:
                    states[node_id].add(state_id)
    result = []
    for node_id in ranked:
        node = nodes[node_id]
        rules = node.rules.decode("ascii").split(",") if node.rules != b"-" else []
        result.append({
            "node_id": node_id,
            "kind": node.kind.decode("ascii"),
            "operations": node.operations,
            "rules": rules,
            "write_ports": node.write_ports,
            "write_states": len(states[node_id]),
            "absorbed_operations": node.absorbed,
        })
    return result


def measure(run, top_count, baseline=None):
    if (run / "exit-status").read_text(encoding="utf-8").strip() != "0":
        raise ValueError(f"{run}: partition replay failed")
    verifier = CHECK_SUMMARY.findall((run / "run.log").read_text(encoding="utf-8"))
    if len(verifier) != 1:
        raise ValueError(f"{run}: expected one event verifier summary, found {len(verifier)}")
    checks = dict(zip(CHECKS, map(int, verifier[0])))

    model = load_json(run / "model.json")
    event_stats = model["event_two_layer"]
    counts, sizes = count_ownership(run / SIDECAR, top_count)
    if model["capacity"] != 1:
        raise ValueError(f"{run}: expected one semantic node per supernode")
    reference = {
        "nodes": model["node_count"],
        "effect_nodes": event_stats["effect_nodes"],
        "expression_nodes": event_stats["expression_nodes"],
        "absorbed_operations": event_stats["absorbed_operations"],
        "nba_operations": event_stats["peeled_writers"],
    }
    for key, expected in reference.items():
        if counts[key] != expected:
            raise ValueError(f"{run}: sidecar {key}={counts[key]} differs from partition stats {expected}")
    if sizes != {int(size): count for size, count in model["size_distribution"].items()}:
        raise ValueError(f"{run}: sidecar op/node histogram differs from partition stats")

    counts.update({
        "run": run.name,
        "xv_ordinary": model["cross_node_values"],
        "xv_state_reads": event_stats["state_read_values"],
        "top_supernodes": event_stats["top_nodes"],
        "empty_supernodes": event_stats["empty_nodes"],
        "distinct_gate_events": event_stats["distinct_gate_events"],
        "top_gate_events": event_stats["top_gate_events"][:5],
        "verifier_checks": checks,
        "verifier_violations": sum(checks.values()),
    })
    if baseline is not None:
        counts["r02_effect_nodes"] = load_json(baseline)["aggregation"]["effect_nodes"]["total"]
    return counts


def print_summary(rows):
    print("| 图 | node | 效果 | 表达式 | R02 效果 | op/node 中位数 | 最大 | >1,000 | XV 普通 | XV 状态读 | ⊤ 箱 | ∅ 箱 | ∅ 运算 | 违例 |")
    print("| --- | " + " | ".join(["---:"] * 13) + " |")
    for row in rows:
        sizes = row["op_per_node"]
        values = (row["nodes"], row["effect_nodes"], row["expression_nodes"], row.get("r02_effect_nodes", "—"),
                  sizes["median"], sizes["max"], sizes["over_1000"], row["xv_ordinary"], row["xv_state_reads"],
                  row["top_supernodes"], row["empty_supernodes"], row["unscheduled_operations"],
                  row["verifier_violations"])
        formatted = [f"{value:,}" if isinstance(value, (int, float)) else value for value in values]
        print(f"| {row['run']} | " + " | ".join(formatted) + " |")

    print("\n| 图 | `sn_event` 的前五种边沿集合及超节点数 |")
    print("| --- | --- |")
    for row in rows:
        events = [f"`{' + '.join(event['event'])}` {event['nodes']:,}" for event in row["top_gate_events"]]
        print(f"| {row['run']} | {'，'.join(events) or '—'} |")


def print_largest(rows):
    for row in rows:
        if "largest_nodes" not in row:
            continue
        print(f"\n{row['run']} 的大 node 按运算数降序排列，同数按稳定标识升序。\n")
        print("| node ID | 种类 | 运算 | 形成规则 | 写口 | 状态 | 吸收运算 |")
        print("| ---: | --- | ---: | --- | ---: | ---: | ---: |")
        for node in row["largest_nodes"]:
            rules = "、".join(RULE_LABELS[rule] for rule in node["rules"])
            print(f"| {node['node_id']} | {KIND_LABELS[node['kind']]} | {node['operations']:,} | {rules or '单运算'} | "
                  f"{node['write_ports']:,} | {node['write_states']:,} | {node['absorbed_operations']:,} |")


def main():
    parser = argparse.ArgumentParser(description="Summarize F58 semantic ownership replay artifacts")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--micro-manifest", type=Path)
    parser.add_argument("--r02-root", type=Path)
    parser.add_argument("--top-nodes", type=int, default=0)
    parser.add_argument("--json-output", type=Path, required=True)
    arguments = parser.parse_args()
    if (arguments.micro_manifest is None) != (arguments.r02_root is None):
        parser.error("--micro-manifest and --r02-root must be given together")
    if arguments.top_nodes < 0:
        parser.error("--top-nodes must be nonnegative")

    if arguments.micro_manifest:
        modules = load_json(arguments.micro_manifest)
        rows = [measure(arguments.run_dir / module, arguments.top_nodes,
                        arguments.r02_root / module / "effect-census.json") for module in modules]
    else:
        rows = [measure(arguments.run_dir, arguments.top_nodes)]
    with arguments.json_output.open("w", encoding="utf-8") as stream:
        json.dump(rows, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print_summary(rows)
    print_largest(rows)
    return int(any(row["verifier_violations"] for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
