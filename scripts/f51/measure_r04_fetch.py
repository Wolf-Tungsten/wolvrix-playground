"""Summarize user-mode Zen 5 IBS fetch samples for the F51 R04 workloads."""

import argparse
from collections import Counter, defaultdict
import csv
import json
import mmap
from pathlib import Path
import re
import struct
import subprocess


SIDES = ("complete", "single-clock", "gsim", "gate")
IBS_FETCH = 10
IBS_OP = 11
SAMPLE_RAW = 1 << 10
SAMPLE_IDENTIFIER = 1 << 16
SAMPLE_BASE_FIELDS = 0x7  # IP, TID, TIME
SAMPLE_VARIABLE_FIELDS = 0x30  # READ, CALLCHAIN
SAMPLE_OPTIONAL_WORDS = 0x3C8  # ADDR, ID, STREAM_ID, CPU, PERIOD
MISC_USER = 2
FIELDS = "pid,tid,misc,time,period,event,ip,sym,symoff,dso"
PERF_LINE = re.compile(
    r"\s*(\d+)/(\d+)\s+(\S+)\s+(\d+)\.(\d{9}):\s+(\d+)\s+(\S+):\s+"
    r"([a-fA-F\d]+)\s+(.*?)\s+\((.+)\)\s*$"
)
SYMBOL_OFFSET = re.compile(r"\+0x([\da-f]+)$")
MODEL_NODE = re.compile(r"GrhSIM_SimTop::(sn_\d+)(?:\b|_chunk\d+\b)")
SOURCE_NODE = re.compile(rb"^void GrhSIM_SimTop::(sn_\d+)(?:_chunk\d+)?\(")
SOURCE_OPERATION = re.compile(rb"\bop o\d+ (grhsim\.\w+) symbol=")
WRITES = {b"grhsim." + name for name in (b"registerWritePort", b"registerWriteMaskPort",
                                       b"registerWriteArrayPort", b"registerWriteArrayMaskPort",
                                       b"registerFillPort", b"latchWritePort")}
CALLS = {b"grhsim.dpicCall", b"grhsim.systemTask"}
BATCH = re.compile(r"GrhSIM_SimTop::(?:compute_active_batch_\d+|p_compute)(?:_chunk\d+)?\(")
EVENT_GATE = re.compile(r"GrhSIM_SimTop::(?:p_event(?:_chunk\d+)?|update_event_gate_activity)\(")


def sample_attributes(data, offset, size, stride):
    by_id = {}
    for pos in range(offset, offset + size, stride):
        event_type, attr_size = struct.unpack_from("<II", data, pos)
        if attr_size < 32 or attr_size > stride - 16:
            raise ValueError("invalid perf file attribute size")
        period, sample_type = struct.unpack_from("<QQ", data, pos + 16)
        if not sample_type & SAMPLE_IDENTIFIER:
            raise ValueError("perf recording requires sample identifier fields")
        ids, size_ids = struct.unpack_from("<QQ", data, pos + stride - 16)
        for index in range(ids, ids + size_ids, 8):
            event_id, = struct.unpack_from("<Q", data, index)
            by_id[event_id] = (event_type, period, sample_type)
    return by_id


def iter_ibs(path):
    """Yield IBS PMU type, (timestamp ns, pid, tid, ip), and the raw MSRs."""
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:8] != b"PERFILE2":
            raise ValueError(f"{path}: expected little-endian perf.data")
        _, stride, attrs, attrs_size, start, data_size = struct.unpack_from("<6Q", data, 8)
        if not data_size or start + data_size > len(data):
            raise ValueError(f"{path}: perf recording is incomplete")
        by_id = sample_attributes(data, attrs, attrs_size, stride)
        pos = start
        while pos < start + data_size:
            record_type, misc, size = struct.unpack_from("<IHH", data, pos)
            if size < 8 or pos + size > start + data_size:
                raise ValueError(f"{path}: invalid perf record at {pos:#x}")
            record = pos
            pos += size
            if record_type != 9 or misc & 7 != MISC_USER:
                continue
            event_id, = struct.unpack_from("<Q", data, record + 8)
            event_type, _, sample_type = by_id[event_id]
            if event_type not in (IBS_FETCH, IBS_OP):
                continue
            if not sample_type & SAMPLE_RAW:
                raise ValueError(f"{path}: IBS sample raw data missing. Record with perf record -R.")
            if sample_type & SAMPLE_BASE_FIELDS != SAMPLE_BASE_FIELDS or sample_type & SAMPLE_VARIABLE_FIELDS:
                raise ValueError(f"{path}: unsupported IBS sample layout {sample_type:#x}")
            ip, pid, tid, stamp = struct.unpack_from("<QIIQ", data, record + 16)
            raw = record + 40 + 8 * (sample_type & SAMPLE_OPTIONAL_WORDS).bit_count()
            raw_size, = struct.unpack_from("<I", data, raw)
            nregs = (raw_size - 4) // 8  # Driver prepends a u32 IBS caps word.
            if nregs < (2 if event_type == IBS_FETCH else 5) or raw + 4 + raw_size > pos:
                raise ValueError(f"{path}: invalid IBS register payload at {record:#x}")
            regs = struct.unpack_from(f"<{nregs}Q", data, raw + 8)
            yield event_type, (stamp, pid, tid, ip), regs


def symbolized_fetch(path):
    rows = {}
    command = ["perf", "script", "--ns", "-i", str(path), "-F", FIELDS,
               "--show-lost-events"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as perf:
        for line in perf.stdout:
            if "LOST" in line:
                raise ValueError(f"{path}: {line.strip()}")
            if "ibs_fetch" not in line:
                continue
            matched = PERF_LINE.fullmatch(line)
            if not matched:
                raise ValueError(f"{path}: unrecognized perf script row {line.rstrip()}")
            pid, tid, misc, seconds, ns, _, _, ip, symbol, dso = matched.groups()
            if misc != "U":
                continue
            key = (int(seconds) * 10**9 + int(ns), int(pid), int(tid), int(ip, 16))
            offset = SYMBOL_OFFSET.search(symbol)
            rows[key] = (symbol[:offset.start()] if offset else symbol,
                         int(offset[1], 16) if offset else None, dso)
        if perf.wait():
            raise ValueError(f"{path}: perf script failed")
    return rows


def model_node_kinds(manifest):
    nodes = json.loads(manifest.read_bytes())["compute_functions"]
    return {f"sn_{row['ordinal']}": row["kind"] for row in nodes if "kind" in row}


def single_clock_node_kinds(manifest, output):
    evidence = output / "fetch-single-clock-nodes.tsv"
    if evidence.is_file():
        with evidence.open() as stream:
            return {row["node"]: row["classification"] for row in csv.DictReader(stream, delimiter="\t")}
    model = json.loads(manifest.read_bytes())
    sources = {f"sn_{operation['ordinal']}": set() for operation in model["compute_functions"]}
    node = None
    members = defaultdict(set)
    for name in model["sources"]:
        with (manifest.parent / name).open("rb") as stream:
            for line in stream:
                if line.startswith(b"void GrhSIM_SimTop::sn_"):
                    matched = SOURCE_NODE.match(line)
                    if not matched:
                        raise ValueError(f"{name}: unexpected supernode signature {line!r}")
                    node = matched[1].decode()
                    sources[node].add(name)
                elif line.startswith(b"}"):
                    node = None
                elif node and b"grhsim." in line:
                    members[node].update(set(SOURCE_OPERATION.findall(line)) & (WRITES | CALLS))
        if node:
            raise ValueError(f"{name}: unterminated function {node}")
    kinds = {}
    pending = evidence.with_suffix(".pending")
    with pending.open("w") as stream:
        stream.write("node\tclassification\twriter_or_call_operations\ttranslation_units\n")
        for name, files in sources.items():
            ops = members[name]
            kind = "supernode_body_untyped"
            if files:
                writers = bool(ops & WRITES)
                calls = bool(ops & CALLS)
                kind = {(False, False): "combination", (True, False): "write",
                        (False, True): "call", (True, True): "write_and_call"}[writers, calls]
            kinds[name] = kind
            descr = ",".join(op.decode() for op in sorted(ops))
            stream.write(f"{name}\t{kind}\t{descr}\t{','.join(sorted(files))}\n")
    pending.replace(evidence)
    return kinds


def category(symbol, dso, sample_binary, kinds):
    if symbol == "[unknown]" or dso in ("[unknown]", "[kernel.kallsyms]"):
        return "unresolved"
    if Path(dso) != sample_binary:
        return "runtime_harness_libraries"
    if matched := MODEL_NODE.match(symbol):
        return kinds.get(matched[1], "supernode_body_untyped")
    if BATCH.match(symbol) or symbol == "SSimTop::step()":
        return "batch_dispatch"
    if EVENT_GATE.match(symbol):
        return "p_event_gate"
    if re.match(r"GrhSIM_SimTop::(?:system_task|task_\w+|numeric_\w+)\(", symbol):
        return "runtime_harness_libraries"
    if re.match(r"SSimTop::subStep\d+\(", symbol):
        return "supernode_body_untyped"
    if symbol.startswith(("GrhSIM_SimTop::", "SSimTop::")):
        return "other_model"
    return "runtime_harness_libraries"


def distribution(histogram):
    if not histogram:
        return None
    total = sum(histogram.values())
    result = {"samples": total, "histogram": dict(sorted(histogram.items())),
              "mean": sum(latency * count for latency, count in histogram.items()) / total}
    for percent in (50, 90, 99):
        count = 0
        for latency, bucket in result["histogram"].items():
            count += bucket
            if count * 100 >= total * percent:
                result[f"p{percent}"] = latency
                break
    return result


def summarize(path, kinds):
    maps = symbolized_fetch(path)
    names = Counter()
    latencies = defaultdict(Counter)
    miss_classes = defaultdict(Counter)
    l3_miss_classes = Counter()
    positions = defaultdict(Counter)
    binary = path.with_name("profile-emu")
    for event_type, key, regs in iter_ibs(path):
        if event_type != IBS_FETCH:
            continue
        ctl = regs[0]
        if ctl >> 48 & 3 != 3:
            raise ValueError(f"{path}: invalid IBS fetch control word {ctl:#x}")
        names["user_samples"] += 1
        if ctl >> 50 & 1 == 0:
            continue
        names["completed"] += 1
        if ctl >> 52 & 1:
            names["physical_address_valid"] += 1
            if ctl >> 55 & 1:
                names["l1_itlb_misses"] += 1
            if ctl >> 56 & 1:
                names["l2_itlb_misses"] += 1
        latency = ctl >> 32 & 0xFFFF
        latencies["completed"][latency] += 1
        if not (ctl >> 58 & 1):
            if ctl >> 61 & 1:
                names["l3_miss_without_l2_miss"] += 1
            if ctl >> 51 & 1:
                latencies["l1_miss_l2_hit"][latency] += 1
            continue
        latencies["outside_l2"][latency] += 1
        source = "outside_l3" if ctl >> 61 & 1 else "l3_hit"
        latencies[source][latency] += 1
        if key not in maps:
            raise ValueError(f"{path}: IBS fetch sample missing from symbolized data at {key}")
        symbol, offset, dso = maps[key]
        kind = category(symbol, dso, binary, kinds)
        miss_classes[kind][latency] += 1
        if source == "outside_l3":
            l3_miss_classes[kind] += 1
        where = "unknown" if offset is None else "entry_64b" if offset < 64 else "body"
        positions[kind][where] += 1
    if names["user_samples"] != len(maps):
        raise ValueError(f"{path}: raw and symbolized IBS fetch sample counts differ")
    return {"evidence": str(path), "counts": dict(names),
            "latencies": {name: distribution(counts) for name, counts in latencies.items()},
            "outside_l2_by_class": {name: {"latency": distribution(counts),
                                           "l3_miss_samples": l3_miss_classes[name],
                                           "positions": dict(positions[name])}
                                    for name, counts in sorted(miss_classes.items())}}


def load_stat(path):
    rows = {}
    if not path.is_file():
        return rows
    for line in path.read_text().splitlines():
        fields = line.split(";")
        if len(fields) >= 5 and fields[0].isdigit() and float(fields[4].rstrip("%")) == 100:
            rows[fields[2].removesuffix(":u")] = int(fields[0])
    return rows


def add_scale(report, stat, path):
    l2 = report["latencies"].get("l1_miss_l2_hit")
    outside = report["latencies"]["outside_l2"]
    if not l2 or not {"ic_cache_fill_l2", "ic_cache_fill_sys", "cycles"} <= stat.keys():
        return
    outside_wait = outside["mean"] * stat["ic_cache_fill_sys"]
    l2_wait = l2["mean"] * stat["ic_cache_fill_l2"]
    l3_hit = report["latencies"]["l3_hit"]
    l3_miss = report["latencies"]["outside_l3"]
    factor = stat["ic_cache_fill_sys"] / outside["samples"]
    l3_hit_wait = l3_hit["mean"] * l3_hit["samples"] * factor
    l3_miss_wait = l3_miss["mean"] * l3_miss["samples"] * factor
    report["fill_count_evidence"] = str(path)
    report["fill_counts"] = {key: stat[key] for key in ("cycles", "ic_cache_fill_l2", "ic_cache_fill_sys")}
    report["gross_wait_cycle_estimate"] = {
        "from_L2": l2_wait, "outside_L2": outside_wait, "L3_hit": l3_hit_wait,
        "L3_miss": l3_miss_wait, "total": l2_wait + outside_wait,
        "over_host_cycles": (l2_wait + outside_wait) / stat["cycles"],
    }
    for data in report["outside_l2_by_class"].values():
        data["estimated_fills"] = data["latency"]["samples"] * factor


def write_tables(report, output):
    sides = [report.get(side, {}) for side in SIDES]
    header = ["| 量 | 完整前沿 | 单周期前沿 | GSIM | 门上提 |",
              "|---|---:|---:|---:|---:|"]

    def append(table, label, cells):
        table.append("| " + " | ".join((label, *cells)) + " |")

    def counts(metric):
        return [f"{side['counts'][metric]:,}" if side else "—" for side in sides]

    def itlb(metric):
        def cell(counts):
            count = counts.get(metric, 0)
            valid = counts.get("physical_address_valid", 0)
            return f"{count:,} ({count / valid:.2%})" if valid else "—"

        return [cell(side.get("counts", {})) for side in sides]

    def latency(group):
        def cell(stats):
            return f"{stats['mean']:.1f} / {stats['p50']} / {stats['p90']} / {stats['p99']}" if stats else "—"

        return [cell(side.get("latencies", {}).get(group)) for side in sides]

    fetch = header.copy()
    append(fetch, "IBS Fetch 完成 / 用户样本", [f"{done} / {total}" for done, total in
                                              zip(counts("completed"), counts("user_samples"))])
    append(fetch, "完成取指延迟均值 / p50 / p90 / p99，周期", latency("completed"))
    append(fetch, "L2 外取指延迟，周期", latency("outside_l2"))
    append(fetch, "L2 外且 L3 命中 / 缺失平均延迟，周期", [
        f"{side['latencies']['l3_hit']['mean']:.1f} / {side['latencies']['outside_l3']['mean']:.1f}"
        if side else "—" for side in sides])
    append(fetch, "L2、L3 均缺失 / L2 外样本", [
        f"{side['latencies']['outside_l3']['samples']:,}/{side['latencies']['outside_l2']['samples']:,} "
        f"({side['latencies']['outside_l3']['samples'] / side['latencies']['outside_l2']['samples']:.2%})"
        if side else "—" for side in sides])
    append(fetch, "L1 / L2 iTLB 缺失占有效完成取指", [
        f"{l1} / {l2}" for l1, l2 in zip(itlb("l1_itlb_misses"), itlb("l2_itlb_misses"))])
    append(fetch, "L2 命中 / L2 外填充，G 行", [
        f"{side['fill_counts']['ic_cache_fill_l2'] / 1e9:.2f} / {side['fill_counts']['ic_cache_fill_sys'] / 1e9:.2f}"
        if "fill_counts" in side else "—" for side in sides])
    append(fetch, "每来宾周期的 L2 外取指填充流量，MB", [
        f"{64 * side['fill_counts']['ic_cache_fill_sys'] / side['guest_cycles'] / 1e6:.2f}"
        if "fill_counts" in side else "—" for side in sides])
    append(fetch, "累计延迟，L2 命中 / L3 命中 / L3 缺失，G 周期", [
        " / ".join(f"{side['gross_wait_cycle_estimate'][metric] / 1e9:.1f}"
                   for metric in ("from_L2", "L3_hit", "L3_miss")) if "gross_wait_cycle_estimate" in side else "—"
        for side in sides])
    append(fetch, "合计延迟 / 用户周期（G）及倍数", [
        f"{side['gross_wait_cycle_estimate']['total'] / 1e9:.1f} / {side['fill_counts']['cycles'] / 1e9:.2f} "
        f"({side['gross_wait_cycle_estimate']['over_host_cycles']:.2f}×)"
        if "gross_wait_cycle_estimate" in side else "—" for side in sides])

    classes = header.copy()
    for name, label in (("batch_dispatch", "批次调度"), ("combination", "组合本体"),
                        ("write", "写本体"), ("call", "调用本体"), ("write_and_call", "写和调用混合"),
                        ("p_event_gate", "p_event 和门掩码更新"), ("supernode_body_untyped", "GSIM subStep 本体"),
                        ("runtime_harness_libraries", "运行时、测试框架及库"), ("other_model", "模型其余代码"),
                        ("unresolved", "符号未解析")):
        cells = []
        for side in sides:
            row = side.get("outside_l2_by_class", {}).get(name)
            if not row:
                cells.append("—")
                continue
            entry, body, unknown = (row["positions"].get(key, 0) for key in ("entry_64b", "body", "unknown"))
            estimated = f", {row['estimated_fills'] / 1e9:.3f} G" if "estimated_fills" in row else ""
            cells.append(f"{row['latency']['samples']:,}{estimated} / {row['latency']['mean']:.1f} / "
                         f"{entry:,}:{body:,}" + (f":{unknown:,}" if unknown else ""))
        append(classes, label, cells)
    lines = ["## 2. 取指填充来自哪一级", "", *fetch, "",
             "延迟列依次为均值 / p50 / p90 / p99。IBS Fetch 只计完成样本，iTLB 分母要求物理地址有效。"
             "本 CCX L3 缺失作为内存来源的代理指标。"
             "PMU 行填充次数乘以对应 IBS 平均延迟得到累计服务周期，包含重叠、推测与计数口径差异。"
             "填充流量含重复缓存行。"
             " [原始样本汇总](fetch.json) · [IBS 字段说明](https://docs.amd.com/r/en-US/57368-uProf-user-guide/7.9.3.2.4.-IBS-Derived-Events)",
             "", "## 5. L2 外取指缺失的代码分布", "", *classes, "",
             "每格为样本数（有行计数时附估算行填充次数，G） / 平均延迟（周期） / 入口 64 B 内:函数体内"
             "（第三项为未知偏移数，若存在）。完整模型和门上提按 manifest 分类。单周期旧模型按发射源注释分类，"
             "含写和调用的超节点单列。内联门掩码与内联超节点随所在的批次符号计数。GSIM `subStep` 无同口径的类别分解。"
             " [样本汇总](fetch.json) · [单周期标签](fetch-single-clock-nodes.tsv)", ""]
    (output / "fetch-tables.md").write_text("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    initial, selected = {}, {}
    for side in SIDES:
        side_output = args.output / side
        sample = side_output / "sample/run.json"
        if not sample.is_file():
            continue
        details = json.loads(sample.read_text())
        binary = Path(details["binary"])
        manifest = binary.parents[2] / "model/manifest.json"
        evidence = str(manifest)
        if side == "single-clock":
            kinds = single_clock_node_kinds(manifest, args.output)
            evidence = str(args.output / "fetch-single-clock-nodes.tsv")
        elif side == "gsim":
            kinds = {}
            evidence = str(binary)
        else:
            kinds = model_node_kinds(manifest)
        quiet = side_output / "sample-quiet/run.json"
        candidates = [sample]
        if quiet.is_file():
            repeat = json.loads(quiet.read_text())
            if any(repeat[key] != details[key] for key in ("sha256", "cpu", "endpoint")):
                raise ValueError(f"{quiet}: repeat identity differs from {sample}")
            candidates.append(quiet)
        for run in candidates:
            result = summarize(run.with_name("perf.data"), kinds)
            result["guest_cycles"] = details["endpoint"][2]
            result["class_evidence"] = evidence
            result["sample_run_evidence"] = str(run)
            stat_path = side_output / "fetch-stat/perf.csv"
            if stat_path.with_name("run.json").is_file():
                add_scale(result, load_stat(stat_path), stat_path)
            if run == sample:
                initial[side] = result
            selected[side] = result
            print(f"{side}/{run.parent.name}: {result['counts']['completed']} completed IBS fetch samples", flush=True)
    for name, rows in (("fetch-initial.json", initial), ("fetch.json", selected)):
        report = {"schema": "f51-r04-ibs-fetch.v1", "sides": rows}
        (args.output / name).write_text(json.dumps(report, indent=2) + "\n")
    write_tables(selected, args.output)


if __name__ == "__main__":
    main()
