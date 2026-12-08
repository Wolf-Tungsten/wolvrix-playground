#!/usr/bin/env python3
"""Keep the frozen verification layers when preparing the standalone ROB."""

import argparse
import hashlib
import json
from pathlib import Path
import re

from xs_firrtl_inputs import normalize_manifest


def write_if_changed(path, data):
    if not path.is_file() or path.read_bytes() != data:
        path.write_bytes(data)


def frozen_layers(source):
    layers = []
    in_layer = False
    with source.open("rb") as stream:
        for line in stream:
            if re.match(rb"^  (?:public )?(?:module|extmodule|intmodule|class|formal) ", line):
                break
            if (in_layer and line.startswith(b"    ")) or line.startswith(b"  layer "):
                layers.append(line)
                in_layer = True
            else:
                in_layer = False
    return b"".join(layers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("extracted_firrtl", type=Path)
    parser.add_argument("frozen_firrtl", type=Path)
    parser.add_argument("frozen_manifest", type=Path)
    args = parser.parse_args()

    work = args.workspace.resolve()
    frozen = normalize_manifest(args.frozen_manifest, top="SimTop", firrtl=args.frozen_firrtl)
    layers = frozen_layers(args.frozen_firrtl)
    firrtl_input = work / "Rob.fir"
    gsim_input = work / "Rob_gsim.fir"
    for extracted, output in ((args.extracted_firrtl, firrtl_input), (work / "Rob_resolved.fir", gsim_input)):
        version, circuit, modules = extracted.read_bytes().split(b"\n", 2)
        write_if_changed(output, b"\n".join((version, circuit, layers + modules)))

    manifest = {
        "schema": frozen["schema"],
        "input_root": str(work),
        "tops": ["Rob"],
        "sources": [{"language": "firrtl", "path": str(firrtl_input), "unit": "xiangshan"}],
        "firrtl_options": frozen["firrtl_options"],
        "slang_args": frozen["slang_args"],
    }
    write_if_changed(work / "firrtl-sources.json", (json.dumps(manifest, indent=2) + "\n").encode())
    paths = (firrtl_input, gsim_input)
    checksums = "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path}\n" for path in paths)
    write_if_changed(work / "rob-inputs.sha256", checksums.encode())


if __name__ == "__main__":
    main()
