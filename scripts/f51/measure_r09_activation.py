#!/usr/bin/env python3
"""Census activation masks, direct bitmap OR instructions, and write guards."""

import csv
import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from measure_r04_layout import SN, text_symbols

WORK = Path("ptmp/firrtl-ingest")
F51 = WORK / "F51"
FULL = F51 / "frontier/complete"
GSIM = WORK / "F49/gsim/gsim-compile"
R07 = F51 / "rounds/R07"
OUT = F51 / "rounds/R09"
FUNCTION = re.compile(rb"^void GrhSIM_SimTop::(sn_(\d+)(?:_chunk\d+)?)\(")
FULL_MASK = re.compile(rb"&?\s*UINT8_C\((\d+)\)")
FULL_WORD = re.compile(rb"compute_partition_pending_bits\[(\d+)\]")
DIRTY = re.compile(rb"\b(\w+(?:boundary_changed|publication_changed)_t\d+)\b")
WRITER = re.compile(rb"\bgrhsim\.(?:register\w*Port|latchWritePort|memory\w*Port)\b")
FLAG = re.compile(rb"(?:activeFlags\[(\d+)\]|oldFlag)\)?\s*\|=.+;\s*//\s*([\d ]+)$")
GSIM_FUNCTION = re.compile(rb"^void SSimTop::(subStep\d+)\(")
CAST = re.compile(rb"uint(16|32|64)_t\s*\*")
INSTRUCTION = re.compile(rb"^\s*([0-9a-f]+):\t((?:[0-9a-f]{2} )+)\s+(\w+)\s+(.*)")
DIRECT_OR = re.compile(rb",(0x[0-9a-f]+)?\(%rdi\)(?:\s|$)")


def counters():
    counts = {}
    with (R07 / "counting/schedule.nodes.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            def total(prefix):
                return sum(int(row[f"{prefix}_{index}"]) for index in range(9))

            counts[int(row["ordinal"])] = (total("exec"), total("effective"))
    symbols = {}
    with (R07 / "codex/symbol-sizes.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            symbols[int(row["ordinal"])] = (row["kind"], int(row["symbol_bytes"]))
    cycles = json.loads((R07 / "codex/summary.json").read_text())["guest_cycles"]
    return counts, symbols, cycles


def full_source(counts, symbols):
    per_node = defaultdict(Counter)
    publications = Counter()
    weighted = Counter()
    for path in sorted((FULL / "model").glob("grhsim_SimTop_tu*.cpp")):
        ordinal = None
        masks = {}
        dirty_uses = set()
        guards = {}

        def close():
            if ordinal is None:
                return
            node = per_node[ordinal]
            stats = Counter()
            aligned_words = Counter()
            for (dirty, target), (bits, statements, joined) in masks.items():
                stats["or_statements"] += statements
                stats["multi_bit_or_statements"] += joined
                stats["target_bits"] += bits.bit_count()
                stats["unique_byte_targets"] += 1
                if target == "local":
                    stats["local_statements"] += statements
                else:
                    aligned_words[dirty, target // 8] += 1
            stats["global_or_reduction_with_64bit_groups"] = sum(
                byte_count - 1 for byte_count in aligned_words.values())
            stats["publication_groups"] = len({dirty for dirty, _ in masks})
            stats["ungrouped_or_statements"] = sum(
                count for (dirty, _), (_, count, _) in masks.items() if b"boundary_changed" in dirty)
            stats["grouped_or_statements"] = stats["or_statements"] - stats["ungrouped_or_statements"]
            node.update(stats)
            if symbols[ordinal][0] == "combination":
                publications.update(stats)
                weighted.update({name: value * counts[ordinal][0] for name, value in stats.items()})
            assert not masks or set(dirty for dirty, _ in masks) <= dirty_uses, (path, ordinal)

        with path.open("rb") as source:
            for raw in source:
                if raw.startswith(b"void "):
                    close()
                    match = FUNCTION.match(raw)
                    ordinal = int(match[2]) if match else None
                    masks = {}
                    dirty_uses = set()
                    guards = {}
                    continue
                if ordinal is None:
                    continue
                if raw.startswith(b"}"):
                    close()
                    ordinal = None
                    continue
                if raw[:1] != b" ":
                    continue
                if (b"publication_changed" in raw or b"boundary_changed" in raw) and b"|=" in raw:
                    if b"compute_partition_pending_bits[" not in raw and b"compute_active_flags" not in raw:
                        continue
                    dirty_match = DIRTY.search(raw)
                    mask_match = FULL_MASK.search(raw)
                    if dirty_match is not None and mask_match is not None:
                        word = FULL_WORD.search(raw)
                        target = int(word[1]) if word is not None else "local"
                        key = (dirty_match[1], target)
                        previous, statements, joined = masks.get(key, (0, 0, 0))
                        mask = int(mask_match[1])
                        masks[key] = previous | mask, statements + 1, joined + (mask.bit_count() > 1)
                        dirty_uses.add(dirty_match[1])
                if symbols[ordinal][0] != "write":
                    continue
                code = raw.strip()
                if b"touchedWriteCount" in code or code.startswith((b"if (", b"}")):
                    indent = len(raw) - len(raw.lstrip())
                    for level in tuple(guards):
                        if level >= indent:
                            del guards[level]
                    if code.startswith(b"if ("):
                        # Normal writer guards carry the writer annotation. Reset
                        # groups carry [[unlikely]] and multiple writers can share it.
                        if (WRITER.search(code.partition(b"/*")[2]) or b"[[unlikely]]" in code):
                            condition = code.partition(b" {")[0]
                            guards[indent] = condition
                    elif b"touchedWriteCount" in code:
                        node = per_node[ordinal]
                        node["writer_sites"] += 1
                        predicates = tuple(guards.values())
                        if not predicates or any(b"if (true)" in expr for expr in predicates):
                            node["always_or_unrecognized_sites"] += 1
                            if not predicates:
                                node["missing_guard_sites"] += 1
                        elif all(b"compute_boundary_value." in expr and b"chunkFrame." not in expr
                                 and all(token not in expr for token in (b" && ", b" || ", b"[", b"(" + b"("))
                                 for expr in predicates):
                            node["boundary_guarded_sites"] += 1
                        else:
                            node["other_guarded_sites"] += 1
            close()
    return per_node, publications, weighted


def gsim_source():
    stats = Counter()
    per_function = defaultdict(Counter)
    for path in sorted((GSIM / "model").glob("SimTop[0-9]*.cpp")):
        function = None
        site_targets = set()
        site_words = set()

        def close():
            if function is None or not site_targets:
                return
            for counter in (stats, per_function[function]):
                counter["publication_runs"] += 1
                counter["target_bits"] += len(site_targets)
                counter["target_bytes"] += len(site_words)
            site_targets.clear()
            site_words.clear()

        with path.open("rb") as source:
            for raw in source:
                if raw.startswith(b"void "):
                    close()
                    match = GSIM_FUNCTION.match(raw)
                    function = match[1].decode() if match else None
                    continue
                if function is None:
                    continue
                if b"|=" in raw and (b"activeFlags[" in raw or b"oldFlag" in raw):
                    m = FLAG.search(raw.rstrip())
                    if m:
                        ids = {int(value) for value in m[2].split()}
                        width = CAST.search(raw)
                        for counter in (stats, per_function[function]):
                            counter["or_statements"] += 1
                            counter["multi_bit_or_statements"] += len(ids) > 1
                            if m[1] is None:
                                counter["local_statements"] += 1
                            else:
                                counter["global_or_width_" + (width[1].decode() if width else "8")] += 1
                        site_targets.update(ids)
                        site_words.update(value // 8 for value in ids)
                        continue
                close()
            close()
    return stats, per_function


def direct_ors(binary, names, start, end):
    """Count only the instructions with an explicit OR into this->bitmap."""
    _, elf, _ = text_symbols(binary)
    by_address = {addr: name for name, (addr, _) in elf.items() if names(name)}
    result = defaultdict(Counter)
    process = subprocess.Popen(["objdump", "-dw", str(binary)], stdout=subprocess.PIPE)
    assert process.stdout is not None
    active = None
    for raw in process.stdout:
        if raw[:1] not in (b" ", b"\n") and raw.rstrip().endswith(b">:"):
            address = int(raw.split(b" ", 1)[0], 16)
            active = by_address.get(address)
        if active is None or b"or" not in raw or b"(%rdi)" not in raw:
            continue
        m = INSTRUCTION.match(raw)
        if m and m[3] in (b"or", b"orb", b"orw", b"orl", b"orq"):
            target = DIRECT_OR.search(m[4])
            if target and start <= int(target[1] or b"0", 16) < end:
                result[active]["instructions"] += 1
                result[active]["bytes"] += len(m[2].split())
    if process.wait():
        raise RuntimeError(f"objdump failed for {binary}")
    return result


def write_metrics(per_node, counts, symbols, cycles):
    metrics = Counter()
    for ordinal, (kind, size) in symbols.items():
        if kind != "write":
            continue
        calls, effective = counts[ordinal]
        stats = per_node.get(ordinal, {})
        metrics.update(nodes=1, symbol_bytes=size, executions=calls, weighted_bytes=size * calls,
                       no_change=calls - effective, no_change_weighted_bytes=size * (calls - effective))
        sites = stats.get("writer_sites", 0)
        metrics["potential_writer_site_visits"] += sites * calls
        for key in ("writer_sites", "boundary_guarded_sites", "other_guarded_sites",
                    "always_or_unrecognized_sites", "missing_guard_sites"):
            metrics[key] += stats.get(key, 0)
        if sites and not stats.get("always_or_unrecognized_sites"):
            metrics["fully_guarded_nodes"] += 1
            metrics["fully_guarded_unmodified_executions"] += calls - effective
            metrics["fully_guarded_unmodified_weighted_bytes"] += size * (calls - effective)
            if stats.get("boundary_guarded_sites") == sites:
                metrics["boundary_guarded_nodes"] += 1
                metrics["boundary_guarded_unmodified_executions"] += calls - effective
                metrics["boundary_guarded_unmodified_weighted_bytes"] += size * (calls - effective)
    metrics["avg_symbol_bytes"] = metrics["symbol_bytes"] / metrics["nodes"]
    metrics["exec_weighted_mean_bytes"] = metrics["weighted_bytes"] / metrics["executions"]
    metrics["cyclic_upper_bound_mb"] = metrics["fully_guarded_unmodified_weighted_bytes"] / cycles / 1e6
    return dict(metrics)


def main():
    counts, symbols, cycles = counters()
    per_node, full, full_weighted = full_source(counts, symbols)
    gsim, _ = gsim_source()
    write = write_metrics(per_node, counts, symbols, cycles)
    def combination(name):
        match = SN.fullmatch(name)
        return match and symbols[int(match[1])][0] == "combination"

    # Bases are taken from init_chunk1's pending.fill and GSIM activateAll.
    full_ors = direct_ors(FULL / "emu/emu", combination, 0x19055D0, 0x19055D0 + 9522)
    gsim_ors = direct_ors(GSIM / "emu", lambda name: name.startswith("subStep"), 0x18, 0x18 + 10552)
    full_or_totals = Counter()
    full_or_weighted = Counter()
    for name, values in full_ors.items():
        full_or_totals.update(values)
        visits = counts[int(SN.fullmatch(name)[1])][0]
        full_or_weighted.update({key: value * visits for key, value in values.items()})
    gsim_or_totals = Counter()
    for values in gsim_ors.values():
        gsim_or_totals.update(values)

    result = {
        "guest_cycles": cycles,
        "grhsim_combination_publications": full,
        "grhsim_combination_publications_execution_weighted": full_weighted,
        "gsim_substep_activations": gsim,
        "direct_rdi_bitmap_or_instructions": {
            "grhsim_combination": full_or_totals,
            "grhsim_combination_execution_weighted": full_or_weighted,
            "gsim_substeps": gsim_or_totals,
        },
        "write_supernodes": write,
    }
    (OUT / "activation.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
