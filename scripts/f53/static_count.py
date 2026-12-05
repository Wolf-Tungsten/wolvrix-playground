"""Count static instructions in the allocated executable sections of linked x86-64 ELFs."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile


TOOL_ENV = {**os.environ, "LC_ALL": "C"}
SECTION = re.compile(
    r"^\s*\[\s*(?P<index>\d+)\]\s+(?P<name>\S+)\s+(?P<type>\S+)\s+"
    r"(?P<address>[0-9a-f]+)\s+(?P<offset>[0-9a-f]+)\s+(?P<size>[0-9a-f]+)\s+"
    r"[0-9a-f]+\s+(?P<flags>[A-Za-z]*)\s*\d+\s+\d+\s+\d+\s*$",
)
DISASSEMBLY_SECTION = re.compile(rb"^Disassembly of section (.+):\s*$")
# GNU objdump -w prints all raw bytes on the addressed instruction line.
INSTRUCTION = re.compile(rb"^\s*([0-9a-f]+):\t((?:[0-9a-f]{2} )+)\s*\t(.+)")
ADDRESS_LINE = re.compile(rb"^\s*[0-9a-f]+:")
PREFIX = re.compile(
    rb"(?:addr(?:16|32)|data16|cs|ds|es|fs|gs|ss|lock|rep(?:e|ne|nz|z)?|"
    rb"bnd|notrack|xacquire|xrelease|rex(?:\.[WRXB]+)?)\Z",
)
NOPS = {b"nop", b"nopw", b"nopl", b"nopq"}
TOTAL_FIELDS = ("instructions", "elf_bytes", "decoded_bytes", "nops", "nop_bytes")


@dataclass(frozen=True)
class Section:
    index: int
    name: str
    address: int
    offset: int
    size: int


def executable_sections(readelf):
    if not re.search(r"^\s*Class:\s+ELF64\s*$", readelf, re.MULTILINE) or not re.search(
        r"^\s*Machine:\s+Advanced Micro Devices X86-64\s*$", readelf, re.MULTILINE,
    ):
        raise ValueError("expected an x86-64 ELF")
    if not re.search(r"^\s*Type:\s+(?:DYN|EXEC)\s", readelf, re.MULTILINE):
        raise ValueError("expected a linked ELF")

    section_count = re.search(r"^\s*Number of section headers:\s+(\d+)(?:\s+\((\d+)\))?\s*$",
                              readelf, re.MULTILINE)
    rows = [line for line in readelf.splitlines() if re.match(r"^\s*\[\s*\d+\]", line)]
    if section_count is None or len(rows) != int(section_count[2] or section_count[1]):
        raise ValueError("incomplete ELF section table")
    sections = {}
    for index, row in enumerate(rows[1:], 1):
        match = SECTION.match(row)
        if match is None or int(match["index"]) != index:
            raise ValueError(f"unrecognized ELF section row {row!r}")
        flags = match["flags"]
        if "A" not in flags or "X" not in flags:
            continue
        name = match["name"]
        if name in sections or match["type"] == "NOBITS":
            raise ValueError(f"ambiguous executable section {name}")
        address, offset, size = (int(match[field], 16) for field in ("address", "offset", "size"))
        sections[name] = Section(index, name, address, offset, size)
    if not any(section.size for section in sections.values()):
        raise ValueError("ELF has no allocated executable bytes")
    return sections


def decode(mnemonic_and_operands, encoding):
    # Prefixes share an instruction with the following mnemonic. A row containing
    # only prefixes is a partial encoding. Comments can include unrelated symbols.
    assembly = mnemonic_and_operands.partition(b"#")[0]
    if b"(bad)" in assembly:
        raise ValueError(f"invalid instruction {assembly.strip()!r}")
    for word in assembly.split():
        if PREFIX.fullmatch(word):
            continue
        if word.startswith(b"."):
            raise ValueError(f"undecoded data {assembly.strip()!r}")
        return word in NOPS or encoding == b"\x66\x90"
    raise ValueError(f"incomplete instruction {assembly.strip()!r}")


def count_disassembly(lines, sections, elf):
    counts = {
        name: {
            "index": section.index,
            "name": name,
            "address": section.address,
            "file_offset": section.offset,
            "instructions": 0,
            "elf_bytes": section.size,
            "decoded_bytes": 0,
            "nops": 0,
            "nop_bytes": 0,
        }
        for name, section in sections.items()
    }
    visited = set()
    section = count = None
    for line in lines:
        match = INSTRUCTION.match(line)
        if match:
            if section is None:
                raise ValueError("instruction outside an executable section")
            address = int(match[1], 16)
            encoding = bytes.fromhex(match[2].decode("ascii"))
            width = len(encoding)
            position = count["decoded_bytes"]
            if address != section.address + position or position + width > section.size:
                raise ValueError(f"invalid address coverage in {section.name} at {address:#x}")
            begin = section.offset + position
            if encoding != elf[begin:begin + width]:
                raise ValueError(f"ELF bytes differ in {section.name} at {address:#x}")
            try:
                nop = decode(match[3], encoding)
            except ValueError as error:
                raise ValueError(f"{section.name} at {address:#x}: {error}") from error
            count["instructions"] += 1
            count["decoded_bytes"] += width
            if nop:
                count["nops"] += 1
                count["nop_bytes"] += width
        elif match := DISASSEMBLY_SECTION.match(line):
            name = match[1].decode("ascii")
            if name in visited or name not in sections:
                raise ValueError(f"unexpected disassembly section {name}")
            visited.add(name)
            section, count = sections[name], counts[name]
        elif ADDRESS_LINE.match(line):
            raise ValueError(f"unrecognized disassembly row {line.strip()!r}")
    for name, count in counts.items():
        if count["decoded_bytes"] != count["elf_bytes"]:
            raise ValueError(f"incomplete byte coverage in {name}: "
                             f"{count['decoded_bytes']} of {count['elf_bytes']}")
    return list(counts.values())


def count_elf(binary):
    binary = binary.resolve(strict=True)
    with binary.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as elf:
        before = os.fstat(stream.fileno())
        section_table = subprocess.check_output(
            ["readelf", "-W", "-h", "-S", str(binary)], text=True, env=TOOL_ENV,
        )
        sections = executable_sections(section_table)
        command = ["objdump", "-d", "-w", "-z"]
        command.extend(f"--section={name}" for name, section in sections.items() if section.size)
        command.append(str(binary))
        with subprocess.Popen(command, stdout=subprocess.PIPE, env=TOOL_ENV) as process:
            counts = count_disassembly(process.stdout, sections, elf)
            if process.wait():
                raise ValueError(f"objdump failed for {binary}")
        digest = hashlib.sha256(elf).hexdigest()
        after = binary.stat()
        fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
        if any(getattr(before, field) != getattr(after, field) for field in fields):
            raise ValueError(f"ELF changed during measurement: {binary}")
    return {
        "path": str(binary),
        "sha256": digest,
        "sections": counts,
        **{field: sum(count[field] for count in counts) for field in TOTAL_FIELDS},
    }


def comparison(event, gsim):
    if gsim <= 0:
        raise ValueError("GSIM instruction count must be positive")
    ceiling = (11 * gsim) // 10
    return {
        "ratio": event / gsim,
        "ceiling_instructions": ceiling,
        "excess_instructions": max(0, event - ceiling),
        "within_target": 10 * event <= 11 * gsim,
    }


def publish(output, report):
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            json.dump(report, stream, indent=2)
            stream.write("\n")
            stream.close()
            pending.replace(output)
        finally:
            pending.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--gsim", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        objdump = subprocess.check_output(["objdump", "--version"], text=True, env=TOOL_ENV).splitlines()[0]
        if not objdump.startswith("GNU objdump "):
            raise ValueError("expected GNU objdump")
        event, gsim = count_elf(args.event), count_elf(args.gsim)
        result = comparison(event["instructions"], gsim["instructions"])
        publish(args.output, {"objdump": objdump, "event": event, "gsim": gsim, **result})
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"static_count: {error}", file=sys.stderr)
        return 1
    print(f"event={event['instructions']} gsim={gsim['instructions']} "
          f"ratio={result['ratio']:.6f} ceiling={result['ceiling_instructions']} "
          f"excess={result['excess_instructions']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
