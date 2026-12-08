"""Build the handwritten CModel. Only the public port declaration is read from RTL."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'scripts'))
from xs_bpu import CXX_IMPLEMENTATION, PORT_SIGNATURE, interface
from grhsim_compiler import model_flags
from public_interface import INPUT_PREFIXES, OUTPUT_PREFIXES, PUBLISHED, LOW, layout, offsets


def ready_inputs():
    sv = ['  wire [396:0] fold_mask [0:15];']
    for t, length in enumerate((4,9,17,29,56,109,211,397)):
        width = min(length,11)
        for bit in range(2):
            mask = sum(1 << k for k in range(bit,length,width))
            sv.append(f"  assign fold_mask[{2*t+bit}] = 397'h{mask:x};")
    def vec(name, size, width, expr):
        sv.append(f'  wire [{width-1}:0] {name} [0:{size-1}];')
        for i in range(size):
            sv.append(f'  assign {name}[{i}] = {expr(i)};')
    branch = lambda i: f'io_fromFtq_train_bits_branches_{i}_'
    way = lambda i: f'io_fromFtq_train_bits_meta_mbtb_entries_{i//5}_{i%5}_'
    tagged = lambda i: f'io_fromFtq_train_bits_meta_tage_entries_{i}_'
    vec('branch_cond', 8, 1, lambda i: branch(i)+'valid && '+branch(i)+'bits_attribute_branchType == 1')
    for n, field, w in [('branch_pos','cfiPosition',5), ('branch_taken','taken',1), ('branch_miss','mispredict',1)]:
        vec(n, 8, w, lambda i: branch(i)+'bits_'+field)
    vec('slot_hit', 10, 1, lambda i: way(i)+'rawHit')
    vec('slot_pos', 10, 5, lambda i: way(i)+'position')
    vec('slot_prediction', 10, 1, lambda i: tagged(i)+'useProvider ? '+tagged(i)+'providerTakenCtr_value[2] : '+
        tagged(i)+'hasAlt ? '+tagged(i)+'altTakenCtr_value[2] : '+way(i)+'counter_value[1]')
    for n, field in [('sc_valid','tagePredValid'), ('sc_used','useScPred'), ('sc_dir','scPred'), ('sc_tage','tagePred')]:
        vec(n, 10, 1, lambda i: f'io_fromFtq_train_bits_meta_sc_{field}_{i}')
    return sv


def bind(rtl, output):
    output.mkdir(parents=True, exist_ok=True)
    with (rtl / 'Bpu.sv').open() as f:
        header = ''
        for line in f:
            header += line
            if line.startswith(');'):
                break
    ports = interface(header)
    inputs = [(p.name, p.width) for p in ports if p.direction == 'input']
    outputs = [(p.name, p.width) for p in ports if p.direction == 'output' and p.name != 'io_fromFtq_train_ready']
    no = len(outputs)
    cpp = ['#pragma once', '#include "packed.hpp"', 'namespace xs_bpu::cmodel::pins {']
    fields = {}
    for name, entries, prefixes in [('input', inputs, INPUT_PREFIXES), ('output', outputs + PUBLISHED, OUTPUT_PREFIXES),
                                    ('low', LOW, ())]:
        pins, bits = layout(entries)
        fields[name] = pins
        cpp += [f'inline constexpr unsigned {name}Bits = {bits};', f'namespace {name} {{', *offsets(pins, prefixes), '}']
    (output / 'pins.hpp').write_text('\n'.join([*cpp, '}\n']))
    # Standalone::outputs() follows the original declaration, including the
    # live train.ready pin. Its layout is distinct from the private DPI result.
    public_outputs, _ = layout((p.name,p.width) for p in ports if p.direction=='output')
    external = ['#pragma once', '#include "pins.hpp"', '#include "port_access.hpp"',
                'namespace xs_bpu::cmodel::ports {', 'namespace inputs = pins::input;',
                'namespace outputs {', *offsets(public_outputs,OUTPUT_PREFIXES), '}', '}']
    (output/'ports.hpp').write_text('\n'.join(external)+'\n')
    def width(pins):
        return pins[-1].offset + pins[-1].width
    pi, po, pl = (fields[k] for k in ('input', 'output', 'low'))
    wi, wo, wl = map(width, (pi, po, pl))
    sv = [header, f'  wire [{wi-1}:0] pins_in;', f'  bit [{wo-1}:0] published, result;',
          f'  bit [{wl-1}:0] low_sample;', f'  wire [{wl-1}:0] low_live;',
          '  longint unsigned handle, next_handle;', '  bit clock_seen;',
          '  import "DPI-C" function void xs_bpu_step(input longint unsigned model, input int unsigned flags,',
          f'    input bit [{wi-1}:0] inputs, input bit [{wl-1}:0] low_phase,',
          f'    output longint unsigned next_model, output bit [{wo-1}:0] outputs);']
    # Rename private fields to distinguish them from live combinations.
    names = {'historyBank_0':'historyBankHeld', 'historyBank_1':'historyBankTaken',
             'commonValid_0':'commonValidHeld','commonValid_1':'commonValidTaken','oldFold':'savedOldFold'}
    biases = {'io_toFtq_prediction_bits_endPosition':31, 'io_toFtq_perfMeta_bpSource_s3Source':5}
    for p in pi:
        sv.append(f'  assign pins_in[{p.offset} +: {p.width}] = {p.name};')
    for i, p in enumerate(po):
        name = names.get(p.name, p.name)
        if i >= no:
            sv.append(f'  wire [{p.width-1}:0] {name};')
        bias = f" ^ {p.width}'d{biases[p.name]}" if p.name in biases else ''
        sv.append(f'  assign {name} = published[{p.offset} +: {p.width}]{bias};')
    sv += ready_inputs() + [(HERE / 'ready.sv').read_text(), '  wire [209:0] cgen;',
                            '  wire [15:0] scAck, scTest;']
    for n in range(210):
        prefix = 'sigFromSrams_bore' + (f'_{n}' if n else '')
        sv.append(f'  assign cgen[{n}] = {prefix}_cgen;')
    for n in range(16):
        b = f'boreChildrenBd_bore_{5+n}_'
        sv += [f'  assign scAck[{n}] = {b}ack;', f'  assign scTest[{n}] = {b}re || {b}we;']
    for p in pl:
        sv.append(f'  assign low_live[{p.offset} +: {p.width}] = {p.name};')
    sv += ['  always_latch if (!clock) low_sample <= low_live;',
           '  always @(negedge clock) clock_seen <= 0;',
           '  always @(posedge clock or posedge reset) begin',
           "    xs_bpu_step(handle, {29'd0, train_fire, reset, clock && !clock_seen}, pins_in, low_sample, next_handle, result);",
           '    handle <= next_handle;', '    published <= result;', '    clock_seen <= clock;',
           '  end', 'endmodule']
    (output / 'Bpu.sv').write_text('\n'.join(sv) + '\n')


def build(rtl, output, standard=False, compiler=None):
    bind(rtl, output)
    compiler = compiler or os.environ.get('BPU_CLANGXX', 'clang++')
    flags = [*model_flags(compiler), '-fPIC', '-I', output, '-I', HERE]
    name = 'libxs_bpu.a'
    if standard:
        root = Path(subprocess.check_output(['verilator', '--getenv', 'VERILATOR_ROOT'], text=True).strip())
        flags += ['-DXS_BPU_STANDARD_DPI', '-I', root / 'include/vltstd']
        name = 'libxs_bpu_sv.a'
    sources = ['dpi.cpp', 'standalone.cpp', 'bpu.cpp', 'prediction_stages.cpp', 'training.cpp', 'sram_ports.cpp', 'ftq_outputs.cpp',
               'ras.cpp', 'statistical_corrector.cpp', 'path_history.cpp', 'common_history.cpp', 'tage.cpp',
               'ahead_btb.cpp', 'micro_tage.cpp', 'main_btb_bank.cpp', 'main_btb.cpp', 'ittage.cpp', 'tage_table.cpp']
    objects = []
    for source in sources:
        obj = output / (name + '.' + source + '.o')
        subprocess.run([compiler, *flags, '-c', HERE / source, '-o', obj], check=True)
        objects.append(obj)
    archive = output / name
    temp = archive.with_suffix('.tmp.a')
    temp.unlink(missing_ok=True)
    subprocess.run(['ar', 'rcs', temp, *objects], check=True)
    temp.replace(archive)
    source_files = [*(HERE/s for s in sources), *sorted(HERE.glob('*.hpp')),
                    HERE/'bind.py', HERE/'public_interface.py', HERE/'ready.sv']
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = dict(implementation=CXX_IMPLEMENTATION, interface_sha256=PORT_SIGNATURE,
                    compiler=subprocess.check_output([compiler,'--version'],text=True).splitlines()[0],
                    flags=[str(s) for s in flags], sources={p.name:digest(p) for p in source_files},
                    archive=name, archive_sha256=digest(archive), wrapper_sha256=digest(output/'Bpu.sv'))
    (output/(name+'.json')).write_text(json.dumps(manifest,indent=2)+'\n')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--rtl', type=Path, required=True)
    ap.add_argument('--output', type=Path, required=True)
    ap.add_argument('--standard-dpi', action='store_true')
    ap.add_argument('--compiler')
    args = ap.parse_args()
    build(args.rtl, args.output, args.standard_dpi, args.compiler)
