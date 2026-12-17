"""Instrument the frozen dispatch points and the private cross-node reads."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import shutil
import sys

from flow import calls


ACTIVE = re.compile(r"const auto activeByte = active_\[(\d+)\];")
SINGLE = re.compile(r"if \(\(pendingByte & (\d+)U\) != 0\) \{")
HELPER = re.compile(r"::compute_shared_(?:(mask|sparse)_)?(\d+)\(")
CELL = re.compile(r"grh_storage_0\[([^\]]+)\]")
DECL = """
void d26Eval();
void d26Begin(unsigned, bool, const std::uint8_t*, const std::uint8_t*);
void d26Byte(unsigned, unsigned);
void d26Visit(unsigned, unsigned);
std::uint8_t& d26Read(std::uint8_t&);
void d26End();
"""


def plan(folder):
    with (folder / "values.tsv").open() as stream:
        links = sorted((int(r["producer"]), int(r["reader"]), int(r["cell"]))
                       for r in csv.DictReader(stream, delimiter="\t")
                       if int(r["direct"]) and int(r["reader"]) > int(r["producer"]))
    groups = json.loads((folder / "layout.json").read_text())
    levels = [level for g in groups for level in g["levels"]]
    slots = sorted({s for level in levels for s in level["producer"] + level["reader"]})
    cells = sorted({c for level in levels for c in level["cells"]})
    slot_cols = {s: 3 + 3 * i for i, s in enumerate(slots)}
    base = 3 + 3 * len(slots)
    cell_cols = {c: base + 2 * i for i, c in enumerate(cells)}
    if not links or any(p < 0 or p >= r for p, r, c in links) or not set(cells) <= {c for p, r, c in links}:
        raise ValueError("invalid private link")
    columns = base + 2 * len(cells)
    (folder / "columns.json").write_text(json.dumps(dict(columns=columns, slots=slot_cols, cells=cell_cols)))
    body = Path(__file__).with_name("observer.inc").read_text()
    body = body.replace("/* D26_COLUMNS */", str(columns))
    body = body.replace("/* D26_LINKS */", "\n".join(
        f"    {{{c}, {p}, {r}, {cell_cols.get(c, 0)}}}," for p, r, c in links))
    body = body.replace("/* D26_SLOTS */", "\n".join(
        f"    bitColumn[{s}] = {col};" for s, col in slot_cols.items()))
    print("single-reader links", len(links), "bitmap columns", columns)
    return body, {c for p, r, c in links}, {r for p, r, c in links}


def slot_number(byte, mask):
    if byte is None or not 0 < mask <= 128 or mask.bit_count() != 1:
        raise ValueError((byte, mask))
    return 8 * byte + mask.bit_length() - 1


def observe(line, cells, shared):
    def wrap(match):
        index = match[1]
        # Computed row offsets in this model are stores only. Do not
        # instrument an assignment target as a read.
        if re.match(r"\s*=(?!=)", line[match.end():]):
            return match[0]
        if index.isdecimal():
            if int(index) not in cells:
                return match[0]
        elif not shared or "p.f" not in index:
            raise ValueError(line)
        return "d26Read(" + match[0] + ")"
    return CELL.sub(wrap, line)


def instrument(folder, model):
    out = folder / "instrumented/model"
    out.mkdir(parents=True, exist_ok=True)
    body, cells, readers = plan(folder)
    groups = defaultdict(dict)
    for slot, g, row, _, _ in calls(folder / "graph.txt.calls").values():
        if g >= 0:
            if row in groups[g]:
                raise ValueError((g, row))
            groups[g][row] = slot
    shared_readers = {g for g, rows in groups.items() if readers.intersection(rows.values())}
    single = set()
    counts = Counter()
    for src in sorted(model.iterdir()):
        dest = out / src.name
        if not src.name.startswith("grhsim_SimTop_tu"):
            if src.name == "grhsim_SimTop_internal.hpp":
                dest.write_text(src.read_text() + DECL)
            elif src.suffix in (".hpp", ".cpp") or src.name == "Makefile":
                shutil.copyfile(src, dest)
            continue
        lines = []
        byte = group = None
        compute = False
        for line in src.read_text().splitlines():
            if not line.startswith(" ") and "::Impl::" in line:
                byte = group = None
                compute = "::p_compute_batch_" in line or "::compute_node_" in line
                if m := HELPER.search(line):
                    group = int(m[2])
                    mode = m[1]
                    compute = group in shared_readers
            extra = ""
            if "runtime_.beginEval();" in line:
                extra = "    d26Eval();"
                counts["eval"] += 1
            elif "again = p_compute(has_event);" in line:
                lines.append("            d26Begin(round, has_event, active_.data(), grh_storage_0.data());")
                extra = "            d26End();"
                counts["compute"] += 1
            elif "const auto activeByte =" in line:
                byte = int(ACTIVE.search(line)[1])
                extra = f"        d26Byte({byte}, activeByte);"
                counts["byte"] += 1
            elif "if ((pendingByte &" in line and (m := SINGLE.search(line)):
                slot = slot_number(byte, int(m[1]))
                extra = f"                d26Visit({slot}, 0);"
                single.add(slot)
                counts["single"] += 1
            elif "const auto& p = grh_rows[" in line:
                # Row indices may have holes after small helpers are inlined.
                rows = groups[group]
                indices = ",".join(str(rows.get(i, 98799)) for i in range(max(rows) + 1))
                extra = ("        static constexpr unsigned d26Slots[] = {" + indices + "};\n"
                         f"        d26Visit(d26Slots[&p - kSharedParams_{group}], {1 if mode == 'mask' else 2});")
                counts[mode] += 1
            if compute and "grh_storage_0[" in line:
                line = observe(line, cells, group is not None)
                counts["read_sites"] += line.count("d26Read(")
            lines.append(line)
            if extra:
                lines.append(extra)
        if src.name == "grhsim_SimTop_tu0.cpp":
            lines.append(body)
        dest.write_text("\n".join(lines) + "\n")
    covered = single.union(*(rows.values() for rows in groups.values()))
    print("observation sites", counts, "slots", len(covered))
    if (len(covered), counts["eval"], counts["compute"], counts["single"], counts["mask"],
            counts["sparse"]) != (98799, 1, 1, 44070, 1711, 237):
        raise ValueError("unexpected model dispatch")


if __name__ == "__main__":
    instrument(*map(Path, sys.argv[1:]))
