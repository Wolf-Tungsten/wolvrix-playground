#!/usr/bin/env python3
"""Lockstep a native write-buffer variant against its emitted RTL module."""
import argparse
import re
import subprocess
from pathlib import Path

from buffers import VARIANTS, layouts


def ports(source, module):
    header = re.search(rf'^module {module}\(.*?^\);', source, re.S | re.M)[0]
    result = []
    for direction, msb, name in re.findall(
            r'^  (input|output)\s+(?:\[(\d+):0\]\s+)?(\w+),?$', header, re.M):
        result.append((direction, name, int(msb or 0) + 1))
    return header, result


def emit_driver(dest, schema, ports, module):
    inputs = [(name, width) for direction, name, width in ports if direction == 'input']
    outputs = [(name, width) for direction, name, width in ports if direction == 'output']
    request_width = 1 + schema['rows'] * (3 + schema['width'])
    lines = [
        f'#include "V{module}.h"',
        '#include "model.hpp"',
        '#include <cstdint>',
        '#include <cstdio>',
        '#include <random>',
        '#include <string>',
        'using namespace xs_bpu;',
        'template<unsigned W> static uint64_t field(Bits<W> value, unsigned offset, unsigned width) {',
        '  return uint64_t(value >> offset) & ((uint64_t(1) << width) - 1);',
        '}',
        'int main(int argc, char** argv) {',
        '  const unsigned cycles = argc > 1 ? std::stoul(argv[1]) : 20000;',
        '  VerilatedContext context;',
        f'  V{module} dut(&context, "buffer");',
        f'  WriteBuffer<{schema["name"]}Layout> model;',
        '  std::mt19937_64 rng(1);',
        '  for (unsigned cycle = 0; cycle < cycles; ++cycle) {',
        '    Bits<%d> request = 0;' % request_width,
    ]
    for name, width in inputs:
        if name in ('clock', 'reset'):
            continue
        mask = (1 << width) - 1 if width < 64 else (1 << 64) - 1
        lines.append(f'    dut.{name} = rng() & 0x{mask:x}ULL;')
    lines += ['    dut.reset = cycle < 4;', '    dut.clock = 0;', '    dut.eval();',
              '    request |= Bits<%d>(dut.reset);' % request_width]
    fields = list(schema['fields'].items())
    for row in range(schema['rows']):
        base = 1 + row * (3 + schema['width'])
        lines += [f'    request |= Bits<{request_width}>(dut.io_write_{row}_valid) << {base};',
                  f'    request |= Bits<{request_width}>(dut.io_read_{row}_ready) << {base + 1};']
        taken = f'dut.io_takenMask_{row}' if f'io_takenMask_{row}' in dict((n, w) for n, w in inputs) else '0'
        lines.append(f'    request |= Bits<{request_width}>({taken}) << {base + 2};')
        data_terms = [f'(Bits<{schema["width"]}>(dut.io_write_{row}_bits_{name}) << {schema["offsets"][name]})'
                      for name, _ in fields]
        lines.append(f'    Bits<{schema["width"]}> data_{row} = ' + ' | '.join(data_terms) + ';')
        lines.append(f'    request |= Bits<{request_width}>(data_{row}) << {base + 3};')
    lines += ['    dut.clock = 1;', '    dut.eval();', '    model.advance(request);']
    for row in range(schema['rows']):
        base = row * (schema['width'] + 1)
        lines += [f'    if (uint64_t(dut.io_read_{row}_valid) != field(model.output, {base}, 1)) {{',
                  f'      std::fprintf(stderr, "cycle=%u port=io_read_{row}_valid RTL=%llu C++=%llu\\n", cycle,',
                  f'                   (unsigned long long)dut.io_read_{row}_valid,',
                  f'                   (unsigned long long)field(model.output, {base}, 1));',
                  '      return 1;', '    }']
        for name, width in fields:
            if name == 'takenMask_0':
                continue
            offset = schema['offsets'][name]
            out = f'dut.io_read_{row}_bits_{name}'
            lines += [f'    if (uint64_t({out}) != field(model.output, {base + 1 + offset}, {width})) {{',
                      f'      std::fprintf(stderr, "cycle=%u port=io_read_{row}_bits_{name} RTL=%llu C++=%llu\\n", cycle,',
                      f'                   (unsigned long long){out},',
                      f'                   (unsigned long long)field(model.output, {base + 1 + offset}, {width}));',
                      '      return 1;', '    }']
    lines += ['  }', '  std::printf("PASS cycles=%u\\n", cycles);', '  return 0;', '}']
    (dest/'check.cpp').write_text('\n'.join(lines) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl', required=True, type=Path)
    parser.add_argument('--model', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cycles', type=int, default=20000)
    parser.add_argument('--module', default='WriteBuffer_4')
    args = parser.parse_args()
    if args.module not in VARIANTS:
        parser.error(f'unsupported write buffer module {args.module}')
    args.output.mkdir(parents=True, exist_ok=True)
    source = (args.rtl/(args.module+'.sv')).read_text()
    _, parsed = ports(source, args.module)
    schema = layouts(args.rtl)[VARIANTS[args.module]]
    fields = {name.removeprefix('io_read_0_bits_'): width
              for direction, name, width in parsed
              if direction == 'output' and name.startswith('io_read_0_bits_')}
    offsets = {}
    offset = 0
    for name, width in fields.items():
        offsets[name] = offset
        offset += width
    schema['fields'] = fields
    schema['offsets'] = offsets
    emit_driver(args.output, schema, parsed, args.module)
    mdir = args.output/'obj_dir'
    prefix = 'V'+args.module
    subprocess.run(['verilator', '--cc', '--top-module', args.module, '--prefix', prefix,
                    '--Mdir', mdir, '-DSYNTHESIS', '-Wno-fatal', args.rtl/(args.module+'.sv')], check=True)
    subprocess.run(['make', '-s', '-C', mdir, '-f', prefix+'.mk', '-j8',
                    'CXX=clang++', 'OPT_FAST=-O2'], check=True)
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['clang++', '-std=c++20', '-O2', '-I', args.model, '-I', root/'tools/bpu',
                    '-I', mdir, '-I', Path(subprocess.check_output(
                        ['verilator', '--getenv', 'VERILATOR_ROOT'], text=True).strip())/'include',
                    args.output/'check.cpp', mdir/(prefix+'__ALL.a'),
                    mdir/'verilated.o', mdir/'verilated_threads.o', '-pthread', '-o', args.output/'check'],
                   check=True)
    subprocess.run([args.output/'check', str(args.cycles)], check=True)


if __name__ == '__main__':
    main()
