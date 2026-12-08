#!/usr/bin/env python3
"""Copy a FIRRTL instance's module closure from a CIRCT-emitted source."""

import argparse
import csv
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


IDENTIFIER = rb"[A-Za-z_][\w$]*"
CIRCUIT = re.compile(rb"^circuit (" + IDENTIFIER + rb")\s*:")
MODULE = re.compile(rb"^  (?:public )?(module|extmodule|intmodule) (" + IDENTIFIER + rb")\s*:")
INSTANCE = re.compile(rb"^ *inst (" + IDENTIFIER + rb") of (" + IDENTIFIER + rb")(?:\s|$)")
DEFNAME = re.compile(rb"(?m)^ +defname *= *(" + IDENTIFIER + rb")\b")
SV_MODULE = re.compile(rb"(?m)^\s*module\s+(?:automatic\s+|static\s+)?(" + IDENTIFIER + rb")\b")
TOP_INPUT_RESET = re.compile(rb"(?m)^(    input (" + IDENTIFIER + rb")\s*:\s*)Reset\b")
UNSIZED_LOG_SCALAR = re.compile(rb"(?m)^ +(input|wire) (" + IDENTIFIER + rb") *: *(?:UInt|SInt)(?=[ \r\n])")
F54_ROOT = Path(__file__).resolve().parents[2] / "ptmp/firrtl-ingest/F54"


@dataclass
class Module:
    name: str
    kind: str
    line: int
    start: int
    end: int = 0
    instances: dict[str, str] = field(default_factory=dict)


def source_index(stream):
    version = stream.readline()
    header = stream.readline()
    circuit = CIRCUIT.match(header)
    if not version.startswith(b"FIRRTL version ") or not circuit:
        raise ValueError("expected FIRRTL version and circuit declarations")

    hasher = hashlib.sha256(version + header)
    offset = len(version) + len(header)
    annotation_start = None
    annotation_end = None
    if match := re.match(rb"\s*%\[", header[circuit.end():]):
        annotation_start = len(version) + circuit.end() + match.end()
    modules = {}
    current = None
    layers = bytearray()
    in_layer = False
    for number, line in enumerate(stream, start=3):
        if line.startswith((b"  module ", b"  public ", b"  extmodule ", b"  intmodule ")):
            if annotation_end is None:
                annotation_end = offset
            match = MODULE.match(line)
            if not match:
                raise ValueError(f"invalid module declaration on line {number}")
            if current:
                current.end = offset
            kind, name = (value.decode() for value in match.groups())
            if name in modules:
                raise ValueError(f"duplicate module definition {name} on line {number}")
            current = Module(name, kind, number, offset)
            modules[name] = current
            in_layer = False
        elif line.startswith(b"  layer "):
            if annotation_end is None:
                annotation_end = offset
            if current:
                current.end = offset
                current = None
            layers.extend(line)
            in_layer = True
        elif current:
            if b"inst " in line and (match := INSTANCE.match(line)):
                instance, definition = (value.decode() for value in match.groups())
                if instance in current.instances:
                    raise ValueError(f"duplicate instance {current.name}.{instance} on line {number}")
                current.instances[instance] = definition
        elif in_layer and (line.startswith(b"    ") or not line.strip()):
            layers.extend(line)
        else:
            in_layer = False
        hasher.update(line)
        offset += len(line)

    if not modules:
        raise ValueError("no FIRRTL module definitions found")
    if current:
        current.end = offset
    layer_declarations = bytes(layers).rstrip(b"\r\n") + b"\n" if layers else b""
    return version, circuit[1].decode(), layer_declarations, modules, hasher.hexdigest(), annotation_start, annotation_end


def module_closure(modules, circuit, instance_path):
    top = circuit
    for instance in instance_path.split("."):
        definition = modules.get(top)
        if definition is None or instance not in definition.instances:
            raise ValueError(f"could not resolve instance {top}.{instance} in {instance_path}")
        top = definition.instances[instance]

    closure = {}
    pending = [top]
    while pending:
        name = pending.pop()
        if name in closure:
            continue
        if name not in modules:
            raise ValueError(f"missing module definition {name} in {top} closure")
        module = modules[name]
        closure[name] = module
        pending.extend(module.instances.values())
    return top, sorted(closure.values(), key=lambda module: module.start)


def write_artifact(path, parts):
    hasher = hashlib.sha256()
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            for data in parts:
                output.write(data)
                hasher.update(data)
        # Keep the previous mtime when re-extracting the frozen source.
        digest = hasher.hexdigest()
        if not path.is_file() or file_digest(path) != digest:
            temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"path": str(path), "sha256": digest}


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, record):
    write_artifact(path, [(json.dumps(record, indent=2) + "\n").encode()])


def external_sv(stream, annotation_range, external_modules, source_manifest, event_manifest, output_dir):
    if not external_modules:
        return []
    begin, end = annotation_range
    resources = {}
    if begin is not None:
        stream.seek(begin)
        text = stream.read(end - begin).decode()
        records, _ = json.JSONDecoder().raw_decode(text.lstrip())
        for record in records:
            if record.get("class") != "firrtl.transforms.BlackBoxInlineAnno":
                continue
            if record["target"].partition("|")[2] not in external_modules:
                continue
            path = Path(record["name"])
            if path.is_absolute() or not path.name or ".." in path.parts:
                raise ValueError(f"unsafe SV resource path {path}")
            data = record["text"].encode()
            if path in resources and resources[path] != data:
                raise ValueError(f"conflicting inline SV resource {path}")
            resources[path] = data

    sv_files = []
    for path, data in resources.items():
        output = output_dir / "inline-sv" / path
        output.parent.mkdir(parents=True, exist_ok=True)
        sv_files.append({**write_artifact(output, [data]), "origin": "FIRRTL BlackBoxInlineAnno"})

    if source_manifest is not None:
        source_root = source_manifest.resolve().parent / event_manifest.get("input_root", ".")
        definitions = set(external_modules.values())
        for source in event_manifest.get("sources", []):
            if source["language"] != "sv":
                continue
            path = (source_root / source["path"]).resolve()
            data = path.read_bytes()
            if any(match[1] in definitions for match in SV_MODULE.finditer(data)):
                sv_files.append({"path": str(path), "sha256": hashlib.sha256(data).hexdigest(),
                                 "origin": "source manifest"})
    return sv_files


def reuse_rob(output_dir, source_sha, artifacts):
    previous = F54_ROOT / "rob/r56/input"
    manifest_path = previous / "fixture/manifest.json"
    if not manifest_path.is_file():
        return []
    manifest = json.loads(manifest_path.read_bytes())
    same_source = manifest["source_firrtl_sha256"] == source_sha
    comparison = []
    for route, filename in (("grhsim", "Rob.fir"), ("gsim", "Rob_gsim.fir")):
        path = previous / filename
        if same_source and path.is_file():
            digest = file_digest(path)
            same_bytes = digest == artifacts[route]["sha256"]
            comparison.append({"route": route, "previous_path": str(path), "sha256": digest,
                               "matches_extraction": same_bytes})
            if same_bytes:
                artifact = write_artifact(output_dir / filename, [path.read_bytes()])
                artifacts[route].update(artifact)
    return comparison


def resolve_log_endpoint(output_dir, source_sha, records, bodies, top_index, artifacts, gsim_changes):
    previous = F54_ROOT / "logperf/r60/input"
    manifest_path = previous / "manifest.json"
    widths_path = previous / "resolved-widths.tsv"
    if not manifest_path.is_file() or not widths_path.is_file():
        return []
    manifest = json.loads(manifest_path.read_bytes())
    # The F54 standalone inputs resolve widths previously supplied by SimTop.
    expected_modules = {manifest["module"]: manifest["module_sha256"], **manifest["dependency_sha256"]}
    if (manifest["source_sha256"] != source_sha or
            expected_modules != {record["module"]: record["sha256"] for record in records}):
        return []

    widths = {}
    with widths_path.open(encoding="ascii", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            kind = "input" if row["declaration"] == "port" else row["declaration"]
            key = (kind.encode(), row["firrtl_ref"].encode())
            if key in widths:
                raise ValueError(f"duplicate historical width for {row['firrtl_ref']}")
            widths[key] = int(row["width"])

    def explicit_width(match):
        width = widths.pop(match.groups(), None)
        return match[0] if width is None else match[0] + f"<{width}>".encode()

    resolved_body = UNSIZED_LOG_SCALAR.sub(explicit_width, bodies[top_index])
    if widths:
        raise ValueError(f"{len(widths)} historical widths did not match an unsized declaration")
    prefix = b"".join(bodies[:3])
    changes = [f"Resolved {manifest['resolved_input_widths']} input widths from frozen FST/firtool evidence",
               f"Resolved {manifest['resolved_other_widths']} internal widths by FIRRTL alias inference"]
    comparison = []
    for route, filename, digest_key, route_changes in (
            ("grhsim", "LogPerfEndpoint.fir", "standalone_sha256", []),
            ("gsim", "LogPerfEndpoint_gsim.fir", "gsim_sha256", gsim_changes)):
        route_body = resolved_body
        if route == "gsim":
            route_body = TOP_INPUT_RESET.sub(rb"\g<1>UInt<1>", route_body)
        parts = bodies.copy()
        parts[top_index] = route_body
        # The old extractor added one blank line between layers and the first module.
        historical = hashlib.sha256(prefix + b"\n")
        for part in parts[3:]:
            historical.update(part)
        digest = historical.hexdigest()
        path = previous / filename
        if digest != manifest[digest_key] or (path.is_file() and digest != file_digest(path)):
            raise ValueError(f"width-only adaptation does not match historical input: {path}")
        artifact = write_artifact(output_dir / f"LogPerfEndpoint_{route}_resolved.fir", parts)
        comparison.append({"route": route, "previous_path": str(path), "sha256": digest,
                           "matches_extraction": False,
                           "matches_adapted_except_layer_separator": True})
        artifacts[route] = {**artifact, "changes": changes + route_changes}
    return comparison


def extract(args, instance_path):
    source = args.input.resolve()
    output_dir = args.output_dir.resolve()
    event_manifest = {"schema": "wolvrix.xs.firrtl-inputs.v1"}
    if args.source_manifest is not None:
        event_manifest = json.loads(args.source_manifest.read_bytes())
    with source.open("rb", buffering=1024 * 1024) as stream:
        version, circuit, layers, modules, source_sha, anno_begin, anno_end = source_index(stream)
        if args.expected_sha256 and source_sha != args.expected_sha256:
            raise ValueError(f"unexpected source SHA-256: got {source_sha}, expected {args.expected_sha256}")
        top, closure = module_closure(modules, circuit, instance_path)
        bodies = [version, f"circuit {top} :\n".encode(), layers]
        records = []
        external_modules = {}
        for module in closure:
            stream.seek(module.start)
            size = module.end - module.start
            body = stream.read(size)
            if len(body) != size:
                raise ValueError(f"short read for module {module.name}")
            bodies.append(body)
            records.append({"module": module.name, "kind": module.kind, "line": module.line,
                            "offset": module.start, "bytes": size, "sha256": hashlib.sha256(body).hexdigest()})
            if module.kind == "extmodule":
                match = DEFNAME.search(body)
                external_modules[module.name] = match[1] if match else module.name.encode()
        sv_files = external_sv(stream, (anno_begin, anno_end), external_modules, args.source_manifest,
                               event_manifest, output_dir)

    top_index = next(index for index, record in enumerate(records, start=3) if record["module"] == top)
    reset_ports = [match[2].decode() for match in TOP_INPUT_RESET.finditer(bodies[top_index])]
    output_dir.mkdir(parents=True, exist_ok=True)
    canonical = write_artifact(output_dir / f"{top}.fir", bodies)
    gsim = canonical
    gsim_changes = []
    if reset_ports:
        gsim_bodies = bodies.copy()
        gsim_bodies[top_index] = TOP_INPUT_RESET.sub(rb"\g<1>UInt<1>", bodies[top_index])
        gsim = write_artifact(output_dir / f"{top}_gsim.fir", gsim_bodies)
        gsim_changes = [f"{top}.{port}: Reset -> UInt<1>" for port in reset_ports]

    artifacts = {"canonical": {**canonical, "changes": []},
                 "grhsim": {**canonical, "changes": []},
                 "gsim": {**gsim, "changes": gsim_changes}}
    previous_inputs = []
    if top == "Rob":
        previous_inputs = reuse_rob(output_dir, source_sha, artifacts)
    elif top == "LogPerfEndpoint":
        previous_inputs = resolve_log_endpoint(output_dir, source_sha, records, bodies, top_index,
                                              artifacts, gsim_changes)

    event_manifest.update(input_root=str(output_dir), tops=[top], sources=[
        {"language": "firrtl", "path": artifacts["grhsim"]["path"], "unit": "xiangshan"},
        *({"language": "sv", "path": item["path"], "unit": "helpers"} for item in sv_files),
    ])
    write_json(output_dir / "event-sources.json", event_manifest)
    manifest = {
        "instance_path": instance_path,
        "top": top,
        "module_count": len(closure),
        "source": {"path": str(source), "sha256": source_sha},
        "modules": records,
        "artifacts": artifacts,
        "previous_inputs": previous_inputs,
        "grhsim_sv_sources": sv_files,
    }
    write_json(output_dir / "manifest.json", manifest)
    print(f"{args.micro}: {instance_path} -> {top} ({len(closure)} modules)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--modules", type=Path, required=True)
    parser.add_argument("--micro", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--expected-sha256")
    parser.add_argument("--source-manifest", "--frozen-manifest", type=Path)
    args = parser.parse_args()
    modules = json.loads(args.modules.read_bytes())
    if args.micro not in modules:
        parser.error(f"unknown micro model {args.micro!r}; choose from {', '.join(modules)}")
    try:
        extract(args, modules[args.micro])
    except (OSError, ValueError) as error:
        parser.exit(1, f"{args.micro}: {error}\n")


if __name__ == "__main__":
    main()
