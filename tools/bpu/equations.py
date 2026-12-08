"""Recover the DefaultConfig predictor's observable state transition from GRH.

Indices in Expressions are topological. Physical PC copies, repeated tag
comparisons and sliced concatenations are interned before emitting C++.
"""
from __future__ import annotations

import collections
from functools import cache
import re


def literal(text):
    if "'" not in text:
        return int(text)
    sign, radix, digits = re.fullmatch(r"(-?)\d+'s?([bhdo])([\w]+)", text).groups()
    value = int(re.sub('[xz?]', '0', digits.lower()).replace('_', ''), {'b':2,'o':8,'d':10,'h':16}[radix])
    return -value if sign else value


class Expressions:
    def __init__(self):
        self.nodes = []
        self.ids = {}

    def node(self, op, width, args=(), param=0):
        key = (op, width, tuple(args), param)
        index = self.ids.get(key)
        if index is None:
            index = len(self.nodes)
            self.ids[key] = index
            self.nodes.append(key)
        return index

    def const(self, width, value):
        return self.node('Const', width, (), value & ((1 << width) - 1))

    def width(self, i):
        return self.nodes[i][1]

    def slice(self, index, start, width):
        kind, original, args, param = self.nodes[index]
        if start >= original:
            return self.const(width, 0)
        if start == 0 and width == original:
            return index
        if kind == 'Const':
            return self.const(width, param >> start)
        if kind == 'Slice' and start + width <= original:
            return self.slice(args[0], param + start, width)
        if kind == 'Concat' and start + width <= original:
            parts = []
            offset = 0
            for a in reversed(args):
                end = offset + self.width(a)
                lo, hi = max(offset, start), min(end, start + width)
                if lo < hi:
                    parts.append(self.slice(a, lo - offset, hi - lo))
                if end >= start + width:
                    break
                offset = end
            return self.concat(tuple(reversed(parts)))
        return self.node('Slice', width, [index], start)

    def concat(self, args):
        if len(args) == 1:
            return args[0]
        return self.node('Concat', sum(map(self.width, args)), args)

    def bitnot(self, a):
        k, w, xs, val = self.nodes[a]
        if k == 'Not':
            return xs[0]
        if k == 'Const':
            return self.const(w, ~val)
        return self.node('Not', w, [a])

    def binary(self, kind, width, lhs, rhs):
        if kind in ('And', 'Or', 'Eq', 'Ne', 'Xor') and rhs < lhs:
            lhs, rhs = rhs, lhs
        if width == 1 and lhs == rhs and kind in ('And', 'Or'):
            return lhs
        if lhs == rhs and kind in ('Eq', 'Ne', 'Xor'):
            return self.const(width, int(kind == 'Eq'))
        if kind in ('And', 'Or', 'Xor') and self.width(lhs) == width == self.width(rhs):
            mask = (1 << width) - 1
            for a, b in ((lhs,rhs),(rhs,lhs)):
                k, _, _, val = self.nodes[a]
                if k != 'Const':
                    continue
                if (kind == 'And' and val == 0) or (kind == 'Or' and val == mask):
                    return a
                if (kind == 'And' and val == mask) or (kind in ('Or','Xor') and val == 0):
                    return b
                if kind == 'Xor' and val == mask:
                    return self.bitnot(b)
        return self.node(kind, width, [lhs, rhs])


class Predictor(Expressions):
    def __init__(self, graph, ports):
        super().__init__()
        self.graph = graph
        self.vals = {v['sym']: v for v in graph['vals']}
        self.defs = {v: o for o in graph['ops'] for v in o['out']}
        self.ports = ports
        self.regs = {}
        self.mems = {}
        self.latches = {}
        self.reads = {}
        self.offsets = {}
        self.live_states = []
        self.actions = []
        self.buffers = {}
        self.edge = self.node('Edge', 1)
        self.one = self.const(1, 1)
        offset = 0
        for p in ports:
            if p.direction == 'input':
                self.offsets[p.name] = offset
                offset += p.width
        self.input_width = offset
        for kind, direction in [('in','input'),('out','output')]:
            actual = [(p['name'], self.vals[p['val']]['w']) for p in graph['ports'][kind]]
            expected = [(p.name,p.width) for p in ports if p.direction == direction]
            if dict(actual) != dict(expected):
                raise ValueError(f'{kind} ports disagree with GRH')
        for o in graph['ops']:
            a = {k:v.get('v', v.get('vs')) for k,v in o.get('attrs',{}).items()}
            if o['kind'] == 'kRegisterWritePort':
                self.regs[a['regSymbol']] = o
            elif o['kind'] == 'kMemoryWritePort':
                self.mems.setdefault(a['memSymbol'], []).append(o)
            elif o['kind'] == 'kLatchWritePort':
                self.latches[a['latchSymbol']] = o
            elif o['kind'] == 'kMemory':
                self.reads[o['sym']] = a['row']
        self.outputs = {p['name']:self.value(p['val']) for p in graph['ports']['out']}
        self.cuts = set()
        self.comb = set()
        for n in self.outputs.values():
            self.boundary(n)
        if {p for p,n in self.outputs.items() if self.depends_on_input(n)} != {'io_fromFtq_train_ready'}:
            raise ValueError('unexpected BPU combinational interface')
        for kind, state in self.live_states:
            if kind == 'Reg':
                self.register_action(state)
            elif kind == 'Latch':
                self.latch_action(state)
            elif kind == 'Memory':
                self.memory_actions(state)
            elif kind == 'History':
                self.history_action()
            elif kind == 'Buffer':
                call = self.buffers[state]
                request = self.value(call['in'][1])
                ref = self.state('Buffer',state,self.vals[call['out'][0]]['w'])
                self.actions.append(('buffer',ref,self.one,(request,)))

    @cache
    def gate_input_ranges(self):
        # The clock-gate latches are transparent throughout the low phase.
        # Their data is independent of other latch outputs, so sampling these
        # inputs while low completely determines the value at the closing edge.
        pending = []
        low = self.bitnot(self.value('clock'))
        for kind, _, guard, data in self.actions:
            if kind == 'latch':
                if guard != low:
                    raise ValueError('unexpected BPU latch enable')
                pending.extend(data)
        seen = set()
        ports = []
        while pending:
            n = pending.pop()
            if n in seen:
                continue
            seen.add(n)
            kind, width, args, name = self.nodes[n]
            if kind == 'Latch':
                raise ValueError('BPU clock gate depends on another latch')
            if kind == 'Input' and name != 'clock':
                ports.append((self.offsets[name], width))
            pending.extend(args)
        ranges = []
        for start, width in sorted(ports):
            if ranges and sum(ranges[-1]) == start:
                left, part = ranges.pop()
                start, width = left, part + width
            ranges.append((start, width))
        return ranges

    @cache
    def depends_on_input(self, n):
        k, _, args, _ = self.nodes[n]
        return k == 'Input' or any(self.depends_on_input(x) for x in args)

    def boundary(self, n):
        if self.nodes[n][0] == 'Const':
            return
        if not self.depends_on_input(n):
            self.cuts.add(n)
        elif n not in self.comb:
            self.comb.add(n)
            for a in self.nodes[n][2]:
                self.boundary(a)

    @cache
    def state(self, kind, name, width):
        self.live_states.append((kind, name))
        return self.node(kind, width, (), name)

    @cache
    def value(self, name):
        width = self.vals[name]['w']
        if name in self.offsets:
            return self.node('Input', width, (), name)
        o = self.defs[name]
        k = o['kind'][1:]
        a = {k:v['v'] for k,v in o.get('attrs',{}).items() if 'v' in v}
        if k == 'RegisterReadPort':
            reg = a['regSymbol']
            if reg.endswith('$xs_unused_buffer_probe'):
                raise ValueError('an internal WriteBuffer probe feeds a functional output')
            if reg.endswith('$response'):
                candidate = self.regs.get(reg)
                call = self.defs.get(candidate['in'][1], {}) if candidate else {}
                if call.get('kind') == 'kDpicCall' and call['attrs']['targetImportSymbol']['v'].startswith('xs_buffer_'):
                    self.buffers[reg] = call
                    return self.state('Buffer',reg,width)
            return self.state('Reg',reg,width)
        if k == 'LatchReadPort':
            return self.state('Latch',a['latchSymbol'],width)
        if k == 'Constant':
            return self.const(width, literal(a['constValue']))
        if k == 'Concat' and width == 1064 and len(o['in']) == 1064:
            regs = [self.defs[t].get('attrs',{}).get('regSymbol',{}).get('v') for t in o['in']]
            if regs == [f'phr$phr_{i}' for i in reversed(range(532))] * 2:
                return self.state('History', 'phr', 1064)
        args = [self.value(v) for v in o['in']]
        if k == 'MemoryReadPort':
            mem = a['memSymbol']
            ref = self.state('Memory', mem, width)
            return self.node('Load', width, [ref, args[0]])
        if k == 'Assign':
            if self.width(args[0]) == width:
                return args[0]
            return self.slice(args[0], 0, width)
        if k == 'SliceStatic':
            return self.slice(args[0], a['sliceStart'], width)
        if k in ('SliceDynamic','SliceArray') and self.nodes[args[1]][0] == 'Const':
            start = self.nodes[args[1]][3] * (width if k == 'SliceArray' else 1)
            return self.slice(args[0], start, width)
        if k == 'Concat':
            return self.concat(args)
        if k == 'Replicate':
            return self.node(k, width, args, a['rep'])
        if k == 'LogicNot' and self.width(args[0]) == 1:
            k = 'Not'
        if k == 'Not':
            return self.bitnot(args[0])
        if k in ('LogicAnd','LogicOr') and all(self.width(v) == 1 for v in args):
            k = k[5:]
        if k == 'Mux':
            c,t,f = args
            if t == f:
                return t
            if self.nodes[c][0] == 'Const':
                return t if self.nodes[c][3] else f
        if k in ('Gt','Lt','Ge','Le') and all(self.vals[v]['sgn'] for v in o['in']):
            k = 'Signed' + k
        if len(args) == 2:
            return self.binary(k, width, *args)
        return self.node(k, width, args)

    def debug_value(self, name):
        if name in self.vals:
            return self.value(name)
        matches=[i for i,(kind,_,_,symbol) in enumerate(self.nodes)
                 if kind in ('Reg','Latch') and symbol==name]
        if len(matches)!=1:
            raise ValueError(f'expected one BPU debug value named {name}, found {len(matches)}')
        return matches[0]

    def gate(self, wr, start):
        events = wr['in'][start:]
        edges = wr['attrs']['eventEdge']['vs']
        if edges != ['posedge'] * len(events):
            raise ValueError(f'unexpected state event: {events}, {edges}')
        if events == ['clock','reset']:
            return self.binary('Or',1,self.edge,self.value('reset'))
        if events == ['clock']:
            return self.edge
        if len(events) != 1:
            raise ValueError(f'unexpected gated clock: {events}')
        gate = self.value(events[0])
        op, _, args, _ = self.nodes[gate]
        clk = self.value('clock')
        if op != 'And' or clk not in args:
            raise ValueError(f'unrecognized SRAM clock: {events[0]}')
        enable = args[1] if args[0] == clk else args[0]
        return self.binary('And', 1, self.edge, enable)

    def register_action(self, name):
        wr = self.regs[name]
        en, data, mask = map(self.value,wr['in'][:3])
        w = self.width(data)
        if self.nodes[mask] != ('Const', w, (), (1 << w) - 1):
            raise ValueError(f'partial register write to {name}')
        old = self.state('Reg',name,w)
        guard = self.binary('And',1,self.gate(wr,3),en)
        # In FIRRTL a held register often survives as a mux of its own value.
        # Keep its write (and the entire data calculation) behind the enable.
        while self.nodes[data][0] == 'Mux':
            c,t,f = self.nodes[data][2]
            if f == old:
                guard = self.binary('And',1,guard,c)
                data = t
            elif t == old:
                guard = self.binary('And',1,guard,self.bitnot(c))
                data = f
            else:
                break
        self.actions.append(('reg', old, guard, (data,)))

    def latch_action(self, name):
        wr = self.latches[name]
        old = self.state('Latch',name,self.width(self.value(wr['in'][1])))
        enable = self.value(wr['in'][0])
        data = self.value(wr['in'][1])
        self.actions.append(('latch',old,enable,(data,)))

    def memory_actions(self, name):
        for wr in self.mems[name]:
            en, addr, data, mask = map(self.value, wr['in'][:4])
            guard = self.binary('And',1,self.gate(wr,4),en)
            ref = self.state('Memory',name,self.width(data))
            self.actions.append(('store',ref,guard,(addr,data,mask)))

    def history_action(self):
        # The two views of the physical PHR are identical. Store a duplicated
        # packed ring and write at most 15 positions per update (reset clears it).
        redirect = self.value('io_fromFtq_redirect_valid')
        reset = self.value('reset')
        valid = self.binary('Or',1,redirect,self.state('Reg','phr$pendingValid',1))
        guard = self.binary('Or',1,reset,valid)
        taken = self.node('Mux',1,[redirect,self.value('io_fromFtq_redirect_bits_taken'),self.state('Reg','phr$pendingTaken',1)])
        args = (reset,self.value('phr$_GEN_65'),taken,self.value('phr$phrWriteBits'),self.value('phr$phrWriteLowBits'))
        self.actions.append(('history',self.state('History','phr',1064),guard,args))
