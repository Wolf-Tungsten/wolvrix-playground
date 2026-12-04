#!/usr/bin/env python3
"""Reuse R09 node attribution and refine batch/event roles against linked bytes."""

import csv
import json
import re
import subprocess
from collections import Counter, defaultdict

from measure_r09b_inventory import COMPLETE, GSIM, OUTPUT, WORK
from measure_r04_layout import BATCH, text_symbols
from measure_r09_attribution import ROLE_CLASS, object_text, scan_source
from measure_static_lines import line_ranges

R09 = WORK / 'F51/rounds/R09'
MODEL = COMPLETE.parents[2] / 'model'
CAL_UNITS = (32, 319)
INSTRUCTION = re.compile(rb'^\s*([0-9a-f]+):\t((?:[0-9a-f]{2} )+)\s*\t(\S+)[ \t]*(.*)')
DISPLACEMENT = re.compile(rb'0x([0-9a-f]+)\(%r\w+\)')
METHOD = re.compile(rb'^void GrhSIM_SimTop::(compute_active_batch_\d+(?:_chunk\d+)?)\(')
NODE_CALL = re.compile(rb'^\s*sn_(\d+)\(')
NODE_TARGET = re.compile(rb'<_ZN13GrhSIM_SimTop\d+(sn_\d+)E[^>]*>')
EVENT_MARKERS = (b'compute_blocked_', b'compute_pending_unblocked', b'event_gate', b'event_open', b'event_masks')
BLOCKED_START = 0x1907D38
BLOCKED_SIZE = 9528


def layout(label, categories):
    with (OUTPUT / f'inventory-{label}.tsv').open() as handle:
        return [(int(row['address'], 16), int(row['bytes']), row['category'], row['symbols'])
                for row in csv.DictReader(handle, delimiter='\t') if row['category'] in categories]


def machine_roles(binary, extents):
    # Count explicit blocked bitmap operands and ANDN in scheduler functions.
    # The stack-frame count covers function-entry saves/adjusts and returns.
    result = defaultdict(Counter)
    calls = defaultdict(set)
    index = 0
    coverage = 0
    entry = True
    tail = 0
    command = ['objdump', '-d', '-w', '-j', '.text', str(binary)]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        for raw in proc.stdout:
            if not (match := INSTRUCTION.match(raw)):
                continue
            address = int(match[1], 16)
            while index < len(extents) and address >= sum(extents[index][:2]):
                if coverage != extents[index][1]:
                    raise ValueError(f'disassembly width mismatch: {extents[index]} = {coverage}')
                index += 1
                coverage, entry, tail = 0, True, 0
            if index == len(extents):
                break
            start, width, category, symbol = extents[index]
            if address < start:
                continue
            size = len(match[2].split())
            if address != start + coverage or address + size > start + width:
                raise ValueError(f'disassembly gap in {symbol} at {address:x}')
            coverage += size
            mnemonic, operands = match[3], match[4]
            roles = result[symbol]
            if category in ('batch', 'schedule_helpers') and binary == COMPLETE:
                if mnemonic == b'andn' or any(BLOCKED_START <= int(value, 16) < BLOCKED_START + BLOCKED_SIZE
                                               for value in DISPLACEMENT.findall(operands)):
                    roles['event_direct'] += size
                if mnemonic.startswith((b'call', b'jmp')) and (target := NODE_TARGET.search(operands)):
                    if mnemonic.startswith(b'call'):
                        roles['call_sn'] += size
                    calls[symbol].add(target[1].decode())
            if entry:
                if mnemonic in (b'push', b'endbr64') or (mnemonic == b'sub' and operands.endswith(b',%rsp')):
                    roles['frame'] += size
                else:
                    entry = False
            if mnemonic in (b'pop', b'leave') or (mnemonic == b'add' and operands.endswith(b',%rsp')):
                tail += size
            elif mnemonic in (b'ret', b'retq'):
                roles['frame'] += tail + size
                tail = 0
            else:
                tail = 0
        for _ in proc.stdout:
            pass
        if proc.wait():
            raise ValueError(f'objdump failed for {binary}')
    if index < len(extents) and (index != len(extents) - 1 or coverage != extents[index][1]):
        raise ValueError(f'incomplete disassembly for {binary}')
    return result, calls


def batch_calls():
    # The generated format gives every parent supernode one source batch call.
    paths = sorted(MODEL.glob('grhsim_SimTop_tu*.cpp'))
    expression = r'^void GrhSIM_SimTop::compute_active_batch_\d+|^\s+sn_\d+\(|^}'
    command = ['rg', '--no-heading', '--no-line-number', '--no-filename', expression, *map(str, paths)]
    calls = defaultdict(set)
    current = None
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        for line in proc.stdout:
            if match := METHOD.match(line):
                current = match[1].decode()
            elif line.startswith(b'}'):
                current = None
            elif current and (match := NODE_CALL.match(line)):
                calls[current].add(f'sn_{match[1].decode()}')
        if proc.wait():
            raise ValueError('failed to read source batch calls')
    return calls


def calibration(unit, node_kinds, wide_members):
    source = MODEL / f'grhsim_SimTop_tu{unit}.cpp'
    debug = R09 / f'calibration/complete-tu{unit}.o'
    if object_text(debug) != object_text(source.with_suffix('.o')):
        raise ValueError(f'calibration .text mismatch for {source}')
    _, symbols, _ = text_symbols(debug)
    batches = {name: (left, left + width) for name, (left, width) in symbols.items() if BATCH.fullmatch(name)}
    _, node_roles = scan_source(source, node_kinds, wide_members, True)
    roles = {}
    current = None
    for line, raw in enumerate(source.open('rb'), 1):
        if match := METHOD.match(raw):
            current = match[1].decode()
            roles[line] = (current, 'dispatch')
        elif current:
            code = raw.strip()
            if not code.startswith(b'if constexpr') and any(token in code for token in EVENT_MARKERS):
                roles[line] = (current, 'event')
            elif not code.startswith(b'if constexpr') and code:
                roles[line] = (current, 'dispatch')
            if raw.startswith(b'}'):
                current = None
    header_roles = {}
    active = False
    for line, raw in enumerate((MODEL / 'grhsim_SimTop.hpp').open('rb'), 1):
        code = raw.strip()
        if code.startswith((b'std::uint8_t compute_blocked_byte(', b'bool compute_pending_word(')):
            active = True
        if active:
            if b'compute_blocked_words_' in code or b'pending &= ~blocked' in code:
                header_roles[line] = 'event_header'
            elif b'compute_partition_pending_bits' in code or b'return pending' in code:
                header_roles[line] = 'dispatch'
        if active and code == b'}':
            active = False
    measured = defaultdict(Counter)
    for left, right, filename, line in line_ranges(debug):
        for name, (start, stop) in batches.items():
            width = min(stop, right) - max(start, left)
            if width <= 0:
                continue
            if filename == source.name:
                if line in roles and roles[line][0] == name:
                    role = roles[line][1]
                elif line in node_roles and not BATCH.fullmatch(node_roles[line][0]):
                    role = 'inlined_' + ROLE_CLASS[node_roles[line][1]]
                else:
                    role = 'other'
            elif filename == 'grhsim_SimTop.hpp':
                role = header_roles.get(line, 'other')
            else:
                role = 'other'
            measured[name][role] += width
    for name, (start, stop) in batches.items():
        missing = stop - start - measured[name].total()
        if missing < 0:
            raise ValueError(f'overlapping line intervals in {name}')
        measured[name]['other'] += missing
    return dict(measured)


def summarize_machine(extents, roles, out):
    count = Counter()
    by_category = defaultdict(Counter)
    for _, _, category, symbol in extents:
        count[category] += 1
        by_category[category].update(roles[symbol])
    path = OUTPUT / f'machine-{out}.tsv'
    with path.open('w') as handle:
        writer = csv.writer(handle, delimiter='\t', lineterminator='\n')
        writer.writerow(('address', 'bytes', 'category', 'symbol', 'frame', 'direct_event', 'direct_call_sn'))
        for left, width, category, symbol in extents:
            values = roles[symbol]
            writer.writerow((f'{left:x}', width, category, symbol,
                             *(values[key] for key in ('frame', 'event_direct', 'call_sn'))))
    return {'symbol_extents': count, 'bytes': by_category}


def main():
    inventory = json.loads((OUTPUT / 'inventory.json').read_bytes())
    r09 = json.loads((R09 / 'attribution.json').read_bytes())
    if r09['text_bytes'] != inventory['complete']['text_bytes']:
        raise ValueError('R09 ELF size does not match the complete model')
    complete = layout('complete', {'sn', 'batch', 'schedule_helpers'})
    gsim = layout('gsim', {'substep', 'schedule_helpers'})
    complete_roles, actual_calls = machine_roles(COMPLETE, complete)
    gsim_roles, _ = machine_roles(GSIM, gsim)
    complete_machine = summarize_machine(complete, complete_roles, 'complete')
    gsim_machine = summarize_machine(gsim, gsim_roles, 'gsim')
    cached = json.loads((R09 / 'attribution-source.json').read_bytes())
    source_rows = cached['rows']
    node_kinds = {int(name[3:]): kind for name, (kind, _) in source_rows.items()
                  if name.startswith('sn_') and name[3:].isdigit()}
    wide_members = {member.encode() for member in cached['wide_members']}
    source_calls = batch_calls()
    batch_bytes = {}
    missing_calls = {}
    for _, width, category, signature in complete:
        if category == 'batch':
            name = signature.split('::', 1)[1].split('(', 1)[0]
            batch_bytes[name] = (width, complete_roles[signature]['event_direct'])
            if actual_calls[signature] - source_calls[name]:
                raise ValueError(f'machine calls absent from source in {name}')
            missing_calls[name] = source_calls[name] - actual_calls[signature]
    node_bytes = {}
    with (R09 / 'attribution-symbols.tsv').open() as handle:
        for row in csv.DictReader(handle, delimiter='\t'):
            if row['symbol'].startswith('sn_') and row['symbol'][3:].isdigit():
                node_bytes[row['symbol']] = Counter({category: float(row[category]) for category in 'abcdefghi'})
    measured = {name: roles for unit in CAL_UNITS for name, roles in calibration(unit, node_kinds, wide_members).items()}
    inline_sample = []
    for name, roles in measured.items():
        inline_measured = sum(roles[f'inlined_{category}'] for category in 'abcdefghi')
        inline_reference = sum(node_bytes[node].total() for node in missing_calls[name])
        inline_sample.append((inline_measured, inline_reference))
    measured_sum, reference_sum = map(sum, zip(*inline_sample))
    inline_ratio = measured_sum / reference_sum
    event_extra = sum(max(0, roles['event'] + roles['event_header'] - batch_bytes[name][1]) for name, roles in measured.items())
    source_count = sum(source_rows[name][1].get('eventgate', 0) for name in measured)
    extra_rate = event_extra / source_count
    batch_by_role = Counter()
    batch_rows = []
    for name, (width, direct) in batch_bytes.items():
        total = Counter()
        if name in measured:
            exact = measured[name]
            total.update({key: value for key, value in exact.items() if key.startswith('inlined_') or key == 'other'})
            event = min(width - total.total(), max(direct, exact['event'] + exact['event_header']))
        else:
            event = min(width, direct + extra_rate * source_rows[name][1].get('eventgate', 0))
            reference = Counter()
            for node in missing_calls[name]:
                reference.update(node_bytes[node])
            reference_bytes = reference.total()
            scale = min(inline_ratio, (width - event) / reference_bytes) if reference_bytes else 0
            total.update({f'inlined_{category}': scale * value for category, value in reference.items()})
        total['event'] = event
        total['dispatch'] = width - total.total()
        batch_by_role.update(total)
        batch_rows.append((name, width, len(source_calls[name]), len(missing_calls[name]), direct,
                           *(total[key] for key in ('event', 'dispatch', 'other', *(f'inlined_{c}' for c in 'abcdefghi')))))
    if abs(batch_by_role.total() - inventory['complete']['bytes']['batch']) > 1e-6:
        raise ValueError('batch role totals do not close')
    base_roles = Counter()
    for roles in r09['static_node_bytes_by_semantic_role'].values():
        base_roles.update(roles)
    if abs(base_roles.total() - inventory['complete']['bytes']['sn']) > 0.001:
        raise ValueError('R09 supernode attribution does not match symbol extents')
    result = {
        'supernode_bytes_by_r09_role': base_roles,
        'r09_holdout_abs_share_difference_pp': {unit: row['absolute_share_difference_pp']
                                                for unit, row in r09['calibration_holdout'].items()},
        'batch_bytes_by_role': batch_by_role,
        'batch_calibration_by_symbol': measured,
        'batch_calibration_inlined_bytes_per_out_of_line_byte': inline_ratio,
        'batch_source_supernode_calls': sum(map(len, source_calls.values())),
        'batch_inlined_source_sites': sum(map(len, missing_calls.values())),
        'batch_calibration_event_extra_bytes_per_explicit_source_line': extra_rate,
        'complete_machine': complete_machine,
        'gsim_machine': gsim_machine,
        'limitations': [
            'Batch symbols mix event tests, dispatch and inlined supernodes. Source calls absent from the linked call or tail-jump list are counted as inline sites. Their role mixture uses the standalone versions, scaled by the ratio of inline to standalone bytes in calibrated TUs. Remaining batch bytes cover dispatch and unmapped bytes in those TUs.',
            'Direct event count covers fixed displacements in the checked blocked-word fields and ANDN within generated batch or scheduler functions. Extra per-byte instructions are estimated from two matching R09 line-table TUs.',
            'Architecture-neutral semantic features can use different encodings. Event instruction bytes measure the existing implementation.',
            'Stack-frame bytes count a conservative pattern of saves/stack adjustment at entry and stack restoration/return. They omit other register moves, spills, and tail-call sequences.',
        ],
    }
    (OUTPUT / 'complete-attribution.json').write_text(json.dumps(result, indent=2) + '\n')
    with (OUTPUT / 'complete-batch-attribution.tsv').open('w') as handle:
        writer = csv.writer(handle, delimiter='\t', lineterminator='\n')
        writer.writerow(('symbol', 'bytes', 'source_nodes', 'inline_sites', 'direct_event_bytes', 'event', 'dispatch',
                         'other', *(f'inlined_{c}' for c in 'abcdefghi')))
        writer.writerows(sorted(batch_rows))
    print(json.dumps({k: result[k] for k in ('batch_bytes_by_role', 'complete_machine', 'gsim_machine')}, indent=2))


if __name__ == '__main__':
    main()
