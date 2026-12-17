"""Observe dispatch and emitted comparisons, including compact and shared publications."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import shutil
import sys

from demand_instrument import NODE, csv
from flow import calls
from flow_sites import FIELD, parameters
from instrument import ACTIVE, HELPER, SINGLE, slot_number


DECL = """
void d28Eval();
void d28Begin(unsigned, bool, const std::uint8_t*, const std::uint8_t*);
void d28Byte(unsigned, unsigned);
void d28Visit(unsigned, unsigned);
void d28Check(unsigned, unsigned, bool);
void d28End();
"""
COMPARE = re.compile(r"(next (?:!=|\^) |std::memcmp\(&)(grh_storage_\d+)\[([^\]]+)\]")
BULK = re.compile(r"std::uint8_t grh_bulk_values\[(\d+)\];")


def cell_index(index, fields):
    if index.isdecimal():
        return int(index)
    if m := FIELD.fullmatch(index):
        return fields[int(m[1])] + int(m[2] or 0) + (-1 if m[3] == "-" else 1) * int(m[4] or 0)
    raise ValueError(index)


class Plan:
    def __init__(self, folder, model, out):
        final = calls(folder / "graph.txt.calls")
        self.params = parameters(model, final, by_row=True)
        self.shared = defaultdict(dict)
        for s, group, row, _, _ in final.values():
            if group >= 0:
                self.shared[group][row] = s
        self.watched = {int(i): n for i, n in json.loads((out / "regions.json").read_text())["nodes"].items()}
        self.cells = {i: {v["cell"]: v for v in n["outputs"]} for i, n in self.watched.items()}
        self.groups = {g for g, rows in self.shared.items() if self.watched.keys() & rows.values()}
        self.counts = Counter()
        self.sites = []
        self.refs = []
        self.columns = {i: 4 + 3 * j for j, i in enumerate(self.watched)}
        self.first = 4 + 3 * len(self.columns)
        self.changes = {}
        self.found = set()

    def check(self, file, line, match, slot, group, size):
        bulk = match[1].startswith("std")
        width = size if bulk else 1
        rows = self.shared[group] if group is not None else {0: slot}
        data = {}
        for r, s in rows.items():
            if s not in self.watched:
                continue
            index = cell_index(match[3], self.params[group][r] if group is not None else {})
            vs = [self.cells[s][f"{match[2]}[{j}]"] for j in range(index, index + width)]
            if len({tuple(v["dst"]) for v in vs}) != 1 or (bulk and not vs[0]["group"]):
                raise ValueError((file, line, s, vs))
            values = tuple(v["value"] for v in vs)
            self.found.update(values)
            col = self.changes.setdefault(values, self.first + len(self.changes)) if vs[0]["possible"] else 0
            data[r] = (s, values, col)
        base = len(self.refs)
        for r in range(max(rows) + 1):
            s, values, col = data.get(r, (rows.get(r, 98799), (), 0))
            self.refs.append((s, col))
            if s != 98799:
                self.sites.append((len(self.refs) - 1, file, line, s, col, csv(values)))
        row = f"&p - kSharedParams_{group}" if group is not None else "0"
        expr = (match[0] + ", grh_bulk_values, sizeof(grh_bulk_values)) != 0" if bulk
                else f"next != {match[2]}[{match[3]}]")
        return f"    d28Check({base}, {row}, {expr});"

    def unit(self, src, dest):
        byte = group = slot = mode = bulk = None
        lines = []
        for i, line in enumerate(src.read_text().splitlines(), 1):
            if not line.startswith(" ") and "::Impl::" in line:
                byte = group = slot = mode = bulk = None
                if m := HELPER.search(line):
                    group, mode = int(m[2]), m[1]
                elif m := NODE.search(line):
                    slot = int(m[1])
            extra = ""
            if "runtime_.beginEval();" in line:
                extra = "    d28Eval();"
                self.counts["eval"] += 1
            elif "again = p_compute(has_event);" in line:
                lines.append("            d28Begin(round, has_event, active_.data(), grh_storage_0.data());")
                extra = "            d28End();"
                self.counts["compute"] += 1
            elif "const auto activeByte =" in line:
                byte = int(ACTIVE.search(line)[1])
                extra = f"        d28Byte({byte}, activeByte);"
            elif "if ((pendingByte &" in line and (m := SINGLE.search(line)):
                slot = slot_number(byte, int(m[1]))
                extra = f"                d28Visit({slot}, 0);"
                self.counts["single"] += 1
            elif "const auto& p = grh_rows[" in line:
                rows = self.shared[group]
                indices = csv(rows.get(r, 98799) for r in range(max(rows) + 1))
                extra = ("        static constexpr unsigned d28Slots[] = {" + indices + "};\n"
                         f"        d28Visit(d28Slots[&p - kSharedParams_{group}], {1 if mode == 'mask' else 2});")
                self.counts[mode] += 1
            elif slot in self.watched or group in self.groups:
                if m := BULK.search(line):
                    bulk = int(m[1])
                if "grh_storage_" in line and (m := COMPARE.search(line)):
                    lines.append(self.check(src.name, i, m, slot, group, bulk))
            lines.append(line)
            if extra:
                lines.append(extra)
        dest.write_text("\n".join(lines) + "\n")

    def finish(self, out, target):
        missing = [v for n in self.watched.values() for v in n["outputs"] if v["value"] not in self.found]
        print("dispatch", self.counts, "rows", len(self.sites), "matched", len(self.found),
              "columns", self.first + len(self.changes), "missing", len(missing))
        if self.counts != dict(eval=1, compute=1, single=44070, mask=1711, sparse=237):
            raise ValueError("unexpected dispatch")
        if missing:
            raise ValueError(missing[:3])
        with (out / "checks.tsv").open("w") as f:
            print("id\tfile\tline\tslot\tcol\tvalues", file=f)
            for data in self.sites:
                print(*data, sep="\t", file=f)
        impl = Path(__file__).with_name("region.inc").read_text()
        impl = impl.replace("/* COLUMNS */", str(self.first + len(self.changes)))
        impl = impl.replace("/* SOURCES */", "\n".join(f"    {{{s}, {c}}}," for s, c in self.refs))
        impl = impl.replace("/* WATCHED */", csv(self.watched))
        with (target / "grhsim_SimTop_tu0.cpp").open("a") as f:
            f.write(impl)


def instrument(folder, model, out):
    target = out / "instrumented/model"
    target.mkdir(parents=True, exist_ok=True)
    plan = Plan(folder, model, out)
    for src in sorted(model.iterdir()):
        dest = target / src.name
        if src.name.startswith("grhsim_SimTop_tu"):
            plan.unit(src, dest)
        elif src.name == "grhsim_SimTop_internal.hpp":
            dest.write_text(src.read_text() + DECL)
        elif src.suffix in (".hpp", ".cpp") or src.name == "Makefile":
            shutil.copyfile(src, dest)
    plan.finish(out, target)


if __name__ == "__main__":
    instrument(*map(Path, sys.argv[1:]))
