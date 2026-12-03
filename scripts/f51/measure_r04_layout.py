#!/usr/bin/env python3
"""Join frozen R00b execution counts with the R04 model ELF and source layout."""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / 'ptmp/firrtl-ingest'
R00B = WORK / 'F51/rounds/R00b'
R04 = WORK / 'F51/rounds/R04'
SOURCES = re.compile(rb'^  "sources": (\[.*\]),$')
NODE_ROW = re.compile(rb'\{"ordinal":(\d+),"function":"([^"]+)","partition":(\[[^\]]*\])'
                      rb'(?:,"kind":"([^"]+)")?(?:,"event_gate":"([^"]+)")?')
SN = re.compile(r'sn_(\d+)(_chunk\d+)?$')
BATCH = re.compile(r'compute_active_batch_(\d+)(_chunk\d+)?$')
SUBSTEP = re.compile(r'subStep(\d+)$')
METHOD = re.compile(r'(?:GrhSIM|S)_?SimTop::([A-Za-z_]\w*)\(')
TEXT_LINE = re.compile(r'^\s*\[\s*\d+\]\s+\.text\s+PROGBITS\s+([0-9a-f]+)\s+[0-9a-f]+\s+([0-9a-f]+)', re.M)
FUNCTION = re.compile(r'^([0-9a-f]+)\s+\w+\s+F\s+\.text\s+([0-9a-f]+)\s+(.+)$')
NODE_CALL = re.compile(rb'^\s*sn_(\d+)\(')
BATCH_CALL = re.compile(rb'^\s*compute_active_batch_(\d+)\(')
STEP_CALL = re.compile(rb'^\s*subStep(\d+)\(\);')
SOURCE_DEF = re.compile(rb'^[A-Za-z][\w:*&<> ]* (?:GrhSIM|S)_?SimTop::([A-Za-z_]\w*)\(')


def manifest_rows(path):
    sources = None
    nodes = {}
    with path.open('rb') as stream:
        for line in stream:
            if match := SOURCES.match(line):
                sources = json.loads(match[1])
            if line.startswith(b'  "compute_functions": '):
                for match in NODE_ROW.finditer(line):
                    ordinal, function, partition, kind, gate = match.groups()
                    ordinal = int(ordinal)
                    nodes[ordinal] = (function.decode(), tuple(json.loads(partition)),
                                      kind.decode() if kind else 'unclassified', gate is not None)
                break
    if not sources or not nodes or set(nodes) != set(range(len(nodes))):
        raise ValueError(f'incomplete source or schedule list in {path}')
    return sources, nodes


def text_symbols(binary):
    sections = subprocess.check_output(['readelf', '-SW', str(binary)], text=True)
    start, size = (int(x, 16) for x in TEXT_LINE.search(sections).groups())
    raw = subprocess.check_output(['objdump', '-t', '-C', '-j', '.text', str(binary)], text=True)
    symbols = defaultdict(set)
    extents = set()
    for line in raw.splitlines():
        match = FUNCTION.fullmatch(line)
        if not match:
            continue
        address, width = (int(x, 16) for x in match.groups()[:2])
        if not width:
            continue
        if address < start or address + width > start + size:
            raise ValueError(f'symbol exceeds ELF .text in {binary}: {line}')
        extents.add((address, width))
        if method := METHOD.match(match[3]):
            name = method[1]
            if SN.fullmatch(name) or BATCH.fullmatch(name) or SUBSTEP.fullmatch(name):
                symbols[name].add((address, width))
    if any(len(copies) != 1 for copies in symbols.values()):
        raise ValueError(f'multiple linked definitions of measured method in {binary}')
    return size, {name: next(iter(copies)) for name, copies in symbols.items()}, sorted(extents)


def source_layout(root, names, gsim=False):
    units = {}
    batches = defaultdict(set)
    batch_calls = []
    step_calls = []
    step_file = None
    for name in names:
        function = None
        batch = None
        previous = b''
        with (root / name).open('rb') as stream:
            for line in stream:
                first = line[:1]
                if first in (b'v', b'b'):
                    if match := SOURCE_DEF.match(line):
                        function = match[1].decode()
                        batch = BATCH.fullmatch(function)
                        if gsim and function == 'step':
                            step_file = name
                        if SN.fullmatch(function) or batch or SUBSTEP.fullmatch(function):
                            if function in units:
                                raise ValueError(f'{function} has multiple source definitions')
                            units[function] = name
                elif first == b'}':
                    function = None
                    batch = None
                elif first == b' ':
                    if batch and (match := NODE_CALL.match(line)):
                        batches[int(batch[1])].add(int(match[1]))
                    elif function is not None and function.startswith('p_compute'):
                        if match := BATCH_CALL.match(line):
                            guarded = previous.lstrip().startswith(b'if (') and previous.rstrip().endswith(b'{')
                            batch_calls.append((int(match[1]), guarded))
                    elif gsim and function == 'step' and (match := STEP_CALL.match(line)):
                        step_calls.append(int(match[1]))
                previous = line
    return units, batches, batch_calls, step_calls, step_file


def distributions(values, boundaries):
    if not values:
        return None
    ordered = sorted(values)
    ends = (0, *boundaries, None)
    return {
        'count': len(ordered),
        'min': ordered[0],
        **{f'p{percent}': ordered[(len(ordered) * percent + 99) // 100 - 1]
           for percent in (50, 90, 95, 99)},
        'max': ordered[-1],
        'histogram': [
            [low, high, (len(ordered) if high is None else bisect_left(ordered, high)) - bisect_left(ordered, low)]
            for low, high in zip(ends, ends[1:])
        ],
    }


def schedule_distances(addresses, count):
    deltas = [addresses[i + 1] - addresses[i] for i in sorted(addresses) if i + 1 in addresses]
    return {
        'pairs_without_both_entry_symbols': count - 1 - len(deltas),
        'backward_pairs': sum(delta < 0 for delta in deltas),
        'absolute_bytes': distributions(list(map(abs, deltas)), (64, 256, 1024, 4096, 65536, 1048576)),
    }


def group_symbol_parts(symbols, pattern):
    result = defaultdict(dict)
    for name, extent in symbols.items():
        if match := pattern.fullmatch(name):
            result[int(match[1])][name] = extent
    return result


def total_bytes(parts):
    return sum(width for _, width in set(parts.values()))


def single_clock_kinds(nodes, output):
    evidence = output / 'fetch-single-clock-nodes.tsv'
    if not evidence.is_file():
        return {}, None
    with evidence.open() as stream:
        roles = {int(row['node'].removeprefix('sn_')): row['classification']
                 for row in csv.DictReader(stream, delimiter='\t')}
    if roles.keys() != nodes.keys():
        raise ValueError('single-clock source-kind labels and schedule IDs differ')
    return roles, str(evidence.relative_to(ROOT))


def batch_placement(batch_calls, nodes, members, units, node_parts, batch_parts, extents):
    all_ordinal_tus = defaultdict(set)
    for ordinal, parts in node_parts.items():
        all_ordinal_tus[ordinal].update(units[name] for name in parts)
    extents_by_address = [address for address, _ in extents]
    placed = []
    for batch, guarded in sorted(batch_calls):
        ordinals = members[batch]
        dispatch = batch_parts.get(batch, {})
        node_extents = set()
        node_tus = set()
        for ordinal in ordinals:
            node_tus.update(all_ordinal_tus[ordinal])
            node_extents.update(node_parts.get(ordinal, {}).values())
        dispatcher_tus = {units[name] for name in dispatch}
        node_positions = sorted(node_extents)
        if node_positions:
            begin = node_positions[0][0]
            end = node_positions[-1][0] + node_positions[-1][1]
            first = bisect_left(extents_by_address, begin)
            last = bisect_left(extents_by_address, end)
            intervening = sum(extent not in node_extents for extent in extents[first:last])
            adjacent = intervening == 0
            padding = (end - begin - sum(width for _, width in node_positions)) if adjacent else None
        else:
            adjacent = False
            intervening = None
            padding = None
        placed.append({'batch': batch, 'guarded': guarded, 'nodes': len(ordinals),
                       'dispatcher_bytes': total_bytes(dispatch),
                       'dispatcher_tus': sorted(dispatcher_tus), 'member_tus': sorted(node_tus),
                       'members_inlined_in_dispatcher': sum(BATCH.fullmatch(nodes[i][0]) is not None
                                                            for i in ordinals),
                       'members_with_linked_parts': sum(i in node_parts for i in ordinals),
                       'contiguous_member_symbol_run': adjacent,
                       'intervening_other_elf_symbols': intervening, 'alignment_padding_bytes': padding})
    stats = {
        'count': len(placed),
        'all_members_one_tu': sum(len(x['member_tus']) == 1 for x in placed),
        'members_and_dispatcher_one_tu': sum(len(set(x['member_tus'] + x['dispatcher_tus'])) == 1
                                             for x in placed),
        'contiguous_member_symbol_run': sum(x['contiguous_member_symbol_run'] for x in placed),
    }
    return placed, stats


def execution_summary(path, counts_path, nodes, node_parts, members, batch_parts, batch_calls):
    archived = json.loads(counts_path.read_text())
    guest_cycles = archived['guest_cycles']
    rounds = archived['counters']['total_round_count']
    evals = archived['counters']['eval_count']
    with path.open() as stream:
        fires = {int(row['supernode_id']): int(row['fires']) for row in csv.DictReader(stream, delimiter='\t')}
    if not set(fires) <= nodes.keys() or sum(fires.values()) != archived['counters']['compute_batch_exec_count']:
        raise ValueError('R00b counts do not match the archived schedule total')
    by_kind = defaultdict(Counter)
    node_sizes = {ordinal: total_bytes(parts) for ordinal, parts in node_parts.items()}
    # Each guest cycle has two evals, and an eval normally has two Compute
    # rounds. For d selected guest cycles there are at most 2*d evals plus
    # startup evals. Add all rounds above two in any eval to this upper bound.
    one_round_evals = archived['counters']['round1_count']
    startup_evals = evals - 2 * guest_cycles
    excess_rounds = rounds - 2 * evals + one_round_evals
    extra_fires = 2 * startup_evals + excess_rounds
    if startup_evals < 0 or excess_rounds < 0:
        raise ValueError('Invalid R00b eval and round counters')
    for ordinal, count in fires.items():
        size = node_sizes.get(ordinal, 0)
        kind = nodes[ordinal][2]
        by_kind[kind]['ever_fired_nodes'] += 1
        by_kind[kind]['ever_fired_bytes'] += size
        by_kind[kind]['whole_run_fires'] += count
        by_kind[kind]['whole_run_visit_weighted_bytes'] += count * size
        minimum_cycles = max(0, (count - extra_fires + 3) // 4)
        maximum_cycles = min(count, guest_cycles)
        by_kind[kind]['guest_cycles_with_fire_lower_sum'] += minimum_cycles
        by_kind[kind]['guest_cycles_with_fire_upper_sum'] += maximum_cycles
        by_kind[kind]['guest_cycles_times_symbol_bytes_lower_sum'] += minimum_cycles * size
        by_kind[kind]['guest_cycles_times_symbol_bytes_upper_sum'] += maximum_cycles * size

    top = {}
    ordered_ordinals = sorted(fires, key=lambda ordinal: (-fires[ordinal], ordinal))
    overall = sum(fires.values())
    for threshold in (50, 90):
        reached = 0
        footprint = 0
        selected_kinds = Counter()
        for n, ordinal in enumerate(ordered_ordinals, 1):
            reached += fires[ordinal]
            footprint += node_sizes.get(ordinal, 0)
            selected_kinds[nodes[ordinal][2]] += node_sizes.get(ordinal, 0)
            if reached * 100 >= threshold * overall:
                top[threshold] = {'nodes': n, 'bytes': footprint, 'fires': reached, 'bytes_by_kind': selected_kinds,
                                  'last_included_node_fires': fires[ordinal]}
                break

    batch_lower = 0
    batch_upper = 0
    weighted_batch_lower = 0
    weighted_batch_upper = 0
    for batch, guarded in batch_calls:
        # Every fire implies reaching its batch, at most once in a round.
        # A guarded batch may enter without any supernode firing.
        minimum = max((fires.get(ordinal, 0) for ordinal in members[batch]), default=0) if guarded else rounds
        maximum = rounds
        span = total_bytes(batch_parts.get(batch, {}))
        batch_lower += minimum
        batch_upper += maximum
        weighted_batch_lower += minimum * span
        weighted_batch_upper += maximum * span

    return {
        'evidence': [str(path.relative_to(ROOT)), str(counts_path.relative_to(ROOT)),
                     'testcase/xiangshan/difftest/src/test/csrc/emu/emu.cpp'],
        'guest_cycles': guest_cycles,
        'whole_run_compute_rounds': rounds,
        'whole_run_evals': evals,
        'guest_cycle_deduplication_available': False,
        'whole_run_startup_evals': startup_evals,
        'whole_run_extra_rounds_after_second_round': excess_rounds,
        'by_kind': {kind: {**counter, 'visits_per_guest_cycle': counter['whole_run_fires'] / guest_cycles,
                           'visit_weighted_bytes_per_guest_cycle': counter['whole_run_visit_weighted_bytes'] / guest_cycles,
                           'distinct_nodes_per_guest_cycle_bounds': [
                               counter['guest_cycles_with_fire_lower_sum'] / guest_cycles,
                               counter['guest_cycles_with_fire_upper_sum'] / guest_cycles],
                           'distinct_symbol_bytes_per_guest_cycle_bounds': [
                               counter['guest_cycles_times_symbol_bytes_lower_sum'] / guest_cycles,
                               counter['guest_cycles_times_symbol_bytes_upper_sum'] / guest_cycles]}
                    for kind, counter in sorted(by_kind.items())},
        'top_nodes_by_fire_share_percent': top,
        'batch_entries_per_guest_cycle_bounds': [batch_lower / guest_cycles, batch_upper / guest_cycles],
        'batch_entry_weighted_bytes_per_guest_cycle_bounds': [weighted_batch_lower / guest_cycles,
                                                              weighted_batch_upper / guest_cycles],
    }, fires


def grhsim(label, build, output):
    model = build / 'model'
    manifest = model / 'manifest.json'
    binary = build / 'emu/grhsim-compile/emu'
    source_names, nodes = manifest_rows(manifest)
    text_bytes, symbols, extents = text_symbols(binary)
    units, source_batches, batch_calls, _, _ = source_layout(model, source_names)
    node_parts = group_symbol_parts(symbols, SN)
    batch_parts = group_symbol_parts(symbols, BATCH)
    batch_ids = {batch for batch, _ in batch_calls}
    if not set(batch_parts) <= batch_ids or len(batch_calls) != len(batch_ids):
        raise ValueError(f'invalid source dispatcher schedule in {label}')
    members = {batch: set(source_batches.get(batch, set())) for batch in sorted(batch_ids)}
    for ordinal, (function, _, _, _) in nodes.items():
        if batch := BATCH.fullmatch(function):
            members[int(batch[1])].add(ordinal)
    occurrences = Counter(ordinal for members_in_batch in members.values() for ordinal in members_in_batch)
    if set(occurrences) != set(nodes) or set(occurrences.values()) != {1}:
        raise ValueError(f'incomplete or duplicate batch membership in {label}: '
                         f'{len(occurrences)} members for {len(nodes)} schedule IDs')
    addresses = {ordinal: parts[f'sn_{ordinal}'][0] for ordinal, parts in node_parts.items()
                 if f'sn_{ordinal}' in parts}
    placed, placement_stats = batch_placement(batch_calls, nodes, members, units, node_parts, batch_parts, extents)
    inferred_kinds, kind_evidence = single_clock_kinds(nodes, output) if label == 'single-clock' else ({}, None)
    static_bytes = defaultdict(Counter)
    for ordinal, (function, _, manifest_kind, _) in nodes.items():
        kind = inferred_kinds.get(ordinal, manifest_kind)
        static_bytes[kind]['schedule_nodes'] += 1
        static_bytes[kind]['linked_entry_symbols'] += ordinal in addresses
        static_bytes[kind]['bytes'] += total_bytes(node_parts.get(ordinal, {}))
        static_bytes[kind]['source_inlined'] += BATCH.fullmatch(function) is not None
    execution = None
    fires = {}
    if label == 'complete':
        archive = R00B / 'p1/inline-off-guards-on/model/manifest.json'
        _, reference = manifest_rows(archive)
        if reference != nodes:
            raise ValueError('R00b inline-off/guards-on and the R01 frontier schedules differ')
        execution, fires = execution_summary(R00B / 'counting-sn/supernodes.tsv', R00B / 'codex/scheduling.json',
                                             nodes, node_parts, members, batch_parts, batch_calls)
        prior_identity = archive.with_name('generation-identity.json')
        frontier_identity = manifest.with_name('generation-identity.json')
        generated_sha = json.loads(frontier_identity.read_text())['generated']['sha256']
        if json.loads(prior_identity.read_text())['generated']['sha256'] != generated_sha:
            raise ValueError('R00b inline-off/guards-on and R01 have different generated-file digests')
        execution['verified_identical_generated_tree_sha256'] = generated_sha
        execution['evidence'].extend(str(path.relative_to(ROOT)) for path in (archive, prior_identity, frontier_identity))
    with (output / f'layout-{label}-nodes.tsv').open('w', newline='') as stream:
        rows = csv.writer(stream, delimiter='\t', lineterminator='\n')
        rows.writerow(('ordinal', 'partition', 'kind', 'batch', 'entry_addr', 'full_symbol_bytes', 'tu', 'r00b_fires'))
        batch_for = {ordinal: batch for batch, ordinals in members.items() for ordinal in ordinals}
        for ordinal, (function, partition, manifest_kind, _) in nodes.items():
            kind = inferred_kinds.get(ordinal, manifest_kind)
            parts = node_parts.get(ordinal, {})
            rows.writerow((ordinal, '/'.join(partition), kind, batch_for[ordinal],
                           hex(addresses[ordinal]) if ordinal in addresses else '', total_bytes(parts),
                           units.get(function, ''), fires.get(ordinal, 0) if execution is not None else ''))
    with (output / f'layout-{label}-symbols.tsv').open('w', newline='') as stream:
        rows = csv.writer(stream, delimiter='\t', lineterminator='\n')
        rows.writerow(('address', 'size', 'name', 'tu'))
        for name, (address, width) in sorted(symbols.items(), key=lambda x: x[1]):
            rows.writerow((hex(address), width, name, units.get(name, '')))
    return {
        'binary': str(binary.relative_to(ROOT)), 'manifest': str(manifest.relative_to(ROOT)), 'text_bytes': text_bytes,
        'static_nodes_by_kind': static_bytes,
        'source_kind_evidence': kind_evidence,
        'static_batch_symbols': {'named_batches': len(batch_calls), 'linked_bodies': len(batch_parts),
                                 'unguarded_batch_ids': sorted(batch for batch, guarded in batch_calls if not guarded),
                                 'bytes': sum(map(total_bytes, batch_parts.values()))},
        'schedule_distance': schedule_distances(addresses, len(nodes)), 'batch_placement': placement_stats,
        'batches': placed, 'execution': execution,
    }, nodes, members


def gsim(build, output):
    binary = build / 'gsim-compile/emu'
    model = build / 'gsim-compile/model'
    text_bytes, symbols, _ = text_symbols(binary)
    steps = {int(SUBSTEP.fullmatch(name)[1]): (name, address, size) for name, (address, size) in symbols.items()}
    units, _, _, step_calls, step_file = source_layout(model, sorted(path.name for path in model.glob('SimTop*.cpp')),
                                                        gsim=True)
    if step_calls != sorted(steps):
        raise ValueError('GSIM source step() and ELF subStep symbols disagree')
    graph_statistics = model / 'SimTop_supernode_stats.json'
    statistics = json.loads(graph_statistics.read_text())
    with (output / 'layout-gsim-symbols.tsv').open('w', newline='') as stream:
        rows = csv.writer(stream, delimiter='\t', lineterminator='\n')
        rows.writerow(('address', 'size', 'name', 'tu'))
        for name, address, size in steps.values():
            rows.writerow((hex(address), size, name, units[name]))
    return {
        'binary': str(binary.relative_to(ROOT)), 'text_bytes': text_bytes,
        'substep_count_per_step': len(steps), 'substep_tus': len({units[name] for name, _, _ in steps.values()}),
        'substep_symbol_bytes_per_step': sum(size for _, _, size in steps.values()),
        'substep_size_bytes': distributions([size for _, _, size in steps.values()], (1024, 16384, 65536, 262144)),
        'substep_schedule_distance': schedule_distances({index: value[1] for index, value in steps.items()}, len(steps)),
        'source_step_definition': str((model / step_file).relative_to(ROOT)),
        'graph_statistics': str(graph_statistics.relative_to(ROOT)),
        'graph_supernodes': statistics['supernodes'],
        'graph_always_active_supernodes': statistics['always_active_supernodes'],
        'supernodes_inlined_in_substep': True,
    }


def write_report(output, results):
    complete = results['complete']
    single = results['single_clock']
    gsim_data = results['gsim']
    execution = complete['execution']
    kinds = ('combination', 'write', 'call')
    kinds_dynamic = execution['by_kind']

    def detail(data, key, categories, divisor=1):
        return ' / '.join(f'{data[category][key] / divisor:,.3f}' for category in categories)

    def static_nodes(data):
        items = data['static_nodes_by_kind'].values()
        return f"{sum(item['linked_entry_symbols'] for item in items):,} 个，{sum(item['bytes'] for item in items) / 1e6:.3f} MB"

    def batch_span(data):
        entry = data['static_batch_symbols']
        return f"{entry['named_batches']} 个，{entry['bytes'] / 1e6:.3f} MB"

    def bounds(values, divisor=1, digits=2):
        return '–'.join(f'{value / divisor:,.{digits}f}' for value in values)

    def hot(threshold):
        data = execution['top_nodes_by_fire_share_percent'][threshold]
        return f"{data['nodes']:,} 个，{data['bytes'] / 1e6:.3f} MB"

    def sum_bounds(key):
        return [sum(item[key][i] for item in kinds_dynamic.values()) for i in range(2)]

    def distances(model):
        distances = model['absolute_bytes']
        return ' / '.join(f'{distances[key]:,}' for key in ('p50', 'p90', 'p99', 'max'))

    def fractions(data, key):
        entry = data['batch_placement']
        return f"{entry[key]}/{entry['count']}"

    single_static = single['static_nodes_by_kind']
    single_split = detail(single_static, 'bytes', (*kinds, 'write_and_call'), 1e6) if single['source_kind_evidence'] else '—'
    source_split = ("单周期的写、调用和混合分类来自生成源码的操作注释，62 个内联超节点的字节计入批次。"
                    " [单周期标签](fetch-single-clock-nodes.tsv)" if single['source_kind_evidence'] else
                    "单周期有 62 个内联超节点；分类标签未生成。 [符号汇总](layout.json)")
    gsim_sizes = gsim_data['substep_size_bytes']
    gsim_range = ' / '.join(f'{gsim_sizes[key]:,}' for key in ('min', 'p50', 'p90', 'max'))
    gsim_batches = gsim_data['substep_count_per_step']
    gsim_span = gsim_data['substep_symbol_bytes_per_step'] / 1e6
    models = '完整前沿 R01 | 单周期前沿 | GSIM'
    rows = [
        '## 4. 每模拟周期触及的代码量',
        '',
        f'| 指标 | {models} |',
        '| --- | ---: | ---: | ---: |',
        f"| `.text` 大小（MB） | {complete['text_bytes'] / 1e6:.3f} | {single['text_bytes'] / 1e6:.3f} | {gsim_data['text_bytes'] / 1e6:.3f} |",
        f"| 独立超节点符号数及总字节 | {static_nodes(complete)} | {static_nodes(single)} | {gsim_data['graph_supernodes']:,} 个超节点内联于 subStep |",
        f"| 超节点符号大小，组合 / 写 / 调用 / 混合（MB） | {detail(complete['static_nodes_by_kind'], 'bytes', kinds, 1e6)} / — | {single_split} | — |",
        f"| 每周期执行次数，组合 / 写 / 调用 | {detail(kinds_dynamic, 'visits_per_guest_cycle', kinds)} | 未测 | 未测 |",
        f"| 每周期执行次数加权符号长度，组合 / 写 / 调用（MB） | {detail(kinds_dynamic, 'visit_weighted_bytes_per_guest_cycle', kinds, 1e6)} | 未测 | 未测 |",
        f"| 每周期去重节点数 / 符号长度（MB） | {bounds(sum_bounds('distinct_nodes_per_guest_cycle_bounds'))} / {bounds(sum_bounds('distinct_symbol_bytes_per_guest_cycle_bounds'), 1e6, 3)}，上下界 | 未测 | 未测 |",
        f"| 覆盖 50% / 90% 执行次数的节点数及字节 | {hot(50)} / {hot(90)} | 未测 | 未测 |",
        f"| 批次符号数及总字节 | {batch_span(complete)} | {batch_span(single)} | {gsim_batches} 个 subStep，{gsim_span:.3f} MB |",
        f"| 每周期进入批次数 / 进入次数加权字节（MB） | {bounds(execution['batch_entries_per_guest_cycle_bounds'])} / {bounds(execution['batch_entry_weighted_bytes_per_guest_cycle_bounds'], 1e6)}，上下界 | 未测 | 每步 {gsim_batches} 次 / {gsim_span:.3f} |",
        '',
        f"R00b 累计计数含启动，按 {execution['guest_cycles']:,} 个来宾周期归一化，生成文件树摘要与 R01 相同。"
        "符号长度含分块。去重区间按每节点每轮至多执行一次、每来宾周期两次求值，以及超出每次求值两轮的总轮数和启动轮数计算。"
        "受守卫批次区间来自组内最大执行次数至总轮数。R03 批次成员与超节点编号相同，门控移到批次及活动字，未测它的逐节点或逐批次次数。"
        " [ELF、源文件与计算](layout.json) · [R00b 逐节点计数](../../R00b/counting-sn/supernodes.tsv) · [R03 屏蔽机制](../../R02/wolvrix.patch)",
        f"{source_split} GSIM 的 subStep 符号最小 / P50 / P90 / 最大为 {gsim_range} 字节。"
        " [GSIM 生成代码](../../../../F49/gsim/gsim-compile/model/SimTop329.cpp) · [分图统计](../../../../F49/gsim/gsim-compile/model/SimTop_supernode_stats.json)",
        '',
        '## 6. 代码布局',
        '',
        f'| 指标 | {models} |',
        '| --- | ---: | ---: | ---: |',
        f"| 相邻编号入口绝对地址差 P50 / P90 / P99 / 最大（字节） | {distances(complete['schedule_distance'])} | {distances(single['schedule_distance'])} | {distances(gsim_data['substep_schedule_distance'])}（subStep） |",
        f"| 可比相邻对 / 地址回退 | {complete['schedule_distance']['absolute_bytes']['count']:,} / {complete['schedule_distance']['backward_pairs']:,} | {single['schedule_distance']['absolute_bytes']['count']:,} / {single['schedule_distance']['backward_pairs']:,} | {gsim_data['substep_schedule_distance']['absolute_bytes']['count']:,} / {gsim_data['substep_schedule_distance']['backward_pairs']:,}（subStep） |",
        f"| 批次成员及调度函数同翻译单元 | {fractions(complete, 'members_and_dispatcher_one_tu')} | {fractions(single, 'members_and_dispatcher_one_tu')} | 各 subStep 内联其成员，分布在 {gsim_data['substep_tus']} 个翻译单元 |",
        f"| 批次成员符号连续（允许对齐） | {fractions(complete, 'contiguous_member_symbol_run')} | {fractions(single, 'contiguous_member_symbol_run')} | 无独立成员符号 |",
        '',
        f"按调度编号 K 与 K+1 静态比较，单周期有 {single['schedule_distance']['pairs_without_both_entry_symbols']} 对含内联节点。"
        "连续指成员符号之间只有对齐空隙或同批符号。"
        " [直方图、翻译单元及批次明细](layout.json) · [完整 ELF 符号](layout-complete-symbols.tsv)"
        " · [单周期 ELF 符号](layout-single-clock-symbols.tsv) · [GSIM ELF 符号](layout-gsim-symbols.tsv)",
    ]
    (output / 'layout-report.md').write_text('\n'.join(rows) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to(R04):
        raise ValueError('layout output must be inside R04')
    output.mkdir(parents=True, exist_ok=True)
    complete, complete_nodes, complete_members = grhsim('complete', WORK / 'F51/frontier/complete', output)
    candidate, candidate_nodes, candidate_members = grhsim('gate', WORK / 'F51/candidate/gate', output)
    single, _, _ = grhsim('single-clock', WORK / 'F49/frontier/single-clock', output)
    reference = gsim(WORK / 'F49/gsim', output)
    result = {
        'complete': complete, 'single_clock': single, 'gsim': reference, 'gate': candidate,
        'candidate_has_same_ordinal_function_partition_kind_and_gated_status': candidate_nodes == complete_nodes,
        'candidate_has_same_batch_memberships': candidate_members == complete_members,
        'candidate_dynamic_counts_measured': False,
        'candidate_dispatch_change_evidence': 'ptmp/firrtl-ingest/F51/rounds/R02/wolvrix.patch',
    }
    (output / 'layout.json').write_text(json.dumps(result, indent=2) + '\n')
    write_report(output, result)


if __name__ == '__main__':
    main()
