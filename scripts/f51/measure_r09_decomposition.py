#!/usr/bin/env python3
"""Separate static combination code size, measured visits, and fetch traffic."""

import csv
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "ptmp/firrtl-ingest"
ROUNDS = WORK / "F51/rounds"
R04 = ROUNDS / "R04/codex"
R07 = ROUNDS / "R07/codex"
R09 = ROUNDS / "R09"
MB = 1_000_000
CACHE_LINE_BYTES = 64


def read_json(path):
    return json.loads(path.read_text())


def split_product_change(old_count, old_size, new_count, new_size):
    """Average the two replacement orders so the interaction splits equally."""
    return {
        "count_contribution": (new_count - old_count) * (new_size + old_size) / 2,
        "size_contribution": (new_size - old_size) * (new_count + old_count) / 2,
    }


def static_symbols(layout, label, table_name):
    with (R04 / table_name).open(newline="") as source:
        lengths = [
            int(row["full_symbol_bytes"])
            for row in csv.DictReader(source, delimiter="\t")
            if row["kind"] == "combination"
        ]
    summary = layout[label]["static_nodes_by_kind"]["combination"]
    if len(lengths) != summary["linked_entry_symbols"] or sum(lengths) != summary["bytes"]:
        raise ValueError(f"R04 combination symbol data disagree for {label}")
    return {
        "linked_symbols": len(lengths),
        "symbol_mb": sum(lengths) / MB,
        "mean_symbol_bytes": sum(lengths) / len(lengths),
    }


def visits(cycles, total, total_bytes):
    return {
        "visits_per_cycle": total / cycles,
        "visit_weighted_symbol_mb_per_cycle": total_bytes / cycles / MB,
        "mean_symbol_bytes_per_visit": total_bytes / total,
    }


def main():
    layout = read_json(R04 / "layout.json")
    r07 = read_json(R07 / "summary.json")
    full = static_symbols(layout, "complete", "layout-complete-nodes.tsv")
    single = static_symbols(layout, "single_clock", "layout-single-clock-nodes.tsv")
    static_split = split_product_change(
        single["linked_symbols"], single["mean_symbol_bytes"],
        full["linked_symbols"], full["mean_symbol_bytes"],
    )
    static_delta_mb = full["symbol_mb"] - single["symbol_mb"]
    full_kinds = layout["complete"]["static_nodes_by_kind"]
    single_kinds = layout["single_clock"]["static_nodes_by_kind"]
    all_symbol_deltas = {
        kind: (full_kinds.get(kind, {}).get("bytes", 0) - single_kinds.get(kind, {}).get("bytes", 0)) / MB
        for kind in sorted(full_kinds.keys() | single_kinds.keys())
    }
    r04_combo = layout["complete"]["execution"]["by_kind"]["combination"]
    r07_combo = r07["kinds"]["combination"]
    full_r04 = visits(
        layout["complete"]["execution"]["guest_cycles"],
        r04_combo["whole_run_fires"], r04_combo["whole_run_visit_weighted_bytes"],
    )
    full_r07 = visits(r07["guest_cycles"], r07_combo["executed"], r07_combo["executed_bytes"])
    full_r07["repeat_visits_per_cycle"] = r07_combo["cycle_repeated"] / r07["guest_cycles"]
    full_r07["repeat_mb_per_cycle"] = r07_combo["cycle_repeated_bytes"] / r07["guest_cycles"] / MB
    full_r07["repeat_share_percent"] = 100 * r07_combo["cycle_repeated_bytes"] / r07_combo["executed_bytes"]
    full_r07["distinct_symbol_mb_per_cycle"] = r07_combo["cycle_unique_bytes"] / r07["guest_cycles"] / MB

    fetch = read_json(R04 / "fetch.json")["sides"]
    traffic = {
        label: data["outside_l2_by_class"]["combination"]["estimated_fills"]
        * CACHE_LINE_BYTES / data["guest_cycles"] / MB
        for label, data in fetch.items()
        if label in ("complete", "single-clock")
    }
    activation_files = {
        "complete": WORK / "F51/frontier/complete/model/activation-stats.json",
        "single_clock": WORK / "F49/frontier/single-clock/model/activation-stats.json",
    }
    activation = {label: read_json(path) for label, path in activation_files.items()}
    for label, data in activation.items():
        if data["compute_supernodes"] != sum(part["schedule_nodes"] for part in layout[label]["static_nodes_by_kind"].values()):
            raise ValueError(f"R04 schedule and current frontier counts disagree for {label}")

    result = {
        "r04_static_combination": {
            "complete": full,
            "single_clock": single,
            "full_minus_single_mb": static_delta_mb,
            "single_clock_inlined_untyped_nodes_excluded": single_kinds["supernode_body_untyped"]["source_inlined"],
            "symmetric_count_contribution_mb": static_split["count_contribution"] / MB,
            "symmetric_size_contribution_mb": static_split["size_contribution"] / MB,
            "symmetric_count_contribution_percent": static_split["count_contribution"] / MB / static_delta_mb * 100,
            "symmetric_size_contribution_percent": static_split["size_contribution"] / MB / static_delta_mb * 100,
        },
        "r04_full_minus_single_symbol_mb_by_kind": all_symbol_deltas,
        "r04_full_minus_single_symbol_mb_all_kinds": sum(all_symbol_deltas.values()),
        "frontier_activation_stats": activation,
        "execution": {
            "complete_r04": full_r04,
            "complete_r07": full_r07,
            "single_clock_r04": layout["single_clock"]["execution"],
        },
        "r04_combination_outside_l2_fetch_mb_per_cycle": traffic,
        "sources": [str(path.relative_to(ROOT)) for path in (
            R04 / "layout.json", R04 / "layout-complete-nodes.tsv", R04 / "layout-single-clock-nodes.tsv",
            R04 / "fetch.json", R07 / "summary.json", *activation_files.values(),
        )],
    }
    (R09 / "decomposition.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
