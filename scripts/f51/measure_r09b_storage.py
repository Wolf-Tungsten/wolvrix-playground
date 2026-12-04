#!/usr/bin/env python3
"""Count emitted storage fields and distinct annotated register/array ports."""

import json
import re
import subprocess
from collections import Counter, defaultdict

from measure_r09b_inventory import COMPLETE, GSIM, OUTPUT
from measure_r09b_gsim import MEMBER

FULL = COMPLETE.parents[2] / 'model'
GSIM_MODEL = GSIM.parent / 'model'
REGISTER = re.compile(rb'grh\.(registerDecl|latchDecl|memoryDecl)\b')
PORT = re.compile(rb'op o(\d+) ((?:grh|grhsim)\.(?:registerReadArrayPort|registerWriteArrayPort|registerReadPort|registerWritePort|latchWritePort|memoryReadPort|memoryWritePort))')
BIT_WIDTH = re.compile(rb'_BitInt\((\d+)\)')
NEXT = re.compile(rb'\$NEXT(?=_\d|$)')


def count_full_fields():
    counts, examples = Counter(), defaultdict(list)
    with (FULL / 'grhsim_SimTop.hpp').open('rb') as handle:
        for line in handle:
            code, _, note = line.partition(b'/*')
            if match := REGISTER.search(note):
                key = 'memory' if match[1] == b'memoryDecl' else 'array' if b'std::array<' in code else 'scalar_state'
                counts[key] += 1
                if len(examples[key]) < 2:
                    examples[key].append(code.strip().decode()[:230])
            if b'/* value v' in line and (width := BIT_WIDTH.search(code)) and int(width[1]) > 64:
                counts['wide_value_fields'] += 1
    return counts, examples


def count_gsim_fields():
    counts, examples = Counter(), defaultdict(list)
    next_fields, declared_fields = set(), set()
    with (GSIM_MODEL / 'SimTop.h').open('rb') as handle:
        for line in handle:
            if not (match := MEMBER.match(line)):
                continue
            _, name, dimensions, width = match.groups()
            declared_fields.add(name)
            if NEXT.search(name):
                current = NEXT.sub(b'', name)
                next_fields.add((current, bool(dimensions)))
            if dimensions:
                counts['array'] += 1
                if len(examples['array']) < 2:
                    examples['array'].append(line.strip().decode()[:230])
            if int(width) > 64 and not NEXT.search(name):
                counts['wide_value_fields'] += 1
    counts['scalar_state'] = sum(name in declared_fields and not dims for name, dims in next_fields)
    counts['next_fields_without_current_match'] = sum(name not in declared_fields for name, _ in next_fields)
    counts['paired_array_state'] = sum(name in declared_fields and dims for name, dims in next_fields)
    return counts, examples


def full_ports():
    paths = sorted(FULL.glob('grhsim_SimTop_tu*.cpp'))
    command = ['rg', '-o', '--no-filename', PORT.pattern.decode(), *map(str, paths)]
    unique = defaultdict(set)
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        for line in process.stdout:
            match = PORT.fullmatch(line.rstrip())
            if match is None:
                raise ValueError(f'bad source annotation: {line!r}')
            unique[match[2].decode().split('.')[1]].add(int(match[1]))
        if process.wait():
            raise ValueError('failed to read full-model annotations')
    return {role: len(ids) for role, ids in sorted(unique.items())}


def main():
    full, full_examples = count_full_fields()
    gsim, gsim_examples = count_gsim_fields()
    result = {
        'full_header_fields': full, 'gsim_header_fields': gsim,
        'full_source_port_ids': full_ports(), 'full_examples': full_examples, 'gsim_examples': gsim_examples,
        'method': 'Full: committed-state declarations annotated as GRH register/latch/memory, array from C++ type. '
                  'GSIM: scalar state names with paired $NEXT and current fields, all declared arrays include nonstate arrays. '
                  'Full wide fields are named >64 bit values in the header; GSIM uses >64 bit fields except $NEXT copies. '
                  'Full accesses deduplicate annotated GRH operation IDs across generated translation units.',
    }
    (OUTPUT / 'storage.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
