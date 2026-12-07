"""Relate frozen R57/R58 attribution to cycles and CPI across designs."""

import csv
import json
from pathlib import Path
import sys

import numpy as np


OVERHEAD = ("dispatch", "call", "boundary", "activity", "state_guard")
CORE_PURPOSES = (*OVERHEAD, "operation", "persistent_load", "state_write", "array_memory")
THRESHOLD = 0.0005


def read_table(path, key):
    with path.open(newline="") as stream:
        return {row[key]: row for row in csv.DictReader(stream, delimiter="\t")}


def write_table(path, rows):
    if rows:
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)


def ratio(numerator, denominator):
    return numerator / denominator if denominator else float("nan")


def shapes(table, statements, view):
    results = {}
    for name, row in table.items():
        if name.startswith(("<", "[")):
            continue
        instructions = float(row[f"total_{view}_instructions_per_cycle"])
        cycles = float(row[f"total_{view}_cpu_cycles_per_cycle"])
        static_i = float(row[f"total_{view}_static_instructions"])
        static_b = float(row[f"total_{view}_static_bytes"])
        active = ratio(instructions, static_i)
        purpose = {key.split(f"_{view}_")[0]: float(value) for key, value in row.items()
                   if key.endswith(f"_{view}_instructions_per_cycle") and not key.startswith("total_")}
        results[name] = {
            "name": name, "instructions": instructions, "cycles": cycles,
            "CPI": ratio(cycles, instructions), "static_bytes": static_b, "activity": active,
            "static_instructions_per_statement": ratio(static_i, int(row[statements])),
            "activity_weighted_bytes": static_b * active,
            "overhead_share": ratio(sum(purpose[part] for part in OVERHEAD), instructions),
            "non_operation_share": ratio(instructions - purpose["operation"], instructions),
            "call_share": ratio(purpose["call"], instructions),
            "dispatch_share": ratio(purpose["dispatch"], instructions),
            "call_dispatch_share": ratio(purpose["call"] + purpose["dispatch"], instructions),
            "overhead_instructions": sum(purpose[part] for part in OVERHEAD),
            **{f"I_{key}": value for key, value in purpose.items()},
            **{f"C_{key}": float(row[f"{key}_{view}_cpu_cycles_per_cycle"]) for key in purpose},
        }
    return results


def ranks(values):
    """Average ranks for exact ties."""
    order = np.argsort(values)
    ordered = values[order]
    starts = np.r_[0, np.flatnonzero(ordered[1:] != ordered[:-1]) + 1]
    ends = np.r_[starts[1:], len(values)]
    result = np.empty(len(values))
    result[order] = np.repeat((starts + ends - 1) / 2.0, ends - starts)
    return result


def correlations(rows, outcome, predictors, group):
    stats = []
    for feature in predictors:
        pairs = [(r[feature], r[outcome]) for r in rows
                 if np.isfinite(r[feature]) and np.isfinite(r[outcome])]
        pearson = spearman = float("nan")
        if len(pairs) > 2:
            x, y = np.array(pairs).T
            if np.ptp(x) and np.ptp(y):
                pearson = np.corrcoef(x, y)[0, 1]
                spearman = np.corrcoef(ranks(x), ranks(y))[0, 1]
        stats.append({"group": group, "outcome": outcome, "predictor": feature, "n": len(x),
                      "pearson": pearson, "spearman": spearman})
    return stats


def coefficient_fit(x, y, intercept=False):
    scale = np.linalg.norm(x, axis=0)
    active = scale > 0
    design = x[:, active] / scale[active]
    if intercept:
        design = np.column_stack((design, np.ones(len(x))))
    coefficients, _, rank, sv = np.linalg.lstsq(design, y, rcond=None)
    slopes = np.zeros(x.shape[1])
    slopes[active] = coefficients[:active.sum()] / scale[active]
    return slopes, design @ coefficients, rank, sv[0] / sv[-1]


def r_squared(y, predicted):
    return 1 - np.sum((y - predicted) ** 2) / np.sum((y - np.mean(y)) ** 2)


def regress(rows, group):
    # Keep the report's nine native model purposes. Sparse residual purpose columns
    # are pooled so that an isolated sample cannot determine its own coefficient.
    residual = tuple(key[2:] for key in rows[0] if key.startswith("I_") and key[2:] not in CORE_PURPOSES)
    purposes = (*CORE_PURPOSES, "residual")
    x = np.array([[*(r[f"I_{key}"] for key in CORE_PURPOSES),
                   sum(r[f"I_{key}"] for key in residual)] for r in rows])
    y = np.array([r["cycles"] for r in rows])
    coefficients, predicted, rank, condition = coefficient_fit(x, y)
    with_intercept, intercept_prediction, _, _ = coefficient_fit(x, y, True)
    loo_prediction = np.empty(len(rows))
    loo_coefficients = []
    for i in range(len(rows)):
        keep = np.arange(len(rows)) != i
        fold, _, _, _ = coefficient_fit(x[keep], y[keep])
        loo_prediction[i] = x[i] @ fold
        loo_coefficients.append(fold)
    loo_coefficients = np.array(loo_coefficients)
    top = np.argsort(y)[-3:]
    reduced = ~np.isin(np.arange(len(rows)), top)
    _, reduced_predict, _, _ = coefficient_fit(x[reduced], y[reduced])
    attributed = np.array([[*(r[f"C_{key}"] for key in CORE_PURPOSES),
                            sum(r[f"C_{key}"] for key in residual)] for r in rows])
    cycles_by_purpose = attributed.sum(axis=0)
    totals = x.sum(axis=0)
    aggregate_costs = np.divide(cycles_by_purpose, totals, out=np.zeros_like(totals), where=totals > 0)
    coefficients_table = []
    for i, purpose in enumerate(purposes):
        instructions = x[:, i]
        cycles = attributed[:, i]
        slope = ratio(instructions @ cycles, instructions @ instructions)
        coefficients_table.append({
            "group": group, "purpose": purpose, "coefficient": coefficients[i] if totals[i] else "",
            "intercept_fit_coefficient": with_intercept[i] if totals[i] else "",
            "loo_low": min(loo_coefficients[:, i]) if totals[i] else "",
            "loo_high": max(loo_coefficients[:, i]) if totals[i] else "",
            "attributed_cycles_per_instruction": aggregate_costs[i] if totals[i] else "",
            "attributed_fit_slope": slope if totals[i] else "",
            "attributed_fit_r2": r_squared(cycles, slope * instructions) if totals[i] and np.ptp(cycles) else "",
            "instruction_support_rows": np.count_nonzero(instructions), "instructions": totals[i],
            "cycles_attributed": cycles_by_purpose[i],
        })
    summary = {
        "group": group, "n": len(rows), "rank": int(rank), "condition_number": condition,
        "r2": r_squared(y, predicted), "r2_loo": r_squared(y, loo_prediction),
        "r2_with_intercept": r_squared(y, intercept_prediction),
        "r2_total_instructions_only": r_squared(y, coefficient_fit(x.sum(axis=1, keepdims=True), y)[1]),
        "r2_attributed_costs": r_squared(y, x @ aggregate_costs),
        "r2_exclude_top_3_cycles": r_squared(y[reduced], reduced_predict),
    }
    for i, row in enumerate(rows):
        row["cycle_fit_residual"] = y[i] - predicted[i]
        row["cycle_loo_residual"] = y[i] - loo_prediction[i]
    return coefficients_table, summary


CPI_PREDICTORS = ("overhead_share", "non_operation_share", "activity_weighted_bytes",
                  "static_bytes", "static_instructions_per_statement", "activity",
                  "call_share", "dispatch_share", "call_dispatch_share")


def gap_rows(rows, comparisons, view):
    result = []
    for base in rows:
        peer = comparisons.get(base["name"], {})
        fields = ("instructions_per_cycle", "cpu_cycles_per_cycle", "cpi")
        if not all(peer.get(f"{view}_gsim_{field_name}") for field_name in fields):
            continue
        gsim_i, gsim_c, gsim_cpi = (float(peer[f"{view}_gsim_{field_name}"]) for field_name in fields)
        if not (gsim_i > 0 and gsim_c > 0 and base["instructions"] > 0):
            continue
        assert np.isclose(base["cycles"], float(peer[f"{view}_wolvrix_cpu_cycles_per_cycle"]))
        result.append({
            **base, "gsim_instructions": gsim_i, "gsim_cycles": gsim_c, "gsim_cpi": gsim_cpi,
            "extra_cycles": base["cycles"] - gsim_c,
            "cycle_ratio": base["cycles"] / gsim_c,
            "extra_instructions": base["instructions"] - gsim_i,
            "instruction_ratio": base["instructions"] / gsim_i,
            "cpi_difference": base["CPI"] - gsim_cpi,
            "cpi_ratio": base["CPI"] / gsim_cpi,
            "excess_instructions_term": (base["instructions"] - gsim_i) * (base["CPI"] + gsim_cpi) / 2,
            "excess_cpi_term": (base["CPI"] - gsim_cpi) * (base["instructions"] + gsim_i) / 2,
        })
    return result


def gap_summary(group, rows):
    return {"group": group, "n": len(rows), **{
        key: sum(row[key] for row in rows) for key in ("extra_cycles", "gsim_cycles",
            "excess_instructions_term", "excess_cpi_term")}}


def main(rounds):
    tables = rounds / "R57" / "tables"
    comparisons = rounds / "R58" / "tables"
    out = rounds / "R63"
    totals = json.loads((comparisons / "comparison-summary.json").read_text())
    peers = read_table(comparisons / "subsystems.tsv", "name")
    shape_table = read_table(tables / "shape.tsv", "module")
    coefficients, fits, cpi, gaps, gap_summaries, cpi_quantiles = [], [], [], [], [], []
    for scope, path, key, statements in (
        ("module", "modules.tsv", "module", "fir_statements"),
        ("subsystem", "subsystems.tsv", "instance_path", "instantiated_fir_statements"),
    ):
        raw = read_table(tables / path, key)
        for view in ("primary", "split"):
            all_shapes = shapes(raw, statements, view)
            if scope == "module":
                for name, row in all_shapes.items():
                    recorded = shape_table.get(name, {}).get(f"overhead_instruction_fraction_{view}")
                    if recorded and recorded != "None":
                        assert np.isclose(float(recorded), row["overhead_share"])
            for threshold in ("cycles", "instructions", "either"):
                group = f"{scope}-{view}-{threshold}"
                rows = [r.copy() for r in all_shapes.values() if
                        (r["cycles"] >= totals["wolvrix"]["cpu_cycles_per_cycle"] * THRESHOLD
                         and threshold != "instructions") or
                        (r["instructions"] >= totals["wolvrix"]["instructions_per_cycle"] * THRESHOLD
                         and threshold != "cycles")]
                rows.sort(key=lambda r: -r["cycles"])
                cpi.extend(correlations(rows, "CPI", CPI_PREDICTORS, group))
                if threshold != "cycles":
                    continue
                values = [r["CPI"] for r in rows if np.isfinite(r["CPI"])]
                quantiles = np.quantile(values, [0, 0.25, 0.5, 0.75, 1])
                cpi_quantiles.append(dict(zip(("group", "n", "min", "q1", "median", "q3", "max"),
                                              (group, len(values), *quantiles))))
                fitted, summary = regress(rows, group)
                coefficients.extend(fitted)
                fits.append({**summary,
                             "whole_cycle_share": sum(r["cycles"] for r in rows) /
                             totals["wolvrix"]["cpu_cycles_per_cycle"],
                             "whole_instruction_share": sum(r["instructions"] for r in rows) /
                             totals["wolvrix"]["instructions_per_cycle"]})
                write_table(out / f"{group}.tsv", rows)
                if scope == "subsystem":
                    joined = gap_rows(rows, peers, view)
                    write_table(out / f"{group}-gsim.tsv", joined)
                    gap_summaries.append(gap_summary(group, joined))
                    predictors = (*CPI_PREDICTORS, "instructions", "overhead_instructions", "I_dispatch", "I_call",
                                  "I_boundary", "I_activity", "I_state_guard", "I_operation",
                                  "extra_instructions", "instruction_ratio", "cpi_difference", "cpi_ratio")
                    for outcome in ("extra_cycles", "cycle_ratio"):
                        gaps.extend(correlations(joined, outcome, predictors, group))
                        gaps.extend(correlations(joined[3:], outcome, predictors, group + "-exclude-top3"))
    wolvrix, gsim = (totals[k] for k in ("wolvrix", "gsim"))
    wi, gi = (m["instructions_per_cycle"] for m in (wolvrix, gsim))
    wp, gp = (m["cpi"] for m in (wolvrix, gsim))
    gap_summaries.append({
        "group": "whole-model", "n": 1,
        "extra_cycles": wolvrix["cpu_cycles_per_cycle"] - gsim["cpu_cycles_per_cycle"],
        "gsim_cycles": gsim["cpu_cycles_per_cycle"],
        "excess_instructions_term": (wi - gi) * (wp + gp) / 2,
        "excess_cpi_term": (wp - gp) * (wi + gi) / 2,
    })
    for summary in gap_summaries:
        assert np.isclose(summary["extra_cycles"],
                          summary["excess_instructions_term"] + summary["excess_cpi_term"])
    write_table(out / "purpose-coefficients.tsv", coefficients)
    write_table(out / "cycle-fits.tsv", fits)
    write_table(out / "cpi-correlations.tsv", cpi)
    write_table(out / "cpi-quantiles.tsv", cpi_quantiles)
    write_table(out / "gsim-gap-correlations.tsv", gaps)
    write_table(out / "gsim-gap-sums.tsv", gap_summaries)
    print("Completed", len(fits), "fits,", len(cpi), "CPI correlation pairs and", len(gaps), "gap pairs")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
