"""Collect F49-compatible leaf-symbol samples for the R00b comparisons."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import shlex
import subprocess
from types import SimpleNamespace

import attribution
from branch_record import ALL_MISSES, DIRECTION_MISSES, UNCONDITIONAL_MISSES
import gate
from grhsim_cpu_profile import phase_category, symbols as native_symbols
from mispredict_constructs import symbolize, text_section
from noise import measurement_locks
from run_perf import command_for, environment, read_run_endpoint
from sampling import reference_endpoint
from tuning import read


EVENTS = ("cycles:u", "instructions:u", "branch-misses:u", "ic_cache_fill_sys:u")
BRANCH_EVENTS = (ALL_MISSES, DIRECTION_MISSES, UNCONDITIONAL_MISSES,
                 "ex_ret_brn_ind_misp:u", "ex_ret_near_ret_mispred:u")
DIFFTEST_OBJECTS = {
    "diffstate", "difftest", "difftest-dpic", "difftest-extmodule", "difftrace",
    "globalmem", "golden", "goldenmem", "instructions", "load", "refill",
    "refproxy", "spikedasm", "store", "sync_states", "tlb", "traps",
}
PHASES = {
    "input": "p_input", "event": "p_event", "compute_schedule": "p_compute",
    "compute_supernode": "p_compute", "nba_schedule": "p_nba", "nba_block": "p_nba",
    "commit_schedule": "p_commit", "commit_block": "p_commit", "output": "p_output",
    "evaluator": "eval",
}
COMPUTE_CLASSES = ("dispatch", "supernode_body", "state_detection_and_publication", "unresolved")
OFFSET = re.compile(r"\+0x([0-9a-f]+)$")


def run_logged(command, log):
    (log.parent / f"{log.stem}.command.txt").write_text(shlex.join(command) + "\n")
    with log.open("w") as stream:
        subprocess.run(command, cwd=gate.ROOT, env=environment(), stdout=stream,
                       stderr=subprocess.STDOUT, check=True)


def record(args, destination, binary, side):
    design = "gsim" if side == "gsim" else "grh"
    wanted = EVENTS[:2] if side == "gsim" else EVENTS
    perf_data = destination / "perf.data"
    with measurement_locks(args.lock, args.round):
        gate.quiet()
        with gate.private_executable(binary, args.round) as private:
            prefix = ["timeout", "--signal=KILL", "300s", "taskset", "-c", str(args.cpu),
                      "perf", "record", "--no-buildid-cache", "-e", ",".join(wanted),
                      "-F", "997", "-o", str(perf_data), "--", *gate.launch_prefix(),
                      "--exec", str(private), "--", "stdbuf", "-oL", "-eL"]
            command = command_for(args, destination, design, "base", prefix)
            log = destination / "make.log"
            run_logged(command, log)
            *endpoint, _ = read_run_endpoint(log, ignore_perf_lines=True)
            if tuple(endpoint) != reference_endpoint(side):
                raise ValueError(f"{log}: unexpected endpoint {endpoint}")
            saved_binary = destination / "profile-emu"
            shutil.copy2(private, saved_binary)
            if gate.digest(saved_binary) != gate.digest(binary):
                raise ValueError("Saved profile executable differs from measured code")
            # perf resolves symbols against the still-live private executable.
            with (destination / "samples.txt").open("w") as stream:
                subprocess.run(["perf", "script", "-i", str(perf_data), "-F",
                                "period,event,ip,sym,symoff,dso"], env=environment(),
                               stdout=stream, check=True)
            if side == "single-clock":
                run_logged(["perf", "report", "--stdio", "--no-children", "--percent-limit", "0",
                            "-s", "dso,symbol", "--show-nr-samples", "--show-total-period",
                            "-i", str(perf_data)], destination / "perf-report.txt")
            metadata = {"events": wanted, "private": str(private), "endpoint": endpoint,
                        "saved_binary": str(saved_binary),
                        "cpu": args.cpu, "launch": gate.launch_metadata(),
                        "sha256": gate.digest(binary)}
            gate.publish(destination / "recording.json", metadata, workspace=args.round)
            return metadata


def leaf_symbols(binary):
    object_symbols = defaultdict(set)
    for obj in sorted((binary.parent / "other").glob("*.o")):
        for name in (False, True):
            command = ["nm", "--format=posix", "--defined-only", str(obj)]
            if name:
                command.insert(1, "-C")
            contents = subprocess.check_output(command, text=True, errors="replace")
            for line in contents.splitlines():
                fields = line.rsplit(maxsplit=3)
                if len(fields) == 4 and fields[1] in "TtWw":
                    object_symbols[fields[0]].add(obj.stem)
    if not object_symbols:
        raise ValueError(f"{binary}: missing harness object symbols")
    return object_symbols


def model_leaf(symbol, side):
    if side == "gsim":
        return symbol.startswith(("SSimTop::", "_ZN7SSimTop", "_ZNK7SSimTop"))
    return "GrhSIM_SimTop::" in symbol or symbol.startswith(
        ("_ZN13GrhSIM_SimTop", "_ZNK13GrhSIM_SimTop"))


def native_phase(symbol):
    method = symbol
    if method.startswith("_ZN13GrhSIM_SimTop"):
        method = method.split("GrhSIM_SimTop", 1)[1]
        width = len(method) - len(method.lstrip("0123456789"))
        method = f"GrhSIM_SimTop::{method[width:width + int(method[:width])]}("
    return PHASES.get(phase_category(method), "other_model")


def owner(symbol, dso, private, side, objects):
    if "nemu-interpreter" in dso:
        return "NEMU"
    if dso != private:
        return "shared_libraries_or_unresolved"
    if model_leaf(symbol, side):
        return "model"
    origin = objects.get(symbol, set())
    if origin and origin <= DIFFTEST_OBJECTS:
        return "difftest"
    if origin and not origin & DIFFTEST_OBJECTS:
        return "harness"
    return "unresolved_executable"


def sample_rows(path):
    with path.open() as stream:
        for line in stream:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            match = attribution.SAMPLE.fullmatch(line)
            if match is None:
                raise ValueError(f"{path}: invalid perf sample {line.rstrip()}")
            period, event, ip, symbol, dso = match.groups()
            offset = OFFSET.search(symbol)
            yield int(period), event, int(ip, 16), (symbol[:offset.start()] if offset else symbol), dso, (
                int(offset[1], 16) if offset else 0)


def read_samples(path, keys):
    observations = Counter()
    symbols = defaultdict(Counter)
    totals = Counter()
    for period, event, _, symbol, dso, _ in sample_rows(path):
        if event in keys:
            symbols[(dso, symbol)][event] += period
            totals[event] += period
            observations[event] += 1
    if any(not totals[event] for event in keys):
        raise ValueError(f"{path}: missing samples for {keys}")
    return symbols, totals, observations


def counter_totals(args, binary, side, sha, events):
    if args.stat:
        result = read(args.stat)
        if (result["binary_sha256"] != sha or result["cpu"] != args.cpu
                or tuple(result["endpoint"]) != reference_endpoint(side)):
            raise ValueError(f"{args.stat}: binary, CPU or endpoint differs from the profile")
        if set(result["running_percent"].values()) != {100.0}:
            raise ValueError("Counter totals were multiplexed")
        return {event: result["counts"][event] for event in events}, str(args.stat), None
    if side == "complete":
        r00b_stat = args.round / "p1/inline-on-guards-off/counters.json"
        if r00b_stat.is_file():
            result = read(r00b_stat)
            if (result["binary_sha256"] != sha or result["cpu"] != args.cpu
                    or tuple(result["endpoint"]) != reference_endpoint("complete")):
                raise ValueError(f"{r00b_stat}: binary, CPU or endpoint differs from the profile")
            if set(result["running_percent"].values()) != {100.0}:
                raise ValueError(f"{r00b_stat}: counters were multiplexed")
            return {event: result["counts"][event] for event in events}, str(r00b_stat), None
    verdict_file = args.f49 / "rounds/F50/verdict.json"
    verdict = read(verdict_file)
    registered = {"complete": "complete-candidate", "gsim": "gsim",
                  "single-clock": "single-clock-frontier"}[side]
    registered_sha = verdict["sha256"][registered]
    same_text = None
    if registered_sha != sha:
        reference = Path(verdict["binaries"][registered])
        if gate.digest(reference) != registered_sha or text_section(binary) != text_section(reference):
            raise ValueError("Archived PMU totals require matching binary code or --stat")
        same_text = text_section(binary)
    if verdict["launch"] != gate.launch_metadata() or verdict["cpu"] != args.cpu:
        raise ValueError("Archived totals differ in launch or CPU")
    means = verdict["summary"][registered]
    return {event: means[event]["mean"] for event in events}, str(verdict_file), same_text


def summarize(args, destination, binary, side, recording):
    private, endpoint, events = (recording[key] for key in ("private", "endpoint", "events"))
    checksum = gate.digest(binary)
    if (recording["sha256"] != checksum or recording["cpu"] != args.cpu
            or recording["launch"] != gate.launch_metadata()):
        raise ValueError("Recording refers to a different binary, CPU or launch mode")
    means, means_file, identical_text = counter_totals(args, binary, side, checksum, events)
    objects = leaf_symbols(binary)
    symbols, totals, samples = read_samples(destination / "samples.txt", events)
    shares = defaultdict(Counter)
    phases = defaultdict(Counter)
    out_of_line_bodies = Counter()
    mixed_batches = Counter()
    for (dso, symbol), weights in symbols.items():
        category = owner(symbol, dso, private, side, objects)
        shares[category].update(weights)
        if side != "gsim" and category == "model":
            phase = native_phase(symbol)
            phases[phase].update(weights)
            if phase == "p_compute":
                if phase_category(symbol) == "compute_supernode" or (
                        symbol.startswith("_ZN13GrhSIM_SimTop") and "sn_" in symbol):
                    out_of_line_bodies.update(weights)
                elif "compute_active_batch_" in symbol:
                    mixed_batches.update(weights)
    report = {
        "binary": str(binary), "sha256": checksum, "cpu": args.cpu, "endpoint": endpoint,
        "profile_executable": recording["saved_binary"],
        "launch": gate.launch_metadata(), "counter_totals": means, "counter_totals_file": means_file,
        "archived_text_match": identical_text, "sample_period_totals": totals, "sample_counts": samples,
        "evidence": {name: str(destination / name) for name in
                     ("make.command.txt", "make.log", "perf.data", "samples.txt", "recording.json",
                      "profile-emu")},
        "method": "Leaf IP weights use perf sample periods. Scaled counts multiply shares by perf stat "
                  "totals. Core PMU overflow IPs can skid. Difftest and harness use code symbols in their "
                  "linked objects. Shared library leaves have no causal attribution.",
        "owner_classes": attribution.scale_classes(
            shares, totals, means,
            categories=("model", "difftest", "NEMU", "harness", "shared_libraries_or_unresolved",
                        "unresolved_executable")),
        "phase_classes": attribution.scale_classes(
            phases, totals, means, categories=sorted(set(PHASES.values()) | phases.keys())),
        "compute_symbol_subtotals": attribution.scale_classes(
            {"out_of_line_supernodes": out_of_line_bodies, "batch_symbols": mixed_batches},
            totals, means, categories=("out_of_line_supernodes", "batch_symbols")),
    }
    functions = []
    for (dso, symbol), weights in symbols.items():
        share = {event: weights[event] / totals[event] for event in events}
        functions.append({"dso": binary.name if dso == private else dso, "symbol": symbol,
                          "sample_period": dict(weights), "share": share,
                          "estimate": {event: share[event] * means[event] for event in events}})
    report["top_symbols"] = {
        event: sorted(functions, key=lambda row: -row["share"][event])[:20] for event in events
    }
    if side == "single-clock":
        report["evidence"]["perf-report.txt"] = str(destination / "perf-report.txt")
    gate.publish(destination / "profile.json", report, workspace=args.round)


def compute_construct(source, symbol):
    code = source.split("//", 1)[0].split("/*", 1)[0].strip()
    if not code or code.startswith("#"):
        return "unresolved"
    if "needs_next_round" in code and "= true" in code:
        return "state_detection_and_publication"
    if "compute_partition_pending_bits[" in code and "|=" in code:
        return "state_detection_and_publication"
    if any(token in code for token in ("_boundary_changed_", "_publication_changed_",
                                      "_state_changed_", "_write_changed_")):
        return "state_detection_and_publication"
    if "compute_boundary_value." in code and " = " in code and "compute_boundary_value." in code.split(" = ", 1)[0]:
        return "state_detection_and_publication"
    if "committed_state_value." in code and (
            (" = " in code and "committed_state_value." in code.split(" = ", 1)[0])
            or ("!=" in code and any(name in code for name in ("_written_value_", "_new_value_")))):
        return "state_detection_and_publication"
    if (symbol.startswith("GrhSIM_SimTop::p_compute")
            or any(token in code for token in ("compute_active_flags_", "event_gate_open_",
                                               "compute_partition_pending_bits[", "compute_pending_word("))
            or re.search(r"\b(?:sn_\d+|compute_active_batch_\d+)(?:_chunk\d+)?\(", code)):
        return "dispatch"
    if code in ("{", "}") or code.startswith(("return ", "void ", "bool GrhSIM_",
                                           "chunkFrame_compute_active_batch_")):
        return "unresolved"
    return "supernode_body"


def summarize_lines(args, destination, binary):
    report = read(destination / "profile.json")
    recording = read(destination / "recording.json")
    line_binary = args.line_build / "emu/grhsim-compile/emu"
    original_text, line_text = text_section(binary), text_section(line_binary)
    available = {
        "binary": str(binary), "line_table_binary": str(line_binary),
        "original_text": original_text, "line_table_text": line_text,
    }
    target = destination / "compute-lines.json"
    if original_text != line_text:
        gate.publish(target, {**available, "reason": "DWARF rebuild changed .text"}, workspace=args.round)
        return
    native = native_symbols(binary)
    addresses = defaultdict(list)
    for address, (size, name) in native.items():
        addresses[name].append((address, size))
    # Locate the PIE load base using perf's per-symbol offset and the original ELF.
    weighted_pcs = defaultdict(Counter)
    deltas = Counter()
    for period, event, ip, name, dso, offset in sample_rows(destination / "samples.txt"):
        if dso != recording["private"] or native_phase(name) != "p_compute":
            continue
        weighted_pcs[(ip, name)][event] += period
        matches = addresses[name]
        if len(matches) == 1 and offset < matches[0][1]:
            deltas[ip - matches[0][0] - offset] += 1
    if len(deltas) != 1:
        raise ValueError(f"Sample addresses disagree with original ELF code offsets: {deltas.most_common(5)}")
    (delta,) = deltas
    weighted_pcs = {(ip - delta, name): counts for (ip, name), counts in weighted_pcs.items()}
    frames = symbolize(line_binary, {address for address, _ in weighted_pcs})
    by_source = defaultdict(list)
    classes = defaultdict(Counter)
    for (address, symbol), counts in weighted_pcs.items():
        location = next((frame for frame in frames[address]
                         if frame["Line"] and Path(frame["FileName"]).name.startswith("grhsim_SimTop")), None)
        if location:
            by_source[Path(location["FileName"]).name].append((location["Line"], symbol, counts))
        else:
            classes["unresolved"].update(counts)
    for name, samples in by_source.items():
        with (args.build / "model" / name).open() as stream:
            source_lines = stream.readlines()
        for line, symbol, counts in samples:
            category = compute_construct(source_lines[line - 1], symbol)
            classes[category].update(counts)
    for event in recording["events"]:
        expected = report["phase_classes"]["p_compute"]["sample_period"][event]
        if sum(weights[event] for weights in classes.values()) != expected:
            raise ValueError(f"Compute source buckets do not reconcile for {event}")
    result = {
        **available, "method": "Source-line buckets for original F50 sampled IPs. ELF code offsets "
                               "were validated by a common relocation delta and identical .text SHA-256. "
                               "Clang optimization and PMU skid can move samples between source lines.",
        "classes": attribution.scale_classes(classes, report["sample_period_totals"], report["counter_totals"],
                                              categories=COMPUTE_CLASSES),
        "profile": str(destination / "profile.json"), "distinct_compute_pcs": len(weighted_pcs),
    }
    gate.publish(target, result, workspace=args.round)


def make_report(args):
    output = args.round / "codex"
    profiles = args.round / "profiles"
    reports = {path.parent.name: read(path) for path in profiles.glob("*/profile.json")}
    branch_path = profiles / "branch/branch.json"
    branch = read(branch_path) if branch_path.is_file() else None
    line_path = profiles / "complete/compute-lines.json"
    lines = read(line_path) if line_path.is_file() else None
    combined = {"profiles": reports, "branch_counters": branch, "compute_lines": lines}
    gate.publish(output / "profile.json", combined, workspace=args.round)

    def fmt(row, event):
        return f"{row['estimate'][event] / 1e9:.3f}（{row['share'][event]:.3%}）"

    def cells(row, events=EVENTS):
        return " | ".join(fmt(row, event) for event in events) if row else " | ".join(
            "未测出" for _ in events)

    def evidence(label, filename="profile.json"):
        return f"[{label}](../profiles/{label}/{filename})"

    def owner_row(label, title, category):
        row = reports.get(label, {}).get("owner_classes", {}).get(category)
        link = evidence(label) if label in reports else "—"
        return f"| {label} | {title} | {cells(row, EVENTS[:2])} | {link} |"

    headings = "周期 G（占整机） | 指令 G（占整机）"
    rows = [
        "## A. 模型之外的份额", "",
        f"| 构建 | 采样落点 | {headings} | 证据 |",
        "| --- | --- | ---: | ---: | --- |",
    ]
    owners = (("difftest", "difftest 对象"), ("NEMU", "NEMU DSO"), ("harness", "测试台对象"),
              ("shared_libraries_or_unresolved", "共享库及其他未归因"),
              ("unresolved_executable", "可执行文件内未归因"), ("model", "生成模型"))
    candidates = sorted(set(reports) - {"complete", "gsim", "single-clock"})
    for label in ("complete", "gsim", *candidates):
        rows.extend(owner_row(label, title, category) for category, title in owners)
    rows.extend([
        "",
        "以非精确 Core PMU 溢出采样的叶符号归因，按 period 权重缩放到整次 CoreMark 50k 的用户态计数。"
        "difftest 与测试台按各自链接对象的函数符号识别，NEMU 按动态库识别。"
        "共享库叶符号没有调用者信息，故三项直接归因是可观察的下限。"
        "完整模型使用 R00b 同一构建的 P1 单次计数，GSIM 使用 F50 判定均值并用同哈希 ELF 计数。"
        "未取到样本的类别显示为 0.000 G。",
        "",
        "## B. 完整模型阶段", "",
        f"| 构建 | 阶段或源代码分类 | {headings} | 预测失败 G（占整机） | 取指填充 G（占整机） | 证据 |",
        "| --- | --- | ---: | ---: | ---: | ---: | --- |",
    ])
    for label in ("complete", *candidates):
        profile = reports.get(label)
        for phase in ("p_input", "p_event", "p_compute", "p_nba", "p_output", "eval", "other_model"):
            row = profile["phase_classes"].get(phase) if profile else None
            rows.append(f"| {label} | {phase} | {cells(row)} | {evidence(label) if profile else '—'} |")
    for category, name in (("dispatch", "↳ 调度、入口判断和活动位扫描"),
                           ("supernode_body", "↳ 超节点本体"),
                           ("state_detection_and_publication", "↳ 状态变化检测、置位和发布"),
                           ("unresolved", "↳ 源行未归类")):
        row = lines.get("classes", {}).get(category) if lines else None
        link = evidence("complete", "compute-lines.json") if lines else "—"
        rows.append(f"| complete | {name} | {cells(row)} | {link} |")
    rows.extend([
        "",
        "阶段使用叶符号的独占采样。超节点和批次计入 Compute，NBA 块计入 NBA，求值循环仅含"
        " `eval` 符号自身。内联到调用方的机器指令随调用方归因。计数来自一个采样运行。"
    ])
    if lines and lines.get("classes"):
        rows.append("Compute 子项依据与原 ELF 的 `.text` 一致的 DWARF 行表划分。"
                    "同一机器指令可合并多行源语句，PMU 采样 IP 也可能越过语句边界。")
    else:
        reason = "行表构建的机器码发生变化" if lines else "缺少经过一致性验证的地址到源行映射"
        rows.append(f"Compute 三个子项未测出，{reason}。")
    rows.extend([
        "",
        "## D. 预测失败与取指填充", "",
        "| 排名 | 预测失败符号或类型 | 预测失败 G（占整机） | 取指填充符号 | 取指填充 G（占整机） | 证据 |",
        "| ---: | --- | ---: | --- | ---: | --- |",
    ])
    full = reports.get("complete", {})
    miss, fill = EVENTS[2:]
    misses = full.get("top_symbols", {}).get(miss, [])
    fills = full.get("top_symbols", {}).get(fill, [])

    def symbol(row):
        name = row["symbol"].replace("|", "&#124;").replace("`", "'")
        return f"`{name}`"

    if misses and fills:
        for rank, (miss_row, fill_row) in enumerate(zip(misses, fills), 1):
            rows.append(f"| {rank} | {symbol(miss_row)} | {fmt(miss_row, miss)} | {symbol(fill_row)} "
                        f"| {fmt(fill_row, fill)} | {evidence('complete')} |")
        m = sum(row["share"][miss] for row in misses)
        f = sum(row["share"][fill] for row in fills)
        rows.append(f"| 合计 | 前 20 个 | {m:.3%} | 前 20 个 | {f:.3%} | {evidence('complete')} |")
    else:
        rows.append("| — | 前 20 个 | 未测出 | 前 20 个 | 未测出 | — |")
    branch_counts = branch["counts"] if branch else {}
    branch_names = ("全部预测失败", "方向预测失败", "无条件间接分支预测失败",
                    "间接分支执行级预测失败", "近返回预测失败")
    for name, event in zip(branch_names, BRANCH_EVENTS, strict=True):
        if branch:
            count = branch_counts[event]
            result = f"{count / 1e9:.3f}（{count / branch_counts[ALL_MISSES]:.3%}）"
            link = evidence("branch", "branch.json")
        else:
            result, link = "未测出", "—"
        rows.append(f"| — | {name} | {result} | — | — | {link} |")
    rows.extend([
        "",
        "前 20 个符号依据溢出采样 IP，排名可受滑移影响。方向预测失败使用 AMD `ex_ret_msprd_brnch_instr_dir_msmtch`，"
        "间接跳转对应无条件间接分支计数。近返回与执行级间接计数作为交叉核验，可能与其他计数重叠。",
        "",
        "## F. 单周期前沿函数级分解", "",
        "| 函数或阶段 | 周期 G（占整机） | 指令 G（占整机） | 预测失败 G（占整机） | 取指填充 G（占整机） | 证据 |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ])
    single = reports.get("single-clock", {})
    for phase in ("p_input", "p_event", "p_compute", "p_commit", "p_output", "eval", "other_model"):
        row = single.get("phase_classes", {}).get(phase)
        rows.append(f"| {phase} | {cells(row)} | {evidence('single-clock') if row else '—'} |")
    functions = single.get("top_symbols", {}).get(EVENTS[0], ())
    for row in functions:
        rows.append(f"| {symbol(row)} | {cells(row)} | {evidence('single-clock', 'perf-report.txt')} |")
    rows.extend([
        "",
        "阶段行按函数归并，用于与 B 对照。一级采样函数表见原始 `perf report --no-children`。",
        "",
        "```sh",
        "make -f scripts/f51/measure.mk measure-profile",
        "make -f scripts/f51/measure.mk measure-profile F51_PROFILE_SIDE=gsim",
        "make -f scripts/f51/measure.mk measure-profile F51_PROFILE_SIDE=single-clock",
        "make -f scripts/f51/measure.mk measure-profile F51_PROFILE_SIDE=branch",
        "make -f scripts/f51/measure.mk measure-profile-line-build JOBS=6",
        "make -f scripts/f51/measure.mk measure-profile-lines",
        "make -f scripts/f51/measure.mk measure-profile-report",
        "```", "",
    ])
    (output / "profile.md").write_text("\n".join(rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("side", choices=("complete", "gsim", "single-clock", "branch", "lines", "report"))
    for key in ("round", "f49", "lock", "rtl"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--stat", type=Path)
    parser.add_argument("--line-build", type=Path)
    parser.add_argument("--label")
    args = parser.parse_args()
    args.round = args.round.resolve(strict=True)
    args.root = gate.ROOT
    if args.side == "report":
        make_report(args)
        return
    binary = args.build / ("gsim-compile/emu" if args.side == "gsim" else "emu/grhsim-compile/emu")
    binary = binary.resolve(strict=True)
    args.grh = args.gsim = binary
    label = args.label or ("complete" if args.side == "lines" else args.side)
    destination = gate.inside(args.round / "profiles" / label, args.round)
    destination.mkdir(parents=True, exist_ok=True)
    scratch = args.round / "tmp"
    scratch.mkdir(exist_ok=True)
    os.environ.update(TMPDIR=str(scratch), PERF_BUILDID_DIR=str(scratch / "perf-buildid"),
                      PERF_CONFIG_NOGLOBAL="1", PERF_CONFIG_NOSYSTEM="1")
    print(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {args.side} start", flush=True)
    if args.side == "branch":
        args.output = destination
        completed = destination / "branch.json"
        checksum = gate.digest(binary)
        if completed.is_file():
            result = read(completed)
            if result["binary_sha256"] != checksum or result["cpu"] != args.cpu:
                raise ValueError("Branch counters refer to a different binary or CPU")
        else:
            trials = sorted((destination / "direction").glob("*-complete"))
            ordinal = max((int(run.name.split("-", 1)[0]) for run in trials), default=0) + 1
            with measurement_locks(args.lock, args.round):
                gate.quiet()
                result = gate.run_one(args, ordinal, "grh", "direction", "complete", events=BRANCH_EVENTS,
                                      fresh_copy=True, expected_endpoint=reference_endpoint("complete"),
                                      workspace=args.round)
            if gate.digest(binary) != checksum:
                raise ValueError("Executable changed during the branch counter run")
            gate.publish(completed, {**result, "binary_sha256": checksum, "cpu": args.cpu,
                                     "binary": str(binary), "perf_csv": str(destination / "direction"
                                                                             / f"{ordinal}-complete"
                                                                             / "perf.csv")},
                         workspace=args.round)
    elif args.side == "lines":
        if args.line_build is None:
            parser.error("lines requires --line-build")
        summarize_lines(args, destination, binary)
    else:
        if args.stat:
            counter_totals(args, binary, args.side, gate.digest(binary),
                           EVENTS[:2] if args.side == "gsim" else EVENTS)
        recorded = destination / "recording.json"
        if recorded.is_file():
            recording = read(recorded)
            saved_binary = destination / "profile-emu"
            if not saved_binary.is_file():
                shutil.copy2(binary, saved_binary)
                recording["saved_binary"] = str(saved_binary)
                gate.publish(recorded, recording, workspace=args.round)
        else:
            recording = record(args, destination, binary, args.side)
        summarize(args, destination, binary, args.side, recording)
    print(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {args.side} complete", flush=True)


if __name__ == "__main__":
    main()
