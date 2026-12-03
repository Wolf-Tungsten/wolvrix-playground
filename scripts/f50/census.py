"""Inspect the frozen event-model graph without loading its SemanticTree."""

import argparse
from array import array
from collections import Counter, defaultdict
from functools import cache
from itertools import accumulate
import json
from pathlib import Path
import re

from grhsim_grh_reader import READ_KINDS, STATE_KINDS, WRITE_KINDS, attribute


CALLS = {"grhsim.systemTask", "grhsim.dpicCall"}
OWNER = re.compile(rb'"grhsim.partition": \{"t": "string\[\]", "vs": \["(compute|commit)", "([^"]+)", "([^"]+)"\]')
PREFIX = re.compile(rb'        \{"id": (\d+), "sym": ".+?", "kind": "([^"]+)", "in": \[([0-9, ]*)\], "out": \[([0-9, ]*)\]')
NBA = b'"grhsim.partition": {"t": "string[]", "vs": ["nba"]}'
SUPER = re.compile(rb"^// (?:Extracted chunk of sn_\d+\. )?sn_\d+; execution owner=compute/([^;]+);.*\n"
                   rb"void GrhSIM_SimTop::sn_\d+(?:_chunk\d+)?\([^\n]*\)\n\{\n", re.M)
FUNCTION_END = re.compile(rb"^}\n", re.M)
DECLARATIONS = STATE_KINDS | READ_KINDS | WRITE_KINDS | CALLS


def values(encoded):
    return list(map(int, encoded.split(b", "))) if encoded else []


class Owners:
    """Dense arrays for the large operation/value tables in pretty-compact JSON."""

    def __init__(self, track_uses, track_reads):
        self.ids = {}
        self.names = ["external"]
        self.by_value = array("I", [0]) if track_uses else None
        self.uses = array("I") if track_uses else None
        self.state_reads = Counter()
        self.readers = defaultdict(set) if track_reads else None

    def owner(self, name):
        index = self.ids.get(name)
        if index is None:
            index = len(self.names)
            self.ids[name] = index
            self.names.append(name.decode())
        return index

    def record(self, inputs, outputs, owner):
        if self.uses is None:
            return
        if outputs and (end := max(outputs)) >= len(self.by_value):
            self.by_value.extend(array("I", [0]) * (end - len(self.by_value) + 1))
        for value in outputs:
            self.by_value[value] = owner
        for value in inputs:
            self.uses.extend((value, owner))

    def outgoing(self):
        external = set()
        uses = iter(self.uses)
        for value, user in zip(uses, uses, strict=True):
            producer = self.by_value[value] if value < len(self.by_value) else 0
            if producer and producer != user:
                external.add(producer)
        return external


def load(path, track_uses, track_reads=False):
    owners = Owners(track_uses, track_reads)
    operations = Counter()
    states = {}
    definitions = {}
    writers = defaultdict(list)
    calls = []
    metadata = None
    with path.open("rb") as source:
        for line in source:
            if line.startswith(b'      "metadata": '):
                metadata = json.loads(line[len(b'      "metadata": '):].strip().removesuffix(b","))
            if line == b'        "out": [\n':
                break
        for line in source:
            if line.startswith(b"        ]"):
                break
            if line.startswith(b"          {"):
                port = json.loads(line.strip().removesuffix(b","))
                owners.record([port["val"]], [], 0)
        for line in source:
            if line == b'      "ops": [\n':
                break
        else:
            raise ValueError("Missing pretty-compact GRH operation table")
        for line in source:
            if line == b"      ]\n":
                break
            match = PREFIX.match(line)
            if match is None:
                raise ValueError(f"Unexpected pretty-compact operation row {line[:100]!r}")
            kind = match[2].decode()
            partition = OWNER.search(line)
            owner = owners.owner(partition[2]) if partition else 0
            inputs = values(match[3])
            outputs = values(match[4])
            if kind not in WRITE_KINDS and partition and partition[1] == b"commit":
                # A constant cloned into Commit has no Compute boundary.
                continue
            owners.record(inputs, outputs, owner)
            if owner:
                operations[owner] += 1
            if kind in DECLARATIONS:
                op = json.loads(line.strip().removesuffix(b","))
                if kind in STATE_KINDS:
                    states[op["sym"]] = (op["id"], attribute(op, "width"), bool(attribute(op, "shape")))
                elif kind in READ_KINDS:
                    if owner:
                        owners.state_reads[owner] += 1
                        if owners.readers is not None:
                            key = "latchSymbol" if kind == "grh.latchReadPort" else "regSymbol"
                            owners.readers[attribute(op, key)].add(owner)
                elif kind in WRITE_KINDS:
                    latch = kind == "grhsim.latchWritePort"
                    target = attribute(op, "latchSymbol" if latch else "regSymbol")
                    writers[target].append((attribute(op, "writerOrder"), op["id"], -1 if NBA in line else owner,
                                            None if latch else inputs[0], inputs if latch else inputs[1:]))
                elif attribute(op, "procKind") != "initial":
                    clocked = attribute(op, "eventDriven", False)
                    calls.append((op["id"], owner, bool(outputs), inputs[0] if clocked else None))
                    if kind == "grhsim.systemTask" and attribute(op, "name") in ("strobe", "monitor"):
                        owners.record(inputs[2:], [], 0)
            if b'"vs": ["event"' in line or kind == "grh.constant":
                for value in outputs:
                    if kind == "grh.constant" and b'"v": "1\'h1"' not in line:
                        continue
                    definitions[value] = (kind, inputs)
        else:
            raise ValueError("Unterminated GRH operation table")
    if metadata is None:
        raise ValueError("Missing pretty-compact GRH graph metadata")
    return owners, definitions, states, writers, calls, operations, metadata


def quantiles(samples):
    samples.sort()
    if not samples:
        return {}
    last = len(samples) - 1
    return {f"p{q}": samples[last * q // 100] for q in (0, 25, 50, 75, 90, 95, 99, 100)}


def source_bytes(model):
    sizes = Counter()
    for path in model.glob("grhsim_SimTop_tu*.cpp"):
        data = path.read_bytes()
        for match in SUPER.finditer(data):
            end = FUNCTION_END.search(data, match.end())
            sizes[match[1].decode()] += end.end() - match.start()
    return sizes


def anti_dependency_components(path):
    owners, _, _, writers, _, _, metadata = load(path, track_uses=False, track_reads=True)
    order = metadata["grhsim.computePartitionOrder"]["vs"]
    order_index = {owners.ids[name.encode()]: i for i, name in enumerate(order)}
    successors = [set() for _ in order]
    predecessors = [set() for _ in order]

    def add(source, target):
        if source != target:
            successors[source].add(target)
            predecessors[target].add(source)

    edges = iter(metadata["grhsim.activityDependencyEdges"]["vs"])
    for source, target in zip(edges, edges, strict=True):
        add(source, target)
    for state, ports in writers.items():
        writer_indices = {order_index[owner] for _, _, owner, _, _ in ports if owner > 0}
        for reader in owners.readers.get(state, ()):
            for target in writer_indices:
                add(order_index[reader], target)

    # Kosaraju's finishing order followed by a walk along reversed edges.
    visited = set()
    finished = []
    for root in range(len(order)):
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, iter(successors[root]))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                finished.append(node)
                stack.pop()
            elif child not in visited:
                visited.add(child)
                stack.append((child, iter(successors[child])))
    sizes = Counter()
    visited.clear()
    for root in reversed(finished):
        if root in visited:
            continue
        visited.add(root)
        pending = [root]
        for node in pending:
            unseen = predecessors[node] - visited
            visited.update(unseen)
            pending.extend(unseen)
        if len(pending) > 1:
            sizes[len(pending)] += 1
    return dict(sorted(sizes.items()))


def candidate_stats(model, metadata, owners, operations, writer_owners, categories, peeled, calls, gsim):
    def field(name):
        return metadata["grhsim." + name]["vs"]

    order = field("computePartitionOrder")
    kinds = field("computePartitionKinds")
    gates = field("computePartitionGates")
    data_edges = field("activityDataEdges")
    dependencies = field("activityDependencyEdges")
    node_counts = Counter(kinds)
    if set(order) != set(owners.names[1:]) or node_counts["write"] != len(writer_owners):
        raise ValueError("Compute metadata does not match operation owners")
    final_writes_by_gate = Counter(gate for i, gate in enumerate(gates) if kinds[i] == "write")
    if node_counts["write"]:
        # A gate key assigned by the pass is a representative owner name. The
        # normalized list of edge values is recovered from one of its writers.
        gate_pulses = {gates[i]: next(iter(writer_owners[owners.ids[order[i].encode()]]))
                       for i in range(len(order)) if kinds[i] == "write"}
    else:
        gate_pulses = {}
    each_gate = [{"pulse_values": gate_pulses[gate], "write_supernodes": count}
                 for gate, count in final_writes_by_gate.most_common()]
    providers = {}
    edges = iter(data_edges)
    for provider, consumer in zip(edges, edges, strict=True):
        if kinds[consumer] == "write":
            providers[consumer] = max(provider, providers.get(consumer, -1))
    write_indices = [i for i in range(len(order)) if kinds[i] == "write"]
    write_owner_indices = [owners.ids[order[i].encode()] for i in write_indices]
    writes_in_compute = sum(categories["total"][f"{kind}_writers"] - peeled["total"][f"{kind}_writers"]
                            for kind in ("scalar", "array"))
    calls_in_write_groups = sum(owner in writer_owners for _, owner, _, _ in calls)
    sizes = source_bytes(model)
    byte_distances = {}
    unmeasured = []
    if sizes:
        unmeasured = [owner for owner in order if owner not in sizes]
        if not unmeasured:
            prefix = list(accumulate((sizes[owner] for owner in order), initial=0))
            byte_distances = quantiles([prefix[writer] - prefix[provider + 1]
                                        for writer, provider in providers.items()])
    return {
        "nba": {
            "supernodes": len(order),
            "supernode_kinds": node_counts,
            "data_dag_edges": len(data_edges) // 2,
            "dependency_dag_edges": len(dependencies) // 2,
            "writing_supernodes_by_gate": each_gate,
            "private_operations_in_write_supernodes":
                sum(operations[owner] for owner in write_owner_indices) - writes_in_compute - calls_in_write_groups,
            "state_reads_in_write_supernodes": sum(owners.state_reads[owner] for owner in write_owner_indices),
            "write_supernodes_without_provider": len(write_indices) - len(providers),
            "distance_to_last_provider_supernodes": quantiles(
                [writer - provider - 1 for writer, provider in providers.items()]),
            "distance_to_last_provider_cpp_bytes": byte_distances,
            "owners_without_cpp_size": unmeasured,
            "state_categories": categories,
            "peeled": peeled,
        },
        "gsim": gsim,
    }


def measure(path, model, gsim, output, nba=False, activity_graph=None):
    owners, definitions, states, writers, calls, operations, metadata = load(path, track_uses=not nba)

    @cache
    def gate(fire):
        if fire is None:
            return ()
        kind, inputs = definitions[fire]
        if kind == "grhsim.edgeDetect":
            return (fire,)
        if kind == "grh.constant":
            return ()
        if kind not in ("grh.assign", "grh.bitOr"):
            raise ValueError(f"Unsupported fire producer {kind} for v{fire}")
        return tuple(sorted({edge for value in inputs for edge in gate(value)}))

    writer_owners = defaultdict(set)
    gate_owners = defaultdict(set)
    gate_counts = Counter()
    state_categories = defaultdict(Counter)
    peeled = defaultdict(Counter)
    for target, ports in writers.items():
        segments = []
        for order, operation, owner, fire, inputs in sorted(ports):
            key = gate(fire)
            if owner > 0:
                writer_owners[owner].add(key)
                gate_owners[owner].add(key)
            gate_counts[key] += 1
            if not segments or segments[-1] != key:
                segments.append(key)
        cls = ("single_gate" if len(segments) == 1 else
               "segmented" if len(segments) == len(set(segments)) else "interleaved")
        kind = "array" if states[target][2] else "scalar"
        state_categories[cls][f"{kind}_states"] += 1
        state_categories[cls][f"{kind}_writers"] += len(ports)
        if nba:
            state_categories["total"][f"{kind}_states"] += 1
            state_categories["total"][f"{kind}_writers"] += len(ports)
            if any(owner == -1 for _, _, owner, _, _ in ports):
                if not all(owner == -1 for _, _, owner, _, _ in ports):
                    raise ValueError(f"Partially peeled state {target}")
                reason = "interleaved" if cls == "interleaved" else "cycle"
                for category in ("total", reason):
                    peeled[category][f"{kind}_states"] += 1
                    peeled[category][f"{kind}_writers"] += len(ports)

    call_stats = Counter()
    for _, owner, result, fire in calls:
        typ = "with_result" if result else "without_result"
        phase = "edge_triggered" if fire is not None else "level_sensitive"
        call_stats[f"{phase}_{typ}"] += 1
        gate_owners[owner].add(gate(fire))

    gsim_stats = json.loads(gsim.read_text())
    gsim_summary = {"supernodes": gsim_stats["supernodes"], "data_dag_edges": gsim_stats["dag_edges"]}
    if nba:
        report = candidate_stats(model, metadata, owners, operations, writer_owners, state_categories,
                                 peeled, calls, gsim_summary)
        if activity_graph:
            report["nba"]["anti_dependency_scc_size_histogram"] = anti_dependency_components(activity_graph)
        (output / "static-census.json").write_text(json.dumps(report, indent=2) + "\n")
        summary = report["nba"].copy()
        del summary["writing_supernodes_by_gate"]
        print(json.dumps(summary, indent=2))
        return
    external = owners.outgoing()
    activation = json.loads((model / "activation-stats.json").read_text())
    if len(owners.ids) != activation["compute_supernodes"]:
        raise ValueError("Frozen operation ownership differs from emitted supernode count")
    report = {
        "baseline": {
            "compute_supernodes": activation["compute_supernodes"],
            "data_dag_edges": activation["compute_data_dag_edges"],
            "dependency_dag_edges": activation["compute_dependency_dag_edges"],
            "write_supernodes": len(writer_owners),
            "write_supernodes_with_outgoing_use": len(external.intersection(writer_owners)),
            "supernodes_with_multiple_event_gates": sum(len(items) > 1 for items in gate_owners.values()),
            "writers": sum(gate_counts.values()),
            "event_call_sites": call_stats,
            "state_categories": state_categories,
            "write_supernodes_by_gate": [
                {"pulse_values": key, "writers": count,
                 "legacy_supernodes": sum(key in keys for keys in writer_owners.values())}
                for key, count in gate_counts.most_common()
            ],
        },
        "gsim": gsim_summary,
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "static-census.json").write_text(json.dumps(report, indent=2) + "\n")
    (output / "legacy-supernode-operations.json").write_text(json.dumps(
        {owners.names[index]: count for index, count in operations.items()}))
    summary = report["baseline"].copy()
    del summary["write_supernodes_by_gate"]
    print(json.dumps({"baseline": summary, "gsim": report["gsim"]}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("graph", "model", "gsim", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--nba", action="store_true")
    parser.add_argument("--activity-graph", type=Path)
    args = parser.parse_args()
    measure(args.graph, args.model, args.gsim, args.output, args.nba, args.activity_graph)


if __name__ == "__main__":
    main()
