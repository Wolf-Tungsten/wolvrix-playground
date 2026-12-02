"""Measure shape sharing on the F48 R09 frontier and frozen F47 activity."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
import csv
from functools import partial
import json
import os
from pathlib import Path
import re
from time import monotonic

from isomorphism_cpp import canonicalize, canonicalize_node, header_fields, read_source
from isomorphism_layout import describe_layout, read_layout
from isomorphism_weights import load_activity, load_symbols, measure_code_bytes


ROOT = Path(__file__).resolve().parents[2]
F47 = Path("ptmp/firrtl-ingest/F47/tuning/tiered-work")
F48 = Path("ptmp/firrtl-ingest/F48")
LEVELS = ("L1", "L2")
THRESHOLDS = (2, 4, 16, 64)
CHUNK_CALL = re.compile(r"sn_\d+_chunk\d+\(")


def scan_source(path, types, batches):
    records = []
    for ordinal, chunk, entries in read_source(path, batches):
        start = entries[0][0] if entries else 0
        if chunk is not None or any(CHUNK_CALL.match(line) for _, line in entries):
            records.append((ordinal, chunk, None, path, start, entries))
        else:
            shapes = canonicalize(entries, types, frame=f"chunkFrame_sn_{ordinal}", chunk_calls=True)
            records.append((ordinal, chunk, summarize_shapes(shapes), path, start, None))
    return records


def initialize_scan(types, batches):
    global SCAN_TYPES, SCAN_BATCHES
    SCAN_TYPES, SCAN_BATCHES = types, batches


def scan_worker(path):
    return scan_source(path, SCAN_TYPES, SCAN_BATCHES)


def scan_model(paths, types, batches, jobs):
    bodies = defaultdict(dict)
    pool = ProcessPoolExecutor(jobs, initializer=initialize_scan, initargs=(types, batches)) if jobs > 1 else nullcontext()
    with pool as executor:
        results = (executor.map(scan_worker, paths) if executor else
                   map(partial(scan_source, types=types, batches=batches), paths))
        for index, (path, records) in enumerate(zip(paths, results), 1):
            for ordinal, chunk, summary, path, start, entries in records:
                if chunk in bodies[ordinal]:
                    raise ValueError(f"Duplicate supernode body {ordinal} chunk {chunk}")
                bodies[ordinal][chunk] = (summary, entries, path, start)
            if index % 32 == 0:
                print(f"Scanned {index}/{len(paths)} translation units", flush=True)
    return bodies


def summarize_shapes(shapes):
    return (tuple(shape.digest for shape in shapes), shapes[0].statements,
            shapes[0].unknown)


def combine_parts(bodies, types):
    summaries, locations = {}, {}
    for ordinal, parts in bodies.items():
        order = sorted(parts, key=lambda chunk: -1 if chunk is None else chunk)
        if not order or order[0] is not None:
            raise ValueError(f"Chunk without entry for {ordinal}")
        locations[ordinal] = {chunk: (parts[chunk][2], parts[chunk][3]) for chunk in order}
        if len(order) == 1:
            summary = parts[None][0]
            if summary is None:
                raise ValueError(f"Entry declares a chunk that is absent for {ordinal}")
            summaries[ordinal] = summary
        else:
            if any(parts[chunk][1] is None for chunk in order):
                raise ValueError(f"Chunked entry was not retained for {ordinal}")
            summaries[ordinal] = summarize_shapes(canonicalize_node(
                [(chunk, parts[chunk][1]) for chunk in order], types, ordinal))
    return summaries, locations


def group_bodies(summaries):
    classes = {level: defaultdict(list) for level in LEVELS}
    statements, gaps = {}, {}
    for ordinal, (digests, count, unknown) in summaries.items():
        statements[ordinal] = count
        if unknown:
            gaps[ordinal] = unknown
            continue
        for index, level in enumerate(LEVELS):
            classes[level][digests[index]].append(ordinal)
    return classes, statements, gaps


def population(members, statements, executions):
    return {
        "nodes": len(members),
        "statements": sum(statements[ordinal] for ordinal in members),
        "weighted_statements": sum(statements[ordinal] * executions[ordinal] for ordinal in members),
    }


def coverage(groups, statements, executions, minimum):
    denominator = population([ordinal for ordinal in statements if statements[ordinal] >= minimum],
                             statements, executions)
    qualified = [[ordinal for ordinal in group if statements[ordinal] >= minimum] for group in groups]
    qualified = [group for group in qualified if group]
    by_size = Counter(map(len, qualified))
    thresholds = {}
    for threshold in THRESHOLDS:
        members = [ordinal for group in qualified if len(group) >= threshold for ordinal in group]
        numerator = population(members, statements, executions)
        thresholds[threshold] = {
            "counts": numerator,
            "shares": {key: numerator[key] / denominator[key] for key in denominator},
        }
    return {"population": denominator, "classes": len(qualified),
            "class_size_distribution": dict(sorted(by_size.items())), "thresholds": thresholds}


def top_classes(classes, statements, executions, min_members):
    def key(group):
        return (-sum(executions[ordinal] * statements[ordinal] for ordinal in group), min(group))
    return {level: sorted((sorted(group) for group in groups.values() if len(group) >= min_members), key=key)[:20]
            for level, groups in classes.items()}


def operand_examples(operands, symbols):
    ranked = []
    for operand in operands:
        label = symbols.get(operand.key[:2])
        if label and "$" in label:
            ranked.append(label.replace("$", "."))
        elif operand.key[0] in {"next_state", "committed_state_value", "compute_boundary_value"}:
            name = operand.key[1]
            if name.startswith(("op_cpu_", "val_cpu_")):
                ranked.append(name)
    return list(dict.fromkeys(ranked))[:4]


def describe_top(top, bodies, types, batches, symbols, layout, manifest, statements, executions):
    wanted = {ordinal for groups in top.values() for group in groups for ordinal in group}
    by_path = defaultdict(set)
    for ordinal in wanted:
        for path, _ in bodies[ordinal].values():
            by_path[path].add(ordinal)
    parts = defaultdict(dict)
    for path, ordinals in by_path.items():
        for ordinal, chunk, entries in read_source(path, batches):
            if ordinal not in ordinals:
                continue
            parts[ordinal][chunk] = entries
    operands = {}
    for ordinal, members in parts.items():
        order = sorted(members, key=lambda chunk: -1 if chunk is None else chunk)
        operands[ordinal] = tuple(shape.operands for shape in canonicalize_node(
            [(chunk, members[chunk]) for chunk in order], types, ordinal))
    result = {}
    for index, (level, groups) in enumerate(top.items()):
        result[level] = []
        for rank, group in enumerate(groups, 1):
            rows = [operands[ordinal][index] for ordinal in group]
            if len({len(row) for row in rows}) != 1:
                raise ValueError(f"Operand count mismatch in class {level}/{rank}")
            counts = population(group, statements, executions)
            examples = [{
                "ordinal": ordinal, "partition": manifest[ordinal]["partition"],
                "hierarchical_operands": operand_examples(row, symbols),
                "source": f"{bodies[ordinal][None][0].name}:{bodies[ordinal][None][1]}",
            } for ordinal, row in list(zip(group, rows))[:3]]
            result[level].append({
                "rank": rank, "ordinals": group, "size": counts["nodes"],
                "statements_per_member": statements[group[0]], "operands_per_member": len(rows[0]),
                "operand_kinds_per_member": dict(Counter(operand.kind for operand in rows[0])),
                "executed_work": counts["weighted_statements"], "examples": examples,
                "addressability": describe_layout(rows, layout),
            })
    return result


def read_giant_ids():
    with (F47 / "writer-cost/giant-node-cost.tsv").open() as source:
        giant_ids = {int(row["ordinal"]) for row in csv.DictReader(source, delimiter="\t")
                     if row["phase"] == "array-512"}
    reference = json.loads((F48 / "rounds/R09/giants.json").read_text())["ranking"]
    if len(giant_ids) != reference["giant_count"]:
        raise ValueError("Archived giant IDs disagree with the R09 ranking")
    return giant_ids, [row["ordinal"] for row in reference["top_30"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round")
    parser.add_argument("--jobs", type=int, default=12)
    parser.add_argument("--whole-only", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"R\d+", args.round) or args.jobs < 1:
        parser.error("a round such as R10 and positive job count are required")
    # Paths are repository-relative so the report records portable provenance.
    os.chdir(ROOT)
    started = monotonic()
    output = F48 / "rounds" / args.round
    output.mkdir(parents=True, exist_ok=True)
    model = F48 / "frontier/model"
    binary = F48 / "frontier/emu/grhsim-compile/emu"
    activity = F47 / "array-512-activity/activity"
    manifest = json.loads((model / "manifest.json").read_text())
    names = {row["ordinal"]: row for row in manifest["compute_functions"]}
    batches = defaultdict(set)
    for ordinal, row in names.items():
        if row["function"] != f"sn_{ordinal}":
            batches[row["function"]].add(ordinal)
    steps, executions = load_activity(activity)
    if names.keys() != executions.keys():
        raise ValueError("Manifest and archived activity disagree")
    inline_ordinals = set().union(*batches.values())
    binary_symbols = load_symbols(binary)
    if names.keys() - binary_symbols["entry_bytes"].keys() != inline_ordinals:
        raise ValueError("Manifest inline ordinals disagree with missing ELF symbols")
    types, symbols = {}, {}
    for root, member, type_, symbol in header_fields(model):
        types[root, member] = type_
        if symbol:
            symbols[root, member] = symbol
    paths = [model / name for name in manifest["sources"] if name.endswith(".cpp")]
    scanned = scan_model(paths, types, batches, args.jobs)
    summaries, bodies = combine_parts(scanned, types)
    del scanned
    if bodies.keys() != names.keys():
        raise ValueError(f"Missing Compute bodies: {sorted(names.keys() - bodies.keys())}; "
                         f"unexpected bodies: {sorted(bodies.keys() - names.keys())}")
    classes, statements, gaps = group_bodies(summaries)
    print(f"Read {len(bodies)} Compute bodies. Unresolved operands in {len(gaps)} bodies.", flush=True)
    layout = read_layout(model / "grhsim_SimTop.hpp", binary)
    top = top_classes(classes, statements, executions, 1)
    repeated = top_classes(classes, statements, executions, 2)
    report = {
        "round": args.round,
        "frontier": str(model.resolve().relative_to(ROOT)),
        "activity": str(activity),
        "inline_nodes": len(inline_ordinals),
        "canonicalized": len(statements) - len(gaps),
        "canonicalization_gaps": gaps,
        "whole": {level: {
            "all": coverage(groups.values(), statements, executions, 0),
            "minimum_8_statements": coverage(groups.values(), statements, executions, 8),
        } for level, groups in classes.items()},
        "bytes": measure_code_bytes(binary_symbols, executions, steps,
                                    {level: groups.values() for level, groups in classes.items()}, statements),
        "layout_validation": layout.verification,
    }
    combined = {level: [*top[level], *(group for group in repeated[level] if group not in top[level])]
                for level in LEVELS}
    examples = describe_top(combined, bodies, types, batches, symbols, layout, names, statements, executions)
    for level in LEVELS:
        by_first = {row["ordinals"][0]: row for row in examples[level]}
        for key, groups in (("top_20_classes", top[level]), ("top_20_repeated_classes", repeated[level])):
            report["whole"][level][key] = [
                {**by_first[group[0]], "rank": rank} for rank, group in enumerate(groups, 1)
            ]
    if args.whole_only:
        destination = output / "whole-preview.json"
    else:
        from isomorphism_giants import measure_giants
        from isomorphism_report import render
        giant_ids, ranking = read_giant_ids()
        report["intra"] = measure_giants(giant_ids, ranking, bodies, types, layout, executions, args.jobs)
        if any(row["statements"] != statements[row["ordinal"]] for row in report["intra"]["nodes"]):
            raise ValueError("Whole and intra-giant statement counts disagree")
        destination = output / "isomorphism.json"
    report["analysis_seconds"] = round(monotonic() - started, 2)
    destination.write_text(json.dumps(report, indent=2) + "\n")
    if not args.whole_only:
        (output / "isomorphism.md").write_text(render(report))
    print(destination, flush=True)


if __name__ == "__main__":
    main()
