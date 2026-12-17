"""Exclusive IP attribution for F63. Consume only the sampled simulator PID."""

from collections import Counter, defaultdict
import csv
import gzip
import json
from pathlib import Path
import re
import subprocess
import sys


PERIOD = {"cycles": 1_000_003, "instructions": 1_000_003, "branch-misses": 20_011}
PREFIX = "GrhSIM_SimTop::Impl::"


def family(sym):
    if sym.startswith("SSimTop::subStep"):
        return "subStep"
    if not sym.startswith(PREFIX):
        return "other"
    name = sym.removeprefix(PREFIX).split("(")[0]
    if name.startswith("compute_node_"):
        return "segment" if "_segment_" in name else "node"
    if name.startswith("compute_shared_mask_"):
        return "mask64" if "(unsigned long," in sym else "mask32"
    for start, group in (("p_compute_batch_", "batch"), ("compute_shared_", "other_shared"),
                         ("p_event", "event"), ("p_compute", "dispatch"), ("activate", "activation")):
        if name.startswith(start):
            return group
    return "other"


def read_capture(folder, exe, *, all_compute=False):
    meta = json.loads((folder / "capture.json").read_text())
    report = (folder / "report.txt").read_text()
    maps = (folder / "mappings.txt").read_text().splitlines()
    if re.findall(r"Total Lost Samples:\s*(\d+)", report) != ["0"] or len(maps) != 1:
        raise ValueError("lost samples or ambiguous mappings")
    start, size, offset = [int(v, 16) for v in re.search(r"\[(0x\w+)\((0x\w+)\) @ (0x\w+)", maps[0]).groups()]
    if (not maps[0].endswith(f"r-xp {exe}") or hex(start - offset) != meta["placement"]["base"]
            or f"{start:x}-{start+size:x}" != meta["placement"]["code"]):
        raise ValueError("perf and placement disagree")
    totals = Counter()
    symbols = defaultdict(Counter)
    ips = defaultdict(Counter)
    with gzip.open(folder / "samples.gz", "rt") as stream:
        for row in stream:
            pid, period, event, ip, tail = row.split(None, 4)
            kind = event.split("/")[0]
            if int(pid) != meta["pid"] or int(period) != PERIOD[kind] or not event.endswith("/u:"):
                raise ValueError(row)
            sym, dso = tail.rstrip().rsplit(" (", 1)
            group = family(sym)
            totals[kind] += 1
            symbols[sym][kind] += 1
            if group in ("batch", "mask32", "mask64") or (
                    all_compute and group in ("node", "segment", "other_shared")):
                address = int(ip, 16)
                if dso != str(exe) + ")" or not start <= address < start + size:
                    raise ValueError("unexpected model address")
                ips[address - start + offset, group][kind] += 1
    if totals.keys() != PERIOD.keys():
        raise ValueError("incomplete perf capture")
    for event in ("cycles", "instructions"):
        count = meta["cpu2"][event + ":u"]
        if abs(totals[event] * PERIOD[event] / count - 1) > 0.01:
            raise ValueError(f"sample weight differs from perf stat for {event}")
    return totals, symbols, ips


def table(path, groups, totals, *, show=False):
    with path.open("w") as f:
        writer = csv.writer(f, delimiter="\t", lineterminator="\n")
        writer.writerow(["group", *PERIOD, *(k + "_pct" for k in PERIOD)])
        for key in sorted(groups, key=lambda k: (-groups[k]["cycles"], k)):
            row = groups[key]
            pct = [f"{100 * row[k] / totals[k]:.4f}" for k in PERIOD]
            writer.writerow([key, *(row[k] for k in PERIOD), *pct])
            if show:
                print(f"{key:34}", *pct)


def category(text, group):
    """Classify the first generated source line. This is not an instruction decoder."""
    if not text:
        return "unmapped"
    if group == "batch":
        if "compute_shared_" in text or "compute_node_" in text:
            return "call"
        if re.search(r"\b(activeByte|eligibleByte|pendingByte|takeByteActivity)\b", text):
            return "byte_test"
    elif re.search(r"\bgrh_m\b|grh_rows\[", text):
        return "mask_loop"
    if "active_[" in text or re.search(r"\bactivate\w*\(", text):
        return "activity"
    if "change_bit" in text:
        return "change_bit"
    if "grh_state_" in text:
        return "state"
    if "grh_storage_" in text:
        return "value"
    return "other_source"


def locations(exe, keys):
    ids = sorted(set(addr for addr, _ in keys))
    output = subprocess.check_output(["llvm-addr2line", "-a", "-i", "-e", exe],
                                     input="".join(f"{x:#x}\n" for x in ids), text=True)
    result = {}
    for line in output.splitlines():
        if line.startswith("0x"):
            addr = int(line, 16)
            result[addr] = ("-", 0)
        elif "/use/model/grhsim_SimTop" in line:
            file, number = line.rsplit(":", 1)
            # Prefer the innermost generated .cpp, falling back to a header.
            prev = result[addr][0]
            if int(number) > 0 and (prev == "-" or (prev.endswith(".hpp") and file.endswith(".cpp"))):
                result[addr] = (Path(file).name, int(number))
    if sorted(result) != ids:
        raise ValueError("missing DWARF address")
    return result


def attribute(folder, model, exe, totals, ips):
    locations_by_ip = locations(exe, ips)
    by_file = defaultdict(lambda: defaultdict(Counter))
    for (addr, group), counts in ips.items():
        name, line = locations_by_ip[addr]
        by_file[name][line, group].update(counts)
    cats, values = defaultdict(Counter), defaultdict(Counter)
    with (folder / "sites.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["file", "line", "family", "category", *PERIOD])
        for name, sites in sorted(by_file.items()):
            lines = (model / name).read_text().splitlines() if name != "-" else []
            for (number, group), counts in sorted(sites.items()):
                text = lines[number - 1] if number else ""
                cat = category(text, group)
                cats[cat].update(counts)
                if cat == "value":
                    pools = set(re.findall(r"grh_storage_(\d+)\[", text))
                    key = "byte" if pools == {"0"} else "mixed" if "0" in pools else "other"
                    values[group + "_" + key].update(counts)
                writer.writerow([name, number, group, cat, *(counts[k] for k in PERIOD)])
    if sum(cats.values(), Counter()) != sum(ips.values(), Counter()) or not cats["value"]["cycles"]:
        raise ValueError("invalid sampled-IP attribution")
    table(folder / "categories.tsv", cats, totals, show=True)
    table(folder / "value-pools.tsv", values, totals, show=True)


def main(folder, model=None):
    exe = folder / "image/use/gsim-compile/emu"
    totals, symbols, ips = read_capture(folder, exe)
    groups = defaultdict(Counter)
    for sym, counts in symbols.items():
        groups[family(sym)].update(counts)
    print(folder.name, dict(totals))
    table(folder / "groups.tsv", groups, totals, show=True)
    table(folder / "symbols.tsv", symbols, totals)
    if model:
        attribute(folder, model, exe, totals, ips)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
