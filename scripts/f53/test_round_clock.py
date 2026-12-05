"""Exercise the F53 deadline with short-lived, isolated rounds."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from round_clock import RoundClock, TIMEOUT, read


def start_process(directory, action, *args):
    return subprocess.Popen([
        sys.executable, str(Path(__file__).with_name("round_clock.py")),
        action, "--round-dir", str(directory), *map(str, args),
    ], stdout=subprocess.PIPE, text=True)


def check_wait_and_late_verdict(root):
    directory = root / "wait"
    directory.mkdir()
    epoch = time.time() - 0.1
    (directory / "start.epoch").write_text(f"{epoch:.9f}\n")
    clock = RoundClock(directory)
    start = clock.start(0.5)
    assert start["start_epoch"] == epoch
    assert clock.start(0.5)["deadline_monotonic"] == start["deadline_monotonic"]
    clock.phase("waiting", "ready.json", ["/test/wait"])
    with start_process(directory, "watch") as watcher:
        output, _ = watcher.communicate(timeout=5)
        assert watcher.returncode == TIMEOUT
        assert json.loads(output)["remaining_s"] == 0
    timeout = read(clock.timeout_path)
    assert timeout["phase"] == "waiting" and timeout["evidence"] == "ready.json"
    assert timeout["tasks"] == ["/test/wait"]
    proposal = directory / "proposal.json"
    proposal.write_text('{"verdict": "accept"}\n')
    assert clock.finish(proposal)["state"] == "timeout"
    assert not clock.verdict_path.exists()


def assert_stopped(pid):
    proc_stat = Path(f"/proc/{pid}/stat")
    until = time.monotonic() + 1
    while time.monotonic() < until:
        try:
            if proc_stat.read_text().rpartition(") ")[2].split()[0] == "Z":
                return
        except FileNotFoundError:
            return
        time.sleep(0.01)
    raise AssertionError(f"Descendant {pid} survived deadline")


def check_process_group(root, *, nested=False):
    directory = root / "build"
    clock = RoundClock(directory)
    clock.start(2)
    pid_path = directory / "child.pid"
    marker = directory / "survived"
    makefile = directory / "Makefile"
    if nested:
        makefile.write_text("all:\n"
                            "\t@timeout --signal=KILL 5s sh -c '"
                            'echo "$$$$" > "$$1"; sleep 3; touch "$$2"\' '
                            'timeout-fixture "$(PID_PATH)" "$(MARKER)"\n')
    else:
        makefile.write_text("all:\n"
                            '\t@(sleep 3; touch "$(MARKER)") & '
                            'printf "%s\\n" "$$!" > "$(PID_PATH)"; wait\n')
    with start_process(directory, "run", "--phase", "building", "--",
                       "make", "-f", makefile, f"PID_PATH={pid_path}",
                       f"MARKER={marker}") as runner:
        if nested:
            until = time.monotonic() + 1
            while time.monotonic() < until and not (pid_path.exists() and pid_path.stat().st_size):
                time.sleep(0.01)
            pid = int(pid_path.read_text())
            assert os.getpgid(pid) != os.getsid(pid)
        output, _ = runner.communicate(timeout=5)
        assert runner.returncode == TIMEOUT, output
    timeout = read(clock.timeout_path)
    assert timeout["phase"] == "building" and len(timeout["groups"]) == 1
    assert_stopped(int(pid_path.read_text()))
    assert not marker.exists()
    assert not clock.status()["groups"]


def check_success(root):
    directory = root / "complete"
    clock = RoundClock(directory)
    clock.start(5)
    assert clock.run("check", ["sh", "-c", "exit 7"]) == 7
    assert clock.run("check", ["true"]) == 0
    proposal = directory / "proposal.json"
    proposal.write_text('{"verdict": "accept"}\n')
    assert clock.finish(proposal)["state"] == "finished"
    verdict = read(clock.verdict_path)
    assert verdict["verdict"] == "accept" and 0 < verdict["clock"]["elapsed_s"] < 5
    assert not clock.timeout_path.exists()


def check_interrupt(root):
    directory = root / "interrupted"
    clock = RoundClock(directory)
    clock.start(5)
    ready = directory / "ready"
    with start_process(directory, "run", "--phase", "building", "--",
                       "sh", "-c", 'touch "$1"\nsleep 60',
                       "interrupt-fixture", ready) as runner:
        until = time.monotonic() + 2
        while not ready.exists() and time.monotonic() < until:
            time.sleep(0.01)
        try:
            assert ready.exists()
        finally:
            runner.terminate()
            output, _ = runner.communicate(timeout=5)
        assert runner.returncode == 128 + signal.SIGTERM, output
    status = clock.status()
    assert status["state"] == "active" and not status["groups"]


class RoundClockCheck(unittest.TestCase):
    def setUp(self):
        work = Path(os.environ.get("F53_WORK", Path(__file__).resolve().parents[2]
                                   / "ptmp/firrtl-ingest/F53"))
        work.mkdir(parents=True, exist_ok=True)
        temp = TemporaryDirectory(dir=work, prefix="round-clock-check-")
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def test_wait_and_late_verdict(self):
        check_wait_and_late_verdict(self.work)

    def test_process_group(self):
        check_process_group(self.work)

    def test_nested_timeout_process_group(self):
        check_process_group(self.work, nested=True)

    def test_success(self):
        check_success(self.work)

    def test_interrupt(self):
        check_interrupt(self.work)
