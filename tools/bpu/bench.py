#!/usr/bin/env python3
"""Measure the C++ BPU model against captured, cycle-accurate input traces."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from xs_bpu import interface
from grhsim_compiler import model_flags


def input_offsets(rtl):
    offsets = {}
    offset = 0
    for port in interface((rtl / 'Bpu.sv').read_text()):
        if port.direction == 'input':
            offsets[port.name] = offset
            offset += port.width
    return offsets


def write_native_io(rtl, path):
    ports = interface((rtl/'Bpu.sv').read_text())
    drive = ['inline void drive_inputs(GrhSIM_Bpu& dut, const xs_bpu::Input& input) {']
    digest = ['inline uint64_t output_checksum(const GrhSIM_Bpu& dut, uint64_t value) {']
    offset = 0
    for p in ports:
        for start in range(0, p.width, 64):
            field = 'dut.'+p.name+(f'[{start//64}]' if p.width>64 else '')
            if p.direction == 'input':
                if p.name != 'clock':
                    bits = min(64,p.width-start)
                    drive.append(f'    {field} = xs_bpu::get_bits<{bits}>(input.data(), {offset+start});')
            else:
                digest.append(f'    value = (value ^ {field}) * UINT64_C(1099511628211);')
        if p.direction == 'input':
            offset += p.width
    path.write_text('\n'.join([*drive,'}',*digest,'    return value;', '}'])+'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl', required=True, type=Path)
    parser.add_argument('--model', type=Path, help='BPU C++ archive directory for a software candidate')
    parser.add_argument('--grhsim-package', type=Path, help='measure an emitted native GrhSIM Bpu model')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('traces', nargs='+', type=Path)
    args = parser.parse_args()
    if args.model is None and args.grhsim_package is None:
        parser.error('supply the CModel directory or a native GrhSIM package')

    offsets = input_offsets(args.rtl)
    compiler = os.environ.get('BPU_CLANGXX', 'clang++')
    binary = args.output / 'bpu-bench'
    args.output.mkdir(parents=True, exist_ok=True)
    extra = []
    archives = []
    if args.grhsim_package:
        write_native_io(args.rtl,args.output/'native_io.hpp')
        extra = ['-DXS_BPU_NATIVE_PACKAGE', '-I',args.grhsim_package,'-I',args.output]
        archives.append(args.grhsim_package/'libgrhsim_Bpu.a')
    elif (args.model/'pins.hpp').is_file():
        extra = ['-DXS_BPU_STANDALONE', '-I',ROOT/'tools/bpu/cmodel','-I',args.output]
        body = ['inline uint64_t output_checksum(const xs_bpu::cmodel::Standalone::PortValues& out, uint64_t value) {']
        bit = 0
        for port in interface((args.rtl/'Bpu.sv').read_text()):
            if port.direction == 'output':
                for start in range(0,port.width,64):
                    w = min(port.width-start,64)
                    body.append(f'    value = (value ^ out.get({{{bit+start},{w}}})) * UINT64_C(1099511628211);')
                bit += port.width
        (args.output/'standalone_checksum.hpp').write_text('\n'.join([*body,'    return value;','}'])+'\n')
    if args.model:
        archives.append(args.model/'libxs_bpu.a')
        extra += ['-I',args.model]
    subprocess.run([
        compiler, *model_flags(compiler), '-pthread', *extra,
        f'-DXS_BPU_CLOCK_OFFSET={offsets["clock"]}',
        '-I', ROOT / 'tools/bpu', ROOT / 'tools/bpu/bench.cpp', *archives,
        '-o', binary,
    ], check=True)
    for trace in args.traces:
        subprocess.run([binary, trace.resolve()], check=True)


if __name__ == '__main__':
    main()
