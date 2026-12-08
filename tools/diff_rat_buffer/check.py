"""Lockstep-verify XsDiffRatStateBuffer against original DiffRatStateBuffer.sv in Verilator."""
import argparse
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from xs_diff_rat_buffer import DATA_BANK, MODEL, TABLE, TAG_BANK, wrapper


def build_check_sv(table_source: str) -> str:
    lines = [
        'import "DPI-C" function void xs_assert_v2(input string filename, input longint line);',
        'module Check(',
        '  input         clock,',
        '  input         reset,',
        '  input  [775:0] base_rat,',
        '  input  [255:0] rename_updates,',
        '  input  [127:0] snapshot_ends,',
        '  input  [15:0]  commit_read,',
        '  input  [127:0] commit_vec,',
        '  output [775:0] rtl_out,',
        '  output [775:0] cpp_out,',
        '  output         mismatch',
        ');',
    ]

    for kind in ('rtl', 'cpp'):
        for grp in ('intRat', 'fpRat', 'vecRat'):
            for i in range(32):
                lines.append(f'  wire [7:0] {kind}_{grp}_{i};')
        lines.append(f'  wire [7:0] {kind}_vlRat_0;')

    for mod_name, prefix in (('DiffRatStateBuffer', 'rtl'), ('XsDiffRatStateBuffer', 'cpp')):
        lines.append(f'  {mod_name} u_{prefix} (')
        lines.append('    .clock(clock),')
        lines.append('    .reset(reset),')
        for i in range(32):
            lines.append(f'    .io_diffRatBase_intRat_{i}(base_rat[{8 * i} +: 8]),')
        for i in range(32):
            lines.append(f'    .io_diffRatBase_fpRat_{i}(base_rat[{256 + 8 * i} +: 8]),')
        for i in range(32):
            lines.append(f'    .io_diffRatBase_vecRat_{i}(base_rat[{512 + 8 * i} +: 8]),')
        lines.append('    .io_diffRatBase_vlRat_0(base_rat[768 +: 8]),')
        for k in range(8):
            b = 32 * k
            lines.extend([
                f'    .io_renameUpdates_{k}_valid(rename_updates[{b}]),',
                f'    .io_renameUpdates_{k}_bits_rfWen(rename_updates[{b + 1}]),',
                f'    .io_renameUpdates_{k}_bits_fpWen(rename_updates[{b + 2}]),',
                f'    .io_renameUpdates_{k}_bits_vecWen(rename_updates[{b + 3}]),',
                f'    .io_renameUpdates_{k}_bits_vlWen(rename_updates[{b + 4}]),',
                f'    .io_renameUpdates_{k}_bits_ldest(rename_updates[{b + 5} +: 6]),',
                f'    .io_renameUpdates_{k}_bits_pdest(rename_updates[{b + 11} +: 8]),',
                f'    .io_renameUpdates_{k}_bits_pdestVl(rename_updates[{b + 19} +: 5]),',
            ])
        for k in range(8):
            b = 16 * k
            lines.extend([
                f'    .io_snapshotEnds_{k}_valid(snapshot_ends[{b}]),',
                f'    .io_snapshotEnds_{k}_bits_flag(snapshot_ends[{b + 1}]),',
                f'    .io_snapshotEnds_{k}_bits_isFormer(snapshot_ends[{b + 2}]),',
                f'    .io_snapshotEnds_{k}_bits_value(snapshot_ends[{b + 3} +: 8]),',
            ])
        lines.extend([
            '    .io_commitRobIdx_valid(commit_read[0]),',
            '    .io_commitRobIdx_bits_flag(commit_read[1]),',
            '    .io_commitRobIdx_bits_isFormer(commit_read[2]),',
            '    .io_commitRobIdx_bits_value(commit_read[3 +: 8]),',
        ])
        for k in range(8):
            b = 16 * k
            lines.extend([
                f'    .io_commitRobIdxVec_{k}_valid(commit_vec[{b}]),',
                f'    .io_commitRobIdxVec_{k}_bits_flag(commit_vec[{b + 1}]),',
                f'    .io_commitRobIdxVec_{k}_bits_isFormer(commit_vec[{b + 2}]),',
                f'    .io_commitRobIdxVec_{k}_bits_value(commit_vec[{b + 3} +: 8]),',
            ])
        for i in range(32):
            lines.append(f'    .io_diffRat_intRat_{i}({prefix}_intRat_{i}),')
        for i in range(32):
            lines.append(f'    .io_diffRat_fpRat_{i}({prefix}_fpRat_{i}),')
        for i in range(32):
            lines.append(f'    .io_diffRat_vecRat_{i}({prefix}_vecRat_{i}),')
        lines.append(f'    .io_diffRat_vlRat_0({prefix}_vlRat_0)')
        lines.append('  );')

    for kind in ('rtl', 'cpp'):
        terms = [f'{kind}_vlRat_0']
        terms += [f'{kind}_vecRat_{i}' for i in range(31, -1, -1)]
        terms += [f'{kind}_fpRat_{i}' for i in range(31, -1, -1)]
        terms += [f'{kind}_intRat_{i}' for i in range(31, -1, -1)]
        lines.append(f'  assign {kind}_out = {{{", ".join(terms)}}};')

    lines.append('  assign mismatch = (rtl_out !== cpp_out);')
    lines.append('endmodule')
    return '\n'.join(lines) + '\n\n' + wrapper(table_source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=16)
    parser.add_argument('--cycles', type=int, default=200000)
    args = parser.parse_args()

    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    table_sv = args.rtl / (TABLE + '.sv')
    data_sv = args.rtl / (DATA_BANK + '.sv')
    tag_sv = args.rtl / (TAG_BANK + '.sv')

    check_sv = out / 'Check.sv'
    check_sv.write_text(build_check_sv(table_sv.read_text()))

    subprocess.run([
        'verilator', '--cc',
        str(check_sv), str(table_sv), str(data_sv), str(tag_sv),
        '--top-module', 'Check',
        '-Wno-fatal',
        '-DASSERT_VERBOSE_COND=0',
        '--build', '-j', str(args.jobs),
        '--Mdir', str(out / 'obj'),
        '--exe',
        str((MODEL / 'check.cpp').resolve()),
        str((MODEL / 'diff_rat_buffer.cpp').resolve()),
        '-CFLAGS', '-O3 -DXS_DIFF_RAT_STANDARD_DPI -std=c++20',
    ], check=True)
    subprocess.run([str(out / 'obj/VCheck'), str(args.cycles)], check=True)


if __name__ == '__main__':
    main()
