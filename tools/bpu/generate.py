#!/usr/bin/env python3
"""Rebuild the historical RTL-transition experiment. The handwritten model lives in cmodel/."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
from xs_bpu import interface
from grhsim_compiler import model_flags
from bridge import wrapper
from buffers import layouts
from buffer_dpi import emit as emit_buffers
from equations import Predictor
from native import Native


def generate(rtl, graph, dest, debug_states=(), debug_values=()):
    dest.mkdir(parents=True, exist_ok=True)
    if graph.resolve() != (dest/'Bpu.json').resolve():
        shutil.copyfile(graph,dest/'Bpu.json')
    source = (rtl/'Bpu.sv').read_text()
    ports = interface(source)
    sys.setrecursionlimit(10000)
    p = Predictor(json.loads(graph.read_bytes())['graphs'][0],ports)
    for name in debug_states:
        matches=[n for n,node in enumerate(p.nodes)
                 if node[0] in ('Reg','Latch') and node[3]==name]
        if len(matches)!=1:
            raise ValueError(f'expected one internal state named {name}, found {len(matches)}')
        p.cuts.add(matches[0])
    for name in debug_values:
        node=p.debug_value(name)
        p.cuts.add(node)
    offsets,init,width = wrapper(p,re.search(r'^module Bpu\(.*?^\);',source,re.S|re.M)[0],dest)
    if debug_values or debug_states:
        wrapper_path=dest/'Bpu.sv'
        wrapper_source=wrapper_path.read_text()
        names=[*debug_states,*debug_values]
        declarations=[]
        assignments=[]
        for index,name in enumerate(names):
            node=p.debug_value(name) if name in debug_values else next(
                n for n,entry in enumerate(p.nodes) if entry[0] in ('Reg','Latch') and entry[3]==name)
            debug_name=f'debug_value_{index}'
            node_width=p.width(node)
            declarations.append(f'  output [{node_width-1}:0] {debug_name}' if node_width>1
                                else f'  output {debug_name}')
            value=f'snapshot[{offsets[node]} +: {node_width}]'
            if init[node]:
                value += f" ^ {node_width}'h{init[node]:x}"
            assignments.append(f'  assign {debug_name} = {value};')
        wrapper_source=wrapper_source.replace('\n);',',\n'+',\n'.join(declarations)+'\n);',1)
        wrapper_path.write_text(wrapper_source.replace('endmodule','\n'.join(assignments)+'\nendmodule'))
    schemas = layouts(rtl)
    native = Native(p,dest,schemas)
    emit_buffers(schemas,dest)
    native.generate(offsets,init,width)
    sources = ['model.cpp', *(name+'.cpp' for name,body in native.bodies), 'buffer_dpi.cpp']
    (dest/'sources.json').write_text(json.dumps(sources))
    print(f'BPU: {len(p.regs)} RTL registers, {len(native.regs)} live control fields, '
          f'{len(native.memories)} SRAM banks, {width} published bits',flush=True)


def compile_model(dest, jobs, standard=False):
    compiler = shutil.which(os.environ.get('BPU_CLANGXX','clang++'))
    if not compiler:
        raise ValueError('BPU fixed-width arithmetic requires clang++ with _BitInt support')
    src = Path(__file__).resolve().parent
    out = dest/'objects'
    out.mkdir(exist_ok=True)
    flags = [compiler,*model_flags(compiler),'-fPIC','-I',dest,'-I',src]
    archive = dest/'libxs_bpu.a'
    if standard:
        root = subprocess.check_output(['verilator','--getenv','VERILATOR_ROOT'],text=True).strip()
        flags += ['-DXS_BPU_STANDARD_DPI','-I',Path(root)/'include/vltstd']
        archive = dest/'libxs_bpu_sv.a'
    def compile_one(source):
        obj = out/(source.stem+'.o')
        with obj.with_suffix('.log').open('w') as log:
            subprocess.run([*flags,'-c',source,'-o',obj],check=True,stdout=log,stderr=subprocess.STDOUT)
        return obj
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        objects = list(pool.map(compile_one,(dest/name for name in json.loads((dest/'sources.json').read_text()))))
    objects.append(compile_one(src/'dpi.cpp'))
    # Publish a new archive atomically; removed translation units cannot survive a rebuild.
    tmp = archive.with_suffix('.tmp.a')
    tmp.unlink(missing_ok=True)
    subprocess.run(['ar','rcs',tmp,*objects],check=True)
    tmp.replace(archive)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl',type=Path,required=True)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--graph',type=Path)
    inputs.add_argument('--frontend',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--jobs',type=int,default=8)
    parser.add_argument('--standard-dpi',action='store_true')
    parser.add_argument('--debug-state',action='append',default=[])
    parser.add_argument('--debug-value',action='append',default=[])
    args=parser.parse_args()
    if args.frontend:
        intrinsics = args.output / 'buffer-layouts'
        intrinsics.mkdir(parents=True,exist_ok=True)
        layouts(args.rtl,intrinsics)
        args.graph = args.output / 'Bpu.json'
        with (args.output/'lower-bpu.log').open('w') as log:
            subprocess.run([args.frontend,args.graph,'Bpu',*sorted(intrinsics.glob('*.sv')),
                            '-y',args.rtl,'+libext+.sv+.v','-D','SYNTHESIS',args.rtl/'Bpu.sv'],
                           stdout=log,stderr=subprocess.STDOUT,check=True)
    generate(args.rtl,args.graph,args.output,args.debug_state,args.debug_value)
    compile_model(args.output,args.jobs,args.standard_dpi)
