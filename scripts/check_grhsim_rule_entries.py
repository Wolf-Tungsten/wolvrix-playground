"""Check the indexed GRHSIM rules and their implementation references."""

import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from check_grhsim_rules import PASS_NAME, code_spans, read_section


Report = Callable[[str, str, str, str], None]
RULE_ID = r"[SPE]-[0-9]+"
PASS_TOKEN = rf"(?<![\w-]){PASS_NAME}(?![\w-])"
FILE_NAME = r"(?:(?:lib|include|scripts)/[\w./-]+|[\w-]+)\.(?:cpp|hpp|h|py|mk)"
IDENTIFIER = r"[A-Za-z_]\w*"
SYMBOL = rf"(?:{IDENTIFIER}::)*(?:~?{IDENTIFIER}|operator(?:<|\(\)))"
CODE_FIELD = re.compile(r"^- \*\*(代码位置|相关代码)\*\*[ \t　]+(.+)$", re.M)
LOCATION_GROUP = re.compile(rf"`({FILE_NAME})`(?: · (`{SYMBOL}`(?:、`{SYMBOL}`)*))?")
TABLE_PREFIXES = {"simplify": "S", "partition": "P", "emit": "E"}
CHECKLIST_HEADINGS = {
    "simplify": "失败时报告", "partition": "失败诊断", "emit": "失败诊断或行为",
}
TABLE_PASS_REFERENCES = {
    "simplify": {
        "grhsim-partition-decode", "grhsim-partition-local", "grhsim-partition-shape", "grhsim-stats",
    },
    "partition": set(),
    "emit": {
        "grhsim-partition-local", "grhsim-partition-shape", "grhsim-partition-verify-plan",
        "grhsim-partition-skeleton", "grhsim-stats",
    },
}

# Exact union of the three rule indexes in Wolvrix 6876eee. Keep the inventory
# independent of rule-id-map.md so a missing row cannot hide behind a new ID.
BASELINE_IDS = (
    "S-01～S-34 S-46～S-57 S-61～S-73 "
    "P-01～P-07 P-11～P-23 P-30～P-52 P-61～P-65 P-70～P-97 "
    "P-100～P-110 P-120～P-126 P-130～P-132 "
    "E-01～E-26 E-31～E-52 E-70～E-82 E-90～E-95"
)
PREVIOUSLY_MERGED_IDS = {"P-127", "P-128", "P-129"}
VERIFICATION_IDS = "P-100～P-110 E-90～E-94"
PENDING_VARIANTS = {f"P-{index}": "S-09" for index in range(121, 127)}
PENDING_VARIANTS.update({"P-130": "S-19", "P-131": "S-22"})


@dataclass
class RuleTable:
    kind: str
    name: str
    index: dict[str, str]
    entries: dict[str, str]
    pending: dict[str, int]
    checklist: str
    event_checklist: str = ""


def rows(markdown: str) -> Iterator[list[str]]:
    for line in markdown.splitlines():
        line = line.strip()
        if line.startswith("|") and line.endswith("|"):
            yield [cell.strip() for cell in line[1:-1].split("|")]


def data_rows(markdown: str, headings: list[str], category: str, table: str,
              location: str, report: Report) -> Iterator[list[str]]:
    entries = list(rows(markdown))
    if not entries or entries[0] != headings:
        report(category, table, location, f"列名应为 {'、'.join(headings)}")
        return
    for cells in entries[1:]:
        if all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            continue
        if len(cells) != len(headings):
            report(category, table, cells[0], f"{location}列数错误")
            continue
        yield cells


def check_table_passes(markdown: str, kind: str, name: str, registered: set[str], report: Report) -> int:
    pass_section = read_section(markdown, "Pass 清单")
    expected = {item for item in registered if item.startswith(f"grhsim-{kind}-")}
    if kind == "emit":
        expected.add("grhsim-emit")
    expected.update(TABLE_PASS_REFERENCES[kind])
    listed = Counter()
    for line in rows(pass_section):
        if not line or re.fullmatch(r"Pass(?: 或固定发射调用)?|---", line[0]):
            continue
        pass_names = [span for span in code_spans(line[0]) if re.fullmatch(PASS_NAME, span)]
        if len(pass_names) != 1:
            report("pass", name, "Pass 清单", f"每行应登记一个有效 pass：{line[0]}")
            continue
        listed[pass_names[0]] += 1
    if kind == "partition":
        # The partition table places statistics below the pass rows.
        expected.add("grhsim-stats")
        listed["grhsim-stats"] += len(re.findall(r"`grhsim-stats -part=partition`", pass_section))
    else:
        stats_parts = re.findall(r"`grhsim-stats`（`-part=(\w+)`）", pass_section)
        if stats_parts != [kind]:
            report("pass", name, "Pass 清单", f"结构统计应登记 -part={kind}")
    for item in sorted(expected | listed.keys()):
        if item not in registered:
            report("pass", name, "Pass 清单", f"未注册 {item}")
        if item not in expected:
            report("pass", name, "Pass 清单", f"额外登记 {item}")
        count = listed.get(item, 0)
        if count != 1:
            report("pass", name, "Pass 清单", f"{item} 登记 {count} 次，应为 1 次")
    for item in sorted(set(re.findall(PASS_TOKEN, pass_section)) - registered):
        if item not in listed:
            report("pass", name, "Pass 清单", f"未注册 {item}")
    return sum(listed.values())


def load_rule_table(
    doc: Path, kind: str, registered: set[str], report: Report,
) -> tuple[RuleTable, int]:
    markdown = doc.read_text(encoding="utf-8")
    first_section = re.split(r"(?m)^## ", markdown, maxsplit=1)[0]
    index: dict[str, str] = {}
    for rule, title, summary in data_rows(first_section, ["编号", "名称", "一句话"],
                                          "编号", doc.name, "总表", report):
        if not re.fullmatch(RULE_ID, rule):
            report("编号", doc.name, rule, "总表编号格式错误")
            continue
        if rule in index:
            report("编号", doc.name, rule, "总表重复登记")
        if not title or not summary:
            report("编号", doc.name, rule, "总表缺少名称或说明")
        index[rule] = title

    expected = [f"{TABLE_PREFIXES[kind]}-{number:02d}" for number in range(1, len(index) + 1)]
    for actual, wanted in zip(index, expected):
        if actual != wanted:
            report("编号", doc.name, actual, f"总表编号应为 {wanted}")

    entries = {}
    headings = list(re.finditer(rf"(?m)^#{{1,3}} (?:(?P<id>{RULE_ID})[ \t]+)?(?P<title>.*)$", markdown))
    for heading, following in zip(headings, headings[1:] + [None]):
        rule = heading["id"]
        if rule is None:
            continue
        if rule in entries:
            report("编号", doc.name, rule, "正文标题重复")
        if rule in index and heading["title"] != index[rule]:
            report("编号", doc.name, rule, "正文标题与总表不符")
        entries[rule] = markdown[heading.end():following.start() if following else len(markdown)]

    for rule in sorted(index.keys() - entries.keys()):
        report("编号", doc.name, rule, "总表有编号，正文缺少条目")
    for rule in sorted(entries.keys() - index.keys()):
        report("编号", doc.name, rule, "正文有条目，总表缺少编号")

    for rule, title in index.items():
        for name in sorted(set(re.findall(PASS_TOKEN, title)) - registered):
            report("pass", doc.name, rule, f"总表引用未注册的 {name}")
    if not index:
        report("编号", doc.name, "总表", "缺少规则行")
    pending = {}
    for rule, body in entries.items():
        variants = len(re.findall(r"(?m)^\s*\|\s*\*\*待迁移\*\*", body))
        standalone = len(re.findall(r"(?m)^- \*\*待迁移\*\*", body))
        if variants or standalone:
            pending[rule] = variants or standalone
    checklist = read_section(markdown, "校验清单")
    if kind == "emit":
        # The emission table keeps its option inventory under the same heading.
        _, _, checklist = checklist.partition("### 检查、诊断及代码位置\n")
    event_checklist = read_section(markdown, "事件校验清单") if kind == "partition" else ""
    pass_count = check_table_passes(markdown, kind, doc.name, registered, report)
    return RuleTable(kind, doc.name, index, entries, pending, checklist, event_checklist), pass_count


def rule_ids(expression: str) -> set[str]:
    """Expand ranges such as P-121～P-126 in the migration register."""
    ids = set(re.findall(RULE_ID, expression))
    for prefix, first, last in re.findall(r"([SPE])-([0-9]+)～\1-([0-9]+)", expression):
        ids.update(f"{prefix}-{index:0{len(first)}d}" for index in range(int(first), int(last) + 1))
    return ids


def check_migrations(readme: str, tables: list[RuleTable], aliases: dict[str, str], report: Report) -> int:
    title = "待迁移规则"
    documented = Counter()
    by_rule = Counter()
    for route, old, rule, blocker in data_rows(
        read_section(readme, title), ["来源 → 去向", "旧编号", "规则", "待迁内容与阻碍"],
        "归属", "README.md", title, report,
    ):
        documented[old] += 1
        by_rule[rule] += 1
        if route != "化简 → 分图":
            report("归属", "README.md", old, f"待迁移方向应为化简 → 分图，实际为 {route}")
        if PENDING_VARIANTS.get(old) != rule or aliases.get(old) != rule:
            report("归属", "README.md", old, f"待迁移变体或其对应规则不符：{rule}")
        if not blocker or blocker in {"—", "-", "待定", "无"}:
            report("归属", "README.md", old, "待迁移登记缺少阻碍")
    for old in sorted(PENDING_VARIANTS.keys() | documented.keys()):
        if documented[old] != 1:
            report("归属", "README.md", old, f"待迁移变体登记 {documented[old]} 次，应为 1 次")

    pending = {rule: count for table in tables for rule, count in table.pending.items()}
    for rule in sorted(pending.keys() | by_rule.keys()):
        if pending.get(rule, 0) != by_rule[rule]:
            report("归属", "README.md", rule,
                   f"登记 {by_rule[rule]} 个待迁移变体，正文标记 {pending.get(rule, 0)} 个")
    return sum(documented.values())


def check_id_map(path: Path, tables: list[RuleTable], report: Report) -> tuple[dict[str, str], int]:
    if not path.is_file():
        report("映射", path.name, "旧编号", "找不到编号映射表")
        return {}, 0
    markdown = path.read_text(encoding="utf-8")
    active = set().union(*(table.index.keys() & table.entries.keys() for table in tables))
    checklist_prefixes = {TABLE_PREFIXES[table.kind] for table in tables if list(rows(table.checklist))[2:]}
    baseline = rule_ids(BASELINE_IDS)
    verification = rule_ids(VERIFICATION_IDS)
    expected = baseline | PREVIOUSLY_MERGED_IDS
    aliases = {}
    for old, title, target in data_rows(
        read_section(markdown, "R26 前的编号"), ["旧编号", "旧名称", "新编号或校验"],
        "映射", path.name, "R26 前的编号", report,
    ):
        if old in aliases:
            report("映射", path.name, old, "旧编号重复登记")
        aliases[old] = target
        if not title:
            report("映射", path.name, old, "缺少旧名称")
        if target == "校验":
            if old not in verification or old[0] not in checklist_prefixes:
                report("映射", path.name, old, "缺少对应校验清单或旧编号不属于校验")
        elif target not in active:
            report("映射", path.name, old, f"未指向单一有效新编号：{target}")
        elif old in verification:
            report("映射", path.name, old, "校验应指向校验清单")
    for old in sorted(expected - aliases.keys()):
        report("映射", path.name, old, "缺少旧编号映射")
    for old in sorted(aliases.keys() - expected):
        report("映射", path.name, old, "编号不在旧规则基线或此前归并清单中")

    r26b = set()
    for old, target in data_rows(
        read_section(markdown, "R26b 报告的分图编号"), ["R26b 编号", "R27 编号"],
        "映射", path.name, "R26b 报告的分图编号", report,
    ):
        if old in r26b:
            report("映射", path.name, old, "R26b 编号重复登记")
        r26b.add(old)
        if target not in active or not target.startswith("P-"):
            report("映射", path.name, old, f"未指向有效的新分图编号：{target}")
    r26b_expected = rule_ids("P-01～P-31")
    for old in sorted(r26b_expected - r26b):
        report("映射", path.name, old, "缺少 R26b 编号映射")
    for old in sorted(r26b - r26b_expected):
        report("映射", path.name, old, "编号不在 R26b 分图清单中")
    return aliases, len(baseline & aliases.keys())


def check_index(readme: str, tables: list[RuleTable], report: Report) -> None:
    active = set().union(*(table.index.keys() & table.entries.keys() for table in tables))
    expected = {f"{kind}-rules.md": (0, 0) for kind in TABLE_PREFIXES}
    for table in tables:
        expected[table.name] = (len(table.index.keys() & table.entries.keys()), len(table.pending))
    expected["跨表去重合计"] = len(active), len(set().union(*(table.pending for table in tables)))
    counts = {}
    first_section = re.split(r"(?m)^## ", readme, maxsplit=1)[0]
    for table, _, rules, pending in data_rows(first_section, ["规则表", "范围", "条数", "含待迁移内容"],
                                              "统计", "README.md", "规则索引", report):
        link = re.search(r"\(([a-z]+-rules\.md)\)", table)
        name = link[1] if link else table
        if name not in expected:
            report("统计", "README.md", name, "规则索引登记了未知表")
        if name in counts:
            report("统计", "README.md", name, "统计行重复")
        counts[name] = rules, pending
    for name, (rules, pending) in expected.items():
        actual = counts.get(name, ["未登记", "未登记"])
        for field, value, expected_value in zip(("规则数", "待迁移数"), actual, (rules, pending)):
            if value != str(expected_value):
                report("统计", "README.md", name, f"{field}为 {value}，应为 {expected_value}")


@cache
def source_tokens(path: Path) -> set[str]:
    source = path.read_text(encoding="utf-8")
    if path.suffix in {".cpp", ".hpp", ".h"}:
        # Keep named agenda entries and the C++ embedded in runtime_text.hpp.
        literals_or_comments = re.compile(r'R"(\w*)\(.*?\)\1"|"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.S)
        source = literals_or_comments.sub(
            lambda match: " " if match[0].startswith(("//", "/*")) else match[0], source)
    return {token.replace(" ", "") for token in re.findall(r"operator *(?:<|\(\))|[A-Za-z_]\w*", source)}


def check_locations(root: Path, table: RuleTable, report: Report) -> tuple[int, int, int]:
    files = symbols = 0
    owner_directory = f"grhsim-{table.kind}"
    owner_prefixes = (f"lib/transform/{owner_directory}/", f"include/transform/{owner_directory}/")
    if table.kind == "emit":
        owner_prefixes += ("lib/emit/grhsim-emit/", "include/emit/grhsim-emit/")
    locations = []
    for rule, body in table.entries.items():
        fields = CODE_FIELD.findall(body)
        owners = [value for name, value in fields if name == "代码位置"]
        if len(owners) != 1:
            report("代码位置", table.name, rule, "每条规则应有一条代码位置")
        for field, value in fields:
            locations.append((rule, field, value))

    # Append checklist references without applying rule ownership constraints:
    # one validation may run in a driver or rely on several stages.
    checks = 0
    headings = ["检查什么", CHECKLIST_HEADINGS[table.kind], "代码位置"]
    for label, _, value in data_rows(table.checklist, headings, "代码位置",
                                     table.name, "校验清单", report):
        locations.append((label, "校验", value))
        checks += 1
    if checks == 0:
        report("代码位置", table.name, "校验清单", "缺少校验项")
    if table.kind == "partition":
        for label, _, value in data_rows(table.event_checklist, headings, "代码位置",
                                         table.name, "事件校验清单", report):
            locations.append((label, "校验", value))
            checks += 1

    for location, field, value in locations:
        for group in re.split(r"[；。]", value.removesuffix("。")):
            match = LOCATION_GROUP.fullmatch(group.strip())
            if not match:
                report("代码位置", table.name, location, f"{field}格式错误：{group}")
                continue
            file_name, references = match.groups()
            if "/" not in file_name:
                if field != "校验" or table.kind != "partition":
                    report("代码位置", table.name, location, f"需登记完整的源码路径：{file_name}")
                    continue
                file_name = f"lib/transform/{owner_directory}/{file_name}"
            relative = Path(file_name)
            files += 1
            if relative.is_absolute() or ".." in relative.parts:
                report("代码位置", table.name, location, f"非法源码路径 {file_name}")
                continue
            source_root = root if file_name.startswith("scripts/") else root / "wolvrix"
            path = source_root / relative
            exists = path.is_file()
            if not exists:
                report("代码位置", table.name, location, f"找不到文件 {file_name}")
            if field != "相关代码" and not references:
                report("代码位置", table.name, location, f"{file_name} 未登记函数、类或常量")
            if field == "代码位置" and location not in table.pending and not file_name.startswith(owner_prefixes):
                report("归属", table.name, location, f"{file_name} 不在 {owner_directory}/")
            for symbol in code_spans(references or ""):
                symbols += 1
                if exists and not all(part.lstrip("~") in source_tokens(path) for part in symbol.split("::")):
                    report("代码位置", table.name, location, f"{file_name} 中找不到 {symbol}")
    return files, symbols, checks


def check_rule_entries(repo_root: Path, readme: str, registered_passes: set[str], report: Report) -> dict[str, int]:
    """Check rule tables and return coverage counts for the driver."""
    counts = {
        "表内 pass 登记": 0, "规则": 0, "待迁移规则": 0, "待迁移旧变体": 0,
        "基线旧编号": 0, "另补旧编号": 0, "校验项": 0, "文件引用": 0, "代码符号": 0,
    }
    directory = repo_root / "wolvrix/docs/grhsim-rules"
    tables = []
    for kind in TABLE_PREFIXES:
        doc = directory / f"{kind}-rules.md"
        if not doc.is_file():
            report("编号", doc.name, "总表", "找不到规则表")
            continue
        table, pass_count = load_rule_table(doc, kind, registered_passes, report)
        tables.append(table)
        files, symbols, checks = check_locations(repo_root, table, report)
        counts["表内 pass 登记"] += pass_count
        counts["规则"] += len(table.index.keys() & table.entries.keys())
        counts["待迁移规则"] += len(table.pending)
        counts["校验项"] += checks
        counts["文件引用"] += files
        counts["代码符号"] += symbols
    check_index(readme, tables, report)
    aliases, baseline = check_id_map(directory / "rule-id-map.md", tables, report)
    counts["基线旧编号"] = baseline
    counts["另补旧编号"] = len(PREVIOUSLY_MERGED_IDS & aliases.keys())
    counts["待迁移旧变体"] = check_migrations(readme, tables, aliases, report)
    return counts
