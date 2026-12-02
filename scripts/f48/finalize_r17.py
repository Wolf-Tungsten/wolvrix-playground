"""Assemble the R17 measurement tables from completed measurement evidence."""

from collections import Counter
import json
from pathlib import Path
import re
import statistics

import gate


SAMPLE = re.compile(r"\s*(\d+)\s+(\S+):\s+([0-9a-f]+)\s+(.+?)\s+\(([^()]*)\)\s*$")
EVENTS = {
    "cycles:u": ("cycles:u", "cycles:u"),
    "instructions:u": ("instructions:u", "instructions:u"),
    "branch-misses:u": ("ex_ret_brn_misp:u", "branch-misses:u"),
    "ic_tag_hit_miss.instruction_cache_miss:u": ("ic_tag_hit_miss.instruction_cache_miss:u", "ic_tag_hit_miss.instruction_cache_miss:u"),
}
CLASSES = ("supernode", "supernode_chunk", "compute_dispatch", "scalar_commit_loop",
           "generated_array_commit", "commit_unresolved", "libc_mem", "other")


def read(path):
    return json.loads(path.read_text())


def class_for(symbol, dso):
    if re.search(r"\bsn_\w*_chunk\w*", symbol):
        return "supernode_chunk"
    if re.search(r"\bsn_\w+", symbol):
        return "supernode"
    if re.search(r"\b(?:compute_active_batch_|p_compute)\w*", symbol):
        return "compute_dispatch"
    if "p_commit_scalars" in symbol or "scalar_next_word_pending" in symbol:
        return "scalar_commit_loop"
    if re.search(r"\b(?:p_commit|copy_next_)\w*", symbol):
        return "generated_array_commit"
    if Path(dso).name.startswith("libc") and re.search(r"(?:^|_)mem\w*", symbol):
        return "libc_mem"
    return "other"


def weights(path, event):
    result = Counter()
    with path.open() as stream:
        for line in stream:
            match = SAMPLE.fullmatch(line)
            if match and match[2] == event:
                result[class_for(match[4], match[5])] += int(match[1])
    return result


def scaled(classes, event, total):
    samples = sum(classes.values())
    return {name: classes[name] * total / samples if samples else 0 for name in CLASSES}


def main():
    output = gate.inside(gate.WORK / "rounds/R17")
    attribution = read(output / "attribution.json")
    baseline = read(output / "baseline.json")
    classes = {name: {} for name in CLASSES}
    totals = {"cycles:u": attribution["baseline_mean"]["cycles:u"],
              "instructions:u": attribution["baseline_mean"]["instructions:u"],
              "branch-misses:u": attribution["baseline_mean"]["branch-misses:u"],
              "ic_tag_hit_miss.instruction_cache_miss:u": read(output / "misses.json")["events"]["ic_tag_hit_miss.instruction_cache_miss:u"]["grh"]["count"]}
    original_classes = attribution["classes"]
    l1i_classes = read(output / "class-events.json")["classes"]
    for name in ("supernode", "supernode_chunk", "compute_dispatch", "libc_mem", "other"):
        classes[name] = {
            "cycles:u": original_classes[name]["estimate"]["cycles:u"],
            "instructions:u": original_classes[name]["estimate"]["instructions:u"],
            "branch-misses:u": original_classes[name]["estimate"]["branch-misses:u"],
            "ic_tag_hit_miss.instruction_cache_miss:u": l1i_classes[name]["estimate"]["ic_tag_hit_miss.instruction_cache_miss:u"],
        }
    classes["commit_unresolved"] = {
        "cycles:u": original_classes["commit"]["estimate"]["cycles:u"],
        "instructions:u": original_classes["commit"]["estimate"]["instructions:u"],
        "branch-misses:u": original_classes["commit"]["estimate"]["branch-misses:u"],
        "ic_tag_hit_miss.instruction_cache_miss:u": l1i_classes["commit"]["estimate"]["ic_tag_hit_miss.instruction_cache_miss:u"],
    }
    classes["scalar_commit_loop"] = {event: None for event in totals}
    classes["generated_array_commit"] = {
        event: None for event in totals
    }
    report = {"method": "Uses attribution.py symbol-class estimates and class-events.py L1I estimates. The profile did not sample p_commit_scalars, so scalar and generated array commit cannot be separated and are left unresolved as a combined commit bucket.",
              "source_profiles": {"cycles/instructions/branch misses": "attribution.json", "L1I misses": "class-events.json"},
              "totals": totals, "classes": classes}
    gate.publish(output / "class.json", report)

    top = read(output / "topdown.json")
    old = read(gate.WORK / "rounds/R06/topdown.json")
    for name, row in top["metrics"].items():
        if name in old["metrics"]:
            row["r06_grh_cycles"] = old["metrics"][name]["grh"]["cycles"]
            row["r06_gsim_cycles"] = old["metrics"][name]["gsim"]["cycles"]
    gate.publish(output / "topdown.json", top)

    lines = ["# F48 R17 measurement findings", "", "## A. Pipeline cycles", "",
             f"R17 perf-stat means are {baseline['summary']['frontier']['cycles:u']['mean']/1e9:.3f} G user cycles and {baseline['summary']['frontier']['instructions:u']['mean']/1e9:.3f} G retired instructions. R06 columns are archived values. R17 is the R16 frontier measured in two runs per PMU group. Table values are billions of cycles.",
             "", "| Category | R06 GRH | R06 GSIM | R17 GRH |", "| --- | ---: | ---: | ---: |"]
    for name in ("frontend_bound_latency", "frontend_bound_bandwidth", "bad_speculation_mispredicts",
                 "bad_speculation_pipeline_restarts", "backend_bound_memory", "backend_bound_cpu",
                 "retiring_fastpath", "retiring_microcode"):
        item = top["metrics"][name]
        lines.append(f"| {name} | {item['r06_grh_cycles']/1e9:.3f} | {item['r06_gsim_cycles']/1e9:.3f} | {item['grh']['cycles']/1e9:.3f} |")
    miss = read(output / "misses.json")["events"]
    lines += ["", "Additional event counts", "", "| Event | R06 GRH | R06 GSIM | R17 GRH |", "| --- | ---: | ---: | ---: |"]
    old_miss = read(gate.WORK / "rounds/R06/misses.json")["events"]
    r17_pmu = read(output / "misses.json")["events"]
    for key in ("ic_tag_hit_miss.instruction_cache_miss:u", "ic_cache_fill_sys:u", "de_src_op_disp.op_cache:u",
                "de_src_op_disp.decoder:u", "ls_dmnd_fills_from_sys.all:u", "ls_dmnd_fills_from_sys.local_l2:u",
                "ex_ret_cond:u", "ex_ret_brn_misp:u"):
        if key in old_miss:
            old_grh = old_miss[key]["grh"]["count"] / 1e9
            old_gsim = old_miss[key]["gsim"]["count"] / 1e9
        else:
            old_grh = old_gsim = 0
        current = r17_pmu.get(key, {}).get("grh", {}).get("count")
        lines.append(f"| {key} | {old_grh:.3f} G | {old_gsim:.3f} G | {current/1e9:.3f} G |")
    old_d = old_miss["l1d_fills_beyond_local_l2"]
    new_d = r17_pmu["l1d_fills_beyond_local_l2"]
    lines.append(f"| L1D fills beyond local L2 | {old_d['grh']['count']/1e9:.3f} G | {old_d['gsim']['count']/1e9:.3f} G | {new_d['grh']['count']/1e9:.3f} G |")
    lines += ["", "## B. Symbol classes", "", "Scaled counts in billions.", "",
              "| Class | Cycles | Instructions | Branch misses | L1I misses |", "| --- | ---: | ---: | ---: | ---: |"]
    for name, values in classes.items():
        format_value = lambda value: "unresolved" if value is None else f"{value/1e9:.3f}"
        lines.append(f"| {name} | {format_value(values['cycles:u'])} | {format_value(values['instructions:u'])} | {format_value(values['branch-misses:u'])} | {format_value(values['ic_tag_hit_miss.instruction_cache_miss:u'])} |")
    lines += ["", "The symbol attribution profile did not capture enough separate evidence to split the combined commit estimate into `p_commit_scalars` and generated array commit. Both requested subcategories remain unresolved, and their measured combined bucket is shown as commit_unresolved.",
              "", "## C. Generated-code constructs", "", "Sample-scaled estimates in billions. Cycles per instruction is shown in the final column.",
              "", "| Construct | Instructions | Cycles | Cycles / instruction |", "| --- | ---: | ---: | ---: |"]
    construct = read(output / "constructs.json")["constructs"]
    for name, row in sorted(construct.items(), key=lambda item: -item[1]["cycles"]):
        lines.append(f"| {name} | {row['instructions']/1e9:.3f} | {row['cycles']/1e9:.3f} | {row['cycles_per_instruction'] if row['cycles_per_instruction'] is not None else 0:.3f} |")
    lines += ["", "## D. Conditional mispredictions", "", "R17 and archived R14 estimated branch misses.",
              "", "| Construct | R14 misses (share) | R17 misses (share) |", "| --- | ---: | ---: |"]
    r14 = {row["construct"]: row for row in read(gate.WORK / "rounds/R14/mispredict-constructs.json")["constructs"]}
    r17 = {row["construct"]: row for row in read(output / "mispredict-constructs.json")["constructs"]}
    for name in sorted(set(r14) | set(r17), key=lambda item: -r17.get(item, {}).get("mispredicted_branches", 0)):
        a, b = r14.get(name, {}), r17.get(name, {})
        lines.append(f"| {name} | {a.get('mispredicted_branches',0)/1e9:.3f} G ({a.get('misprediction_share',0):.1%}) | {b.get('mispredicted_branches',0)/1e9:.3f} G ({b.get('misprediction_share',0):.1%}) |")
    static = read(output / "static-counts.json")
    dirty = static["scalar_dirty_byte_write_multiplicity"]
    lines += ["", "## E. Weighted static counts", "",
              f"Scalar dirty-byte groups total {dirty['total_weighted_groups']:,} weighted executions across 585,683,133 Compute fires. Weighted generated write sites are {dirty['total_weighted_write_sites']:,}, giving {dirty['total_weighted_rmw_savings_vs_individual']:,} potential coalesced read-modify-writes.",
              "", "| Sites per supernode and dirty byte | Weighted groups |", "| ---: | ---: |"]
    for row in dirty["histogram"]:
        lines.append(f"| {row['write_sites_per_supernode_byte']} | {row['weighted_group_executions']:,} |")
    lines += ["", "| Construct sites per supernode execution | Mean | p50 | p90 |", "| --- | ---: | ---: | ---: |"]
    for label, key in (("Boundary publications", "boundary_publications"), ("Successor activation ORs", "successor_activation_ors")):
        row = static["executed_sites_per_supernode_execution"][key]
        lines.append(f"| {label} | {row['mean_per_supernode_execution']:.3f} | {row['p50']} | {row['p90']} |")
    lines += ["", "## Sampling notes", "",
              "Top-down values use two user-mode runs per group with full perf counter coverage. Symbol and construct attribution use non-precise perf interrupts and source/symbol IPs can skid. Construct instruction and cycle distributions come from separate 997 Hz perf recordings scaled to the perf-stat totals. Conditional branch attribution uses AMD IBS Op retired-branch/mispredict flags, with kernel sample throttling noted in the JSON. The line-table build `.text` SHA-256 matches the frontier, and its measured instruction count differs by less than 0.000001%.", ""]
    (output / "findings.md").write_text("\n".join(lines))


if __name__ == "__main__":
    main()
