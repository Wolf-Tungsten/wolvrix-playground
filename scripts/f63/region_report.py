"""D28. Replay the unchanged dispatch and change masks, one bit per Compute round."""
from collections import Counter, defaultdict
from functools import reduce
import json
from operator import or_
from pathlib import Path
import sys

from coverage import units
from demand import MAIN
from demand_instrument import NODE, numbers
from demand_report import source_samples
from flow import calls
from flow_report import digest, numeric, planes, save, table
from instrument import ACTIVE, HELPER, SINGLE, slot_number
from region_instrument import COMPARE


def workers(out, d26):
    full = out / "full"
    dirs = [full / f"cpu{i}/measure/full-grhsim" for i in range(8)]
    root = dirs[2]
    profiles = json.loads((full / "coverage.json").read_text())["profiles"]
    for path, ref in zip(dirs, profiles, strict=True):
        if digest(path / "coverage.profraw") != ref:
            raise ValueError(path)
    for name in ("rounds", "slots", "checks"):
        file = f"d28-{name}.tsv"
        paths = dirs if name == "slots" else [*dirs, full / "trace"]
        if len({digest(d / file) for d in paths}) != 1:
            raise ValueError(f"inconsistent {file}")
    for path, d in ((root, "cpu2/measure/full-grhsim"), (full / "trace", "trace")):
        if digest(path / "d28-slots.tsv") != digest(d26 / "full" / d / "d26-slots.tsv"):
            raise ValueError(f"D26 mismatch for {path}")
    rounds, = map(numeric, table(root / "d28-rounds.tsv"))
    if (rounds["evals"], rounds["steps"], rounds["events"], rounds["reentry"], rounds["edges"]) != (
            605391, 908091, 608470, 302700, 302695):
        raise ValueError(rounds)
    counts = list(map(numeric, table(root / "d28-slots.tsv")))
    for i, row in enumerate(counts):
        if i != row.pop("slot"):
            raise ValueError(i)
        row["visits"] = row["single"] + row["mask"] + row["sparse"]
    totals = Counter()
    for row in counts:
        totals.update(row)
    print("dispatch", dict(rounds), dict(totals))
    totals["reentry_slots"] = totals.pop("reentry")
    save(out / "dispatch.tsv", {"model": rounds + totals})
    return root, rounds, counts


def scope(node):
    return "main" if node["event"] == [MAIN] else "single" if len(node["event"]) == 1 else "multiple"


def union(items):
    return reduce(or_, items, 0)


def windows(candidates, pred, succ, limit):
    """Contract a producer and ALL users of a private value at a legal schedule cut.

    Nonparticipants retain their relative positions. Higher static multiplicity
    first, with no activity, execution counts or sampling in the sort key.
    """
    groups, rank = {}, {}

    def pos(s):
        return rank.get(s, s << 16)

    for original in sorted(candidates, key=lambda g: (-candidates[g], len(g), g[-1] - g[0], g)):
        merged = {t for s in original for t in groups.get(s, (s,))}
        if len(merged) > limit:
            continue
        inputs = {p for s in merged for p in pred[s]} - merged
        outputs = {t for s in merged for t in succ[s]} - merged
        low = max(min(merged) << 16, max(map(pos, inputs), default=-1) + 1)
        high = min(max(merged) << 16, min(map(pos, outputs), default=1 << 48) - 1)
        if low > high:
            continue
        for s in merged:
            groups[s] = merged
            rank[s] = (low + high) // 2
    for s, group in groups.items():
        if (any(pos(p) >= pos(s) for p in pred[s] - group)
                or any(pos(t) <= pos(s) for t in succ[s] - group)):
            raise ValueError(("crossed boundary", group))
    return [sorted(group) for s, group in sorted(groups.items()) if s == min(group)]


def bands(masks, touched):
    """Partition the touched rounds by active fraction, including zero at entry."""
    digits = []
    for mask in masks:
        carry = mask
        for i, bit in enumerate(digits):
            if not carry:
                break
            carry, digits[i] = bit & carry, bit ^ carry
        if carry:
            digits.append(carry)

    def at_least(k):
        result = touched
        for i in range(max(k.bit_length(), len(digits))):
            bit = digits[i] if i < len(digits) else 0
            result = (result & bit) if k & (1 << i) else (result | bit)
        return result & touched

    n = len(masks)
    full, dense, half, some = map(at_least, [n, (n * 3 + 3) // 4, (n + 1) // 2, 1])
    return {"full": full, "dense": dense ^ full, "half": half ^ dense,
            "sparse": some ^ half, "zero": touched ^ some}


def propagate(region, active, edges):
    """Skip private comparisons by forwarding execution on every producer visit."""
    work = {s: active[s] for s in region}
    for s in region:
        for t in edges[s]:
            if t <= s or t not in work:
                raise ValueError((s, t))
            work[t] |= work[s]
    return work


class Replay:
    def __init__(self, out, d26):
        root, rounds, counts = workers(out, d26)
        self.final = calls(d26 / "graph.txt.calls")
        self.counts = counts
        plan = json.loads((out / "regions.json").read_text())
        self.nodes = {int(i): n for i, n in plan["nodes"].items()}
        self.layouts = plan["layouts"]
        self.values = {e["value"]: (s, e) for s, n in self.nodes.items() for e in n["outputs"]}
        self.targets = {e["group"] or -v: e["dst"] for v, (s, e) in self.values.items()}
        self.bits = list(planes(root / "d28-bits.bin", rounds["steps"], rounds["columns"]))
        self.initial, self.repeat, event, main = self.bits[:4]
        if any(b.bit_count() != rounds[k] for b, k in (
                (event, "events"), (main, "edges"), (self.repeat, "reentry"))) or main & ~event:
            raise ValueError("wrong round markers")
        self.active, self.entry, self.forward, self.append = {}, {}, {}, {}
        for i, s in enumerate(self.nodes):
            j = 4 + 3 * i
            v, f, a = self.bits[j:j + 3]
            phase = main if scope(self.nodes[s]) == "main" else event
            if f & a or (f | a) & ~v or v & ~phase or any(b.bit_count() != counts[s][k] for b, k in (
                    (v, "visits"), (a, "appended"), (f, "forwarded"),
                    (v & self.initial, "initial"), (v & self.repeat, "reentry"))):
                raise ValueError(f"inconsistent activity {s}")
            self.active[s], self.entry[s] = v, v ^ (f | a)
            self.forward[s], self.append[s] = f, a
        self.rows = defaultdict(list)
        self.checks = defaultdict(list)
        changes, sites, count = Counter(), Counter(), Counter()
        for r, c in zip(table(out / "checks.tsv"), map(numeric, table(root / "d28-checks.tsv")), strict=True):
            s, col = int(r["slot"]), int(r["col"])
            if int(r["id"]) != c["id"] or not 0 <= c["changed"] <= c["count"] <= counts[s]["visits"]:
                raise ValueError((r, c))
            values = numbers(r["values"]) if r["values"] else ()
            self.rows[r["file"], int(r["line"])].append((s, values, c["count"]))
            if not values:
                continue
            if any(self.values[v][0] != s for v in values):
                raise ValueError((s, values))
            sites[values] += c["count"]
            changes[col] += c["changed"]
            count[values] = col
        by_value = set()
        for values, n in sites.items():
            s, e = self.values[values[0]]
            col = count[values]
            if n != counts[s]["visits"] or by_value.intersection(values) or bool(col) != e["possible"]:
                raise ValueError(("nonuniform comparison", values, n, counts[s]))
            by_value.update(values)
            if col and (changes[col] != self.bits[col].bit_count() or self.bits[col] & ~self.active[s]
                        or any(self.bits[col] & ~self.active[t] for t in e["dst"])):
                raise ValueError(("inconsistent notification", values, col, s, e["dst"]))
            self.checks[s].append((values, col))
        if by_value != self.values.keys() or set(count.values()) - {0} != set(
                range(4 + 3 * len(self.nodes), len(self.bits))):
            raise ValueError("incomplete comparisons")
        print("watched", len(self.active), "checks", len(sites), "sites", len(self.rows),
              "executions", sites.total(), "changed", changes.total())

    def eligible(self, live, kind):
        return {v for v, (s, e) in self.values.items() if e["possible"]
                and (kind == "all" or scope(self.nodes[s]) == kind)
                and (live or not (self.nodes[s]["live"] or any(self.nodes[t]["live"] for t in e["dst"])))}

    def extra_layouts(self, graph):
        pred, succ = defaultdict(set), defaultdict(set)
        with (graph / "graph.txt").open() as f:
            for line in f:
                if not line.startswith("B "):
                    continue
                fields = line.split()
                p = int(fields[2])
                for t in map(int, fields[7:]):
                    if p in self.nodes:
                        succ[p].add(t)
                    if t in self.nodes and p >= 0:
                        pred[t].add(p)
        self.same_byte = {s for s, inputs in pred.items() if any(p // 8 == s // 8 for p in inputs)}
        for live in (False, True):
            pool = self.eligible(live, "all")
            candidates = Counter((s, *sorted(e["dst"])) for v, (s, e) in self.values.items() if v in pool)
            for limit in (2, 4, 8, 16, 32):
                name = ("live" if live else "strict") + f"_window_{limit}"
                self.layouts[name] = windows(candidates, pred, succ, limit)

    def ceiling(self, out):
        result = {}
        for live in (False, True):
            for kind in ("main", "single", "multiple", "all"):
                name = ("live" if live else "strict") + "." + kind
                values = self.eligible(live, kind)
                members = {s for v in values for s in (self.values[v][0], *self.values[v][1]["dst"])}
                c = Counter(slots=len(members), private=len(values),
                            visits=sum(self.counts[s]["visits"] for s in members))
                requests = defaultdict(int)
                for s in members:
                    flags = defaultdict(int)
                    for vs, col in self.checks[s]:
                        if vs[0] not in values:
                            continue
                        if not set(vs) <= values:
                            raise ValueError(vs)
                        e = self.values[vs[0]][1]
                        visits = self.counts[s]["visits"]
                        c.update(checks=visits, changed=self.bits[col].bit_count(),
                                 bulk_checks=visits * (len(vs) > 1), lanes=len(vs) * visits)
                        flags[e["group"] or -vs[0]] |= self.bits[col]
                    for key, change in flags.items():
                        dst = self.targets[key]
                        c.update(updates=change.bit_count(), requests=change.bit_count() * len(dst))
                        for t in dst:
                            requests[t] |= change
                c["notified"] = sum(v.bit_count() for v in requests.values())
                result[name] = c
        save(out / "ceiling.tsv", result)

    def region(self, members):
        inside = set(members)
        private = set()
        edges = defaultdict(set)
        changes = defaultdict(int)
        sizes = Counter(slots=len(members), groups=1, span=members[-1] - members[0] + 1,
                        bytes=len({s // 8 for s in members}))
        checks, boundary = Counter(), Counter()
        changed = []
        roots = set(members)
        for s in members:
            node = self.nodes[s]
            sizes.update(graph_ops=node["ops"], live=int(node["live"]), shared=int(self.final[s][1] >= 0))
            for v in node["outputs"]:
                roots.difference_update(v["dst"])
                outside = set(v["dst"]) - inside
                if not outside:
                    private.add(v["value"])
                    edges[s].update(v["dst"])
                else:
                    sizes.update(exits=1, mixed=int(len(outside) < len(v["dst"])), readers=len(outside),
                                 cross=v["cross"], state_read=v["read"], write_or_call=v["write"])
            for values, col in self.checks[s]:
                if values[0] in private:
                    checks[s] += 1
                    if not col or not set(values) <= private:
                        raise ValueError(values)
                    key = self.values[values[0]][1]["group"] or -values[0]
                    changes[key] |= self.bits[col]
                    changed.append(self.bits[col])
                else:
                    boundary[s] += 1
        if not roots or len({tuple(self.nodes[s]["event"]) for s in members}) != 1:
            raise ValueError(members)
        sizes.update(private=len(private), comparisons=checks.total(), outward=boundary.total(), roots=len(roots))
        sizes["same_byte_inputs"] = len(inside & self.same_byte)
        requests = defaultdict(int)
        for key, mask in changes.items():
            for t in self.targets[key]:
                requests[t] |= mask
        active = self.active
        work = propagate(members, active, edges)
        # A retained private value is needed when a consumer executes alone.
        carry = [union(work[t] for t in dst) & ~work[s] for s, dst in edges.items()]
        total = union(active[s] for s in members)
        normal = total & ~(self.initial | self.repeat)
        sizes.update(init=(total & self.initial).bit_count(),
                     reentry=(total & self.repeat & ~self.initial).bit_count(),
                     init_slots=sum((active[s] & self.initial).bit_count() for s in members),
                     reentry_slots=sum((active[s] & self.repeat & ~self.initial).bit_count() for s in members),
                     all_forwarded=sum(self.counts[s]["forwarded"] for s in members),
                     all_appended=sum(self.counts[s]["appended"] for s in members),
                     all_visits=sum(self.counts[s]["visits"] for s in members))

        def count(mask):
            result = Counter()
            if not mask:
                return result
            rounds = mask.bit_count()
            result["rounds"] = rounds
            for s in members:
                old = (mask & active[s]).bit_count()
                more = (mask & work[s]).bit_count() - old
                extra = rounds - old
                if not 0 <= more <= extra:
                    raise ValueError((members, s))
                ops = self.nodes[s]["ops"]
                result.update(visits=old, ops=ops * old, entry=(mask & self.entry[s]).bit_count(),
                              checks=checks[s] * old, keep=boundary[s] * old,
                              local_extra=more, local_ops=more * ops, local_checks=more * boundary[s],
                              static_extra=extra, static_ops=extra * ops, static_checks=extra * boundary[s])
            result["dispatch"] = result["visits"] - rounds
            result["changed"] = sum((mask & b).bit_count() for b in changed)
            for key, change in changes.items():
                updates = (mask & change).bit_count()
                result.update(updates=updates, requests=updates * len(self.targets[key]))
            for t, request in requests.items():
                notify = mask & request
                result.update(notified=notify.bit_count(), ready=(notify & self.entry[t]).bit_count(),
                              forwarded=(notify & self.forward[t]).bit_count(),
                              appended=(notify & self.append[t]).bit_count())
            result["carry"] = sum((mask & b).bit_count() for b in carry)
            return result

        dist = {}
        for mode, series in (("after", active), ("entry", self.entry)):
            for label, mask in bands([series[s] for s in members], normal).items():
                if mask:
                    dist[mode + "." + label] = count(mask)
        current, other = Counter(), Counter()
        for k, d in dist.items():
            (current if k.startswith("after.") else other).update(d)
        if (current != other or current["rounds"] != normal.bit_count()
                or current["visits"] + sizes["init_slots"] + sizes["reentry_slots"] != sizes["all_visits"]
                or current["notified"] != current["ready"] + current["forwarded"] + current["appended"]):
            raise ValueError((members, current, other))
        # Once external predecessors have run, no in-region publication can
        # affect a root. Its original activity is available before evaluation.
        root_mask = normal
        for s in roots:
            root_mask &= active[s]
        dist["roots.full"] = count(root_mask)
        dist["roots.rest"] = count(normal ^ root_mask)
        if dist["roots.full"] + dist["roots.rest"] != current:
            raise ValueError(("root split", members))
        sizes.update({"fallback_" + k: v for k, v in count(total ^ normal).items()})
        return sizes, current, dist, private

    def analyze(self, out):
        costs, density, details = defaultdict(Counter), defaultdict(Counter), {}
        cache, selected = {}, {}
        for label, regions in self.layouts.items():
            allocated = set()
            for members in regions:
                key = tuple(members)
                if allocated.intersection(key):
                    raise ValueError(("overlap", label, members))
                allocated.update(key)
                if key not in cache:
                    cache[key] = self.region(members)
                sizes, current, dist, private = cache[key]
                width = len(members)
                family = scope(self.nodes[members[0]])
                size = "size" + str(next(k for k in (2, 4, 8, 16, 32) if width <= k))
                description = sizes.copy()
                description.update(current)
                scopes = ["all", family]
                # Descriptive subsets, never inputs to partitioning or emission.
                if label == "strict_window_16":
                    if not sizes["same_byte_inputs"]:
                        scopes.append("no_same_byte_input")
                    if family == "main" and width == 13 and sizes["roots"] == 8:
                        scopes.append("eight_roots_13")
                    if current["rounds"] and 10 * dist.get("after.full", Counter())["rounds"] >= 9 * current["rounds"]:
                        scopes.append("joint90")
                for tag in scopes:
                    name = label + "." + tag
                    costs[name].update(description)
                    costs[name + "." + size].update(description)
                    values, slots = selected.setdefault(name, (set(), set()))
                    values.update(private)
                    slots.update(members)
                    for part, bucket in dist.items():
                        density[f"{name}.all.{part}"].update(bucket)
                        density[f"{name}.{size}.{part}"].update(bucket)
                details[f"{label}.{family}." + ",".join(map(str, members))] = description
            print(label, len(cache), "distinct groups", "visits", costs[label + ".all"]["visits"])
        save(out / "cost.tsv", costs)
        save(out / "density.tsv", density)
        save(out / "by-region.tsv", details)
        for live in (False, True):
            for tag in ("main", "single", "multiple", "all"):
                values = self.eligible(live, tag)
                selected[("live" if live else "strict") + "." + tag] = (
                    values, {s for v in values for s in (self.values[v][0], *self.values[v][1]["dst"])})
        return selected


def sources(replay, selected, out, model, d25, capture):
    """Compare original D25 coverage and D24 IPs, keeping shared attribution separate."""
    totals, samples = source_samples(capture)
    shared = defaultdict(set)
    for slot, g, *_ in replay.final.values():
        if g >= 0:
            shared[g].add(slot)
    guards, bodies, helpers = Counter(), Counter(), Counter()
    guard_hits, comparisons = Counter(), {}
    reference = Counter(cycles=totals["cycles"])
    for src, hits, branches, _ in units(d25 / "counts.lcov.gz", model):
        byte = slot = group = None
        batch = False
        for i, line in enumerate(src.read_text().splitlines(), 1):
            if not line.startswith(" ") and "::Impl::" in line:
                byte = slot = group = None
                batch = "::p_compute_batch_" in line
                if m := HELPER.search(line):
                    group = int(m[2])
                elif m := NODE.search(line):
                    slot = int(m[1])
            if batch and ("const auto activeByte =" in line or line == "            }"):
                slot = None
                if m := ACTIVE.search(line):
                    byte = int(m[1])
            site = src.name, i
            weight = samples[site]["cycles"] if site in samples else 0
            if "if ((pendingByte &" in line and (m := SINGLE.search(line)):
                slot = slot_number(byte, int(m[1]))
                if slot in guard_hits or branches[i][0][1] != replay.counts[slot]["single"]:
                    raise ValueError((src.name, i, slot))
                guards[slot] += weight
                guard_hits[slot] = hits[i]
                continue
            if "grh_storage_" in line and COMPARE.search(line):
                reference.update(model_checks=hits[i], model_compare_cycles=weight)
            if site in replay.rows:
                if sum(n for s, vs, n in replay.rows[site]) != hits[i]:
                    raise ValueError(("D25 check", site, hits[i], replay.rows[site][:3]))
                if weight:
                    comparisons[site] = weight, hits[i]
            if weight and group is not None:
                helpers[group] += weight
            elif weight and slot is not None:
                bodies[slot] += weight
    if (totals["cycles"], len(guard_hits), guard_hits.total()) != (202782, 44070, 2907552256):
        raise ValueError((totals, guard_hits.total()))
    result = {"reference": reference}
    print("D25 matched", len(replay.rows), "sites", dict(reference))
    for label, (values, members) in selected.items():
        c = Counter(guard_checks=sum(guard_hits[s] for s in members),
                    guard_cycles=sum(guards[s] for s in members), body_cycles=sum(bodies[s] for s in members),
                    single=sum(replay.counts[s]["single"] for s in members),
                    mask=sum(replay.counts[s]["mask"] for s in members),
                    sparse=sum(replay.counts[s]["sparse"] for s in members))
        for g, weight in helpers.items():
            if shared[g] <= members:
                c["helper_cycles"] += weight
            elif shared[g] & members:
                c["mixed_helper"] += weight
        for site, (weight, hits) in comparisons.items():
            inside = [n for s, vs, n in replay.rows[site] if vs and vs[0] in values]
            if not inside:
                continue
            if len(inside) == len(replay.rows[site]):
                c["compare_cycles"] += weight
            else:
                c["mixed_compare"] += weight
            if hits:
                c["weighted_compare"] += weight * sum(inside) / hits
        c["weighted_compare"] = round(c["weighted_compare"], 4)
        c["exclusive"] = c["guard_cycles"] + c["body_cycles"] + c["helper_cycles"]
        result[label] = c
    save(out / "exposure.tsv", result)


if __name__ == "__main__":
    output, graph, model, d25, capture = map(Path, sys.argv[1:])
    replay = Replay(output, graph)
    replay.ceiling(output)
    replay.extra_layouts(graph)
    selected = replay.analyze(output)
    sources(replay, selected, output, model, d25, capture)
