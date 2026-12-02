"""Compare fresh GRH attribution with archived GSIM line attribution."""

import argparse
import math
import re

from gate import ROOT, WORK, inside, publish
from tuning import read


GSIM_LINES = WORK.parent / "F47/tuning/tiered-work/gsim-lines/summary.json"
GSIM_PROFILE = WORK.parent / "F43/commit-share/line-build-profile/summary.json"
EVENTS = ("cycles:u", "instructions:u")
ROWS = {
    "dispatch": (("compute_dispatch",), ("activity_test",)),
    "commit": (("commit",), ("register_copy",)),
    "bodies": (("supernode", "supernode_chunk"), ("group_body",)),
    "other": (("libc_mem", "other"), ("missing_line", "unclassified_line", "outside_substep")),
}


def write_gap(output):
    baseline_path = inside(output / "baseline.json")
    attribution_path = inside(output / "attribution.json")
    baseline = read(baseline_path)
    attribution = read(attribution_path)
    line_profile = read(GSIM_LINES)
    profile_events = read(GSIM_PROFILE)["gsim"]["events"]
    if line_profile["gsim_binary_sha256"] != baseline["sha256"]["gsim"]:
        raise ValueError("Archived GSIM line profile and baseline use different binaries")
    if (attribution["sha256"] != baseline["sha256"]["frontier"]
            or attribution["cpu"] != baseline["cpu"]):
        raise ValueError("GRH attribution and baseline use different binaries or CPUs")

    grh = {name: result["estimate"] for name, result in attribution["classes"].items()}
    gsim = {name: {event: result[event] for event in EVENTS}
            for name, result in line_profile["by_line_category"].items()}
    whole_profile = {event: profile_events[event]["total_period"] for event in EVENTS}
    outside_substep = {}
    for event in EVENTS:
        substep = sum(result[event] for result in gsim.values())
        if substep != profile_events[event]["by_group"]["GSIM subStep"] or not 0 < substep <= whole_profile[event]:
            raise ValueError(f"{event}: archived GSIM line and whole-profile totals disagree")
        outside_substep[event] = whole_profile[event] - substep
    gsim["outside_substep"] = outside_substep
    for index, classes in enumerate((grh, gsim)):
        if classes.keys() != {key for definition in ROWS.values() for key in definition[index]}:
            raise ValueError("Gap rows do not cover the attribution classes")

    summary = baseline["summary"]
    grh_totals = {event: summary["frontier"][event]["mean"] for event in EVENTS}
    gsim_totals = {event: summary["gsim"][event]["mean"] for event in EVENTS}
    for event in EVENTS:
        if (attribution["baseline_mean"][event] != grh_totals[event]
                or not math.isclose(math.fsum(result[event] for result in grh.values()),
                                    grh_totals[event])):
            raise ValueError(f"{event}: GRH attribution and baseline totals disagree")

    rows = {}
    for name, (grh_classes, gsim_classes) in ROWS.items():
        grh_estimate = {event: math.fsum(grh[key][event] for key in grh_classes) for event in EVENTS}
        gsim_estimate = {
            event: gsim_totals[event] * sum(gsim[key][event] for key in gsim_classes) / whole_profile[event]
            for event in EVENTS
        }
        rows[name] = {
            "grh_classes": grh_classes,
            "gsim_classes": gsim_classes,
            "grh": grh_estimate,
            "gsim": gsim_estimate,
            "grh_minus_gsim": {event: grh_estimate[event] - gsim_estimate[event] for event in EVENTS},
        }
    rows["total"] = {
        "grh": grh_totals,
        "gsim": gsim_totals,
        "grh_minus_gsim": {event: grh_totals[event] - gsim_totals[event] for event in EVENTS},
    }

    result = {
        "baseline": str(baseline_path.relative_to(ROOT)),
        "grh_attribution": str(attribution_path.relative_to(ROOT)),
        "gsim_line_profile": str(GSIM_LINES.relative_to(ROOT)),
        "gsim_whole_profile": str(GSIM_PROFILE.relative_to(ROOT)),
        "gsim_archived_sample_period_total": whole_profile,
        "gsim_archived_sample_period_by_class": gsim,
        "method": [
            "Both sides of the total row use the means of the same F48 perf-stat batch.",
            "GRH class estimates use fresh F48 perf-record sample shares.",
            "GSIM class estimates multiply archived F43 sample period shares by the F48 GSIM means.",
            "GSIM other includes unclassified or missing lines and samples outside SSimTop::subStep*.",
            "GRH dispatch includes inlined short supernodes, so the rows are approximate counterparts.",
        ],
        "rows": rows,
    }
    path = inside(output / "gap.json")
    publish(path, result)
    print(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("round")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.round):
        parser.error("ROUND must be a single directory name")
    try:
        write_gap(inside(WORK / "rounds" / args.round))
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
