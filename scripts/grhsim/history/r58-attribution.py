#!/usr/bin/env python3
"""Attribute sampled GSIM IPs to the frozen FIRRTL hierarchy."""

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import random
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from provenance import Firrtl, executable_segments, sample_run, whole_path, whole_subsystem


EVENTS = {"instructions:u": "instructions", "ibs_op/swfilt/u": "cycles"}
METRICS = ("instructions_per_cycle", "cpu_cycles_per_cycle")
COLUMNS = [f"total_{view}_{metric}" for metric in METRICS for view in ("primary", "split")]
FILE_NAME = re.compile(r"SimTop(?:\d+\.cpp|\.h)$")
MODEL_SYMBOL = re.compile(r"(?:SSimTop|gprintf|eval_comb)")
DSO_OFFSET = re.compile(r"^(.*)\+0x([0-9a-f]+)$")
STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
ASSIGNMENT = re.compile(r"(?<![!<>=])(?:<<|>>|[|&^+*/%\-])?=(?!=)")
ACTIVE_NAME = re.compile(r"\b(?:activeFlags|oldFlag)\b")
SNAPSHOT = re.compile(r"\b[A-Za-z_$][A-Za-z0-9_$]*\$old\$\d+\s*=")
DISPATCH = re.compile(r"\b(?:subStep\d+|subReset\d+|activateAll|subInit\d+)\s*\(")
ENTRY = re.compile(r"^if\s*\(\s*(?:unlikely\()?\s*(?:oldFlag|activeFlags\[\d+\])\s*&")
SYSTEM_NAMES = {"cycles", "LOG_START", "LOG_END", "activeFlags", "oldFlag", "_var_start"}
SIGNAL_OPERATIONS = {"if", "for", "while", "switch", "sizeof", "likely", "unlikely",
                     "uint8_t", "uint16_t", "uint32_t", "uint64_t", "uint128_t",
                     "int8_t", "int16_t", "int32_t", "int64_t", "int128_t",
                     "bool", "unsigned", "char", "static_cast", "return"}
SOURCE_SUFFIX = {".c", ".cpp", ".cc", ".cxx", ".h", ".hpp"}


@dataclass(frozen=True)
class Owner:
    module: str
    instance: str
    subsystem: str


@dataclass(frozen=True)
class Attribution:
    kind: str
    main: Owner | None = None
    signals: tuple[tuple[str, Owner], ...] = ()
    endpoint_signal: bool = False


def signal_name(name):
    name = name.removeprefix("cond_")
    return name.split("$old$", 1)[0].replace("$NEXT", "")


def write_tsv(path, header, rows):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def collect_samples(args, segments):
    with args.elf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    weights = defaultdict(lambda: [0.0, 0.0])
    occurrences = defaultdict(Counter)
    trials = []
    for directory in args.run:
        run = sample_run(directory)
        metadata = json.loads((directory / "metadata.json").read_text())
        window = json.loads((directory / "window.json").read_text())
        if (window["start_cycle"], window["end_cycle"], run.sim_cycles) != (8000, 20000, 12000):
            raise ValueError(f"unexpected window in {directory}")
        if run.digest != digest:
            raise ValueError(f"sampling ELF digest for {directory} differs from {args.elf}")

        names = {Path(metadata["copy"]).name, args.elf.name}
        mappings = []
        for item in metadata["load"]["text_mappings"]:
            interval, perms, offset, *_ = item["mapping"].split()
            if "x" in perms:
                begin, end = (int(value, 16) for value in interval.split("-"))
                mappings.append((begin, end, int(offset, 16)))

        counts = Counter()
        period_sums = Counter()
        buckets = defaultdict(Counter)
        for event, period, ip, symbol, descriptor in run.samples():
            metric = EVENTS.get(event)
            if not metric:
                continue
            counts[event] += 1
            period_sums[event] += period
            dso = descriptor
            offset = None
            if match := DSO_OFFSET.fullmatch(descriptor):
                dso, value = match.groups()
                offset = int(value, 16)
            name = Path(dso).name
            if name in names:
                address = int(ip, 16)
                if offset is None:
                    offset = next((address - start + base for start, end, base in mappings
                                   if start <= address < end), None)
                address = next((offset - start + base for start, end, base in segments
                                if offset is not None and start <= offset < end), None)
                key = address if address is not None else "elf_unmapped"
                if address is not None:
                    occurrences[address][symbol] += 1
            elif name.startswith(("riscv64-nemu-", "nemu-", "libnemu")):
                key = "nemu"
            elif name.endswith(".so") or ".so." in name:
                key = "runtime_library"
            else:
                key = "external_dso"
            buckets[metric][key] += period

        for event, metric in EVENTS.items():
            if counts[event] <= 0 or period_sums[event] <= 0 or run.totals[metric] <= 0:
                raise ValueError(f"missing {event} samples or perf stat total in {directory}")
            scale = run.totals[metric] / (run.sim_cycles * period_sums[event] * len(args.run))
            index = 0 if metric == "instructions" else 1
            for key, period in buckets[metric].items():
                weights[key][index] += period * scale
        trial = {"path": str(directory), "elf_sha256": digest, "sim_cycles": run.sim_cycles,
                 "window": run.window, "running_percent": run.running,
                 "sample_counts": counts, "sample_period_sums": period_sums,
                 "perf_stat_totals": run.totals,
                 **dict(zip(METRICS, [run.totals[key] / run.sim_cycles for key in ("instructions", "cycles")]))}
        trials.append(trial)
    return weights, {address: votes.most_common(1)[0][0]
                     for address, votes in occurrences.items()}, trials


def symbolize(args, addresses):
    address_file = args.out / "symbolizer-input.txt"
    address_file.write_text("".join(f"{address:#x}\n" for address in addresses))
    command = [args.symbolizer, f"--obj={args.elf}", "--output-style=JSON", "--inlines", "--no-demangle"]
    locations = {}
    with address_file.open() as stream, subprocess.Popen(command, stdin=stream, text=True,
                                                         stdout=subprocess.PIPE) as process:
        for raw in process.stdout:
            parsed = json.loads(raw)
            for record in parsed if isinstance(parsed, list) else (parsed,):
                if not record.get("Address"):
                    raise ValueError(f"unexpected llvm-symbolizer result {raw[:500]!r}")
                address = int(record["Address"], 16)
                frames = [(frame["FileName"], frame["Line"], frame.get("Column", 0), frame["FunctionName"])
                          for frame in record.get("Symbol", [])]
                generated = [frame for frame in frames
                             if frame[1] and FILE_NAME.fullmatch(Path(frame[0]).name)]
                location = next((frame for frame in generated if frame[0].endswith(".cpp")), None)
                fallback = generated or frames or [("", 0, 0, "")]
                locations[address] = location or fallback[0]
        if process.wait():
            raise RuntimeError(f"llvm-symbolizer failed for {args.elf}")
    if set(locations) != set(addresses):
        raise ValueError("llvm-symbolizer emitted a different address set")
    return locations


def source_lines(model, locations):
    wanted = defaultdict(set)
    for file, line, _, _ in locations.values():
        name = Path(file).name
        if line and FILE_NAME.fullmatch(name):
            wanted[name].add(line)
    for name, lines in wanted.items():
        last = max(lines)
        with (model / name).open() as stream:
            for number, code in enumerate(stream, 1):
                if number in lines:
                    yield name, number, code.rstrip("\n")
                if number >= last:
                    break


class Hierarchy:
    def __init__(self, fir):
        self.firrtl = Firrtl(fir, declarations=True)

    @lru_cache(maxsize=262144)
    def owner(self, name):
        if name in SYSTEM_NAMES or name in SIGNAL_OPERATIONS:
            return None
        name = signal_name(name)
        parts = tuple(name.split("__DOT__"))
        module = self.firrtl.top
        depth = 0
        for part in parts[:-1]:
            child = self.firrtl.modules[module].get(part)
            if child is None:
                break
            module = child
            depth += 1
        if depth == 0 and parts[0] not in self.firrtl.declarations[module]:
            # Root signals must be declared. Most generated infrastructure has no prefix.
            if not parts[0].startswith(("PRINTF_", "ASSERT_", "STOP_")):
                return None
        if depth == 0 and parts[0] in self.firrtl.modules[module] and len(parts) == 1:
            return None
        instance = (self.firrtl.top, *parts[:depth])
        return Owner(module, whole_path(instance), whole_subsystem(instance))

    def source_attribution(self, raw):
        code = STRING.sub('""', raw).split("//", 1)[0].strip()
        endpoint = "logEndpoint__DOT__" in code
        if ENTRY.match(code):
            return Attribution("entry", endpoint_signal=endpoint)
        if (ACTIVE_NAME.search(code) or SNAPSHOT.search(code)
                or re.match(r"(?:bool|uint\d+_t)\s+cond_", code)):
            return Attribution("activity", endpoint_signal=endpoint)
        if DISPATCH.search(code) or code in ("}", "{", "};", "return;", "", "else {", "} else {"):
            return Attribution("dispatch", endpoint_signal=endpoint)

        resolved = {}
        for found in IDENTIFIER.findall(code):
            if owner := self.owner(found):
                resolved[signal_name(found)] = owner
        signals = tuple(resolved.items())

        destinations = set()
        for statement in code.split(";"):
            if not (assignment := ASSIGNMENT.search(statement)):
                continue
            left = statement[:assignment.start()].strip()
            # Ignore indices on the left and conditions before inline assignments.
            left = re.sub(r"\[[^\[\]]*\]", "", left)
            while "[" in left:
                shortened = re.sub(r"\[[^\[\]]*\]", "", left)
                if shortened == left:
                    break
                left = shortened
            identifiers = IDENTIFIER.findall(left)
            if identifiers and (owner := self.owner(identifiers[-1])):
                destinations.add(owner)
        if len(destinations) == 1:
            return Attribution("assignment", next(iter(destinations)), signals, endpoint)
        if len(destinations) > 1:
            return Attribution("ambiguous_write", None, signals, endpoint)
        if len(owners := set(resolved.values())) == 1:
            return Attribution("single_read_owner", next(iter(owners)), signals, endpoint)
        return Attribution("model_unowned", None, signals, endpoint)


def add(table, key, index, numbers, factor=1.0):
    for i, number in enumerate(numbers):
        table[key][index + i * 2] += number * factor


def account(attribution, numbers, modules, subsystems, residuals):
    if owner := attribution.main:
        add(modules, owner.module, 0, numbers)
        add(subsystems, owner.subsystem, 0, numbers)
    else:
        add(residuals, attribution.kind, 0, numbers)

    if attribution.signals:
        fraction = 1 / len(attribution.signals)
        for _, owner in attribution.signals:
            add(modules, owner.module, 1, numbers, fraction)
            add(subsystems, owner.subsystem, 1, numbers, fraction)
    else:
        add(residuals, attribution.kind, 1, numbers)


def metric_dict(numbers):
    return dict(zip(COLUMNS, numbers))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--elf", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--fir", type=Path, required=True)
    parser.add_argument("--run", action="append", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--symbolizer", default="llvm-symbolizer")
    parser.add_argument("--audit-seed", type=int, default=540058)
    args = parser.parse_args()
    if len(args.run) != 2 or len(set(args.run)) != 2:
        parser.error("provide two different --run directories")
    args.out.mkdir(parents=True, exist_ok=True)

    weights, symbols, trials = collect_samples(args, executable_segments(args.elf))
    addresses = sorted(address for address in weights if isinstance(address, int))
    print(f"Normalized two trials. Symbolizing {len(addresses):,} distinct ELF IPs.", flush=True)
    locations = symbolize(args, addresses)

    hierarchy = Hierarchy(args.fir)
    source = {}
    for file, line, code in source_lines(args.model, locations):
        source[file, line] = hierarchy.source_attribution(code), code.strip()
    print(f"Classified {len(source):,} generated source lines.", flush=True)

    def blank():
        return [0.0] * len(COLUMNS)

    modules, subsystems, residuals = (defaultdict(blank) for _ in range(3))
    endpoint_residual = defaultdict(blank)
    classifications = {}
    covered = Counter()
    for key, numbers in weights.items():
        if not isinstance(key, int):
            classification = Attribution(key)
        else:
            file, line, column, symbolizer_symbol = locations[key]
            symbol = symbols[key] or symbolizer_symbol
            point = (Path(file).name, line)
            classification, code = source.get(point, (None, ""))
            if classification:
                covered["generated_source_ips"] += 1
            elif MODEL_SYMBOL.search(symbolizer_symbol) or MODEL_SYMBOL.search(symbol):
                classification = Attribution("model_unmapped")
            elif line and Path(file).suffix in SOURCE_SUFFIX:
                classification = Attribution("driver")
            elif symbol not in ("", "[unknown]", "??"):
                classification = Attribution("driver")
            else:
                classification = Attribution("elf_unmapped")
            classifications[key] = classification, symbol, file, line, column, code
            if classification.endpoint_signal and classification.main is None:
                add(endpoint_residual, classification.kind, 0, numbers)
                if not classification.signals:
                    add(endpoint_residual, classification.kind, 1, numbers)
        account(classification, numbers, modules, subsystems, residuals)

    computed = {}
    totals = [math.fsum(trial[key] for trial in trials) / len(trials) for key in METRICS]
    for name, groups in (("modules", modules), ("subsystems", subsystems)):
        sums = [math.fsum(row[index] for row in groups.values())
                + math.fsum(row[index] for row in residuals.values()) for index in range(len(COLUMNS))]
        if any(not math.isclose(actual, expected, rel_tol=1e-11, abs_tol=1e-6)
               for actual, expected in zip(sums, [totals[0], totals[0], totals[1], totals[1]])):
            raise ValueError(f"unreconciled perf stat totals in {name}: {sums} vs {totals}")
        computed[name] = metric_dict(sums)

    for name, key, groups in (("modules", "module", modules), ("subsystems", "instance_path", subsystems),
                              ("residual", "kind", residuals),
                              ("endpoint-source-residual", "kind", endpoint_residual)):
        write_tsv(args.out / f"{name}.tsv", [key, *COLUMNS],
                  ((value, *(f"{item:.12g}" for item in numbers))
                   for value, numbers in sorted(groups.items(), key=lambda pair: (-pair[1][2], pair[0]))))

    audit_ip = sorted(random.Random(args.audit_seed).sample(addresses, min(20, len(addresses))))
    def describe(address, full_source):
        classification, symbol, file, line, column, code = classifications[address]
        owner = classification.main
        return (f"{address:#x}", classification.kind, symbol, file, line, column,
                owner.module if owner else "", owner.instance if owner else "", owner.subsystem if owner else "",
                *[f"{value:.12g}" for value in weights[address]],
                " | ".join(f"{signal}={where.instance}" for signal, where in classification.signals),
                code if full_source else code[:500])

    columns = ("ip", "kind", "symbol", "file", "line", "column", "module", "instance_path", "subsystem",
               *METRICS, "split_signals", "source")
    write_tsv(args.out / "audit.tsv", columns, (describe(address, True) for address in audit_ip))
    write_tsv(args.out / "sampled-ips.tsv", columns,
              (describe(address, False) for address in addresses))
    write_tsv(args.out / "endpoint-ips.tsv", columns,
              (describe(address, True) for address in addresses if classifications[address][0].endpoint_signal))

    summary = {"totals": dict(zip(METRICS, totals)), "reconciled": computed,
               "trials": trials, "residual": {key: metric_dict(value) for key, value in residuals.items()},
               "distinct_main_elf_ips": len(addresses), "generated_source_lines": len(source),
               **covered, "audit_seed": args.audit_seed, "audit_size": len(audit_ip)}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
