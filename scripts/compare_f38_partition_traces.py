"""Replay and compare F38 partition traces one phase at a time."""

import argparse
from array import array
from collections import Counter, defaultdict
from contextlib import ExitStack
import json
from pathlib import Path


STAGES = (b"entry", b"mergeResetAll", b"mergeWhenNodes", b"mergeOut1", b"mergeIn1",
          b"mergeSublings", b"graphInitPartition")
ABSENT = -1
UNSEEN = len(STAGES)
TRACE_FIELDS = ("source_size", "target_size", "source_data_prev", "source_data_next",
                "source_dep_prev", "source_dep_next", "target_dep_prev", "target_dep_next")
PHASES = (b"declaration", b"event", b"commit", b"output")


def put(values, index, value):
    if index >= len(values):
        values.extend(array(values.typecode, [ABSENT]) * (index + 1 - len(values)))
    values[index] = value


def get(values, index):
    return values[index] if 0 <= index < len(values) else ABSENT


def fields(line, maxsplit=-1):
    return line.rstrip(b"\n").split(b"\t", maxsplit)


def ids(field):
    return map(int, field.split(b",")) if field else ()


def add_unique(mapping, key, value):
    old = mapping.setdefault(key, value)
    if old != value:
        mapping[key] = ABSENT


class Trace:
    """One open stream and persistent replay state, with no old snapshots retained."""

    def __init__(self, stream, engine):
        self.path = Path(stream.name)
        self.engine = engine
        self.stream = iter(stream)
        self.next_line = next(self.stream, b"")
        self.names = {}
        self.duplicate_names = {}
        self.config = None
        self.revision = None
        self.nodes = 0
        self.reset_groups = set()
        self.parents = array("i")
        self.owners = array("i")
        self.sizes = array("i")
        self.seen_nodes = bytearray()
        self.live_groups = 0
        self.sequence = 0
        self.matches = array("i")
        self.excluded = Counter()
        self.excluded_roles = array("i")
        self.entry_edges = array("Q")
        self.partition = None
        while self.next_line and not self.next_line.startswith((b"super\t", b"edge\t", b"decision\t")):
            line = self.advance()
            if line.startswith(b"graph\t"):
                self.config = fields(line)[1:]
            elif line.startswith(b"revision\t"):
                self.revision = fields(line)[1].decode()
            elif line.startswith(b"node\t"):
                self.nodes += 1
            elif line.startswith(b"special\t"):
                _, node, kind = fields(line)
                if kind in (b"sync-reset", b"async-reset"):
                    self.reset_groups.add(int(node))
            elif line.startswith(b"semantic\t"):
                _, node, _, name = fields(line, 3)
                if name:
                    node = int(node)
                    first = self.names.setdefault(name, node)
                    if first != node:
                        self.duplicate_names.setdefault(name, {first}).add(node)
            elif line.startswith(b"excluded\t"):
                self.excluded[fields(line)[4].decode()] += 1
        if self.config is None or len(self.config) != 6:
            raise ValueError(f"{self.path}: invalid partition configuration")

    def advance(self):
        line = self.next_line
        self.next_line = next(self.stream, b"")
        return line

    def root(self, group):
        while self.parents[group] != group:
            self.parents[group] = self.parents[self.parents[group]]
            group = self.parents[group]
        return group

    def merge(self, line):
        _, sequence, rule, source, target, reason, _, sizes = fields(line, 7)
        if int(sequence) != self.sequence:
            raise ValueError(f"{self.path}: invalid decision sequence {sequence!r}")
        self.sequence += 1
        if reason != b"merge":
            return
        a, b = int(source), int(target)
        if a == b or get(self.sizes, a) <= 0 or get(self.sizes, b) <= 0:
            raise ValueError(f"{self.path}: invalid {rule.decode()} merge {a} -> {b}")
        a_size, b_size, _ = sizes.split(b"\t", 2)
        if self.sizes[a] != int(a_size) or self.sizes[b] != int(b_size):
            raise ValueError(f"{self.path}: {rule.decode()} merge sizes disagree with replay")
        self.parents[a] = b
        self.sizes[b] += self.sizes[a]
        self.sizes[a] = 0
        self.live_groups -= 1

    def snapshot(self, stage_index, matched_count):
        stage = STAGES[stage_index]
        partition = None
        if stage == b"graphInitPartition":
            order = None
            if self.next_line.startswith(b"partition-order\t"):
                _, groups = fields(self.advance(), 1)
                order = list(ids(groups))
            partition = PartitionWindows(self.path, int(self.config[2]), self.partition, order)
            self.partition = None
        if stage_index:
            while self.next_line:
                components = self.next_line.split(b"\t", 2)
                if components[0] in (b"super", b"edge") and components[1] in STAGES:
                    break
                if components[0] == b"decision":
                    self.merge(self.advance())
                elif partition is not None and components[0] == b"window":
                    partition.check_window(self.advance())
                elif partition is not None and components[0] == b"cut":
                    partition.check_cut(self.advance())
                else:
                    self.advance()
        if partition is not None:
            partition.finish(self.root)

        result = Snapshot(matched_count)
        prefix = b"super\t" + stage + b"\t"
        edge_prefix = b"edge\t" + stage + b"\t"
        node_count = 0
        while self.next_line.startswith((prefix, edge_prefix)):
            line = self.advance()
            if line.startswith(edge_prefix):
                _, _, a, b, kind = fields(line)
                if kind not in (b"data", b"order"):
                    raise ValueError(f"{self.path}: invalid {stage.decode()} edge kind")
                result.edges.append((int(a) << 32) | (int(b) << 1) | (kind == b"order"))
                continue
            _, _, ordinal, supernode, special, members = fields(line)
            group = int(supernode)
            if int(ordinal) != result.groups or get(result.representatives, group) != ABSENT:
                raise ValueError(f"{self.path}: inconsistent {stage.decode()} snapshot ordinal or ID")
            nodes = list(ids(members))
            if stage_index == 0:
                put(self.parents, group, group)
                put(self.sizes, group, len(nodes))
                self.live_groups += 1
                for node in nodes:
                    if get(self.owners, node) != ABSENT:
                        raise ValueError(f"{self.path}: duplicate entry node {node}")
                    put(self.owners, node, group)
            elif get(self.sizes, group) != len(nodes):
                raise ValueError(f"{self.path}: {stage.decode()} group {group} has the wrong replayed size")
            else:
                for node in nodes:
                    source = get(self.owners, node)
                    if source == ABSENT or self.seen_nodes[node] == stage_index or self.root(source) != group:
                        raise ValueError(f"{self.path}: {stage.decode()} node {node} disagrees with replay")
                    self.seen_nodes[node] = stage_index
            result.add(group, nodes, self.matches)
            if stage == b"mergeSublings":
                result.partition_entries.append((group, len(nodes), special == b"1"))
            node_count += len(nodes)

        if stage_index == 0:
            self.seen_nodes = bytearray(len(self.owners))
            if self.nodes and not result.groups:
                raise ValueError(f"{self.path}: missing entry snapshot")
        elif result.groups != self.live_groups or node_count != self.entry_nodes:
            raise ValueError(f"{self.path}: incomplete {stage.decode()} snapshot")
        if stage_index == 0:
            self.entry_nodes = node_count
            self.entry_edges = result.edges
        self.validate_edges(result, stage_index)
        if stage == b"mergeSublings":
            self.partition = result
        return result

    def validate_edges(self, snapshot, stage_index):
        stage = STAGES[stage_index].decode()
        actual = {}
        for edge in snapshot.edges:
            source, target, kind = unpack_edge(edge)
            source_order = get(snapshot.ordinals, source)
            target_order = get(snapshot.ordinals, target)
            if self.engine == "gsim" and kind and source_order >= 0 and target_order == ABSENT:
                # GSIM can retain a scheduling relation to a dead state destination.
                # Its target has no members in the active partition graph.
                snapshot.external_order_edges += 1
                continue
            if source_order == ABSENT or target_order == ABSENT or source == target:
                raise ValueError(f"{self.path}: invalid {stage} dependency {source} -> {target}")
            if source_order > target_order:
                if self.engine == "wolvrix" or stage_index >= STAGES.index(b"mergeWhenNodes"):
                    raise ValueError(f"{self.path}: {stage} dependency is out of order {source} -> {target}")
                snapshot.backward_edges += 1
            key = (source << 32) | target
            if key in actual:
                raise ValueError(f"{self.path}: duplicate {stage} dependency {source} -> {target}")
            actual[key] = kind
        if not stage_index:
            return
        # Contract the entry edges under the replayed member ownership.
        # A data edge takes precedence when the same pair also has an order edge.
        contracted = {}
        for edge in self.entry_edges:
            source, target, kind = unpack_edge(edge)
            if get(self.parents, target) == ABSENT:
                continue
            source, target = self.root(source), self.root(target)
            if source != target:
                key = (source << 32) | target
                if not kind or key not in contracted:
                    contracted[key] = kind
        if actual != contracted:
            raise ValueError(f"{self.path}: {stage} dependencies disagree with replay")


def unpack_edge(edge):
    return edge >> 32, (edge & 0xffffffff) >> 1, edge & 1


class PartitionWindows:
    def __init__(self, path, limit, snapshot, order):
        self.path = path
        self.limit = limit
        self.entries = snapshot.partition_entries
        ordinals = snapshot.ordinals
        if order is not None:
            if len(order) != len(self.entries) or len(set(order)) != len(order) or any(
                get(ordinals, group) == ABSENT for group in order
            ):
                raise ValueError(f"{path}: initial partition order must contain each coarse group once")
            self.entries = [self.entries[ordinals[group]] for group in order]
            ordinals = array("i", [ABSENT]) * len(ordinals)
            for position, group in enumerate(order):
                ordinals[group] = position
        self.incoming = defaultdict(list)
        self.outdegree = array("I", [0]) * len(self.entries)
        for edge in snapshot.edges:
            source, target, kind = unpack_edge(edge)
            if order is not None and get(ordinals, source) >= get(ordinals, target):
                raise ValueError(f"{path}: initial partition order contradicts a dependency")
            if kind:
                continue
            a, b = ordinals[source], ordinals[target]
            self.incoming[b].append(a)
            self.outdegree[a] += 1
        self.cost = [0] + [float("inf")] * len(self.entries)
        self.previous = array("I", [0]) * (len(self.entries) + 1)
        self.windows = self.expected_windows()
        self.cuts = None
        self.cut_ranges = []

    def expected_windows(self):
        for begin in range(len(self.entries)):
            size = crossings = 0
            for end in range(begin, len(self.entries)):
                size += self.entries[end][1]
                if end > begin and size > self.limit:
                    break
                crossings += self.outdegree[end]
                crossings -= sum(parent >= begin for parent in self.incoming.get(end, ()))
                end += 1
                candidate = self.cost[begin] + crossings
                improves = candidate < self.cost[end]
                if improves:
                    self.cost[end] = candidate
                    self.previous[end] = begin
                yield begin, end, size, crossings, candidate, int(improves)

    def check_window(self, line):
        window = tuple(map(int, fields(line)[1:]))
        if self.cuts is not None or window != next(self.windows, None):
            raise ValueError(f"{self.path}: unexpected initial partition window {window}")

    def expected_cuts(self):
        if next(self.windows, None) is not None:
            raise ValueError(f"{self.path}: incomplete initial partition windows")
        end = len(self.entries)
        boundaries = {end}
        while end:
            end = self.previous[end]
            boundaries.add(end)
        for ordinal, (_, _, special) in enumerate(self.entries):
            if special:
                boundaries.update((ordinal, ordinal + 1))
        begin = 0
        for end in sorted(boundaries):
            if begin != end:
                yield begin, end, self.entries[begin][0]
            begin = end

    def check_cut(self, line):
        if self.cuts is None:
            self.cuts = self.expected_cuts()
        cut = tuple(map(int, fields(line)[1:]))
        if cut != next(self.cuts, None):
            raise ValueError(f"{self.path}: unexpected initial partition cut {cut}")
        self.cut_ranges.append(cut)

    def finish(self, root):
        if next(self.cuts if self.cuts is not None else self.expected_cuts(), None) is not None:
            raise ValueError(f"{self.path}: incomplete initial partition cuts")
        for begin, end, group in self.cut_ranges:
            for ordinal in range(begin, end):
                if root(self.entries[ordinal][0]) != group:
                    raise ValueError(f"{self.path}: replayed groups disagree with initial partition cuts")


class Snapshot:
    """Packed native edges and the projection of the current groups onto matched Nodes."""

    def __init__(self, matched_count):
        self.groups = 0
        self.representatives = array("i")
        self.ordinals = array("i")
        self.assignment = array("i", [ABSENT]) * matched_count
        self.group_sizes = array("I", [0]) * matched_count
        self.order = array("i")
        self.edges = array("Q")
        self.partition_entries = []
        self.backward_edges = 0
        self.external_order_edges = 0

    def add(self, group, nodes, matches):
        projected = [match for node in nodes if (match := get(matches, node)) != ABSENT]
        representative = min(projected) if projected else ABSENT
        # Unmatched groups are still present in the graph for replay and edge validation.
        put(self.representatives, group, -2 if representative == ABSENT else representative)
        put(self.ordinals, group, self.groups)
        self.groups += 1
        if representative != ABSENT:
            self.order.append(representative)
            self.group_sizes[representative] = len(projected)
            for match in projected:
                self.assignment[match] = representative

    def projected_edges(self, offset, divergent, bits):
        for edge in self.edges:
            source, target, kind = unpack_edge(edge)
            a, b = get(self.representatives, source), get(self.representatives, target)
            if a < 0 or b < 0:
                continue
            a += offset * divergent[a]
            b += offset * divergent[b]
            yield ((a << bits) | b) << 1 | kind


def validate_inputs(left, right, wolvrix_input):
    metadata = json.loads(wolvrix_input.read_text())
    digest = metadata["input_sha256"]
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ValueError(f"{wolvrix_input}: invalid FIRRTL digest")
    if right.config[1].decode() != digest:
        raise ValueError("Wolvrix and GSIM traces use different FIRRTL digests")
    if left.config[0] != right.config[0] or left.config[0].decode() != metadata["top"]:
        raise ValueError("Partition traces use different tops")
    if left.config[2:] != right.config[2:]:
        raise ValueError("Partition traces use different coarsening/initial partition parameters")
    if list(map(int, left.config[2:4])) != [metadata["max_supernode_nodes"], metadata["merge_when_size"]]:
        raise ValueError("Wolvrix sidecar does not match its trace parameters")
    return digest


def entry_signatures(trace, candidates):
    """Find candidate Nodes' edges to unambiguous neighbors at partition entry."""
    owners, anchors = {}, {}
    signatures = defaultdict(set)
    with trace.path.open("rb") as stream:
        seen_entry = False
        for line in stream:
            if line.startswith(b"super\tentry\t"):
                seen_entry = True
                _, _, _, group, _, members = fields(line)
                group = int(group)
                for node in ids(members):
                    if node in candidates:
                        owners.setdefault(group, []).append(node)
                    matched = get(trace.matches, node)
                    if matched != ABSENT:
                        anchors.setdefault(group, []).append(matched)
            elif seen_entry and not line.startswith(b"edge\tentry\t"):
                break
    with trace.path.open("rb") as stream:
        seen_entry = False
        for line in stream:
            if line.startswith(b"super\tentry\t"):
                seen_entry = True
                continue
            if not seen_entry:
                continue
            if not line.startswith(b"edge\tentry\t"):
                break
            _, _, a, b, kind = fields(line)
            source, target = int(a), int(b)
            if target in owners:
                for node in owners[target]:
                    signatures[node].update((b"prev", kind, anchor) for anchor in anchors.get(source, ()))
            if source in owners:
                for node in owners[source]:
                    signatures[node].update((b"next", kind, anchor) for anchor in anchors.get(target, ()))
    return signatures


def match_nodes(left, right):
    left_links, right_links = {}, {}
    for name, a in left.names.items():
        b = right.names.get(name, ABSENT)
        if b >= 0 and name not in left.duplicate_names and name not in right.duplicate_names:
            add_unique(left_links, a, b)
            add_unique(right_links, b, a)
    left_ids, right_ids = array("i"), array("i")

    def pair(a, b):
        put(left.matches, a, len(left_ids))
        put(right.matches, b, len(right_ids))
        left_ids.append(a)
        right_ids.append(b)

    for a, b in left_links.items():
        if b < 0 or right_links[b] != a:
            continue
        pair(a, b)

    candidates = []
    for name, a in left.names.items():
        b = right.names.get(name, ABSENT)
        if b < 0:
            continue
        lhs = left.duplicate_names.get(name, (a,))
        rhs = right.duplicate_names.get(name, (b,))
        if len(lhs) == len(rhs) == 1 and left_links.get(a) == b and right_links.get(b) == a:
            continue
        lhs = [node for node in lhs if get(left.matches, node) == ABSENT]
        rhs = [node for node in rhs if get(right.matches, node) == ABSENT]
        if lhs and rhs:
            candidates.append((lhs, rhs))
    exact_matches = len(left_ids)
    if candidates:
        lhs_signatures = entry_signatures(left, {node for lhs, _ in candidates for node in lhs})
        rhs_signatures = entry_signatures(right, {node for _, rhs in candidates for node in rhs})
        left_links.clear()
        right_links.clear()
        for lhs, rhs in candidates:
            targets = {}
            for b in rhs:
                if rhs_signatures[b]:
                    add_unique(targets, frozenset(rhs_signatures[b]), b)
            for a in lhs:
                if lhs_signatures[a] and (b := targets.get(frozenset(lhs_signatures[a]), ABSENT)) >= 0:
                    add_unique(left_links, a, b)
                    add_unique(right_links, b, a)
        for a, b in left_links.items():
            if b >= 0 and right_links[b] == a:
                pair(a, b)
    left.names.clear()
    left.duplicate_names.clear()
    return left_ids, right_ids, exact_matches


def phase_exclusions(left, right):
    counts = Counter()
    with left.path.open("rb") as stream:
        for line in stream:
            if line.startswith(b"super\tentry\t"):
                break
            if line.startswith(b"excluded\t"):
                _, _, name, _, phase = fields(line)
                node = right.names.get(name, ABSENT)
                if node >= 0 and phase in PHASES:
                    for node in right.duplicate_names.get(name, (node,)):
                        if get(right.matches, node) == ABSENT:
                            previous = max(0, get(right.excluded_roles, node))
                            put(right.excluded_roles, node, previous | (1 << PHASES.index(phase)))
    examples = []
    for name, first in right.names.items():
        for node in right.duplicate_names.get(name, (first,)):
            phases = get(right.excluded_roles, node)
            if phases > 0:
                counts[phases] += 1
                if len(examples) < 12:
                    examples.append({"gsim_node": node, "name": name.decode(), "phases": phase_names(phases)})
                # Multiple names for the same local node contribute once.
                right.excluded_roles[node] = 0
    right.names.clear()
    right.duplicate_names.clear()
    del right.excluded_roles
    return {
        "wolvrix_excluded_operations_by_phase": dict(left.excluded),
        "gsim_unmatched_nodes_named_in_excluded_wolvrix_phases": {
            "+".join(phase_names(bits)): count for bits, count in sorted(counts.items())},
        "examples": examples,
    }


def phase_names(bits):
    return [phase.decode() for index, phase in enumerate(PHASES) if bits & (1 << index)]


def write_unmatched(trace, side, output):
    """List entry Nodes individually, retaining all local aliases."""
    current = None
    names = []

    def write_node():
        if current is not None and get(trace.matches, current) == ABSENT:
            for name in names or [""]:
                output.write(f"{side}\t{current}\t{name}\n")

    with trace.path.open("rb") as stream:
        for line in stream:
            if line.startswith(b"super\tentry\t"):
                break
            if line.startswith(b"node\t"):
                write_node()
                current = int(fields(line)[1])
                names.clear()
            elif line.startswith(b"semantic\t"):
                _, node, _, name = fields(line, 3)
                if int(node) != current:
                    raise ValueError(f"{trace.path}: semantic identity outside its entry Node")
                if name:
                    names.append(name.decode())
        write_node()


def compare_stage(lhs, rhs, first_group, first_edge, stage, left_ids):
    count = len(left_ids)
    lhs_different = bytearray(count)
    rhs_different = bytearray(count)
    mismatches = 0
    for node, (a, b) in enumerate(zip(lhs.assignment, rhs.assignment)):
        if a < 0 or b < 0:
            raise ValueError("Matched node does not belong to both stage snapshots")
        if a != b or lhs.group_sizes[a] != rhs.group_sizes[b]:
            lhs_different[a] = rhs_different[b] = 1
    for node, a in enumerate(lhs.assignment):
        if lhs_different[a]:
            mismatches += 1
            if first_group[node] == UNSEEN:
                first_group[node] = stage

    bits = max(1, (2 * count).bit_length())
    pending = set(lhs.projected_edges(0, lhs_different, bits))
    edge_mask = (1 << bits) - 1
    lhs_affected = bytearray(count)
    rhs_affected = bytearray(count)
    left_examples, right_examples = [], []

    def mark(edge, affected, examples):
        source, target = (edge >> 1) >> bits, (edge >> 1) & edge_mask
        affected[source % count] = affected[target % count] = 1
        if len(examples) < 3:
            examples.append([left_ids[source % count], left_ids[target % count],
                             "order" if edge & 1 else "data"])

    right_only = 0
    for edge in rhs.projected_edges(count, rhs_different, bits):
        if edge in pending:
            pending.remove(edge)
        else:
            right_only += 1
            mark(edge, rhs_affected, right_examples)
    for edge in pending:
        mark(edge, lhs_affected, left_examples)
    for node, (a, b) in enumerate(zip(lhs.assignment, rhs.assignment)):
        if first_edge[node] == UNSEEN and (lhs_affected[a] or rhs_affected[b]):
            first_edge[node] = stage

    left_order = (group for group in lhs.order if not lhs_different[group])
    right_order = (group for group in rhs.order if not rhs_different[group])
    return {
        "wolvrix_supernodes": lhs.groups,
        "gsim_supernodes": rhs.groups,
        "matched_nodes_in_different_groups": mismatches,
        "wolvrix_only_projected_edges": len(pending),
        "gsim_only_projected_edges": right_only,
        "wolvrix_backward_dependencies": lhs.backward_edges,
        "gsim_backward_dependencies": rhs.backward_edges,
        "gsim_external_order_dependencies": rhs.external_order_edges,
        "shared_groups_at_different_topological_ordinals": sum(a != b for a, b in zip(left_order, right_order)),
        "edge_examples_by_wolvrix_node": {"wolvrix_only": left_examples, "gsim_only": right_examples},
    }


def select_examples(first_group, first_edge, limit):
    """Sample multiple divergence stages before filling remaining slots."""
    candidates = defaultdict(list)
    for node, (group, edge) in enumerate(zip(first_group, first_edge)):
        stage = min(group, edge)
        if stage != UNSEEN and len(candidates[stage]) < limit:
            candidates[stage].append(node)
    stages = sorted(candidates)
    result = []
    for offset in range(limit):
        for stage in stages:
            if offset < len(candidates[stage]):
                result.append(candidates[stage][offset])
                if len(result) == limit:
                    return result
    return result


def evidence(path, selected, decision_limit=4):
    names, decisions, counts = defaultdict(list), defaultdict(list), defaultdict(Counter)
    locations, cuts = defaultdict(dict), defaultdict(dict)
    groups = defaultdict(set)
    dp_ordinals = defaultdict(set)
    with path.open("rb") as stream:
        for line in stream:
            if line.startswith(b"semantic\t"):
                _, node, _, name = fields(line, 3)
                node = int(node)
                if node in selected:
                    names[node].append(name.decode())
            elif line.startswith(b"super\t"):
                _, stage, ordinal, group, special, members = fields(line)
                if stage not in STAGES:
                    continue
                ordinal, group = int(ordinal), int(group)
                if stage == b"entry":
                    groups[group] = selected.intersection(ids(members))
                    if not groups[group]:
                        del groups[group]
                if group not in groups:
                    continue
                for node in groups[group]:
                    locations[node][stage.decode()] = {
                        "supernode": group, "ordinal": ordinal, "special": special == b"1",
                    }
                    if stage == b"mergeSublings":
                        dp_ordinals[ordinal].add(node)
            elif line.startswith(b"cut\t"):
                _, begin, end, group = fields(line)
                begin, end, group = int(begin), int(end), int(group)
                for ordinal, nodes in dp_ordinals.items():
                    if begin <= ordinal < end:
                        for node in nodes:
                            cuts[node] = {"begin": begin, "end": end, "supernode": group}
            elif line.startswith(b"decision\t"):
                _, sequence, rule, source, target, reason, _, detail = fields(line, 7)
                a, b = int(source), int(target)
                if a not in groups and b not in groups:
                    continue
                observed = groups.get(a, set()) | groups.get(b, set())
                rule = rule.decode()
                reason = reason.decode()
                for node in observed:
                    key = (rule, reason)
                    counts[node][key] += 1
                    if decision_limit is None or counts[node][key] <= decision_limit:
                        facts = dict(zip(TRACE_FIELDS, detail.decode().split("\t")))
                        decisions[node].append({"sequence": int(sequence), "rule": rule, "source": a,
                                                "target": b, "reason": reason, **facts})
                if reason == "merge":
                    groups.pop(a, None)
                    groups[b] = observed
    return {
        node: {
            "names": sorted(set(names[node])),
            "decisions": decisions[node],
            "decision_counts": {f"{rule}/{reason}": count for (rule, reason), count in counts[node].items()},
            "stages": locations[node],
            "initial_partition_interval": cuts.get(node),
        } for node in selected
    }


def compare(left, right, samples, digest, unmatched, selected_left, selected_right):
    left_ids, right_ids, exact_matches = match_nodes(left, right)
    if unmatched is not None:
        with unmatched.open("w", encoding="utf-8") as stream:
            stream.write("engine\tnode\tname\n")
            write_unmatched(left, "wolvrix", stream)
            write_unmatched(right, "gsim", stream)
    exclusions = phase_exclusions(left, right)
    first_group, first_edge = (bytearray([UNSEEN]) * len(left_ids) for _ in range(2))
    stages = {}
    for stage, name in enumerate(STAGES):
        lhs = left.snapshot(stage, len(left_ids))
        rhs = right.snapshot(stage, len(left_ids))
        stages[name.decode()] = compare_stage(lhs, rhs, first_group, first_edge, stage, left_ids)
        del lhs, rhs
    examples = select_examples(first_group, first_edge, samples)
    lhs_ids = {left_ids[node] for node in examples}
    rhs_ids = {right_ids[node] for node in examples}
    lhs = evidence(left.path, lhs_ids) if lhs_ids else {}
    rhs = evidence(right.path, rhs_ids) if rhs_ids else {}

    def stage_name(index):
        return STAGES[index].decode() if index != UNSEEN else None

    return {
        "input_sha256": digest,
        "wolvrix_revision": left.revision,
        "gsim_revision": right.revision,
        "wolvrix_configuration": [field.decode() for field in left.config],
        "gsim_configuration": [field.decode() for field in right.config],
        "matched_entry_nodes": len(left_ids),
        "matched_by_unique_names": exact_matches,
        "matched_by_name_and_dependencies": len(left_ids) - exact_matches,
        "wolvrix_entry_nodes": left.entry_nodes,
        "gsim_entry_nodes": right.entry_nodes,
        "wolvrix_unmatched_entry_nodes": left.entry_nodes - len(left_ids),
        "gsim_unmatched_entry_nodes": right.entry_nodes - len(right_ids),
        "phase_exclusions": exclusions,
        "stages": stages,
        "selected_wolvrix_nodes": evidence(left.path, set(selected_left), None) if selected_left else {},
        "selected_gsim_nodes": evidence(right.path, set(selected_right), None) if selected_right else {},
        "samples": [
            {"wolvrix_node": left_ids[node], "gsim_node": right_ids[node],
             "names": lhs[left_ids[node]]["names"],
             "first_different_membership": stage_name(first_group[node]),
             "first_different_projected_edge": stage_name(first_edge[node]),
             "wolvrix_decisions": lhs[left_ids[node]]["decisions"],
             "gsim_decisions": rhs[right_ids[node]]["decisions"],
             "wolvrix_stages": lhs[left_ids[node]]["stages"],
             "gsim_stages": rhs[right_ids[node]]["stages"],
             "wolvrix_initial_partition_interval": lhs[left_ids[node]]["initial_partition_interval"],
             "gsim_initial_partition_interval": rhs[right_ids[node]]["initial_partition_interval"],
             "wolvrix_decision_counts": lhs[left_ids[node]]["decision_counts"],
             "gsim_decision_counts": rhs[right_ids[node]]["decision_counts"]}
            for node in examples
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wolvrix", type=Path)
    parser.add_argument("--wolvrix-input", type=Path, help="defaults to wolvrix-input.json next to the trace")
    parser.add_argument("--gsim", type=Path, required=True)
    parser.add_argument("--replay-gsim", action="store_true", help="validate the GSIM trace independently")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--unmatched", type=Path, help="write the identities of unmatched entry Nodes as TSV")
    parser.add_argument("--wolvrix-node", type=int, action="append", default=[])
    parser.add_argument("--gsim-node", type=int, action="append", default=[])
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    if args.samples < 0:
        parser.error("--samples must be nonnegative")
    if args.replay_gsim:
        with args.gsim.open("rb") as stream:
            trace = Trace(stream, "gsim")
            trace.names.clear()
            trace.duplicate_names.clear()
            stages = {}
            for index, stage in enumerate(STAGES):
                snapshot = trace.snapshot(index, 0)
                stages[stage.decode()] = {"supernodes": snapshot.groups, "edges": len(snapshot.edges),
                                          "backward_dependencies": snapshot.backward_edges,
                                          "external_order_dependencies": snapshot.external_order_edges}
                del snapshot
        args.output.write_text(json.dumps(stages, indent=2) + "\n", encoding="utf-8")
        return
    if args.wolvrix is None:
        parser.error("--wolvrix is required for comparison")
    with ExitStack() as stack:
        left = Trace(stack.enter_context(args.wolvrix.open("rb")), "wolvrix")
        right = Trace(stack.enter_context(args.gsim.open("rb")), "gsim")
        digest = validate_inputs(left, right, args.wolvrix_input or args.wolvrix.with_name("wolvrix-input.json"))
        result = compare(left, right, args.samples, digest, args.unmatched, args.wolvrix_node, args.gsim_node)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
