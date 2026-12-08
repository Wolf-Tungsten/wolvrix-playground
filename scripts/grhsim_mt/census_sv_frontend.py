"""Measure the new Wolvrix SV frontend on the retained M0 inputs."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import prod
from pathlib import Path
from time import perf_counter

import wolvrix


TOP = "SimTop"
DESIGN = "design.main"
BASELINE_BUILD = Path("build/xs/grhsim32-p22d-rtlmodels")
PASSES = (
    ("xmr-resolve", []),
    ("memory-read-retime", []),
    ("multidriven-guard", []),
    ("blackbox-guard", []),
    ("latch-transparent-read", []),
    ("hier-flatten", []),
    ("comb-lane-pack", None),
    ("comb-loop-elim", []),
    ("simplify", ["-semantics", "2state", "-max-iter", "8"]),
    ("memory-init-check", []),
    ("mem-to-reg", None),
)
SNAPSHOTS = ("ingest", "hier-flatten", "final")
DECLARATIONS = ("grh.registerDecl", "grh.latch")
PORTS = {
    "grh.registerReadPort": ("registerDecl", "regSymbol"),
    "grh.registerReadArrayPort": ("registerDecl", "regSymbol"),
    "grh.registerWritePort": ("registerDecl", "regSymbol"),
    "grh.registerWriteMaskPort": ("registerDecl", "regSymbol"),
    "grh.registerWriteArrayPort": ("registerDecl", "regSymbol"),
    "grh.registerWriteArrayMaskPort": ("registerDecl", "regSymbol"),
    "grh.registerFillPort": ("registerDecl", "regSymbol"),
    "grh.latchReadPort": ("latch", "latchSymbol"),
    "grh.latchWritePort": ("latch", "latchSymbol"),
}


def slang_args(baseline):
    filelist = baseline / BASELINE_BUILD / "input.f"
    contents = filelist.read_bytes()
    sources = [Path(line) for line in contents.decode().splitlines() if line.strip()]
    missing = [str(source) for source in sources if not source.is_file()]
    if missing:
        raise FileNotFoundError(f"{len(missing)} baseline sources missing: {missing[:3]}")
    xs = baseline / "testcase/xiangshan"
    generated = xs / "build/generated-src"
    if not (generated / "DifftestMacros.svh").is_file():
        raise FileNotFoundError(generated / "DifftestMacros.svh")
    args = [
        "--top", TOP, "-f", str(filelist),
        "-I", str(sources[0].parent), "-I", str(generated),
        "-I", str(xs / "difftest/src/test/vsrc/common"), "-D", "DIFFTEST",
    ]
    print(f"Inputs: {len(sources)} sources, input.f SHA-256 {sha256(contents).hexdigest()}")
    print(f"slang argv: {args!r}")
    print("The SV API sets singleUnit and AllowTopLevelIfacePorts.")
    return args


def checkpoint_records(path):
    """Stream the op and value records written one per line by PrettyCompact."""
    section = None
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if section:
                if line.startswith("        {"):
                    yield section, json.loads(line.rstrip(",\n"))
                elif line in ("      ],\n", "      ]\n"):
                    section = None
                else:
                    raise ValueError(f"{path}: unexpected {section} record: {line[:100]!r}")
            elif line.startswith('      "symbol": '):
                yield "graph", json.loads(line.partition(": ")[2].rstrip(",\n"))
            elif line.startswith('      "semanticTree": '):
                yield "semanticTree", None
            elif line in ('      "vals": [\n', '      "ops": [\n'):
                section = "value" if '"vals"' in line else "op"
    if section:
        raise ValueError(f"{path}: truncated {section} array")


def attribute(attrs, key, default=None):
    item = attrs.get(key)
    if item is None:
        return default
    return item["vs"] if "vs" in item else item["v"]


def array_index_count(kind, operation, attrs):
    size = len(operation["in"])
    if kind == "grh.registerReadArrayPort":
        return size
    if kind == "grh.registerWriteArrayPort":
        return size - len(attribute(attrs, "eventEdge")) - 2
    if kind == "grh.registerWriteArrayMaskPort":
        return size - len(attribute(attrs, "eventEdge")) - 3
    return None


def summarize(path, targets):
    counts = defaultdict(Counter)
    ranks = Counter()
    shapes = Counter()
    bits_by_shape = Counter()
    writer_orders = defaultdict(Counter)
    ports = Counter()
    selected = defaultdict(list)
    graph = None
    with path.with_suffix(".state.tsv").open("w", encoding="utf-8") as states:
        print("graph", "kind", "symbol", "width", "shape", "domain", sep="\t", file=states)
        for section, entity in checkpoint_records(path):
            if section == "graph":
                graph = entity
                counts["graphs"][graph] += 1
                continue
            if section == "semanticTree":
                counts["semantic_trees"][graph] += 1
                continue
            if section == "value":
                rank = len(entity.get("shape", []))
                counts["values"][f"{entity['type']}/{entity['domain']}/{rank}"] += 1
                continue

            kind = entity["kind"]
            counts["ops"][kind] += 1
            attrs = entity.get("attrs", {})
            if kind in DECLARATIONS:
                symbol = entity["sym"]
                shape = tuple(attribute(attrs, "shape", ()))
                width = attribute(attrs, "width")
                domain = attribute(attrs, "domain", "4state")
                ranks[graph, kind.removeprefix("grh."), symbol] = len(shape)
                print(graph, kind, symbol, width, "x".join(map(str, shape)), domain,
                      sep="\t", file=states)
                if kind == "grh.registerDecl":
                    counts["register_rank"][len(shape)] += 1
                    counts["register_leaf_elements"][len(shape)] += prod(shape)
                    counts["register_bits"][len(shape)] += width
                    if shape:
                        shapes[shape] += 1
                        bits_by_shape[shape] += width
                    spec = set(attribute(attrs, "initSpecKinds", []))
                    counts["register_init_declarations"][len(shape)] += bool(spec)
                    counts["register_init_kinds"].update(spec)
                if symbol in targets:
                    selected[symbol].append({"graph": graph, **entity})
            elif kind in PORTS:
                target_kind, attr = PORTS[kind]
                symbol = attribute(attrs, attr)
                target = graph, target_kind, symbol
                indices = array_index_count(kind, entity, attrs)
                ports[target, kind, indices] += 1
                order = attribute(attrs, "writerOrder")
                if "Write" in kind or kind == "grh.registerFillPort":
                    writer_orders[target][order] += 1
                if symbol in targets:
                    selected[symbol].append({"graph": graph, "indices": indices, **entity})
            elif kind == "grh.sliceArray":
                counts["slice_array_indices"][len(entity["in"]) - 1] += 1
            elif kind == "grh.arrayCreate":
                counts["array_create_elements"][len(entity["in"])] += 1
            elif kind in ("grh.systemTask", "grh.dpicCall"):
                key = "name" if kind == "grh.systemTask" else "targetImportSymbol"
                counts[kind][attribute(attrs, key, "<unnamed>")] += 1

    for (target, kind, indices), multiplicity in ports.items():
        rank = ranks.get(target)
        counts["state_ports_by_target_rank"][f"{kind}/{rank}"] += multiplicity
        if indices is not None:
            counts["array_port_indices"][f"{kind}/{indices}"] += multiplicity
            counts["array_ports_by_rank_indices"][f"{kind}/{rank}/{indices}"] += multiplicity
    for target, rank in ranks.items():
        orders = writer_orders.get(target, {})
        count = sum(orders.values())
        counts["writer_count"][f"{target[1]}/{rank}/{count}"] += 1
        if count > 1:
            counts["multiple_writers"][f"{target[1]}/{rank}"] += 1
        if None in orders or any(multiplicity > 1 for multiplicity in orders.values()):
            counts["invalid_writer_order"][f"{target[1]}/{rank}"] += 1

    def ranked_shapes(metric):
        ranked = sorted(shapes, key=lambda shape: (-metric[shape], shape))
        return [{"shape": shape, "count": shapes[shape], "bits": bits_by_shape[shape]}
                for shape in ranked[:30]]

    if not counts["graphs"] or not counts["ops"]:
        raise ValueError(f"{path}: no graphs or ops found")
    return dict(counts) | {
        "bytes": path.stat().st_size,
        "total_ops": counts["ops"].total(),
        "total_values": counts["values"].total(),
        "register_shape_count": len(shapes),
        "register_shapes_by_count": ranked_shapes(shapes),
        "register_shapes_by_bits": ranked_shapes(bits_by_shape),
        "selected_memories": selected,
    }


def summarize_checkpoints(baseline, work):
    targets = set((baseline / BASELINE_BUILD / "memory.txt").read_text().splitlines())
    for stage in SNAPSHOTS:
        print(f"Census {stage}", flush=True)
        summary = summarize(work / f"{stage}.json", targets)
        (work / f"{stage}.census.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
        print(f"{stage}: {summary['total_ops']} ops, {summary['total_values']} values")


def peak_rss_kib():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmHWM:"):
            return int(line.split()[1])
    raise RuntimeError("VmHWM is unavailable")


def measure(log, stage, action):
    print(f"START {stage}", flush=True)
    # Linux resets VmHWM to current RSS. Native calls can hold the GIL, so
    # sampling from a Python thread would miss peaks inside them.
    Path("/proc/self/clear_refs").write_text("5\n")
    start = perf_counter()
    entry = {"stage": stage}
    try:
        entry.update(action())
    except (RuntimeError, ValueError) as error:
        entry.update(success=False, exception=str(error),
                     diagnostics=getattr(error, "diagnostics", []))
    entry["wall_s"] = perf_counter() - start
    entry["peak_rss_kib"] = peak_rss_kib()
    diagnostics = entry.get("diagnostics", [])
    counts = dict(Counter(diag["kind"] for diag in diagnostics))
    entry["diagnostic_counts"] = counts
    log.write(json.dumps(entry) + "\n")
    status = "PASS" if entry["success"] else "FAIL"
    print(f"{status} {stage} {entry['wall_s']:.3f}s "
          f"{entry['peak_rss_kib'] / 1024**2:.2f} GiB {counts}")
    if not entry["success"]:
        errors = [diag for diag in diagnostics if diag["kind"] == "error"]
        print(entry.get("exception") or wolvrix.format_diagnostics((errors or diagnostics)[:4]))
    return entry["success"]


def session_action(session, method, **kwargs):
    previous = len(session.history())
    try:
        method(**kwargs)
    except RuntimeError:
        if len(session.history()) == previous:
            raise
    return session.history()[-1]


def run_pass(session, stage, options=None):
    return session_action(session, session.run_pass, name=stage,
                          design=DESIGN, args=options, keep_declared_symbols=True)


def run_frontend(baseline, work):
    args = slang_args(baseline)
    print(f"Wolvrix Python package: {wolvrix.__file__}")
    final_path = work / "final.json"
    with (work / "stages.jsonl").open("w", buffering=1) as log:
        with wolvrix.Session() as session:
            session.diagnostics_print_min_level = "none"
            session.log_level = "info"

            def verify(stage):
                return measure(log, f"verify/{stage}", lambda: run_pass(session, "grh.verify"))

            def snapshot(stage):
                output = work / f"{stage}.json"
                pending = output.with_suffix(".json.part")
                success = measure(log, f"store/{stage}", lambda: session_action(
                    session, session.store_json, design=DESIGN, output=str(pending),
                    mode="pretty-compact", top=[TOP],
                ))
                if not success:
                    return False
                pending.replace(output)
                print(f"Checkpoint {output}: {output.stat().st_size} bytes")
                return True

            ingested = measure(log, "ingest", lambda: session_action(
                session, session.read_sv, path=None, out_design=DESIGN, slang_args=args,
            ))
            if not ingested:
                raise SystemExit("SV ingest failed. See stages.jsonl.")
            verify("ingest")
            snapshots_ok = snapshot("ingest")

            for stage, options in PASSES:
                if options is None:
                    print(f"SKIP {stage}: no new-IR pass")
                    log.write(json.dumps({"stage": stage, "skipped": "no new-IR pass"}) + "\n")
                    continue
                measure(log, stage, lambda: run_pass(session, stage, options))
                verify(stage)
                if stage == "hier-flatten":
                    snapshots_ok = snapshot(stage) and snapshots_ok

            if not snapshot("final"):
                raise SystemExit("Final JSON store failed. See stages.jsonl.")

        with wolvrix.Session() as session:
            session.diagnostics_print_min_level = "none"
            loaded = measure(log, "load/final", lambda: session_action(
                session, session.read_json_file, path=str(final_path), out_design=DESIGN,
            ))
            if loaded:
                measure(log, "verify/reloaded-final", lambda: run_pass(session, "grh.verify"))
            if not loaded or not snapshots_ok:
                raise SystemExit("A checkpoint store or load failed. See stages.jsonl.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--summarize-only", action="store_true",
                        help="recount the three existing work-directory checkpoints")
    args = parser.parse_args()
    baseline, work = args.baseline.resolve(), args.work.resolve()
    if not args.summarize_only:
        run_frontend(baseline, work)
    summarize_checkpoints(baseline, work)


if __name__ == "__main__":
    main()
