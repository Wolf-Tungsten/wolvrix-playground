"""Find repeated statement blocks in the F48 frontier's archived giant cohort."""

from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import ast
from functools import lru_cache
import multiprocessing
import operator
import re

from isomorphism_cpp import (
    TARGETS, bracket_end, canonicalize, compact_index, constant_index,
    local_type_map, read_source, statement_count as count_statements,
)
from isomorphism_layout import describe_layout


MIN_REPEATS = 8
MAX_SIBLINGS = 128
VERIFICATION_MULTIPLIER = 4
MASK = (1 << 64) - 1
BASE = 104729
SEED_WIDTHS = (1, 2, 4, 8, 16, 32, 64, MAX_SIBLINGS)
SEED_POWERS = [pow(BASE, width, 1 << 64) for width in range(MAX_SIBLINGS + 1)]

_PLACEHOLDER = re.compile(
    r"\b(?:val_\w+|op_\w+|[A-Za-z_]\w*_t\d+)\b"
    r"|\b(?:0[xX][0-9A-Fa-f]+|[0-9]+)[uUlL]*\b"
)
_BRACE_OR_STRING = re.compile(r'''"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[{}]''')
_SCRATCH_DECL = re.compile(r"^[\w:<> ,]+ (?:val_\w+|op_\w+|\w+_t\d+)\{\};$")
_NON_STATEMENT = {"{", "}", "};", "} else {", "else", "else {"}
_REFERENCE = re.compile(
    r"\b(?:(?P<root>committed_state_value|next_state|compute_boundary_value|"
    r"next_array_rows|chunkFrame|localFrame)\.(?P<member>\w+(?:\.dirty)?)"
    r"|(?P<name>[A-Za-z_]\w*))\b"
)
_ACCESS = re.compile(r"\s*(\+\+|--|[+*/%&|^\-]?=(?!=)|\s*\.fill\s*\()")
_STRIP_CASTS = re.compile(r"static_cast<(?:std::\w+|\w+)>|\((?:std::\w+|bool)\)|\bU?INT\d+_C")
_INTEGER_SUFFIX = re.compile(r"\b(0x[0-9a-fA-F]+|[0-9]+)[uUlL]+\b")
_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Mod: operator.mod, ast.BitAnd: operator.and_, ast.BitOr: operator.or_,
           ast.BitXor: operator.xor}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_KINDS = ("array_index_only", "distinct_scalar_members", "other")


def statement_count(code):
    return int(bool(code) and code not in _NON_STATEMENT)


def sibling_scopes(entries):
    """Return mutable [start, end] source spans of siblings at each lexical scope."""
    siblings = []
    stack = [(siblings, None)]
    scopes = [siblings]
    for index, (_, code) in enumerate(entries):
        if code.startswith("}"):
            opening = stack[-1][1]
        else:
            opening = [index, index + 1]
            stack[-1][0].append(opening)

        # Intra-line braces (including scalar/array initializers) cancel here.
        if '{' not in code and '}' not in code:
            continue
        braces = code.count('{') - code.count('}')
        branch = code.startswith("}") and code.endswith("{") and braces == 0
        if ('"' in code or "'" in code) and (braces or branch):
            tokens = _BRACE_OR_STRING.findall(code)
            braces = tokens.count('{') - tokens.count('}')
        if branch or braces < 0:
            for _ in range(1 if branch else -braces):
                if len(stack) == 1:
                    break
                _, closed = stack.pop()
                closed[1] = index + 1
                opening = closed
        for _ in range(1 if branch else max(braces, 0)):
            if opening is None:
                break
            children = []
            stack.append((children, opening))
            scopes.append(children)
    for _, unclosed in stack[1:]:
        unclosed[1] = len(entries)
    return scopes


def prefix_hash(values):
    result = [0]
    for value in values:
        result.append((result[-1] * BASE + value) & MASK)
    return result


def span_hash(prefix, begin, end, power):
    return (prefix[end] - prefix[begin] * power) & MASK


def candidate_widths(units, prefix, minimum):
    """Take widths from adjacent matching spans and a few fixed search widths."""
    nearby = defaultdict(list)
    distances = Counter()
    for index, unit in enumerate(units):
        previous = nearby[unit]
        for earlier in reversed(previous[-12:]):
            width = index - earlier
            if width > MAX_SIBLINGS or index + width > len(units):
                continue
            power = SEED_POWERS[width]
            if span_hash(prefix, earlier, index, power) == span_hash(prefix, index, index + width, power):
                distances[width] += 1
        previous.append(index)
    inferred = {width for width, count in distances.items() if count >= minimum - 1}
    return sorted(inferred.union(SEED_WIDTHS))


def candidate_families(entries, minimum):
    """Find runs of equal loose fingerprints with disjoint source intervals."""
    shapes = prefix_hash(hash(_PLACEHOLDER.sub("@", code)) for _, code in entries)
    statement_prefix = [0]
    work_prefix = [0]
    for _, code in entries:
        statement_prefix.append(statement_prefix[-1] + statement_count(code))
        work_prefix.append(work_prefix[-1] + statement_count(code) - bool(_SCRATCH_DECL.fullmatch(code)))
    candidates = []
    for siblings in sibling_scopes(entries):
        if len(siblings) < minimum:
            continue
        units = [span_hash(shapes, begin, end, pow(BASE, end - begin, 1 << 64))
                 for begin, end in siblings]
        prefix = prefix_hash(units)
        for width in candidate_widths(units, prefix, minimum):
            if width * minimum > len(units):
                break
            hash_groups = defaultdict(list)
            power = SEED_POWERS[width]
            for index in range(len(units) - width + 1):
                begin = siblings[index][0]
                end = siblings[index + width - 1][1]
                if work_prefix[begin] == work_prefix[end]:
                    continue
                key = span_hash(prefix, index, index + width, power)
                hash_groups[key].append((begin, end))
            for windows in hash_groups.values():
                if len(windows) < minimum:
                    continue
                non_overlapping = select_disjoint(windows)
                if len(non_overlapping) >= minimum:
                    begin, end = windows[0]
                    statements = statement_prefix[end] - statement_prefix[begin]
                    candidates.append((statements * len(non_overlapping), statements, windows))
    candidates.sort(key=lambda candidate: (-candidate[0], -candidate[1], candidate[2][0]))
    return candidates, statement_prefix[-1]


def select_disjoint(windows, covered=None):
    result = []
    end_of_last = -1
    for begin, end in windows:
        if begin >= end_of_last and (covered is None or covered.find(b'\x01', begin, end) == -1):
            result.append((begin, end))
            end_of_last = end
    return result


def eval_integer(node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](eval_integer(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return _BINARY[type(node.op)](eval_integer(node.left), eval_integer(node.right))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left, right = eval_integer(node.left), eval_integer(node.right)
        if left >= 0 and right > 0:
            return left // right
    raise ValueError("unsupported index expression")


@lru_cache(maxsize=65536)
def integer_index(expression):
    pieces = _STRIP_CASTS.sub("", expression)
    pieces = _INTEGER_SUFFIX.sub(r"\1", pieces)
    try:
        return eval_integer(ast.parse(pieces, mode="eval").body)
    except (SyntaxError, ValueError, ZeroDivisionError):
        return None


def has_index_stride(keys):
    for indices in zip(*(key[2:] for key in keys)):
        if len(set(indices)) == 1:
            continue
        values = [integer_index(index) for index in indices]
        if any(value is None for value in values):
            return False
        stride = values[1] - values[0]
        if any(value != values[0] + stride * i for i, value in enumerate(values[1:], 1)):
            return False
    return True


def read_and_write_sets(entries, local_types):
    """Read-before-write and write identities for generated assignment syntax."""
    external_reads = set()
    writes = set()
    for _, code in entries:
        reads = set()
        new_writes = set()
        for match in _REFERENCE.finditer(code):
            name = match["name"]
            if name in TARGETS:
                root, member = name, ""
            elif name is not None:
                if name not in local_types:
                    continue
                root, member = "local", name
            else:
                root, member = match["root"], match["member"]
            indices = []
            pos = match.end()
            while pos < len(code) and code[pos] == "[":
                end = bracket_end(code, pos)
                if end is None:
                    break
                index = compact_index(code[pos + 1:end])
                if constant_index(index):
                    value = integer_index(index)
                    indices.append(str(value) if value is not None else index)
                else:
                    # The parent object conservatively aliases any element.
                    pos = end + 1
                    break
                pos = end + 1
            key = (root, member, *indices)
            access = _ACCESS.match(code, pos)
            initialization = (root == "local" and code[pos:] == "{};"
                              and bool(_SCRATCH_DECL.fullmatch(code)))
            if access or initialization:
                new_writes.add(key)
            if not initialization and (not access or access[1] not in {"=", ".fill("}):
                reads.add(key)
        external_reads.update(reads - writes)
        writes.update(new_writes)
    return external_reads, writes


def classify_flow(windows, entries, local_types):
    previous_writes = set()
    previous_write_prefixes = set()
    common_reads = None
    all_reads = set()
    carried = set()
    carried_bookkeeping = set()
    carried_instances = 0
    reads_by_instance = []
    for begin, end in windows:
        reads, writes = read_and_write_sets(entries[begin:end], local_types)
        reads_by_instance.append(reads)
        all_reads.update(reads)
        common_reads = reads if common_reads is None else common_reads & reads
        instance_has_carry = False
        for key in reads:
            if (key in previous_write_prefixes
                or any(key[:count] in previous_writes for count in range(2, len(key) + 1))):
                if key[0] in TARGETS or key[0] == "next_array_rows":
                    carried_bookkeeping.add(key)
                else:
                    carried.add(key)
                    instance_has_carry = True
        carried_instances += instance_has_carry
        previous_writes.update(writes)
        for key in writes:
            previous_write_prefixes.update(key[:size] for size in range(2, len(key) + 1))
    return {
        "direct_value_flow": bool(carried),
        "dependent_instances": carried_instances,
        "carried_value_locations": len(carried),
        "carried_identity_examples": [".".join(key) for key in sorted(carried)[:3]],
        "bookkeeping_byte_overlap": len(carried_bookkeeping),
        "shared_input_locations": len(common_reads or ()),
        "instance_specific_input_locations": len(all_reads - common_reads),
    }, reads_by_instance


def variant_operands(rows, reads_by_instance, types, frame):
    variants = Counter()
    affine = True
    for column in zip(*rows):
        keys = [operand.key for operand in column]
        if len(set(keys)) == 1:
            continue
        operand = column[0]
        if keys[0][0] == "next_array_rows":
            variants["bit_target_or_position"] += 1
        elif operand.kind in {"local", "local_element"}:
            variants["local_temporary"] += 1
            if operand.kind == "local_element" and len({key[1] for key in keys}) == 1:
                variants["same_array_index"] += 1
                affine = affine and has_index_stride(keys)
            elif any(any(key[:2] == read[:2] for read in reads) for key, reads in zip(keys, reads_by_instance)):
                variants["varying_external_local"] += 1
        elif operand.kind.endswith("_element"):
            if len({key[:2] for key in keys}) == 1:
                variants["same_array_index"] += 1
                affine = affine and has_index_stride(keys)
            else:
                variants["distinct_array_members"] += 1
        elif operand.kind in {"bit_byte", "bit_mask", "bit_position"}:
            variants["bit_target_or_position"] += 1
        elif operand.kind == "literal":
            variants["literal"] += 1
        elif operand.kind in {"frame", "frame_local"}:
            variants["varying_frame_member"] += 1
        elif operand.kind in {"state", "next_state", "boundary", "member"}:
            root, field = keys[0][:2]
            type_ = types.get((frame if root == "chunkFrame" else root, field), operand.type)
            variants["distinct_array_members" if "std::array<" in type_ else "distinct_scalar_members"] += 1
        else:
            variants[operand.kind] += 1

    substantive = variants.keys() - {"local_temporary"}
    if "distinct_scalar_members" in substantive:
        category = "distinct_scalar_members"
    elif substantive == {"same_array_index"}:
        category = "array_index_only"
    else:
        category = "other"
    return dict(variants), category, affine and bool(variants["same_array_index"])


def analyze_part(ordinal, filename, chunk, entries, types, minimum):
    candidates, statements = candidate_families(entries, minimum)
    local_types = local_type_map(entries)
    frame = f"chunkFrame_sn_{ordinal}" if chunk is not None else None
    covered = bytearray(len(entries))
    repeats = []
    by_category = Counter()
    affine_without_carry = 0
    verified_lines = 0
    budget_exhausted = False
    for _, _, windows in candidates:
        available = select_disjoint(windows, covered)
        if len(available) < minimum:
            continue
        required = sum(end - begin for begin, end in available)
        if verified_lines + required > VERIFICATION_MULTIPLIER * len(entries):
            budget_exhausted = True
            continue
        verified_lines += required
        exact_groups = defaultdict(list)
        for begin, end in available:
            l1, l2 = canonicalize(entries[begin:end], types, local_types, frame=frame, chunk=chunk)
            if not l2.unknown and l2.operands:
                exact_groups[l2.digest].append(((begin, end), l1.digest, l2))
        for matched in exact_groups.values():
            if len(matched) < minimum:
                continue
            accepted = [window for window, _, _ in matched]
            rows = [shape.operands for _, _, shape in matched]
            flow, reads = classify_flow(accepted, entries, local_types)
            kinds, category, affine = variant_operands(rows, reads, types, frame)
            if not kinds:
                continue
            for begin, end in accepted:
                covered[begin:end] = b"\x01" * (end - begin)
            per_repeat = matched[0][2].statements
            covered_statements = len(accepted) * per_repeat
            by_category[category] += covered_statements
            affine_without_carry += covered_statements * (
                category == "array_index_only" and affine and not flow["direct_value_flow"])
            source_spans = [[entries[begin][0], entries[end - 1][0]] for begin, end in accepted]
            repeats.append({
                "file": filename,
                "chunk": chunk,
                "instances": len(accepted),
                "statements_per_instance": per_repeat,
                "covered_statements": covered_statements,
                "operands_per_instance": len(rows[0]),
                "varying_operands": kinds,
                "category": category,
                "same_array_indices_affine": affine,
                "all_instances_also_match_L1": len({digest for _, digest, _ in matched}) == 1,
                "value_flow": flow,
                "example_source_spans": source_spans[:3],
                "last_source_span": source_spans[-1],
                "unmatched_source_lines_between_spans": sum(
                    next_begin - end - 1 for (_, end), (next_begin, _) in zip(source_spans, source_spans[1:])),
                "rows": rows,
            })
    if statements != count_statements(entries):
        statements = count_statements(entries)
    return statements, repeats, by_category, affine_without_carry, budget_exhausted


_TYPES = None
_LAYOUT = None


def analyze_node(job):
    ordinal, fires, parts = job
    repeats = []
    covered = Counter()
    statements = affine = exhausted_parts = 0
    for filename, chunk, entries in sorted(parts, key=lambda part: part[1] or 0):
        count, found, categories, affine_count, exhausted = analyze_part(
            ordinal, filename, chunk, entries, _TYPES, MIN_REPEATS)
        statements += count
        covered.update(categories)
        repeats.extend(found)
        affine += affine_count
        exhausted_parts += exhausted

    repeats.sort(key=lambda repeat: (-repeat["covered_statements"], -repeat["statements_per_instance"],
                                     repeat["file"], repeat["example_source_spans"][0]))
    single_statement = sum(repeat["covered_statements"] for repeat in repeats
                           if repeat["statements_per_instance"] == 1)
    # Any lower-ranked family from a node cannot enter the global top ten.
    for index, repeat in enumerate(repeats):
        rows = repeat.pop("rows")
        if _LAYOUT is not None and index < 10:
            repeat["addressability"] = describe_layout(rows, _LAYOUT, ordered=True)
    return {
        "ordinal": ordinal,
        "fires": fires,
        "statements": statements,
        "part_count": len(parts),
        "budget_limited_parts": exhausted_parts,
        "repeat_family_count": len(repeats),
        "covered_statements": sum(covered.values()),
        "coverage_share": sum(covered.values()) / statements,
        "single_statement_repeat_statements": single_statement,
        "covered_statements_by_category": {kind: covered[kind] for kind in _KINDS},
        "affine_array_only_no_direct_raw_statements": affine,
        "top_families": repeats[:10],
    }


def measure_giants(giant_ids, ranking, bodies, types, layout, executions, workers):
    """Reuse the whole-node census to find source files for all giant bodies."""
    paths = {row[0] for ordinal in giant_ids for row in bodies[ordinal].values()}
    parts = defaultdict(list)
    for path in sorted(paths):
        for ordinal, chunk, entries in read_source(path):
            if ordinal in giant_ids:
                parts[ordinal].append((path.name, chunk, entries))
    if parts.keys() != giant_ids:
        raise ValueError(f"missing source bodies for R09 giants {sorted(giant_ids - parts.keys())}")
    for ordinal, node_parts in parts.items():
        if {chunk for _, chunk, _ in node_parts} != bodies[ordinal].keys():
            raise ValueError(f"giant {ordinal} bodies did not match the whole-node census")
    costs = {ordinal: executions[ordinal] for ordinal in giant_ids}
    return summarize_giants(parts, ranking, costs, types, layout, workers)


def summarize_giants(parts, top30, costs, types, layout, workers):
    global _TYPES, _LAYOUT
    _TYPES, _LAYOUT = types, layout
    jobs = ((ordinal, costs[ordinal], parts[ordinal]) for ordinal in sorted(costs))
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("fork")) as pool:
            nodes = list(pool.map(analyze_node, jobs, chunksize=1))
    else:
        nodes = list(map(analyze_node, jobs))
    by_ordinal = {node["ordinal"]: node for node in nodes}
    weighted = sum(node["fires"] * node["statements"] for node in nodes)
    coverage = {kind: sum(node["fires"] * node["covered_statements_by_category"][kind] for node in nodes)
                for kind in _KINDS}
    affine = sum(node["fires"] * node["affine_array_only_no_direct_raw_statements"] for node in nodes)
    single_statement = sum(node["fires"] * node["single_statement_repeat_statements"] for node in nodes)
    families = [(node["ordinal"], node["fires"] * repeat["covered_statements"], repeat)
                for node in nodes for repeat in node["top_families"]]
    families.sort(key=lambda entry: (-entry[1], entry[0], entry[2]["example_source_spans"][0]))
    return {
        "cohort_count": len(nodes),
        "minimum_instances": MIN_REPEATS,
        "maximum_sibling_units_per_window": MAX_SIBLINGS,
        "verification_line_budget_multiplier": VERIFICATION_MULTIPLIER,
        "budget_limited_parts": sum(node["budget_limited_parts"] for node in nodes),
        "statements": sum(node["statements"] for node in nodes),
        "executions_x_statements": weighted,
        "coverage": {kind: {"executions_x_statements": count, "share": count / weighted}
                     for kind, count in coverage.items()},
        "combined_repeat_share": sum(coverage.values()) / weighted,
        "single_statement_repeat_share": single_statement / weighted,
        "multi_statement_repeat_share": (sum(coverage.values()) - single_statement) / weighted,
        "affine_array_only_no_direct_raw_share": affine / weighted,
        "giants_with_repeats": sum(bool(node["repeat_family_count"]) for node in nodes),
        "top_30": [by_ordinal[ordinal] for ordinal in top30],
        "top_10_families": [{"ordinal": ordinal, "executions_x_statements": weight, **repeat}
                            for ordinal, weight, repeat in families[:10]],
        "nodes": [{key: value for key, value in node.items() if key != "top_families"} for node in nodes],
    }
