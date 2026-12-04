"""Compile an F51 R05 candidate from the frontier's emitted sources."""

import argparse
import os
from pathlib import Path
import shutil

import builds
from run_gate import MACHINE, required_variant
from timing import round_timing


def recompile(work, output, variant, args, flags):
    candidate = builds.candidate_path(work, variant)
    if candidate.exists():
        raise ValueError(f"Variant already exists: {candidate}")
    candidate.parent.mkdir(exist_ok=True)
    if sum(path.is_dir() for path in candidate.parent.iterdir()) >= 3:
        raise ValueError("At most three F51 variants may coexist")

    frontier = work / builds.FRONTIER
    model = frontier / "model"
    generation = builds.read(model / "generation-identity.json")
    checkpoint = generation["inputs"]["checkpoint"]
    if (generation["kind"] != "checkpoint-reemit" or generation["emit"]["model"] != "event"
            or not Path(checkpoint["path"]).samefile(work / builds.FROZEN)):
        raise ValueError(f"{model}: expected an event model from the frozen NBA checkpoint")

    cpu = MACHINE["measurement_cpu"]
    cpus = sorted(os.sched_getaffinity(0) - {cpu})
    if not cpus:
        raise ValueError("No CPUs available for builds outside the measurement CPU")
    archive = builds.ARCHIVE / "F49"
    inputs = archive / "inputs"
    logs = builds.shared.inside(output / "build" / variant, work)
    logs.mkdir(parents=True, exist_ok=True)
    variables = {
        "PYTHON": args.python,
        "JOBS": args.jobs,
        "CPU": cpu,
        "BUILD_CPUS": ",".join(map(str, cpus)),
        "LOCK": archive / f"locks/cpu{cpu}.lock",
        "RTL_BUILD": inputs / "rtl-build",
        "F51_BUILD_CACHE": work / "compiler-cache/ccache",
        "F51_EMU_OPTIMIZE": flags,
        "F49_COMPLETE_BUILD": candidate,
        "F49_COMPLETE_LOG": logs,
        "F49_COMPLETE_SOURCES": inputs / "event-sources.json",
        "F49_GENERATED_SRC": inputs / "generated-src/grh",
        "F49_REFERENCE": work / builds.REFERENCE,
    }

    candidate.mkdir()
    try:
        (candidate / "round-id").write_text(output.name + "\n")
        # Generated inputs are read-only during compilation. Each candidate gets
        # its own directory for the PCH, objects and archive.
        shutil.copytree(model, candidate / "model", copy_function=os.link,
                        ignore=shutil.ignore_patterns("*.o", "*.a", "*.pch"))
        shutil.copy2(frontier / "generation-identity.json", candidate)
        builds.make_target([args.make], "_f51-compile", variables, candidate / "tmp",
                           logs / "compile.log")
        alias = candidate / "emu/emu"
        executable = builds.binary(candidate)
        if not alias.is_symlink() or not alias.samefile(executable):
            raise ValueError(f"Unexpected emulator alias: {alias}")
        alias.unlink()
        alias.symlink_to("grhsim-compile/emu")
        builds.make_target([args.make], "complete-verify", variables, candidate / "tmp",
                           logs / "verify.log")
        builds.shared.publish(candidate / "qualification.json", {
            "kind": "candidate",
            "sha256": {"checkpoint": checkpoint["sha256"], "emulator": builds.digest(executable)},
        }, workspace=work)
    except BaseException:
        shutil.rmtree(candidate)
        raise
    print(f"Qualified {candidate}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--make", required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--jobs", type=int, required=True)
    args = parser.parse_args()
    if os.environ.get("F51_ROUND") != "R05":
        parser.error("Set ROUND=R05")
    flags = os.environ.get("F51_EMU_OPTIMIZE", "")
    if not flags.strip() or any(char in flags for char in ('\n', '\r', '$', '`', '"', '\\')):
        parser.error("Set EMU_OPTIMIZE to a plain list of compiler flags")
    work = args.work.resolve()
    try:
        variant = required_variant()
        output = builds.shared.inside(work / "rounds/R05", work)
        with round_timing(output, "candidate", MACHINE), builds.lifecycle_lock(work):
            recompile(work, output, variant, args, flags)
    except (KeyError, OSError, ValueError) as error:
        parser.exit(1, f"F51 R05 candidate: {error}\n")


if __name__ == "__main__":
    main()
