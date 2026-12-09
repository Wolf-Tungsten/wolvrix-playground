#!/usr/bin/env python3
"""Run the staged GRHSIM pipeline through partition statistics only."""

import argparse
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil

from grhsim import partition, simplify
from wolvrix_xs_grhsim import read_source_manifest


CONFIGS = {
    "noguide": (None, False),
    "profile": (None, True),
    "predefined-p26off": ("predefined", False),
    "predefined-p26on": ("predefined", True),
}


def input_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def publish_structure(args):
    work = args.work_dir.resolve()
    output = args.output_dir.resolve()
    raw = work / "raw"
    output.mkdir(parents=True, exist_ok=True)
    structure = json.loads((raw / "structure.json").read_text(encoding="utf-8"))
    timing = json.loads((work / "partition/timing.json").read_text(encoding="utf-8"))
    structure.update(input=str(args.input.resolve()),
                     input_sha256=(work / "input.sha256").read_text(encoding="ascii").strip(),
                     top=timing["top"], config=args.config,
                     simplify_checkpoint=str(args.simplify_checkpoint.resolve()) if args.simplify_checkpoint else None,
                     signature_prefix=str(args.signature_prefix.resolve()) if args.config == "profile" else None,
                     command_line=(work / "command.txt").read_text(encoding="utf-8").strip())
    wall, rss = (work / "time.tsv").read_text(encoding="ascii").strip().split()
    structure["timing"] = {"wall_seconds": float(wall), "max_rss_kib": int(rss)}
    scope = work / "cgroup.after.tsv"
    if scope.is_file():
        for name, value, *rest in (line.split("\t") for line in scope.read_text().splitlines()):
            if name == "memory.peak":
                structure["timing"]["cgroup_memory_peak_bytes"] = int(value)
    phases = []
    with (raw / "phases.tsv").open(encoding="utf-8", newline="") as stream:
        for phase, count in csv.reader(stream, delimiter="\t"):
            phases.append({"phase": phase, "supernodes": int(count)})
    phases.append({"phase": "verify", "supernodes": timing["model"]["node_count"]})
    phases.append({"phase": "stats", "supernodes": structure["sn"]["main"]})
    structure["phases"] = phases
    structure["timing"]["partition_pipeline"] = timing["pipeline"]
    if not args.simplify_checkpoint:
        simplify_timing = json.loads((work / "simplify/timing.json").read_text(encoding="utf-8"))
        structure["timing"]["simplify_pipeline"] = simplify_timing["pipeline"]
    # The JSON is the last file published so readers see a complete capture.
    members = output / f"members-{args.config}.tsv.gz"
    temporary = members.with_suffix(".pending.gz")
    with (raw / "members.tsv").open("rb") as source, gzip.open(temporary, "wb", compresslevel=3) as target:
        shutil.copyfileobj(source, target, length=1024 * 1024)
    temporary.replace(members)
    modules = output / f"modules-{args.config}.tsv"
    temporary_modules = modules.with_suffix(".pending.tsv")
    shutil.copyfile(raw / "modules.tsv", temporary_modules)
    temporary_modules.replace(modules)
    simplify.write_json(output / f"structure-{args.config}.json", structure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--top", required=True)
    parser.add_argument("--threads", type=int, default=16)
    parser.add_argument("--capacity", type=int, default=192)
    parser.add_argument("--partition-mode", choices=partition.PARTITION_MODES, default="legacy")
    parser.add_argument("--config", choices=CONFIGS, required=True)
    parser.add_argument("--signature-prefix", type=Path)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--simplify-checkpoint", type=Path)
    parser.add_argument("--save-simplify-checkpoint", action="store_true")
    parser.add_argument("--save-partition-checkpoint", action="store_true")
    parser.add_argument("--exact-wake-sources", action="store_true")
    parser.add_argument("--without-structure", action="store_true")
    parser.add_argument("--retained-instance", default="")
    parser.add_argument("--prefix-depth", type=int, default=4)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()

    if args.publish:
        publish_structure(args)
        return 0

    args.input = args.input.resolve()
    args.work_dir = args.work_dir.resolve()
    args.output_dir = args.output_dir.resolve()
    args.work_dir.mkdir(parents=True, exist_ok=True)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    input_sha = input_digest(args.input)
    if args.expected_sha256 and input_sha != args.expected_sha256:
        raise ValueError(f"Unexpected SHA-256 for {args.input}: {input_sha}")
    (args.work_dir / "input.sha256").write_text(input_sha + "\n", encoding="ascii")

    guide_source, same_activity = CONFIGS[args.config]
    os.environ.pop("GRHSIM_GUIDE_SAMPLE_PREFIX", None)
    os.environ.pop("GRHSIM_GUIDE_SOURCE", None)
    if guide_source:
        os.environ["GRHSIM_GUIDE_SOURCE"] = guide_source
    os.environ["GRHSIM_PARTITION_SAME_ACTIVITY"] = "1" if same_activity else "0"
    os.environ["GRHSIM_PARTITION_SPLIT_ACTIVITY"] = "0"
    os.environ["GRHSIM_EVENT_SAMPLE"] = "0"
    if args.config == "profile":
        if args.signature_prefix is None:
            parser.error("profile requires --signature-prefix")
        prefix = args.signature_prefix.resolve()
        for suffix in (".signatures.bin", ".need.signatures.bin", ".tru.signatures.bin", ".size.tsv"):
            if not Path(str(prefix) + suffix).is_file():
                raise ValueError(f"Missing guide signature input: {prefix}{suffix}")
        os.environ["GRHSIM_GUIDE_SAMPLE_PREFIX"] = str(prefix)

    source = args.input
    frontend = None
    ingest_threads = 1
    if args.manifest is not None:
        source = args.manifest.resolve()
        request = read_source_manifest(source, args.top)
        if not any(item["language"] == "firrtl" and Path(item["path"]) == args.input
                   for item in request["sources"]):
            raise ValueError(f"Manifest {source} does not contain {args.input}")
        ingest_threads = request.get("firrtl_options", {}).get("lower_threads", 1)

        def frontend(session, top):
            session.read_sources(**request, out_design=simplify.DESIGN)

    options = dict(capacity=args.capacity, partition_mode=args.partition_mode, same_activity=same_activity,
                   exact_wake_sources=args.exact_wake_sources, split_activity=False,
                   checkpoint=args.save_partition_checkpoint)
    stats_args = []
    os.environ.pop("WOLVRIX_GRHSIM_STRUCTURE_PHASES", None)
    if not args.without_structure:
        raw = args.work_dir / "raw"
        raw.mkdir(exist_ok=True)
        phases = raw / "phases.tsv"
        phases.write_text("", encoding="utf-8")
        os.environ["WOLVRIX_GRHSIM_STRUCTURE_PHASES"] = str(phases)
        stats_args.extend((f"-structure-output={raw}", f"-structure-depth={args.prefix_depth}"))
        if args.retained_instance:
            stats_args.append(f"-structure-retained-instance={args.retained_instance}")
    options["stats_args"] = stats_args

    if args.simplify_checkpoint:
        result = partition.run_partition(args.simplify_checkpoint.resolve(), args.top,
                                         args.work_dir / "partition", args.threads, **options)
    else:
        with simplify.wolvrix.Session() as session:
            first = simplify.run_simplify(source, args.top, args.work_dir / "simplify", args.threads,
                                         frontend=frontend, ingest_threads=ingest_threads,
                                         project_two_state=True, session=session,
                                         checkpoint=args.save_simplify_checkpoint)
            result = partition.run_partition(source, first["top"], args.work_dir / "partition",
                                             args.threads, session=session, **options)
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
