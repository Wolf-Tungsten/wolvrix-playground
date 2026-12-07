"""Compare architectural events and guest cycles across R57 and the R58 GSIM runs."""

from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from coremark_trace import first_mismatch, read_run
from verify_measurement_trace import checkpoint_rows


def prefix(directory):
    metadata = json.loads((directory / "metadata.json").read_text())
    log = directory / "emu.log"
    _, traces = read_run(log, metadata["end_cycle"] + 1)
    return traces[:checkpoint_rows(log, 20000)]


def main():
    samples, reference = map(Path, sys.argv[1:])
    expected = prefix(reference)
    results = []
    for sample in sorted(samples.glob("GSIM-*")):
        actual = prefix(sample)
        different_values = Counter(ref.pc for ref, row in zip(expected, actual) if ref.effect != row.effect)
        results.append({
            "sample": sample.name,
            "events": len(actual),
            "r57_events": len(expected),
            "architectural_difference": first_mismatch(expected, actual, lambda row: row.architectural()),
            "first_pc_instruction_or_cycle_difference": first_mismatch(
                expected, actual, lambda row: (row.event, row.pc, row.inst, row.cycle)),
            "retire_effect_mismatches": sum(different_values.values()),
            "retire_effect_mismatches_by_pc": dict(different_values.most_common()),
        })
    print(json.dumps(results, indent=2))
    return int(len(results) != 2)


if __name__ == "__main__":
    raise SystemExit(main())
