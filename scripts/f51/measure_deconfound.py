"""Measure one F51 build with the F49 launch settings and assemble the P1 matrix."""

import argparse
import json
from os.path import relpath
from pathlib import Path
import re
from types import SimpleNamespace

from f48 import gate as shared
from inputs_check import verify
import sampling


EVENTS = (*shared.EVENTS, "ic_cache_fill_sys:u")
CASES = ("inline-on-guards-off", "inline-on-guards-on", "inline-off-guards-off", "inline-off-guards-on")


def read(path):
    return json.loads(path.read_text())


def save(path, value):
    pending = path.with_suffix(".pending")
    pending.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    pending.replace(path)


def count(args):
    args.round = args.round.resolve()
    evidence = shared.inside(args.evidence.absolute(), args.round)
    if not read(evidence / "correctness-comparison.json")["correctness_ok"]:
        raise ValueError("CoreMark did not match the frozen complete reference")
    if not (args.rtl / "rtl/SimTop.sv").is_file():
        raise ValueError(f"No prepared XiangShan RTL under {args.rtl}")
    binary = args.build / "emu/grhsim-compile/emu"
    paths = {"complete": binary}
    accepted_endpoint = sampling.reference_endpoint("complete")
    parameters = SimpleNamespace(root=shared.ROOT, output=evidence, cpu=args.cpu, rtl=args.rtl, grh=binary)
    run_name = f"1-{evidence.name}"
    counter_output = evidence / "base" / run_name
    if counter_output.exists():
        # Keep prior evidence intact and use a new ordinal on explicit retry.
        ordinal = max(int(path.name.split("-", 1)[0]) for path in counter_output.parent.iterdir()) + 1
    else:
        ordinal = 1
    counter_output = counter_output.parent / f"{ordinal}-{evidence.name}"
    with args.lock.open("rb") as lock:
        shared.lock_fd(lock.fileno())
        shared.quiet()
        verify(sampling.IDENTITY)
        checksums = sampling.hashes(paths)
        cpus = sampling.l3_cpus(args.cpu)
        with shared.private_executable(binary, args.round) as copy:
            file_stat = copy.stat()
            before = sampling.host_snapshot(cpus)
            try:
                row = shared.run_executable(
                    parameters, ordinal, "grh", "base", evidence.name, EVENTS,
                    copy, {}, True, expected_endpoint=accepted_endpoint,
                )
            finally:
                after = sampling.host_snapshot(cpus)
                if counter_output.is_dir():
                    save(counter_output / "host.json", sampling.host_evidence(cpus, before, after))
        if sampling.hashes(paths) != checksums:
            raise ValueError("Emulator changed during measurement")
    row.update({"binary_sha256": checksums["complete"], "cpu": args.cpu,
                "copy_device": file_stat.st_dev, "copy_inode": file_stat.st_ino,
                "raw": str(counter_output.relative_to(args.round))})
    save(evidence / "counters.json", row)


def elapsed_seconds(path):
    timing = re.search(r"Elapsed \(wall clock\) time \([^\n]*?\): ([\d:.]+)", path.read_text())
    if timing is None:
        raise ValueError(f"No elapsed wall time in {path}")
    seconds = 0
    for component in timing[1].split(":"):
        seconds = seconds * 60 + float(component)
    return round(seconds, 3)


def write_table(output, cases):
    lines = [
        "| 内联 | 两项 guard | 正确性 | 周期 G | 指令 G | 分支 G | 预测失败 G | L2 外取指填充 G | `.text` 字节 | 生成文件 | 编译秒 | 证据 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in cases:
        evidence = row["evidence"]
        links = []
        for key, label in (("correctness", "正确性"), ("perf_csv", "计数"), ("binary_sections", "ELF"),
                           ("generation", "发射"), ("compile_time", "编译")):
            if key in evidence:
                links.append(f"[{label}]({relpath(evidence[key], output)})")
        correctness = {True: "通过", False: "失败", None: "未测出"}[row["correctness_ok"]]
        counters = row["counters"]
        counts = [f"{counters[event] / 1e9:.3f}" if counters else "未测出" for event in EVENTS]
        static = [str(row[key]) if row[key] is not None else "未测出"
                  for key in ("text_bytes", "generated_files", "compile_seconds")]
        fields = ["开" if row["inline_supernodes"] else "关", "开" if row["guard_compute_batches"] else "关",
                  correctness, *counts, *static, " · ".join(links)]
        lines.append("| " + " | ".join(fields) + " |")
    (output / "deconfound-table.md").write_text("\n".join(lines) + "\n")


def summarize(args):
    args.round = args.round.resolve()
    args.output = shared.inside(args.output.absolute(), args.round)
    cases = []
    archive_identity = args.default.parent / "cleanup-sources/cleanup-after/model/generation-identity.json"
    package_identity = read(archive_identity)
    first_emission = args.round / "p1/inline-on-guards-on/generation-identity.json"
    current_identity = read(first_emission) if first_emission.exists() else None
    package_record = {
        "path": str(args.package),
        "archive_identity": str(archive_identity),
        "loaded_libraries_match_archive": None,
        "wolvrix_source_identity_matches_archive": None,
    }
    if current_identity is not None:
        def wolvrix_files(identity):
            return {name: digest for name, digest in identity["sources"]["files_sha256"].items()
                    if name.startswith("wolvrix/") and digest is not None}

        package_record.update({
            "head": current_identity["sources"]["repositories"]["wolvrix"],
            "loaded_libraries_match_archive": current_identity["loaded_libraries"] == package_identity["loaded_libraries"],
            "wolvrix_source_identity_matches_archive": wolvrix_files(current_identity) == wolvrix_files(package_identity),
            "source_files_compared": len(wolvrix_files(current_identity)),
            "generation_identity": str(first_emission),
            "loaded_libraries": current_identity["loaded_libraries"],
        })
    checkpoint_sha256 = None if current_identity is None else current_identity["inputs"]["checkpoint"]["sha256"]
    for index, name in enumerate(CASES):
        evidence = args.round / "p1" / name
        reused = index == 0
        build = args.default if reused else evidence
        build_evidence = args.default / "correctness" if reused else evidence
        row = {"case": name, "inline_supernodes": "inline-on" in name,
               "guard_compute_batches": name.endswith("guards-on"),
               "guard_write_arguments": name.endswith("guards-on"),
               "reused_f50_default": reused, "build": str(build),
               "generated_files": None, "text_bytes": None,
               "compile_seconds": None, "correctness_ok": None, "counters": None,
               "status": "pending", "evidence": {}}
        identity = build / "model/generation-identity.json"
        if identity.is_file():
            generation = read(identity)
            row["generated_files"] = len(generation["generated"]["files"])
            row["translation_units"] = sum(name.endswith(".cpp") for name in generation["generated"]["files"])
            row["evidence"]["generation"] = str(identity)
            row["status"] = "emitted"
            activation_stats = build / "model/activation-stats.json"
            row["guarded_compute_batches"] = read(activation_stats).get("guarded_compute_batches", 0)
            row["evidence"]["activation_stats"] = str(activation_stats)
        if not reused and (evidence / "generation-identity.json").is_file():
            source = read(evidence / "generation-identity.json")
            row["checkpoint_sha256"] = source["inputs"]["checkpoint"]["sha256"]
            row["evidence"]["checkpoint_identity"] = str(evidence / "generation-identity.json")
            if row["checkpoint_sha256"] != checkpoint_sha256:
                raise ValueError(f"{evidence}: checkpoint differs from the matrix")
        for kind, name_for_kind in (("emit_log", "reemit.make.log"), ("compile_log", "compile.make.log"),
                                    ("correctness_log", "correctness.make.log")):
            if (build_evidence / name_for_kind).is_file():
                row["evidence"][kind] = str(build_evidence / name_for_kind)
        section_file = build_evidence / "binary-sections.txt"
        time_file = build_evidence / "compile.time"
        if section_file.is_file() and time_file.is_file():
            row["text_bytes"] = int(re.search(r"^\.text\s+(\d+)", section_file.read_text(), re.M)[1])
            row["compile_seconds"] = elapsed_seconds(time_file)
            row["evidence"].update(binary_sections=str(section_file), compile_time=str(time_file))
            row["status"] = "compiled"
        comparison = evidence / "correctness-comparison.json"
        if comparison.is_file():
            verification = read(comparison)
            row["correctness_ok"] = verification["correctness_ok"]
            row["evidence"]["correctness"] = str(comparison)
            row["status"] = "verified" if row["correctness_ok"] else "correctness-failed"
        counters = evidence / "counters.json"
        if counters.is_file():
            run = read(counters)
            row["status"] = "measured"
            row["counters"] = run["counts"]
            row["cpu"] = run["cpu"]
            row["evidence"].update(counters=str(counters), perf_csv=str(args.round / run["raw"] / "perf.csv"))
        cases.append(row)
    matrix = {"schema": "wolvrix.f51.deconfound.v1", "cpu_events": EVENTS, "cases": cases,
              "checkpoint": str(args.default / "xiangshan_grhsim.json"), "checkpoint_sha256": checkpoint_sha256,
              "compiler_package": package_record,
              "generated_files_definition": "C/C++, header, JSON and Makefile files in generation identity, excluding the identity file"}
    if all(row["status"] == "measured" for row in cases):
        best = min(cases, key=lambda row: row["counters"]["cycles:u"])
        baseline = cases[0]["counters"]["cycles:u"]
        matrix["fewest_cycles"] = best["case"]
        matrix["fewest_cycles_change_pct_from_default"] = 100 * (best["counters"]["cycles:u"] / baseline - 1)
    save(args.output / "deconfound.json", matrix)
    write_table(args.output, cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    counter = commands.add_parser("count")
    for name in ("lock", "rtl", "round", "evidence", "build"):
        counter.add_argument(f"--{name}", type=Path, required=True)
    counter.add_argument("--cpu", type=int, required=True)
    summary = commands.add_parser("summarize")
    for name in ("round", "default", "package", "output"):
        summary.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    (count if args.command == "count" else summarize)(args)


if __name__ == "__main__":
    main()
