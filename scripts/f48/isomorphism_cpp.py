"""Canonicalize the emitted single-clock C++ subset without compiling it."""

from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
import re


FUNCTION = re.compile(r"^void \w+::sn_(\d+)(?:_chunk(\d+))?\(")
BATCH = re.compile(r"^void \w+::(compute_active_batch_\d+)\(")
INLINE_GUARD = re.compile(r"^( +)if \(compute_active_flags_(\d+) & UINT8_C\((\d+)\)\) \{")
IDENT = r"[A-Za-z_]\w*"
TYPE = (
    r"(?:const )?(?:unsigned _BitInt\(\d+\)|"
    r"(?:std::)?[A-Za-z_]\w*(?:<[^;{}=]*>)?)(?:\s*[*&])?"
)
DECL = re.compile(r"^(?:alignas\(\d+\) )?(" + TYPE + r")\s+(" + IDENT + r")(?=[;{}=\s])")
STRUCT = re.compile(r"^    struct (\w+?)(?:Type|(?<=\d)) \{$")
SYMBOL = re.compile(r"(?:/\* (?:value v\d+|op o\d+ \S+) symbol=)([^; ]+)")
CHUNK_FRAME = re.compile(r"\b(?:chunkFrame_sn_\d+|localFrame_sn_\d+_chunk\d+)\b")
NUM = r"(?:0[xX][\da-fA-F]+|0[bB][01]+|\d+)(?:[uUlLzZ]+)?"
STRING = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')"""
TOKEN = re.compile(
    r"(?P<member>(?:[A-Za-z_]\w*)\.(?:op_|val_|runtime_|[A-Za-z_]\w*)(?:\w*))"
    r"|(?P<name>(?:val_|op_|runtime_|[A-Za-z_]\w*)\w*)"
    r"|(?P<number>" + NUM + r")|(?P<string>" + STRING + r")"
    r"|(?P<punct><<=|>>=|\+\+|--|==|!=|<=|>=|<<|>>|\|\||&&|[+*/%&|^\-]=|::|->|\S)"
)
CONSTANT_WORDS = frozenset({
    "static_cast", "std", "size_t", "uint8_t", "uint16_t", "uint32_t", "uint64_t",
    "int8_t", "int16_t", "int32_t", "int64_t", "unsigned", "_BitInt",
    "int", "bool", "true", "false", "UINT8_C", "UINT16_C", "UINT32_C", "UINT64_C",
    "INT8_C", "INT16_C", "INT32_C", "INT64_C",
})
TARGETS = frozenset({
    "scalar_next_dirty_", "compute_partition_pending_bits", "compute_active_bits",
    "compute_partition_active_bits",
})
WRITE = re.compile(r"\s*(?:\+\+|--|[+*/%&|^\-]?=(?!=))")
WORD = re.compile(IDENT)
COMPACT = re.compile(r"\s+")
COMMENT = re.compile(STRING + r"|/\*.*?\*/|//.*")
INT_MACRO = re.compile(r"\b(U?INT(?:8|16|32|64)_C)\($")
HEX = re.compile(r"\b(?:0[xX][0-9a-fA-F]+|0[bB][01]+|\d+)")
BIT_TARGET = re.compile(r"(?:\(\*\s*)?(" + IDENT + r")(?=\[|\s*\)|\s*\|=)")
ARRAY_DIRTY = re.compile(r"\b(next_array_rowsType|next_array_rows)\.(" + IDENT + r")\.dirty\[(\d+)\]")
TARGET_READ = re.compile(r"\b(scalar_next_dirty_\[\d+\]|compute_partition_pending_bits\[\d+\])\s*&\s*~?\s*UINT8_C\(")


@dataclass(frozen=True, slots=True)
class Operand:
    kind: str
    type: str
    key: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Shape:
    digest: str
    statements: int
    operands: tuple[Operand, ...]
    unknown: tuple[str, ...]


def header_fields(model):
    """Yield (root, member, C++ type, optional original symbol) from emitted declarations."""
    header = model / "grhsim_SimTop.hpp"
    root = None
    with header.open() as source:
        for line in source:
            if line.startswith("    struct ") and (match := STRUCT.match(line.rstrip())):
                root = match[1]
            elif line.startswith("    };"):
                root = None
            elif root and line.startswith("        "):
                declaration = line.split(" /*", 1)[0].strip()
                if match := DECL.match(declaration):
                    symbol = SYMBOL.search(line)
                    yield root, match[2], COMPACT.sub("", match[1]), symbol[1] if symbol else None


def load_types(model):
    return {(root, member): type_ for root, member, type_, _ in header_fields(model)}


def uncomment(line):
    if "/*" in line or "//" in line:
        return COMMENT.sub(lambda match: " " if match[0].startswith(("//", "/*")) else match[0], line)
    return line


def read_source(path, inline_batches=None):
    """Yield ordinal, chunk number and source-numbered body lines."""
    function = None
    timing_indent = None
    batch_ordinals = None
    inline_indent = None
    batch_locals = {}
    with path.open() as source:
        for number, line in enumerate(source, 1):
            if function is None:
                if match := FUNCTION.match(line):
                    function = (int(match[1]), int(match[2]) if match[2] else None)
                    entries = []
                elif inline_batches and (match := BATCH.match(line)):
                    batch_ordinals = inline_batches.get(match[1])
                    batch_locals = {}
                elif batch_ordinals is not None:
                    if line.startswith("}"):
                        batch_ordinals = None
                    elif match := INLINE_GUARD.match(line):
                        flags, mask = int(match[2]), int(match[3])
                        ordinal = flags * 8 + mask.bit_length() - 1
                        if ordinal in batch_ordinals:
                            function = (ordinal, None)
                            inline_indent = len(match[1])
                            entries = []
                    elif line.startswith("    ") and not line.startswith("        "):
                        code = uncomment(line).strip()
                        if match := DECL.match(code):
                            batch_locals[match[2]] = (number, code)
                continue
            if inline_indent is not None and line.rstrip() == " " * inline_indent + "}":
                used = {name for _, code in entries for name in WORD.findall(code)}
                declarations = [declaration for name, declaration in batch_locals.items() if name in used]
                # The inlined body often ORs the dispatch byte directly.
                declarations = [
                    (n, code) for n, code in declarations if not code.startswith("std::uint8_t compute_active_flags_")
                    and code != "std::uint64_t start{};"
                ]
                yield *function, declarations + entries
                inline_indent = None
                function = None
                continue
            if line.startswith("}"):
                yield *function, entries
                function = None
                continue
            if line.startswith("{"):
                continue
            code = uncomment(line).rstrip()
            if not code:
                continue
            indent = len(code) - len(code.lstrip())
            if timing_indent is not None:
                if indent <= timing_indent:
                    if indent != timing_indent or code.strip() != "}":
                        raise ValueError(f"{path}:{number}: unbalanced timing guard")
                    timing_indent = None
                continue
            text = code.strip()
            if text == "if constexpr (WOLVRIX_GRHSIM_SN_TIMING) {":
                timing_indent = indent
                continue
            if text.startswith("GRHSIM_PERF_COUNT(") or text == "std::uint64_t start{};":
                continue
            entries.append((number, text))
    if function is not None:
        raise ValueError(f"{path}: unterminated supernode {function[0]}")


def local_type_map(entries):
    return {
        match[2]: CHUNK_FRAME.sub("chunkFrameType", COMPACT.sub("", match[1]))
        for _, line in entries
        if (match := DECL.match(line)) and match[1] not in {"return", "else", "case"}
    }


def statement_count(entries):
    return sum(
        line not in {"{", "}", "};", "} else {", "else", "else {"}
        and not line.startswith(("#", "static_assert("))
        and (line.endswith((";", "{")) or line.startswith(("case ", "default:")))
        for _, line in entries
    )


def bracket_end(line, start):
    depth = 1
    for pos in range(start + 1, len(line)):
        if line[pos] == "[":
            depth += 1
        elif line[pos] == "]":
            depth -= 1
            if depth == 0:
                return pos
    return None


@lru_cache(maxsize=32768)
def constant_index(text):
    bare = re.sub(r"(?<!\w)" + NUM + r"(?!\w)", "", text)
    return not any(name not in CONSTANT_WORDS for name in WORD.findall(bare))


@lru_cache(maxsize=8192)
def element_type(type_, dimensions):
    for _ in range(dimensions):
        if type_.startswith("std::array<") and type_.endswith(">"):
            type_ = type_[11:-1].rsplit(",", 1)[0]
        else:
            return type_
    return type_


def compact_index(text):
    return COMPACT.sub("", text)


def add_operand(operands, lookup, kind, type_, key, access=""):
    operand = Operand(kind, type_, key)
    ordinal = lookup.get(operand)
    if ordinal is None:
        ordinal = len(operands)
        lookup[operand] = ordinal
        operands.append(operand)
    return f"@{ordinal}:{kind}:{type_}:{access}"


def canonicalize(entries, types, local_types=None, *, frame=None, chunk=None, chunk_calls=False):
    """Preserve the C++ operator, delimiter and control tree in a token serialization."""
    if local_types is None:
        local_types = local_type_map(entries)
    parts = [(chunk, entries, local_types)]
    return canonicalize_parts(parts, types, frame=frame, chunk_calls=chunk_calls)


def canonicalize_node(parts, types, ordinal):
    """Keep persistent operand identities across one entry and its chunk helpers."""
    typed = [(chunk, entries, local_type_map(entries)) for chunk, entries in parts]
    return canonicalize_parts(typed, types, frame=f"chunkFrame_sn_{ordinal}", chunk_calls=True)


def canonicalize_parts(parts, types, *, frame, chunk_calls):
    hashes = (sha256(), sha256())
    # Literal and nonliteral placeholders have independent numbering so L1
    # address operands still correspond directly to their L2 counterparts.
    operands, numbers = [], []
    lookup, number_lookup = {}, {}
    unknown = set()
    multi_part = len(parts) > 1
    if multi_part:
        tagged = ((chunk, local_types, line) for chunk, entries, local_types in parts
                  for line in [f"<chunk {chunk}>", *(line for _, line in entries)])
    else:
        chunk, entries, local_types = parts[0]
        tagged = ((chunk, local_types, line) for _, line in entries)
    for chunk, local_types, line in tagged:
        if line.startswith("<chunk "):
            for digest in hashes:
                digest.update((line + "\n").encode())
            continue
        left, right = [], []
        pos = 0
        fixed_until = 0
        bit_target = None
        if target := BIT_TARGET.match(line):
            if target[1] in TARGETS or target[1].startswith("compute_active_flags"):
                bit_target = (target[1], line[target.end():].split("]", 1)[0] if line[target.end():].startswith("[") else "")
        if line.startswith("next_array_rows.") and (target := ARRAY_DIRTY.match(line)):
            bit_target = ("next_array_rows", *target.group(2, 3))
        dirty_reads = {match.end(): (match[1],) for match in TARGET_READ.finditer(line)} if "dirty_[" in line else {}
        while token := TOKEN.search(line, pos):
            value = token[0]
            pos = token.end()
            root = member = type_ = kind = None
            if token.lastgroup == "member":
                root, member = value.split(".", 1)
                declaration_root = root
                if root == "chunkFrame":
                    declaration_root = frame
                elif root == "localFrame" and frame and chunk:
                    declaration_root = frame.replace("chunkFrame", "localFrame") + f"_chunk{chunk}"
                type_ = types.get((declaration_root, member))
                if type_:
                    kind = {
                        "committed_state_value": "state",
                        "next_state": "next_state",
                        "compute_boundary_value": "boundary",
                        "chunkFrame": "frame",
                        "localFrame": "frame_local",
                    }.get(root, "member")
                elif member.startswith(("op_", "val_", "runtime_")):
                    unknown.add(value)
            elif token.lastgroup == "name":
                if value in TARGETS:
                    root, member, type_, kind = value, "", "std::uint8_t", "bit_byte"
                elif value.startswith("compute_active_flags"):
                    root, member, type_, kind = "dispatch_active_flags", value, "std::uint8_t", "bit_byte"
                elif value in local_types:
                    root = f"local:{chunk}" if multi_part else "local"
                    member, type_, kind = value, local_types[value], "local"
                elif chunk_calls and re.fullmatch(r"sn_\d+_chunk\d+", value):
                    value = value[value.index("_chunk") + 1:]
                elif CHUNK_FRAME.fullmatch(value):
                    value = "chunkFrameType"
                elif value.startswith(("val_", "runtime_")):
                    unknown.add(value)
            if kind:
                indices = []
                access_end = pos
                while access_end < len(line) and line[access_end] == "[":
                    end = bracket_end(line, access_end)
                    if end is None:
                        break
                    index = line[access_end + 1:end]
                    if not constant_index(index):
                        break
                    indices.append(compact_index(index))
                    access_end = end + 1
                if indices:
                    pos = access_end
                    if kind != "bit_byte":
                        key = (root, member, str(chunk)) if kind == "frame_local" and multi_part else (root, member)
                        base = add_operand(operands, lookup, kind, type_, key, "indexed")
                        type_ = element_type(type_, len(indices))
                        kind += "_element"
                    else:
                        base = ""
                else:
                    base = ""
                access = "write" if WRITE.match(line, pos) else "read"
                key = (root, member, str(chunk), *indices) if kind.startswith("frame_local") and multi_part else (root, member, *indices)
                value = base + add_operand(operands, lookup, kind, type_, key, access)
            elif token.lastgroup == "number" and token.start() >= fixed_until:
                prefix = line[max(0, token.start() - 12):token.start()]
                macro = INT_MACRO.search(prefix)
                suffix = value[len(HEX.match(value)[0]):].lower()
                type_ = macro[1] if macro else ("hex" if value.lower().startswith("0x") else "int") + suffix
                target = dirty_reads.get(token.start(), bit_target)
                if target and macro and macro[1] in {"UINT8_C", "UINT64_C"}:
                    right.append("L" + add_operand(numbers, number_lookup, "bit_mask", type_, (*target, value)))
                    left.append(value)
                    continue
                elif not line.startswith("static_assert("):
                    right.append("L" + add_operand(numbers, number_lookup, "literal", type_, (value,)))
                    left.append(value)
                    continue
            elif value in {"true", "false"}:
                right.append("L" + add_operand(numbers, number_lookup, "literal", "bool", (value,)))
                left.append(value)
                continue
            elif value == "_BitInt" or value in {"array", "get"} and line[max(0, token.start() - 5):token.start()] == "std::":
                opener = pos
                while opener < len(line) and line[opener].isspace():
                    opener += 1
                if opener < len(line) and line[opener] == ("(" if value == "_BitInt" else "<"):
                    closer = ")" if value == "_BitInt" else ">"
                    fixed_until = max(fixed_until, line.find(closer, opener + 1) + 1)
            left.append(value)
            right.append(value)
        for digest, tokens in zip(hashes, (left, right)):
            digest.update((" ".join(tokens) + "\n").encode())
    statements = sum(statement_count(entries) for _, entries, _ in parts)
    gaps = tuple(sorted(unknown))
    return (
        Shape(hashes[0].hexdigest(), statements, tuple(operands), gaps),
        Shape(hashes[1].hexdigest(), statements, tuple(operands + numbers), gaps),
    )
