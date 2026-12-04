#!/usr/bin/env python3
"""Account for each linked .text byte by symbol extent and object provenance."""

import csv
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from measure_r04_layout import BATCH, SN, SUBSTEP

WORK = Path('ptmp/firrtl-ingest')
HISTORICAL = WORK / 'F51/rounds/R09b'
OUTPUT = HISTORICAL.parent / os.environ.get('R09B_ROUND', HISTORICAL.name)
COMPLETE = Path(os.environ.get('R09B_COMPLETE', WORK / 'F51/frontier/complete/emu/grhsim-compile/emu'))
COMPLETE_MODEL = Path(os.environ.get('R09B_COMPLETE_MODEL', WORK / 'F51/frontier/complete/model'))
GSIM = Path(os.environ.get('R09B_GSIM', WORK / 'F49/gsim/gsim-compile/emu'))
GSIM_MODEL = Path(os.environ.get('R09B_GSIM_MODEL', GSIM.parent / 'model'))
TEXT_SECTION = re.compile(r'\]\s+\.text\s+PROGBITS\s+([\da-f]+)\s+([\da-f]+)\s+([\da-f]+)')
DATA_SECTION = re.compile(r'\]\s+(\.rodata|\.data|\.bss)\s+\w+\s+[\da-f]+\s+[\da-f]+\s+([\da-f]+)')
SYMBOL = re.compile(r'^([\da-f]+)\s+(.*?)\s+\.text\s+([\da-f]+)\s+(.+)$')
OBJECT_SYMBOL = re.compile(r'^(.+\.o): (.+) ([TtWwiI]) [\da-f]+ ([\da-f]+)$')
METHOD = re.compile(r'^(?:GrhSIM_SimTop|SSimTop)::(~?\w+)(?:\[abi:\w+\])?\(')

# Canonical x86 NOP encodings used by the two linked images, and trap padding.
PADDING = re.compile(rb'(?:[\x90\xcc]|\x66+\x90|(?:[\x66\x2e])*\x0f\x1f(?:\x00|\x40\x00|\x44\x00\x00|\x80\x00{4}|\x84\x00{5}))+')
PADDING_SUFFIX = re.compile(PADDING.pattern + rb'\Z')
DIFF_OBJECTS = set('coverage diffstate difftest difftrace golden goldenmem instructions load query refill refproxy spikedasm store sync_states tlb traps'.split())
DPI_OBJECTS = {'difftest-dpic', 'difftest-extmodule', 'unimpl-blackbox'}
PLATFORM_OBJECTS = set('SimJTAG args common compress config device dut elfloader emu flash globalmem keyboard lightsss main mpool perf ram remote_bitbang sdcard uart vga'.split())
STARTUP = {'deregister_tm_clones', 'register_tm_clones', '__do_global_dtors_aux', 'frame_dummy'}


def object_owners(binary):
    paths = sorted((binary.parent / 'other').glob('*.o'))
    owners = defaultdict(set)
    if not paths:
        return owners
    raw = subprocess.check_output(['nm', '-A', '-C', '-P', '--defined-only', *map(str, paths)], text=True)
    for line in raw.splitlines():
        if match := OBJECT_SYMBOL.fullmatch(line):
            path, name, _, width = match.groups()
            owners[(name, int(width, 16))].add(Path(path).stem)
    return owners


def section_and_header_sizes(binary, model):
    sections = subprocess.check_output(['readelf', '-SW', str(binary)], text=True)
    headers = {}
    for path in sorted(model.iterdir()):
        if path.is_file() and path.suffix in ('.h', '.hpp', '.hh', '.hxx'):
            with path.open('rb') as handle:
                lines = sum(block.count(b'\n') for block in iter(lambda: handle.read(1024 * 1024), b''))
            headers[path.name] = {'bytes': path.stat().st_size, 'lines': lines}
    return {
        'sections': {section: int(size, 16) for section, size in DATA_SECTION.findall(sections)},
        'headers': headers,
        'header_totals': {key: sum(row[key] for row in headers.values()) for key in ('bytes', 'lines')},
    }


def classify(name, size, owners):
    if method := METHOD.match(name):
        name = method[1]
        if SN.fullmatch(name):
            return 'sn'
        if BATCH.fullmatch(name):
            return 'batch'
        if SUBSTEP.fullmatch(name):
            return 'substep'
        if name.startswith('dumpState'):
            return 'checkpoint'
        if name.startswith(('init', 'subReset', 'resetAll', 'random_next')) or name in ('GrhSIM_SimTop', 'SSimTop'):
            return 'init_reset'
        if name.startswith(('p_event', 'update_event_gate')):
            return 'event_helpers'
        if name.startswith(('p_compute', 'p_nba', 'nba_block', 'eval')) or name in ('step', 'activateAll'):
            return 'schedule_helpers'
        if name.startswith(('p_input', 'p_output', 'get_', 'set_')) and name not in ('set_runtime_profile_enabled',):
            return 'io_helpers'
        if name.startswith(('system_task', 'task_')):
            return 'generated_task_helpers'
        if name.startswith('constant_val_'):
            return 'constant_helpers'
        if name.startswith(('configure_waveform', 'waveform_', 'profile_', 'perf_', 'set_runtime_profile_', 'dump_runtime_profile')):
            return 'waveform_profile'
        return 'other_model'
    if re.search(r'\[(?:clone )?\.cold(?:[.\d]*)\]', name):
        return 'cold_paths'
    if name == 'gprintf(char const*, ...)':
        return 'generated_task_helpers'
    found = owners.get((name, size), set())
    if found:
        categories = {object_class(owner) for owner in found}
        if len(categories) == 1:
            return categories.pop()
        return 'common_library'
    if name.startswith(('std::', 'void std::', 'char* std::', 'unsigned long std::', 'operator ',
                        '__', '_start', '_GLOBAL__sub_I', 'frame_dummy', 'deregister_tm_clones',
                        'register_tm_clones', 'atexit', 'dso_handle')) or 'std::' in name.partition('(')[0]:
        return 'common_library'
    return 'unresolved_symbol'


def object_class(owner):
    if owner in DPI_OBJECTS:
        return 'dpi_glue'
    if owner in DIFF_OBJECTS:
        return 'difftest'
    if owner in PLATFORM_OBJECTS:
        return 'testbench'
    if owner in ('grhsim', 'gsim'):
        return 'simulator_adapter'
    return 'other_runtime_object'


def read_text(binary):
    sections = subprocess.check_output(['readelf', '-SW', str(binary)], text=True)
    start, offset, size = (int(value, 16) for value in TEXT_SECTION.search(sections).groups())
    with binary.open('rb') as handle:
        handle.seek(offset)
        data = handle.read(size)
    if len(data) != size:
        raise ValueError(f'truncated .text in {binary}')
    return start, data


def inventory(binary, label):
    start, data = read_text(binary)
    owners = object_owners(binary)
    end = start + len(data)
    extents = defaultdict(set)
    startup = []
    raw = subprocess.check_output(['objdump', '-t', '-C', '-j', '.text', str(binary)], text=True)
    for line in raw.splitlines():
        if match := SYMBOL.fullmatch(line):
            address, _, width, name = match.groups()
            address, width = int(address, 16), int(width, 16)
            if not width:
                if name in STARTUP:
                    startup.append((address, name))
                continue
            if not start <= address < address + width <= end:
                raise ValueError(f'{label}: invalid extent for {name}')
            extents[(address, address + width)].add(name.removeprefix('.hidden '))
    first_after_startup = min(left for left, right in extents if left > max(address for address, _ in startup))
    for (address, name), (next_address, _) in zip(sorted(startup), sorted(startup)[1:] + [(first_after_startup, '')]):
        body = data[address - start:next_address - start]
        if padding := PADDING_SUFFIX.search(body):
            body = body[:padding.start()]
        extents[(address, address + len(body))].add(name)
    starts, stops = defaultdict(list), defaultdict(list)
    for (left, right), names in extents.items():
        classes = {classify(name, right - left, owners) for name in names}
        if len(classes) > 1:
            classes.discard('unresolved_symbol')
        category = next(iter(classes)) if len(classes) == 1 else 'symbol_alias_conflict'
        row = (left, right, category, tuple(sorted(names)))
        starts[left].append(row)
        stops[right].append(row)
    points = sorted({start, end, *starts, *stops})
    categories, counts = Counter(), Counter()
    functions = defaultdict(list)
    active = set()
    with (OUTPUT / f'inventory-{label}.tsv').open('w') as handle:
        writer = csv.writer(handle, delimiter='\t', lineterminator='\n')
        writer.writerow(('address', 'bytes', 'category', 'symbols'))
        for left, right in zip(points, points[1:]):
            active.difference_update(stops.get(left, ()))
            for row in starts.get(left, ()):
                active.add(row)
                counts[row[2]] += 1
            if active:
                classes = {row[2] for row in active}
                category = next(iter(classes)) if len(classes) == 1 else 'symbol_overlap_conflict'
                names = tuple(sorted({name for row in active for name in row[3]}))
                functions[category].append((right - left, left, names))
            else:
                chunk = data[left - start:right - start]
                category = 'alignment' if PADDING.fullmatch(chunk) else 'unresolved_gap'
                names = ()
            categories[category] += right - left
            writer.writerow((f'{left:x}', right - left, category, ' | '.join(names)))
    if categories.total() != len(data):
        raise ValueError(f'{label}: .text partition does not close')
    return {
        'elf': str(binary), 'text_start': hex(start), 'text_bytes': len(data),
        'bytes': categories, 'symbol_extents': counts,
        'largest': {category: [(size, hex(address), names) for size, address, names in sorted(rows, reverse=True)[:10]]
                    for category, rows in functions.items()},
    }


def main():
    result = {
        label: {**inventory(binary, label), **section_and_header_sizes(binary, model)}
        for label, binary, model in (('complete', COMPLETE, COMPLETE_MODEL), ('gsim', GSIM, GSIM_MODEL))
    }
    (OUTPUT / 'inventory.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({label: item['bytes'] for label, item in result.items()}, indent=2))


if __name__ == '__main__':
    main()
