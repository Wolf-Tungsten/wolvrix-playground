"""Record F51 round time and compare each target with its budget."""

from contextlib import contextmanager
import json
import sys
import time


ROUND_LIMIT_S = 70 * 60
STAGES = {
    "clock-start": "task",
    "check": "coding",
    "candidate": "build",
    "regen": "build",
    "screen": "screen",
    "round": "round",
    "extend": "round",
    "calibrate": "round",
    "baseline": "round",
    "quiet-baseline": "round",
    "promote": "finish",
    "discard": "finish",
}


def clock_display(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes:02d}:{seconds:02d}"


@contextmanager
def round_timing(round_dir, step, machine):
    """Append one JSONL entry even when the target fails."""
    start = time.time()
    monotonic_start = time.monotonic()
    round_dir.mkdir(parents=True, exist_ok=True)
    clock = round_dir / "start.epoch"
    if step == "clock-start":
        try:
            with clock.open("x") as stream:
                stream.write(f"{start:.6f}\n")
        except FileExistsError:
            # Preserve an externally recorded submission time or a prior clock-start.
            pass
    if clock.exists():
        round_start = float(clock.read_text())
    else:
        round_start = start
        print(f"{round_dir.name} 尚未执行 clock-start，本次已用时间从 {step} 开始计算。",
              file=sys.stderr, flush=True)

    workflow = "regen" if step == "regen" else "candidate"
    budget_min = machine["step_budget_minutes"][workflow][STAGES[step]]
    try:
        yield
    finally:
        end = time.time()
        elapsed = time.monotonic() - monotonic_start
        entry = {"step": step, "start": round(start, 6), "end": round(end, 6),
                 "elapsed_s": round(elapsed, 3)}
        with (round_dir / "timing.jsonl").open("a") as stream:
            stream.write(json.dumps(entry) + "\n")
        used = max(0, end - round_start)
        remaining = max(0, ROUND_LIMIT_S - used)
        print(f"{round_dir.name} {step} · 已用 {clock_display(used)} / 剩余 "
              f"{clock_display(remaining)}（70 分钟）", flush=True)
        if elapsed > budget_min * 60 * 1.5:
            print(f"!!! WARNING · {step} 耗时 {elapsed:.1f} 秒，超过 {budget_min} 分钟预算的 150% !!!",
                  file=sys.stderr, flush=True)
        if used >= ROUND_LIMIT_S:
            print(f"!!! WARNING · {round_dir.name} 已到 70 分钟截止时间 !!!",
                  file=sys.stderr, flush=True)
