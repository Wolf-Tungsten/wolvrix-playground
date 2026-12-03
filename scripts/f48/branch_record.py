"""Collect and decode retired conditional branch samples for F48."""

from collections import Counter, defaultdict
from contextlib import ExitStack
import json
import mmap
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
from types import SimpleNamespace

import gate
from measure_pmu import read_stat
from noise import measurement_locks
from run_perf import EXPECTED, command_for, environment, read_run_endpoint


INSTRUCTIONS = "instructions:u"
CONDITIONAL = "ex_ret_cond:u"
ALL_MISSES = "ex_ret_brn_misp:u"
DIRECTION_MISSES = "ex_ret_msprd_brnch_instr_dir_msmtch:u"
UNCONDITIONAL_MISSES = "ex_ret_uncond_brnch_instr_mispred:u"
STAT_EVENTS = (INSTRUCTIONS, CONDITIONAL, ALL_MISSES, DIRECTION_MISSES, UNCONDITIONAL_MISSES)
IBS_EVENT = "ibs_op/cnt_ctl=1,swfilt=1/u"
IBS_PERIOD = 131072
CORE_PERIOD = 65536

# These are the Linux perf report -D text formats from util/event.c and util/session.c.
HEX = r"(?:0x)?[0-9a-f]+"
MMAP = re.compile(rf"PERF_RECORD_MMAP2? (\d+)/\d+: \[({HEX})\(({HEX})\) @ ({HEX})"
                  r"[^\]]*\]: (\S+) (.+)$")
SAMPLE = re.compile(rf"PERF_RECORD_SAMPLE\(IP, 0x([0-9a-f]+)\): (\d+)/\d+: "
                    rf"({HEX}) period: (\d+)")
THROTTLE_TIME = re.compile(rf"(\d+)\s+{HEX} \[{HEX}\]: PERF_RECORD_(?:UN)?THROTTLE")
LOSS = re.compile(r"PERF_RECORD_(LOST(?:_SAMPLES)?)\b(?:\s+lost\s+(\d+))?")
IBS_RETIRED = 1 << 37
IBS_MISPREDICTED = 1 << 36
IBS_RETURN = 1 << 34
IBS_RIP_INVALID = 1 << 38
IBS_FUSED = 1 << 39
MISC_EXACT_IP = 1 << 14
MISC_USER = 2
PREFIXES = {0x26, 0x2e, 0x36, 0x3e, 0x64, 0x65, 0x66, 0x67, 0xf0, 0xf2, 0xf3, *range(0x40, 0x50)}
DISASSEMBLED = re.compile(r"^\s*([0-9a-f]+):[ \t]+((?:[0-9a-f]{2} )*[0-9a-f]{2})\s+")
SAMPLE_RATE_LIMIT = Path("/proc/sys/kernel/perf_event_max_sample_rate")


def run_workload(args, run, perf, artifact, env):
    run.mkdir(parents=True, exist_ok=True)
    launch = gate.launch_metadata()
    prefix = ["timeout", "--signal=KILL", "300s", "taskset", "-c", str(args.cpu),
              *perf, "--", *launch["prefix"], "stdbuf", "-oL", "-eL"]
    command = command_for(args, run, "grh", "base", prefix)
    command_text = shlex.join(command)
    evidence_path = run / "evidence.json"
    identity = {"command": command_text, "binary_sha256": args.sha256}
    if artifact.is_file() and evidence_path.is_file():
        existing = json.loads(evidence_path.read_text())
        if all(existing.get(key) == value for key, value in identity.items()):
            print(f"REUSE {run.name}", flush=True)
            return existing
    gate.quiet()
    evidence_path.unlink(missing_ok=True)
    (run / "command.txt").write_text(command_text + "\n")
    log = run / "make.log"
    print(f"START {run.name}", flush=True)
    with log.open("w") as stream:
        result = subprocess.run(command, cwd=gate.ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        excerpt = log.read_text(errors="replace").splitlines()[-25:]
        raise ValueError(f"{command_text}\nexit={result.returncode}\n" + "\n".join(excerpt))
    *endpoint, host_s = read_run_endpoint(log)
    launch_line = re.search(r"^\[F48 launch\].*$", log.read_text(), re.M)
    if tuple(endpoint) != args.expected_endpoint or not launch_line or not artifact.is_file():
        raise ValueError(f"{command_text}\n{log}: unexpected endpoint {endpoint} or missing launch evidence")
    print(f"DONE {run.name} host={host_s:.2f}s", flush=True)
    evidence = {**identity, "endpoint": endpoint, "host_s": host_s, "launch_evidence": launch_line[0]}
    gate.publish(evidence_path, evidence, workspace=args.workspace)
    return evidence


def stat(args, run, events, env):
    csv = run / "perf.csv"
    command = ["perf", "stat", "-x;", "--no-scale", "-o", str(csv), "-e", "{" + ",".join(events) + "}"]
    row = run_workload(args, run, command, csv, env)
    counts, percent, _, _ = read_stat(csv)
    if counts.keys() != set(events):
        raise ValueError(f"{row['command']}\n{csv}: expected counters {events}, got {list(counts)}")
    return {**row, "counts": counts, "running_percent": percent, "csv": csv.read_text()}


def record(args, run, event, period, env, raw=False):
    command = ["perf", "record", "--no-buildid", "--no-buildid-cache", "--period"]
    if raw:
        command.append("--raw-samples")
    data = run / "perf.data"
    command += ["-e", event, "-c", str(period), "-o", str(data)]
    return run_workload(args, run, command, data, env)


def read_records(stream, ibs):
    """Return user-space PCs, their recorded weights, and the raw IBS op flags."""
    maps = defaultdict(list)
    locations = Counter()
    diagnostics = Counter(throttle_records=0, unthrottle_records=0, throttled_time_ns=0,
                          lost_record_notifications=0, lost_samples_notifications=0)
    op = None
    recorded_rip = None
    throttle_start = None
    for line in stream:
        if line.startswith("ibs_op_data:"):
            op = int(line.split(maxsplit=2)[1], 16)
        elif line.startswith("IbsOpRip:"):
            recorded_rip = int(line.split()[1], 16)
        elif "PERF_RECORD_SAMPLE(IP" in line:
            match = SAMPLE.search(line)
            if not match:
                raise ValueError(f"Unrecognized perf sample header {line.rstrip()}")
            misc, pid, ip, period = (int(field, base) for field, base in zip(match.groups(), (16, 10, 16, 10)))
            diagnostics["recorded_samples"] += 1
            if ibs and op is None:
                diagnostics["missing_raw_ops"] += 1
            elif misc & 7 != MISC_USER:
                diagnostics["non_user_samples"] += 1
            else:
                sample_period = period or 1
                diagnostics["sample_weight"] += sample_period
                if not ibs or op & IBS_RETIRED:
                    if ibs and not op & IBS_RIP_INVALID and (recorded_rip != ip or not misc & MISC_EXACT_IP):
                        diagnostics["inconsistent_rip_samples"] += 1
                        diagnostics["inconsistent_rip_miss_samples"] += bool(op & IBS_MISPREDICTED)
                        op |= IBS_RIP_INVALID
                    flags = op >> 32 if ibs else 0
                    locations[(pid, ip, flags, sample_period)] += 1
            op = None
            recorded_rip = None
        elif "PERF_RECORD_MMAP" in line:
            match = MMAP.search(line)
            if match:
                pid, start, length, offset, protection, filename = match.groups()
                if "x" in protection and filename.startswith("/"):
                    address = int(start, 16)
                    end = address + int(length, 16)
                    maps[int(pid)].append((address, end, int(offset, 16), str(Path(filename).resolve())))
        elif "PERF_RECORD_THROTTLE" in line:
            diagnostics["throttle_records"] += 1
            match = THROTTLE_TIME.search(line)
            throttle_start = int(match[1]) if match else None
        elif "PERF_RECORD_UNTHROTTLE" in line:
            diagnostics["unthrottle_records"] += 1
            if throttle_start is not None and (match := THROTTLE_TIME.search(line)):
                diagnostics["throttled_time_ns"] += max(0, int(match[1]) - throttle_start)
            throttle_start = None
        elif "PERF_RECORD_LOST" in line and (match := LOSS.search(line)):
            kind = "record" if match[1] == "LOST" else "samples"
            diagnostics[f"lost_{kind}_notifications"] += 1
            if match[2]:
                diagnostics[f"reported_lost_{kind}_count"] += int(match[2])
    return maps, locations, diagnostics


def executable_segments(contents):
    if contents[:7] != b"\x7fELF\x02\x01\x01" or struct.unpack_from("<H", contents, 18)[0] != 62:
        raise ValueError("Expected a little-endian x86-64 ELF")
    table = struct.unpack_from("<Q", contents, 32)[0]
    entry_size, count = struct.unpack_from("<HH", contents, 54)
    segments = []
    for index in range(count):
        kind, flags, offset, vaddr, _, size = struct.unpack_from("<IIQQQQ", contents, table + index * entry_size)
        if kind == 1 and flags & 1:
            segments.append((offset, offset + size, vaddr))
    return segments


def branch_opcode(contents, offset):
    for index in range(offset, min(offset + 15, len(contents))):
        code = contents[index]
        if code not in PREFIXES:
            return (0x70 <= code <= 0x7f or 0xe0 <= code <= 0xe3
                    or (code == 0x0f and index + 1 < len(contents) and 0x80 <= contents[index + 1] <= 0x8f))
    return False


def resolve_sample(stack, files, mappings, ip):
    for start, end, offset, dso in reversed(mappings):
        if start <= ip < end:
            file_offset = ip - start + offset
            break
    else:
        return "[unmapped]", None, None
    if dso not in files:
        try:
            with Path(dso).open("rb") as stream:
                contents = stack.enter_context(mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ))
            files[dso] = contents, executable_segments(contents)
        except (OSError, ValueError, struct.error):
            files[dso] = None, ()
    contents, segments = files[dso]
    for segment_start, segment_end, vaddr in segments:
        if segment_start <= file_offset < segment_end:
            return dso, vaddr + file_offset - segment_start, branch_opcode(contents, file_offset)
    return dso, None, None


def fused_branch_addresses(dso, wanted, env, errors):
    """Map a fused sample at the first instruction to the immediately following Jcc."""
    llvm_objdump = shutil.which("llvm-objdump")
    command = [llvm_objdump, "-d", dso] if llvm_objdump else ["objdump", "-dw", dso]
    with subprocess.Popen(command, env=env, text=True, stdout=subprocess.PIPE, stderr=errors) as process:
        found = {}
        previous = None
        previous_end = None
        for line in process.stdout:
            match = DISASSEMBLED.match(line)
            if match is None:
                if line.strip():
                    previous = None
                    previous_end = None
                continue
            address, raw = match.groups()
            address = int(address, 16)
            if address == previous_end and branch_opcode(bytes.fromhex(raw), 0):
                found[previous] = address
            if address in wanted:
                previous = address
                previous_end = address + len(raw.split())
            else:
                previous = None
                previous_end = None
        if process.wait():
            raise ValueError(f"{shlex.join(command)}: exit {process.returncode}")
    return found


def decode(run, binary, env, *, ibs, miss_only=False):
    decode_command = ["perf", "report", "-D", "-i", str(run / "perf.data")]
    errors_path = run / "decode.stderr"
    with errors_path.open("w") as errors:
        with subprocess.Popen(decode_command, env=env, text=True,
                              stdout=subprocess.PIPE, stderr=errors) as process:
            maps, locations, diagnostics = read_records(process.stdout, ibs)
            if process.wait():
                raise ValueError(f"{shlex.join(decode_command)}: exit {process.returncode}\n"
                                 + errors_path.read_text())
    samples = defaultdict(lambda: [0, 0])
    fused = defaultdict(Counter)
    files = {}
    with ExitStack() as stack:
        for (pid, ip, flags, period), records in locations.items():
            op = flags << 32
            miss = bool(op & IBS_MISPREDICTED) if ibs else miss_only
            if ibs and (op & (IBS_RIP_INVALID | IBS_RETURN)):
                kind = "invalid_rip" if op & IBS_RIP_INVALID else "return"
                diagnostics[f"{kind}_samples"] += records
                diagnostics[f"{kind}_miss_samples"] += miss * records
                continue
            dso, address, conditional = resolve_sample(stack, files, maps[pid], ip)
            if ibs and not conditional:
                if op & IBS_FUSED and address is not None:
                    fused[dso][address, miss] += records
                else:
                    kind = "no_opcode" if conditional is None else "nonconditional"
                    diagnostics[f"{kind}_samples"] += records
                    diagnostics[f"{kind}_miss_samples"] += miss * records
                continue
            key = (dso, address if dso == str(binary) else None)
            weight = records if ibs else records * period
            samples[key][0] += weight if not miss_only else 0
            samples[key][1] += weight if miss else 0
            diagnostics["conditional_samples"] += records if not miss_only else 0
            diagnostics["conditional_miss_samples"] += records if miss else 0
    with errors_path.open("a") as errors:
        for dso, offsets in fused.items():
            fixes = fused_branch_addresses(dso, {address for address, _ in offsets}, env, errors)
            for (address, miss), records in offsets.items():
                if address not in fixes:
                    diagnostics["fused_unknown_samples"] += records
                    diagnostics["fused_unknown_miss_samples"] += miss * records
                    continue
                key = (dso, fixes[address] if dso == str(binary) else None)
                samples[key][0] += records
                samples[key][1] += miss * records
                diagnostics["conditional_samples"] += records
                diagnostics["conditional_miss_samples"] += miss * records
                diagnostics["fused_address_adjusted_samples"] += records
    required = ("conditional_miss_samples",) if miss_only else ("conditional_samples",)
    if ibs:
        required += ("conditional_miss_samples",)
    if any(not diagnostics[key] for key in required):
        raise ValueError(f"{shlex.join(decode_command)}: no usable samples for {required}. "
                         f"Decoded {dict(diagnostics)}.\n" + errors_path.read_text())
    return samples, {"decode_command": shlex.join(decode_command), "sample_counts": dict(diagnostics),
                     "decode_stderr": errors_path.read_text()}


def collect(binary, frontier_binary, output, cpu, lock, rtl, *,
            workspace=gate.WORK, expected_endpoint=EXPECTED["grh"]):
    """Return per-PC conditional/mispredict weights plus launch and scaling evidence."""
    if cpu != 2:
        raise ValueError("F48 branch sampling uses CPU 2")
    binary = binary.resolve(strict=True)
    frontier_binary = frontier_binary.resolve(strict=True)
    if not (rtl / "rtl/SimTop.sv").is_file():
        raise ValueError(f"Missing prebuilt XiangShan RTL {rtl / 'rtl/SimTop.sv'}")
    for executable in (binary, frontier_binary):
        if (executable.parents[1] / "emu").resolve(strict=True) != executable:
            raise ValueError(f"Harness points to a different emulator from {executable}")
    scratch = gate.inside(output / "tmp" / "branch-perf", workspace)
    scratch.mkdir(parents=True, exist_ok=True)
    env = environment()
    env.update(TMPDIR=str(scratch), PERF_BUILDID_DIR=str(scratch / "buildid"),
               PERF_CONFIG_NOGLOBAL="1", PERF_CONFIG_NOSYSTEM="1")
    samples = defaultdict(lambda: [0, 0])
    records = []
    failures = []
    with measurement_locks(lock, workspace):
        common = dict(cpu=cpu, rtl=rtl, workspace=workspace, expected_endpoint=expected_endpoint)
        args = SimpleNamespace(**common, grh=binary, sha256=gate.digest(binary))
        reference = SimpleNamespace(**common, grh=frontier_binary, sha256=gate.digest(frontier_binary))
        decoded = scratch / "decoded-samples.json"
        identity = {"collector_sha256": gate.digest(Path(__file__)), "cpu": cpu, "rtl": str(rtl),
                    "binary": str(binary), "binary_sha256": args.sha256,
                    "frontier": str(frontier_binary), "frontier_sha256": reference.sha256}
        if decoded.is_file():
            existing = json.loads(decoded.read_text())
            if existing["identity"] == identity:
                print("REUSE decoded branch samples", flush=True)
                samples = {(dso, address): (branches, misses)
                           for dso, address, branches, misses in existing["samples"]}
                return samples, existing["metadata"]
        baseline = stat(reference, scratch / "stat-frontier", (INSTRUCTIONS,), env)
        line_tables = stat(args, scratch / "stat-line-tables", STAT_EVENTS, env)
        instructions = line_tables["counts"][INSTRUCTIONS]
        baseline_instructions = baseline["counts"][INSTRUCTIONS]
        relative_difference = (instructions - baseline_instructions) / baseline_instructions
        if abs(relative_difference) > 0.0001:
            raise ValueError(f"Instruction count {instructions:,} differs from frontier "
                             f"{baseline_instructions:,} by {relative_difference:+.6%}")
        print(f"Instructions {instructions:,} vs frontier {baseline_instructions:,} "
              f"({relative_difference:+.6%})", flush=True)
        for ordinal in (1, 2):
            run = scratch / f"ibs-{ordinal}"
            try:
                evidence = record(args, run, IBS_EVENT, IBS_PERIOD, env, raw=True)
                weights, diagnostics = decode(run, binary, env, ibs=True)
            except ValueError as error:
                failures.append(str(error))
                print(error, flush=True)
                break
            records.append({**evidence, **diagnostics, "event": IBS_EVENT, "period": IBS_PERIOD})
            for address, (executed, misses) in weights.items():
                samples[address][0] += executed
                samples[address][1] += misses
        if samples:
            mechanism = "AMD IBS Op with retired-branch and mispredict flags"
            notes = [
                "Both distributions come from the same user-space IBS Op runs. Each selected retired "
                "conditional branch sample contributes one observation. The IBS trigger counts micro-ops, "
                "and that sampling distribution can differ from retired instruction counts.",
                "The decoder reads perf's raw IBS flags and selects x86 Jcc, JCXZ and LOOP instructions. "
                "When a fused branch sample lands on the first instruction, machine-code disassembly "
                "requires a conditional branch opcode immediately after that instruction.",
                "Valid IBS RIPs have no event-interrupt skid. Invalid RIPs and samples with unavailable "
                "opcodes cannot be confirmed as conditional and are reported in the decoder counts. "
                "Fused samples without an adjacent confirmed branch are excluded as well.",
            ]
        else:
            mechanism = "Core PMU retirement interrupts with non-precise sampled IPs"
            notes = [
                "Core PMU overflow interrupts skid past the triggering instruction. Recorded PCs can "
                "map to other statements or symbols, including branch-free expressions.",
                "The fallback miss event includes unconditional misses. Perf stat records their run-wide "
                "count but the interrupted IP does not identify their individual locations.",
            ]
            for name, event in (("conditional", CONDITIONAL), ("mispredicted", ALL_MISSES)):
                run = scratch / f"core-{name}"
                evidence = record(args, run, event, CORE_PERIOD, env)
                weights, diagnostics = decode(run, binary, env, ibs=False, miss_only=name == "mispredicted")
                records.append({**evidence, **diagnostics, "event": event, "period": CORE_PERIOD})
                for address, (executed, misses) in weights.items():
                    samples[address][0] += executed
                    samples[address][1] += misses
        if gate.digest(binary) != args.sha256 or gate.digest(frontier_binary) != reference.sha256:
            raise ValueError("An emulator changed during branch sampling")
        counts = line_tables["counts"]
        max_sample_rate = int(SAMPLE_RATE_LIMIT.read_text())
        if any(row["sample_counts"]["throttle_records"] for row in records):
            notes.append(f"Perf recorded sampling throttles. The kernel limit observed after recording "
                         f"was {max_sample_rate:,} samples per second. Throttling can bias coverage of "
                         "different workload phases. The counts distinguish throttle notifications from "
                         "perf loss notifications.")
        notes.append("Conditional miss estimates use the retired direction-mismatch PMU count. "
                     "Total misses minus unconditional indirect misses is reported as a cross-check.")
        all_minus_unconditional = counts[ALL_MISSES] - counts[UNCONDITIONAL_MISSES]
        metadata = {
            "mechanism": mechanism, "notes": notes, "cpu": cpu, "launch": gate.launch_metadata(),
            "kernel": os.uname().release, "records": records, "failed_attempts": failures,
            "perf_max_sample_rate_observed": max_sample_rate,
            "conditional_branches_total": counts[CONDITIONAL],
            "conditional_mispredictions_total": counts[DIRECTION_MISSES],
            "all_mispredictions_total": counts[ALL_MISSES],
            "all_minus_unconditional": all_minus_unconditional,
            "conditional_counter_difference": all_minus_unconditional - counts[DIRECTION_MISSES],
            "instruction_relative_difference": relative_difference,
            "stat_frontier": baseline, "stat_line_tables": line_tables,
        }
        gate.publish(decoded, {"identity": identity, "metadata": metadata,
                               "samples": [[dso, address, *counts] for (dso, address), counts in samples.items()]},
                     workspace=workspace)
    return dict(samples), metadata
