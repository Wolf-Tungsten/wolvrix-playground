"""Sample staged translation units and summarize the isolated XiangShan build."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess


def write_json(path, payload):
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def prepare(model, output):
    model = model.resolve(strict=True)
    units = sorted(model.glob("*.cpp"), key=lambda source: (source.stat().st_size, source.name))
    if not units:
        raise ValueError(f"No generated C++ sources in {model}")

    groups = {}
    for unit in units:
        category = re.sub(r"\d+$", "", unit.stem)
        groups.setdefault(category, []).append(unit)

    samples = []
    for group in groups.values():
        bucket_count = min(len(group), 8 if re.search(r"_tu\d+$", group[0].stem) else 3)
        for bucket in range(bucket_count):
            start = bucket * len(group) // bucket_count
            end = (bucket + 1) * len(group) // bucket_count
            unit = group[(start + end - 1) // 2]
            samples.append({"source": unit.name, "bytes": unit.stat().st_size, "weight": end - start})
        largest = group[-1]
        if not any(sample["source"] == largest.name for sample in samples):
            samples.append({"source": largest.name, "bytes": largest.stat().st_size, "weight": 0})

    inputs = [model / "Makefile", *sorted(model.glob("*.hpp")), *(model / item["source"] for item in samples)]
    targets = [str(Path(item["source"]).with_suffix(".o")) for item in samples]
    for mode in ("plain", "pch"):
        sample_dir = output / mode
        sample_dir.mkdir(parents=True, exist_ok=True)
        # Symlinks provide the same source bytes and fresh object directories.
        for source in inputs:
            dest = sample_dir / source.name
            if not dest.is_symlink():
                dest.symlink_to(source)
            elif dest.readlink() != source:
                dest.unlink()
                dest.symlink_to(source)
        (sample_dir / "targets.txt").write_text("\n".join(targets) + "\n", encoding="utf-8")
        (sample_dir / "status").unlink(missing_ok=True)
    write_json(output / "sample-plan.json", {"model": str(model), "total_units": len(units), "samples": samples})


def command_times(path):
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        columns = line.split("|", maxsplit=5)
        if len(columns) != 6:
            continue
        wall, user, system, rss, status, command = columns
        arguments = shlex.split(command)
        output = arguments[arguments.index("-o") + 1]
        records.append({
            "output": output,
            "wall_seconds": float(wall),
            "cpu_seconds": float(user) + float(system),
            "peak_rss_kib": int(rss),
            "status": int(status),
        })
    return records


def overall_time(path):
    if not path.exists():
        return {}
    data = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if ": " in line:
            key, value = line.strip().rsplit(": ", 1)
            data[key] = value
    wall = 0.0
    elapsed = data.get("Elapsed (wall clock) time (h:mm:ss or m:ss)")
    if elapsed is None:
        return {}
    for component in elapsed.split(":"):
        wall = wall * 60 + float(component)
    return {
        "wall_seconds": round(wall, 2),
        "user_seconds": float(data["User time (seconds)"]),
        "system_seconds": float(data["System time (seconds)"]),
        "max_child_rss_kib": int(data["Maximum resident set size (kbytes)"]),
    }


def sample_summary(output, sample_jobs, build_jobs):
    plan = json.loads((output / "sample-plan.json").read_text(encoding="utf-8"))
    modes = {}
    for mode in ("plain", "pch"):
        sample_dir = output / mode
        status_path = sample_dir / "status"
        if not status_path.exists():
            continue
        status = int(status_path.read_text(encoding="utf-8"))
        times = command_times(sample_dir / "commands.time")
        compile_times = {Path(row["output"]).stem: row for row in times if row["output"].endswith(".o")}
        pch = next((row for row in times if row["output"].endswith(".pch.tmp")), None)
        summary = {
            "status": status,
            "commands": times,
            **overall_time(sample_dir / "compile.time"),
        }
        if status == 0:
            cpu = sum(
                item["weight"] * compile_times[Path(item["source"]).stem]["cpu_seconds"]
                for item in plan["samples"]
            )
            max_wall = max(row["wall_seconds"] for row in compile_times.values())
            max_rss = max(row["peak_rss_kib"] for row in compile_times.values())
            # Budget 75% compiler occupancy, one tail TU, and archive/link time.
            pch_seconds = pch["wall_seconds"] if pch else 0
            summary.update({
                "projected_model_tu_cpu_seconds": round(cpu, 2),
                "projected_wall_seconds": round(cpu / (build_jobs * 0.75) + max_wall + 45 + pch_seconds, 2),
                "projected_compile_rss_kib_upper_using_sample": max_rss * build_jobs,
            })
        modes[mode] = summary
    results = {"sample_jobs": sample_jobs, "projected_build_jobs": build_jobs, "modes": modes}
    write_json(output / "sample-summary.json", results)
    for mode, stats in modes.items():
        print(f"{mode}: exit {stats['status']}, sampled wall {stats['wall_seconds']} s, "
              f"projected full wall {stats.get('projected_wall_seconds', 'unavailable')} s")


def build_summary(output, executable, jobs, pch):
    status = int((output / "status").read_text(encoding="utf-8"))
    times = command_times(output / "commands.time")
    tu_times = [row for row in times if row["output"].endswith(".o")]
    resources = json.loads((output / "resources.json").read_text(encoding="utf-8"))
    summary = {
        "status": status,
        "jobs": jobs,
        "pch": pch,
        **overall_time(output / "compile.time"),
        "cgroup_memory_peak_bytes": resources.get("memory_peak_bytes"),
        "cgroup_result": resources.get("result"),
        "cgroup_enforcement_verified": resources.get("enforcement_verified"),
        "commands": len(times),
        "compiled_translation_units": len(tu_times),
        "slowest_translation_units": sorted(tu_times, key=lambda row: -row["wall_seconds"])[:10],
    }
    if status == 0:
        sections = subprocess.check_output(["size", "-A", str(executable)], text=True)
        (output / "binary.sections").write_text(sections, encoding="utf-8")
        text_bytes = int(next(line.split()[1] for line in sections.splitlines() if line.startswith(".text ")))
        with executable.open("rb") as binary:
            digest = hashlib.file_digest(binary, "sha256").hexdigest()
        summary["executable"] = {
            "path": str(executable),
            "bytes": executable.stat().st_size,
            "text_bytes": text_bytes,
            "sha256": digest,
        }
        (output / "binary.sha256").write_text(f"{digest}  {executable}\n", encoding="utf-8")
    write_json(output / "build-summary.json", summary)
    print(f"Full build exit {status}, wall {summary.get('wall_seconds', 'unavailable')} s, compiled {len(tu_times)} TUs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    plan = actions.add_parser("prepare")
    plan.add_argument("model", type=Path)
    plan.add_argument("output", type=Path)
    sample = actions.add_parser("sample-summary")
    sample.add_argument("output", type=Path)
    sample.add_argument("sample_jobs", type=int)
    sample.add_argument("build_jobs", type=int)
    build = actions.add_parser("build-summary")
    build.add_argument("output", type=Path)
    build.add_argument("executable", type=Path)
    build.add_argument("jobs", type=int)
    build.add_argument("pch", type=int, choices=(0, 1))
    args = vars(parser.parse_args())
    action = args.pop("action")
    {"prepare": prepare, "sample-summary": sample_summary, "build-summary": build_summary}[action](**args)


if __name__ == "__main__":
    main()
