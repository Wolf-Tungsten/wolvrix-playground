#!/usr/bin/env python3
"""Record reference Bpu inputs from the three DiffTest workloads for lockstep replay."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
from xs_bpu import disable_probes, interface

WORKLOADS = {'coremark':'coremark-2-iteration.bin','microbench':'microbench.bin','linux':'linux.bin'}


def capture(rtl, generated, dest, jobs):
    xs = ROOT/'testcase/xiangshan'
    overlay = dest/'rtl'
    overlay.mkdir(parents=True,exist_ok=True)
    gen = dest/'generated-src'
    gen.mkdir(exist_ok=True)
    for f in generated.iterdir():
        link = gen/f.name
        if f.is_file() and not link.exists():
            link.symlink_to(f.resolve())
    source = (rtl/'Bpu.sv').read_text()
    ports = interface(source)
    inputs = [p.name for p in ports if p.direction=='input']
    capture = ('  import "DPI-C" function void xs_bpu_capture(input bit [6010:0] frame);\n'
               '  always @(posedge clock) xs_bpu_capture({' + ', '.join(reversed(inputs)) + '});\n')
    (overlay/'Bpu.sv').write_text(source.replace('endmodule',capture+'endmodule'))
    (overlay/'SimTop.sv').write_text(disable_probes((rtl/'SimTop.sv').read_text()))
    (gen/'bpu_capture.cpp').write_text((Path(__file__).with_name('capture.cpp')).read_text())
    with (dest/'build.log').open('w') as log:
        subprocess.run(['make','-C',xs/'difftest','emu',f'-j{jobs}',f'VM_BUILD_JOBS={jobs}',f'BUILD_DIR={dest}',
                        f'GEN_CSRC_DIR={gen}',f'GEN_VSRC_DIR={gen}',f'RTL_DIR={overlay}',f'SIM_TOP_V={overlay}/SimTop.sv',
                        'NUM_CORES=1','EMU_THREADS=0','EMU_RANDOMIZE=0','WITH_CHISELDB=0','WITH_CONSTANTIN=0',
                        f'SIM_VFLAGS=+define+DIFFTEST -I{rtl} --x-initial 0 --x-assign 0 -Wno-fatal',
                        'CXX=clang++','CC=clang'],env=dict(os.environ,NOOP_HOME=str(xs)),stdout=log,stderr=subprocess.STDOUT,check=True)
    for name,image in WORKLOADS.items():
        path=dest/(name+'.bin')
        with (dest/(name+'.log')).open('w') as log:
            subprocess.run([dest/'emu','-i',xs/'ready-to-run'/image,'--diff',xs/'ready-to-run/riscv64-nemu-interpreter-so',
                            '-b','0','-e','0','-C','100000'],cwd=dest,env=dict(os.environ,XS_BPU_TRACE=str(path)),
                           stdout=log,stderr=subprocess.STDOUT,check=True)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for n in ['rtl','generated','output']:
        ap.add_argument('--'+n,required=True,type=Path)
    ap.add_argument('--jobs',type=int,default=16)
    a=ap.parse_args()
    capture(a.rtl.resolve(),a.generated.resolve(),a.output.resolve(),a.jobs)
