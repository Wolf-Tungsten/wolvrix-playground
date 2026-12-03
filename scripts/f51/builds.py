"""Build and rotate the F51 complete model."""

from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory

from f48 import gate as shared
from models import NO_PGO, verify_model
from run_perf import digest, environment
from tuning import binary, read


CHECKPOINT = "xiangshan_grhsim.json"
FRONTIER = Path("frontier/complete")
PREVIOUS = Path("previous/complete")
FROZEN = Path("frozen/complete") / CHECKPOINT
REFERENCE = Path("reference/complete")
ROOT = shared.ROOT
ARCHIVE = ROOT / "ptmp/firrtl-ingest"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def install_initial(work, source, reference):
    """Install the F50 build and frozen inputs without copying the large artifacts."""
    source = source.resolve(strict=True)
    reference = reference.resolve(strict=True)
    frontier = shared.inside(work / FRONTIER, work)
    checkpoint = shared.inside(work / FROZEN, work)
    reference_link = work / REFERENCE
    (reference / "coremark-50k.json").resolve(strict=True)
    if not os.access(binary(source), os.X_OK):
        raise ValueError(f"Missing F50 emulator: {binary(source)}")
    (source / "model/nba-stats.json").resolve(strict=True)
    (source / CHECKPOINT).resolve(strict=True)
    if not checkpoint.exists():
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        os.link(source / CHECKPOINT, checkpoint)
    if not reference_link.exists() and not reference_link.is_symlink():
        reference_link.parent.mkdir(parents=True, exist_ok=True)
        reference_link.symlink_to(reference, target_is_directory=True)
    if reference_link.resolve(strict=True) != reference:
        raise ValueError(f"Unexpected frozen reference: {reference_link}")
    if not frontier.exists():
        frontier.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".initial-", dir=frontier.parent) as name:
            staging = Path(name)
            for artifact in ("model", "emu"):
                (staging / artifact).symlink_to(source / artifact, target_is_directory=True)
            staging.rename(frontier)
    return frontier


@contextmanager
def lifecycle_lock(work):
    """Serialize operations that read or rotate the frontier and candidates."""
    lock = shared.inside(work / "lifecycle.lock", work)
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def candidate_path(work, variant):
    if not NAME.fullmatch(variant):
        raise ValueError(f"Invalid variant name: {variant!r}")
    return shared.inside(work / "candidate" / variant, work)


def candidate_for(work, output, variant):
    candidate = candidate_path(work, variant)
    shared.check_candidate_owner(candidate, output, workspace=work)
    qualification = read(shared.inside(candidate / "qualification.json", work))
    executable = shared.inside(binary(candidate), work)
    if not os.access(executable, os.X_OK):
        raise ValueError(f"Missing executable for {variant}")
    if qualification["kind"] not in ("regen", "candidate"):
        raise ValueError(f"Invalid qualification for {variant}")
    if digest(executable) != qualification["sha256"]["emulator"]:
        raise ValueError(f"{variant}: emulator changed after the correctness check")
    return candidate


def compiler_identity():
    source = ROOT / "wolvrix"

    def git(*args):
        return subprocess.check_output(["git", "-C", str(source), *args], text=True).strip()

    return {"head": git("rev-parse", "HEAD"),
            "diff_sha256": hashlib.sha256(git("diff", "--binary", "HEAD").encode()).hexdigest(),
            "untracked": {name: digest(source / name) for name in
                          git("ls-files", "-z", "--others", "--exclude-standard").split("\0") if name}}


def emit_variables(switches):
    """Accept native --switch flags or F49 GRHSIM_CPP_* shell assignments."""
    variables = {"GRHSIM_CPP_ENABLE": "", "GRHSIM_CPP_DISABLE": ""}
    valued = {"GRHSIM_CPP_SPARSE_COMPUTE_BYTES", "GRHSIM_CPP_SMALL_NEXT_ARRAY_BYTES",
              "GRHSIM_CPP_COMPUTE_INLINE_MAX_LINES"}
    feature_list = re.compile(r"[A-Za-z0-9_.:,+ -]*")
    flags = {"GRHSIM_CPP_ENABLE": [], "GRHSIM_CPP_DISABLE": []}
    for token in shlex.split(switches):
        key, equality, value = token.partition("=")
        if equality and key in variables.keys() | valued and feature_list.fullmatch(value):
            variables[key] = value
        elif not equality and token.startswith("--") and NAME.fullmatch(token[2:]):
            key = "GRHSIM_CPP_DISABLE" if token.startswith("--no-") else "GRHSIM_CPP_ENABLE"
            flags[key].append(token[5:] if key.endswith("DISABLE") else token[2:])
        else:
            raise ValueError(f"Invalid EMIT_SWITCHES entry: {token!r}")
    for key, values in flags.items():
        variables[key] = " ".join(part for part in (variables[key], *values) if part)
    return variables


def make_target(make, target, variables, scratch, log):
    command = [*make, "--no-print-directory", "-f", "scripts/f49/Makefile",
               "-f", "scripts/f51/build.mk", target,
               *(f"{key}={value}" for key, value in (variables | NO_PGO).items())]
    env = environment()
    scratch.mkdir(parents=True, exist_ok=True)
    env.update(TMPDIR=str(scratch), CCACHE_DIR=str(variables["F51_BUILD_CACHE"]),
               CCACHE_TEMPDIR=str(scratch), CCACHE_NOSTATS="true")
    with log.open("a", buffering=1) as stream:
        print(shlex.join(command), file=stream)
        try:
            subprocess.run(command, cwd=ROOT, env=env, stdout=stream,
                           stderr=subprocess.STDOUT, check=True)
        except subprocess.CalledProcessError as error:
            raise ValueError(f"{target} failed with exit {error.returncode}; see {log}") from error


def build_candidate(work, output, variant, *, regen, make, emit_switches="",
                    emu_optimize="", make_vars=None):
    candidate = candidate_path(work, variant)
    if candidate.exists():
        raise ValueError(f"Variant already exists: {candidate}")
    candidate.parent.mkdir(exist_ok=True)
    if sum(path.is_dir() for path in candidate.parent.iterdir()) >= 3:
        raise ValueError("At most three F51 variants may coexist")

    switches = emit_variables(emit_switches)
    if any(char in emu_optimize for char in ('\n', '\r', '$', '`', '"', '\\')):
        raise ValueError("EMU_OPTIMIZE must be a plain list of compiler flags")
    compiler = shared.inside(output / "compiler", work)
    package = compiler / "compiler-package"
    marker = compiler / "source.json"
    identity = compiler_identity()
    if marker.exists() and read(marker) != identity:
        raise ValueError(f"Compiler sources changed during {output.name}; use a new ROUND")

    logs = shared.inside(output / "build" / variant, work)
    logs.mkdir(parents=True, exist_ok=True)
    scratch = candidate / "tmp"
    inputs = ARCHIVE / "F49/inputs"
    variables = dict(make_vars or {}) | switches | {
        "F51_BUILD_CACHE": work / "compiler-cache/ccache",
        "F51_COMPILER": compiler,
        "F51_COMPILER_BUILD": work / "compiler-cache/skbuild",
        "F51_EMU_OPTIMIZE": emu_optimize,
        "F49_COMPLETE_BUILD": candidate,
        "F49_COMPLETE_LOG": logs,
        "F49_COMPLETE_PACKAGE": package,
        "F49_COMPLETE_SOURCES": inputs / "event-sources.json",
        "F49_GENERATED_SRC": inputs / "generated-src/grh",
        "F49_NBA_CHECKPOINT": work / FROZEN,
        "F49_REFERENCE": work / REFERENCE,
        "RTL_BUILD": inputs / "rtl-build",
    }
    if not (marker.is_file() and (package / "wolvrix/_wolvrix.so").is_file()):
        compiler.mkdir(exist_ok=True)
        make_target(make, "_f51-compiler", variables, compiler / "tmp", compiler / "make.log")
        if identity != compiler_identity():
            raise ValueError("Compiler sources changed during the package build")
        marker.unlink(missing_ok=True)
        shared.publish(marker, identity, workspace=work)

    candidate.mkdir()
    (candidate / "round-id").write_text(output.name + "\n")
    try:
        make_target(make, "_f51-regen" if regen else "_f51-emit",
                    variables, scratch, logs / "emit.log")
        model = candidate / "model"
        if not (model / "nba-stats.json").is_file():
            raise ValueError(f"{model}: expected an F50 NBA complete model")
        generation = read(model / "generation-identity.json")
        if generation["emit"]["model"] != "event":
            raise ValueError(f"{model}: expected an event model")
        extension = package / "wolvrix/_wolvrix.so"
        if not any(Path(library["path"]).resolve() == extension for library in generation["loaded_libraries"]):
            raise ValueError(f"{model}: emission did not load the compiler built for {output.name}")
        if regen:
            if generation["kind"] != "original-firrtl-mixed":
                raise ValueError(f"{model}: expected generation from FIRRTL and SystemVerilog")
            source = read(ARCHIVE / "F50/complete/model/generation-identity.json")
            if {key: value["sha256"] for key, value in source["inputs"].items()} != {
                    key: value["sha256"] for key, value in generation["inputs"].items()}:
                raise ValueError(f"{model}: FIRRTL inputs differ from the F50 model")
            checkpoint_hash = digest(candidate / CHECKPOINT)
        else:
            if (generation["kind"] != "checkpoint-reemit" or
                    not Path(generation["inputs"]["checkpoint"]["path"]).samefile(work / FROZEN)):
                raise ValueError(f"{model}: expected a re-emit of the frozen NBA checkpoint")
            checkpoint_hash = generation["inputs"]["checkpoint"]["sha256"]

        compile_target = "_f51-compile" if emu_optimize else "complete-compile"
        make_target(make, compile_target, variables, scratch, logs / "compile.log")
        make_target(make, "complete-trace", variables, scratch, logs / "trace.log")
        verify_model(logs / "xs_grhsim_f49-r00a.log", work / REFERENCE,
                     logs / "correctness-comparison.json")
        shared.publish(candidate / "qualification.json", {
            "kind": "regen" if regen else "candidate",
            "sha256": {"checkpoint": checkpoint_hash, "emulator": digest(binary(candidate))},
        }, workspace=work)
    except BaseException:
        shutil.rmtree(candidate)
        raise
    return candidate


def discard(work, output):
    root = shared.inside(work / "candidate", work)
    for candidate in root.glob("*"):
        if not NAME.fullmatch(candidate.name) or candidate.is_symlink() or not candidate.is_dir():
            continue
        owner = shared.inside(candidate / "round-id", work)
        if owner.is_file() and owner.read_text().strip() == output.name:
            shutil.rmtree(candidate)
    print(f"Discarded remaining variants for {output.name}")


def promote(work, output, variant):
    report = read(shared.inside(output / "verdict.json", work))
    if report["variant"] != variant or report["verdict"] != "accept":
        raise ValueError(f"Promotion requires an accepted verdict for {variant}")
    candidate = candidate_for(work, output, variant)
    frontier = shared.inside(work / FRONTIER, work)
    previous = shared.inside(work / PREVIOUS, work)
    frozen_checkpoint = shared.inside(work / FROZEN, work)
    qualification = read(candidate / "qualification.json")
    regen = qualification["kind"] == "regen"
    for side, model in (("frontier", frontier), ("candidate", candidate)):
        executable = binary(model).resolve(strict=True)
        if (str(executable) != report["binaries"][side] or
                digest(executable) != report["sha256"][side]):
            raise ValueError(f"{side}: emulator differs from the accepted run")
    checkpoint = shared.inside(candidate / CHECKPOINT, work) if regen else frozen_checkpoint
    if digest(checkpoint) != qualification["sha256"]["checkpoint"]:
        raise ValueError(f"{variant}: checkpoint changed after the correctness check")

    alias = candidate / "emu/emu"
    if not alias.is_symlink() or not alias.samefile(binary(candidate)):
        raise ValueError(f"Unexpected emulator alias: {alias}")
    if alias.readlink() != Path("grhsim-compile/emu"):
        pending = alias.with_name(".emu.pending")
        pending.symlink_to("grhsim-compile/emu")
        pending.replace(alias)

    previous.parent.mkdir(parents=True, exist_ok=True)
    # Track completed renames so a failed rotation restores the accepted inputs.
    with TemporaryDirectory(prefix=".promotion-", dir=work) as name:
        staging = Path(name)
        if regen:
            os.link(frozen_checkpoint, staging / "old-checkpoint")
            os.link(checkpoint, staging / "new-checkpoint")
        moves = []
        try:
            if previous.exists():
                previous.rename(staging / "old-previous")
                moves.append((previous, staging / "old-previous"))
            frontier.rename(previous)
            moves.append((frontier, previous))
            candidate.rename(frontier)
            moves.append((candidate, frontier))
            if regen:
                (staging / "new-checkpoint").replace(frozen_checkpoint)
        except BaseException:
            for source, destination in reversed(moves):
                destination.rename(source)
            if regen:
                (staging / "old-checkpoint").replace(frozen_checkpoint)
            raise
    discard(work, output)
    print(f"Promoted {variant} to {frontier}")


def check_lifecycle(work):
    """Exercise installation, rotation, checkpoint replacement and discard."""
    def make_model(build, name):
        executable = binary(build)
        executable.parent.mkdir(parents=True)
        executable.write_text(name)
        executable.chmod(0o700)
        (build / "emu/emu").symlink_to(executable)

    def qualify(name, round_name, *, regen=False):
        candidate = candidate_path(work, name)
        make_model(candidate, name)
        (candidate / "round-id").write_text(round_name)
        checkpoint = candidate / CHECKPOINT if regen else frozen
        if regen:
            checkpoint.write_text("regenerated checkpoint")
        shared.publish(candidate / "qualification.json", {
            "kind": "regen" if regen else "candidate",
            "sha256": {"checkpoint": digest(checkpoint), "emulator": digest(binary(candidate))},
        }, workspace=work)
        return candidate

    def accept(output, variant, candidate):
        paths = {"frontier": binary(frontier).resolve(), "candidate": binary(candidate).resolve()}
        shared.publish(output / "verdict.json", {
            "verdict": "accept", "variant": variant,
            "binaries": {side: str(path) for side, path in paths.items()},
            "sha256": {side: digest(path) for side, path in paths.items()},
        }, workspace=work)

    with TemporaryDirectory(prefix="lifecycle-", dir=work) as directory:
        scratch = Path(directory)
        work = scratch / "F51"
        source = scratch / "F50/complete"
        make_model(source, "F50 model")
        (source / "model").mkdir()
        (source / "model/nba-stats.json").write_text("{}")
        (source / CHECKPOINT).write_text("initial checkpoint")
        reference = scratch / "F49/reference/complete"
        reference.mkdir(parents=True)
        (reference / "coremark-50k.json").write_text("{}")
        frontier = install_initial(work, source, reference)
        frozen = work / FROZEN
        assert frozen.samefile(source / CHECKPOINT)
        assert binary(frontier).samefile(binary(source))
        assert (work / REFERENCE).resolve() == reference

        first = work / "rounds/R01"
        first.mkdir(parents=True)
        variant = qualify("trial", first.name)
        alternate = qualify("alternate", first.name)
        accept(first, variant.name, variant)
        # A modified candidate must not rotate the frontier.
        binary(variant).write_text("modified")
        try:
            promote(work, first, variant.name)
        except ValueError:
            pass
        else:
            raise AssertionError("Promotion accepted a candidate modified after correctness")
        assert binary(frontier).samefile(binary(source))
        binary(variant).write_text(variant.name)
        promote(work, first, variant.name)
        assert frozen.samefile(source / CHECKPOINT)
        assert not alternate.exists()
        assert binary(work / PREVIOUS).samefile(binary(source))
        assert binary(frontier).read_text() == "trial"
        assert (frontier / "emu/emu").samefile(binary(frontier))

        second = work / "rounds/R02"
        second.mkdir()
        regenerated = qualify("regenerated", second.name, regen=True)
        accept(second, regenerated.name, regenerated)
        promote(work, second, regenerated.name)
        assert binary(work / PREVIOUS).read_text() == "trial"
        assert binary(frontier).read_text() == "regenerated"
        assert frozen.samefile(frontier / CHECKPOINT)
        assert (source / CHECKPOINT).read_text() == "initial checkpoint"
        assert frozen.read_text() == "regenerated checkpoint"
        assert install_initial(work, source, reference) == frontier
        assert frozen.read_text() == "regenerated checkpoint"

        third = work / "rounds/R03"
        third.mkdir()
        discarded = qualify("discarded", third.name)
        other_round = qualify("other-round", "R04")
        discard(work, third)
        assert not discarded.exists() and other_round.is_dir()
        assert binary(frontier).read_text() == "regenerated"
    print("PASS: F51 build installation, qualified promotion, checkpoint rotation, and discard")
