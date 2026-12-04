#!/usr/bin/env python3
"""Attribute GSIM subStep text to R09 roles using exact and archived line tables."""

import csv
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

from measure_r04_layout import text_symbols
from measure_r09_attribution import object_text
from measure_static_lines import line_ranges

WORK = Path('ptmp/firrtl-ingest')
ORIGINAL = WORK / 'F49/gsim/gsim-compile'
ARCHIVE = WORK / 'F48/rounds/local-r21/gsim/gsim-compile'
OUTPUT = WORK / 'F51/rounds/R09b'
CALIBRATION = (10, 327)
SOURCE = re.compile(rb'void SSimTop::(subStep\d+)\(\) \{')
IDENTIFIER = re.compile(rb'[a-zA-Z_][a-zA-Z_0-9$]*')
TYPE = rb'(?:(?:unsigned |signed )?_BitInt\(\d+\)|uint\d+_t|int\d+_t|bool)'
MEMBER = re.compile(rb'(' + TYPE + rb') (\w[\w$]*)(\[\d+\])*; // width = (\d+)')
DECLARATION = re.compile(TYPE + rb' ([\w$]+)(?:\[\d+\])*(?=;| =)')
WIDE = re.compile(rb'(?:_BitInt\((?:6[5-9]|[7-9]\d|\d{3,})\)|__int128|UINT_CONCAT[23]\()')
DIRECT = re.compile(rb'(?:[A-Za-z_][\w$]*|0[xX][0-9a-fA-F]+(?:U|L)*|\d+(?:U|L)*)')
BARE_CALL = re.compile(rb'^([\w$]+)\(')
INDEXED = re.compile(rb'([a-zA-Z_][\w$]*)\[')
COMPARE = re.compile(rb'\b([a-zA-Z_][\w$]*)\$old\$\d+')
MEMORY_COPY = re.compile(rb'(?:memcpy|memset)\(([A-Za-z_][\w$]*)')
STAGE_ASSIGNMENT = re.compile(rb'^[\w$]+\$NEXT[\w$]*(?:\[[^\n]*\])? = ')
ROLE_CATEGORY = {
    'logic': 'a', 'snapshot': 'b', 'compare': 'b', 'publish': 'b', 'activate': 'b',
    'state_store': 'c', 'state_snapshot': 'c', 'state_compare': 'c', 'state_activate': 'c',
    'guard_write': 'd', 'guard_call': 'd', 'guard_reset': 'd', 'wide': 'e',
    'memory_read': 'f', 'memory_write': 'f', 'call': 'g', 'step_overhead': 'h',
    'dispatch': 'h', 'other': 'i',
}
WRITE_ROLES = {'state_store', 'memory_write', 'stage_write', 'guard_write'}
CALL_ROLES = {'call', 'guard_call'}


def member_index(path):
    members, wide, indexed, states, calls = set(), set(), set(), set(), set()
    with path.open('rb') as source:
        for raw in source:
            if raw.startswith(b'void ') and not raw.startswith(b'void SSimTop::'):
                if match := BARE_CALL.match(raw[5:]):
                    calls.add(match[1])
            if not (match := MEMBER.match(raw)):
                continue
            _, name, dimensions, width = match.groups()
            members.add(name)
            if dimensions:
                indexed.add(name)
            if int(width) > 64:
                wide.add(name)
            if b'$NEXT' in name:
                states.add(name.replace(b'$NEXT', b'', 1))
    calls.update((b'gAssert', b'gprintf', b'printf', b'puts', b'fflush', b'exit', b'abort'))
    return members, wide, indexed, states & members, calls


def classify(code, index, local_wide, active_role):
    members, wide, indexed, states, calls = index
    if code.startswith((b'if(unlikely(activeFlags[', b'if(unlikely(oldFlag &', b'uint8_t oldFlag = activeFlags[')):
        return 'dispatch', None
    if code.startswith(b'activeFlags[') and b' = 0;' in code:
        return 'dispatch', None
    if code.startswith(b'oldFlag = -1;') or code == b'activateAll();':
        return active_role, None
    if b'|=' in code and (b'activeFlags[' in code or code.startswith(b'oldFlag |=')):
        return active_role, None
    if code.startswith(b'subReset'):
        return 'guard_reset', None
    if match := COMPARE.search(code):
        target = match[1]
        if code.startswith(b'bool cond_') or code.startswith((b'if (', b'if(')):
            if target in states:
                return 'state_compare', 'state_activate'
            return 'compare', 'activate'
        return ('state_snapshot' if target in states else 'snapshot'), None
    if match := BARE_CALL.match(code):
        if match[1] in calls:
            return 'call', None
    if match := MEMORY_COPY.search(code):
        if match[1] in indexed:
            return 'memory_write', None
    if b'[' in code and any(name in indexed for name in INDEXED.findall(code)):
        lhs, equal, _ = code.partition(b' = ')
        if equal and any(name in indexed for name in INDEXED.findall(lhs)):
            return 'memory_write', None
        return 'memory_read', None
    if code.startswith((b'for (', b'for(', b'while (', b'while(')):
        return 'logic', None
    if code.startswith((b'if (', b'if(', b'} else if (', b'else if (')):
        return 'conditional', None
    if code in (b'} else {', b'else {', b'{', b'}'):
        return None, None
    if match := DECLARATION.match(code):
        if WIDE.match(code.removeprefix(b'unsigned ').removeprefix(b'signed ')):
            local_wide.add(match[1])
        if code.endswith(b';') and b' = ' not in code:
            return 'declaration', None
    lhs, equal, rhs = code.partition(b' = ')
    bare_lhs = lhs.partition(b'[')[0]
    if equal and bare_lhs in states:
        return 'state_store', None
    if WIDE.search(code) or any(name in wide or name in local_wide for name in IDENTIFIER.findall(code)):
        return 'wide', None
    if equal and bare_lhs in members and DIRECT.fullmatch(rhs.rstrip(b';')):
        return 'publish', None
    if equal or b';' in code:
        return 'logic', None
    return 'other', None


def close_blocks(blocks, indent, roles):
    while blocks and blocks[-1][0] >= indent:
        _, number, contents = blocks.pop()
        if contents & WRITE_ROLES:
            role = 'guard_write'
        elif contents & CALL_ROLES:
            role = 'guard_call'
        elif 'guard_reset' in contents:
            role = 'guard_reset'
        else:
            role = 'logic'
        roles[number] = role
        if blocks:
            blocks[-1][2].update(contents | {role})


def scan_source(path, index):
    lines = {}
    statements = Counter()
    blocks = []
    local_wide = set()
    current = None
    skip_log = False
    active_role = 'activate'
    with path.open('rb') as source:
        for number, raw in enumerate(source, 1):
            if raw.startswith(b'void '):
                if match := SOURCE.fullmatch(raw.rstrip()):
                    current = match[1].decode()
                    lines[number] = 'step_overhead'
                continue
            if current is None:
                continue
            if raw.startswith(b'}'):
                close_blocks(blocks, 0, lines)
                lines[number] = 'step_overhead'
                break
            code = raw.lstrip()
            if code.startswith(b'#ifdef ENABLE_LOG'):
                skip_log = True
            elif code.startswith(b'#endif'):
                skip_log = False
            if skip_log or code.startswith(b'#') or not code.strip():
                continue
            indent = len(raw) - len(code)
            code = code.partition(b'//')[0].rstrip()
            close_blocks(blocks, indent, lines)
            role, owner = classify(code, index, local_wide, active_role)
            if owner:
                active_role = owner
            elif role not in (None, 'activate', 'state_activate'):
                active_role = 'activate'
            if role == 'conditional':
                blocks.append((indent, number, set()))
            elif role:
                lines[number] = role
                if blocks:
                    contents = blocks[-1][2]
                    contents.add(role)
                    if b'$NEXT' in code and STAGE_ASSIGNMENT.match(code):
                        contents.add('stage_write')
            elif code == b'}' and indent <= 4:
                lines[number] = 'dispatch'
    for role in lines.values():
        statements[role] += 1
    return current, lines, statements


def by_line(binary, source, line_roles, extent):
    start, size = extent
    stop = start + size
    roles = Counter()
    for left, right, filename, line in line_ranges(binary):
        width = min(stop, right) - max(start, left)
        if width > 0:
            role = line_roles.get(line, 'other') if filename == source else 'other'
            roles['other' if role == 'declaration' else role] += width
    missing = size - roles.total()
    if missing < 0:
        raise ValueError(f'overlapping line intervals in {binary} {source}')
    roles['other'] += missing
    return roles


def categories(roles):
    result = dict.fromkeys('abcdefghi', 0)
    for role, size in roles.items():
        result[ROLE_CATEGORY[role]] += size
    return result


def scaled(roles, width):
    return Counter({role: size * width / roles.total() for role, size in roles.items()})


def text_relocations(path):
    output = subprocess.check_output(['objdump', '-r', '-j', '.text', str(path)], text=True)
    return [line.split() for line in output.splitlines() if re.match(r'^[0-9a-f]+\s+R_', line)]


def main():
    model = ORIGINAL / 'model'
    alternate = ARCHIVE / 'model'
    text_size, linked, _ = text_symbols(ORIGINAL / 'emu')
    archived_size, archived, _ = text_symbols(ARCHIVE / 'emu')
    if linked.keys() != archived.keys():
        raise ValueError('historical GSIM subStep symbols differ from the baseline')
    if not (model / 'SimTop.h').samefile(alternate / 'SimTop.h'):
        raise ValueError('historical GSIM header does not share the baseline inode')
    index = member_index(model / 'SimTop.h')
    role_total = Counter()
    historical_total = Counter()
    shape_total = Counter()
    debug_hits = {}
    functions = {}
    rows = []
    sources = sorted(model.glob('SimTop*.cpp'))
    for source in sources:
        if not source.samefile(alternate / source.name):
            raise ValueError(f'historical GSIM source does not share the baseline inode: {source}')
        name, line_roles, counts = scan_source(source, index)
        if name is None:
            continue
        original_object = source.with_suffix('.o')
        history_object = alternate / original_object.name
        _, history_symbols, _ = text_symbols(history_object)
        history_extent = history_symbols[name]
        if history_extent[1] != archived[name][1]:
            raise ValueError(f'historical linked and object extents differ for {name}')
        history_roles = by_line(history_object, source.name, line_roles, history_extent)
        historical_total.update(history_roles)
        address, width = linked[name]
        estimate = scaled(history_roles, width)
        attributed = estimate
        unit = int(source.stem[6:])
        if unit in CALIBRATION:
            calibration = OUTPUT / f'calibration/gsim-tu{unit}.o'
            if calibration.exists():
                data = object_text(calibration)
                if object_text(original_object) != data:
                    raise ValueError(f'calibration .text differs from the baseline for TU {unit}')
                if text_relocations(calibration) != text_relocations(original_object):
                    raise ValueError(f'calibration .text relocations differ from the baseline for TU {unit}')
                _, exact_symbols, _ = text_symbols(calibration)
                if exact_symbols[name][1] != width:
                    raise ValueError(f'calibration .text symbol length differs for {name}')
                attributed = by_line(calibration, source.name, line_roles, exact_symbols[name])
                got, predicted = categories(attributed), categories(estimate)
                debug_hits[unit] = {
                    'symbol': name, 'bytes': width, 'text_sha256': hashlib.sha256(data).hexdigest(),
                    'exact_text_relocations': True,
                    'calibrated_bytes': got, 'historical_share_estimated_bytes': predicted,
                    'absolute_share_difference_pp': {
                        role: 100 * abs(got[role] - predicted[role]) / width for role in got
                    },
                }
        role_total.update(attributed)
        shape_total.update(counts)
        functions[name] = (source.name, width)
        values = categories(attributed)
        rows.append((name, source.name, hex(address), width, history_extent[1], unit in debug_hits,
                     *(f'{values[key]:.3f}' for key in 'abcdefghi')))
    if functions.keys() != linked.keys():
        raise ValueError('GSIM source subSteps do not match ELF symbols')
    substep_bytes = sum(size for _, size in linked.values())
    rounding_bound = abs(role_total.total() - substep_bytes)
    if rounding_bound > 1e-5:
        raise ValueError('GSIM role totals do not close to the exact linked subStep span')
    result = {
        'elf': str(ORIGINAL / 'emu'), 'whole_text_bytes': text_size,
        'historical_elf': str(ARCHIVE / 'emu'), 'historical_whole_text_bytes': archived_size,
        'source_identity': f'The baseline and historical header and all {len(sources)} C++ units share inodes.',
        'paired_state_members': len(index[3]),
        'substep_count': len(functions), 'substep_text_bytes': substep_bytes,
        'outside_substep_bytes': text_size - substep_bytes,
        'substep_bytes_by_category': categories(role_total), 'substep_bytes_by_role': role_total,
        'historical_substep_bytes_by_category': categories(historical_total),
        'active_source_lines_by_role': shape_total, 'exact_calibration': debug_hits,
        'limitations': [
            'Base ELF has no line tables. Shares for each uncalibrated subStep come from its matching historical line-table build and scale to the exact baseline symbol size.',
            'The historical build used -std=c++20 -march=native -fno-strict-aliasing in addition to -O3 and line tables. Baseline used -O3 defaults.',
            'Source attribution gives one role to each line. A compound expression assigned directly to a member can contain arithmetic and publication. Source line 0, missing ranges and other-file lines retain role i.',
            'Register commit uses register source names that pair with declared $NEXT state, including suffixes added by splitting. Assignment to $NEXT computes the pending state and is charged by statement shape. Complex register/array accesses can fuse roles.',
            'Write and call guards are labeled by the guarded source effects. Ordinary oldFlag and activeFlags dispatch guards are h. Reset call sites are d.',
        ],
    }
    (OUTPUT / 'gsim-attribution.json').write_text(json.dumps(result, indent=2) + '\n')
    with (OUTPUT / 'gsim-symbols.tsv').open('w') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(('symbol', 'source', 'address', 'linked_bytes', 'historical_bytes', 'exact_calibration', *'abcdefghi'))
        writer.writerows(sorted(rows, key=lambda row: int(row[0][7:])))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
