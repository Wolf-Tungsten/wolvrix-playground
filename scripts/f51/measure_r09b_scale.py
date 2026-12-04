#!/usr/bin/env python3
"""Read-only scale census for the R09b complete-model/GSIM comparison.

The census deliberately uses retained sources, semantic snapshots, and R07/R09
tables only.  It does not invoke a simulator, compiler, or code generator.
"""

from __future__ import annotations

import csv
import json
import os
import re
from collections import Counter
from pathlib import Path

from measure_r09_attribution import object_text
from measure_r09b_gsim import member_index, text_relocations
from measure_r09b_inventory import COMPLETE_MODEL as FULL, GSIM_MODEL as GSIM, HISTORICAL, OUTPUT
from measure_static_lines import line_ranges


ROOT = Path(__file__).resolve().parents[2]
F51 = ROOT / "ptmp/firrtl-ingest/F51"
R09 = F51 / "rounds/R09"
R06 = F51 / "rounds/R06"
R07 = F51 / "rounds/R07"
OUT = OUTPUT / "scale.json"


FUNCTION_FULL = re.compile(rb"^void GrhSIM_SimTop::(sn_\d+(?:_chunk\d+)?)\(")
FUNCTION_GSIM = re.compile(rb"^void SSimTop::(subStep\d+)\(")
COMMENT = re.compile(rb"/\*.*?\*/")
WIDE = re.compile(rb"(?:unsigned )?_BitInt\(\d+\)|__int128")
ASSIGN = re.compile(rb"(?<![=!<>])=(?!=)")
WRITE = re.compile(rb" (?:<<|>>|[+*/%|&^\-])?= ")
CONTROL = (b"if ", b"if(", b"else if", b"} else if", b"for ", b"for(", b"while ", b"while(")
COMPARE = re.compile(rb"(?:[!=]=|<=|>=| [<>] )")
DECL = re.compile(rb"^(?:(?:const |unsigned |signed )*(?:bool|auto|(?:std::)?(?:u?int\d+_t|size_t|ptrdiff_t)|_BitInt\(\d+\)|__int128|[A-Za-z_]\w*Frame\w*|std::array<[^;]+?>)) [*&]*(\w[\w$]*)(?=[\s{;\[]|$)")
NAME = re.compile(rb"^[A-Za-z_][\w$]*")
FULL_MEMBER = (b"compute_boundary_value.", b"committed_state_value.", b"input_value.", b"output_value.", b"this->")
FULL_STORE = FULL_MEMBER + (b"compute_partition_pending_bits[", b"compute_blocked_", b"monitor_report_pending")
BITMAP = (b"activeFlags[", b"oldFlag |=", b"compute_partition_pending_bits[", b"compute_active_flags_", b"compute_blocked_")
DIRECT = re.compile(rb"(?:[A-Za-z_][\w$]*(?:(?:\.|->)[A-Za-z_]\w*)*|\d+[uUlL]*|0[xX][0-9A-Fa-f]+[uUlL]*)$")
CAST = re.compile(rb"(?:static_cast<|reinterpret_cast<|(?:\((?:(?:std::)?(?:u?int\d+_t|size_t)|bool)\)))")
MASK = re.compile(rb"&\s*(?:\(?\s*(?:-?0x[\da-fA-F]|[0-9]|UINT\d+_C\()|~)|(?:mask|truncat)[A-Za-z_0-9]*\(")
LITERAL = rb"(?:true|false|0[xX][\da-fA-F]+[uUlL]*|\d+[uUlL]*|(?:UINT\d+_C|INT\d+_C)\(0[xX][\da-fA-F]+\)|(?:UINT\d+_C|INT\d+_C)\(\d+\))"
LITERAL_TOKENS = re.compile(rb"(?:" + LITERAL + rb"|[\s(){}+\-]|(?:static_cast<[^>]+>|\((?:(?:std::)?u?int\d+_t|bool)\)))*$")
IDENTIFIER = re.compile(rb"[A-Za-z_][\w$]*")
OPERATORS = re.compile(rb"[?^~|]|&&|&(?!\s*(?:const |[A-Za-z_]\w*\s*;))|(?:<<|>>| [*+%/\-] )")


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


def statement(code, note, members):
    """Classify generated statement forms. LHS roles and RHS features may overlap."""
    match = WRITE.search(code)
    conditional = code.startswith(CONTROL)
    flags = []
    if conditional:
        lhs, rhs, category = b"", code, "control"
        match = None
    elif match:
        lhs, rhs = code[:match.start()], code[match.end():].rstrip(b";")
        if match[0] == b" = ":
            flags.append("plain_assignment")
            category = "local_assignment"
        else:
            category = "compound_assignment"
            flags.append("compound_assignment")
        if DECL.match(lhs):
            category = "local_initialized_equal"
        else:
            name = NAME.match(lhs)
            if lhs.startswith(FULL_STORE) or (name and name[0] in members) or b"&activeFlags[" in lhs:
                category = "member_store"
                flags.append("member_store")
            elif lhs.startswith((b"chunkFrame.", b"localFrame.")):
                category = "frame_store"
    elif code.endswith(b";") and (declaration := DECL.match(code)):
        lhs, rhs = code[:declaration.end()], code[declaration.end():].rstrip(b";")
        if rhs.startswith(b"{"):
            category = "local_initialized_brace"
        else:
            category = "local_declaration"
    elif code.endswith(b";") and code not in (b";", b"};"):
        lhs, rhs, category = b"", code.rstrip(b";"), "other_statement"
    else:
        return None

    if b"|=" in code and any(token in code for token in BITMAP):
        flags.append("activation_bit_set")
    compare = COMPARE.search(rhs)
    if compare:
        flags.append("compare")
    if MASK.search(rhs):
        flags.append("mask_or_truncate")
    if CAST.search(rhs):
        flags.append("cast_any")
        if (match and not compare and not OPERATORS.search(rhs)
                and rhs.count(b"(") == len(CAST.findall(rhs)) and b"->" not in rhs):
            flags.append("cast_only")
    if rhs and (rhs in (b"{}", b"0", b"false", b"true") or
                (rhs[:1] in b"0123456789({-+stUI" and LITERAL_TOKENS.fullmatch(rhs))):
        flags.append("literal_only")
        flags.append("brace_literal" if category == "local_initialized_brace" else "explicit_literal")
    elif b"grh.constant" in note and match:
        flags.append("explicit_literal")
    if not conditional and b"{" not in rhs:
        # Readback counts lines with a member operand, including expressions.
        # Address calculations and repeated operands on a line count once.
        if members:
            readback = any(identifier in members for identifier in IDENTIFIER.findall(rhs))
        else:
            readback = any(token in rhs for token in FULL_MEMBER)
        if readback:
            flags.append("member_readback")
            if match and DIRECT.fullmatch(rhs):
                flags.append("direct_member_readback")
        if match and not readback and DIRECT.fullmatch(rhs) and rhs not in (b"true", b"false") and rhs[:1].isalpha():
            flags.append("direct_local_copy")
    if match and match[0] == b" = " and b";" in code:
        flags.append("plain_assignment_line")
    return category, tuple(flags)


def source_forms(path, function, members, debug=None):
    counts = Counter()
    features = Counter()
    labels = []
    current = False
    logging = False
    const_branch = None
    with path.open("rb") as source:
        for number, raw in enumerate(source, 1):
            if function.match(raw):
                current = True
                continue
            if raw.startswith(b"}"):
                current = False
            if not current:
                continue
            code = raw.lstrip()
            if code.startswith(b"#ifdef ENABLE_LOG"):
                logging = True
            elif code.startswith(b"#endif"):
                logging = False
            if logging or code.startswith(b"#"):
                continue
            code0, _, note = code.partition(b" /*")
            code = code0.partition(b" //")[0].rstrip()
            if b";" in code and not code.startswith((b"if ", b"for ", b"while ")) and not ASSIGN.search(code) and ASSIGN.search(raw):
                features["legacy_comment_assignment"] += 1
            indent = len(raw) - len(raw.lstrip())
            if const_branch is not None and indent > const_branch:
                features["discarded_timing_or_perf_lines"] += 1
                continue
            const_branch = None
            if code.startswith(b"if constexpr (WOLVRIX_GRHSIM_") and code.endswith(b"{"):
                const_branch = indent
                features["discarded_timing_or_perf_lines"] += 1
                continue
            classified = statement(code, note, members)
            if classified is None:
                continue
            category, flags = classified
            counts[category] += 1
            features.update(flags)
            if debug is not None:
                labels.append((number, category, flags))
    result = {"forms": counts, "features": features}
    if debug is not None:
        ranges = Counter()
        for left, right, filename, number in line_ranges(debug):
            if filename == path.name:
                ranges[number] += right - left
        mapped = Counter()
        mapped_features = Counter()
        bytes_by_form = Counter()
        bytes_by_feature = Counter()
        for number, category, flags in labels:
            width = ranges[number]
            if width:
                mapped[category] += 1
                bytes_by_form[category] += width
                mapped_features.update(flags)
                bytes_by_feature.update(dict.fromkeys(flags, width))
        result["calibration"] = {
            "source": path.name,
            "forms_with_attributed_bytes": mapped,
            "features_with_attributed_bytes": mapped_features,
            "form_bytes": bytes_by_form,
            "feature_bytes": bytes_by_feature,
            "other_source_ranges_bytes": sum(ranges.values()) - bytes_by_form.total(),
        }
    return result


def exact_line_object(path, debug):
    if not debug.is_file():
        return None
    original = path.with_suffix(".o")
    if object_text(original) != object_text(debug) or text_relocations(original) != text_relocations(debug):
        raise ValueError(f"Statement calibration object does not match {original}: {debug}")
    return debug


def form_census(model, pattern, function, members, calibrations):
    counts, features = Counter(), Counter()
    samples = []
    for path in sorted(model.glob(pattern)):
        debug = exact_line_object(path, calibrations[path.name]) if path.name in calibrations else None
        result = source_forms(path, function, members, debug)
        counts.update(result["forms"])
        features.update(result["features"])
        if debug is not None:
            samples.append(result)
    return {"forms": counts, "features": features, "exact_line_samples": samples}


def complete_line_objects():
    return {
        f"grhsim_SimTop_tu{path.stem.rsplit('tu', 1)[1]}.cpp": path
        for path in (OUTPUT / "calibration").glob("complete-tu*.o")
    }


def complete_line_samples(model, calibrations):
    samples = []
    for source_name, calibration in sorted(calibrations.items()):
        path = model / source_name
        if debug := exact_line_object(path, calibration):
            samples.append(source_forms(path, FUNCTION_FULL, set(), debug))
    return samples


def historical_line_samples():
    calibrations = {f"grhsim_SimTop_tu{unit}.cpp": R09 / f"calibration/complete-tu{unit}.o" for unit in (32, 319)}
    return complete_line_samples(R07 / "r03-baseline/model", calibrations)


def summarize_attribution(side):
    features = ("plain_assignment_line", "brace_literal", "member_store", "member_readback", "compare",
                "activation_bit_set", "mask_or_truncate", "cast_only", "explicit_literal", "direct_local_copy")
    samples = side["exact_line_samples"]
    result = {}
    for feature in features:
        measured = []
        for sample in samples:
            sites = sample["features"].get(feature, 0)
            if sites:
                calibration = sample["calibration"]
                measured.append((sites, calibration["features_with_attributed_bytes"].get(feature, 0),
                                 calibration["feature_bytes"].get(feature, 0)))
        if not measured:
            continue
        sites, tagged, width = (sum(values) for values in zip(*measured))
        shares = [count / total for total, count, _ in measured]
        global_sites = side["features"][feature]
        result[feature] = {
            "sample_lines": sites,
            "sample_lines_with_bytes": tagged,
            "sample_bytes": width,
            "sample_line_share_with_bytes_range": [min(shares), max(shares)],
            "projected_lines_with_bytes": round(global_sites * tagged / sites),
            "projected_lines_without_bytes": round(global_sites * (sites - tagged) / sites),
            "projected_bytes_on_lines": round(global_sites * width / sites),
        }
    side["line_projection"] = result


def statement_census():
    gsim_calibrations = {f"SimTop{unit}.cpp": HISTORICAL / f"calibration/gsim-tu{unit}.o" for unit in (10, 327)}
    gsim_members = member_index(GSIM / "SimTop.h")[0] | {b"activeFlags"}
    result = {
        "complete_model": form_census(FULL, "grhsim_SimTop_tu*.cpp", FUNCTION_FULL, set(), complete_line_objects()),
        "gsim": form_census(GSIM, "SimTop[0-9]*.cpp", FUNCTION_GSIM, gsim_members, gsim_calibrations),
        "r09b_complete_model_exact_line_samples": historical_line_samples(),
        "method": [
            "Indented generated statement-head lines in sn/chunk and subStep, excluding disabled logging and timing/performance branches. Primary forms are disjoint, RHS features overlap, and a single source line is counted once in each applicable feature.",
            "Member readback is any model field on a statement RHS, including expressions. Direct readback requires a plain member operand. Activation bit sets are compound ORs affecting the runtime activity bitmaps.",
            "Forms are lexical classifiers for these two generated C++ dialects. Multi-line expressions and multiple statements on one line are not split. An unclassified form is counted as other_statement.",
            "Original R09b assignment census is also retained and includes false positives from comments, strings, operators, and statements after the last recognized function.",
            "DWARF byte ownership is direct line-table attribution. A line with no attributed bytes can be optimized out, folded into another expression, or represented by instructions labeled on a different line. Bytes credited to a line are not the causal savings from removing it.",
            "Line projections use pooled exact-TU fractions and byte rates. The per-TU range measures sample spread, not an uncertainty interval for the whole model.",
        ],
    }
    summarize_attribution(result["complete_model"])
    summarize_attribution(result["gsim"])
    return result


def refresh_statement_lines(result):
    forms = result["statement_forms"]
    side = forms["complete_model"]
    side["exact_line_samples"] = complete_line_samples(FULL, complete_line_objects())
    summarize_attribution(side)
    summarize_attribution(forms["gsim"])
    forms["r09b_complete_model_exact_line_samples"] = historical_line_samples()
    return result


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
    if os.environ.get("R09B_SCALE_LINES_ONLY") == "1":
        result = refresh_statement_lines(json.loads(OUT.read_text()))
        OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        return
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
    if OUTPUT != HISTORICAL:
        result["statement_forms"] = statement_census()
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
