"""Prepare a local F51 ingest replay request with the selected thread count."""

import json
from pathlib import Path
import sys


def main():
    config_path, out, thread_count = sys.argv[1:]
    out = Path(out).resolve()
    threads = int(thread_count)
    if threads < 1:
        raise ValueError("Thread count must be positive")

    identity = json.loads(Path(config_path).read_text())
    arguments = identity["configuration"]["arguments"]
    if threads != 1:
        source = Path(arguments["sources_manifest"])
        request = json.loads(source.read_text())
        request["firrtl_options"]["lower_threads"] = threads
        manifest = out / "sources.json"
        manifest.write_text(json.dumps(request, indent=2) + "\n")
        arguments["sources_manifest"] = str(manifest)
    (out / "config.json").write_text(json.dumps(identity, indent=2) + "\n")


if __name__ == "__main__":
    main()
