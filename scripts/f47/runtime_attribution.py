"""Attribute F47 CoreMark samples to generated GSIM lines and GRH executions."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from pathlib import Path
import re
import subprocess

from node_activity import STEPS, grh_step_count, quantiles, read_grh_counters
from run_perf import digest, save
from tuning import binary, read, summarize_profile, verify_correctness


SAMPLE = re.compile(r"\s*(\d+)\s+(\S+):\s+\S+\s+(\S+)")
SOURCE = re.compile(r"\s+(SimTop\d+\.cpp):(\d+)\s*$")
GSIM_GROUP = re.compile(r"\bif\(unlikely\(oldFlag & 0x[0-9a-f]+\)\) \{ // id=(\d+)")
GSIM_DISPATCH = re.compile(r"^\s*(?:if\(unlikely\(activeFlags\[|uint8_t oldFlag = activeFlags\["
                          r"|activeFlags\[\d+\] = 0;)")
GSIM_COPY = re.compile(r"(?<![\w$])([\w$]+)(\[[^\]]+\])? = \1\$NEXT(?(2)\2);")
GRH_CHUNK = re.compile(r"sn_(\d+)_chunk\d+$")
GRH_FUNCTION = re.compile(r"(?:^|::)(sn_(\d+)(?:_chunk\d+)?)\(")
FRAME_STRUCT = re.compile(r"^    struct ((?:chunkFrame|localFrame)_\w+) \{")
FRAME_DECL = re.compile(r"^    ((?:chunkFrame|localFrame)_\w+) (?:chunkFrame|localFrame_*?)(\{\})?;")
FRAME_FIELD = re.compile(r"^        (?!\w+\(\))[^;]+?\b\w+(?P<initializer>\{[^}]*\}|\s*=\s*[^;]+)?;")
FRAME_REFERENCE = re.compile(r"\b(chunkFrame|localFrame_*)\.")
WRITER_PHASES = ("array-512", "priority", "chunks")
WRITER_HOTSPOTS = (7955, 11859, 39458, 59079, 62758)
WRITER_EVENTS = ("instructions:u", "cycles:u", "branches:u", "branch-misses:u")


def source_samples(path):
    with path.open() as stream:
        header = None
        for line in stream:
            sample = SAMPLE.match(line)
            location = SOURCE.fullmatch(line)
            if sample:
                if header:
                    yield header, None
                header = sample.groups()
            elif header and location:
                yield header, (location[1], int(location[2]))
                header = None
        if header:
            yield header, None


def line_sites(model, requests):
    sites = {}
    for name, wanted in requests.items():
        group = None
        with (model / name).open() as source:
            for number, line in enumerate(source, 1):
                test = GSIM_GROUP.search(line)
                if test:
                    group = int(test[1])
                elif GSIM_DISPATCH.match(line) or line.strip() == "}":
                    # The per-node activity test is indented four spaces.
                    if len(line) - len(line.lstrip()) <= 4:
                        group = None
                if number in wanted:
                    if test or GSIM_DISPATCH.match(line):
                        kind = "activity_test"
                    elif GSIM_COPY.search(line):
                        kind = "register_copy"
                    elif group is not None:
                        kind = "group_body"
                    else:
                        kind = "unclassified_line"
                    sites[name, number] = (kind, group)
    return sites


def giant_ordinals(model):
    return {int(match[1]) for row in read(model / "manifest.json")["functions"]
            if (match := GRH_CHUNK.fullmatch(row["name"]))}


def gsim_lines(args):
    args.output.mkdir(parents=True, exist_ok=True)
    registered = read(args.profile.parent / "registration.json")["sha256"]
    archived_binary = args.binary.parents[1] / "emu"
    binary_sha = digest(args.binary)
    if registered[str(archived_binary)] != binary_sha:
        raise ValueError("GSIM source profile belongs to another executable")
    raw = args.output / "source-samples.txt"
    with raw.open("w") as stream:
        subprocess.run(["perf", "script", "-i", str(args.profile / "perf.data"),
                        "-F", "period,event,ip,sym,srcline"], stdout=stream, check=True)
    requests = defaultdict(set)
    for (_, _, symbol), location in source_samples(raw):
        if symbol.startswith("SSimTop::subStep") and location:
            requests[location[0]].add(location[1])
    sites = line_sites(args.binary.parent / "model", requests)
    buckets, groups, group_buckets = (defaultdict(Counter) for _ in range(3))
    for (period, event, symbol), location in source_samples(raw):
        if not symbol.startswith("SSimTop::subStep"):
            continue
        weight = int(period)
        kind, group = sites.get(location, ("missing_line", None))
        buckets[kind][event] += weight
        if group is not None:
            groups[group][event] += weight
            group_buckets[group][kind] += weight if event == "instructions:u" else 0
    if not all(buckets[key]["instructions:u"] for key in ("activity_test", "group_body", "register_copy")):
        raise ValueError("GSIM source samples did not cover all expected categories")

    giants = giant_ordinals(args.grh_model)
    pairing = defaultdict(Counter)
    with gzip.open(args.mapping, "rt") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            grh = int(row["grh_supernode_ordinal"])
            if grh in giants:
                pairing[grh][int(row["gsim_supernode_ordinal"])] += 1
    with args.gsim_fires.open() as stream:
        fires = {int(row["supernode_id"]): int(row["executions"])
                 for row in csv.DictReader(stream, delimiter="\t")}
    path = args.output / "giant-group-pairs.tsv"
    with path.open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("grh_ordinal", "gsim_group", "aligned_nodes", "gsim_fires",
                         "gsim_sampled_instructions", "gsim_group_body_instructions",
                         "gsim_register_copy_instructions", "gsim_instructions_per_fire"))
        for grh, matches in sorted(pairing.items()):
            for group, aligned in matches.most_common():
                total = groups[group]["instructions:u"]
                writer.writerow((grh, group, aligned, fires[group], total,
                                 group_buckets[group]["group_body"], group_buckets[group]["register_copy"],
                                 total / fires[group] if fires[group] else ""))
    save(args.output / "summary.json", {"gsim_binary_sha256": binary_sha, "by_line_category": buckets,
                                        "grh_giants": len(giants), "grh_giants_with_pair": len(pairing),
                                        "gsim_groups_with_samples": len(groups)})


def grh_activity(args):
    args.output.mkdir(parents=True, exist_ok=True)
    count = len(read(args.grh_model / "manifest.json")["compute_functions"])
    current = read_grh_counters(args.activity / "supernode.tsv", count, STEPS)
    reference = read_grh_counters(args.reference, count, STEPS)
    verify_correctness(args.activity / "comparison.json")
    phase = grh_step_count(args.activity / "grh.make.log", sum(current), STEPS)
    path = args.output / "grh-executions.tsv"
    with path.open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("ordinal", "r13_fires", "candidate_fires", "delta"))
        for ordinal, (old, new) in enumerate(zip(reference, current, strict=True)):
            writer.writerow((ordinal, old, new, new - old))
    result = {"model_steps": phase["model_step_count"], "r13_executions": sum(reference),
              "candidate_executions": sum(current), "delta": sum(current) - sum(reference),
              "more": sum(new > old for old, new in zip(reference, current, strict=True)),
              "fewer": sum(new < old for old, new in zip(reference, current, strict=True))}
    for key, counts in (("candidate", current), ("r13", reference)):
        result[f"{key}_hotspot_executions"] = {node: counts[node] for node in (7955, 11859, 39458, 59079, 62758)}
    histogram = args.activity / "compute.tsv"
    if histogram.is_file():
        passes, set_counts = Counter(), Counter()
        with histogram.open() as stream:
            for step, row in enumerate(csv.DictReader(stream, delimiter="\t"), 1):
                bins = {bits: int(row[f"set_bits_{bits}"]) for bits in range(1, 9)}
                active = int(row["nonzero_bytes"])
                if int(row["compute_pass"]) != step or active != sum(bins.values()):
                    raise ValueError(f"{histogram}: inconsistent Compute pass {step}")
                passes[active] += 1
                set_counts.update(bins)
        if passes.total() != STEPS:
            raise ValueError(f"{histogram}: expected {STEPS} Compute passes")
        active = set_counts.total()
        initial_bits = sum(bits * hits for bits, hits in set_counts.items())
        if not active or initial_bits > sum(current):
            raise ValueError(f"{histogram}: inconsistent initial active bits")
        result["dispatch_activity"] = {
            "active_bytes_per_pass": sum(value * hits for value, hits in passes.items()) / STEPS,
            "active_bytes_quantiles": quantiles(passes),
            "initial_bits_per_active_byte": initial_bits / active,
            "set_bit_histogram": set_counts,
            "same_byte_forward_activations": sum(current) - initial_bits,
        }
    save(args.output / "summary.json", result)


def grh_cost(args):
    args.output.mkdir(parents=True, exist_ok=True)
    count = len(read(args.grh_model / "manifest.json")["compute_functions"])
    samples, counts = [], []
    for profile, activity in ((args.reference_profile, args.reference_activity),
                              (args.candidate_profile, args.candidate_activity)):
        verify_correctness(activity / "comparison.json")
        executions = read_grh_counters(activity / "supernode.tsv", count, STEPS)
        grh_step_count(activity / "grh.make.log", sum(executions), STEPS)
        counts.append(executions)
        summarize_profile(profile / "samples.txt", output=args.output / profile.parent.parent.name)
        samples.append(read(args.output / profile.parent.parent.name / "supernodes.json"))

    grouped = giant_ordinals(args.grh_model)
    totals = defaultdict(Counter)
    with (args.output / "instructions-per-fire.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(("ordinal", "chunked", "reference_fires", "candidate_fires",
                         "reference_instructions", "candidate_instructions", "reference_per_fire",
                         "candidate_per_fire", "activation_delta", "per_fire_cost_delta"))
        for node, (old_fires, new_fires) in enumerate(zip(*counts, strict=True)):
            old, new = (side.get(str(node), {}).get("instructions:u", 0) for side in samples)
            old_cost = old / old_fires if old_fires else 0
            new_cost = new / new_fires if new_fires else 0
            # Symmetric allocation of the interaction between frequency and cost.
            frequency = (new_fires - old_fires) * (old_cost + new_cost) / 2
            cost = (new_cost - old_cost) * (old_fires + new_fires) / 2
            kind = "chunked" if node in grouped else "other"
            if not (old and new and old_fires and new_fires):
                kind = "insufficient_samples"
                frequency, cost = None, None
            totals[kind]["reference_instructions"] += old
            totals[kind]["candidate_instructions"] += new
            if frequency is not None:
                totals[kind]["activation_delta"] += frequency
                totals[kind]["per_fire_cost_delta"] += cost
            writer.writerow((node, node in grouped, old_fires, new_fires, old, new, old_cost, new_cost,
                             frequency, cost))
    save(args.output / "summary.json", {
        "reference_fires": sum(counts[0]), "candidate_fires": sum(counts[1]), "sampled_body": totals,
    })


def frame_stats(model, manifest):
    frames = {}
    header = model / f"grhsim_{manifest['top']}.hpp"
    with header.open() as source:
        for line in source:
            match = FRAME_STRUCT.match(line)
            if not match:
                continue
            fields = 0
            explicit = 0
            for field in source:
                if field.startswith("    };"):
                    break
                if member := FRAME_FIELD.match(field):
                    fields += 1
                    explicit += member["initializer"] is not None
            frames[match[1]] = (fields, explicit)

    by_node = defaultdict(Counter)
    totals = Counter()
    for filename in manifest["sources"]:
        node = None
        with (model / filename).open() as source:
            for line in source:
                if line.startswith("void "):
                    function = GRH_FUNCTION.search(line)
                    node = int(function[2]) if function else None
                elif line.startswith("}"):
                    node = None
                if not ("chunkFrame" in line or "localFrame" in line):
                    continue
                # Count generated statements and exclude provenance comments.
                statement = line.partition(" /* ")[0]
                counts = Counter()
                references = FRAME_REFERENCE.findall(statement)
                if references:
                    shared_references = references.count("chunkFrame")
                    counts["frame_reference_lines"] = 1
                    counts["frame_references"] = len(references)
                    counts["chunk_frame_reference_lines"] = int(shared_references > 0)
                    counts["chunk_frame_references"] = shared_references
                if declaration := FRAME_DECL.match(statement):
                    fields, explicit = frames[declaration[1]]
                    counts["frame_declarations"] = 1
                    counts["frame_fields"] = fields
                    counts["value_initialized_frames"] = int(bool(declaration[2]))
                    counts["value_initialized_fields"] = fields if declaration[2] else explicit
                totals.update(counts)
                if node is not None:
                    by_node[node].update(counts)
    return totals, by_node


def writer_profile(build, output):
    model = build / "model"
    manifest = read(model / "manifest.json")
    function_counts = Counter(int(match[1]) for row in manifest["functions"]
                              if (match := GRH_CHUNK.fullmatch(row["name"])))
    frames, node_frames = frame_stats(model, manifest)
    result = {"source_frame_stats": frames, "chunked_nodes": len(function_counts),
              "chunk_functions": function_counts.total(),
              "frames_at_hotspots": {node: node_frames[node] for node in WRITER_HOTSPOTS}}
    profile = build / "paired/profile"
    phase_profile = build / "paired/summary.json"
    activity = build.with_name(build.name + "-activity") / "activity"
    correctness = activity / "comparison.json"
    if not phase_profile.is_file():
        result["profile"] = "pending"
        return result, function_counts, None

    registration = read(profile.parent / "registration.json")
    identity_path = model / "generation-identity.json"
    if (Path(registration["builds"]["candidate"]) != build or
            any(digest(path) != registration["sha256"].get(str(path)) for path in (identity_path, binary(build)))):
        raise ValueError(f"{profile}: binary and generated model do not match the recorded profile")
    samples = summarize_profile(profile / "samples.txt", output=output / build.name)
    result["profile"] = samples["by_category"]
    result["stat_mean"] = read(phase_profile)["mean"]["candidate"]
    if not correctness.is_file():
        result["execution_counts"] = "pending"
        return result, function_counts, None

    verify_correctness(correctness)
    counter_build = activity.parent
    for name in read(identity_path)["generated"]["files"]:
        if name.endswith((".hpp", ".cpp")) and (counter_build / "model" / name).resolve() != model / name:
            raise ValueError(f"{counter_build}: counted binary was not built from {model / name}")
    if read(counter_build / "partition.json") != read(build / "partition.json"):
        raise ValueError(f"{counter_build}: counted and sampled partitions differ")
    count = len(manifest["compute_functions"])
    executions = read_grh_counters(activity / "supernode.tsv", count, STEPS)
    grh_step_count(activity / "grh.make.log", sum(executions), STEPS)
    measurements = read(output / build.name / "supernodes.json")
    result["execution_counts"] = {"model_steps": STEPS, "supernode_fires": sum(executions)}
    result["hotspots"] = {
        node: {"fires": executions[node], "chunk_functions": function_counts[node],
               **measurements.get(str(node), {}),
               "sampled_instructions_per_fire": measurements.get(str(node), {}).get("instructions:u", 0) /
               executions[node] if executions[node] else None}
        for node in WRITER_HOTSPOTS
    }
    return result, function_counts, (executions, measurements)


def grh_writer_cost(args):
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    phases, chunks, data = {}, {}, {}
    for phase in WRITER_PHASES:
        build = args.tier_root.resolve() / phase
        phases[phase], chunks[phase], data[phase] = writer_profile(build, output)
    # Keep membership constant across phases to avoid treating a change in
    # chunking as a change in the hot workload.
    giants = sorted(set().union(*(set(counts) for counts in chunks.values())))
    ready = tuple(phase for phase in WRITER_PHASES if data[phase] is not None)
    with (output / "giant-node-cost.tsv").open("w") as stream:
        writer = csv.writer(stream, dialect="excel-tab", lineterminator="\n")
        writer.writerow(("phase", "ordinal", "chunk_functions", "fires", "instructions",
                         "cycles", "branches", "branch_misses", "sampled_instructions_per_fire"))
        for phase in ready:
            executions, samples = data[phase]
            total = Counter()
            sampled_fires = 0
            sampled_nodes = 0
            for node in giants:
                fires = executions[node]
                events = samples.get(str(node), {})
                instructions = events.get("instructions:u", 0)
                if instructions and not fires:
                    raise ValueError(f"{phase}: sampled giant sn_{node} has no counted executions")
                if instructions:
                    sampled_fires += fires
                    sampled_nodes += 1
                total.update(events)
                writer.writerow((phase, node, chunks[phase][node], fires,
                                 *(events.get(event, 0) for event in WRITER_EVENTS),
                                 instructions / fires if instructions and fires else ""))
            total_fires = sum(executions[node] for node in giants)
            phases[phase]["giant_cost"] = {
                "fires": total_fires, "fires_with_instruction_samples": sampled_fires,
                "nodes_with_instruction_samples": sampled_nodes, **total,
                "sampled_instructions_per_fire": total["instructions:u"] / total_fires,
            }
    save(output / "summary.json", {"giants_across_all_phases": len(giants), "phases": phases})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    gsim = commands.add_parser("gsim")
    gsim.set_defaults(run=gsim_lines)
    for name in ("output", "profile", "binary", "grh-model", "mapping", "gsim-fires"):
        gsim.add_argument("--" + name, type=Path, required=True)
    grh = commands.add_parser("grh")
    grh.set_defaults(run=grh_activity)
    for name in ("output", "activity", "reference", "grh-model"):
        grh.add_argument("--" + name, type=Path, required=True)
    cost = commands.add_parser("grh-cost")
    cost.set_defaults(run=grh_cost)
    for name in ("output", "grh-model", "reference-profile", "reference-activity",
                 "candidate-profile", "candidate-activity"):
        cost.add_argument("--" + name, type=Path, required=True)
    writer_cost = commands.add_parser("grh-writer-cost")
    writer_cost.set_defaults(run=grh_writer_cost)
    writer_cost.add_argument("--tier-root", type=Path, required=True)
    writer_cost.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
