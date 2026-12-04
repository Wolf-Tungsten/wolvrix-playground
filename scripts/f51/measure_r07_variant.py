"""Summarize a qualified variant using R07 counter and symbol validation."""

import argparse
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("r07-tools", "baseline", "qualification", "manifest", "checkpoint", "build",
                "run-log", "symbols-elf", "identity", "output", "profile-prefix"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.r07_tools))
    from summarize import (KINDS, SN, group_symbol_parts, guest_cycles, load_json, read_rounds,
                           require, summarize, text_symbols, write_rows)

    correctness = load_json(args.build / "correctness.json")
    require(correctness["correctness_ok"] is True, "counting run failed frozen correctness comparison")
    require(args.identity.is_file(), "missing macro-off emission evidence")
    generation = load_json(args.manifest.with_name("generation-identity.json"))
    checkpoint = generation["inputs"]["checkpoint"]
    qualification = load_json(args.qualification)
    require(Path(checkpoint["path"]) == args.checkpoint and
            checkpoint["sha256"] == qualification["sha256"]["checkpoint"],
            "counting build does not use the qualified checkpoint")

    cycles = guest_cycles(args.run_log)
    manifest = load_json(args.manifest)["compute_functions"]
    nodes = {node["ordinal"]: node for node in manifest}
    require(len(nodes) == len(manifest) and set(node["kind"] for node in nodes.values()) == set(KINDS),
            "invalid compute owners in manifest")
    text_size, symbols, _ = text_symbols(args.symbols_elf)
    parts = group_symbol_parts(symbols, SN)
    require(parts.keys() <= nodes.keys(), "ELF supernode symbols exceed manifest ordinals")
    require(all(nodes[ordinal]["function"] == f"sn_{ordinal}" for ordinal in parts),
            "ELF function names disagree with manifest ordinals")

    rounds = read_rounds(Path(f"{args.profile_prefix}.rounds.tsv"))
    require(rounds[0]["evals"] == rounds[3]["evals"] >= cycles,
            "root clock edge counts do not match paired cycles")
    bins, kinds, total, _, symbol_rows = summarize(
        Path(f"{args.profile_prefix}.nodes.tsv"), nodes, parts, rounds)
    write_rows(args.output / "symbol-sizes.tsv", tuple(symbol_rows[0]), symbol_rows)
    summary = {
        "schema": "f51-r07-variant.v1",
        "guest_cycles": cycles,
        "commit_records": correctness["commit_records"],
        "elf_text_bytes": text_size,
        "rounds": rounds,
        "bins": bins,
        "kinds": kinds,
        "total": total,
    }
    baseline = load_json(args.baseline)
    comparison = {}
    for label, data in (("r07_c64", baseline), ("variant", summary)):
        comparison[label] = {}
        for kind, counts in (data["kinds"] | {"total": data["total"]}).items():
            comparison[label][kind] = {
                "executions_per_cycle": counts["executed"] / data["guest_cycles"],
                "symbol_bytes_per_cycle": counts["executed_bytes"] / data["guest_cycles"],
                "unchanged_fraction": counts["unchanged"] / counts["executed"],
                "no_change_no_effect_fraction": counts["no_change_no_effect"] / counts["executed"],
                "no_change_no_effect_byte_fraction": counts["no_change_no_effect_bytes"] / counts["executed_bytes"],
            }
    summary["comparison"] = comparison
    pending = args.output / "summary.json.new"
    pending.write_text(json.dumps(summary, indent=2) + "\n")
    pending.replace(args.output / "summary.json")


if __name__ == "__main__":
    main()
