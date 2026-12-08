"""Evict an emu's file pages, then replace this process with that emu."""

import os
from pathlib import Path
import sys


def evict_page_cache(path: Path) -> bool:
    """Release this executable's cached file pages."""
    if not path.is_file():
        return False
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: evict_exec.py EXECUTABLE [ARG ...]")
    executable = Path(sys.argv[1]).resolve(strict=True)
    if not evict_page_cache(executable):
        raise SystemExit(f"page-cache eviction failed: {executable}")
    print(f"[emu-cache] evicted {executable}", flush=True)
    os.execv(str(executable), [str(executable), *sys.argv[2:]])
