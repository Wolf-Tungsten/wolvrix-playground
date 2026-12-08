"""Write the 590-cycle public-pin RAS regression for the BPU lockstep checker."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from xs_bpu import interface


def inputs(cycle):
    pc = 0x40100000
    pins = dict(reset=int(cycle < 5), io_ctrl_mbtbEnable=1, io_resetVector_addr=pc,
                io_toFtq_prediction_ready=1)
    if 550 <= cycle < 556:
        # Main BTB align bank 0, internal bank 0, way 0. A call at offset 4
        # returns fetch to the same block with RAS prediction disabled.
        entry = (((pc >> 15) & 65535) << 30) | (2 << 28) | (2 << 26) | (4 << 22) | (pc & 0xfffff)
        row = (pc >> 7) & 255
        pins.update(boreChildrenBd_bore_array=52, boreChildrenBd_bore_req=1,
                    boreChildrenBd_bore_writeen=1, boreChildrenBd_bore_addr=row,
                    boreChildrenBd_bore_addr_rd=row, boreChildrenBd_bore_be=1,
                    boreChildrenBd_bore_indata=entry)
    if cycle == 560:
        pins.update(io_fromFtq_redirect_valid=1, io_fromFtq_redirect_bits_target_addr=pc,
                    io_fromFtq_redirect_bits_attribute_branchType=2,
                    io_fromFtq_redirect_bits_attribute_rasAction=2)
    return pins


def write_trace(rtl, output):
    layout = {}
    bits = 0
    for port in interface((rtl / 'Bpu.sv').read_text()):
        if port.direction == 'input':
            layout[port.name] = bits
            bits += port.width
    frame_bytes = 8 * ((bits + 63) // 64)
    with output.open('wb') as trace:
        for cycle in range(590):
            frame = sum(value << layout[name] for name, value in inputs(cycle).items())
            trace.write(frame.to_bytes(frame_bytes, 'little'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    write_trace(args.rtl, args.output)
