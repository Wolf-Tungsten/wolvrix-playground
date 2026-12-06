#!/usr/bin/env python3
"""Compare the plain reference and frozen XiangShan FIRRTL declarations."""

import argparse
import hashlib
import json
import mmap
from pathlib import Path
import re


DECLARATION = re.compile(rb"^  (?:public )?(?:module|extmodule|intmodule|class|formal) ([^ :(%]+)", re.M)
INSTANCE = re.compile(rb"^\s+inst \S+ of ([^ \r\n\[]+)", re.M)


def scan(path):
    with path.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
        digest = hashlib.sha256(data).hexdigest()
        starts = [(match.start(), match[1].decode()) for match in DECLARATION.finditer(data)]
        starts.append((len(data), None))
        header_digest = hashlib.sha256(data[:starts[0][0]]).hexdigest()
        bounds = {name: (start, end) for (start, name), (end, _) in zip(starts, starts[1:])}
        if len(bounds) != len(starts) - 1:
            raise ValueError(f"duplicate declarations in {path}")

        closure = {}
        pending = ["Rob"]
        while pending:
            name = pending.pop()
            if name in closure:
                continue
            start, end = bounds[name]
            children = [match[1].decode() for match in INSTANCE.finditer(data, start, end)]
            closure[name] = sorted(set(children))
            pending.extend(children)

        with memoryview(data) as view:
            declarations = {name: hashlib.sha256(view[start:end]).hexdigest()
                            for name, (start, end) in bounds.items()}
    return {"path": str(path), "sha256": digest, "header_sha256": header_digest,
            "declarations": len(declarations), "rob_closure": {
                name: declarations[name] for name in sorted(closure)}}, declarations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plain", type=Path)
    parser.add_argument("frozen", type=Path)
    parser.add_argument("identity", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    plain, plain_declarations = scan(args.plain)
    frozen, frozen_declarations = scan(args.frozen)
    identity = json.loads(args.identity.read_text())["simtop_fir"]["sha256"]
    changed = sorted(name for name in plain_declarations.keys() | frozen_declarations.keys()
                     if plain_declarations.get(name) != frozen_declarations.get(name))
    same_rob = plain["rob_closure"] == frozen["rob_closure"]
    args.out.write_text(json.dumps({
        "plain": plain,
        "frozen": frozen,
        "changed_declarations": changed,
        "rob_byte_identical": same_rob,
    }, indent=2) + "\n")
    if frozen["sha256"] != identity:
        raise RuntimeError("frozen FIRRTL SHA-256 differs from F49 identity")
    if not same_rob:
        raise RuntimeError("plain and frozen ROB FIRRTL closures differ")


if __name__ == "__main__":
    main()
