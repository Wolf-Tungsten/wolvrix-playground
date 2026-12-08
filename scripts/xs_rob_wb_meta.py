"""Bind the three DefaultConfig ROB writeback fields before hierarchy flattening."""
from bisect import bisect_right
import hashlib
import json
from pathlib import Path
import re
import subprocess

from grhsim_compiler import model_flags

SOURCE = Path(__file__).resolve().parents[1] / 'tools/rob_wb_meta/writeback.cpp'
IMPLEMENTATION = 'indexed-wb-packed-v1'
FIELDS = {'lqIdx': 7, 'sqIdx': 6, 'exuData': 64}
# Payload sources in the fingerprinted write cones. An unrelated new RTL input
# must not silently turn a constant-zero assignment into a write of that input.
PAYLOAD_PORTS = {'data': {0, 2, 4, 6, 7, 8, 9, 11, 13},
                 'lqIdx_value': {9, 11, 13}, 'sqIdx_value': {15, 16, 17, 18}}
TARGET = r'debug_(lqIdx|sqIdx|exuData)_(\d+)_([01])(_value)?'
DECL = re.compile(r'^  reg\s+\[(\d+):0\]\s+(' + TARGET + r');$', re.M)
WRITE = re.compile(r'^      (' + TARGET + r') <= ([^;]+);$', re.M)
ARM = re.compile(r'    (?:else )?if \(([^;]+?)\)\n      (\w+) <= ([\w\x27]+);\n')
WIRE = re.compile(r'^  wire\s+(?:\[[^\n]+?\]\s+)?(\w+)\s*=\s*([^;]+);', re.M)
TOKEN = re.compile(r"(?:\d+\x27[shdbSHDB][\w]+)|[\w$]+|\S")
# Fingerprint of the 960 original clocked write cones, including port order and payloads.
CONE_SHA256 = 'af884a9d6183c217131db388d7aabf90057651d21c10078419483e7b155f3221'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_cones(source):
    wires = dict(WIRE.findall(source))
    signatures = {}
    dependencies = {}

    def signature(expr):
        tokens = []
        for token in TOKEN.findall(expr):
            if token in wires:
                if token not in signatures:
                    signatures[token] = signature(wires[token])
                dependencies[token] = wires[token]
                tokens.append(signatures[token])
            else:
                tokens.append(token)
        return digest(' '.join(tokens).encode())

    starts = [m.start() for m in re.finditer(r'^    if \(', source, re.M)]
    blocks = {}
    edits = []
    for m in WRITE.finditer(source):
        name = m[1]
        block_number = bisect_right(starts, m.start())
        if not block_number:
            raise ValueError(f'no enclosing write condition for {name}')
        start = starts[block_number - 1]
        if name in blocks:
            if start != blocks[name][0] or m.end() > blocks[name][1]:
                raise ValueError(f'multiple write blocks for {name}')
            continue
        pos = start
        arms = []
        while (a := ARM.match(source,pos)) and a[2] == name:
            arms.append((a[1],a[3]))
            pos = a.end()
        if not arms or pos <= m.start():
            raise ValueError(f'unsupported write block for {name}')
        blocks[name] = (start, pos, arms)
        edits.append((start,pos,''))
    rows = [(name, [(signature(cond), signature(rhs)) for cond,rhs in arms])
            for name, (_,_,arms) in sorted(blocks.items())]
    expected_writes = sum(len(arms) for _, _, arms in blocks.values())
    actual_writes = sum(1 for _ in re.finditer(r'\b' + TARGET + r'\s*<=', source))
    if actual_writes != expected_writes:
        raise ValueError('unrecognized additional ROB metadata assignment')
    return blocks, edits, dependencies, digest(json.dumps(rows).encode())


def input_ports(header):
    return {name:int(high or 0)+1 for high,name in re.findall(
        r'^  input\s+(?:\[(\d+):0\]\s+)?(\w+),?$', header,re.M)}


FIELD_BASE = {'exuData': 0, 'lqIdx': 320 * 64, 'sqIdx': 320 * (64 + 7)}
STATE_BITS = sum(FIELDS.values()) * 320


def location(field, slot):
    width = FIELDS[field]
    return f'meta_published[{FIELD_BASE[field]} + ({slot}) * {width} +: {width}]'


def write_logic(ports):
    def pin(name, width):
        if ports.get(name) != width:
            raise ValueError(f'expected {width}-bit ROB input {name}')
        return name

    text = [
        '  import "DPI-C" function void xs_rob_wb_meta(input bit [591:0] ports,',
        '    input bit [2319:0] payload, input bit [24639:0] previous,',
        '    output bit [24639:0] updated, output longint unsigned winners);',
        '  wire [591:0] meta_requests;',
        '  wire [2319:0] meta_payload;',
        f'  reg [{STATE_BITS - 1}:0] meta_published;',
        f'  bit [{STATE_BITS - 1}:0] meta_next;',
        '  longint unsigned meta_winners;',
    ]
    for field, width in FIELDS.items():
        text.extend([f'  wire [{width - 1}:0] meta_{field} [0:319];',
                     f'  for (genvar i = 0; i < 320; i++) begin : meta_read_{field}',
                     f'    assign meta_{field}[i] = {location(field, "i")};', '  end'])
    for port in range(37):
        if port < 8:
            path = f'io_debugEnqLsq_req_{port}'
            valid = ' & '.join([pin('io_debugEnqLsq_canAccept', 1),
                                pin(f'io_debugEnqLsq_needAlloc_{port}', 2) + '[0]',
                                pin(path + '_valid', 1)])
            ptr = path + '_bits_uop_robIdx'
        else:
            lane = port - 8
            path = f'io_exuWriteback_{lane}'
            valid = pin(path + '_valid', 1)
            ptr = path + '_bits_robIdx'
            for suffix, offset, width in [('data', lane * 64, 64),
                                          ('lqIdx_value', 1856 + lane * 16, 7),
                                          ('sqIdx_value', 1863 + lane * 16, 6)]:
                name = path + '_bits_' + suffix
                data = pin(name, width) if lane in PAYLOAD_PORTS[suffix] else "'0"
                text.append(f'  assign meta_payload[{offset} +: {width}] = {data};')
            text.append(f"  assign meta_payload[{1869 + lane * 16} +: 3] = 3'b0;")
        row = pin(ptr + '_value', 8)
        former = pin(ptr + '_isFormer', 1)
        slot = f'meta_slot_{port}'
        text += [f'  wire [8:0] {slot} = {{{row}, ~{former}}};',
                 f"  assign meta_requests[{16 * port} +: 16] = {{6'd0, ({valid}), {slot}}};"]
    text += ['  always @(posedge clock) begin',
             '    xs_rob_wb_meta(meta_requests, meta_payload, meta_published, meta_next, meta_winners);',
             '    meta_published <= meta_next;', '  end']
    return '\n'.join(text) + '\n'


def replace(source):
    header = re.search(r'^module Rob\(\n(.+?)^\);\n',source,re.M|re.S)
    if not header:
        raise ValueError('expected split Rob.sv')
    ports = input_ports(header[1])
    blocks, edits, _, fingerprint = write_cones(source)
    if fingerprint != CONE_SHA256:
        raise ValueError(f'unsupported ROB metadata write cones: {fingerprint}')
    clock_start = source.index('\n  always @(posedge clock) begin')
    clock_end = source.index('\n  end // always @(posedge)',clock_start)
    aliases={}
    for d in DECL.finditer(source):
        high,name,field,row,half,suffix = d.groups()
        slot=int(row)*2+int(half)
        if (slot >= 320 or int(high)+1 != FIELDS[field] or
                bool(suffix) != (field!='exuData') or not clock_start < blocks[name][0] < clock_end):
            raise ValueError(f'unexpected metadata declaration {name}')
        read_alias = f'meta_{field}[{slot}]'
        aliases[name] = location(field, slot)
        edits.append((d.start(),d.end(),f'  wire [{high}:0] {name} = {read_alias};'))
    if len(aliases)!=960 or set(aliases)!=set(blocks):
        raise ValueError('incomplete ROB field binding')
    # Preserve CIRCT's optional register randomization and its original bit assignment.
    for m in re.finditer(r'^        ('+TARGET+r')\s*=(?!=)',source,re.M):
        edits.append((m.start(1),m.end(1),aliases[m[1]]))
    edits.append((header.end(),header.end(),write_logic(ports)))
    pos=0
    parts=[]
    for start,end,text in sorted(edits):
        if start < pos:
            raise ValueError('overlapping ROB rewrite')
        parts.extend((source[pos:start],text))
        pos=end
    parts.append(source[pos:])
    return ''.join(parts)


def experiment_inputs(files, dest, compiler):
    candidates = [f for f in files if f.name == 'Rob.sv']
    if len(candidates) != 1:
        raise ValueError('ROB metadata model requires one split Rob.sv in the RTL file list')
    rob = candidates[0]
    dest.mkdir(parents=True,exist_ok=True)
    patched=dest/'Rob.sv'
    patched.write_text(replace(rob.read_text()))
    obj=dest/'writeback.o'
    archive=dest/'libxs_rob_wb_meta.a'
    subprocess.run([compiler,*model_flags(compiler),'-fPIC','-c',SOURCE,'-o',obj],check=True)
    subprocess.run(['ar','rcs',archive,obj],check=True)
    manifest=dict(implementation=IMPLEMENTATION, original_sha256=digest(rob.read_bytes()),
                  write_cones_sha256=CONE_SHA256, rtl_sha256=digest(patched.read_bytes()),
                  cpp_sha256=digest(SOURCE.read_bytes()), archive_sha256=digest(archive.read_bytes()),
                  slots=320, fields=FIELDS, lsq_ports=8, writeback_ports=29)
    (dest/'binding.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return [patched if f==rob else f for f in files]
