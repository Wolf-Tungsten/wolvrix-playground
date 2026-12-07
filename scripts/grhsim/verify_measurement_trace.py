"""Compare short F54 measurement traces at a host-cycle checkpoint."""

import argparse
from functools import cache
import json
from pathlib import Path
import re

from coremark_trace import TRACE, Trace, first_mismatch, read_run


ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "ptmp/firrtl-ingest"
EVENT_REFERENCE = RUNS / "F49/reference/complete/coremark-50k.json"
R12_RUN = RUNS / "F54/rounds/R12/run"
RUN_LOG = "xs_grhsim_f49-r00a.log"
PROGRESS = re.compile(r"\[EMU_PROGRESS\] host_cycles=(\d+)\b")


def checkpoint_rows(log, end_cycle):
    rows = 0
    with log.open(errors="replace", newline="\n") as stream:
        for line in stream:
            if (marker := PROGRESS.search(line)) and int(marker[1]) == end_cycle:
                return rows
            if TRACE.search(line):
                rows += 1
    raise ValueError(f"{log}: no progress marker at host cycle {end_cycle}")


def verify(directory, reference, end_cycle=None):
    metadata = json.loads((directory / "metadata.json").read_text())
    limit = metadata["end_cycle"]
    checkpoint = limit if end_cycle is None else end_cycle
    if not 0 < checkpoint <= limit:
        raise ValueError(f"{directory}: checkpoint {checkpoint} lies outside the run ending at {limit}")

    log = directory / "emu.log"
    run, trace = read_run(log, limit + 1)
    if (Path(run["image"]).name != "coremark-2-iteration.bin"
            or Path(run["reference_model"]).name != "riscv64-nemu-interpreter-so"):
        raise ValueError(f"{log}: unexpected CoreMark image or NEMU reference")
    count = checkpoint_rows(log, checkpoint)
    if checkpoint == limit and count != len(trace):
        raise ValueError(f"{log}: contains trace rows after the final progress marker")

    difference = first_mismatch(reference, trace[:count], lambda row: row)
    return {
        "log": str(log),
        "label": metadata["label"],
        "checkpoint": checkpoint,
        "events": count,
        "expected_events": len(reference),
        "first_trace_difference": difference,
        "ok": difference is None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, help="batch directory or individual sample directory")
    parser.add_argument("--checkpoint", type=int, help="compare an earlier host cycle than the run limit")
    args = parser.parse_args()

    sample = args.samples / "metadata.json"
    metadata_files = [sample] if sample.is_file() else sorted(args.samples.glob("*/metadata.json"))
    if not metadata_files:
        parser.error(f"no samples found under {args.samples}")

    @cache
    def reference_for(gsim, checkpoint):
        log = R12_RUN / ("gsim" if gsim else "frontier") / RUN_LOG
        count = checkpoint_rows(log, checkpoint)
        if gsim:
            _, traces = read_run(log, 50001)
            return log, traces[:count]

        # Host-cycle progress orders trace rows across the stop boundary. The
        # frozen event log lacks per-100-cycle progress, so use R12 to locate it.
        _, traces = read_run(log, 50001)
        frozen = [Trace(**row) for row in json.loads(EVENT_REFERENCE.read_text())["trace"][:count]]
        if first_mismatch(frozen, traces[:count], lambda row: row) is not None:
            raise ValueError(f"{log}: R12 event prefix differs from the frozen reference")
        return EVENT_REFERENCE, frozen

    results = []
    for path in metadata_files:
        try:
            metadata = json.loads(path.read_text())
            checkpoint = metadata["end_cycle"] if args.checkpoint is None else args.checkpoint
            reference_path, reference = reference_for(metadata["label"].lower() == "gsim", checkpoint)
            row = verify(path.parent, reference, checkpoint)
            results.append({**row, "reference": str(reference_path)})
        except (OSError, KeyError, ValueError) as error:
            results.append({"sample": str(path.parent), "error": str(error), "ok": False})
    print(json.dumps(results, indent=2))
    return 0 if all(result["ok"] for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
