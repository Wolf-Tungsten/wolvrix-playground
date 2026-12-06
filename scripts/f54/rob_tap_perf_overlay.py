#!/usr/bin/env python3
"""Disconnect only LogPerfEndpoint probes crossing the capture partition."""

import argparse
import hashlib
import json
from pathlib import Path
import re


ENDPOINT = re.compile(rb"(?ms)^  LogPerfEndpoint logEndpoint \(\n(.*?)^  \);")
CROSSING = re.compile(rb"\b(?:frontend|inner_fpRegion|inner_vecRegion|mbistPl)\.")
PERF_CONNECTION = re.compile(
    rb"(?m)(^    (\.(?:perfCnt|enable|x1|x2)_bore(?:_\d+)?)\s*\()(SimTop\.cpu\.[\w.$]+)(\))"
)
ENDPOINT_EFFECT = re.compile(rb"(?m)^\s*(?:output|inout|import|export)\b|\$(?:fatal|error|stop|finish)\b")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rtl", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("audit", type=Path)
    args = parser.parse_args()

    source = (args.rtl / "SimTop.sv").read_bytes()
    endpoint_source = (args.rtl / "LogPerfEndpoint.sv").read_bytes()
    if ENDPOINT_EFFECT.search(endpoint_source):
        raise ValueError("LogPerfEndpoint has external effects besides logging")
    endpoints = list(ENDPOINT.finditer(source))
    if len(endpoints) != 1:
        raise ValueError("expected a single LogPerfEndpoint instance")
    endpoint = endpoints[0]
    if CROSSING.search(source[:endpoint.start()] + source[endpoint.end():]):
        raise ValueError("SimTop hierarchy references cross the partition outside LogPerfEndpoint")

    edits = []

    def disconnect(connection):
        path = connection[3]
        if not CROSSING.search(path):
            return connection[0]
        edits.append({"port": connection[2].decode(),
                      "removed_path": path.decode()})
        return connection[1] + b"'0" + connection[4]

    new_endpoint = PERF_CONNECTION.sub(disconnect, endpoint[1])
    if not edits or CROSSING.search(new_endpoint):
        raise ValueError("remaining crossing reference or no perf connections replaced")
    overlay = source[:endpoint.start(1)] + new_endpoint + source[endpoint.end(1):]
    args.out.write_bytes(overlay)
    args.audit.write_text(json.dumps({"source_sha256": hashlib.sha256(source).hexdigest(),
                                     "overlay_sha256": hashlib.sha256(overlay).hexdigest(),
                                     "endpoint_sha256": hashlib.sha256(endpoint_source).hexdigest(),
                                     "changed_ports": len(edits), "changes": edits}, indent=2) + "\n")
    print(f"Disconnected {len(edits)} cross-partition performance-log inputs")


if __name__ == "__main__":
    main()
