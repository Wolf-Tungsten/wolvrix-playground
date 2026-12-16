"""Hash all Difftest commit records and locate the CoreMark timer reads."""

import hashlib
import json
from pathlib import Path
import re
import sys


COMMIT = re.compile(rb"\[(\d+)\] commit pc ([0-9a-f]+) inst ([0-9a-f]+) wen (\d) dst (\d+) data ([0-9a-f]+) idx ([^\n]+)\n")


def trace(path):
    digest = hashlib.sha256()
    reads = []
    records = 0
    with path.open("rb") as source:
        for line in source:
            match = COMMIT.search(line)
            if not match:
                if b"] commit pc " in line:
                    raise ValueError(f"{path}: malformed commit at {records}")
                continue
            if int(match[1]) != records:
                raise ValueError(f"{path}: non-contiguous commit at {records}")
            digest.update(match[0])
            if int(match[2], 16) in (0x80001c84, 0x80001c42):
                reads.append({"index": records, "pc": match[2].decode(), "data": int(match[6], 16)})
            records += 1
    if not records or len(reads) != 3:
        raise ValueError(f"{path}: check commit format or timer reads: {records}, {reads}")
    return {"commits": records, "sha256": digest.hexdigest(), "timer_reads": reads,
            "elapsed_ticks": reads[2]["data"] - reads[1]["data"]}


if __name__ == "__main__":
    directory, reference = map(Path, sys.argv[1:])
    result = trace(directory / "emu.log")
    (directory / "trace.json").write_text(json.dumps(result, indent=2) + "\n")
    if directory != reference and result != json.loads((reference / "trace.json").read_text()):
        raise ValueError(f"{directory}: commit stream differs from {reference}: {result}")
    print(json.dumps(result))
