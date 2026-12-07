"""Attribute linked instructions and PMU samples to generated FIRRTL provenance."""

import argparse
from array import array
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, field, replace
from functools import cache, lru_cache
import hashlib
from heapq import merge, nsmallest
from itertools import groupby
import json
import mmap
from multiprocessing import get_context
from pathlib import Path
import random
import re
from struct import Struct
import subprocess
import sys
from time import monotonic


DWARF_FILE = re.compile(r"^file_names\[\s*(\d+)\]:")
DWARF_NAME = re.compile(r'^\s+name:\s+"(.*)"$')
DWARF_ROW = re.compile(rb"^0x([0-9a-f]+)\s+(\d+)\s+\d+\s+(\d+).*")
DWARF_DIE = re.compile(rb"^0x[0-9a-f]+:\s+(\w+)")
DWARF_INLINE_FILE = re.compile(rb'^DW_AT_call_file\s*\("(.*)"\)')
DWARF_INLINE_LINE = re.compile(rb"^DW_AT_call_line\s*\((\d+)\)")
DWARF_PC = re.compile(rb"^DW_AT_(low|high)_pc\s*\(0x([0-9a-f]+)\)")
DWARF_INTERVAL = re.compile(rb"^\[0x([0-9a-f]+), 0x([0-9a-f]+)\)")
INSTRUCTION = re.compile(rb"^\s*([0-9a-f]+): ((?:[0-9a-f]{2} )*[0-9a-f]{2})[ \t]+(.+)$")
SYMBOL = re.compile(rb"^[0-9a-f]+ <(.+)>:$")
SECTION = re.compile(rb"^Disassembly of section ([^:]+):")
TEXT_SYMBOL = re.compile(r"^([0-9a-f]+) ([0-9a-f]+) [tTwWiI] ")
PERF_ROW = re.compile(r"^\s*(\d+\.\d+):\s+(\d+)\s+(\S+):\s+([0-9a-f]+)\s+(.*?)\s+\((.*)\)\s*$")
DSO_OFFSET = re.compile(r"^(.*)\+0x([0-9a-f]+)$")
MODULE = re.compile(r"^\s*(?:public\s+)?(?:module|extmodule|intmodule)\s+([^\s:]+)\s*:")
INSTANCE = re.compile(r"^\s*inst\s+([^\s:]+)\s+of\s+([^\s:]+)")
FIR_STATEMENT = re.compile(
    r"^(?:attach|assert|assume|cmem|connect|cover|define|force|force_initial|infer|inst|"
    r"intrinsic|invalidate|layerblock|mem|node|printf|read|rdwr|reg|regreset|release|"
    r"release_initial|skip|smem|stop|when|wire|write)\b|^[\w.$\[\]]+\s*(?:<=|<-| is invalid)"
)
FIR_DECLARATION = re.compile(r"^\s*(?:input|output|wire|reg|regreset|node|cmem|smem|mem)\s+([^\s:=]+)")
GSIM_ASSIGNMENT = re.compile(r"(?<![!<>=])(?:[|&^+*/-])?=(?!=)")
GSIM_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
GSIM_FILE = re.compile(r"^\w+\d+\.cpp$")
OVERHEAD = {"schedule", "dispatch", "scheduler", "dispatch_schedule", "boundary",
            "boundary_compare_store", "activation", "activity", "active_bit", "call",
            "function", "function_prologue_call"}
VIRTUAL_SOURCE = "grhsim_provenance.fir"
COMPACT_PROVENANCE = b"schema\tgrhsim-emit-compact-v1\n"
LEGACY_VIRTUAL_SOURCE = "f54_provenance.fir"
LEGACY_COMPACT_PROVENANCE = b"schema\tf54-compact-v1\n"
VIRTUAL_SOURCES = {VIRTUAL_SOURCE, LEGACY_VIRTUAL_SOURCE}
COMPACT_SITE = Struct("<III")
METRICS = ("static_instructions", "static_bytes", "instructions_per_cycle", "cpu_cycles_per_cycle")
MODEL_CATEGORIES = ("source", "module_source", "synthetic", "model_unmapped", "model_compiler_glue")
MANGLED_FUNCTION = re.compile(r"4Impl(\d+)([A-Za-z_][A-Za-z0-9_]*)")
CALL_TARGET = re.compile(rb"<([^>+]+)(?:\+0x[0-9a-f]+)?>")
BRANCH_PC = re.compile(rb"^\S+\s+0x([0-9a-f]+)\s+<")
REGISTER = re.compile(rb"%[a-z][a-z0-9]*")
OPERAND = re.compile(rb",\s*(?![^()]*\))")
STACK_OPERAND = re.compile(rb"(?:-?0x[0-9a-f]+)?\(%rsp\)$")
STACK_ADJUST = re.compile(rb"(?:add|sub|and)q\s+\$[^,]+,\s*%rsp$")
FIXED_MEMORY = re.compile(rb"(?P<offset>-?0x[0-9a-f]+)?\((?P<base>%r[a-z0-9]+)\)$")
STORAGE_REFERENCE = re.compile(r"\b((?:grh|f54)_(?:storage|state)_\d+)\[(\d+)\](?:\[(\d+)\])?")
CPP_MARK = re.compile(r'^#line (\d+) "(?:grhsim|f54)_provenance\.fir"$')
STORAGE_DECLARATION = re.compile(r"^\s*(\S.*) (\w+)(?:\{.*\})?;$")
BITINT_TYPE = re.compile(r"(?:unsigned )?_BitInt\((\d+)\)$")
FIXED_WIDTH_TYPE = re.compile(r"std::u?int(8|16|32|64)_t$")
VECTOR_REGISTER = re.compile(rb"%(xmm|ymm|zmm)\d+(?:\s*\{.*\})?$")
LOCAL_VALUE = re.compile(r"\b(?:grh|f54)_l_\d+\b")
LOCAL_LOAD = re.compile(r"\b(?:grh|f54)_load_\d+\b")
ZERO_MASKED_VECTOR = re.compile(rb"(%(?:xmm|ymm|zmm)\d+)\s*\{(%k\d+)\}\s*\{z\}$")


@lru_cache(maxsize=32768)
def contributor_keys(sources):
    result = []
    for source in sources.split("|") if sources else ():
        module, instance, location = source.split("@", 2)
        file, line = location.rsplit("@", 1)
        key = (sys.intern(module), sys.intern(instance), sys.intern(file), int(line))
        if key not in result:
            result.append(key)
    return tuple(result)


@lru_cache(maxsize=8192)
def function_name(symbol):
    match = MANGLED_FUNCTION.search(symbol)
    return match[2][:int(match[1])] if match else ""


@lru_cache(maxsize=256)
def register_family(reg):
    if not REGISTER.fullmatch(reg):
        return None
    name = reg[1:]
    if name[:1] in (b"r", b"e") and name[1:3] in (b"ax", b"bx", b"cx", b"dx", b"si", b"di", b"bp", b"sp"):
        return name[1:3]
    if name in (b"al", b"ah", b"bl", b"bh", b"cl", b"ch", b"dl", b"dh"):
        return name[:1] + b"x"
    if name in (b"sil", b"dil", b"bpl", b"spl"):
        return name[:2]
    if name in (b"ax", b"bx", b"cx", b"dx", b"si", b"di", b"bp", b"sp"):
        return name
    return name.rstrip(b"bwd") if name.startswith(b"r") and name[1:2].isdigit() else name


def align_up(size, alignment):
    return (size + alignment - 1) // alignment * alignment


def storage_type(code):
    if code.startswith("std::array<"):
        elements, count = code[len("std::array<"):-1].rsplit(",", 1)
        size, alignment, strides = storage_type(elements)
        return max(1, size * int(count)), alignment, (size, *strides)
    if match := FIXED_WIDTH_TYPE.fullmatch(code):
        size = int(match[1]) // 8
        return size, size, ()
    if match := BITINT_TYPE.fullmatch(code):
        bits = int(match[1])
        size = (bits + 7) // 8
        if bits <= 64:
            alignment = min(8, 1 << (size - 1).bit_length())
        else:
            alignment = 8
        return align_up(size, alignment), alignment, ()
    if code == "bool":
        return 1, 1, ()
    if code in ("std::size_t", "std::ptrdiff_t") or code.endswith(("&", "*")):
        return 8, 8, ()
    # Clang's generated x86-64 C++ model uses the libstdc++ C++11 ABI.
    if code == "std::string":
        return 32, 8, ()
    raise ValueError(f"unrecognized generated layout type {code!r}")


class StorageLayout:
    """x86-64 model member offsets through the generated persistent arrays."""

    def __init__(self, directory):
        self.fields = {}
        manifests = directory / "manifest.json"
        if not manifests.is_file():
            return
        header = directory / json.loads(manifests.read_text())["internal_header"]
        position = 0
        in_impl = False
        with header.open() as stream:
            for line in stream:
                if line.startswith("struct ") and line.strip().endswith("::Impl {"):
                    in_impl = True
                    continue
                if not in_impl:
                    continue
                match = STORAGE_DECLARATION.fullmatch(line.strip())
                if not match:
                    break
                code, field = match.groups()
                try:
                    size, alignment, strides = storage_type(code)
                except ValueError:
                    break
                position = align_up(position, alignment)
                if field.startswith(("grh_storage_", "grh_state_", "f54_storage_", "f54_state_")):
                    self.fields[field] = position, strides
                position += size

    def at(self, reference):
        name, index, second = reference
        if name not in self.fields:
            return None
        offset, strides = self.fields[name]
        offset += int(index) * strides[0]
        if second and len(strides) > 1:
            offset += int(second) * strides[1]
        width = strides[len(strides) - 1] if second else strides[0]
        return offset, width


def tsv_rows(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream, delimiter="\t")


def write_tsv(path, header, rows):
    temporary = path.with_suffix(path.suffix + ".partial")
    with temporary.open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    temporary.replace(path)


def write_json(path, data):
    temporary = path.with_suffix(path.suffix + ".partial")
    temporary.write_text(json.dumps(data, indent=2) + "\n")
    temporary.replace(path)


@dataclass(frozen=True, slots=True)
class Origin:
    module: str
    instance: str
    file: str
    line: int
    purpose: str
    generated_file: str = ""
    generated_line: int = 0
    sources: str = ""
    synthetic: bool = False
    node: str = ""
    scala: str = ""
    truncated: int = 0


def read_origin(row):
    return Origin(
        sys.intern(row.get("module", "")),
        sys.intern(row.get("instance") or row.get("instance_path", "")),
        sys.intern(row.get("fir_file", "")),
        int(row.get("fir_line") or 0),
        sys.intern(row["purpose"]),
        sys.intern(row.get("generated_file") or row.get("cpp_file", "")),
        int(row.get("generated_line") or row.get("cpp_line") or 0),
        row.get("sources", ""),
        row.get("synthetic", "").lower() in ("1", "true"),
        sys.intern(row.get("node", "")),
        row.get("scala", ""),
        int(row.get("truncated") or 0),
    )


class IndexedOrigins:
    """Index dense emitter row IDs while keeping the strings in the source TSV."""

    def __init__(self, path):
        with path.open("rb") as stream:
            self.data = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
        self.header = self.data.readline().decode().rstrip("\n").split("\t")
        if self.header[0] == "line":
            self.file = LEGACY_VIRTUAL_SOURCE
            self.line_column = 0
        elif self.header[:2] == ["virtual_file", "virtual_line"]:
            first_field_end = self.data.find(b"\t", self.data.tell())
            self.file = Path(self.data[self.data.tell():first_field_end].decode()).name
            self.line_column = 1
        else:
            raise ValueError(f"{path} must have the generated provenance TSV schema")
        self.offsets = array("Q", [0])
        data = self.data
        offset = data.tell()
        while offset < len(data):
            self.offsets.append(offset)
            offset = data.find(b"\n", offset) + 1
            if not offset:
                offset = len(data)
        self.offsets.append(len(data))
        if len(self.offsets) == 2:
            raise ValueError(f"empty provenance map {path}")

    @lru_cache(maxsize=65536)
    def get(self, line):
        if not 0 < line < len(self.offsets) - 1:
            return None
        fields = self.data[self.offsets[line]:self.offsets[line + 1]].decode().rstrip("\n").split("\t")
        if (len(fields) != len(self.header) or int(fields[self.line_column]) != line
                or self.line_column and Path(fields[0]).name != self.file):
            raise ValueError(f"invalid generated provenance row {line}")
        return read_origin(dict(zip(self.header, fields)))


def emitter_rows(path, keep_fields):
    """Read the fixed schema emitted by the writer without expanding trailing sources."""
    with path.open("rb") as stream:
        next(stream)
        for line in stream:
            yield line.split(b"\t", keep_fields)[:keep_fields]


class CompactRows:
    """Index a dense range in a compact TSV dictionary or virtual-line shard."""

    def __init__(self, path):
        with path.open("rb") as stream:
            self.data = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
        self.data.readline()
        offset = self.data.tell()
        first_end = self.data.find(b"\t", offset)
        self.first = int(self.data[offset:first_end]) if first_end >= 0 else 0
        self.offsets = array("Q")
        while offset < len(self.data):
            self.offsets.append(offset)
            newline = self.data.find(b"\n", offset)
            offset = newline + 1 if newline >= 0 else len(self.data)
        self.offsets.append(offset)

    def get(self, id_):
        index = id_ - self.first
        if not 0 <= index < len(self.offsets) - 1:
            return None
        row = self.data[self.offsets[index]:self.offsets[index + 1]].decode().rstrip("\n").split("\t")
        if int(row[0]) != id_:
            raise ValueError(f"invalid compact provenance row {id_}")
        return row[1:]


class CompactOrigins:
    """Resolve a virtual line through its TU and the shared source dictionaries."""

    def __init__(self, directory, sites):
        self.directory = directory
        self.site_directory = sites if sites is not None else directory
        self.sources = CompactRows(directory / "sources.tsv")
        self.sets = CompactRows(directory / "sets.tsv")
        self.units = []
        self.starts = []
        for row in tsv_rows(directory / "units.tsv"):
            unit = int(row["unit"])
            with self.path(unit, "lines.tsv").open("rb") as stream:
                stream.readline()
                first = stream.readline()
            if first:
                self.starts.append(int(first.split(b"\t", 1)[0]))
                self.units.append((unit, sys.intern(row["cpp_file"])))
        if not self.units or any(a >= b for a, b in zip(self.starts, self.starts[1:])):
            raise ValueError(f"empty or unordered provenance units in {directory}")

    def path(self, unit, suffix):
        return self.directory / f"{unit}.{suffix}"

    @lru_cache(maxsize=16)
    def line_rows(self, unit):
        return CompactRows(self.path(unit, "lines.tsv"))

    @lru_cache(maxsize=65536)
    def source(self, id_):
        row = self.sources.get(id_)
        if row is None:
            raise ValueError(f"unknown compact provenance source {id_}")
        module, instance, file, line, scala = row
        return sys.intern(module), sys.intern(instance), sys.intern(file), int(line), scala

    @lru_cache(maxsize=32768)
    def source_set(self, id_):
        row = self.sets.get(id_)
        if row is None:
            raise ValueError(f"unknown compact provenance source set {id_}")
        truncated, sources = row
        if not sources:
            return ("[synthetic]", "", "", 0, ""), "", int(truncated)
        entries = [self.source(int(source)) for source in sources.split(",")]
        contributors = "|".join(f"{module}@{instance}@{file}@{line}"
                                for module, instance, file, line, _ in entries)
        return entries[0], contributors, int(truncated)

    @lru_cache(maxsize=65536)
    def get(self, line):
        index = bisect_right(self.starts, line) - 1
        if index < 0:
            return None
        unit, cpp_file = self.units[index]
        row = self.line_rows(unit).get(line)
        if row is None:
            return None
        set_id, purpose, synthetic, node, cpp_line = row
        primary, sources, truncated = self.source_set(int(set_id))
        module, instance, file, fir_line, scala = primary
        return Origin(module, instance, file, fir_line, sys.intern(purpose), cpp_file,
                      int(cpp_line), sources, synthetic == "1", node, scala, truncated)

    def function_rows(self, unit):
        return tsv_rows(self.path(unit, "functions.tsv"))

    def functions(self):
        for unit, filename in self.units:
            if filename:
                for row in self.function_rows(unit):
                    yield row["line"], filename, row["cpp_line"], row["function"]

    def sites(self, unit):
        path = self.site_directory / f"{unit}.sites.bin"
        with path.open("rb") as stream:
            if not path.stat().st_size:
                return
            with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                yield from COMPACT_SITE.iter_unpack(data)

    def statement_nodes(self):
        for unit, filename in self.units:
            if not filename:
                continue
            seen = set()
            for line, _, node in self.sites(unit):
                if node and (line, node) not in seen:
                    seen.add((line, node))
                    origin = self.get(line)
                    if origin is None:
                        raise ValueError(f"site refers to unknown compact provenance line {line}")
                    yield origin, str(node - 1)

    def site_rows(self, virtual_lines):
        by_unit = defaultdict(set)
        for line in virtual_lines:
            index = bisect_right(self.starts, line) - 1
            if index >= 0:
                by_unit[index].add(line)
        for index, wanted in sorted(by_unit.items()):
            unit, filename = self.units[index]
            if not filename:
                continue
            functions = list(self.function_rows(unit))
            starts = [int(row["cpp_line"]) for row in functions]
            for line, cpp_line, node in self.sites(unit):
                if line in wanted:
                    function = bisect_right(starts, cpp_line) - 1
                    yield {"line": line, "cpp_file": filename, "cpp_line": cpp_line,
                           "function": functions[function]["function"], "node": str(node - 1) if node else ""}


class ProvenanceMap:
    def __init__(self, path, sites=None, node_counts=None, indexed=False):
        self.entries = {}
        with path.open("rb") as stream:
            schema = stream.readline()
        self.virtual_source = VIRTUAL_SOURCE if schema == COMPACT_PROVENANCE else LEGACY_VIRTUAL_SOURCE
        compact = schema in (COMPACT_PROVENANCE, LEGACY_COMPACT_PROVENANCE)
        self.compact = CompactOrigins(path.with_name("provenance"), sites) if compact else None
        if self.compact:
            self.entries[self.virtual_source] = self.compact
        elif indexed:
            entries = IndexedOrigins(path)
            self.virtual_source = entries.file
            self.entries[entries.file] = entries
        else:
            for row in tsv_rows(path):
                virtual_file = Path(row.get("virtual_file") or self.virtual_source).name
                virtual_line = int(row.get("virtual_line") or row["line"])
                entries = self.entries.setdefault(virtual_file, {})
                if virtual_line in entries:
                    raise ValueError(f"duplicate virtual source location {virtual_file}:{virtual_line}")
                entries[virtual_line] = read_origin(row)
        if not self.entries:
            raise ValueError(f"empty provenance map {path}")
        candidate = path.with_name("provenance-sites.tsv")
        self.sites = sites or (candidate if candidate.is_file() else None)
        self.sources_dir = path.parent
        self.functions = {}
        self.function_files = {}
        self.layout = StorageLayout(self.sources_dir)
        if self.compact or self.sites:
            previous = None
            byte_fields = indexed and self.compact is None
            if self.compact:
                sites = self.compact.functions()
            elif byte_fields:
                sites = ((row[0], row[1], row[2], row[4]) for row in emitter_rows(self.sites, 5))
            else:
                sites = ((row["line"], row["cpp_file"], row["cpp_line"], row["function"])
                         for row in tsv_rows(self.sites))
            for raw_line, raw_file, cpp_line, function in sites:
                if function == previous:
                    continue
                previous = function
                if byte_fields:
                    function = function.decode()
                    raw_file = raw_file.decode()
                self.function_files[function] = sys.intern(raw_file)
                line = int(raw_line)
                origin = self.at(self.virtual_source, line)
                if function and origin and origin.purpose == "call":
                    origin = replace(origin, generated_file=raw_file, generated_line=int(cpp_line))
                    self.functions[function] = (origin, (self.virtual_source, line))
        self.dispatch = defaultdict(dict)
        dispatch = path.with_name("provenance-dispatch.tsv")
        if dispatch.is_file():
            if indexed and not self.compact:
                for function, _, node, line in emitter_rows(dispatch, 4):
                    self.dispatch[function.decode()][sys.intern(node.decode())] = int(line)
            else:
                for row in tsv_rows(dispatch):
                    self.dispatch[row["function"]][row["node"]] = int(row["line"])
        self.node_counts = ({row["node"]: (int(row["members"]), int(row["executions"]))
                             for row in tsv_rows(node_counts)} if node_counts else {})

    def function_scope(self, symbol):
        function = function_name(symbol)
        entry = self.functions.get(function)
        if entry and entry[0].line and not function.startswith("compute_word_"):
            return entry
        shared = self.shared_dispatch(function)
        if shared[0]:
            return shared
        return None, ("", 0)

    @lru_cache(maxsize=131072)
    def shared_dispatch_nodes(self, function):
        matching = self.dispatch.get(function)
        if not matching and function.startswith("p_compute_batch_") and function in self.function_files:
            words = self.compute_batch_words(self.function_files[function]).get(function, ())
            matching = {node: line for word in words for node, line in self.dispatch.get(word, {}).items()}
        if not matching:
            return ()
        return tuple((node, line, origin) for node, line in matching.items()
                     if (origin := self.at(self.virtual_source, line)) and origin.line)

    @lru_cache(maxsize=32)
    def compute_batch_words(self, filename):
        """Share the wrapper scan across the functions in one translation unit."""
        text = (self.sources_dir / filename).read_text()
        batches = {}
        for start in re.finditer(r"::Impl::(p_compute_batch_\w+)\(", text):
            stop = text.find("\n}", start.end())
            words = re.findall(r"\bcompute_word_\d+", text[start.end():stop])
            batches.setdefault(start[1], tuple(sorted(set(words))))
        return batches

    def shared_dispatch_allocations(self, function):
        nodes = self.shared_dispatch_nodes(function)
        if not nodes:
            return ()
        counts = [self.node_counts.get(node, (1, 0)) for node, _, _ in nodes]
        members = sum(max(1, count[0]) for count in counts)
        executions = sum(count[1] for count in counts)
        return tuple((node, origin, max(1, member_count) / members,
                      exec_count / executions if executions else max(1, member_count) / members)
                     for (node, _, origin), (member_count, exec_count) in zip(nodes, counts))

    @lru_cache(maxsize=65536)
    def shared_dispatch(self, function):
        nodes = self.shared_dispatch_nodes(function)
        if not nodes:
            return None, ("", 0)
        _, line, origin = max(nodes, key=lambda row: self.node_counts.get(row[0], (1, 0))[::-1])
        entry = self.functions.get(function)
        # Keep a real C++ location when the word or wrapper has one.
        if entry:
            location, site = entry
            origin = replace(origin, generated_file=location.generated_file, generated_line=location.generated_line,
                             node="")
            return origin, site
        return replace(origin, node=""), (self.virtual_source, line)

    @lru_cache(maxsize=2)
    def storage_sites(self, file):
        references = defaultdict(lambda: defaultdict(lambda: (defaultdict(set), defaultdict(set))))
        reductions = defaultdict(dict)
        function = ""
        virtual_line = 0
        pending_loads = {}
        local_reductions = {}
        path = self.sources_dir / file
        with path.open() as stream:
            for raw in stream:
                code = raw.strip()
                if mark := CPP_MARK.fullmatch(code):
                    virtual_line = int(mark[1])
                    continue
                if not raw.startswith(" ") and (match := re.search(r"::Impl::(\w+)\(", code)):
                    function = match[1]
                    pending_loads.clear()
                    local_reductions.clear()
                    continue
                origin = self.at(self.virtual_source, virtual_line)
                if not origin or not origin.line or not function:
                    continue
                assignment = GSIM_ASSIGNMENT.search(code)
                if assignment:
                    local = code[:assignment.start()].strip().rsplit(" ", 1)[-1]
                    reduction = None
                    if origin.purpose == "operation" and " | " in code and " || " not in code:
                        parents = LOCAL_VALUE.findall(code[assignment.end():])
                        if not parents or all(parent in local_reductions for parent in parents):
                            reduction = frozenset({virtual_line}).union(
                                *(local_reductions[parent] for parent in parents))
                            if len(reduction) >= 2:
                                by_line = reductions[function]
                                if virtual_line in by_line and by_line[virtual_line] != reduction:
                                    by_line[virtual_line] = ()
                                else:
                                    by_line[virtual_line] = reduction
                    if LOCAL_VALUE.fullmatch(local):
                        if reduction:
                            local_reductions[local] = reduction
                        else:
                            local_reductions.pop(local, None)
                for reference in STORAGE_REFERENCE.finditer(code):
                    location = self.layout.at(reference.groups())
                    if location is None:
                        continue
                    offset, width = location
                    # An aggregate without an explicit scalar subscript does
                    # not identify individual lanes.
                    if width not in (1, 2, 4, 8):
                        continue
                    write = assignment and reference.start() < assignment.start()
                    if not write and origin.purpose == "persistent_load" and assignment:
                        if LOCAL_LOAD.fullmatch(local):
                            pending_loads[local] = (offset, width, virtual_line)
                    target = references[function][offset][write is not None and bool(write)]
                    target[width].add(virtual_line)
                if origin.purpose in ("operation", "boundary", "array_memory") and pending_loads:
                    for local in LOCAL_LOAD.findall(code):
                        if local in pending_loads:
                            offset, width, line = pending_loads[local]
                            sources = references[function][offset][0][width]
                            sources.discard(line)
                            sources.add(virtual_line)
        return references, reductions

    def reduction_origins(self, function, line):
        if function not in self.function_files:
            return ()
        _, reductions = self.storage_sites(self.function_files[function])
        return tuple(self.at(self.virtual_source, contributor)
                     for contributor in sorted(reductions.get(function, {}).get(line, ())))

    def vector_storage_origins(self, symbol, origin, opcode, operands, model_base=b"%rdi"):
        if not self.layout.fields or origin is None:
            return ()
        if len(operands) != 2 or not opcode.startswith(b"vmov"):
            return ()
        function = function_name(symbol)
        if not function.startswith(("compute_node_", "compute_word_")) or function not in self.function_files:
            return ()
        # Node methods have a fixed System V ABI this argument. Accept only a
        # direct displacement from it, and require confirmation by a C++ site.
        memory = FIXED_MEMORY.fullmatch(operands[0])
        register = VECTOR_REGISTER.fullmatch(operands[1])
        is_store = memory is None and register is None
        if is_store:
            memory = FIXED_MEMORY.fullmatch(operands[1])
            register = VECTOR_REGISTER.fullmatch(operands[0])
        if not memory or not register or memory["base"] != model_base:
            return ()
        offset = int(memory["offset"] or b"0", 16)
        width = {b"vmovd": 4, b"vmovq": 8}.get(opcode)
        if width is None:
            if not opcode.startswith((b"vmovdqu", b"vmovdqa", b"vmovups", b"vmovaps", b"vmovupd", b"vmovapd")):
                return ()
            width = {b"xmm": 16, b"ymm": 32, b"zmm": 64}[register[1]]
        references, _ = self.storage_sites(self.function_files[function])
        sites = references.get(function, {})
        matched = set()
        cursor = offset
        while cursor < offset + width:
            sizes = sites.get(cursor, (None, None))[is_store]
            if not sizes or len(sizes) != 1:
                return ()
            (element, lines), = sizes.items()
            matched.update(lines)
            cursor += element
        if cursor != offset + width or len(matched) < 2:
            return ()
        origins = tuple(self.at(self.virtual_source, line) for line in sorted(matched))
        if not any((candidate.module, candidate.file, candidate.line) == (origin.module, origin.file, origin.line)
                   for candidate in origins):
            return ()
        return origins

    def at(self, file, line):
        return self.entries.get(file, {}).get(line)

    def statement_nodes(self):
        if self.compact:
            yield from self.compact.statement_nodes()
            return
        if self.sites:
            for row in tsv_rows(self.sites):
                if row["node"]:
                    origin = self.at(self.virtual_source, int(row["line"]))
                    if origin:
                        yield origin, row["node"]
            return
        for entries in self.entries.values():
            for origin in entries.values():
                if origin.node:
                    yield origin, origin.node

    def site_rows(self, virtual_lines):
        if self.compact:
            yield from self.compact.site_rows(virtual_lines)
        elif self.sites and virtual_lines:
            for row in tsv_rows(self.sites):
                if int(row["line"]) in virtual_lines:
                    yield row


class Firrtl:
    def __init__(self, path, top=None, declarations=True):
        self.path = path
        self.modules = {}
        self.declarations = {}
        self.statement_counts = Counter()
        self.top = top
        module = ""
        with path.open() as stream:
            for line in stream:
                if not self.top and line.lstrip().startswith("circuit "):
                    self.top = line.split()[1]
                if line.startswith(("  module ", "  public module ", "  extmodule ", "  intmodule ")):
                    match = MODULE.match(line)
                    if match:
                        module = match[1]
                        self.modules[module] = {}
                        if declarations:
                            self.declarations[module] = set()
                        continue
                if not module or not line.startswith("    "):
                    continue
                statement = line.strip()
                if declarations:
                    if match := FIR_DECLARATION.match(statement):
                        self.declarations[module].add(match[1])
                if not FIR_STATEMENT.match(statement):
                    continue
                # A lexer-level count of statement starts. Ports, memory properties,
                # annotations, standalone else clauses and blank lines do not count.
                self.statement_counts[module] += 1
                if statement.startswith("inst ") and (match := INSTANCE.match(statement)):
                    self.modules[module][match[1]] = match[2]
        if not self.top or self.top not in self.modules:
            raise ValueError(f"cannot find top module {self.top!r} in {path}")

    @cache
    def owning_instance(self, parts):
        module = self.top
        consumed = []
        for part in parts:
            child = self.modules.get(module, {}).get(part)
            if not child:
                break
            module = child
            consumed.append(part)
        return module, ".".join((self.top, *consumed))


class GsimMap:
    def __init__(self, directory, firrtl):
        self.paths = {path.name: path for path in directory.glob("*.cpp")}
        if not self.paths:
            raise ValueError(f"no C++ generated files in {directory}")
        self.firrtl = firrtl
        self.sources_dir = directory
        self.current_file = ""
        self.current_lines = []

    def at(self, file, line):
        if not line or file not in self.paths:
            return None
        if file != self.current_file:
            self.current_file = file
            self.current_lines = [None]
            with self.paths[file].open() as stream:
                self.current_lines.extend(self.parse_line(code) for code in stream)
        if line >= len(self.current_lines):
            return None
        value = self.current_lines[line]
        if value:
            module, instance, purpose = value
            return Origin(module, instance, "", 0, purpose, file, line)
        return None

    def parse_line(self, code):
        code = code.split("//", 1)[0].strip()
        match = GSIM_ASSIGNMENT.search(code)
        if not match or match.start() == 0:
            return None
        left, right = code[:match.start()].strip(), code[match.end():].lstrip()
        # The destination is the identifier before array subscripts. Type-casts
        # and scalar declaration prefixes may precede the identifier.
        identifiers = GSIM_IDENTIFIER.findall(left.partition("[")[0])
        if not identifiers:
            return None
        target = identifiers[-1]
        if target == "activeFlags":
            changed = next((token for token in GSIM_IDENTIFIER.findall(right)
                            if token.startswith("cond_")), "")
            if not changed:
                return None
            target = changed.removeprefix("cond_")
            purpose = "activation"
        elif "$NEXT" in target or "$NEXT" in right:
            purpose = "state_write"
        elif "$old$" in target:
            purpose = "persistent_load"
        elif target.startswith("cond_"):
            target = target.removeprefix("cond_")
            purpose = "boundary"
        else:
            purpose = "other"
        parts = target.split("__DOT__")
        module, instance = self.firrtl.owning_instance(tuple(parts[:-1]))
        # A local field containing the separator can also be an aggregate, so
        # the hierarchy is resolved through children in the input circuit.
        signal = parts[instance.count(".")].partition("$")[0]
        if signal not in self.firrtl.declarations[module] and not instance.count("."):
            return None
        return module, instance, purpose

    def statement_nodes(self):
        return ()

    def site_rows(self, virtual_lines):
        return ()


def dwarf_ranges(elf):
    """Read row intervals per DWARF sequence, where end_sequence owns no bytes."""
    names = {}
    previous = None
    current_file = None
    command = ["llvm-dwarfdump", "--debug-line", str(elf)]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        for raw in process.stdout:
            if raw.startswith(b"0x"):
                match = DWARF_ROW.match(raw)
                if match is None:
                    continue
                address = int(match[1], 16)
                if previous and address > previous[0]:
                    yield *previous, address
                if b"end_sequence" in raw:
                    previous = None
                    continue
                index = int(match[3])
                if index != current_file:
                    current_file = index
                    name = names.get(index, "")
                previous = (address, name, int(match[2])) if name else None
            elif raw.startswith(b"debug_line["):
                names.clear()
                current_file = None
                previous = None
            elif raw.startswith(b"file_names["):
                index = int(DWARF_FILE.match(raw.decode())[1])
                name_match = DWARF_NAME.match(next(process.stdout).decode().rstrip())
                if name_match is None:
                    raise ValueError(f"unexpected DWARF file table output for {elf}")
                names[index] = Path(name_match[1]).name
        if process.wait():
            raise RuntimeError(f"llvm-dwarfdump failed for {elf}")


class LineTable:
    def __init__(self, elf):
        self.starts = array("Q")
        self.ends = array("Q")
        self.files = array("I")
        self.lines = array("I")
        file_ids = {}
        self.file_names = []
        for start, file, line, end in dwarf_ranges(elf):
            if file not in file_ids:
                file_ids[file] = len(self.file_names)
                self.file_names.append(file)
            file_id = file_ids[file]
            if (self.ends and self.ends[-1] == start and self.files[-1] == file_id
                    and self.lines[-1] == line):
                self.ends[-1] = end
                continue
            self.starts.append(start)
            self.ends.append(end)
            self.files.append(file_id)
            self.lines.append(line)
        if not self.starts:
            raise ValueError(f"no linked DWARF rows in {elf}")
        if any(self.starts[index - 1] > start for index, start in enumerate(self.starts) if index):
            order = sorted(range(len(self.starts)), key=self.starts.__getitem__)
            self.starts = array("Q", (self.starts[index] for index in order))
            self.ends = array("Q", (self.ends[index] for index in order))
            self.files = array("I", (self.files[index] for index in order))
            self.lines = array("I", (self.lines[index] for index in order))

    def at_index(self, index, address):
        if index >= 0 and address < self.ends[index]:
            return self.file_names[self.files[index]], self.lines[index]
        return "", 0


def inline_call_ranges(elf, source_files):
    """Read linked PC ranges of inline DIEs with a provenance call site."""
    def locations(attributes):
        file = ""
        line = low = high = 0
        ranges = []
        for attribute in attributes:
            if match := DWARF_INLINE_FILE.match(attribute):
                file = Path(match[1].decode(errors="replace")).name
                if file not in source_files:
                    return
            elif match := DWARF_INLINE_LINE.match(attribute):
                line = int(match[1])
            elif match := DWARF_PC.match(attribute):
                if match[1] == b"low":
                    low = int(match[2], 16)
                else:
                    high = int(match[2], 16)
            elif match := DWARF_INTERVAL.match(attribute):
                ranges.append((int(match[1], 16), int(match[2], 16)))
        if file and line:
            for start, end in ranges or [(low, high)]:
                if 0 < start < end:
                    yield start, end, (file, line)

    command = ["llvm-dwarfdump", "--debug-info", str(elf)]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        attributes = None
        for row in process.stdout:
            if row.startswith(b"0x") and (match := DWARF_DIE.match(row)):
                if attributes:
                    yield from locations(attributes)
                attributes = [] if match[1] == b"DW_TAG_inlined_subroutine" else None
            elif attributes is not None:
                attributes.append(row.strip())
        if attributes:
            yield from locations(attributes)
        if process.wait():
            raise RuntimeError(f"llvm-dwarfdump --debug-info failed for {elf}")


class InlineCallSites:
    def __init__(self, ranges):
        # Only intervals with exactly one distinct call site can contribute.
        changes = defaultdict(Counter)
        for start, end, site in ranges:
            changes[start][site] += 1
            changes[end][site] -= 1
        self.starts = []
        self.sites = []
        active = Counter()
        for address, updates in sorted(changes.items()):
            active.update(updates)
            for site in updates:
                if not active[site]:
                    del active[site]
            selected = next(iter(active)) if len(active) == 1 else None
            if not self.sites or selected != self.sites[-1]:
                self.starts.append(address)
                self.sites.append(selected)

    def at(self, address):
        index = bisect_right(self.starts, address) - 1
        return self.sites[index] if index >= 0 else None


def executable_segments(elf):
    """Translate perf DSO file offsets to ELF virtual addresses via PT_LOAD."""
    output = subprocess.check_output(["readelf", "-lW", str(elf)], text=True)
    segments = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 8 or fields[0] != "LOAD" or "E" not in fields[6:-1]:
            continue
        offset, address, _, size = (int(field, 16) for field in fields[1:5])
        segments.append((offset, offset + size, address))
    if not segments:
        raise ValueError(f"no executable segments in {elf}")
    return segments


def category(origin, file, section, symbol):
    if origin:
        if origin.synthetic:
            return "synthetic"
        if origin.module and origin.line:
            return "source"
        if origin.module and origin.generated_file:
            return "module_source"
        return "model_unmapped"
    if section.startswith(".plt") or section in (".init", ".fini"):
        return "compiler_glue"
    lower_file, lower_symbol = file.lower(), symbol.lower()
    if (any(namespace in lower_symbol for namespace in ("grh_runtime", "f54_runtime"))
            or lower_file.endswith(("_runtime.cpp", "_runtime.hpp"))
            or lower_file in {"stl_algobase.h", "stl_iterator.h", "string_view", "bit", "array"}):
        return "runtime_library"
    if "grhsim_" in lower_symbol and (lower_file.endswith("_api.cpp") or "4impl" not in lower_symbol):
        return "compiler_glue"
    if ("grhsim_" in lower_file or "grhsim_" in lower_symbol or GSIM_FILE.fullmatch(file)
            or "ssimtop" in lower_symbol or "srob" in lower_symbol):
        return "model_unmapped" if file and file not in VIRTUAL_SOURCES else "model_compiler_glue"
    if lower_symbol.startswith(("_start", "_init", "_fini", "__cxa_", "__libc_", "_dl_",
                                 "__do_global", "deregister_tm_", "register_tm_", "frame_dummy")):
        return "compiler_glue"
    if (lower_file.endswith((".hpp", ".h")) or lower_file.startswith(("stl_", "basic_"))
            or lower_symbol.startswith(("_zst", "_znst", "_zdl", "_znw", "__gnu_", "fst", "lz4"))):
        return "runtime_library"
    return "driver"


def instruction_parts(assembly):
    parts = assembly.partition(b"#")[0].split(None, 1)
    return parts[0], tuple(OPERAND.split(parts[1].strip())) if len(parts) == 2 else ()


def combined_origin(origins, purpose):
    contributors = {source for origin in origins for source in contributor_keys(origin.sources)}
    if len(contributors) < 2:
        return None
    ordered = sorted(contributors, key=lambda source: (source[2], source[3], source[1], source[0]))
    module, instance, fir_file, fir_line = ordered[0]
    primary = next((origin for origin in origins
                    if (origin.module, origin.instance, origin.file, origin.line) == ordered[0]), origins[0])
    return replace(primary, module=module, instance=instance, file=fir_file, line=fir_line,
                   purpose=purpose, sources="|".join("@".join(map(str, source)) for source in ordered),
                   truncated=sum(origin.truncated for origin in set(origins)))


def machine_dataflow(mapper, rows):
    """Recover short x86-64 sequences whose line table points at adjacent code."""
    if not isinstance(mapper, ProvenanceMap):
        return rows, {}
    symbol = rows[0][4]
    function = function_name(symbol)
    if not function:
        return rows, {}
    instructions = [instruction_parts(row[2]) for row in rows]
    starts = {row[0]: index for index, row in enumerate(rows)}
    branch_targets = {int(match[1], 16) for row, (opcode, _) in zip(rows, instructions)
                      if opcode.startswith(b"j") and (match := BRANCH_PC.match(row[2]))}
    overrides = {}

    def set_origin(index, origin, method, site_index):
        if origin:
            overrides[index] = origin, method, rows[site_index][5], rows[site_index][6]

    def direct_target(index):
        if match := CALL_TARGET.search(rows[index][2]):
            symbol = match[1].decode(errors="replace")
            if function_name(symbol) != function:
                return mapper.function_scope(symbol)
        return None, ("", 0)

    # A dispatch word is observable as the fixed model field written by the
    # clear-selected-bit path. Compound activity stores to that same field can
    # lose the source line during loop merging.
    active_fields = set()
    model_base = b"%rdi"
    if function.startswith("compute_word_"):
        for opcode, operands in instructions[:40]:
            if opcode == b"movq" and len(operands) == 2 and operands[0] == b"%rdi":
                if operands[1] in (b"%rbx", b"%rbp", b"%r12", b"%r13", b"%r14", b"%r15"):
                    model_base = operands[1]
                    break
        for index, (opcode, operands) in enumerate(instructions):
            if opcode != b"btrq" or len(operands) != 2:
                continue
            for following_op, following_operands in instructions[index + 1:index + 5]:
                if (following_op == b"movq" and len(following_operands) == 2
                        and following_operands[0] == operands[1] and FIXED_MEMORY.fullmatch(following_operands[1])):
                    active_fields.add(following_operands[1])
                    break

    definitions = {}
    for index, (opcode, operands) in enumerate(instructions):
        row = rows[index]
        origin = row[7]
        if row[0] in branch_targets:
            definitions.clear()
        if row[-1] or opcode.startswith(b"nop"):
            continue
        if opcode.startswith((b"call", b"jmp")):
            target, site = direct_target(index)
            if target:
                call = replace(target, purpose="call")
                overrides[index] = call, "direct_model_call", *site
                for setup in range(index - 1, max(-1, index - 6), -1):
                    setup_op, setup_args = instructions[setup]
                    if (not setup_op.startswith((b"mov", b"lea")) or len(setup_args) != 2
                            or setup_args[-1] not in (b"%rdi", b"%rsi", b"%rdx", b"%edi", b"%esi", b"%edx")):
                        break
                    overrides[setup] = call, "model_call_arguments", *site
            elif function.startswith("compute_word_") and opcode.startswith(b"jmp"):
                branch = BRANCH_PC.match(row[2])
                destination = starts.get(int(branch[1], 16)) if branch else None
                if destination is not None:
                    branch_origin = rows[destination][7]
                    previous_call = index > 0 and instructions[index - 1][0].startswith(b"call")
                    previous_target, previous_site = direct_target(index - 1) if previous_call else (None, ("", 0))
                    if previous_target and previous_target.node:
                        overrides[index] = replace(previous_target, purpose="dispatch"), "dispatch_return", *previous_site
                    elif previous_call or (branch_origin and branch_origin.purpose == "dispatch"):
                        scoped, site = mapper.function_scope(symbol)
                        if scoped:
                            overrides[index] = replace(scoped, purpose="dispatch"), "dispatcher_branch", *site
        if opcode.startswith((b"j", b"call", b"ret")):
            definitions.clear()
            continue
        if not operands:
            continue
        if origin and origin.line and origin.purpose in ("operation", "boundary", "persistent_load"):
            if (opcode.startswith(b"vmov") and len(operands) == 2 and b"(%rip)" in operands[0]
                    and (mask := ZERO_MASKED_VECTOR.fullmatch(operands[-1]))):
                defining = definitions.get(register_family(mask[2]))
                if defining is not None and instructions[defining][0].startswith(b"vpcmp"):
                    compare = rows[defining][7]
                    for following in range(index + 1, min(index + 6, len(rows))):
                        op, args = instructions[following]
                        if (rows[following][0] in branch_targets or op.startswith((b"j", b"call", b"ret"))
                                or (args and register_family(args[-1]) == register_family(mask[1]))):
                            break
                        if not op.startswith(b"vmov") or not args or args[0] != mask[1]:
                            continue
                        contributors = mapper.vector_storage_origins(symbol, origin, op, args, model_base)
                        if contributors:
                            merged = combined_origin((*contributors, origin), "operation")
                            set_origin(index, merged, "vector_mask_materialization", index)
                            if compare:
                                set_origin(defining, merged, "vector_mask_compare", defining)
                            break
            elif (opcode in (b"vmovd", b"vmovq") and len(operands) == 2
                  and VECTOR_REGISTER.fullmatch(operands[0]) and register_family(operands[1])
                  and (previous := definitions.get(register_family(operands[0]))) is not None
                  and instructions[previous][0].startswith(b"vpor") and rows[previous][6] == row[6]
                  and index - previous <= 4
                  and any(op.startswith((b"vextract", b"vpshuf")) and rows[step][6] == row[6]
                          for step, (op, _) in enumerate(instructions[max(0, previous - 8):previous],
                                                        max(0, previous - 8)))):
                reduction = mapper.reduction_origins(function, row[6])
                if reduction:
                    set_origin(index, combined_origin(reduction, "operation"), "vector_reduction_result", index)
            elif opcode.startswith(b"vmov") and function.startswith("compute_word_") and model_base != b"%rdi":
                contributors = mapper.vector_storage_origins(symbol, origin, opcode, operands, model_base)
                if contributors:
                    purpose = origin.purpose if VECTOR_REGISTER.fullmatch(operands[0]) else "persistent_load"
                    set_origin(index, combined_origin((*contributors, origin), purpose), "vector_storage_lanes", index)
        if function.startswith("p_input_batch_") and opcode.startswith((b"cmp", b"vpcmp", b"ptest", b"vptest")):
            if origin and origin.synthetic and origin.line and origin.purpose == "other":
                set_origin(index, replace(origin, purpose="boundary"), "input_boundary_compare", index)
            elif not origin or not origin.line:
                memory = next((operand for operand in operands if FIXED_MEMORY.fullmatch(operand)), None)
                for following in range(index + 1, min(index + 4, len(rows))):
                    op, args = instructions[following]
                    if not memory or rows[following][0] in branch_targets or op.startswith((b"j", b"call", b"ret")):
                        break
                    if op.startswith((b"mov", b"vmov")) and len(args) == 2 and args[-1] == memory:
                        publication = rows[following][7]
                        if publication and publication.line and publication.purpose == "boundary":
                            set_origin(index, publication, "input_boundary_compare", following)
                        break
        if opcode == b"movq" and len(operands) == 2 and operands[-1] in active_fields:
            prior = definitions.get(register_family(operands[0]))
            if prior is not None and index - prior <= 4 and instructions[prior][0] == b"orq":
                operation = overrides.get(prior, (rows[prior][7],))[0]
                if operation and operation.line and operation.purpose in ("boundary", "activity"):
                    set_origin(index, replace(operation, purpose="activity"), "activity_word_store", prior)
        dest = register_family(operands[-1])
        if not dest and (mask := ZERO_MASKED_VECTOR.fullmatch(operands[-1])):
            dest = register_family(mask[1])
        if not dest or opcode.startswith((b"cmp", b"test", b"push", b"bt")):
            continue
        if opcode.startswith(b"set") and origin:
            prior = definitions.get(dest)
            if prior is not None and index - prior <= 18:
                old_opcode, old_operands = instructions[prior]
                if old_opcode.startswith(b"xor") and len(old_operands) == 2 and old_operands[0] == old_operands[1]:
                    set_origin(prior, origin, "boolean_materialization", index)
        if opcode.startswith(b"cmov") and origin:
            for register in {register_family(operand) for operand in operands} - {None}:
                prior = definitions.get(register)
                if prior is None or index - prior > 25:
                    continue
                old_opcode, old_operands = instructions[prior]
                if old_opcode.startswith(b"xor") and len(old_operands) == 2 and old_operands[0] == old_operands[1]:
                    purpose = origin.purpose if origin.purpose in ("activity", "boundary", "state_write") else "operation"
                    set_origin(prior, replace(origin, purpose=purpose), "conditional_materialization", index)
        if opcode.startswith((b"or", b"and")) and origin and origin.purpose == "activity":
            related = [origin]
            for operand in operands:
                prior = definitions.get(register_family(operand))
                if prior is None or index - prior > 20:
                    continue
                prior_origin = overrides.get(prior, (rows[prior][7],))[0]
                if prior_origin and prior_origin.line and prior_origin.purpose in ("activity", "boundary"):
                    related.append(prior_origin)
            if len(related) > 1:
                set_origin(index, combined_origin(related, "activity"), "merged_activity", index)
        definitions[dest] = index
    return rows, overrides


def disassembly_origins(elf, lines, mapper, symbol_ends, bounds):
    raw = disassembly(elf, lines, mapper, symbol_ends, bounds)
    for _, group in groupby(raw, key=lambda row: (row[3], row[4])):
        rows, overrides = machine_dataflow(mapper, list(group))
        for index, row in enumerate(rows):
            yield *row, overrides.get(index)


def model_instruction_origin(mapper, asm, section, symbol, file, origin, method, source_file, source_line):
    current, current_site = mapper.function_scope(symbol)
    opcode = asm.split(None, 1)[0]
    if opcode.startswith((b"call", b"jmp")) and (match := CALL_TARGET.search(asm)):
        target, site = mapper.function_scope(match[1].decode(errors="replace"))
        if target and function_name(symbol) != function_name(match[1].decode(errors="replace")):
            return replace(target, purpose="call"), "direct_model_call", *site
    if current:
        if opcode.startswith((b"push", b"pop", b"ret", b"leave")) or opcode == b"vzeroupper" or STACK_ADJUST.match(asm):
            return replace(current, purpose="call"), "function_frame", *current_site
        if opcode.startswith(b"mov") and (not origin or origin.purpose != "array_memory"):
            _, operands = instruction_parts(asm)
            if len(operands) == 2 and any(STACK_OPERAND.fullmatch(item) for item in operands):
                return replace(current, purpose="call"), "function_frame", *current_site
        if not origin or (origin.synthetic and origin.purpose in ("call", "dispatch", "other")
                          and (not origin.line or current.purpose == "dispatch" and not origin.node and not current.node)):
            role = category(None, file, section, symbol)
            if origin or role in ("model_unmapped", "model_compiler_glue"):
                return current, "generated_function_scope", *current_site
    if origin and opcode.startswith(b"vmov"):
        opcode, operands = instruction_parts(asm)
        candidates = mapper.vector_storage_origins(symbol, origin, opcode, operands)
        if candidates:
            purpose = origin.purpose if VECTOR_REGISTER.fullmatch(operands[0]) else "persistent_load"
            combined = combined_origin((*candidates, origin), purpose)
            if combined:
                return combined, "vector_storage_lanes", source_file, source_line
    if origin and origin.purpose == "persistent_load" and opcode.startswith((b"cmov", b"set", b"movz", b"movs")):
        _, operands = instruction_parts(asm)
        if operands and all(REGISTER.fullmatch(operand) for operand in operands):
            return replace(origin, purpose="operation"), "register_operation", source_file, source_line
    if origin and function_name(symbol) in ("activateValue", "activateState", "activateBackward"):
        return replace(origin, purpose="activity"), "activation_helper", source_file, source_line
    if (origin and origin.purpose == "operation" and opcode.startswith((b"mov", b"vmov"))
            and not opcode.startswith((b"movabs", b"movbe"))):
        _, operands = instruction_parts(asm)
        if (len(operands) == 2 and FIXED_MEMORY.fullmatch(operands[0])
                and b"%rip" not in operands[0] and REGISTER.fullmatch(operands[1])):
            return replace(origin, purpose="persistent_load"), "machine_load", source_file, source_line
    return origin, method, source_file, source_line


def text_symbol_ends(elf, function_files=None):
    ends = {}
    files = {}
    command = ["llvm-nm", "--print-size", "--defined-only", str(elf)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        for row in process.stdout:
            match = TEXT_SYMBOL.match(row)
            if match:
                start = int(match[1], 16)
                size = int(match[2], 16)
                if size:
                    ends[start] = max(ends.get(start, 0), start + size)
                    if function_files:
                        file = function_files.get(function_name(row[match.end():].strip()))
                        if file:
                            files[start] = file
        if process.wait():
            raise RuntimeError(f"llvm-nm failed for {elf}")
    return ends, files


def disassembly_bounds(segments, symbols, symbol_files, workers):
    """Prefer linked translation-unit boundaries and keep functions intact."""
    addresses = sorted(symbols)
    translation_units = []
    previous = None
    for address in sorted(symbol_files):
        file = symbol_files[address]
        if file != previous:
            translation_units.append(address)
            previous = file
    begin = min(base for _, _, base in segments)
    end = max(base + limit - start for start, limit, base in segments)
    cuts = [begin]
    for index in range(1, workers):
        target = begin + index * (end - begin) // workers
        position = bisect_right(addresses, target)
        if position < len(addresses) and cuts[-1] < addresses[position] < end:
            cut = addresses[position]
            unit = bisect_right(translation_units, target)
            if unit < len(translation_units):
                candidate = translation_units[unit]
                if candidate - target < (end - begin) // (4 * workers):
                    cut = candidate
            cuts.append(cut)
    cuts.append(end)
    return list(zip(cuts, cuts[1:]))


def disassembly(elf, lines, mapper, symbol_ends, bounds=None):
    command = ["llvm-objdump", "-d", "--disassemble-zeroes", str(elf)]
    if bounds:
        command.extend((f"--start-address={bounds[0]}", f"--stop-address={bounds[1]}"))
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        section = symbol = previous_file = ""
        previous_line = 0
        previous_index = -2
        index = bisect_right(lines.starts, bounds[0]) - 1 if bounds else -1
        origin = None
        last_address = -1
        symbol_end = None
        for raw in process.stdout:
            if raw.startswith(b" "):
                match = INSTRUCTION.match(raw.rstrip(b"\n"))
                if match is None:
                    continue
                address = int(match[1], 16)
                if address < last_address:
                    index = bisect_right(lines.starts, address) - 1
                else:
                    while index + 1 < len(lines.starts) and lines.starts[index + 1] <= address:
                        index += 1
                last_address = address
                if index != previous_index or index >= 0 and address >= lines.ends[index]:
                    previous_index = index
                    file, line = lines.at_index(index, address)
                    if (file, line) != (previous_file, previous_line):
                        previous_file, previous_line = file, line
                        origin = mapper.at(file, line)
                width = (len(match[2]) + 1) // 3
                assembly = match[3]
                padding = bool(symbol_end is not None and address >= symbol_end)
                yield address, width, assembly, section, symbol, previous_file, previous_line, origin, padding
            elif raw.startswith(b"Disassembly"):
                match = SECTION.match(raw)
                section = match[1].decode() if match else ""
                symbol = ""
                symbol_end = None
            elif raw and raw[:1] in b"0123456789abcdef":
                match = SYMBOL.match(raw.rstrip())
                if match:
                    symbol = match[1].decode(errors="replace")
                    symbol_end = symbol_ends.get(int(raw.split(b" ", 1)[0], 16))
        if process.wait():
            raise RuntimeError(f"llvm-objdump failed for {elf}")


def metric_event(event):
    if event.startswith("instructions"):
        return "instructions"
    if event.startswith(("ibs_op", "cycles")):
        return "cycles"
    return ""


def record_fields(line):
    return dict(field.split("=", 1) for field in line.split() if "=" in field)


def overhead(purpose):
    return purpose in OVERHEAD


@dataclass
class SampleRun:
    path: Path
    sim_cycles: int
    totals: dict
    window: tuple | None = None
    elf: str = ""
    running: dict | None = None
    digest: str = ""
    fraction: float = 1.0

    def samples(self):
        window = self.window
        if self.fraction < 1 and window:
            window = (window[0], window[0] + (window[1] - window[0]) * self.fraction)
        if self.path.suffix == ".tsv":
            for row in tsv_rows(self.path):
                if window and "time" in row:
                    timestamp = float(row["time"])
                    if not window[0] <= timestamp < window[1]:
                        continue
                yield row["event"], int(row["period"]), row["ip"], row.get("sym", ""), row["dso"]
            return
        command = ["perf", "script", "--ns", "--no-demangle", "--show-lost-events",
                   "-i", str(self.path.resolve()), "-F", "time,event,period,ip,sym,dso,dsoff"]
        lost = 0
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True,
                              cwd=self.path.parent) as process:
            for line in process.stdout:
                match = PERF_ROW.match(line)
                if match is None:
                    if "LOST" in line.upper():
                        lost += 1
                    continue
                timestamp, period, event, ip, symbol, dso = match.groups()
                if window and not window[0] <= float(timestamp) < window[1]:
                    continue
                yield event, int(period), ip, symbol, dso
            if process.wait():
                raise RuntimeError(f"perf script failed for {self.path}")
        if lost:
            raise ValueError(f"{lost} lost-event records in {self.path}")


def sample_run(directory):
    window_file = directory / "window.json"
    window = json.loads(window_file.read_text()) if window_file.exists() else {}
    path = directory / "samples.tsv"
    if not path.exists():
        path = directory / "perf.data"
    if not path.is_file():
        raise ValueError(f"no samples.tsv or perf.data in {directory}")
    metadata_file = directory / "metadata.json"
    metadata = json.loads(metadata_file.read_text()) if metadata_file.exists() else {}
    if metadata.get("returncode", 0):
        raise ValueError(f"sampling failed in {directory}")
    elf = metadata.get("sample_dso", "")
    digest = metadata.get("elf_sha256", metadata.get("sha256", ""))
    run_log = directory / "run.log"
    if run_log.exists():
        fields = {}
        for line in run_log.read_text().splitlines():
            if line.startswith("ROB_MEASURE segment=steady "):
                fields = record_fields(line)
        if fields:
            period = int(fields["cycles"])
            totals = {"instructions": int(fields["instructions"]), "cycles": int(fields["cpu_cycles"])}
            running = 100 * int(fields["perf_running_ns"]) / int(fields["perf_enabled_ns"])
            profile_window = None
            if path.suffix != ".tsv":
                if "start_ns" in window:
                    profile_window = (window["start_ns"] / 1e9, window["end_ns"] / 1e9)
                else:
                    match = re.search(r"ROB_PROFILE start_ns=(\d+) end_ns=(\d+)", run_log.read_text())
                    if match is None:
                        raise ValueError(f"ROB sample window is missing in {directory}")
                    profile_window = (int(match[1]) / 1e9, int(match[2]) / 1e9)
            return SampleRun(path, period, totals, profile_window, elf,
                             {"instructions": running, "cycles": running}, digest)
    sim_cycles = int(window["sim_cycles"])
    totals = {metric_event(event): count * sim_cycles
              for event, count in window["per_sim_cycle"].items() if metric_event(event)}
    if "start_ns" in window:
        profile_window = (window["start_ns"] / 1e9, window["end_ns"] / 1e9)
    else:
        profile_window = (window["start_time"], window["end_time"])
    return SampleRun(path, sim_cycles, totals, profile_window, elf,
                     window.get("minimum_running_percent"), digest)


def collected_samples(args, segments):
    runs = [sample_run(directory) for directory in args.run]
    if args.sample:
        if args.sim_cycles is None:
            raise ValueError("--sample also requires --sim-cycles")
        totals = {event: total for event, total in (("instructions", args.instructions), ("cycles", args.cycles))
                  if total is not None}
        runs.append(SampleRun(args.sample, args.sim_cycles, totals))
    weights = defaultdict(Counter)
    counts = Counter()
    details = []
    digest = ""
    for run in runs:
        if getattr(args, "pilot_fraction", None):
            if not run.window:
                raise ValueError("--pilot-fraction requires a saved PMU time window")
            run.fraction = args.pilot_fraction
        if run.digest:
            if not digest:
                with args.elf.open("rb") as binary:
                    digest = hashlib.file_digest(binary, "sha256").hexdigest()
            if digest != run.digest:
                raise ValueError(f"sampling ELF digest for {run.path} differs from {args.elf}")
        by_event = defaultdict(Counter)
        totals = Counter()
        names = set(args.sample_dso) | {args.elf.name, Path(run.elf).name}
        for event, period, ip, symbol, descriptor in run.samples():
            metric = metric_event(event)
            if not metric:
                continue
            offset = DSO_OFFSET.match(descriptor)
            file = offset[1] if offset else descriptor
            name = Path(file).name
            if name in names:
                if offset:
                    value = int(offset[2], 16)
                    address = next((value - start + base for start, end, base in segments
                                    if start <= value < end), None)
                else:
                    address = int(ip, 16)
                key = (address, "main_elf") if address is not None else (None, "sample_no_elf_address")
            elif name.startswith(("riscv64-nemu-", "nemu-", "libnemu")):
                key = (None, "nemu")
            elif name.endswith(".so") or ".so." in name:
                key = (None, "runtime_library")
            else:
                key = (None, "external_dso")
            by_event[metric][key] += period
            totals[metric] += period
        if not totals:
            raise ValueError(f"no in-window instruction or CPU cycle samples in {run.path}")
        for event, event_total in totals.items():
            count = run.totals.get(event)
            if count is None or count <= 0 or event_total <= 0 or run.sim_cycles <= 0:
                raise ValueError(f"missing or invalid PMU normalization for {event} in {run.path}")
            scale = count / (event_total * run.sim_cycles)
            for address, period in by_event[event].items():
                weights[event][address] += period * scale
            counts[event] += 1
        details.append({"path": str(run.path), "sim_cycles": run.sim_cycles, "window": run.window,
                        "pmu_totals": run.totals, "sample_period_sum": dict(totals),
                        "running_percent": run.running, "elf_sha256": run.digest})
        if run.fraction < 1:
            details[-1]["pilot_window_fraction"] = run.fraction
    addresses = defaultdict(lambda: [0.0, 0.0])
    for index, event in enumerate(("instructions", "cycles")):
        for key, weight in weights[event].items():
            addresses[key][index] = weight / counts[event]
    return addresses, details


def fir_lines(path, wanted):
    if not wanted or not path or not path.is_file():
        return {}
    result = {}
    with path.open() as stream:
        for line, text in enumerate(stream, 1):
            if line in wanted:
                result[line] = text.strip()
                if len(result) == len(wanted):
                    break
    return result


def analysis_key(origin, role):
    if origin:
        return (origin.module or "<" + role + ">", origin.instance, origin.file, origin.line, origin.purpose)
    return ("<" + role + ">", "", "", 0, role)


def add_metrics(destination, values):
    destination[0] += values[0]
    destination[1] += values[1]
    destination[2] += values[2]
    destination[3] += values[3]


def empty_metrics():
    return [0, 0, 0.0, 0.0]


def sorted_metrics(metrics, measure=0):
    return sorted(metrics, key=lambda key: (-metrics[key][measure], key))


def render_coverage(totals, tasks, attributed, multiple, multiple_by_method, source_less):
    covered = MODEL_CATEGORIES[:3]
    sum_metrics = lambda groups: [sum(totals[role][index] for role in groups) for index in range(4)]
    covered_values = sum_metrics(covered)
    model_values = sum_metrics(MODEL_CATEGORIES)
    return {
        "categories": {name: dict(zip(METRICS, value)) for name, value in sorted(totals.items())},
        "model": dict(zip(METRICS, model_values)),
        "model_unmapped_fraction": {
            name: 1 - have / full if full else None
            for name, have, full in zip(METRICS, covered_values, model_values)
        },
        "attribution": {name: dict(zip(METRICS, value)) for name, value in sorted(attributed.items())},
        "model_multi_source": dict(zip(METRICS, multiple)),
        "model_multi_source_fraction": {
            name: part / full if full else None
            for name, part, full in zip(METRICS, multiple, model_values)
        },
        "model_multi_source_by_method": {
            name: dict(zip(METRICS, values)) for name, values in sorted(multiple_by_method.items())
        },
        "synthetic_without_fir_source": dict(zip(METRICS, source_less)),
        "sample_runs": tasks,
    }


def audit_rows(audit, firrtl, mapper, selected):
    fir_locations = defaultdict(set)
    for key in selected:
        origin = audit[key][2]
        if origin:
            fir_locations[origin.file].add(origin.line)
            for _, _, file, line in contributor_keys(origin.sources)[:24]:
                fir_locations[file].add(line)
    fir_text = {file: fir_lines(firrtl.path if firrtl and firrtl.path.name == Path(file).name
                                else Path(file), locations)
                for file, locations in fir_locations.items() if file}
    virtual_lines = {audit[key][9] for key in selected if audit[key][8] == mapper.virtual_source}
    sites = defaultdict(list)
    wanted = defaultdict(set)
    for row in mapper.site_rows(virtual_lines):
        sites[int(row["line"])].append(row)
        wanted[row["cpp_file"]].add(int(row["cpp_line"]))
    for key in selected:
        origin = audit[key][2]
        if origin and origin.generated_file:
            wanted[origin.generated_file].add(origin.generated_line)
    cpp = {file: fir_lines(mapper.sources_dir / file, locations) for file, locations in wanted.items()}
    for index, key in enumerate(selected, 1):
        weight, asm, origin, file, line, symbol, role, method, source_file, source_line, shared = audit[key]
        generated = ""
        candidates = sites.get(source_line, ()) if source_file == mapper.virtual_source else ()
        matches = [row for row in candidates if row["function"] == function_name(symbol)]
        if matches:
            generated = " | ".join(
                f"{row['cpp_file']}:{row['cpp_line']} {cpp[row['cpp_file']].get(int(row['cpp_line']), '')}"
                for row in matches[:3])
        elif origin and origin.generated_file:
            generated = cpp[origin.generated_file].get(origin.generated_line, "")
        location = (origin.module, origin.instance, origin.file, origin.line, origin.scala, origin.purpose,
                    origin.generated_file, origin.generated_line, origin.sources, origin.truncated) if origin else (
                    "", "", "", 0, "", "", "", 0, "", 0)
        source_texts = " | ".join(
            f"{module}:{lineno} {fir_text.get(path, {}).get(lineno, '').partition(' @[')[0]}"
            for module, _, path, lineno in contributor_keys(origin.sources)[:24]
        ) if origin else ""
        yield (index, hex(key), weight, asm, symbol, file, line, role, *location,
               fir_text.get(origin.file, {}).get(origin.line, "") if origin else "", generated,
               len(matches), "", "", method, source_file, source_line, source_texts, shared)


def metric_map():
    return defaultdict(empty_metrics)


@dataclass
class Analysis:
    grouped: dict = field(default_factory=metric_map)
    split: dict = field(default_factory=metric_map)
    totals: dict = field(default_factory=metric_map)
    attributed: dict = field(default_factory=metric_map)
    multiple: list = field(default_factory=empty_metrics)
    multiple_by_method: dict = field(default_factory=metric_map)
    source_less: list = field(default_factory=empty_metrics)
    locations: dict = field(default_factory=dict)
    split_locations: dict = field(default_factory=dict)
    shared_totals: dict = field(default_factory=metric_map)
    sampled_modules: dict = field(default_factory=Counter)
    sampled_split_modules: dict = field(default_factory=Counter)
    sampled_shared: dict = field(default_factory=Counter)
    audit: dict = field(default_factory=dict)
    ip_rows: list = field(default_factory=list)


def scan_instructions(args, mapper, addresses, lines, inline, symbol_ends, bounds=None):
    analysis = Analysis()
    grouped, split = analysis.grouped, analysis.split
    if not isinstance(mapper, ProvenanceMap):
        split = None
    default_dynamic = (0.0, 0.0)
    previous_identity = None
    for address, width, asm, section, symbol, file, line, origin, padding, override in disassembly_origins(
            args.elf, lines, mapper, symbol_ends, bounds):
        dynamic = addresses.pop(address, default_dynamic)
        method = "unmapped"
        source_file, source_line = "", 0
        if padding:
            origin = None
        elif origin:
            method = "dwarf_line"
            source_file, source_line = file, line
        elif inline is not None and (site := inline.at(address)) and (origin := mapper.at(*site)):
            method = "dwarf_inline_call"
            source_file, source_line = site
        if override:
            origin, method, source_file, source_line = override
        elif not padding and isinstance(mapper, ProvenanceMap):
            origin, method, source_file, source_line = model_instruction_origin(
                mapper, asm, section, symbol, file, origin, method, source_file, source_line)
        identity = (origin, file, section, symbol, padding)
        if identity != previous_identity:
            previous_identity = identity
            role = "compiler_padding" if padding else category(origin, file, section, symbol)
            key = analysis_key(origin, role)
            instruction_total = grouped[key]
            coverage_total = analysis.totals[role]
            contributions = contributor_keys(origin.sources) if origin and split is not None else ()
            split_keys = tuple((*source, key[-1]) for source in contributions) if contributions else (key,)
            split_destinations = [split[key] for key in split_keys] if split is not None else ()
        values = (1, width, *dynamic)
        add_metrics(coverage_total, values)
        if role == "synthetic" and not origin.line:
            add_metrics(analysis.source_less, values)
        shared_function = ""
        if origin and not origin.node and method in ("generated_function_scope", "function_frame", "dispatcher_branch"):
            function = function_name(symbol)
            if mapper.shared_dispatch_nodes(function):
                shared_function = function
        if shared_function:
            add_metrics(analysis.shared_totals[(shared_function, origin.purpose)], values)
            method = "shared_dispatch_scope"
        else:
            add_metrics(instruction_total, values)
        if split is not None and not shared_function:
            weight = len(split_keys)
            if weight > 1:
                add_metrics(analysis.multiple, values)
                add_metrics(analysis.multiple_by_method[method], values)
                divided = tuple(value / weight for value in values)
            else:
                divided = values
            for destination in split_destinations:
                add_metrics(destination, divided)
        if origin:
            add_metrics(analysis.attributed[method], values)
        if origin and origin.generated_file and (bounds is None or dynamic[0] or dynamic[1]):
            score = dynamic[0] + dynamic[1]
            old = analysis.locations.get(key)
            if old is None or score > old[0]:
                analysis.locations[key] = (score, origin)
            if split is not None:
                for split_key in split_keys:
                    old = analysis.split_locations.get(split_key)
                    if old is None or score > old[0]:
                        analysis.split_locations[split_key] = (score, origin)
        if dynamic[0] > 0 and bounds is not None:
            if shared_function:
                analysis.sampled_shared[(shared_function, origin.purpose)] += 1
            else:
                analysis.sampled_modules[key[0]] += 1
                for split_key in split_keys:
                    analysis.sampled_split_modules[split_key[0]] += 1 / len(split_keys)
        if (args.audit_size or args.ips) and (dynamic[0] or dynamic[1]):
            assembly = asm.decode(errors="replace").replace("\t", " ")
            if args.audit_size and dynamic[0] > 0 and role in MODEL_CATEGORIES:
                analysis.audit[address] = (dynamic[0], assembly, origin, file, line, symbol, role,
                                           method, source_file, source_line, shared_function)
            if args.ips:
                analysis.ip_rows.append((hex(address), width, symbol, file, line, role, *key,
                                         *dynamic, assembly, method, source_file, source_line,
                                         origin.sources if origin else "", len(split_keys), shared_function))
    return analysis


def unresolved_samples(analysis, samples):
    for role, dynamic in samples:
        values = (0, 0, *dynamic)
        key = analysis_key(None, role)
        add_metrics(analysis.grouped[key], values)
        add_metrics(analysis.totals[role], values)
        add_metrics(analysis.split[key], values)


def execute_analysis(args, mapper, firrtl=None):
    args.out.mkdir(parents=True, exist_ok=True)
    started = monotonic()
    segments = executable_segments(args.elf)
    addresses, tasks = collected_samples(args, segments)
    line_samples = {address: value for (address, _), value in addresses.items() if address is not None}
    other_samples = [(role, value) for (address, role), value in addresses.items() if address is None]
    del addresses
    lines = LineTable(args.elf)
    if getattr(args, "profile_top_only", False):
        print(f"provenance: indexed {len(lines.starts):,} DWARF line ranges in {monotonic() - started:.1f}s",
              file=sys.stderr, flush=True)
    inline = (InlineCallSites(inline_call_ranges(args.elf, mapper.entries))
              if isinstance(mapper, ProvenanceMap) else None)
    workers = getattr(args, "workers", 0)
    symbols, symbol_files = text_symbol_ends(args.elf, mapper.function_files if workers else None)
    if getattr(args, "profile_top_only", False):
        print(f"provenance: indexed inline calls and {len(symbols):,} text symbols in "
              f"{monotonic() - started:.1f}s total", file=sys.stderr, flush=True)
    if workers:
        execute_parallel(args, mapper, firrtl, tasks, lines, inline, symbols, segments,
                         symbol_files, line_samples, other_samples)
        return
    analysis = scan_instructions(args, mapper, line_samples, lines, inline, symbols)
    unresolved_samples(analysis, other_samples)
    unresolved_samples(analysis, (("sample_address_unresolved", value) for value in line_samples.values()))
    if not any(analysis.totals[role][0] for role in ("source", "module_source", "synthetic")):
        raise ValueError("ELF line table contains no locations attributable with the provided source map")
    write_shared_dispatch(args, mapper, analysis)
    write_tables(args, mapper, firrtl, analysis.grouped, analysis.locations)
    if isinstance(mapper, ProvenanceMap):
        write_tables(args, mapper, firrtl, analysis.split, analysis.split_locations, suffix="-split")
        write_paired_tables(args.out)
    write_analysis_evidence(args, mapper, firrtl, analysis, tasks)


def write_partition(path, grouped, locations):
    header = ("module", "fir_file", "fir_line", "purpose", *METRICS,
              "site_weight", "generated_file", "generated_line", "scala", "sources", "truncated")
    statements = metric_map()
    representatives = {}
    for (module, instance, file, line, purpose), values in grouped.items():
        if not line:
            continue
        key = (module, file, line, purpose)
        add_metrics(statements[key], values)
        location = locations.get((module, instance, file, line, purpose))
        if location and (key not in representatives or location[0] > representatives[key][0]):
            representatives[key] = location

    def rows():
        for key in sorted(statements):
            location = representatives.get(key)
            if location:
                weight, origin = location
                site = (weight, origin.generated_file, origin.generated_line, origin.scala,
                        origin.sources, origin.truncated)
            else:
                site = (0.0, "", "", "", "", 0)
            yield (*key, *statements[key], *site)

    write_tsv(path, header, rows())


def aggregate_partition(grouped):
    aggregated = metric_map()
    for (module, instance, _, _, purpose), values in grouped.items():
        add_metrics(aggregated[(module, instance, "", 0, purpose)], values)
    return aggregated


def scan_partition(args, mapper, lines, inline, symbols, index, bounds, samples):
    analysis = scan_instructions(args, mapper, samples, lines, inline, symbols, bounds)
    unresolved_samples(analysis, (("sample_address_unresolved", value) for value in samples.values()))
    for suffix, grouped, locations in (("", analysis.grouped, analysis.locations),
                                       ("-split", analysis.split, analysis.split_locations)):
        write_partition(args.out / f"partition-{index}{suffix}.tsv", grouped, locations)
    analysis.grouped = aggregate_partition(analysis.grouped)
    analysis.split = aggregate_partition(analysis.split)
    analysis.locations.clear()
    analysis.split_locations.clear()
    return analysis


_scan_context = None


def scan_work_item(work):
    return scan_partition(*_scan_context, *work)


def merge_metrics(destination, source):
    for key, values in source.items():
        add_metrics(destination[key], values)


def execute_parallel(args, mapper, firrtl, tasks, lines, inline, symbols, segments, symbol_files,
                     samples, other_samples):
    global _scan_context
    bounds = disassembly_bounds(segments, symbols, symbol_files, args.workers)
    if args.pilot_fraction:
        addresses = sorted(symbols)
        prefixes = []
        for start, end in bounds:
            target = start + int((end - start) * args.pilot_fraction)
            after = bisect_right(addresses, target)
            stop = min(end, addresses[after]) if after < len(addresses) else end
            if stop > start:
                prefixes.append((start, stop))
        bounds = prefixes
        write_json(args.out / "pilot-scope.json", {"sample_window_fraction": args.pilot_fraction,
                   "executable_ranges": bounds,
                   "scanned_bytes": sum(end - start for start, end in bounds)})
    partitions = [{} for _ in bounds]
    starts = [start for start, end in bounds]
    for address, values in samples.items():
        index = bisect_right(starts, address) - 1
        if index < 0 or address >= bounds[index][1]:
            other_samples.append(("sample_address_unresolved", values))
        else:
            partitions[index][address] = values
    samples.clear()
    analysis = Analysis()
    sys.stderr.write(f"provenance: scanning {len(bounds)} executable ranges\n")
    _scan_context = args, mapper, lines, inline, symbols
    try:
        with get_context("fork").Pool(len(bounds)) as pool:
            for index, scanned in enumerate(pool.imap(scan_work_item, (
                    (index, interval, partition)
                    for index, (interval, partition) in enumerate(zip(bounds, partitions))))):
                for field_name in ("grouped", "split", "totals", "attributed",
                                   "multiple_by_method", "shared_totals"):
                    merge_metrics(getattr(analysis, field_name), getattr(scanned, field_name))
                add_metrics(analysis.multiple, scanned.multiple)
                add_metrics(analysis.source_less, scanned.source_less)
                analysis.sampled_modules.update(scanned.sampled_modules)
                analysis.sampled_split_modules.update(scanned.sampled_split_modules)
                analysis.sampled_shared.update(scanned.sampled_shared)
                analysis.audit.update(scanned.audit)
                analysis.ip_rows.extend(scanned.ip_rows)
                sys.stderr.write(f"provenance: range {index + 1}/{len(bounds)} complete\n")
    finally:
        _scan_context = None
    unresolved_samples(analysis, other_samples)
    if not any(analysis.totals[role][0] for role in ("source", "module_source", "synthetic")):
        raise ValueError("ELF line table contains no locations attributable with the provided source map")

    # Shared dispatch uses all candidate nodes, including those in other ranges.
    # Allocate once across the whole image and merge its statements like a range.
    grouped, split = analysis.grouped, analysis.split
    analysis.grouped, analysis.split = metric_map(), metric_map()
    write_shared_dispatch(args, mapper, analysis)
    sides = []
    for suffix, target, source, locations, sampled in (
            ("", grouped, analysis.grouped, analysis.locations, analysis.sampled_modules),
            ("-split", split, analysis.split, analysis.split_locations, analysis.sampled_split_modules)):
        path = args.out / f"partition-dispatch{suffix}.tsv"
        write_partition(path, source, locations)
        merge_metrics(target, aggregate_partition(source))
        paths = [args.out / f"partition-{index}{suffix}.tsv" for index in range(len(bounds))]
        paths.append(path)
        attributed_lines = write_partitioned_statements(args.out, paths, suffix, args.profile_top_only)
        write_tables(args, mapper, firrtl, target, {}, suffix, attributed_lines)
        write_tsv(args.out / f"module-sampled-static{suffix}.tsv",
                  ("module", "sampled_static_instructions"), sorted(sampled.items()))
        sides.append((suffix, paths))
    if args.profile_top_only:
        selected = {(row["module"], row["fir_file"], int(row["fir_line"]))
                    for suffix, _ in sides for metric in ("instructions", "cycles")
                    for row in tsv_rows(args.out / f"top100-statements-{metric}{suffix}.tsv")}
        for suffix, paths in sides:
            write_partitioned_statements(args.out, paths, suffix, True, selected)
    for _, paths in sides:
        for path in paths:
            path.unlink()
    write_paired_tables(args.out)
    write_analysis_evidence(args, mapper, firrtl, analysis, tasks)


def partition_rows(path, selected=None):
    with path.open(newline="") as stream:
        rows = csv.reader(stream, delimiter="\t")
        next(rows)
        for module, file, line, purpose, *fields in rows:
            key = (module, file, int(line))
            if selected is not None and key not in selected:
                continue
            values = tuple(map(float, fields[:4]))
            weight = float(fields[4])
            yield (*key, purpose), values, weight, fields[5:]


STATEMENT_SITE_COLUMNS = ("generated_file", "generated_line", "scala", "sources", "truncated", "nodes",
                          "node_executions_per_cycle")


def write_partitioned_statements(out, paths, suffix, top_only=False, selected=None):
    tables = merge(*(partition_rows(path, selected) for path in paths), key=lambda row: row[0])
    attributed_lines = Counter()
    top_candidates = {2: [], 3: []}

    def combine(rows):
        values = empty_metrics()
        best = (-1.0, ("", "", "", "", 0))
        for _, metrics, weight, site in rows:
            add_metrics(values, metrics)
            if weight > best[0] or (weight == best[0] and site[0] and not best[1][0]):
                best = weight, site
        return values, best

    def purposes():
        for key, rows in groupby(tables, key=lambda row: row[0]):
            values, (weight, site) = combine(rows)
            yield key, values, weight, site

    statement_path = out / f"statements{suffix}.tsv"
    purpose_path = out / f"statement-purpose{suffix}.tsv"
    statement_temp = statement_path.with_suffix(".tsv.partial")
    purpose_temp = purpose_path.with_suffix(".tsv.partial")
    columns = ("module", "fir_file", "fir_line")
    header = (*columns, *METRICS, *STATEMENT_SITE_COLUMNS)
    publish = not top_only or selected is not None
    with statement_temp.open("w", newline="") as statement_stream, purpose_temp.open("w", newline="") as purpose_stream:
        statements = csv.writer(statement_stream, delimiter="\t", lineterminator="\n")
        purpose = csv.writer(purpose_stream, delimiter="\t", lineterminator="\n")
        statements.writerow(header)
        purpose.writerow((*columns, "purpose", *METRICS, *STATEMENT_SITE_COLUMNS))
        for key, contributions in groupby(purposes(), key=lambda row: row[0][:3]):
            def purpose_rows():
                for row in contributions:
                    if publish:
                        purpose.writerow((*row[0], *row[1], *row[3], "", ""))
                    yield row

            values, (_, site) = combine(purpose_rows())
            row = (*key, *values, *site, "", "")
            if publish:
                statements.writerow(row)
            attributed_lines[key[0]] += 1
            for metric, candidates in top_candidates.items() if selected is None else ():
                if values[metric] > 0 and not key[0].startswith("<"):
                    candidates.append((-values[metric], key, row))
                    if len(candidates) == 1024:
                        top_candidates[metric] = nsmallest(100, candidates)
    statement_temp.replace(statement_path)
    purpose_temp.replace(purpose_path)
    if selected is not None:
        return attributed_lines
    for metric, name in ((2, "instructions"), (3, "cycles")):
        rows = [row for _, _, row in nsmallest(100, top_candidates[metric])]
        for limit in (30, 100):
            write_tsv(out / f"top{limit}-statements-{name}{suffix}.tsv", header, rows[:limit])
    return attributed_lines


def write_shared_dispatch(args, mapper, analysis):
    if analysis.shared_totals:
        shared_rows = allocate_shared_dispatch(
            mapper, analysis.shared_totals, analysis.grouped, analysis.split, analysis.locations,
            analysis.split_locations, analysis.multiple, analysis.multiple_by_method,
            analysis.sampled_shared, analysis.sampled_modules, analysis.sampled_split_modules)
        write_tsv(args.out / "shared-dispatch.tsv",
                  ("function", "purpose", "node", "module", "instance", "fir_file", "fir_line",
                   "static_fraction", "dynamic_fraction", "sources", "truncated", *METRICS), shared_rows)


def write_analysis_evidence(args, mapper, firrtl, analysis, tasks):
    write_json(args.out / "coverage.json",
               render_coverage(analysis.totals, tasks, analysis.attributed, analysis.multiple,
                               analysis.multiple_by_method, analysis.source_less))
    audit = analysis.audit
    evidence = ("attribution_method", "attribution_file", "attribution_line")
    audit_header = ("sample", "address", "instructions_per_cycle", "assembly", "symbol",
                    "dwarf_file", "dwarf_line", "category", "module", "instance", "fir_file",
                    "fir_line", "scala", "purpose", "generated_file", "generated_line", "sources", "truncated",
                    "fir_text", "cpp_text", "cpp_site_candidates", "source_check", "purpose_check",
                    *evidence, "contributor_fir_text", "shared_dispatch_function")
    choices = sorted(audit)
    weights = [audit[key][0] for key in choices]
    for index, seed in enumerate((args.audit_seed or [53]) if args.audit_size else ()):
        selected = random.Random(seed).choices(choices, weights, k=args.audit_size) if choices else []
        rows = list(audit_rows(audit, firrtl, mapper, selected))
        write_tsv(args.out / f"audit-{seed}.tsv", audit_header, rows)
        if index == 0:
            write_tsv(args.out / "audit.tsv", audit_header, rows)
    if args.ips:
        header = ("address", "bytes", "symbol", "dwarf_file", "dwarf_line", "category",
                  "module", "instance", "fir_file", "fir_line", "purpose", *METRICS[2:], "assembly",
                  *evidence, "sources", "source_count", "shared_dispatch_function")
        write_tsv(args.out / "sampled-ips.tsv", header, analysis.ip_rows)


def allocate_shared_dispatch(mapper, shared_totals, grouped, split, locations, split_locations,
                             multiple, multiple_by_method, sampled_shared, sampled_modules,
                             sampled_split_modules):
    for (function, purpose), metrics in shared_totals.items():
        allocations = mapper.shared_dispatch_allocations(function)
        shared_sources = set()
        for node, origin, static_ratio, dynamic_ratio in allocations:
            values = tuple(value * ratio for value, ratio in
                           zip(metrics, (static_ratio, static_ratio, dynamic_ratio, dynamic_ratio)))
            key = (*analysis_key(origin, "synthetic")[:4], purpose)
            add_metrics(grouped[key], values)
            locations.setdefault(key, (0.0, origin))
            sources = contributor_keys(origin.sources) or (key[:4],)
            shared_sources.update(sources)
            hits = sampled_shared.get((function, purpose), 0) * static_ratio
            if hits:
                sampled_modules[key[0]] += hits
            for source in sources:
                split_key = (*source, purpose)
                add_metrics(split[split_key], tuple(value / len(sources) for value in values))
                split_locations.setdefault(split_key, (0.0, origin))
                if hits:
                    sampled_split_modules[split_key[0]] += hits / len(sources)
            yield (function, purpose, node, *key[:4], static_ratio, dynamic_ratio,
                   origin.sources, origin.truncated, *values)
        if len(shared_sources) > 1:
            add_metrics(multiple, metrics)
            add_metrics(multiple_by_method["shared_dispatch_scope"], metrics)


def write_tables(args, mapper, firrtl, grouped, locations, suffix="", partitioned_line_counts=None):
    names = {
        "modules": ("module",),
        "module-purpose": ("module", "purpose"),
        "instances": ("module", "instance"),
        "instance-purpose": ("module", "instance", "purpose"),
        "statements": ("module", "fir_file", "fir_line"),
        "statement-purpose": ("module", "fir_file", "fir_line", "purpose"),
    }
    table_keys = {name: tuple(("module", "instance", "fir_file", "fir_line", "purpose").index(key)
                              for key in columns) for name, columns in names.items()}
    tables = {name: defaultdict(empty_metrics) for name in names}
    statement_locations = {}
    attributed_lines = Counter() if partitioned_line_counts is None else partitioned_line_counts
    module_overhead = defaultdict(empty_metrics)
    for key, values in grouped.items():
        module, instance, file, line, purpose = key
        for name, indices in table_keys.items():
            if name.startswith("statement") and not line:
                continue
            if name.startswith("instance") and not instance:
                continue
            aggregate_key = tuple(key[index] for index in indices)
            add_metrics(tables[name][aggregate_key], values)
            if name.startswith("statement") and key in locations:
                location = locations[key]
                previous = statement_locations.get(aggregate_key)
                if previous is None or location[0] > previous[0]:
                    statement_locations[aggregate_key] = location
        if overhead(purpose):
            add_metrics(module_overhead[module], values)
    for module, _, _ in tables["statements"]:
        attributed_lines[module] += 1
    module_instances = Counter(module for module, instance in tables["instances"])
    if firrtl:
        for module in firrtl.modules:
            tables["modules"].setdefault((module,), empty_metrics())

    execution = {}
    if args.node_counts:
        execution = {row["node"]: int(row["executions"]) for row in tsv_rows(args.node_counts)}
        sim_cycles = args.node_cycles
        if sim_cycles is None or sim_cycles <= 0:
            raise ValueError("--node-counts requires positive --node-cycles")
    statement_nodes = defaultdict(set)
    if execution:
        for origin, node in mapper.statement_nodes():
            if suffix:
                for module, _, file, line in contributor_keys(origin.sources):
                    statement_nodes[(module, file, line)].add(node)
            elif origin.line:
                statement_nodes[(origin.module, origin.file, origin.line)].add(node)

    def rendered_row(name, key):
        metrics = tables[name][key]
        row = (*key, *metrics)
        if name == "modules":
            module, = key
            total = firrtl.statement_counts[module] if firrtl else attributed_lines[module]
            fractions = tuple(part / whole if whole else "" for part, whole in
                              zip(module_overhead[module], metrics))
            return (*row, total, attributed_lines[module], module_instances[module],
                    metrics[0] / total if total else "", *fractions)
        if name.startswith("statement"):
            location = statement_locations.get(key)
            origin = location[1] if location else None
            nodes = statement_nodes.get(key[:3], ())
            node_total = sum(execution.get(node, 0) for node in nodes) / args.node_cycles if nodes else ""
            return (*row, origin.generated_file if origin else "", origin.generated_line if origin else "",
                    origin.scala if origin else "", origin.sources if origin else "",
                    origin.truncated if origin else 0, ",".join(sorted(nodes)), node_total)
        return row

    module_extra = ("fir_statements", "attributed_fir_statements", "instances",
                    "static_instructions_per_fir_statement", *("overhead_" + name + "_fraction" for name in METRICS))
    statement_extra = ("generated_file", "generated_line", "scala", "sources", "truncated", "nodes",
                       "node_executions_per_cycle")
    for name, metrics in tables.items():
        if name.startswith("statement") and partitioned_line_counts is not None:
            continue
        columns = (*names[name], *METRICS)
        if name == "modules":
            columns += module_extra
        if name.startswith("statement"):
            columns += statement_extra
        write_tsv(args.out / f"{name}{suffix}.tsv", columns, (rendered_row(name, key)
                                                     for key in sorted_metrics(metrics)))
        limits = {"modules": (40,), "statements": (30, 100)}.get(name, ())
        for limit in limits:
            for measure, metric in ((2, "instructions"), (3, "cycles")):
                selected = [key for key in sorted_metrics(metrics, measure)
                            if not key[0].startswith("<") and metrics[key][measure] > 0][:limit]
                write_tsv(args.out / f"top{limit}-{name}-{metric}{suffix}.tsv", columns,
                          (rendered_row(name, key) for key in selected))


def write_paired_tables(out):
    for name, keys in (("modules", ("module",)), ("statements", ("module", "fir_file", "fir_line"))):
        selected = None
        if name == "statements":
            selected = {tuple(row[key] for key in keys)
                        for suffix in ("", "-split")
                        for row in tsv_rows(out / f"top30-statements-instructions{suffix}.tsv")}
        def paired_side(suffix):
            rows = {}
            for row in tsv_rows(out / f"{name}{suffix}.tsv"):
                key = tuple(row[column] for column in keys)
                if selected is None or key in selected:
                    rows[key] = row
                    if selected is not None and len(rows) == len(selected):
                        break
            return rows

        primary, split = (paired_side(suffix) for suffix in ("", "-split"))
        if selected is None:
            selected = primary.keys() | split.keys()
        values = [(key, tuple(table.get(key, {}).get(metric, "0")
                              for metric in METRICS for table in (primary, split)))
                  for key in selected]
        values.sort(key=lambda row: (-float(row[1][4]), -float(row[1][5]), row[0]))
        header = (*keys, *(f"{prefix}_{metric}" for metric in METRICS for prefix in ("primary", "split")))
        filename = "modules-paired.tsv" if name == "modules" else "top30-statements-paired.tsv"
        write_tsv(out / filename, header, ((*key, *metrics) for key, metrics in values))


def comparison(before, after, out, compare, limit):
    out.mkdir(parents=True, exist_ok=True)
    for scope, keys in (("modules", ("module",)), ("statements", ("module", "fir_file", "fir_line"))):
        if compare and scope == "statements":
            continue
        entries = []
        for directory in (before, after):
            entries.append({tuple(Path(row[key]).name if key == "fir_file" else row[key] for key in keys):
                            tuple(float(row[metric]) for metric in METRICS)
                            for row in tsv_rows(directory / f"{scope}.tsv")
                            if not row["module"].startswith("<")})
        labels = ("gsim", "staged") if compare else ("before", "after")

        def ranked_rows(metric):
            rankings = []
            for key in entries[0].keys() | entries[1].keys():
                start, end = (table.get(key, (0, 0, 0.0, 0.0)) for table in entries)
                delta = tuple(right - left for left, right in zip(start, end))
                ratios = tuple(right / left if left else "" for left, right in zip(start, end))
                rankings.append((delta[metric] if compare else abs(delta[metric]), key,
                                 (*key, *start, *end, *delta, *ratios)))
            return [row for _, _, row in sorted(rankings, key=lambda row: (-row[0], row[1]))]

        header = (*keys, *(f"{prefix}_{name}" for prefix in (*labels, "delta", "ratio") for name in METRICS))
        if compare:
            rows = ranked_rows(3)
            write_tsv(out / "modules.tsv", header, rows)
            write_tsv(out / f"top{limit}-modules-extra-cycles.tsv", header, rows[:limit])
        else:
            for index, name in enumerate(METRICS):
                write_tsv(out / f"{scope}-{name}.tsv", header, ranked_rows(index)[:limit])


WHOLE_VIEWS = (("primary", ""), ("split", "-split"))
WHOLE_TOTAL = ""
WHOLE_STATEMENT = ("module", "fir_file", "fir_line")
WHOLE_PURPOSE_LABELS = {
    "operation": "运算", "persistent_load": "持久装载", "boundary": "边界",
    "activity": "活动位", "state_guard": "写守卫", "state_write": "状态写",
    "array_memory": "存储访问", "dispatch": "调度", "call": "调用",
}
WHOLE_SHAPES = {
    "static_instructions_per_fir_statement": "每语句静态指令",
    "cpu_cycles_per_instruction": "CPI",
    "overhead_instruction_fraction": "非运算指令占比",
    "overhead_cycle_fraction": "非运算周期占比",
    "instructions_per_static_instruction_per_sim_cycle": "活跃度",
}


def whole_amounts(row):
    return [float(row[metric]) for metric in METRICS]


def whole_accumulate(table, key, purpose, values):
    add_metrics(table[key, WHOLE_TOTAL], values)
    add_metrics(table[key, purpose], values)


def whole_columns(purposes):
    return [f"{purpose or 'total'}_{view}_{metric}" for purpose in (WHOLE_TOTAL, *purposes)
            for metric in METRICS for view, _ in WHOLE_VIEWS]


def whole_values(tables, key, purposes):
    return [f"{tables[view].get((key, purpose), (0, 0, 0, 0))[index]:.12g}"
            for purpose in (WHOLE_TOTAL, *purposes) for index in range(len(METRICS))
            for view, _ in WHOLE_VIEWS]


def whole_path(parts):
    return ".".join(re.sub(r"([.\\\[\]])", r"\\\1", part) for part in parts)


def whole_subsystem(parts):
    if "core_with_l2" not in parts:
        return whole_path(parts[:4])
    tile = parts.index("core_with_l2") + 1
    if parts[tile:tile + 1] != ("core",):
        return whole_path(parts[:tile + 1])
    depth = tile + 2
    if parts[tile + 1:depth] in (("backend",), ("frontend",), ("memBlock",)):
        if parts[depth:depth + 1] == ("inner",):
            depth += 1
        depth += 1
        if parts[depth - 1:depth] == ("ctrlBlock",):
            depth += 1
    return whole_path(parts[:depth])


def whole_family(parts):
    pairs = set(zip(parts, parts[1:]))
    if ("ctrlBlock", "rob") in pairs:
        return "ROB"
    if ("ctrlBlock", "rat") in pairs:
        return "RAT"
    if any(part.lower().startswith("issuequeue") for part in parts):
        return "IQ"
    if any(part.lower() in {"lsq", "loadqueue", "storequeue"} for part in parts):
        return "LSQ"
    return ""


def whole_inventory(fir, baseline):
    firrtl = Firrtl(fir, declarations=False)
    paths = {}
    buckets = defaultdict(Counter)
    definitions = {module: 0 for module in firrtl.modules}
    pending = [((firrtl.top,), firrtl.top)]
    while pending:
        parts, module = pending.pop()
        bucket = whole_subsystem(parts)
        paths[whole_path(parts)] = bucket, whole_family(parts)
        buckets[bucket][module] += 1
        definitions[module] += 1
        pending.extend(((*parts, child), definition) for child, definition in firrtl.modules[module].items())
    inventory = {module: (count, firrtl.statement_counts[module]) for module, count in definitions.items()}
    if baseline:
        expected = {row["module"]: (int(row["instances"]), int(row["firrtl_statements"]))
                    for row in tsv_rows(baseline)}
        if expected != inventory:
            raise ValueError(f"FIRRTL definitions, instance counts or statement counts differ from {baseline}")
    subsystem_counts = {bucket: (sum(modules.values()), len(modules),
                                 sum(firrtl.statement_counts[module] * count for module, count in modules.items()),
                                 sum(firrtl.statement_counts[module] for module in modules))
                        for bucket, modules in buckets.items()}
    return inventory, paths, subsystem_counts


def whole_close(actual, expected):
    return abs(actual - expected) <= max(1e-4, abs(expected) * 1e-8)


def whole_groups(raw, paths, subsystem_counts, coverage):
    modules = {view: defaultdict(empty_metrics) for view, _ in WHOLE_VIEWS}
    subsystems = {view: defaultdict(empty_metrics) for view, _ in WHOLE_VIEWS}
    families = {view: defaultdict(empty_metrics) for view, _ in WHOLE_VIEWS}
    unfamiliar = set()
    all_purposes = set(WHOLE_PURPOSE_LABELS)
    total = [sum(row[metric] for row in coverage["categories"].values()) for metric in METRICS]
    for view, suffix in WHOLE_VIEWS:
        total_by_modules = empty_metrics()
        model_by_purpose = defaultdict(empty_metrics)
        model_by_instance = defaultdict(empty_metrics)
        for row in tsv_rows(raw / f"module-purpose{suffix}.tsv"):
            module, purpose = row["module"], row["purpose"]
            values = whole_amounts(row)
            whole_accumulate(modules[view], module, purpose, values)
            all_purposes.add(purpose)
            add_metrics(total_by_modules, values)
            if not module.startswith("<") or module[1:-1] in MODEL_CATEGORIES:
                add_metrics(model_by_purpose[purpose], values)
        if any(not whole_close(actual, expected) for actual, expected in zip(total_by_modules, total)):
            raise ValueError(f"{view} module totals differ from coverage: {total_by_modules} vs {total}")
        for row in tsv_rows(raw / f"instance-purpose{suffix}.tsv"):
            instance, purpose = row["instance"], row["purpose"]
            values = whole_amounts(row)
            if instance not in paths:
                unfamiliar.add(instance)
            bucket, family = paths.get(instance, ("<unrecognized FIRRTL path>", ""))
            whole_accumulate(subsystems[view], bucket, purpose, values)
            add_metrics(model_by_instance[purpose], values)
            if family:
                add_metrics(families[view][family], values)
        for purpose in model_by_purpose.keys() | model_by_instance.keys():
            expected, actual = model_by_purpose[purpose], model_by_instance[purpose]
            remainder = [0.0 if whole_close(have, want) else want - have for have, want in zip(actual, expected)]
            if any(value < 0 for value in remainder):
                raise ValueError(f"{view} instance {purpose} metrics exceed module metrics: {remainder}")
            if any(remainder):
                whole_accumulate(subsystems[view], "<missing FIRRTL path>", purpose, remainder)
        model_total = [sum(values[index] for values in model_by_purpose.values()) for index in range(len(METRICS))]
        expected = [coverage["model"][metric] for metric in METRICS]
        if any(not whole_close(actual, want) for actual, want in zip(model_total, expected)):
            raise ValueError(f"{view} model totals differ from model coverage: {model_total} vs {expected}")
        for key, _ in subsystems[view]:
            subsystem_counts.setdefault(key, (0, 0, 0, 0))
    return modules, subsystems, families, sorted(all_purposes), unfamiliar, total


def whole_rank(table, keys, index=3):
    return sorted(keys, key=lambda key: (-table[key, WHOLE_TOTAL][index], key))


def whole_statement_tables(raw, out, fir, purposes):
    ranks = {}
    annotations = {}
    ranked_totals = {}
    for view, suffix in WHOLE_VIEWS:
        for measure in ("cycles", "instructions"):
            ranked = {}
            for index, row in enumerate(tsv_rows(raw / f"top100-statements-{measure}{suffix}.tsv"), 1):
                key = tuple(row[field] for field in WHOLE_STATEMENT)
                ranked[key] = index
                ranked_totals[view, key] = whole_amounts(row)
                if row.get("scala"):
                    annotations.setdefault(key, row["scala"])
            ranks[view, measure] = ranked
    wanted = set().union(*ranks.values())
    statements = {view: defaultdict(empty_metrics) for view, _ in WHOLE_VIEWS}
    for view, suffix in WHOLE_VIEWS:
        selected = raw / f"top-statement-purpose{suffix}.tsv"
        if not selected.is_file():
            selected = raw / f"statement-purpose{suffix}.tsv"
        for row in tsv_rows(selected):
            key = tuple(row[field] for field in WHOLE_STATEMENT)
            if key in wanted:
                whole_accumulate(statements[view], key, row["purpose"], whole_amounts(row))
    for (view, key), expected in ranked_totals.items():
        actual = statements[view][key, WHOLE_TOTAL]
        if any(not whole_close(have, want) for have, want in zip(actual, expected)):
            raise ValueError(f"{view} statement-purpose totals differ from ranked row {key}: {actual} vs {expected}")
    # A split contributor can inherit a different source's representative Scala position.
    by_file = defaultdict(set)
    for _, file, line in wanted:
        by_file[file].add(int(line))
    for file, lines in by_file.items():
        path = Path(file)
        if not path.is_file() and path.name == fir.name:
            path = fir
        exact_annotations = {}
        for line, content in fir_lines(path, lines).items():
            match = re.search(r"@\[.*\]\s*$", content)
            exact_annotations[str(line)] = match[0] if match else ""
        for key in wanted:
            if key[1] == file and key[2] in exact_annotations:
                annotations[key] = exact_annotations[key[2]]
    header = (*WHOLE_STATEMENT, "scala", *(f"rank_{view}_{measure}" for view, measure in ranks),
              *whole_columns(purposes))
    for (view, measure), ranked in ranks.items():
        write_tsv(out / f"top100-statements-{measure}-{view}.tsv", header,
                  ((*key, annotations.get(key, ""), *(other.get(key, "") for other in ranks.values()),
                    *whole_values(statements, key, purposes)) for key in ranked))
    return ranks, statements, annotations


def whole_ratio(part, total):
    return part / total if total else None


def whole_shape_tables(out, modules, inventory, total):
    shapes = {view: {} for view, _ in WHOLE_VIEWS}
    ranks = {}
    overhead = OVERHEAD | {"state_guard"}
    for view, _ in WHOLE_VIEWS:
        table = modules[view]
        for module, (_, count) in inventory.items():
            static, _, instructions, cycles = table[module, WHOLE_TOTAL]
            overhead_amounts = [table.get((module, purpose), (0, 0, 0, 0)) for purpose in overhead]
            shapes[view][module] = (whole_ratio(static, count), whole_ratio(cycles, instructions),
                                    whole_ratio(sum(row[2] for row in overhead_amounts), instructions),
                                    whole_ratio(sum(row[3] for row in overhead_amounts), cycles),
                                    whole_ratio(instructions, static), whole_ratio(instructions, total[2]),
                                    whole_ratio(cycles, total[3]))
        eligible = [module for module, values in shapes[view].items()
                    if max(values[-2] or 0, values[-1] or 0) >= 0.002]
        for index, name in enumerate(WHOLE_SHAPES):
            rows = [(module, shapes[view][module][index]) for module in eligible if shapes[view][module][index] is not None]
            ranks[view, name] = sorted(rows, key=lambda row: (-row[1], row[0]))[:10]
    fields = (*WHOLE_SHAPES, "whole_instruction_fraction", "whole_cycle_fraction")
    write_tsv(out / "shape.tsv", ("module", *(f"{name}_{view}" for name in fields for view, _ in WHOLE_VIEWS)),
              ((module, *(shapes[view][module][index] for index in range(len(fields)) for view, _ in WHOLE_VIEWS))
               for module in sorted(inventory)))
    write_tsv(out / "shape-top10.tsv", ("view", "metric", "rank", "module", "value",
                                      "whole_instruction_fraction", "whole_cycle_fraction"),
              ((view, name, rank, module, value, *shapes[view][module][-2:])
               for (view, name), rows in ranks.items() for rank, (module, value) in enumerate(rows, 1)))
    return shapes, ranks


def whole_markdown_table(stream, header, rows):
    for row in (header, ("---",) * len(header), *rows):
        stream.write("| " + " | ".join(str(cell).replace("|", r"\|") for cell in row) + " |\n")
    stream.write("\n")


def whole_percent(part, total):
    return f"{part / total:.2%}" if total else "—"


def whole_pair(tables, key, metric, scale=1000):
    return " / ".join(f"{tables[view][key, WHOLE_TOTAL][metric] / scale:,.2f}" for view, _ in WHOLE_VIEWS)


def whole_coverage(out, coverage, total):
    model = coverage["model"]
    source_less = coverage["synthetic_without_fir_source"]
    categories = {
        "model_unmapped": coverage["model_unmapped_fraction"],
        "synthetic_only": {metric: whole_ratio(source_less[metric], model[metric]) for metric in METRICS},
        "multi_source": coverage["model_multi_source_fraction"],
    }
    outside = {category: values for category, values in coverage["categories"].items()
               if category not in MODEL_CATEGORIES}
    rows = []
    for category, row in categories.items():
        amounts = [(row[metric] or 0.0) * model[metric] for metric in METRICS]
        rows.append((category, "model", *amounts, *(row[metric] for metric in METRICS)))
    for category, row in outside.items():
        amounts = [row[metric] for metric in METRICS]
        fractions = [whole_ratio(part, whole) for part, whole in zip(amounts, total)]
        rows.append((category, "whole_attempt", *amounts, *fractions))
    write_tsv(out / "coverage.tsv", ("category", "denominator", *METRICS,
                                    *(f"{metric}_fraction" for metric in METRICS)), rows)
    write_json(out / "coverage.json", coverage)
    labels = ("未映射", "仅合成标记", "多来源")
    return [(label, *(f"{row[metric]:.4%}" if row[metric] is not None else "—" for metric in METRICS))
            for label, row in zip(labels, categories.values())], outside


def whole_fragment(out, inventory, subsystem_counts, group_tables, statements, shape, coverage_tables):
    modules, subsystems, families, purposes, unfamiliar, total = group_tables
    statement_ranks, statement_tables, annotations = statements
    shapes, shape_ranks = shape
    coverage_rows, external = coverage_tables
    temporary = out / "report-tables.md.partial"
    with temporary.open("w") as stream:
        stream.write("## 覆盖率\n\n")
        whole_markdown_table(stream, ("模型内部", "静态指令", "静态字节", "动态指令", "CPU 周期"), coverage_rows)
        labels = {"driver": "difftest 驱动及主 ELF 其他代码", "nemu": "NEMU", "runtime_library": "运行时库",
                  "external_dso": "其他 DSO", "compiler_glue": "通用编译器胶合代码",
                  "compiler_padding": "链接填充", "sample_no_elf_address": "样本地址未解析",
                  "sample_address_unresolved": "主 ELF 样本未定位到指令"}
        whole_markdown_table(stream, ("独立分类", "静态指令", "静态字节", "千指令/仿真周期",
                                      "千 CPU 周期/仿真周期", "整机周期份额"),
                             [(labels.get(name, name), f"{row[METRICS[0]]:,}", f"{row[METRICS[1]]:,}",
                               f"{row[METRICS[2]] / 1000:,.2f}", f"{row[METRICS[3]] / 1000:,.2f}",
                               whole_percent(row[METRICS[3]], total[3])) for name, row in external.items()])
        stream.write("外部 DSO 的静态开销不在主 ELF 计数范围内。 [覆盖率明细](tables/coverage.tsv)\n\n")
        stream.write("## 全模块与子系统\n\n")
        stream.write(f"覆盖 {len(inventory):,} 个定义和 {sum(row[0] for row in inventory.values()):,} 个实例，"
                     "成对读数为主来源 / 均分，静态和动态计数均按用途列出。 "
                     "[全模块](tables/modules.tsv) · [全子系统](tables/subsystems.tsv)\n\n")
        if unfamiliar:
            stream.write(f"有 {len(unfamiliar):,} 个来源路径无法对应冻结层次，保留在子系统表汇总行。\n\n")
        top_modules = {view: {module: rank for rank, module in enumerate(whole_rank(modules[view], inventory)[:20], 1)}
                       for view, _ in WHOLE_VIEWS}
        stream.write("### 动态 CPU 周期最多的模块\n\n")
        whole_markdown_table(stream, ("名次", "模块", "实例", "FIRRTL 语句", "千指令/仿真周期", "千 CPU 周期/仿真周期"),
                             [(" / ".join(str(top_modules[view].get(module, "—")) for view, _ in WHOLE_VIEWS),
                               module, *inventory[module], whole_pair(modules, module, 2), whole_pair(modules, module, 3))
                              for module in dict.fromkeys((*top_modules["primary"], *top_modules["split"]))])
        stream.write("### 主要子系统\n\n")
        significant = [key for key in whole_rank(subsystems["primary"], subsystem_counts)
                       if total[3] and any(subsystems[view][key, WHOLE_TOTAL][3] >= 0.002 * total[3]
                                           for view, _ in WHOLE_VIEWS)]
        prefix = "SimTop.cpu.l_soc.core_with_l2."
        whole_markdown_table(stream, ("实例路径分组", "实例", "千指令/仿真周期", "千 CPU 周期/仿真周期", "整机周期份额"),
                             [(key.removeprefix(prefix), subsystem_counts[key][0],
                               whole_pair(subsystems, key, 2), whole_pair(subsystems, key, 3),
                               " / ".join(whole_percent(subsystems[view][key, WHOLE_TOTAL][3], total[3])
                                          for view, _ in WHOLE_VIEWS)) for key in significant])
        stream.write("## 热点语句\n\n")
        for measure, index, label in (("cycles", 3, "CPU 周期"), ("instructions", 2, "退休指令")):
            selected = dict.fromkeys(key for view, _ in WHOLE_VIEWS
                                     for key in list(statement_ranks[view, measure])[:15])
            rows = []
            for key in selected:
                by_purpose = []
                for purpose in purposes:
                    values = [statement_tables[view].get((key, purpose), (0, 0, 0, 0))[index] / 1000
                              for view, _ in WHOLE_VIEWS]
                    if any(values):
                        by_purpose.append(f"{WHOLE_PURPOSE_LABELS.get(purpose, purpose)} {values[0]:.2f}/{values[1]:.2f}")
                scala = re.sub(r"[^\s\[]*/([^/\s]+\.scala)", r"\1", annotations.get(key, ""))
                ranks = " / ".join(str(statement_ranks[view, measure].get(key, "—")) for view, _ in WHOLE_VIEWS)
                rows.append((ranks, key[0], f"{Path(key[1]).name}:{key[2]}", scala or "—",
                             whole_pair(statement_tables, key, index), " · ".join(by_purpose)))
            whole_markdown_table(stream, ("名次", "模块", "FIRRTL", "Scala", f"千{label}/仿真周期", "用途分解"), rows)
        stream.write("[周期前 100（主来源）](tables/top100-statements-cycles-primary.tsv) · "
                     "[周期前 100（均分）](tables/top100-statements-cycles-split.tsv) · "
                     "[指令前 100（主来源）](tables/top100-statements-instructions-primary.tsv) · "
                     "[指令前 100（均分）](tables/top100-statements-instructions-split.tsv)\n\n")
        stream.write("## 形态指标\n\n")
        stream.write("每种口径仅从整机动态指令或 CPU 周期份额至少为 0.2% 的模块中排名。"
                     "非运算包括调度、调用、边界、活动位和写守卫。 "
                     "[全模块形态](tables/shape.tsv) · [各项排名](tables/shape-top10.tsv)\n\n")
        whole_markdown_table(stream, ("指标", "主来源最高 10 个", "均分最高 10 个"),
                             [(label, *("、".join(f"{module} {value:.3g}" for module, value in shape_ranks[view, metric])
                                        for view, _ in WHOLE_VIEWS)) for metric, label in WHOLE_SHAPES.items()])
        whole_observations(stream, inventory, subsystem_counts, group_tables, statements, shape)
    temporary.replace(out / "report-tables.md")


def whole_observations(stream, inventory, subsystem_counts, group_tables, statements, shape):
    modules, subsystems, families, _, _, total = group_tables
    statement_ranks, statement_tables, _ = statements
    shapes, shape_ranks = shape
    if not total[2] or not total[3]:
        return
    stream.write("## 发现\n\n")
    major = {view: Counter() for view, _ in WHOLE_VIEWS}
    for view, _ in WHOLE_VIEWS:
        for path in subsystem_counts:
            tail = path.partition(".core_with_l2.")[2]
            key = ".".join(tail.split(".")[:2]) if tail.startswith("core.") else tail
            key = key or (path if path.startswith("<") else "SoC/仿真顶层")
            major[view][key] += subsystems[view][path, WHOLE_TOTAL][3]
    stream.write("- 整机周期主要分布在 " + "、".join(
        f"{key} " + " / ".join(whole_percent(major[view][key], total[3]) for view, _ in WHOLE_VIEWS)
        for key, _ in major["primary"].most_common(6)) + "。\n")
    top5 = {view: whole_rank(modules[view], inventory)[:5] for view, _ in WHOLE_VIEWS}
    top5_share = " / ".join(whole_percent(sum(modules[view][module, WHOLE_TOTAL][3] for module in top5[view]), total[3])
                            for view, _ in WHOLE_VIEWS)
    stream.write(f"- 各口径前五个模块合计占整机周期 {top5_share}。\n")
    cpi = total[3] / total[2]
    high_cpi = shape_ranks["primary", "cpu_cycles_per_instruction"][:5]
    stream.write(f"- 整机 CPI 为 {cpi:.2f}。合格模块中主来源 CPI 最高的是 " + "、".join(
        f"{module} {value:.2f}" for module, value in high_cpi) + "。\n")
    high_overhead = shape_ranks["primary", "overhead_cycle_fraction"][:5]
    stream.write("- 主来源非运算周期份额最高的模块是 " + "、".join(
        f"{module} {value:.1%}（指令 {shapes['primary'][module][2] or 0:.1%}）"
        for module, value in high_overhead) + "。\n")
    groups = ("ROB", "IQ", "LSQ", "RAT")
    group_shares = "、".join(f"{group} " + " / ".join(whole_percent(families[view][group][3], total[3])
                                                       for view, _ in WHOLE_VIEWS) for group in groups)
    combined = [sum(families[view][group][3] for group in groups) / total[3] for view, _ in WHOLE_VIEWS]
    comparison = "两种口径均落在历史区间内" if all(0.258 <= value <= 0.316 for value in combined) else \
        "存在落在历史区间外的口径"
    stream.write(f"- 四类实例整机周期份额为 {group_shares}，合计 {combined[0]:.2%} / {combined[1]:.2%}。"
                 f"R45 根据 R38 估计约 25.8%–31.6%，本轮{comparison}。模型版本和归因方法不同。\n")
    for measure, index, label in (("cycles", 3, "周期"), ("instructions", 2, "指令")):
        if not statement_ranks["primary", measure]:
            continue
        key = next(iter(statement_ranks["primary", measure]))
        paired = " / ".join(whole_percent(statement_tables[view][key, WHOLE_TOTAL][index],
                                           modules[view][key[0], WHOLE_TOTAL][index]) for view, _ in WHOLE_VIEWS)
        top_share = " / ".join(whole_percent(sum(statement_tables[view][statement, WHOLE_TOTAL][index]
                                                 for statement in list(statement_ranks[view, measure])[:15]),
                                             total[index]) for view, _ in WHOLE_VIEWS)
        stream.write(f"- 主来源{label}首位 {key[0]} 的 {Path(key[1]).name}:{key[2]} 占该模块动态{label} {paired}。"
                     f"各口径前 15 条语句合计占整机动态{label} {top_share}。\n")
    purpose_groups = (({"operation", "persistent_load"}, "运算及持久装载", 14.456),
                      ({"dispatch", "schedule", "scheduler", "dispatch_schedule", "call", "function",
                        "function_prologue_call"}, "调度及调用", 7.812),
                      ({"boundary", "boundary_compare_store", "activity", "activation", "active_bit",
                        "state_guard", "state_write"}, "边界及状态写", 2.580))
    for names, label, prior in purpose_groups:
        paired = " / ".join(whole_percent(sum(row[3] for (module, purpose), row in modules[view].items()
                                            if purpose in names and (module in inventory or module in {"[synthetic]", "<synthetic>"})),
                                         total[3]) for view, _ in WHOLE_VIEWS)
        stream.write(f"- {label}占整机周期 {paired}，R38 对 R37 同类的估计为 {prior / 26.416:.1%}。\n")


def write_whole_report(args):
    args.out.mkdir(parents=True, exist_ok=True)
    inventory, paths, subsystem_counts = whole_inventory(args.fir, args.inventory)
    coverage = json.loads((args.raw / "coverage.json").read_text())
    groups = whole_groups(args.raw, paths, subsystem_counts, coverage)
    modules, subsystems, families, purposes, unfamiliar, total = groups
    module_keys = set(inventory)
    module_keys.update(key for view, _ in WHOLE_VIEWS for key, _ in modules[view])
    columns = whole_columns(purposes)
    write_tsv(args.out / "modules.tsv", ("module", "fir_instances", "fir_statements", *columns),
              ((key, *inventory.get(key, (0, 0)), *whole_values(modules, key, purposes))
               for key in whole_rank(modules["primary"], module_keys)))
    write_tsv(args.out / "subsystems.tsv", ("instance_path", "fir_instances", "distinct_definitions",
                                          "instantiated_fir_statements", "distinct_definition_fir_statements", *columns),
              ((key, *subsystem_counts[key], *whole_values(subsystems, key, purposes))
               for key in whole_rank(subsystems["primary"], subsystem_counts)))
    write_json(args.out / "inventory.json", {"firrtl_definitions": len(inventory), "firrtl_instances": len(paths),
                                            "unrecognized_instance_paths": sorted(unfamiliar), "purpose_order": purposes,
                                            "family_metrics": {view: dict(rows) for view, rows in families.items()}})
    statements = whole_statement_tables(args.raw, args.out, args.fir, purposes)
    shape = whole_shape_tables(args.out, modules, inventory, total)
    coverage_tables = whole_coverage(args.out, coverage, total)
    whole_fragment(args.out, inventory, subsystem_counts, groups, statements, shape, coverage_tables)
    print(f"{len(inventory)} FIRRTL definitions, {len(paths)} FIRRTL instances, {len(subsystem_counts)} path buckets")


def main():
    csv.field_size_limit(sys.maxsize)
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    analyze = subparsers.add_parser("analyze", help="analyze an event-staged debug ELF")
    analyze.add_argument("--map", type=Path, required=True)
    analyze.add_argument("--sites", type=Path,
                         help="legacy site TSV or compact site directory for per-statement node counts")
    analyze.add_argument("--workers", type=int, choices=range(1, 17),
                         help="analyze a generated model in bounded parallel ranges")
    analyze.add_argument("--profile-top-only", action="store_true",
                         help="retain statements and purposes for the union of top 100 rankings")
    analyze.add_argument("--pilot-fraction", type=float,
                         help="scan prefixes of one sample window and each executable range")
    gsim = subparsers.add_parser("gsim", help="analyze GSIM assignments by FIRRTL instance")
    gsim.add_argument("--source-dir", type=Path, required=True)
    gsim.add_argument("--top")
    for command in (analyze, gsim):
        command.add_argument("--elf", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
        command.add_argument("--fir", type=Path, required=command is gsim)
        command.add_argument("--run", type=Path, action="append", default=[])
        command.add_argument("--sample", type=Path)
        command.add_argument("--sample-dso", action="append", default=[])
        command.add_argument("--sim-cycles", type=int)
        command.add_argument("--instructions", type=float)
        command.add_argument("--cycles", type=float)
        command.add_argument("--node-counts", type=Path)
        command.add_argument("--node-cycles", type=int)
        command.add_argument("--audit-size", type=int, default=30)
        command.add_argument("--audit-seed", type=int, action="append", help="seed for weighted IP audit draws")
        command.add_argument("--ips", action="store_true", help="write per-sampled-IP evidence")
    report = subparsers.add_parser("whole-report", help="join comparable attribution tables with FIRRTL hierarchy")
    for option in ("raw", "fir", "out"):
        report.add_argument(f"--{option}", type=Path, required=True)
    report.add_argument("--inventory", type=Path, help="frozen definition, instance and statement counts to verify")
    diff = subparsers.add_parser("diff", help="compare two staged attribution directories")
    compare = subparsers.add_parser("compare", help="compare staged and GSIM by module definition")
    for command, sides in ((diff, ("before", "after")), (compare, ("gsim", "staged"))):
        for side in sides:
            command.add_argument(f"--{side}", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
        command.add_argument("--limit", type=int, default=40)
    args = parser.parse_args()
    if args.command == "whole-report":
        write_whole_report(args)
    elif args.command == "analyze":
        if args.workers and args.node_counts:
            parser.error("--workers does not produce per-statement node execution counts")
        if args.profile_top_only and not args.workers:
            parser.error("--profile-top-only requires --workers")
        if args.pilot_fraction is not None and (not 0 < args.pilot_fraction < 1 or not args.workers
                                                or len(args.run) != 1 or args.sample):
            parser.error("--pilot-fraction requires --workers and exactly one --run")
        execute_analysis(args, ProvenanceMap(args.map, args.sites, args.node_counts, indexed=bool(args.workers)),
                         Firrtl(args.fir, declarations=False) if args.fir else None)
    elif args.command == "gsim":
        firrtl = Firrtl(args.fir, args.top)
        execute_analysis(args, GsimMap(args.source_dir, firrtl), firrtl)
    elif args.command == "diff":
        comparison(args.before, args.after, args.out, False, args.limit)
    else:
        comparison(args.gsim, args.staged, args.out, True, args.limit)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, RuntimeError, ValueError) as error:
        sys.exit(f"provenance: {error}")
