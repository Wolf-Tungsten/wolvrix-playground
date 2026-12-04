#!/usr/bin/env python3
"""Normalize R09b-purpose bytes by graph counts and compare retained capacities."""

import argparse
import csv
import json
import re
import subprocess
from collections import Counter, defaultdict

from measure_r04_layout import text_symbols
from measure_r09_activation import DIRTY, FULL_MASK, FULL_WORD, FUNCTION
from measure_r09_attribution import WIDE_MEMBER, scan_source
from measure_r09b_complete import CAL_UNITS, checked_calibration
from measure_r09b_inventory import COMPLETE_MODEL, GSIM_MODEL, HISTORICAL, OUTPUT
from measure_r09b_reconcile import difference
from measure_static_lines import line_ranges

ROUNDS = HISTORICAL.parent
C64 = ROUNDS / 'G04/gen/merged/model'
C128 = ROUNDS / 'R08/macro-off/c128/model'
COMPARE = re.compile(
    rb'^(?:[A-Za-z_]\w*[.>])*\w+(?:publication_changed|boundary_changed)_t\d+\s*\|?='
)
BOUNDARY_REF = re.compile(rb'\bcompute_boundary_value\.(\w+)')
WIDTH = re.compile(rb'_BitInt\((\d+)\)|(?:uint|int)(\d+)_t')
ANNOTATED_FIELD = re.compile(rb'\b(\w+);\s*/\* value v\d+\b')
GSIM_FINAL = re.compile(rb'\[replication\].*?remove \d+ nodes \(\d+ -> (\d+)\)')
ARRAY_WRITE_NOTE = re.compile(rb'grhsim\.(?:registerWriteArray(?:Mask)?Port|memoryWritePort)\b')
ARRAY_MEMBER = re.compile(rb'committed_state_value\.(\w+)')


def read(path):
    return json.loads(path.read_bytes())


def storage_widths(model):
    widths = {}
    in_boundary = False
    with (model / 'grhsim_SimTop.hpp').open('rb') as stream:
        for raw in stream:
            if raw.startswith(b'    struct compute_boundary_valueType {'):
                in_boundary = True
            if raw.startswith(b'    compute_boundary_valueType compute_boundary_value'):
                break
            if not in_boundary or not (field := ANNOTATED_FIELD.search(raw)):
                continue
            typ = raw[:field.start(1)].strip()
            width = WIDTH.search(typ)
            if width:
                widths[field[1]] = int(width[1] or width[2])
            elif typ == b'bool':
                widths[field[1]] = 1
    return widths


def publications(model):
    widths = storage_widths(model)
    compare_sites = Counter()
    source_values = set()
    target_bytes = defaultdict(int)
    site_ors = Counter()
    paths = sorted(model.glob('grhsim_SimTop_tu*.cpp'))
    command = [
        'rg', '-n', '--no-filename', r'^void GrhSIM_SimTop::|boundary_changed|publication_changed',
        *map(str, paths),
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        current = None
        for raw in process.stdout:
            raw = raw.partition(b':')[2]
            if raw.startswith(b'void '):
                function = FUNCTION.match(raw)
                current = int(function[2]) if function else None
                continue
            if current is None or not (dirty := DIRTY.search(raw)):
                continue
            code = raw.partition(b'/*')[0].strip()
            if COMPARE.match(code) and b' != ' in code:
                member = BOUNDARY_REF.search(code)
                if member:
                    key = member[1]
                    source_values.add(key)
                    compare_sites[widths.get(key, 0)] += 1
                else:
                    compare_sites['unmatched'] += 1
            if b'|=' not in code or not (mask := FULL_MASK.search(code)):
                continue
            word = FULL_WORD.search(code)
            if word:
                index = int(word[1])
                site_ors['global'] += 1
            elif b'compute_active_flags' in code:
                index = current // 8
                site_ors['local'] += 1
            else:
                continue
            target_bytes[current, dirty[1], index] |= int(mask[1])
        if process.wait() != 0:
            raise RuntimeError(f'could not scan publication source from {model}')
    histogram = Counter(widths.get(member, 0) for member in source_values)
    groups = {(owner, dirty) for owner, dirty, _ in target_bytes}
    aligned_words = {(owner, dirty, index // 8) for owner, dirty, index in target_bytes}
    return {
        'compares_by_cpp_storage_width': {str(key): n for key, n in compare_sites.items()},
        'distinct_compared_values_by_cpp_storage_width': dict(sorted(histogram.items())),
        'distinct_compared_values': len(source_values),
        'compared_64bit_chunks_upper_proxy': sum(
            count * ((width + 63) // 64) for width, count in histogram.items()
        ),
        'publication_groups_with_bitmap_updates': len(groups),
        'bitmap_or_source_sites': dict(site_ors),
        'target_byte_masks': len(target_bytes),
        'target_aligned_64bit_words': len(aligned_words),
        'reader_bits_after_grouping': sum(mask.bit_count() for mask in target_bytes.values()),
    }


def capacity_stats(model, partition):
    activation = read(model / 'activation-stats.json')
    nba = read(model / 'nba-stats.json')
    return {
        **partition,
        'published_values': activation['value_change_sources'],
        'compute_value_to_reader_incidences': activation['compute_compute_change_activation_edges'],
        'publication_aggregation_groups': nba['publication_aggregation_groups'],
        'publication_aggregation_compare_sites': nba['publication_aggregation_sites'],
        **publications(model),
    }


def denominators():
    manifest = read(COMPLETE_MODEL / 'manifest.json')
    activation = read(COMPLETE_MODEL / 'activation-stats.json')
    gsim = read(GSIM_MODEL / 'SimTop_supernode_stats.json')
    registries = read(ROUNDS / 'R14/codex/census-fold.json')
    gsim_census = read(ROUNDS / 'R14/codex/census-gsim.json')
    gsim_roles = read(HISTORICAL / 'gsim-attribution.json')['active_source_lines_by_role']
    counts = Counter(row['kind'] for row in manifest['compute_functions'])
    combo_ops = sum(
        len(row['operation_symbols']) for row in manifest['compute_functions']
        if row['kind'] == 'combination'
    )
    gsim_log = (GSIM_MODEL.parent / 'gsim-gen-cpp.log').read_bytes()
    gsim_node_count = int(GSIM_FINAL.search(gsim_log)[1])
    gsim_comb_proxy = sum(
        count for kind, count in gsim['enode_op_types'].items()
        if kind not in {
            'OP_INT', 'OP_INVALID', 'OP_INDEX', 'OP_INDEX_INT', 'OP_READ_MEM', 'OP_WRITE_MEM',
            'OP_INFER_MEM', 'OP_EXIT', 'OP_ASSERT', 'OP_EXT_FUNC', 'OP_PRINTF', 'OP_RESET',
        }
    )
    return {
        'a': {'label': '组合节点', 'count': [combo_ops, gsim_comb_proxy],
              'method': 'R14 combination partition members including copies and local state reads. '
                        'GSIM unique primitive expression nodes excluding constants, indices, '
                        'explicit memory ops, resets and external calls. Counts are graph-level proxies.'},
        'b': {'label': '发布值', 'count': [activation['value_change_sources'],
                                        gsim['boundary_active_source_nodes']],
              'method': 'R14 change-publication ValueIds, including some inputs. GSIM distinct active '
                        'source nodes with at least one outside reader, including state sources. '
                        'The denominators count topology, and R09b b can include some other work.'},
        'c': {'label': '寄存器提交', 'count': [registries['scalar_writes'],
                                           gsim_census['scalar']['paired_current_next_states']],
              'method': 'Full compiled scalar write-port units, including latches. GSIM paired scalar '
                        'states once each (some commits are not direct copy statements).'},
        'f': {'label': '数组写口', 'count': [registries['array_writes'], gsim_roles['memory_write']],
              'method': 'R14 indexed, masked and whole-array logical ports. GSIM emitted array '
                        'write sites as classified in R09b. Array read sites are separate.'},
        'g': {'label': '调用点', 'count': [manifest['effect_guards']['call_sites'], gsim_roles['call']],
              'method': 'R14 generated effect call sites. GSIM active classified call lines.'},
        'h_frame': {'label': '超节点入口', 'count': [sum(counts.values()), gsim['supernodes']],
                    'method': 'Logical scheduled supernodes. Only linked frame overhead is measured. '
                              'GSIM multiplexes its logical supernodes within the linked subSteps.'},
        'extra': {'full_compute_supernodes_by_kind': counts, 'gsim_graph_total_nodes': gsim_node_count,
                  'gsim_enode_ops': gsim['enode_op_types'],
                  'gsim_publication_sources_by_node_type': gsim['boundary_activation_source_nodes_by_node_type']},
    }


def array_write_split():
    """Subdivide the current f byte total using current f-tagged DWARF ranges."""
    manifest = read(COMPLETE_MODEL / 'manifest.json')
    kinds = {row['ordinal']: row['kind'] for row in manifest['compute_functions']}
    wide = set()
    arrays = set()
    with (COMPLETE_MODEL / 'grhsim_SimTop.hpp').open('rb') as stream:
        for raw in stream:
            if b'_BitInt(' in raw or b'__int128' in raw:
                wide.update(WIDE_MEMBER.findall(raw))
            if b'std::array<' in raw and b'grh.registerDecl' in raw:
                arrays.add(raw.split(b';', 1)[0].split()[-1])

    def is_array_store(code):
        lhs, equals, _ = code.partition(b' = ')
        return bool(equals and (field := ARRAY_MEMBER.search(lhs)) and field[1] in arrays)

    def classify_line(raw):
        code, _, note = raw.partition(b' /*')
        return bool(ARRAY_WRITE_NOTE.search(note) or is_array_store(code))

    by_kind = defaultdict(Counter)
    for unit in CAL_UNITS:
        source, debug, _ = checked_calibration(unit)
        _, roles = scan_source(source, kinds, wide, keep_lines=True, folded_writes=True)
        memory_lines = {line: name for line, (name, role) in roles.items() if role == 'mem'}
        writes = set()
        with source.open('rb') as stream:
            for line, raw in enumerate(stream, 1):
                if line in memory_lines and classify_line(raw):
                    writes.add(line)
        _, symbols, _ = text_symbols(debug)
        extents = sorted((start, start + width, symbol)
                         for symbol, (start, width) in symbols.items())
        index = 0
        for left, right, filename, line in line_ranges(debug):
            if filename != source.name or line not in memory_lines:
                continue
            while index < len(extents) and extents[index][1] <= left:
                index += 1
            current = index
            while current < len(extents) and extents[current][0] < right:
                start, stop, symbol = extents[current]
                width = min(right, stop) - max(left, start)
                if symbol == memory_lines[line] and (match := re.match(r'sn_(\d+)', symbol)):
                    kind = kinds[int(match[1])]
                    by_kind[kind]['write' if line in writes else 'read'] += width
                current += 1

    symbol_bytes = Counter()
    with (OUTPUT / 'complete-symbol-attribution.tsv').open(newline='') as stream:
        for row in csv.DictReader(stream, delimiter='\t'):
            symbol_bytes[row['kind']] += float(row['f'])
    fractions = {kind: roles['write'] / roles.total() for kind, roles in by_kind.items()}
    estimated = sum(value * fractions.get(kind, float(kind == 'write'))
                    for kind, value in symbol_bytes.items())
    return estimated, {
        'dwarf_slice_bytes_by_kind': dict(by_kind),
        'standalone_f_bytes_by_kind': dict(symbol_bytes),
        'estimated_standalone_array_write_bytes': estimated,
        'method': 'Take the write share of f-tagged calibrated DWARF ranges per supernode kind. '
                  'A write has an array write annotation or assigns to a committed array. '
                  'Unsampled writer kinds use all f as writes and unsampled nonwriter kinds use zero.',
    }


def normalize(counts, r09b):
    rows = {row['key']: row for row in r09b['rows']}
    gsim_roles = read(OUTPUT / 'gsim-attribution.json')['substep_bytes_by_role']
    full = read(OUTPUT / 'complete-attribution.json')
    ids = ('a', 'b', 'c', 'f', 'g', 'h_frame')
    keys = (
        'full_count', 'gsim_count', 'full_bytes_per_unit', 'gsim_bytes_per_unit',
        'quantity_bytes', 'unit_price_bytes',
    )
    result = {}
    for key in ids:
        nfull, ngsim = counts[key]['count']
        fbytes, gbytes = (rows[key][side] for side in ('full_bytes', 'gsim_bytes'))
        method = counts[key]['method']
        if key == 'f':
            gbytes = gsim_roles['memory_write']
            estimate, array_attribution = array_write_split()
            mem_bytes = full['supernode_bytes_by_r09_role']['mem']
            batch_f = full['batch_bytes_by_role']['inlined_f']
            fbytes = estimate * (mem_bytes + batch_f) / mem_bytes
            array_attribution['batch_f_bytes_using_standalone_mix'] = fbytes - estimate
            method += ' DWARF read/write split is projected within f and inherited by inlined f.'
        result[key] = {'full_bytes': fbytes, 'gsim_bytes': gbytes,
                       **dict(zip(keys, difference(fbytes, gbytes, nfull, ngsim))), 'method': method}
        if key == 'f':
            result[key]['array_attribution'] = array_attribution
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prices-only', action='store_true')
    args = parser.parse_args()
    out = OUTPUT / 'normalization.json'
    if args.prices_only:
        report = read(out)
        report['prices'] = normalize(report['denominators'], read(OUTPUT / 'reconciliation.json'))
    else:
        report = {
            'method': 'Dirty-flag source forms in linked model Compute body sources. Compare widths '
                      'are C++ storage widths, and bitmap masks deduplicate identical source '
                      'supernode, dirty flag, and target byte, merging local and global masks.',
            'denominators': denominators(),
            'current': capacity_stats(COMPLETE_MODEL, {}),
            'capacities': {},
        }
        for capacity in (16, 32, 64, 128, 256):
            prior = 'R06' if capacity < 64 else 'R08'
            partition = read(ROUNDS / prior / f'codex/partition-c{capacity}.json')
            if capacity == 64:
                partition = capacity_stats(C64, partition)
            if capacity == 128:
                partition = capacity_stats(C128, partition)
            report['capacities'][capacity] = partition
    OUTPUT.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(out)


if __name__ == '__main__':
    main()
