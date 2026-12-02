"""Split Compute dispatch samples using the frontier executable's x86 disassembly."""

import argparse
from collections import Counter, defaultdict, deque
from pathlib import Path
import re
import subprocess
import time
from typing import NamedTuple

from run_perf import save
from tuning import read


DISPATCH = r"(?:compute_active_batch_\d+|p_compute(?:_chunk\d+)?)"
SAMPLE = re.compile(rf"\s*(\d+)\s+(\S+):\s+[0-9a-f]+\s+GrhSIM_SimTop::({DISPATCH})\(\)"
                    r"\+0x([0-9a-f]+)(?:\s|$)")
SYMBOL = re.compile(rf"([\da-f]+) ([\da-f]+) \w _ZN13GrhSIM_SimTop\d+({DISPATCH})Ev$")
PENDING_MEMBER = re.compile(r"std::array<std::uint8_t,\s*(\d+)> compute_partition_pending_bits")
INSTRUCTION = re.compile(r"\s*([0-9a-f]+):\s*([\w.]+)\s*(.*)")
MEMORY = re.compile(r"\[(?!rsp\b|rip\b)([a-z0-9]+)\+0x([0-9a-f]+)\]")
STACK = re.compile(r"\[(rsp(?:\+0x[0-9a-f]+)?)\]")
REGISTERS = ["rax eax ax al ah", "rbx ebx bx bl bh", "rcx ecx cx cl ch", "rdx edx dx dl dh",
             "rsi esi si sil", "rdi edi di dil", "rbp ebp bp bpl", "rsp esp sp spl"]
REGISTERS += [f"r{i} r{i}d r{i}w r{i}b" for i in range(8, 16)]
REGISTER = {name: group.split()[0] for group in REGISTERS for name in group.split()}
VOLATILE = {"rax", "rcx", "rdx", "rdi", "rsi", "r8", "r9", "r10", "r11"}
COPIES = {"mov", "movabs", "movzx", "movsx", "movsxd"}
BITWISE = {"and", "or", "xor", "shr", "sar", "shl", "sal"}
TEST = {"cmp", "test", "bt"}
VECTOR_COMPARE = ("ktest", "kortest", "vptest", "vcomi", "vucomi", "ptest", "comi", "ucomi")
CLASSES = ("call_return_frame", "pending_test_branch", "inlined_supernode", "other")
SINGLE_BIT = {hex(1 << bit) for bit in range(8)}


class Instruction(NamedTuple):
    address: int
    mnemonic: str
    operands: tuple[str, ...]

    @property
    def conditional(self):
        return self.mnemonic.startswith("j") and self.mnemonic != "jmp"

    @property
    def target(self):
        if self.mnemonic.startswith("j") and self.operands:
            token = self.operands[0].split()[0]
            if re.fullmatch(r"[0-9a-f]+", token):
                return int(token, 16)
        return None


def symbols(path):
    listing = subprocess.check_output(["nm", "-S", "--defined-only", path], text=True)
    locations = {}
    for line in listing.splitlines():
        if match := SYMBOL.fullmatch(line):
            address, size, name = match.groups()
            locations[name] = int(address, 16), int(size, 16)
    return locations


def disassemble(path, address, size):
    listing = subprocess.check_output([
        "objdump", "-d", "-Mintel", "--no-show-raw-insn", f"--start-address={address}",
        f"--stop-address={address + size}", path,
    ], text=True)
    result = []
    for line in listing.splitlines():
        if match := INSTRUCTION.fullmatch(line.split("#", 1)[0].rstrip()):
            ip, mnemonic, operands = match.groups()
            result.append(Instruction(int(ip, 16), mnemonic,
                                      tuple(operand.strip() for operand in operands.split(","))))
    return result


def displacement(operand):
    if match := MEMORY.search(operand):
        return int(match[2], 16)
    return -1


def pending_range(binary, locations):
    gate = disassemble(binary, *locations["p_compute_chunk1"])
    call = next(i for i, inst in enumerate(gate)
                if inst.mnemonic == "call" and "compute_active_batch_0Ev>" in inst.operands[0])
    # The generated first batch gate ORs three consecutive eight-byte pending words.
    words = sorted(displacement(inst.operands[1]) for inst in gate[call - 5:call - 2]
                   if inst.mnemonic in {"mov", "or"} and len(inst.operands) == 2)
    if len(words) != 3 or words[0] < 0 or words != list(range(words[0], words[0] + 24, 8)):
        raise ValueError("Cannot identify the first three pending words in p_compute_chunk1")
    header = binary.parents[2] / "model/grhsim_SimTop.hpp"
    with header.open() as stream:
        size = next(int(match[1]) for line in stream if (match := PENDING_MEMBER.search(line)))
    return range(words[0], words[0] + size)


def operand_key(operand):
    if match := STACK.search(operand):
        return match[1]
    return REGISTER.get(operand)


def flow(inst, values, flags, pending):
    """Track provenance of values made exclusively from pending bytes."""
    op, args = inst.mnemonic, inst.operands

    def provenance(operand):
        if displacement(operand) in pending:
            return frozenset({inst.address})
        return values.get(operand_key(operand), frozenset())

    dst = operand_key(args[0])
    result = frozenset()
    if op in TEST | BITWISE and len(args) == 2:
        left, right = map(provenance, args)
        if left and (right or args[1].startswith("0x") or args[0] == args[1]):
            result = left | right | {inst.address}
        if op == "xor" and args[0] == args[1]:
            result = frozenset()
        flags = result
        if op in TEST:
            return flags
    elif op in COPIES and len(args) == 2:
        source = provenance(args[1])
        if source:
            result = source | {inst.address}
    elif op.startswith("set") and flags:
        result = flags | {inst.address}
    elif op == "call":
        for reg in VOLATILE:
            values.pop(reg, None)
        return frozenset()
    elif inst.conditional or op in {"jmp", "ret", "nop", "vzeroupper", "push"}:
        return flags
    elif op.startswith(VECTOR_COMPARE) or (not op.startswith(("v", "k", "mov", "lea", "nop")) and op != "pop"):
        flags = frozenset()

    if dst:
        if result:
            values[dst] = result
        else:
            values.pop(dst, None)
    return flags


def pending_tests(instructions, pending):
    """Connect pending loads and bit tests to conditional branches through control flow."""
    indexes = {inst.address: i for i, inst in enumerate(instructions)}
    destinations = [indexes.get(inst.target) for inst in instructions]
    branches = {i for i, inst in enumerate(instructions)
                if inst.mnemonic.startswith("j") or inst.mnemonic == "ret"}
    starts = sorted({0, len(instructions)} | {i for i in destinations if i is not None}
                    | {i + 1 for i in branches})
    ends = dict(zip(starts, starts[1:]))
    incoming = {0: {}}
    branch_flags = {}
    work = deque([0])
    queued = {0}
    while work:
        start = work.popleft()
        queued.remove(start)
        snapshot = incoming[start].copy()
        flags = snapshot.pop("flags", frozenset())
        end = ends[start]
        for inst in instructions[start:end]:
            flags = flow(inst, snapshot, flags, pending)
        branch = instructions[end - 1]
        if flags:
            snapshot["flags"] = flags
        if branch.conditional:
            branch_flags[branch.address] = flags
        successors = [destinations[end - 1]]
        if branch.mnemonic not in {"jmp", "ret"} and end in ends:
            successors.append(end)
        for successor in (i for i in successors if i is not None):
            before = incoming.get(successor)
            merged = snapshot if before is None else {
                key: old | snapshot[key] for key, old in before.items() if key in snapshot
            }
            if before != merged:
                incoming[successor] = merged
                if successor not in queued:
                    queued.add(successor)
                    work.append(successor)
    return {branch: provenance for branch, provenance in branch_flags.items() if provenance}


def inlined_body(instructions, branch_flags, gate, frame, pending):
    indexes = {inst.address: i for i, inst in enumerate(instructions)}
    targets = {inst.target for inst in instructions}
    body = set()
    for index, branch in enumerate(instructions[1:], 1):
        test = instructions[index - 1]
        if test.address not in branch_flags.get(branch.address, ()) or len(test.operands) != 2:
            continue
        one_bit = test.mnemonic in {"test", "and"} and test.operands[1] in SINGLE_BIT
        if one_bit and branch.mnemonic in {"jne", "jnz"}:
            active = indexes.get(branch.target)
        elif one_bit and branch.mnemonic in {"je", "jz"}:
            active = index + 1
        elif test.mnemonic == "test" and test.operands[0] == test.operands[1] and branch.mnemonic == "js":
            active = indexes.get(branch.target)
        elif test.mnemonic == "test" and test.operands[0] == test.operands[1] and branch.mnemonic == "jns":
            active = index + 1
        else:
            continue
        if active is None:
            continue
        region = []
        field_access = False
        for cursor in range(active, len(instructions)):
            inst = instructions[cursor]
            if (inst.address in gate or inst.address in frame or inst.mnemonic.startswith("j")
                    or (cursor != active and inst.address in targets)):
                break
            region.append(inst.address)
            field_access |= any(offset >= 0 and offset not in pending
                                for offset in map(displacement, inst.operands))
        if field_access:
            body.update(region)
    return body


def classify(name, instructions, pending):
    branch_flags = pending_tests(instructions, pending)
    gate = {ip for branch, provenance in branch_flags.items() for ip in provenance | {branch}}
    frame = set()
    for index, inst in enumerate(instructions):
        op, args = inst.mnemonic, inst.operands
        if op in {"call", "ret", "push", "pop", "leave", "vzeroupper"} or (
                op in {"add", "and", "sub", "lea", "mov"} and args[0] == "rsp") or (
                op == "jmp" and "Ev>" in args[0]):
            frame.add(inst.address)
            if op in {"call", "jmp"}:
                for prev in reversed(instructions[max(0, index - 3):index]):
                    if prev.mnemonic == "pop" or prev.address in frame:
                        continue
                    if prev.mnemonic == "mov" and prev.operands[0] == "rdi":
                        frame.add(prev.address)
                    break
        elif (index < 12 and op == "mov" and args[1:] == ("rdi",)
              and args[0] in {"rbx", "rbp", "r15", "r14", "r13", "r12"}):
            frame.add(inst.address)
        elif op == "mov" and len(args) == 2 and args[1] == "0x0" and displacement(args[0]) in pending:
            gate.add(inst.address)

    batch = name.startswith("compute_active_batch_")
    body = inlined_body(instructions, branch_flags, gate, frame, pending) if batch else set()
    residual = {inst.address for inst in instructions if batch and inst.address not in gate
                and inst.address not in frame and not inst.mnemonic.startswith(("j", "nop", "data16", "cs"))}
    return {
        inst.address: "call_return_frame" if inst.address in frame else
        "pending_test_branch" if inst.address in gate else
        "inlined_supernode" if inst.address in body else "other"
        for inst in instructions
    }, residual


def split(binary, samples, cache_samples, dispatch):
    start = time.monotonic()
    locations = symbols(binary)
    pending = pending_range(binary, locations)
    weights = defaultdict(Counter)
    totals = Counter()
    base_events = {"cycles:u", "instructions:u", "branches:u", "branch-misses:u"}
    cache_events = dispatch["sample_period"].keys() - base_events
    for stream_path, events in ((samples, base_events), (cache_samples, cache_events)):
        with stream_path.open() as stream:
            for line in stream:
                if match := SAMPLE.match(line):
                    period, event, name, offset = match.groups()
                    if event in events:
                        weights[name][event, int(offset, 16)] += int(period)
                        totals[event] += int(period)
    if totals != dispatch["sample_period"]:
        raise ValueError("Address-bearing samples differ from the Compute dispatch symbol totals")
    classes = {name: Counter() for name in CLASSES}
    unmatched = Counter()
    batch_residual = Counter()
    for name, series in weights.items():
        address, length = locations[name]
        classified, residual = classify(name, disassemble(binary, address, length), pending)
        for (event, offset), period in series.items():
            ip = address + offset
            category = classified.get(ip)
            if category is None:
                unmatched[event] += period
            if ip in residual:
                batch_residual[event] += period
            classes[category or "other"][event] += period
    return {
        "method": ("Join perf symbol-relative IPs to instruction starts in objdump. Track pending-byte "
                   "provenance to conditional branches and include zero stores to pending bytes. "
                   "Calls, returns, stack-frame instructions and adjacent this-pointer setup are grouped. "
                   "Inlined supernode estimates use straight-line active-edge blocks after recognized "
                   "single-bit tests that access fields outside the pending array. Remaining instructions "
                   "and unmatched IPs go to other."),
        "limits": ("The ELF has no debug line table. Compiler code motion, x86 register aliasing, "
                   "unmodeled code patterns and PMU skid blur instruction attribution. The inlined-body "
                   "rule misses some control-flow paths. Batch residual includes candidate body code "
                   "and potentially unrecognized dispatch or frame logic. Calls within inlined bodies "
                   "are included in the call/return class."),
        "pending_member_displacement": hex(pending.start),
        "pending_member_bytes": len(pending),
        "sampled_symbols": len(weights),
        "unmatched_sample_period": {event: unmatched[event] for event in totals},
        "batch_residual_share_within_dispatch": {
            event: batch_residual[event] / totals[event] for event in totals
        },
        "classes": {name: {
            "sample_period": {event: counts[event] for event in totals},
            "share_within_dispatch": {event: counts[event] / totals[event] for event in totals},
            "estimate": {event: dispatch["estimate"][event] * counts[event] / totals[event]
                         if dispatch["estimate"][event] is not None else None for event in totals},
        } for name, counts in classes.items()},
        "elapsed_s": time.monotonic() - start,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--cache-samples", type=Path, required=True)
    parser.add_argument("--attribution", type=Path, required=True)
    args = parser.parse_args()
    dispatch = read(args.attribution)["classes"]["compute_dispatch"]
    output = args.attribution.with_name("dispatch.json")
    save(output, split(args.binary.resolve(), args.samples, args.cache_samples, dispatch))
    print(output)


if __name__ == "__main__":
    main()
