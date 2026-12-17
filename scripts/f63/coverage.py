"""Read the frozen V146src Clang coverage export and join it with D24 symbols."""

from collections import Counter, defaultdict
import csv
import gzip
from pathlib import Path
import re
import sys

from samples import family, PREFIX


MASK = re.compile(r"Impl::compute_shared_mask_(\d+)\(")
ENTRY = re.compile(r"_ZN\d+GrhSIM_SimTop\d+Impl\d+compute_shared_mask_(\d+)E")
PENDING = re.compile(r"if \(\(pendingByte & (\d+)U\) != 0\)")


def units(export, model):
    """Read only the generated translation units, one at a time."""
    remaining = {p.name for p in model.glob("grhsim_SimTop_tu*.cpp")}
    path = None
    with gzip.open(export, "rt") as lines:
        for line in lines:
            if line.startswith("SF:"):
                path = Path(line[3:].strip())
                if not re.fullmatch(r"grhsim_SimTop_tu\d+\.cpp", path.name):
                    path = None
                    continue
                remaining.remove(path.name)
                hits, branches, entries = {}, defaultdict(list), {}
            elif path is None:
                continue
            elif line.startswith("DA:"):
                number, count = line[3:].split(",")[:2]
                hits[int(number)] = int(count)
            elif line.startswith("BRDA:"):
                number, _, edge, count = line[5:].strip().split(",")
                branches[int(number)].append((int(edge), 0 if count == "-" else int(count)))
            elif line.startswith("FNDA:"):
                count, symbol = line[5:].split(",", 1)
                match = ENTRY.match(symbol)
                if match:
                    entries[int(match[1])] = int(count)
            elif line.strip() == "end_of_record":
                yield model / path.name, hits, branches, entries
                path = None
    if path or remaining:
        raise ValueError(f"incomplete coverage export: {path}, {len(remaining)} missing files")


def guard(text, following):
    if text == "if (__builtin_expect(activeByte != 0, 0)) {":
        return "byte"
    if text.startswith("if (const auto grh_bits = takeByteActivity<"):
        return "multi_byte"
    if text.startswith("if (const unsigned grh_m = (pendingByte >> ") and text.count("&") == 1:
        return "submask"
    if text.startswith("if (const unsigned grh_m = pendingByte & "):
        return "pending_run"
    if text.startswith("if ((pendingByte & "):
        match = PENDING.match(text)
        if match and int(match[1]).bit_count() == 1:
            return "slot"
    if "__builtin_unpredictable(grh_en) ? grh_val :" in text and text.count("?") == 1:
        return "write_select"
    if text == "if (change_bit) {":
        if following.startswith("grh_storage_"):
            return "value_change"
        if following.startswith("grh_state_"):
            return "state_change"
        raise ValueError(following)
    if text.startswith("if (next != grh_storage_"):
        return "value_next"
    if text.startswith("if (next != grh_state_"):
        return "state_next"
    if text == "if (next != cell) {":
        return "cell_next"


def edges(branches, number):
    pair = branches.get(number, [])
    if [index for index, _ in pair] == [0, 1]:
        return tuple(count for _, count in pair)


def density(calls, rows):
    if not calls:
        return "unused"
    for end in (2, 4, 8, 16):
        if rows < calls * end:
            return f"[{end // 2},{end})"
    return "[16,64]"


def frequency(yes, no):
    n = yes + no
    if 10 * yes <= n:
        return "low"
    if 10 * yes >= 9 * n:
        return "high"
    return "middle"


def scan(path, hits, branches, entries, masks, checks, writes):
    source = [""] + path.read_text().splitlines() + [""]
    function = None
    for line, raw in enumerate(source):
        if raw == "}":
            function = None
        if "GrhSIM_SimTop::Impl::" in raw and not raw.startswith(" "):
            function = raw[raw.index(PREFIX):].split("(")[0]
        if "Impl::compute_shared_mask_" in raw:
            key = int(MASK.search(raw)[1])
            kind = "live" if "grh_bit0" in raw else "u64" if "uint64_t grh_m" in raw else "u32"
            end = source.index("}", line + 1)
            row, = [n for n in range(line, end) if "const auto& p = grh_rows[" in source[n]]
            test, = [n for n in range(line, end) if "while (grh_m);" in source[n]
                     or "while (const unsigned grh_m =" in source[n]]
            calls, rows = entries.pop(key), hits[row]
            # An ordinary nonempty do-loop exits once per call. A live mask
            # tests before the body and may wake further rows while running.
            taken = rows if kind == "live" else rows - calls
            width = {"live": 8, "u32": 32, "u64": 64}
            if (key in masks or calls != hits[line + 1] or rows > calls * width[kind]
                    or taken < 0 or edges(branches, test) != (taken, calls)):
                raise ValueError((path.name, line, key, kind, calls, hits[line + 1], rows, branches[test]))
            masks[key] = (kind, calls, rows)
            start_row, end_row = row, test if kind != "live" else end
        if "if (" not in raw and "grh_en) ?" not in raw:
            continue
        name = guard(raw.strip(), source[line + 1].strip())
        if not name:
            continue
        pair = edges(branches, line)
        if pair is None or sum(pair) != hits[line]:
            raise ValueError((path.name, line, raw, hits.get(line), branches.get(line)))
        yes, no = pair
        if name.endswith(("_change", "_next")) and hits[line + 1] != yes:
            raise ValueError((path.name, line, raw, hits[line + 1], yes))
        checks[name].update(sites=1, reached=int(yes + no > 0), yes=yes, no=no)
        checks[name][frequency(yes, no)] += yes + no
        if name == "write_select":
            if not function or ("compute_shared_mask_" in function and not start_row < line < end_row):
                raise ValueError(f"{path}:{line}: unscoped write select")
            writes[function].update(sites=1, yes=yes, no=no)
    if entries:
        raise ValueError(f"unmatched function counts in {path}")


def write_report(folder, masks, writes, symbols, total):
    groups = defaultdict(Counter)
    with (folder / "write-functions.tsv").open("w") as stream:
        print("function", "scope", "sites", "checks", "yes", "rows", "min_no_select", "cycle_samples",
              sep="\t", file=stream)
        for name, w in sorted(writes.items()):
            scope = family(name)
            minimum = rows = 0
            if name.startswith(PREFIX + "compute_shared_mask_"):
                kind, _, rows = masks[int(name.rsplit("_", 1)[1])]
                scope = kind
                # Even if every true select is in a different row, at least
                # this many visits had no true match among these expressions.
                minimum = max(0, rows - w["yes"])
            n = w["yes"] + w["no"]
            print(name, scope, w["sites"], n, w["yes"], rows, minimum, symbols[name], sep="\t", file=stream)
            for group in (scope, "all"):
                groups[group].update(functions=1, sites=w["sites"], checks=n, yes=w["yes"],
                                     rows=rows, minimum=minimum, cycles=symbols[name])
    with (folder / "writes.tsv").open("w") as stream:
        print("scope", "functions", "sites", "checks", "yes", "yes_pct", "rows", "min_no_select",
              "cycles_pct", sep="\t", file=stream)
        for name, g in sorted(groups.items()):
            print(name, g["functions"], g["sites"], g["checks"], g["yes"],
                  f'{100 * g["yes"] / g["checks"]:.4f}', g["rows"], g["minimum"],
                  f'{100 * g["cycles"] / total:.4f}', sep="\t", file=stream)


def summarize(folder, model, samples):
    masks, checks, writes = {}, defaultdict(Counter), defaultdict(Counter)
    for data in units(folder / "counts.lcov.gz", model):
        scan(*data, masks, checks, writes)
    weighted, symbols = Counter(), Counter()
    total = 0
    with (samples / "symbols.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            total += int(row["cycles"])
            symbols[row["group"].split("(")[0]] += int(row["cycles"])
            match = MASK.search(row["group"])
            if match:
                weighted[int(match[1])] += int(row["cycles"])
    if not weighted.keys() <= masks.keys() or not total or not sum(weighted.values()):
        raise ValueError("sampled functions do not match the coverage build")
    write_report(folder, masks, writes, symbols, total)
    groups = defaultdict(Counter)
    with (folder / "masks.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(["mask", "kind", "calls", "rows", "rows_per_call", "cycle_samples"])
        for key, (kind, calls, rows) in sorted(masks.items()):
            cycles = weighted[key]
            if cycles and not calls:
                raise ValueError(f"samples on inactive mask {key}")
            writer.writerow([key, kind, calls, rows, rows / calls if calls else "-", cycles])
            bucket = density(calls, rows)
            for group in ("all", kind, "all_" + bucket, kind + "_" + bucket):
                groups[group].update(sites=1, reached=int(calls > 0), calls=calls, rows=rows, cycles=cycles)
    with (folder / "density.tsv").open("w") as stream:
        print("group", "sites", "reached", "calls", "rows", "rows_per_call", "cycles_pct", sep="\t", file=stream)
        for name, g in sorted(groups.items()):
            avg = g["rows"] / g["calls"] if g["calls"] else 0
            print(name, g["sites"], g["reached"], g["calls"], g["rows"], f"{avg:.4f}",
                  f'{100 * g["cycles"] / total:.4f}', sep="\t", file=stream)
    with (folder / "guards.tsv").open("w") as stream:
        print("group", "sites", "reached", "checks", "yes", "no", "yes_pct", "checks_le10",
              "checks_mid", "checks_ge90", sep="\t", file=stream)
        for name, g in sorted(checks.items()):
            n = g["yes"] + g["no"]
            print(name, g["sites"], g["reached"], n, g["yes"], g["no"],
                  f'{100 * g["yes"] / n:.4f}' if n else "-", g["low"], g["middle"], g["high"],
                  sep="\t", file=stream)


if __name__ == "__main__":
    summarize(*map(Path, sys.argv[1:]))
