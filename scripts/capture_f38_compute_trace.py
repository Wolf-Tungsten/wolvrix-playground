"""Capture F38 partitioning from the canonical fourth-DCE FIRRTL graph."""

import argparse
import json
from pathlib import Path

import wolvrix

from grhsim_flow import (FlowOptions, add_cpp_emit_switches, checked, cpp_emit_switches, emit_cpp,
                         finish_simulation_graph, run_pass, store_checkpoint)
from grhsim_provenance import capture_generation, file_identity, write_identity
from wolvrix_xs_grhsim import firrtl_canonical_pipeline, flat_checkpoint_stat, read_source_manifest


def read_request(args):
    input_path = str(args.input.resolve())
    if args.sources_manifest:
        request = read_source_manifest(args.sources_manifest, args.top)
        inputs = [source["path"] for source in request["sources"] if source["language"] == "firrtl"]
        if inputs != [input_path]:
            raise ValueError("partition trace requires the same single FIRRTL file on both sides")
        request["firrtl_options"]["lower_threads"] = args.threads
        return request
    return {
        "sources": [{"path": input_path, "language": "firrtl"}],
        "tops": [args.top],
        "firrtl_options": {
            "node_annotations": True, "init_policy": "zero", "invalid_policy": "zero",
            "lower_threads": args.threads,
        },
    }


def prepare_graph(session, design, args, request, source_identity):
    checkpoint = args.fourth_dce_checkpoint
    marker = checkpoint.with_name(checkpoint.name + ".identity.json") if checkpoint else None
    if args.resume_fourth_dce:
        expected = {"source": source_identity, "checkpoint_stat": flat_checkpoint_stat(checkpoint)}
        if json.loads(marker.read_text()) != expected:
            raise ValueError("fourth-DCE checkpoint or source identity differs")
        checked(session.read_json_file(str(checkpoint), out_design=design), "read fourth-DCE checkpoint")
        metadata = session.graph_metadata(design=design, top=args.top)["metadata"]
        if any(key.startswith("grhsim.") for key in metadata):
            raise ValueError("fourth-DCE checkpoint already has GRHSIM metadata")
        return
    if args.sources_manifest:
        checked(session.read_sources(out_design=design, **request), "read mixed FIRRTL partition input")
    else:
        checked(session.read_firrtl(str(args.input), out_design=design, tops=request["tops"],
                                    firrtl_options=request["firrtl_options"]), "read FIRRTL partition input")
    for name, options in firrtl_canonical_pipeline():
        run_pass(session, name, design=design, **options)
    if checkpoint:
        store_checkpoint(session, checkpoint, design=design, top=args.top)
        write_identity(marker, {"source": source_identity, "checkpoint_stat": flat_checkpoint_stat(checkpoint)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--top", required=True)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--sources-manifest", type=Path)
    parser.add_argument("--supernode-max-size", type=int, default=35)
    parser.add_argument("--when-size", type=int, default=5)
    parser.add_argument("--fourth-dce-checkpoint", type=Path)
    parser.add_argument("--resume-fourth-dce", action="store_true")
    parser.add_argument("--emit", action="store_true")
    parser.add_argument("--no-trace", action="store_true", help="skip the partition TSV")
    parser.add_argument("--no-inspection-artifacts", action="store_true",
                        help="skip the readable GRHSIM dump and code map for an emit-only measurement")
    parser.add_argument("--partition-checkpoint", type=Path,
                        help="save the final partitioned graph for re-emission")
    add_cpp_emit_switches(parser)
    parser.add_argument("--max-tu-bytes", type=int, default=16777216)
    parser.add_argument("--max-output-file-bytes", type=int, default=34359738368)
    args = parser.parse_args()
    if args.resume_fourth_dce and args.fourth_dce_checkpoint is None:
        parser.error("--resume-fourth-dce requires --fourth-dce-checkpoint")
    if not 0 <= args.inline_compute_segment_bytes < 2**64:
        parser.error("--inline-compute-segment-bytes must be a uint64")
    args.output.mkdir(parents=True, exist_ok=True)
    request = read_request(args)
    input_files = {source["path"]: file_identity(source["path"]) for source in request["sources"]}
    annotations = request["firrtl_options"].get("annotation_files", [])
    for annotation in annotations:
        path = Path(annotation)
        if not path.is_absolute():
            path = Path(request["input_root"]) / path
        input_files[str(path.resolve())] = file_identity(path)
    source_identity = {"request": request, "inputs": input_files}
    emit_switches = cpp_emit_switches(args, when_size=args.when_size)
    if args.no_inspection_artifacts:
        emit_switches["inspection_artifacts"] = False
    settings = {
        "input": str(args.input.resolve()), "top": args.top, "source": source_identity,
        "max_supernode_nodes": args.supernode_max_size, "merge_when_size": args.when_size,
        "input_sha256": input_files[str(args.input.resolve())]["sha256"],
    }
    if args.emit:
        settings["emit"] = emit_switches
    identity = capture_generation("f38-partition", configuration=settings)
    write_identity(args.output / "wolvrix-input.json", settings)
    write_identity(args.output / "wolvrix-generation.json", identity)
    design = "design.main"
    with wolvrix.Session() as session:
        session.diagnostics_raise_min_level = "none"
        prepare_graph(session, design, args, request, source_identity)
        finish_simulation_graph(
            session, design=design, top=args.top, preprocessed=True,
            options=FlowOptions(args.supernode_max_size, args.when_size,
                                None if args.no_trace else str(args.output / "wolvrix.tsv")),
            stop_after="commit-partitioned" if args.emit else "activity-partitioned",
        )
        if args.partition_checkpoint:
            store_checkpoint(session, args.partition_checkpoint, design=design, top=args.top)
        if args.emit:
            emit_cpp(session, design=design, top=args.top, output=args.output / "model", overwrite=True,
                     generation_identity=identity, max_tu_bytes=args.max_tu_bytes,
                     max_output_file_bytes=args.max_output_file_bytes, **emit_switches)


if __name__ == "__main__":
    main()
