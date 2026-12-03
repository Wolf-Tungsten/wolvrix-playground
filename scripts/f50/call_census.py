"""Count clocked calls and data activity in a copy of the pre-F50 model."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import re
import shutil


SUPER = re.compile(rb"^// (?:Extracted chunk of sn_\d+\. )?sn_(\d+); execution owner=compute/([^;]+);.*\n"
                   rb"void GrhSIM_SimTop::sn_\1(?:_chunk\d+)?\([^\n]*\)\n\{\n", re.M)
SUPER_NAME = re.compile(rb"sn_(\d+)(_chunk\d+)?$")
CALL = re.compile(rb"^ +if \([^\n]*edge_fired_this_round\.[^\n]*\) \{ /\* op o(\d+) "
                  rb"(grhsim\.(?:systemTask|dpicCall)) symbol=([^;]+);[^\n]*\n", re.M)
FUNCTION = re.compile(rb"^[^\n]+ GrhSIM_SimTop::(\w+)\([^\n]*\)(?: const)?\n\{\n", re.M)
NOTIFY = re.compile(rb"^([ \t]*)compute_partition_pending_bits\[(\d+)\] \|= ([^;\n]+);", re.M)
PULSE = re.compile(rb"^( +)(edge_fired_this_round\.\w+) = [^;\n]+;", re.M)
GATE = re.compile(rb"^( +)if \(event_gate_open_\[(\d+)\]\) \{\n"
                  rb"((?: +compute_partition_pending_bits\[[^\n]+\n)? +sn_(\d+)\([^\n]*\);\n)", re.M)
EDGE_CALLS = """
extern std::uint8_t f50_data_pending[];
extern bool f50_data_changed[];
extern bool f50_edge_fired;
extern std::uint64_t f50_event_rounds[2];
extern std::uint64_t f50_calls[][2];
"""
DUMP = r"""
    if (const char* directory = std::getenv("F50_CENSUS_DIR")) {
        const auto path = std::string(directory) + "/call-counts.tsv";
        auto* file = std::fopen(path.c_str(), "w");
        if (!file) throw std::runtime_error("could not write F50 call counts");
        std::fprintf(file, "site\texecutions\twithout_data_activity\n");
        const auto write = [file](std::size_t i, std::uint64_t calls, std::uint64_t clean) {
            std::fprintf(file, "%zu\t%llu\t%llu\n", i,
                         static_cast<unsigned long long>(calls),
                         static_cast<unsigned long long>(clean));
        };
        for (std::size_t i = 0; i < __SITE_COUNT__; ++i) {
            write(i, f50_calls[i][0], f50_calls[i][1]);
        }
        write(__SITE_COUNT__, f50_event_rounds[0], f50_event_rounds[1]);
        std::fclose(file);
    }
"""

BLOCKED_DECLARATIONS = b"""
extern bool f50_edge_fired;
extern std::uint64_t f50_event_rounds[2];
extern std::uint64_t f50_blocked_entries;
"""
BLOCKED_DEFINITIONS = b"""
bool f50_edge_fired{};
std::uint64_t f50_event_rounds[2]{};
std::uint64_t f50_blocked_entries{};
"""
BLOCKED_DUMP = rb"""
    if (const char* directory = std::getenv("F50_CENSUS_DIR")) {
        const auto path = std::string(directory) + "/blocked-entries.tsv";
        auto* file = std::fopen(path.c_str(), "w");
        if (!file) throw std::runtime_error("could not write F50 gate counts");
        std::fprintf(file, "without_edge_rounds\twith_edge_rounds\tblocked_write_entries\n%llu\t%llu\t%llu\n",
                     static_cast<unsigned long long>(f50_event_rounds[0]),
                     static_cast<unsigned long long>(f50_event_rounds[1]),
                     static_cast<unsigned long long>(f50_blocked_entries));
        std::fclose(file);
    }
"""


def collect_sites(sources):
    sites = {}
    for path in sources:
        data = path.read_bytes()
        if b"&&" not in data or (b"grhsim.systemTask" not in data and b"grhsim.dpicCall" not in data):
            continue
        functions = iter(SUPER.finditer(data))
        following = next(functions, None)
        previous = None
        for site in CALL.finditer(data):
            while following and following.start() < site.start():
                previous = following
                following = next(functions, None)
            if previous is None:
                raise ValueError(f"Call outside an active supernode in {path.name}")
            if site[1] in sites:
                raise ValueError(f"Duplicate clocked call site {site[1]!r} in {path.name}")
            sites[site[1]] = (int(previous[1]), previous[2], site[2], site[3])
    return sites


def rewrite_bodies(data, convert):
    result = []
    previous = None
    start = 0
    for match in FUNCTION.finditer(data):
        body = data[start:match.start()]
        result.extend((convert(previous[1], body) if previous else body, match[0]))
        previous = match
        start = match.end()
    result.append(convert(previous[1], data[start:]) if previous else data)
    return b"".join(result)


def observe_edges(name, body):
    body = PULSE.sub(rb"\g<0>\n\1f50_edge_fired |= \2;", body)
    if name == b"p_event":
        end = body.index(b"\n}")
        return (b"    f50_edge_fired = false;\n" + body[:end]
                + b"\n    ++f50_event_rounds[f50_edge_fired];" + body[end:])
    return body


def instrument_calls(data, site_ids, supernode_ids, words):
    def body(name, code):
        if name == b"p_event" or name.startswith(b"p_event_chunk"):
            code = observe_edges(name, code)
        else:
            # Use only the newly detected mask for the real activity OR. The
            # shadow word may retain marks for nodes already cleared by batch
            # dispatch and must never feed back into the real model.
            def mirror(mark):
                if int(mark[2]) not in words:
                    return mark[0]
                indent, word, rhs = mark.groups()
                return (indent + b"{ const auto f50_pending_mask = " + rhs + b"; "
                        b"compute_partition_pending_bits[" + word + b"] |= f50_pending_mask; "
                        b"f50_data_pending[" + word + b"] |= f50_pending_mask; }")

            code = NOTIFY.sub(mirror, code)
        if supernode := SUPER_NAME.fullmatch(name):
            index = int(supernode[1])
            if index in supernode_ids:
                if not supernode[2]:
                    mask = 1 << (index % 8)
                    prefix = (
                        f"    f50_data_changed[{index}] = f50_data_pending[{index // 8}] & {mask};\n"
                        f"    f50_data_pending[{index // 8}] &= static_cast<std::uint8_t>(~{mask});\n"
                    )
                    code = prefix.encode() + code
                code = CALL.sub(
                    lambda site: (
                        site[0] +
                        f"        ++f50_calls[{site_ids[site[1]]}][0];\n"
                        f"        f50_calls[{site_ids[site[1]]}][1] += !f50_data_changed[{index}];\n".encode()
                    ), code)
        if name == b"dump_runtime_profile":
            code = DUMP.replace("__SITE_COUNT__", str(len(site_ids))).encode() + code
        if b"    compute_partition_pending_bits.fill(UINT8_MAX);" in code:
            code = code.replace(
                b"    compute_partition_pending_bits.fill(UINT8_MAX);",
                b"    compute_partition_pending_bits.fill(UINT8_MAX);\n"
                + "".join(f"    f50_data_pending[{word}] = UINT8_MAX;\n" for word in sorted(words)).encode(),
            )
        return code

    return rewrite_bodies(data, body)


def write_model(source, destination, update, declarations, definitions):
    destination.mkdir(parents=True, exist_ok=True)
    changed = 0
    for path in source.iterdir():
        if path.suffix not in (".cpp", ".hpp", ".json", ".txt") and path.name != "Makefile":
            continue
        target = destination / path.name
        if not path.match("grhsim_SimTop_tu*.cpp"):
            shutil.copy2(path, target)
            continue
        original = path.read_bytes()
        updated = update(original)
        if path.name == "grhsim_SimTop_tu0.cpp":
            updated += definitions
        if updated == original:
            shutil.copy2(path, target)
        else:
            prefix = b'#include "grhsim_SimTop.hpp"\n'
            if updated.count(prefix) != 1:
                raise ValueError(f"Expected one generated header inclusion in {path.name}")
            target.write_bytes(updated.replace(prefix, prefix + declarations))
            changed += 1
    return changed


def prepare(source, destination, manifest):
    sites = collect_sites(sorted(source.glob("grhsim_SimTop_tu*.cpp")))
    if not sites:
        raise ValueError("No clocked calls found")
    site_ids = {site: index for index, site in enumerate(sites)}
    supernode_ids = {site[0] for site in sites.values()}
    words = {index // 8 for index in supernode_ids}
    compute_count = json.loads((source / "activation-stats.json").read_text())["compute_supernodes"]
    definitions = (
        f"\nstd::uint8_t f50_data_pending[{(compute_count + 7) // 8}]{{}};\n"
        f"bool f50_data_changed[{compute_count}]{{}};\n"
        "bool f50_edge_fired{};\n"
        "std::uint64_t f50_event_rounds[2]{};\n"
        f"std::uint64_t f50_calls[{len(sites)}][2]{{}};\n"
    ).encode()
    changed = write_model(source, destination, lambda data: instrument_calls(data, site_ids, supernode_ids, words),
                          EDGE_CALLS.encode(), definitions)
    with manifest.open("w") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(("site", "op_id", "supernode", "owner", "kind", "symbol"))
        for site, (index, owner, kind, symbol) in sites.items():
            writer.writerow((site_ids[site], site.decode(), index, owner.decode(), kind.decode(), symbol.decode()))
    print(f"Instrumented {changed} translation units, {len(sites)} calls and {len(supernode_ids)} supernodes")


def prepare_blocked(source, destination):
    manifest = json.loads((source / "manifest.json").read_text())
    write_groups = {node["ordinal"] for node in manifest["compute_functions"]
                    if node["kind"] == "write" and node["event_gate"] != "true"}
    seen = set()

    def count(match):
        ordinal = int(match[4])
        if ordinal not in write_groups:
            return match[0]
        if ordinal in seen:
            raise ValueError(f"Duplicate gate test for sn_{ordinal}")
        seen.add(ordinal)
        gate = b"event_gate_open_[" + match[2] + b"]"
        return (match[1] + b"f50_blocked_entries += (!f50_edge_fired && !" + gate + b");\n"
                + match[0])

    def body(name, code):
        if name == b"p_event" or name.startswith(b"p_event_chunk"):
            return observe_edges(name, code)
        if name == b"dump_runtime_profile":
            return BLOCKED_DUMP + code
        return GATE.sub(count, code)

    changed = write_model(source, destination, lambda data: rewrite_bodies(data, body),
                          BLOCKED_DECLARATIONS, BLOCKED_DEFINITIONS)
    if seen != write_groups:
        raise ValueError(f"Missing gate tests for {sorted(write_groups - seen)[:10]}")
    print(f"Instrumented {changed} translation units and {len(seen)} gated write supernodes")


def summarize(output):
    def read(name):
        with (output / name).open() as stream:
            return list(csv.DictReader(stream, delimiter="\t"))

    sites = read("call-sites.tsv")
    *counts, rounds = read("call-counts.tsv")
    if len(sites) != len(counts):
        raise ValueError("Call site count mismatch")
    owner_sizes = json.loads((output / "legacy-supernode-operations.json").read_text())
    totals = defaultdict(int)
    clean_calls = defaultdict(list)
    for site, count in zip(sites, counts, strict=True):
        if site["site"] != count["site"]:
            raise ValueError("Unexpected call site ID")
        for key in ("executions", "without_data_activity"):
            site[key] = int(count[key])
            totals[key] += site[key]
        site["supernode_operations"] = owner_sizes[site["owner"]]
        if site["without_data_activity"]:
            clean_calls[site["owner"]].append(site["without_data_activity"])
    totals["sites"] = len(sites)
    totals["executed_sites"] = sum(bool(site["executions"]) for site in sites)
    totals["sites_without_data_activity"] = sum(bool(site["without_data_activity"]) for site in sites)
    totals["supernodes_with_clean_calls"] = len(clean_calls)
    if all(len(calls) == 1 for calls in clean_calls.values()):
        totals["clean_supernode_executions"] = totals["without_data_activity"]
        totals["clean_supernode_operations"] = sum(owner_sizes[owner] * calls[0]
                                                   for owner, calls in clean_calls.items())
    totals["rounds_without_any_edge"] = int(rounds["executions"])
    totals["rounds_with_edge"] = int(rounds["without_data_activity"])
    result = {"totals": dict(totals), "sites": sites}
    (output / "call-census.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(totals, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    args = sub.add_parser("prepare")
    args.add_argument("source", type=Path)
    args.add_argument("destination", type=Path)
    args.add_argument("manifest", type=Path)
    args = sub.add_parser("prepare-blocked")
    args.add_argument("source", type=Path)
    args.add_argument("destination", type=Path)
    args = sub.add_parser("summarize")
    args.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.source, args.destination, args.manifest)
    elif args.command == "prepare-blocked":
        prepare_blocked(args.source, args.destination)
    else:
        summarize(args.output)


if __name__ == "__main__":
    main()
