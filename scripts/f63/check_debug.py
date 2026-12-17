"""Check the F63 profile-use binary against the pre-feature commit stream."""

import hashlib
import json
from pathlib import Path
import re
import sys

from measure import ENDPOINT, workload
from trace import COMMIT, trace


def require(ok, message):
    if not ok:
        raise ValueError(message)


def suffix(path, after=None):
    digest = hashlib.sha256()
    start = index = None
    active = after is None
    with path.open("rb") as log:
        for line in log:
            if after and f"Capturing GRHSIM snapshot at guest cycle {after}".encode() in line:
                require(not active, f"{path}: duplicate snapshot")
                active = True
            if not active or b"] commit pc " not in line:
                continue
            record = COMMIT.search(line)
            require(record, f"{path}: malformed commit")
            if start is None:
                start = index = int(record[1])
            require(index == int(record[1]), f"{path}: gap at commit {index}")
            digest.update(record[0])
            index += 1
    require(start and index, f"{path}: missing commit suffix")
    return {"first": start, "count": index - start, "sha256": digest.hexdigest()}


def check(run, test, golden, chain):
    ref = json.loads((golden / "trace.json").read_text())
    traced = run / "trace/grhsim"
    for path in (traced, test / "save"):
        require(trace(path / "emu.log") == ref, f"{path}: commit stream changed")
    expected = suffix(test / "save/emu.log", after=150000)
    require(expected == suffix(test / "load/emu.log"), "restored commit suffix differs")
    require(expected["first"] + expected["count"] == ref["commits"], "incomplete suffix")
    dram = (golden / "dramsim3.json").read_bytes()
    for path in (traced, *(test / name for name in ["save", "load", "wave", "full"])):
        log = (path / "emu.log").read_bytes()
        require(b"HIT GOOD TRAP at pc = 0x80001ca0" in log and
                b"Core-0 instrCnt = 663,692, cycleCnt = 302,639" in log and
                b"Seed=0 Guest cycle spent: 302,645" in log, f"{path}: incorrect endpoint")
        require((path / "dramsim3.json").read_bytes() == dram, f"{path}: different DRAM statistics")
        if path.name in ("full", "load"):
            require(re.search(rb"Restored DRAMsim3 at tick 150000 from [1-9]\d* events", log) and
                    b"model cycleCnt = 149995\n" in log, f"{path}: missing restore")
        if path.name in ("wave", "full"):
            require((path / "trace.fst").stat().st_size > 0, f"{path}: missing wave")
        else:
            require(not list(path.glob("*.fst")), f"{path}: unsolicited waveform")
    result = workload(test / "wave", "emu.log")
    require(tuple(result[k] for k in ["instrCnt", "cycleCnt", "guest_cycles", "coremark_ms"]) ==
            ENDPOINT["grhsim"], "wave-enabled endpoint differs")
    # The resumed guest has already printed its startup banner.
    log = (test / "full/emu.log").read_bytes()
    for key, crc in result["crc"].items():
        require(re.search(key.encode() + rb"\s*:\s*0x" + crc.encode(), log), f"resumed {key} mismatch")
    require(re.search(rb"Total time \(ms\)\s*:\s*2515", log), "resumed timer mismatch")
    report = {"commits": ref, "restored_suffix": expected, "wave": result,
              "snapshot_bytes": (test / "save/guest.snapshot").stat().st_size,
              "dram_sha256": hashlib.sha256(dram).hexdigest()}
    if chain:
        again, reload = test / "again/emu.log", test / "reload/emu.log"
        require(suffix(again) == expected, "recording a second snapshot changed the replay")
        second = suffix(again, after=220000)
        require(second == suffix(reload), "second restored commit suffix differs")
        require(b"Restored DRAMsim3 at tick 220000 " in reload.read_bytes(), "missing second DRAM restore")
        for path in (again, reload):
            require((path.parent / "dramsim3.json").read_bytes() == dram, "second DRAM statistics differ")
            require(b"Core-0 instrCnt = 663,692, cycleCnt = 302,639" in path.read_bytes(), "wrong second endpoint")
        report["second_suffix"] = second
    output = "chain.json" if chain else "validation.json"
    (test / output).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:4]), chain=sys.argv[4:] == ["--chain"])
