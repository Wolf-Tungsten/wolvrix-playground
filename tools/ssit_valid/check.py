"""Compare the original SSIT banked array, the DPI model and an independent array oracle."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from xs_ssit_valid import BANK, BANK_SHA256, MODEL, TABLE, TABLE_SHA256, digest, wrapper


def fixture():
    ports = ['.clock(clock)', '.reset(reset)']
    for i in range(8):
        reads = 'read03' if i < 4 else 'read47'
        ports += [f'.io_ren_{i}(ren[{i}])', f'.io_raddr_{i}({reads}[{16*(i%4)} +: 10])']
    for i in range(2):
        ports += [f'.io_wen_{i}(writes[{16*i+11}])', f'.io_wdata_{i}(writes[{16*i+10}])',
                  f'.io_waddr_{i}(writes[{16*i} +: 10])']
    source = ('module SsitValidPair(input bit clock, reset, input bit [7:0] ren, '
              'input bit [63:0] read03, read47, input bit [31:0] writes, '
              'output wire [7:0] rtl_data, cpp_data);\n')
    for module, instance in ((TABLE, 'rtl'), ('XsSsitValidArray', 'cpp')):
        outputs = [f'.io_rdata_{i}({instance}_data[{i}])' for i in range(8)]
        source += f'  {module} {instance}_dut(\n    ' + ',\n    '.join(ports + outputs) + '\n  );\n'
    return source + 'endmodule\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--backend', choices=('native', 'verilator'), required=True)
    parser.add_argument('--cxx', default='clang++')
    parser.add_argument('--tools', type=Path, default=ROOT/'build/grhsim32-tools')
    parser.add_argument('--archive', type=Path, help='use an existing GrhSIM ABI model archive for the native check')
    args = parser.parse_args()
    out, rtl = args.out.resolve(), args.rtl.resolve()
    out.mkdir(parents=True, exist_ok=True)
    table, bank = rtl / (TABLE + '.sv'), rtl / (BANK + '.sv')
    if digest(table) != TABLE_SHA256 or digest(bank) != BANK_SHA256:
        raise ValueError('unexpected SSIT table or bank for this fixture')
    model, top = out/'XsSsitValidArray.sv', out/'SsitValidPair.sv'
    model.write_text(wrapper(table.read_text()))
    top.write_text(fixture())
    inputs = [bank, table, model, top]
    if args.backend == 'verilator':
        command = ['verilator', '--cc', '--exe', '--build', '-j', '8', '-Wno-fatal',
                   '--x-initial', '0', '--x-assign', '0', '-DSYNTHESIS', '--top-module', 'SsitValidPair',
                   '--Mdir', out/'verilated', *inputs, MODEL/'check.cpp', MODEL/'valid_array.cpp',
                   '-CFLAGS', '-std=c++20 -O2 -DSSIT_VERILATOR -DXS_SSIT_STANDARD_DPI']
        subprocess.run(command, check=True)
        executable = out/'verilated/VSsitValidPair'
    else:
        files, defines, generated = out/'input.f', out/'read.txt', out/'model'
        files.write_text(''.join(str(p) + '\n' for p in inputs))
        defines.write_text('-D SYNTHESIS\n')
        env = dict(os.environ, PYTHONPATH=str(args.tools.resolve()/'python'))
        subprocess.run([ROOT/'.venv/bin/python', ROOT/'scripts/wolvrix_xs_grhsim.py', files, 'SsitValidPair',
                        generated, out/'graph.json', defines, 'info', '--waveform', 'off', '--perf', 'off'],
                       env=env, check=True)
        subprocess.run(['make', '-s', '-j8', '-C', generated, 'CXX='+args.cxx, 'CXXFLAGS=-std=c++20 -O2'], check=True)
        executable = out/'check'
        subprocess.run([args.cxx, '-std=c++20', '-O2', MODEL/'check.cpp', '-I', generated,
                        generated/'libgrhsim_SsitValidPair.a', args.archive or MODEL/'valid_array.cpp',
                        '-pthread', '-o', executable], check=True)
    subprocess.run([executable], check=True)


if __name__ == '__main__':
    main()
