"""Measure Compute SuperNode membership on a stable GSIM Node cohort."""

import argparse
from array import array
from collections import Counter, defaultdict
from contextlib import ExitStack
import json
from pathlib import Path

from compare_f38_partition_traces import ABSENT, STAGES, Trace, fields, get, ids, match_nodes, put, validate_inputs


def match(wolvrix_path, gsim_path):
    with ExitStack() as stack:
        wolvrix = Trace(stack.enter_context(wolvrix_path.open("rb")), "wolvrix")
        gsim = Trace(stack.enter_context(gsim_path.open("rb")), "gsim")
        digest = validate_inputs(wolvrix, gsim, wolvrix_path.with_name("wolvrix-input.json"))
        wolvrix_ids, gsim_ids, exact = match_nodes(wolvrix, gsim)
        summary = {
            "matched_nodes": len(gsim_ids),
            "matched_by_unique_names": exact,
            "wolvrix_entry_nodes": wolvrix.nodes,
            "gsim_entry_nodes": gsim.nodes,
            "wolvrix_revision": wolvrix.revision,
            "gsim_revision": gsim.revision,
            "partition_configuration": [field.decode() for field in gsim.config],
        }
    return digest, summary, wolvrix_ids, gsim_ids


def local_matches(local_ids, gsim_ids, cohort_matches):
    matches = array("i")
    for local, gsim in zip(local_ids, gsim_ids, strict=True):
        index = get(cohort_matches, gsim)
        if index != ABSENT:
            put(matches, local, index)
    return matches


def snapshots(path, matches, cohort_size):
    group_prefix = b"super\t"
    current = ABSENT
    members = None
    groups = 0
    with path.open("rb") as stream:
        for line in stream:
            if not line.startswith(group_prefix):
                continue
            _, name, ordinal, group, _, nodes = fields(line, 5)
            if name not in STAGES:
                continue
            stage = STAGES.index(name)
            if stage != current:
                if members is not None:
                    yield STAGES[current], groups, members
                if stage != current + 1:
                    raise ValueError(f"{path}: unexpected membership snapshot {STAGES[stage].decode()}")
                current = stage
                members = array("i", [ABSENT]) * cohort_size
                groups = 0
            if int(ordinal) != groups:
                raise ValueError(f"{path}: out-of-order members at {STAGES[stage].decode()}")
            group = int(group)
            groups += 1
            for node in ids(nodes):
                index = get(matches, node)
                if index == ABSENT:
                    continue
                if members[index] != ABSENT:
                    raise ValueError(f"{path}: repeated cohort member {node} at {STAGES[stage].decode()}")
                members[index] = group
    if current != len(STAGES) - 1:
        raise ValueError(f"{path}: missing final membership snapshot")
    yield STAGES[current], groups, members


def pairs(count):
    return count * (count - 1) // 2


def summarize(gsim_count, gsim, wolvrix_count, wolvrix, sample_limit):
    if ABSENT in gsim or ABSENT in wolvrix:
        raise ValueError("Cohort member missing from a partition snapshot")
    cells = Counter(zip(gsim, wolvrix, strict=True))
    gsim_sizes = Counter(gsim)
    wolvrix_sizes = Counter(wolvrix)
    gsim_blocks = Counter()
    wolvrix_blocks = Counter()
    gsim_shared_pairs = Counter()
    shared_pairs = 0
    for (g, w), count in cells.items():
        gsim_blocks[g] += 1
        wolvrix_blocks[w] += 1
        shared = pairs(count)
        shared_pairs += shared
        if sample_limit:
            gsim_shared_pairs[g] += shared
    gsim_divided = {group for group, count in gsim_blocks.items() if count > 1}
    wolvrix_combined = {group for group, count in wolvrix_blocks.items() if count > 1}
    summary = {
        "gsim_supernodes": gsim_count,
        "wolvrix_supernodes": wolvrix_count,
        "gsim_groups_without_cohort_members": gsim_count - len(gsim_sizes),
        "wolvrix_groups_without_cohort_members": wolvrix_count - len(wolvrix_sizes),
        "nonempty_intersections": len(cells),
        "split_gsim_groups": len(gsim_divided),
        "combined_wolvrix_groups": len(wolvrix_combined),
        "cohort_nodes_in_split_gsim_groups": sum(gsim_sizes[group] for group in gsim_divided),
        "cohort_nodes_in_combined_wolvrix_groups": sum(wolvrix_sizes[group] for group in wolvrix_combined),
        "extra_blocks_split_from_gsim_groups": len(cells) - len(gsim_sizes),
        "extra_blocks_combined_by_wolvrix_groups": len(cells) - len(wolvrix_sizes),
        "cohort_pairs_grouped_in_both_engines": shared_pairs,
        "cohort_pairs_separated_in_wolvrix": sum(map(pairs, gsim_sizes.values())) - shared_pairs,
        "cohort_pairs_combined_in_wolvrix": sum(map(pairs, wolvrix_sizes.values())) - shared_pairs,
    }
    if sample_limit:
        sample_scores = {group: pairs(gsim_sizes[group]) - gsim_shared_pairs[group] for group in gsim_divided}
        selected = sorted(sample_scores, key=lambda group: (-sample_scores[group], group))[:sample_limit]
        summary["split_samples"] = [
            {"gsim_supernode": group, "separated_pairs": sample_scores[group], "cohort_members": gsim_sizes[group],
             "wolvrix_supernodes": {}} for group in selected
        ]
        blocks = {sample["gsim_supernode"]: sample["wolvrix_supernodes"] for sample in summary["split_samples"]}
        for index, (g, w) in enumerate(zip(gsim, wolvrix, strict=True)):
            if g in blocks:
                blocks[g].setdefault(w, []).append(index)
    return summary


def membership_changes(gsim, baseline, candidate, baseline_summary, candidate_summary):
    intersections = Counter(zip(gsim, baseline, candidate, strict=True))
    shared_pairs = sum(map(pairs, intersections.values()))
    wolvrix_intersections = Counter()
    for (_, before, after), count in intersections.items():
        wolvrix_intersections[before, after] += count
    combined_pairs = sum(map(pairs, wolvrix_intersections.values())) - shared_pairs
    return {
        "cohort_pairs_reunited_in_wolvrix": candidate_summary["cohort_pairs_grouped_in_both_engines"] - shared_pairs,
        "cohort_pairs_newly_separated_in_wolvrix": baseline_summary["cohort_pairs_grouped_in_both_engines"] - shared_pairs,
        "cohort_pairs_no_longer_combined_in_wolvrix": baseline_summary["cohort_pairs_combined_in_wolvrix"] - combined_pairs,
        "cohort_pairs_newly_combined_in_wolvrix": candidate_summary["cohort_pairs_combined_in_wolvrix"] - combined_pairs,
    }


def sample_names(path, selected):
    names = defaultdict(list)
    with path.open("rb") as stream:
        for line in stream:
            if line.startswith(b"super\tentry\t"):
                break
            if line.startswith(b"semantic\t"):
                _, node, _, name = fields(line, 3)
                node = int(node)
                if node in selected and name:
                    names[node].append(name.decode())
    return names


def identify_samples(summary, gsim_path, gsim_ids, wolvrix_ids):
    samples = summary.get("split_samples", [])
    selected = {index for sample in samples for block in sample["wolvrix_supernodes"].values() for index in block}
    if not selected:
        return
    names = sample_names(gsim_path, {gsim_ids[index] for index in selected})
    for sample in samples:
        for block in sample["wolvrix_supernodes"].values():
            block[:] = [
                {"gsim_node": gsim_ids[index], "wolvrix_node": wolvrix_ids[index], "names": names[gsim_ids[index]]}
                for index in block
            ]


def pairing_changes(gsim_path, cohort_matches, sides):
    changes = []
    for _, _, wolvrix_ids, gsim_ids in sides:
        changes.append({gsim: local for local, gsim in zip(wolvrix_ids, gsim_ids, strict=True)
                        if get(cohort_matches, gsim) == ABSENT})
    names = sample_names(gsim_path, set(changes[0]) | changes[1].keys()) if any(changes) else {}
    return {
        category: [{"gsim_node": gsim, "wolvrix_node": local, "names": names[gsim]}
                   for gsim, local in sorted(nodes.items())]
        for category, nodes in zip(("lost", "recovered"), changes, strict=True)
    }


def census(baseline_path, gsim_path, candidate_path, samples):
    digest, baseline, baseline_ids, baseline_gsim = match(baseline_path, gsim_path)
    sides = [(baseline, baseline_path, baseline_ids, baseline_gsim)]
    if candidate_path is not None:
        candidate_digest, candidate, candidate_ids, candidate_gsim = match(candidate_path, gsim_path)
        if candidate_digest != digest:
            raise ValueError("Input changed between the baseline and candidate")
        sides.append((candidate, candidate_path, candidate_ids, candidate_gsim))
    cohort = baseline_gsim
    if candidate_path is not None:
        candidate_nodes = set(candidate_gsim)
        cohort = array("i", (node for node in baseline_gsim if node in candidate_nodes))
        del candidate_nodes
    gsim_matches = array("i")
    for index, node in enumerate(cohort):
        put(gsim_matches, node, index)
    streams = [snapshots(gsim_path, gsim_matches, len(cohort))]
    for summary, path, local_ids, gsim_ids in sides:
        summary["stages"] = {}
        summary["matched_nodes_outside_cohort"] = len(gsim_ids) - len(cohort)
        matches = local_matches(local_ids, gsim_ids, gsim_matches)
        streams.append(snapshots(path, matches, len(cohort)))
    changes = {}
    for gsim_snapshot, *wolvrix_snapshots in zip(*streams, strict=True):
        stage, gsim_count, gsim = gsim_snapshot
        stage_name = stage.decode()
        for (summary, _, _, _), (wolvrix_stage, wolvrix_count, wolvrix) in zip(sides, wolvrix_snapshots, strict=True):
            if wolvrix_stage != stage:
                raise ValueError("Mismatched snapshot stages")
            sample_limit = samples if stage == STAGES[-1] else 0
            summary["stages"][stage_name] = summarize(gsim_count, gsim, wolvrix_count, wolvrix, sample_limit)
        if candidate_path is not None:
            changes[stage_name] = membership_changes(
                gsim, wolvrix_snapshots[0][2], wolvrix_snapshots[1][2],
                baseline["stages"][stage_name], candidate["stages"][stage_name],
            )
    for summary, _, local_ids, gsim_ids in sides:
        projected = array("i", [ABSENT]) * len(cohort)
        for local, gsim in zip(local_ids, gsim_ids, strict=True):
            index = get(gsim_matches, gsim)
            if index != ABSENT:
                projected[index] = local
        identify_samples(summary["stages"][STAGES[-1].decode()], gsim_path, cohort, projected)
    report = {"input_sha256": digest, "cohort_nodes": len(cohort), "baseline": baseline}
    if candidate_path is not None:
        report["candidate"] = candidate
        report["membership_changes"] = changes
        report["pairing_changes"] = pairing_changes(gsim_path, gsim_matches, sides)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--gsim", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.samples < 0:
        parser.error("--samples must be nonnegative")
    result = census(args.baseline, args.gsim, args.candidate, args.samples)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
