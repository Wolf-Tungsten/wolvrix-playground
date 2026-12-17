"""Attach the frozen F62 graph exporter to an isolated V146src generator."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys


def checked(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"unexpected F62 input {path}")
    return path


def prepare(r8, work):
    root = Path(__file__).resolve().parents[2] / "wolvrix"
    patch = checked(r8 / "wolvrix-round8.patch",
                    "9f8248598647ea3d85df6ec82361981fbf99e28f8bcf29b41edd05211d2ec2a1")
    census = checked(r8 / "work/export.inc",
                     "4305d0cbc70004e35053fc0bec15c01f75f9210198a3d014e200778f51b72a6b")
    copy = work / "probe-src"
    skeleton = copy / "lib/transform/grhsim-emit/skeleton.cpp"
    original = work / "skeleton.orig"
    if not copy.exists():
        copy.mkdir()
        with subprocess.Popen(["git", "-C", root, "archive", "8ad3da7d2d7dea2417f08394b975ff6fc07dcf66",
                               "include", "lib", "tests", "app", "docs", "CMakeLists.txt",
                               "LICENSE", "pyproject.toml", "README.md"], stdout=subprocess.PIPE) as src:
            subprocess.run(["tar", "-x", "-C", copy], stdin=src.stdout, check=True)
        if src.returncode:
            raise RuntimeError("git archive failed")
        subprocess.run(["patch", "-s", "-p1", "-i", patch], cwd=copy, check=True)
        (copy / "external").symlink_to(root / "external", target_is_directory=True)
        if (root / "wolvrix").is_dir():
            shutil.copytree(root / "wolvrix", copy / "wolvrix", symlinks=True)
        shutil.copyfile(skeleton, original)

    source = """#include <cstdlib>
#include <fstream>
#include "../grhsim-partition/shape-decisions.hpp"
#include "../grhsim-simplify/local-rules.hpp"
#include "transform/grhsim-partition/events.hpp"
#include "transform/grhsim-partition/skeleton.hpp"
""" + original.read_text()

    def insert(anchor, body, after=False):
        nonlocal source
        if source.count(anchor) != 1:
            raise ValueError(anchor)
        source = source.replace(anchor, anchor + body if after else body + anchor)

    insert("void compactMaskedOrs(", "static std::vector<unsigned char> foldedLanes;\n")
    insert("            for (const auto& link : chain) {", """
                const auto pos = locals.at(link.right).lane.position;
                if (statements[pos].operation && statements[pos].operation.index < foldedLanes.size())
                    foldedLanes[statements[pos].operation.index] = 1;
""", True)
    insert("    std::vector<Code> bodies(schedule.compute.size());", """
    std::size_t maxIndex = 0;
    for (auto op : graph.operations()) maxIndex = std::max<std::size_t>(maxIndex, op.index);
    foldedLanes.assign(maxIndex + 1, 0);
    std::vector<unsigned char> emitted(maxIndex + 1), bulk(maxIndex + 1);
""", True)
    insert("            local = takeComputeBody(functions, shape, node, options.dynamicCounts,", """
            for (const auto& s : shape.nodes[node]) if (s.operation && !s.code.empty()) {
                emitted[s.operation.index] = 1;
                if (s.code.find("grh_bulk_values[") != std::string::npos) bulk[s.operation.index] = 1;
            }
""")
    insert("    auto calls = shareBodies(model, shape, schedule.compute, candidates, sharedHelpers);",
           "\n" + census.read_text(), True)
    # The first export predates sparse row selection and cancellation of small shared bodies.
    insert("    candidates.clear();", r"""
    if (const char* file = std::getenv("F62_CENSUS_FILE")) {
        std::ofstream out(std::string(file) + ".calls");
        out.exceptions(std::ios::failbit | std::ios::badbit);
        for (std::size_t slot = 0; slot < calls.size(); ++slot) {
            const auto& c = calls[slot];
            out << slot << ' ' << schedule.compute[slot] << ' '
                << (c.group == partition::noNode ? -1LL : static_cast<long long>(c.group)) << ' '
                << c.row << ' ' << candidates[slot].usesPending << ' ' << candidates[slot].usesAgain
                << ' ' << c.run << ' ' << c.sparseMask << ' ' << c.rowMap << '\n';
        }
        out.close();
    }
""")
    if os.environ.get("D27_NAMES") == "1":
        # Preserve the original value numbers before shared body renaming.
        # The per-slot scratch strings are filled by independent workers.
        insert("struct SharedBody {", "\n    std::string originalNames;\n", True)
        insert('            body.key += "grh_v" + std::to_string(it->second);', r"""
            if (inserted && token.starts_with("grh_l_"))
                body.originalNames += " " + std::to_string(it->second) + "=" + std::string(token.substr(6));
""")
        insert("    candidates.clear();", r"""
    if (const char* file = std::getenv("F62_CENSUS_FILE")) {
        std::ofstream names(std::string(file) + ".locals");
        names.exceptions(std::ios::failbit | std::ios::badbit);
        for (std::size_t slot = 0; slot < calls.size(); ++slot)
            if (calls[slot].group != partition::noNode)
                names << slot << candidates[slot].originalNames << '\n';
        names.close();
    }
""")
    skeleton.write_text(source)


if __name__ == "__main__":
    prepare(*map(Path, sys.argv[1:]))
