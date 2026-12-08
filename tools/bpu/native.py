"""Emit guarded, two-phase native updates of the BPU state and SRAM banks."""
from collections import Counter, defaultdict
from pathlib import Path
import re

from bridge import BINARY, SIGNED


def constant(w, v):
    if v <= 0xffffffffffffffff:
        return f'Bits<{w}>(0x{v:x}ULL)'
    if v == (1 << w) - 1:
        return f'Bits<{w}>(-1)'
    words = [f'(Bits<{w}>(0x{(v >> i) & ((1<<64)-1):x}ULL) << {i})'
             for i in range(0,w,64) if (v >> i) & ((1<<64)-1)]
    return '(' + ' | '.join(words) + ')'


class Native:
    def __init__(self, p, dest, schemas):
        self.p = p
        self.dest = dest
        self.schemas = schemas
        self.regs = {}
        self.widths = Counter()
        self.temps = {}
        self.counts = Counter()
        self.batches = []
        self.bodies = []
        self.slots = {}
        self.memories = {}
        for i,(op,w,_,name) in enumerate(p.nodes):
            if op in ('Reg','Latch'):
                self.regs[i] = f's.r{w}[{self.widths[w]}]'
                self.widths[w] += 1
            if op == 'Memory':
                self.memories[i] = name

    def temp(self, n):
        if n not in self.temps:
            w = self.p.width(n)
            self.temps[n] = f't.v{w}[{self.counts[w]}]'
            self.counts[w] += 1
        return self.temps[n]

    def ref(self, n, local, frozen=False):
        op,w,args,imm = self.p.nodes[n]
        if n in local:
            return f'v{n}'
        if frozen and n in self.temps:
            return self.temps[n]
        if op == 'Const':
            return constant(w,imm)
        if op == 'Input':
            return f'get_bits<{w}>(input.data(), {self.p.offsets[imm]})'
        if op == 'Edge':
            return 'rising'
        if op == 'History':
            return 's.history.bits'
        if op in ('Reg','Latch'):
            return self.regs[n]
        if op == 'Buffer':
            return f's.buffer{n}.output'
        if op == 'Memory':
            return f's.bank{n}'
        return self.temp(n)

    def expression(self, n, local):
        k,w,args,imm = self.p.nodes[n]
        a = [self.ref(i,local) for i in args]
        if not args:
            return self.ref(n,set())
        if k in BINARY:
            return f'{a[0]} {BINARY[k]} {a[1]}'
        if k in SIGNED:
            left,right = (f'SignedBits<{self.p.width(i)}>({v})' for i,v in zip(args,a))
            return f'{left} {SIGNED[k]} {right}'
        if k == 'Load':
            return f'{a[0]}[unsigned({a[1]})]'
        if k in ('ReduceAnd','ReduceOr','Not','Mux'):
            if k == 'ReduceAnd':
                return f'{a[0]} == Bits<{self.p.width(args[0])}>(-1)'
            if k == 'ReduceOr':
                return f'{a[0]} != 0'
            if k == 'Mux':
                return f'{a[0]} ? {a[1]} : {a[2]}'
            return '~' + a[0]
        if k == 'Slice':
            return f'{a[0]} >> {imm}'
        if k == 'Concat':
            terms = []
            offset = 0
            for i,ref in reversed(list(zip(args,a))):
                terms.append(f'(Bits<{w}>({ref}) << {offset})')
                offset += self.p.width(i)
            return ' | '.join(terms)
        if k == 'Replicate':
            m = sum(1 << (self.p.width(args[0])*i) for i in range(imm))
            return f'Bits<{w}>({a[0]}) * {constant(w,m)}'
        if k in ('Shl','SliceArray','LShr','SliceDynamic'):
            shift = f'unsigned({a[1]})'
            limit = self.p.width(args[0])
            if k == 'SliceArray':
                limit = (limit+w-1)//w
                shift += f' * {w}u'
            if k == 'Shl':
                limit = w
                shifted = f'Bits<{w}>({a[0]}) << ({shift})'
            else:
                shifted = f'{a[0]} >> ({shift})'
            if (1 << self.p.width(args[1])) <= limit:
                return shifted
            return f'{a[1]} < {limit}u ? ({shifted}) : 0'
        raise ValueError(f'unknown BPU operation {k}')

    def phase(self, name, roots, final):
        """Place shared arithmetic before guarded sections; private work stays inside."""
        p = self.p
        demand = {}
        for n,guard in roots:
            demand[n] = guard if n not in demand or demand[n] == guard else p.one
        for n in sorted(range(max(demand)+1), reverse=True):
            if n not in demand:
                continue
            for dep in p.nodes[n][2]:
                demand[dep] = demand[n] if dep not in demand or demand[dep] == demand[n] else p.one
        groups = defaultdict(list)
        leaves = {'Const','Memory','Input','Edge','Reg','History','Buffer'}
        # A register used directly as next-state data must be captured before
        # in-place commit. Other leaf reads are free to stay in expressions.
        preserve = {n for n,_ in roots if p.nodes[n][0] in ('Reg','History','Buffer')} if name=='prepare' else set()
        for n,guard in sorted(demand.items()):
            if p.nodes[n][0] not in leaves or n in preserve:
                groups[guard].append(n)
        ordered = [(g,n) for g in sorted(groups,key=lambda g:(g!=p.one,g)) for n in groups[g]]
        batches = [ordered[i:i+650] for i in range(0,len(ordered),650)]
        origins = {n:i for i,b in enumerate(batches) for g,n in b}
        exports = {n for n,_ in roots}
        for n,i in origins.items():
            for dep in p.nodes[n][2]:
                if origins.get(dep) != i or demand[dep] != demand[n]:
                    exports.add(dep)
        self.batches.append((name,len(batches)))
        for i,batch in enumerate(batches):
            lines = []
            group = None
            local = set()
            for g,n in batch:
                if group != g:
                    if group is not None and group != p.one:
                        lines.append('}')
                    local = set()
                    if g != p.one:
                        lines.append(f'if ({self.ref(g,set(),True)}) {{')
                    group = g
                rhs = self.expression(n,local)
                if n in exports:
                    lines.append(f'{self.temp(n)} = {rhs};')
                else:
                    lines.append(f'const Bits<{p.width(n)}> v{n} = {rhs};')
                    local.add(n)
            if group is not None and group != p.one:
                lines.append('}')
            self.body(name,i,lines)
        final()

    def body(self,name,i,lines):
        self.bodies.append((f'{name}{i}',lines))

    def commit(self, selected=None):
        p = self.p
        phase = 'commit' if selected is None else 'latchCommit'
        by_guard = defaultdict(list)
        for kind,state,guard,data in p.actions:
            if selected is not None and kind != selected:
                continue
            if selected is None and kind == 'latch':
                continue
            dst = self.ref(state,set())
            args = [self.ref(v,set(),True) for v in data]
            if kind == 'reg':
                line = f'{dst} = {args[0]};'
            elif kind == 'history':
                line = 's.history.update(' + ', '.join(args) + ');'
            elif kind == 'latch':
                line = f'{dst} = {args[0]};'
            elif kind == 'buffer':
                line = f's.buffer{state}.advance({args[0]});'
            elif kind == 'store':
                addr,val,mask = args
                dst += f'[unsigned({addr})]'
                line = f'{dst} = ({dst} & ~{mask}) | ({val} & {mask});'
            by_guard[guard].append(line)
        # Memory write port masks within a bank are disjoint for this configuration.
        lines = []
        bodies = []
        for guard,actions in by_guard.items():
            lines += [f'if ({self.ref(guard,set(),True)}) {{', *actions, '}']
            if len(lines) >= 800:
                bodies.append(lines)
                lines = []
        if lines:
            bodies.append(lines)
        self.batches.append((phase,len(bodies)))
        for i,lines in enumerate(bodies):
            self.body(phase,i,lines)

    def generate(self, offsets, init, width):
        p = self.p
        normal_actions = [a for a in p.actions if a[0] != 'latch']
        roots = [(g,p.one) for _,_,g,_ in normal_actions]
        roots.extend((n,g) for _,_,g,args in normal_actions for n in args)
        self.phase('prepare',roots,self.commit)
        latch_actions = [a for a in p.actions if a[0] == 'latch']
        latch_roots = [(g,p.one) for _,_,g,_ in latch_actions]
        latch_roots.extend((n,g) for _,_,g,args in latch_actions for n in args)
        self.phase('latch',latch_roots,lambda: self.commit('latch'))
        self.phase('publish',[(n,p.one) for n in offsets],lambda:None)
        names = [name for name,_ in self.bodies]
        if len(names) != len(set(names)):
            raise ValueError('generated BPU transition function names are not unique')
        # Zeroes are the SV snapshot's power-up representation.
        lines = ['output.fill(0);']
        for n,start in offsets.items():
            val = self.ref(n, set()) if p.nodes[n][0] in ('Reg','History','Buffer') else self.temp(n)
            expr = val if not init[n] else f'({val} ^ {constant(p.width(n),init[n])})'
            lines.append(f'put_bits<{p.width(n)}>(output.data(), {start}, Bits<{p.width(n)}>({expr}));')
        self.batches.append(('pack',1))
        self.body('pack',0,lines)
        state_decl = [f'Bits<{w}> r{w}[{count}]{{}};' for w,count in sorted(self.widths.items())]
        for i,mem in self.memories.items():
            state_decl.append(f'Bits<{p.width(i)}> bank{i}[{p.reads[mem]}]{{}}; // {mem}')
        schema_decl = []
        for _,spec in self.schemas.items():
            name = spec['name']
            w = spec['width']
            schema_decl += [f'struct {name}Layout {{',
                            f'static constexpr int rows={spec["rows"]}, width={w}, ways={spec["ways"]},',
                            f'counter={spec["counter"]}, mask_offset={spec["wayMask"]}, data_offset={spec["wayData"]};',
                            f'static constexpr auto tag={constant(w,spec["tagmask"])},',
                            f'set={constant(w,((1<<spec["setwidth"])-1)<<spec["setoff"])},',
                            f'compare={constant(w,spec["cmpmask"])};', '};']
        for kind,state,_,_ in p.actions:
            if kind=='buffer':
                reg = p.nodes[state][3]
                name = p.buffers[reg]['attrs']['targetImportSymbol']['v'].removeprefix('xs_buffer_').replace('Sc32','Sc16')
                state_decl.append(f'WriteBuffer<{name}Layout> buffer{state}; // {reg}')
        scratch = [f'Bits<{w}> v{w}[{count}];' for w,count in sorted(self.counts.items())]
        gate_width = sum(w for _,w in p.gate_input_ranges())
        gate_copy = []
        offset = 0
        for start, w in p.gate_input_ranges():
            gate_copy.append(f'    put_bits<{w}>(input.data(), {start}, get_bits<{w}>(packed, {offset}));')
            offset += w
        header = ['#pragma once','#include "write_buffer.hpp"','namespace xs_bpu {',*schema_decl,
                  f'using Input = std::array<uint64_t, {(p.input_width+63)//64}>;',
                  f'using Output = std::array<uint64_t, {(width+63)//64}>;',
                  f'using GateInput = std::array<uint64_t, {(gate_width+63)//64}>;',
                  'template<class Word> Input gate_input(const Word* packed) {',
                  '    Input input{};', *gate_copy, '    return input;', '}',
                  f'inline constexpr unsigned InputWords32 = {(p.input_width+31)//32}, OutputWords32 = {(width+31)//32};',
                  'struct State {', *state_decl, 'History history;', '};',
                  'struct Scratch {',*scratch,'};',
                  'struct Model { State state{}; Scratch scratch; void step(bool, const Input&, Output&); void latch(const Input&); };']
        sig = '(State& s, Scratch& t, bool rising, const Input& input, Output& output)'
        calls = []
        for name,count in self.batches:
            for i in range(count):
                header.append(f'void {name}{i}{sig};')
                calls.append(f'    {name}{i}(state, scratch, rising, input, output);')
        (self.dest/'model.hpp').write_text('\n'.join(header+['}'])+'\n')
        for name,body in self.bodies:
            data = ['#include "model.hpp"','namespace xs_bpu {',f'void {name}{sig} {{', *body, '}','}']
            (self.dest/f'{name}.cpp').write_text('\n'.join(data)+'\n')
        latch_calls = [f'    {name}{i}(state, scratch, false, input, unused);'
                       for name,count in self.batches if name.startswith('latch') for i in range(count)]
        main = ['#include "model.hpp"','namespace xs_bpu {',
                'void Model::step(bool rising, const Input& input, Output& output) {',
                *calls, '}',
                'void Model::latch(const Input& input) { Output unused{};', *latch_calls, '}', '}']
        (self.dest/'model.cpp').write_text('\n'.join(main)+'\n')
