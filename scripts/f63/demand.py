"""D27. Sufficient conditions for hiding private data, without changing the schedule."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import gc
from pathlib import Path
import re
import sys

from flow import calls
from flow_report import save


# Each alternative is a disjunction of signed, already available bits.
# The result is unobserved if all literals in one such set are false.
NEVER = ()
ALWAYS = (frozenset(),)
MAIN = 34844924
RESET = re.compile(r"reset|(?:^|_)(?:a|s)?rst(?:_|$)", re.I)


def minimal(cuts):
    result = []
    for c in sorted(set(cuts), key=len):
        if len(c) <= 4 and not any(-v in c for v in c) and not any(r <= c for r in result):
            result.append(c)
    return tuple(result)


def alternative(x, y):
    if not y or x == y:
        return x
    return minimal(x + y) if x else y


def all_uses(x, y):
    if not x or not y:
        return NEVER
    if x == ALWAYS or x == y:
        return y
    if y == ALWAYS:
        return x
    return minimal(a | b for a in x for b in y)


def data_index(kind, n):
    if 65537 <= kind <= 65540:
        return n - (2 if kind in (65538, 65540) else 1)
    return -1


@dataclass(slots=True)
class Node:
    slot: int
    main: bool
    simple: bool
    outputs: list = field(default_factory=list)
    ops: list = field(default_factory=list)
    wakes: set = field(default_factory=set)
    sticky: bool = False


class Demand:
    def __init__(self):
        self.nodes = []
        self.owners = {}
        self.readers = {}
        self.cells = {}
        self.external = set()
        self.excluded = set()
        self.zero = set()
        self.one = set()
        self.fire = None
        self.census = defaultdict(Counter)

    def load(self, folder):
        final = calls(folder / "graph.txt.calls")
        reset_states = set()
        constants = set()
        with (folder / "graph.txt").open() as f:
            for line in f:
                kind = line[0]
                s = line.split()
                if kind == "N":
                    node, slot = map(int, s[1:3])
                    index, group, row, pending, again = final[node]
                    if node != slot or slot != index or index != len(self.nodes):
                        raise ValueError(line)
                    main = tuple(map(int, s[10:])) == (MAIN,)
                    simple = not (pending or again or int(s[5]) or int(s[9]))
                    n = Node(slot, main, simple)
                    self.nodes.append(n)
                elif kind == "B":
                    v, p, width, native, phase = map(int, s[1:6])
                    self.owners[v] = p
                    self.readers[v] = tuple(map(int, s[7:]))
                    if phase or p < 0 or s[6] == "-":
                        self.external.add(v)
                    if width == native == 1 and (m := re.fullmatch(r"grh_storage_0\[(\d+)\]", s[6])):
                        self.cells[v] = int(m[1])
                elif kind == "I":
                    self.excluded.add(int(s[1]))
                elif kind == "P":
                    self.external.add(int(s[1]))
                elif kind == "H" and int(s[1]) == MAIN:
                    self.fire = int(s[2])
                elif kind == "D" and int(s[1]) == MAIN and s[2:] != ["1", "posedge"]:
                    raise ValueError(line)
                elif kind == "C":
                    v = int(s[1])
                    constants.add(v)
                    if int(s[3]):
                        self.zero.add(v)
                    elif int(s[2]) == 1:
                        self.one.add(v)
                elif kind == "S" and len(s) > 5 and RESET.search(s[5]):
                    reset_states.add(int(s[1]))
                elif kind == "W":
                    n.wakes = {int(w[1:]) for w in s[2:] if w.startswith("v")}
                elif kind == "T":
                    n.sticky = True
                elif kind == "O":
                    fields = tuple(map(int, s[2:]))
                    k, flags, state, count = fields[:4]
                    end = 4 + 3 * count
                    results, args = fields[4:end:3], fields[end:]
                    if (flags & 64 and state in reset_states
                            or flags & 32 and any(v in self.excluded for v in args)):
                        self.excluded.update(results)
                    for v in results:
                        if v in self.owners:
                            if self.owners[v] != n.slot:
                                raise ValueError(v)
                            n.outputs.append(v)
                    self.census["model"]["ops"] += 1
                    if flags & 128:
                        self.census["model"]["writers"] += 1
                    if n.main:
                        n.ops.append((k, flags, results, args, count == 1 and fields[5] == fields[6] == 1))
        if (len(self.nodes), len(self.owners), self.cells[self.fire]) != (98799, 289261, 262136):
            raise ValueError("unexpected model")
        self.external.update(constants)
        self.census["model"].update(slots=len(self.nodes), main=sum(n.main for n in self.nodes),
                                    sticky=sum(n.sticky for n in self.nodes))

    def literal(self, v, n, negative=False):
        if v in (self.one if negative else self.zero):
            return ALWAYS
        if (v not in self.cells or v not in n.wakes or v in self.external or v in self.excluded
                or not 0 <= self.owners[v] < n.slot or not self.nodes[self.owners[v]].main):
            return NEVER
        return (frozenset((-v if negative else v,)),)

    def proof(self, n, selectors):
        # Stop forward propagation at the consumer's input boundaries. A
        # local gate cannot become its own control or skip an earlier reader.
        low, high = {}, {}

        def zero(v):
            if v not in low:
                low[v] = self.literal(v, n)
            return low[v]

        def one(v):
            if v not in high:
                high[v] = self.literal(v, n, True)
            return high[v]

        for k, flags, results, args, bit in n.ops:
            if not bit or not flags & 32 or flags & (64 | 128 | 256):
                continue
            v, = results
            if k in (17, 22):
                low[v] = alternative(zero(args[0]), zero(args[1]))
            elif k in (18, 23):
                low[v] = all_uses(zero(args[0]), zero(args[1]))
            elif k in (21, 24):
                low[v], high[v] = one(args[0]), zero(args[0])
            elif k == 35:
                low[v], high[v] = zero(args[0]), one(args[0])
            elif k == 34:
                sel, a, b = args
                low[v] = all_uses(alternative(zero(sel), zero(a)), alternative(one(sel), zero(b)))

        # An outgoing publication is a real observation here. To allow it
        # to be stale we analyse the whole producer separately below.
        demand = dict.fromkeys(n.outputs, NEVER)
        for k, flags, results, args, bit in reversed(n.ops):
            pure = flags & 32 and not flags & (64 | 128 | 256) and 2 <= k <= 41
            blocked = demand.get(results[0], NEVER) if pure and len(results) == 1 else NEVER
            data = data_index(k, len(args))
            for i, v in enumerate(args):
                gate = blocked
                if i == data and args[0] == self.fire:
                    gate = zero(args[1])
                if selectors and pure:
                    if k in (17, 22):
                        gate = alternative(gate, zero(args[1 - i]))
                    if k == 34 and i > 0:
                        gate = alternative(gate, (zero if i == 1 else one)(args[0]))
                demand[v] = all_uses(demand.get(v, ALWAYS), gate)
        return demand

    def analyze(self, selectors):
        scope = "selectors" if selectors else "write"
        remote, observed = {}, defaultdict(set)
        for n in self.nodes:
            if not n.main or not n.simple or n.sticky:
                continue
            need = self.proof(n, selectors)
            counts = self.census[scope]
            counts.update(slots=1, ops=len(n.ops))
            for v, proof in need.items():
                p = self.owners.get(v, -1)
                if p < 0 or p == n.slot:
                    continue
                if p > n.slot:
                    raise ValueError((p, n.slot, v))
                observed[v].add(n.slot)
                valid = tuple(c for c in proof if c and all(self.owners[abs(g)] < p for g in c))
                remote[v] = all_uses(remote.get(v, ALWAYS), valid)
            local = defaultdict(list)
            for k, f, results, args, bit in n.ops:
                if f & 128:
                    counts["writers"] += 1
                if len(results) != 1 or results[0] in self.owners or not 2 <= k <= 47:
                    continue
                counts["internal"] += 1
                c = choose(need.get(results[0], NEVER), n.wakes)
                if c and f & 32 and not f & (128 | 256):
                    local[c].append((k, f, results[0]))
            for c, ops in local.items():
                yield self.record(scope, "local", n, c, ops)

        for n in self.nodes:
            if not n.main or not n.simple or n.sticky or not n.outputs:
                continue
            if any(not f & 32 or f & (128 | 256) or k > 47 for k, f, *_ in n.ops):
                continue
            counts = self.census[scope]
            counts["publishers"] += 1
            joint = ALWAYS
            for v in n.outputs:
                readers = set(self.readers[v]) - {n.slot}
                allowed = (readers and readers == observed[v] and v not in self.external
                           and v not in self.excluded and all(r > n.slot for r in readers))
                proof = remote.get(v, NEVER) if allowed else NEVER
                counts["outputs"] += 1
                counts["hidden"] += bool(proof)
                joint = all_uses(joint, proof)
            c = choose(joint, n.wakes)
            if c:
                ops = [(k, f, r[0]) for k, f, r, *_ in n.ops if k != 1 and len(r) == 1]
                if len(ops) == len(n.ops):
                    yield self.record(scope, "publisher", n, c, ops)

    def record(self, scope, kind, n, c, ops):
        guards = sorted(c)
        cells = [self.cells[abs(v)] for v in guards]
        readings = sum(bool(f & 64) for k, f, v in ops)
        emitted = sum(bool(f & 4) for k, f, v in ops)
        key = (scope, kind, n.slot, tuple(guards))
        extra = sum(1 << i for i, v in enumerate(guards) if abs(v) not in n.wakes)
        self.census[scope + "_" + kind].update(groups=1, ops=len(ops), reads=readings, emitted=emitted,
                                             subscriptions=extra.bit_count(), outputs=len(n.outputs) if kind == "publisher" else 0)
        return (*key, cells, extra, readings, emitted, [v for k, f, v in ops],
                [k for k, f, v in ops], [self.owners[abs(g)] for g in guards])


def choose(proof, wakes):
    return min((c for c in proof if c), default=None,
               key=lambda c: (sum(abs(v) not in wakes for v in c), len(c), sorted(c)))


def main(folder, out):
    gc.disable()
    graph = Demand()
    graph.load(folder)
    print("loaded", graph.census["model"])
    with (out / "groups.tsv").open("w") as f:
        print("scope\tkind\tslot\tguards\tcells\textra\treads\temitted\tvalues\tops\tcontrol_slots", file=f)
        for selectors in (False, True):
            for row in graph.analyze(selectors):
                print(*(",".join(map(str, x)) if isinstance(x, (list, tuple)) else x for x in row),
                      sep="\t", file=f)
            print(dict(graph.census))
    save(out / "census.tsv", graph.census)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
