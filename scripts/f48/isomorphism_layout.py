"""Recover frontier scalar offsets and test per-instance addressability."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
import re
import struct
import subprocess


STATE_ROOTS = ("committed_state_value", "next_state")
ROOTS = (*STATE_ROOTS, "compute_boundary_value", "input_port_last_sampled_value",
         "system_state_value")
DECLARATION = re.compile(r"(?:(?:alignas\((\d+)\)) )?(.+?) (\w+)(?:\{[^}]*\})?;")
GROUP = re.compile(r"    GRHSIM_SCALAR_COMMIT_LAYOUT\((\w+), (\w+)\);")


def aligned(size, alignment):
    return (size + alignment - 1) // alignment * alignment


@cache
def native_layout(type_name):
    if type_name == "bool":
        return 1, 1
    if integer := re.fullmatch(r"std::u?int(8|16|32|64)_t", type_name):
        size = int(integer[1]) // 8
        return size, size
    if wide := re.fullmatch(r"(?:unsigned )?_BitInt\((\d+)\)", type_name):
        width = int(wide[1])
        alignment = min(8, 1 << ((width - 1) // 8).bit_length())
        return aligned((width + 7) // 8, alignment), alignment
    if array := re.fullmatch(r"std::array<(.+),\s*(\d+)>", type_name):
        size, alignment = native_layout(array[1])
        count = int(array[2])
        return (size * count, alignment) if count else (1, 1)
    raise ValueError(f"Unrecognized frontier ABI type: {type_name}")


@dataclass(frozen=True, slots=True)
class Field:
    offset: int
    size: int
    alignment: int
    array: bool


@dataclass(frozen=True, slots=True)
class CommitGroup:
    index: int
    offset: int
    size: int


@dataclass
class Layout:
    fields: dict[str, dict[str, Field]]
    group_for_member: dict[str, CommitGroup]
    verification: dict


def compiled_group_ranges(binary):
    symbols = subprocess.check_output(["nm", "-S", "-C", "--defined-only", binary], text=True)
    matches = [line.split(maxsplit=3) for line in symbols.splitlines()
               if line.endswith("::p_commit_scalars()::groups")]
    if len(matches) != 1:
        raise ValueError(f"Expected one compiled R07 descriptor table in {binary}, found {len(matches)}")
    address, size = (int(token, 16) for token in matches[0][:2])
    segments = subprocess.check_output(["readelf", "-lW", binary], text=True)
    for line in segments.splitlines():
        parts = line.split()
        if not parts or parts[0] != "LOAD":
            continue
        file_offset, virtual_address, _, file_size = map(lambda value: int(value, 16), parts[1:5])
        if virtual_address <= address and address + size <= virtual_address + file_size:
            with binary.open("rb") as stream:
                stream.seek(file_offset + address - virtual_address)
                records = list(struct.iter_unpack("<IIII", stream.read(size)))
            return {i: (offset, nbytes) for i, (offset, nbytes, _, _) in enumerate(records) if nbytes}
    raise ValueError(f"The compiled R07 descriptor table is outside the ELF load segments in {binary}")


def read_layout(header: Path, binary: Path | None = None):
    fields = {}
    endpoints = []
    offset = 0
    root = None
    with header.open() as stream:
        for line in stream:
            if root is None:
                declaration = re.fullmatch(r"    struct (\w+)Type \{\n", line)
                if declaration and declaration[1] in ROOTS:
                    root = declaration[1]
                    assert root not in fields, root
                    fields[root] = {}
                    offset = 0
                if group := GROUP.fullmatch(line.rstrip("\n")):
                    endpoints.append(group.groups())
                continue
            if line == "    };\n":
                root = None
                continue
            if line == f"        {root}Type() = default;\n":
                continue
            parsed = DECLARATION.fullmatch(line.split(" /*", 1)[0].strip())
            if not parsed:
                raise ValueError(f"Unrecognized {root} member declaration: {line.strip()}")
            explicit_alignment, type_name, name = parsed.groups()
            size, alignment = native_layout(type_name)
            alignment = max(alignment, int(explicit_alignment or 1))
            offset = aligned(offset, alignment)
            assert name not in fields[root], (root, name)
            fields[root][name] = Field(offset, size, alignment, type_name.startswith("std::array<"))
            offset += size
    if set(fields) != set(ROOTS) or not endpoints:
        raise ValueError(f"Missing frontier layout declarations or R07 assertions in {header}")

    compiled = compiled_group_ranges(binary) if binary else None
    if compiled is not None and len(compiled) != len(endpoints):
        raise ValueError(f"R07 table and header have different range counts: {len(compiled)} vs {len(endpoints)}")

    member_groups = {}
    curr, nxt = (fields[name] for name in STATE_ROOTS)
    members = iter(curr)
    group_indices = compiled if compiled is not None else range(len(endpoints))
    for group_index, (first, last) in zip(group_indices, endpoints, strict=True):
        if next(members, None) != first:
            raise ValueError(f"Commit groups do not cover the shared state prefix at {first}")
        offset = curr[first].offset
        last_byte = curr[last].offset + curr[last].size
        group = CommitGroup(group_index, offset, last_byte - offset)
        assert offset % 8 == 0, group
        if compiled is not None and compiled[group_index] != (group.offset, group.size):
            raise ValueError(f"ABI reconstruction mismatch in R07 group {group_index}")
        member = first
        while True:
            assert curr[member] == nxt[member] and not curr[member].array, member
            member_groups[member] = group
            if member == last:
                break
            member = next(members)
    return Layout(fields, member_groups, {
        "abi": "Clang 22 x86-64 LP64, including explicit alignas and native _BitInt layout",
        "struct_members": {root: len(members) for root, members in fields.items()},
        "verified_binary_commit_groups": len(compiled or {}),
        "scalar_members_in_commit_groups": len(member_groups),
    })


def current_offsets(matrix):
    """Return row displacements iff all columns are translated equally."""
    displacements = [row[0] - matrix[0][0] for row in matrix]
    if any(value - baseline != displacement for row, displacement in zip(matrix, displacements)
           for value, baseline in zip(row, matrix[0])):
        return None
    return displacements


def arithmetic_stride(displacements, order):
    if displacements is None:
        return None
    ordered = [displacements[i] for i in order]
    stride = ordered[1] - ordered[0]
    if stride and all(value == ordered[0] + i * stride for i, value in enumerate(ordered)):
        return stride
    return None


def packed_rows(rows):
    """Prove a stride by packing disjoint rows of equally sized and aligned units."""
    units_used = set()
    shape = None
    for row in rows:
        roles = {}
        operands = []
        units = []
        for unit, size, alignment, relative in row:
            if unit not in roles:
                roles[unit] = len(units)
                units.append((size, alignment))
            operands.append((roles[unit], relative))
        if units_used.intersection(roles):
            return None
        units_used.update(roles)
        row_shape = (units, operands)
        if shape is None:
            shape = row_shape
        elif shape != row_shape:
            return None
    # Largest alignment first lets the next row naturally supply tail padding.
    offset = 0
    ordered_units = sorted(shape[0], key=lambda item: -item[1])
    for size, alignment in ordered_units:
        offset = aligned(offset, alignment) + size
    return aligned(offset, ordered_units[0][1])


def reordered_offsets(layout, columns, preserve_commit_groups):
    by_storage = {}
    root_storage = {}
    for root, members in columns:
        operand_column = []
        partitions = set()
        for name in members:
            field = layout.fields[root][name]
            group = layout.group_for_member.get(name) if root in STATE_ROOTS and preserve_commit_groups else None
            if group:
                partitions.add("state_commit_prefix")
                operand_column.append((group.index, aligned(group.size, 8), 8, field.offset - group.offset))
            else:
                partitions.add(root)
                operand_column.append((name, field.size, field.alignment, 0))
        if len(partitions) != 1:
            return None
        storage, = partitions
        root_storage.setdefault(root, set()).add(storage)
        by_storage.setdefault(storage, []).append(operand_column)
    if any(len(storages) != 1 for storages in root_storage.values()):
        return None
    strides = {storage: packed_rows(zip(*columns)) for storage, columns in by_storage.items()}
    if any(stride is None for stride in strides.values()):
        return None
    return {root: strides[next(iter(storages))] for root, storages in root_storage.items()}


def prove_reordered_offsets(layout, columns, stats, order, preserve_commit_groups):
    retained = {root: info["current_stride_bytes"] for root, info in stats.items()
                if info["current_stride_bytes"] is not None}
    state_roots = set(STATE_ROOTS) & stats.keys()
    if preserve_commit_groups and not state_roots <= retained.keys():
        for root in state_roots:
            retained.pop(root, None)
    columns = [(root, tuple(names[i] for i in order)) for root, names in columns]
    needed = [(root, names) for root, names in columns if root not in retained]
    projected = reordered_offsets(layout, needed, preserve_commit_groups)
    if projected is not None:
        return retained | projected
    return reordered_offsets(layout, columns, preserve_commit_groups)


def count_range(counts):
    counts = list(counts)
    low, high = min(counts, default=0), max(counts, default=0)
    return low if low == high else [low, high]


def analyze_addressability(layout, rows, ordered=True):
    """Compare aligned scalar references, excluding arrays, literals and temporaries."""
    keys = tuple(rows[0]) if rows else ()
    if any(row.keys() != rows[0].keys() for row in rows[1:]):
        raise ValueError("Addressability needs identical aligned operand roles in every instance")
    scalar_columns = []
    for key in keys:
        root = rows[0][key][0]
        if any(row[key][0] != root for row in rows):
            raise ValueError(f"Addressability operand switches struct: {key}")
        members = tuple(row[key][1] for row in rows)
        scalar_columns.append((root, members))
    # Read/write roles can refer to the same physical member in every row.
    scalar_columns = list(dict.fromkeys(scalar_columns))
    varying = [(root, members) for root, members in scalar_columns if len(set(members)) > 1]
    scalar_counts = count_range(len(set(row.values())) for row in rows)
    varying_counts = count_range(len({(root, members[i]) for root, members in varying})
                                 for i in range(len(rows)))
    report = {
        "instances": len(rows),
        "scalar_operands_per_instance": scalar_counts,
        "varying_scalar_operands_per_instance": varying_counts,
        "fixed_scalar_operands_per_instance": len(scalar_columns) - len(varying),
        "instance_order": "source" if ordered else "any common permutation",
        "structs": {},
    }
    if not varying:
        report.update(classification="no_varying_scalar_members", current_offset_table_entries_per_instance=0,
                      current_grouped_offset_table_entries_per_instance=0)
        return report

    per_root = {}
    for root, members in varying:
        per_root.setdefault(root, []).append(members)
    offsets = {
        root: list(zip(*[[layout.fields[root][name].offset for name in column] for column in columns]))
        for root, columns in per_root.items()
    }
    order = list(range(len(rows)))
    if not ordered:
        anchor = next(iter(offsets.values()))
        order.sort(key=lambda index: anchor[index][0])
    table_counts = [0] * len(rows)
    grouped_table_count = 0
    for root, matrix in offsets.items():
        displacements = current_offsets(matrix)
        stride = arithmetic_stride(displacements, order)
        counts = [len(set(members)) for members in zip(*per_root[root])]
        column_displacements = {tuple(value - column[0] for value in column) for column in zip(*matrix)}
        grouped_entries = sum(arithmetic_stride(shifts, order) is None for shifts in column_displacements)
        grouped_table_count += grouped_entries
        if displacements is None:
            table_counts = [total + count for total, count in zip(table_counts, counts)]
        elif stride is None:
            table_counts = [total + 1 for total in table_counts]
        report["structs"][root] = {
            "varying_scalar_operands_per_instance": count_range(counts),
            "current_common_base": displacements is not None,
            "current_stride_bytes": stride,
            "current_translation_groups": len(column_displacements),
            "current_grouped_offset_table_entries_per_instance": grouped_entries,
            "example_first_column_offsets_bytes": [row[0] for row in matrix[:5]],
        }
    report["current_offset_table_entries_per_instance"] = count_range(table_counts)
    report["current_grouped_offset_table_entries_per_instance"] = grouped_table_count

    if all(item["current_stride_bytes"] is not None for item in report["structs"].values()):
        report["classification"] = "current_stride"
    elif any(len(set(members)) != len(members) for _, members in varying):
        report["classification"] = "no_single_stride_reused_member"
    else:
        preserving = prove_reordered_offsets(layout, varying, report["structs"], order,
                                             preserve_commit_groups=True)
        if preserving is not None:
            report["classification"] = "reorderable_preserving_commit_groups"
            report["reordered_stride_bytes"] = preserving
        else:
            unconstrained = prove_reordered_offsets(layout, varying, report["structs"], order,
                                                    preserve_commit_groups=False)
            if unconstrained is not None:
                report["classification"] = "reorderable_members_commit_groups_unproven"
                report["reordered_stride_bytes"] = unconstrained
            else:
                report["classification"] = "reordering_unproven"
    return report


def describe_layout(rows, layout, ordered=False):
    """Select scalar fields from canonical operand rows using declaration types."""
    scalar_rows = []
    for row in rows:
        scalar = {}
        for i, operand in enumerate(row):
            if len(operand.key) != 2:
                continue
            root, member = operand.key
            field = layout.fields.get(root, {}).get(member)
            if field is not None and not field.array:
                scalar[i] = (root, member)
        scalar_rows.append(scalar)
    return analyze_addressability(layout, scalar_rows, ordered=ordered)
