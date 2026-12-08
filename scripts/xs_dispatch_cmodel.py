"""Bind Dispatch's registered issue-queue selection to a behavioral C++ model."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from grhsim_compiler import model_flags

MODEL = Path(__file__).resolve().parents[1] / 'tools/dispatch_cmodel'
LAYOUT = os.environ.get('XS_DISPATCH_LAYOUT','queues')
if LAYOUT not in ('full','queues'):
    raise ValueError('XS_DISPATCH_LAYOUT must be full or queues')
IMPLEMENTATION = 'dispatch-queue-families-v1' if LAYOUT == 'queues' else 'dispatch-uop-selection-v1'
DISPATCH_SHA256 = '685032ba3012bd0b9a4a1b14965043597408d85c7570247624cb3ce05ecc980c'
RENAME_WIDTH = 8
ISSUE_QUEUES = 19
STATE_BITS = RENAME_WIDTH * ISSUE_QUEUES


def digest(data):
    return hashlib.sha256(data).hexdigest()


def declaration_map(source):
    pattern = re.compile(r'^\s*wire(?:\s+\[[^]]+\])?\s+(\w+)\s*=\s*(.*?);', re.M | re.S)
    return {name: ' '.join(rhs.split()) for name, rhs in pattern.findall(source)}


def wire_rhs(source, name):
    match = re.search(r'^\s*wire(?:\s+\[[^]]+\])?\s+' + re.escape(name) +
                      r'\s*=\s*(.*?);', source, re.M | re.S)
    if match is None:
        raise ValueError(f'missing Dispatch wire {name}')
    return ' '.join(match.group(1).split())


def fu_mask(source, kind, group, source_name):
    masks = []
    for lane in range(RENAME_WIDTH):
        name = f'{kind}_{lane}_{group}'
        expression = wire_rhs(source, name)
        actual = set(map(int, re.findall(
            rf'io_{source_name}_{lane}_bits_fuType\[(\d+)\]', expression)))
        if not actual or not re.search(rf'io_{source_name}_{lane}_valid', expression):
            raise ValueError(f'unexpected {kind} expression for lane {lane}, group {group}')
        masks.append(actual)
    if any(mask != masks[0] for mask in masks[1:]):
        raise ValueError(f'{kind} FU membership differs across rename slots')
    return sum(1 << bit for bit in masks[0])


def candidate_layout(source, definitions):
    values = {}
    pattern = re.compile(
        r'^\s*wire\s+minIQSelAll_(\d+)_(\d+)_(\d+)\s*=\s*(.*?);', re.M)
    for group, lane, queue, expression in pattern.findall(source):
        values[int(group), int(lane), int(queue)] = expression.strip()
    if len(values) != 9 * RENAME_WIDTH * ISSUE_QUEUES:
        raise ValueError(f'expected 1368 minIQSelAll bits, found {len(values)}')

    def is_zero(expression):
        seen = set()
        while expression in definitions and expression not in seen:
            seen.add(expression)
            expression = definitions[expression].strip()
        return expression in ("1'h0", "1'b0", "0")

    periods = []
    queue_sets = []
    offsets = [[[-1] * ISSUE_QUEUES for _ in range(RENAME_WIDTH)] for _ in range(9)]
    cursor = 0
    for group in range(9):
        rows = [tuple(values[group, lane, queue] for queue in range(ISSUE_QUEUES))
                for lane in range(RENAME_WIDTH)]
        period = next((size for size in range(1, RENAME_WIDTH + 1)
                       if all(rows[lane] == rows[lane % size] for lane in range(RENAME_WIDTH))), None)
        if period is None:
            raise ValueError(f'minIQSelAll group {group} does not repeat by ordinal')
        queues = [queue for queue in range(ISSUE_QUEUES)
                  if any(not is_zero(values[group, lane, queue])
                         for lane in range(RENAME_WIDTH))]
        if len(queues) < 2:
            raise ValueError(f'multi-queue candidate group {group} has fewer than two queues')
        for row in range(period):
            for queue in queues:
                offsets[group][row][queue] = cursor
                cursor += 1
        periods.append(period)
        queue_sets.append(queues)
    return dict(periods=periods, queues=queue_sets, offsets=offsets,
                bits=cursor, aliases=values)


def inspect(source):
    if digest(source.encode()) != DISPATCH_SHA256:
        raise ValueError('Dispatch.sv does not match the frozen DefaultConfig build')
    definitions = declaration_map(source)
    fu_multi = [fu_mask(source, 'fuTypeOH', group, 'renameIn') for group in range(9)]
    fu_single = [fu_mask(source, 'fuTypeOHSingle', group, 'renameIn') for group in range(7)]
    if any(a & b for a in fu_multi for b in fu_single):
        raise ValueError('multi-queue and single-queue FU types overlap')
    if len(set(fu_multi)) != len(fu_multi) or len(set(fu_single)) != len(fu_single):
        raise ValueError('FU membership groups are not unique')

    for group, mask in enumerate(fu_multi):
        if fu_mask(source, 'fuTypeOHFromRename', group, 'fromRename') != mask:
            raise ValueError('fromRename and rename FU groups differ')

    assignments = {}
    for lane, queue, expression in re.findall(
            r'^\s*uopSelIQ_(\d+)_(\d+)\s*<=\s*(.*?);', source, re.M | re.S):
        assignments[int(lane), int(queue)] = expression
    if len(assignments) != STATE_BITS:
        raise ValueError(f'expected {STATE_BITS} registered selection assignments, found {len(assignments)}')

    single_queues = []
    for group in range(len(fu_single)):
        matches = []
        for lane in range(RENAME_WIDTH):
            queues = {queue for queue in range(ISSUE_QUEUES)
                      if re.search(rf'\bfuTypeOHSingle_{lane}_{group}\b', assignments[lane, queue])}
            if len(queues) != 1:
                raise ValueError(f'single FU group {group} maps to {sorted(queues)} in lane {lane}')
            matches.append(next(iter(queues)))
        if len(set(matches)) != 1:
            raise ValueError(f'single FU group {group} changes queue across rename slots')
        single_queues.append(matches[0])
        for lane in range(RENAME_WIDTH):
            expression = assignments[lane, matches[0]]
            from_bits = set(map(int, re.findall(
                rf'io_fromRename_{lane}_bits_fuType\[(\d+)\]', expression)))
            if from_bits != {bit for bit in range(32) if (fu_single[group] >> bit) & 1}:
                raise ValueError(f'fromRename single FU group {group} differs in lane {lane}')

    for lane in range(RENAME_WIDTH):
        if f'io_fromRename_{lane}_valid & ~io_fromRename_{lane}_ready_0' not in source:
            raise ValueError('the frozen RTL no longer has the expected blocked-fromRename path')
    if 'io_toRenameAllFire_0' not in source:
        raise ValueError('the frozen RTL no longer has the all-lanes rename handshake')

    candidate = candidate_layout(source, definitions)
    return dict(multi_fu_masks=fu_multi, single_fu_masks=fu_single,
                single_queues=single_queues, candidate=candidate)


def input_layout(candidate):
    offsets = {}
    cursor = candidate['bits']
    offsets['rename_fu'] = cursor
    cursor += RENAME_WIDTH * 32
    offsets['rename_valid'] = cursor
    cursor += RENAME_WIDTH
    cursor = (cursor + 31) & ~31
    offsets['from_fu'] = cursor
    cursor += RENAME_WIDTH * 32
    offsets['from_valid'] = cursor
    cursor += RENAME_WIDTH
    offsets['from_ready'] = cursor
    cursor += RENAME_WIDTH
    offsets['rename_all_fire'] = cursor
    cursor += 1
    offsets['input_bits'] = cursor
    return offsets


def render_header(contract, offsets):
    candidate = contract['candidate']
    rows = []
    for group in candidate['offsets']:
        rows.append('    {{' + ', '.join('{' + ', '.join(map(str, row)) + '}' for row in group) + '}}')
    candidates = ',\n'.join(rows)
    return '\n'.join([
        '#pragma once', '#include <array>', '#include <cstdint>',
        'namespace xs_dispatch {',
        f'inline constexpr unsigned RenameWidth = {RENAME_WIDTH};',
        f'inline constexpr unsigned IssueQueues = {ISSUE_QUEUES};',
        f'inline constexpr unsigned StateBits = {STATE_BITS};',
        f'inline constexpr unsigned MultiGroups = {len(contract["multi_fu_masks"])};',
        f'inline constexpr unsigned SingleGroups = {len(contract["single_fu_masks"])};',
        f'inline constexpr unsigned InputBits = {offsets["input_bits"]};',
        f'inline constexpr unsigned RenameFuOffset = {offsets["rename_fu"]};',
        f'inline constexpr unsigned RenameValidOffset = {offsets["rename_valid"]};',
        f'inline constexpr unsigned FromRenameFuOffset = {offsets["from_fu"]};',
        f'inline constexpr unsigned FromRenameValidOffset = {offsets["from_valid"]};',
        f'inline constexpr unsigned FromRenameReadyOffset = {offsets["from_ready"]};',
        f'inline constexpr unsigned RenameAllFireOffset = {offsets["rename_all_fire"]};',
        f'inline constexpr std::array<unsigned, MultiGroups> MultiPeriods{{{{{", ".join(map(str, candidate["periods"]))}}}}};',
        f'inline constexpr std::array<std::uint32_t, MultiGroups> MultiFuMasks{{{{{", ".join(hex(v) for v in contract["multi_fu_masks"])}}}}};',
        f'inline constexpr std::array<std::uint32_t, SingleGroups> SingleFuMasks{{{{{", ".join(hex(v) for v in contract["single_fu_masks"])}}}}};',
        f'inline constexpr std::array<unsigned, SingleGroups> SingleQueue{{{{{", ".join(map(str, contract["single_queues"]))}}}}};',
        f'inline constexpr std::array<std::array<std::array<int, IssueQueues>, RenameWidth>, MultiGroups> CandidateOffsets{{{{\n{candidates}\n}}}};',
        '}  // namespace xs_dispatch', ''
    ])


def render_binding(contract, offsets):
    candidate = contract['candidate']
    declarations = [
        '  import "DPI-C" function void xs_dispatch_step(',
        f'    input bit [{offsets["input_bits"] - 1}:0] inputs,',
        f'    input bit [{STATE_BITS - 1}:0] previous,',
        f'    output bit [{STATE_BITS - 1}:0] next);',
        f'  wire [{offsets["input_bits"] - 1}:0] xs_dispatch_inputs;',
        f'  bit [{STATE_BITS - 1}:0] xs_dispatch_next;',
    ]
    for group, rows in enumerate(candidate['offsets']):
        for row, queue_offsets in enumerate(rows):
            for queue, offset in enumerate(queue_offsets):
                if offset >= 0:
                    declarations.append(f'  assign xs_dispatch_inputs[{offset}] = minIQSelAll_{group}_{row}_{queue};')
    for lane in range(RENAME_WIDTH):
        declarations.append(f'  assign xs_dispatch_inputs[{offsets["rename_fu"] + lane * 32} +: 32] = io_renameIn_{lane}_bits_fuType;')
        declarations.append(f'  assign xs_dispatch_inputs[{offsets["rename_valid"] + lane}] = io_renameIn_{lane}_valid;')
        declarations.append(f'  assign xs_dispatch_inputs[{offsets["from_fu"] + lane * 32} +: 32] = io_fromRename_{lane}_bits_fuType;')
        declarations.append(f'  assign xs_dispatch_inputs[{offsets["from_valid"] + lane}] = io_fromRename_{lane}_valid;')
        declarations.append(f'  assign xs_dispatch_inputs[{offsets["from_ready"] + lane}] = io_fromRename_{lane}_ready_0;')
    for bit in range(offsets['rename_valid'] + RENAME_WIDTH, offsets['from_fu']):
        declarations.append(f"  assign xs_dispatch_inputs[{bit}] = 1'b0;")
    declarations.append(
        f'  assign xs_dispatch_inputs[{offsets["rename_all_fire"]}] = io_toRenameAllFire_0;')
    clock_statements = [
        '    xs_dispatch_step(xs_dispatch_inputs, xs_dispatch_uop_sel_iq, xs_dispatch_next);',
        '    xs_dispatch_uop_sel_iq <= xs_dispatch_next;'
    ]
    return '\n'.join(declarations) + '\n', '\n'.join(clock_statements) + '\n'


def rewrite(source, contract, offsets):
    declarations = list(re.finditer(r'^\s*reg\s+uopSelIQ_(\d+)_(\d+)\s*;', source, re.M))
    if len(declarations) != STATE_BITS:
        raise ValueError(f'expected {STATE_BITS} uopSelIQ registers, found {len(declarations)}')

    random_assignment = re.compile(r'\buopSelIQ_(\d+)_(\d+)\s*=\s*(_RANDOM\b[^;]*);')
    def replace_random(match):
        index = int(match[1]) * ISSUE_QUEUES + int(match[2])
        return f'xs_dispatch_uop_sel_iq[{index}] = {match[3]};'
    source, random_count = random_assignment.subn(replace_random, source)
    if random_count != STATE_BITS:
        raise ValueError(f'found {random_count} random-init assignments, expected {STATE_BITS}')

    binding, clock_statements = render_binding(contract, offsets)
    aliases = [f'  reg [{STATE_BITS - 1}:0] xs_dispatch_uop_sel_iq;']
    aliases.extend(f'  wire uopSelIQ_{lane}_{queue} = xs_dispatch_uop_sel_iq[{lane * ISSUE_QUEUES + queue}];'
                   for lane in range(RENAME_WIDTH) for queue in range(ISSUE_QUEUES))
    for index, match in reversed(list(enumerate(declarations))):
        replacement = '\n'.join(aliases) if index == 0 else ''
        source = source[:match.start()] + replacement + source[match.end():]

    candidate_declarations = list(re.finditer(
        r'^\s*wire(?:\s+\[[^]]+\])?\s+minIQSelAll_\d+_\d+_\d+\s*=.*?;', source, re.M | re.S))
    expected_candidates = len(contract['multi_fu_masks']) * RENAME_WIDTH * ISSUE_QUEUES
    if len(candidate_declarations) != expected_candidates:
        raise ValueError(f'expected {expected_candidates} candidate declarations, found {len(candidate_declarations)}')
    anchor = candidate_declarations[-1].end()
    source = source[:anchor] + '\n' + binding + source[anchor:]

    assignment = re.compile(r'^\s*uopSelIQ_(\d+)_(\d+)\s*<=.*?;', re.M | re.S)
    first_assignment = assignment.search(source)
    if first_assignment is None:
        raise ValueError('missing uopSelIQ clock assignments')
    source = source[:first_assignment.start()] + clock_statements + source[first_assignment.start():]
    source, removed = assignment.subn('', source)
    if removed != STATE_BITS:
        raise ValueError(f'removed {removed} uopSelIQ clock assignments, expected {STATE_BITS}')
    if re.search(r'\buopSelIQ_\d+_\d+\s*<=', source):
        raise ValueError('a uopSelIQ RTL write remains after binding')
    return source, random_count


def experiment_inputs(files, dest, compiler):
    matches = [path for path in files if path.name == 'Dispatch.sv']
    if len(matches) != 1:
        raise ValueError('expected one frozen split Dispatch.sv in the RTL file list')
    original = matches[0]
    source = original.read_text()
    contract = inspect(source)
    offsets = input_layout(contract['candidate'])
    dest.mkdir(parents=True, exist_ok=True)
    patched = dest / 'Dispatch.sv'
    families = []
    if LAYOUT == 'queues':
        from xs_dispatch_families import generate
        result, random_count, families = generate(source, contract, offsets, dest)
    else:
        result, random_count = rewrite(source, contract, offsets)
    patched.write_text(result)

    (dest / 'dispatch_manifest.hpp').write_text(render_header(contract, offsets))
    cpp = MODEL / ('dispatch_families.cpp' if families else 'dispatch.cpp')
    obj = dest / 'dispatch.o'
    archive = dest / 'libxs_dispatch.a'
    subprocess.run([compiler, *model_flags(str(compiler)), '-fPIC', '-I', str(dest),
                    '-c', cpp, '-o', obj], check=True)
    archive.unlink(missing_ok=True)
    subprocess.run(['ar', 'rcs', archive, obj], check=True)
    manifest = dict(implementation=IMPLEMENTATION, layout=LAYOUT, families=families, original_sha256=digest(original.read_bytes()),
                    rewritten_sha256=digest(patched.read_bytes()), cpp_sha256=digest(cpp.read_bytes()),
                    header_sha256=digest((dest / 'dispatch_manifest.hpp').read_bytes()),
                    archive_sha256=digest(archive.read_bytes()),
                    state_bits=STATE_BITS, candidate_bits=contract['candidate']['bits'],
                    candidate_periods=contract['candidate']['periods'],
                    candidate_queues=contract['candidate']['queues'],
                    multi_fu_masks=contract['multi_fu_masks'], single_fu_masks=contract['single_fu_masks'],
                    single_queue_map=contract['single_queues'], random_init_assignments=random_count,
                    input_layout=offsets)
    (dest / 'binding.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return [patched if path == original else path for path in files]
