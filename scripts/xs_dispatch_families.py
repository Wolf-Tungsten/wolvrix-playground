"""Bind separate issue-queue consumer groups in the frozen Dispatch configuration."""
from xs_dispatch_cmodel import ISSUE_QUEUES, RENAME_WIDTH, STATE_BITS


# IQ numbers, in the order in which the frozen RTL exposes them.
FAMILIES = (
    ('int', 0, 6),
    ('load', 6, 3),
    ('store', 9, 2),
    ('fp', 11, 4),
    ('vec', 15, 4),
)


def pack_candidates(name, first, count, queue_groups):
    bit = 0
    wires = []
    groups = []
    for group, queues in enumerate(queue_groups):
        if queues[-1] < first or queues[0] >= first + count:
            groups.append('{0,0,0}')
            continue
        if (queues[0] < first or queues[-1] >= first + count or
                queues != list(range(queues[0], queues[0] + len(queues)))):
            raise ValueError(f'FU group {group} crosses the {name} consumer boundary')
        groups.append(f'{{{bit},{len(queues)},{queues[0]-first}}}')
        for row in range(RENAME_WIDTH):
            for queue in queues:
                wire = f'minIQSelAll_{group}_{row}_{queue}'
                wires.append(f'  assign xs_dispatch_in_{name}[{bit}] = {wire};')
                bit += 1
    return bit, wires, groups


def dpi_export(callee, index, input_bits):
    words = (input_bits + 63) // 64
    return [
        '#ifdef XS_DISPATCH_STANDARD_DPI',
        f'extern "C" void {callee}(const svBitVecVal* request, unsigned long long previous, unsigned long long* chosen) {{',
        f'    *chosen = select_queues<{index}>(request, previous);',
        '}',
        '#else',
        f'extern "C" void {callee}(const std::array<std::uint64_t, {words}>& request, std::uint64_t previous, std::uint64_t* chosen) {{',
        f'    *chosen = select_queues<{index}>(request.data(), previous);',
        '}',
        '#endif',
    ]


def generate(original, contract, full_layout, dest):
    from xs_dispatch_cmodel import render_binding, rewrite

    text, random_count = rewrite(original, contract, full_layout)
    old_binding, old_clock = render_binding(contract, full_layout)
    if text.count(old_binding) != 1 or text.count(old_clock) != 1:
        raise ValueError('could not locate the clocked Dispatch binding')

    bindings, clock, registers = [], [], []
    specs, exports, layouts = [], [], []
    for index, (name, first, count) in enumerate(FAMILIES):
        width = RENAME_WIDTH * count
        reg = 'xs_dispatch_sel_' + name
        inp = 'xs_dispatch_in_' + name
        nxt = 'xs_dispatch_next_' + name
        callee = 'xs_dispatch_' + name
        registers.append(f'  reg [{width-1}:0] {reg};')

        candidate_bits, wires, groups = pack_candidates(
            name, first, count, contract['candidate']['queues'])
        rename_fu = (candidate_bits + 31) // 32 * 32
        rename_valid = rename_fu + 32 * RENAME_WIDTH
        from_fu = (rename_valid + RENAME_WIDTH + 31) // 32 * 32
        from_valid = from_fu + 32 * RENAME_WIDTH
        from_ready = from_valid + RENAME_WIDTH
        all_fire = from_ready + RENAME_WIDTH
        input_bits = all_fire + 1

        bindings.extend([
            f'  import "DPI-C" function void {callee}(input bit [{input_bits-1}:0] request, input longint unsigned previous, output longint unsigned chosen);',
            f'  wire [{input_bits-1}:0] {inp};',
            f'  longint unsigned {nxt};',
        ])
        pads = [(candidate_bits, rename_fu), (rename_valid + RENAME_WIDTH, from_fu)]
        for low, high in pads:
            if high > low:
                wires.append(f"  assign {inp}[{high-1}:{low}] = '0;")

        fields = [
            (rename_fu, 'io_renameIn_{}_bits_fuType', 32),
            (from_fu, 'io_fromRename_{}_bits_fuType', 32),
            (rename_valid, 'io_renameIn_{}_valid', 1),
            (from_valid, 'io_fromRename_{}_valid', 1),
            (from_ready, 'io_fromRename_{}_ready_0', 1),
        ]
        for lane in range(RENAME_WIDTH):
            for offset, signal, size in fields:
                wires.append(f'  assign {inp}[{offset+size*lane} +: {size}] = {signal.format(lane)};')
            for queue in range(first, first + count):
                old = f'xs_dispatch_uop_sel_iq[{lane*ISSUE_QUEUES+queue}]'
                new = f'{reg}[{lane*count+queue-first}]'
                # The read alias and its randomized initializer must address the same bit.
                if text.count(old) != 2:
                    raise ValueError('expected one read alias and one initial write for ' + old)
                text = text.replace(old, new)
        wires.append(f'  assign {inp}[{all_fire}] = io_toRenameAllFire_0;')
        bindings.extend(wires)
        clock.extend([
            f"    {callee}({inp}, 64'({reg}), {nxt});",
            f'    {reg} <= {nxt}[{width-1}:0];',
        ])
        offsets = [first, count, (1 << count) - 1, rename_fu, rename_valid, from_fu,
                   from_valid, from_ready, all_fire, input_bits]
        specs.append('{' + ','.join(map(str, offsets)) + ',{{' + ','.join(groups) + '}}}')
        exports.extend(dpi_export(callee, index, input_bits))
        layouts.append(dict(name=name, callee=callee, first=first, count=count, width=width,
                            candidate_bits=candidate_bits, rename_fu=rename_fu, rename_valid=rename_valid,
                            from_fu=from_fu, from_valid=from_valid, from_ready=from_ready,
                            all_fire=all_fire, input_bits=input_bits))

    text = text.replace(old_binding, '\n'.join(bindings) + '\n')
    text = text.replace(old_clock, '\n'.join(clock) + '\n')
    declaration = f'  reg [{STATE_BITS-1}:0] xs_dispatch_uop_sel_iq;'
    if text.count(declaration) != 1:
        raise ValueError('missing packed register declaration')
    text = text.replace(declaration, '\n'.join(registers))
    if 'xs_dispatch_uop_sel_iq' in text:
        raise ValueError('unresolved queue-selection bit')

    header = [
        '#pragma once',
        '#include "dispatch_manifest.hpp"',
        'namespace xs_dispatch {',
        'struct Candidate { unsigned base, count, shift; };',
        'struct Family { unsigned first, count, mask, rename_fu, rename_valid, from_fu, from_valid, from_ready, all_fire, input_bits; std::array<Candidate, MultiGroups> candidates; };',
        'inline constexpr std::array<Family, 5> Families{{',
        ',\n'.join(specs),
        '}};',
        '}',
    ]
    (dest / 'dispatch_family_manifest.hpp').write_text('\n'.join(header) + '\n')
    (dest / 'dispatch_family_exports.inc').write_text('\n'.join(exports) + '\n')
    return text, random_count, layouts
