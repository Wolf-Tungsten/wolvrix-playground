#pragma once

#include "core/wolvrix.hpp"
#include "dialect/grh/ops.hpp"

#include <filesystem>
#include <fstream>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

namespace grhsim32 {

inline std::vector<std::string> readSelectedMemories(const std::filesystem::path &listPath)
{
    std::set<std::string> seen;
    std::vector<std::string> selected;
    std::ifstream list(listPath);
    for (std::string symbol; std::getline(list, symbol);) {
        if (symbol.empty() || symbol.find_first_of("\r\t") != std::string::npos ||
            !seen.insert(symbol).second) {
            throw std::runtime_error("invalid or duplicate selected memory in " + listPath.string());
        }
        selected.push_back(symbol);
    }
    if (!list.eof() || list.bad()) {
        throw std::runtime_error("selected memory file read failed: " + listPath.string());
    }
    return selected;
}

inline bool hasArrayRegister(const wolvrix::lib::core::Design &design, const std::string &symbol)
{
    for (const auto &entry : design.graphs()) {
        const auto &graph = *entry.second;
        const auto op = graph.findOperation(symbol);
        if (op && graph.opKind(op) == wolvrix::lib::dialect::grh::op::registerDecl &&
            graph.opAttrRange(op).find("shape")) {
            return true;
        }
    }
    return false;
}

} // namespace grhsim32
