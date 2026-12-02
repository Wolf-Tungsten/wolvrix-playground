"""Export the SemanticNode inventory from the current single-clock flat GRH."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import wolvrix


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flat-grh", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--top", default="SimTop")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    for name in ("flat_grh", "output"):
        path = getattr(args, name).resolve()
        if not path.is_relative_to(root / "ptmp") or path == root / "ptmp":
            parser.error(f"{name.replace('_', '-')} must be under repository ptmp/")
        setattr(args, name, path)
    return args


def main() -> int:
    args = parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        raise FileExistsError(f"refusing to overwrite nonempty inventory directory {args.output}")
    checkpoint_hash = sha256(args.flat_grh)
    with wolvrix.Session() as session:
        session.diagnostics_raise_min_level = "none"
        diagnostics = session.read_json_file(str(args.flat_grh), out_design="design.main")
        if any(row.get("severity") in ("error", "fatal") for row in diagnostics):
            raise RuntimeError("failed to load flat GRH checkpoint")
        info = session.graph_metadata(design="design.main", top=args.top)
        model = info["metadata"].get("grhsim.model")
        if model != "single-clock":
            raise ValueError(f"expected a single-clock flat GRH checkpoint, got {model!r}")
        stats = session.semantic_stats(design="design.main")
        session.semantic_snapshot(
            design="design.main", top=args.top,
            output=str(args.output / "grh"), stage="single-clock-prepartition")

    metadata = {
        "schema": "wolvrix.f44.prepartition-node-inventory.v1",
        "engine": "grh",
        "stage": "single-clock-prepartition",
        "top": args.top,
        "flat_grh": str(args.flat_grh),
        "flat_grh_sha256": checkpoint_hash,
        "semantic_stats": stats,
    }
    (args.output / "grh-inventory.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(json.dumps(metadata, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
