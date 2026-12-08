"""Generate the fixed interface between the BPU and the simulator process."""
from functools import cache

from equations import Predictor


BINARY = {'And':'&','Or':'|','Xor':'^','Eq':'==','Ne':'!=','Add':'+','Sub':'-','Gt':'>','Ge':'>=','Le':'<=','Lt':'<'}
SIGNED = {'Signed' + k: v for k,v in BINARY.items() if k in ('Gt','Ge','Lt','Le')}


def initial_values(p):
    @cache
    def initial(n):
        k,w,args,imm = p.nodes[n]
        if k == 'Const':
            return imm
        if k in ('Reg','Latch','History','Memory','Load','Input','Buffer'):
            return 0
        xs = [initial(a) for a in args]
        if k == 'Mux':
            return xs[1] if xs[0] else xs[2]
        if k == 'Concat':
            value = 0
            for a,x in zip(args,xs):
                value = (value << p.width(a)) | x
        elif k == 'Not':
            value = ~xs[0]
        elif k == 'Slice':
            value = xs[0] >> imm
        elif k == 'ReduceOr':
            value = int(bool(xs[0]))
        elif k == 'ReduceAnd':
            value = int(xs[0] == (1 << p.width(args[0]))-1)
        elif k in BINARY or k in SIGNED:
            import operator
            ops = {'And':operator.and_,'Or':operator.or_,'Xor':operator.xor,'Add':operator.add,
                   'Sub':operator.sub,'Eq':operator.eq,'Ne':operator.ne,'Gt':operator.gt,'Ge':operator.ge,
                   'Lt':operator.lt,'Le':operator.le}
            if k in SIGNED:
                xs = [x - (1 << p.width(a)) if x >> (p.width(a)-1) else x for a,x in zip(args,xs)]
            value = ops[k.removeprefix('Signed')](*xs)
        elif k in ('SliceDynamic','LShr','SliceArray'):
            value = xs[0] >> (xs[1] * (w if k=='SliceArray' else 1))
        elif k == 'Shl':
            value = xs[0] << xs[1] if xs[1] < w else 0
        elif k == 'Replicate':
            value = sum(xs[0] << (i*p.width(args[0])) for i in range(imm))
        else:
            raise ValueError(k)
        return value & ((1 << w) - 1)
    return {n:initial(n) for n in p.cuts}


def combinational_sv(p, n, names):
    k,w,args,imm = p.nodes[n]
    xs = [names[a] for a in args]
    if k in BINARY:
        return f'{xs[0]} {BINARY[k]} {xs[1]}'
    if k == 'Mux':
        return f'{xs[0]} ? {xs[1]} : {xs[2]}'
    if k == 'Slice':
        return f'{xs[0]} >> {imm}'
    if k == 'SliceDynamic' or k == 'LShr':
        return f'{xs[0]} >> {xs[1]}'
    if k == 'Shl':
        return f'{xs[0]} << {xs[1]}'
    if k == 'Not':
        return '~' + xs[0]
    if k == 'Concat':
        return '{' + ', '.join(xs) + '}'
    raise ValueError(f'unexpected BPU feed-through operation {k}')


def wrapper(p: Predictor, header, dest):
    init = initial_values(p)
    names = {}
    offsets = {}
    bit = 0
    for n in sorted(p.cuts):
        offsets[n] = bit
        bit += p.width(n)
    inputs = [x.name for x in p.ports if x.direction == 'input']
    ranges = p.gate_input_ranges()
    low_width = sum(width for _,width in ranges)
    low_data = ', '.join(f'inputs[{start} +: {width}]' for start,width in reversed(ranges))
    lines = [header,
             f'  import "DPI-C" function void xs_bpu_step(input longint unsigned previous_handle,',
             f'    input int unsigned rising, input bit [{p.input_width-1}:0] inputs,',
             f'    input bit [{low_width-1}:0] gate_inputs,',
             f'    output longint unsigned next_handle, output bit [{bit-1}:0] snapshot);',
             f'  wire [{p.input_width-1}:0] inputs = {{' + ', '.join(reversed(inputs)) + '};',
             f'  bit [{bit-1}:0] snapshot, next_snapshot;',
             '  longint unsigned handle, next_handle;',
             '  bit previous_clock;',
             f'  bit [{low_width-1}:0] gate_inputs;',
             f'  always_latch if (!clock) gate_inputs <= {{{low_data}}};',
             '  always @(negedge clock) previous_clock <= 1\'b0;',
             '  always @(posedge clock or posedge reset) begin',
             "    xs_bpu_step(handle, {31'b0, clock && !previous_clock}, inputs, gate_inputs, next_handle, next_snapshot);",
             '    handle <= next_handle;',
             '    snapshot <= next_snapshot;',
             '    previous_clock <= clock;',
             '  end']
    dependencies = {a for n in p.comb for a in p.nodes[n][2]}
    for n in sorted(p.cuts | p.comb | dependencies | set(p.outputs.values())):
        k,w,args,imm = p.nodes[n]
        if k == 'Const':
            names[n] = f"{w}'h{imm:x}"
        elif k == 'Input':
            names[n] = imm
        else:
            name = f'v{n}'
            if n in p.cuts:
                expr = f'snapshot[{offsets[n]} +: {w}]'
                if init[n]:
                    expr += f" ^ {w}'h{init[n]:x}"
            else:
                expr = combinational_sv(p, n, names)
            lines.append(f'  wire [{w-1}:0] {name} = {expr};')
            names[n] = name
    for port,n in p.outputs.items():
        lines.append(f'  assign {port} = {names[n]};')
    lines.append('endmodule')
    (dest/'Bpu.sv').write_text('\n'.join(lines) + '\n')
    return offsets, init, bit
