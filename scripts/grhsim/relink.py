"""Relink compiled F54 model objects in original and fixed shuffled order."""

import argparse
import hashlib
import json
from pathlib import Path
import random
import shlex
import subprocess


ARCHIVE = "libgrhsim_SimTop.a"
SEEDS = (43, 44)
DIFFTEST = Path(__file__).resolve().parents[2] / "testcase/xiangshan/difftest"


def archive_members(ar, archive):
    return subprocess.check_output([ar, "t", archive], text=True).splitlines()


def link_arguments(log):
    record = log.read_text().splitlines()[-1].split("|", maxsplit=5)
    if len(record) != 6 or record[4] != "0":
        raise ValueError(f"No successful link record at the end of {log}")
    arguments = shlex.split(record[5])
    if len(arguments) < 4 or arguments[-2] != "-o" or Path(arguments[-1]).name != "emu":
        raise ValueError(f"No emulator link command at the end of {log}")
    return arguments


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def model_orders(members):
    yield "original", None, members
    for seed in SEEDS:
        shuffled = members.copy()
        random.Random(seed).shuffle(shuffled)
        yield f"shuffle-{seed}", seed, shuffled


def relink(args):
    base_archive = args.model / ARCHIVE
    base_link = link_arguments(args.command_log)
    library_index = base_link.index(str(base_archive))
    harness = base_link[1:library_index]
    if not harness or not all(Path(obj).is_absolute() and Path(obj).is_file() and obj.endswith(".o")
                              for obj in harness):
        raise ValueError("The emulator link's harness objects are unavailable")
    ldflags = base_link[library_index + 1:-2]
    base_emu = Path(base_link[-1])
    base_hash = sha256(base_emu)
    original_members = archive_members(args.ar, base_archive)
    if not original_members or len(set(original_members)) != len(original_members):
        raise ValueError("The model archive must contain unique object names")
    for obj in original_members:
        if Path(obj).name != obj or not obj.endswith(".o") or not (args.model / obj).is_file():
            raise ValueError(f"The model object is unavailable: {obj}")

    summary = {"source_elf": str(base_emu), "source_sha256": base_hash, "seeds": SEEDS,
               "harness_objects": len(harness), "model_objects": len(original_members), "links": {}}
    for label, seed, members in model_orders(original_members):
        output = args.out / label
        output.mkdir()
        archive = output / base_archive.name
        emu = output / "emu"
        (output / "archive-order.txt").write_text("\n".join(members) + "\n")
        subprocess.run([args.ar, "rcs", archive, *members], cwd=args.model, check=True)
        if archive_members(args.ar, archive) != members:
            raise ValueError(f"Unexpected archive member order for {label}")

        command_log = output / "commands.time"
        timed_cxx = shlex.join(["/usr/bin/time", "-a", "-o", str(command_log),
                               "-f", "%e|%U|%S|%M|%x|%C", base_link[0]])
        with (output / "make.log").open("w") as log:
            subprocess.run([
                args.make, "--no-print-directory", "-C", DIFFTEST, "grhsim-build-emu",
                f"--old-file={archive}", f"BUILD_DIR={output}", f"GRHSIM_MODEL_DIR={args.model}",
                f"GRHSIM_MODEL_LIB={archive}", f"GRHSIM_EMU_TARGET={emu}",
                f"GRHSIM_EMU_OBJS={shlex.join(harness)}", f"GRHSIM_LDFLAGS={shlex.join(ldflags)}",
                f"CXX={timed_cxx}",
            ], stdout=log, stderr=subprocess.STDOUT, check=True)
        expected = base_link.copy()
        expected[library_index] = str(archive)
        expected[-1] = str(emu)
        if len(command_log.read_text().splitlines()) != 1 or link_arguments(command_log) != expected:
            raise ValueError(f"Expected just the recorded link command for {label}")
        digest = sha256(emu)
        if seed is None and digest != base_hash:
            raise ValueError("Original order did not reproduce the cold build ELF")
        summary["links"][label] = {"seed": seed, "elf": str(emu), "sha256": digest,
                                   "link_arguments_verified": True}
        print(f"{label}: {digest}  {emu}", flush=True)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--command-log", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--make", required=True)
    parser.add_argument("--ar", required=True)
    relink(parser.parse_args())


if __name__ == "__main__":
    main()
