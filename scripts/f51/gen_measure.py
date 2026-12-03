"""Add process measurements at the existing generation stage boundaries."""

from functools import wraps
import os
from pathlib import Path
import resource
import runpy
import time

from gen_run import append_json, proc_status
import regen
import grhsim_flow
import wolvrix


def main():
    package = Path(os.environ["GEN_PACKAGE"]).resolve()
    if not Path(wolvrix.__file__).resolve().is_relative_to(package):
        raise RuntimeError(f"Expected wolvrix from {package}, imported {wolvrix.__file__}")
    pipeline = regen.main.__globals__
    with Path(os.environ["GEN_METRICS_FILE"]).open("a", buffering=1) as stream:
        def snapshot(stage, event):
            now_ns = time.monotonic_ns()
            usage = resource.getrusage(resource.RUSAGE_SELF)
            pid = os.getpid()
            status = proc_status(pid)
            append_json(stream, {"stage": stage, "event": event, "monotonic_ns": now_ns,
                                 "time": time.time(), "pid": pid, "user_s": usage.ru_utime,
                                 "system_s": usage.ru_stime, "minor_faults": usage.ru_minflt,
                                 "major_faults": usage.ru_majflt, "rss_kib": status.get("VmRSS"),
                                 "peak_rss_kib": usage.ru_maxrss, "threads": status.get("Threads")})

        record = grhsim_flow.record_stage_event

        @wraps(record)
        def record_stage_event(stage, event, **options):
            snapshot(stage, event)
            record(stage, event, **options)

        store = grhsim_flow.store_checkpoint

        @wraps(store)
        def store_checkpoint(session, path, **options):
            stage = ("store-flat-grh" if path.name == "xiangshan_flat_grh.json"
                     else "store-final-grh")
            snapshot(stage, "start")
            store(session, path, **options)
            snapshot(stage, "done")

        grhsim_flow.record_stage_event = record_stage_event
        pipeline["record_stage_event"] = record_stage_event
        pipeline["store_checkpoint"] = store_checkpoint
        snapshot("generator", "start")
        try:
            runpy.run_module("regen", run_name="__main__")
        finally:
            snapshot("generator", "exit")


if __name__ == "__main__":
    main()
