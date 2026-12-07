"""Check R63 graph and emission metrics using existing F54 artifacts."""

from array import array
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance import function_name, whole_inventory


PURPOSES = ("dispatch", "call", "boundary", "activity")
DYNAMIC_MEASURES = ("instructions_per_cycle", "cpu_cycles_per_cycle")
ROB_VARIANTS = ("equal", "adjacent", "graph", "graph-oracle")
ROB_SINGLE_RUNS = {"equal": "equal-retry", "adjacent": "adjacent", "graph-oracle": "graph-oracle"}
PUBLISH_CHECK = re.compile(
    rb"^\s*(?:const auto change_mask = -static_cast<std::uint64_t>\(next != "
    rb"|if \((?:next != |!std::equal\(next, |std::bit_cast<std::uint64_t>\(next\) != ))"
)
VIRTUAL_LINE = re.compile(rb'^#line (\d+) "f54_provenance.fir"$')


def read_json(path):
    with path.open() as stream:
        return json.load(stream)


def read_tsv(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream, delimiter="\t")


def write_tsv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, delimiter="\t", fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def ranks(values):
    result = [0.0] * len(values)
    indices = sorted(range(len(values)), key=values.__getitem__)
    start = 0
    while start < len(indices):
        end = start + 1
        while end < len(indices) and values[indices[end]] == values[indices[start]]:
            end += 1
        for index in indices[start:end]:
            result[index] = (start + end + 1) / 2
        start = end
    return result


def correlation(rows, x, y):
    xs, ys = [[row[key] for row in rows] for key in (x, y)]
    if len(set(xs)) < 2 or len(set(ys)) < 2:
        return [None, None]
    return [statistics.correlation(xs, ys), statistics.correlation(ranks(xs), ranks(ys))]


def group_modules(model_dir, stage3, paths):
    provenance_dir = model_dir / "provenance"
    if (model_dir / "provenance.tsv").read_text() != "schema\tf54-compact-v1\n":
        raise ValueError("R56 compact provenance schema does not match")
    source_groups = [("[synthetic]", "[synthetic]")]
    groups = {source_groups[0]: 0}
    source_group_ids = array("I", [0])
    with (provenance_dir / "sources.tsv").open("rb") as stream:
        next(stream)
        for line in stream:
            _, module, instance, _ = line.split(b"\t", 3)
            instance = instance.decode()
            key = (module.decode(), paths.get(instance, ("<missing FIRRTL path>", ""))[0])
            if key not in groups:
                groups[key] = len(source_groups)
                source_groups.append(key)
            source_group_ids.append(groups[key])
    set_group_ids = array("I", [0])
    with (provenance_dir / "sets.tsv").open("rb") as stream:
        next(stream)
        for line in stream:
            _, _, sources = line.split(b"\t", 2)
            primary = int(sources.partition(b",")[0]) if sources != b"\n" else 0
            set_group_ids.append(source_group_ids[primary])

    indices = {kind: defaultdict(Counter) for kind in ("module", "subsystem")}

    def add(group_id, metric, amount):
        for index, key in zip(indices.values(), source_groups[group_id]):
            index[key][metric] += amount

    publication_sites = Counter()
    members = stage3["node_operations"]
    estimates = stage3["node_estimated_instructions_after"]
    done_nodes = set()
    for row in read_tsv(provenance_dir / "units.tsv"):
        unit, cpp_file = row["unit"], row["cpp_file"]
        line_path = provenance_dir / f"{unit}.lines.tsv"
        with line_path.open("rb") as stream:
            next(stream)
            if not cpp_file:
                for line in stream:
                    _, set_id, purpose, _, node_id, _ = line.split(b"\t")
                    if purpose != b"dispatch" or not node_id:
                        continue
                    node = int(node_id)
                    if node in done_nodes:
                        raise ValueError(f"Duplicate static dispatch node {node}")
                    done_nodes.add(node)
                    group_id = set_group_ids[int(set_id)]
                    add(group_id, "nodes", 1)
                    add(group_id, "members", members[node])
                    add(group_id, "estimated_instructions", estimates[node])
                continue
            boundary_lines = {}
            for line in stream:
                if b"\tboundary\t" not in line:
                    continue
                virtual_line, set_id, _, _, node_id, _ = line.split(b"\t")
                if node_id:
                    boundary_lines[int(virtual_line)] = set_group_ids[int(set_id)], int(node_id)
        if not boundary_lines:
            continue
        publication = None
        with (model_dir / cpp_file).open("rb") as stream:
            for line in stream:
                if line.startswith(b"#line"):
                    match = VIRTUAL_LINE.match(line)
                    publication = boundary_lines.get(int(match[1])) if match else None
                elif publication is not None and PUBLISH_CHECK.match(line):
                    group_id, node = publication
                    add(group_id, "publication_compare_sites", 1)
                    publication_sites[node] += 1
    if len(done_nodes) != len(members) or sum(members) != stage3["operations"]:
        raise ValueError("R56 node and member totals do not match")
    if sum(estimates) != stage3["estimated_instructions"]:
        raise ValueError("R56 node and instruction estimate totals do not match")
    return indices, publication_sites


def whole_machine(rounds, out):
    attempt = rounds / "R56/attempt-1"
    stage3 = read_json(attempt / "model.json")
    _, paths, _ = whole_inventory(rounds.parent.parent / "F49/inputs/SimTop.fir", None)
    indices, publication_sites = group_modules(attempt / "model", stage3, paths)
    report = {"whole_totals": {
        "e": read_json(attempt / "stage2/model.json")["e"],
        "stage_two_nodes": len(stage3["node_operations"]),
        "stage_three_members": stage3["operations"],
        "stage_three_i_op": stage3["i_op"],
        "publication_compare_sites": publication_sites.total(),
    }}
    for kind, source in (("module", "modules"), ("subsystem", "subsystems")):
        dynamic = list(read_tsv(rounds / f"R57/tables/{source}.tsv"))
        key_column = "module" if kind == "module" else "instance_path"
        min_cycles = 0.0005 * sum(float(row["total_primary_cpu_cycles_per_cycle"]) for row in dynamic)
        data = []
        for row in dynamic:
            key = row[key_column]
            static = indices[kind][key]
            members = static["members"]
            dyn = {f"{purpose}_{measure}": float(row[f"{purpose}_primary_{measure}"])
                   for purpose in ("total", "operation", *PURPOSES) for measure in DYNAMIC_MEASURES}
            data.append({key_column: key,
                         "nodes": static["nodes"], "members": members,
                         "publication_compare_sites": static["publication_compare_sites"],
                         "estimated_instructions": static["estimated_instructions"],
                         "estimated_i_op": static["estimated_instructions"] / members if members else None,
                         **dyn})
        selected = [row for row in data if row["total_cpu_cycles_per_cycle"] >= min_cycles
                    and row["estimated_i_op"] is not None and not row[key_column].startswith(("[", "<"))]
        write_tsv(out / f"metrics-whole-{source}.tsv", data)
        report[kind] = {"n": len(selected), "cyc_threshold": min_cycles, "pairs": {}}
        for row in selected:
            for measure in DYNAMIC_MEASURES:
                row[f"sum_overhead_{measure}"] = sum(row[f"{purpose}_{measure}"] for purpose in PURPOSES)
            row["cpi"] = row["total_cpu_cycles_per_cycle"] / row["total_instructions_per_cycle"]
        for predictor in ("nodes", "members", "publication_compare_sites"):
            report[kind]["pairs"][predictor] = {
                f"{purpose}_{measure}": correlation(selected, predictor, f"{purpose}_{measure}")
                for purpose in (*PURPOSES, "sum_overhead") for measure in DYNAMIC_MEASURES}
        for predictor in ("estimated_i_op", "estimated_instructions"):
            report[kind]["pairs"][predictor] = {
                **{f"{purpose}_{measure}": correlation(selected, predictor, f"{purpose}_{measure}")
                   for purpose in ("total", "operation") for measure in DYNAMIC_MEASURES},
                "cpi": correlation(selected, predictor, "cpi"),
            }
        report[kind]["missing"] = [
            row[key_column] for row in data if row["total_cpu_cycles_per_cycle"] >= min_cycles
            and (row["estimated_i_op"] is None or row[key_column].startswith(("[", "<")))
        ]
    return report


def steady_log(path):
    line, = [line for line in path.read_text().splitlines() if line.startswith("ROB_MEASURE segment=steady ")]
    fields = dict(field.split("=") for field in line.split()[1:])
    return {key: int(fields[key]) / int(fields["cycles"]) for key in ("cpu_cycles", "instructions")}


def measured_rob(rounds):
    measurements = rounds.parent / "rob/measurements/r50-final/summary.json"
    r50 = read_json(measurements)
    graph = (rounds / "R51/rob/graph/measure-final.log").read_text()
    graph_points = [tuple(map(int, match)) for match in re.findall(
        r"steady (\d+) cycles, (\d+) instructions per sim cycle model=event-staged",
        "\n".join(line for line in graph.splitlines() if "-event-staged " in line))]
    if len(graph_points) != 9:
        raise ValueError(f"Expected nine R51 graph measurements, got {len(graph_points)}")
    return {
        "R49 K64": r50["models"]["event-staged-before"]["segments"]["steady"]["per_cycle"],
        "R49 K128": steady_log(rounds / "R49/probes/capacity128/measure.log"),
        "R50": r50["models"]["event-staged"]["segments"]["steady"]["per_cycle"],
        **{name: read_json(rounds / f"R51/rob/{measured}/pmu/result.json")["segments"]["steady"]["per_cycle"]
           for name, measured in ROB_SINGLE_RUNS.items()},
        "graph": dict(zip(("cpu_cycles", "instructions"), map(statistics.median, zip(*graph_points)))),
    }


def independent(rounds, out):
    rob = rounds.parent / "rob"
    round_models = {
        "R49 K64": (rob / "event-staged", rounds / "R49/event-count"),
        "R49 K128": (rob / "r49-capacity128", None),
        "R50": (rob / "r50-final", rounds / "R50/rob-count"),
        **{name: (rob / f"r51/{name}", rounds / f"R51/rob/{name}-count/counts") for name in ROB_VARIANTS},
    }
    measurements = measured_rob(rounds)
    rows = []
    for name, (model_dir, counts_dir) in round_models.items():
        stage2 = read_json(model_dir / "stage2/model.json")
        stage3 = read_json(model_dir / "model.json")
        row = {"variant": name, **{key: stage2[key] for key in ("e", "e_w", "node_count", "published_values")},
               "members": stage3["operations"], "i_op": stage3["i_op"],
               **{key: measurements[name][key] for key in ("instructions", "cpu_cycles")}}
        counters = {"node_fires": None, "executed_members": None, "write_executed_members": None,
                    "comb_executed_members": None, "dispatch_plus_five_members": None,
                    "weighted_body_instructions": None}
        if counts_dir:
            count = read_json(counts_dir / "summary.json")
            groups = count["groups"]
            group = groups["all"]
            if len(stage3["node_operations"]) != group["nodes"] or group["nodes"] != stage2["node_count"]:
                raise ValueError(f"Count build for {name} used a different number of nodes")
            estimates = stage3["node_estimated_instructions_after"]
            counted_nodes = list(read_tsv(counts_dir / "nodes.tsv"))
            counted_members = [int(item["members"]) for item in counted_nodes]
            if counted_members != stage3["node_operations"]:
                raise ValueError(f"Count build for {name} used a different member census")
            weighted = sum(estimates[int(item["node"])] * int(item["executions"])
                           for item in counted_nodes)
            counters.update(
                node_fires=group["executions_per_cycle"],
                executed_members=group["executed_members_per_cycle"],
                write_executed_members=groups["write"]["executed_members_per_cycle"],
                comb_executed_members=groups["combinational"]["executed_members_per_cycle"],
                dispatch_plus_five_members=5 * group["executions_per_cycle"] + group["executed_members_per_cycle"],
                weighted_body_instructions=weighted / count["cycles"],
            )
        rows.append(row | counters)
    write_tsv(out / "metrics-rob.tsv", rows)
    selected = [row for row in rows if row["node_fires"] is not None]
    output = {}
    for label, subset in (("rob_all_counted", selected), ("rob_r50_r51", selected[1:])):
        output[label] = {key: {result: correlation(subset, key, result)
                               for result in ("instructions", "cpu_cycles")}
                         for key in ("e", "node_count", "members", "published_values", "i_op", "node_fires",
                                     "executed_members", "write_executed_members", "comb_executed_members",
                                     "dispatch_plus_five_members", "weighted_body_instructions")}
    return output


def endpoint(rounds, out):
    model_dir = rounds.parent / "logperf/r60/event-staged"
    counts_dir = rounds / "R62/counts/event-staged"
    stage2 = read_json(model_dir / "stage2/model.json")
    stage3 = read_json(model_dir / "model.json")
    count = read_json(counts_dir / "summary.json")
    group = count["groups"]["all"]
    _, publication_sites = group_modules(model_dir / "model", stage3, {})
    word_by_node = {int(row["node"]): row["function"] for row in
                    read_tsv(model_dir / "model/provenance-dispatch.tsv")}
    if len(word_by_node) != group["nodes"] or group["nodes"] != stage2["node_count"]:
        raise ValueError("Counter and provenance node totals differ for R62 LogPerfEndpoint")
    words = defaultdict(Counter)
    for row in read_tsv(counts_dir / "nodes.tsv"):
        node = int(row["node"])
        members = int(row["members"])
        if members != stage3["node_operations"][node]:
            raise ValueError(f"R62 LogPerfEndpoint node {node} has mismatched members")
        word = words[word_by_node[node]]
        fires = int(row["executions"]) / count["cycles"]
        word["nodes"] += 1
        word["members"] += members
        word["publication_compare_sites"] += publication_sites[node]
        word["node_fires"] += fires
        word["executed_members"] += int(row["executed_members"]) / count["cycles"]
        word["dispatch_plus_five_members"] += 5 * fires + int(row["executed_members"]) / count["cycles"]
        word["weighted_body_instructions"] += stage3["node_estimated_instructions_after"][node] * fires
    taken = Counter()
    all_cost = Counter()
    for row in read_tsv(rounds / "R62/provenance-v2/event-staged/sampled-ips.tsv"):
        purpose = row["purpose"]
        if purpose not in PURPOSES:
            continue
        symbol = function_name(row["symbol"])
        word = symbol if symbol in words else None
        match = re.fullmatch(r"compute_node_(\d+)(?:_.*)?", symbol)
        if match:
            word = word_by_node.get(int(match[1]))
        for measure in DYNAMIC_MEASURES:
            value = float(row[measure])
            metric = f"{purpose}_{measure}"
            all_cost[metric] += value
            all_cost[f"sum_overhead_{measure}"] += value
            if word:
                taken[metric] += value
                taken[f"sum_overhead_{measure}"] += value
                words[word][metric] += value
                words[word][f"sum_overhead_{measure}"] += value
    rows = [{"word": word, **{key: data[key] for key in (*next(iter(words.values())), *all_cost)}}
            for word, data in words.items()]
    write_tsv(out / "metrics-logperf-words.tsv", rows)
    return {
        "n_words": len(rows),
        "shares": {key: taken[key] / value for key, value in all_cost.items()},
        "pairs": {key: {outcome: correlation(rows, key, outcome) for outcome in all_cost} for key in
                  ("nodes", "members", "publication_compare_sites", "node_fires", "executed_members",
                   "dispatch_plus_five_members", "weighted_body_instructions")},
        "static": {key: stage2[key] for key in ("e", "e_w", "published_values", "node_count")},
    }


def main(out):
    rounds = out.parent
    report = independent(rounds, out)
    report.update(whole_machine(rounds, out))
    report["logperf_words"] = endpoint(rounds, out)
    (out / "metrics-results.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
