"""Run the shared FIRRTL flow with transaction files inside F51 scratch."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from wolvrix_xs_grhsim import main


if __name__ == "__main__":
    # Mixed ingest locates scratch by walking to the nearest ancestor with
    # AGENTS.md and wolvrix/. Give this subprocess a root under its build.
    with TemporaryDirectory(prefix="ingest-", dir=os.environ["TMPDIR"]) as directory:
        scratch = Path(directory)
        (scratch / "AGENTS.md").symlink_to(SCRIPTS.parent / "AGENTS.md")
        (scratch / "wolvrix").symlink_to(SCRIPTS.parent / "wolvrix", target_is_directory=True)
        os.chdir(scratch)
        try:
            raise SystemExit(main())
        finally:
            os.chdir(SCRIPTS.parent)
