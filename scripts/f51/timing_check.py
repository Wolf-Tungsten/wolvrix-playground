"""Exercise timing with synthetic clocks and an isolated round directory."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import timing


def check_timing(temp_dir, machine):
    with TemporaryDirectory(prefix="timing-", dir=temp_dir) as directory:
        output = Path(directory) / "Rsynthetic"
        stdout, stderr = StringIO(), StringIO()

        def run(step, start, elapsed, error=None):
            with (patch.object(timing.time, "time", side_effect=(start, start + elapsed)),
                  patch.object(timing.time, "monotonic", side_effect=(5000, 5000 + elapsed)),
                  redirect_stdout(stdout), redirect_stderr(stderr)):
                with timing.round_timing(output, step, machine):
                    if error is not None:
                        raise error

        run("clock-start", 1000, 0)
        run("clock-start", 1020, 0)
        assert float((output / "start.epoch").read_text()) == 1000, "clock-start reset the round"
        assert "已用 00:20 / 剩余 69:40" in stdout.getvalue(), stdout.getvalue()

        candidate = machine["step_budget_minutes"]["candidate"]["build"]
        regen = machine["step_budget_minutes"]["regen"]["build"]
        candidate_limit = candidate * 90
        regen_limit = regen * 90
        run("candidate", 1050, candidate_limit)
        run("regen", 1050, candidate_limit + 1)
        assert not stderr.getvalue(), stderr.getvalue()
        run("candidate", 1050, candidate_limit + 1)
        run("regen", 3220, regen_limit + 1)
        assert f"超过 {candidate} 分钟预算的 150%" in stderr.getvalue(), stderr.getvalue()
        assert f"超过 {regen} 分钟预算的 150%" in stderr.getvalue(), stderr.getvalue()
        assert "已到 70 分钟截止时间" in stderr.getvalue(), stderr.getvalue()

        failure = RuntimeError("synthetic failure")
        try:
            run("screen", 5202, 4, error=failure)
        except RuntimeError as error:
            assert error is failure
        else:
            raise AssertionError("timing suppressed the synthetic failure")

        rows = [json.loads(row) for row in (output / "timing.jsonl").read_text().splitlines()]
        assert [row["step"] for row in rows] == ["clock-start", "clock-start", "candidate",
                                                 "regen", "candidate", "regen", "screen"], rows
        assert rows[-1] == {"step": "screen", "start": 5202, "end": 5206, "elapsed_s": 4}, rows[-1]
    print("PASS: F51 clock-start, timing records, route budgets and round deadline")
