#!/usr/bin/env python3
"""Inspect exact Rob exports, with FIRRTL-derived aggregate register identities."""

import argparse
from collections import Counter, defaultdict
import csv
import gc
import json
import math
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "scripts"))
from grhsim_grh_reader import GraphReader, READ_KINDS, STATE_KINDS
from grhsim_gsim_module_compare import bucket_of_gsim_op, distribution, normalize_name
from grhsim_paired_cone_diff import GsimSignatures, NativeGrhSignatures, Signatures, load_gsim
from grhsim_residual_write_cones import tree_summary

INSTANCE = "cpu$l_soc$core_with_l2$core$backend$inner_ctrlBlock$rob"
CONVERSION_CHECKPOINT = "grhsim/post_conversion.json"
GSIM_CHECKPOINT = "gsim/Rob_1RemoveDeadNodes3.json"

NATIVE_KIND_BUCKETS = {
    kind: bucket
    for bucket, kinds in {
        "state_declaration": STATE_KINDS,
        "node_ref": READ_KINDS,
        "const": {"grh.constant"},
        "arithmetic": {"grh.add", "grh.sub", "grh.mul", "grh.div", "grh.mod"},
        "compare": {"grh.eq", "grh.ne", "grh.caseEq", "grh.caseNe", "grh.wildcardEq",
                    "grh.wildcardNe", "grh.lt", "grh.le", "grh.gt", "grh.ge"},
        "bitwise_logic": {"grh.bitAnd", "grh.bitOr", "grh.bitXor", "grh.bitXnor", "grh.bitNot",
                          "grh.logicAnd", "grh.logicOr", "grh.logicNot", "grh.reduceAnd",
                          "grh.reduceOr", "grh.reduceXor", "grh.reduceNor", "grh.reduceNand",
                          "grh.reduceXnor"},
        "mux_control": {"grh.mux"},
        "shift": {"grh.shl", "grh.lShr", "grh.aShr"},
        "slice_index": {"grh.sliceStatic", "grh.sliceDynamic", "grh.sliceArray"},
        "aggregate_concat": {"grh.concat", "grh.replicate", "grh.arrayCreate"},
        "statement": {"grh.assign", "grh.combArrayUpdate"},
        "state_reg_access": {"grh.registerWritePort", "grh.registerWriteMaskPort",
                             "grh.registerWriteArrayPort", "grh.registerWriteArrayMaskPort",
                             "grh.registerFillPort", "grh.latchWritePort", "grhsim.registerWritePort",
                             "grhsim.registerWriteMaskPort", "grhsim.registerWriteArrayPort",
                             "grhsim.registerWriteArrayMaskPort", "grhsim.registerFillPort",
                             "grhsim.latchWritePort"},
        "special": {"grh.instance", "grh.blackbox", "grh.xmrRead", "grh.xmrWrite",
                    "grh.systemTask", "grh.systemFunction", "grh.dpicImport", "grh.dpicCall",
                    "grhsim.edgeDetect", "grhsim.systemTask", "grhsim.systemFunction", "grhsim.dpicCall"},
    }.items()
    for kind in kinds
}


def log(message):
    print(message, flush=True)


def write_tsv(path, rows, fields=None):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fields or list(rows[0]), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def kind_bucket(kind):
    return NATIVE_KIND_BUCKETS.get(kind, "other")


def parse_type(tokens, pos=0):
    if tokens[pos] == "{":
        fields = []
        pos += 1
        while tokens[pos] != "}":
            if tokens[pos] == "flip":
                pos += 1
            name = tokens[pos]
            assert tokens[pos + 1] == ":"
            typ, pos = parse_type(tokens, pos + 2)
            fields.append((name, typ))
            if tokens[pos] == ",":
                pos += 1
        typ = ("bundle", fields)
        pos += 1
    else:
        kind = tokens[pos]
        pos += 1
        width = 1
        if tokens[pos] == "<":
            width = int(tokens[pos + 1])
            assert tokens[pos + 2] == ">"
            pos += 3
        typ = ("ground", kind, width)
    while tokens[pos] == "[":
        typ = ("vector", typ, int(tokens[pos + 1]))
        assert tokens[pos + 2] == "]"
        pos += 3
    return typ, pos


def type_leaves(typ, sv_parts, fields, indices=(), dimensions=(), canonical=""):
    if typ[0] == "bundle":
        for name, child in typ[1]:
            yield from type_leaves(child, sv_parts + [name], fields + [name], indices,
                                   dimensions, canonical + "." + name)
    elif typ[0] == "vector":
        for index in range(typ[2]):
            yield from type_leaves(typ[1], sv_parts + [str(index)], fields,
                                   indices + (index,), dimensions + (typ[2],),
                                   canonical + f"[{index}]")
    else:
        yield sv_parts, fields, indices, dimensions, canonical, typ[2]


def register_schema(fixture):
    manifest = json.loads((fixture / "manifest.json").read_text())
    definitions = defaultdict(list)
    current = None
    mod_re = re.compile(r"^  module (\S+) :")
    reg_re = re.compile(r"^\s+reg(?:reset)? (\S+) : (.*)")
    for line in (fixture / "Rob.fir").open():
        m = mod_re.match(line)
        if m:
            current = m[1]
        m = reg_re.match(line)
        if m:
            tokens = re.findall(r"[A-Za-z_][\w$]*|\d+|[{}<>\[\]:,]", m[2])
            typ, _ = parse_type(tokens)
            definitions[current].append((m[1], typ))
    module_children = {r["module"]: r["instances"] for r in manifest["firrtl_modules"]}
    entries = {}
    instances = [("", "Rob")]
    while instances:
        path, module = instances.pop()
        for name, typ in definitions[module]:
            for sv, fields, indices, dims, canonical, width in type_leaves(typ, [name], [name], canonical=name):
                sv_name = (path + "$" if path else "") + "_".join(sv)
                base = (path.replace("$", "__DOT__") + "__DOT__" if path else "") + "__DOT__".join(fields)
                gname = base + "".join(f"_{idx}" for idx in indices)
                if sv_name in entries:
                    raise ValueError(f"schema name collision: {sv_name}")
                entries[sv_name] = {"canonical": (path + "." if path else "") + canonical,
                                    "module": path, "field": ".".join(fields), "width": width,
                                    "gsim": gname, "gsim_array": base, "dimensions": list(dims),
                                    "indices": list(indices)}
        instances.extend(((path + "$" if path else "") + inst, child)
                         for inst, child in module_children[module])
    log(f"FIRRTL schema: {len(entries)} scalar register leaves")
    return entries


def gsim_summary(path):
    log(f"summarizing {path}")
    model = json.loads(path.read_bytes())
    registers = {}
    node_types, kinds = Counter(), Counter()
    rhs_kinds = Counter()
    for node in model["nodes"]:
        node_types[node["type"]] += 1
        if node["type"] == "NODE_REG_SRC":
            registers[node["name"]] = {"width": node["width"], "dimensions": node.get("dimension", [])}
        for tree in node.get("assignTrees") or []:
            if tree is not None:
                kinds.update(row["op"] for row in tree["nodes"])
        rhs_kinds.update(tree_summary(node.get("assignTrees") or [])["rhs_kinds"])
    bits = sum(row["width"] * math.prod(row["dimensions"]) for row in registers.values())
    summary = {"nodes": len(model["nodes"]), "node_types": dict(node_types), "stored_enodes": sum(kinds.values()),
               "stored_kinds": dict(kinds), "rhs_enodes": sum(rhs_kinds.values()), "rhs_kinds": dict(rhs_kinds),
               "register_nodes": len(registers), "register_scalar_elements": sum(math.prod(r["dimensions"]) for r in registers.values()),
               "register_storage_bits": bits, "array_register_nodes": sum(bool(r["dimensions"]) for r in registers.values())}
    del model
    gc.collect()
    return summary, registers


def grhsim_summary(path):
    log(f"summarizing {path}")
    return GraphReader(json.loads(path.read_bytes())).state_census()


def classify(name, width, schema, gregs, normal_index):
    exact = normal_index.get(normalize_name(name), [])
    same = [gn for gn in exact if gregs[gn]["width"] == width and not gregs[gn]["dimensions"]]
    if len(same) == 1:
        return "exact_name", same[0], ""
    entry = schema.get(name)
    if entry:
        row = gregs.get(entry["gsim"])
        if row is not None and not row["dimensions"]:
            return ("aggregate_index_order" if row["width"] == width else "width_changed"), entry["gsim"], entry["canonical"]
        row = gregs.get(entry["gsim_array"])
        if row and row["dimensions"] == entry["dimensions"] and row["dimensions"]:
            return ("gsim_array_element" if row["width"] == width else "array_width_changed"), entry["gsim_array"], entry["canonical"]
        # gsim splitNodes records the inclusive [high:low] range after '$'.
        chunk_re = re.compile(re.escape(entry["gsim"]) + r"\$(\d+)_(\d+)$")
        chunks = []
        for gn, row in gregs.items():
            match = chunk_re.fullmatch(gn)
            if match and not row["dimensions"]:
                hi, lo = int(match[1]), int(match[2])
                if row["width"] != hi - lo + 1:
                    raise ValueError(f"invalid split range: {gn}")
                chunks.append((lo, hi, gn))
        if chunks:
            chunks.sort()
            if chunks[0][0] == 0 and chunks[-1][1] == width - 1 and all(
                    a[1] + 1 == b[0] for a, b in zip(chunks, chunks[1:])):
                return "gsim_bit_chunks", ";".join(c[2] for c in chunks), entry["canonical"]
    if exact:
        return "width_or_shape_changed", ";".join(exact), ""
    return "no_schema_match", "", entry["canonical"] if entry else ""


def match_registers(rregs, gregs, schema, output, label):
    normal_index = defaultdict(list)
    for name in gregs:
        normal_index[normalize_name(name)].append(name)
    rows, pairs = [], []
    for name, reg in sorted(rregs.items()):
        if not reg["declared"]:
            continue
        reason, gn, canonical = classify(name, reg["width"], schema, gregs, normal_index)
        rows.append({"grhsim": name, "width": reg["width"], "status": reason, "gsim": gn,
                     "canonical": canonical, "gsim_width": gregs.get(gn, {}).get("width", ""),
                     "gsim_dimensions": json.dumps(gregs.get(gn, {}).get("dimensions", []))})
        if reason in ("exact_name", "aggregate_index_order"):
            pairs.append({"grhsim": name, "gsim": gn, "width": reg["width"], "key": canonical or name})
    if len({p["gsim"] for p in pairs}) != len(pairs):
        raise ValueError("FIRRTL-derived scalar pairing is not one-to-one")
    write_tsv(output / f"{label}_registers.tsv", rows)
    summary = {"count": len(rows), "bits": sum(r["width"] for r in rows),
               "counts": dict(Counter(r["status"] for r in rows)),
               "bits_by_status": {s: sum(r["width"] for r in rows if r["status"] == s)
                                  for s in sorted({r["status"] for r in rows})}}
    return summary, pairs


def compare_cones(model_path, graph_path, pairs, output):
    log("building scalar register update-cone comparisons")
    reader = GraphReader(json.loads(model_path.read_bytes()))
    return compare_grh_cones(reader, load_gsim(graph_path), pairs, output)


def compare_grh_cones(reader, graph, pairs, output):
    """Compare native GRH cones; retain original symbols and operand positions."""
    pool = Signatures()
    ge = NativeGrhSignatures(reader, {p["grhsim"]: i for i, p in enumerate(pairs)}, pool)
    se = GsimSignatures(graph, {p["gsim"]: i for i, p in enumerate(pairs)}, pool)
    destinations = {name: dst for name, _width, dst in graph.reg_src}
    rows, samples = [], []
    r_union, g_union, total = set(), set(), Counter()

    def compute(name):
        kind = reader.ops[name]["kind"]
        return kind.startswith("grh.") and kind not in READ_KINDS | STATE_KINDS | {
            "grh.constant", "grh.dpicImport", "grh.instance", "grh.blackbox",
        }

    for pair in pairs:
        name = pair["grhsim"]
        writers = [reader.ops[symbol] for symbol in reader.writes.get(name, [])
                   if reader.ops[symbol]["kind"] in ("grhsim.registerWritePort", "grhsim.registerWriteMaskPort")]
        roots = [op["in"][2] for op in writers]
        groot = se.root(destinations.get(pair["gsim"]))
        if not roots or groot is None:
            total["unlinked"] += 1
            continue
        rops = reader.cone(roots)
        update_ops = reader.cone([value for op in writers for value in op["in"]])
        se.sig(groot)
        glocs = se.cone(groot)
        rsigs = {ge.sig_value(value) for symbol in rops for value in reader.ops[symbol]["out"]}
        gsigs = {se.memo[loc] for loc in glocs}
        shared = rsigs & gsigs
        rk = Counter(reader.ops[symbol]["kind"] for symbol in rops)
        gk = Counter(graph.op_names[se.row(loc)[0]] for loc in glocs)
        row = {"grhsim": name, "gsim": pair["gsim"], "width": pair["width"],
               "grhsim_cone_ops": len(rops), "gsim_cone_enodes": len(glocs),
               "grhsim_compute": sum(compute(symbol) for symbol in rops),
               "gsim_compute": sum(count for kind, count in gk.items() if kind not in ("OP_EMPTY", "OP_INT")),
               "grhsim_update_ops": len(update_ops),
               "grhsim_update_compute": sum(compute(symbol) for symbol in update_ops),
               "grhsim_distinct_signatures": len(rsigs), "gsim_distinct_signatures": len(gsigs),
               "shared_signatures": len(shared), "grhsim_kinds": json.dumps(dict(rk), sort_keys=True),
               "gsim_kinds": json.dumps(dict(gk), sort_keys=True)}
        rows.append(row)
        r_union.update(rops)
        g_union.update(glocs)
        total.update(pairs=1, grhsim_signatures=len(rsigs), gsim_signatures=len(gsigs), shared=len(shared))
        if len(samples) < 5:
            detail = {**pair, "grhsim_root": [pool.explain(ge.sig_value(value), 5) for value in roots],
                      "gsim_root": pool.explain(se.memo[groot], 5), "counts": row}
            samples.append(detail)
            # The raw native records are the diagnostic authority. No legacy
            # object references, event states, or operand order are synthesized.
            (output / f"cone_{name}.json").write_text(json.dumps({
                "pair": pair, "grhsim_writes": writers,
                "grhsim_ops": [reader.ops[symbol] for symbol in sorted(update_ops)],
                "operand_convention": ["fire", "enable", "value", "mask (writeMask only)"],
                "gsim_nodes": {n: graph.nodes[n] for n in sorted({loc[0] for loc in glocs} | {groot[0]})},
                "gsim_opcode_names": graph.op_names}, indent=1) + "\n")
    rows.sort(key=lambda row: (-row["grhsim_compute"], row["grhsim"]))
    if rows:
        write_tsv(output / "paired_update_cones.tsv", rows)
    else:
        write_tsv(output / "paired_update_cones.tsv", [], ["grhsim", "gsim", "width"])
    (output / "sample_update_trees.json").write_text(json.dumps(samples, indent=2) + "\n")
    return {"schema": "grh", "totals": dict(total), "grhsim_cone_ops_union": len(r_union),
            "gsim_enodes_union": len(g_union),
            "grhsim_compute_distribution": distribution(sorted(row["grhsim_compute"] for row in rows)),
            "grhsim_update_compute_distribution": distribution(sorted(row["grhsim_update_compute"] for row in rows)),
            "gsim_compute_distribution": distribution(sorted(row["gsim_compute"] for row in rows)),
            "grhsim_kinds_union": dict(Counter(reader.ops[symbol]["kind"] for symbol in r_union)),
            "gsim_kinds_union": dict(Counter(graph.op_names[se.row(loc)[0]] for loc in g_union)),
            "samples": samples,
            "limitations": "Structural diagnostics only; memory reads are opaque, ports are native values. "
                           "No equivalence, dynamic-counter or timing conclusion."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--cones-only", action="store_true")
    args = parser.parse_args()
    output = args.work / "analysis"
    output.mkdir(exist_ok=True)
    if args.report_only:
        render_report(output)
        return
    if args.cones_only:
        result = json.loads((output / "summary.json").read_text())
        pairs = [{"grhsim": r["grhsim"], "gsim": r["gsim"], "width": int(r["width"]),
                  "key": r["canonical"] or r["grhsim"]}
                 for r in csv.DictReader((output / "final_registers.tsv").open(), delimiter="\t")
                 if r["status"] in ("exact_name", "aggregate_index_order")]
        result["cones"] = compare_cones(args.work / "grhsim/final.json",
                                       args.work / GSIM_CHECKPOINT, pairs, output)
        (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
        render_report(output)
        return
    schema = register_schema(args.fixture)
    gpath = args.work / GSIM_CHECKPOINT
    gsummary, gregs = gsim_summary(gpath)
    rpost, pre_regs, _ = grhsim_summary(args.work / CONVERSION_CHECKPOINT)
    rfinal, rregs, _ = grhsim_summary(args.work / "grhsim/final.json")
    post_pairing, _ = match_registers(pre_regs, gregs, schema, output, "post_conversion")
    final_pairing, pairs = match_registers(rregs, gregs, schema, output, "final")
    buckets = defaultdict(lambda: Counter())
    for kind, count in gsummary["rhs_kinds"].items():
        buckets[bucket_of_gsim_op(kind)]["gsim_rhs_enodes"] += count
    for label, summary in (("grhsim_post_conversion_ops", rpost), ("grhsim_final_ops", rfinal)):
        for kind, count in summary["kinds"].items():
            buckets[kind_bucket(kind)][label] += count
    write_tsv(output / "op_buckets.tsv", [{"bucket": k, **{c: v[c] for c in
        ("gsim_rhs_enodes", "grhsim_post_conversion_ops", "grhsim_final_ops")}} for k, v in sorted(buckets.items())])
    log(f"standalone final pairing: {final_pairing['counts']}")
    result = {"gsim": gsummary, "grhsim_post_conversion": rpost,
              "grhsim_final": rfinal, "post_conversion_pairing": post_pairing, "final_pairing": final_pairing}
    (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    result["cones"] = compare_cones(args.work / "grhsim/final.json", gpath, pairs, output)
    (output / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    render_report(output)
    log(f"analysis written to {output}")


def render_report(output):
    result = json.loads((output / "summary.json").read_text())
    gs, post, final = result["gsim"], result["grhsim_post_conversion"], result["grhsim_final"]
    cones = result["cones"]
    print(json.dumps({"final_pairing": result["final_pairing"],
                      "samples": [{"name": s["grhsim"], "grhsim_root": s["grhsim_root"][0]["op"],
                                   "gsim_root": s["gsim_root"]["op"],
                                   "grhsim_compute": s["counts"]["grhsim_compute"],
                                   "gsim_compute": s["counts"]["gsim_compute"]} for s in cones["samples"]]}, indent=2))
    report = ["# 实际 XiangShan ROB：gsim / GrhSIM 微观结构对比", "",
              f"目标实例：`{INSTANCE}`。独立顶层为 `Rob`，包含全部子模块。", "",
              "## 提取与导出", "",
              "`Rob.fir` 为 SimTop.fir 的依赖闭包，10 个 FIRRTL 模块；`rtl/` 为 12 个生成 SV 模块及原有 assert.v DPI 声明。模块正文按字节复制，来源、偏移及 SHA256 见 manifest.json。", "",
              "提取时去掉全设计 annotation，电路名改为 Rob。`Rob_resolved.fir` 将顶层抽象 Reset 解析为 UInt<1>，与 SV 同步复位一致。", "",
              "```bash", "make -C testcase/xs-components rob-ir", "make -C testcase/xs-components rob-compare", "```", "",
              "以下路径相对于本次 ROB 工作目录。", "",
              "- `gsim/Rob_0InferAllWidth.json`：gsim 推导位宽后、优化前。",
              f"- `{GSIM_CHECKPOINT}` 保存 GSIM 分图前的节点及 assignTree。",
              f"- `{CONVERSION_CHECKPOINT}` 保存 grh-to-grhsim 转换结果。",
              "- `grhsim/pre_partition.json` 保存 Event/Output 与 Compute/Commit 剥离后的 checkpoint。",
              "- `grhsim/final.json`：最终 checkpoint；重启一致性须由对应生成日志核实。", "",
              "结构分析直接读取所选图的 symbol、完整类型和 op。数组读作为依赖锥的边界，端口按 value 读取。", "",
               "## 独立模型的结构", "",
               "独立模型保留子模块，并将全部输入作为独立端口。gsim REG_SRC 的 width 是元素位宽，带 dimension 的数组须乘元素个数。", "",
               "| 指标 | GSIM RemoveDeadNodes3 | GrhSIM post-conversion | GrhSIM final |", "|---|---:|---:|---:|",
               f"| 节点 / ops | {gs['nodes']:,} nodes | {post['ops']:,} ops | {final['ops']:,} ops |",
               f"| REG_SRC / 非事件 logic states | {gs['register_nodes']:,} | {post['register_states']:,} | {final['register_states']:,} |",
               f"| REG_SRC 数组 / array states | {gs['array_register_nodes']:,} | {post['array_states']:,} | {final['array_states']:,} |",
               f"| 边沿检测 op |  | {post['edge_detectors']:,} | {final['edge_detectors']:,} |", "",
               "REG_SRC 与 GrhSIM logic/array 的拆分策略不同，不能将节点数直接视作存储量或运行代价。gsim 数组 REG_SRC 计入上一行，GrhSIM array 则不计入 logic states。", "",
               "| 运算类别 | gsim RHS enodes | GrhSIM post-conversion ops | GrhSIM final ops |", "|---|---:|---:|---:|"]
    for row in csv.DictReader((output / "op_buckets.tsv").open(), delimiter="\t"):
        if row["bucket"] in {"bitwise_logic", "mux_control", "slice_index", "memory", "compare", "aggregate_concat", "arithmetic"}:
            post_count = row['grhsim_post_conversion_ops']
            report.append(f"| {row['bucket']} | {int(row['gsim_rhs_enodes']):,} | {int(post_count):,} | {int(row['grhsim_final_ops']):,} |")
    report += ["", "gsim RHS enodes 只统计每棵赋值树 root 可达节点，排除序列化 lvalue；GrhSIM 按唯一 op 计数。两种表示的共享粒度仍不同，表格描述静态形态，不是执行次数。", "",
               "## 配对寄存器的更新锥", "",
               f"依据完整 FIRRTL 路径及一致位宽，独立模型严格对应 {cones['totals'].get('pairs', 0):,} 对标量寄存器。保留数组的对应项、位宽不同项和 bit chunk 不混入一对一标量更新锥。", "",
               "更新锥在 state read 和 input value 截止。全更新锥包含写口的 fire、enable、value 和可选 mask。数据锥从第 3 个操作数 value 出发。计算数排除常量、读取叶和 edge-detect。", "",
               "| 指标 | gsim | GrhSIM |", "|---|---:|---:|"]
    for key in ("median", "p90", "mean"):
        if key in cones['gsim_compute_distribution']:
            report.append(f"| 每对计算节点 {key} | {cones['gsim_compute_distribution'][key]:.2f} | {cones['grhsim_update_compute_distribution'][key]:.2f} |")
    report += ["", "| 寄存器样例 | gsim 计算节点 | GrhSIM 计算节点 |", "|---|---:|---:|"]
    for sample in cones["samples"]:
        row = sample["counts"]
        report.append(f"| `{sample['grhsim']}` | {row['gsim_compute']} | {row['grhsim_update_compute']} |")
    report += ["", "逐对统计在 `analysis/paired_update_cones.tsv`。最多五个样例保留写口及反向锥的 op 记录、symbol、attrs 和输入顺序。", "",
               "结构签名相交表示两端在受支持范围内具有相同的表达式结构。", ""]
    (output / "report.md").write_text("\n".join(report))


if __name__ == "__main__":
    main()
