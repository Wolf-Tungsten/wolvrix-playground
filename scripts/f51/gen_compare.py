"""Compare two complete FIRRTL-to-C++ generation runs."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


F50_JOURNAL = "xs_firrtl_stage_f50-complete-retry.jsonl"
CHECKPOINTS = ("xiangshan_flat_grh.json", "xiangshan_grhsim.json")
CPP_SUFFIXES = {".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inc"}
COMPILED_SUFFIXES = {".a", ".o", ".pch"}
LOCATION_BYTES = 512
BLOCK_BYTES = 4 * 1024 * 1024
CHECKPOINT_IDS = re.compile(
    rb'("(?:id|parent|rootPath|nextNodeId|ops|anchors)"\s*:\s*)'
    rb'(\d+|\[\s*\d+(?:\s*,\s*\d+)*\s*\])'
)
CPP_IDS = re.compile(rb"(?<=_v)[0-9]+\b|(?<=_op)[0-9]+\b")
PATH_ARGUMENTS = {
    "filelist", "read_args_file", "flat_grh_json", "grhsim_json",
    "roundtrip_json", "sources_manifest", "emit_cpp_dir",
}


def line_context(stream, offset):
    start = max(0, offset - LOCATION_BYTES)
    stream.seek(start)
    before = stream.read(offset - start)
    after = stream.readline(LOCATION_BYTES)
    line = before.rsplit(b"\n", 1)[-1] + after
    following = stream.read(LOCATION_BYTES).splitlines() if after.endswith(b"\n") else []
    return line.rstrip(b"\r\n"), following


def difference_type(reference, candidate, reference_following, candidate_following, checkpoint):
    # A two-way match in the local window demonstrates a change in line order.
    if reference and candidate and reference in candidate_following and candidate in reference_following:
        return "order"
    if checkpoint:
        def normalize_ids(line):
            return CHECKPOINT_IDS.sub(
                lambda match: match[1] + re.sub(rb"\d+", b"#", match[2]), line
            )
    else:
        def normalize_ids(line):
            return CPP_IDS.sub(b"#", line)
    if reference != candidate and normalize_ids(reference) == normalize_ids(candidate):
        return "numbering"
    return "content"


def first_difference(reference, candidate, *, checkpoint=False, locate=True):
    """Compare actual bytes, retaining bounded context even for large checkpoints."""
    offset, line_number, last_newline = 0, 1, -1
    with reference.open("rb") as old, candidate.open("rb") as new:
        while True:
            left, right = old.read(BLOCK_BYTES), new.read(BLOCK_BYTES)
            if left != right:
                break
            if not left:
                return None
            if locate:
                line_number += left.count(b"\n")
                newline = left.rfind(b"\n")
                if newline >= 0:
                    last_newline = offset + newline
            offset += len(left)

        if not locate:
            return True

        # Find the first unequal byte using comparisons of matching prefixes.
        lower, upper = 0, min(len(left), len(right))
        while lower < upper:
            middle = (lower + upper + 1) // 2
            if left[:middle] == right[:middle]:
                lower = middle
            else:
                upper = middle - 1
        prefix = left[:lower]
        line_number += prefix.count(b"\n")
        newline = prefix.rfind(b"\n")
        if newline >= 0:
            last_newline = offset + newline
        offset += lower
        old_line, old_following = line_context(old, offset)
        new_line, new_following = line_context(new, offset)
        return {
            "byte_offset": offset,
            "line": line_number,
            "byte_column": offset - last_newline,
            "reference_excerpt": old_line.decode("utf-8", errors="replace"),
            "candidate_excerpt": new_line.decode("utf-8", errors="replace"),
            "reference_eof": lower == len(left),
            "candidate_eof": lower == len(right),
            "classification": difference_type(
                old_line, new_line, old_following, new_following, checkpoint
            ),
        }


def model_files(directory):
    if not (directory / "manifest.json").is_file():
        raise ValueError(f"{directory}: missing emitted manifest.json")
    return {
        path.relative_to(directory)
        for path in directory.rglob("*")
        if path.is_file() and path.name != "generation-identity.json"
        and path.suffix not in COMPILED_SUFFIXES
    }


def compare_models(reference, candidate):
    reference_files, candidate_files = model_files(reference), model_files(candidate)
    common = sorted(reference_files & candidate_files)
    if not any(path.suffix in CPP_SUFFIXES for path in reference_files | candidate_files):
        raise ValueError("Both model roots lack emitted C++ files")
    changed = {}
    first_cpp = None
    for path in common:
        cpp = path.suffix in CPP_SUFFIXES
        detail = first_difference(
            reference / path, candidate / path,
            locate=(first_cpp is None if cpp else not changed),
        )
        if detail is not None:
            changed[path] = detail
            if cpp and first_cpp is None:
                first_cpp = detail

    def summarize(files):
        added = (candidate_files - reference_files) & files
        removed = (reference_files - candidate_files) & files
        modified = changed.keys() & files
        different = added | removed | modified
        first = None
        if different:
            path = min(different)
            if path in added or path in removed:
                first = {"path": str(path), "classification": "added" if path in added else "removed"}
            else:
                first = {"path": str(path), **changed[path]}
        return {
            "identical": not different,
            "files_compared": len((reference_files & candidate_files) & files),
            "added": sorted(map(str, added)),
            "removed": sorted(map(str, removed)),
            "changed": sorted(map(str, modified)),
            "first_difference": first,
        }

    all_files = reference_files | candidate_files
    result = summarize(all_files)
    result["cpp"] = summarize({path for path in all_files if path.suffix in CPP_SUFFIXES})
    return result


def compare_checkpoints(reference, candidate):
    comparisons = {}
    for name in CHECKPOINTS:
        old, new = reference / name, candidate / name
        old_size = old.stat().st_size if old.is_file() else None
        new_size = new.stat().st_size if new.is_file() else None
        if old_size is None or new_size is None:
            detail = None
            identical = None
        else:
            detail = first_difference(old, new, checkpoint=True)
            identical = detail is None
        comparisons[name] = {
            "identical": identical,
            "reference_bytes": old_size,
            "candidate_bytes": new_size,
            "first_difference": detail,
        }
    return comparisons


def run_stats(directory, *, historical=False):
    journal = directory / (F50_JOURNAL if historical else "stages.jsonl")
    with journal.open() as stream:
        records = [json.loads(line) for line in stream]
    starts = {}
    stages = {}
    occurrences = Counter()
    run_exit = None
    for record in records:
        stage, event = record["stage"], record["event"]
        if record["scope"] == "run" and stage == "xs-firrtl-grhsim" and event == "exit":
            run_exit = record
        if record["scope"] != "pipeline":
            continue
        if event == "start":
            if stage in starts:
                raise ValueError(f"{journal}: repeated start of {stage}")
            starts[stage] = record["time"]
        elif event == "done":
            occurrences[stage] += 1
            if stage not in starts:
                raise ValueError(f"{journal}: missing start of {stage}")
            stages[(stage, occurrences[stage])] = {
                "start": starts.pop(stage), "end": record["time"], "elapsed_s": record["elapsed_s"]
            }
    if (starts or ("ingest-firrtl", 1) not in stages or ("emit-grhsim-cpp", 1) not in stages
            or run_exit is None or run_exit["exit_status"] != 0):
        raise ValueError(f"{journal}: generation did not complete successfully")
    summary = {} if historical else json.loads((directory / "gen-summary.json").read_text())
    totals = {
        "stage_sum_s": sum(row["elapsed_s"] for row in stages.values()),
        "ingest_through_emit_s": (
            stages[("emit-grhsim-cpp", 1)]["end"] - stages[("ingest-firrtl", 1)]["start"]
        ),
        "wall_s": run_exit["elapsed_s"],
        "peak_rss_kib": summary.get("peak_rss_kib"),
    }
    return stages, totals


def change(reference, candidate):
    delta = candidate - reference if reference is not None and candidate is not None else None
    return {
        "reference": reference,
        "candidate": candidate,
        "delta": delta,
        "delta_pct": 100 * delta / reference if delta is not None and reference else None,
    }


def compare_timings(reference, candidate, *, historical):
    old, old_totals = run_stats(reference, historical=historical)
    new, new_totals = run_stats(candidate)
    stages = [
        {
            "stage": key[0],
            "occurrence": key[1],
            **change(old.get(key, {}).get("elapsed_s"), new.get(key, {}).get("elapsed_s")),
        }
        for key in dict.fromkeys((*new, *old))
    ]
    totals = {key: change(value, new_totals[key]) for key, value in old_totals.items()}
    totals["wall_s"]["basis"] = "xs-firrtl-grhsim run journal, start through exit"
    return stages, totals


def compare_provenance(reference, candidate):
    old, new = (root / "model" / "generation-identity.json" for root in (reference, candidate))
    if not (old.is_file() and new.is_file()):
        return {}
    old, new = (json.loads(path.read_text()) for path in (old, new))
    inputs = {}
    for name in sorted(old["inputs"].keys() | new["inputs"].keys()):
        before, after = (record["inputs"].get(name, {}).get("sha256") for record in (old, new))
        inputs[name] = {"identical": bool(before and before == after), "reference": before, "candidate": after}
    old_args, new_args = (identity["configuration"]["arguments"] for identity in (old, new))
    different_args = {
        key: {"reference": old_args.get(key), "candidate": new_args.get(key)}
        for key in sorted(old_args.keys() | new_args.keys())
        if key not in PATH_ARGUMENTS and (key not in old_args or key not in new_args or old_args[key] != new_args[key])
    }
    return {
        "inputs": inputs,
        "flow_options_identical": old["configuration"]["flow"] == new["configuration"]["flow"],
        "emit_options_identical": old["emit"] == new["emit"],
        "different_arguments": different_args,
        "removed_arguments": sorted(old_args.keys() - new_args.keys()),
        "added_arguments": sorted(new_args.keys() - old_args.keys()),
        "reference_repositories": old["sources"]["repositories"],
        "candidate_repositories": new["sources"]["repositories"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--f50", action="store_true", help="read the historical F50 stage journal")
    parser.add_argument("--checkpoints", action="store_true")
    args = parser.parse_args()
    reference, candidate = args.reference.resolve(), args.candidate.resolve()
    if reference == candidate:
        parser.error("reference and candidate must be different generation directories")
    stages, totals = compare_timings(reference, candidate, historical=args.f50)
    model = compare_models(reference / "model", candidate / "model")
    report = {
        "reference": str(reference),
        "candidate": str(candidate),
        "identical": model["identical"],
        "model": model,
        "stages": stages,
        "totals": totals,
        "provenance": compare_provenance(reference, candidate),
    }
    if args.checkpoints:
        report["checkpoints"] = compare_checkpoints(reference, candidate)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(report, stream, indent=2)
            stream.write("\n")
            stream.close()
            temporary.replace(args.output)
        finally:
            temporary.unlink(missing_ok=True)
    print(f"{args.output}: emitted files identical={model['identical']}, C++ identical={model['cpp']['identical']}")


if __name__ == "__main__":
    main()
