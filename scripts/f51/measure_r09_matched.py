#!/usr/bin/env python3
"""Compare named SimTop logic in retained generated sources and linked binaries."""

import csv
import json
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

WORK = Path("ptmp/firrtl-ingest")
F51 = WORK / "F51"
R09 = F51 / "rounds/R09"
COMPLETE = F51 / "frontier/complete/model"
SINGLE = WORK / "F49/frontier/single-clock/model"
F50_SINGLE = WORK / "F50/single-clock/model"
GSIM = WORK / "F49/gsim/gsim-compile/model"
COUNTS = F51 / "rounds/R07/counting/schedule.nodes.tsv"

CORE = "cpu.l_soc.core_with_l2.core"
IFU = CORE + ".frontend.inner.ifu"
ROB = CORE + ".backend.inner.ctrlBlock.rob"
BPU = CORE + ".frontend.inner.bpu"
L2 = "cpu.l_soc.core_with_l2.l2top.inner.l2cache"
CATEGORIES = ("combination", "register", "memory")


@dataclass(frozen=True)
class Anchor:
    kind: str
    name: str

    @property
    def gsim(self):
        return self.name.replace(".", "__DOT__").encode()

    @property
    def native(self):
        return self.name.replace(".", "$").encode()

    @property
    def native_aliases(self):
        return {self.native, self.native.replace(b"$value_", b"__DOT__value_")}

    @property
    def stems(self):
        return {wolvrix_identifier(name) for name in (self.native, self.name.encode())}


def wolvrix_identifier(name):
    cleaned = re.sub(rb"[^a-zA-Z0-9]+", b"_", name).strip(b"_")
    if len(cleaned) <= 88:
        return cleaned
    digest = 14695981039346656037
    for byte in name:
        digest = ((digest ^ byte) * 1099511628211) & ((1 << 64) - 1)
    return cleaned[:38] + b"_" + cleaned[-28:] + f"_h{digest:x}".encode()


def candidates():
    result = []
    combo_suffixes = {
        ROB: ("allowEnqueue", "allowEnqueueForDispatch", "isEmpty", "_blockCommit_T_7"),
        IFU: ("s1_fire_T_1", "s2_fire_T", "s3_fire", "s2_flush", "s3_flush"),
    }
    for prefix, suffixes in combo_suffixes.items():
        result.extend(Anchor("combination", f"{prefix}.{suffix}") for suffix in suffixes)

    dcache = CORE + ".memBlock.inner.dcache"
    signal = re.compile(
        rb"allowEnqueue|nextReady|Ready|_fire|_ready|doCommit|_blockCommit|_T_2[0-9]|"
        rb"_commitCnt|_deqCnt|_enqCnt|_valid_T|_req_valid|io_out_bits_data|_taken_T|io_.*_valid")
    selected = Counter()
    areas = [IFU, ROB, BPU, dcache, CORE + ".backend.inner.intRegion"]
    prefixes = {area.replace(".", "__DOT__").encode() + b"__DOT__": area for area in areas}
    with (GSIM / "SimTop.h").open("rb") as stream:
        for raw in stream:
            if b"width =" not in raw or b"$NEXT" in raw:
                continue
            match = re.match(rb"\S+ ([\w]+);", raw)
            if not match:
                continue
            member = match[1]
            for prefix, area in prefixes.items():
                if selected[area] < 120 and member.startswith(prefix) and signal.search(member[len(prefix):]):
                    name = member.replace(b"__DOT__", b".").decode()
                    result.append(Anchor("combination", name))
                    selected[area] += 1

    for suffix in ("s1_valid", "s2_valid", "s3_valid_valid", "s3_firstValid",
                   "isFirstInstr", "s1_firstValid", "s2_firstValid", "wbValid",
                   "io_perf_1_value_REG", "io_perf_3_value_REG"):
        result.append(Anchor("register", f"{IFU}.{suffix}"))
    for pointer in ("enq", "deq"):
        for i in range(8):
            result.append(Anchor("register", f"{ROB}.{pointer}PtrGenModule.{pointer}PtrVec.value_{i}"))
    for table in (0, 2, 4, 7):
        for bank in (0, 2):
            name = f"{BPU}.tage.tables_{table}.tage_entry_sram_bank{bank}_way1.array"
            result.append(Anchor("memory", name))
    icache = CORE + ".frontend.inner.icache"
    for bank in (0, 1, 3, 5):
        for way in (0, 1):
            result.append(Anchor("memory", f"{icache}.dataArray.banks_{bank}.ways_{way}.array"))
    for bank in range(4):
        result.append(Anchor("memory", f"{L2}.slices_{bank}.directory.replacer_sram_opt.array"))
    return list(dict.fromkeys(result))


def linked_extents(path):
    pattern = re.compile(r"^([\da-f]+) ([\da-f]+) [tT] (?:GrhSIM_SimTop|SSimTop)::(\w+)\(")
    extents = {}
    with subprocess.Popen(["nm", "-S", "-C", str(path)], stdout=subprocess.PIPE,
                          text=True) as process:
        for raw in process.stdout:
            if match := pattern.match(raw):
                extents[match[3]] = (int(match[1], 16), int(match[2], 16))
        if process.wait():
            raise ValueError(f"nm failed for {path}")
    return extents


def schedule_counts():
    with COUNTS.open() as stream:
        return {f"sn_{row['ordinal']}": sum(int(row[f"exec_{i}"]) for i in range(9))
                for row in csv.DictReader(stream, delimiter="\t")}


@dataclass
class Body:
    file: str
    start: int
    parent: str
    shape: Counter = field(default_factory=Counter)
    hits: dict = field(default_factory=lambda: defaultdict(set))
    named: dict = field(default_factory=lambda: defaultdict(dict))

    @property
    def statements(self):
        return self.shape.total()


WOLV_FN = re.compile(rb"^void GrhSIM_SimTop::(sn_\d+(?:_chunk\d+)?)\(")
WOLV_COMBO = re.compile(rb"(?:(?:compute_boundary_value|chunkFrame)\.)?val_(\w+)_v\d+(?:_computed_t\d+)? = ")
WOLV_STATE = re.compile(rb"^(?:next_state|committed_state_value)\.(op_\w+_grh_(?:registerDecl|latch)_o\d+)")
WOLV_TARGET = re.compile(rb"; target=([^; ]+)")
WOLV_TOKEN = re.compile(rb"\b(?:val_|op_)(\w+?)_(?:v\d+|grhsim_registerWrite\w+_o\d+)")
GSIM_FN = re.compile(rb"^void SSimTop::(subStep\d+)\(")
GSIM_NODE = re.compile(rb"^\s*if\([^\n]*?// id=(\d+)\s*$")
GSIM_DEST = re.compile(rb"^\s*(?:(?:unsigned )?[\w()]+ )?([\w$]+)\s*(?:\[.*?\])*\s* = (?!=)")
GSIM_ELF_INSTRUCTION = re.compile(
    r"^\s*([0-9a-f]+):\s+([0-9a-f ]+?)\s{2,}(\w+)\s*(.*?)\s*$")


def statement_shape(code, model):
    if not code or code.startswith((b"#", b"GRHSIM_PERF", b"if constexpr", b"else {")):
        return None
    if code.startswith((b"if (", b"if(", b"for (", b"for(")):
        return "compare" if (b"!=" in code or b"_changed" in code) else "guard"
    if b";" not in code:
        return None
    if b"activeFlags[" in code or b"pending_bits[" in code or b"oldFlag |=" in code or b"needs_next_round" in code:
        return "activation"
    if b"_next_dirty_" in code or b".mark_row(" in code or b"_next_rows_" in code:
        return "dirty"
    if b"publication_changed" in code or b"boundary_changed" in code or b"$old$" in code or code.startswith(b"bool cond_"):
        return "compare"
    if b"{};" in code or re.fullmatch(rb"[\w ()]+ [\w$]+;", code):
        return "declaration"
    if b"numeric_select(" in code or b"next_state." in code or model == "gsim" and b"$NEXT" in code:
        return "stage"
    if code.startswith(b"committed_state_value.") and b" = " in code:
        return "write"
    if code.startswith(b"compute_boundary_value.") and b" = " in code:
        return "publish"
    return "logic"


def header_fields(path, anchors):
    by_native = {native: item for item in anchors if item.kind != "combination"
                 for native in item.native_aliases}
    fields = {}
    with (path / "grhsim_SimTop.hpp").open("rb") as stream:
        for raw in stream:
            if b"grh.registerDecl symbol=" not in raw and b"grh.latch symbol=" not in raw:
                continue
            match = re.search(rb"\b(op_\w+_o\d+)[;\[{].*? symbol=([^; ]+)", raw)
            if not match:
                continue
            native = match[2].removesuffix(b"$_op_0")
            anchor = by_native.get(native) or by_native.get(native.removesuffix(b"$array"))
            if anchor:
                fields[match[1]] = anchor
    return fields


def scan_grh(path, anchors, model, symbols):
    field_anchors = header_fields(path, anchors)
    combo_stems = {stem: a for a in anchors if a.kind == "combination" for stem in a.stems}
    writer_names = {native: a for a in anchors if a.kind != "combination"
                    for native in a.native_aliases}
    token_anchors = {wolvrix_identifier(native): a for native, a in writer_names.items()}
    token_anchors.update(combo_stems)
    token_anchors.update(field_anchors)
    bodies = {}
    for source in sorted(path.glob("grhsim_SimTop_tu*.cpp")):
        body = None
        level = 0
        reset_dispatch = False
        write_indent = None
        write_anchor = None
        previous = b""
        with source.open("rb") as stream:
            for number, raw in enumerate(stream, 1):
                preceding, previous = previous, raw
                if raw.startswith(b"}"):
                    body = None
                elif raw.startswith(b"void GrhSIM_SimTop::"):
                    match = WOLV_FN.match(raw)
                    if match:
                        function = match[1].decode()
                        parent = function.split("_chunk")[0]
                        if symbols is None or parent in symbols:
                            body = Body(source.name, number, parent)
                            bodies[function] = body
                            level = 0
                            reset_dispatch = b"execution owner=compute/reset_" in preceding
                            write_indent = None
                            write_anchor = None
                if body is None:
                    continue
                code = raw.split(b"/*", 1)[0].strip()
                if code.startswith(b"if constexpr (") and code.endswith(b"{"):
                    level = 1
                    continue
                if level:
                    level += code.count(b"{") - code.count(b"}")
                    continue
                if code.startswith(b"//"):
                    continue
                shape = statement_shape(code, model)
                if shape is None:
                    if write_indent is not None and raw.rstrip() == write_indent + b"}":
                        write_indent = None
                        write_anchor = None
                    continue
                body.shape[shape] += 1
                if reset_dispatch:
                    continue
                named = set()
                if shape in ("logic", "publish"):
                    if (match := WOLV_COMBO.match(code)) and (anchor := combo_stems.get(match[1])):
                        body.hits[anchor].add(number)
                        named.add(anchor)
                if shape in ("guard", "logic") and b"; target=" in raw:
                    if match := WOLV_TARGET.search(raw):
                        native = match[1].removesuffix(b"$_op_0")
                        if anchor := writer_names.get(native) or writer_names.get(native.removesuffix(b"$array")):
                            body.hits[anchor].add(number)
                            named.add(anchor)
                            if code.startswith(b"if") and code.endswith(b"{"):
                                write_anchor = anchor
                                write_indent = raw[:len(raw) - len(raw.lstrip())]
                if b" = " in code and (match := WOLV_STATE.match(code)):
                    if anchor := field_anchors.get(match[1]):
                        body.hits[anchor].add(number)
                        named.add(anchor)
                if write_anchor:
                    named.add(write_anchor)
                if shape in ("compare", "publish", "activation", "dirty", "stage"):
                    for match in WOLV_TOKEN.finditer(code):
                        anchor = token_anchors.get(match[0]) or token_anchors.get(match[1])
                        if anchor:
                            named.add(anchor)
                for anchor in named:
                    body.named[anchor][number] = shape
    return bodies


def scan_gsim(anchors):
    stems = {}
    named_tokens = {}
    for anchor in anchors:
        stem = anchor.gsim
        stems[stem] = anchor
        if anchor.kind == "register":
            stems[stem + b"$NEXT"] = anchor
        if anchor.kind == "memory":
            stems[stem + b"__DOT__array"] = anchor
            stems[stem + b"__DOT__array$NEXT"] = anchor
    for name, anchor in stems.items():
        named_tokens[name] = anchor
        named_tokens[b"cond_" + name] = anchor
    token = re.compile(rb"\b[\w$]+")
    bodies = {}
    source_sizes = Counter()
    for source in sorted(GSIM.glob("SimTop*.cpp")):
        body = None
        function = None
        skip_log = False
        close = b""
        with source.open("rb") as stream:
            for number, raw in enumerate(stream, 1):
                if raw.startswith(b"void "):
                    match = GSIM_FN.match(raw)
                    body = None
                    function = match[1].decode() if match else None
                    continue
                if function is None:
                    continue
                if raw.startswith(b"}"):
                    function = None
                    body = None
                    continue
                code = raw.strip()
                if code.startswith(b"#ifdef ENABLE_LOG"):
                    skip_log = True
                if skip_log:
                    if code == b"#endif":
                        skip_log = False
                    continue
                if match := GSIM_NODE.match(raw):
                    body = Body(source.name, number, function)
                    bodies[int(match[1])] = body
                    close = raw[:len(raw) - len(raw.lstrip())] + b"}"
                    body.shape["guard"] += 1
                    source_sizes[function] += 1
                    continue
                code = code.split(b"//", 1)[0].strip()
                shape = statement_shape(code, "gsim")
                if shape:
                    source_sizes[function] += 1
                if body is None:
                    continue
                if raw.rstrip() == close:
                    body = None
                    continue
                if not shape:
                    continue
                body.shape[shape] += 1
                if (match := GSIM_DEST.match(raw)) and (anchor := stems.get(match[1])):
                    body.hits[anchor].add(number)
                    body.named[anchor][number] = shape
                if shape in ("compare", "activation", "stage"):
                    for match in token.finditer(code):
                        name = match[0].split(b"$old$", 1)[0]
                        if anchor := named_tokens.get(name):
                            body.named[anchor][number] = shape
    return bodies, source_sizes


def body_index(bodies):
    result = defaultdict(set)
    for name, body in bodies.items():
        for anchor in body.hits:
            result[anchor].add(name)
    return result


def named_shapes(bodies, selected):
    shape = Counter()
    for body in bodies:
        lines = {}
        for anchor in selected:
            lines.update(body.named.get(anchor, {}))
        shape.update(lines.values())
    return shape


def grh_cost(index, bodies, children, symbols, selected):
    parents = {bodies[name].parent for anchor in selected for name in index[anchor]}
    functions = [name for parent in parents for name in children[parent]]
    shape = Counter()
    for name in functions:
        shape.update(bodies[name].shape)
    named = named_shapes((bodies[name] for name in functions), selected)
    result = {
        "statements": shape.total(),
        "shape": dict(shape),
        "named_statements": named.total(),
        "named_shape": dict(named),
        "entry_parents": sorted(parents),
    }
    if symbols is not None:
        found = [name for name in functions if name in symbols]
        result.update(bytes=sum(symbols[name][1] for name in found), linked_functions=len(found),
                      inlined_source_chunks=len(functions) - len(found))
    return result


def gsim_cost(index, bodies, totals, symbols, selected):
    chosen = {name for anchor in selected for name in index[anchor]}
    shape = Counter()
    counts = Counter()
    for name in chosen:
        body = bodies[name]
        shape.update(body.shape)
        counts[body.parent] += body.statements
    allocations = [symbols[parent][1] * count / totals[parent] for parent, count in counts.items()]
    named = named_shapes((bodies[name] for name in chosen), selected)
    return {
        "statements": shape.total(),
        "shape": dict(shape),
        "named_statements": named.total(),
        "named_shape": dict(named),
        "bytes": sum(allocations),
        "substeps": len(counts),
        "containing_substep_bytes": sum(symbols[parent][1] for parent in counts),
    }


def build_rows(complete, single, gsim, totals, symbols):
    indices = [body_index(bodies) for bodies in (complete, single, gsim)]
    children = [defaultdict(list), defaultdict(list)]
    for bodies, child_index in zip((complete, single), children):
        for name, body in bodies.items():
            child_index[body.parent].append(name)
    common = set.intersection(*(set(index) for index in indices))
    counts = schedule_counts()
    matches = defaultdict(list)
    for anchor in common:
        parents = {complete[name].parent for name in indices[0][anchor]}
        if anchor.kind == "combination" and not max(counts.get(name, 0) for name in parents):
            continue
        matches[anchor.kind].append(anchor)

    selected = {}
    for kind in CATEGORIES:
        def priority(anchor):
            parents = {complete[name].parent for name in indices[0][anchor]}
            return (-max(counts.get(name, 0) for name in parents), len(parents), anchor.name)

        rows = []
        used = set()
        ordered = sorted(matches[kind], key=priority)
        for anchor in ordered:
            parents = {complete[name].parent for name in indices[0][anchor]}
            if parents <= used:
                continue
            used.update(parents)
            rows.append(anchor)
            if len(rows) == 10:
                break
        rows.extend(anchor for anchor in ordered if anchor not in rows and len(rows) < 10)
        selected[kind] = rows

    def cost(group):
        return {
            "complete": grh_cost(indices[0], complete, children[0], symbols["complete"], group),
            "single": grh_cost(indices[1], single, children[1], symbols["single"], group),
            "gsim": gsim_cost(indices[2], gsim, totals, symbols["gsim"], group),
        }

    output = []
    for kind in CATEGORIES:
        for anchor in selected[kind]:
            row = {"kind": kind, "name": anchor.name, **cost([anchor])}
            row["complete_exec_per_cycle"] = max(
                counts.get(complete[name].parent, 0) for name in indices[0][anchor]) / 50001
            for model, idx, bodies in zip(("complete", "single", "gsim"), indices, (complete, single, gsim)):
                row[model]["locations"] = [
                    f"{bodies[name].file}:{line}"
                    for name in sorted(idx[anchor], key=str)
                    for line in sorted(bodies[name].hits[anchor])
                ]
                row[model]["members"] = sorted(idx[anchor])
            output.append(row)
    summary = {
        kind: {"groups": len(selected[kind]), **cost(selected[kind])}
        for kind in CATEGORIES if selected[kind]
    }
    all_selected = [anchor for group in selected.values() for anchor in group]
    summary["total"] = {"groups": len(all_selected), **cost(all_selected)}
    available = {kind: len(matches[kind]) for kind in CATEGORIES}
    return output, summary, available


def verified_gsim_span(instructions, node, function_start, function_bytes):
    """Select only a contiguous taken guard arm with a jump back to its dispatch."""
    if node % 8 == 7:
        return None
    mask = 1 << (node % 8)
    # Three uint64_t fields precede the uint8_t activeFlags[] member of SSimTop.
    displacement = 24 + node // 8
    reset_arg = re.compile(rf"\$0x0,0x{displacement:x}\(%r\w+\)")
    test_arg = re.compile(rf"\$0x{mask:x},%[a-z0-9]+$")
    next_arg = re.compile(rf"\$0x{2 * mask:x},%[a-z0-9]+$")
    by_address = {address: index for index, (address, _, _, _) in enumerate(instructions)}

    def branch_after(index, mnemonic="jne"):
        if index + 1 >= len(instructions):
            return None
        _, _, actual, argument = instructions[index + 1]
        if actual != mnemonic:
            return None
        return int(argument.split()[0], 16)

    resets = [index for index, (_, _, op, arg) in enumerate(instructions)
              if op == "movb" and reset_arg.fullmatch(arg)]
    if len(resets) != 1:
        return None
    reset = resets[0]
    tests = [(index, arg) for index, (_, _, op, arg) in
             enumerate(instructions[reset + 1:reset + 26], reset + 1)
             if op.startswith("test") and arg.startswith("$") and branch_after(index)]
    for pos, ((index, arg), (next_index, future_arg)) in enumerate(zip(tests, tests[1:])):
        if not test_arg.fullmatch(arg) or not next_arg.fullmatch(future_arg):
            continue
        start_addr, end_addr = branch_after(index), branch_after(next_index)
        if start_addr not in by_address or end_addr not in by_address or end_addr <= start_addr:
            continue
        left, right = by_address[start_addr], by_address[end_addr]
        dispatch = instructions[reset][0]
        cutoff = instructions[next_index][0]
        body = instructions[left:right]
        if not body:
            continue
        # The compiler can repeat the next guard at the end of the taken arm.
        # Exclude those two shared dispatch instructions from the body bytes.
        if (len(body) >= 2 and body[-1][2] in ("je", "jz") and
                body[-2][2].startswith("test") and next_arg.fullmatch(body[-2][3]) and
                pos + 2 < len(tests) and
                int(body[-1][3].split()[0], 16) == instructions[tests[pos + 2][0]][0]):
            end_addr = body[-2][0]
            body = body[:-2]
            last_edge_is_exit = False
        elif body[-1][2] == "jmp":
            last_edge_is_exit = True
        else:
            continue
        edges = [int(operand.split()[0], 16) for _, _, op, operand in body
                 if op.startswith("j") and operand and operand[0] in "0123456789abcdef"]
        if (last_edge_is_exit and (not edges or edges[-1] != cutoff)) or not all(
            start_addr <= target < end_addr or dispatch <= target <= cutoff for target in edges
        ):
            continue
        if not function_start <= start_addr < end_addr <= function_start + function_bytes:
            continue
        guard = instructions[index][1] + instructions[index + 1][1]
        return {"target_address": hex(start_addr), "end_address_exclusive": hex(end_addr),
                "dispatch_reset_address": hex(dispatch),
                "activity_displacement": hex(displacement), "activity_mask": hex(mask),
                "body_bytes": end_addr - start_addr, "body_and_guard_bytes": end_addr - start_addr + guard}
    return None


def verify_gsim_matches(rows, extents):
    binary = GSIM.parent / "emu"
    validated = []
    cache = {}
    for row in rows:
        gsim = row["gsim"]
        if len(gsim["members"]) != 1 or gsim["substeps"] != 1:
            continue
        node = gsim["members"][0]
        location = gsim["locations"][0]
        filename = location.split(":")[0]
        number = int(filename.removeprefix("SimTop").removesuffix(".cpp"))
        function = f"subStep{number - 2}"
        if function not in cache:
            symbol = f"_ZN7SSimTop{len(function)}{function}Ev"
            output = subprocess.check_output(
                ["objdump", "-d", "--insn-width=16", f"--disassemble={symbol}", str(binary)],
                text=True)
            instructions = []
            for raw in output.splitlines():
                if match := GSIM_ELF_INSTRUCTION.match(raw):
                    instructions.append((int(match[1], 16), len(match[2].split()),
                                         match[3], match[4]))
            cache[function] = instructions
        span = verified_gsim_span(cache[function], node, *extents[function])
        if span is not None:
            estimate = gsim["bytes"]
            validated.append({"name": row["name"], "gsim_id": node, "function": function,
                              "statement_estimate_bytes": estimate,
                              "statement_estimate_error_fraction": estimate / span["body_and_guard_bytes"] - 1,
                              **span})
    file = R09 / "matched-gsim-disassembly.json"
    file.write_text(json.dumps(validated, indent=2) + "\n")
    print(f"{file}: {len(validated)} validated branch spans")
    return validated


def add_gsim_bytes(rows, aggregates, verified):
    spans = {item["gsim_id"]: item for item in verified}
    for row in rows:
        gsim = row["gsim"]
        measured = [spans[node] for node in gsim["members"] if node in spans]
        gsim["measured_members"] = [entry["gsim_id"] for entry in measured]
        gsim["bytes_with_disassembly"] = gsim["bytes"] + sum(
            entry["body_and_guard_bytes"] - entry["statement_estimate_bytes"] for entry in measured)
    for category, aggregate in aggregates.items():
        members = {node for row in rows if category == "total" or row["kind"] == category
                   for node in row["gsim"]["members"]}
        measured = [spans[node] for node in sorted(members & spans.keys())]
        aggregate["gsim"]["measured_members"] = len(measured)
        aggregate["gsim"]["bytes_with_disassembly"] = aggregate["gsim"]["bytes"] + sum(
            entry["body_and_guard_bytes"] - entry["statement_estimate_bytes"] for entry in measured)


def add_f50_source(rows, aggregates):
    selected = [Anchor(row["kind"], row["name"]) for row in rows]
    bodies = scan_grh(F50_SINGLE, selected, "single", None)
    index = body_index(bodies)
    children = defaultdict(list)
    for name, body in bodies.items():
        children[body.parent].append(name)
    for row, anchor in zip(rows, selected, strict=True):
        if anchor not in index:
            row["f50_source"] = None
            continue
        result = grh_cost(index, bodies, children, None, [anchor])
        result["locations"] = [
            f"{bodies[name].file}:{line}"
            for name in sorted(index[anchor])
            for line in sorted(bodies[name].hits[anchor])
        ]
        row["f50_source"] = result
    for category, aggregate in aggregates.items():
        present = [item for item in selected if item in index and (category == "total" or item.kind == category)]
        aggregate["f50_source"] = {
            "matched_groups": len(present),
            **grh_cost(index, bodies, children, None, present),
        }


def main():
    anchors = candidates()
    model_paths = {"complete": COMPLETE, "single": SINGLE, "gsim": GSIM}
    binaries = {
        "complete": COMPLETE.parent / "emu/grhsim-compile/emu",
        "single": SINGLE.parent / "emu/grhsim-compile/emu",
        "gsim": GSIM.parent / "emu",
    }
    symbols = {model: linked_extents(path) for model, path in binaries.items()}
    grh = {}
    for model in ("complete", "single"):
        grh[model] = scan_grh(model_paths[model], anchors, model, symbols[model])
        print(model, "parsed", len(grh[model]), flush=True)
    gsim, totals = scan_gsim(anchors)
    print("gsim parsed", len(gsim), flush=True)
    rows, aggregates, available = build_rows(grh["complete"], grh["single"], gsim, totals, symbols)
    add_gsim_bytes(rows, aggregates, verify_gsim_matches(rows, symbols["gsim"]))
    add_f50_source(rows, aggregates)

    result = {
        "models": {model: str(path) for model, path in model_paths.items()},
        "f50_source_model": str(F50_SINGLE),
        "binaries": {model: str(path) for model, path in binaries.items()},
        "method": {
            "source": "Generated active statement/guard lines including declarations, with logging and profiling discarded. "
                      "Anchors resolve exact readable GRH or GSIM assignment/target names.",
            "grh": "Sum linked ELF symbol lengths for Compute functions containing the named result/target "
                   "and their source chunks. Shared single-clock commit functions and global reset-only "
                   "supernodes are outside the normal Compute scope.",
            "gsim": "Use measured linked branch spans where identifiable, and the active statement fraction "
                    "within the linked subStep elsewhere. The bytes field retains the all-estimated result.",
            "f50_source": "Compare the same anchors in the retained F50 source, without linking F49 sizes "
                          "to F50 functions. The single column refers to the paired R04 source and ELF.",
            "coverage": "A group includes all selected functions containing the named anchor. "
                        "Surrounding logic in the extents differs. Category totals deduplicate "
                        "owner functions, and the overall total also deduplicates across categories.",
            "named_statements": "Direct named assignments, matches in change/publication/activation or "
                                "staging expressions, and statements within a named GRH writer guard. "
                                "Shared dependency logic and unnamed activations can fall outside this strict scope.",
        },
        "available": available,
        "aggregate": aggregates,
        "groups": rows,
    }
    (R09 / "matched.json").write_text(json.dumps(result, indent=2) + "\n")
    with (R09 / "matched.tsv").open("w") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerow(["kind", "name", "complete_exec_per_cycle",
                         "complete_stmts", "complete_bytes", "single_stmts", "single_bytes",
                         "gsim_stmts", "gsim_bytes", "gsim_measured_members",
                         "f50_stmts", "f50_named_stmts",
                         "complete_locations", "single_locations", "gsim_locations", "f50_locations"])
        for row in rows:
            f50 = row["f50_source"] or {}
            writer.writerow([row["kind"], row["name"], f"{row['complete_exec_per_cycle']:.4f}",
                             row["complete"]["statements"], row["complete"]["bytes"],
                             row["single"]["statements"], row["single"]["bytes"],
                             row["gsim"]["statements"], round(row["gsim"]["bytes_with_disassembly"]),
                             len(row["gsim"]["measured_members"]),
                             f50.get("statements"), f50.get("named_statements"),
                             *(",".join(row[model]["locations"]) for model in model_paths),
                             ",".join(f50.get("locations", []))])
    print(json.dumps({"available": available, "aggregate": aggregates}, indent=2), flush=True)


if __name__ == "__main__":
    main()
