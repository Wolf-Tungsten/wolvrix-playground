#!/usr/bin/env python3
"""Count linked x86 instruction forms using the R09b a-role attribution."""

import argparse
import csv
import json
import re
import subprocess
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path

from measure_r04_layout import manifest_rows, text_symbols
from measure_r09_attribution import object_text, scan_source
from measure_r09b_complete import CAL_UNITS, INSTRUCTION, checked_calibration, symbol_name
from measure_r09b_complete import WIDE_MEMBER
from measure_r09b_gsim import ARCHIVE, CALIBRATION, member_index, text_relocations
from measure_r09b_gsim import scan_source as scan_gsim
from measure_r09b_inventory import COMPLETE, COMPLETE_MODEL, GSIM, GSIM_MODEL, HISTORICAL, OUTPUT
from measure_static_lines import line_ranges

FORMS = ('reload', 'mask', 'bits', 'stack', 'constant', 'operation', 'other')
REG = re.compile(rb'(?:[er]?(?:ax|bx|cx|dx|si|di|sp|bp)|[abcd][lh]|[sd]il|[sb]pl|r\d+[dwb]?|[xyz]mm\d+)\Z')
ADDRESS = re.compile(rb'\[(r[a-z0-9]+)(?:([+-])(0x[0-9a-f]+))?\]')
IMMEDIATE = re.compile(rb'-?(?:0x[0-9a-f]+|\d+)\Z')
SHIFT = frozenset((b'shl', b'sal', b'shr', b'sar', b'shlx', b'shrx', b'sarx', b'shld', b'shrd'))
EXTRACT = frozenset((b'bextr', b'bzhi', b'pext', b'pdep', b'bt', b'shld', b'shrd'))
ARITHMETIC = frozenset((b'add', b'adc', b'sub', b'sbb', b'mul', b'mulx', b'imul', b'div', b'idiv',
                        b'inc', b'dec', b'neg', b'not', b'and', b'andn', b'or', b'xor', b'cmp',
                        b'test', b'rol', b'ror', b'rorx', b'popcnt', b'lzcnt', b'tzcnt'))
BIT_DEF = re.compile(rb'op o(\d+) grh\.(concat|slice\w*) symbol=([^;]+)')
VAR = re.compile(rb'\b[A-Za-z_0-9]+_v(\d+)\b')
DEF_VALUE = re.compile(rb'/\* value v(\d+) symbol=')
SOURCE_MASK = re.compile(rb'(?<![&]) &(?![&]) (?:UINT(?:8|16|32|64)_C\(|0x)|static_cast<std::u?int(?:8|16|32)_t>')
GSIM_BITS = re.compile(rb'\b(?:BITS|CAT|UINT_CONCAT\d*)\(|(?:<<|>>) \(?[0-9]+')
SCOPE_BYTES = 1 << 24


def reg(operand):
    if not REG.fullmatch(operand):
        return None
    if operand.startswith((b'xmm', b'ymm', b'zmm')):
        return operand[1:]
    if operand.startswith(b'r') and operand[1:2].isdigit():
        return operand.rstrip(b'dwb')
    if len(operand) == 2 and operand[1:2] in b'lh':
        return operand[:1] + b'x'
    if len(operand) == 3 and operand[2:] == b'l':
        return operand[:2]
    return operand[-2:]


def source_info(path, full, kinds=None, wide=None):
    if full:
        _, roles = scan_source(path, kinds, wide, True, folded_writes=True)
    else:
        _, roles, _ = scan_gsim(path, kinds)
    bits, result = {}, {}
    with path.open('rb') as stream:
        for line, raw in enumerate(stream, 1):
            if full:
                match = BIT_DEF.search(raw)
                value = DEF_VALUE.search(raw) if match else None
                if value:
                    bits[value[1]] = (int(match[1]), match[2].decode(), match[3].decode())
                loc = roles.get(line)
                if loc is None:
                    continue
                scope, role = loc
                left, equal, right = raw.partition(b' = ')
                ids = VAR.findall(left) if equal else []
                bit_source = bits.get(ids[-1]) if ids else None
                if match and equal:
                    bit_source = (int(match[1]), match[2].decode(), match[3].decode())
                if bit_source is None and equal and (b' << ' in right or b' >> ' in right):
                    ids = VAR.findall(right)
                    bit_source = next((bits[item] for item in ids if item in bits), None)
                result[line] = (role == 'pc', scope, bit_source, bool(SOURCE_MASK.search(right)))
            elif line in roles:
                code = raw.partition(b'//')[0]
                bit_source = (0, 'slice-or-concat', '') if GSIM_BITS.search(code) else None
                result[line] = (roles[line] == 'logic', None, bit_source, bool(SOURCE_MASK.search(code)))
    return result


def source_map(debug, source, info):
    intervals = sorted((left, right, info[line]) for left, right, file, line in line_ranges(debug)
                       if file == source.name and line in info)
    starts = [left for left, _, _ in intervals]

    def locate(address):
        pos = bisect_right(starts, address) - 1
        if pos >= 0 and address < intervals[pos][1]:
            return intervals[pos][2]
        return False, None, None, False

    return locate


def instructions(binary, start=None, stop=None):
    command = ['objdump', '-d', '-w', '-Mintel', '-j', '.text']
    if start is not None:
        command.extend((f'--start-address={start}', f'--stop-address={stop}'))
    command.append(str(binary))
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        for raw in proc.stdout:
            if match := INSTRUCTION.match(raw):
                yield int(match[1], 16), len(match[2].split()), match[3], match[4].partition(b'#')[0].strip()
        if proc.wait():
            raise ValueError(f'objdump failed for {binary}')


def memory(operand, origins):
    if not (match := ADDRESS.search(operand)):
        return None
    register, sign, offset = match.groups()
    if register == b'rip':
        return None
    base = reg(register)
    offset = int(offset, 16) if offset else 0
    if sign == b'-':
        offset = -offset
    return base, origins.get(base, base), offset


def full_gpr(operand):
    return (operand.startswith(b'r') and reg(operand) is not None
            and operand[-1:] not in (b'd', b'w', b'b'))


def classify(body, locate=None, split_ids=None):
    if split_ids is None:
        split_ids = {}
    # An index into the result lets a following operation relabel a participating shift.
    stores, shifts, origins = {}, {}, {}
    rows = []
    scope_previous = None
    targets = set()
    for address, _, mnemonic, operands in body:
        if mnemonic.startswith((b'j', b'loop')):
            target = operands.split(b' ', 1)[0]
            if re.fullmatch(rb'[a-f0-9]+', target):
                targets.add(int(target, 16))
    for address, size, mnemonic, operands in body:
        is_a, scope, bit_source, source_mask = locate(address) if locate else (None, None, None, False)
        if address in targets or (scope_previous and scope and scope != scope_previous):
            stores.clear()
            shifts.clear()
        if scope:
            scope_previous = scope
        destination, equal, rhs = operands.partition(b',')
        source = rhs.split(b',', 1)[0]
        dest_reg, src_reg = reg(destination), reg(source)
        previous_shift = shifts.get(dest_reg)
        src_shift = shifts.get(src_reg)
        dest_mem, src_mem = memory(destination, origins), memory(source, origins)
        stack = any(item and item[1] == b'sp' for item in (dest_mem, src_mem))
        form, detail = 'other', None
        is_branch = mnemonic.startswith((b'j', b'loop', b'ret'))
        is_call = mnemonic.startswith(b'call')
        is_move = mnemonic.startswith((b'mov', b'vmov'))
        conditions = mnemonic.startswith((b'cmov', b'set'))
        if is_branch or is_call:
            stores.clear()
            shifts.clear()
            if is_call:
                origins.clear()
        elif stack and not mnemonic.startswith(b'lea'):
            form = 'stack'
        elif (src_mem and src_mem[1:] in stores and dest_reg
              and (is_move or conditions or mnemonic in ARITHMETIC or mnemonic in SHIFT)):
            form = 'reload'
        elif (is_move and equal and IMMEDIATE.fullmatch(source)
              or mnemonic in (b'xor', b'pxor', b'xorps', b'xorpd', b'vpxor', b'vxorps', b'vxorpd')
              and destination == source
              or is_move and source and b'[rip+' in source and dest_reg):
            form = 'constant'
        elif (mnemonic == b'and' and IMMEDIATE.fullmatch(source)
              or mnemonic.startswith((b'movzx', b'movsx')) and src_reg and source_mask):
            form = 'mask'
        elif (mnemonic in EXTRACT
              or mnemonic in SHIFT and bit_source
              or mnemonic.startswith((b'or', b'vpor', b'por')) and bit_source):
            form = 'bits'
        elif (mnemonic.startswith((b'or', b'vpor', b'por')) and (previous_shift or src_shift)):
            for shift in (previous_shift, src_shift):
                if shift:
                    row, _, _, _ = shift
                    if rows[row][1] == 'operation':
                        rows[row][1] = 'bits'
            form = 'bits'
        elif (mnemonic in (b'shr', b'sar') and previous_shift and IMMEDIATE.fullmatch(source)
              and source == previous_shift[2] and previous_shift[1] in (b'shl', b'sal')):
            row = previous_shift[0]
            rows[row][1] = 'mask'
            form = 'mask'
        elif mnemonic in ARITHMETIC or mnemonic in SHIFT or conditions or mnemonic.startswith(
                (b'vpcmp', b'vpadd', b'vpsub', b'vpsll', b'vpsrl', b'vpand', b'vpxor', b'vpternlog')):
            form = 'operation'
        if dest_reg and mnemonic not in (b'test', b'cmp', b'bt') and not is_branch and not is_call:
            shifts.pop(dest_reg, None)
            if mnemonic in SHIFT:
                shifts[dest_reg] = (len(rows), mnemonic, source, bit_source)
            elif is_move and src_shift:
                shifts[dest_reg] = src_shift
            if is_move and full_gpr(destination) and full_gpr(source):
                origins[dest_reg] = origins.get(src_reg, src_reg)
            elif dest_reg != b'sp':
                origins[dest_reg] = address + SCOPE_BYTES
        if is_move and dest_mem and not stack and equal:
            stores[dest_mem[1:]] = size
        if form == 'reload':
            detail = ('reload', stores[src_mem[1:]])
        elif form == 'other' and is_move:
            if src_mem and src_mem[1] == b'di' and src_mem[2] >= 0:
                detail = ('other_load_from_this', size)
            elif dest_mem and dest_mem[1] == b'di' and dest_mem[2] >= 0:
                detail = ('other_store_to_this', size)
            elif src_reg and dest_reg:
                detail = ('other_register_move', size)
        rows.append([size, form, is_a, bit_source, detail])
    counts, a_counts, detail = Counter(), Counter(), Counter()
    bit_provenance = Counter()
    for width, form, is_a, bit_source, extra in rows:
        counts[form] += width
        if is_a:
            a_counts[form] += width
        if form == 'reload':
            detail['matched_loads'] += 1
            detail['matched_store_bytes_with_duplicates'] += extra[1]
            if is_a:
                detail['matched_a_loads'] += 1
        elif extra:
            detail[extra[0]] += extra[1]
            if is_a:
                detail[f'a_{extra[0]}'] += extra[1]
        if form == 'bits' and is_a:
            if bit_source:
                op, _, symbol = bit_source
                provenance = split_ids.get(str(op), split_ids.get(symbol, 'unknown')) if op else 'gsim_source'
            else:
                provenance = 'unknown'
            bit_provenance[provenance] += width
    return counts, a_counts, detail, bit_provenance


def exact_statistics(debug, source, info, names, split_ids):
    _, symbols, _ = text_symbols(debug)
    selected = sorted((left, left + width, name) for name, (left, width) in symbols.items() if name in names)
    locate = source_map(debug, source, info)
    return scan_extents(debug, selected, locate, split_ids)


def scan_extents(binary, extents, locate=None, split_ids=None):
    iterator = iter(instructions(binary))
    entry = next(iterator, None)
    for start, stop, name in extents:
        while entry and entry[0] < start:
            entry = next(iterator, None)
        body = []
        expected = start
        while entry and entry[0] < stop:
            address, width, _, _ = entry
            if address != expected or address + width > stop:
                raise ValueError(f'{name} in {binary} at {address:x}: disassembly does not close')
            expected = address + width
            body.append(entry)
            entry = next(iterator, None)
        if expected != stop:
            raise ValueError(f'{name} in {binary}: stop {expected:x} should be {stop:x}')
        yield name, classify(body, locate, split_ids)
    for _ in iterator:
        pass


def read_rows(path, key):
    with path.open() as stream:
        return {row[key]: row for row in csv.DictReader(stream, delimiter='\t')}


def scale(counter, total):
    count = counter.total()
    return Counter({key: width * total / count for key, width in counter.items()}) if count else Counter(other=total)


def model_sources(model):
    totals = Counter()
    for paths, kind in ((model.glob('*.cpp'), 'source'), (model.glob('*.[hH]*'), 'header')):
        for path in paths:
            if not path.is_file() or path.suffix not in ('.cpp', '.h', '.hpp', '.hh', '.hxx'):
                continue
            with path.open('rb') as stream:
                lines = sum(block.count(b'\n') for block in iter(lambda: stream.read(1 << 20), b''))
            totals.update(files=1, bytes=path.stat().st_size, lines=lines)
            totals[f'{kind}_lines'] += lines
    return totals


def full_stats(directory, split_ids, provenance_only=False):
    standalone = read_rows(directory / 'complete-symbol-attribution.tsv', 'symbol')
    batches = read_rows(directory / 'complete-batch-attribution.tsv', 'symbol')
    inventory = read_rows(directory / 'inventory-complete.tsv', 'address')
    extents, budgets, groups = [], {}, {}
    for row in inventory.values():
        cat = row['category']
        if cat not in ('sn', 'batch'):
            continue
        start = int(row['address'], 16)
        name = symbol_name(row['symbols'])
        width = int(row['bytes'])
        extents.append((start, start + width, name))
        if cat == 'sn':
            budgets[name] = float(standalone[name]['a'])
            groups[name] = standalone[name]['kind']
        else:
            budgets[name] = float(batches[name]['inlined_a'])
            groups[name] = 'batch'
    _, nodes = manifest_rows(COMPLETE_MODEL / 'manifest.json')
    kinds = {ordinal: row[2] for ordinal, row in nodes.items()}
    import measure_r09b_complete as r09b
    r09b.CALIBRATION = directory / 'calibration'
    wide = set()
    with (COMPLETE_MODEL / 'grhsim_SimTop.hpp').open('rb') as stream:
        for raw in stream:
            if b'_BitInt(' in raw or b'__int128' in raw:
                wide.update(WIDE_MEMBER.findall(raw))
    sample = {}
    ref_all, ref_a = defaultdict(Counter), defaultdict(Counter)
    for unit in CAL_UNITS:
        source, debug, _ = checked_calibration(unit)
        info = source_info(source, True, kinds, wide)
        for name, stats in exact_statistics(debug, source, info, budgets, split_ids):
            sample[name] = stats
            ref_all[groups[name]].update(stats[0])
            ref_a[groups[name]].update(stats[1])
    if provenance_only:
        provenance = Counter()
        for stats in sample.values():
            provenance.update(stats[3])
        return {'calibration_sample_bit_bytes_by_provenance': provenance}
    all_bytes, raw_a, a_bytes, details, provenance = Counter(), Counter(), Counter(), Counter(), Counter()
    for name, (counts, _, detail, _) in scan_extents(COMPLETE, sorted(extents)):
        all_bytes.update(counts)
        details.update(detail)
        if name in sample:
            a_bytes.update(scale(sample[name][1], budgets[name]))
            provenance.update(sample[name][3])
            continue
        raw_a.update(scale(counts, budgets[name]))
        group = groups[name]
        # Calibrate the a fraction of each shape per function kind before applying
        # the exact/estimated R15s a-byte budget for the linked symbol.
        fallback = ref_a[group].total() / max(1, ref_all[group].total())
        estimate = Counter({form: width * ((ref_a[group][form] + 32 * fallback) /
                                           (ref_all[group][form] + 32))
                            for form, width in counts.items()})
        a_bytes.update(scale(estimate, budgets[name]))
    linkage = json.loads((directory / 'inventory.json').read_bytes())['complete']
    attrs = json.loads((directory / 'complete-attribution.json').read_bytes())
    roles = attrs['supernode_bytes_by_r09_role']
    result = {
        'elf': str(COMPLETE),
        'text_bytes': linkage['text_bytes'],
        'supernode_symbol_bytes': dict(Counter({kind: sum(stop - start for start, stop, name in extents
                                                        if groups[name] == kind) for kind in set(groups.values())})),
        'abc_bytes': {
            'a': roles['pc'] + attrs['batch_bytes_by_role']['inlined_a'],
            'b': sum(roles[key] for key in ('pubcmp', 'pubstore', 'activation')) + attrs['batch_bytes_by_role']['inlined_b'],
            'c': roles['commit'] + attrs['batch_bytes_by_role']['inlined_c'],
        },
        'generated_cpp': model_sources(COMPLETE_MODEL),
        'a_bytes_by_shape': a_bytes,
        'all_symbol_bytes_by_shape': all_bytes,
        'calibration_sample_count': len(sample),
        'calibration_units': CAL_UNITS,
        'calibration_sample_bytes': sum(counter.total() for counter in ref_all.values()),
        'calibration_sample_all_bytes_by_kind': ref_all,
        'calibration_sample_a_bytes_by_kind': ref_a,
        'calibration_sample_bit_bytes_by_provenance': provenance,
        'raw_a_bytes_without_shape_calibration_by_shape': raw_a,
        'linked_instruction_details': details,
    }
    if abs(a_bytes.total() - result['abc_bytes']['a']) > 30:
        raise ValueError('complete a shape allocation does not close')
    return result


def gsim_stats(directory):
    rows = read_rows(directory / 'gsim-symbols.tsv', 'symbol')
    index = member_index(GSIM_MODEL / 'SimTop.h')
    aggregate, sample, sample_all, details, provenance = Counter(), Counter(), Counter(), Counter(), Counter()
    for name, row in rows.items():
        source = GSIM_MODEL / row['source']
        info = source_info(source, False, index)
        unit = int(source.stem[6:])
        calibration = HISTORICAL / f'calibration/gsim-tu{unit}.o'
        if unit in CALIBRATION and calibration.exists():
            original = source.with_suffix('.o')
            if object_text(original) != object_text(calibration) or text_relocations(original) != text_relocations(calibration):
                raise ValueError(f'mismatched GSIM calibration {source}')
            reference = calibration
        else:
            reference = ARCHIVE / 'model' / source.with_suffix('.o').name
        (_, (all_counts, counts, detail, provenance_i)), = exact_statistics(reference, source, info, {name}, {})
        if unit in CALIBRATION:
            sample.update(counts)
            sample_all.update(all_counts)
        aggregate.update(scale(counts, float(row['a'])))
        details.update(detail)
        provenance.update(provenance_i)
    return {'elf': str(GSIM), 'generated_cpp': model_sources(GSIM_MODEL),
            'a_bytes_by_shape': aggregate, 'calibration_sample_a_bytes': sample,
            'calibration_sample_all_bytes': sample_all, 'reference_bit_bytes_by_provenance': provenance,
            'reference_instruction_details': details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--attribution', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=OUTPUT / 'instruction-shapes.json')
    parser.add_argument('--side', choices=('complete', 'gsim'), required=True)
    parser.add_argument('--bit-provenance', type=Path)
    parser.add_argument('--provenance-only', action='store_true')
    args = parser.parse_args()
    if args.provenance_only and args.side != 'complete':
        parser.error('--provenance-only requires --side complete')
    split_ids = {}
    if args.bit_provenance:
        with args.bit_provenance.open() as stream:
            split_ids = dict(map(str.split, stream))
    stats = (full_stats(args.attribution, split_ids, args.provenance_only)
             if args.side == 'complete' else gsim_stats(args.attribution))
    if args.provenance_only:
        result = json.loads(args.output.read_bytes())
        result.update(stats)
        args.output.write_text(json.dumps(result, indent=2) + '\n')
        print(stats, flush=True)
        return
    counts = stats['a_bytes_by_shape']
    stats['a_share_percent_by_shape'] = {key: 100 * amount / counts.total() for key, amount in counts.items()}
    stats['limitations'] = [
        'R15s symbol budgets and a-role definitions are preserved. Complete uses actual linked form histograms, calibrated against exact matching line-table objects per kind. GSIM scales the same classification from matching or historical line-table subSteps to baseline per-symbol a bytes.',
        'The reload form charges the repeated load instruction, with conservative basic-block and call barriers. Its prior store is charged to the store instruction’s own attributed role.',
        'Source roles are instruction-start DWARF attributions. A single instruction can implement mixed roles. Stack-relative operands proxy spills and include explicit frame accesses. Remaining moves and non-narrowing memory extensions are in other.',
        'Source bit provenance is available for calibration intervals with recognized value annotations. Unmatched forms have unknown lineage.',
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(stats, indent=2) + '\n')
    print(args.side, {key: (round(counts[key]), round(stats['a_share_percent_by_shape'].get(key, 0), 2))
                      for key in FORMS}, flush=True)


if __name__ == '__main__':
    main()
