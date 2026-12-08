#pragma once

#include "core/grh.hpp"
#include "core/transform.hpp"
#include "transform/mem_to_reg.hpp"

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>

namespace grhsim32
{

inline void applySelectedMemToReg(wolvrix::lib::grh::Design &design,
                                  const std::filesystem::path &listPath,
                                  std::int64_t rowLimit)
{
    using namespace wolvrix::lib;
    using namespace wolvrix::lib::transform;

    MemToRegOptions options;
    options.rowLimit = rowLimit;
    options.strictInit = false;

    std::set<std::string> selected;
    std::ifstream list(listPath);
    std::string symbol;
    while (std::getline(list, symbol))
    {
        if (symbol.empty() || symbol.find_first_of("\r\t") != std::string::npos || !selected.insert(symbol).second)
        {
            throw std::runtime_error("invalid or duplicate selected memory");
        }
        options.memorySymbols.push_back(symbol);
    }
    if (!list.eof())
    {
        throw std::runtime_error("selected memory file read failed");
    }

    std::set<std::string> found;
    for (const auto &[name, graph] : design.graphs())
    {
        (void)name;
        for (auto id : graph->operations())
        {
            if (graph->opKind(id) != grh::OperationKind::kMemory)
            {
                continue;
            }
            const std::string sym(graph->symbolText(graph->operationSymbol(id)));
            if (selected.contains(sym))
            {
                found.insert(sym);
            }
        }
    }
    if (found != selected)
    {
        throw std::runtime_error("selected memory does not exist in input");
    }

    // Empty selection means no change, not the pass's select-all mode.
    if (selected.empty())
    {
        return;
    }

    PassManager manager;
    SessionStore session;
    manager.options().session = &session;
    manager.options().verbosity = PassVerbosity::Info;
    manager.options().logLevel = LogLevel::Info;
    manager.addPass(std::make_unique<MemToRegPass>(options));

    PassDiagnostics diagnostics;
    const auto result = manager.run(design, diagnostics);
    for (const auto &message : diagnostics.messages())
    {
        std::cerr << message.message << '\n';
    }
    if (!result.success || diagnostics.hasError())
    {
        throw std::runtime_error("mem-to-reg transform failed");
    }

    for (const auto &[name, graph] : design.graphs())
    {
        (void)name;
        for (auto id : graph->operations())
        {
            if (graph->opKind(id) != grh::OperationKind::kMemory)
            {
                continue;
            }
            const std::string sym(graph->symbolText(graph->operationSymbol(id)));
            if (selected.contains(sym))
            {
                throw std::runtime_error("selected memory was not converted");
            }
        }
    }
}

} // namespace grhsim32
