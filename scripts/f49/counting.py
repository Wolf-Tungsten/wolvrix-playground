"""Instrument a generated event-model copy for the F49 execution census."""
import argparse
import csv
from collections import Counter
import json
from pathlib import Path
import re
import shutil

WRITER = re.compile(rb"/\* commit writer; op o(\d+) (\S+) ")
FUNCTION = re.compile(rb"^void GrhSIM_SimTop::sn_(\d+)\([^\n]*\)\n\{\n", re.M)
WRITE_MARK = b"GRHSIM_PERF_COUNT(touchedWriteCount);"
RUNTIME = b"void GrhSIM_SimTop::dump_runtime_profile() const\n{\n"
EVALUATE = b"void GrhSIM_SimTop::eval()\n{\n"
BEFORE_OUTPUT = b"    p_output();\n}\n"
DECLARATIONS = b"""
extern std::uint64_t f49_compute_calls[__COMPUTE_COUNT__];
extern std::uint64_t f49_writer_calls[__WRITER_COUNT__];
extern std::uint64_t f49_array_changes;
"""
IMPLEMENTATION = b"""
#include <linux/perf_event.h>
#include <sys/syscall.h>
#include <unistd.h>

struct F49CycleReading {
    std::uint64_t count, enabled, running;
};

static int f49_open_user_cycles() {
    perf_event_attr attr{};
    attr.type = PERF_TYPE_HARDWARE;
    attr.size = sizeof(attr);
    attr.config = PERF_COUNT_HW_CPU_CYCLES;
    attr.exclude_kernel = attr.exclude_hv = 1;
    attr.read_format = PERF_FORMAT_TOTAL_TIME_ENABLED | PERF_FORMAT_TOTAL_TIME_RUNNING;
    return static_cast<int>(syscall(SYS_perf_event_open, &attr, 0, -1, -1, PERF_FLAG_FD_CLOEXEC));
}

static F49CycleReading f49_read_cycles(int fd) {
    F49CycleReading reading{};
    if (fd >= 0 && read(fd, &reading, sizeof(reading)) != sizeof(reading)) {
        throw std::runtime_error("could not read F49 user-cycle counter");
    }
    return reading;
}

enum F49Edge : unsigned { F49Rising, F49Falling, F49Unchanged };
F49CycleReading f49_edge_cycles[3]{};
std::uint64_t f49_rounds[3][100001]{};
std::uint64_t f49_compute_calls[__COMPUTE_COUNT__]{};
std::uint64_t f49_writer_calls[__WRITER_COUNT__]{};
std::uint64_t f49_array_changes{};

"""
EVAL_START = b"""
    static const int f49_cycles_fd = f49_open_user_cycles();
    static bool f49_last_clock = false;
    const auto f49_edge = clock == f49_last_clock ? F49Unchanged : clock ? F49Rising : F49Falling;
    f49_last_clock = clock;
    const auto f49_before = f49_read_cycles(f49_cycles_fd);
"""
EVAL_END = b"""    p_output();
    const auto f49_after = f49_read_cycles(f49_cycles_fd);
    auto& f49_sum = f49_edge_cycles[f49_edge];
    f49_sum.count += f49_after.count - f49_before.count;
    f49_sum.enabled += f49_after.enabled - f49_before.enabled;
    f49_sum.running += f49_after.running - f49_before.running;
    ++f49_rounds[f49_edge][round];
}
"""
DUMP_DECLARATIONS = b"""
struct F49CycleReading {
    std::uint64_t count, enabled, running;
};
extern F49CycleReading f49_edge_cycles[3];
extern std::uint64_t f49_rounds[3][100001];
"""
DUMP = b"""    {
    const auto path = [](const char* name) {
        const char* dir = std::getenv("F49_CENSUS_DIR");
        if (!dir) throw std::runtime_error("F49_CENSUS_DIR is required");
        return std::string(dir) + "/" + name;
    };
    const auto open = [&](const char* name) {
        auto* out = std::fopen(path(name).c_str(), "w");
        if (!out) throw std::runtime_error("could not open F49 census output");
        return out;
    };
    auto* out = open("totals.tsv");
    std::fprintf(out, "counter\\tvalue\\n");
    const auto record = [&](const char* name, std::uint64_t value) {
        std::fprintf(out, "%s\\t%llu\\n", name, static_cast<unsigned long long>(value));
    };
    record("eval_calls", perf_.evalCount);
    record("fixed_point_rounds", perf_.totalRoundCount);
    record("one_round_evals", perf_.round1Count);
    record("two_round_evals", perf_.round2Count);
    record("compute_batch_calls", perf_.computeBatchExecCount);
    record("commit_block_calls", perf_.commitBatchExecCount);
    record("shadow_partition_executions", perf_.commitShadowExecCount);
    record("commit_enable_word_skips", perf_.commitEnableWordSkips);
    record("writer_body_executions", perf_.touchedWriteCount);
    record("effective_scalar_changes", perf_.touchedScalarStateCount);
    record("effective_array_changes", f49_array_changes);
    std::fclose(out);
    out = open("eval.tsv");
    std::fprintf(out, "edge\\trounds\\teval_calls\\tuser_cycles\\ttime_enabled_ns\\ttime_running_ns\\n");
    constexpr const char* edge_names[]{"rising", "falling", "unchanged"};
    for (unsigned edge = 0; edge < 3; ++edge) {
        const auto cycles = f49_edge_cycles[edge];
        std::fprintf(out, "%s\\t0\\t0\\t%llu\\t%llu\\t%llu\\n", edge_names[edge],
                     static_cast<unsigned long long>(cycles.count), static_cast<unsigned long long>(cycles.enabled),
                     static_cast<unsigned long long>(cycles.running));
        for (std::size_t round = 1; round <= 100000; ++round) {
            const auto calls = f49_rounds[edge][round];
            if (calls) std::fprintf(out, "%s\\t%zu\\t%llu\\t0\\t0\\t0\\n",
                                   edge_names[edge], round, static_cast<unsigned long long>(calls));
        }
    }
    std::fclose(out);
    const auto dump_counts = [&](const char* name, const auto& values) {
        auto* table = open(name);
        std::fprintf(table, "index\\texecutions\\n");
        for (std::size_t i = 0; i < std::size(values); ++i) {
            std::fprintf(table, "%zu\\t%llu\\n", i, static_cast<unsigned long long>(values[i]));
        }
        std::fclose(table);
    };
    dump_counts("compute.tsv", f49_compute_calls);
    dump_counts("writer-counts.tsv", f49_writer_calls);
    }
"""


def substitute_once(data, original, replacement):
    if data.count(original) != 1:
        raise ValueError(f"expected one {original!r}")
    return data.replace(original, replacement)


def prepare(source, destination, writer_sites):
    destination.mkdir(parents=True, exist_ok=True)
    writer_count = json.loads((source / "commit-stats.json").read_text())["writers"]
    compute_count = json.loads((source / "activation-stats.json").read_text())["compute_supernodes"]
    compute_ids = set()
    writer_ids = set()
    eval_count = 0
    dump_count = 0

    def dimensions(data):
        return (data.replace(b"__COMPUTE_COUNT__", str(compute_count).encode())
                    .replace(b"__WRITER_COUNT__", str(writer_count).encode()))

    cpp_sources = sorted(source.glob("*.cpp"))
    for suffix in ("*.hpp", "*.h", "Makefile"):
        for file in source.glob(suffix):
            shutil.copyfile(file, destination / file.name)

    with writer_sites.open("w", newline="") as stream:
        sites = csv.writer(stream, delimiter="\t", lineterminator="\n")
        sites.writerow(("index", "op_id", "kind", "source_file", "source_line"))
        for file in cpp_sources:
            data = file.read_bytes()
            if WRITE_MARK in data:
                lines = data.splitlines(keepends=True)
                previous_writer = None
                for line_number, line in enumerate(lines, start=1):
                    if b"commit writer; op " in line:
                        matched = WRITER.search(line)
                        if matched is None:
                            raise ValueError(f"malformed writer comment at {file}:{line_number}")
                        previous_writer = (int(matched[1]), matched[2].decode(), line_number)
                    if WRITE_MARK in line:
                        if previous_writer is None or previous_writer[0] in writer_ids:
                            raise ValueError(f"writer ID missing or repeated at {file}:{line_number}")
                        op_id, kind, comment_line = previous_writer
                        index = len(writer_ids)
                        writer_ids.add(op_id)
                        sites.writerow((index, op_id, kind, file.name, comment_line))
                        extra = f" ++f49_writer_calls[{index}];".encode()
                        # The event emitter's direct array writes always notify. Compare each
                        # actual destination assignment separately to count changed elements.
                        if b"Array" in kind.encode():
                            lookahead = line_number
                            while lookahead < len(lines):
                                candidate = lines[lookahead].strip()
                                if candidate.endswith(b";") and candidate.startswith(b"committed_state_value.") and b" = " in candidate:
                                    left, right = candidate[:-1].split(b" = ", 1)
                                    indent = lines[lookahead][:-len(lines[lookahead].lstrip())]
                                    lines[lookahead] = (indent + b"{ const auto f49_next = " + right + b"; f49_array_changes += " + left +
                                                        b" != f49_next; " + left + b" = f49_next; }\n")
                                    break
                                if WRITE_MARK in candidate or b"needs_next_round" in candidate:
                                    raise ValueError(f"array assignment missing at {file}:{line_number}")
                                lookahead += 1
                        lines[line_number - 1] = line.replace(WRITE_MARK, WRITE_MARK + extra)
                        previous_writer = None
                data = b"".join(lines)

            def instrument_compute(match):
                index = int(match[1])
                if index in compute_ids:
                    raise ValueError(f"duplicate supernode {index}")
                compute_ids.add(index)
                return match[0] + b"    ++f49_compute_calls[" + match[1] + b"];\n"

            data = FUNCTION.sub(instrument_compute, data)
            if EVALUATE in data:
                data = substitute_once(data, EVALUATE, dimensions(IMPLEMENTATION) + EVALUATE + EVAL_START)
                data = substitute_once(data, BEFORE_OUTPUT, EVAL_END)
                eval_count += 1
            if RUNTIME in data:
                data = substitute_once(data, RUNTIME, DUMP_DECLARATIONS + RUNTIME + DUMP)
                dump_count += 1
            # Keep the generated PCH include first.
            first_end = data.index(b"\n") + 1
            if b"f49_writer_calls" in data or b"f49_compute_calls" in data or b"f49_array_changes" in data:
                data = data[:first_end] + dimensions(DECLARATIONS) + data[first_end:]
            (destination / file.name).write_bytes(data)

    if len(writer_ids) != writer_count or compute_ids != set(range(compute_count)):
        raise ValueError(f"observed {len(writer_ids)} writers and {len(compute_ids)} supernodes")
    if eval_count != 1 or dump_count != 1:
        raise ValueError(f"observed {eval_count} eval functions and {dump_count} profile dumps")
    print(f"instrumented {len(cpp_sources)} TUs, {writer_count} writers and {compute_count} Compute supernodes")


F41 = {
    "eval_calls": 100103,
    "fixed_point_rounds": 200657,
    "compute_supernode_calls": 383124675,
    "commit_block_calls": 74737179,
    "shadow_partition_executions": 339614006,
    "commit_enable_word_skips": 42895017,
    "writer_body_executions": 724147113,
    "effective_scalar_changes": 202858751,
}


def rows(path):
    with path.open(newline="") as file:
        yield from csv.DictReader(file, delimiter="\t")


def summarize(log, output):
    current = {row["counter"]: int(row["value"]) for row in rows(log / "totals.tsv")}
    current["compute_supernode_calls"] = sum(
        int(row["executions"]) for row in rows(log / "compute.tsv"))
    evals = {}
    rounds = Counter()
    for row in rows(log / "eval.tsv"):
        edge = evals.setdefault(row["edge"], {"round_histogram": {}})
        count = int(row["eval_calls"])
        iterations = int(row["rounds"])
        if iterations:
            edge["round_histogram"][iterations] = count
            rounds[iterations] += count
        else:
            for field in ("user_cycles", "time_enabled_ns", "time_running_ns"):
                edge[field] = int(row[field])
    if sum(rounds.values()) != current["eval_calls"] or sum(i * n for i, n in rounds.items()) != current["fixed_point_rounds"]:
        raise ValueError("eval histogram disagrees with aggregate counters")
    if rounds[1] != current["one_round_evals"] or rounds[2] != current["two_round_evals"]:
        raise ValueError("eval histogram disagrees with one- and two-round counters")

    for edge in evals.values():
        edge["eval_calls"] = sum(edge["round_histogram"].values())
        edge["fixed_point_rounds"] = sum(i * n for i, n in edge["round_histogram"].items())
        enabled = edge["time_enabled_ns"]
        edge["pmu_running_fraction"] = edge["time_running_ns"] / enabled if enabled else None
    total_cycles = sum(edge["user_cycles"] for edge in evals.values())
    for edge in evals.values():
        edge["cycle_share_of_eval"] = edge["user_cycles"] / total_cycles if total_cycles else None

    writer_calls = 0
    with (output / "counting-writers.tsv").open("w", newline="") as stream:
        writers = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writers.writerow(("op_id", "executions", "source_file", "source_line", "kind"))
        for site, hit in zip(rows(log / "writer-sites.tsv"), rows(log / "writer-counts.tsv"), strict=True):
            if site["index"] != hit["index"]:
                raise ValueError("writer count indices differ")
            writer_calls += int(hit["executions"])
            writers.writerow((site["op_id"], hit["executions"], site["source_file"], site["source_line"], site["kind"]))
    if writer_calls != current["writer_body_executions"]:
        raise ValueError("writer body counts disagree with aggregate counter")

    comparison = {key: {"f41": old, "r00c": current[key], "delta": current[key] - old,
                        "change_fraction": (current[key] - old) / old}
                  for key, old in F41.items()}
    result = {"endpoint": json.loads((log / "correctness.json").read_text()),
              "counters": current, "comparison_to_f41": comparison,
              "eval_round_histogram": dict(sorted(rounds.items())), "evals_by_clock_edge": evals}
    (output / "counting.json").write_text(json.dumps(result, indent=2) + "\n")


SIBLING_CALL = re.compile(rb"^(\s*)mark_commit_siblings_(\d+)\(\d+\);$")
SIBLING_FUNCTION = re.compile(rb"^void GrhSIM_SimTop::mark_commit_siblings_(\d+)\(")


def sibling_calls(model, output):
    writers = {int(row["op_id"]): int(row["executions"])
               for row in rows(output / "counting-writers.tsv")}
    tables = {}
    calls = Counter()
    direct_sites = Counter()
    conditional_sites = Counter()
    for source in sorted(model.glob("*.cpp")):
        data = source.read_bytes()
        if b"mark_commit_siblings_" not in data:
            continue
        writer_id = None
        body_indent = None
        helper_id = None
        for line in data.splitlines():
            function = SIBLING_FUNCTION.match(line)
            if function:
                helper_id = int(function[1])
            elif helper_id is not None and b"ShadowWordMask masks[]" in line:
                tables[helper_id] = line.count(b"UINT64_C(")
                helper_id = None
            if b"commit writer; op " in line:
                writer_id = int(WRITER.search(line)[1])
                body_indent = None
            elif WRITE_MARK in line:
                body_indent = len(line) - len(line.lstrip())
            else:
                call = SIBLING_CALL.match(line)
                if call:
                    helper_id_at_call = int(call[2])
                    if len(call[1]) == body_indent:
                        direct_sites[helper_id_at_call] += 1
                        calls[helper_id_at_call] += writers[writer_id]
                    else:
                        conditional_sites[helper_id_at_call] += 1

    result = [{
        "helper_id": helper_id, "mask_entries": count,
        "same_indent_writer_sites": direct_sites[helper_id],
        "other_sites": conditional_sites[helper_id],
        "calls_from_same_indent_sites": calls[helper_id],
        "table_entries_visited_at_same_indent_sites": count * calls[helper_id],
    } for helper_id, count in sorted(tables.items(), key=lambda entry: -entry[1])]
    (output / "counting-sibling-calls.json").write_text(json.dumps(result, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_command = commands.add_parser("prepare")
    for name in ("source", "destination", "writer_sites"):
        prepare_command.add_argument(name, type=Path)
    summary_command = commands.add_parser("summarize")
    for name in ("log", "output"):
        summary_command.add_argument(name, type=Path)
    sibling_command = commands.add_parser("sibling-calls")
    for name in ("model", "output"):
        sibling_command.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.source, args.destination, args.writer_sites)
    elif args.command == "summarize":
        summarize(args.log, args.output)
    else:
        sibling_calls(args.model, args.output)


if __name__ == "__main__":
    main()
