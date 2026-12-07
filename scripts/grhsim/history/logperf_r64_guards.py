"""Recover scalar write-enable check frequency from measured node activations."""

import csv
from pathlib import Path
import re


ENTER = re.compile(r"\+\+(?:grh|f54)_count_exec_\[(\d+)\];")
EXIT = re.compile(r"(?P<prefix>grh|f54)_count_changed_\[\d+\] \+= (?P=prefix)_count_changed;")
SEGMENT = re.compile(r"\bImpl::compute_node_(\d+)_segment_\w+\(")
FRAME_ENABLE = re.compile(r"if \(frame\.(?:grh|f54)_write_enabled_\d+\) \{")


def summarize(model: Path, counts: Path, cycles: int):
    with (counts / "nodes.tsv").open(newline="") as stream:
        executions = {
            int(row["node"]): int(row["executions"])
            for row in csv.DictReader(stream, delimiter="\t")
            if row["kind"] == "write"
        }
    seen = set()
    issues = set()
    total = sites = 0
    for source in model.glob("grhsim_LogPerfEndpoint_tu*.cpp"):
        guards = set()
        node = None
        depth = 0
        blocks = []
        with source.open() as stream:
            for number, line in enumerate(stream, 1):
                statement = line.strip()
                if node is None:
                    if match := ENTER.fullmatch(statement):
                        candidate = int(match[1])
                        if candidate in executions:
                            seen.add(candidate)
                            node, depth = candidate, 1
                    elif match := SEGMENT.search(statement):
                        candidate = int(match[1])
                        if candidate in executions:
                            node, depth = candidate, 0
                    continue
                if statement.startswith("#line "):
                    continue
                if EXIT.fullmatch(statement):
                    node = None
                    blocks.clear()
                    continue
                control = None
                if statement.startswith("if (") and statement.endswith(" {"):
                    if statement.startswith(("if (next !=", "if (grh_runtime::stateDiffers",
                                             "if (f54_runtime::stateDiffers")):
                        control = "change"
                    elif FRAME_ENABLE.fullmatch(statement):
                        control = "frame"
                    else:
                        control = "if"
                elif statement.startswith(("for (", "while (", "switch (", "} else")):
                    control = "other"
                if control:
                    blocks.append((depth, number, control))
                if statement == "++perf_.touchedWriteCount;":
                    if not blocks or blocks[-1][2] != "change":
                        issues.add(f"{source.name}:{number} unrecognized write change check")
                    possible = [block for block in blocks if block[2] != "change"]
                    if len(possible) > 1 or any(block[2] == "other" for block in possible):
                        issues.add(f"{source.name}:{number} nested or looped write enable")
                    for _, guard_line, _ in possible:
                        guards.add((node, guard_line))
                if control == "frame":
                    if len(blocks) != 1:
                        issues.add(f"{source.name}:{number} nested segmented write enable")
                    guards.add((node, number))
                depth += statement.count("{") - statement.count("}")
                while blocks and depth <= blocks[-1][0]:
                    blocks.pop()
                if depth <= 0:
                    node = None
                    blocks.clear()
        total += sum(executions[node] for node, _ in guards)
        sites += len(guards)
    missing = executions.keys() - seen
    if missing:
        issues.add(f"{len(missing)} write nodes lack activation sites")
    if not sites:
        issues.add("no scalar write-enable sites identified")
    return {
        "write_guard_checks_per_cycle": total / cycles if not issues else None,
        "write_guard_sites": sites,
        "write_guard_count_issues": sorted(issues)[:10],
    }
