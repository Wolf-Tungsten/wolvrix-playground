"""Local GSIM reference for full-CCD F62 development comparisons."""

import os
from statistics import median


# R00S on this host, built from GSIM 4ffac766 with TRAIN_SLP=0.
GSIM_BINARY = os.environ.get("F62_X3D_GSIM_BINARY", "119e8725104749f92cb333732f9703465b6f1b62178b2379727137895e236574")
GSIM_PROFILE = os.environ.get("F62_X3D_GSIM_PROFILE", "06a5d72dfdf417ffe33d4c5e77815ee81a73338099388ac55cbe322263c476f3")
DEV_PAIRS = ["candidate", "control", "control", "candidate", "candidate", "control"]
INTERLEAVED = ["gsim"] + [step for role in DEV_PAIRS for step in (role, "gsim")]
SCREEN = ["gsim", "grhsim", "gsim"]


def check_reference(binary, profile):
    if (binary, profile) != (GSIM_BINARY, GSIM_PROFILE):
        raise ValueError("expected the frozen local R00S GSIM executable and LLVM profile")


def reference_report(batches):
    """Interpolate GSIM wall time at each GRHSIM midpoint. Keep raw results separate."""
    roles = [b.get("role", b["side"]) for b in batches]
    if roles not in (INTERLEAVED, SCREEN):
        raise ValueError("expected GSIM before and after every GRHSIM batch")
    reference = batches[::2]
    for b in reference:
        check_reference(b["binary"], b["profile"])
    walls = [b["wall_s"] for b in reference]
    comparisons = []
    for i in range(1, len(batches), 2):
        left, current, right = batches[i - 1:i + 2]
        # Subtract integer sums of timestamp pairs before division to preserve precision.
        t0, t, t1 = [b["before"] + b["after"] for b in (left, current, right)]
        if not t0 < t < t1:
            raise ValueError("invalid GSIM reference times")
        weight = (t - t0) / (t1 - t0)
        wall = left["wall_s"] + weight * (right["wall_s"] - left["wall_s"])
        comparisons.append(dict(batch=i + 1, role=roles[i], reference_s=wall,
                                wall_speedup=wall / current["wall_s"]))
    report = dict(wall_range_pct=100 * (max(walls) - min(walls)) / median(walls),
                  max_step_pct=100 * max(abs(b / a - 1) for a, b in zip(walls, walls[1:])),
                  comparisons=comparisons)
    if roles == INTERLEAVED:
        changes = []
        for i in range(0, len(comparisons), 2):
            pair = {r["role"]: r["wall_speedup"] for r in comparisons[i:i + 2]}
            # (candidate wall / local GSIM) / (control wall / local GSIM) - 1
            changes.append(100 * (pair["control"] / pair["candidate"] - 1))
        report.update(paired_delta_wall_pct=changes, delta_wall_pct=median(changes))
    return report
