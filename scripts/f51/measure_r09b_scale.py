#!/usr/bin/env python3
"""Read-only scale census for the R09b complete-model/GSIM comparison.

The census deliberately uses retained sources, semantic snapshots, and R07/R09
tables only.  It does not invoke a simulator, compiler, or code generator.
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
F51 = ROOT / "ptmp/firrtl-ingest/F51"
R09 = F51 / "rounds/R09"
R06 = F51 / "rounds/R06"
R07 = F51 / "rounds/R07"
FULL = F51 / "frontier/complete/model"
GSIM = ROOT / "ptmp/firrtl-ingest/F49/gsim/gsim-compile/model"
OUT = F51 / "rounds/R09b/scale.json"


FUNCTION_FULL = re.compile(rb"^void GrhSIM_SimTop::(sn_\d+(?:_chunk\d+)?)\(")
FUNCTION_GSIM = re.compile(rb"^void SSimTop::(subStep\d+)\(")
COMMENT = re.compile(rb"/\*.*?\*/")
WIDE = re.compile(rb"(?:unsigned )?_BitInt\(\d+\)|__int128")
ASSIGN = re.compile(rb"(?<![=!<>])=(?!=)")


def tsv_rows(path: Path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream, delimiter="\t")


def full_symbol_table() -> dict:
    rows = list(tsv_rows(R07 / "codex/symbol-sizes.tsv"))
    by_kind = Counter(row["kind"] for row in rows)
    bytes_by_kind = Counter()
    for row in rows:
        bytes_by_kind[row["kind"]] += int(row["symbol_bytes"])
    return {
        "symbols": len(rows),
        "symbols_by_kind": dict(sorted(by_kind.items())),
        "symbol_bytes_by_kind": dict(sorted(bytes_by_kind.items())),
        "symbol_bytes": sum(bytes_by_kind.values()),
    }


def full_source_census() -> dict:
    counts = Counter()
    functions = Counter()
    files = 0
    for path in sorted(FULL.glob("grhsim_SimTop_tu*.cpp")):
        files += 1
        current = None
        with path.open("rb") as stream:
            for raw in stream:
                match = FUNCTION_FULL.match(raw)
                if match:
                    current = match[1].decode()
                    functions["all"] += 1
                    if b"_chunk" in match[1]:
                        functions["chunk"] += 1
                    continue
                if current is None or not raw.strip() or raw.lstrip().startswith(b"#"):
                    continue
                line = raw.strip()
                comment = COMMENT.search(raw)
                note = comment.group(0) if comment else b""
                if b"grh.assign" in note or b"grh.mux" in note or b"grh.prim" in note:
                    counts["assignment_ops"] += 1
                if b"publication_changed" in raw or b"boundary_changed" in raw:
                    if b"|=" in raw or b" != " in raw or b" ^= " in raw:
                        counts["compare_publish_activation_lines"] += 1
                if b"compute_partition_pending_bits" in raw or b"compute_active_flags" in raw:
                    counts["activation_lines"] += 1
                if b"grhsim.registerWritePort" in note or b"grhsim.latchWritePort" in note:
                    counts["register_write_port_ops"] += 1
                if b"grhsim.memoryWritePort" in note or b"grh.memoryWritePort" in note:
                    counts["memory_write_port_ops"] += 1
                if b"grhsim.memoryReadPort" in note or b"grh.memoryReadPort" in note:
                    counts["memory_read_port_ops"] += 1
                if b"registerReadArrayPort" in note:
                    counts["register_array_read_port_ops"] += 1
                if b"grhsim.dpiCall" in note or b"grhsim.systemTask" in note or b"grhsim.systemFunction" in note:
                    counts["call_and_system_task_ops"] += 1
                if WIDE.search(line):
                    counts["wide_typed_lines"] += 1
                if b";" in line and ASSIGN.search(line) and not line.startswith((b"if ", b"for ", b"while ")):
                    counts["assignment_statements"] += 1
    counts["functions"] = functions["all"]
    counts["chunk_functions"] = functions["chunk"]
    counts["translation_units"] = files
    return dict(counts)


def gsim_source_census() -> dict:
    counts = Counter()
    functions = 0
    files = 0
    for path in sorted(GSIM.glob("SimTop[0-9]*.cpp")):
        files += 1
        current = False
        with path.open("rb") as stream:
            for raw in stream:
                if FUNCTION_GSIM.match(raw):
                    functions += 1
                    current = True
                    continue
                if not current or not raw.strip() or raw.lstrip().startswith(b"#"):
                    continue
                line = raw.strip()
                if b"activeFlags[" in raw and b"|=" in raw:
                    counts["activation_lines"] += 1
                if b"$NEXT" in raw and ASSIGN.search(raw) and b"activeFlags" not in raw:
                    counts["register_next_assignments"] += 1
                if b"memory" in raw.lower() and b"=" in raw:
                    counts["memory_named_lines"] += 1
                if b"difftest" in raw or b"gprintf" in raw or b"printf(" in raw:
                    counts["call_and_difftest_lines"] += 1
                if b";" in line and ASSIGN.search(line) and not line.startswith((b"if ", b"for ", b"while ")):
                    counts["assignment_statements"] += 1
                if b"old" in raw and (b" != " in raw or b" == " in raw):
                    counts["old_value_compare_lines"] += 1
    with (GSIM / "SimTop.h").open("rb") as stream:
        header = stream.read()
    counts["wide_typed_lines"] = len(WIDE.findall(header))
    counts["functions"] = functions
    counts["translation_units"] = files
    return dict(counts)


def topology_snapshot() -> dict:
    comparison = json.loads((R06 / "codex/gsim-names/comparison.json").read_text())
    stats = json.loads((GSIM / "SimTop_supernode_stats.json").read_text())
    activation = json.loads((R09 / "activation.json").read_text())
    gsim_kinds = stats["activation_edges_by_node_type"]
    gsim_sources = stats["activation_source_nodes_by_node_type"]
    return {
        "name_match": {
            "grh_named_rows": comparison["grh_rows"],
            "gsim_named_rows": comparison["gsim_rows"],
            "matched_grh_rows": comparison["matched_grh_rows"],
            "matched_grh_pct": comparison["grh_row_match_pct_all"],
        },
        "gsim_live_node_type_proxy": gsim_kinds,
        "gsim_activation_source_node_type_proxy": gsim_sources,
        "gsim_supernodes": stats["supernodes"],
        "gsim_dag_edges": stats["dag_edges"],
        "gsim_enode_unique": stats["enode_unique_count"],
        "gsim_op_types": stats["enode_op_types"],
        "full_activation_stats": activation,
    }


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    result = {
        "schema": "wolvrix.f51.r09b-scale.v1",
        "method": {
            "sources": "retained R07 symbol table, R09 activation attribution, R06 F44 semantic name snapshot, and generated C++ sources",
            "no_build_or_simulation": True,
            "gsim_type_caveat": "The retained GSIM nodes.tsv contains names only. Type counts are the archived SimTop_supernode_stats activation-node proxies, while C++ counts are source-site counts.",
        },
        "complete_model": {
            "elf_symbols": full_symbol_table(),
            "source_sites": full_source_census(),
        },
        "gsim": {"source_sites": gsim_source_census()},
        "topology": topology_snapshot(),
    }
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
