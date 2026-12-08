#!/usr/bin/env python3
"""Summarize F56 micro captures and the corresponding frozen SimTop instances."""

import argparse
from collections import Counter
import csv
from functools import cache
import gzip
from itertools import groupby
import json
from operator import itemgetter
import os
from pathlib import Path

from aggregate_gsim_structure import EDGE_COLUMNS, GROUP_COLUMNS, read_tsv


SIDES = (("gsim", "cap15"), ("grhsim", "noguide"))
FIELDS = {"sn": "SN", "xv": "XV 合计", "xv_data": "XV 普通", "xv_state": "XV 状态读",
          "members": "成员", "singletons": "单成员 SN"}
KINDS = {"combinational": "组合", "writes": "写", "calls": "调用"}
ROLLUP_VERSION = 1


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def write_text(path, data):
    temporary = path.with_name(f"{path.name}.{os.getpid()}.partial")
    temporary.write_text(data, encoding="utf-8")
    temporary.replace(path)


def usable(status):
    return not status.exists() or status.read_text(encoding="ascii").strip() == "0"


def load_capture(directory, side, label, *, replay, replay_root):
    output = directory / side
    if replay and side == "grhsim":
        output = (replay_root / directory.name if replay_root else directory) / side / "replay"
    if not usable(directory / "extract.status") or not usable(output / "structure.status"):
        return None
    stats = read_json(output / f"structure-{label}.json")
    if stats is None:
        return None
    manifest = read_json(directory / "manifest.json")
    if manifest is not None:
        expected = manifest["artifacts"][side]["sha256"]
        if stats["input_sha256"] != expected or stats["top"] != manifest["top"]:
            return None
    return stats


def graph_counts(stats):
    values = stats["xv"]["unique_values"]
    return [stats["sn"]["main"], values["including_state_read"],
            values["excluding_state_read"], values["state_read"],
            stats["members"]["total_nodes"], stats["members"]["singleton_supernodes"]]


def frozen_capture(root, side, label):
    directory = root / side
    return (directory / f"structure-{label}.json", directory / f"modules-{label}.tsv",
            directory / f"members-{label}.tsv.gz")


def exact_module_rows(paths, source, module_file):
    if not source or not module_file.is_file():
        return {}
    depth = source["modules"]["prefix_depth"]
    retained = source["modules"]["retained_instance"]
    with module_file.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    totals = {}
    for path in paths:
        if retained and path.startswith(retained + "."):
            continue
        if path != retained and path.count(".") + 1 > depth:
            continue
        exact = [row for row in rows if row["instance_path"] == path or
                 row["instance_path"].startswith(path + ".")]
        totals[path] = [sum(int(row[field]) for row in exact)
                        for field in ("supernodes", "xv_including_state_read")]
    return totals


def gsim_producers(raw):
    groups_file = raw / "groups.tsv"
    crossings_file = raw / "edges.tsv"
    if not groups_file.is_file() or not crossings_file.is_file():
        return None
    ordinary = {group for group, reset, _ in read_tsv(groups_file, GROUP_COLUMNS) if reset == "0"}
    # The exporter excludes same-group reads. Exclude dedicated reset readers here and
    # dedicated reset producers when intersecting with the ordinary member rows.
    return {producer for producer, reader, _ in read_tsv(crossings_file, EDGE_COLUMNS) if reader in ordinary}


def member_totals(paths, side, path, producers):
    selected = set(paths)

    @cache
    def ancestors(instance):
        matches = []
        while instance:
            if instance in selected:
                matches.append(instance)
            instance = instance.rpartition(".")[0]
        return matches

    sn = Counter()
    xv = Counter()
    supernodes = crossings = 0
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream, delimiter="\t", strict=True)
        header = next(rows)
        owner_column = header.index("instance_path")
        gsim = side == "gsim"
        if gsim:
            reset_column = header.index("is_reset_group")
            emitted_column = header.index("is_emitted")
            producer_column = header.index("id")
        for _, members in groupby(rows, itemgetter(header.index("supernode_id"))):
            votes = Counter()
            emitted = True
            for row in members:
                if gsim:
                    if row[reset_column] == "1":
                        continue
                    emitted = row[emitted_column] == "1"
                instance = row[owner_column]
                votes[instance] += 1
                if producers is not None and row[producer_column] in producers:
                    xv.update(ancestors(instance))
                    crossings += 1
            if votes and emitted:
                owner = min(votes, key=lambda instance: (-votes[instance], instance))
                sn.update(ancestors(owner))
                supernodes += 1
    return sn, xv, supernodes, crossings


def baseline_totals(root, micro, paths):
    inputs = [path for side, label in SIDES for path in frozen_capture(root, side, label)]
    raw = root / "rounds/R00b/cap15/raw"
    inputs.extend((raw / "groups.tsv", raw / "edges.tsv"))
    identity = {"version": ROLLUP_VERSION, "instances": sorted(set(paths)), "inputs": {}}
    for path in inputs:
        if path.is_file():
            info = path.stat()
            identity["inputs"][str(path.resolve())] = [info.st_size, info.st_mtime_ns]
    cache_file = micro / "whole-instance-counts.json"
    previous = read_json(cache_file)
    if previous and previous["identity"] == identity:
        return previous["counts"]

    counts = {}
    for side, label in SIDES:
        report, module_file, members = frozen_capture(root, side, label)
        source = read_json(report)
        exact = exact_module_rows(paths, source, module_file)
        if not members.is_file():
            counts[side] = exact
            continue
        producers = gsim_producers(raw) if side == "gsim" else None
        sn, xv, supernodes, crossings = member_totals(paths, side, members, producers)
        if source and source["sn"]["main"] != supernodes:
            raise ValueError(f"{members}: counted {supernodes} supernodes, expected {source['sn']['main']}")
        if producers is not None and source:
            expected = source["xv"]["unique_values"]["including_state_read"]
            if crossings != expected:
                raise ValueError(f"{members}: counted {crossings} crossing values, expected {expected}")
        for instance, (known_sn, known_xv) in exact.items():
            if sn[instance] != known_sn or (producers is not None and xv[instance] != known_xv):
                raise ValueError(f"{members}: attribution disagrees with {module_file} for {instance}")
        counts[side] = {instance: [sn[instance], xv[instance] if producers is not None else
                                   exact.get(instance, [None, None])[1]] for instance in paths}
    write_text(cache_file, json.dumps({"identity": identity, "counts": counts}, ensure_ascii=False, indent=2) + "\n")
    return counts


def supplement_grhsim_values(root, capture, paths, whole):
    """Use a matching replay with enough instance depth to recover producer counts."""
    frozen_path, _, _ = frozen_capture(root, "grhsim", "noguide")
    frozen = read_json(frozen_path)
    replay = read_json(capture / "structure-noguide.json")
    for field in ("input_sha256", "top", "config", "sn", "xv", "members", "phases"):
        if replay.get(field) != frozen[field]:
            raise ValueError(f"{capture}: GRHSIM replay differs from the frozen baseline in {field}")
    replay_counts = exact_module_rows(paths, replay, capture / "modules-noguide.tsv")
    for path in paths:
        expected_sn, known_xv = whole[path]
        if path not in replay_counts:
            raise ValueError(f"{capture}: GRHSIM replay lacks the instance depth for {path}")
        sn, xv = replay_counts[path]
        if sn != expected_sn or (known_xv is not None and xv != known_xv):
            raise ValueError(f"{capture}: GRHSIM replay disagrees with the frozen baseline for {path}")
        whole[path] = [sn, xv]


def relative(left, right):
    if left == 0:
        return 0.0 if right == 0 else None
    return (right - left) / left


def collect_rows(micro, modules, whole, replay, replay_root, grhsim_config):
    rows = []
    for short, instance in modules.items():
        row = {"module": short}
        for side, label in SIDES:
            if side == "grhsim":
                label = grhsim_config
            capture = load_capture(micro / short, side, label, replay=replay, replay_root=replay_root)
            row[f"whole_{side}_sn"], row[f"whole_{side}_xv"] = whole[side].get(instance, (None, None))
            if not capture:
                continue
            row.update({f"{side}_{key}": value for key, value in zip(FIELDS, graph_counts(capture), strict=True)})
            row[f"{side}_wall_s"] = capture["timing"]["wall_seconds"]
            if side == "grhsim":
                row.update({f"grhsim_{kind}_sn": capture["sn"][kind] for kind in KINDS})
        record_gaps(row, [row])
        rows.append(row)
    return rows


def record_gaps(target, rows):
    for field in ("sn", "xv"):
        left, right = f"gsim_{field}", f"grhsim_{field}"
        pairs = [(row[left], row[right]) for row in rows if row.get(left) is not None and row.get(right) is not None]
        if pairs:
            gsim, grhsim = (sum(values) for values in zip(*pairs, strict=True))
            target[f"{field}_relative_gap"] = relative(gsim, grhsim)


def summarize(columns, rows):
    totals = {"module": "合计"}
    for field in columns:
        if field == "module" or field.endswith("_relative_gap"):
            continue
        present = [row[field] for row in rows if row.get(field) is not None]
        if present:
            totals[field] = sum(present)
    # The relative total compares only matched captures.
    record_gaps(totals, rows)
    return totals


def cell(value, field):
    if value is None:
        return ""
    if field.endswith("_relative_gap"):
        return f"{value:+.2%}"
    if field.endswith("_wall_s"):
        return f"{value:.2f}"
    return str(value)


def write_summary(output, rows, replay, grhsim_supplement, capacity, grhsim_config):
    columns = {
        "module": "模块",
        **{f"{side}_{field}": f"{side.upper()} {title}" for side, _ in SIDES for field, title in FIELDS.items()},
        **{f"grhsim_{kind}_sn": f"GRHSIM {title} SN" for kind, title in KINDS.items()},
        "sn_relative_gap": "SN 相对差",
        "xv_relative_gap": "XV 相对差",
        "gsim_wall_s": "GSIM 秒",
        "grhsim_wall_s": "GRHSIM 秒",
        **{f"whole_{side}_{field}": f"整机 {side.upper()} {field.upper()}"
           for side, _ in SIDES for field in ("sn", "xv")},
    }
    totals = summarize(columns, rows)
    table = [[cell(row.get(field), field) for field in columns] for row in [*rows, totals]]
    tsv = "\n".join("\t".join(row) for row in [list(columns), *table]) + "\n"
    notes = ["# F56 微观模型组结构读数", "",
             f"GSIM 容量 15，GRHSIM {grhsim_config} 容量 {capacity}（{'化简检查点重放' if replay else '首次采集'}）。"
             "XV 按跨超节点读取的值去重，含普通数据值和状态读。相对差为 (GRHSIM − GSIM) ÷ GSIM。", "",
             "整机 SN 先按最多成员的完整来源实例归属，平票取字典序首项，再汇总到所选实例及其子树。"
             "整机 XV 按生产者来源实例归属，GSIM 使用原始跨节点读记录，"
             + ("GRHSIM 使用与冻结基线一致的整机重放明细。"
                if grhsim_supplement else "GRHSIM 使用冻结模块表中可精确聚合的实例。"), "",
             "空格表示缺少读数或无可用分母。合计按列累加可用读数，合计相对差只比较两边均有读数的模块。"
             "耗时合计是逐模块运行时间之和。", ""]
    count = sum(row.get("whole_grhsim_xv") is not None for row in rows)
    if count < len(rows):
        notes.extend((f"整机 GRHSIM XV 合计覆盖 {count}/{len(rows)} 个实例。其余实例的 XV 在冻结模块表中合并到了上一级。", ""))
    markdown = "\n".join([*notes, *("| " + " | ".join(row) + " |"
                                     for row in [list(columns.values()), ["---", *["---:"] * (len(columns) - 1)],
                                                 *table])]) + "\n"
    stem = "summary-replay" if replay else "summary"
    write_text(output / f"{stem}.tsv", tsv)
    write_text(output / f"{stem}.md", markdown)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--micro-root", type=Path)
    parser.add_argument("--modules", type=Path, required=True)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--replay-root", type=Path)
    parser.add_argument("--replay-config", default="noguide")
    parser.add_argument("--capacity", type=int, default=192)
    parser.add_argument("--whole-grhsim-capture", type=Path)
    args = parser.parse_args()
    micro = args.micro_root or args.root / "micro"
    output = (args.replay_root or micro) if args.replay else micro
    output.mkdir(parents=True, exist_ok=True)
    modules = read_json(args.modules)
    if not modules:
        parser.error(f"No micro models in {args.modules}")
    whole = baseline_totals(args.root, output, tuple(modules.values()))
    if args.whole_grhsim_capture:
        supplement_grhsim_values(args.root, args.whole_grhsim_capture, tuple(modules.values()), whole["grhsim"])
    grhsim_config = args.replay_config if args.replay else "noguide"
    rows = collect_rows(micro, modules, whole, args.replay, args.replay_root, grhsim_config)
    write_summary(output, rows, args.replay, args.whole_grhsim_capture, args.capacity, grhsim_config)


if __name__ == "__main__":
    main()
