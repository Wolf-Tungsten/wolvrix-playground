#!/usr/bin/env python3
"""Compare two F56 graph structure reports using the GSIM baseline as reference."""

import argparse
import csv
import json
from pathlib import Path


XV_MEASURES = (
    "unique_values",
    "value_reader_supernode_pairs",
    "directed_supernode_pairs",
)
XV_CATEGORIES = (
    "state_read",
    "excluding_state_read",
    "including_state_read",
)


def read_report(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def read_modules(path):
    rows = {}
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        required = {"instance_path", "supernodes", "xv_including_state_read"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"{path}: expected fields {sorted(required)}")
        for row in reader:
            name = row["instance_path"]
            if name in rows:
                raise ValueError(f"{path}: duplicate module instance {name}")
            rows[name] = (int(row["supernodes"]), int(row["xv_including_state_read"]))
    return rows


def get_metric(report, components):
    value = report
    for component in components:
        if not isinstance(value, dict):
            return None
        value = value.get(component)
    return value


def markdown_table(columns, rows):
    yield "| " + " | ".join(columns) + " |"
    yield "| " + " | ".join("---" if index == 0 else "---:" for index in range(len(columns))) + " |"
    for row in rows:
        yield "| " + " | ".join(str(value) for value in row) + " |"


def format_count(value):
    return "—" if value is None else f"{value:,}"


def metric_row(label, gsim, grhsim):
    if gsim is None or grhsim is None:
        return label, format_count(gsim), format_count(grhsim), "—", "—"
    difference = grhsim - gsim
    relative = f"{abs(difference) / gsim:.2%}" if gsim else ("0.00%" if not difference else "—")
    return label, f"{gsim:,}", f"{grhsim:,}", f"{difference:+,}", relative


def summary_rows(gsim, grhsim):
    paths = [("SN", ("sn", "main"))]
    for measure in XV_MEASURES:
        for category in XV_CATEGORIES:
            paths.append((f"XV {measure}.{category}", ("xv", measure, category)))
    for field in ("total_nodes", "singleton_supernodes", "supernodes_with_write", "supernodes_with_special"):
        paths.append((f"members.{field}", ("members", field)))
    return [metric_row(label, get_metric(gsim, path), get_metric(grhsim, path)) for label, path in paths]


def module_rows(gsim, grhsim):
    rows = []
    for name in gsim.keys() | grhsim.keys():
        gsim_sn, gsim_xv = gsim.get(name, (0, 0))
        grhsim_sn, grhsim_xv = grhsim.get(name, (0, 0))
        rows.append((name, gsim_sn, grhsim_sn, grhsim_sn - gsim_sn,
                     gsim_xv, grhsim_xv, grhsim_xv - gsim_xv))
    return sorted(rows, key=lambda row: (-row[3], row[0]))


def compare(args):
    gsim = read_report(args.gsim)
    grhsim = read_report(args.grhsim)
    if gsim["top"] != grhsim["top"]:
        raise ValueError(f"Top mismatch: GSIM={gsim['top']}, GRHSIM={grhsim['top']}")
    for field in ("prefix_depth", "retained_instance"):
        if gsim["modules"][field] != grhsim["modules"][field]:
            raise ValueError(f"Module aggregation mismatch for {field}: "
                             f"GSIM={gsim['modules'][field]}, GRHSIM={grhsim['modules'][field]}")
    gsim_modules = read_modules(args.gsim_modules or args.gsim.with_name(args.gsim.name.replace("structure-", "modules-")).with_suffix(".tsv"))
    grhsim_modules = read_modules(args.grhsim_modules or args.grhsim.with_name(args.grhsim.name.replace("structure-", "modules-")).with_suffix(".tsv"))

    lines = [
        f"# {gsim['top']} graph structure comparison",
        "",
        f"GSIM `{args.gsim}` · GRHSIM `{args.grhsim}`",
        "",
        f"Module prefix depth {gsim['modules']['prefix_depth']}, "
        f"retained instance `{gsim['modules']['retained_instance'] or 'none'}`.",
        "",
        "Δ = GRHSIM − GSIM, relative gap = |Δ| / GSIM. XV uses the union of state and ordinary data reads.",
    ]
    if gsim.get("input_sha256") != grhsim.get("input_sha256"):
        lines.extend(("", f"Input SHA-256 differs (GSIM `{gsim.get('input_sha256')}`, "
                      f"GRHSIM `{grhsim.get('input_sha256')}`)."))
    lines.extend(("", "## Whole graph", ""))
    lines.extend(markdown_table(("Metric", "GSIM", "GRHSIM", "Δ", "Relative gap"), summary_rows(gsim, grhsim)))
    lines.extend(("", "## Module instances", "", "Absent instance rows contribute zero; sorted by descending SN Δ.", ""))
    rows = module_rows(gsim_modules, grhsim_modules)
    if args.limit is not None:
        rows = rows[:args.limit]
    lines.extend(markdown_table(("Instance", "GSIM SN", "GRHSIM SN", "Δ SN", "GSIM XV", "GRHSIM XV", "Δ XV"),
                                ((row[0], *(f"{value:+,}" if index in (3, 6) else f"{value:,}"
                                            for index, value in enumerate(row[1:], 1))) for row in rows)))
    result = "\n".join(lines) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_name(args.output.name + ".partial")
        temporary.write_text(result, encoding="utf-8")
        temporary.replace(args.output)
    else:
        print(result, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gsim", type=Path, required=True)
    parser.add_argument("--grhsim", type=Path, required=True)
    parser.add_argument("--gsim-modules", type=Path)
    parser.add_argument("--grhsim-modules", type=Path)
    parser.add_argument("--output", type=Path, help="Write Markdown comparison to this path")
    parser.add_argument("--limit", type=int, help="Show only the first N sorted module rows")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be nonnegative")
    compare(args)


if __name__ == "__main__":
    main()
