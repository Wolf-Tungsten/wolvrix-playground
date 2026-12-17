"""D27. Charge measured source work, guard tests and missing refreshes separately."""
from collections import Counter, defaultdict
from pathlib import Path
import sys

from coverage import edges, units
from demand_instrument import ASSIGN, NODE, names, numbers
from flow import calls
from flow_report import digest, numeric, save, table
from instrument import ACTIVE, HELPER, SINGLE, slot_number
from samples import locations, read_capture


PHASES = ("ll", "lh", "hl", "hh", "first_low", "first_high")
SCOPES = ("write", "selectors")
SIZES = (4, 8, 16, 32, 64, 128, 256)


def history(data, prefix=""):
    return Counter({k: data[prefix + k] for k in PHASES})


def disabled(h):
    return h["ll"] + h["hl"]


def enabled(h):
    return h["lh"] + h["hh"] + h["first_high"]


def check_history(h):
    initial = h["first_low"] + h["first_high"]
    if initial != int(bool(sum(h.values()))) or h["first_high"] + h["lh"] - h["hl"] not in (0, 1):
        raise ValueError(h)


def workers(q, z):
    full = q / "full"
    dirs = [full / f"cpu{i}/measure/full-grhsim" for i in range(8)]
    root = dirs[2]
    original = z / "full/cpu2/measure/full-grhsim"
    for name in ("rounds", "slots", "gates", "work", "blocks", "writes"):
        file = f"d27-{name}.tsv"
        if len({digest(d / file) for d in [*dirs, full / "trace"]}) != 1:
            raise ValueError(f"inconsistent {file}")
    rounds, = map(numeric, table(root / "d27-rounds.tsv"))
    ref, = map(numeric, table(original / "d26-rounds.tsv"))
    if any(rounds[k] != ref[k] for k in ("evals", "steps", "events", "reentry")):
        raise ValueError(rounds)
    slots = list(map(numeric, table(root / "d27-slots.tsv")))
    total = Counter()
    for s, base in zip(slots, map(numeric, table(original / "d26-slots.tsv")), strict=True):
        if (s["slot"] != base["slot"] or s["visits"] != base["single"] + base["mask"] + base["sparse"]
                or not 0 <= s["with_yes"] <= s["with_check"] <= s["visits"]):
            raise ValueError((s, base))
        total.update(s)
    del total["slot"]
    print("eight matching workers", dict(rounds), dict(total))
    save(q / "dispatch.tsv", {"model": rounds + total})
    return root, slots, rounds["edges"]


def selections(q, root, slots):
    info = list(table(q / "selects.tsv"))
    records = [Counter() for _ in info]
    totals = defaultdict(Counter)
    index = 0
    for w in map(numeric, table(root / "d27-writes.tsv")):
        while index + 1 < len(info) and int(info[index + 1]["base"]) <= w["id"]:
            index += 1
        item = info[index]
        h = history(w)
        check_history(h)
        if w["id"] >= int(item["base"]) + int(item["rows"]) or sum(h.values()) > slots[w["slot"]]["visits"]:
            raise ValueError(w)
        records[index].update(h)
        for k in ("all", item["data"]):
            totals[k]["reached_rows"] += 1
    result = defaultdict(dict)
    for item, h in zip(info, records, strict=True):
        yes, checks = enabled(h), sum(h.values())
        result[item["file"]][int(item["line"])] = (yes, checks - yes)
        for k in ("all", item["data"]):
            totals[k].update(h)
            totals[k].update(sites=1, checks=checks, yes=yes)
    t = totals["all"]
    if (t["sites"], t["checks"], t["yes"]) != (36515, 5508126210, 404276260):
        raise ValueError(t)
    save(q / "selection.tsv", totals)
    return result


def actual(q, root, slots, groups):
    block = []
    for r in map(numeric, table(root / "d27-blocks.tsv")):
        if r["id"] != len(block):
            raise ValueError(r)
        block.append(r["visits"])
    measured = defaultdict(Counter)
    skipped = {}
    work = map(numeric, table(root / "d27-work.tsv"))
    for i, (r, counts) in enumerate(zip(map(numeric, table(q / "refs.tsv")), work, strict=True)):
        h = history(counts)
        gate = r["gate"]
        skipped[r["block"], gate] = disabled(h)
        if (i != r["id"] or counts["id"] != i or counts["visits"] != block[r["block"]]
                or sum(h.values()) != counts["visits"] or counts["visits"] > slots[int(groups[gate]["slot"])]["visits"]):
            raise ValueError((r, counts))
        m = measured[gate]
        for key, n in h.items():
            m["work_" + key] += n * r["count"]
        for key, count in (("assign", r["count"]), ("reads", r["reads"]), ("moves", r["moves"]),
                           ("logic", r["count"] - r["reads"] - r["moves"])):
            m[key] += count * counts["visits"]
            m["skip_" + key] += count * disabled(h)
    return measured, block, skipped


def publisher(gate, h, edge_count):
    edges = history(gate, "edge_")
    check_history(edges)
    if (sum(edges.values()) != edge_count or any(h[k] > edges[k] for k in PHASES)
            or gate["marked"] != gate["added"] + gate["overlap"] + gate["dirty"]
            or gate["marked"] > disabled(h) or gate["overlap"] > h["lh"]
            or gate["added"] > edges["lh"] - h["lh"]
            or not gate["absent"] <= gate["signals"] <= gate["toggles"]):
        raise ValueError(gate)
    return edges


def report_groups(q, root, edge_count, slots, groups, measured, final):
    buckets = defaultdict(Counter)
    details = {}
    pubs = {scope: {int(g["slot"]) for g in groups if g["kind"] == "publisher" and g["scope"] == scope}
            for scope in SCOPES}
    for i, (r, gate) in enumerate(zip(groups, map(numeric, table(root / "d27-gates.tsv")), strict=True)):
        scope, kind, slot = r["scope"], r["kind"], int(r["slot"])
        h = history(gate)
        visits = sum(h.values())
        if i != gate["id"] or visits != slots[slot]["visits"]:
            raise ValueError((i, r, gate))
        ops = len(numbers(r["ops"]))
        controls = len(numbers(r["guards"]))
        b = Counter(groups=1, ops=ops, visits=visits, tests=controls * visits, closed=disabled(h),
                    nominal=ops * visits, off_ops=disabled(h) * ops, slot_reads=int(r["reads"]) * visits)
        b.update(h)
        prefix = scope + "_" + kind
        labels = [prefix, prefix + ("_shared" if final[slot][1] >= 0 else "_unshared")]
        if kind == "publisher":
            e = publisher(gate, h, edge_count)
            b.update({"edge_" + k: n for k, n in e.items()})
            for k in ("marked", "dirty", "overlap", "added", "toggles", "signals", "absent"):
                b[k] += gate[k]
            extra_high = e["hh"] + e["lh"] - h["hh"] - h["lh"]
            b.update(subscriptions=int(r["extra"]).bit_count(), high_edges=e["hh"] + e["lh"],
                     restore_ops=gate["added"] * ops, net_ops=(disabled(h) - gate["added"]) * ops,
                     high_absent=extra_high, high_absent_ops=extra_high * ops,
                     control_conflict=int(bool(pubs[scope].intersection(numbers(r["control_slots"])))))
            labels.append(prefix + ("_state" if int(r["reads"]) else "_pure"))
            if not b["control_conflict"]:
                labels.append(prefix + "_independent_control")
        else:
            b.update(measured[i])
            if b["assign"] > b["nominal"] or b["skip_assign"] > b["off_ops"]:
                raise ValueError((i, b))
            for threshold in SIZES:
                if ops - int(r["reads"]) - r["ops"].split(",").count("35") >= threshold:
                    labels.append(prefix + "_ge" + str(threshold))
                    if controls == 1 and not int(r["reads"]):
                        labels.append(prefix + "_one_pure_ge" + str(threshold))
            if slot in pubs[scope]:
                labels.append(prefix + "_in_publisher")
            if b["assign"] and not b["skip_assign"]:
                labels.append(prefix + "_no_skip")
            if b["skip_logic"] > 0:
                labels.append(prefix + "_some_logic")
            if int(r["reads"]) == 0:
                labels.append(prefix + "_pure")
        for label in labels:
            buckets[label].update(b)
        details[f"{scope}_{kind}_{slot:05}_{i:05}"] = b
    save(q / "opportunities.tsv", buckets)
    save(q / "by-gate.tsv", details)
    for label in ("write_local", "selectors_local", "write_publisher", "selectors_publisher"):
        print(label, dict(buckets[label]))
    return pubs


def source_samples(capture):
    exe = capture / "image/use/gsim-compile/emu"
    totals, symbols, ips = read_capture(capture, exe, all_compute=True)
    where = locations(exe, ips)
    sites = defaultdict(Counter)
    seen = set()
    for (address, _), counts in ips.items():
        if address in seen:
            raise ValueError(address)
        seen.add(address)
        sites[where[address]].update(counts)
    return totals, sites


def context(lines, final, pubs, hits):
    shared = defaultdict(list)
    for slot, g, row, pending, again in final.values():
        if g >= 0:
            shared[g].append(slot)
    classifications = {}
    for g, slots in shared.items():
        classifications[g] = ["publisher" if all(s in pubs[scope] for s in slots)
                              else "mixed" if any(s in pubs[scope] for s in slots)
                              else "rest" for scope in SCOPES]
    for name, source in lines:
        byte = slot = group = None
        batch = False
        for i, line in enumerate(source, 1):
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
            if "if ((pendingByte &" in line and (m := SINGLE.search(line)):
                slot = slot_number(byte, int(m[1]))
                continue
            if (name, i) not in hits:
                continue
            if group is not None:
                yield (name, i), classifications[group]
            elif slot is not None and any(slot in p for p in pubs.values()):
                yield (name, i), ["publisher" if slot in pubs[s] else "rest" for s in SCOPES]


class Impact:
    """Sample weight by the actual share of each assignment that was hidden."""
    def __init__(self, q, final, groups, skipped):
        self.names = names(q / "aliases/graph.txt.locals", final)
        self.skipped = skipped
        self.lut = {}
        self.one_pure = set()
        self.total = defaultdict(Counter)
        for i, r in enumerate(groups):
            if r["kind"] != "local":
                continue
            ops = numbers(r["ops"])
            if not int(r["reads"]) and len(numbers(r["guards"])) == 1:
                self.one_pure.add(i)
            size = sum(k not in (35, 43, 46, 47) for k in ops)
            for v, k in zip(numbers(r["values"]), ops, strict=True):
                key = r["scope"], v
                if key in self.lut:
                    raise ValueError(key)
                self.lut[key] = i, k, size

    def add(self, r, scope, m, group, hits, samples):
        base, index = int(r["base"]), int(m[2])
        if m[1] == "grh_l_":
            values = [(0, index)]
        else:
            values = [(row, local.get(index)) for row, (_, local) in self.names[group].items()]
        found = [((base + row, g), k, size) for row, v in values if (scope, v) in self.lut
                 for g, k, size in [self.lut[scope, v]]]
        off = sum(self.skipped[key] for key, _, _ in found)
        if len(found) != int(r[scope]) or off > hits:
            raise ValueError((r, group, hits, found))
        role = {"read" if k in (43, 46, 47) else "move" if k == 35 else "logic" for _, k, _ in found}
        label = role.pop() if len(role) == 1 else "varied"
        frac = off / hits if hits else 0
        tier = "none" if not off else "le10" if frac <= .1 else "le50" if frac <= .5 else "gt50"
        labels = ["all", label, tier]
        if off:
            labels.append("some")
        if len(found) != int(r["eligible"]):
            labels.append("partial")
        for threshold in SIZES:
            if all(size >= threshold for key, k, size in found):
                labels.append("ge" + str(threshold))
            subset = [key for key, k, size in found if size >= threshold and key[1] in self.one_pure]
            if subset:
                saved = sum(self.skipped[key] for key in subset)
                b = self.total[scope + "_one_pure_ge" + str(threshold)]
                b.update(samples)
                b.update(lines=1, executions=hits, skip=saved,
                         scaled_cycles=samples.get("cycles", 0) * saved / hits if hits else 0)
        for key in labels:
            b = self.total[scope + "_" + key]
            b.update(samples)
            b.update(lines=1, executions=hits, skip=off, scaled_cycles=frac * samples.get("cycles", 0))


def source(q, model, d25, capture, writes, blocks, final, pubs, impact, measured, groups):
    totals, hits = source_samples(capture)
    buckets = defaultdict(Counter)
    regions = defaultdict(dict)
    for r in table(q / "locals.tsv"):
        regions[r["file"]][int(r["line"])] = r

    def scan():
        for path, counts, branches, entries in units(d25 / "counts.lcov.gz", model):
            name = path.name
            lines = path.read_text().splitlines()
            selects = writes.pop(name, {})
            locals_ = regions.pop(name, {})
            for i, pair in selects.items():
                if pair != edges(branches, i) or sum(pair) != counts[i - 1]:
                    raise ValueError((name, i, pair, edges(branches, i)))
            for i, r in locals_.items():
                a, n = int(r["base"]), int(r["rows"])
                if sum(blocks[a:a + n]) != counts[i]:
                    raise ValueError((name, i, a, n, sum(blocks[a:a + n]), counts[i]))
            group = None
            for i, line in enumerate(lines, 1):
                if not line.startswith(" ") and "::Impl::" in line:
                    helper = HELPER.search(line)
                    group = int(helper[2]) if helper else None
                if i in selects:
                    cls = "select"
                elif i + 1 in selects:
                    cls = "data"
                elif ASSIGN.match(line):
                    cls = "assignment"
                else:
                    continue
                for scope in SCOPES:
                    label = cls
                    if i in locals_ and int(locals_[i][scope]):
                        label = "private" if locals_[i][scope] == locals_[i]["eligible"] else "mixed"
                        impact.add(locals_[i], scope, ASSIGN.match(line), group, counts[i], hits.get((name, i), {}))
                    b = buckets[scope + "_" + label]
                    b.update(hits.get((name, i), {}))
                    b.update(lines=1, executions=counts.get(i, 0))
            yield name, lines

    for site, classes in context(scan(), final, pubs, hits):
        for scope, cls in zip(SCOPES, classes, strict=True):
            if cls != "rest":
                buckets[scope + "_context_" + cls].update(hits[site])
    if writes or regions or totals["cycles"] != 202782:
        raise ValueError("incomplete source join")
    for scope in SCOPES:
        row = impact.total[scope + "_all"]
        if row["skip"] != sum(m["skip_assign"] for i, m in measured.items() if groups[i]["scope"] == scope):
            raise ValueError((scope, row))
        for threshold in SIZES:
            expected = sum(measured[i]["skip_assign"] for i in impact.one_pure
                           if groups[i]["scope"] == scope and sum(k not in (35, 43, 46, 47)
                               for k in numbers(groups[i]["ops"])) >= threshold)
            if expected != impact.total[scope + "_one_pure_ge" + str(threshold)]["skip"]:
                raise ValueError((scope, threshold))
        b = buckets[scope + "_other"]
        b.update(totals)
        for key in ("select", "data", "assignment", "private", "mixed"):
            for event in totals:
                b[event] -= buckets[scope + "_" + key][event]
        if min(b.values()) < 0:
            raise ValueError(b)
    save(q / "source.tsv", buckets)
    save(q / "impact.tsv", impact.total)


def main(q, z, model, d25, capture):
    root, slots, edge_count = workers(q, z)
    final = calls(z / "graph.txt.calls")
    groups = list(table(q / "groups.tsv"))
    writes = selections(q, root, slots)
    measured, blocks, skipped = actual(q, root, slots, groups)
    pubs = report_groups(q, root, edge_count, slots, groups, measured, final)
    impact = Impact(q, final, groups, skipped)
    source(q, model, d25, capture, writes, blocks, final, pubs, impact, measured, groups)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
