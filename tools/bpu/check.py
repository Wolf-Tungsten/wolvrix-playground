#!/usr/bin/env python3
"""Lockstep every emitted BPU output after input changes and both clock edges."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
from xs_bpu import interface
from grhsim_compiler import model_flags
from cmodel.public_interface import layout, offsets as public_offsets, INPUT_PREFIXES
import json
import re


def write_io(ports, dest, debug_states=(), debug_after=0, direct=False):
    lines = ['template<class Dut> void drive(Dut& d, const Frame& frame) {']
    checks = ['void compare(VReference& r, VCandidate& c, unsigned cycle, const char* phase) {']
    output_checks = []
    out_bit = 0
    offset = 0
    labels = []
    for p in ports:
        if p.direction == 'input':
            labels.append(f'inline constexpr unsigned {p.name} = {offset};')
            labels.append(f'inline constexpr unsigned width_{p.name} = {p.width};')
            if p.width <= 64:
                lines.append(f'    d.{p.name} = field(frame,{offset},{p.width});')
            else:
                for i in range(0,p.width,32):
                    lines.append(f'    set_lane(d.{p.name}, {i//32}, field(frame,{offset+i},{min(p.width-i,32)}));')
            offset += p.width
        else:
            for i in range(0,p.width,32 if p.width>64 else 64):
                suffix = f'[{i//32}]' if p.width>64 else ''
                expected = f'r.{p.name}{suffix}'
                actual = f'lane(c.{p.name}, {i//32})' if suffix else f'c.{p.name}'
                if direct:
                    width = min(32 if suffix else 64,p.width-i)
                    actual = f'c.model.outputs().get({{{out_bit+i},{width}}})'
                output_checks.append(f'    if ({expected} != {actual}) '
                                     f'mismatch(cycle, phase, "{p.name}{suffix}", {expected}, {actual});')
            out_bit += p.width
    for port, label, width, rising_only in debug_states:
        for start in range(0, width, 32 if width > 64 else 64):
            suffix = f'[{start//32}]' if width > 64 else ''
            condition=(f'cycle >= {debug_after} && std::string(phase) == "rising" && '
                       if rising_only else '')
            expected = f'r.{port}{suffix}'
            actual = f'lane(c.{port}, {start//32})' if suffix else f'c.{port}'
            checks.append(f'    if ({condition}{expected} != {actual}) '
                          f'mismatch(cycle, phase, "{label}{suffix}", {expected}, {actual});')
    for signal in (() if direct else ('s1_valid','sramResetDone')):
        checks.append(f'    if (r.debug_{signal} != c.debug_{signal}) mismatch(cycle, phase, \"debug_{signal}\", r.debug_{signal}, c.debug_{signal});')
    checks.extend(output_checks)
    (dest/'io.hpp').write_text('\n'.join([*lines,'}',*checks,'}','namespace port {',*labels,'}'])+'\n')
    public, _ = layout((p.name,p.width) for p in ports if p.direction == 'input')
    fixture = ['namespace fixture {', 'struct Pin { unsigned bit, width; };', *public_offsets(public, INPUT_PREFIXES), '}']
    fixture += ['template<class Ref> void save_prediction_meta(Frame& f, const Ref& r) {']
    outputs = {p.name for p in ports if p.direction == 'output'}
    for p in public:
        for source, target in [('train','resolveMeta'),('redirect','redirectMeta'),('commit','commitMeta')]:
            prefix = 'io_fromFtq_' + source + '_bits_meta_'
            field = 'io_toFtq_meta_bits_' + target + '_' + p.name.removeprefix(prefix)
            if p.name.startswith(prefix) and field in outputs:
                fixture.append(f'    set(f,{p.offset},{p.width},r.{field});')
    (dest/'fixture.hpp').write_text('\n'.join([*fixture,'}'])+'\n')


def build(rtl, model, dest, jobs, debug_names=(), debug_values=(), debug_after=0, grhsim_tools=None, direct=False):
    src = Path(__file__).resolve().parent
    dest.mkdir(parents=True,exist_ok=True)
    handwritten = (model / "pins.hpp").exists()
    if direct and (not handwritten or grhsim_tools):
        raise ValueError('direct C++ comparison uses the handwritten CModel archive')
    if (debug_names or debug_values) and not handwritten:
        debug_model=dest/'debug-model'
        generator=src/'generate.py'
        subprocess.run([sys.executable,generator,'--rtl',rtl,'--graph',model/'Bpu.json',
                        '--output',debug_model,'--jobs',str(jobs),*(['--standard-dpi'] if not grhsim_tools else []),
                        *[item for name in debug_names for item in ('--debug-state',name)],
                        *[item for name in debug_values for item in ('--debug-value',name)]],check=True)
        model=debug_model
    source_text = (rtl/'Bpu.sv').read_text()
    ports=interface(source_text)
    if not handwritten:
        from equations import Predictor
        from bridge import initial_values
        graph=json.loads((model/'Bpu.json').read_text())['graphs'][0]
        predictor=Predictor(graph,ports)
    debug_states=[]
    if handwritten and (debug_names or debug_values):
        raise ValueError("transition-graph debug names apply only to the historical generated model")
    for index,name in enumerate(debug_names):
        matches=[n for n,node in enumerate(predictor.nodes)
                 if node[0] in ('Reg','Latch') and node[3]==name]
        if len(matches)!=1:
            raise ValueError(f'expected one internal state named {name}, found {len(matches)}')
        node=matches[0]
        predictor.cuts.add(node)
        debug_states.append((f'debug_state_{index}',name,predictor.width(node),node,False))
    for index,name in enumerate(debug_values,start=len(debug_states)):
        node=predictor.debug_value(name)
        predictor.cuts.add(node)
        debug_states.append((f'debug_state_{index}',name,predictor.width(node),node,True))
    write_io(ports,dest,[(port,label,width,rising_only)
                         for port,label,width,_,rising_only in debug_states],debug_after,direct)
    offsets={}
    if not handwritten:
        init=initial_values(predictor)
        bit=0
        for node in sorted(predictor.cuts):
            offsets[node]=bit
            bit+=predictor.width(node)
    debug=('s1_valid','sramResetDone')
    debug_rtl=dest/'reference/Bpu.sv'
    debug_rtl.parent.mkdir(exist_ok=True)
    declarations=[f'  output debug_{name}' for name in debug]
    declarations.extend(f'  output [{width-1}:0] {port}' if width>1 else f'  output {port}'
                        for port,_,width,_,_ in debug_states)
    debug_ports=',\n'+',\n'.join(declarations)
    reference=source_text.replace('\n);','\n'+debug_ports+');',1)
    reference=reference.replace('endmodule', ''.join(f'  assign debug_{name} = {name};\n'
                                                       for name in ('s1_valid','sramResetDone')) +
                             ''.join(f'  assign {port} = {name.replace("$", ".")};\n'
                                     for port,name,_,_,_ in debug_states)+'endmodule')
    debug_rtl.write_text(reference)
    candidate=dest/'candidate/Bpu.sv'
    candidate.parent.mkdir(exist_ok=True)
    wrapper=(model/'Bpu.sv').read_text()
    wrapper=wrapper.replace('\n);','\n'+debug_ports+');',1)
    base_debug=('s1_valid','sramResetDone')
    assignments=[]
    if handwritten:
        assignments += [f"  assign debug_{name} = {name};\n" for name in base_debug]
    else:
        values={name:next(n for n,node in enumerate(predictor.nodes) if node[0]=='Reg' and node[3]==name)
                for name in base_debug}
        for name,node in values.items():
            value=predictor.width(node)
            initial=0
            expr=f'snapshot[{offsets[node]} +: {value}]'
            assignments.append(f'  assign debug_{name} = {expr};\n')
    for port,_,width,node,_ in debug_states:
        expr=f'snapshot[{offsets[node]} +: {width}]'
        if init[node]:
            expr += f" ^ {width}'h{init[node]:x}"
        assignments.append(f'  assign {port} = {expr};\n')
    candidate.write_text(wrapper.replace('endmodule',''.join(assignments)+'endmodule'))
    includes = []
    archives = []
    for name,folder,source in [('Reference',dest/'reference',debug_rtl),('Candidate',dest/'candidate',candidate)]:
        if name == 'Candidate' and direct:
            includes += ['-DXS_BPU_CHECK_DIRECT', '-I',src/'cmodel','-I',model]
            continue
        if name == 'Candidate' and grhsim_tools:
            package = dest/'grhsim'
            filelist = dest/'input.f'
            filelist.write_text(str(candidate)+'\n')
            read_args = dest/'read_args.txt'
            read_args.write_text(f'-y {rtl}\n+libext+.sv+.v\n-D SYNTHESIS\n' if handwritten else '')
            env = dict(os.environ, PYTHONPATH=str(grhsim_tools.resolve()/'python'))
            compiler = os.environ.get('BPU_CLANGXX','clang++')
            with (dest/'Candidate.log').open('w') as log:
                subprocess.run([sys.executable,src.parents[1]/'scripts/wolvrix_xs_grhsim.py',filelist,'Bpu',package,
                                dest/'graph.json',read_args,'info','--waveform','off','--perf','off'],
                               env=env,check=True,stdout=log,stderr=subprocess.STDOUT)
                subprocess.run(['make','-s','-C',package,f'-j{jobs}',f'CXX={compiler}',
                                'CXXFLAGS='+' '.join(model_flags(compiler))],check=True,stdout=log,stderr=subprocess.STDOUT)
            includes += ['-I',package,'-DXS_BPU_CHECK_GRHSIM']
            archives.append(package/'libgrhsim_Bpu.a')
            continue
        prefix = 'V'+name
        cmd = ['verilator','--cc','--top-module','Bpu','--prefix',prefix,'--Mdir',folder,'-DSYNTHESIS',
               '-Wno-fatal','--x-assign','0','--x-initial','0','--output-split','8000','-y',rtl,source]
        folder.mkdir(exist_ok=True)
        with (dest/(name+'.log')).open('w') as log:
            subprocess.run(cmd,check=True,stdout=log,stderr=subprocess.STDOUT)
            # A Verilator PCH embeds absolute paths into this candidate directory.
            # A cache hit from a different candidate can reference its old headers.
            subprocess.run(['make','-s','-C',folder,'-f',prefix+'.mk',f'-j{jobs}','CXX=clang++','OPT_FAST=-O2','OBJCACHE='],
                           check=True,stdout=log,stderr=subprocess.STDOUT)
        includes += ['-I',folder]
        archives.append(folder/(prefix+'__ALL.a'))
    vroot=Path(subprocess.check_output(['verilator','--getenv','VERILATOR_ROOT'],text=True).strip())
    subprocess.run(['clang++','-std=c++20','-O2','-pthread',*includes,'-I',dest,'-I',vroot/'include',
                    '-I',vroot/'include/vltstd',src/'check.cpp',*archives,
                    model/('libxs_bpu.a' if grhsim_tools or direct else 'libxs_bpu_sv.a'),
                    dest/'reference/verilated.o',dest/'reference/verilated_threads.o',vroot/'include/verilated_dpi.cpp',
                    '-o',dest/'bpu-check'],check=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--rtl',required=True,type=Path)
    ap.add_argument('--model',required=True,type=Path)
    ap.add_argument('--output',required=True,type=Path)
    ap.add_argument('--jobs',default=8,type=int)
    ap.add_argument('--grhsim-tools',type=Path,help='test a native GrhSIM candidate using this Python binding build')
    ap.add_argument('--direct-cpp',action='store_true',help='drive the public C++ pin interface without an HDL wrapper')
    ap.add_argument('--debug-state',action='append',default=[])
    ap.add_argument('--debug-value',action='append',default=[])
    ap.add_argument('--debug-after',default=0,type=int)
    ap.add_argument('args',nargs='*')
    a=ap.parse_args()
    build(a.rtl.resolve(),a.model.resolve(),a.output.resolve(),a.jobs,a.debug_state,a.debug_value,a.debug_after,a.grhsim_tools,a.direct_cpp)
    subprocess.run([a.output/'bpu-check',*a.args],check=True)
