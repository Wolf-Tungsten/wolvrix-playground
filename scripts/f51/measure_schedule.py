"""Summarize the existing GRHSIM aggregate counters and static clock evidence."""

import argparse
from collections import Counter, defaultdict
import csv
import json
import os
from pathlib import Path
import re

from grhsim_grh_reader import WRITE_KINDS, attribute


KINDS = ("combination", "write", "call")
OWNER = re.compile(rb'"grhsim.partition": \{"t": "string\[\]", "vs": \["compute", "([^"]+)"')
KIND = re.compile(rb'"kind": "([^"]+)"')
OPERANDS = re.compile(rb'"in": \[([0-9, ]*)\]')


def timing_counters(path):
    fields = {}
    guest_cycles = None
    for line in path.read_text(errors="replace").splitlines():
        if match := re.search(r"\[EMU_PHASE_TIMING\] (model_step_count=.*)", line):
            fields = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", match[1])}
        if match := re.search(r"Guest cycle spent: (\d+)", line):
            guest_cycles = int(match[1])
    if not guest_cycles or not fields.get("eval_count") or fields["model_step_count"] != fields["eval_count"]:
        raise ValueError("missing or inconsistent event-model eval counters")
    return fields, guest_cycles


def read_profile(build, nodes, counters):
    fires = {}
    with (build / "supernodes.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            ordinal = int(row["supernode_id"])
            if ordinal not in nodes or ordinal in fires or row["phase"] != "Compute":
                raise ValueError(f"invalid Compute supernode profile ID {ordinal}")
            fires[ordinal] = int(row["fires"])
    if sum(fires.values()) != counters["compute_batch_exec_count"]:
        raise ValueError("supernode fires do not close against the aggregate counter")

    pending = [0] * 8
    passes = 0
    with (build / "compute.tsv").open() as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            passes += 1
            bins = [int(row[f"set_bits_{i}"]) for i in range(1, 9)]
            if int(row["compute_pass"]) != passes or sum(bins) != int(row["nonzero_bytes"]):
                raise ValueError(f"inconsistent Compute activity row {passes}")
            pending = [total + count for total, count in zip(pending, bins)]
    if passes != counters["total_round_count"]:
        raise ValueError("Compute activity rows do not close against the round counter")
    return fires, pending


def clock_structure(checkpoint, nodes, fires):
    by_owner = {node["partition"][1]: ordinal for ordinal, node in nodes.items()}
    groups = defaultdict(set)
    root_fires = {}
    fires_for_owner = defaultdict(set)
    clock = None
    in_operations = False
    write_kinds = {kind.encode() for kind in WRITE_KINDS}
    clock_bytes = None
    with checkpoint.open("rb") as stream:
        for line in stream:
            if not in_operations:
                if line.startswith(b'          {"name": "clock", "val": '):
                    clock = json.loads(line.strip().removesuffix(b","))["val"]
                    clock_bytes = str(clock).encode()
                if line == b'      "ops": [\n':
                    if clock is None:
                        raise ValueError("root clock input is missing")
                    in_operations = True
                continue
            if line == b"      ]\n":
                break
            tag = KIND.search(line)
            if tag is None:
                raise ValueError("unexpected GRH operation record")
            kind = tag[1]
            if kind == b"grhsim.edgeDetect":
                op = json.loads(line.strip().removesuffix(b","))
                if op["in"] == [clock]:
                    root_fires[op["out"][0]] = attribute(op, "edge")
                continue
            if kind not in write_kinds:
                operands = OPERANDS.search(line)
                if operands is None or clock_bytes not in operands[1].split(b", "):
                    continue
            owner = OWNER.search(line)
            ordinal = by_owner.get(owner[1].decode()) if owner else None
            if ordinal not in fires:
                continue
            if kind in write_kinds:
                op = json.loads(line.strip().removesuffix(b","))
                if kind == b"grhsim.latchWritePort":
                    groups["latch_write"].add(ordinal)
                    if "CG" in attribute(op, "latchSymbol", "").split("$"):
                        groups["latch_write_in_clock_gate_named_structure"].add(ordinal)
                else:
                    fires_for_owner[ordinal].add(op["in"][0])
                continue
            if nodes[ordinal]["kind"] == "combination":
                groups["direct_root_clock_operand_combination"].add(ordinal)

    for ordinal, inputs in fires_for_owner.items():
        if len(inputs) == 1 and root_fires.get(next(iter(inputs))) == "posedge":
            groups["write_only_direct_root_posedge"].add(ordinal)
    return {
        "root_clock_input": clock,
        "direct_root_edge_detector_outputs": root_fires,
        "groups": {group: {"supernodes": len(ordinals), "whole_run_fires": sum(fires[i] for i in ordinals),
                            "ordinals": sorted(ordinals)} for group, ordinals in sorted(groups.items())},
        "scope": "Static structure matched to nonzero whole-run supernode counters. "
                 "No attribution to a specific eval polarity or edge round.",
    }


def write_table(output, report):
    counters = report["counters"]
    guest_cycles = report["guest_cycles"]
    run_log = os.path.relpath(report["evidence"]["run_log"], output)
    correctness = os.path.relpath(report["evidence"]["correctness"], output)
    profile = os.path.relpath(report["evidence"]["supernodes"], output)
    activity = os.path.relpath(report["evidence"]["compute_activity"], output)
    lines = [
        "## C. 调度工作量",
        "",
        "| 指标 / 求值类型 | 轮次 | 超节点 | 受检入口 | 事件门拦截 | 执行 | 确实变化 | 观测值与证据 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for label, key in (
        ("求值", "eval_count"), ("Compute 轮", "total_round_count"),
        ("只执行一轮的求值", "round1_count"), ("恰好执行两轮的求值", "round2_count"),
    ):
        count = counters[key]
        lines.append(f"| {label} | 全部 | 全部 | — | — | — | — | "
                     f"{count:,}（每模拟周期 {count / guest_cycles:.6f}） [运行日志]({run_log}) |")
    kinds = {"combination": "组合", "write": "写", "call": "调用"}
    for kind, count in report["executions_by_kind"].items():
        lines.append(f"| 全部求值 | 全部 | {kinds[kind]} | 未测出 | "
                     f"{'0（无事件门）' if kind == 'combination' else '未测出'} | {count:,} | 未测出 | "
                     f"每模拟周期 {count / guest_cycles:,.3f} [超节点计数]({profile}) · [汇总](scheduling.json) |")
    for row in report["root_eval_polarity_times_round_edge_times_kind"]:
        polarity = "上升沿求值" if row["eval"] == "posedge" else "下降沿求值"
        edge = "有边沿" if row["round"] == "with_edge" else "无边沿"
        blocked = "0（无事件门）" if row["blocked"] == 0 else "未测出"
        lines.append(f"| {polarity} | {edge} | {kinds[row['kind']]} | 未测出 | {blocked} | "
                     "未测出 | 未测出 | [计数维度](scheduling.json) |")
    lines.extend([
        f"| 非零活动字节进入次数 | 全部 | 全部 | — | — | — | — | "
        f"{sum(report['active_bytes_by_initial_set_bits'].values()):,} [活动直方图]({activity}) |",
        f"| 非零字节入口时置位数之和 | 全部 | 全部 | — | — | — | — | "
        f"{report['activation_pending_bits_at_byte_entry']:,} [活动直方图]({activity}) |",
        f"| 实际变化标量状态槽次 | 全部 | 全部 | — | — | — | — | "
        f"{counters['touched_scalar_state_count']:,} [运行日志]({run_log}) |",
        "",
        f"计数含启动复位，按运行日志的 {guest_cycles:,} 个模拟周期归一化。"
        f"两套超节点执行总数及 Compute 轮数分别校验一致。 [运行日志]({run_log}) · "
        f"[正确性]({correctness}) · [汇总](scheduling.json)",
        "",
        "`WOLVRIX_GRHSIM_PERF` 提供全程次数，`WOLVRIX_GRHSIM_SN_TIMING` 提供逐超节点全程执行次数和逐轮活动字节直方图。"
        "现有输出缺少求值极性、轮内边沿标记、各类入口检查与拒绝计数，以及按超节点累计的实际变化次数。"
        "字节进入后，同一字节里的前序超节点还能置位后继入口。标量状态计数以槽为单位。"
        "原生执行计数的 writer 记录以访问站点为单位。 [计数汇总](scheduling.json) · "
        "[原生执行计数定义](../../../../../../scripts/grhsim_execution_counts.py)",
        "",
    ])
    group_labels = {
        "direct_root_clock_operand_combination": "直接读根时钟电平的组合",
        "latch_write": "包含锁存器写口",
        "latch_write_in_clock_gate_named_structure": "包含名为 CG 的时钟门控结构里的锁存器写口",
        "write_only_direct_root_posedge": "写口事件操作数均为根时钟直接上升沿",
    }
    groups = report["clock_structure"]["groups"]
    observed = "。".join(f"{group_labels[key]}涉及 {data['supernodes']:,} 个曾执行的超节点，"
                         f"全程执行 {data['whole_run_fires']:,} 次" for key, data in groups.items())
    if observed:
        lines.extend([
            "下降沿实际执行者未测出。冻结图与全程计数可以确认以下结构的存在及执行总数。"
            f"{observed}。类别之间可重叠。 [冻结图和逐类超节点编号](scheduling.json)",
            "",
        ])
    lines.extend(["```sh", "make -f scripts/f51/measure.mk c-build JOBS=6",
                  "make -f scripts/f51/measure.mk c-run c-summary", "```", ""])
    (output / "scheduling.md").write_text("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--run-log", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.output.resolve().is_relative_to(args.build.parent.resolve()):
        raise ValueError("report path outside counting round")
    correctness = args.build / "correctness.json"
    if not json.loads(correctness.read_text())["correctness_ok"]:
        raise ValueError("counting run failed frozen correctness comparison")
    nodes = {row["ordinal"]: row for row in json.loads(args.manifest.read_text())["compute_functions"]}
    if set(row["kind"] for row in nodes.values()) != set(KINDS):
        raise ValueError("unexpected supernode classes")
    counters, guest_cycles = timing_counters(args.run_log)
    fires, pending = read_profile(args.build, nodes, counters)
    totals = Counter()
    for ordinal, count in fires.items():
        totals[nodes[ordinal]["kind"]] += count

    null_split = [
        {"eval": eval_edge, "round": edge_round, "kind": kind, "checked": None,
         "blocked": 0 if kind == "combination" else None,
         "executed": None, "changed": None}
        for eval_edge in ("posedge", "negedge")
        for edge_round in ("with_edge", "without_edge")
        for kind in KINDS
    ]
    evidence = {"correctness": str(correctness), "run_log": str(args.run_log),
                "supernodes": str(args.build / "supernodes.tsv"),
                "compute_activity": str(args.build / "compute.tsv"),
                "manifest": str(args.manifest), "checkpoint": str(args.checkpoint)}
    report = {
        "schema": "f51-r00b-scheduling.v1",
        "guest_cycles": guest_cycles,
        "includes_reset_evals": True,
        "counters": counters,
        "executions_by_kind": {kind: totals[kind] for kind in KINDS},
        "executed_supernodes_by_kind": {
            kind: sum(nodes[ordinal]["kind"] == kind for ordinal in fires) for kind in KINDS},
        "active_bytes_by_initial_set_bits": dict(enumerate(pending, 1)),
        "activation_pending_bits_at_byte_entry": sum(i * n for i, n in enumerate(pending, 1)),
        "per_guest_cycle_including_reset": {
            "evals": counters["eval_count"] / guest_cycles,
            "rounds": counters["total_round_count"] / guest_cycles,
            "executions_by_kind": {kind: totals[kind] / guest_cycles for kind in KINDS},
        },
        "root_eval_polarity_times_round_edge_times_kind": null_split,
        "split_limit": "Existing flags expose a whole-run supernode histogram and a per-round pending-byte "
                       "popcount histogram. They omit root clock polarity, edge-round status, checked "
                       "entries by owner, event rejection and per-owner net state change.",
        "clock_structure": clock_structure(args.checkpoint, nodes, fires),
        "evidence": evidence,
    }
    path = args.output / "scheduling.json"
    partial = path.with_suffix(".json.part")
    partial.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    partial.replace(path)
    write_table(args.output, report)


if __name__ == "__main__":
    main()
