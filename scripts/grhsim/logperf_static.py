"""Count the standalone models and compare event-staged with R57 attribution."""

import argparse
from collections import defaultdict
import csv
from functools import lru_cache
from heapq import nlargest
import json
from pathlib import Path
import re
import subprocess
import sys
from types import SimpleNamespace

from provenance import (
    FIR_STATEMENT, Firrtl, INSTRUCTION, LineTable, ProvenanceMap,
    disassembly, execute_analysis, fir_lines, function_name, text_symbol_ends, tsv_rows,
    write_json, write_tsv,
)


TOP = "LogPerfEndpoint"
PURPOSES = ("operation", "call", "dispatch", "activity", "boundary", "state_guard",
            "state_write", "persistent_load")
GSIM_ACTIVITY = re.compile(r"\b(?:activeFlags|oldFlag|activateAll|subStep\d+)\b")
GSIM_COMMIT = re.compile(r"^\s*([\w$]+)\s*=\s*\1\$NEXT\s*;")
GSIM_SYMBOL = re.compile(r"^_ZN\d+SLogPerfEndpoint(\d+)(\w+)")
EXAMPLES = {
    "L3_Mem_L3_bank_0_A_channel_fire": ("regreset L3_Mem_L3_bank_0_A_channel_fireCounter :", "connect data_0,"),
    "ftq2icache_fire_1_2": ("node _inRange_T = geq(perfCnt_bore_9966,", "connect data_0_9973,"),
}
GSIM_EXAMPLE_SITES = {
    "L3_Mem_L3_bank_0_A_channel_fire": (
        (3, 80645, 80645), (3, 80654, 80657), (5, 67953, 67953), (5, 67966, 67968),
    ),
    "ftq2icache_fire_1_2": (
        (6, 180987, 180989), (6, 180998, 181002), (5, 94305, 94305),
        (5, 94318, 94322), (7, 123370, 123374),
    ),
}


def read_json(path):
    return json.loads(path.read_text())


def disassembled_text(paths):
    """Count all decoded instructions in the requested ELF .text sections."""
    if not paths:
        raise ValueError("no ELF files to count")
    instructions = decoded_bytes = text_bytes = 0
    for start in range(0, len(paths), 100):
        batch = paths[start:start + 100]
        with subprocess.Popen(["llvm-objdump", "-d", "--section=.text", "--disassemble-zeroes",
                               *batch], stdout=subprocess.PIPE) as process:
            for row in process.stdout:
                if match := INSTRUCTION.match(row):
                    instructions += 1
                    decoded_bytes += (len(match[2]) + 1) // 3
            if process.wait():
                raise ValueError("could not disassemble every ELF .text section")
        sizes = subprocess.check_output(["llvm-size", "-A", "-d", *batch], text=True)
        text_bytes += sum(int(fields[1]) for row in sizes.splitlines()
                          if (fields := row.split()) and fields[0] == ".text")
    if decoded_bytes != text_bytes:
        raise ValueError(f"decoded {decoded_bytes} .text bytes, section sizes sum to {text_bytes}")
    return {"static_instructions": instructions, "text_bytes": text_bytes}


def model_objects(root, allow_partial):
    response = root / "objects.rsp"
    if response.is_file():
        objects = [Path(line) for line in response.read_text().splitlines() if line.strip()]
    elif allow_partial:
        objects = sorted((root / "obj").glob("*.o"))
    else:
        raise ValueError(f"no object response manifest {response}")
    if len(set(objects)) != len(objects) or any(not path.is_file() for path in objects):
        raise ValueError(f"duplicate or missing object in {response}")
    return objects, response.is_file()


def model_shape(root, route):
    if route == "gsim":
        model_path, = (root / "model").glob(f"{TOP}_*Final_Stats.json")
        model = read_json(model_path)
        return {"supernodes": model["supernode_count"],
                "emitted_supernodes": model["emitted_supernode_count"],
                "members": model["supernodes_members"]["sum"], "scope": "Final GSIM graph"}
    partition_path = root / "partition/model.json"
    if not partition_path.exists():
        partition_path = root / "stage2/model.json"  # Frozen F54 model layout.
    partition = read_json(partition_path)
    optimized = read_json(root / "model.json")
    return {"supernodes": len(optimized["node_operations"]), "members": optimized["operations"],
            "partition_supernodes": partition["node_count"], "scope": "Partitioned Compute graph"}


class GsimSource:
    """Classify machine locations from the generated source's explicit operations."""

    def __init__(self, source):
        self.source = source

    @lru_cache(maxsize=8)
    def file(self, name):
        path = self.source / name
        return [""] + path.read_text().splitlines() if path.is_file() else []

    def at(self, file, line):
        lines = self.file(file) if line else ()
        return lines[line] if line < len(lines) else None

    def category(self, symbol, source):
        if source is None:
            return "unmapped"
        match = GSIM_SYMBOL.match(symbol)
        method = match[2][:int(match[1])] if match else ""
        if not method.startswith(("subStep", "step", "set_")):
            return "initialization_runtime_or_driver"
        if GSIM_ACTIVITY.search(source) or "$old$" in source or "cond_" in source:
            return "activity_schedule"
        if GSIM_COMMIT.search(source):
            return "state_commit"
        if method == "step" or method.startswith("set_"):
            return "activity_schedule"
        return "evaluation"


def gsim_attribution(root, binaries, objects, out):
    source = GsimSource(root / "model")
    categories = defaultdict(lambda: [0, 0])
    sites = {
        (f"LogPerfEndpoint{unit}.cpp", line): [name, 0, 0]
        for name, spans in GSIM_EXAMPLE_SITES.items()
        for unit, start, end in spans
        for line in range(start, end + 1)
    }
    for binary in binaries:
        try:
            lines = LineTable(binary)
        except ValueError as error:
            if not str(error).startswith("no linked DWARF rows"):
                raise
            metrics = disassembled_text([str(binary)])
            categories["unmapped"][0] += metrics["static_instructions"]
            categories["unmapped"][1] += metrics["text_bytes"]
            continue
        for _, width, _, section, symbol, file, line, code, padding in disassembly(
                binary, lines, source, text_symbol_ends(binary)[0]):
            if section != ".text":
                continue
            category = "padding" if padding else source.category(symbol, code)
            categories[category][0] += 1
            categories[category][1] += width
            if not padding and (site := sites.get((file, line))):
                site[1] += 1
                site[2] += width
    available = {path.stem for path in objects}
    counters = defaultdict(list)
    for (file, line), (name, instructions, byte_count) in sites.items():
        compiled = Path(file).stem in available
        counters[name].append({
            "file": file, "line": line, "cpp": source.at(file, line),
            "instructions": instructions if compiled else None,
            "text_bytes": byte_count if compiled else None,
        })
    purposes = {name: dict(zip(("static_instructions", "text_bytes"), values))
                for name, values in sorted(categories.items())}
    detail = {"objects": sorted(available), "purposes": purposes, "examples": counters}
    if "LogPerfEndpoint7" not in available:
        unit = source.source / "LogPerfEndpoint7.cpp"
        lines = source.file(unit.name)
        detail["tu7"] = {
            "source_bytes": unit.stat().st_size, "source_lines": len(lines) - 1,
            "function_definitions": [(line, code) for line, code in enumerate(lines)
                                     if code.startswith("void SLogPerfEndpoint::")],
        }
    write_json(out / "gsim-detail.json", detail)
    return purposes


def collect_model(args):
    objects, complete = model_objects(args.model, args.allow_partial)
    result = {
        "route": args.route,
        "model_objects": disassembled_text([str(path) for path in objects]),
        "translation_units": len(objects),
        "model_objects_complete": complete,
        "shape": model_shape(args.model, args.route),
        "fir_statements": read_json(args.manifest)["statements"],
    }
    if complete:
        result["model_objects"]["instructions_per_fir_statement"] = (
            result["model_objects"]["static_instructions"] / result["fir_statements"])
    else:
        result["counted_objects"] = [path.name for path in objects]
        result["missing_objects"] = sorted({path.with_suffix(".o").name
                                            for path in (args.model / "model").glob("*.cpp")}
                                           - set(result["counted_objects"]))
    if args.elf.is_file():
        result["linked_elf"] = disassembled_text([str(args.elf)])
    write_json(args.out, result)
    if args.route == "gsim":
        scope = "linked_elf" if args.elf.is_file() else "model_objects"
        try:
            binaries = [args.elf] if scope == "linked_elf" else objects
            purposes = gsim_attribution(args.model, binaries, objects, args.out.parent)
            for metric in ("static_instructions", "text_bytes"):
                if sum(counts[metric] for counts in purposes.values()) != result[scope][metric]:
                    raise ValueError(f"GSIM purpose counts do not sum to {metric}")
            result[scope]["purposes"] = purposes
        except ValueError as error:
            result[scope]["purpose_error"] = str(error)
        write_json(args.out, result)


def attribution_row(path):
    return next(row for row in tsv_rows(path) if row["module"] == TOP)


def purpose_counts(directory):
    return {row["purpose"]: tuple(float(row[name]) for name in ("static_instructions", "static_bytes"))
            for row in tsv_rows(directory / "module-purpose.tsv") if row["module"] == TOP}


def comparison(out, whole):
    whole_totals = attribution_row(whole / "modules.tsv")
    totals = attribution_row(out / "modules.tsv")
    whole_counts = purpose_counts(whole)
    counts = purpose_counts(out)
    header = ("purpose", "whole_instructions", "standalone_instructions", "instruction_change_pct",
              "whole_instruction_share_pct", "standalone_instruction_share_pct",
              "whole_bytes", "standalone_bytes", "byte_change_pct", "whole_byte_share_pct",
              "standalone_byte_share_pct")

    def display(purpose, whole_values, values):
        fields = [purpose]
        for whole_value, value, metric in zip(whole_values, values, ("static_instructions", "static_bytes")):
            fields.extend((whole_value, value, 100 * (value / whole_value - 1) if whole_value else "",
                           100 * whole_value / float(whole_totals[metric]), 100 * value / float(totals[metric])))
        return fields

    total = tuple(float(totals[key]) for key in ("static_instructions", "static_bytes"))
    whole_total = tuple(float(whole_totals[key]) for key in ("static_instructions", "static_bytes"))
    if not all(total):
        raise ValueError(f"no R60 attributable instructions or bytes for {TOP}")
    purposes = (*PURPOSES, *sorted((whole_counts.keys() | counts.keys()) - set(PURPOSES)))
    rows = [display("total", whole_total, total)]
    rows.extend(display(purpose, whole_counts.get(purpose, (0, 0)), counts.get(purpose, (0, 0)))
                for purpose in purposes)
    write_tsv(out / "r57-comparison.tsv", header, rows)


def top_statements(out, fir):
    entries = [row for row in tsv_rows(out / "statements.tsv") if row["module"] == TOP]
    candidates = fir_lines(fir, {int(row["fir_line"]) for row in entries})
    top = nlargest(20, (row for row in entries
                       if FIR_STATEMENT.match(candidates.get(int(row["fir_line"]), ""))),
                   key=lambda row: (float(row["static_instructions"]), -int(row["fir_line"])))
    header = ("rank", "fir_file", "fir_line", "scala", "static_instructions", "static_bytes",
              "generated_file", "generated_line", "fir_statement")
    rows = ((rank, *(row[key] for key in header[1:-1]), candidates[int(row["fir_line"])])
            for rank, row in enumerate(top, 1))
    write_tsv(out / "top20-static-statements.tsv", header, rows)


def example_lines(fir):
    """Keep each update block and explicit bucket comparisons."""
    selected = {}
    current = None
    found = set()
    with fir.open() as stream:
        for line_number, raw in enumerate(stream, 1):
            statement = raw.strip()
            for name, (start, end) in EXAMPLES.items():
                if statement.startswith(start):
                    current = name
                if current != name:
                    continue
                selected[line_number] = name
                if statement.startswith(end):
                    current = None
                    found.add(name)
            if found == EXAMPLES.keys():
                break
    if found != EXAMPLES.keys():
        raise ValueError(f"could not find FIRRTL updates for {EXAMPLES.keys() - found}")
    return selected


def staged_examples(out, fir, source):
    selected = example_lines(fir)
    statements = fir_lines(fir, set(selected))
    header = ("counter", "purpose", "static_instructions", "static_bytes", "fir_line", "scala",
              "generated_file", "generated_line", "fir_statement", "cpp")
    entries = [row for row in tsv_rows(out / "statement-purpose.tsv")
               if row["module"] == TOP and int(row["fir_line"]) in selected]
    sites = defaultdict(set)
    for row in entries:
        if row["generated_file"] and row["generated_line"]:
            sites[row["generated_file"]].add(int(row["generated_line"]))
    snippets = {file: fir_lines(source / file, lines) for file, lines in sites.items()}
    rows = ((selected[int(row["fir_line"])], *(row[key] for key in header[1:-2]),
             statements[int(row["fir_line"])],
             snippets.get(row["generated_file"], {}).get(int(row["generated_line"] or 0), ""))
            for row in entries)
    write_tsv(out / "event-staged-counter-instructions.tsv", header, rows)


def attribute(args):
    csv.field_size_limit(sys.maxsize)
    mapper = ProvenanceMap(args.model / "model/provenance.tsv")
    firrtl = Firrtl(args.fir, declarations=False)
    options = SimpleNamespace(elf=args.elf, out=args.out, run=[], sample=None, node_counts=None,
                              audit_size=0, ips=False)
    execute_analysis(options, mapper, firrtl)
    comparison(args.out, args.whole)
    top_statements(args.out, args.fir)
    staged_examples(args.out, args.fir, mapper.sources_dir)


def event_input_batches(args):
    mapper = ProvenanceMap(args.model / "model/provenance.tsv")
    counts = defaultdict(lambda: [0, 0])
    functions = set()
    lines = LineTable(args.elf)
    for _, width, _, section, symbol, _, _, origin, padding in disassembly(
            args.elf, lines, mapper, text_symbol_ends(args.elf)[0]):
        function = function_name(symbol)
        if section != ".text" or padding or not function.startswith("p_input_batch_"):
            continue
        functions.add(function)
        key = (bool(origin and origin.module == TOP and origin.line),
               origin.purpose if origin else "unmapped")
        counts[key][0] += 1
        counts[key][1] += width
    if not functions:
        raise ValueError("no input batch functions in event-staged ELF")
    write_json(args.out, {
        "functions": len(functions),
        "rows": [dict(attributed_to_endpoint=attributed, purpose=purpose,
                      static_instructions=values[0], text_bytes=values[1])
                 for (attributed, purpose), values in sorted(counts.items())],
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    model = commands.add_parser("model")
    model.set_defaults(action=collect_model)
    model.add_argument("--route", choices=("gsim", "event-staged"), required=True)
    model.add_argument("--manifest", type=Path, required=True)
    model.add_argument("--allow-partial", action="store_true")
    staged = commands.add_parser("provenance")
    staged.set_defaults(action=attribute)
    staged.add_argument("--fir", type=Path, required=True)
    staged.add_argument("--whole", type=Path, required=True)
    inputs = commands.add_parser("event-input-batches")
    inputs.set_defaults(action=event_input_batches)
    for command in (model, staged, inputs):
        for label in ("model", "elf", "out"):
            command.add_argument(f"--{label}", type=Path, required=True)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
