"""Wrapper-only cycle instrumentation shared by build flows."""
from pathlib import Path
import re

SUFFIXES = ("common", "load_0", "eval_0", "update_0")

PHASE_SPECS = {
    "load": ("load", "inputApplyBegin", "inputApplyEnd", 0),
    "eval": ("eval", "evalBegin", "evalEnd", 1),
    "update": ("update_final", "updatePushBegin", "updatePushEnd", 2),
}


def discover_suffixes(package_dir: Path) -> tuple[str, ...]:
    suffixes = ["common"]
    for prefix in ("load", "eval", "update"):
        shards = sorted(
            package_dir.glob(f"wolvi_repcut_grhsim_sim_{prefix}_*.cpp"),
            key=lambda p: int(p.stem.rsplit("_", 1)[1]),
        )
        assert shards, (package_dir, prefix)
        suffixes.extend(f"{prefix}_{p.stem.rsplit('_', 1)[1]}" for p in shards)
    return tuple(suffixes)


def _instrument_with_parts(text: str, suffix: str) -> tuple[str, list[int]]:
    text = '#include "repcut_cycle_trace.hpp"\n' + text
    if suffix == "common":
        # This full-cycle recorder currently supports the flat three-phase
        # package only. Do not silently misattribute early-phase callbacks.
        for field in ("early_eval_step_fns_", "early_update_step_fns_"):
            assert f"{field}.reserve(0);" in text, field
        needle = "  const auto stepBegin = WolviClock::now();"
        assert text.count(needle) == 1
        text = text.replace(needle,
            "  repcut_cycle_trace::begin(step_count_, top_in_clock_, top_in_reset_);\n" + needle)
        needle = "  step_timing_.total_ns += elapsed_ns_(stepBegin, finalUpdateEnd);"
        assert text.count(needle) == 1
        text = text.replace(needle, needle + "\n  repcut_cycle_trace::finish(\n"
            "      elapsed_ns_(inputLoadBegin, inputLoadEnd),\n"
            "      elapsed_ns_(earlyEvalBegin, earlyEvalEnd) + elapsed_ns_(normalEvalBegin, normalEvalEnd),\n"
            "      elapsed_ns_(earlyUpdateBegin, earlyUpdateEnd) + elapsed_ns_(finalUpdateBegin, finalUpdateEnd));")
        return text, []
    prefix = suffix.split("_", 1)[0]
    fn, begin, end, phase = PHASE_SPECS[prefix]
    found: list[int] = []

    def replace(match):
        part = int(match[1])
        body = match[0]
        needle = f"  partTimingStats->total_ns += elapsed_ns_({begin}, {end});"
        assert body.count(needle) == 1, (suffix, part)
        found.append(part)
        return body.replace(needle, needle +
            f"\n  repcut_cycle_trace::record({part}, {phase}, elapsed_ns_({begin}, {end}));")

    text = re.sub(rf"void WolviRepCutGrhSimSim::run_{fn}_part_(\d+)_\([^\n]+\) \{{.*?\n\}}",
                  replace, text, flags=re.S)
    return text, found


def instrument(text, suffix, *, check_all_parts=True):
    instrumented, found = _instrument_with_parts(text, suffix)
    if suffix != "common" and check_all_parts:
        assert sorted(found) == list(range(32)), (suffix, found)
    return instrumented


def instrument_package_sources(package_dir: Path, expected_parts: int = 32) -> list[tuple[str, str]]:
    suffixes = discover_suffixes(package_dir)
    seen_by_phase: dict[str, list[int]] = {"load": [], "eval": [], "update": []}
    outputs: list[tuple[str, str]] = []
    for suffix in suffixes:
        src = package_dir / f"wolvi_repcut_grhsim_sim_{suffix}.cpp"
        instrumented, found = _instrument_with_parts(src.read_text(), suffix)
        if suffix != "common":
            prefix = suffix.split("_", 1)[0]
            seen_by_phase[prefix].extend(found)
        outputs.append((suffix, instrumented))
    for prefix, parts in seen_by_phase.items():
        assert sorted(parts) == list(range(expected_parts)), (prefix, sorted(parts))
    return outputs
