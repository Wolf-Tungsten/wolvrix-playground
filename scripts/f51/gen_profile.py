"""Summarize per-thread perf call chains on the generation stage clock."""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import subprocess


SAMPLE = re.compile(r"^\s*(\d+)/(\d+)\s+(\d+\.\d+):\s+(\d+)\s+([^ ]+):\s*(.*)$")
FRAME = re.compile(r"^\s*([0-9a-f]+)\s+(.+)$")
LOST = re.compile(r"PERF_RECORD_LOST(?:_SAMPLES)?")

CATEGORIES = {
    "malloc/new": re.compile(r"malloc|calloc|realloc|_Zn[aw][mj]|operator new|tcache_init|\b_?mi_(?:new|alloc|page_malloc)"),
    "free/delete": re.compile(r"\bfree\b|\b_+(?:libc_)?free\b|_int_free|tcache_free|_Zd[al]Pv|operator delete|munmap|\b_?mi_\w*free"),
    "memcpy/memmove": re.compile(r"memcpy|memmove|mempcpy"),
    "memset": re.compile(r"memset"),
    "page fault handler": re.compile(r"page_fault|handle_mm_fault|do_(?:user_addr_fault|anonymous_page|fault|wp_page)|filemap_fault"),
    "hash table/hash": re.compile(r"(?:^|^void )(?:std::(?:__detail::)?(?:_Hash\w*|_Map_base|_Prime_rehash_policy|unordered_(?:map|set))|boost::unordered|_ZN5boost9unordered)|(?:^|::)(?:hash_value|hash_combine|hashString)\b"),
    "string": re.compile(r"^(?:std::(?:__cxx11::)?(?:basic_string(?:_view)?<[^>]+>|char_traits<[^>]+>)::|std::(?:__cxx11::)?to_string\b|_*(?:memcmp|strcmp|strncmp|strlen|strnlen|strchr|strstr)\b|__(?:memcmp|strcmp|strlen))"),
}
INGEST = {
    "外部 SV 的 slang 前端": re.compile(r"slang::(?:parsing|syntax|ast|driver)::"),
    "名字/符号处理": re.compile(r"(?:SymbolTable|StringPool|StringInterner)(?:::|<)|(?:internSymbol|lookupSymbol|resolveName|lookupName|flattenPort|describeFirrtlModule|qualifiedName)\b"),
    "FIRRTL 词法/语法": re.compile(r"firrtl::.*(?:(?:Parser|Lexer)::|parseSharedModule|indexFile|lexLine|ModuleBytes|::tokenize\b)"),
    "建模块图": re.compile(r"(?:Lowerer|Semantics|InterfaceSummary)::|firrtl::.*(?:lowerModule|sharedInterfaceSummary)\b|Transaction::(?:prepareFirrtlLowering|resolveFirrtlInterfaces|importSv|checkHierarchy)|(?:createUnpublishedGraph|publishGraph)\b"),
}
WORK = {
    "校验": re.compile(r"validateRtlInput|rtlOperationProblem|validateUseLists|validateSemanticTree|validateSemanticBindings|verifyBaseOperations|verifyWhole|verifyOpDefinition|GrhVerifyPass|verifyPartitionResult|verifyGraph"),
    "边界引用读取": re.compile(r"Graph::semanticBoundaryUsesForValue"),
}
INTERPRETER = re.compile(r"^(?:_start$|__libc_start|_?Py[A-Z_]|wolvrix::app::pybind::)")


def frame_symbol(frame):
    match = FRAME.match(frame.rstrip())
    if not match:
        return None
    symbol = match[2]
    if symbol.endswith(" (inlined)"):
        return symbol.removesuffix(" (inlined)")
    return symbol.rpartition(" (")[0] or symbol


def samples(stream):
    header = None
    stack = []
    for line in stream:
        match = SAMPLE.match(line)
        if match:
            if header:
                yield header, stack
            *header, ip = match.groups()
            leaf = frame_symbol(ip)
            stack = [leaf] if leaf else []
        elif LOST.search(line):
            yield None, line.strip()
        elif header:
            symbol = frame_symbol(line) if line[:1].isspace() else None
            if symbol and (not stack or stack[-1] != symbol):
                stack.append(symbol)
    if header:
        yield header, stack


def category_for_ingest(stack):
    for frame in stack:
        for name, pattern in INGEST.items():
            if pattern.search(frame):
                return name
    return "其他（含未归因）"


class StageProfile:
    def __init__(self):
        self.count = 0
        self.weight = 0
        self.incomplete = 0
        self.unresolved_leaf = 0
        self.functions = Counter()
        self.edges = Counter()
        self.threads = Counter()
        self.own_categories = Counter()
        self.stack_categories = Counter()
        self.ingest = Counter()
        self.work = Counter()
        self.other_events = Counter()

    def add(self, event, thread, period, stack, classify_ingest):
        if not (event.startswith(("cycles", "cpu-clock", "task-clock"))):
            self.other_events[event] += period
            return
        self.count += 1
        self.weight += period
        self.threads[thread] += period
        leaf = stack[0] if stack else "[unknown]"
        self.functions[leaf] += period
        if leaf == "[unknown]":
            self.unresolved_leaf += period
        resolved_edges = {(caller, callee) for caller, callee in zip(stack[1:], stack)
                          if caller != "[unknown]" and callee != "[unknown]"}
        if not resolved_edges:
            self.incomplete += period
        for edge in resolved_edges:
            if not INTERPRETER.search(edge[0]):
                self.edges[edge] += period
        for name, pattern in CATEGORIES.items():
            if pattern.search(leaf):
                self.own_categories[name] += period
            if any(pattern.search(frame) for frame in stack):
                self.stack_categories[name] += period
        for name, pattern in WORK.items():
            if any(pattern.search(frame) for frame in stack):
                self.work[name] += period
        if classify_ingest:
            self.ingest[category_for_ingest(stack)] += period

    def result(self):
        def share(weight):
            return 100 * weight / self.weight if self.weight else None

        return {
            "samples": self.count,
            "period": self.weight,
            "no_caller_pct": share(self.incomplete),
            "unresolved_leaf_pct": share(self.unresolved_leaf),
            "self": [{"function": name, "pct": share(weight)} for name, weight in self.functions.most_common(15)],
            "subtrees": [{"caller": caller, "callee": callee, "pct": share(weight)}
                         for (caller, callee), weight in sorted(
                             self.edges.items(), key=lambda item: (-item[1], item[0])
                         )[:10]],
            "threads": {tid: share(weight) for tid, weight in self.threads.most_common()},
            "categories": {name: {"self_pct": share(self.own_categories[name]),
                                  "stack_pct": share(self.stack_categories[name])} for name in CATEGORIES},
            "ingest": {name: share(self.ingest[name]) for name in (*INGEST, "其他（含未归因）")},
            "work": {name: share(self.work[name]) for name in WORK},
            "other_events": dict(self.other_events),
        }


def summarize(stream, leaves, windows, pid):
    windows = sorted(windows, key=lambda row: row["start"])
    starts = [row["start"] for row in windows]
    profiles = defaultdict(StageProfile)
    outside = Counter()
    lost = []
    for header, stack in samples(stream):
        if header is None:
            lost.append(stack)
            continue
        process, tid, timestamp, period, event = header
        if pid is not None and int(process) != pid:
            continue
        stamp = float(timestamp)
        pos = bisect_right(starts, stamp) - 1
        if pos < 0 or stamp >= windows[pos]["end"]:
            outside[event] += 1
            continue
        row = windows[pos]
        key = (row["stage"], row["occurrence"])
        leaf = leaves.get(tuple(header))
        if leaf is not None and (not stack or stack[0] != leaf):
            # A lone instruction-pointer symbol still identifies the sampled
            # function, even when the call chain could not be decoded.
            stack = [leaf]
        profiles[key].add(event, tid, int(period), stack, row["stage"] == "ingest-firrtl")
    return {
        "lost_records": lost,
        "out_of_window_samples": dict(outside),
        "stages": [{**row, **profiles[(row["stage"], row["occurrence"])].result()} for row in windows],
    }


def read_windows(path):
    """Match starts and ends using the same monotonic clock as perf record."""
    pending = {}
    counts = Counter()
    windows = []
    pid = None
    for line in path.read_text().splitlines():
        row = json.loads(line)
        name, event = row["stage"], row["event"]
        if name == "generator":
            pid = row["pid"]
        elif event == "start":
            pending[name] = row["monotonic_ns"] / 1e9
        elif event == "done":
            counts[name] += 1
            windows.append({"stage": name, "occurrence": counts[name], "start": pending.pop(name),
                            "end": row["monotonic_ns"] / 1e9})
    return windows, pid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--metrics", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--symfs", type=Path)
    args = parser.parse_args()
    windows, pid = read_windows(args.metrics)
    begin = min(row["start"] for row in windows)
    end = max(row["end"] for row in windows)
    cmd = ["perf", "script", "-i", str(args.record), "--ns", "--demangle", "--show-lost-events",
           "--time", f"{begin:.9f},{end:.9f}",
           "-F", "pid,tid,time,event,ip,sym,dso,period"]
    if args.symfs:
        cmd.extend(("--symfs", str(args.symfs)))
    env = os.environ | {"DEBUGINFOD_URLS": ""}
    # perf script can omit the entire call chain, including its leaf.
    # Decode the independently recorded instruction pointer as the self sample.
    with subprocess.Popen([*cmd, "-G"], stdout=subprocess.PIPE, text=True, errors="replace", env=env) as process:
        leaves = {tuple(header): stack[0] for header, stack in samples(process.stdout)
                  if header is not None and stack and int(header[0]) == pid}
        if process.wait():
            raise RuntimeError(f"perf script -G exited {process.returncode}")
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, errors="replace", env=env) as process:
        result = summarize(process.stdout, leaves, windows, pid)
        if process.wait():
            raise RuntimeError(f"perf script exited {process.returncode}")
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
