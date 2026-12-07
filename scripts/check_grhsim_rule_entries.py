"""Check the indexed GRHSIM rules and their implementation references."""

import re
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from check_grhsim_rules import PASS_NAME


Report = Callable[[str, str, str, str], None]
RULE_ID = r"[SPE]-[0-9]+"
PASS_TOKEN = rf"(?<![\w-]){PASS_NAME}(?![\w-])"
FILE_NAME = r"(?:lib|include|scripts)/[\w./-]+\.(?:cpp|hpp|h|py|mk)"
IDENTIFIER = r"[A-Za-z_]\w*"
SYMBOL = rf"(?:{IDENTIFIER}::)*(?:~?{IDENTIFIER}|operator(?:<|\(\)))"
CODE_FIELD = re.compile(r"^- \*\*(代码位置|相关代码)\*\*[ \t　]+(.+)$", re.M)
LOCATION_GROUP = re.compile(rf"`({FILE_NAME})`(?: · (`{SYMBOL}`(?:、`{SYMBOL}`)*))?")
TABLE_LABELS = {"simplify": "化简", "partition": "分图", "emit": "发射"}


@dataclass
class RuleTable:
    kind: str
    name: str
    index: dict[str, list[str]]
    entries: dict[str, str]

    @property
    def pending(self) -> dict[str, str]:
        return {
            rule: cells[3].removeprefix("待迁移至")
            for rule, cells in self.index.items()
            if cells[3].startswith("待迁移至")
        }


def section(markdown: str, title: str) -> str:
    start = re.search(rf"^## {re.escape(title)}\s*$", markdown, re.M)
    return re.split(r"(?m)^## ", markdown[start.end():], maxsplit=1)[0] if start else ""


def rows(markdown: str) -> Iterator[list[str]]:
    for line in markdown.splitlines():
        if line.startswith("|") and line.endswith("|"):
            yield [cell.strip() for cell in line[1:-1].split("|")]


def load_rule_table(
    doc: Path, kind: str, registered: set[str], report: Report,
) -> tuple[RuleTable, int]:
    markdown = doc.read_text(encoding="utf-8")
    first_section = re.split(r"(?m)^## ", markdown, maxsplit=1)[0]
    index = {}
    for rule, *cells in rows(first_section):
        if not re.fullmatch(RULE_ID, rule):
            if rule not in {"编号", "---"}:
                report("编号", doc.name, rule, "总表编号格式错误")
            continue
        if len(cells) not in {4, 5}:
            report("编号", doc.name, rule, "总表列数错误")
            continue
        if rule in index:
            report("编号", doc.name, rule, "总表重复登记")
        index[rule] = cells

    entries = {}
    headings = list(re.finditer(rf"(?m)^#{{1,3}} (?:(?P<id>{RULE_ID})(?=\s|$))?.*$", markdown))
    for heading, following in zip(headings, headings[1:] + [None]):
        rule = heading["id"]
        if rule is None:
            continue
        if rule in entries:
            report("编号", doc.name, rule, "正文标题重复")
        entries[rule] = markdown[heading.end():following.start() if following else len(markdown)]

    for rule in sorted(index.keys() - entries.keys()):
        report("编号", doc.name, rule, "总表有编号，正文缺少条目")
    for rule in sorted(entries.keys() - index.keys()):
        report("编号", doc.name, rule, "正文有条目，总表缺少编号")

    pass_section = section(markdown, "Pass 清单")
    listed_passes = set(re.findall(PASS_TOKEN, pass_section))
    if not list(rows(pass_section))[2:]:
        report("pass", doc.name, "Pass 清单", "缺少清单行")
    for name in sorted(listed_passes - registered):
        report("pass", doc.name, "Pass 清单", f"未注册 {name}")
    for rule, cells in index.items():
        for name in sorted(set(re.findall(PASS_TOKEN, cells[1])) - registered):
            report("pass", doc.name, rule, f"总表引用未注册的 {name}")
    if not index:
        report("编号", doc.name, "总表", "缺少规则行")
    return RuleTable(kind, doc.name, index, entries), len(listed_passes)


def rule_ids(expression: str) -> set[str]:
    """Expand ranges such as P-121～P-126 in the migration register."""
    ids = set(re.findall(RULE_ID, expression))
    for prefix, first, last in re.findall(r"([SPE])-([0-9]+)～\1-([0-9]+)", expression):
        ids.update(f"{prefix}-{index:0{len(first)}d}" for index in range(int(first), int(last) + 1))
    return ids


def check_migrations(readme: str, tables: list[RuleTable], report: Report) -> None:
    migration_section = section(readme, "待迁移规则")
    expected = {}
    for table in tables:
        for rule, target in table.pending.items():
            if target not in TABLE_LABELS.values() or target == TABLE_LABELS[table.kind]:
                report("归属", table.name, rule, f"待迁移的去向无效：{target}")
            expected[rule] = (table.name, TABLE_LABELS[table.kind], target)
            status_lines = re.findall(r"(?m)^- \*\*归属.*$", table.entries.get(rule, ""))
            if not any("待迁移" in line for line in status_lines):
                report("归属", table.name, rule, "总表标为待迁移，正文归属未标记")
        for rule, body in table.entries.items():
            if rule not in table.pending and re.search(r"(?m)^- \*\*归属[^\n]*待迁移", body):
                report("归属", table.name, rule, "正文标为待迁移，总表状态未标记")

    documented = set()
    for cells in rows(migration_section):
        if len(cells) != 4 or cells[0] in {"来源 → 去向", "---"}:
            continue
        route, _, ids, blocker = cells
        for rule in sorted(rule_ids(ids)):
            if rule in documented:
                report("归属", "README.md", rule, "待迁移重复登记")
            documented.add(rule)
            if rule not in expected:
                report("归属", "README.md", rule, "登记为待迁移，但规则表中没有对应条目")
                continue
            table, source, target = expected[rule]
            if route != f"{source} → {target}":
                report("归属", table, rule, f"README 待迁移方向应为 {source} → {target}")
            if not blocker or blocker in {"—", "-", "待定", "无"}:
                report("归属", table, rule, "README 待迁移登记缺少阻碍")
    for rule in sorted(expected.keys() - documented):
        report("归属", expected[rule][0], rule, "README 缺少待迁移登记及阻碍")

    routes = Counter((source, target) for _, source, target in expected.values())
    actual_routes = Counter()
    for cells in rows(migration_section):
        if len(cells) == 3 and cells[2].isdigit():
            actual_routes[cells[0], cells[1]] = int(cells[2])
    routes["合计", ""] = len(expected)
    for route in sorted(routes.keys() | actual_routes.keys()):
        if actual_routes.get(route) != routes.get(route):
            report("统计", "README.md", " → ".join(filter(None, route)),
                   f"待迁移统计为 {actual_routes.get(route, '未登记')}，应为 {routes.get(route, 0)}")


def check_index(readme: str, tables: list[RuleTable], report: Report) -> None:
    occurrences: dict[str, set[str]] = {}
    active = set()
    for table in tables:
        for rule in table.index.keys() | table.entries.keys():
            occurrences.setdefault(rule, set()).add(table.name)
        active.update(table.index.keys() & table.entries.keys())

    # An exception is recorded with its exact set of tables and a reason.
    shared = {}
    for cells in rows(section(readme, "共用编号")):
        if re.fullmatch(RULE_ID, cells[0]) and len(cells) == 3:
            rule, files, reason = cells
            names = set(re.findall(r"[a-z]+-rules\.md", files))
            if rule in shared or len(names) < 2 or not reason:
                report("编号", "README.md", rule, "共用登记需列出至少两张表和理由，且只登记一次")
            shared[rule] = names
    for rule, names in sorted(occurrences.items()):
        if len(names) > 1 and shared.get(rule) != names:
            report("编号", "、".join(sorted(names)), rule, "跨表重复，README 缺少对应共用登记")
    for rule, names in sorted(shared.items()):
        if occurrences.get(rule) != names:
            report("编号", "README.md", rule, "共用登记与编号实际所在表不符")

    retired = {}
    for cells in rows(section(readme, "已并入的编号")):
        if not re.fullmatch(RULE_ID, cells[0]):
            continue
        if len(cells) != 3:
            report("编号", "README.md", cells[0], "停用登记列数错误")
            continue
        rule, replacement, _ = cells
        if rule in retired:
            report("编号", "README.md", rule, "停用编号重复登记")
        retired[rule] = rule_ids(replacement)
    for rule, replacements in sorted(retired.items()):
        for name in sorted(occurrences.get(rule, set())):
            report("编号", name, rule, "README 已停用编号仍在总表或正文出现")
        if len(replacements) != 1 or not replacements <= active:
            report("编号", "README.md", rule, "已停用编号缺少有效的新编号")

    expected = {table.name: (len(table.index.keys() & table.entries.keys()), len(table.pending))
                for table in tables}
    expected["跨表去重合计"] = len(active), len(set().union(*(table.pending for table in tables)))
    counts = {}
    for cells in rows(re.split(r"(?m)^## ", readme, maxsplit=1)[0]):
        if len(cells) != 4:
            continue
        link = re.search(r"\(([a-z]+-rules\.md)\)", cells[0])
        name = link[1] if link else cells[0]
        if name in expected:
            if name in counts:
                report("统计", "README.md", name, "统计行重复")
            counts[name] = cells[2:]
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


def check_locations(root: Path, table: RuleTable, report: Report) -> tuple[int, int]:
    files = symbols = 0
    owner_directory = f"grhsim-{table.kind}"
    owner_prefixes = (f"lib/transform/{owner_directory}/", f"include/transform/{owner_directory}/")
    if table.kind == "emit":
        owner_prefixes += ("lib/emit/grhsim-emit/", "include/emit/grhsim-emit/")
    for rule, body in table.entries.items():
        fields = CODE_FIELD.findall(body)
        owners = [value for name, value in fields if name == "代码位置"]
        if len(owners) != 1:
            report("代码位置", table.name, rule, "每条规则应有一条代码位置")
        for field, value in fields:
            for group in value.removesuffix("。").split("；"):
                match = LOCATION_GROUP.fullmatch(group.strip())
                if not match:
                    report("代码位置", table.name, rule, f"{field}格式错误：{group}")
                    continue
                file_name, references = match.groups()
                relative = Path(file_name)
                files += 1
                if relative.is_absolute() or ".." in relative.parts:
                    report("代码位置", table.name, rule, f"非法源码路径 {file_name}")
                    continue
                source_root = root if file_name.startswith("scripts/") else root / "wolvrix"
                path = source_root / relative
                exists = path.is_file()
                if not exists:
                    report("代码位置", table.name, rule, f"找不到文件 {file_name}")
                if field == "代码位置":
                    if not references:
                        report("代码位置", table.name, rule, f"{file_name} 未登记函数、类或常量")
                    if rule not in table.pending and not file_name.startswith(owner_prefixes):
                        report("归属", table.name, rule, f"{file_name} 不在 {owner_directory}/")
                for symbol in re.findall(r"`([^`]+)`", references or ""):
                    symbols += 1
                    parts = symbol.split("::")
                    if exists and not all(part.lstrip("~") in source_tokens(path) for part in parts):
                        report("代码位置", table.name, rule, f"{file_name} 中找不到 {symbol}")
    return files, symbols


def check_rule_entries(repo_root: Path, readme: str, registered_passes: set[str], report: Report) -> dict[str, int]:
    """Check rule tables and return coverage counts for the driver."""
    counts = {"表内 pass 登记": 0, "规则": 0, "待迁移": 0, "文件引用": 0, "代码符号": 0}
    tables = []
    for kind in TABLE_LABELS:
        doc = repo_root / "wolvrix/docs/grhsim-rules" / f"{kind}-rules.md"
        if not doc.is_file():
            report("编号", doc.name, "总表", "找不到规则表")
            continue
        table, pass_count = load_rule_table(doc, kind, registered_passes, report)
        tables.append(table)
        files, symbols = check_locations(repo_root, table, report)
        counts["表内 pass 登记"] += pass_count
        counts["规则"] += len(table.index.keys() & table.entries.keys())
        counts["待迁移"] += len(table.pending)
        counts["文件引用"] += files
        counts["代码符号"] += symbols
    check_index(readme, tables, report)
    check_migrations(readme, tables, report)
    return counts
