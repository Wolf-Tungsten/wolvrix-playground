"""Compare the GRHSIM option inventory with parser declarations."""

import ast
from collections import defaultdict
import re

from check_grhsim_rules import PASS_NAME, code_spans, read_section, table_rows, without_cpp_comments


OPTION = r"-[a-z][a-z0-9-]*"
SCRIPT_OPTION = r"--(?:\[no-\])?[a-z][a-z0-9-]*"
VARIABLE = r"[A-Z_][A-Z_0-9]*"
OPTION_LITERAL = rf'"({OPTION})(?:=[^"]*)?"'
OPTION_COMPARISON = rf"\b(?:key|argument)\s*==\s*{OPTION_LITERAL}"
STEP_COMPARISON = r"\boptions\.step\s*(==|!=)\s*Step::(\w+)"
STAGE_SELECTOR = r"grhsim-(?:simplify|guide|partition|emit)-\*"
TRANSFORM = "wolvrix/lib/transform"
README_OPTIONS = "README.md 开关汇总"
CORE_DRIVERS = ("simplify", "partition", "emit", "reference")
CORE_MAKEFILES = (*CORE_DRIVERS, "xiangshan")
XS_DRIVER = "scripts/wolvrix_xs_grhsim.py"
PARTITION_INTERPRETER = "wolvrix/tests/transform/test_grhsim_partition_interpreter.cpp"
RULE_TABLES = ("README.md", "simplify-rules.md", "partition-rules.md", "emit-rules.md")
VARIABLE_SITE = rf'\b(?:getenv|environ\.get|dynamicCountEnv)\(\\?"({VARIABLE})\\?"'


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
                steps[stats_step[1]] = f"grhsim-stats -part={directory}"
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
        parts = re.findall(r'\bpart\s*==\s*"([a-z]+)"\s*\)\s*return\s+event_staged::make\w+StatsPass', factory)
        for part in sorted(set(parts) ^ {owner.split("=")[1] for owners in parsed.values()
                                        for owner in owners if owner.startswith("grhsim-stats -part=")}):
            report("开关", relative, f"统计分段 {part} 的选择和解析入口不一致")
    except (OSError, ValueError) as error:
        report("开关", relative, str(error))
    return parsed


def script_arguments(sources, report):
    # The shared generation-switch table and the XiangShan parser's local
    # switch list provide the values used in the add_argument loops.
    emit = sources["scripts/grhsim/emit.py"]
    switches = re.search(r"^GENERATION_SWITCHES\s*=\s*(\{[^}]+\})", emit, re.MULTILINE)
    generation_switches = ast.literal_eval(switches[1]) if switches else {}
    declared = set()
    required = set()
    xs_options = set()
    for path, source in sources.items():
        tree = ast.parse(source, filename=path)
        source_options = {}
        model_selectors = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or getattr(node.func, "attr", None) != "add_argument":
                continue
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    destination = arg.value.removeprefix("--").replace("-", "_")
                    for kwarg in node.keywords:
                        if kwarg.arg == "dest" and isinstance(kwarg.value, ast.Constant):
                            destination = kwarg.value.value
                        if kwarg.arg == "choices" and isinstance(kwarg.value, (ast.Tuple, ast.List)) and any(
                            isinstance(choice, ast.Constant) and choice.value == "event-staged"
                            for choice in kwarg.value.elts
                        ):
                            model_selectors.add(arg.value)
                    source_options[arg.value] = destination
                    if arg.value.startswith("--") and any(
                        kwarg.arg == "action" and getattr(kwarg.value, "attr", None) == "BooleanOptionalAction"
                        for kwarg in node.keywords
                    ):
                        source_options["--no-" + arg.value[2:]] = destination
                elif ast.unparse(arg) == "f'--{switch}'" and generation_switches:
                    source_options.update((f"--{key}", key.replace("-", "_")) for key in generation_switches)
                elif ast.unparse(arg) == "f'--event-staged-{switch}'":
                    switch_loop = re.search(r"\bfor switch in (\([^\n]+\)):", source)
                    if switch_loop:
                        for key in ast.literal_eval(switch_loop[1]):
                            source_options[f"--event-staged-{key}"] = "event_staged_" + key.replace("-", "_")
                    else:
                        report("开关", path, "找不到整机分图及发射开关循环")
                else:
                    report("开关", path, f"无法解析驱动参数声明 {ast.unparse(arg)}")

        declared.update(name for name in source_options if name.startswith("--") or name == "top")
        if path == XS_DRIVER:
            staged = next((node for node in tree.body if isinstance(node, ast.FunctionDef)
                           and node.name == "run_event_staged"), None)
            if staged is None:
                report("开关", path, "找不到 event-staged 的整机入口")
                continue
            destinations = set()
            for node in ast.walk(staged):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "args":
                    destinations.add(node.attr)
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
                    and len(node.args) >= 2 and isinstance(node.args[0], ast.Name) and node.args[0].id == "args"
                    and isinstance(node.args[1], ast.Constant)):
                    destinations.add(node.args[1].value)
            xs_options.update(name for name, dest in source_options.items()
                              if (name.startswith("--") and dest in destinations) or name == "top")
            xs_options.update(model_selectors)
        else:
            required.update(name for name in source_options if name.startswith("--"))
    return declared, required | xs_options, xs_options


def variable_names(root, sources, xs_options):
    makefile_paths = [root / "Makefile", *sorted((root / "scripts/grhsim").glob("*.mk")),
                      root / "scripts/f58/event-census.mk"]
    makefiles = {path.stem: re.sub(r"(?m)^\s*#.*$", "", path.read_text(encoding="utf-8"))
                 for path in makefile_paths}
    variable_ref = rf"\$\(({VARIABLE})\)"
    variable_set = rf"\b({VARIABLE})\s*[?:+]?="
    make_source = "\n".join(makefiles.values())
    variables = set(re.findall(variable_ref, make_source)) | set(re.findall(variable_set, make_source))
    required = set()
    for name in CORE_MAKEFILES:
        required.update(re.findall(r"^(GRHSIM_[A-Z_0-9]+)\s*\?=", makefiles[name], re.MULTILINE))

    # Root Make also drives the legacy pipelines. Read only its variable
    # defaults that are used with event-staged options in this entry.
    root_make = makefiles["Makefile"]
    root_defaults = set(re.findall(rf"^({VARIABLE})\s*\?=", root_make, re.MULTILINE))
    stage_recipe = re.search(r"(?m)^xs_firrtl_grhsim:[^\n]*(?:\n(?:\t|xs_firrtl_grhsim:)[^\n]*)*",
                             root_make)
    shared_flags = re.search(r"(?m)^XS_GRHSIM_FLAGS\s*=[^\n]*(?:\n\t[^\n]*)*", root_make)
    if not stage_recipe or not shared_flags:
        raise ValueError("找不到整机 Make 目标或公共参数")
    for line in (stage_recipe[0] + "\n" + shared_flags[0]).splitlines():
        flags = set(re.findall(SCRIPT_OPTION, line))
        if flags & xs_options or "timeout " in line:
            required.update(set(re.findall(variable_ref, line)) & root_defaults)
    # This wrapper takes an optional capacity-independent duplicate budget
    # supplied by the caller and forwards it without defining a Make default.
    required.update(
        name for line in makefiles["xiangshan"].splitlines()
        if set(re.findall(SCRIPT_OPTION, line)) & xs_options
        for name in re.findall(variable_ref, line)
        if name.startswith("GRHSIM_")
    )

    paths = [root / f"{TRANSFORM}/grhsim-simplify/passes.cpp",
             root / f"{TRANSFORM}/grhsim-partition/duplicate.cpp",
             root / f"{TRANSFORM}/grhsim-partition/effect-census-aggregation.cpp",
             root / f"{TRANSFORM}/grhsim-emit/skeleton.cpp",
             *sorted((root / "wolvrix/lib/emit/grhsim-emit").glob("*.[ch]pp"))]
    for path in paths:
        source = without_cpp_comments(path.read_text(encoding="utf-8"))
        variables.update(re.findall(rf"\b(?:ifdef|ifndef|defined\()\s*({VARIABLE})", source))
        required.update(re.findall(VARIABLE_SITE, source))
        if path.name == "window_runtime_text.hpp":
            required.update(re.findall(rf'\bnumber\("({VARIABLE})"', source))
        # Read public controls from the Makefile rendered by the emitter. The
        # Makefile's unconditional assignments are internal products or paths.
        if path.name == "writer.cpp":
            makefile = re.search(r"\bvoid renderMakefile\(.*?(?=^\})", source, re.MULTILINE | re.DOTALL)
            if makefile is None:
                raise ValueError("找不到 renderMakefile")
            template = makefile[0].replace(r"\n", "\n")
            assigned = set(re.findall(variable_set, template))
            referenced = set(re.findall(variable_ref, template))
            variables.update(assigned | referenced)
            required.update(re.findall(rf"\b({VARIABLE})\s*\?=", template))
            required.update(re.findall(rf"\$\(origin\s+({VARIABLE})\)", template))
            required.update(referenced - assigned)

    for path in ("scripts/grhsim/simplify.py", "scripts/grhsim/partition.py", "scripts/grhsim/emit.py"):
        required.update(re.findall(VARIABLE_SITE, sources[path]))
    phase_stats = without_cpp_comments((root / f"{TRANSFORM}/grhsim-partition/structure.cpp").read_text(encoding="utf-8"))
    required.update(re.findall(VARIABLE_SITE, phase_stats))
    core = without_cpp_comments((root / "wolvrix/lib/core/wolvrix.cpp").read_text(encoding="utf-8"))
    provenance = re.search(r"\bbool firrtlProvenanceEnabled\(\).*?(?=^\s{0,8}\})", core,
                           re.MULTILINE | re.DOTALL)
    if provenance is None:
        raise ValueError("找不到 FIRRTL 来源环境变量的读取入口")
    required.update(re.findall(VARIABLE_SITE, provenance[0]))
    return variables | required, required, make_source


def expand_owners(cell, option, pass_names, location, report):
    owners = set()
    for owner in code_spans(cell):
        if re.fullmatch(STAGE_SELECTOR, owner):
            matching = {name for name in pass_names if name.startswith(owner[:-1])}
            if not matching:
                report("开关", location, f"{owner} 未匹配到 pass")
            owners.update(matching)
        elif owner == "grhsim-stats" and option != "-part":
            owners.update(name for name in pass_names if name.startswith("grhsim-stats -part="))
        elif group := re.fullmatch(r"([^{}]+)\{([a-z0-9,-]+)\}", owner):
            owners.update(group[1] + suffix for suffix in group[2].split(","))
        else:
            owners.add(owner)
    return owners


def check_pass_summary(readme, parsed, report):
    rows = table_rows(read_section(readme, "开关汇总"))
    if not rows or "接收 pass" not in rows[0]:
        report("开关", README_OPTIONS, "缺少开关表或接收 pass 列")
        return
    headers, *rows = rows
    owner_column = headers.index("接收 pass")
    pass_names = set().union(*parsed.values())
    seen = set()
    for row in rows:
        if len(row) != len(headers):
            report("开关", README_OPTIONS, f"行的列数不符：{row[0]}")
            continue
        names = []
        for span in code_spans(row[0]):
            if match := re.fullmatch(rf"({OPTION})(?:=\S+)?", span):
                names.append(match[1])
            elif span.startswith("-") and not re.fullmatch(rf"{SCRIPT_OPTION}(?:=\S+)?", span):
                report("开关", f"{README_OPTIONS} / {span}", "无法解析开关名称")
        if not names and row[owner_column] != "—":
            report("开关", f"{README_OPTIONS} / {row[0]}", "驱动或构建配置行的接收 pass 应为 —")
        for name in names:
            location = f"{README_OPTIONS} / {name}"
            if name in seen:
                report("开关", location, "重复登记")
            seen.add(name)
            if name not in parsed:
                report("开关", location, "未在 pass 参数解析中找到")
                continue
            owners = expand_owners(row[owner_column], name, pass_names, location, report)
            for owner in sorted(owners - parsed[name]):
                report("开关", location, f"{owner} 不接收该参数")
            for owner in sorted(parsed[name] - owners):
                report("开关", location, f"未登记接收参数的 {owner}")
    for name in sorted(parsed.keys() - seen):
        passes = "、".join(sorted(parsed[name]))
        report("开关", f"{README_OPTIONS} / {name}", f"缺少开关登记，参数由 {passes} 接收")


def documented_options(markdowns, scripts, variables, make_source):
    """Read options wherever the tables describe a rule or driver entry."""
    documented_scripts = {}
    documented_variables = {}
    summary = table_rows(read_section(markdowns["README.md"], "开关汇总"))
    summary_variables = {span for row in summary[1:] for span in code_spans(row[0])}
    for filename, markdown in markdowns.items():
        for line_no, line in enumerate(markdown.splitlines(), 1):
            location = f"{filename}:{line_no}"
            for span in code_spans(line):
                for name in re.findall(rf"(?<![\w-]){SCRIPT_OPTION}", span):
                    # The timeout option is represented by its Make value.
                    if name not in scripts and re.search(rf"\b{VARIABLE}\s*\?=\s*{re.escape(span)}\b", make_source):
                        continue
                    documented_scripts.setdefault(name.replace("[no-]", ""), location)
                    documented_scripts.setdefault(name.replace("[no-]", "no-"), location)
                if span == "top":
                    documented_scripts.setdefault(span, location)
                name = re.fullmatch(rf"({VARIABLE})(?:=[^ ]+)?", span)
                if name and (
                    span in summary_variables or name[1] in variables or
                    name[1].startswith(("GRHSIM_", "F54_", "XS_", "WOLVRIX_", "LOGPERF_", "ROB_"))
                ):
                    documented_variables.setdefault(name[1], location)
                for variable in re.findall(rf"\$\(({VARIABLE})\)", span):
                    documented_variables.setdefault(variable, location)
    return documented_scripts, documented_variables


def check_options(root, readme, report):
    parsed = read_pass_options(root, report)
    check_pass_summary(readme, parsed, report)
    paths = [f"scripts/grhsim/{name}.py" for name in (*CORE_DRIVERS, "medium")]
    paths.append(XS_DRIVER)
    try:
        sources = {path: (root / path).read_text(encoding="utf-8") for path in paths}
        scripts, required_scripts, xs_options = script_arguments(sources, report)
        interpreter = without_cpp_comments((root / PARTITION_INTERPRETER).read_text(encoding="utf-8"))
        interpreter_options = set(re.findall(rf'\bstd::string_view\(argv\[\d+\]\)\s*==\s*"({SCRIPT_OPTION})"',
                                             interpreter))
        scripts.update(interpreter_options)
        required_scripts.update(interpreter_options)
        variables, required_variables, make_source = variable_names(root, sources, xs_options)
        markdowns = {"README.md": readme}
        for filename in RULE_TABLES[1:]:
            markdowns[filename] = (root / "wolvrix/docs/grhsim-rules" / filename).read_text(encoding="utf-8")
    except (OSError, SyntaxError, ValueError) as error:
        report("开关", README_OPTIONS, str(error))
        return {}

    documented_scripts, documented_variables = documented_options(markdowns, scripts, variables, make_source)
    for filename in RULE_TABLES[1:]:
        options = read_section(markdowns[filename], "开关清单")
        if filename == "emit-rules.md":
            checklist = read_section(markdowns[filename], "校验清单")
            options = re.split(r"(?m)^### ", checklist.partition("### 开关清单\n")[2], maxsplit=1)[0]
        for name in sorted(set(re.findall(rf"(?<!\S)({OPTION})(?==|$)", "\n".join(
            span for row in table_rows(options)[1:] for span in code_spans(row[0])
        ), re.MULTILINE)) - parsed.keys()):
            report("开关", f"{filename} / 开关清单", f"未在 pass 参数解析中找到 {name}")

    for name in sorted(documented_scripts.keys() - scripts):
        report("开关", documented_scripts[name], f"未在驱动参数声明中找到 {name}")
    for name in sorted(required_scripts - documented_scripts.keys()):
        report("开关", README_OPTIONS, f"缺少驱动参数登记 {name}")
    for name in sorted(documented_variables.keys() - variables):
        report("开关", documented_variables[name], f"未在 Make 变量、运行环境或编译配置中找到 {name}")
    for name in sorted(required_variables - documented_variables.keys()):
        report("开关", README_OPTIONS, f"缺少 Make、环境或编译配置登记 {name}")

    stats = {"pass_options": len(parsed), "option_receivers": sum(map(len, parsed.values())),
             "script_options": len(documented_scripts), "variables": len(documented_variables)}
    print(f"Options: {stats['pass_options']} pass flags ({stats['option_receivers']} pass/flag pairs), "
          f"{stats['script_options']} script arguments ({len(required_scripts)} required), "
          f"{stats['variables']} Make/env/build variables ({len(required_variables)} required)")
    return stats
