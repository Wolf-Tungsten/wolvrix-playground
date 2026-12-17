"""Replay all D26 bit planes and join with D25 counts and D24 source sites."""
from collections import Counter, defaultdict
import csv
from functools import reduce
import hashlib
import json
import mmap
from operator import or_
from pathlib import Path
import sys

from flow import calls


def table(path):
    with path.open() as f:
        yield from csv.DictReader(f, delimiter="\t")


def save(path, buckets):
    fields = sorted({name for row in buckets.values() for name in row})
    with path.open("w") as f:
        print("class", *fields, sep="\t", file=f)
        for key, row in sorted(buckets.items()):
            print(key, *(row[k] for k in fields), sep="\t", file=f)


def numeric(row):
    return Counter({k: int(v) for k, v in row.items()})


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_workers(folder, d25):
    full = folder / "full"
    hashes = json.loads((full / "coverage.json").read_text())["profiles"]
    workers = [full / f"cpu{cpu}/measure/full-grhsim" for cpu in range(8)]
    path = workers[2]
    for cpu, worker in enumerate([*workers, full / "trace"]):
        if cpu < 8 and digest(worker / "coverage.profraw") != hashes[cpu]:
            raise ValueError(f"changed worker profile {cpu}")
        for name in ("rounds", "slots", "cells"):
            file = f"d26-{name}.tsv"
            if cpu == 8 and name == "slots":
                # Trace uses a different logCtrl.end. Only its log-control
                # slot can change origin, never its count or the reader data.
                for a, b in zip(table(path / file), table(worker / file), strict=True):
                    if a["slot"] == "4097":
                        print("logCtrl forwarded full/trace", a.pop("forwarded"), b.pop("forwarded"))
                    if a != b:
                        raise ValueError((a, b))
                continue
            if (worker / file).read_bytes() != (path / file).read_bytes():
                raise ValueError((cpu, file))
    rounds, = map(numeric, table(path / "d26-rounds.tsv"))
    slots = list(map(numeric, table(path / "d26-slots.tsv")))
    cells = {row["cell"]: row for row in map(numeric, table(path / "d26-cells.tsv"))}
    if len(slots) != 98799 or len(cells) != 9298 or rounds["steps"] != rounds["evals"] + rounds["reentry"]:
        raise ValueError(rounds)
    masks, totals = Counter(), Counter()
    for slot, g, row, pending, again in calls(folder / "graph.txt.calls").values():
        data = slots[slot]
        visits = data["single"] + data["mask"] + data["sparse"]
        if data.pop("slot") != slot or visits > rounds["steps"] or data["appended"] + data["forwarded"] > visits:
            raise ValueError(slot)
        data["visits"] = visits
        totals.update(data)
        masks[g] += data["mask"]
    reference = {int(row["mask"]): int(row["rows"]) for row in table(d25 / "masks.tsv")}
    single, = (int(row["yes"]) for row in table(d25 / "guards.tsv") if row["group"] == "slot")
    if (len(reference) != 1711 or masks != Counter(reference) or totals["single"] != single
            or totals["mask"] != 1323455786 or single != 1175133634):
        raise ValueError("D25 dispatch mismatch")
    print("rounds", dict(rounds), "dispatch", dict(totals))
    return path, rounds, slots, cells


def planes(path, steps, columns):
    stride = 512 * columns
    chunks = (steps + 4095) // 4096
    if path.stat().st_size != chunks * stride:
        raise ValueError("truncated bit stream")
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for col in range(columns):
            words = (data[i:i+512] for i in range(col * 512, len(data), stride))
            value = int.from_bytes(b"".join(words), "little")
            if value.bit_length() > steps:
                raise ValueError(f"nonzero padding in column {col}")
            yield value


def read_masks(folder, path, rounds, slots, cells):
    config = json.loads((folder / "columns.json").read_text())
    if config["columns"] != rounds["columns"]:
        raise ValueError("column count")
    data = list(planes(path / "d26-bits.bin", rounds["steps"], config["columns"]))
    initial, repeat, event = data[:3]
    if repeat.bit_count() != rounds["reentry"] or event.bit_count() != rounds["events"]:
        raise ValueError("round masks")
    active, change, read = {}, {}, {}
    origin = defaultdict(Counter)
    for key, col in config["slots"].items():
        slot = int(key)
        visit, forward, append = data[col:col+3]
        count = slots[slot]
        if (forward & append or (forward | append) & ~visit
                or any(count[k] != v.bit_count() for k, v in (("visits", visit), ("appended", append),
                       ("forwarded", forward), ("initial", initial & visit), ("reentry", repeat & visit)))):
            raise ValueError(f"bad slot mask {slot}")
        active[slot] = visit
        # Initialization and subsequent eval re-entry take precedence over
        # a new wake, so these five columns are mutually exclusive.
        normal = visit & ~(initial | repeat)
        origin[slot].update(init=(visit & initial).bit_count(), later=(visit & repeat & ~initial).bit_count(),
                            at_entry=(normal & ~(forward | append)).bit_count(),
                            before_byte=(normal & forward).bit_count(), same_byte=(normal & append).bit_count())
        if sum(origin[slot].values()) != visit.bit_count():
            raise ValueError("activity split")
    for key, col in config["cells"].items():
        cell = int(key)
        change[cell], read[cell] = data[col:col+2]
        if (change[cell].bit_count() != cells[cell]["changed"]
                or read[cell].bit_count() != cells[cell]["read_rounds"]):
            raise ValueError(f"bad cell mask {cell}")
    print("bit planes", len(active), "slots", len(change), "cells", initial.bit_count(), "initial steps")
    return active, change, read, origin


def histogram(masks, full):
    """Bit-sliced count across lanes, including jointly idle rounds."""
    parts = [full]
    for mask in masks:
        parts.append(0)
        for i in range(len(parts) - 1, 0, -1):
            parts[i] = (parts[i] & ~mask) | (parts[i - 1] & mask)
        parts[0] &= ~mask
    return Counter({f"n{i:02}": bits.bit_count() for i, bits in enumerate(parts)})


def bucket(group):
    return f'{group["layout"]}-{group["depth"]}x{group["width"]:02d}'


def terminal_order(folder, groups):
    # Consumer's original operation order is one possible scalar layout.
    wanted = {v for g in groups for level in g["levels"] for v in level["terminal"]}
    result = {}
    with (folder / "graph.txt").open() as f:
        for lineno, line in enumerate(f):
            if line.startswith("O "):
                op = line.split(None, 7)
                if op[5] == "1" and int(op[6]) in wanted:
                    result[int(op[6])] = lineno
    if wanted != result.keys():
        raise ValueError("missing terminal")
    return result


def analyze_groups(folder, groups, steps, slots, cells, masks):
    active, change, read, origin = masks
    full = (1 << steps) - 1
    order = terminal_order(folder, groups)
    rows, hist = defaultdict(Counter), defaultdict(Counter)
    owners = defaultdict(dict)
    for g in groups:
        k = bucket(g)
        row = rows[k]
        row["groups"] += 1
        width = g["width"]
        for i, level in enumerate(g["levels"]):
            p, r, ids = level["producer"], level["reader"], level["cells"]
            if len(set(ids)) != width or any(c in owners[g["layout"]] for c in ids):
                raise ValueError("duplicate lane")
            owners[g["layout"]].update(dict.fromkeys(ids, k))
            pm = [active[s] for s in p]
            rm = [active[s] for s in r]
            dm = [change[c] for c in ids]
            qm = [read[c] for c in ids]
            for label, lane in (("producer", pm), ("reader", rm), ("change", dm), ("read", qm)):
                hist[f"{k}/{i+1}/{label}"].update(histogram(lane, full))
            any_p, any_r, any_d = (reduce(or_, lane) for lane in (pm, rm, dm))
            row.update(lanes=width, producer_rounds=any_p.bit_count(), reader_rounds=any_r.bit_count(),
                       both_rounds=(any_p & any_r).bit_count(), changed_rounds=any_d.bit_count())
            row["extra_wakes"] += sum((any_d & ~active[s]).bit_count() for s in set(r))
            row["extra_eval"] += width * any_p.bit_count() - sum(m.bit_count() for m in pm)
            split = (3 if level["kinds"][0] == "mux" else 2) if i == 0 else 0
            row["gather_producer"] += sum(level["gathers"][:split]) * any_p.bit_count()
            row["gather_reader"] += sum(level["gathers"][split:]) * any_r.bit_count()
            target = [order[v] for v in level["terminal"]]
            original_order = sorted(target)
            if target != original_order:
                row["permute_groups"] += 1
                row["permute_rounds"] += any_r.bit_count()
            for j, c in enumerate(ids):
                if dm[j] & ~pm[j] or qm[j] & ~rm[j]:
                    raise ValueError(f"observation without execution {c}")
                a, b = slots[p[j]], slots[r[j]]
                row.update(produced=a["visits"], consumed=b["visits"], reads=cells[c]["reads"],
                           changes=dm[j].bit_count(), observed=qm[j].bit_count(),
                           joint=(pm[j] & rm[j]).bit_count(), seen_same=(pm[j] & qm[j]).bit_count(),
                           seen_change=(dm[j] & qm[j]).bit_count(), missed=(dm[j] & ~rm[j]).bit_count(),
                           split_local=a["visits"] if level["local"][j] else 0,
                           split_extra=b["visits"] if level["extra"][j] else 0,
                           split_end=b["visits"] if i == g["depth"] - 1 else 0,
                           extra_uses=level["extra"][j], local_uses=level["local"][j])
                if target[j] != original_order[j]:
                    row["permute_observed"] += qm[j].bit_count()
                for prefix, s in (("p_", p[j]), ("r_", r[j])):
                    row.update({prefix + key: count for key, count in origin[s].items()})
    for k, counts in hist.items():
        if sum(counts.values()) != steps * rows[k.split("/")[0]]["groups"]:
            raise ValueError(k)
    save(folder / "joint.tsv", hist)
    return rows, owners


def report(folder, d25):
    path, rounds, slots, cells = check_workers(folder, d25)
    masks = read_masks(folder, path, rounds, slots, cells)
    groups = json.loads((folder / "layout.json").read_text())
    rows, owners = analyze_groups(folder, groups, rounds["steps"], slots, cells, masks)
    reasons, visits = defaultdict(Counter), defaultdict(set)
    selected, producers = set(), {}
    for data in table(folder / "values.tsv"):
        k = data["reason"]
        c, p, r = (int(data[x]) for x in ("cell", "producer", "reader"))
        if k == "packed":
            selected.add(c)
        if p < 0 or not int(data["width1"]):
            continue
        producers[c] = p
        row = reasons[k]
        visits[k].add(p)
        row.update(values=1, produced=slots[p]["visits"])
        if int(data["direct"]):
            row.update(direct=1, direct_visits=slots[p]["visits"])
        if c in cells:
            obs = cells[c]
            if not int(data["direct"]) or obs["changed"] > slots[p]["visits"] or (
                    obs["read_rounds"] > slots[r]["visits"] or obs["reads"] < obs["read_rounds"]):
                raise ValueError(c)
            row.update(tracked=1, changes=obs["changed"], consumed=slots[r]["visits"],
                       observed=obs["read_rounds"], reads=obs["reads"],
                       single_use=int(data["local"] == "0" and data["remote"] == "1"))
    if selected != set(owners["slot"]) or sum(r["tracked"] for r in reasons.values()) != len(cells):
        raise ValueError("incomplete ownership")
    chain = defaultdict(Counter)
    for data in table(folder / "chains.tsv"):
        p = producers[int(data["cell"])]
        key = f'{data["scope"]}-{int(data["depth"]):02d}'
        chain[key].update(values=1, produced=slots[p]["visits"])
    save(folder / "chain-visits.tsv", chain)
    for k, slot_ids in visits.items():
        reasons[k].update(slots=len(slot_ids), slot_visits=sum(slots[s]["visits"] for s in slot_ids))
    for data in table(folder / "samples.tsv"):
        if data["class"] in reasons:
            reasons[data["class"]].update({k: int(data[k]) for k in ("sites", "ips", "cycles")})
    save(folder / "reasons.tsv", reasons)
    summary = defaultdict(Counter)
    for key, row in rows.items():
        summary[key.split("-")[0]].update(row)
    for line in table(folder / "sites.tsv"):
        ids = list(map(int, line["cells"].split(",")))
        ips, cycles = int(line["ips"]), int(line["cycles"])
        for mode, owner in owners.items():
            labels = {owner.get(i) for i in ids}
            if labels == {None}:
                continue
            s = summary[mode]
            if None in labels:
                s.update(mixed_sites=1, mixed_ips=ips, mixed_cycles=cycles)
            else:
                s.update(sites=1, ips=ips, cycles=cycles)
                if len(labels) == 1:
                    rows[labels.pop()].update(sites=1, ips=ips, cycles=cycles)
                else:
                    s.update(cross_bucket_sites=1, cross_bucket_cycles=cycles)
    for name in ("cycles", "sites", "ips", "produced", "changes", "reads", "observed"):
        if summary["slot"][name] != reasons["packed"][name]:
            raise ValueError(f"slot accounting failed for {name}")
    save(folder / "width.tsv", rows)
    save(folder / "layouts.tsv", summary)
    for k, row in summary.items():
        print(k, dict(row))


if __name__ == "__main__":
    report(*map(Path, sys.argv[1:]))
