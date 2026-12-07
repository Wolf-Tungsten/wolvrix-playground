#!/usr/bin/env python3
"""Resolve frozen LogPerfEndpoint inputs and emit a historical FST packing plan."""

import argparse
from collections import Counter, defaultdict
import csv
from functools import cache
import json
from pathlib import Path
import random
import re


PREFIX = 'TOP.SimTop'
ENDPOINT = PREFIX + '.logEndpoint.'
MODULE = re.compile(rb'^  (?:public )?(?:module|extmodule|intmodule) ([\w$]+)\s*:')
INSTANCE = re.compile(rb'^    inst ([\w$]+) of ([\w$]+)(?:\s|$)')
DRIVER = re.compile(rb'^    (?:(?:connect|define) ([^ ]+), |(?:node|define) ([^ ]+) = )(.+)')
REF = re.compile(r'[\w$]+(?:\.[\w$]+|\.\x60[^\x60]+\x60|\[\d+\])*')
LITERAL = re.compile(r'(UInt|SInt)(?:<(\d+)>)?\(([-+]?(?:0[hobx][0-9a-fA-F]+|\d+))\)')
CALL = re.compile(r'(\w+)\((.*)\)')
DECLARATION = re.compile(rb'^    (?:input|output|wire|regreset|reg) ([\w$]+)\s*:\s*(.*)')
FIELD = re.compile(r'\x60([^\x60]+)\x60|([\w$]+)|\[(\d+)\]')


def read_tsv(path):
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter='\t'))


def write_tsv(path, header, rows):
    with path.open('w') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(header)
        writer.writerows(rows)


def flatten(ref):
    return ref.replace('.', '_').replace('[', '_').replace(']', '').replace(chr(96), '')


def arguments(expression):
    start = depth = 0
    result = []
    for pos, char in enumerate(expression):
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == ',' and depth == 0:
            result.append(expression[start:pos].strip())
            start = pos + 1
    return (*result, expression[start:].strip())


@cache
def type_fields(type_string):
    fields = {}
    if not type_string.startswith('{'):
        return fields
    depth = 0
    start = 1
    for index, char in enumerate(type_string[1:], 1):
        if depth == 0 and char in ',}':
            field = type_string[start:index].strip()
            if field:
                name, _, value = field.partition(':')
                name = name.strip()
                flipped = name.startswith('flip ')
                fields[name.removeprefix('flip ').strip(chr(96))] = flipped, value.strip()
            if char == '}':
                return fields
            start = index + 1
        depth += (char == '{') - (char == '}')
    raise ValueError(f'unterminated FIRRTL bundle: {type_string}')


def field_path(ref):
    return tuple(next(value for value in match.groups() if value is not None) for match in FIELD.finditer(ref))


def descend(type_string, path):
    flipped = False
    for field in path:
        if type_string.endswith(']'):
            type_string = type_string.rsplit('[', 1)[0].rstrip()
        else:
            field_flip, type_string = type_fields(type_string)[field]
            flipped ^= field_flip
    return flipped, type_string


class Circuit:
    def __init__(self, path):
        self.stream = path.open('rb', buffering=1024 * 1024)
        self.index = {}
        pos = 0
        name = None
        for line in self.stream:
            if line.startswith(b'  ') and not line.startswith(b'   '):
                if match := MODULE.match(line):
                    if name:
                        self.index[name] = (start, pos)
                    name = match[1].decode()
                    start = pos
            pos += len(line)
        if name:
            self.index[name] = (start, pos)

    @cache
    def module(self, name):
        start, end = self.index[name]
        self.stream.seek(start)
        instances = {}
        drivers = defaultdict(set)
        reverse = defaultdict(set)
        declarations = {}
        last_connect = {}
        conditional = {}
        for line in self.stream:
            if line.startswith((b'    inst ', b'    node ', b'    connect ', b'    define ')):
                if match := INSTANCE.match(line):
                    instances[match[1].decode()] = match[2].decode()
                elif match := DRIVER.match(line.split(b' @[', 1)[0].rstrip()):
                    left = (match[1] or match[2]).decode()
                    right = match[3].decode()
                    if line.startswith(b'    connect '):
                        last_connect[left] = start
                        drivers[left] = {right}
                    else:
                        drivers[left].add(right)
            elif match := DECLARATION.match(line.split(b' @[', 1)[0].rstrip()):
                declarations[match[1].decode()] = match[2].decode()
            elif line.startswith(b'      '):
                statement = line.lstrip()
                if statement.startswith(b'connect '):
                    sink = statement.split(b',', 1)[0][8:].decode()
                    if dynamic := re.search(r'\[(?!\d+\])', sink):
                        sink = sink[:dynamic.start()]
                    conditional[sink] = start
            start += len(line)
            if start == end:
                break
        for left in last_connect:
            right = next(iter(drivers[left]))
            if REF.fullmatch(right):
                reverse[right].add(left)
        return instances, drivers, reverse, declarations, conditional, last_connect

    @cache
    def module_name(self, path):
        if not path:
            return 'SimTop'
        module = self.module_name(path[:-1])
        return self.module(module)[0][path[-1]]

    def drivers(self, path, ref):
        module = self.module_name(path)
        instances = self.module(module)[0]
        for value in self.local_drivers(module, ref):
            yield path, value
        head, _, tail = ref.partition('.')
        if tail and head in instances:
            yield (*path, head), tail
        elif path:
            parent = path[:-1]
            for value in self.local_drivers(self.module_name(parent), path[-1] + '.' + ref):
                yield parent, value

    @cache
    def ref_type(self, module, ref):
        first, *fields = field_path(ref)
        instances, _, _, declarations, _, _ = self.module(module)
        if first in instances:
            module = instances[first]
            first, *fields = fields
            declarations = self.module(module)[3]
        return descend(declarations[first], fields)[1]

    @cache
    def local_drivers(self, module, ref):
        _, drivers, reverse, _, conditional, last_connect = self.module(module)
        options = []
        splits = [match.start() for match in re.finditer(r'\.|\[', ref)]
        barrier = max((conditional.get(ref[:split], -1) for split in [*splits, len(ref)]), default=-1)
        if len(values := drivers.get(ref, ())) == 1:
            options.append((last_connect.get(ref, 0), next(iter(values))))
        for split in reversed(splits):
            root, suffix = ref[:split], ref[split:]
            if root not in drivers and root not in reverse:
                continue
            try:
                flipped, _ = descend(self.ref_type(module, root), field_path(suffix))
            except (KeyError, ValueError):
                continue
            if flipped:
                options.extend((last_connect[value], value + suffix) for value in reverse.get(root, ()))
            else:
                options.extend((last_connect.get(root, 0), value + suffix)
                               for value in drivers.get(root, ()) if REF.fullmatch(value))
        if options:
            position, value = max(options)
            if position > barrier:
                return (value,)
        return ()


def hierarchy(path, ref):
    return '.'.join((PREFIX, *path, flatten(ref)))


class Missing(Exception):
    pass


class Resolver:
    def __init__(self, circuit, signals):
        self.circuit = circuit
        self.signals = signals
        self.scopes = {name.rsplit('.', 1)[0] for name in signals}
        self.successes = {}

    @cache
    def historical_scopes(self, path):
        if not path:
            return (PREFIX,)
        # Verilator can flatten parent and child names into one FST scope.
        options = []
        for count in range(1, len(path) + 1):
            tail = '_'.join(path[-count:])
            for parent in self.historical_scopes(path[:-count]):
                candidate = parent + '.' + tail
                if candidate in self.scopes:
                    options.append(candidate)
        return tuple(options)

    def resolve(self, path, expression, active=frozenset(), allow_signal=True):
        key = (path, expression, allow_signal)
        if result := self.successes.get(key):
            return result
        if len(active) >= 75:
            raise Missing(f'large FIRRTL cone at {hierarchy(path, expression)}')
        result = self.resolve_uncached(path, expression, active, allow_signal)
        self.successes[key] = result
        return result

    def resolve_uncached(self, path, expression, active, allow_signal):
        key = (path, expression)
        if key in active:
            raise Missing(f'cycle at {hierarchy(path, expression)}')
        active = active | {key}
        if match := LITERAL.fullmatch(expression):
            kind, width, literal = match.groups()
            literal = literal.replace('0h', '0x')
            value = int(literal, 0 if re.match(r'^[-+]?0[xob]', literal) else 10)
            bits = int(width) if width else max(1, value.bit_length() + (kind == 'SInt'))
            return ('c', bits, value & ((1 << bits) - 1)), [expression]
        if REF.fullmatch(expression):
            name = hierarchy(path, expression)
            if allow_signal and not name.startswith(ENDPOINT):
                for scope in self.historical_scopes(path):
                    fst_name = scope + '.' + flatten(expression)
                    for candidate in (fst_name, fst_name + '_probe'):
                        if candidate in self.signals:
                            handle, bits = self.signals[candidate]
                            return ('h', bits, handle), [candidate] if name == candidate else [name, candidate]
            reasons = []
            for next_path, next_expr in self.circuit.drivers(path, expression):
                try:
                    result, proof = self.resolve(next_path, next_expr, active)
                    return result, [name, *proof]
                except Missing as error:
                    reasons.append(str(error))
            raise Missing(' -> '.join((name, *reasons)))
        if match := CALL.fullmatch(expression):
            op, args = match.groups()
            args = arguments(args)
            if op in ('read', 'probe', 'rwprobe') and len(args) == 1:
                result, proof = self.resolve(path, args[0], active)
                return result, [expression, *proof]
            values = []
            proof = [expression]
            missing = []
            for arg in args:
                if arg.isdecimal():
                    values.append(('n', 0, int(arg)))
                else:
                    try:
                        value, dependencies = self.resolve(path, arg, active)
                    except Missing as error:
                        missing.append(str(error))
                        values.append(None)
                    else:
                        values.append(value)
                        proof.extend(dependencies)
            if missing:
                if op == 'and' and any(value and value[0] == 'c' and value[2] == 0 for value in values):
                    return ('c', 0, 0), proof + ['AND with zero']
                if op == 'mux' and values[0] and values[0][0] == 'c':
                    chosen = values[1 if values[0][2] else 2]
                    if chosen:
                        return chosen, proof + ['constant mux selector']
                raise Missing(f'{expression} -> {missing[0]}')
            return simplify(op, values), proof
        raise Missing(expression)


def simplify(op, values):
    if op in ('cat', 'and', 'or', 'xor', 'add') and len(values) > 2:
        result = values[0]
        for value in values[1:]:
            result = simplify(op, [result, value])
        return result
    widths = [value[1] for value in values]
    a = widths[0]
    b = widths[1] if len(widths) > 1 else 0
    numbers = [value[2] for value in values]
    if op in ('asUInt', 'asClock', 'asAsyncReset'):
        return values[0]
    if op == 'bits':
        width = numbers[1] - numbers[2] + 1
    elif op in ('head', 'tail', 'shl', 'shr', 'pad'):
        n = numbers[1]
        width = {'head': n, 'tail': a - n, 'shl': a + n, 'shr': max(1, a - n), 'pad': max(a, n)}[op]
    elif op == 'cat':
        width = a + b
    elif op in ('and', 'or', 'xor', 'add', 'sub'):
        width = max(a, b) + (op in ('add', 'sub'))
        for left, right in (values, values[::-1]):
            if left[0] == 'c' and left[2] == 0 and op in ('and', 'or', 'xor'):
                if op == 'and':
                    return 'c', width, 0
                if right[1] == width:
                    return right
    elif op in ('eq', 'neq', 'lt', 'leq', 'gt', 'geq', 'orr', 'andr', 'xorr'):
        width = 1
    elif op == 'not':
        width = a
    elif op == 'mux':
        width = max(widths[1:])
        if values[0][0] == 'c' and widths[1 if numbers[0] else 2] == width:
            return values[1 if numbers[0] else 2]
    else:
        raise Missing(f'unsupported operation {op}')
    if max(a, b, width) > 64:
        raise Missing(f'{op} exceeds 64 bits')
    if all(value[0] in ('c', 'n') for value in values):
        x = numbers[0]
        y = numbers[1] if len(numbers) > 1 else 0
        folds = {
            'bits': lambda: x >> numbers[2], 'head': lambda: x >> (a - y), 'tail': lambda: x,
            'shl': lambda: x << y, 'shr': lambda: x >> y, 'pad': lambda: x,
            'cat': lambda: (x << b) | y, 'and': lambda: x & y, 'or': lambda: x | y,
            'xor': lambda: x ^ y, 'not': lambda: ~x, 'add': lambda: x + y, 'sub': lambda: x - y,
            'eq': lambda: x == y, 'neq': lambda: x != y, 'lt': lambda: x < y, 'leq': lambda: x <= y,
            'gt': lambda: x > y, 'geq': lambda: x >= y, 'orr': lambda: x != 0,
            'andr': lambda: x == (1 << a) - 1, 'xorr': lambda: x.bit_count() % 2,
            'mux': lambda: numbers[1] if x else numbers[2],
        }
        return 'c', width, int(folds[op]()) & ((1 << width) - 1)
    return op, width, *values


def tokens(tree):
    op, width, *args = tree
    if op in ('h', 'c', 'n'):
        return [f'{op}:{width}:{args[0]}']
    return [token for child in args for token in tokens(child)] + [f'{op}:{width}']


def load_signals(path):
    signals = {}
    ambiguous = set()
    with path.open() as stream:
        for line in stream:
            handle, width, name = line.split(maxsplit=2)
            name = name.rstrip('\n')
            signal = int(handle), int(width)
            if name in signals and signals[name] != signal:
                ambiguous.add(name)
            signals[name] = signal
    for name in ambiguous:
        del signals[name]
    return signals


def map_inputs(ports, signals, frozen, reference, supplements):
    crosschecks = []
    audit = []
    missing = []
    assignments = []
    for port in ports:
        idx, name, width, parent = (port[key] for key in ('index', 'name', 'width', 'parent_driver'))
        idx, width = int(idx), int(width)
        endpoint = signals.get(ENDPOINT + name) if name != 'clock' else None
        if endpoint and endpoint[1] != width:
            raise ValueError(f'FST endpoint width mismatch for {name}: {endpoint[1]} != {width}')
        if name == 'clock':
            assignments.append((idx, width, 'c:1:0'))
            audit.append((name, width, 'clock', parent, 'settled low, rising edge synthesized by replay'))
            continue
        if endpoint:
            assignments.append((idx, width, f'h:{width}:{endpoint[0]}'))
        reasons = []
        for source, resolver in (('frozen', frozen), ('reference', reference)):
            try:
                resolved, proof = resolver.resolve((), parent, allow_signal=False)
            except Missing as error:
                reasons.append(f'{source}: {error}')
                continue
            operation, bits, *unused = resolved
            if operation == 'c' and bits == 0 and resolved[2] == 0:
                resolved = 'c', width, 0
            elif bits != width:
                reasons.append(f'{source}: width {bits} != {width} for {proof}')
                continue
            expression = ' '.join(tokens(resolved))
            evidence = ' -> '.join(proof)
            if endpoint:
                crosschecks.append((idx, name, width, endpoint[0], expression, source, evidence))
            else:
                assignments.append((idx, width, expression))
                category = {'c': 'constant', 'h': 'fst'}.get(operation, 'expression')
                audit.append((name, width, category, parent, f'{source}: {evidence}'))
            break
        else:
            if not endpoint:
                if supplemental := supplements.get(name):
                    if width != int(supplemental['width']):
                        raise ValueError(f'supplemental trace width mismatch for {name}')
                    assignments.append((idx, width, supplemental['expression']))
                    audit.append((name, width, supplemental['classification'], parent, supplemental['evidence']))
                else:
                    missing.append((name, width, 'unresolved', parent, ' | '.join(reasons)))
    return assignments, crosschecks, audit, missing


def run(args):
    path = args.work
    ports = read_tsv(args.input / 'ports.tsv')
    signals = load_signals(path / 'signals.tsv')
    states = []
    for reg in read_tsv(args.input / 'registers.tsv'):
        name, width = reg['name'], int(reg['width'])
        if observed := signals.get(ENDPOINT + name):
            if observed[1] != width:
                raise ValueError(f'FST state width mismatch for {name}: {observed[1]} != {width}')
            states.append((name, width, observed[0]))
    picks = set(random.Random(61).sample(range(len(states)), 200))
    write_tsv(path / 'state.tsv', ['index', 'name', 'width', 'handle', 'sample'],
              ((i, name, width, handle, int(i in picks)) for i, (name, width, handle) in enumerate(states)))
    frozen = Resolver(Circuit(args.frozen), signals)
    reference = Resolver(Circuit(args.reference), signals)
    supplements = {}
    for supplement in args.supplement:
        for row in read_tsv(supplement):
            if row['name'] in supplements:
                raise ValueError(f'duplicate supplement for {row["name"]}')
            supplements[row['name']] = row
    assignments, checks, audit, missing = map_inputs(ports, signals, frozen, reference, supplements)
    checks = sorted(random.Random(61).sample(checks, min(500, len(checks))))
    write_tsv(path / 'input-recovery.tsv', ['name', 'width', 'classification', 'parent_driver', 'evidence'], audit + missing)
    write_tsv(path / 'input-checks.tsv', ['index', 'name', 'width', 'port_handle', 'expression', 'circuit', 'evidence'], checks)
    write_tsv(path / 'input-plan.tsv', ['index', 'width', 'expression'], sorted(assignments))
    (path / 'mapping.json').write_text(json.dumps({
        'inputs': len(ports), 'missing_same_name': len(audit) + len(missing),
        'recovered': dict(Counter(row[2] for row in audit)), 'unresolved': len(missing),
        'crosschecks': len(checks), 'matched_registers': len(states),
        'matched_register_bits': sum(row[1] for row in states),
    }, indent=2) + '\n')
    if missing:
        raise SystemExit(f'{len(missing)} endpoint inputs lack a proven trace mapping')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('work', 'input', 'frozen', 'reference'):
        parser.add_argument('--' + arg, type=Path, required=True)
    parser.add_argument('--supplement', type=Path, action='append', default=[])
    run(parser.parse_args())
