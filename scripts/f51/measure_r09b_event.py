#!/usr/bin/env python3
"""Count instructions that directly address the complete model's blocked bitmap."""

import json
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

F51 = Path("ptmp/firrtl-ingest/F51")
MODEL = F51 / "frontier/complete/model"
BINARY = MODEL.parent / "emu/grhsim-compile/emu"
ROUND = F51 / "rounds/R09b"
HEADER = MODEL / "grhsim_SimTop.hpp"
BITMAP_BASE = 0x1907D38
LABEL = re.compile(rb"^[0-9a-f]+ <([^>]+)>:$")
MODEL_LABEL = re.compile(rb"^_ZNK?13GrhSIM_SimTop[0-9]+([a-zA-Z_][a-zA-Z_0-9]*?)E")
INSN = re.compile(rb"^\s*([0-9a-f]+):\s*((?:[0-9a-f]{2} )+)\s*\t(\S+)\s*(.*)")
MEMORY = re.compile(rb"\[r(?!ip\+)(?:[0-9]+|[a-z][a-z])\+0x([0-9a-f]+)\]")
DIMENSIONS = re.compile(rb"std::array<std::uint64_t,\s*([0-9]+)> compute_blocked_words_")


def group_for(name):
    if name.startswith(b"compute_active_batch_"):
        return "batch"
    if name.startswith(b"sn_"):
        return "supernode"
    if name.startswith((b"p_event", b"update_event_gate_activity")):
        return "event_helper"
    if name.startswith((b"p_compute", b"eval", b"compute_pending")):
        return "schedule_helper"
    return "other_model"


def count_direct_accesses(limit):
    groups = defaultdict(Counter)
    instructions = defaultdict(Counter)
    current = None
    anchor = False
    with subprocess.Popen(
        ["objdump", "-d", "-w", "-Mintel", "--section=.text", str(BINARY)],
        stdout=subprocess.PIPE,
    ) as disassembly:
        assert disassembly.stdout is not None
        for line in disassembly.stdout:
            if line[:1] == b"0":
                label = LABEL.fullmatch(line.strip())
                match = MODEL_LABEL.match(label[1]) if label else None
                current = (match[1], group_for(match[1])) if match else None
                continue
            if current is None or b"+0x190" not in line:
                continue
            match = INSN.match(line)
            if not match:
                continue
            address, raw, mnemonic, operands = match.groups()
            if not any(BITMAP_BASE <= int(offset, 16) < limit for offset in MEMORY.findall(operands)):
                continue
            name, group = current
            size = len(raw.split())
            if name == b"compute_active_batch_173" and address == b"1f6018f":
                anchor = b"+0x1908d71]" in operands and size == 8
            groups[group]["instruction_count"] += 1
            groups[group]["instruction_bytes"] += size
            instructions[group][mnemonic.decode()] += size
        if disassembly.wait():
            raise RuntimeError("objdump failed")
    if not anchor:
        raise RuntimeError("known access to compute_blocked_byte(4153) no longer matches the ELF")
    return groups, instructions


def main():
    with HEADER.open("rb") as source:
        for line in source:
            match = DIMENSIONS.search(line)
            if match:
                bitmap_size = 8 * int(match[1])
                break
        else:
            raise RuntimeError("could not determine blocked bitmap size")
    groups, by_opcode = count_direct_accesses(BITMAP_BASE + bitmap_size)
    output = {
        "elf": str(BINARY),
        "bitmap_byte_extent": [hex(BITMAP_BASE), hex(BITMAP_BASE + bitmap_size)],
        "layout_anchor": "compute_active_batch_173 at 0x1f6018f reads bitmap byte 4153",
        "direct_access_totals": groups,
        "direct_access_bytes_by_mnemonic": by_opcode,
        "limitations": [
            "Counts instruction bytes in generated GrhSIM_SimTop symbols with a register plus a fixed displacement inside the bitmap extent.",
            "Computed addresses and other instructions contributing to the same gating paths are outside this count.",
            "This is a subset of the present implementation footprint, not a minimum cost over equivalent implementations.",
        ],
    }
    (ROUND / "event-direct.json").write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
