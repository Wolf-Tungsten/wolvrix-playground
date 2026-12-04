#!/usr/bin/env python3
"""Allocate complete-model ELF symbol bytes by generated C++ roles and DWARF calibration."""

import csv
import hashlib
import json
import re
import subprocess
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path

from measure_r04_layout import BATCH, FUNCTION, SN, text_symbols
from measure_static_lines import line_ranges

F51 = Path('ptmp/firrtl-ingest/F51')
MODEL = F51 / 'frontier/complete/model'
BINARY = MODEL.parent / 'emu/grhsim-compile/emu'
R07 = F51 / 'rounds/R07'
R09 = F51 / 'rounds/R09'
CYCLES = 50_001
KINDS = ('combination', 'write', 'call')
CATEGORIES = ('a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i')
METHOD = re.compile(rb'^(?:\w[\w :*&<>]* )?GrhSIM_SimTop::([A-Za-z_]\w*)\(')
WIDE_TYPE = re.compile(rb'(?:unsigned )?(?:_BitInt\((?:6[5-9]|[7-9][0-9]|\d{3,})\)|__int128)')
DECLARATION = re.compile(rb'(?:const )?[\w:]+(?:<[^;]+?>)?(?:[ *&]+)([A-Za-z_]\w*)\{\};')
WIDE_DECLARATION = re.compile(rb'(?:const )?(?:unsigned )?(?:_BitInt\(\d+\)|__int128)\s+(\w+)\{\};')
WIDE_MEMBER = re.compile(rb'(?:unsigned )?(?:_BitInt\((?:6[5-9]|[7-9][0-9]|\d{3,})\)|__int128)\s+(\w+)\s*(?:\{|\[|;)')
IDENTIFIER = re.compile(rb'[A-Za-z_]\w*')
PENDING = (b'compute_partition_pending_bits[', b'compute_active_flags', b'compute_blocked_byte(')
PENDING_BASE = 0x19055D0
PENDING_SIZE = 9522
DISASSEMBLED = re.compile(rb'^\s*([0-9a-f]+):\t((?:[0-9a-f]{2} )+)\s*\t(\S+)[ \t]*(.*)')
DISPLACEMENT = re.compile(rb'0x([0-9a-f]+)\(%r\w+\)')

# Byte/statement priors, used only for roles with no observed sample or when no DWARF is available.
PRIORS = dict(pc=5, pubcmp=9, pubstore=6, activation=7, commit=8, writegate=8, writeconst=0,
              wide=18, mem=14, call=6, overhead=3, other=5, eventgate=8, dispatch=6)
ROLE_CLASS = dict(pc='a', pubcmp='b', pubstore='b', activation='b', commit='c',
                  writegate='d', writeconst='d', wide='e', mem='f', call='g', overhead='h',
                  other='i', eventgate='d', dispatch='h')


def source_role(code, note, block, wide, kind):
    if code.startswith((b'GRHSIM_PERF_', b'if constexpr (WOLVRIX_GRHSIM_')) or b'profile_clock()' in code:
        return None
    if code.startswith(b'sn_') and b'_chunk' in code and code.endswith(b';'):
        return 'dispatch'
    if block == 'write' or block == 'memory':
        if any(value in code for value in PENDING) or b'needs_next_round = true' in code:
            return 'commit'
        if block == 'memory' and b'committed_state_value.' in code:
            return 'mem'
        return 'commit'
    if block == 'call' or b'_dpi_argument_' in code or b'_literal_argument_' in code:
        return 'call'
    if (b'publication_changed' in code or b'boundary_changed' in code or
            b'monitor_report_pending' in code or any(value in code for value in PENDING)):
        if b'|=' in code and any(value in code for value in PENDING):
            return 'activation'
        return 'pubcmp'
    lhs, operator, rhs = code.partition(b' = ')
    if lhs.startswith((b'compute_boundary_value.', b'output_value.')):
        return 'pubstore'
    if (b'grh.registerReadArrayPort' in note or b'grh.memoryReadPort' in note or
            (b'committed_state_value.' in code and b'][' in code)):
        return 'mem'
    if b'grhsim.registerWrite' in note or b'grhsim.latchWrite' in note:
        return 'mem' if b'Array' in note else 'commit'
    if b'grhsim.dpiCall' in note or b'grhsim.systemTask' in note or b'grhsim.systemFunction' in note:
        return 'call'
    if WIDE_TYPE.search(code) or (wide and any(word in wide for word in IDENTIFIER.findall(code))):
        return 'wide'
    if kind == 'call' and (b' = ' in code or code.startswith(b'::')):
        return 'call'
    return 'pc'


def scan_source(path, kinds, wide_members, keep_lines, folded_writes=False):
    current = None
    rows = {}
    line_roles = {} if keep_lines else None
    block_at_indent = {}
    wide = set(wide_members)
    # Fields are added only when the line actually references them, so ordinary lines
    # do not need token scans through the 280 MB model header's complete field index.
    with path.open('rb') as source:
        for number, raw in enumerate(source, 1):
            if raw[:1] not in b' \t\n':
                match = METHOD.match(raw)
                if match:
                    name = match[1].decode()
                    sn, batch = SN.fullmatch(name), BATCH.fullmatch(name)
                    if sn or batch:
                        kind = kinds[int(sn[1])] if sn else 'batch'
                        current = rows[name] = (kind, Counter())
                        block_at_indent = {}
                        wide = set()
                        if keep_lines:
                            line_roles[number] = (name, 'overhead')
                    else:
                        current = None
                elif folded_writes and raw.startswith(b'} catch') and current:
                    if keep_lines:
                        line_roles[number] = (name, 'other')
                elif raw.startswith(b'}') and current:
                    if keep_lines:
                        line_roles[number] = (name, 'overhead')
                    current = None
                continue
            if current is None:
                continue
            kind, counts = current
            code0, _, note = raw.partition(b' /*')
            code = code0.strip()
            indent = len(code0) - len(code0.lstrip())
            role = None
            if not code:
                continue
            for level in tuple(block_at_indent):
                if indent <= level:
                    del block_at_indent[level]
            block = next(reversed(block_at_indent.values()), '')
            if code == b'}':
                if keep_lines:
                    line_roles[number] = (name, 'overhead' if indent <= 4 else 'other')
                continue
            if kind == 'batch':
                if any(token in code for token in (b'compute_blocked_', b'compute_pending_unblocked', b'event_gate',
                                                    b'event_open', b'event_masks')):
                    role = 'eventgate'
                elif not code.startswith((b'GRHSIM_PERF_', b'if constexpr (WOLVRIX_GRHSIM_')):
                    role = 'dispatch'
            elif match := WIDE_DECLARATION.fullmatch(code):
                if WIDE_TYPE.search(code):
                    wide.add(match[1])
                role = 'overhead'
            elif code.endswith(b'{};') and DECLARATION.fullmatch(code):
                role = 'overhead'
            elif code.startswith(b'if constexpr (WOLVRIX_GRHSIM_'):
                if code.endswith(b'{'):
                    block_at_indent[indent] = 'disabled'
                continue
            elif block == 'disabled':
                continue
            elif folded_writes and code.startswith(b'if (const bool write_enable_'):
                role = ('writeconst' if b'compute_boundary_value.' not in code and b'UINT64_C(0x1)' in code
                        and b'(((std::uint8_t)UINT64_C(0x1)))' in code else 'writegate')
            elif folded_writes and (b'needs_next_round = true' in code
                                    or (kind == 'write' and code.startswith(PENDING) and b'|=' in code)):
                role = 'commit'
            elif folded_writes and kind == 'write' and code.startswith(b'if (') and b'written_value_' in code:
                role = 'commit'
                if code.endswith(b'{'):
                    block_at_indent[indent] = 'write'
            elif folded_writes and kind == 'write' and code.startswith(b'committed_state_value.') and b' = ' in code:
                role = 'mem' if b'[' in code.partition(b' = ')[0] else 'commit'
            elif folded_writes and kind == 'write' and b'written_value_' in code and b' = ' in code:
                role = 'commit'
            elif code.startswith(b'if (') and (b'grhsim.registerWrite' in note or b'grhsim.latchWrite' in note or b'grhsim.memoryWrite' in note):
                role = 'writegate'
                if code.endswith(b'{'):
                    block_at_indent[indent] = 'memory' if b'Array' in note or b'memoryWrite' in note else 'write'
            elif code.startswith(b'if (') and (b'grhsim.dpiCall' in note or b'grhsim.systemTask' in note or b'grhsim.systemFunction' in note):
                role = 'writegate'
                if code.endswith(b'{'):
                    block_at_indent[indent] = 'call'
            else:
                role = source_role(code, note, block, wide, kind)
                if role == 'pc' and (b'compute_boundary_value.' in code or b'committed_state_value.' in code or b'chunkFrame.' in code):
                    if any(word in wide_members for word in IDENTIFIER.findall(code)):
                        role = 'wide'
            if role:
                if keep_lines:
                    line_roles[number] = (name, role)
                if role != 'overhead':
                    counts[role] += 1
    for _, counts in rows.values():
        counts['overhead'] = 1
    return rows, line_roles


def exe_counts():
    with (R07 / 'codex/symbol-sizes.tsv').open() as stream:
        rows = list(csv.DictReader(stream, delimiter='\t'))
    kinds = {int(row['ordinal']): row['kind'] for row in rows}
    widths = {int(row['ordinal']): int(row['symbol_bytes']) for row in rows}
    with (R07 / 'counting/schedule.nodes.tsv').open() as stream:
        counts = {
            int(row['ordinal']): sum(int(row[f'exec_{i}']) for i in range(9))
            for row in csv.DictReader(stream, delimiter='\t')
        }
    if counts.keys() != kinds.keys():
        raise ValueError('R07 node weights do not match its symbol table')
    return kinds, widths, counts


def object_text(path):
    sections = subprocess.check_output(['readelf', '-SW', str(path)], text=True)
    fields = re.search(r'\]\s+\.text\s+PROGBITS\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)', sections)
    _, offset, width = (int(field, 16) for field in fields.groups())
    with path.open('rb') as stream:
        stream.seek(offset)
        return stream.read(width)


def calibrate(debug_path, source, line_roles):
    original = source.with_suffix('.o')
    exact_text = object_text(original) == object_text(debug_path)
    if not exact_text:
        raise ValueError(f'{debug_path} .text differs from {original}')
    _, objects, _ = text_symbols(debug_path)
    extents = sorted((address, address + size, name) for name, (address, size) in objects.items())
    starts = [start for start, _, _ in extents]
    assigned = defaultdict(Counter)
    for left, right, filename, line in line_ranges(debug_path):
        if right <= left:
            continue
        index = max(0, bisect_right(starts, left) - 1)
        while index < len(extents) and extents[index][0] < right:
            start, stop, name = extents[index]
            width = min(stop, right) - max(start, left)
            if width > 0:
                loc = line_roles.get(line) if filename == source.name else None
                if loc and loc[0] == name:
                    role = loc[1]
                elif line == 0:
                    role = 'other'
                elif filename == source.name:
                    role = 'overhead'
                else:
                    role = 'other'
                assigned[name][role] += width
            index += 1
    for _, __, name in extents:
        gap = objects[name][1] - assigned[name].total()
        if gap < 0:
            raise ValueError(f'overlapping line intervals in {name} of {debug_path}')
        assigned[name]['other'] += gap
    return assigned


def fit(rows, measured, groups=(*KINDS, 'batch')):
    sums = defaultdict(Counter)
    counts = defaultdict(Counter)
    for name, roles in measured.items():
        kind, terms = rows[name]
        for group in (kind, 'all'):
            sums[group].update(roles)
            counts[group].update(terms)
    weights = {}
    for kind in groups:
        weights[kind] = {}
        for role, prior in PRIORS.items():
            group = kind if counts[kind][role] >= 10 else 'all'
            if role == 'other':
                # Line 0/header attribution and unlabeled gaps get a share per function.
                denominator = counts[kind]['overhead'] or counts['all']['overhead']
                numerator = sums[kind]['other'] if counts[kind]['overhead'] else sums['all']['other']
            else:
                denominator = counts[group][role]
                numerator = sums[group][role]
            weights[kind][role] = numerator / denominator if denominator else prior
    return weights


def allocate(terms, weights, width):
    shares = {role: value * weights[role] for role, value in terms.items()}
    if 'other' not in terms:
        shares['other'] = weights['other']
    norm = sum(shares.values())
    return Counter({role: width * value / norm for role, value in shares.items()})


def batch_bounds(unit_sources, kinds, counts):
    owned = defaultdict(list)
    batch = None
    for path in unit_sources:
        with path.open('rb') as stream:
            for raw in stream:
                if raw.startswith(b'void GrhSIM_SimTop::'):
                    match = METHOD.match(raw)
                    batch = BATCH.fullmatch(match[1].decode()) if match else None
                elif batch and (match := re.match(rb'\s*sn_(\d+)\(', raw)):
                    owned[batch[0]].append(int(match[1]))
    # Each node is entered at most once per round. No per-batch entry count in R07.
    with (R07 / 'counting/schedule.rounds.tsv').open() as stream:
        rounds = sum(int(row['rounds']) for row in csv.DictReader(stream, delimiter='\t'))
    return {batch: max((counts[ordinal] for ordinal in ordinals), default=0)
            for batch, ordinals in owned.items()}, rounds


def core_helpers():
    pattern = re.compile(r'GrhSIM_SimTop::(p_event(?:_chunk\d+)?|update_event_gate_activity|p_compute(?:_chunk\d+)?|eval)\(')
    output = subprocess.check_output(['objdump', '-t', '-C', '-j', '.text', str(BINARY)], text=True)
    helpers = {}
    for line in output.splitlines():
        if match := FUNCTION.fullmatch(line):
            address, size, signature = match.groups()
            if name := pattern.match(signature):
                helpers[name[1]] = int(size, 16)
    return helpers


def direct_pending_accesses(symbols, kinds, counts):
    """Checked machine-byte floor for statically addressable pending array accesses."""
    extents = []
    for name, (start, width) in symbols.items():
        if node := SN.fullmatch(name):
            ordinal = int(node[1])
            extents.append((start, start + width, ordinal))
    extents.sort()
    static, weighted = defaultdict(Counter), defaultdict(Counter)
    command = ['objdump', '-d', '-w', '-j', '.text', str(BINARY)]
    index = 0
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        for line in process.stdout:
            # Every displacement in [PENDING_BASE, PENDING_BASE+SIZE) begins 0x190.
            if b'0x190' not in line:
                continue
            match = DISASSEMBLED.match(line)
            if match is None:
                continue
            address, encoded, opcode, operands = match.groups()
            address = int(address, 16)
            while index < len(extents) and extents[index][1] <= address:
                index += 1
            if index == len(extents):
                break
            if extents[index][0] > address:
                continue
            _, _, ordinal = extents[index]
            valid = [part for part in DISPLACEMENT.findall(operands)
                     if PENDING_BASE <= int(part, 16) < PENDING_BASE + PENDING_SIZE]
            if not valid:
                continue
            width = len(encoded.split())
            kind = kinds[ordinal]
            # AT&T puts destination last. Commas in the candidate operand are
            # absent, since only known constant [base+displacement] forms qualify.
            destination = operands.split(b'#', 1)[0].rsplit(b',', 1)[-1].strip()
            touches_destination = bool(DISPLACEMENT.fullmatch(destination))
            if touches_destination and opcode.startswith((b'or', b'vpor')):
                role = 'memory_destination_or'
            elif touches_destination and opcode.startswith((b'mov', b'vmov')):
                role = 'memory_store'
            else:
                role = 'other_memory_access'
            static[kind][role] += width
            weighted[kind][role] += width * counts[ordinal]
        # Drain remaining disassembly when the last supernode is already past.
        for _ in process.stdout:
            pass
        if process.wait():
            raise ValueError('objdump failed while scanning pending displacements')
    return {
        'pending_array_base_displacement': hex(PENDING_BASE),
        'pending_array_bytes': PENDING_SIZE,
        'linked_instruction_bytes': static,
        'weighted_linked_instruction_bytes_per_cycle': {
            kind: {role: value / CYCLES for role, value in totals.items()} for kind, totals in weighted.items()
        },
        'limits': 'Direct %rXX plus displacement references only. Local byte flags and register-only calculations are omitted. '
                  'The base displacement is hand-checked from sn_8060, source byte 8795 at displacement 0x190782b.',
    }


def main():
    kinds, widths, counts = exe_counts()
    text_size, symbols, _ = text_symbols(BINARY)
    observed_widths = Counter()
    for name, (_, width) in symbols.items():
        if node := SN.fullmatch(name):
            observed_widths[int(node[1])] += width
    if dict(observed_widths) != widths:
        raise ValueError('R07 symbol widths differ from the promoted complete model')
    cache = R09 / 'attribution-source.json'
    sources = sorted(MODEL.glob('grhsim_SimTop*.cpp'))
    debug_units = {int(path.stem.split('tu')[-1]): path for path in (R09 / 'calibration').glob('complete-tu*.o')}
    if cache.exists():
        stored = json.loads(cache.read_bytes())
        rows = {name: (kind, Counter(terms)) for name, (kind, terms) in stored['rows'].items()}
        wide_members = {member.encode() for member in stored['wide_members']}
        lower_counts = stored['batch_lower_counts']
        rounds = stored['rounds']
    else:
        wide_members = set()
        with (MODEL / 'grhsim_SimTop.hpp').open('rb') as stream:
            for raw in stream:
                if b'_BitInt(' in raw or b'__int128' in raw:
                    wide_members.update(WIDE_MEMBER.findall(raw))
        rows = {}
        for source in sources:
            parsed, _ = scan_source(source, kinds, wide_members, False)
            rows.update(parsed)
        lower_counts, rounds = batch_bounds(sources, kinds, counts)
        cache.write_text(json.dumps({'rows': rows, 'wide_members': sorted(value.decode() for value in wide_members),
                                     'batch_lower_counts': lower_counts, 'rounds': rounds}) + '\n')
    missing = symbols.keys() - rows.keys()
    if missing:
        raise ValueError(f'{len(missing)} ELF symbols have no source row: {sorted(missing)[:10]}')
    measured = {}
    unit_results = {}
    for unit, debug_path in sorted(debug_units.items()):
        source = MODEL / f'grhsim_SimTop_tu{unit}.cpp'
        _, roles = scan_source(source, kinds, wide_members, True)
        calibration = calibrate(debug_path, source, roles)
        measured.update(calibration)
        unit_results[unit] = calibration
    weights = fit(rows, measured)
    static = Counter()
    weighted = Counter()
    batch_static = Counter()
    batch_lower = Counter()
    batch_upper = Counter()
    by_kind = defaultdict(Counter)
    by_kind_weighted_terms = defaultdict(Counter)
    by_kind_weighted_roles = defaultdict(Counter)
    by_kind_static_roles = defaultdict(Counter)
    table = R09 / 'attribution-symbols.tsv'
    with table.open('w') as stream:
        output = csv.writer(stream, delimiter='\t', lineterminator='\n')
        output.writerow(('symbol', 'kind', 'actual_bytes', 'execs', *CATEGORIES, 'measured'))
        for name, (_, width) in symbols.items():
            kind, terms = rows[name]
            roles = measured.get(name) or allocate(terms, weights[kind], width)
            if abs(roles.total() - width) > 0.01:
                raise ValueError(f'{name} attribution does not match linked symbol width')
            categories = Counter()
            for role, value in roles.items():
                categories[ROLE_CLASS[role]] += value
            static.update(categories)
            if match := SN.fullmatch(name):
                executions = counts[int(match[1])]
                weighted.update({category: value * executions / CYCLES for category, value in categories.items()})
                by_kind[kind].update({category: value * executions / CYCLES for category, value in categories.items()})
                by_kind_weighted_terms[kind].update({role: value * executions / CYCLES for role, value in terms.items()})
                by_kind_weighted_roles[kind].update({role: value * executions / CYCLES for role, value in roles.items()})
                by_kind_static_roles[kind].update(roles)
            else:
                executions = ''
                batch_static.update(categories)
                match = BATCH.fullmatch(name)
                low = 0 if match[2] else lower_counts.get(match[0], 0)
                batch_lower.update({category: value * low / CYCLES for category, value in categories.items()})
                batch_upper.update({category: value * rounds / CYCLES for category, value in categories.items()})
            output.writerow((name, kind, width, executions, *(f'{categories[key]:.3f}' for key in CATEGORIES), name in measured))
    outside = text_size - static.total()
    helpers = core_helpers()
    event_helper_bytes = sum(size for name, size in helpers.items() if name.startswith(('p_event', 'update_event')))
    dispatch_helper_bytes = sum(size for name, size in helpers.items() if name.startswith('p_compute') or name == 'eval')
    static['d'] += event_helper_bytes
    static['h'] += dispatch_helper_bytes
    static['i'] += outside - event_helper_bytes - dispatch_helper_bytes
    pending_path = R09 / 'attribution-pending.json'
    if not pending_path.exists():
        pending = direct_pending_accesses(symbols, kinds, counts)
        pending_path.write_text(json.dumps(pending, indent=2) + '\n')
    differences = {}
    for unit, calibration in unit_results.items():
        alternate = fit(rows, {name: roles for name, roles in measured.items() if name not in calibration})
        direct, estimated = Counter(), Counter()
        for name, roles in calibration.items():
            kind, terms = rows[name]
            direct.update({category: sum(value for role, value in roles.items() if ROLE_CLASS[role] == category)
                           for category in CATEGORIES})
            estimate = allocate(terms, alternate[kind], roles.total())
            estimated.update({category: sum(value for role, value in estimate.items() if ROLE_CLASS[role] == category)
                              for category in CATEGORIES})
        differences[unit] = {
            'symbols': len(calibration),
            'measured_bytes': direct,
            'holdout_estimated_bytes': estimated,
            'absolute_share_difference_pp': {category: 100 * abs(direct[category] - estimated[category]) / direct.total()
                                             for category in CATEGORIES},
        }
    result = {
        'elf': str(BINARY),
        'text_bytes': text_size,
        'source_roles': ROLE_CLASS,
        'cycle_divisor': CYCLES,
        'measured_symbols': len(measured),
        'calibration_text_sha256': {unit: hashlib.sha256(object_text(path)).hexdigest() for unit, path in debug_units.items()},
        'byte_per_statement_weights': weights,
        'calibration_holdout': differences,
        'static_bytes': static,
        'weighted_node_symbol_bytes_per_cycle': weighted,
        'weighted_node_symbol_bytes_per_cycle_by_kind': by_kind,
        'weighted_node_statement_counts_per_cycle_by_kind': by_kind_weighted_terms,
        'weighted_node_bytes_per_cycle_by_semantic_role': by_kind_weighted_roles,
        'static_node_bytes_by_semantic_role': by_kind_static_roles,
        'batch_static_bytes': batch_static,
        'batch_lower_symbol_bytes_per_cycle': batch_lower,
        'batch_upper_symbol_bytes_per_cycle': batch_upper,
        'core_helpers_static_bytes': helpers,
        'outside_nodes_and_batches_static_bytes': round(outside),
        'rounds': rounds,
        'limitations': [
            'Static linked symbol sizes are exact. Classification outside calibrated symbols uses a statement-count model normalized to each exact symbol size.',
            'DWARF represents optimizer-selected locations. Inlined header ranges and absent line rows remain in other.',
            'Memory means lowered indexed register-array traffic. Reader activation for a state write is in commit, with the data transfer in memory.',
            'Weighted values count the whole function per invocation, including cold branches. R07 did not count batch entries or helper executions.',
            'Batch bounds cover owning scheduler symbols only. Every node is entered at most once per round. Unresolved scheduler chunks have zero lower bound.',
        ],
    }
    (R09 / 'attribution.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: result[key] for key in ('text_bytes', 'measured_symbols', 'static_bytes', 'weighted_node_symbol_bytes_per_cycle')}, indent=2))


if __name__ == '__main__':
    main()
