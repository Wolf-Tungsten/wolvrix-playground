#!/usr/bin/env python3
"""Check the GRHSIM rule tables against the C++ passes and their drivers."""

from collections import Counter
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
RULES = ROOT / "wolvrix/docs/grhsim-rules"
TRANSFORM = ROOT / "wolvrix/lib/transform"
PARTITION = TRANSFORM / "grhsim-partition"
PASS_NAME = r"grhsim-(?:(?:simplify|guide|partition|emit)-[a-z0-9-]+|guide|emit|stats)"
IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9]*"

# These preparation and follow-up steps run directly from StagePass.
DIRECT_STEPS = {
    "annotateDecodeFamilies": "decode.cpp",
    "classifyCones": "cones.cpp",
    "coarsenGraph": "partition.cpp",
    "verifySchedule": "verify.cpp",
    "collectStats": "partition.cpp",
}


def read_section(markdown, heading):
    match = re.search(rf"^## {re.escape(heading)}\s*\n(.*?)(?=^## |\Z)",
                      markdown, re.MULTILINE | re.DOTALL)
    return match[1] if match else ""


def table_rows(section):
    return [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in section.splitlines()
        if line.startswith("|") and not re.fullmatch(r"[| :\-]+", line)
    ]


def code_spans(cell):
    return re.findall(r"`([^`]+)`", cell)


def without_cpp_comments(source):
    # Preserve quoted names and command-line flags while skipping comments.
    pattern = r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
    return re.sub(pattern, lambda match: " " if match[0].startswith("/") else match[0],
                  source, flags=re.DOTALL)


def check_passes(readme, report):
    factory = without_cpp_comments((TRANSFORM / "pass_factory.cpp").read_text(encoding="utf-8"))
    registration = re.search(
        r"availableTransformPasses\s*\(\s*\)\s*\{\s*return\s*\{([^}]*)\}", factory
    )
    if registration is None:
        report("pass", "pass_factory.cpp", "找不到 availableTransformPasses 注册表")
    registered = Counter(re.findall(rf'"({PASS_NAME})"', registration[1] if registration else ""))

    section = read_section(readme, "四段流水线与现有 pass 去向")
    documented = Counter()
    for pass_cell, *_ in table_rows(section)[1:]:
        names = code_spans(pass_cell)
        if len(names) == 1 and re.fullmatch(PASS_NAME, names[0]):
            documented[names[0]] += 1
        else:
            report("pass", "README.md / pass 对应表", f"无效的 pass 单元格 {pass_cell!r}")
    for name, count in sorted(registered.items()):
        if count != 1:
            report("pass", f"pass_factory.cpp / {name}", f"注册了 {count} 次")
        if name not in documented:
            report("pass", f"README.md / {name}", "pass 对应表缺少已注册的 pass")
    for name, count in sorted(documented.items()):
        if count != 1:
            report("pass", f"README.md / {name}", f"pass 对应表登记了 {count} 次")
        if name not in registered:
            report("pass", f"README.md / {name}", "pass 对应表登记了未注册的 pass")
    declared = re.search(r"当前注册的\s*(\d+)\s*个 pass", section)
    if declared is None or int(declared[1]) != len(registered):
        report("pass", "README.md / pass 对应表", f"注册总数应为 {len(registered)}")
    return set(registered)


def agenda_steps(report):
    steps = {}
    entry = re.compile(
        rf"\{{\s*({IDENTIFIER})::({IDENTIFIER})\s*,\s*"
        rf"(\{{\s*\}}|{IDENTIFIER})\s*,\s*"
        rf"CandidateSelection::{IDENTIFIER}\s*,\s*AgendaStop::{IDENTIFIER}\s*\}}\s*,?"
    )
    for path in sorted(PARTITION.rglob("*")):
        if path.suffix not in {".cpp", ".hpp"}:
            continue
        source = without_cpp_comments(path.read_text(encoding="utf-8"))
        actions = dict(re.findall(rf'std::string_view\s+({IDENTIFIER})\s*=\s*"({IDENTIFIER})"', source))
        groups = dict(re.findall(rf"std::string_view\s+({IDENTIFIER})\s*\[\s*\]\s*=\s*\{{([^}}]*)\}}", source))
        declarations = list(re.finditer(
            rf"AgendaStep<\s*({IDENTIFIER})\s*>\s+({IDENTIFIER})\s*\[\s*\]\s*=\s*\{{(.*?)\}}\s*;",
            source, re.DOTALL,
        ))
        for declaration in declarations:
            step_type, agenda, entries = declaration.groups()
            location = f"{path.name} / {agenda}"
            if not entries.strip() or entry.sub("", entries).strip():
                report("日程", location, "无法解析全部 agenda 项")
            for match in entry.finditer(entries):
                enum_name, step, action_group = match.groups()
                if enum_name != step_type:
                    report("日程", f"{location} / {step}", f"应登记 {step_type} 的枚举项")
                if step in steps:
                    report("日程", f"{location} / {step}", "步名重复")
                expected = []
                if not action_group.startswith("{"):
                    if action_group not in groups:
                        report("日程", f"{location} / {step}", f"找不到动作组 {action_group}")
                    for action in groups.get(action_group, "").split(","):
                        action = action.strip()
                        if action and action not in actions:
                            report("日程", f"{location} / {step}", f"找不到动作定义 {action}")
                        if action in actions:
                            expected.append(actions[action])
                steps[step] = expected
    if not steps:
        report("日程", "grhsim-partition/", "找不到任何 agenda 步")
    return steps


def check_schedule(readme, registered, report):
    source_steps = agenda_steps(report)
    agenda_count = len(source_steps)
    dispatcher = without_cpp_comments((PARTITION / "passes.cpp").read_text(encoding="utf-8"))
    for step, filename in DIRECT_STEPS.items():
        source = without_cpp_comments((PARTITION / filename).read_text(encoding="utf-8"))
        if not all(re.search(rf"\b{step}\s*\(", code) for code in (source, dispatcher)):
            report("日程", f"{filename} / {step}", "找不到固定步骤的实现或调度调用")
        source_steps[step] = []

    documented = set()
    rows = table_rows(read_section(readme, "分图日程 v0"))
    for row in rows[1:]:
        if len(row) != 6:
            report("日程", "README.md / 分图日程 v0", f"无效的日程行 {row!r}")
            continue
        step_cell, pass_cell, action_cell = row[:3]
        location = f"README.md / 分图日程 v0 / {step_cell}"
        names = code_spans(step_cell)
        if len(names) != 1:
            report("日程", location, "步名须用行内代码登记")
            continue
        step = names[0]
        passes = code_spans(pass_cell)
        if len(passes) != 1 or passes[0] not in registered:
            report("日程", location, f"无效的分图 pass {pass_cell}")
        elif step == "collectStats":
            if passes[0] != "grhsim-stats":
                report("日程", location, f"无效的统计 pass {pass_cell}")
        elif not passes[0].startswith("grhsim-partition-"):
            report("日程", location, f"无效的分图 pass {pass_cell}")
        if step in documented:
            report("日程", location, "步名重复")
        documented.add(step)
        if step not in source_steps:
            report("日程", location, "分图代码没有登记此步")
            continue
        expected = Counter(source_steps[step])
        actual = Counter(code_spans(action_cell))
        for name in sorted((expected - actual).elements()):
            report("日程", location, f"缺少动作 {name}")
        for name in sorted((actual - expected).elements()):
            report("日程", location, f"代码未为此步登记动作 {name} 或动作重复")

    for step in sorted(source_steps.keys() - documented):
        report("日程", f"README.md / 分图日程 v0 / {step}", "日程缺少代码登记的步")
    return agenda_count, len(DIRECT_STEPS), sum(map(len, source_steps.values()))


def main():
    from check_grhsim_rule_entries import check_rule_entries
    from check_grhsim_rule_options import check_options

    errors = Counter()

    def report(category, location, message):
        errors[category] += 1
        print(f"[{category}] {location}: {message}", file=sys.stderr)

    readme = (RULES / "README.md").read_text(encoding="utf-8")
    registered = check_passes(readme, report)
    agenda, direct, actions = check_schedule(readme, registered, report)
    print(f"Pass: {len(registered)} registered; schedule: {agenda} agenda steps, "
          f"{direct} direct steps, {actions} actions")
    entries = check_rule_entries(
        ROOT, readme, registered,
        lambda category, table, rule, message: report(category, f"{table} / {rule}", message),
    )
    print("Rules: " + ", ".join(f"{name} {count}" for name, count in entries.items()))
    check_options(ROOT, readme, report)
    if errors:
        counts = ", ".join(f"{key} {value}" for key, value in sorted(errors.items()))
        print(f"FAIL: {sum(errors.values())} GRHSIM rule inconsistencies ({counts})", file=sys.stderr)
        return 1
    print("PASS: GRHSIM rule tables agree with the code")
    return 0


if __name__ == "__main__":
    sys.exit(main())
