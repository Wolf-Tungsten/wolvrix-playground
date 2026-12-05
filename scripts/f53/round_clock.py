"""Enforce the F53 round deadline across Make sessions and verdicts."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


LIMIT_S = 3600
TIMEOUT = 124
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def read(path):
    return json.loads(path.read_text())


def stage_json(path, value):
    pending = path.with_suffix(".pending")
    pending.write_text(json.dumps(value, indent=2) + "\n")
    return pending


def publish(path, value):
    stage_json(path, value).replace(path)


def process_matches(pid, started):
    """Check the session leader's kernel start time before signaling its session."""
    try:
        return process_start(pid) == started
    except FileNotFoundError:
        return False


def process_stat(pid):
    stat = Path(f"/proc/{pid}/stat").read_bytes()
    # The suffix starts at field 3 (state). Session and start time are fields 6 and 22.
    return stat.rpartition(b") ")[2].split()


def process_start(pid):
    return process_stat(pid)[19].decode("ascii")


def kill_session(leader):
    try:
        os.killpg(leader, signal.SIGKILL)
    except ProcessLookupError:
        pass
    # GNU timeout creates another process group within the stage's session.
    # Repeat the scan to catch children that became visible while signaling.
    signaled = set()
    session = str(leader).encode("ascii")
    while True:
        previous_count = len(signaled)
        with os.scandir("/proc") as processes:
            for entry in processes:
                if not entry.name.isdecimal():
                    continue
                pid = int(entry.name)
                try:
                    fields = process_stat(pid)
                    identity = (pid, fields[19])
                    if fields[3] != session or fields[0] in (b"Z", b"X") or identity in signaled:
                        continue
                    pidfd = os.pidfd_open(pid)
                    try:
                        current = process_stat(pid)
                        if current[3] == session and current[19] == fields[19]:
                            signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                            signaled.add(identity)
                    finally:
                        os.close(pidfd)
                except (FileNotFoundError, ProcessLookupError, PermissionError):
                    continue
        if len(signaled) == previous_count:
            return


class RoundClock:
    def __init__(self, directory):
        self.directory = directory
        self.record_path = directory / "clock.json"
        self.verdict_path = directory / "verdict.json"
        self.timeout_path = directory / "timeout.json"
        self.boot_id = BOOT_ID.read_text().strip()
        self.pid_namespace = os.stat("/proc/self/ns/pid").st_ino
        self.interrupt_signal = None

    @contextmanager
    def lock(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / "clock.lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def start(self, limit_s):
        with self.lock():
            if self.record_path.exists():
                record = read(self.record_path)
                if record["limit_s"] != limit_s:
                    raise ValueError("The round limit is already fixed")
            else:
                epoch_path = self.directory / "start.epoch"
                now = time.time()
                monotonic = time.monotonic()
                try:
                    with epoch_path.open("x") as stream:
                        stream.write(f"{now:.9f}\n")
                except FileExistsError:
                    pass
                start = float(epoch_path.read_text())
                if not math.isfinite(start) or start > now:
                    raise ValueError(f"Invalid round start in {epoch_path}")
                record = {
                    "start_epoch": start,
                    "deadline_epoch": start + limit_s,
                    "deadline_monotonic": monotonic + limit_s - (now - start),
                    "limit_s": limit_s,
                    "boot_id": self.boot_id,
                    "phase": "task",
                    "evidence": None,
                    "tasks": [],
                    "groups": {},
                }
                publish(self.record_path, record)
            return self.status_locked(record)

    def remaining(self, record):
        if record["boot_id"] == self.boot_id:
            return record["deadline_monotonic"] - time.monotonic()
        return record["deadline_epoch"] - time.time()

    def status_locked(self, record):
        remaining = self.remaining(record)
        if self.verdict_path.exists():
            state = "finished"
        elif self.timeout_path.exists() or remaining <= 0:
            state = "timeout"
            if record["boot_id"] == self.boot_id:
                for group in record["groups"].values():
                    if (isinstance(group, dict) and group["namespace"] == self.pid_namespace
                            and process_matches(group["pid"], group["start"])):
                        kill_session(group["pid"])
            if not self.timeout_path.exists():
                publish(self.timeout_path, {
                    **record, "state": state, "detected_epoch": time.time(),
                })
        else:
            state = "active"
        return {**record, "state": state, "remaining_s": max(0, remaining)}

    def status(self):
        with self.lock():
            return self.status_locked(read(self.record_path))

    def phase(self, name, evidence, tasks):
        with self.lock():
            record = read(self.record_path)
            status = self.status_locked(record)
            if status["state"] == "active":
                record["phase"] = name
                if evidence is not None:
                    record["evidence"] = evidence
                if tasks is not None:
                    record["tasks"] = tasks
                publish(self.record_path, record)
                return self.status_locked(record)
            return status

    def finish(self, source):
        payload = read(source)
        if not isinstance(payload, dict):
            raise ValueError("The verdict must be a JSON object")
        with self.lock():
            record = read(self.record_path)
            status = self.status_locked(record)
            if status["state"] != "active":
                return status
            if record["groups"] or record["tasks"]:
                raise ValueError("The round still has registered work")
            payload["clock"] = {
                "start_epoch": record["start_epoch"],
                "deadline_epoch": record["deadline_epoch"],
                "elapsed_s": record["limit_s"] - self.remaining(record),
            }
            pending = stage_json(self.verdict_path, payload)
            if self.remaining(record) <= 0:
                pending.unlink()
                return self.status_locked(record)
            pending.replace(self.verdict_path)
            if self.remaining(record) <= 0:
                self.verdict_path.unlink()
            return self.status_locked(record)

    def watch(self):
        while True:
            status = self.status()
            if status["state"] != "active":
                return status
            time.sleep(min(status["remaining_s"], 0.25))

    def interrupt(self, signum, _frame):
        self.interrupt_signal = signum

    def run(self, phase, command):
        with self.lock():
            record = read(self.record_path)
            status = self.status_locked(record)
            if status["state"] == "timeout":
                return TIMEOUT
            if status["state"] == "finished":
                raise ValueError("The round already has a verdict")
            child = subprocess.Popen(command, start_new_session=True)
            group = f"{self.pid_namespace}:{child.pid}"
            try:
                record["groups"][group] = {
                    "namespace": self.pid_namespace,
                    "pid": child.pid,
                    "start": process_start(child.pid),
                }
                record["phase"] = phase
                publish(self.record_path, record)
            except BaseException:
                kill_session(child.pid)
                child.wait()
                raise

        try:
            while not os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                remaining = self.remaining(record)
                if remaining <= 0 or self.interrupt_signal is not None:
                    break
                time.sleep(min(remaining, 0.05))
        finally:
            with self.lock():
                record = read(self.record_path)
                status = self.status_locked(record)
                # Retain the unreaped leader until all session members have
                # been signaled, so the kernel cannot reuse the session ID.
                kill_session(child.pid)
                child.wait()
                del record["groups"][group]
                publish(self.record_path, record)
        if status["state"] == "timeout":
            return TIMEOUT
        if self.interrupt_signal is not None:
            return 128 + self.interrupt_signal
        return child.returncode if child.returncode >= 0 else 128 - child.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("start", "watch", "status", "phase", "run", "finish"):
        commands.add_parser(name).add_argument("--round-dir", type=Path, required=True)
    commands.choices["start"].add_argument("--limit-seconds", type=float, default=LIMIT_S)
    phase = commands.choices["phase"]
    phase.add_argument("--name", required=True)
    phase.add_argument("--evidence")
    phase.add_argument("--tasks", nargs="*")
    run = commands.choices["run"]
    run.add_argument("--phase", required=True)
    run.add_argument("command", nargs=argparse.REMAINDER)
    commands.choices["finish"].add_argument("--verdict", required=True, type=Path)
    args = parser.parse_args()

    if args.action == "start" and not 0 < args.limit_seconds <= LIMIT_S:
        parser.error(f"The round limit must be in (0, {LIMIT_S}] seconds")
    if args.action == "run" and (len(args.command) < 2 or args.command[0] != "--"):
        parser.error("Use -- before the command to run")
    clock = RoundClock(args.round_dir)
    try:
        if args.action == "start":
            status = clock.start(args.limit_seconds)
        elif args.action == "run":
            for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                signal.signal(signum, clock.interrupt)
            return clock.run(args.phase, args.command[1:])
        elif args.action == "phase":
            status = clock.phase(args.name, args.evidence, args.tasks)
        elif args.action == "finish":
            status = clock.finish(args.verdict)
        else:
            status = getattr(clock, args.action)()
    except (OSError, ValueError) as error:
        print(f"{args.round_dir.name}: {error}", file=sys.stderr)
        return 1
    print(json.dumps(status), flush=True)
    return TIMEOUT if status["state"] == "timeout" else 0


if __name__ == "__main__":
    sys.exit(main())
