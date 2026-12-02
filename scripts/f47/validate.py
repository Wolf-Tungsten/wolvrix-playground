"""Validate fresh F47 CoreMark logs and compare their complete traces."""

import json
from pathlib import Path
import sys

from coremark_trace import compare_uart, first_mismatch, read_run

ROOT = Path(__file__).resolve().parents[2]


def main():
    gsim_path, grh_path, comparison_path = map(Path, sys.argv[1:])
    accepted_gsim = json.loads((ROOT / "ptmp/firrtl-ingest/F42/correctness/gsim-matched-coremark50k"
                                / "comparison.json").read_text())["candidate"]
    accepted_grh = json.loads((ROOT / "ptmp/firrtl-ingest/F46/r13/benchmark/logs/coremark50k"
                               / "comparison.json").read_text())["candidate"]
    gsim_reference_path = ROOT / accepted_gsim["log"]
    grh_reference_path = ROOT / accepted_grh["log"]
    reference_gsim, reference_gsim_trace = read_run(gsim_reference_path, 50001)
    reference_grh, reference_grh_trace = read_run(grh_reference_path, 50001)
    gsim, gsim_trace = read_run(gsim_path, 50001)
    grh, grh_trace = read_run(grh_path, 50001)
    endpoint_keys = ("instructions", "cycles", "guest_cycles", "pc")
    expected_gsim = tuple(reference_gsim[key] for key in endpoint_keys)
    expected_grh = tuple(reference_grh[key] for key in endpoint_keys)
    actual_gsim = tuple(gsim[key] for key in endpoint_keys)
    actual_grh = tuple(grh[key] for key in endpoint_keys)
    trace_differences = {
        "gsim_against_accepted": {
            "cycle": first_mismatch(reference_gsim_trace, gsim_trace, lambda item: item.cycle),
            "architectural": first_mismatch(reference_gsim_trace, gsim_trace,
                                             lambda item: item.architectural()),
            "full": first_mismatch(reference_gsim_trace, gsim_trace, lambda item: item),
        },
        "grh_against_accepted": {
            "cycle": first_mismatch(reference_grh_trace, grh_trace, lambda item: item.cycle),
            "architectural": first_mismatch(reference_grh_trace, grh_trace,
                                             lambda item: item.architectural()),
            "full": first_mismatch(reference_grh_trace, grh_trace, lambda item: item),
        },
        "gsim": {
            "cycle": first_mismatch(gsim_trace, grh_trace, lambda item: item.cycle),
            "architectural": first_mismatch(gsim_trace, grh_trace,
                                             lambda item: item.architectural()),
            "full": first_mismatch(gsim_trace, grh_trace, lambda item: item),
        },
    }
    uart_comparison = compare_uart(gsim["uart"], grh["uart"])
    if (actual_gsim != expected_gsim or actual_grh != expected_grh or
            gsim["image"] != grh["image"] or gsim["reference_model"] != grh["reference_model"] or
            gsim["trace_events"] != 72349 or grh["trace_events"] != 72349 or
            not gsim["difftest"] or not grh["difftest"] or
            len(gsim["uart"]["events"]) != 35 or len(grh["uart"]["events"]) != 35 or
            not uart_comparison["text_matches"] or
            uart_comparison["first_observation_difference"] is not None or
            any(value is not None for side in trace_differences.values() for value in side.values())):
        raise ValueError("fresh GRH/GSIM CoreMark endpoint, commit count, or UART observations differ")
    report = {
        "gsim": {"log": str(gsim_path), **gsim},
        "grh": {"log": str(grh_path), **grh},
        "accepted_gsim_endpoint": expected_gsim,
        "accepted_grh_endpoint": expected_grh,
        "accepted_gsim_log": str(gsim_reference_path),
        "accepted_grh_log": str(grh_reference_path),
        "trace_differences": trace_differences,
        "uart_comparison": uart_comparison,
        "input_sha256": "b313a3ecd154cbd9279b14403709806b95fb136cf44b475e9def46a926ecb26b",
        "image_sha256": "c764afb8bfd69542620a4794b858867dd1e455efaac56c28eb477f1732f83e8e",
        "nemu_sha256": "094c1c4aacec1bc4afda4fee9a07d92dd9726a23e0fadba163214a299207ff9e",
    }
    comparison_path.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Validated {gsim['trace_events']:,} commit records and {len(gsim['uart']['events'])} UART observations per simulator")


if __name__ == "__main__":
    main()
