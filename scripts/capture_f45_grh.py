"""Capture GRH SemanticNodes and directed dependencies at an F45 comparison point."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

import wolvrix

from grhsim_flow import run_pass
from grhsim_provenance import file_identity, loaded_libraries
from wolvrix_xs_grhsim import firrtl_canonical_pipeline, read_source_manifest, resolve_flat_prefix, timed


def write_edges(snapshot: Path, stage: str, input_sha256: str) -> dict:
    pairs: set[tuple[int, int]] = set()
    excluded: Counter[str] = Counter()
    unresolved: Counter[str] = Counter()
    with (snapshot / "connections.tsv").open(encoding="utf-8") as source:
        prefix, _, raw_metadata = source.readline().partition("\t")
        metadata = json.loads(raw_metadata)
        if (prefix != "#meta" or metadata.get("engine") != "grh" or
                metadata.get("stage") != stage or metadata.get("table") != "connections" or
                source.readline().rstrip("\n").split("\t") != [
                    "connection_id", "source_node_id", "target_node_id", "kind", "resolution",
                    "candidate_sources_json", "reason",
                ]):
            raise ValueError("unexpected GRH connection table")
        rows = resolved = 0
        footer = {}
        for line in source:
            if line.startswith("#footer\t"):
                footer = json.loads(line.split("\t", 1)[1])
                if source.read(1):
                    raise ValueError("data follows GRH connection footer")
                break
            _, origin, target, kind, resolution, _, reason = line.rstrip("\n").split("\t")
            rows += 1
            if kind != "dependency":
                excluded[kind] += 1
            elif resolution == "resolved":
                resolved += 1
                pairs.add((int(origin), int(target)))
            else:
                unresolved[reason] += 1
        if footer.get("complete") is not True or footer.get("rowCount") != rows:
            raise ValueError("incomplete GRH connection table")
        coverage = footer["connectionCoverage"]["dependency"]
        if coverage["resolved"] != resolved or coverage["unresolved"] != sum(unresolved.values()):
            raise ValueError("GRH dependency coverage differs from exported rows")
    metadata.update(table="edges", relation="resolved_dependency", input_sha256=input_sha256)
    temporary = snapshot / "edges.tsv.pending"
    with temporary.open("w", encoding="utf-8") as output:
        output.write(f"#meta\t{json.dumps(metadata)}\n")
        output.write("src_id\tdst_id\n")
        for origin, target in sorted(pairs):
            output.write(f"{origin}\t{target}\n")
        output.write(f"#footer\t{json.dumps({'complete': True, 'rowCount': len(pairs)})}\n")
    temporary.replace(snapshot / "edges.tsv")
    return {
        "edges": len(pairs),
        "self_edges": sum(origin == target for origin, target in pairs),
        "resolved_dependency_rows": resolved,
        "unresolved_dependency_rows": sum(unresolved.values()),
        "unresolved_dependency_reasons": dict(unresolved),
        "excluded_connection_rows": dict(excluded),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("ingest", "final-dce"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--firrtl", type=Path, required=True)
    parser.add_argument("--sources-manifest", type=Path, required=True)
    parser.add_argument("--generation-identity", type=Path, required=True)
    parser.add_argument("--final-checkpoint", type=Path)
    parser.add_argument("--replay-final-dce", action="store_true")
    parser.add_argument("--audit-value-cycles", action="store_true",
                        help="require the final DCE Value dependency graph to be acyclic")
    parser.add_argument("--top", default="SimTop")
    parser.add_argument("--threads", type=int, default=10)
    args = parser.parse_args()
    if args.replay_final_dce and args.stage != "final-dce":
        parser.error("--replay-final-dce requires --stage final-dce")
    if args.audit_value_cycles and args.stage != "final-dce":
        parser.error("--audit-value-cycles requires --stage final-dce")
    if args.stage == "final-dce" and not (args.final_checkpoint or args.replay_final_dce):
        parser.error("final-dce requires --final-checkpoint or --replay-final-dce")
    if args.threads < 1:
        parser.error("--threads must be positive")
    return args


def main() -> int:
    args = parse_args()
    identity = json.loads(args.generation_identity.read_text(encoding="utf-8"))
    if identity.get("kind") != "original-firrtl-mixed":
        raise ValueError("expected an original mixed FIRRTL capture identity")
    request = read_source_manifest(args.sources_manifest, args.top)
    identities = {row["path"]: row["sha256"] for row in identity["inputs"].values()}
    inputs = [args.sources_manifest.resolve(), *(Path(row["path"]) for row in request["sources"])]
    inputs.extend(Path(request["input_root"], path).resolve()
                  for path in request["firrtl_options"].get("annotation_files", []))
    input_hashes = {str(path): file_identity(path)["sha256"] for path in inputs}
    if any(identities.get(path) != digest for path, digest in input_hashes.items()):
        raise ValueError("input differs from the original GRH generation identity")
    firrtl = str(args.firrtl.resolve())
    if sum(row["language"] == "firrtl" and row["path"] == firrtl for row in request["sources"]) != 1:
        raise ValueError("comparison FIRRTL must be a source in the GRH ingest request")

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError(f"snapshot directory is nonempty: {output}")
    capture = {
        "engine": "grh", "stage": args.stage, "top": args.top,
        "input_sha256": input_hashes[firrtl], "inputs": input_hashes,
    }
    design = "design.main"
    with wolvrix.Session() as session:
        session.log_level = "info"
        session.diagnostics_raise_min_level = "none"
        if args.stage == "ingest" or args.replay_final_dce:
            request["firrtl_options"]["lower_threads"] = args.threads
            timed("ingest-firrtl", lambda: session.read_sources(**request, out_design=design),
                  check_diagnostics=True)
            capture["threads"] = args.threads
            capture["loaded_libraries"] = loaded_libraries()
            if args.replay_final_dce:
                original = identity["configuration"]["arguments"]
                pipeline = firrtl_canonical_pipeline(single_clock=True,
                    clock=original["clock_port"], reset=original["reset_port"])
                capture["projection_passes"] = []
                capture["replay_passes"] = [name for name, _ in pipeline]
                keep_declared = {"xmr-resolve", "hier-flatten", "event-exemption",
                                 "remove-singleton-state-axis", "comb-loop-elim"}
                for name, options in pipeline:
                    options.setdefault("keep_declared_symbols", name in keep_declared)
                    if name == "hier-flatten":
                        options["args"] = [f"-threads={args.threads}"]
                    run_pass(session, name, design=design,
                             top=args.top if name == "event-exemption" else None, **options)
            else:
                capture["hierarchical_semantic_stats"] = session.semantic_stats(design=design)
                capture["projection_passes"] = ["xmr-resolve", "hier-flatten"]
                run_pass(session, "xmr-resolve", design=design)
                run_pass(session, "hier-flatten", design=design, args=[f"-threads={args.threads}"])
        else:
            checkpoint = args.final_checkpoint.resolve()
            post_opt, prefix = resolve_flat_prefix(checkpoint, top=args.top)
            if not post_opt or any(prefix.get(key) != value for key, value in identity["flat_grh_prefix"].items()):
                raise ValueError("checkpoint differs from the recorded final DCE prefix")
            capture["checkpoint"] = str(checkpoint)
            capture["checkpoint_sha256"] = file_identity(checkpoint)["sha256"]
            capture["projection_passes"] = []
            timed("load final DCE checkpoint", lambda: session.read_json_file(str(checkpoint), out_design=design),
                  check_diagnostics=True)
            metadata = session.graph_metadata(design=design, top=args.top)["metadata"]
            if metadata.get("grhsim.model") != "single-clock":
                raise ValueError("expected the final DCE checkpoint of the single-clock model")
        if args.audit_value_cycles:
            # With repair disabled, the pass fails on every remaining Value SCC,
            # including self edges and SCCs classified as false at bit level.
            timed("audit final DCE Value cycles", lambda: run_pass(
                session, "comb-loop-elim", design=design, fix_false_loops=False, fail_on_true_loop=True))
            audit = session.history()[-1]
            if not audit["success"] or audit["changed"]:
                raise RuntimeError("the read-only final DCE Value cycle audit failed")
            capture["value_cycle_audit"] = {"loops": 0, "true": 0, "false": 0}
        timed("write GRH SemanticNode snapshot", lambda: session.semantic_snapshot(
            design=design, top=args.top, output=str(output), stage=args.stage))
    capture.update(write_edges(output, args.stage, capture["input_sha256"]))
    (output / "capture.json").write_text(json.dumps(capture, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(capture, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
