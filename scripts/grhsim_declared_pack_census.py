#!/usr/bin/env python3
"""Compare register families in ordinary GRH checkpoints."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import re

from grhsim_grh_reader import GraphReader, logical_type

CHUNK_TAIL = re.compile(r"_\d+$")
PACK_HEADER = ["packed_state", "bit", "member", "initial"]


def stem_of(bare):
    """Strip trailing `_<digits>` segments; never return an empty stem."""
    stem = bare
    while True:
        stripped = CHUNK_TAIL.sub("", stem)
        if not stripped or stripped == stem:
            return stem
        stem = stripped


def family_key(name):
    module, _, bare = name.rpartition("$")
    return module, stem_of(bare)


def percentile(ordered, q):
    """Nearest-rank percentile of an ascending list; deterministic integers."""
    if not ordered:
        return None
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def distribution(values):
    ordered = sorted(values)
    return {"count": len(ordered), "sum": sum(ordered), "median": percentile(ordered, 0.5),
            "p90": percentile(ordered, 0.9), "max": ordered[-1] if ordered else None}


def unavailable(reason):
    return {"available": False, "reason": reason}


def build_universe(model):
    reader = model if isinstance(model, GraphReader) else GraphReader(model)
    members = {}
    non_logic = 0
    for name, state in reader.states.items():
        if name not in reader.declared:
            continue
        typ = logical_type(state, declaration=True)
        if typ[0] != "logic" or typ[4]:
            non_logic += 1
            continue
        module, stem = family_key(name)
        members[name] = {"name": name, "width": typ[1], "module": module, "stem": stem}
    return {"members": members, "member_bits": sum(row["width"] for row in members.values()),
            "declared_non_logic_states": non_logic}


def read_pack_members(path):
    words = defaultdict(list)
    with path.open(newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        header = next(reader, None)
        if header != PACK_HEADER:
            raise ValueError(f"unexpected pack-members header: {header}")
        for lineno, row in enumerate(reader, 2):
            if len(row) != 4:
                raise ValueError(f"malformed pack-members row {lineno}: {row}")
            word, bit, member, init = row
            words[word].append((int(bit), member, init))
    for rows in words.values():
        rows.sort()
    return dict(words)


def classify_forms(member_names, final_names, packed_names):
    forms = {}
    for name in sorted(member_names):
        if name in packed_names:
            forms[name] = "packed"
        elif name in final_names:
            forms[name] = "standalone"
        else:
            forms[name] = "unavailable_form"
    return forms


def m_align(words, universe):
    members = universe["members"]
    rows, family_words = [], defaultdict(set)
    nondeclared_rows = 0
    for word, entries in sorted(words.items()):
        fams, mods, nondeclared = set(), set(), 0
        for _, member, _ in entries:
            rec = members.get(member)
            if rec is None:
                nondeclared += 1
                continue
            fams.add((rec["module"], rec["stem"]))
            mods.add(rec["module"])
            family_words[(rec["module"], rec["stem"])].add(word)
        nondeclared_rows += nondeclared
        rows.append({"word": word, "members": len(entries), "families": len(fams),
                     "modules": len(mods), "nondeclared_members": nondeclared,
                     "single_family": len(fams) == 1 and nondeclared == 0})
    single = [row for row in rows if row["single_family"]]
    total_members = sum(row["members"] for row in rows)
    single_bits = sum(row["members"] for row in single)
    dispersion = sorted(len(words_of) for words_of in family_words.values())
    report = {"available": True, "word_count": len(rows), "member_rows": total_members,
              "members_not_in_universe": nondeclared_rows,
              "single_family_words": len(single),
              "single_family_word_ratio": len(single) / len(rows) if rows else None,
              "single_family_bit_ratio": single_bits / total_members if total_members else None,
              "word_size": distribution([row["members"] for row in rows]),
              "families_per_word": distribution([row["families"] for row in rows]),
              "modules_per_word": distribution([row["modules"] for row in rows]),
              "words_with_nondeclared_members": sum(1 for row in rows if row["nondeclared_members"]),
              "families_with_packed_members": len(family_words),
              "family_word_dispersion": distribution(dispersion),
              "families_split_across_words": sum(1 for n in dispersion if n > 1)}
    return report


def native_family_report(model, *, final_model=None, pack_members=None, execution=None):
    """Report structural register families and optionally price their data cones."""
    from grhsim_paired_cone_diff import NativeGrhSignatures, Signatures

    reader = GraphReader(model)
    universe = build_universe(reader)
    grouped = defaultdict(list)
    for member in universe["members"].values():
        grouped[(member["module"], member["stem"])].append(member)
    pool = Signatures()
    control_engine = NativeGrhSignatures(reader, {}, pool)
    final_names = set(GraphReader(final_model).states) if final_model is not None else set()
    words = read_pack_members(pack_members) if pack_members is not None else None
    packed_names = {name for rows in (words or {}).values() for _, name, _ in rows}
    forms = classify_forms(universe["members"], final_names, packed_names)
    rows = []
    supported = set(NativeGrhSignatures.classes) | {
        "grh.constant", "grh.registerReadPort", "grh.latchReadPort", "grh.registerReadArrayPort", "grh.assign", "grh.mux",
        "grh.sliceStatic", "grh.sliceDynamic", "grh.sliceArray", "grh.replicate", "grh.shl", "grh.lShr", "grh.aShr"}
    for (module, stem), members in sorted(grouped.items()):
        if len(members) < 2:
            continue
        members.sort(key=lambda row: row["name"])
        ordinals = {member["name"]: i for i, member in enumerate(members)}
        updates, controls, reasons = {}, defaultdict(list), Counter()
        for member in members:
            name = member["name"]
            writers = reader.writes.get(name, [])
            if len(writers) != 1:
                reasons["no_writer" if not writers else "multiple_writers"] += 1
                continue
            writer = reader.ops[writers[0]]
            kind, args = writer["kind"], writer["in"]
            if kind not in ("grhsim.registerWritePort", "grhsim.registerWriteMaskPort", "grhsim.latchWritePort"):
                reasons["unsupported_writer"] += 1
                continue
            if len(args) != (3 if kind in ("grhsim.registerWritePort", "grhsim.latchWritePort") else 4):
                raise ValueError(f"malformed native scalar writer {writers[0]!r}")
            typ = logical_type(reader.states[name], True)
            if typ[0] != "logic" or typ[3] != "2state":
                reasons["unsupported_state_type"] += 1
                continue
            roots = args if kind == "grhsim.latchWritePort" else args[1:]
            cone = reader.cone(roots)
            if any(reader.ops[op]["kind"] not in supported for op in cone):
                reasons["effectful_or_unsupported_cone"] += 1
                continue
            # Normalize only the current member to self. Other family members
            # retain distinct ordinals, rather than being guessed equivalent.
            keys = {target: -1 if target == name else ordinal for target, ordinal in ordinals.items()}
            engine = NativeGrhSignatures(reader, keys, pool)
            updates[name] = (kind, typ, tuple(engine.sig_value(value) for value in roots))
            enable = args[0] if kind == "grhsim.latchWritePort" else args[1]
            fire = None if kind == "grhsim.latchWritePort" else args[0]
            mask = args[-1] if kind != "grhsim.registerWritePort" else None
            initial = {key: value for key, value in reader.states[name].get("attrs", {}).items()
                       if key.startswith("init")}
            control = (kind, typ, control_engine.sig_value(fire) if fire else None,
                       control_engine.sig_value(enable), control_engine.sig_value(mask) if mask else None,
                       json.dumps(initial, sort_keys=True))
            controls[control].append(name)
        rows.append({"module": module, "stem": stem, "members": [row["name"] for row in members],
                     "bits": sum(row["width"] for row in members),
                     "isomorphic": len(updates) == len(members) and len(set(updates.values())) == 1,
                     "unsigned_reasons": dict(sorted(reasons.items())),
                     "control_subfamilies": sorted((sorted(names) for names in controls.values()), key=lambda names: names[0]),
                     "forms": dict(sorted(Counter(forms[row["name"]] for row in members).items()))})
    family_bits = sum(row["bits"] for row in rows)
    singleton_bits = sum(members[0]["width"] for members in grouped.values() if len(members) == 1)
    if family_bits + singleton_bits != universe["member_bits"]:
        raise ValueError("native family bit closure failed")
    report = {"schema": "grh-declared-families.v1", "graph": reader.graph["symbol"],
            "universe": {"states": len(universe["members"]), "bits": universe["member_bits"]},
            "family_bits": family_bits, "singleton_bits": singleton_bits, "families": rows,
            "packing_alignment": m_align(words, universe) if words is not None else unavailable("no pack report"),
            "dynamic": unavailable("execution counters were not supplied"),
            "limitations": "Conservative structural diagnostics. "
                            "Array reads are opaque; effectful/unsupported cones are unsigned. "
                            "Control subfamilies are informational and do not prove packing eligibility."}
    if execution is not None:
        bound = GraphReader(final_model if final_model is not None else model)
        if bound.graph != execution.reader.graph:
            raise ValueError("native family pricing requires the exact final counter graph")
        union, sum_visits, families = set(), 0, []
        for family in rows:
            cone, missing = set(), Counter()
            for name in family["members"]:
                writers = bound.writes.get(name, [])
                if name not in bound.states or len(writers) != 1:
                    missing["missing_final_state_or_unique_writer"] += 1
                    continue
                writer = bound.ops[writers[0]]
                if writer["kind"] not in ("grhsim.registerWritePort", "grhsim.registerWriteMaskPort", "grhsim.latchWritePort"):
                    missing["unsupported_final_writer"] += 1
                    continue
                data = writer["in"][1 if writer["kind"] == "grhsim.latchWritePort" else 2]
                cone.update(bound.cone([data]))
            row = {"module": family["module"], "stem": family["stem"], "members": len(family["members"]),
                   "available": not missing, "unpriced_reasons": dict(sorted(missing.items()))}
            if not missing:
                visits = execution.price(cone)
                row.update(compute_visits=visits, compute_visits_per_eval=visits / execution.evals)
                union.update(cone)
                sum_visits += visits
            families.append(row)
        dynamic = execution.summary()
        total, unique = dynamic["compute_operation_visits"], execution.price(union)
        if not 0 <= unique <= sum_visits or unique > total:
            raise ValueError("native family dynamic union closure failed")
        dynamic.update(families=families, sum_family_compute_visits=sum_visits,
                       union_compute_visits=unique, union_compute_share=unique / total if total else None,
                       pricing="Inclusive data-cone compute visits; shared operations count once in the union. "
                               "Unavailable visits for removed and packed members are reported separately.")
        report["dynamic"] = dynamic
    return report


def main():
    parser = argparse.ArgumentParser(description="Report declared register families in GRH")
    parser.add_argument("--post-conversion-json", type=Path, required=True)
    parser.add_argument("--final-json", type=Path)
    parser.add_argument("--pack-members", type=Path)
    parser.add_argument("--run1", type=Path)
    parser.add_argument("--run2", type=Path)
    parser.add_argument("--native-model-dir", type=Path, help="emitted model with execution counters")
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if not args.out_dir.resolve().is_relative_to(root / "ptmp"):
        parser.error("out-dir must be under repository ptmp")
    counter_inputs = (args.native_model_dir, args.run1, args.run2)
    if any(counter_inputs) and not all(counter_inputs):
        parser.error("dynamic pricing requires --native-model-dir, --run1 and --run2")
    post = json.loads(args.post_conversion_json.read_bytes())
    final = json.loads(args.final_json.read_bytes()) if args.final_json is not None else None
    execution = None
    if all(counter_inputs):
        from grhsim_execution_counts import NativeExecutionCounts
        execution = NativeExecutionCounts(final if final is not None else post, *counter_inputs)
    report = native_family_report(post, final_model=final, pack_members=args.pack_members, execution=execution)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "summary.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    dynamic = report["dynamic"]
    description = (f"{dynamic['union_compute_visits']} union compute visits across "
                   f"{dynamic['evals']} eval calls" if dynamic["available"] else dynamic["reason"])
    text = (f"# GRH declared families\n\n"
            f"{report['graph']} has {report['universe']['states']} states and {len(report['families'])} families.\n\n"
            f"{report['limitations']}\n\n{description}\n")
    (args.out_dir / "summary.md").write_text(text)
    print(text, flush=True)


if __name__ == "__main__":
    main()
