"""D26. Match private one-bit producer/reader chains on the final schedule."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import gc
import json
from pathlib import Path
import re
import sys


BOOL = {17: "and", 18: "or", 19: "xor", 34: "mux"}


@dataclass(slots=True)
class Slot:
    slot: int
    event: tuple
    group: int
    row: int
    pending: bool
    again: bool
    segmented: bool
    unsafe: bool = False
    sticky: bool = False
    wakes: set = field(default_factory=set)
    incoming: set = field(default_factory=set)


@dataclass(slots=True)
class Op:
    node: int
    kind: int
    args: tuple
    result: int
    depth: int


def calls(path):
    rows = {}
    for line in path.read_text().splitlines():
        slot, node, group, row, pending, again, run, sparse, remap = map(int, line.split())
        if slot != len(rows) or node in rows:
            raise ValueError(line)
        rows[node] = (slot, group, row, pending, again)
    return rows


class Graph:
    def __init__(self):
        self.nodes = {}
        self.one = set()
        self.bound = {}
        self.cells = {}
        self.defs = {}
        self.users = defaultdict(list)
        self.constants = set()
        self.ports = set()

    def load(self, folder):
        final = calls(folder / "graph.txt.calls")
        depths = {}
        operands = set()
        with (folder / "graph.txt").open() as f:
            for line in f:
                kind = line[0]
                s = line.split()
                if kind == "B":
                    v, p, width, native, phase = map(int, s[1:6])
                    self.bound[v] = p, tuple(map(int, s[7:])), phase
                    if width == native == 1:
                        self.one.add(v)
                    match = re.fullmatch(r"grh_storage_0\[(\d+)\]", s[6])
                    if match:
                        self.cells[v] = int(match[1])
                elif kind == "N":
                    n, slot = map(int, s[1:3])
                    index, group, row, pending, again = final[n]
                    if index != slot or slot != len(self.nodes):
                        raise ValueError(line)
                    node = self.nodes[n] = Slot(slot, tuple(map(int, s[10:])), group, row,
                                                bool(pending), bool(again), int(s[9]) != 0)
                    depths.clear()
                    operands.clear()
                elif kind == "O":
                    fields = tuple(map(int, s[2:]))
                    op, flags, state, count = fields[:4]
                    end = 4 + 3 * count
                    args = fields[end:]
                    if not flags & 32 or flags & (64 | 128 | 256) or op in (55, 65544):
                        node.unsafe = True
                    depth = 1 + max((depths.get(a, 0) for a in args), default=0)
                    single = fields[4] if count == 1 else -1
                    entry = Op(n, op, args, single, depth)
                    for i in range(4, end, 3):
                        v = fields[i]
                        if v in operands and v not in self.bound:
                            raise ValueError(f"non-topological local value {v}")
                        depths[v] = depth
                        if fields[i + 1] == fields[i + 2] == 1:
                            self.one.add(v)
                        if v in self.bound or op in BOOL:
                            self.defs[v] = entry
                    for i, v in enumerate(args):
                        operands.add(v)
                        if v in self.bound:
                            self.users[v].append((entry, i))
                            node.incoming.add(self.bound[v][0])
                elif kind == "W":
                    node.wakes = {int(x[1:]) for x in s[2:] if x[0] == "v"}
                elif kind == "T":
                    node.sticky = True
                elif kind in ("C", "I"):
                    if int(s[2]) == 1:
                        self.one.add(int(s[1]))
                    if kind == "C":
                        self.constants.add(int(s[1]))
                elif kind == "P":
                    self.ports.add(int(s[1]))
        if (len(final), len(self.nodes), len(self.bound), len(self.cells), len(set(self.cells.values()))) != (
                98799, 98799, 289261, 245915, 245915) or max(self.cells.values()) >= 266861:
            raise ValueError("unexpected V146src schedule or pool alias")
        for v, (p, readers, _) in self.bound.items():
            if p >= 0 and (self.defs[v].node != p or any(self.nodes[p].slot > self.nodes[r].slot for r in readers)):
                raise ValueError(v)

    def boolean(self, op):
        return (op.kind in BOOL and op.result in self.one and len(op.args) == (3 if op.kind == 34 else 2)
                and all(x in self.one for x in op.args))

    def reason(self, v):
        p, readers, phase = self.bound[v]
        if p < 0:
            return "input"
        if v not in self.one or v not in self.cells:
            return "other_width"
        src = self.nodes[p]
        if phase or v in self.ports or not readers or any(self.nodes[r].event != src.event for r in readers):
            return "phase"
        if not self.boolean(self.defs[v]):
            return "producer_op"
        if len(readers) != 1 or readers[0] == p:
            return "fanout"
        # Pick one continuation, retain every additional local and remote use
        # as a scalar exit. Never multiply the producer by the fanout.
        if not self.users[v]:
            return "reader_op"
        use, _ = self.users[v][0]
        if use.node != readers[0] or not self.boolean(use):
            return "reader_op"
        dst = self.nodes[use.node]
        if src.unsafe or dst.unsafe or src.segmented or dst.segmented:
            return "state"
        if (src.pending or src.again or dst.pending or dst.again or src.sticky or dst.sticky
                or src.slot // 8 == dst.slot // 8 or v not in dst.wakes):
            return "wakeup"
        return "eligible"

    def key(self, v, by_byte):
        prod = self.defs[v]
        use, pos = self.users[v][0]
        a, b = self.nodes[prod.node], self.nodes[use.node]
        stride = 8 if by_byte else 1
        # Two different nodes in a byte can have a data edge. Only combine
        # siblings when neither can send a wake or data to another lane.
        return (a.event, a.slot // stride, b.slot // stride, prod.kind, use.kind,
                pos if use.kind == 34 else 0, prod.depth, use.depth)

    def independent(self, values):
        for nodes in ({self.defs[v].node for v in values}, {self.users[v][0][0].node for v in values}):
            for n in nodes:
                if self.nodes[n].incoming & (nodes - {n}):
                    return False
        return True


def candidates(graph, eligible, by_byte):
    """Longest chain prefixes first. Distinct lanes may not reduce into one op."""
    bins = defaultdict(list)
    for first in sorted(eligible, key=graph.cells.get):
        v, path, key = first, [], []
        while v in eligible:
            path.append(v)
            key.append(graph.key(v, by_byte))
            bins[tuple(key)].append(tuple(path))
            v = graph.users[v][0][0].result
    reserved = set()
    for key, paths in sorted(bins.items(), key=lambda item: (-len(item[0]), -len(item[1]), item[0])):
        if len(paths) < 2:
            continue
        batch, used = [], set()
        for path in paths:
            end = graph.users[path[-1]][0][0].result
            ops = set(path) | {end}
            if not ops.isdisjoint(reserved) or not ops.isdisjoint(used):
                continue
            if by_byte and not all(graph.independent(level) for level in zip(*batch, path)):
                continue
            used.update(ops)
            batch.append(path)
            if len(batch) == 64:
                yield batch
                reserved.update(used)
                batch, used = [], set()
        if len(batch) >= 2:
            yield batch
            reserved.update(used)


def describe(graph, paths, layout):
    levels = []
    previous = ()
    for lane in zip(*paths):
        ops = [graph.defs[v] for v in lane]
        uses = [graph.users[v][0] for v in lane]
        outputs = [u.result for u, _ in uses]
        cols = list(zip(*(op.args for op in ops))) if not previous else []
        cols.extend(zip(*(u.args[:i] + u.args[i+1:] for u, i in uses)))
        upstream = [[x for x in col if x not in graph.constants] for col in cols]
        levels.append(dict(values=lane, cells=[graph.cells[v] for v in lane],
                           producer=[graph.nodes[op.node].slot for op in ops],
                           reader=[graph.nodes[u.node].slot for u, _ in uses],
                           local=[sum(x.node == op.node for x, _ in graph.users[v])
                                  for v, op in zip(lane, ops)],
                           extra=[sum(x.node == u.node for x, _ in graph.users[v]) - 1
                                  for v, (u, _) in zip(lane, uses)],
                           kinds=[BOOL[ops[0].kind], BOOL[uses[0][0].kind]],
                           gathers=[len(set(col)) for col in upstream],
                           terminal=outputs, order=[graph.cells.get(x, -1) for x in outputs]))
        previous = outputs
    return dict(layout=layout, width=len(paths), depth=len(levels), levels=levels)


def chain_lengths(graph, pool):
    """Ignore lane order, widths and binning. Try every direct continuation."""
    lengths = {}
    for v in sorted(pool, key=lambda x: graph.nodes[graph.bound[x][0]].slot, reverse=True):
        p = graph.bound[v][0]
        lengths[v] = 1 + max((lengths[op.result] for op, _ in graph.users[v]
                              if op.node != p and op.result in pool), default=0)
    return lengths


def sensitivity(graph, reasons, direct, output):
    # This relaxation is deliberately outside the proposed transformation.
    # Preserve all scalar exits and only ask if a longer chain exists at all.
    same = {v for v in direct if reasons[v] != "phase"}
    private = {v for v in same if reasons[v] != "fanout"}
    safe = {v for v in private if reasons[v] not in ("state", "wakeup")}
    with (output / "chains.tsv").open("w") as stream:
        print("scope\tcell\tdepth", file=stream)
        for name, pool in (("same", same), ("private", private), ("filtered", safe)):
            lengths = chain_lengths(graph, pool)
            print("longest direct paths", name, sorted(Counter(lengths.values()).items()))
            for v in sorted(pool):
                print(name, graph.cells[v], lengths[v], sep="\t", file=stream)


def main(folder, output=None):
    output = output or folder
    gc.disable()
    graph = Graph()
    graph.load(folder)
    for v, entries in graph.users.items():
        p = graph.bound[v][0]
        entries.sort(key=lambda item: not (item[0].node != p and graph.boolean(item[0])))
    reasons = {v: graph.reason(v) for v in graph.cells}
    eligible = {v for v, reason in reasons.items() if reason == "eligible"}
    relaxed = {v for v, reason in reasons.items() if reason in ("eligible", "state", "wakeup")}
    groups = []
    for name, pool, wide in (("slot", eligible, False), ("byte", eligible, True),
                             ("relaxed", relaxed, True)):
        groups.extend(describe(graph, paths, name) for paths in candidates(graph, pool, wide))
    for group in groups:
        if group["layout"] == "slot":
            for level in group["levels"]:
                for v in level["values"]:
                    if reasons[v] != "eligible":
                        raise ValueError(f"duplicate producer {v}")
                    reasons[v] = "packed"
    all_direct = set()
    with (output / "values.tsv").open("w") as stream:
        print("cell", "value", "producer", "reader", "reason", "direct", "local", "remote", "width1",
              sep="\t", file=stream)
        for v, cell in sorted(graph.cells.items(), key=lambda pair: pair[1]):
            p, readers, mode = graph.bound[v]
            reader = graph.nodes[readers[0]].slot if len(readers) == 1 else -1
            direct = int(p >= 0 and graph.boolean(graph.defs[v]) and any(
                u.node != p and graph.boolean(u) for u, _ in graph.users[v]))
            if direct:
                all_direct.add(v)
            local = sum(u.node == p for u, _ in graph.users[v])
            print(cell, v, graph.nodes[p].slot if p >= 0 else -1, reader, reasons[v], direct,
                  local, len(graph.users[v]) - local, int(v in graph.one),
                  sep="\t", file=stream)
    sensitivity(graph, reasons, all_direct, output)
    (output / "layout.json").write_text(json.dumps(groups, indent=1) + "\n")
    print("cells", Counter(reasons.values()))
    print("groups", Counter((g["layout"], g["depth"], g["width"]) for g in groups))
    print("eligible values", len(eligible))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
