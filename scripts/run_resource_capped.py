"""Run one workload in an independent, memory-capped user systemd service."""

from __future__ import annotations

import argparse
import errno
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import uuid


SCHEMA = "wolvrix.resource-capped.v1"
PROPERTIES = (
    "Id", "LoadState", "ActiveState", "SubState", "Result", "ExecMainCode",
    "ExecMainStatus", "ControlGroup", "MemoryCurrent", "MemoryPeak",
    "MemoryMax", "MemorySwapMax", "OOMPolicy", "KillMode",
    "RuntimeMaxUSec", "RuntimeRandomizedExtraUSec", "KillSignal", "SendSIGKILL",
    "ManagedOOMPreference",
)


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def unified_cgroup() -> str:
    for line in Path("/proc/self/cgroup").read_text().splitlines():
        if line.startswith("0::/"):
            return line[3:]
    raise RuntimeError("cgroup v2 is required")


def read_oom_preference(directory: Path) -> dict:
    attributes = {}
    for preference in ("avoid", "omit"):
        try:
            attributes[preference] = os.getxattr(directory, "user.oomd_" + preference).decode("ascii")
        except OSError as error:
            if error.errno != errno.ENODATA:
                raise
            attributes[preference] = None
    actual = "omit" if attributes["omit"] == "1" else "avoid" if attributes["avoid"] == "1" else "none"
    data = {"actual": actual, "xattrs": attributes, "cgroup_uid": directory.stat().st_uid}
    for ancestor in directory.parents:
        if re.fullmatch(r"user@\d+\.service", ancestor.name):
            data["user_manager_path"] = str(ancestor.relative_to("/sys/fs/cgroup"))
            data["user_manager_uid"] = ancestor.stat().st_uid
            data["user_manager_owner_matches"] = data["cgroup_uid"] in (0, data["user_manager_uid"])
            break
    return data


def read_cgroup(oom_preference: str = "none") -> dict:
    group = unified_cgroup()
    directory = Path("/sys/fs/cgroup") / group.lstrip("/")
    data = {"path": group}
    for name in ("memory.current", "memory.peak", "memory.max", "memory.swap.max",
                 "memory.swap.current", "memory.oom.group"):
        value = (directory / name).read_text().strip()
        data[name] = int(value) if value.isdigit() else value
    for name in ("memory.events", "memory.events.local", "memory.swap.events"):
        data[name] = {key: int(value) for key, value in
                      (line.split() for line in (directory / name).read_text().splitlines())}
    if oom_preference != "none":
        data["managed_oom_preference"] = read_oom_preference(directory)
    return data


def valid_enforcement(data: dict, limit: int, parent: str) -> bool:
    group = data.get("path", "")
    return (bool(group) and group != parent and not group.startswith(parent.rstrip("/") + "/")
            and data.get("memory.max") == limit
            and data.get("memory.swap.max") == 0
            and data.get("memory.oom.group") == 1)


def collect(path: Path, limit: int, parent: str, verify: bool, unit: str | None = None,
            oom_preference: str = "none") -> int:
    data = {"schema": SCHEMA, "time": time.time(), "unit": unit}
    try:
        data["cgroup"] = read_cgroup(oom_preference) if oom_preference != "none" else read_cgroup()
        data["enforcement_verified"] = (valid_enforcement(data["cgroup"], limit, parent)
            and (unit is None or Path(data["cgroup"]["path"]).name == unit))
        if not data["enforcement_verified"]:
            data["error"] = "separate cgroup, memory.max, swap.max or oom.group did not match"
        if oom_preference != "none":
            shown = control(["show", unit or Path(data["cgroup"]["path"]).name,
                             "--property=ManagedOOMPreference"])
            data["systemd_properties"] = dict(line.split("=", 1) for line in shown.stdout.splitlines() if "=" in line)
            data["managed_oom_preference_requested"] = oom_preference
            actual = data["cgroup"].get("managed_oom_preference", {})
            data["managed_oom_preference_verified"] = bool(
                shown.returncode == 0 and data["systemd_properties"].get("ManagedOOMPreference") == oom_preference
                and actual.get("actual") == oom_preference and actual.get("user_manager_owner_matches"))
            data["enforcement_verified"] &= data["managed_oom_preference_verified"]
            if not data["managed_oom_preference_verified"]:
                data["error"] = "ManagedOOMPreference property, cgroup xattr or user-manager ownership did not match"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        data["enforcement_verified"] = False
        data["error"] = str(error)
    if not verify:
        # systemd supplies these to ExecStopPost even when the main group was OOM-killed.
        data["service_result"] = os.environ.get("SERVICE_RESULT")
        data["exit_code"] = os.environ.get("EXIT_CODE")
        data["exit_status"] = os.environ.get("EXIT_STATUS")
    write_json(path, data)
    return 0 if not verify or data["enforcement_verified"] else 125


def systemd_word(value: str) -> str:
    # Exec*= uses systemd syntax, not shell syntax. ':' disables $ expansion;
    # literal percent specifiers and quoted backslashes still need escaping.
    if any(character in value for character in ("\x00", "\n", "\r")):
        raise ValueError("newline/NUL in systemd executable argument")
    return '"' + value.replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"') + '"'


def exec_property(arguments: list[str]) -> str:
    return ":" + " ".join(systemd_word(argument) for argument in arguments)


def service_environment(environment: dict[str, str]) -> dict[str, str]:
    result = dict(environment)
    # A service cannot inherit the caller's jobserver descriptors. Keep Make
    # overrides and other flags; the recursive entry explicitly selects -j1.
    for name in ("MAKEFLAGS", "MFLAGS"):
        if name in result:
            result[name] = re.sub(r"(?:^|\s)--jobserver-(?:auth|fds)=\S+", "", result[name]).strip()
    return result


def make_command(command: list[str], unit: str, limit: int, output: Path,
                 parent: str, environment: dict[str, str],
                 runtime_max_seconds: int | None = None, oom_preference: str = "none",
                 guard_pressure: bool = False) -> list[str]:
    script = str(Path(__file__).resolve())
    common = [sys.executable, script, "--memory-max-bytes", str(limit),
              "--parent-cgroup", parent, "--unit-id", unit]
    if oom_preference != "none":
        common.extend(("--managed-oom-preference", oom_preference))
    arguments = [
        "systemd-run", "--user", "--no-ask-password", "--wait", "--pipe",
        "--quiet", "--service-type=exec", "--expand-environment=no",
        "--unit=" + unit, "--slice=app.slice", "--working-directory=" + str(Path.cwd()),
        "--property=MemoryAccounting=yes", "--property=MemoryMax=" + str(limit),
        "--property=MemorySwapMax=0", "--property=OOMPolicy=kill",
        "--property=KillMode=control-group", "--property=TimeoutStopSec=5s",
        "--property=ExecStartPre=" + exec_property(common + ["--verify-cgroup", str(output) + ".start.json"]),
        "--property=ExecStopPost=" + exec_property(common + ["--collect-cgroup", str(output) + ".stop.json"]),
    ]
    if oom_preference != "none":
        arguments.append("--property=ManagedOOMPreference=" + oom_preference)
    if runtime_max_seconds is not None:
        # A service deadline reaches nested process groups as well. Keep the
        # recorder outside the service and collect evidence in ExecStopPost.
        arguments.extend(("--property=RuntimeMaxSec=" + str(runtime_max_seconds) + "s",
                          "--property=RuntimeRandomizedExtraSec=0"))
    if runtime_max_seconds is not None or guard_pressure:
        arguments.extend(("--property=KillSignal=SIGKILL", "--property=SendSIGKILL=yes"))
    # NAME without '=value' tells systemd-run to copy its own environment.
    # Values (which may contain secrets) never enter the command line or report.
    arguments.extend("--setenv=" + name for name in sorted(environment)
                     if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name))
    return arguments + ["--", *command]


def control(arguments: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", "--no-pager", *arguments],
                          text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=15, check=False)


class MemoryPressureGuard:
    def __init__(self, percent: float, seconds: float, parent: str):
        self.percent = percent
        self.seconds = seconds
        self.sources = [Path("/proc/pressure/memory")]
        for group in Path(parent).parents:
            if re.fullmatch(r"user@\d+\.service", group.name):
                self.sources.append(Path("/sys/fs/cgroup") / str(group).lstrip("/") / "memory.pressure")
                break
        self.previous_time = time.monotonic()
        self.previous_totals = {}
        self.sustained_since = {}
        for source in self.sources:
            avg10, total = self.read(source)
            if avg10 >= percent:
                raise RuntimeError(f"memory pressure already high at {source}: avg10={avg10}%")
            self.previous_totals[source] = total

    @staticmethod
    def read(source: Path) -> tuple[float, int]:
        for line in source.read_text().splitlines():
            name, _, fields = line.partition(" ")
            if name != "some":
                continue
            values = dict(field.split("=", 1) for field in fields.split())
            avg10 = float(values.get("avg10", "nan"))
            total = int(values.get("total", "-1"))
            if 0 <= avg10 <= 100 and total >= 0:
                return avg10, total
        raise ValueError(f"invalid memory PSI at {source}")

    def observe(self) -> dict | None:
        now = time.monotonic()
        elapsed = now - self.previous_time
        if elapsed <= 0:
            return None
        for source in self.sources:
            _, total = self.read(source)
            # PSI total counts wall time spent stalled in microseconds.
            percent = (total - self.previous_totals[source]) / (elapsed * 10_000)
            self.previous_totals[source] = total
            if percent < self.percent:
                self.sustained_since.pop(source, None)
                continue
            sustained = now - self.sustained_since.setdefault(source, self.previous_time)
            if sustained >= self.seconds:
                return {"source": str(source), "stall_percent": percent, "sustained_s": sustained}
        self.previous_time = now
        return None

    def run(self, arguments: list[str], environment: dict[str, str], unit: str, report: dict) -> int:
        with subprocess.Popen(arguments, env=environment) as child:
            try:
                while True:
                    try:
                        return child.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        trigger = self.observe()
                        if trigger:
                            report["pressure_trigger"] = trigger
                            print(f"[resource-cap] stopping {unit} for memory pressure at {trigger['source']}",
                                  file=sys.stderr, flush=True)
                            return 125
            finally:
                if child.poll() is None:
                    try:
                        stopped = control(["stop", unit])
                        if stopped.returncode:
                            raise RuntimeError("could not stop pressure-guarded service: " + stopped.stderr.strip())
                        report["systemd_run_returncode"] = child.wait(timeout=15)
                    finally:
                        if child.poll() is None:
                            child.kill()


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def run(command: list[str], limit: int, output: Path,
        runtime_max_seconds: int | None = None, oom_preference: str = "none",
        pressure_percent: float | None = None, pressure_seconds: float = 3.0) -> int:
    output = output.resolve()
    unit = "wolvrix-capped-" + uuid.uuid4().hex + ".service"
    report = {"schema": SCHEMA, "unit": unit, "memory_max_bytes": limit,
              "swap_max_bytes": 0, "started_at": time.time(),
              "status": "starting", "enforcement_verified": False}
    if oom_preference != "none":
        report["managed_oom_preference_requested"] = oom_preference
    if runtime_max_seconds is not None:
        report["runtime_max_seconds"] = runtime_max_seconds
    if pressure_percent is not None:
        report["pressure_limit_percent"] = pressure_percent
        report["pressure_limit_s"] = pressure_seconds
    write_json(output, report)
    started = time.monotonic()
    launched = False
    interrupted = False
    previous_handlers = {}
    status = 125
    try:
        # Retries use a new UUID unit. Never combine its result with evidence
        # left by an earlier service that used the same report path.
        for phase in ("start", "stop"):
            Path(str(output) + "." + phase + ".json").unlink(missing_ok=True)
        parent = unified_cgroup()
        availability = control(["show", "--property=Version"])
        if availability.returncode:
            raise RuntimeError("user systemd manager unavailable: " + availability.stderr.strip())
        pressure = (MemoryPressureGuard(pressure_percent, pressure_seconds, parent)
                    if pressure_percent is not None else None)
        environment = service_environment(dict(os.environ))
        arguments = make_command(command, unit, limit, output, parent, environment,
                                 runtime_max_seconds, oom_preference, guard_pressure=pressure is not None)

        def interrupt(signum, frame):
            raise KeyboardInterrupt

        for signum in (signal.SIGTERM, signal.SIGHUP):
            previous_handlers[signum] = signal.signal(signum, interrupt)
        launched = True
        print(f"[resource-cap] unit={unit} memory_max_bytes={limit} swap_max_bytes=0", flush=True)
        if pressure is None:
            status = subprocess.run(arguments, env=environment, check=False).returncode
            report["systemd_run_returncode"] = status
        else:
            status = pressure.run(arguments, environment, unit, report)
            report.setdefault("systemd_run_returncode", status)
    except KeyboardInterrupt:
        interrupted = True
        status = 130
        report["error"] = "invoking process interrupted"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        report["error"] = str(error)
        status = 125
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
        if launched:
            try:
                if interrupted:
                    control(["stop", unit])
                shown = control(["show", unit, *["--property=" + name for name in PROPERTIES]])
                report["systemd_properties"] = dict(line.split("=", 1) for line in shown.stdout.splitlines() if "=" in line)
                report["systemd_show_returncode"] = shown.returncode
                start = read_json(Path(str(output) + ".start.json"))
                stop = read_json(Path(str(output) + ".stop.json"))
                report["cgroup_start"] = start
                report["cgroup_stop"] = stop
                if oom_preference != "none":
                    report["managed_oom_preference_verified"] = bool(
                        start and stop and start.get("managed_oom_preference_verified")
                        and stop.get("managed_oom_preference_verified")
                        and start.get("managed_oom_preference_requested") == oom_preference
                        and stop.get("managed_oom_preference_requested") == oom_preference)
                report["enforcement_verified"] = bool(
                    start and stop and start.get("enforcement_verified") and stop.get("enforcement_verified")
                    and start.get("unit") == unit and stop.get("unit") == unit
                    and start.get("cgroup", {}).get("path") == stop.get("cgroup", {}).get("path"))
                if oom_preference != "none":
                    report["enforcement_verified"] &= report["managed_oom_preference_verified"]
                if not report["enforcement_verified"]:
                    report.setdefault("error", "memory enforcement evidence incomplete; refusing success")
                    if status == 0:
                        status = 125
                if stop:
                    report["memory_peak_bytes"] = stop.get("cgroup", {}).get("memory.peak")
                    report["result"] = stop.get("service_result")
                    report["exec_main_status"] = stop.get("exit_status")
                    report["exec_main_code"] = stop.get("exit_code")
            except (OSError, subprocess.SubprocessError, ValueError) as error:
                report["evidence_error"] = str(error)
                if status == 0:
                    status = 125
            finally:
                # Only this invocation's UUID unit is touched, never the parent scope.
                try:
                    control(["stop", unit])
                    control(["reset-failed", unit])
                except (OSError, subprocess.SubprocessError):
                    pass
        report["ended_at"] = time.time()
        report["elapsed_s"] = time.monotonic() - started
        report["returncode"] = status
        report["status"] = "success" if status == 0 else "failed"
        write_json(output, report)
    return status if status >= 0 else 128 - status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory-max-bytes", type=int, required=True)
    parser.add_argument("--runtime-max-seconds", type=int,
                        help="optional service-wide runtime deadline with immediate group SIGKILL")
    parser.add_argument("--managed-oom-preference", choices=("none", "avoid", "omit"), default="none",
                        help="optional preference for this service under user-manager memory pressure")
    parser.add_argument("--pressure-percent", type=float,
                        help="stop the service on sustained host or user-manager memory PSI")
    parser.add_argument("--pressure-seconds", type=float, default=3.0,
                        help="minimum time over the memory PSI limit")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--parent-cgroup", help=argparse.SUPPRESS)
    parser.add_argument("--unit-id", help=argparse.SUPPRESS)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--verify-cgroup", type=Path, help=argparse.SUPPRESS)
    modes.add_argument("--collect-cgroup", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.memory_max_bytes <= 0:
        parser.error("--memory-max-bytes must be positive")
    if args.runtime_max_seconds is not None and args.runtime_max_seconds <= 0:
        parser.error("--runtime-max-seconds must be positive")
    if args.pressure_percent is not None and not 0 < args.pressure_percent <= 100:
        parser.error("--pressure-percent must be in (0, 100]")
    if not math.isfinite(args.pressure_seconds) or args.pressure_seconds <= 0:
        parser.error("--pressure-seconds must be finite and positive")
    if args.verify_cgroup or args.collect_cgroup:
        if not args.parent_cgroup:
            parser.error("collector requires --parent-cgroup")
        return collect(args.verify_cgroup or args.collect_cgroup, args.memory_max_bytes,
                       args.parent_cgroup, args.verify_cgroup is not None, args.unit_id, args.managed_oom_preference)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not args.output or not command:
        parser.error("--output and a command after -- are required")
    return run(command, args.memory_max_bytes, args.output, args.runtime_max_seconds,
               args.managed_oom_preference, args.pressure_percent, args.pressure_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
