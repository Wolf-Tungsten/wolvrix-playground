"""Describe the per-bank training write buffers as software queues.

Only the dedicated BPU lowering reads these intermediate module declarations.
The generated emulator calls the native buffer directly inside its BPU step.
"""
from collections import OrderedDict
import re

VARIANTS = {'WriteBuffer':'Ahead','WriteBuffer_4':'Main','WriteBuffer_12':'Tage',
            'WriteBuffer_44':'Ittage7','WriteBuffer_48':'Ittage8',
            'WriteBuffer_54':'Sc8','WriteBuffer_68':'Sc32'}


def layouts(rtl, dest=None):
    schemas = {}
    for module,name in VARIANTS.items():
        source = (rtl/(module+'.sv')).read_text()
        header = re.search(r'^module \w+\(.*?^\);',source,re.S|re.M)[0]
        ports = {n:int(msb or 0)+1 for _,msb,n in re.findall(r'^  (input|output) +(?:\[(\d+):0\] +)?(\w+),?$',header,re.M)}
        rows = len([n for n in ports if re.fullmatch(r'io_write_\d+_valid',n)])
        fields = OrderedDict((n.removeprefix('io_read_0_bits_'),w) for n,w in ports.items() if n.startswith('io_read_0_bits_'))
        offsets = {}
        width = 0
        for field,w in fields.items():
            offsets[field] = width
            width += w
        ways = sum(k.startswith('wayData_') for k in fields)
        def mask(names):
            return sum(((1<<fields[k])-1)<<offsets[k] for k in names)
        schema = dict(name=name.replace('Sc32','Sc16'),rows=rows,width=width,ways=ways,setoff=offsets['setIdx'],setwidth=fields['setIdx'],
                      tagmask=mask([f for f in fields if f=='entry_tag' or
                                    (f=='entry_position' and name=='Main')]),
                      cmpmask=mask([k for k in fields if name!='Main' or k.startswith(('entry_target','entry_attribute'))]),
                      counter=offsets.get('entry_takenCtr_value',-1),wayMask=offsets.get('wayMask_0',0),
                      wayData=offsets.get('wayData_0',0))
        schemas[name] = schema
        if dest is None:
            continue
        # Encode fixed-order requests and register-only responses. Probe-only
        # outputs are poisoned below so a future functional consumer fails lowering.
        request = ['reset']
        response = []
        for r in range(rows):
            request += [f'io_write_{r}_valid',f'io_read_{r}_ready',
                        f'io_takenMask_{r}' if f'io_takenMask_{r}' in ports else "1'b0"]
            response += [f'io_read_{r}_valid']
            for field in fields:
                port = f'io_write_{r}_bits_{field}'
                if port in ports:
                    value = port
                elif name.startswith('Ittage') and field in ('entry_valid','entry_paddingBit'):
                    value = "1'b1" if field=='entry_valid' else "1'b0"
                else:
                    raise ValueError(f'{module}: missing {port}')
                request.append(value)
                response.append(f'io_read_{r}_bits_{field}')
        req_bits = 1+rows*(3+width)
        resp_bits = rows*(1+width)
        lines = [header, f'  import "DPI-C" function void xs_buffer_{name}(input bit [{req_bits-1}:0] request, '
                 f'output bit [{resp_bits-1}:0] response);', f'  reg [{resp_bits-1}:0] response;',
                 '  always @(posedge clock or posedge reset) xs_buffer_'+name+'({'+', '.join(reversed(request))+'}, response);',
                 '  assign {'+', '.join(reversed(response))+'} = response;']
        others=[p for p in ports if p.startswith(('io_full','io_overwrite'))]
        if others:
            lines += ['  reg xs_unused_buffer_probe;', '  always @(posedge clock) xs_unused_buffer_probe <= reset;']
            lines += [f'  assign {n} = xs_unused_buffer_probe;' for n in others]
        (dest/(module+'.sv')).write_text('\n'.join(lines+['endmodule'])+'\n')
    return schemas
