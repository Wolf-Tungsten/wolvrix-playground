"""Inventory the frozen XiangShan FIRRTL extmodules and their event implementations."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re


INLINE_CLASS = "firrtl.transforms.BlackBoxInlineAnno"
DPI_IMPORT = re.compile(r'import\s+"DPI-C"\s+function\s+\w+(?:\s+unsigned)?\s+(\w+)')
SV_MODULE = re.compile(r"^\s*module\s+(\w+)", re.M)
SV_INCLUDE = re.compile(r'`include\s+"([^"]+)"')


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extmodules(firrtl):
    declarations = defaultdict(list)
    annotations = {}
    target_lines = {}
    with firrtl.open("rb") as source:
        source.readline()
        circuit = source.readline()
        annotation_lines = [circuit.split(b":%[", 1)[1]]
        for line in source:
            annotation_lines.append(line)
            if line == b"]]\n":
                break
        annotation_lines[-1] = b"]"
        for number, line in enumerate(annotation_lines, 2):
            if line.startswith(b'    "class":"firrtl.transforms.BlackBoxInlineAnno"'):
                target = json.loads(annotation_lines[number - 1].strip().rstrip(b",").split(b":", 1)[1])
                target_lines[target] = number
        for annotation in json.loads(b"".join(annotation_lines)):
            if annotation["class"] == INLINE_CLASS:
                target = annotation["target"]
                annotations[target.split("|", 1)[1]] = annotation | {"line": target_lines[target]}
        extmodule = None
        for number, line in enumerate(source, len(annotation_lines) + 2):
            if line.startswith(b"  ") and line[2:3] != b" ":
                extmodule = None
                if line.startswith(b"  extmodule "):
                    extmodule = {"name": line.split()[1].decode(), "firrtl_line": number}
            elif extmodule and line.startswith(b"    defname = "):
                declarations[line.split()[2].decode()].append(extmodule)
                extmodule = None
    return declarations, annotations


def cpp_entry(symbol, generated, common):
    if symbol.startswith("v_difftest_"):
        path = generated / "difftest-dpic.cpp"
    else:
        path = common / {
            "difftest_ram_read": "ram.cpp",
            "difftest_ram_write": "ram.cpp",
            "flash_read": "flash.cpp",
            "jtag_tick": "SimJTAG.cpp",
            "sd_read": "sdcard.cpp",
            "sd_setaddr": "sdcard.cpp",
        }[symbol]
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if re.match(r'(?:extern "C" )?\w+\s+' + symbol + r"\s*\(", line):
            return {"symbol": symbol, "path": str(path), "line": number}
    raise ValueError(f"Missing C++ definition for {symbol} in {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--from-manifest", type=Path, required=True)
    parser.add_argument("--generated", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.manifest = args.manifest.resolve()
    args.from_manifest = args.from_manifest.resolve()
    generated = args.generated.resolve()
    xs = Path("testcase/xiangshan").resolve()
    common = xs / "difftest/src/test/csrc/common"
    config = xs / "difftest/config/config.h"
    manifest = json.loads(args.manifest.read_text())
    archive = json.loads(args.from_manifest.read_text())
    f42 = "/testcase/xs-components/src/f42/"
    assert not manifest.get("external_bindings")
    assert not any(f42 in entry["path"] for entry in manifest["sources"])

    firrtl = next(Path(entry["path"]) for entry in manifest["sources"] if entry["language"] == "firrtl")
    assert firrtl == next(Path(entry["path"]) for entry in archive["sources"] if entry["language"] == "firrtl")
    sv_files = {}
    dependencies = set()
    for entry in manifest["sources"]:
        if entry["language"] == "sv":
            path = Path(entry["path"])
            text = path.read_text()
            for match in SV_MODULE.finditer(text):
                sv_files[match[1]] = (path, text)

    declarations, annotations = extmodules(firrtl)
    assert len(declarations) == 33
    assert sum(map(len, declarations.values())) == 521
    assert len(annotations) == 520
    assert set(annotations) < {entry["name"] for values in declarations.values() for entry in values}

    groups = []
    for defname, entries in sorted(declarations.items()):
        implementations = set()
        text = None
        for entry in entries:
            annotation = annotations.get(entry["name"])
            if annotation:
                assert SV_MODULE.search(annotation["text"])[1] == defname
                text = annotation["text"]
                key = (annotation["name"], hashlib.sha256(text.encode()).hexdigest())
                implementations.add(key)
                entry["annotation_target"] = annotation["target"]
                entry["annotation_line"] = annotation["line"]
        assert len(implementations) <= 1
        if implementations:
            assert all("annotation_target" in entry for entry in entries)
            filename, sha256 = implementations.pop()
            implementation = {
                "kind": "firrtl_inline_annotation",
                "annotation_class": INLINE_CLASS,
                "path": str(firrtl),
                "filename": filename,
                "sha256": sha256,
            }
        elif defname in sv_files:
            path, text = sv_files[defname]
            implementation = {"kind": "sv_source", "path": str(path)}
        else:
            implementation = {"kind": "missing"}

        group = {
            "defname": defname,
            "count": len(entries),
            "status": "missing" if text is None else "implemented",
            "implementation": implementation,
            "extmodules": entries,
        }
        if text is not None:
            dpi = [cpp_entry(symbol, generated, common) for symbol in DPI_IMPORT.findall(text)]
            for entry in dpi:
                dependencies.add(Path(entry["path"]))
            if dpi:
                implementation["dpi_cpp"] = dpi
            includes = [generated / name for name in SV_INCLUDE.findall(text)]
            if includes:
                assert all(path.is_file() for path in includes)
                dependencies.update(includes)
                implementation["sv_includes"] = [str(path) for path in includes]
        if defname == "ClockGate":
            group["behavior"] = "Transparent-low enable latch and gated clock output CK & EN."
        if defname == "PrintCommitIDModule":
            group["behavior"] = "Initial simulation banner via $fwrite, with no output ports."
        if defname == "SimJTAG":
            group["behavior"] = "Clocked SV wrapper calls jtag_tick when enabled after initialization. The C++ runtime enables the real remote-bitbang provider on request."
            dependencies.add(common / "remote_bitbang.cpp")
            implementation["cpp_support"] = [str(common / "remote_bitbang.cpp")]
        if defname == "SDCardHelper":
            group["status"] = "stub_for_this_build"
            group["behavior"] = "Real SV invokes sd_setaddr on posedge and sd_read on negedge. The default C++ configuration leaves SDCARD_IMAGE undefined, so these callbacks only check for an image and perform no seek or read."
            implementation["cpp_configuration"] = str(config)
            dependencies.add(config)
        groups.append(group)

    keys = ("enabled_layers", "invalid_policy", "init_policy")
    archive_policies = {key: archive["firrtl_options"][key] for key in keys}
    event_policies = {key: manifest["firrtl_options"][key] for key in keys}
    assert archive_policies == event_policies
    result = {
        "schema": "wolvrix.xs.firrtl-event-inventory.v1",
        "simulation_model": "event",
        "sources_manifest": {
            "path": str(args.manifest),
            "sha256": digest(args.manifest),
            "contents": manifest,
        },
        "explicit_sources": [entry | {"sha256": digest(Path(entry["path"]))} for entry in manifest["sources"]],
        "implementation_file_hashes": [{"path": str(path), "sha256": digest(path)} for path in sorted(dependencies)],
        "frozen_source_manifest": {"path": str(args.from_manifest), "sha256": digest(args.from_manifest)},
        "firrtl_policy_comparison": {
            "f41_closeout": archive_policies,
            "r00a": event_policies,
            "evidence": [
                "F42-single-clock-simulation-plan.md section 7 identifies invalid_policy=zero as the F41 setting.",
                "The F46 R13 frozen source manifest records all three policy settings used for R00a.",
            ],
        },
        "extmodule_count": sum(group["count"] for group in groups),
        "defname_count": len(groups),
        "extmodule_groups": groups,
    }
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
