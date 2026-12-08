"""Replay original Rob.sv write cones alongside the experimental C++ update ports."""
import argparse
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'scripts'))
from xs_rob_wb_meta import FIELDS, SOURCE, TARGET, input_ports, write_cones, write_logic


def fixture(source):
    header = re.search(r'^module Rob\(\n(.+?)^\);',source,re.M|re.S)[1]
    ports = input_ports(header)
    blocks, _, deps, _ = write_cones(source)
    wires = {m[2]:m[0] for m in re.finditer(
        r'^  wire\s+(\[[^\n]+?\]\s+)?(\w+)\s*=\s*([^;]+);',source,re.M) if m[2] in deps}
    output = ['module Check(input clock, input gate, input [591:0] req,',
              '  input [1855:0] data, input [202:0] lq, input [173:0] sq,',
              '  output [319:0] bad, output [319:0] bad_enable);',
              '  wire io_debugEnqLsq_canAccept = gate;']
    for p in range(37):
        if p < 8:
            prefix=f'io_debugEnqLsq_req_{p}'
            output.append(f'  wire [1:0] io_debugEnqLsq_needAlloc_{p} = req[{16*p+10} +: 2];')
            ptr=prefix+'_bits_uop_robIdx'
        else:
            prefix=f'io_exuWriteback_{p-8}'
            ptr=prefix+'_bits_robIdx'
            for name,bus,width in [('data','data',64),('lqIdx_value','lq',7),('sqIdx_value','sq',6)]:
                if prefix+'_bits_'+name in ports:
                    output.append(f'  wire [{width-1}:0] {prefix}_bits_{name} = {bus}[{(p-8)*width} +: {width}];')
        output.extend([f'  wire {prefix}_valid = req[{16*p+9}];',
                       f'  wire [7:0] {ptr}_value = req[{16*p+1} +: 8];',
                       f'  wire {ptr}_isFormer = ~req[{16*p}];'])
    output += [wires[name] for name in deps]
    output.append(write_logic(ports))
    for field in FIELDS:
        output.append(f'  wire [319:0] exp_{field};')
    for name,(start,end,arms) in blocks.items():
        field,row,half,_=re.fullmatch(TARGET,name).groups()
        slot=int(row)*2+int(half)
        output += [f'  reg [{FIELDS[field]-1}:0] {name};',
                   f'  always @(posedge clock) begin\n{source[start:end]}  end',
                   f'  assign exp_{field}[{slot}] = '+' | '.join('('+a[0]+')' for a in arms)+';']
    for slot in range(320):
        comparisons=[]
        enables=[]
        for field in FIELDS:
            suffix='' if field=='exuData' else '_value'
            comparisons.append(f'(meta_{field}[{slot}] != debug_{field}_{slot//2}_{slot%2}{suffix})')
            first=0 if field=='lqIdx' else 8
            chosen=' | '.join(f"(meta_winners[{p}] & (meta_slot_{p} == 9'd{slot}))" for p in range(first,37))
            enables.append(f'(exp_{field}[{slot}] != ({chosen}))')
        output.extend([f'  assign bad[{slot}] = '+' | '.join(comparisons)+';',
                       f'  assign bad_enable[{slot}] = '+' | '.join(enables)+';'])
    return '\n'.join([*output,'endmodule',''])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--jobs',type=int,default=12)
    args=parser.parse_args()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    sv=out/'Check.sv'
    sv.write_text(fixture((args.rtl/'Rob.sv').read_text()))
    subprocess.run(['verilator','--cc',sv,'--top-module','Check','-Wno-fatal',
                    '--build','-j',str(args.jobs),'--Mdir',out/'obj',
                    '--exe',Path(__file__).with_name('check.cpp').resolve(),SOURCE,
                    '-CFLAGS','-DXS_ROB_STANDARD_DPI -std=c++20'],check=True)
    subprocess.run([out/'obj/VCheck'],check=True)
