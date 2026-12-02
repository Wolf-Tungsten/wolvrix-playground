"""Compare complete SuperNode member lists by their FIRRTL trace names."""

import argparse
from array import array
from collections import Counter
from contextlib import ExitStack
from itertools import chain
import json
from pathlib import Path

from compare_f38_partition_traces import ABSENT, STAGES, Trace, fields, get, ids, put, validate_inputs


def name_ids(trace, ranks):
    names = array("i")
    for name, node in trace.names.items():
        if name not in ranks:
            continue
        rank = ranks[name]
        for member in trace.duplicate_names.get(name, (node,)):
            if get(names, member) != ABSENT:
                raise ValueError(f"{trace.path}: more than one name for Node {member}")
            put(names, member, rank)
    trace.names.clear()
    trace.duplicate_names.clear()
    return names


def snapshots(trace, names):
    stage = None
    total = multi = ordinal = 0
    signatures = Counter()
    for line in chain((trace.next_line,), trace.stream):
        if not line.startswith(b"super\t"):
            continue
        _, current, position, group, _, members = fields(line, 5)
        if current not in STAGES:
            continue
        if current != stage:
            if stage is not None:
                yield stage, total, multi, signatures
            expected = 0 if stage is None else STAGES.index(stage) + 1
            if STAGES.index(current) != expected:
                raise ValueError(f"{trace.path}: unexpected snapshot {current.decode()}")
            stage = current
            total = multi = ordinal = 0
            signatures = Counter()
        if int(position) != ordinal:
            raise ValueError(f"{trace.path}: unexpected SuperNode ordinal at {stage.decode()}")
        ordinal += 1
        if trace.reset_groups and int(group) in trace.reset_groups:
            continue
        total += 1
        if b"," in members:
            multi += 1
            ranks = tuple(sorted(get(names, node) for node in ids(members)))
            if ranks[0] != ABSENT:
                signatures[ranks] += 1
        else:
            rank = get(names, int(members))
            if rank != ABSENT:
                signatures[rank] += 1
    if stage != STAGES[-1]:
        raise ValueError(f"{trace.path}: missing final membership snapshot")
    yield stage, total, multi, signatures


def alignment(gsim, grh):
    stage, gsim_total, gsim_multi, gsim_signatures = gsim
    grh_stage, grh_total, grh_multi, grh_signatures = grh
    if stage != grh_stage:
        raise ValueError("Membership snapshot stages differ")
    shared = shared_multi = 0
    for signature, count in grh_signatures.items():
        matched = min(count, gsim_signatures.get(signature, 0))
        shared += matched
        if isinstance(signature, tuple):
            shared_multi += matched
    return {
        "gsim_supernodes": gsim_total,
        "grh_supernodes": grh_total,
        "aligned_supernodes": shared,
        "grh_alignment": shared / grh_total if grh_total else None,
        "gsim_alignment": shared / gsim_total if gsim_total else None,
        "gsim_multimember_supernodes": gsim_multi,
        "grh_multimember_supernodes": grh_multi,
        "aligned_multimember_supernodes": shared_multi,
        "grh_multimember_alignment": shared_multi / grh_multi if grh_multi else None,
        "gsim_multimember_alignment": shared_multi / gsim_multi if gsim_multi else None,
    }


def compare(gsim_path, grh_paths):
    with ExitStack() as stack:
        gsim = Trace(stack.enter_context(gsim_path.open("rb")), "gsim")
        ranks = {name: index for index, name in enumerate(sorted(gsim.names))}
        gsim_snapshots = snapshots(gsim, name_ids(gsim, ranks))
        streams = []
        comparisons = {}
        for label, path in grh_paths.items():
            grh = Trace(stack.enter_context(path.open("rb")), "wolvrix")
            validate_inputs(grh, gsim, path.with_name("wolvrix-input.json"))
            streams.append(snapshots(grh, name_ids(grh, ranks)))
            comparisons[label] = {
                "trace": str(path),
                "revision": grh.revision,
                "dedicated_reset_groups": len(grh.reset_groups),
                "stages": {},
            }
        del ranks
        for gsim_stage, *grh_stages in zip(gsim_snapshots, *streams, strict=True):
            stage = gsim_stage[0].decode()
            for summary, grh_stage in zip(comparisons.values(), grh_stages, strict=True):
                summary["stages"][stage] = alignment(gsim_stage, grh_stage)
    return {
        "input_sha256": gsim.config[1].decode(),
        "partition_configuration": [field.decode() for field in gsim.config],
        "gsim_trace": str(gsim_path),
        "gsim_revision": gsim.revision,
        **comparisons,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--gsim", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    paths = {"baseline": args.baseline}
    if args.candidate is not None:
        paths["candidate"] = args.candidate
    report = compare(args.gsim, paths)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
