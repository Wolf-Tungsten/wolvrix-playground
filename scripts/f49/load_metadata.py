"""Observe an F48-launched emulator's executable text mapping on Linux."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import struct
import subprocess
from threading import Event, Thread
import time


_LAUNCH = re.compile(r"^\[F48 launch\] pid=(\d+) personality=([0-9a-f]+) stack_soft_kib=(\d+)$", re.M)
_TEXT_SECTION = re.compile(r"^\s*\[\s*\d+\]\s+\.text\s+\S+\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s", re.M)
_MAPPING = re.compile(r"([0-9a-f]+)-([0-9a-f]+) (\S+) ([0-9a-f]+) ([0-9a-f]+):([0-9a-f]+) (\d+)")
_HUGE_FIELDS = ("FilePmdMapped", "AnonHugePages")
_SMAPS_FIELDS = (*_HUGE_FIELDS, "KernelPageSize", "MMUPageSize", "Rss", "THPeligible")
_ADDR_NO_RANDOMIZE = 0x40000
_PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")


def text_section(path):
    """Return the ELF .text section's file offset and size."""
    sections = subprocess.check_output(["readelf", "-SW", str(path)], text=True,
                                       env={**os.environ, "LC_ALL": "C"})
    match = _TEXT_SECTION.search(sections)
    if match is None:
        raise ValueError(f"{path}: missing ELF .text section")
    return int(match[1], 16), int(match[2], 16)


def _text_base(proc, executable, offset):
    device = os.major(executable.st_dev), os.minor(executable.st_dev)
    with (proc / "maps").open(errors="replace") as stream:
        for line in stream:
            match = _MAPPING.match(line)
            if match is None:
                continue
            start, end, flags, mapped_offset, major, minor, inode = match.groups()
            start, end, mapped_offset = (int(value, 16) for value in (start, end, mapped_offset))
            if ("x" in flags and int(inode) == executable.st_ino
                    and (int(major, 16), int(minor, 16)) == device
                    and mapped_offset <= offset < mapped_offset + end - start):
                return start + offset - mapped_offset
    raise ValueError("No executable mapping contains the ELF .text file offset")


def _text_smaps(proc, base, size):
    mappings = []
    current = None
    with (proc / "smaps").open(errors="replace") as stream:
        for line in stream:
            if match := _MAPPING.match(line):
                start, end = int(match[1], 16), int(match[2], 16)
                if start >= base + size:
                    break
                current = None
                if base < end:
                    current = {"mapping": line.rstrip("\n")}
                    mappings.append(current)
            elif current is not None:
                key, _, value = line.partition(":")
                if key in _SMAPS_FIELDS:
                    current[key] = int(value.split()[0])
    return mappings


def _text_frames(proc, base, size, limit=16):
    first_page = base // _PAGE_SIZE
    pages = min(limit, (base + size - 1) // _PAGE_SIZE - first_page + 1)
    try:
        with (proc / "pagemap").open("rb", buffering=0) as table:
            table.seek(first_page * 8)
            data = table.read(pages * 8)
        if len(data) != pages * 8:
            raise ValueError("Short read from pagemap")
        entries = [entry for (entry,) in struct.iter_unpack("=Q", data)]
    except (OSError, ValueError) as error:
        return None, str(error)
    frames = [entry & ((1 << 55) - 1) if entry & (1 << 63) else None for entry in entries]
    if not any(frames):
        error = "PFNs masked by the kernel" if 0 in frames else "No sampled .text pages are present"
        return None, error
    return frames, None


@contextmanager
def observe_load(raw, executable, section, cpu, l3_shared=()):
    """Collect a run's load metadata using the PID from its F48 launch marker."""
    saved = executable.stat()
    offset, size = section
    metadata = {"path": str(executable), "device": saved.st_dev, "inode": saved.st_ino,
                "text_file_offset": hex(offset), "text_size": size, "error": None}
    metadata.update(dict.fromkeys(("pid", "personality", "stack_soft_kib", "randomize_va_space",
                                  "aslr_enabled", "text_base", "text_end", "text_mappings",
                                  "pfn", "pfn_error", *_HUGE_FIELDS)))
    try:
        metadata["randomize_va_space"] = int(Path("/proc/sys/kernel/randomize_va_space").read_text())
    except (OSError, ValueError) as error:
        metadata["aslr_setting_error"] = str(error)
    done = Event()

    def observe():
        try:
            available = os.sched_getaffinity(0) - {cpu}
            observer_cpus = available - set(l3_shared) or available
            if observer_cpus:
                os.sched_setaffinity(0, {min(observer_cpus)})
        except OSError as error:
            metadata["observer_affinity_error"] = str(error)
        deadline = time.monotonic() + 10
        proc = None
        failure = "No F48 emulator PID was observed"
        while not done.wait(0.1) and time.monotonic() < deadline:
            try:
                if proc is None:
                    log = raw / "make.log"
                    if not log.is_file():
                        continue
                    with log.open(errors="replace") as stream:
                        match = _LAUNCH.search(stream.read(65536))
                    if match is None:
                        continue
                    pid, personality, stack = match.groups()
                    disabled = bool(int(personality, 16) & _ADDR_NO_RANDOMIZE)
                    randomize = metadata["randomize_va_space"]
                    aslr_enabled = None
                    if disabled or randomize is not None:
                        aslr_enabled = not disabled and bool(randomize)
                    metadata.update(pid=int(pid), personality=personality, stack_soft_kib=int(stack),
                                    aslr_enabled=aslr_enabled)
                    proc = Path("/proc") / pid
                    # The launch shell keeps its PID across exec. Let the emulator fault in code.
                    if done.wait(0.5):
                        break
                if not os.path.samestat(saved, (proc / "exe").stat()):
                    failure = "F48 launcher has not execed the measured copy"
                    continue
                base = _text_base(proc, saved, offset)
                metadata.update(text_base=hex(base), text_end=hex(base + size))
                mappings = _text_smaps(proc, base, size)
                if not mappings:
                    raise ValueError("No smaps region overlaps the ELF .text section")
                metadata["text_mappings"] = mappings
                for field in _HUGE_FIELDS:
                    if all(field in mapping for mapping in mappings):
                        metadata[field] = sum(mapping[field] for mapping in mappings)
                metadata["pfn"], metadata["pfn_error"] = _text_frames(proc, base, size)
                return
            except (OSError, ValueError) as error:
                failure = str(error)
        metadata["error"] = failure

    observer = Thread(target=observe, daemon=True)
    observer.start()
    try:
        yield metadata
    finally:
        done.set()
        observer.join()
