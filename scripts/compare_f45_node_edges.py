"""Compare complete GRH and GSIM directed edge snapshots by unique FIRRTL path."""

from __future__ import annotations

import argparse
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from export_f29_full_split_exchange import canonical_firrtl_path, last_line
from semantic_node_exchange import HEADERS, IDENTITY, SCHEMA, decode_cell, integer


ROOT = Path(__file__).resolve().parents[1]
REPORT_SCHEMA = "wolvrix.f45.node-edge-comparison.v1"
TABLES = {"nodes": HEADERS["nodes"], "edges": ("src_id", "dst_id")}
SNAPSHOT_IDENTITY = (*IDENTITY, "snapshot_id", "stage")
SNAPSHOTS = ("grh_ingest", "gsim_ingest", "grh_dce", "gsim_dce")
STAGES = {"grh_ingest": "ingest", "gsim_ingest": "Init",
          "grh_dce": "final-dce", "gsim_dce": "RemoveDeadNodes3"}
COMPARISONS = {
    "ingest": ("grh_ingest", "gsim_ingest"),
    "dce": ("grh_dce", "gsim_dce"),
    "grh_ingest_to_dce": ("grh_ingest", "grh_dce"),
    "gsim_ingest_to_dce": ("gsim_ingest", "gsim_dce"),
}


def row_fields(line, count, path):
    if not line.endswith("\n") or line.endswith("\r\n"):
        raise ValueError(f"{path}: expected an LF-terminated TSV row")
    fields = line[:-1].split("\t")
    if len(fields) != count:
        raise ValueError(f"{path}: expected {count} TSV fields")
    return fields


def read_header(stream, path, engine, table):
    line = stream.readline()
    metadata = None
    if line.startswith("#meta\t"):
        _, raw_metadata = row_fields(line, 2, path)
        metadata = json.loads(raw_metadata)
        if (metadata.get("schema") != SCHEMA or metadata.get("table") != table or
                metadata.get("engine") != engine or
                any(not isinstance(metadata.get(key), str) or not metadata[key] for key in SNAPSHOT_IDENTITY)):
            raise ValueError(f"{path}: invalid {engine} {table} snapshot metadata")
        line = stream.readline()
    if table == "nodes" and metadata is None:
        raise ValueError(f"{path}: missing snapshot metadata")
    if tuple(row_fields(line, len(TABLES[table]), path)) != TABLES[table]:
        raise ValueError(f"{path}: unexpected TSV columns")
    return metadata


def read_rows(stream, path, table, stats, wrapped):
    previous = None
    for line in stream:
        if line.startswith("#footer\t"):
            if not wrapped:
                raise ValueError(f"{path}: unexpected snapshot footer")
            _, body = row_fields(line, 2, path)
            footer = json.loads(body)
            if footer.get("complete") is not True or footer.get("rowCount") != stats["total"]:
                raise ValueError(f"{path}: incomplete or inconsistent snapshot footer")
            if table == "nodes" and footer.get("nodeInventoryComplete") is not True:
                raise ValueError(f"{path}: Node inventory is incomplete")
            if stream.read(1):
                raise ValueError(f"{path}: data follows the snapshot footer")
            return
        fields = row_fields(line, len(TABLES[table]), path)
        if table == "nodes":
            key = (integer(fields[0]),)
            name = canonical_firrtl_path(decode_cell(fields[1]))
            stats["anonymous"] += name is None
            row = (*key, name)
        else:
            key = (integer(fields[0]), integer(fields[1]))
            stats["self_edges"] += key[0] == key[1]
            row = key
        if previous is not None and key <= previous:
            raise ValueError(f"{path}: expected strictly increasing numeric {table} keys")
        previous = key
        stats["total"] += 1
        yield row
    if wrapped:
        raise ValueError(f"{path}: missing snapshot footer")


def connection_coverage(path, nodes_metadata):
    with path.open(encoding="utf-8", newline="") as stream:
        marker, body = row_fields(stream.readline(), 2, path)
        metadata = json.loads(body)
        if (marker != "#meta" or metadata.get("table") != "connections" or
                any(metadata.get(key) != nodes_metadata[key] for key in SNAPSHOT_IDENTITY)):
            raise ValueError(f"{path}: connections.tsv and nodes.tsv have different snapshot identities")
    marker, body = last_line(path).split("\t", 1)
    footer = json.loads(body)
    if marker != "#footer" or footer.get("complete") is not True:
        raise ValueError(f"{path}: invalid connections footer")
    return footer["connectionCoverage"]


def load_snapshot(db, key, directory, expected_hash):
    engine = key.split("_", 1)[0]
    print(f"{key}: reading snapshot from {directory}", flush=True)
    db.executescript(f"""CREATE TABLE {key}_nodes(id INTEGER PRIMARY KEY, path TEXT);
        CREATE TABLE {key}_edges(
            src_id INTEGER NOT NULL REFERENCES {key}_nodes(id),
            dst_id INTEGER NOT NULL REFERENCES {key}_nodes(id),
            PRIMARY KEY(src_id, dst_id)) WITHOUT ROWID;
    """)
    report = {"directory": str(directory)}
    metadata_by_table = {}
    for table, counters in (("nodes", {"anonymous": 0}), ("edges", {"self_edges": 0})):
        path = directory / (table + ".tsv")
        stats = {"total": 0, **counters}
        with path.open(encoding="utf-8", newline="") as stream:
            metadata = read_header(stream, path, engine, table)
            if metadata is not None:
                hashes = (metadata.get("input_sha256"), metadata.get("input_identity", {}).get("sha256"))
                if any(digest and digest != expected_hash for digest in hashes):
                    raise ValueError(f"{path}: unexpected FIRRTL input SHA-256")
                if metadata["stage"] != STAGES[key]:
                    raise ValueError(f"{path}: expected native stage {STAGES[key]}")
                if table == "edges" and metadata.get("relation") != "resolved_dependency":
                    raise ValueError(f"{path}: expected resolved data dependencies")
            metadata_by_table[table] = metadata
            try:
                with db:
                    db.executemany(f"INSERT INTO {key}_{table} VALUES (?, ?)",
                                   read_rows(stream, path, table, stats, metadata is not None))
            except sqlite3.IntegrityError as error:
                raise ValueError(f"{path}: edge endpoint is absent from nodes.tsv") from error
        report[table] = stats
    nodes_meta, edges_meta = metadata_by_table["nodes"], metadata_by_table["edges"]
    if edges_meta is not None and any(nodes_meta[key] != edges_meta[key] for key in SNAPSHOT_IDENTITY):
        raise ValueError(f"{directory}: nodes.tsv and edges.tsv have different snapshot identities")
    coverage = connection_coverage(directory / "connections.tsv", nodes_meta)
    if report["edges"]["total"] != coverage["dependency"]["resolved"]:
        raise ValueError(f"{directory}: edge count disagrees with resolved dependency coverage")
    if engine == "grh":
        capture = json.loads((directory / "capture.json").read_text(encoding="utf-8"))
        if (capture.get("engine") != engine or capture.get("stage") != STAGES[key] or
                capture.get("input_sha256") != expected_hash or capture.get("edges") != report["edges"]["total"] or
                capture.get("self_edges") != report["edges"]["self_edges"]):
            raise ValueError(f"{directory}: GRH capture identity or edge count disagrees with snapshot")
        report["capture"] = capture
    elif nodes_meta.get("input_identity", {}).get("sha256") != expected_hash:
        raise ValueError(f"{directory}: GSIM snapshot lacks the requested FIRRTL identity")
    report["nodes_metadata"] = nodes_meta
    report["edges_metadata"] = edges_meta
    report["connection_coverage"] = coverage
    db.executescript(f"""CREATE INDEX {key}_paths ON {key}_nodes(path) WHERE path IS NOT NULL;
        CREATE TABLE {key}_names(path TEXT PRIMARY KEY, id INTEGER, occurrences INTEGER) WITHOUT ROWID;
        INSERT INTO {key}_names
            SELECT path, MIN(id), COUNT(*) FROM {key}_nodes WHERE path IS NOT NULL GROUP BY path;
        DROP INDEX {key}_paths;
    """)
    named, ambiguous_paths, ambiguous_nodes = db.execute(f"""SELECT COUNT(*),
        COALESCE(SUM(occurrences > 1), 0), COALESCE(SUM(CASE WHEN occurrences > 1 THEN occurrences END), 0)
        FROM {key}_names""").fetchone()
    report["nodes"].update(distinct_named_paths=named, ambiguous_paths=ambiguous_paths,
                           ambiguous_nodes=ambiguous_nodes)
    print(f"{key}: {report['nodes']['total']:,} Nodes, {report['edges']['total']:,} edges", flush=True)
    return report


def compare_side(db, key, peer, side, sample_count, directory):
    other_side = "right" if side == "left" else "left"
    own_column = f"{side}_id"
    other_column = f"{other_side}_id"
    query = f"""SELECT e.src_id, e.dst_id,
        src.{other_column} IS NOT NULL, dst.{other_column} IS NOT NULL,
        same.src_id IS NOT NULL,
        CASE WHEN same.src_id IS NULL AND src.{other_column} IS NOT NULL AND dst.{other_column} IS NOT NULL
            THEN EXISTS(SELECT 1 FROM {peer}_edges WHERE src_id=dst.{other_column} AND dst_id=src.{other_column})
                AND NOT EXISTS(SELECT 1 FROM {key}_edges WHERE src_id=e.dst_id AND dst_id=e.src_id)
            ELSE 0 END
        FROM {key}_edges e
        LEFT JOIN common src ON src.{own_column}=e.src_id
        LEFT JOIN common dst ON dst.{own_column}=e.dst_id
        LEFT JOIN {peer}_edges same ON same.src_id=src.{other_column} AND same.dst_id=dst.{other_column}
        ORDER BY e.src_id, e.dst_id"""
    buckets = ("common", "only", "unmatched_source", "unmatched_target", "unmatched_both")
    counts = dict.fromkeys(buckets, 0)
    counts.update(reverse_only=0, comparable_self_edges=0)
    samples = {bucket: [] for bucket in (*buckets[1:], "reverse_only")}
    path = directory / f"{side}-only-edges.tsv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write("src_id\tdst_id\treason\treverse_only_on_peer\n")
        for source, target, source_matched, target_matched, same, reverse in db.execute(query):
            if source_matched and target_matched:
                bucket = "common" if same else "only"
                counts["comparable_self_edges"] += source == target
            elif source_matched:
                bucket = "unmatched_target"
            elif target_matched:
                bucket = "unmatched_source"
            else:
                bucket = "unmatched_both"
            counts[bucket] += 1
            if same:
                continue
            stream.write(f"{source}\t{target}\t{bucket}\t{reverse}\n")
            if len(samples[bucket]) < sample_count:
                samples[bucket].append((source, target))
            if reverse:
                counts["reverse_only"] += 1
                if len(samples["reverse_only"]) < sample_count:
                    samples["reverse_only"].append((source, target))
    for bucket, pairs in samples.items():
        samples[bucket] = [
            {"src_id": source, "dst_id": target, "source": node_path(db, key, source),
             "target": node_path(db, key, target)}
            for source, target in pairs
        ]
    counts["outside_common_node_domain"] = sum(counts[bucket] for bucket in buckets[2:])
    counts["both_endpoints_matched"] = counts["common"] + counts["only"]
    counts["total"] = counts["both_endpoints_matched"] + counts["outside_common_node_domain"]
    return {"snapshot": key, "counts": counts, "samples": samples, "difference_file": str(path)}


def node_path(db, key, identifier):
    return db.execute(f"SELECT path FROM {key}_nodes WHERE id=?", (identifier,)).fetchone()[0]


def compare_pair(db, key, left, right, snapshots, sample_count, output):
    print(f"{key}: comparing {left} with {right}", flush=True)
    directory = output / key
    directory.mkdir()
    db.executescript(f"""DROP TABLE IF EXISTS common;
        CREATE TABLE common(left_id INTEGER PRIMARY KEY, right_id INTEGER NOT NULL UNIQUE);
        INSERT INTO common SELECT a.id, b.id FROM {left}_names a JOIN {right}_names b USING(path)
            WHERE a.occurrences=1 AND b.occurrences=1;
    """)
    matched_nodes = db.execute("SELECT COUNT(*) FROM common").fetchone()[0]
    pairs_path = directory / "node-pairs.tsv"
    with pairs_path.open("w", encoding="utf-8", newline="") as stream:
        stream.write("left_id\tright_id\n")
        for left_id, right_id in db.execute("SELECT left_id, right_id FROM common ORDER BY left_id"):
            stream.write(f"{left_id}\t{right_id}\n")
    left_report = compare_side(db, left, right, "left", sample_count, directory)
    right_report = compare_side(db, right, left, "right", sample_count, directory)
    for side, snapshot in ((left_report, left), (right_report, right)):
        if side["counts"]["total"] != snapshots[snapshot]["edges"]["total"]:
            raise ValueError(f"{key}: {snapshot} edge partition does not reconcile")
        node_total = snapshots[snapshot]["nodes"]["total"]
        side["unmatched_nodes"] = node_total - matched_nodes
        side["matched_node_fraction"] = matched_nodes / node_total if node_total else None
        total_edges = side["counts"]["total"]
        side["common_edge_fraction_of_total"] = (
            side["counts"]["common"] / total_edges if total_edges else None
        )
        comparable_edges = side["counts"]["both_endpoints_matched"]
        side["common_edge_fraction_of_comparable"] = (
            side["counts"]["common"] / comparable_edges if comparable_edges else None
        )
    if any(left_report["counts"][bucket] != right_report["counts"][bucket]
           for bucket in ("common", "reverse_only")):
        raise ValueError(f"{key}: inconsistent bidirectional edge comparison")
    common = left_report["counts"]["common"]
    print(f"{key}: {matched_nodes:,} matched Nodes, {common:,} common edges", flush=True)
    for side in (left_report, right_report):
        counts = side["counts"]
        fraction = side["common_edge_fraction_of_total"]
        fraction_text = f"{fraction:.5%}" if fraction is not None else "n/a"
        print(f"{key} {side['snapshot']}: {counts['only']:,} edges exclusive within matched Nodes, "
              f"{counts['outside_common_node_domain']:,} with unmatched endpoints, "
              f"{counts['reverse_only']:,} present in reverse only, "
              f"{fraction_text} common across all {counts['total']:,} retained edges", flush=True)
    return {
        "matched_nodes": matched_nodes,
        "common_edges": common,
        "reverse_direction_pairs": left_report["counts"]["reverse_only"],
        "node_pairs_file": str(pairs_path),
        "left": left_report,
        "right": right_report,
    }


def compare(directories, output, input_sha256, sample_count=10):
    if not re.fullmatch(r"[0-9a-f]{64}", input_sha256):
        raise ValueError("expected a lowercase SHA-256 digest for the source FIRRTL")
    if not 0 <= sample_count <= 100:
        raise ValueError("sample count must be between 0 and 100")
    output = output.resolve()
    if output == ROOT / "ptmp" or not output.is_relative_to(ROOT / "ptmp"):
        raise ValueError("output must be in a dedicated directory under repository ptmp/")
    output.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(output, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(f"comparison is already running: {output}") from error
        return compare_locked(directories, output, input_sha256, sample_count)
    finally:
        os.close(descriptor)


def compare_locked(directories, output, input_sha256, sample_count):
    reserved = ("summary.json", "summary.json.pending", *COMPARISONS)
    if any((output / name).exists() for name in reserved):
        raise FileExistsError(f"comparison already exists or is partially published: {output}")
    with TemporaryDirectory(prefix="work-", dir=output) as temporary_directory:
        work = Path(temporary_directory)
        with closing(sqlite3.connect(work / "snapshots.sqlite")) as db:
            db.executescript("""PRAGMA foreign_keys=ON;
                PRAGMA journal_mode=OFF;
                PRAGMA temp_store=FILE;
                PRAGMA cache_size=-65536;
            """)
            snapshots = {key: load_snapshot(db, key, directories[key].resolve(), input_sha256)
                         for key in SNAPSHOTS}
            comparisons = {
                key: compare_pair(db, key, left, right, snapshots, sample_count, work)
                for key, (left, right) in COMPARISONS.items()
            }
        for key, pair in comparisons.items():
            (work / key).rename(output / key)
            pair["node_pairs_file"] = str(output / key / "node-pairs.tsv")
            for side in ("left", "right"):
                pair[side]["difference_file"] = str(output / key / f"{side}-only-edges.tsv")
    report = {
        "schema": REPORT_SCHEMA,
        "complete": True,
        "input_sha256": input_sha256,
        "match": "Join name_path_json segments with '.' and require exactly one Node per path on each side.",
        "edge_identity": "Ordered pair of producer and consumer Nodes. Native IDs are snapshot-local.",
        "reverse_direction": "The edge occurs on one side only and its reverse occurs on the other side only.",
        "snapshots": snapshots,
        "comparisons": comparisons,
    }
    temporary = output / "summary.json.pending"
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output / "summary.json")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in SNAPSHOTS:
        parser.add_argument("--" + key.replace("_", "-"), type=Path, required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample-count", type=int, default=10)
    args = parser.parse_args()
    compare({key: getattr(args, key) for key in SNAPSHOTS}, args.output,
            args.input_sha256, args.sample_count)


if __name__ == "__main__":
    main()
