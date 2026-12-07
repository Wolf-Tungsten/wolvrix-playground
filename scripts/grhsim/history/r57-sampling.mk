SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
R57_SCRIPTS := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
R57_ROOT := $(abspath $(R57_SCRIPTS)/../../..)
R57_ROUNDS := $(R57_ROOT)/ptmp/firrtl-ingest/F54/rounds
R57_ROUND := $(R57_ROUNDS)/R57
R57_SAMPLES := $(R57_ROUND)/samples
R57_PYTHON ?= $(R57_ROOT)/.venv/bin/python
R57_MEASURE := $(R57_ROUNDS)/R38/measure.py
R57_EMU := $(R57_ROUNDS)/R56/attempt-1/emu/grhsim-compile/emu
R57_CAP := $(R57_ROOT)/scripts/run_resource_capped.py
R57_CAP_COMMAND = "$(R57_PYTHON)" "$(R57_CAP)" --memory-max-bytes 17179869184 --runtime-max-seconds 150

export PYTHONDONTWRITEBYTECODE := 1
export DEBUGINFOD_URLS :=
export LC_ALL := C
export TMPDIR := $(R57_ROUND)

# Reuse the frozen R38 control-FIFO window, clock alignment and IBS settings.
# Override its output directory and source so R38 and R56 stay read-only.
define R57_MEASURE_DRIVER
import csv
import fcntl
import json
import re
import runpy
import subprocess
import sys
from collections import Counter
from pathlib import Path
from datetime import datetime
path, round_path, source, action, *ordinals = sys.argv[1:]
round_dir = Path(round_path)
directory = round_dir / "samples"
namespace = runpy.run_path(path)
def note(message):
    print(message, flush=True)
    with (round_dir / "progress.md").open("a") as log:
        log.write(f"- {datetime.now():%H:%M:%S} {message}\n")
namespace["run_outer"].__globals__.update(SOURCES={"R56": Path(source)}, note=note)

def finish_reduction(sample):
    metadata = json.loads((sample / "metadata.json").read_text())
    resources = json.loads((sample / "resources.json").read_text())
    load = metadata["load"]
    if (resources["returncode"] or not resources["enforcement_verified"] or load["error"]
            or load["aslr_enabled"] is not False or load["stack_soft_kib"] != 8192):
        raise ValueError(f"sampling limits or launch settings did not match in {sample}")
    if "oom" in resources["cgroup_stop"]["cgroup"]["memory.events"]:
        if resources["cgroup_stop"]["cgroup"]["memory.events"]["oom"]:
            raise ValueError(f"OOM during recording in {sample}")
    control = (sample / "control-clock.tsv").read_text().splitlines()[1:]
    if [row.split("\t")[1:] for row in control] != [["enable", "b'ack'"], ["disable", "b'ack'"]]:
        raise ValueError(f"perf control did not acknowledge both window endpoints in {sample}")

    # Convert the runtime IP to an executable PT_LOAD file offset for provenance.py.
    # This retains the raw IP for the audit and uses the observed ASLR-off mapping.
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
                    raise ValueError(f"sample IP {address:#x} outside the observed executable mapping")
                row["dso"] = f'{metadata["copy"]}+{offset:#x}'
            counts[row["event"]] += 1
            periods[row["event"]] += int(row["period"])
            writer.writerow(row)
    if not all(counts[event] for event in ("instructions:u", "ibs_op/swfilt/u")):
        raise ValueError(f"no in-window samples for both requested events in {sample}")
    scratch.replace(raw)

    flags = Counter()
    lost = 0
    with subprocess.Popen(["perf", "report", "--stdio", "--ns", "-D", "-i", "perf.data"], cwd=sample,
                          stdout=subprocess.PIPE, text=True) as report:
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
        raise ValueError(f"lost records or no precise IP marks in {sample}")
    (sample / "sample-counts.json").write_text(json.dumps({"samples": counts, "period_sums": periods},
                                                         indent=2) + "\n")
    note(f"{sample.name} {dict(counts)}，无 perf 丢样记录")

if action == "record":
    directory.mkdir(exist_ok=True)
    with (round_dir / "workflow.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        statuses = []
        for ordinal in ordinals:
            sample = directory / f"R56-{ordinal}"
            statuses.append(namespace["run_outer"](sample, "R56", "profile"))
        sys.exit(1 if any(statuses) else 0)
elif action == "reduce":
    sample = directory / f"R56-{ordinals[0]}"
    namespace["reduce"](sample)
    finish_reduction(sample)
else:
    sys.exit(f"unknown action {action}")
endef
export R57_MEASURE_DRIVER

.PHONY: r57-record r57-reduce r57-verify
.NOTPARALLEL:
r57-record:
	@"$(R57_PYTHON)" -c "$$R57_MEASURE_DRIVER" "$(R57_MEASURE)" "$(R57_ROUND)" "$(R57_EMU)" record 1 2

r57-reduce:
	@for ordinal in 1 2; do \
	    cd "$(R57_SAMPLES)/R56-$$ordinal"; \
	    $(R57_CAP_COMMAND) --output reduction-resources.json -- \
	        "$(R57_PYTHON)" -c "$$R57_MEASURE_DRIVER" "$(R57_MEASURE)" "$(R57_ROUND)" "$(R57_EMU)" reduce "$$ordinal"; \
	done

r57-verify:
	@cd "$(R57_SAMPLES)" && PYTHONPATH="$(R57_ROOT)/scripts/f47" \
	    $(R57_CAP_COMMAND) --output verification-resources.json -- \
	    bash -c 'exec "$$@" > trace-verification.json' r57-trace \
	    "$(R57_PYTHON)" "$(R57_ROOT)/scripts/grhsim/verify_measurement_trace.py" "$(R57_SAMPLES)" \
	    --checkpoint 20000 > trace-verification.log
