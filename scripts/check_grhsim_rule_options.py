"""Compare the GRHSIM option inventory with parser declarations."""

from collections import defaultdict
import re

from check_grhsim_rules import PASS_NAME, code_spans, read_section, table_rows, without_cpp_comments


OPTION = r"-[a-z][a-z0-9-]*"
OPTION_LITERAL = rf'"({OPTION})(?:=[^"]*)?"'
OPTION_COMPARISON = rf"\b(?:key|argument)\s*==\s*{OPTION_LITERAL}"
STEP_COMPARISON = r"\boptions\.step\s*(==|!=)\s*Step::(\w+)"
STAGE_SELECTOR = r"grhsim-(?:simplify|guide|partition|emit)-\*"
TRANSFORM = "wolvrix/lib/transform"
README_OPTIONS = "README.md 开关汇总"


def condition_names(condition, steps):
    """Resolve the Step guards in the existing parser conditions."""
    guards = re.findall(STEP_COMPARISON, condition)
    included = {step for operator, step in guards if operator == "=="}
    excluded = {step for operator, step in guards if operator == "!="}
    return (included or steps.keys()) - excluded


def parser_options(source, factory, steps):
    """Read switches from if conditions, including step-gated option helpers."""
    helper_options = {}
    for helper, body in re.findall(
        r"\bbool\s+(apply\w*Option)\([^;]*?\)\s*\{(.*?)^\}", source, re.MULTILINE | re.DOTALL
    ):
        helper_options[helper] = {
            option: condition_names(condition, steps)
            for condition in re.findall(r"\bif\s*\(([^\n{]*)\)", body)
            for option in re.findall(OPTION_COMPARISON, condition)
        }

    option_tables = {}
    for table, body in re.findall(
        r"\b(\w*Flags)\[\]\s*=\s*\{(.*?)^\};", source, re.MULTILINE | re.DOTALL
    ):
        option_tables[table] = set(re.findall(rf"\{{\s*{OPTION_LITERAL}\s*,", body))

    factory_pos = re.search(rf"\b{factory}\s*\(", source)
    if factory_pos is None:
        raise ValueError(f"找不到参数解析入口 {factory}")
    parser = source[factory_pos.end():]
    boundary = re.search(r"^\}", parser, re.MULTILINE)
    if boundary is None:
        raise ValueError(f"找不到参数解析入口 {factory} 的结束位置")
    parser = parser[:boundary.start()]

    # These parsers use if / else-if and put enclosing blocks on separate
    # lines. Walk the braces so options in nested blocks inherit Step guards.
    token_pattern = re.compile(
        r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|\bif\s*\(|[{}]'
    )
    owners = []
    result = defaultdict(set)
    position = 0
    all_steps = set(steps)
    while match := token_pattern.search(parser, position):
        token = match[0]
        position = match.end()
        if token == "{":
            owners.append(all_steps)
        elif token == "}":
            owners.pop()
        elif token.startswith("if"):
            depth = 1
            balance = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[()]')
            for closing in balance.finditer(parser, position):
                depth += (closing[0] == "(") - (closing[0] == ")")
                if depth == 0:
                    break
            else:
                raise ValueError(f"{factory} 的 if 条件没有闭合")
            condition = parser[position:closing.start()]
            position = closing.end()
            active_steps = all_steps.intersection(*owners) & condition_names(condition, steps)
            options = {name: active_steps for name in re.findall(OPTION_COMPARISON, condition)}
            for helper, helper_flags in helper_options.items():
                if re.search(rf"\b{helper}\s*\(", condition):
                    for option, helper_steps in helper_flags.items():
                        options[option] = options.get(option, set()) | (active_steps & helper_steps)
            block = re.match(r"\s*\{", parser[position:])
            if block:
                position += block.end()
                owners.append(active_steps)
                # Table lookup can be inside a step-gated if block.
                for table, flags in option_tables.items():
                    if re.match(
                        rf"\s*const auto \w+\s*=\s*std::ranges::find_if\({table}\b",
                        parser[position:],
                    ):
                        options.update((name, active_steps) for name in flags)
            for option, option_steps in options.items():
                result[option].update(steps[step] for step in option_steps)
    return result


def read_pass_options(root, report):
    parsed = defaultdict(set)
    for directory, filename, factory, standalone in (
        ("simplify", "passes.cpp", "makePassForStep", None),
        ("guide", "passes.cpp", "makeGuideModelPass", "grhsim-guide"),
        ("partition", "passes.cpp", "makePassForStep", None),
        ("emit", "passes.cpp", "makePassForStep", None),
    ):
        relative = f"{TRANSFORM}/grhsim-{directory}/{filename}"
        try:
            source = without_cpp_comments((root / relative).read_text(encoding="utf-8"))
            steps = {
                step: name for name, step in re.findall(
                    rf'\{{\s*"({PASS_NAME})"\s*,\s*Step::(\w+)\s*\}}', source
                )
            }
            if standalone:
                steps = {"Standalone": standalone}
            stats_step = re.search(rf"{directory}::makePassForStep\(statsPassName, {directory}::Step::(\w+)", source)
            if stats_step:
                steps[stats_step[1]] = "grhsim-stats"
            if not steps:
                raise ValueError("找不到 pass 到 Step 的映射")
            options = parser_options(source, factory, steps)
            if standalone == "grhsim-guide":
                # This parser matches a named prefix rather than the option key.
                for prefix_name, option in re.findall(
                    rf'\b(\w+)\s*=\s*"({OPTION})="', source
                ):
                    if re.search(rf"\bargument\.starts_with\({prefix_name}\)", source):
                        options[option].add(standalone)
            if not options:
                raise ValueError(f"{factory} 中找不到开关解析")
            for name, passes in options.items():
                parsed[name].update(passes)
        except (OSError, ValueError) as error:
            report("开关", relative, str(error))

    relative = f"{TRANSFORM}/pass_factory.cpp"
    try:
        factory = without_cpp_comments((root / relative).read_text(encoding="utf-8"))
        selector = re.search(rf'\bselector\s*=\s*"({OPTION})="', factory)
        if not selector:
            raise ValueError("找不到 grhsim-stats 的分段参数")
        parsed[selector[1]].add("grhsim-stats")
    except (OSError, ValueError) as error:
        report("开关", relative, str(error))
    return parsed


def script_arguments(root):
    options = set()
    for name in ("simplify", "partition", "emit", "reference"):
        source = (root / f"scripts/grhsim/{name}.py").read_text(encoding="utf-8")
        options.update(re.findall(r'\.add_argument\(\s*"(--[a-z][a-z0-9-]*)"', source))
    xs = (root / "scripts/wolvrix_xs_grhsim.py").read_text(encoding="utf-8")
    for name, action in re.findall(
        r'\.add_argument\(\s*"([a-z-]+|--[a-z][a-z0-9-]*)"([^\n]*)', xs
    ):
        options.add(name)
        if name.startswith("--") and "BooleanOptionalAction" in action:
            options.add("--no-" + name[2:])
    # These two drivers declare a short loop of related switches.
    emit = (root / "scripts/grhsim/emit.py").read_text(encoding="utf-8")
    switches = re.search(r"^GENERATION_SWITCHES\s*=\s*\{([^}]+)\}", emit, re.MULTILINE)
    if switches and 'add_argument(f"--{switch}"' in emit:
        options.update("--" + name for name in re.findall(r'"([a-z0-9-]+)"\s*:', switches[1]))
    xs_switches = re.search(r"\bfor switch in \(([^)]+)\):\s*parser\.add_argument"
                            r'\(f"--event-staged-\{switch\}"', xs)
    if xs_switches:
        options.update("--event-staged-" + name for name in re.findall(r'"([a-z0-9-]+)"', xs_switches[1]))
    return options


def variable_names(root):
    paths = [root / "Makefile", *sorted((root / "scripts/grhsim").glob("*.mk"))]
    makefiles = "\n".join(path.read_text(encoding="utf-8") for path in paths)
    variables = set(re.findall(r"\$\(([A-Z_][A-Z_0-9]*)\)", makefiles))
    variables.update(re.findall(r"^([A-Z_][A-Z_0-9]*)\s*[?:+]?=", makefiles, re.MULTILINE))
    # Includes emitted Makefile variables, environment knobs, and build macros.
    sources = [
        root / "wolvrix/lib/core/wolvrix.cpp",
        root / "scripts/grhsim/emit.py",
        root / f"{TRANSFORM}/grhsim-emit/skeleton.cpp",
        *sorted((root / "wolvrix/lib/emit/grhsim-emit").glob("*.[ch]pp")),
    ]
    for path in sources:
        source = without_cpp_comments(path.read_text(encoding="utf-8"))
        variables.update(re.findall(r"\$\(([A-Z_][A-Z_0-9]*)\)", source))
        variables.update(re.findall(
            r'\b(?:getenv|environ\.get|dynamicCountEnv)\(\\?"([A-Z_][A-Z_0-9]*)\\?"', source
        ))
        variables.update(re.findall(r"\b(?:ifdef|ifndef|defined\()\s*([A-Z_][A-Z_0-9]*)", source))
    return variables


def check_options(root, readme, report):
    parsed = read_pass_options(root, report)
    pass_names = set().union(*parsed.values())
    rows = table_rows(read_section(readme, "开关汇总"))
    if not rows:
        report("开关", README_OPTIONS, "缺少开关表")
        return {}
    headers, *rows = rows
    owner_column = headers.index("接收 pass") if "接收 pass" in headers else None
    if owner_column is None:
        report("开关", README_OPTIONS, "缺少接收 pass 列")
    scripts = script_arguments(root)
    variables = variable_names(root)
    seen_options = set()
    seen_scripts = set()
    seen_variables = set()
    for row in rows:
        if len(row) != len(headers):
            report("开关", README_OPTIONS, f"行的列数不符：{row[0]}")
            continue
        names = code_spans(row[0])
        row_has_pass_option = False
        for name in names:
            if re.fullmatch(OPTION, name):
                row_has_pass_option = True
                if name in seen_options:
                    report("开关", f"{README_OPTIONS} / {name}", "重复登记")
                seen_options.add(name)
                if name not in parsed:
                    report("开关", f"{README_OPTIONS} / {name}", "未在 pass 参数解析中找到")
                    continue
                if owner_column is not None:
                    owners = set()
                    for owner in code_spans(row[owner_column]):
                        if re.fullmatch(STAGE_SELECTOR, owner):
                            matching = {pass_name for pass_name in pass_names
                                        if pass_name.startswith(owner[:-1])}
                            if not matching:
                                report("开关", f"{README_OPTIONS} / {name}", f"{owner} 未匹配到 pass")
                            owners.update(matching)
                        else:
                            owners.add(owner)
                    for owner in sorted(owners - parsed[name]):
                        report("开关", f"{README_OPTIONS} / {name}", f"{owner} 不接收该参数")
                    for owner in sorted(parsed[name] - owners):
                        report("开关", f"{README_OPTIONS} / {name}", f"未登记接收参数的 {owner}")
                continue
            script = re.fullmatch(r"(?:run )?(--(?:\[no-\])?[a-z][a-z0-9-]*|top)", name)
            if script:
                variants = (script[1].replace("[no-]", ""), script[1].replace("[no-]", "no-"))
                for variant in set(variants):
                    seen_scripts.add(variant)
                    if variant not in scripts:
                        report("开关", f"{README_OPTIONS} / {variant}", "未在驱动参数声明中找到")
                continue
            if re.fullmatch(r"[A-Z_][A-Z_0-9]*", name):
                seen_variables.add(name)
                if name not in variables:
                    report("开关", f"{README_OPTIONS} / {name}", "未在 Make 变量、运行环境或编译配置中找到")
            elif name.startswith("-"):
                report("开关", f"{README_OPTIONS} / {name}", "无法解析开关名称")
        if owner_column is not None and not row_has_pass_option and row[owner_column] != "—":
            report("开关", f"{README_OPTIONS} / {row[0]}", "驱动或构建配置行的接收 pass 应为 —")
    for name in sorted(parsed.keys() - seen_options):
        passes = "、".join(sorted(parsed[name]))
        report("开关", f"{README_OPTIONS} / {name}", f"缺少开关登记，参数由 {passes} 接收")
    stats = {"pass_options": len(parsed), "option_receivers": sum(map(len, parsed.values())),
             "script_options": len(seen_scripts), "variables": len(seen_variables)}
    print(f"Options: {stats['pass_options']} pass flags ({stats['option_receivers']} pass/flag pairs), "
          f"{stats['script_options']} script arguments, {stats['variables']} Make/env/build variables")
    return stats
