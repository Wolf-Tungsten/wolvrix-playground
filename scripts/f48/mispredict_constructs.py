"""Attribute sampled conditional branches to statements in the F48 frontier."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import gate
from tuning import binary as build_binary


INLINE_GUARD = re.compile(
    r"^( +)if \((?:compute_active_flags_(\d+)|compute_partition_pending_bits\[(\d+)\])"
    r" & UINT8_C\((\d+)\)\) \{"
)
SUPERNODE = re.compile(r"\b(sn_\d+)(?:_chunk\d+)?\b")
OUTSIDE_MODEL = "Outside generated model"
UNMAPPED = "Unmapped source line"


def text_section(binary):
    sections = subprocess.check_output(["readelf", "-SW", str(binary)], text=True)
    match = re.search(r"\s\.text\s+PROGBITS\s+[0-9a-f]+\s+([0-9a-f]+)\s+([0-9a-f]+)\s", sections)
    if not match:
        raise ValueError(f"{binary}: missing ELF .text section")
    offset, size = (int(field, 16) for field in match.groups())
    with binary.open("rb") as stream:
        stream.seek(offset)
        digest = sha256()
        remaining = size
        while remaining:
            block = stream.read(min(remaining, 1024 * 1024))
            if not block:
                raise ValueError(f"{binary}: incomplete ELF .text section")
            digest.update(block)
            remaining -= len(block)
    return {"size_bytes": size, "sha256": digest.hexdigest()}


def scalar_dirty_word_test(binary):
    # Clang assigns the initial test and the group-loop latch to the same source line.
    symbol = "_ZN13GrhSIM_SimTop16p_commit_scalarsEv"
    disassembly = subprocess.check_output([
        "llvm-objdump", f"--disassemble-symbols={symbol}", "--no-show-raw-insn", str(binary)
    ], text=True)
    match = re.search(r"\bmovq\s+0x[0-9a-f]+\(%\w+,%\w+\), (%\w+)\s*\n"
                      r"[^\n]*\btestq\s+\1, \1\s*\n\s*([0-9a-f]+):\s+je\b", disassembly)
    return int(match[2], 16) if match else None


def prepare(build, model, frontier):
    target = gate.inside(build / "model")
    target.mkdir(parents=True, exist_ok=True)
    sources = sorted((*model.glob("*.cpp"), *model.glob("*.hpp"), model / "Makefile"))
    for source, destination in [(item, target / item.name) for item in sources] + [
        (frontier / "partition.json", build / "partition.json")
    ]:
        if not destination.exists():
            os.link(source, destination)
        elif not source.samefile(destination):
            raise ValueError(f"{destination}: source differs from frontier input {source}")
    print(f"Reused {len(sources)} generated build inputs from {frontier.name}", flush=True)


def symbolize(binary, addresses):
    if not addresses:
        return {}
    command = ["llvm-symbolizer", "--output-style=JSON", "--inlines", f"--obj={binary}"]
    result = subprocess.run(command, input="".join(f"{ip:#x}\n" for ip in sorted(addresses)),
                            capture_output=True, text=True, check=True)
    frames = {}
    for line in result.stdout.splitlines():
        row = json.loads(line)
        frames[int(row["Address"], 16)] = row["Symbol"]
    if frames.keys() != addresses:
        raise ValueError("llvm-symbolizer returned a different set of addresses")
    return frames


def model_sources(model):
    return {path.name: path for path in (*model.glob("*.cpp"), *model.glob("*.hpp"))}


def inline_owners(lines, line_numbers):
    """Find the generated supernode owning each sampled line in a dispatch batch."""
    owners = {}
    end = max(line_numbers, default=0)
    active = None
    indent = ""
    in_batch = False
    for number, line in enumerate(lines, 1):
        if number > end:
            break
        if line.startswith("void ") and "::compute_active_batch_" in line:
            in_batch = True
        elif line.startswith("}"):
            in_batch = False
        if not in_batch:
            continue
        if active is not None:
            if line.rstrip() == indent + "}":
                active = None
            elif number in line_numbers:
                owners[number] = active
        elif match := INLINE_GUARD.match(line):
            indent, local_byte, pending_byte, mask = match.groups()
            ordinal = int(local_byte or pending_byte) * 8 + int(mask).bit_length() - 1
            active = f"sn_{ordinal}"
    return owners


@dataclass
class Location:
    function: str
    path: Path
    line: int

    def relative(self):
        return f"{self.path.name}:{self.line}"


def indexed_samples(samples, binary, sources):
    addresses = {address for dso, address in samples if dso == str(binary) and address is not None}
    symbols = symbolize(binary, addresses)
    groups = defaultdict(list)
    totals = defaultdict(Counter)
    missing = Counter()
    for (dso, address), counts in samples.items():
        frames = symbols.get(address, ()) if dso == str(binary) else ()
        locations = [Location(frame["FunctionName"], Path(frame["FileName"]), frame["Line"])
                     for frame in frames]
        model = [location for location in locations if location.line > 0 and location.path.name in sources]
        if model:
            groups[model[0].path.name].append((model[0], model, address, counts))
        else:
            has_source_line = any(location.line for location in locations)
            category = UNMAPPED if dso == str(binary) and not has_source_line else OUTSIDE_MODEL
            if not has_source_line:
                missing.update(dict(enumerate(counts)))
            totals[category].update(dict(enumerate(counts)))
    return groups, totals, missing


def summarize(samples, metadata, binary, model, *, classifier=None):
    from branch_classify import COMPILER_LOGIC, CONSTRUCTS, DIRTY_SCAN, GROUP_LOOP, classify_source

    classifier = classifier or classify_source
    sources = model_sources(model)
    groups, constructs, missing = indexed_samples(samples, binary, sources)
    pending_owners = defaultdict(set)
    for entries in groups.values():
        for _, locations, _, _ in entries:
            for loc in locations:
                if "compute_active_batch_" in loc.function:
                    pending_owners[loc.path.name].add(loc.line)
    owners = {}
    for file, line_numbers in pending_owners.items():
        owners[file] = inline_owners(sources[file].read_text().splitlines(), line_numbers)

    patterns = Counter()
    pattern_examples = defaultdict(Counter)
    expression_pcs = defaultdict(Counter)
    nodes = Counter()
    dirty_word_pc = scalar_dirty_word_test(binary) if metadata["mechanism"].startswith("AMD IBS") else None
    for file, entries in groups.items():
        lines = sources[file].read_text().splitlines()
        for location, frames, address, counts in entries:
            if not 0 < location.line <= len(lines):
                constructs[UNMAPPED].update(dict(enumerate(counts)))
                missing.update(dict(enumerate(counts)))
                continue
            category, shape = classifier(lines, location.line, location.function, file)
            if category == GROUP_LOOP and address == dirty_word_pc and shape.startswith("while (pending)"):
                category = DIRTY_SCAN
            constructs[category].update(dict(enumerate(counts)))
            if counts[1] and shape:
                key = (category, shape)
                patterns[key] += counts[1]
                pattern_examples[key][location.relative()] += counts[1]
                if category == COMPILER_LOGIC:
                    expression_pcs[key][f"{address:#x}"] += counts[1]
            for loc in frames:
                match = SUPERNODE.search(loc.function)
                node = match[1] if match else owners.get(loc.path.name, {}).get(loc.line)
                if node:
                    nodes[node] += counts[1]
                    break

    categories = dict.fromkeys((*CONSTRUCTS, *constructs, OUTSIDE_MODEL, UNMAPPED))
    weights = [sum(counts[i] for counts in constructs.values()) for i in range(2)]
    if any(weight <= 0 for weight in weights):
        raise ValueError(f"Missing conditional or misprediction samples: {weights}")
    totals = metadata["conditional_branches_total"], metadata["conditional_mispredictions_total"]
    scale = [total / weight for total, weight in zip(totals, weights, strict=True)]
    rows = []
    for name in categories:
        branches, misses = (constructs[name][i] * scale[i] for i in range(2))
        rows.append({"construct": name, "mispredicted_branches": misses, "executed_branches": branches,
                     "misprediction_rate": misses / branches if branches else None,
                     "misprediction_share": constructs[name][1] / weights[1],
                     "conditional_sample_weight": constructs[name][0],
                     "misprediction_sample_weight": constructs[name][1]})
    rows.sort(key=lambda row: -row["mispredicted_branches"])
    def pattern_row(key, weight):
        category, shape = key
        examples = pattern_examples[key]
        return {"construct": category, "shape": shape, "sample_weight": weight,
                "mispredicted_branches": weight * scale[1], "share": weight / weights[1],
                "examples": [site for site, _ in examples.most_common(2)], "sampled_sites": len(examples)}

    top_patterns = [pattern_row(key, weight) for key, weight in patterns.most_common(15)]
    top_expressions = [{**pattern_row(key, patterns[key]),
                        "example_branch_ips": [ip for ip, _ in expression_pcs[key].most_common(2)]}
                       for key in patterns if key[0] == COMPILER_LOGIC]
    top_expressions.sort(key=lambda row: -row["mispredicted_branches"])
    top_nodes = [(name, weight) for name, weight in nodes.most_common(20) if weight]
    wanted = {name for name, _ in top_nodes}
    manifest = json.loads((model / "manifest.json").read_text())
    partition_names = {item["function"]: "/".join(item["partition"])
                       for item in manifest["compute_functions"] if item["function"] in wanted}
    return {"constructs": rows, "top_patterns": top_patterns,
            "top_compiler_expression_patterns": top_expressions[:10],
            "scalar_dirty_word_test_ip": f"{dirty_word_pc:#x}" if dirty_word_pc is not None else None,
            "top_supernodes": [{"function": name, "partition": partition_names.get(name),
                                "mispredicted_branches": weight * scale[1], "share": weight / weights[1],
                                "sample_weight": weight} for name, weight in top_nodes],
            "unmapped_share": {"conditional_branches": missing[0] / weights[0],
                               "mispredictions": missing[1] / weights[1]},
            "unmapped_weight": {"conditional_branches": missing[0], "mispredictions": missing[1]},
            "pattern_and_supernode_shares": "Shares are relative to all sampled conditional mispredictions."}


def count(value):
    return f"{value:,.0f}"


def percent(value):
    return f"{value:.2%}" if value is not None else "—"


def markdown(report):
    raw_counts = Counter()
    for record in report["records"]:
        raw_counts.update(record["sample_counts"])
    lines = [f"# {report.get('project', 'F48')} {report['round']} conditional branch attribution", "",
             report["mechanism"], "",
             f"Frontier and line-table build ELF `.text` SHA-256 `{report['text_section']['sha256']}` "
             f"over {count(report['text_section']['size_bytes'])} bytes.",
             f"The scaling totals are {count(report['conditional_branches_total'])} retired conditional "
             f"branches and {count(report['conditional_mispredictions_total'])} conditional mispredictions.",
             f"The {len(report['records'])} recordings contained {count(raw_counts['recorded_samples'])} "
             f"samples. The attribution uses {count(raw_counts['conditional_samples'])} conditional branch "
             f"samples and {count(raw_counts['conditional_miss_samples'])} misprediction samples.",
             f"Source lines were unavailable for {percent(report['unmapped_share']['conditional_branches'])} "
             f"of conditional branch sample weight and {percent(report['unmapped_share']['mispredictions'])} "
             "of misprediction sample weight, including samples outside the generated model.", "",
             *(f"- {note}" for note in report["notes"]),
             "- A branch mapped to a source expression is a statement-level association. Optimized line "
             "tables can assign a guard's machine branch to the expression that computes its predicate.",
             "", "## Constructs", "",
             "| Construct | Mispredicted | Executed | Rate | Share of mispredictions |",
             "| --- | ---: | ---: | ---: | ---: |"]
    for row in report["constructs"]:
        lines.append(f"| {row['construct']} | {count(row['mispredicted_branches'])} | "
                     f"{count(row['executed_branches'])} | {percent(row['misprediction_rate'])} | "
                     f"{percent(row['misprediction_share'])} |")
    lines.extend(["", "## Top 15 statement patterns", "",
                  "A pattern with one sampled source site has one example.", "",
                  "| Construct | Normalized statement | Mispredicted | Share | Source examples |",
                  "| --- | --- | ---: | ---: | --- |"])
    for row in report["top_patterns"]:
        escaped = row["shape"].replace("|", "\\|")
        examples = ", ".join(f"`{site}`" for site in row["examples"])
        lines.append(f"| {row['construct']} | `{escaped}` | {count(row['mispredicted_branches'])} | "
                     f"{percent(row['share'])} | {examples} |")
    lines.extend(["", "## Compiler-introduced branches on select and logic expressions", "",
                  "| Normalized statement | Mispredicted | Source examples | Sampled branch PCs |",
                  "| --- | ---: | --- | --- |"])
    for row in report["top_compiler_expression_patterns"]:
        escaped = row["shape"].replace("|", "\\|")
        examples = ", ".join(f"`{site}`" for site in row["examples"])
        pcs = ", ".join(f"`{ip}`" for ip in row["example_branch_ips"])
        lines.append(f"| `{escaped}` | {count(row['mispredicted_branches'])} | {examples} | {pcs} |")
    lines.extend(["", "## Top 20 supernodes", "", "| Function | Partition | Mispredicted | Share |",
                  "| --- | --- | ---: | ---: |"])
    for row in report["top_supernodes"]:
        lines.append(f"| `{row['function']}` | `{row['partition'] or '—'}` | "
                     f"{count(row['mispredicted_branches'])} | {percent(row['share'])} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round")
    mode = parser.add_subparsers(dest="mode", required=True)
    mode.add_parser("prepare")
    measurement = mode.add_parser("measure")
    measurement.add_argument("--cpu", type=int, required=True, choices=(2,))
    measurement.add_argument("--lock", type=Path, required=True)
    measurement.add_argument("--rtl", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.round):
        parser.error("ROUND must be a single directory name")
    output = gate.inside(gate.WORK / "rounds" / args.round)
    build = gate.inside(output / "tmp/line-table-build")
    frontier = gate.frontier_build()
    model = frontier / "model"
    if args.mode == "prepare":
        prepare(build, model, frontier)
        return

    measure_constructs(args.round, output, build, frontier, args.cpu, args.lock, args.rtl)


def measure_constructs(round_id, output, build, frontier, cpu, lock, rtl, *, workspace=gate.WORK,
                       classifier=None, **collect_options):
    from branch_record import collect

    start = time.monotonic()
    model = frontier / "model"
    binary = build_binary(build)
    frontier_binary = build_binary(frontier)
    section = text_section(binary)
    if section != text_section(frontier_binary):
        raise ValueError("Line-table build has different ELF .text bytes from the frontier")
    gate.publish(output / "line-table-text.json", section, workspace=workspace)
    samples, metadata = collect(binary, frontier_binary, output, cpu, lock, rtl,
                                workspace=workspace, **collect_options)
    print(f"Attributing {len(samples):,} sampled address buckets", flush=True)
    attribution = summarize(samples, metadata, binary, model, classifier=classifier)
    report = {"project": workspace.name, "round": round_id, "frontier": str(frontier), "text_section": section,
              "cpu": cpu, **metadata, **attribution,
              "measurement_elapsed_seconds": round(time.monotonic() - start, 3)}
    gate.publish(output / "mispredict-constructs.json", report, workspace=workspace)
    pending = gate.inside(output / "mispredict-constructs.md.pending", workspace)
    pending.write_text(markdown(report))
    pending.replace(output / "mispredict-constructs.md")
    print(output / "mispredict-constructs.md", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
