"""Register the frozen F53 baseline and publish accepted frontier binaries."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import sys

from round_clock import RoundClock, publish, read
from static_count import comparison


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "ptmp/firrtl-ingest"
EVENT_ELF = Path("emu/grhsim-compile/emu")
R18 = ARCHIVE / "F51/frontier/complete"
R18_VERDICT = ARCHIVE / "F51/rounds/R18/verdict.json"
GSIM_BUILD = ARCHIVE / "F49/gsim/build-identity.json"
F49_REFERENCE = ARCHIVE / "F49/reference/complete"
CALIBRATION_KEYS = ("noise_floor_pct", "cycles_noise_floor_pct")


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_binary(path, record):
    require(path.is_file() and os.access(path, os.X_OK), f"Missing executable {path}")
    require(digest(path) == record["sha256"], f"Binary hash differs for {path}")


def static_identity(report, side, executable):
    record = report[side]
    require(Path(record["path"]).resolve() == executable.resolve(), f"Static report points to a different {side} ELF")
    require(type(record["instructions"]) is int and record["instructions"] > 0,
            f"Invalid {side} instruction count")
    verify_binary(executable, record)
    return {key: record[key] for key in ("path", "sha256", "instructions")}


def matching_sample(report, checksums):
    require(report["registration"]["sha256"] == checksums, "Sample hashes differ from the registered ELFs")
    require(report["batches"] and all(batch["complete"] for batch in report["batches"]),
            "Sample report needs complete batches")


def check_round_dir(work, directory):
    require(directory.parent == work / "rounds" and re.fullmatch(r"R\d+", directory.name),
            f"Expected an F53 round directory under {work / 'rounds'}")


@contextmanager
def frontier_lock(work, mode=fcntl.LOCK_EX):
    with (work / "frontier.lock").open("a") as stream:
        fcntl.flock(stream, mode)
        yield work / "frontier.json"


def performance_baseline(directory, accepted, event_hash, gsim_hash):
    local = directory / "baseline.json"
    if local.is_file():
        measured = read(local)
        if measured["verdict"] == "valid":
            matching_sample(measured, {"frontier": event_hash, "gsim": gsim_hash})
            return {"source": str(local), "kind": "r00",
                    "median_wall_s": measured["median_wall_s"]}
    # F51 R18 measured the exact two frozen binaries in the same valid batch.
    require(accepted["sha256"]["gsim"] == gsim_hash and any(
        batch["complete"] and batch.get("void") is False for batch in accepted["batches"]
    ), "F51 R18 needs a valid paired baseline for the frozen GSIM ELF")
    return {"source": str(R18_VERDICT), "kind": "f51-r18",
            "median_wall_s": {"frontier": accepted["summary"]["candidate"]["wall_s"]["median"],
                              "gsim": accepted["summary"]["gsim"]["wall_s"]["median"]}}


def register(work, directory):
    require(directory.name == "R00", "Register the initial baseline through R00")
    with frontier_lock(work) as path:
        if path.exists():
            return read(path)
        clock = RoundClock(directory)
        require(clock.status()["state"] == "active", "R00 must be active to register its baseline")
        static = read(directory / "static.json")
        gsim_build = read(GSIM_BUILD)["emulator"]
        gsim = static_identity(static, "gsim", GSIM_BUILD.parents[1] / gsim_build["path"])
        event = static_identity(static, "event", R18 / EVENT_ELF)
        qualification = read(R18 / "qualification.json")["sha256"]
        accepted = read(R18_VERDICT)
        require(accepted["verdict"] == "accept" and event["sha256"] == accepted["sha256"]["candidate"]
                == qualification["emulator"], "Event ELF differs from the accepted F51 R18 build")
        require(gsim["sha256"] == gsim_build["sha256"], "GSIM ELF differs from its F49 build identity")

        baseline = performance_baseline(directory, accepted, event["sha256"], gsim["sha256"])
        calibration = read(directory / "calibrate.json")
        require(calibration["verdict"] == "calibrated", "R00 needs its completed A/A calibration")
        matching_sample(calibration, dict.fromkeys(("frontier-a", "frontier-b"), event["sha256"]))
        noise = {key: calibration[key] for key in CALIBRATION_KEYS}
        require(all(math.isfinite(value) and value >= 0 for value in noise.values()),
                "Invalid A/A calibration thresholds")

        snapshot = work / "baseline/event" / EVENT_ELF
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        staged_elf = snapshot.with_suffix(".pending")
        shutil.copy2(R18 / EVENT_ELF, staged_elf)
        verify_binary(staged_elf, event)
        staged_elf.replace(snapshot)
        harness = snapshot.parents[1] / "emu"
        if not harness.is_symlink():
            harness.symlink_to(snapshot.relative_to(harness.parent))
        require(harness.resolve() == snapshot, "R00 harness points to a different ELF")
        current = {**event, "path": str(snapshot), "round": "R00", "variant": "F51-R18"}
        state = {"current": current, "baseline": {"event": current, "gsim": gsim, "noise": noise,
                                                   "objdump": static["objdump"],
                                                   "performance": baseline,
                                                   "checkpoint_sha256": qualification["checkpoint"]}}
        with clock.lock():
            record = read(clock.record_path)
            require(clock.status_locked(record)["state"] == "active", "R00 expired before registration")
            publish(path, state)
            if clock.remaining(record) <= 0:
                path.unlink()
                clock.status_locked(record)
                raise ValueError("R00 expired during registration")
        return state


def verify_qualification(candidate, event):
    qualification = read(candidate / "qualification.json")
    require(qualification["kind"] == "candidate" and qualification["sha256"]["emulator"] == event["sha256"],
            "CoreMark qualification belongs to a different candidate ELF")
    correctness = candidate / "logs/correctness-comparison.json"
    require(Path(qualification["correctness"]).resolve() == correctness and
            digest(correctness) == qualification["sha256"]["correctness"],
            "Candidate correctness report differs from qualification")
    report = read(correctness)
    require(report["correctness_ok"] is True and report["difftest"] is True and
            Path(report["reference"]).resolve() == F49_REFERENCE.resolve(),
            "Candidate needs the frozen F49 CoreMark difftest")
    return qualification["sha256"]["correctness"]


def promotion_evidence(directory, variant, state):
    candidate = directory / "candidate" / variant
    require(candidate.resolve() == candidate, "Candidate directory must belong to the current round")
    before = state["current"]
    static = read(directory / "static.json")
    event = static_identity(static, "event", candidate / EVENT_ELF)
    baseline = state["baseline"]
    require(static["objdump"] == baseline["objdump"] and all(
        static["gsim"][field] == baseline["gsim"][field] for field in ("path", "sha256", "instructions")
    ), "Candidate needs the frozen GSIM ELF and objdump version")
    require(event["instructions"] < before["instructions"], "Candidate must reduce static instructions")
    correctness_sha256 = verify_qualification(candidate, event)
    sample_path = directory / "sample.json"
    sample = read(sample_path)
    matching_sample(sample, {"frontier": before["sha256"], "candidate": event["sha256"]})
    require(all(sample[key] == baseline["noise"][key] for key in CALIBRATION_KEYS),
            "Sample must use the registered A/A thresholds")
    require(sample["verdict"] in ("improved", "within-noise"),
            f"Candidate performance verdict is {sample['verdict']}")
    return {"previous": before, "current": {**event, "round": directory.name, "variant": variant},
            "static": comparison(event["instructions"], baseline["gsim"]["instructions"]),
            "performance": sample["verdict"], "sha256": {"sample": digest(sample_path),
                "static": digest(directory / "static.json"), "correctness": correctness_sha256}}


def promote(work, directory, variant, decision_path):
    require(directory.name != "R00" and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", variant),
            "Use a candidate variant in a round after R00")
    with frontier_lock(work) as path:
        state = read(path)
        clock = RoundClock(directory)
        status = clock.status()
        if status["state"] == "active":
            verify_binary(Path(state["current"]["path"]), state["current"])
            evidence = promotion_evidence(directory, variant, state)
            decision = read(decision_path)
            require(decision["verdict"] == "accept" and decision["variant"] == variant,
                    "The reviewed decision must accept this candidate")
            proposed = directory / "promotion.json"
            publish(proposed, {**decision, "promotion": evidence})
            status = clock.finish(proposed)
        require(status["state"] == "finished", "Round expired before its promotion decision")
        accepted = read(clock.verdict_path)
        evidence = accepted.get("promotion", {})
        update = evidence.get("current", {})
        require(accepted["verdict"] == "accept" and update.get("variant") == variant,
                "Round has no finalized promotion for this variant")
        if state["current"] != update:
            # Completing the pointer update after a crash uses the accepted verdict.
            # It must still advance the same previous frontier.
            require(state["current"] == evidence["previous"], "The F53 frontier advanced to another candidate")
            verify_binary(Path(update["path"]), update)
            state["current"] = update
            publish(path, state)
        return state


def resolve(work, field):
    with frontier_lock(work, fcntl.LOCK_SH) as path:
        state = read(path)
        record = state["baseline"]["gsim"] if field == "gsim" else state["current"]
        verify_binary(Path(record["path"]), record)
        return record["path" if field in ("event", "gsim") else field]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("register", "resolve", "promote"):
        command = commands.add_parser(name)
        command.add_argument("--work", required=True, type=Path)
        if name != "resolve":
            command.add_argument("--round-dir", required=True, type=Path)
    commands.choices["resolve"].add_argument("--field", choices=("event", "gsim", "sha256", "instructions"),
                                               default="event")
    commands.choices["promote"].add_argument("--variant", required=True)
    commands.choices["promote"].add_argument("--decision", type=Path)
    args = parser.parse_args()
    try:
        work = args.work.resolve(strict=True)
        if args.action == "resolve":
            print(resolve(work, args.field))
            return 0
        directory = args.round_dir.resolve(strict=True)
        check_round_dir(work, directory)
        if args.action == "register":
            state = register(work, directory)
        else:
            state = promote(work, directory, args.variant, args.decision or directory / "decision.json")
        print(state["current"]["path"])
    except (KeyError, OSError, TypeError, ValueError) as error:
        print(f"frontier: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
