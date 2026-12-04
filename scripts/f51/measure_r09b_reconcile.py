#!/usr/bin/env python3
"""Close the whole ELF comparison and decompose each difference by denominator."""

import csv
import json
from collections import Counter
from measure_r09_attribution import ROLE_CLASS
from measure_r09b_inventory import HISTORICAL, OUTPUT, WORK

R09 = WORK / 'F51/rounds/R09'


def load(path):
    return json.loads(path.read_bytes())


def difference(full, gsim, nf, ng):
    if (not nf and full) or (not ng and gsim):
        raise ValueError(f'positive byte count without denominator: {(full, gsim, nf, ng)}')
    uf = full / nf if nf else gsim / ng if ng else 0
    ug = gsim / ng if ng else uf
    quantity = (nf - ng) * (uf + ug) / 2
    unit_price = (uf - ug) * (nf + ng) / 2
    if abs(quantity + unit_price - (full - gsim)) > 1e-6:
        raise ValueError('quantity and unit-price terms do not close')
    return (nf, ng, uf if nf else None, ug if ng else None, quantity, unit_price)


def sources():
    terms = Counter()
    for name, (kind, roles) in load(R09 / 'attribution-source.json')['rows'].items():
        if kind != 'batch':
            terms.update(roles)
    return terms


def row_prefix(b, g, category, fallback=0):
    return b.get(category, fallback), g.get(category, fallback)


def reconcile():
    inventory = load(OUTPUT / 'inventory.json')
    complete = load(OUTPUT / 'complete-attribution.json')
    gsim = load(OUTPUT / 'gsim-attribution.json')
    event = load(OUTPUT / 'event-direct.json')
    scale = load(OUTPUT / 'scale.json')
    ports = load(OUTPUT / 'storage.json')['full_source_port_ids']
    fb, gb = inventory['complete']['bytes'], inventory['gsim']['bytes']
    fc, gc = inventory['complete']['symbol_extents'], inventory['gsim']['symbol_extents']
    if gsim['substep_text_bytes'] != gb['substep'] or gsim['whole_text_bytes'] != inventory['gsim']['text_bytes']:
        raise ValueError('GSIM attribution and inventory are from different ELFs')
    full = Counter()
    for role, size in complete['supernode_bytes_by_r09_role'].items():
        full[ROLE_CLASS[role]] += size
    batch = complete['batch_bytes_by_role']
    for category in 'abcdefghi':
        full[category] += batch.get(f'inlined_{category}', 0)
    full['i'] += batch['other']
    full['h'] += batch['dispatch'] + fb['schedule_helpers']
    full['d'] += batch['event'] + fb['event_helpers']
    gs = Counter(gsim['substep_bytes_by_category'])
    gs['h'] += gb['schedule_helpers']
    full['g'] += fb['generated_task_helpers']
    gs['g'] += gb['generated_task_helpers']

    term_f = Counter(complete['source_terms_by_role']) if 'source_terms_by_role' in complete else sources()
    term_g = Counter(gsim['active_source_lines_by_role'])
    source_f = scale['complete_model']['source_sites']
    r09_act = load(R09 / 'activation.json')
    fb_frame = sum(rows.get('frame', 0) for rows in complete['complete_machine']['bytes'].values())
    gb_frame = sum(rows.get('frame', 0) for rows in complete['gsim_machine']['bytes'].values())
    # Scheduler prefetch has its own ELF symbol in builds starting with R10.
    full['h'] += fb.get('other_model', 0)
    full['h'] -= fb_frame
    gs['h'] -= gb_frame
    helpers_event = complete['complete_machine']['bytes']['schedule_helpers']['event_direct']
    full['h'] -= helpers_event
    full['d'] += helpers_event

    event_bytes = batch['event'] + fb['event_helpers'] + helpers_event
    full['d'] -= event_bytes
    norm = scale.get('normalization', {})
    rf = ports['registerWritePort'] + ports['latchWritePort']
    rg = term_g['state_store']
    mf = sum(ports.get(key, 0) for key in ('registerReadArrayPort', 'registerWriteArrayPort', 'memoryReadPort', 'memoryWritePort'))
    mg = term_g['memory_read'] + term_g['memory_write']
    rows = []

    def add(key, label, unit, full_bytes, gsim_bytes, nf, ng):
        rows.append({
            'key': key, 'category': label, 'denominator': unit, 'full_bytes': full_bytes, 'gsim_bytes': gsim_bytes,
            'difference_bytes': full_bytes - gsim_bytes,
            **dict(zip(('full_count', 'gsim_count', 'full_bytes_per_unit', 'gsim_bytes_per_unit',
                        'quantity_bytes', 'unit_price_bytes'), difference(full_bytes, gsim_bytes, nf, ng))),
        })

    add('a', 'a 组合运算与搬运', '运算/搬运源语句', full['a'], gs['a'], term_f['pc'], term_g['logic'])
    full_publications = term_f['pubcmp'] if OUTPUT != HISTORICAL else r09_act['grhsim_combination_publications']['publication_groups']
    add('b', 'b 比较、发布与下游激活', '组合发布组/比较站点', full['b'], gs['b'],
        *norm.get('combination_publication_sites', (full_publications, term_g['compare'])))
    add('c', 'c 状态提交与读者激活', '标量寄存器或锁存写端口/提交站点', full['c'], gs['c'], rf, rg)
    add('d_gate', 'd 事件门及保留阻塞位', '超节点分派站点', event_bytes, 0, complete['batch_source_supernode_calls'], 0)
    add('d_guard', 'd 写使能及调用条件', '写入/调用守卫源语句', full['d'], gs['d'],
        term_f['writegate'], term_g['guard_write'] + term_g['guard_call'] + term_g['guard_reset'])
    add('e', 'e 宽值运算', '宽值源语句', full['e'], gs['e'], term_f['wide'], term_g['wide'])
    add('f', 'f 存储器和降级数组', '数组读写端口/站点', full['f'], gs['f'], mf, mg)
    add('g', 'g 调用与参数准备', '调用源站点', full['g'], gs['g'],
        *norm.get('call_sites', (source_f['call_and_system_task_ops'], term_g['call'])))
    add('h_frame', 'h 函数入口和尾声', '链接函数符号', fb_frame, gb_frame,
        fc['sn'] + fc['batch'] + fc['schedule_helpers'], gc['substep'] + gc['schedule_helpers'])
    add('h_sched', 'h 活动分派及辅助调度', '调度入口符号', full['h'], gs['h'],
        fc['batch'] + fc['schedule_helpers'], gc['substep'] + gc['schedule_helpers'])
    for name, label in (('checkpoint', '逐字段检查点'), ('constant_helpers', '常量辅助函数'),
                        ('init_reset', '初始化和复位'), ('io_helpers', 'I/O 和波形计数辅助函数'),
                        ('alignment', '符号间填充'), ('difftest', 'difftest'), ('dpi_glue', 'DPI 胶水'),
                        ('testbench', '测试框架'), ('common_library', '库、启动和适配器')):
        fbytes, gbytes = row_prefix(fb, gb, name)
        nf, ng = row_prefix(fc, gc, name)
        if name == 'common_library':
            fbytes += fb['simulator_adapter']
            gbytes += gb['simulator_adapter']
            nf += fc['simulator_adapter']
            ng += gc['simulator_adapter']
        elif name == 'io_helpers':
            fbytes += fb['waveform_profile']
            nf += fc['waveform_profile']
        elif name == 'init_reset':
            nf = ng = 1
        elif name == 'alignment':
            nf, ng = sum(fc.values()), sum(gc.values())
        add('i_' + name, 'i ' + label, '模型' if name == 'init_reset' else '符号', fbytes, gbytes, nf, ng)
    add('i_unresolved', 'i 函数内未归属', '模型', full['i'], gs['i'], 1, 1)

    columns = ('full_bytes', 'gsim_bytes', 'difference_bytes', 'quantity_bytes', 'unit_price_bytes')
    sums = {key: sum(row[key] for row in rows) for key in columns}
    for label, key in (('complete', 'full_bytes'), ('gsim', 'gsim_bytes')):
        if abs(sums[key] - inventory[label]['text_bytes']) > 0.001:
            raise ValueError(f'{label} attribution does not close to ELF .text: {sums[key]}')
        sums[key] = inventory[label]['text_bytes']
    sums['difference_bytes'] = sums['full_bytes'] - sums['gsim_bytes']
    runtime = ('i_difftest', 'i_dpi_glue', 'i_testbench', 'i_common_library')
    runtime_totals = {key: sum(row[key] for row in rows if row['key'] in runtime) for key in columns[:3]}
    result = {
        'rows': rows, 'totals': sums, 'nonmodel_runtime': runtime_totals,
        'full_direct_bitmap_bytes': sum(x['instruction_bytes'] for x in event['direct_access_totals'].values()),
        'notes': [
            'Symmetric decomposition: quantity=(N_full-N_gsim)*(P_full+P_gsim)/2, '
            'price=(P_full-P_gsim)*(N_full+N_gsim)/2.',
            'An absent unit uses the available price as the counterfactual, so an entire absent category falls under quantity.',
            'Counts represent emitted source sites or linked symbols as labeled. No inference of equivalent machine instructions per IR operation is implied.',
            'The alignment row uses all symbol extents as its denominator, including those in other rows.',
            'The total mixes quantities of different units and is an arithmetic sum of the row terms.',
        ],
    }
    if OUTPUT != HISTORICAL:
        historical = {row['key']: row['full_bytes'] for row in load(HISTORICAL / 'reconciliation.json')['rows']}
        for row in rows:
            row['r09b_full_bytes'] = historical[row['key']]
            row['since_r09b_bytes'] = row['full_bytes'] - historical[row['key']]
    return result


def main():
    result = reconcile()
    (OUTPUT / 'reconciliation.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    with (OUTPUT / 'reconciliation.tsv').open('w') as file:
        writer = csv.DictWriter(file, fieldnames=result['rows'][0], delimiter='\t', lineterminator='\n')
        writer.writeheader()
        writer.writerows(result['rows'])
    for row in result['rows']:
        values = [row[key] / 1_000_000 for key in ('full_bytes', 'gsim_bytes', 'difference_bytes',
                                                   'quantity_bytes', 'unit_price_bytes')]
        print('| ' + row['category'] + ' | ' + ' | '.join(f'{value:.3f}' for value in values) + ' |')
    print(json.dumps(result['totals'], indent=2))


if __name__ == '__main__':
    main()
