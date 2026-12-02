"""Render the F48 isomorphism measurement as Markdown."""

from collections import Counter


LAYOUT_CLASS = {
    "no_varying_scalar_members": "No varying scalars",
    "current_stride": "Current stride",
    "reorderable_preserving_commit_groups": "Reorder, R07 groups preserved",
    "reorderable_members_commit_groups_unproven": "Reorder, R07 groups unverified",
    "no_single_stride_reused_member": "No stride, reused member",
    "reordering_unproven": "Reordering unresolved",
}
ROOT_LABEL = {
    "committed_state_value": "committed",
    "next_state": "next",
    "compute_boundary_value": "boundary",
    "input_port_last_sampled_value": "input sample",
    "system_state_value": "system",
}
VARIATIONS = {
    "same_array_index": "array index",
    "distinct_scalar_members": "scalar member",
    "distinct_array_members": "array member",
    "bit_target_or_position": "bit target/position",
    "literal": "literal",
    "local_temporary": "local temp",
    "varying_external_local": "external temp",
}


def table(headers, rows):
    def row(cells):
        return "| " + " | ".join(str(cell).replace("|", r"\|") for cell in cells) + " |"
    return "\n".join((row(headers), row(["---"] * len(headers)), *(row(cells) for cells in rows)))


def pct(value):
    return f"{value:.2%}"


def size_range(value):
    if isinstance(value, list):
        return f"{value[0]:,}–{value[1]:,}"
    return f"{value:,}"


def layout_label(layout):
    text = LAYOUT_CLASS[layout["classification"]]
    if layout["classification"] == "current_stride":
        strides = {root: info["current_stride_bytes"] for root, info in layout["structs"].items()}
    else:
        strides = layout.get("reordered_stride_bytes", {})
    if strides:
        values = ", ".join(f"{ROOT_LABEL.get(root, root)} {stride:+,} B" for root, stride in strides.items())
        text += f" ({values})"
    return text


def layout_operands(layout):
    scalar = size_range(layout["scalar_operands_per_instance"])
    varying = size_range(layout["varying_scalar_operands_per_instance"])
    grouped = size_range(layout["current_grouped_offset_table_entries_per_instance"])
    return f"{scalar} / {varying} / {grouped}"


def class_examples(row):
    samples = []
    for example in row["examples"][:2]:
        names = example["hierarchical_operands"]
        label = names[0] if names else "/".join(example["partition"])
        label = label.removeprefix("cpu.l_soc.core_with_l2.core.")
        samples.append(f"`sn_{example['ordinal']}` `{label}`")
    return "<br>".join(samples)


def render_whole(report):
    whole = report["whole"]
    rows = []
    bins = []
    populations = {}
    limits = ((1, 1), (2, 3), (4, 7), (8, 15), (16, 31), (32, 63), (64, None))
    for level, result in whole.items():
        for scope, label in (("all", "All"), ("minimum_8_statements", "≥8 statements")):
            data = result[scope]
            population = data["population"]
            populations[label] = population
            sizes = data["class_size_distribution"]
            bins.append((level, label, f"{data['classes']:,}",
                         *(f"{sum(count for size, count in sizes.items() if int(size) >= low and (high is None or int(size) <= high)):,}"
                           for low, high in limits)))
            for threshold, coverage in data["thresholds"].items():
                shares = coverage["shares"]
                rows.append((level, label, f"≥{threshold}", pct(shares["nodes"]), pct(shares["statements"]),
                             pct(shares["weighted_statements"])))
    sections = [
        "## A. Whole-supernode classes",
        table(("Population", "Nodes", "Static statements", "Executed work"),
              ((name, f"{data['nodes']:,}", f"{data['statements']:,}", f"{data['weighted_statements']:,}")
               for name, data in populations.items())),
        table(("Level", "Population", "Members", "Nodes", "Static statements", "Executed work"), rows),
        table(("Level", "Population", "Classes", "1", "2–3", "4–7", "8–15", "16–31", "32–63", "≥64"), bins),
        "The JSON gives the frequency at every observed class size. Executed work is the sum of each "
        "node's statement count × its frozen fires. The full top 20 include singleton classes. The JSON also "
        "ranks the top 20 repeated classes separately. Core-relative "
        "names omit `cpu.l_soc.core_with_l2.core.`. The JSON retains full operand examples, source lines, "
        "partition keys and all member ordinals for these classes.",
    ]
    for level, result in whole.items():
        ranked = result["top_20_classes"]
        addr_counts = Counter(layout_label(row["addressability"]).split(" (")[0] for row in ranked)
        sections.extend((
            f"### {level} top {len(ranked)} classes by executed work",
            table(("Rank", "Members", "Statements / member", "Operands / member", "Executed work", "Example ordinals and operand names",
                   "Scalar addressability", "Scalars / varying / grouped offsets"),
                  ((row["rank"], f"{row['size']:,}", f"{row['statements_per_member']:,}", f"{row['operands_per_member']:,}",
                    f"{row['executed_work']:,}", class_examples(row), layout_label(row["addressability"]),
                    layout_operands(row["addressability"])) for row in ranked)),
            ", ".join(f"{count} {label.lower()}" for label, count in addr_counts.items()) + ".",
        ))
    return sections


def variation_labels(repeat):
    return ", ".join(f"{VARIATIONS.get(kind, kind.replace('_', ' '))} ×{number:,}"
                     for kind, number in sorted(repeat["varying_operands"].items()))


def flow_label(repeat):
    flow = repeat["value_flow"]
    if flow["direct_value_flow"]:
        result = f"Yes, {flow['dependent_instances']:,} instances"
    else:
        result = "None detected"
    if flow["bookkeeping_byte_overlap"]:
        result += f" + {flow['bookkeeping_byte_overlap']:,} bookkeeping overlaps"
    return result


def render_giants(intra):
    rows = []
    for rank, node in enumerate(intra["top_30"], 1):
        repeat = node["top_families"][0] if node["top_families"] else None
        lead = (f"{repeat['instances']:,} × {repeat['statements_per_instance']:,}",
                pct(repeat["covered_statements"] / node["statements"]), variation_labels(repeat), flow_label(repeat)) if repeat else ("–", "–", "–", "–")
        rows.append((rank, f"`sn_{node['ordinal']}`", f"{node['statements']:,}", f"{node['repeat_family_count']:,}",
                     pct(node["covered_statements"] / node["statements"]), *lead))
    kinds = (("array_index_only", "Only indices into the same arrays"),
             ("distinct_scalar_members", "Includes distinct scalar members"),
             ("other", "Other variation"))
    coverage = [(label, f"{intra['coverage'][kind]['executions_x_statements']:,}", pct(intra["coverage"][kind]["share"]))
                for kind, label in kinds]
    weight = sum(intra["coverage"][kind]["executions_x_statements"] for kind, _ in kinds)
    coverage.append(("All detected repeats", f"{weight:,}", pct(intra["combined_repeat_share"])))
    return [
        "## B. Repeats inside giants",
        f"The {intra['cohort_count']:,} formerly chunked nodes have {intra['statements']:,} R09 statements and "
        f"{intra['executions_x_statements']:,} statement-fires. Repeats with at least {intra['minimum_instances']} instances "
        f"were detected in {intra['giants_with_repeats']:,} nodes.",
        table(("Varying operands", "Covered statement-fires", "Share of giant work"), coverage),
        f"Of total giant work, {pct(intra['single_statement_repeat_share'])} is covered by single-statement "
        f"families and {pct(intra['multi_statement_repeat_share'])} by multi-statement families.",
        f"Array-index-only families also having affine indices in source order and no detected direct carried "
        f"value flow cover {pct(intra['affine_array_only_no_direct_raw_share'])} of giant work. Dependence "
        "checks use emitted read-before-write identities. They can find direct cross-instance reads, "
        "including priority chains. They track bookkeeping byte overlap separately and have limited alias "
        "and branch precision. Affinity and this check alone do not establish vectorizability.",
        "### Top 30 in R09 ranking order",
        "The largest family is ranked by covered statements within its node. Families can cover one operation "
        "or a region of an entry's computation. Their source spans may have gaps. Total coverage includes all "
        "detected non-overlapping families. The JSON gives additional families, shared and instance-specific "
        "input counts, and sample source spans. [R09 ranking](../R09/giants.md).",
        table(("R09 rank", "Ordinal", "Statements", "Families", "Total coverage", "Largest family repeats × statements",
               "Largest family coverage", "Largest family variation", "Detected carried flow"), rows),
    ]


def render_addressability(report):
    validation = report["layout_validation"]
    rows = []
    for rank, repeat in enumerate(report["intra"]["top_10_families"], 1):
        layout = repeat["addressability"]
        first_line = repeat["example_source_spans"][0][0]
        rows.append((rank, f"`sn_{repeat['ordinal']}`", f"`{repeat['file']}:{first_line}`",
                     f"{repeat['instances']:,} × {repeat['statements_per_instance']:,}", f"{repeat['executions_x_statements']:,}",
                     f"{repeat['operands_per_instance']:,}", layout_label(layout), layout_operands(layout)))
    return [
        "## C. Scalar operand addressability",
        "The A tables give the same test for whole-function classes. The counts at right give unique scalar "
        "members, varying scalar members, and entries in a current-layout offset table after grouping "
        "operands with identical per-instance displacements. A single non-affine translation group needs "
        "one base offset per instance. Distinct groups can require separate offsets. Arrays, literal slots, "
        "temps and activation targets have separate operand kinds.",
        f"Offsets were reconstructed from the emitted declarations using {validation['abi']}. "
        f"The compiled R07 table independently verified {validation['verified_binary_commit_groups']:,} group ranges "
        f"covering {validation['scalar_members_in_commit_groups']:,} scalar members. Whole classes may use a "
        "common permutation of members. Giant families retain source order. The packing test demonstrates "
        "disjoint same-layout rows for each sampled family in isolation. It checks preserving R07 groups "
        "before considering unrestricted member order. It does not establish that all sampled families can "
        "simultaneously take their demonstrated layouts. Detailed per-struct offsets and exact stride "
        "findings are in the JSON.",
        "### Top 10 intra-giant families by covered statement-fires",
        table(("Rank", "Ordinal", "First span", "Repeats × statements", "Covered work", "Operands / instance",
               "Scalar addressability", "Scalars / varying / grouped offsets"), rows),
    ]


def render_bytes(report):
    data = report["bytes"]
    baseline = data["compute_text_bytes"]
    rows = [("R09 linked", "–", f"{baseline:,}", "–", f"{data['baseline_bytes_per_step']:,.0f}")]
    for level, result in data["sharing"].items():
        lower = result["bytes_per_step_lower_bound"]
        upper = result["bytes_per_step_upper_bound"]
        dynamic = f"{lower:,.0f}" if lower == upper else f"{lower:,.0f}–{upper:,.0f}"
        rows.append((f"{level} shared", f"{result['measured_classes']:,} / {result['eligible_classes']:,}",
                     f"{result['compute_text_bytes']:,}", pct(1 - result["compute_text_bytes"] / baseline), dynamic))
    return [
        "## D. Symbol bytes",
        f"The ELF contains {data['elf_text_bytes']:,} `.text` bytes. `nm -S` attributes "
        f"{data['entry_text_bytes']:,} bytes to {data['entry_symbols']:,} Compute entry symbols and "
        f"{data['chunk_text_bytes']:,} bytes to {data['chunk_symbols']:,} chunk symbols from "
        f"{data['chunked_ordinals']:,} ordinals. The {len(data['ordinals_without_symbol']):,} emitter-inlined "
        "bodies are within dispatcher symbols and have no individual byte sizes.",
        table(("Case", "Classes with sizes / eligible", "Compute symbol bytes", "Static reduction", "Compute bytes / step"), rows),
        f"Sharing uses classes with at least {data['minimum_class_size']} members and "
        f"{data['minimum_statements']} statements per member. Each representative uses the current linked size "
        "of the lowest-ordinal member with a symbol, including its chunk helpers. The JSON also gives the "
        "static range from choosing the smallest or largest linked member. Baseline weights every symbol "
        f"by fires over {data['model_steps']:,} steps. Shared weights count each representative once per "
        "step where any member of its class fires, including inlined members. The JSON also gives bounds "
        "restricted to named members for a like-for-like comparison with baseline. A class without a "
        "named member has no representative byte size. Per-node totals give the lower bound `max(fires)` and upper bound "
        "`1 + min(steps - 1, sum(fires - 1))`, since the pending-byte histogram verifies a common first "
        "step. The archive omits ordinal identities on later steps. These sums are symbol-size proxies. "
        "They assume whole symbol extent per fire and omit dispatcher bytes, future call changes, operand "
        "tables, compiler changes and cache behavior.",
    ]


def render(report):
    whole = report["whole"]["L1"]["all"]["population"]["nodes"]
    gaps = len(report["canonicalization_gaps"])
    intra = report["intra"]
    return "\n\n".join([
        f"# F48 {report['round']} isomorphism measurement",
        f"{report['canonicalized']:,} of {whole:,} R09 Compute ordinals canonicalized, including "
        f"{report['inline_nodes']:,} tiny emitter-inlined bodies. {gaps:,} bodies had unresolved operands. "
        f"Analysis elapsed {report['analysis_seconds']:.1f} seconds. Inputs were `{report['frontier']}` "
        f"and `{report['activity']}`. [Machine-readable results](isomorphism.json).",
        *render_whole(report), *render_giants(intra), *render_addressability(report), *render_bytes(report),
        "## Method and limits",
        "The analyzer reads generated R09 C++ and obtains member types and source symbols from the header. "
        "The manifest and dispatch guard identify inlined ordinals. Normalization retains ordered statements, "
        "operators, control, delimiters and typed operand roles. First-use identities enforce consistent "
        "renaming. Structural dimensions and C++ types remain in both levels. L1 keeps ordinary literal "
        "and bit/slice expression spellings, including emitted dirty and activation masks. Constant array "
        "element indices and target byte numbers are address operands at both levels. L2 also abstracts numeric "
        "and Boolean literals, including masks, and keeps compile-time type dimensions fixed. "
        "Each entry and its ordered chunk shapes share placeholder numbering for persistent operands. "
        "The JSON lists unresolved source operands. This is a recognizer "
        "for emitted C++ with source-order structure and statement-line counts. Constant indices are matched "
        "as emitted expressions. Named callee identities and string literals stay fixed. Source ordering and "
        "bookkeeping statements can split otherwise similar computations into different classes.",
        f"For giant repeats, a rolling fingerprint proposes spans of at most {intra['maximum_sibling_units_per_window']} "
        "sibling statements at a lexical scope in one emitted part. Full L2 canonical equality verifies "
        "matches. Disjoint spans are selected greedily. This is detected coverage for those windows. "
        "The search can miss interleaved entries, untested span widths, and families crossing chunk boundaries. "
        f"The verification limit of {intra.get('verification_line_budget_multiplier', 4)} times each part's "
        f"source size was reached in {intra.get('budget_limited_parts', 0):,} parts. "
        "Statement-fires count guarded statements and loop bodies once for every owner fire.",
        "## E. Emitter feasibility",
        "`CpuStEmitContext::buildSuperNode` orders the Compute owner's GRH `OperationId`s and lowers them via "
        "`emitComputeOperations`. The lowering has typed GRH operands, state and boundary storage maps, and "
        "activation destinations. `Code` retains block and alternative structure and local declarations "
        "carry types. Expression and assignment operands are already C++ strings in `Code::text`. "
        "`buildPhases` can splice short bodies into dispatch guards. `writeFunction` renders standalone "
        "and chunked bodies. The optional inspection facility emits a code map and readable GRH snapshot, "
        "both disabled in the R09 frontier. The retained manifest maps Compute ordinals to functions and "
        "operation symbols. [CPU emitter](../../../../../wolvrix/lib/emit/grhsim/cpu-st-cpp.cpp#L3203) · "
        "[Code representation](../../../../../wolvrix/lib/emit/grhsim/function-writer.hpp#L14).",
    ]) + "\n"
