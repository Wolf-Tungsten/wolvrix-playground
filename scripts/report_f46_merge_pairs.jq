def rate($shared; $total):
    if $total == 0 then null else $shared / $total end;

def merge_pairs:
    .cohort_pairs_grouped_in_both_engines as $shared
    | .cohort_pairs_separated_in_wolvrix as $gsim_only
    | .cohort_pairs_combined_in_wolvrix as $grh_only
    | if all($shared, $gsim_only, $grh_only; type == "number" and . >= 0 and . == floor)
      then . else error("Expected nonnegative integer membership counts") end
    | ($shared + $grh_only) as $grh_total
    | ($shared + $gsim_only) as $gsim_total
    | {
        shared: $shared,
        grh_only: $grh_only,
        gsim_only: $gsim_only,
        grh_total: $grh_total,
        gsim_total: $gsim_total,
        grh_to_gsim: rate($shared; $grh_total),
        gsim_to_grh: rate($shared; $gsim_total),
        jaccard: rate($shared; $shared + $grh_only + $gsim_only)
    };

def comparison($cohort):
    {
        grh_entry_nodes: .wolvrix_entry_nodes,
        gsim_entry_nodes,
        grh_entry_nodes_outside_cohort: (.wolvrix_entry_nodes - $cohort),
        gsim_entry_nodes_outside_cohort: (.gsim_entry_nodes - $cohort),
        matched_nodes_outside_cohort,
        grh_revision: .wolvrix_revision,
        gsim_revision,
        partition_configuration,
        stages: (.stages | map_values(merge_pairs))
    };

.cohort_nodes as $cohort
| {input_sha256, cohort_nodes, baseline: (.baseline | comparison($cohort))}
    + (if .candidate then {candidate: (.candidate | comparison($cohort)), membership_changes} else {} end)
