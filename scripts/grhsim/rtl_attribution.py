"""Rank independent ROB hardware-event samples by input FIRRTL and emit rule."""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isclose
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from provenance import (
    DSO_OFFSET,
    LineTable,
    VIRTUAL_SOURCES,
    executable_segments,
    function_name,
    text_symbol_ends,
    tsv_rows,
    write_json,
    write_tsv,
)
from rtl_attribution_sources import SourceAttribution


EVENTS = ("branch-misses", "instructions")


@dataclass(frozen=True, slots=True)
class Location:
    address: int | None
    scope: str
    file: str
    line: int
    provenance: int


class NativeLocations:
    def __init__(self, binary, model):
        self.binary = binary.resolve()
        self.segments = executable_segments(binary)
        self.lines = LineTable(binary)
        symbols, _ = text_symbol_ends(binary)
        self.symbol_starts = sorted(symbols)
        self.symbol_ends = symbols
        self.model_symbols = set()
        command = ["llvm-nm", "--print-size", "--defined-only", str(binary)]
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
            for row in process.stdout:
                if len(fields := row.split(maxsplit=3)) == 4 and function_name(fields[3].strip()):
                    self.model_symbols.add(int(fields[0], 16))
            if process.wait():
                raise RuntimeError(f"llvm-nm failed for {binary}")
        self.generated = {p.name for p in model.glob("*_tu*.cpp")}

    def at(self, descriptor, ip_resolution):
        offset = DSO_OFFSET.fullmatch(descriptor)
        dso = offset[1] if offset else descriptor
        if not dso or dso in {"[unknown]", "[unresolved]"}:
            return Location(None, "unresolved_dso", "", 0, 0)
        if Path(dso).resolve() != self.binary:
            return Location(None, "external_dso", "", 0, 0)
        if not offset:
            return Location(None, "replay_dso_without_offset", "", 0, 0)
        value = int(offset[2], 16)
        address = next((value - start + base for start, end, base in self.segments if start <= value < end), None)
        if address is None:
            return Location(None, "replay_offset_not_executable", "", 0, 0)
        index = bisect_right(self.lines.starts, address) - 1
        file, line = self.lines.at_index(index, address)
        index = bisect_right(self.symbol_starts, address) - 1
        start = self.symbol_starts[index] if index >= 0 else None
        model_symbol = start in self.model_symbols and address < self.symbol_ends[start]
        provenance = line if file in VIRTUAL_SOURCES else 0
        if provenance or file in self.generated or model_symbol:
            # A PC whose branch could not be decoded still establishes model
            # coverage, but does not establish the branch's source identity.
            if ip_resolution == "unresolved_ip":
                return Location(address, "model_branch_ip_unresolved", file, line, 0)
            return Location(address, "model", file, line, provenance)
        return Location(address, "replay_runtime", file, line, 0)


@dataclass
class Amount:
    samples: int = 0
    period: int = 0

    def add(self, other):
        self.samples += other.samples
        self.period += other.period

    def json(self):
        return {"samples": self.samples, "period": self.period}


def load_samples(paths, exact_branch_path):
    records = defaultdict(lambda: defaultdict(Amount))
    seen = set()
    for path in paths:
        identity = path.resolve()
        if identity in seen:
            raise ValueError(f"duplicate sample input {path}")
        seen.add(identity)
        for row in tsv_rows(path):
            event = row["event"].split(":", 1)[0]
            if event not in EVENTS:
                raise ValueError(f"{path}: unexpected event {row['event']!r}")
            if event == "branch-misses" and exact_branch_path is not None and path != exact_branch_path:
                raise ValueError("direct branch-misses and IBS misses require separate outputs")
            period = int(row["period"])
            if period <= 0:
                raise ValueError(f"{path}: nonpositive sample period {period}")
            key = (row["dso"], row.get("ip_resolution", ""), row.get("kind", ""))
            records[event][key].add(Amount(1, period))
    if not records:
        raise ValueError("no hardware-event samples")
    return records


def ranked(rows):
    return sorted(rows.items(), key=lambda item: (-item[1], item[0]))


def record_coverage(coverage, losses, amount, native, site):
    if not native.scope.startswith("model"):
        coverage[native.scope].add(amount)
        return native.scope
    coverage["model"].add(amount)
    if not native.provenance:
        reason = ("branch_ip_unresolved" if native.scope == "model_branch_ip_unresolved" else
                  "dwarf_nonprovenance_line" if native.file and native.line else "missing_dwarf_line")
        losses["dwarf"][reason].add(amount)
        return reason
    coverage["dwarf_provenance_id"].add(amount)
    if site is None:
        losses["operation"]["provenance_id_outside_sidecar"].add(amount)
        return "provenance_id_outside_sidecar"
    if not site.operations:
        losses["operation"][site.missing_reason].add(amount)
        return site.missing_reason
    coverage["operation"].add(amount)
    if not site.statements:
        losses["statement"][site.missing_reason].add(amount)
        return site.missing_reason
    coverage["statement"].add(amount)
    return "mapped"


def markdown(value):
    return " ".join(str(value).split()).replace("|", "\\|").replace("`", "\\`")


def summarize(records, natives, sites):
    total = Amount()
    coverage = defaultdict(Amount)
    losses = defaultdict(lambda: defaultdict(Amount))
    contributor_losses = Counter()
    statement_weight = Counter()
    operations = defaultdict(dict)
    rules = Counter()
    rule_losses = Counter()
    branch_kinds = defaultdict(Amount)
    ip_audit = []
    for key, amount in records.items():
        descriptor, ip_resolution, kind = key
        total.add(amount)
        native = natives[key]
        site = sites.get(native.provenance)
        reason = record_coverage(coverage, losses, amount, native, site)
        if kind:
            branch_kinds[kind].add(amount)
        ids = ()
        statements = ()
        if site and site.operations:
            ids = tuple(op.id for op in site.operations)
            # Divide joint sites among their observed operations so the rule
            # table preserves sample weight even when operations share a PC.
            weight = amount.period / len(site.operations)
            for op in site.operations:
                if op.rule:
                    rules[op.rule] += weight
                else:
                    rule_losses[op.rule_missing_reason] += weight
        if site and site.statements:
            statements = tuple((statement.file, statement.line) for statement in site.statements)
            weight = amount.period / len(site.statements)
            for statement, statement_key in zip(site.statements, statements):
                statement_weight[(*statement_key, statement.text)] += weight
                operations[statement_key].update((op.id, op) for op in statement.operations)
        if site:
            for cause, count in site.source_losses.items():
                contributor_losses[cause] += amount.samples * count
        ip_audit.append({
            "dso": descriptor, "elf_ip": hex(native.address) if native.address is not None else "",
            "scope": native.scope, "dwarf_file": native.file, "dwarf_line": native.line,
            "provenance_id": native.provenance or "", "reason": reason, "branch_kind": kind,
            "ip_resolution": ip_resolution, "operations": ",".join(ids),
            "statements": " | ".join(f"{file}:{line}" for file, line in statements),
            **amount.json(),
        })

    def check(actual, expected, stage):
        if actual != expected:
            raise ValueError(f"{stage} sample accounting mismatch: {actual} != {expected}")

    for field in ("samples", "period"):
        check(sum(getattr(value, field) for scope, value in coverage.items()
                  if scope not in {"dwarf_provenance_id", "operation", "statement"}),
              getattr(total, field), "DSO")
        for earlier, later, stage in (("model", "dwarf_provenance_id", "dwarf"),
                                      ("dwarf_provenance_id", "operation", "operation"),
                                      ("operation", "statement", "statement")):
            check(getattr(coverage[earlier], field),
                  getattr(coverage[later], field) + sum(getattr(v, field) for v in losses[stage].values()),
                  stage)
    if not isclose(sum(statement_weight.values()), coverage["statement"].period, rel_tol=1e-9):
        raise ValueError("statement weight accounting mismatch")
    assigned = sum(rules.values()) + sum(rule_losses.values())
    if not isclose(assigned, coverage["operation"].period, rel_tol=1e-9):
        raise ValueError(f"emit rule weight accounting mismatch: {assigned} != {coverage['operation'].period}")
    if branch_kinds:
        check(sum(value.samples for value in branch_kinds.values()), total.samples, "branch kind")
        check(sum(value.period for value in branch_kinds.values()), total.period, "branch kind")

    statement_rows = []
    for (file, line, statement), weight in ranked(statement_weight):
        observed = operations[file, line]
        statement_rows.append({
            "file": file, "line": line, "statement": statement, "period": weight,
            "share": weight / total.period,
            "sampled_grh_operations": len(observed),
            "sampled_operation_types": dict(sorted(Counter(op.kind for op in observed.values()).items())),
            "sampled_rules": dict(sorted(Counter(op.rule or "unmapped" for op in observed.values()).items())),
        })
    return {
        "total": total.json(),
        "coverage": {scope: amount.json() for scope, amount in coverage.items()},
        "exclusive_losses": {stage: {cause: amount.json() for cause, amount in values.items()}
                             for stage, values in losses.items()},
        "contributor_losses_including_partial_sources": dict(contributor_losses),
        "statements": statement_rows,
        "rules": [{"rule": rule, "period": weight, "share": weight / total.period} for rule, weight in ranked(rules)],
        "rule_losses": dict(rule_losses),
        "branch_kinds": {kind: amount.json() for kind, amount in branch_kinds.items()},
    }, ip_audit


def add_static_counts(source, results):
    statements = {(row["file"], row["line"]) for result in results.values() for row in result["statements"]}
    members = source.statement_operations(statements)
    for result in results.values():
        for row in result["statements"]:
            operations = members[row["file"], row["line"]].values()
            row["grh_operations"] = len(operations)
            row["operation_types"] = dict(sorted(Counter(op.kind for op in operations).items()))
            row["rules"] = dict(sorted(Counter(op.rule or "unmapped" for op in operations).items()))
            if row["grh_operations"] < row["sampled_grh_operations"]:
                raise ValueError(f"static GRH operation count below sampled count for {row['file']}:{row['line']}")


def render(path, all_results, top):
    lines = []
    for event, result in all_results.items():
        lines.extend((f"### {event}", "",
                      "| FIRRTL 文件及行 | FIRRTL 语句 | 采样权重占比 | GRH 运算数 | 运算类型 | 发射规则 |",
                      "| --- | --- | ---: | ---: | --- | --- |"))
        for row in result["statements"][:top]:
            ops = "、".join(row["operation_types"])
            rules = "、".join(row["rules"])
            file = markdown(Path(row["file"]).name)
            statement = markdown(row["statement"].rsplit(" @[", 1)[0][:140])
            lines.append(f"| {file}:{row['line']} | {statement} | {row['share']:.3%} | "
                         f"{row['grh_operations']} | {ops} | {rules} |")
        lines.extend(("", "| 发射规则 | 采样权重占比 |", "| --- | ---: |"))
        lines.extend(f"| {row['rule']} | {row['share']:.3%} |" for row in result["rules"])
        lines.append("")
    temporary = path.with_suffix(path.suffix + ".partial")
    temporary.write_text("\n".join(lines) + "\n")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("binary", "model", "size-table", "output"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    parser.add_argument("--samples", type=Path, action="append", default=[])
    branch = parser.add_mutually_exclusive_group()
    branch.add_argument("--ibs-data", type=Path, help="raw IBS Op perf recording")
    branch.add_argument("--ibs-samples", type=Path, help="IBS samples.tsv from grhsim_rob_capture")
    parser.add_argument("--perf-tool", default="perf")
    parser.add_argument("--top", type=int, default=30)
    args = parser.parse_args()
    if not (args.samples or args.ibs_data or args.ibs_samples):
        parser.error("at least one sample input is required")
    if args.top < 1:
        parser.error("--top must be positive")
    exact_branch_path = None
    if args.ibs_data or args.ibs_samples:
        from rtl_attribution_branches import analyze
        branch_dir = args.output.with_suffix(".branches")
        analyze(SimpleNamespace(elf=args.binary, model=args.model, out=branch_dir, run_log=None,
                                perf=args.ibs_data, samples=args.ibs_samples, perf_tool=args.perf_tool))
        exact_branch_path = branch_dir / "ibs-precise-misses.tsv"
        args.samples.append(exact_branch_path)
    records = load_samples(args.samples, exact_branch_path)
    elf = NativeLocations(args.binary, args.model)
    natives = {key: elf.at(key[0], key[1]) for rows in records.values() for key in rows}
    source = SourceAttribution(args.model, args.size_table)
    sites = source.resolve({loc.provenance for loc in natives.values()} - {0})
    results = {}
    audit = []
    for event in EVENTS:
        if event in records:
            results[event], event_audit = summarize(records[event], natives, sites)
            audit.extend({"event": event, **row} for row in event_audit)
    add_static_counts(source, results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output.with_suffix(".json"), results)
    columns = tuple(audit[0])
    write_tsv(args.output.with_suffix(".ips.tsv"), columns, (tuple(row[field] for field in columns) for row in audit))
    render(args.output.with_suffix(".md"), results, args.top)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        sys.exit(f"RTL attribution: {error}")
