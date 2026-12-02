"""Count generated Compute sites weighted by frozen F47 supernode activity."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import subprocess


METHOD = re.compile(r"^.*GrhSIM_SimTop::([A-Za-z_]\w*)\(")
SUPERNODE = re.compile(r"^sn_(\d+)(?:_chunk\d+)?$")
SCALAR_DIRTY = re.compile(r"\bscalar_next_dirty_\[(\d+)\]\s*=")
BOUNDARY_STORE = re.compile(r"\bcompute_boundary_value\.[A-Za-z_][A-Za-z_0-9]*\s*=")
ACTIVATION_OR = re.compile(r"\bcompute_partition_pending_bits\[\d+\]\s*\|=")


def weighted_quantile(values, quantile):
    total = sum(weight for _, weight in values)
    if total <= 0:
        return None
    target = quantile * total
    cumulative = 0
    for value, weight in sorted(values):
        cumulative += weight
        if cumulative >= target:
            return value
    return max(value for value, _ in values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--executions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    executions = {}
    with args.executions.open(newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            if row["phase"] == "Compute":
                executions[int(row["supernode_id"])] = int(row["fires"])

    scalar_sites = defaultdict(Counter)
    publications = Counter()
    activations = Counter()
    command = ["rg", "--no-heading", "--color", "never", "--line-number", "--only-matching",
               "-g", "grhsim_SimTop_tu*.cpp",
               "-e", r"void GrhSIM_SimTop::[A-Za-z_]\w*\(",
               "-e", r"scalar_next_dirty_\[\d+\]\s*=",
               "-e", r"compute_boundary_value\.\w+\s*=",
               "-e", r"compute_partition_pending_bits\[\d+\]\s*\|=", str(args.model)]
    process = subprocess.Popen(command, text=True, stdout=subprocess.PIPE)
    current_file = None
    active_sn = None
    for record in process.stdout:
        path, _, match_text = record.rstrip("\n").partition(":")
        _, _, match_text = match_text.partition(":")
        if path != current_file:
            current_file = path
            active_sn = None
        match = METHOD.search(match_text)
        if match:
            node = SUPERNODE.fullmatch(match[1])
            active_sn = int(node[1]) if node else None
            continue
        if active_sn is None:
            continue
        dirty = SCALAR_DIRTY.search(match_text)
        if dirty:
            scalar_sites[active_sn][int(dirty[1])] += 1
        if BOUNDARY_STORE.search(match_text):
            publications[active_sn] += 1
        if ACTIVATION_OR.search(match_text):
            activations[active_sn] += 1
    if process.wait():
        raise subprocess.CalledProcessError(process.returncode, command)

    unknown = sorted((set(scalar_sites) | set(publications) | set(activations)) - executions.keys())
    if unknown:
        raise ValueError(f"Generated Compute supernodes have no frozen activity rows: {unknown[:10]}")

    multiplicities = Counter()
    grouped_sites = 0
    weighted_groups = Counter()
    weighted_sites = Counter()
    for sn, bytes_seen in scalar_sites.items():
        for site_count in bytes_seen.values():
            multiplicities[site_count] += 1
            grouped_sites += 1
            weight = executions[sn]
            weighted_groups[site_count] += weight
            weighted_sites[site_count] += site_count * weight

    def count_summary(counts):
        values = [(counts.get(sn, 0), weight) for sn, weight in executions.items() if weight > 0]
        total_weight = sum(weight for _, weight in values)
        return {
            "mean_per_supernode_execution": sum(value * weight for value, weight in values) / total_weight,
            "p50": weighted_quantile(values, 0.50),
            "p90": weighted_quantile(values, 0.90),
            "weighted_total": sum(value * weight for value, weight in values),
            "execution_weight": total_weight,
        }

    output = {
        "method": "Count source statements in each generated sn_N body and its chunk bodies, then weight by frozen Compute fires from supernode.tsv. Each listed fire is treated as one supernode execution.",
        "model": str(args.model),
        "execution_counts": str(args.executions),
        "compute_supernodes": len(executions),
        "scalar_dirty_byte_write_multiplicity": {
            "definition": "For each (supernode, scalar_next_dirty_ byte), number of distinct generated write statements. Histogram observations are per (supernode, byte) group.",
            "groups": grouped_sites,
            "histogram": [
                {"write_sites_per_supernode_byte": sites, "groups": multiplicities[sites],
                 "weighted_group_executions": weighted_groups[sites],
                 "weighted_write_sites": weighted_sites[sites],
                 "weighted_rmw_savings_vs_individual": weighted_sites[sites] - weighted_groups[sites]}
                for sites in sorted(multiplicities)
            ],
            "total_weighted_groups": sum(weighted_groups.values()),
            "total_weighted_write_sites": sum(weighted_sites.values()),
            "total_weighted_rmw_savings_vs_individual": sum(weighted_sites.values()) - sum(weighted_groups.values()),
        },
        "executed_sites_per_supernode_execution": {
            "boundary_publications": count_summary(publications),
            "successor_activation_ors": count_summary(activations),
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
