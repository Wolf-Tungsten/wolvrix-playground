"""Record the R58 line-table ELF with the frozen R57 sampling settings."""

import argparse
from collections import Counter
import csv
from datetime import datetime
import json
from pathlib import Path
import re
import runpy
import subprocess


def finish_reduction(sample):
    metadata = json.loads((sample / "metadata.json").read_text())
    resources = json.loads((sample / "resources.json").read_text())
    stop = resources["cgroup_stop"]["cgroup"]
    load = metadata["load"]
    if (resources["returncode"] or not resources["enforcement_verified"] or load["error"]
            or load["aslr_enabled"] is not False or load["stack_soft_kib"] != 8192
            or stop["memory.events"]["oom"] or stop["memory.swap.max"] != 0):
        raise ValueError(f"Launch or resource checks failed in {sample}")
    control = (sample / "control-clock.tsv").read_text().splitlines()[1:]
    if [row.split("\t")[1:] for row in control] != [["enable", "b'ack'"], ["disable", "b'ack'"]]:
        raise ValueError(f"Missing perf control acknowledgement in {sample}")

    # Retain the runtime IP and annotate main-ELF samples with their file offset.
    mappings = []
    for region in load["text_mappings"]:
        addresses, permissions, offset, *_ = region["mapping"].split()
        if "x" in permissions:
            start, end = (int(value, 16) for value in addresses.split("-"))
            mappings.append((start, end, int(offset, 16)))
    counts = Counter()
    periods = Counter()
    raw = sample / "samples.tsv"
    scratch = sample / "samples-offsets.tsv"
    with raw.open(newline="") as stream, scratch.open("w", newline="") as target:
        reader = csv.DictReader(stream, delimiter="\t")
        writer = csv.DictWriter(target, fieldnames=reader.fieldnames, delimiter="\t")
        writer.writeheader()
        for row in reader:
            if row["dso"] in (metadata["copy"], "./emu"):
                address = int(row["ip"], 16)
                offset = next((address - start + base for start, end, base in mappings
                               if start <= address < end), None)
                if offset is None:
                    raise ValueError(f"Sample IP {address:#x} outside executable mapping")
                row["dso"] = f'{metadata["copy"]}+{offset:#x}'
            counts[row["event"]] += 1
            periods[row["event"]] += int(row["period"])
            writer.writerow(row)
    if not all(counts[event] for event in ("instructions:u", "ibs_op/swfilt/u")):
        raise ValueError(f"Missing in-window events in {sample}")
    scratch.replace(raw)

    flags = Counter()
    lost = 0
    with subprocess.Popen(["perf", "report", "--stdio", "--ns", "-D", "-i", "perf.data"],
                          cwd=sample, stdout=subprocess.PIPE, text=True) as report:
        for line in report.stdout:
            if match := re.search(r"PERF_RECORD_SAMPLE\(IP, (0x[0-9a-f]+)\)", line):
                flags[match[1]] += 1
            elif "PERF_RECORD_LOST" in line:
                lost += 1
        if report.wait():
            raise ValueError(f"perf record audit failed in {sample}")
    (sample / "ip-flags.txt").write_text("".join(f"{flag} {count}\n" for flag, count in flags.items())
                                        + f"lost records {lost}\n")
    if lost or not any(int(flag, 16) & 0x4000 for flag in flags):
        raise ValueError(f"Lost records or no precise IP marks in {sample}")
    (sample / "sample-counts.json").write_text(json.dumps({"samples": counts, "period_sums": periods},
                                                         indent=2) + "\n")
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round_dir", type=Path)
    parser.add_argument("elf", type=Path)
    parser.add_argument("action", choices=("record", "reduce"))
    parser.add_argument("ordinal", nargs="?", choices=("1", "2"))
    args = parser.parse_args()
    round_dir = args.round_dir
    directory = round_dir / "samples"
    measure = runpy.run_path(str(round_dir.parent / "R38/measure.py"))

    def note(message):
        print(message, flush=True)
        with (round_dir / "progress.md").open("a") as log:
            log.write(f"- {datetime.now():%H:%M:%S} {message}\n")

    # The R38 GSIM label verifies the frozen whole-file hash. R58 uses the
    # independently checked ELF with DWARF and retains the frozen input checks.
    measure["run_outer"].__globals__.update(SOURCES={"GSIM-lines": args.elf}, note=note)
    if args.action == "record":
        compared = (round_dir / "text.log").read_text().splitlines()
        expected = next(line.split()[0] for line in compared if line.endswith(f"  {args.elf}"))
        directory.mkdir(exist_ok=True)
        failed = False
        for ordinal in (1, 2):
            sample = directory / f"GSIM-{ordinal}"
            status = measure["run_outer"](sample, "GSIM-lines", "profile")
            metadata_path = sample / "metadata.json"
            metadata = json.loads(metadata_path.read_text())
            if metadata["sha256"] != expected:
                raise ValueError(f"Sample ELF differs from the compared ELF in {sample}")
            metadata["label"] = "GSIM"
            measure["save_json"](metadata_path, metadata)
            failed |= status != 0
        return int(failed)
    if args.ordinal is None:
        parser.error("reduce requires a sample ordinal")
    sample = directory / f"GSIM-{args.ordinal}"
    measure["reduce"](sample)
    note(f"{sample.name} {finish_reduction(sample)}，无 perf 丢样记录")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
