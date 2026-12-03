"""Exercise F49's frontier rotation and guarded cleanup using small fixtures."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


def make_binary(gate, build, content):
    executable = gate.binary(build)
    executable.parent.mkdir(parents=True)
    executable.write_text(content)
    executable.chmod(0o700)
    (executable.parents[1] / "emu").symlink_to(executable)


def make_candidate(gate, work, name, unchanged):
    candidate = work / "candidate"
    (candidate / "tmp").mkdir(parents=True)
    (candidate / "round-id").write_text(name)
    output = work / "rounds" / name
    output.mkdir(parents=True)
    frontiers = gate.pairs("frontier")
    for model in frontiers:
        trial = candidate / model
        if model not in unchanged:
            make_binary(gate, trial, f"{name} {model}")
            evidence = (output / "complete/correctness-comparison.json" if model == "complete"
                        else trial / "correctness/comparison.json")
            evidence.parent.mkdir()
            evidence.write_text("{}")
        trial.mkdir(exist_ok=True)
        (trial / "partition.json").write_text("{}")
        (output / f"{model}-source-comparison.json").write_text("{}")

    paths = gate.round_paths(frontiers, candidate, unchanged)
    binaries, checksums = gate.register(paths)
    gate.publish(output / "verdict.json", {
        "verdict": "accept", "unchanged": sorted(unchanged), "binaries": binaries,
        "sha256": checksums,
        "evidence_sha256": gate.model_evidence(candidate, output, frontiers, unchanged),
    })
    return output


def check(gate):
    check_root = gate.inside(gate.WORK / "tmp")
    check_root.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="lifecycle-", dir=check_root) as directory:
        work = Path(directory) / "F49"
        archived = work / "builds/R00/single-clock"
        with patch.object(gate, "WORK", work):
            frontier = work / "frontier"
            make_binary(gate, frontier / "complete", "initial complete")
            make_binary(gate, archived, "archived single-clock")
            (frontier / "single-clock").symlink_to(os.path.relpath(archived, frontier))
            protected = (work / "builds/R00", work / "frozen/complete", work / "reference/complete",
                         work / "frozen/single-clock", work / "reference/single-clock")
            for path in protected:
                path.mkdir(parents=True, exist_ok=True)
            (protected[0] / "round-id").write_text("R00")

            gate.promote(make_candidate(gate, work, "R01", set()))
            first = work / "builds/R01"
            previous = work / "previous"
            gate.register({model: gate.binary(path) for model, path in gate.pairs("previous").items()})
            if (previous / "single-clock").resolve() != archived:
                raise ValueError("First promotion displaced the archived single-clock frontier")

            gate.promote(make_candidate(gate, work, "R02", {"single-clock"}))
            second = work / "builds/R02"
            expected = {
                "frontier": {"complete": second / "complete", "single-clock": first / "single-clock"},
                "previous": {model: first / model for model in gate.MODELS},
            }
            for pair, builds in expected.items():
                paths = gate.pairs(pair)
                if {model: path.resolve() for model, path in paths.items()} != builds:
                    raise ValueError(f"Unexpected {pair} after second promotion")
                gate.register({model: gate.binary(path) for model, path in paths.items()})

            discarded = make_candidate(gate, work, "R03", set())
            gate.discard(discarded)
            if ((work / "candidate").exists()
                    or not (discarded / "complete-partition.json").is_file()):
                raise ValueError("Discard failed to preserve evidence or remove the candidate")

            stale = work / "builds/R04"
            stale.mkdir()
            (stale / "round-id").write_text("R04")
            (work / "tmp").mkdir()
            gate.gc()
            if (stale.exists() or (work / "tmp").exists()
                    or not all(path.is_dir() for path in (*protected, archived, first, second))):
                raise ValueError("GC removed a protected build or retained disposable artifacts")
    print("PASS: F49 changed and unchanged promotion, discard and protected GC")
