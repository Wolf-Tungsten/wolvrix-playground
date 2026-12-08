"""Attribute exact AMD IBS branch mispredictions in a GRHSIM replay."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cache
from pathlib import Path
import re

from provenance import (
    CompactOrigins,
    DSO_OFFSET,
    LineTable,
    VIRTUAL_SOURCES,
    disassembly,
    executable_segments,
    function_name,
    tsv_rows,
    write_json,
    write_tsv,
)
from rtl_attribution_capture import branch_misses


PROFILE_WINDOW = re.compile(r"\bROB_PROFILE start_ns=(\d+) end_ns=(\d+)")
CONDITION = re.compile(r"(?:^|[;}])\s*(if|while|switch|for)\s*\((.*)")
ACTIVE_WORD = re.compile(r"\b(?:active_\[|activeWord\b|pending\b)")
WIDE_WORD_LOOP = re.compile(r"(?:\+=\s*64\b|\bword(?:s|Count|Index)?\b)")
WORD_HELPER = re.compile(r"\b(?:getWord|putWord|readWord|stateDiffers)\s*\(")
FLAG_OPS = ("cmp", "test", "and", "or", "xor", "add", "sub", "bt", "inc", "dec", "neg")
KINDS = (
    "activity_guard", "bitmap_ordinal_dispatch", "conditional_write_enable", "wide_word_loop",
    "state_change_check", "publication_change_check", "value_selection", "model_other", "runtime_other",
    "model_unresolved", "unresolved_ip",
)

def parse_window(run_log):
    if run_log is None:
        return None
    windows = PROFILE_WINDOW.findall(run_log.read_text())
    if len(windows) != 1:
        raise ValueError(f"expected one ROB_PROFILE window in {run_log}")
    start, end = map(int, windows[0])
    if start >= end:
        raise ValueError(f"invalid ROB_PROFILE window in {run_log}")
    return start, end


def normalized_misses(path):
    for row in tsv_rows(path):
        if row["event"] != "branch-misses":
            raise ValueError(f"expected exact branch misses in {path}")
        yield tuple(row[key] for key in ("time", "event", "period", "ip", "sym", "dso", "fused"))


def exact_misses(rows, window, audit):
    for timestamp, _, period, ip, symbol, dso, fused in rows:
        nanoseconds = int(timestamp.replace(".", ""))
        if window and not window[0] <= nanoseconds < window[1]:
            audit["exact_misses_outside_window"] += 1
            continue
        yield timestamp, int(period), int(ip, 16), symbol, dso, bool(int(fused))


@dataclass(frozen=True)
class Instruction:
    address: int
    width: int
    assembly: str
    symbol: str
    file: str
    line: int

    @property
    def opcode(self):
        parts = self.assembly.split()
        return parts[1] if parts[0] in {"bnd", "notrack", "rep", "repz"} and len(parts) > 1 else parts[0]

    @property
    def conditional(self):
        return (self.opcode.startswith("j") and not self.opcode.startswith("jmp")) or self.opcode.startswith("loop")

    @property
    def branch(self):
        return self.opcode.startswith(("j", "call", "ret", "loop", "iret"))


def inspect_instructions(elf, addresses):
    """Decode once and retain only each requested IP and its two neighbors."""
    if not addresses:
        return {}
    result = {}
    previous = before_previous = None
    lines = LineTable(elf)
    no_origins = NoOrigins()
    for address, width, assembly, _, symbol, file, line, _, _ in disassembly(elf, lines, no_origins, {}):
        current = (address, width, assembly, symbol, file, line)
        if address in addresses or (previous and previous[0] in addresses) or (
            before_previous and before_previous[0] in addresses
        ):
            selected = [current]
            if address in addresses:
                selected.extend(neighbor for neighbor in (before_previous, previous) if neighbor)
            for start, size, code, name, path, lineno in selected:
                result[start] = Instruction(start, size, code.decode(errors="replace"), name, path, lineno)
        before_previous, previous = previous, current
    return result


class NoOrigins:
    def at(self, file, line):
        return None


def branch_instruction(instructions, address, fused):
    instruction = instructions.get(address)
    if instruction is None:
        return None, "ip_not_on_instruction"
    if instruction.branch:
        return instruction, "sampled_branch"
    if fused and instruction.opcode.startswith(FLAG_OPS):
        following = instructions.get(address + instruction.width)
        if following and following.symbol == instruction.symbol and following.conditional:
            return following, "fused_compare_then_branch"
    return None, "fused_branch_unresolved" if fused else "exact_ip_not_branch"


def source_sites(model, instructions):
    wanted = {insn.line for insn in instructions.values() if insn.file in VIRTUAL_SOURCES and insn.line}
    if not wanted:
        return {}, {}
    origins = CompactOrigins(model / "provenance", None)
    units = defaultdict(list)
    for row in origins.site_rows(wanted):
        units[row["cpp_file"]].append(row)
    result = defaultdict(list)
    for filename, rows in units.items():
        source = (model / filename).read_text().splitlines()
        for row in rows:
            text = source[row["cpp_line"] - 1].strip()
            result[row["line"]].append((row["function"], filename, row["cpp_line"], text))
    return result, {line: origins.get(line) for line in wanted}


def cpp_kind(function, text, purpose):
    if (function.startswith("compute_word_") and text.startswith("switch (")) or (
        function.startswith("p_output_effects") and (
            "switch (" in text or ("dirty" in text and "while (" in text)
        )
    ) or text.startswith(("switch (row)", "while (row < branches")):
        return "bitmap_ordinal_dispatch"
    match = CONDITION.search(text)
    if not match:
        if " ? " in text and " : " in text and not text.startswith("case "):
            return "value_selection"
        return None
    control, condition = match.groups()
    if (function.startswith(("compute_word_", "p_compute")) and ACTIVE_WORD.search(condition)
            and control in {"if", "while"}):
        return "activity_guard"
    if control in {"for", "while"} and WIDE_WORD_LOOP.search(condition):
        return "wide_word_loop"
    if "stateDiffers" in condition or "write_changed" in condition or (
        purpose == "state_write" and "!=" in condition
    ):
        return "state_change_check"
    if control == "if" and (purpose == "state_guard" or "grh_write_enabled_" in condition):
        return "conditional_write_enable"
    if ("next !=" in condition or "std::equal(" in condition or "change_mask" in condition
            or "previous != selected" in condition):
        return "publication_change_check"
    return "model_other"


def classify(insn, comparison, site_map, origins, model, model_symbol):
    if insn.opcode.startswith(("jmp", "call", "ret", "iret")):
        function = function_name(insn.symbol)
        indirect_jump = insn.opcode.startswith("jmp") and "*" in insn.assembly
        if indirect_jump and (
            function.startswith(("compute_word_", "p_output_effects")) or (
                comparison and comparison.file in VIRTUAL_SOURCES and
                any(cpp_kind(site[0], site[3], "dispatch") == "bitmap_ordinal_dispatch"
                    for site in site_map.get(comparison.line, ()))
            )
        ):
            return "bitmap_ordinal_dispatch", "indirect_scheduler_jump", ""
        return ("model_other" if model_symbol else "runtime_other"), "call_return_or_jump", ""

    for location, evidence in ((insn, "branch_dwarf"), (comparison, "compare_dwarf")):
        if location is None:
            continue
        if location.file in VIRTUAL_SOURCES:
            origin = origins.get(location.line)
            purpose = origin.purpose if origin is not None else ""
            function = function_name(insn.symbol)
            sites = site_map.get(location.line, ())
            local = [site for site in sites if site[0] == function]
            candidates = defaultdict(set)
            for site_function, filename, line, source in local or sites:
                kind = cpp_kind(site_function, source, purpose)
                if kind:
                    candidates[kind].add(f"{filename}:{line}: {source}")
            if len(candidates) == 1:
                kind, sources = next(iter(candidates.items()))
                return kind, evidence, " | ".join(sorted(sources)[:3])
            if len(candidates) > 1:
                return "model_unresolved", "ambiguous_cpp_sites", " | ".join(sorted(candidates))
        else:
            filename = model / Path(location.file).name
            if filename.is_file() and filename.suffix in {".hpp", ".cpp"} and location.line:
                lines = physical_lines(filename)
                text = lines[location.line - 1].strip() if location.line <= len(lines) else ""
                match = CONDITION.search(text)
                word_loop = match and match[1] in {"for", "while"} and (
                    WIDE_WORD_LOOP.search(match[2]) or
                    any(WORD_HELPER.search(line) for line in lines[max(0, location.line - 6):location.line - 1])
                )
                if word_loop:
                    return "wide_word_loop", "physical_dwarf", f"{filename.name}:{location.line}: {text}"

    return ("model_unresolved" if model_symbol else "runtime_other"), "unclassified_conditional", ""


@cache
def physical_lines(filename):
    return tuple(filename.read_text().splitlines())


def elf_address(offset, segments):
    for first, last, address in segments:
        if first <= offset < last:
            return address + offset - first
    return None


def model_symbol(symbol, insn):
    return bool(function_name(symbol) or (insn and insn.file in VIRTUAL_SOURCES))


def analyze(args):
    args.out.mkdir(parents=True, exist_ok=True)
    window = parse_window(args.run_log)
    audit = Counter()
    rows = normalized_misses(args.samples) if args.samples else branch_misses(args.perf_tool, audit, args.perf)
    misses = list(exact_misses(rows, window, audit))
    if audit["raw_lost_records"] or audit["lost_records"]:
        write_json(args.out / "ibs-audit.json", dict(audit))
        raise ValueError("IBS recording has lost records")
    if not misses:
        raise ValueError("no exact retired branch mispredictions in IBS capture")

    segments = executable_segments(args.elf)
    address_by_dso = {}
    for dso in {row[4] for row in misses}:
        if (match := DSO_OFFSET.fullmatch(dso)) and Path(match[1]).resolve() == args.elf.resolve():
            address_by_dso[dso] = elf_address(int(match[2], 16), segments)
    addresses = {address for address in address_by_dso.values() if address is not None}
    instructions = inspect_instructions(args.elf, addresses)
    site_map, origins = source_sites(args.model, instructions)
    counts = Counter()
    evidence_counts = Counter()
    sites = Counter()
    precise_rows = []
    replay_branch_samples = 0
    for timestamp, period, ip, symbol, dso, fused in misses:
        address = address_by_dso.get(dso)
        target = None
        precise_ip, precise_dso = ip, dso
        if address is None:
            if (not dso or dso in {"[unknown]", "[unresolved]"} or dso in address_by_dso
                    or Path(dso).resolve() == args.elf.resolve()):
                kind, method = "unresolved_ip", "unmapped_dso_or_elf_offset"
            else:
                kind, method = "runtime_other", "external_dso"
            classification, source = "", ""
        else:
            target, method = branch_instruction(instructions, address, fused)
            if target is None:
                kind, classification, source = "unresolved_ip", "", ""
            else:
                comparison = instructions.get(address) if target.address != address else None
                kind, classification, source = classify(
                    target, comparison, site_map, origins, args.model, model_symbol(symbol, target),
                )
                dso_name = DSO_OFFSET.fullmatch(dso)
                precise_ip = ip + target.address - address
                precise_dso = f"{dso_name[1]}+0x{int(dso_name[2], 16) + target.address - address:x}"
                replay_branch_samples += 1
        precise_rows.append((timestamp, "branch-misses:ibs", period, f"{precise_ip:x}", symbol,
                             precise_dso, "unresolved_ip" if kind == "unresolved_ip" else method, kind))
        counts[kind] += 1
        evidence_counts[(kind, method, classification)] += 1
        sites[(kind, method, classification, hex(address) if address is not None else "", symbol,
               target.assembly if target else "", target.file if target else "", target.line if target else "",
               hex(target.address) if target else "", source)] += 1

    audit["exact_miss_samples_with_replay_branch_ip"] = replay_branch_samples
    audit["exact_miss_samples"] = len(misses)
    audit["sites"] = len(sites)
    if sum(counts.values()) != audit["exact_miss_samples"]:
        raise ValueError("branch categories do not account for every exact miss sample")
    write_json(args.out / "ibs-audit.json", {
        "window_ns": window, **audit,
        "source_evidence": {"/".join(key): count for key, count in sorted(evidence_counts.items())},
    })
    write_tsv(args.out / "branch-kinds.tsv", ("kind", "samples", "share_of_exact_misses"),
              ((kind, counts[kind], f"{counts[kind] / len(misses):.9f}") for kind in KINDS))
    write_tsv(args.out / "branch-sites.tsv",
              ("samples", "kind", "branch_resolution", "classification_evidence", "sample_elf_ip",
               "symbol", "assembly", "dwarf_file", "dwarf_line", "branch_elf_ip", "cpp_sources"),
              ((count, *site) for site, count in sites.most_common()))
    write_tsv(args.out / "ibs-precise-misses.tsv",
              ("time", "event", "period", "ip", "sym", "dso", "ip_resolution", "kind"), precise_rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("elf", "model", "out"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--perf", type=Path)
    source.add_argument("--samples", type=Path)
    parser.add_argument("--perf-tool", default="perf")
    parser.add_argument("--run-log", type=Path)
    analyze(parser.parse_args())
