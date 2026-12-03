"""Classify source statements for sampled branches in the F48 generated model."""

from collections.abc import Mapping
from pathlib import Path
import re

from isomorphism_cpp import NUM, uncomment


PENDING_WORD = "Compute dispatch pending-word guard"
PENDING_BYTE = "Compute dispatch pending-byte test"
PENDING_BIT = "Compute dispatch per-bit test"
EVENT_GATE = "Compute event-gate test"
NBA_DISPATCH = "NBA event dispatch"
NBA_WRITER = "NBA writer"
IN_PLACE_WRITER = "Compute in-place writer"
DIRTY_SCAN = "Scalar commit dirty-word scan"
GROUP_LOOP = "Scalar commit per-group loop"
ACTIVATION_LOOP = "Scalar commit activation loop"
ARRAY_COMMIT = "Generated array commit"
ARRAY_WRITE = "Array/memory write-enable guard"
ARRAY_DIRTY = "Array row dirty marking"
TASK = "System-task/DPI guard"
PUBLICATION = "Publication/activation change-detection guard"
REGISTER_WRITE = "Register next-value reset/enable guard"
HELPER = "Wide-value/helper branch"
NUMERIC_SELECT = "numeric_select"
SHORT_CIRCUIT = "Short-circuit logic/ternary"
COMPILER_LOGIC = "Compiler-introduced branch on select/logic expression"
OTHER = "Other"

CONSTRUCTS = (
    PENDING_WORD, PENDING_BYTE, PENDING_BIT, DIRTY_SCAN, GROUP_LOOP, ACTIVATION_LOOP,
    ARRAY_COMMIT, ARRAY_WRITE, ARRAY_DIRTY, TASK, PUBLICATION, REGISTER_WRITE, HELPER,
    NUMERIC_SELECT, SHORT_CIRCUIT, COMPILER_LOGIC, OTHER,
)

GENERATED_FILE = re.compile(r"grhsim_\w+(?:\.cpp|\.hpp)$")
DISPATCH = re.compile(r"\b(?:compute_active_batch_\d+|p_compute)(?:_chunk\d+)?\b")
BIT_GUARD = re.compile(
    r"^\s*if \((?:compute_active_flags_(\d+)|compute_partition_pending_bits\[(\d+)\])"
    r" & UINT8_C\((\d+)\)\) \{"
)
BYTE_GUARD = re.compile(r"^if \(compute_partition_pending_bits\[\d+\]\)")
CONTROL = re.compile(r"^(?:}\s*else\s+)?(?:if|for|while|switch)\b")
ANNOTATION = re.compile(r"/\*.*?\bgrh(?:sim)?\.([A-Za-z]\w*)\b")
NUMBER = re.compile(r"(?<!\w)" + NUM + r"(?!\w)")
CONSTANT_TERNARY = re.compile(
    r"(?<!\w)" + NUM + r"\)?\s*(?:>=|<=|==|!=|>|<)\s*" + NUM + r"\s*\?"
)
GENERATED_ID = re.compile(r"\b(?:(?:val|op)_\w+|(?:runtime|localFrame|chunkFrame)_sn_\w+)\b")
PARTITION_ID = re.compile(r"\b(compute_active_flags|compute_active_batch|sn)_\d+(?:_chunk\d+)?\b")
LOGIC_EXPR = re.compile(r"==|!=|<=|>=|(?<!&)&(?!&)|(?<!\|)\|(?!\|)|\^|\bgrh\.(?:mux|and|or|not|xor|eq|neq|lt|le|gt|ge)\b")
DIRTY_MARK = re.compile(r"\bnext_array_rows\.[\w.]+(?:\.dirty\[|\.(?:mark_row|full_dirty)\b)")
ARRAY_ASSIGN = re.compile(r"^(?:\w+\.)*(?:val|op)_\w+\[.*\]\s*=(?!=)")
CHANGE_TEST = re.compile(r"(?:_(?:boundary|publication)_changed(?:_t\d+)?\b|\bcompute_boundary_value\.)")


def source_line(lines, line_number):
    """Read from a source line list or a sparse mapping keyed by source line number."""
    if isinstance(lines, Mapping):
        return lines.get(line_number, "")
    return lines[line_number - 1] if 0 < line_number <= len(lines) else ""


def dispatch_ordinal(source):
    match = BIT_GUARD.match(source)
    if match is None:
        return None
    flags, pending, mask = match.groups()
    return int(flags or pending) * 8 + int(mask).bit_length() - 1


def operand_name(match):
    name = match[0]
    if "_leaf_index_" in name or name.endswith("_leaf_index"):
        return "index"
    if "_boundary_changed_" in name or "_publication_changed_" in name:
        return "changed"
    if name.startswith(("chunkFrame_", "localFrame_")):
        return "frame"
    if name.startswith("val_"):
        return "value"
    if name.startswith("runtime_"):
        return "temporary"
    return "member"


def normalize(source):
    source = GENERATED_ID.sub(operand_name, source)
    source = PARTITION_ID.sub(r"\1_#", source)
    source = NUMBER.sub("#", source)
    return " ".join(source.split()) or "<no statement>"


def closing_control(lines, line_number, raw):
    """Find the control header for an attributed closing brace in a compact loop."""
    if raw.strip() != "}":
        return raw
    indent = len(raw) - len(raw.lstrip())
    # A sampled loop back edge can use the location of its closing brace.
    for previous in range(line_number - 1, max(line_number - 64, 0), -1):
        candidate = source_line(lines, previous)
        if not candidate.strip():
            continue
        depth = len(candidate) - len(candidate.lstrip())
        if depth <= indent:
            if depth == indent and CONTROL.match(candidate.lstrip()) and "{" in candidate:
                return candidate
            break
    return raw


def scalar_commit_construct(source):
    if "desc.activation" in source or "activation_targets[" in source or "activation_masks[" in source:
        return ACTIVATION_LOOP
    if "first += 8" in source or "scalar_next_dirty_.data()" in source or "scalar_next_dirty_.size()" in source:
        return DIRTY_SCAN
    return GROUP_LOOP


def guards_array_assignment(lines, line_number, source):
    if not source.startswith(("if (", "} else if (")) or "&&" not in source:
        return False
    # Local next-array updates omit the write-port annotation on their guard.
    return ARRAY_ASSIGN.match(source_line(lines, line_number + 1).lstrip()) is not None


def classify_source(lines, line_number, function, file_name):
    """Return a construct label and normalized statement shape for a branch source line."""
    raw = source_line(lines, line_number)
    if not raw:
        return OTHER, "<no statement>"
    if not GENERATED_FILE.fullmatch(Path(file_name).name):
        return OTHER, normalize(uncomment(raw).strip())

    raw = closing_control(lines, line_number, raw)
    source = uncomment(raw).strip()
    op = ANNOTATION.search(raw)
    op = op[1].lower() if op else ""
    control = CONTROL.match(source)
    construct = OTHER
    if "p_commit_scalars" in function and source.startswith("const auto mask = activation_masks["):
        construct = COMPILER_LOGIC
    elif "p_commit_scalars" in function:
        construct = scalar_commit_construct(source)
    elif re.search(r"\b(?:p_commit(?:_chunk\d+)?|copy_next_\w*|scalar_next_word_pending)\b", function):
        construct = ARRAY_COMMIT
    elif re.search(r"\bp_nba(?:_chunk\d+)?\b", function):
        construct = NBA_DISPATCH
    elif re.search(r"\bnba_block_\d+(?:_chunk\d+)?\b", function):
        construct = NBA_WRITER
    elif DISPATCH.search(function) and control and "event_gate_open_[" in source:
        construct = EVENT_GATE
    elif control and "/* compute writer;" in raw:
        construct = IN_PLACE_WRITER
    elif "PendingArrayBitmap" in function and re.search(r"\bcommit(?:<|\()", function):
        construct = ARRAY_COMMIT
    elif "compute_pending_word" in function or (
        DISPATCH.search(function) and source.startswith("if (compute_pending_word(")
    ):
        construct = PENDING_WORD
    elif dispatch_ordinal(raw) is not None:
        construct = PENDING_BIT
    elif BYTE_GUARD.match(source):
        construct = PENDING_BYTE
    elif control and op in {"registerwritearrayport", "memorywriteport", "memorywrite"}:
        construct = ARRAY_WRITE
    elif control and op == "registerwriteport":
        construct = REGISTER_WRITE
    elif control and op in {"systemtask", "dpiccall"}:
        construct = TASK
    elif DIRTY_MARK.search(source) or "mark_row(" in function:
        construct = ARRAY_DIRTY
    elif source.startswith(("if ", "} else if ")) and CHANGE_TEST.search(source) and (
        "_changed" in source or "!=" in source or "==" in source
    ):
        construct = PUBLICATION
    elif "numeric_select(" in source or "numeric_select" in function:
        construct = NUMERIC_SELECT
    elif (
        "_leaf_index" in source
        or op in {"registerreadarrayport", "memoryreadport", "shl", "shr", "lshr", "ashr"}
        or ("_BitInt(" in source and ("<<" in source or ">>" in source))
    ):
        construct = HELPER
    elif control and "grh.registerReadArrayPort" in source_line(lines, line_number - 1):
        construct = HELPER
    elif guards_array_assignment(lines, line_number, source):
        construct = ARRAY_WRITE
    elif "?" in CONSTANT_TERNARY.sub("", source) or "&&" in source or "||" in source:
        construct = SHORT_CIRCUIT
    elif control and (source.startswith(("for ", "while ")) or Path(file_name).suffix == ".hpp"):
        construct = HELPER
    elif not control and LOGIC_EXPR.search(raw):
        construct = COMPILER_LOGIC
    return construct, normalize(source)
