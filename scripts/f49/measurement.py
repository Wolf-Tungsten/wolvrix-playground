"""Run F48's counter and attribution tools against the F49 complete model."""

import argparse
import csv
from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import re
from types import SimpleNamespace

import attribution
import branch_classify
import gate
import measure_pmu
from noise import measurement_locks
from metrics import WORK, hashes, measure, reference_endpoint, summarize
from tuning import binary, read


L1I = "ic_tag_hit_miss.instruction_cache_miss:u"
EVENTS = (*gate.EVENTS, L1I)
CLASSES = {
    "event_eval": r"(?:eval|p_event\w*|p_output\w*)",
    "compute_dispatch": r"(?:p_compute\w*|compute_active_batch_\d+\w*)",
    "supernode_bodies": r"sn_\d+\w*",
    "nba_dispatch": r"p_nba\w*",
    "nba_blocks": r"nba_block_\d+\w*",
    "commit_dispatch": r"p_commit\w*",
    "commit_blocks": r"commit_block_\d+\w*",
    "sibling_dirty": r"(?:mark_commit_\w+|sample_commit_states\w*)",
}
CLASS_PATTERNS = tuple((name, re.compile(r"GrhSIM_SimTop::" + pattern + r"(?=\(|\+|$)"))
                       for name, pattern in CLASSES.items())
CATEGORIES = (*CLASSES, "other")


def symbol_class(symbol, dso):
    if "GrhSIM_SimTop::" in symbol:
        for name, pattern in CLASS_PATTERNS:
            if pattern.search(symbol):
                return name
    # perf can print mangled C++ symbol names depending on local config.
    if symbol.startswith("_ZN13GrhSIM_SimTop"):
        match = re.match(r"_ZN13GrhSIM_SimTop(\d+)", symbol)
        if match:
            start = match.end()
            return symbol_class("GrhSIM_SimTop::" + symbol[start:start + int(match[1])], dso)
    return "other"


def validate_body_samples(counts, nba_model):
    if not any(sum(counts[name].values()) for name in ("supernode_bodies", "compute_dispatch")):
        raise ValueError("Missing Compute samples")
    # In the NBA route in-place writers execute in Compute. A small or empty
    # NBA phase may produce no samples in a statistical profiling pass.
    if not nba_model and not sum(counts["commit_blocks"].values()):
        raise ValueError("Missing Commit body samples")


def publish(path, value):
    gate.publish(path, value, workspace=WORK)


@contextmanager
def log_step(args, name, steps):
    timeline = args.round_dir / "timeline.log"

    def timestamp(state):
        with timeline.open("a") as stream:
            print(datetime.now().astimezone().isoformat(timespec="seconds"), name, state, file=stream)

    timestamp("start")
    try:
        with gate.step(args.round_dir, name, steps, workspace=WORK):
            yield
    except Exception:
        timestamp("failed")
        raise
    else:
        timestamp("complete")


def attribute(args, output, path, baseline):
    steps = []
    endpoint = reference_endpoint("complete")
    stat_args = SimpleNamespace(root=gate.ROOT, cpu=args.cpu, rtl=args.rtl, grh=path,
                                output=output / "attribute-stat")
    with measurement_locks(args.lock, WORK):
        with log_step(args, "P2 attribute stat", steps):
            gate.quiet()
            row = gate.run_one(stat_args, 1, "grh", "l1i", "complete", events=(L1I,),
                               fresh_copy=True, workspace=WORK, expected_endpoint=endpoint)
        with log_step(args, "P2 attribute record", steps):
            with gate.private_executable(path, WORK) as private:
                launch = gate.launch_metadata()
                launch["prefix"] += ["--exec", str(private), "--"]
                recording = attribution.record_profile(stat_args, output, "profile-complete", EVENTS,
                                                       workspace=WORK, launch=launch,
                                                       expected_endpoint=endpoint)
    with log_step(args, "P2 attribute scale", steps):
        counts, totals, samples = attribution.classify_samples(
            output / recording["samples"], EVENTS, classes=CATEGORIES, classify=symbol_class)
        validate_body_samples(counts, (path.parents[2] / "model/nba-stats.json").is_file())
        means = {event: baseline["summary"]["complete"][event]["mean"] for event in gate.EVENTS}
        means[L1I] = row["counts"][L1I]
        classes = attribution.scale_classes(counts, totals, means, categories=CATEGORIES)
        with (output / "attribution.tsv").open("w", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("class", *EVENTS))
            for name, entry in classes.items():
                writer.writerow((name, *(round(entry["estimate"][event]) for event in EVENTS)))
    publish(output / "attribution.json", {
        "binary": str(path), "sha256": gate.digest(path), "cpu": args.cpu, "events": EVENTS,
        "method": "Period-weighted shares from one non-precise perf record pass, scaled to baseline "
                  "perf stat means and one supplemental L1I stat. Inlined activity stays with its "
                  "containing symbol. Attribution can skid across symbol boundaries.",
        "counter_totals": means, "l1i_stat": row, "recording": recording, "steps": steps,
        "sample_counts": samples, "sample_period_totals": totals, "classes": classes,
    })


def topdown(args, output, path):
    steps = []
    endpoint = reference_endpoint("complete")
    report = {"binary": str(path), "sha256": gate.digest(path), "cpu": args.cpu,
              "formulas": measure_pmu.FORMULAS, "groups": {}, "steps": steps,
              "conversion": "Per-run slot share times that run's user cycles."
              " Speculation uses the Zen 4 equivalent ls_not_halted_cyc."}
    siblings = {int(cpu) for cpu in Path(f"/sys/devices/system/cpu/cpu{args.cpu}/topology/"
                                        "thread_siblings_list").read_text().strip().split(",")}
    with measurement_locks(args.lock, WORK):
        for group in measure_pmu.PIPELINE:
            target = output / "topdown.json"
            if target.exists() and not report["groups"]:
                previous = read(target)
                if previous["sha256"] != report["sha256"]:
                    raise ValueError(f"{target}: stale binary identity")
                report["groups"].update(previous["groups"])
            if group in report["groups"]:
                continue
            with log_step(args, f"P2 topdown {group}", steps):
                with gate.private_executable(path, WORK) as private:
                    row, _ = measure_pmu.run(
                        args, output, {"frontier": path, "gsim": None}, group, 1, "grh", siblings,
                        False, workspace=WORK, executable=private, expected_endpoint=endpoint)
                report["groups"][group] = [row]
                measure_pmu.summarize_pipeline(report, sides=("grh",), runs=1)
            publish(target, report)
    print(output / "topdown.json", flush=True)


def screen(args, output, path):
    target = output / f"screen-{args.label}"
    target.mkdir()
    paths = {"complete-frontier": path, "complete-candidate": binary(args.candidate)}
    checksums = hashes(paths)
    sides = tuple(paths)
    order = gate.run_order(sides, 2)
    steps, batches = [], []
    with log_step(args, f"P1 screen {args.label}", steps):
        measure(args, target, paths, order, checksums, batches)
    summary = summarize(batches, sides)
    deltas = {key: summary[sides[1]][key]["mean"] - summary[sides[0]][key]["mean"]
              for key in ("wall_s", *gate.EVENTS)}
    publish(target / "summary.json", {
        "label": args.label, "scope": "screening", "run_order": order, "sha256": checksums,
        "batches": batches, "summary": summary, "candidate_minus_frontier": deltas, "steps": steps,
    })
    print(target / "summary.json", flush=True)


def event_construct(lines, line_number, function, file_name):
    raw = branch_classify.closing_control(lines, line_number,
                                          branch_classify.source_line(lines, line_number))
    source = branch_classify.uncomment(raw).strip()
    shape = branch_classify.normalize(source)
    if "mark_commit_siblings" in function or "mark_commit_siblings" in source:
        return "Commit sibling dirty marking", shape
    if re.search(r"\b(?:p_commit|commit_block_\d+)\w*\b", function):
        if "commit_shadows_pending(" in source:
            return "Commit dispatch dirty-range scan", shape
        if "if (" in source and "commit_shadow_dirty_bits[" in source:
            if " & " in source:
                return "Commit shadow dirty-bit guard", shape
            return "Commit shadow dirty-word guard", shape
        if "edge_fired_this_round" in source:
            return "Commit dispatch event guard", shape
        if "commit writer;" in raw and "if (" in source:
            if re.search(r"\b(?:registerWriteArrayPort|memoryWritePort)\b", raw):
                return "Commit array writer enable/bounds", shape
            return "Commit scalar writer enable/change guard", shape
    if re.search(r"\bp_event\w*\b", function):
        return "Event edge detection", shape
    if re.search(r"\beval\b", function):
        return "Eval fixed-point loop/scaffolding", shape
    return branch_classify.classify_source(lines, line_number, function, file_name)


def ibs(args, output):
    from mispredict_constructs import measure_constructs

    with log_step(args, "P2 IBS branch constructs", []):
        measure_constructs(args.round_dir.name, output, args.candidate, args.frontier,
                           args.cpu, args.lock, args.rtl, workspace=WORK,
                           expected_endpoint=reference_endpoint("complete"), classifier=event_construct)


def line_table_check(args, output, path):
    from mispredict_constructs import text_section

    frontier = text_section(path)
    line_tables = text_section(binary(args.candidate))
    report = {"frontier": frontier, "line_tables": line_tables, "identical": frontier == line_tables}
    publish(output / "line-table-comparison.json", report)
    if not report["identical"]:
        raise ValueError("Line-table build has different ELF .text bytes from the frontier")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("attribute", "topdown", "screen", "ibs", "line-table-check"))
    for name in ("round-dir", "frontier", "baseline", "lock", "rtl"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--label")
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0):
        parser.error(f"measurement CPU {args.cpu} is offline or outside the cpuset")
    output = gate.inside(args.round_dir / "codex", WORK)
    scratch = gate.inside(args.round_dir / "tmp", WORK)
    scratch.mkdir(exist_ok=True)
    os.environ.update(TMPDIR=str(scratch), PERF_BUILDID_DIR=str(scratch / "buildid"))
    path = binary(args.frontier)
    baseline = read(args.baseline)
    if (hashes({"complete": path}) != {"complete": baseline["sha256"]["complete"]}
            or baseline["cpu"] != args.cpu or baseline["launch"] != gate.launch_metadata()):
        raise ValueError("Complete frontier or launch settings differ from the registered baseline")
    if not (args.rtl / "rtl/SimTop.sv").is_file():
        raise ValueError("Missing prebuilt SimTop RTL")
    if args.action == "screen":
        if not args.candidate or not args.label or not re.fullmatch(r"[\w-]+", args.label):
            parser.error("screen needs a candidate and a safe label")
        screen(args, output, path)
    elif args.action == "attribute":
        attribute(args, output, path, baseline)
    elif args.action == "topdown":
        topdown(args, output, path)
    elif args.action == "line-table-check":
        line_table_check(args, output, path)
    else:
        ibs(args, output)


if __name__ == "__main__":
    main()
