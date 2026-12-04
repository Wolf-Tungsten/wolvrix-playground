#!/usr/bin/env python3
"""Reuse R09 node attribution and refine batch/event roles against linked bytes."""

import csv
import hashlib
import json
import os
import re
import subprocess
from bisect import bisect_right
from collections import Counter, defaultdict

from measure_r09b_inventory import COMPLETE, COMPLETE_MODEL, GSIM, HISTORICAL, OUTPUT, WORK
from measure_r09b_gsim import text_relocations
from measure_r04_layout import BATCH, SN, manifest_rows, text_symbols
from measure_r09_attribution import ROLE_CLASS, WIDE_MEMBER, allocate, fit, object_text, scan_source
from measure_static_lines import line_ranges

R09 = WORK / 'F51/rounds/R09'
MODEL = COMPLETE_MODEL
CURRENT = OUTPUT != HISTORICAL
TRANSFER_CALIBRATION = os.environ.get('R09B_TRANSFER_CALIBRATION')
CALIBRATION = (OUTPUT if CURRENT else R09) / 'calibration'
CAL_UNITS = tuple(int(unit) for unit in os.environ.get('R09B_CAL_UNITS', '32 319').split())
INSTRUCTION = re.compile(rb'^\s*([0-9a-f]+):\t((?:[0-9a-f]{2} )+)\s*\t(\S+)[ \t]*(.*)')
DISPLACEMENT = re.compile(rb'0x([0-9a-f]+)\(%r\w+\)')
METHOD = re.compile(rb'^void GrhSIM_SimTop::(compute_active_batch_\d+(?:_chunk\d+)?)\(')
NODE_CALL = re.compile(rb'^\s*sn_(\d+)\(')
NODE_TARGET = re.compile(rb'<_ZN13GrhSIM_SimTop\d+(sn_\d+(?:_chunk\d+)?)E[^>]*>')
EVENT_MARKERS = (b'compute_blocked_', b'compute_pending_unblocked', b'event_gate', b'event_open', b'event_masks')
# Verified against byte 4153 in batch 173 for the old layout and sn_33224 for R14.
BLOCKED_START = int(os.environ.get('R09B_BLOCKED_START',
                                  '0x1907100' if OUTPUT.name == 'R15s' else '0x1907D38'), 0)
BLOCKED_SIZE = 9528


def layout(label, categories):
    with (OUTPUT / f'inventory-{label}.tsv').open() as handle:
        return [(int(row['address'], 16), int(row['bytes']), row['category'], row['symbols'])
                for row in csv.DictReader(handle, delimiter='\t') if row['category'] in categories]


def symbol_name(signature):
    return signature.split('::', 1)[1].split('(', 1)[0]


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
            complete = binary == COMPLETE
            if complete and (category in ('batch', 'schedule_helpers') or (CURRENT and category == 'sn')):
                if category != 'sn' and (mnemonic == b'andn' or any(
                        BLOCKED_START <= int(value, 16) < BLOCKED_START + BLOCKED_SIZE
                        for value in DISPLACEMENT.findall(operands))):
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


def current_source(node_kinds):
    wide_members = set()
    with (MODEL / 'grhsim_SimTop.hpp').open('rb') as stream:
        for raw in stream:
            if b'_BitInt(' in raw or b'__int128' in raw:
                wide_members.update(WIDE_MEMBER.findall(raw))
    source_rows = {}
    for source in sorted(MODEL.glob('grhsim_SimTop*.cpp')):
        rows, _ = scan_source(source, node_kinds, wide_members, False, folded_writes=True)
        source_rows.update(rows)
    return source_rows, wide_members


def checked_calibration(unit):
    source = MODEL / f'grhsim_SimTop_tu{unit}.cpp'
    debug = CALIBRATION / f'complete-tu{unit}.o'
    original = source.with_suffix('.o')
    debug_text = object_text(debug)
    if debug_text != object_text(original) or text_relocations(debug) != text_relocations(original):
        raise ValueError(f'calibration .text or relocations mismatch for {source}')
    return source, debug, hashlib.sha256(debug_text).hexdigest()


def node_chunk_calls():
    paths = sorted(MODEL.glob('grhsim_SimTop_tu*.cpp'))
    expression = r'^void GrhSIM_SimTop::sn_\d+|^\s+sn_\d+_chunk\d+\(|^}'
    command = ['rg', '--no-heading', '--no-line-number', '--no-filename', expression, *map(str, paths)]
    source_definition = re.compile(rb'^void GrhSIM_SimTop::(sn_\d+(?:_chunk\d+)?)\(')
    source_call = re.compile(rb'^\s*(sn_\d+_chunk\d+)\(')
    calls = defaultdict(set)
    current = None
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        for line in proc.stdout:
            if match := source_definition.match(line):
                current = match[1].decode()
            elif line.startswith(b'}'):
                current = None
            elif current and (match := source_call.match(line)):
                calls[current].add(match[1].decode())
        if proc.wait():
            raise ValueError('failed to read source chunk calls')
    return calls


def current_calibration(unit, node_kinds, wide_members, linked, machine):
    source, debug, digest = checked_calibration(unit)
    _, symbols, _ = text_symbols(debug)
    _, line_roles = scan_source(source, node_kinds, wide_members, True, folded_writes=True)
    extents = sorted((address, address + width, name) for name, (address, width) in symbols.items())
    starts = [start for start, _, _ in extents]
    measured = defaultdict(Counter)
    for left, right, filename, line in line_ranges(debug):
        index = max(0, bisect_right(starts, left) - 1)
        while index < len(extents) and extents[index][0] < right:
            start, stop, name = extents[index]
            width = min(stop, right) - max(start, left)
            if width > 0:
                loc = line_roles.get(line) if filename == source.name else None
                if loc and (loc[0] == name or SN.fullmatch(loc[0])):
                    measured[name][loc[1]] += width
                elif line == 0 or filename != source.name:
                    measured[name]['other'] += width
                else:
                    measured[name]['overhead'] += width
            index += 1
    for name, (_, width) in symbols.items():
        if linked[name][1] != width:
            raise ValueError(f'linked extent differs for calibration symbol {name}')
        missing = width - measured[name].total()
        if missing < 0:
            raise ValueError(f'overlapping line intervals in {name}')
        measured[name]['other'] += missing
        frame = machine[linked[name][3]]['frame']
        budgets = measured[name]
        # DWARF may assign a piece of the prologue or return to an earlier line.
        # Reserve their exact linked width and preserve remaining role proportions.
        available = budgets.get('overhead', 0) + budgets.get('dispatch', 0) + budgets.get('other', 0)
        if available < frame:
            budget = {role: count * (width - frame) / (width - available) for role, count in budgets.items()
                      if role not in ('overhead', 'dispatch', 'other')}
            measured[name] = Counter(budget, overhead=frame)
        elif budgets['overhead'] < frame:
            difference = frame - budgets['overhead']
            for role in ('other', 'dispatch'):
                removed = min(budgets[role], difference)
                budgets[role] -= removed
                difference -= removed
                if not difference:
                    break
            budgets['overhead'] = frame
    return digest, dict(measured)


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


def share_difference(measured, estimated):
    return {category: 100 * abs(measured[category] - estimated[category]) / measured.total()
            for category in 'abcdefghi'}


def category_bytes(roles):
    result = Counter()
    for role, width in roles.items():
        result[ROLE_CLASS[role]] += width
    return result


def current_estimates(rows, linked, machine, batch_sources, machine_calls, measured, historical=None):
    measured_nodes = {name: terms for name, terms in measured.items() if SN.fullmatch(name)}
    rates = fit(rows, measured_nodes)
    if historical is not None:
        for kind, weights in historical['rates'].items():
            rates[kind].update(weights)
    measured_inline = Counter()
    reference_inline = Counter()
    measured_gate = measured_gate_count = 0
    standalone = {}
    standalone_roles = {}
    missing = defaultdict(set)
    chunk_sources = node_chunk_calls()
    for name, (_, width, category, signature) in linked.items():
        if category != 'sn':
            continue
        kind, terms = rows[name]
        frame = machine[signature]['frame']
        if name in measured_nodes:
            roles = measured_nodes[name]
        else:
            roles = allocate(terms, rates[kind], width - frame)
            roles['overhead'] += frame
        standalone_roles[name] = roles
        standalone[name] = category_bytes(roles)
    # A parent can include some of its own chunks even when the chunk is also
    # emitted separately. The DWARF samples already account for these bodies.
    for name, source_calls in chunk_sources.items():
        if name not in standalone or name in measured_nodes:
            continue
        _, width, _, signature = linked[name]
        frame = machine[signature]['frame']
        absent = (source_calls - machine_calls[signature]) & standalone.keys()
        if not absent:
            continue
        reference = Counter()
        for callee in absent:
            reference.update(standalone_roles[callee])
        body = standalone_roles[name].copy()
        body['overhead'] -= frame
        body_width = body.total()
        # Inlined copies omit their entry/frame instructions. Use calibrated
        # per-role byte/statement masses to share the parent's linked extent.
        _, terms = rows[name]
        kind = rows[name][0]
        self_mass = sum(terms[role] * rates[kind][role] for role in terms)
        reference.pop('overhead', None)
        reference.pop('dispatch', None)
        ref_mass = reference.total()
        if ref_mass and body_width:
            inlined = body_width * ref_mass / (self_mass + ref_mass)
            combined = Counter({role: value * (body_width - inlined) / body_width for role, value in body.items()})
            combined.update({role: value * inlined / ref_mass for role, value in reference.items()})
            combined['overhead'] += frame
            standalone_roles[name] = combined
            standalone[name] = category_bytes(combined)
    for name, (_, width, category, signature) in linked.items():
        if category != 'batch':
            continue
        calls = {callee for callee in machine_calls[signature] if '_chunk' not in callee}
        if calls - batch_sources[name]:
            raise ValueError(f'machine calls absent from source in {name}')
        missing[name] = batch_sources[name] - calls
        if name not in measured:
            continue
        for node in missing[name]:
            reference_inline.update(standalone[node])
        measured_gate += max(0, measured[name]['eventgate'] - machine[signature]['event_direct'])
        measured_gate_count += rows[name][1]['eventgate']
        measured_inline.update(category_bytes({role: value for role, value in measured[name].items()
                                                if role not in ('overhead', 'eventgate', 'dispatch', 'other')}))
    inline_ratio = (measured_inline.total() / reference_inline.total() if reference_inline.total()
                    else historical['inline_ratio'] if historical else 0)
    extra_rate = (measured_gate / measured_gate_count if measured_gate_count
                  else historical['event_extra_rate'] if historical else 0)
    batch_rows = []
    batch = Counter()
    for name, (_, width, category, signature) in linked.items():
        if category != 'batch':
            continue
        direct = machine[signature]['event_direct']
        frame = machine[signature]['frame']
        total = Counter()
        if name in measured:
            roles = measured[name]
            for role, value in roles.items():
                if role not in ('overhead', 'eventgate', 'dispatch', 'other'):
                    total[f'inlined_{ROLE_CLASS[role]}'] += value
            total['other'] = roles['other']
            event = min(width - total.total() - frame, max(direct, roles['eventgate']))
        else:
            event = min(width - frame, direct + extra_rate * rows[name][1]['eventgate'])
            reference = Counter()
            for node in missing[name]:
                reference.update(standalone[node])
            # The calibration compares to complete standalone symbols, then
            # removes frame bytes from the estimated inline category shares.
            reference_width = reference.total()
            reference.pop('h', None)
            reference_body = reference.total()
            if reference_body:
                scale = min(inline_ratio * reference_width, width - frame - event) / reference_body
                total.update({f'inlined_{key}': scale * value for key, value in reference.items()})
        total['event'] = event
        total['dispatch'] = width - total.total()
        batch.update(total)
        batch_rows.append((name, width, len(batch_sources[name]), len(missing[name]), direct,
                           *(total[key] for key in ('event', 'dispatch', 'other', *(f'inlined_{c}' for c in 'abcdefghi')))))
    return standalone_roles, batch, batch_rows, rates, inline_ratio, extra_rate


def run_current(inventory, complete, complete_roles, actual_calls, complete_machine, gsim_machine):
    _, nodes = manifest_rows(MODEL / 'manifest.json')
    node_kinds = {ordinal: row[2] for ordinal, row in nodes.items()}
    source_rows, wide_members = current_source(node_kinds)
    linked = {symbol_name(signature): (address, width, category, signature)
              for address, width, category, signature in complete if category in ('sn', 'batch')}
    if linked.keys() - source_rows.keys():
        raise ValueError(f'no source for ELF symbols {sorted(linked.keys() - source_rows.keys())[:10]}')
    calibrated = {}
    hashes = {}
    for unit in CAL_UNITS:
        if not TRANSFER_CALIBRATION:
            hashes[unit], calibrated[unit] = current_calibration(unit, node_kinds, wide_members, linked, complete_roles)
    historical = None
    if TRANSFER_CALIBRATION:
        calibration = json.loads((HISTORICAL.parent / TRANSFER_CALIBRATION / 'complete-attribution.json').read_bytes())
        historical = {'rates': calibration['byte_per_statement_weights'],
                      'inline_ratio': calibration['batch_calibration_inlined_bytes_per_out_of_line_byte'],
                      'event_extra_rate': calibration['batch_calibration_event_extra_bytes_per_explicit_source_line']}
    measured = {name: roles for result in calibrated.values() for name, roles in result.items()}
    source_calls = batch_calls()
    standalone, batch, batch_rows, rates, inline_ratio, extra_rate = current_estimates(
        source_rows, linked, complete_roles, source_calls, actual_calls, measured, historical)
    base_roles = Counter()
    for terms in standalone.values():
        base_roles.update(terms)
    if abs(base_roles.total() - inventory['complete']['bytes']['sn']) > 0.001:
        raise ValueError('current supernode attribution does not close to ELF')
    if abs(batch.total() - inventory['complete']['bytes']['batch']) > 0.001:
        raise ValueError('current batch attribution does not close to ELF')
    holdout = {}
    for unit, result in (calibrated.items() if len(calibrated) > 1 else ()):
        training = {name: roles for name, roles in measured.items() if name not in result}
        estimated_nodes, _, estimated_batches, _, _, _ = current_estimates(
            source_rows, linked, complete_roles, source_calls, actual_calls, training)
        actual = Counter()
        estimate = Counter()
        for name, roles in result.items():
            actual.update(category_bytes(roles))
            if name in estimated_nodes:
                estimate.update(category_bytes(estimated_nodes[name]))
        for name, width, _, _, _, event, dispatch, other, *inlined in estimated_batches:
            if name in result:
                estimate.update(dict(zip('abcdefghi', inlined)))
                estimate.update(d=event, h=dispatch, i=other)
        holdout[unit] = {'symbols': len(result), 'bytes': actual.total(),
                         'measured_bytes': actual, 'holdout_estimated_bytes': estimate,
                         'absolute_share_difference_pp': share_difference(actual, estimate)}
    terms = Counter()
    for kind, roles in source_rows.values():
        if kind != 'batch':
            terms.update(roles)
    result = {
        'supernode_bytes_by_r09_role': base_roles,
        'source_terms_by_role': terms,
        'current_calibration_text_sha256': hashes,
        'current_calibration_holdout': holdout,
        'transferred_calibration_round': TRANSFER_CALIBRATION,
        'byte_per_statement_weights': rates,
        'batch_bytes_by_role': batch,
        'batch_calibration_by_symbol': {name: roles for name, roles in measured.items() if BATCH.fullmatch(name)},
        'batch_calibration_inlined_bytes_per_out_of_line_byte': inline_ratio,
        'batch_source_supernode_calls': sum(map(len, source_calls.values())),
        'batch_inlined_source_sites': sum(row[3] for row in batch_rows),
        'batch_calibration_event_extra_bytes_per_explicit_source_line': extra_rate,
        'complete_machine': complete_machine,
        'gsim_machine': gsim_machine,
        'limitations': [
            (f'Role weights and batch rates transferred from {TRANSFER_CALIBRATION}. The target contributes its own exact symbol widths and source classification.'
             if TRANSFER_CALIBRATION else
             'Calibrated current-frontier TUs have matching .text bytes and relocations in their original and line-table objects.'),
            'Uncalibrated functions use current source role frequencies and line-table bytes per role, normalized to their linked widths.',
            'Source calls absent from linked calls or tail jumps are treated as candidates for inline attribution. Optimized-away calls can also be absent.',
            'Histogram holdout compares one entire TU to using the other for both standalone weights and batch-inline proportions.',
            'Line-table locations are optimizer-selected. An instruction may cover work of multiple roles. Direct frame bytes are reserved from the associated symbol.',
        ],
    }
    with (OUTPUT / 'complete-symbol-attribution.tsv').open('w') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(('symbol', 'kind', 'address', 'bytes', *'abcdefghi', 'measured'))
        for name, roles in standalone.items():
            address, width, _, _ = linked[name]
            categories = category_bytes(roles)
            writer.writerow((name, source_rows[name][0], f'{address:x}', width,
                             *(f'{categories[key]:.3f}' for key in 'abcdefghi'), name in measured))
    return result, batch_rows


def main():
    inventory = json.loads((OUTPUT / 'inventory.json').read_bytes())
    r09 = json.loads((R09 / 'attribution.json').read_bytes())
    if not CURRENT and r09['text_bytes'] != inventory['complete']['text_bytes']:
        raise ValueError('R09 ELF size does not match the complete model')
    complete = layout('complete', {'sn', 'batch', 'schedule_helpers'})
    gsim = layout('gsim', {'substep', 'schedule_helpers'})
    complete_roles, actual_calls = machine_roles(COMPLETE, complete)
    gsim_roles, _ = machine_roles(GSIM, gsim)
    complete_machine = summarize_machine(complete, complete_roles, 'complete')
    gsim_machine = summarize_machine(gsim, gsim_roles, 'gsim')
    if CURRENT:
        result, batch_rows = run_current(inventory, complete, complete_roles, actual_calls, complete_machine, gsim_machine)
        write_output(result, batch_rows)
        return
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
    write_output(result, batch_rows)


def write_output(result, batch_rows):
    (OUTPUT / 'complete-attribution.json').write_text(json.dumps(result, indent=2) + '\n')
    with (OUTPUT / 'complete-batch-attribution.tsv').open('w') as handle:
        writer = csv.writer(handle, delimiter='\t', lineterminator='\n')
        writer.writerow(('symbol', 'bytes', 'source_nodes', 'inline_sites', 'direct_event_bytes', 'event', 'dispatch',
                         'other', *(f'inlined_{c}' for c in 'abcdefghi')))
        writer.writerows(sorted(batch_rows))
    print(json.dumps({k: result[k] for k in ('batch_bytes_by_role', 'complete_machine', 'gsim_machine')}, indent=2))


if __name__ == '__main__':
    main()
