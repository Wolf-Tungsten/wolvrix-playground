#!/usr/bin/env python3
"""Count R17 graph patterns by streaming the frozen pretty-compact checkpoints."""

import argparse
from array import array
from collections import Counter
import json
from pathlib import Path
import re

KIND = re.compile(rb'"kind": "grh\.([^"]+)"')
VALUE = re.compile(rb'^        \{"id": (\d+), .*?"w": (\d+), "sgn": (true|false), "type": "logic", "domain": "2state"')
OP = re.compile(rb'^        \{"id": (\d+), (?:"sym": "([^"]+)", )?"kind": "(?:grh|grhsim)\.([^"]+)", "in": \[([^]]*)\], "out": \[([^]]*)\]')
PARTITION = re.compile(rb'"grhsim.partition": \{"t": "string\[\]", "vs": \["([^"]+)"(?:, "([^"]+)")?')
SLICE_START = re.compile(rb'"sliceStart": \{"t": "int", "v": (-?\d+)\}')
NEXT_NODE = re.compile(rb'"nextNodeId": (\d+)')
NODE = re.compile(rb'"id": (\d+), .*?"name": "(?:[^"\\]|\\.)*", "ops": \[([^]]*)\]')
ORIGIN = re.compile(rb'op o(\d+) grh\.(concat|sliceStatic|sliceDynamic) symbol=([^;]+);')
BITS = {b'concat', b'sliceStatic', b'sliceDynamic'}
LOGICAL = {b'logicAnd', b'logicOr', b'logicNot', b'eq', b'ne', b'caseEq', b'caseNe',
           b'wildcardEq', b'wildcardNe', b'lt', b'le', b'gt', b'ge', b'reduceAnd',
           b'reduceNand', b'reduceOr', b'reduceNor', b'reduceXor', b'reduceXnor'}
BINARY = {b'bitAnd', b'bitOr', b'bitXor', b'bitXnor', b'add', b'sub', b'mul', b'div', b'mod'}
MASKED = LOGICAL | BINARY | BITS | {b'mux', b'assign', b'bitNot', b'shl', b'lShr', b'aShr', b'replicate'}
SN = re.compile(rb'^\s*void GrhSIM_\w+::sn_(\d+)(?:_(chunk\d+))?\(')
MEMBER = re.compile(rb'\bcompute_boundary_value\.(\w+)')
STORE = re.compile(rb'^\s*compute_boundary_value\.(\w+)\s*=(?!=)')
HEADER = b'      "ops": ['
VALUES = b'      "vals": ['
NODES = b'        "nodes": ['


def rows(path, header):
    end = header[:len(header) - len(header.lstrip())] + b']'
    with path.open("rb", buffering=4 << 20) as stream:
        for line in stream:
            if line.startswith(header):
                break
        else:
            raise ValueError(f"missing section {header!r} in {path}")
        for line in stream:
            if line.startswith(end):
                break
            yield line


def checkpoint_counts(path):
    counts = Counter()
    for line in rows(path, HEADER):
        counts['operations'] += 1
        match = KIND.search(line)
        if match and match[1] in BITS:
            counts[match[1].decode()] += 1
            counts['named_bit_ops'] += b'"sym": "' in line[:match.start()]
    return dict(counts)


def parsed_numbers(text):
    return [int(item) for item in text.split(b', ')] if text else []


def has_padding(width):
    if width > 64:
        return width % 64 != 0
    return width not in (8, 16, 32, 64)


def frontier_graph(path):
    # Dense serialized IDs permit arrays even when the checkpoint is several GB.
    widths = array('i', [0])
    for line in rows(path, VALUES):
        match = VALUE.match(line)
        if not match:
            widths.append(0)
            continue
        value, width, sign = int(match[1]), int(match[2]), match[3] == b'true'
        if value != len(widths):
            raise ValueError("non-dense value IDs")
        if b'"shape": [' in line:
            widths.append(0)
        else:
            widths.append(-width if sign else width)

    partition_ids = {}
    producers = array('I', [0]) * len(widths)
    counts = Counter()
    by_kind = {}
    for line in rows(path, HEADER):
        match = OP.match(line)
        if not match:
            continue
        _, _, kind, input_text, result_text = match.groups()
        location = PARTITION.search(line, match.end())
        if not location:
            continue
        owner = partition_ids.setdefault(location.groups(), len(partition_ids) + 1)
        if result_text and location[1] == b'compute':
            for result in parsed_numbers(result_text):
                producers[result] = owner
        if not input_text or not result_text or kind not in MASKED:
            continue
        results = parsed_numbers(result_text)
        if len(results) != 1:
            continue
        dst = widths[results[0]]
        width = abs(dst)
        if not width:
            continue
        args = [widths[v] for v in parsed_numbers(input_text)]
        if not all(args):
            continue
        pair = by_kind.setdefault(kind.decode(), Counter())
        if kind == b'assign':
            # Equal-type copy bypasses convert(). A wider signed source
            # sign-extends when widened, so its zero high bits are unproved.
            if args[0] != dst:
                pair['mask'] += 1
                pair['proved'] += 0 < args[0] <= width
                pair['proved_with_padding'] += 0 < args[0] <= width and has_padding(width)
            continue
        if len(args) == 2 and kind in BINARY:
            pair['operand_masks'] += 2
            pair['proved_operand_masks'] += sum(0 < arg <= width for arg in args)
            pair['proved_operand_masks_with_padding'] += sum(
                0 < arg <= width and has_padding(width) for arg in args)
        pair['mask'] += 1
        if kind in LOGICAL:
            proved = True
        elif kind in (b'bitAnd', b'bitOr', b'bitXor', b'mux'):
            # These expressions use convert() before the final operation. Its
            # unsigned bit representation is already bounded by result width.
            proved = True
        elif kind == b'lShr':
            # A signed native-width host value may be negative and promote
            # by sign extension before the emitter's unsigned right shift.
            proved = dst > 0 or width > 64 or has_padding(width)
        elif kind == b'concat':
            proved = sum(abs(arg) for arg in args) <= width and all(arg > 0 for arg in args)
        elif kind == b'sliceStatic':
            start = SLICE_START.search(line, match.end())
            proved = bool(start and args[0] > 0 and int(start[1]) >= 0 and
                          args[0] - int(start[1]) <= width)
        else:
            proved = False
        pair['proved'] += proved
        pair['proved_with_padding'] += proved and has_padding(width)

    same_uses = array('I', [0]) * len(widths)
    same_operations = array('I', [0]) * len(widths)
    has_external = bytearray(len(widths))
    for line in rows(path, HEADER):
        match = OP.match(line)
        if not match or not match[4]:
            continue
        location = PARTITION.search(line, match.end())
        if not location:
            continue
        owner = partition_ids[location.groups()]
        local_reads = set()
        for value in parsed_numbers(match[4]):
            producer = producers[value]
            if not producer:
                continue
            if producer == owner:
                same_uses[value] += 1
                local_reads.add(value)
            else:
                has_external[value] = 1
        for value in local_reads:
            same_operations[value] += 1
    for value, external in enumerate(has_external):
        if external:
            counts['compute_values_with_external_consumers'] += 1
            counts['with_same_supernode_consumer'] += same_operations[value] > 0
            counts['same_supernode_consumer_operations'] += same_operations[value]
            counts['same_supernode_operand_uses'] += same_uses[value]
    masks = Counter()
    for pair in by_kind.values():
        masks.update(pair)
    return {'edges': dict(counts), 'mask_total': dict(masks), 'mask_by_operation': by_kind}


def emitter_members(model):
    # An occurrence in another physical chunk still belongs to the same
    # logical supernode. Count that separately from same-function occurrences.
    stores = {}
    reads = Counter()
    chunk_reads = Counter()
    for source in sorted(model.glob("grhsim_SimTop_tu*.cpp")):
        owner = None
        with source.open("rb") as stream:
            for raw in stream:
                if b"::" in raw and (match := SN.match(raw)):
                    owner = int(match[1]), match[2]
                elif raw == b"}\n":
                    owner = None
                if owner is None or b"compute_boundary_value." not in raw:
                    continue
                code = raw.split(b"/*", 1)[0]
                store = STORE.match(code)
                if store:
                    stores[store[1]] = owner
                    code = code[store.end():]
                # Dirty comparisons are part of publication. Count ordinary
                # member consumers, excluding their own publication check.
                if b"_changed_" in code and b" != " in code:
                    continue
                for name in set(MEMBER.findall(code)):
                    if name in stores and stores[name][0] == owner[0]:
                        reads[name] += 1
                        if owner == stores[name]:
                            chunk_reads[name] += 1
    return {
        'stored_members': len(stores),
        'stored_members_with_later_same_supernode_read': len(reads),
        'later_same_supernode_read_lines': reads.total(),
        'stored_members_with_later_same_function_read': len(chunk_reads),
        'later_same_function_read_lines': chunk_reads.total(),
    }


def bit_provenance(checkpoints, model, out):
    """Join explicit pre-pass symbols and surviving split-child membership."""
    before = checkpoints / 'used-bits.json'
    frontier = model / 'xiangshan_grhsim.json'
    with before.open('rb') as stream:
        first_split_id = next(int(match[1]) for line in stream if (match := NEXT_NODE.search(line)))
    before_ops = set()
    for line in rows(before, HEADER):
        if b'"sym": "' not in line or not (match := OP.match(line)) or match[3] not in BITS:
            continue
        before_ops.add((match[2], match[3]))
    split_owned = set()
    for line in rows(frontier, NODES):
        match = NODE.search(line)
        if match and int(match[1]) >= first_split_id:
            split_owned.update(parsed_numbers(match[2]))
    preexisting = set()
    split_associated = set()
    for line in rows(frontier, HEADER):
        match = OP.match(line)
        if match and match[2] and match[3] in BITS:
            key = match[2], match[3]
            if key in before_ops:
                preexisting.add(key)
            if int(match[1]) in split_owned:
                split_associated.add(key)
    classified = {}
    observed = set()
    for source in sorted((model / 'model').glob('grhsim_SimTop_tu*.cpp')):
        with source.open('rb') as stream:
            for raw in stream:
                if b'grh.concat symbol=' not in raw and b'grh.slice' not in raw:
                    continue
                match = ORIGIN.search(raw)
                if not match:
                    continue
                op, kind, symbol = int(match[1]), match[2], match[3]
                observed.add(op)
                key = symbol, kind
                if key in preexisting:
                    classified[op] = 'pre_split_named'
                elif key in split_associated:
                    classified[op] = 'split_child_associated'
    with (out / 'bit-provenance.tsv').open('w') as stream:
        for op, origin in sorted(classified.items()):
            stream.write(f'{op}\t{origin}\n')
    counts = Counter(classified.values())
    counts['unknown'] = len(observed) - len(classified)
    counts['observed'] = len(observed)
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoints', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--only', choices=('used-bits', 'split-nodes', 'emit-members',
                                          'frontier-graph', 'bit-provenance'))
    args = parser.parse_args()
    for name, scan in (
        ('used-bits', lambda: checkpoint_counts(args.checkpoints / 'used-bits.json')),
        ('split-nodes', lambda: checkpoint_counts(args.checkpoints / 'split-nodes.json')),
        ('emit-members', lambda: emitter_members(args.model / 'model')),
        ('frontier-graph', lambda: frontier_graph(args.model / 'xiangshan_grhsim.json')),
        ('bit-provenance', lambda: bit_provenance(args.checkpoints, args.model, args.out)),
    ):
        if args.only and name != args.only:
            continue
        counts = scan()
        (args.out / f'graph-{name}.json').write_text(json.dumps(counts, indent=2) + "\n")
        print(name, counts, flush=True)


if __name__ == '__main__':
    main()
