"""D28. Build disjoint regions on the final V146src schedule, before observing activity."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import gc
import json
from pathlib import Path
import sys

from demand import MAIN
from flow import calls
from flow_report import save


@dataclass(slots=True)
class Node:
    event: tuple
    live: bool
    special: bool
    writes: bool = False
    reads: bool = False
    other: bool = False
    ops: int = 0
    emitted: int = 0
    outputs: list = field(default_factory=list)
    pred: set = field(default_factory=set)
    succ: set = field(default_factory=set)
    wakes: set = field(default_factory=set)


@dataclass(slots=True)
class Boundary:
    src: int
    dst: tuple
    cell: str
    phase: bool
    group: int = 0


class Graph:
    def __init__(self):
        self.nodes = []
        self.bound = {}

    def load(self, folder):
        final = calls(folder / "graph.txt.calls")
        ports, grouped = set(), {}
        with (folder / "graph.txt").open() as f:
            for line in f:
                tag = line[0]
                if tag == "O":
                    s = line.split()
                    k, flags, state, count = map(int, s[2:6])
                    n.ops += 1
                    n.emitted += bool(flags & 4)
                    if flags & (128 | 256):
                        n.writes = True
                    if flags & 64:
                        n.reads = True
                    if not flags & 32 or k in (55, 65544):
                        n.other = True
                    for i in range(6, 6 + 3 * count, 3):
                        v = int(s[i])
                        if v in self.bound:
                            b = self.bound[v]
                            if b.src != slot:
                                raise ValueError(v)
                            n.outputs.append(v)
                            b.group = grouped.get(int(s[1]), 0)
                elif tag == "N":
                    s = line.split()
                    node, slot = map(int, s[1:3])
                    index, _, _, pending, again = final[node]
                    if node != slot or slot != index or index != len(self.nodes):
                        raise ValueError(line)
                    n = Node(tuple(map(int, s[10:])), bool(pending), bool(again or int(s[5]) or int(s[9])))
                    self.nodes.append(n)
                elif tag == "B":
                    s = line.split()
                    v, p, width, native, phase = map(int, s[1:6])
                    self.bound[v] = Boundary(p, tuple(map(int, s[7:])), s[6], bool(phase or v in ports))
                elif tag == "P":
                    ports.add(int(line.split()[1]))
                elif tag == "G":
                    ops = list(map(int, line.split()[2:]))
                    for op in ops:
                        grouped[op] = ops[0]
                elif tag == "T":
                    n.special = True
                elif tag == "W":
                    n.wakes = {int(item[1:]) for item in line.split()[2:] if item[0] == "v"}
                elif tag == "D" and line.split()[1] == str(MAIN):
                    if line.split()[2:] != ["1", "posedge"]:
                        raise ValueError(line)
                elif tag == "H" and line.split()[1] == str(MAIN):
                    fire = int(line.split()[2])
        if (len(self.nodes), len(self.bound), self.bound[fire].cell) != (98799, 289261, "grh_storage_0[262136]"):
            raise ValueError("unexpected model")
        for v, b in self.bound.items():
            if b.src < 0:
                continue
            for t in b.dst:
                if t <= b.src:
                    raise ValueError((v, b.src, t))
                self.nodes[t].pred.add(b.src)
                self.nodes[b.src].succ.add(t)

    def reason(self, i):
        n = self.nodes[i]
        if not n.event:
            return "unclocked"
        if n.writes:
            return "write_or_call"
        if n.reads:
            return "state_read"
        if n.other or n.special or not n.outputs or any(self.bound[v].cell == "-" for v in n.outputs):
            return "special"
        if any(self.bound[v].phase or not self.bound[v].dst for v in n.outputs):
            return "phase"
        if any(v not in self.nodes[t].wakes for v in n.outputs for t in self.bound[v].dst):
            return "cut"
        return "live" if n.live else "pure"

    def census(self, out):
        buckets = defaultdict(Counter)
        reasons = [self.reason(i) for i in range(len(self.nodes))]
        for i, n in enumerate(self.nodes):
            scope = "main" if n.event == (MAIN,) else "single" if len(n.event) == 1 else "multiple"
            reasons_i = reasons[i]
            counts = buckets[scope + "." + reasons_i]
            counts.update(nodes=1, ops=n.ops, values=len(n.outputs))
            if reasons_i not in ("live", "pure"):
                continue
            for v in n.outputs:
                b = self.bound[v]
                same = [t for t in b.dst if self.nodes[t].event == n.event and reasons[t] in ("live", "pure")]
                counts.update(any_inside=bool(same), all_inside=len(same) == len(b.dst),
                              all_strict=all(reasons[t] == "pure" for t in same) and len(same) == len(b.dst),
                              groups=bool(b.group), adjacent=b.dst == (i + 1,), edges=len(b.dst))
        save(out / "census.tsv", buckets)
        return reasons


def private(graph, members):
    return [v for i in sorted(members) for v in graph.nodes[i].outputs
            if set(graph.bound[v].dst) <= members]


def partition(graph, allowed, limit, mode):
    """Move earlier to the first slot or later to the last, never both in one layout."""
    late = mode in ("late", "cone")
    available = set(allowed)
    placed = {}
    result = []
    for anchor in sorted(allowed, reverse=late):
        if anchor not in available:
            continue
        region = {anchor}
        work = [anchor]
        while work and len(region) < limit:
            src = work.pop()
            choices = graph.nodes[src].pred if late else graph.nodes[src].succ
            # A new member may not cross an outside reader (late) or input (early).
            # The same invariant holds for other regions in the same direction.
            for i in sorted((choices & available) - region, reverse=late):
                n = graph.nodes[i]
                if n.event != graph.nodes[anchor].event:
                    continue
                if late and any(t <= anchor for t in n.succ - region):
                    continue
                if mode == "cone" and not any(set(graph.bound[v].dst) <= region for v in n.outputs):
                    continue
                if not late and any(p >= anchor for p in n.pred - region):
                    continue
                if mode == "adjacent" and i != max(region) + 1:
                    continue
                region.add(i)
                work.append(i)
                if len(region) == limit:
                    break
        if len(region) > 1 and private(graph, region):
            available.difference_update(region)
            result.append(sorted(region))
            placed.update(dict.fromkeys(region, anchor))
    for i, n in enumerate(graph.nodes):
        for t in n.succ:
            a, b = placed.get(i, i), placed.get(t, t)
            if a > b or (a == b and (i not in placed or t not in placed)):
                raise ValueError(("reordered dependency", i, t, a, b))
    return result


def plan(graph, reasons, out):
    strict = {i for i, r in enumerate(reasons) if r == "pure"}
    live = strict | {i for i, r in enumerate(reasons) if r == "live"}
    layouts = {}
    for name, pool in (("strict", strict), ("live", live)):
        for mode in ("adjacent", "early", "late", "cone"):
            for limit in ((16,) if mode == "adjacent" else (2, 4, 8, 16, 32)):
                layouts[f"{name}_{mode}_{limit}"] = partition(graph, pool, limit, mode)
    # Counterfactual ceiling, before imposing group size or a common execution point.
    possible = {v for i in live for v in graph.nodes[i].outputs
                if all(t in live and graph.nodes[t].event == graph.nodes[i].event for t in graph.bound[v].dst)}
    watched = {graph.bound[v].src for v in possible}
    watched.update(t for v in possible for t in graph.bound[v].dst)
    summary = {}
    for label, regions in layouts.items():
        slots = {s for region in regions for s in region}
        values = [v for region in regions for v in private(graph, set(region))]
        if not set(values) <= possible or len(slots) != sum(map(len, regions)):
            raise ValueError(label)
        watched.update(slots)
        summary[label] = Counter(groups=len(regions), slots=len(slots), private=len(values),
                                 main=sum(graph.nodes[graph.bound[v].src].event == (MAIN,) for v in values))
    save(out / "layouts.tsv", summary)
    nodes = {}
    groups = {}
    for i in sorted(watched):
        n = graph.nodes[i]
        edges = []
        for v in n.outputs:
            b = graph.bound[v]
            if b.group and groups.setdefault(b.group, (i, b.dst)) != (i, b.dst):
                raise ValueError(("inconsistent publication group", v, b.group))
            edges.append(dict(value=v, cell=b.cell, dst=b.dst, group=b.group, possible=v in possible,
                              write=sum(graph.nodes[t].writes for t in b.dst),
                              read=sum(graph.nodes[t].reads for t in b.dst),
                              cross=sum(graph.nodes[t].event != n.event for t in b.dst)))
        nodes[i] = dict(ops=n.ops, emitted=n.emitted, event=n.event, live=n.live, outputs=edges)
    print("observed", len(watched), "possible", len(possible), "outputs",
          sum(len(n["outputs"]) for n in nodes.values()))
    (out / "regions.json").write_text(json.dumps(dict(nodes=nodes, layouts=layouts)) + "\n")


def main(folder, out):
    gc.disable()
    graph = Graph()
    graph.load(folder)
    reasons = graph.census(out)
    print(Counter(reasons))
    plan(graph, reasons, out)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
