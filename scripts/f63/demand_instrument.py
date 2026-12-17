"""Join graph objects to the original C++ and add sideband observations."""
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path
import re
import shutil
import sys

from flow import calls
from flow_report import table
from instrument import ACTIVE, HELPER, SINGLE, slot_number


DECL = """
void d27Eval();
void d27Begin(unsigned, bool, const std::uint8_t*);
void d27Visit(unsigned, unsigned);
void d27Select(unsigned, bool);
void d27Work(unsigned);
void d27End();
"""
NODE = re.compile(r"::compute_node_(\d+)")
ASSIGN = re.compile(r"^\s*(grh_l_|grh_v)(\d+) = .+;$")
SELECT = "__builtin_unpredictable(grh_en) ? grh_val :"


def numbers(s):
    return tuple(map(int, s.split(",")))


def csv(items):
    return ",".join(map(str, items))


def names(alias, final):
    groups = defaultdict(dict)
    with alias.open() as f:
        for line in f:
            slot, *fields = line.split()
            s, g, row, _, _ = final[int(slot)]
            if g < 0 or row in groups[g]:
                raise ValueError(line)
            groups[g][row] = (s, dict(tuple(map(int, pair.split("="))) for pair in fields))
    if sum(map(len, groups.values())) != sum(g >= 0 for _, g, *_ in final.values()):
        raise ValueError("incomplete parameter names")
    return groups


def data_kind(text):
    if "grh_val = " not in text:
        raise ValueError(text)
    for source, token in (("pool", "grh_storage_"), ("state", "grh_state_"), ("frame", "frame."),
                          ("load", "grh_load_"), ("local", "grh_l_"), ("renamed", "(grh_v"),
                          ("parameter", "p.f"), ("literal", "0x")):
        if token in text:
            return source
    raise ValueError(text)


class Plan:
    def __init__(self, out, stack):
        self.gates, self.publishers, self.controls = [], [], set()
        self.values = defaultdict(dict)
        self.groups = list(table(out / "groups.tsv"))
        for index, r in enumerate(self.groups):
            guards, cells = map(numbers, (r["guards"], r["cells"]))
            slot = int(r["slot"])
            self.controls.update(cells)
            invert = sum(1 << i for i, g in enumerate(guards) if g < 0)
            self.gates.append("    {" + csv([slot, len(cells), invert, r["extra"]]) + ",{" + csv(cells) + "}},")
            if r["kind"] == "publisher":
                self.publishers.append(index)
            else:
                for v, k in zip(numbers(r["values"]), numbers(r["ops"]), strict=True):
                    self.values[slot, v][r["scope"]] = (index, k)
        self.offsets = [0]
        self.refs = []
        self.writes = 0
        self.counts = Counter()

        def report(name, columns):
            f = stack.enter_context((out / (name + ".tsv")).open("w"))
            print(columns, file=f)
            return f

        self.selections = report("selects", "base\trows\tfile\tline\tdata\tgroup")
        self.sites = report("locals", "base\trows\tfile\tline\twrite\tselectors\teligible")
        self.references = report("refs", "id\tblock\tgate\tcount\treads\tmoves")

    def select(self, name, line, data, group, size):
        base = self.writes
        self.writes += size
        self.counts["select"] += 1
        print(base, size, name, line, data_kind(data), group, sep="\t", file=self.selections)
        return f"    d27Select({base}, grh_en);"

    def region(self, name, items, size, before):
        if not items:
            return
        base = len(self.offsets) - 1
        before[items[0][0]] = f"    d27Work({base});"
        refs = defaultdict(lambda: defaultdict(list))
        for num, rows, total in items:
            counts = Counter()
            for row, values in rows:
                for scope, (index, kind) in values.items():
                    refs[row][index].append(kind)
                    counts[scope] += 1
            print(base, size, name, num, counts["write"], counts["selectors"], total,
                  sep="\t", file=self.sites)
        for row in range(size):
            for index, kinds in sorted(refs[row].items()):
                print(len(self.refs), base + row, index, len(kinds), sum(k in (43, 46, 47) for k in kinds),
                      kinds.count(35), sep="\t", file=self.references)
                self.refs.append(index)
            self.offsets.append(len(self.refs))
        self.counts["regions"] += 1
        self.counts["assignments"] += len(items)
        items.clear()

    def body(self):
        body = Path(__file__).with_name("demand.inc").read_text()
        for key, value in dict(CONTROLS=csv(sorted(self.controls)), GATES="\n".join(self.gates),
                               PUBLISHERS=csv(self.publishers), OFFSETS=csv(self.offsets),
                               REFS=csv(self.refs), WRITES=str(self.writes)).items():
            body = body.replace("/* " + key + " */", value)
        return body


def unit(src, dest, plan, final, params):
    byte = group = slot = mode = None
    size = 1
    lines = [""] + src.read_text().splitlines()
    before, after, items = {}, {}, []
    for i, line in enumerate(lines):
        if line.endswith(("{", "}")) or line.lstrip().startswith(("if (", "else", "for (", "while (", "case ")):
            plan.region(src.name, items, size, before)
        if not line.startswith(" ") and "::Impl::" in line:
            byte = group = slot = mode = None
            size = 1
            if m := HELPER.search(line):
                group = int(m[2])
                mode = m[1]
                size = max(params[group]) + 1
            elif m := NODE.search(line):
                slot = int(m[1])
        if "runtime_.beginEval();" in line:
            after[i] = "    d27Eval();"
            plan.counts["eval"] += 1
        elif "again = p_compute(has_event);" in line:
            before[i] = "            d27Begin(round, has_event, grh_storage_0.data());"
            after[i] = "            d27End();"
            plan.counts["compute"] += 1
        elif "const auto activeByte =" in line:
            byte = int(ACTIVE.search(line)[1])
        elif "if ((pendingByte &" in line and (m := SINGLE.search(line)):
            slot = slot_number(byte, int(m[1]))
            _, g, row, _, _ = final[slot]
            after[i] = f"                d27Visit({slot}, {row if g >= 0 else 0});"
            plan.counts["single"] += 1
        elif "const auto& p = grh_rows[" in line:
            indices = csv(params[group].get(r, (98799,))[0] for r in range(size))
            after[i] = ("        static constexpr unsigned d27Slots[] = {" + indices + "};\n"
                        f"        const auto d27Row = &p - kSharedParams_{group};\n"
                        "        d27Visit(d27Slots[d27Row], d27Row);")
            plan.counts[mode] += 1
        elif SELECT in line and line.count("?") == 1:
            before[i] = plan.select(src.name, i, lines[i - 1], group if group is not None else -1, size)
        elif m := ASSIGN.match(line):
            value = int(m[2])
            if group is None:
                if m[1] != "grh_l_":
                    raise ValueError((src, i, line))
                matches = [(0, plan.values.get((slot, value)))]
                total = 1
            else:
                if m[1] != "grh_v":
                    raise ValueError((src, i, line))
                matches = [(row, plan.values.get((s, original.get(value))))
                           for row, (s, original) in params[group].items()]
                total = len(matches)
            rows = [(r, ids) for r, ids in matches if ids]
            if rows:
                items.append((i, rows, total))
    if items:
        raise ValueError(src)
    with dest.open("w") as f:
        for i, line in enumerate(lines[1:], 1):
            if i in before:
                print(before[i], file=f)
            print(line, file=f)
            if i in after:
                print(after[i], file=f)


def instrument(folder, out, model, aliases):
    final = calls(folder / "graph.txt.calls")
    params = names(aliases, final)
    dest = out / "instrumented/model"
    dest.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        plan = Plan(out, stack)
        for src in sorted(model.iterdir()):
            target = dest / src.name
            if src.name.startswith("grhsim_SimTop_tu"):
                unit(src, target, plan, final, params)
            elif src.name == "grhsim_SimTop_internal.hpp":
                target.write_text(src.read_text() + DECL)
            elif src.suffix in (".hpp", ".cpp") or src.name == "Makefile":
                shutil.copyfile(src, target)
        print(plan.counts, "parameterized selections", plan.writes, "references", len(plan.refs))
        c = plan.counts
        if (c["eval"], c["compute"], c["single"], c["mask"], c["sparse"], c["select"]) != (
                1, 1, 44070, 1711, 237, 36515):
            raise ValueError("unexpected dispatch or write selection")
        with (dest / "grhsim_SimTop_tu0.cpp").open("a") as f:
            f.write(plan.body())


if __name__ == "__main__":
    instrument(*map(Path, sys.argv[1:]))
