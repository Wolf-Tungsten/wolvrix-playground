"""Resolve sampled DWARF IDs to emitter operations and input FIRRTL lines."""

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import sys

from provenance import CompactOrigins, FIR_STATEMENT, Origin, fir_lines, tsv_rows


# The rule groups follow estimateEmissionSize in grhsim-guide/size.cpp.
RULE_KINDS = {
    "E-10": (
        "grh.constant", "grh.assign", "grh.add", "grh.sub", "grh.mul", "grh.eq",
        "grh.ne", "grh.caseEq", "grh.caseNe", "grh.wildcardEq", "grh.wildcardNe",
        "grh.lt", "grh.le", "grh.gt", "grh.ge", "grh.bitAnd", "grh.bitOr",
        "grh.bitXor", "grh.bitNot", "grh.logicNot", "grh.reduceAnd",
        "grh.reduceNand", "grh.reduceOr", "grh.bitXnor", "grh.reduceNor",
        "grh.div", "grh.mod", "grh.logicAnd", "grh.logicOr", "grh.reduceXor",
        "grh.reduceXnor",
    ),
    "E-11": (
        "grh.sliceStatic", "grh.shl", "grh.lShr", "grh.sliceDynamic", "grh.aShr",
        "grh.concat", "grh.replicate",
    ),
    "E-12": ("grh.mux",),
    "E-13": (
        "grh.registerReadPort", "grh.latchReadPort",
        "grh.sliceArray", "grh.registerReadArrayPort",
    ),
    "E-14": ("grhsim.edgeDetect",),
    "E-18": (
        "grhsim.registerWritePort", "grhsim.registerWriteMaskPort",
        "grhsim.latchWritePort", "grhsim.registerWriteArrayPort",
        "grhsim.registerWriteArrayMaskPort",
    ),
}
RULE_BY_KIND = {kind: rule for rule, kinds in RULE_KINDS.items() for kind in kinds}


@dataclass(frozen=True, slots=True)
class Operation:
    id: str
    kind: str
    width: int
    rule: str | None
    role: str
    rule_missing_reason: str | None


@dataclass(frozen=True, slots=True)
class Statement:
    file: str
    line: int
    text: str
    operations: tuple[Operation, ...]


@dataclass(frozen=True, slots=True)
class Site:
    origin: Origin
    operations: tuple[Operation, ...]
    statements: tuple[Statement, ...]
    missing_reason: str | None
    source_losses: dict[str, int]


class SourceAttribution:
    def __init__(self, model: Path, size_table: Path):
        self.origins = CompactOrigins(Path(model) / "provenance", None)
        self.size_keys = set()
        for row in tsv_rows(Path(size_table)):
            kind = row["kind"]
            width = int(row["width"])
            if kind not in RULE_BY_KIND or width <= 0 or int(row["size"]) <= 0:
                raise ValueError(f"unknown R37 size-table entry {row}")
            self.size_keys.add((kind, width))

    def operation(self, row):
        kind = sys.intern(row["kind"])
        width = int(row["width"])
        if (kind, width) in self.size_keys:
            return Operation(row["operation"], kind, width, RULE_BY_KIND[kind], row["role"], None)
        if kind not in RULE_BY_KIND:
            reason = "kind_outside_r37"
        elif not width:
            reason = "shape_outside_r37"
        else:
            reason = "kind_width_absent_from_r37_size_table"
        return Operation(row["operation"], kind, width, None, row["role"], reason)

    @lru_cache(maxsize=65536)
    def operation_sources(self, id_):
        source_set = self.origins.sets.get(id_)
        if source_set is None:
            raise ValueError(f"missing compact operation source set {id_}")
        truncated, sources = source_set
        locations = set()
        missing = 0
        for source in sources.split(",") if sources else ():
            _, _, file, line, _ = self.origins.source(int(source))
            if file and line > 0:
                locations.add((file, line))
            else:
                missing += 1
        return tuple(sorted(locations)), int(truncated), bool(sources), missing

    def statement_operations(self, statements):
        """Inventory emitted GRH operations associated with known statement locations."""
        wanted = set(statements)
        found = defaultdict(dict)
        seen = set()
        if not wanted:
            return found
        for unit, filename in self.origins.units:
            if not filename:
                continue
            sidecar = self.origins.path(unit, "operations.tsv")
            if not sidecar.is_file():
                continue
            for row in tsv_rows(sidecar):
                id_ = row["operation"]
                if id_ in seen:
                    continue
                seen.add(id_)
                locations, _, _, _ = self.operation_sources(int(row["set"]))
                for location in locations:
                    if location in wanted:
                        found[location][id_] = self.operation(row)
        return found

    def resolve(self, ids):
        """Resolve only sampled sites, keeping operation/source losses explicit."""
        origins = {}
        requested = defaultdict(set)
        for id_ in sorted(set(ids)):
            origin = self.origins.get(id_)
            if origin is not None:
                origins[id_] = origin
                index = bisect_right(self.origins.starts, id_) - 1
                unit, filename = self.origins.units[index]
                if filename:
                    requested[unit].add(id_)

        operations_by_site = defaultdict(dict)
        sources_by_site = defaultdict(lambda: defaultdict(dict))
        losses_by_site = defaultdict(Counter)
        wanted_by_file = defaultdict(set)
        missing_sidecars = set()
        for unit, wanted in requested.items():
            sidecar = self.origins.path(unit, "operations.tsv")
            if not sidecar.is_file():
                missing_sidecars.update(wanted)
                continue
            for row in tsv_rows(sidecar):
                id_ = int(row["line"])
                if id_ not in wanted:
                    continue
                operation = self.operation(row)
                if operation.id in operations_by_site[id_]:
                    continue
                operations_by_site[id_][operation.id] = operation
                locations, truncated, has_sources, missing = self.operation_sources(int(row["set"]))
                if truncated:
                    losses_by_site[id_]["truncated_operation_sources"] += truncated
                if not has_sources:
                    losses_by_site[id_]["operation_without_firrtl_provenance"] += 1
                if missing:
                    losses_by_site[id_]["missing_source_location"] += missing
                for file, line in locations:
                    sources_by_site[id_][file, line][operation.id] = operation
                    wanted_by_file[file].add(line)

        source_files = {}
        for file, lines in wanted_by_file.items():
            path = Path(file)
            if path.is_file():
                source_files[file] = fir_lines(path, lines)

        result = {}
        for id_, origin in origins.items():
            operations = tuple(operations_by_site[id_].values())
            statements = []
            losses = losses_by_site[id_]
            for (file, line), statement_ops in sorted(sources_by_site[id_].items()):
                text = source_files.get(file, {}).get(line)
                if file not in source_files:
                    losses["source_file_unavailable"] += 1
                elif text is None:
                    losses["source_line_out_of_range"] += 1
                elif not FIR_STATEMENT.match(text) and not text.startswith(("input ", "output ")):
                    losses["source_line_not_statement"] += 1
                else:
                    statements.append(Statement(file, line, text, tuple(statement_ops.values())))

            reason = None
            if id_ in missing_sidecars:
                reason = "missing_operation_sidecar"
            elif not operations:
                reason = "synthetic_without_operation" if origin.synthetic else "site_without_operation"
            elif not statements:
                failed = set(losses) - {"truncated_operation_sources"}
                reason = next(iter(failed)) if len(failed) == 1 else "multiple_source_losses"
            result[id_] = Site(origin, operations, tuple(statements), reason, dict(losses))
        return result
