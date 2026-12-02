"""Capture current prepartition GRH/GSIM Node inventories and compare names."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import wolvrix


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_complete_nodes(path: Path, engine: str, stage: str) -> tuple[list[tuple[str, str | None]], dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        metadata_line = stream.readline()
        if not metadata_line.startswith("#meta\t"):
            raise ValueError(f"{path}: missing metadata")
        metadata = json.loads(metadata_line.split("\t", 1)[1])
        expected_schema = "semantic-node-exchange.v1"
        if metadata.get("schema") != expected_schema or metadata.get("engine") != engine:
            raise ValueError(f"{path}: unexpected inventory identity")
        if metadata.get("stage") != stage or metadata.get("table") != "nodes":
            raise ValueError(f"{path}: expected {engine} {stage} Node inventory")
        if stream.readline().rstrip("\n") != "node_id\tname_path_json\tnative_name":
            raise ValueError(f"{path}: unexpected Node inventory columns")

        rows: list[tuple[str, str | None]] = []
        previous = -1
        footer = None
        for line in stream:
            if line.startswith("#footer\t"):
                footer = json.loads(line.split("\t", 1)[1])
                if stream.read(1):
                    raise ValueError(f"{path}: data follows footer")
                break
            fields = line.rstrip("\n").split("\t")
            if len(fields) != 3 or not fields[0].isascii() or not fields[0].isdecimal():
                raise ValueError(f"{path}: invalid Node row")
            node_id = int(fields[0])
            if node_id <= previous:
                raise ValueError(f"{path}: Node IDs are not strictly increasing")
            previous = node_id
            if fields[1] == r"\N":
                full_name = None
            else:
                path_parts = json.loads(fields[1])
                if (not isinstance(path_parts, list) or not path_parts or
                        any(not isinstance(part, str) or not part for part in path_parts)):
                    raise ValueError(f"{path}: invalid name path for Node {node_id}")
                full_name = ".".join(path_parts)
            rows.append((fields[0], full_name))

    if (footer is None or footer.get("complete") is not True or
            footer.get("nodeInventoryComplete") is not True or footer.get("rowCount") != len(rows)):
        raise ValueError(f"{path}: incomplete Node inventory")
    return rows, metadata


def add_names(rows: list[tuple[str, str | None]]) -> tuple[dict[str, list[str]], Counter, int]:
    identifiers: dict[str, list[str]] = defaultdict(list)
    counts: Counter = Counter()
    anonymous = 0
    for node_id, name in rows:
        if name is None:
            anonymous += 1
        else:
            identifiers[name].append(node_id)
            counts[name] += 1
    return identifiers, counts, anonymous


def write_unmatched(path: Path, rows: list[tuple[str, str | None]], gsim_counts: Counter) -> int:
    count = 0
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write("grh_node_id\tname_path_json\treason\n")
        for node_id, name in rows:
            reason = "anonymous" if name is None else "no_gsim_name"
            if name is not None and name in gsim_counts:
                continue
            encoded = r"\N" if name is None else json.dumps([*name.split(".")], ensure_ascii=False)
            stream.write(f"{node_id}\t{encoded}\t{reason}\n")
            count += 1
    return count


def validate_provenance(args: argparse.Namespace) -> tuple[str, str, str, str]:
    grh_identity = json.loads(args.grh_identity.read_text())
    prefix_identity = json.loads(args.flat_prefix_identity.read_text())
    gsim_registration = json.loads(args.gsim_registration.read_text())
    flat_stat = args.flat_grh.stat()
    recorded_stat = prefix_identity.get("checkpoint_stat", {})
    if (prefix_identity.get("stage") != "post-opt" or prefix_identity.get("top") != args.top or
            any(recorded_stat.get(key) != getattr(flat_stat, attr) for key, attr in
                (("device", "st_dev"), ("inode", "st_ino"), ("bytes", "st_size"),
                 ("mtime_ns", "st_mtime_ns"), ("ctime_ns", "st_ctime_ns")))):
        raise ValueError("flat GRH checkpoint does not match its post-opt prefix identity")
    if grh_identity.get("kind") != "original-firrtl-mixed":
        raise ValueError("flat GRH source identity must be an original mixed-FIRRTL capture")
    inputs = grh_identity.get("inputs", {})
    firrtl_records = [item for item in inputs.values()
                      if item.get("path") == str(args.firrtl)]
    if len(firrtl_records) != 1:
        raise ValueError("GRH generation identity does not name exactly one selected FIRRTL input")
    firrtl_sha = sha256(args.firrtl)
    if firrtl_records[0].get("sha256") != firrtl_sha:
        raise ValueError("selected FIRRTL differs from the GRH flat checkpoint source")

    performance_binary_sha = sha256(args.gsim_performance_binary)
    registered_binary = gsim_registration.get("sha256", {}).get(str(args.gsim_performance_binary))
    registered_firrtl = gsim_registration.get("sha256", {}).get(str(args.firrtl))
    if registered_binary != performance_binary_sha:
        raise ValueError("selected GSIM binary differs from the registered F42 performance binary")
    if registered_firrtl != firrtl_sha:
        raise ValueError("selected FIRRTL differs from the registered F42 GSIM input")
    return firrtl_sha, sha256(args.flat_grh), performance_binary_sha, sha256(args.gsim_binary)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flat-grh", type=Path, required=True)
    parser.add_argument("--grh-identity", type=Path, required=True)
    parser.add_argument("--flat-prefix-identity", type=Path, required=True)
    parser.add_argument("--firrtl", type=Path, required=True)
    parser.add_argument("--gsim-binary", type=Path, required=True)
    parser.add_argument("--gsim-performance-binary", type=Path, required=True)
    parser.add_argument("--gsim-registration", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--top", default="SimTop")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    for name in ("flat_grh", "grh_identity", "flat_prefix_identity", "firrtl", "gsim_binary",
                 "gsim_performance_binary",
                 "gsim_registration", "output"):
        path = getattr(args, name).resolve()
        if name == "output":
            if not path.is_relative_to(root / "ptmp") or path == root / "ptmp":
                parser.error("output must be under repository ptmp/")
        elif not path.is_file():
            parser.error(f"{name.replace('_', '-')} file does not exist: {path}")
        setattr(args, name, path)
    return args


def capture_grh(args: argparse.Namespace, flat_sha: str) -> None:
    directory = args.output / "grh"
    directory.mkdir(parents=True)
    with wolvrix.Session() as session:
        session.diagnostics_raise_min_level = "none"
        diagnostics = session.read_json_file(str(args.flat_grh), out_design="design.main")
        if any(row.get("severity") in ("error", "fatal") for row in diagnostics):
            raise RuntimeError("failed to load flat GRH checkpoint")
        graph = session.graph_metadata(design="design.main", top=args.top)
        if graph["metadata"].get("grhsim.model") != "single-clock":
            raise ValueError("flat GRH checkpoint is not from the current single-clock model")
        session.semantic_snapshot(design="design.main", top=args.top,
                                  output=str(directory), stage="single-clock-prepartition")
    (directory / "capture.json").write_text(json.dumps({
        "schema": "wolvrix.f44.grh-prepartition-capture.v1",
        "top": args.top,
        "stage": "single-clock-prepartition",
        "flat_grh": str(args.flat_grh),
        "flat_grh_sha256": flat_sha,
        "gsim_generator": str(args.gsim_binary),
        "gsim_generator_sha256": sha256(args.gsim_binary),
    }, indent=2) + "\n")


def capture_gsim(args: argparse.Namespace, firrtl_sha: str) -> None:
    directory = args.output / "gsim"
    model = directory / "model"
    model.mkdir(parents=True)
    command = [
        str(args.gsim_binary), "--dir=" + str(model),
        "--stop-after-stage=RemoveDeadNodes3",
        "--semantic-node-exchange=" + str(directory),
        "--semantic-node-exchange-mode=snapshot",
        "--semantic-node-exchange-stage=RemoveDeadNodes3",
        "--trace-input-sha256=" + firrtl_sha,
        str(args.firrtl),
    ]
    (directory / "command.json").write_text(json.dumps(command, indent=2) + "\n")
    with (directory / "gsim.log").open("w", encoding="utf-8") as log:
        subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT)


def compare(args: argparse.Namespace, input_hashes: dict[str, str]) -> dict:
    grh_path = args.output / "grh/nodes.tsv"
    gsim_path = args.output / "gsim/nodes.tsv"
    grh_rows, grh_meta = read_complete_nodes(grh_path, "grh", "single-clock-prepartition")
    gsim_rows, gsim_meta = read_complete_nodes(gsim_path, "gsim", "RemoveDeadNodes3")
    grh_ids, grh_counts, grh_anonymous = add_names(grh_rows)
    gsim_ids, gsim_counts, gsim_anonymous = add_names(gsim_rows)
    gsim_names = set(gsim_counts)
    grh_unique_names = set(grh_counts)
    matched_names = grh_unique_names & gsim_names
    row_matches = sum(len(ids) for name, ids in grh_ids.items() if name in gsim_names)
    unique_one_to_one = {name for name in matched_names
                         if len(grh_ids[name]) == 1 and len(gsim_ids[name]) == 1}
    unmatched_count = write_unmatched(args.output / "unmatched-grh-nodes.tsv", grh_rows, gsim_counts)

    def ratio(numerator: int, denominator: int) -> float | None:
        return numerator / denominator if denominator else None

    report = {
        "schema": "wolvrix.f44.prepartition-node-name-match.v1",
        "complete": True,
        "top": args.top,
        "comparison": "exact full hierarchical name_path_json path",
        "grh": {
            "stage": "single-clock-prepartition",
            "snapshot": grh_meta,
            "node_rows": len(grh_rows),
            "anonymous_rows": grh_anonymous,
            "named_rows": len(grh_rows) - grh_anonymous,
            "distinct_names": len(grh_unique_names),
            "duplicate_name_rows_beyond_first": sum(count - 1 for count in grh_counts.values()),
        },
        "gsim": {
            "stage": "RemoveDeadNodes3",
            "snapshot": gsim_meta,
            "node_rows": len(gsim_rows),
            "anonymous_rows": gsim_anonymous,
            "named_rows": len(gsim_rows) - gsim_anonymous,
            "distinct_names": len(gsim_counts),
            "duplicate_name_rows_beyond_first": sum(count - 1 for count in gsim_counts.values()),
        },
        "matches": {
            "grh_rows_with_gsim_name": row_matches,
            "grh_row_match_rate_all": ratio(row_matches, len(grh_rows)),
            "grh_row_match_rate_named": ratio(row_matches, len(grh_rows) - grh_anonymous),
            "matched_distinct_grh_names": len(matched_names),
            "grh_unique_name_match_rate": ratio(len(matched_names), len(grh_unique_names)),
            "unique_one_to_one_names": len(unique_one_to_one),
            "grh_unique_name_one_to_one_rate": ratio(len(unique_one_to_one), len(grh_unique_names)),
            "matched_grh_rows_with_ambiguous_gsim_name": sum(
                len(ids) for name, ids in grh_ids.items() if name in gsim_names and len(gsim_ids[name]) > 1),
            "unmatched_or_anonymous_grh_rows": unmatched_count,
        },
        "input_hashes": input_hashes,
        "artifacts": {
            "grh_nodes": str(grh_path),
            "gsim_nodes": str(gsim_path),
            "unmatched_grh_nodes": str(args.output / "unmatched-grh-nodes.tsv"),
        },
    }
    (args.output / "comparison.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main() -> int:
    args = parse_args()
    input_hashes = dict(zip(("firrtl_sha256", "flat_grh_sha256", "gsim_performance_binary_sha256",
                             "gsim_generator_sha256"),
                            validate_provenance(args)))
    args.output.mkdir(parents=True, exist_ok=True)
    grh_capture = args.output / "grh/capture.json"
    if grh_capture.is_file():
        previous = json.loads(grh_capture.read_text())
        if (previous.get("schema") != "wolvrix.f44.grh-prepartition-capture.v1" or
                previous.get("flat_grh_sha256") != input_hashes["flat_grh_sha256"] or
                previous.get("stage") != "single-clock-prepartition"):
            raise ValueError("existing GRH snapshot identity differs from the requested capture")
        read_complete_nodes(args.output / "grh/nodes.tsv", "grh", "single-clock-prepartition")
    elif any(args.output.iterdir()):
        raise FileExistsError(f"output directory contains artifacts without a reusable GRH inventory: {args.output}")
    else:
        capture_grh(args, input_hashes["flat_grh_sha256"])

    gsim_nodes = args.output / "gsim/nodes.tsv"
    if gsim_nodes.is_file():
        read_complete_nodes(gsim_nodes, "gsim", "RemoveDeadNodes3")
    else:
        partial_gsim = args.output / "gsim"
        if partial_gsim.exists():
            shutil.rmtree(partial_gsim)
    capture_gsim(args, input_hashes["firrtl_sha256"])
    report = compare(args, input_hashes)
    print(json.dumps(report["matches"], sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
