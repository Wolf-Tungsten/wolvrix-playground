#pragma once

#include "state_cut.hpp"
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <unordered_map>

// Only value connectivity and provenance are needed by the seed scorer.
// Piece and six-axis costs are already present in the HGR.
inline void writeCommunicationModel(const Extractor &extract, const std::filesystem::path &folder)
{
    using namespace wolvrix::lib::transform;
    RepcutAssignmentModel values;
    values.adapter = "grhsim32-state-cuts-v1";
    values.atomCount = extract.model.atomCount;
    values.featureNames = {"unused"};
    values.values = extract.model.values;
    values.inferredOwners = extract.model.inferredOwners;
    RepcutAssignmentEvaluator normalized(std::move(values));
    const auto &model = normalized.model();
    writeModel(model, folder / "communication.txtdata");
    std::unordered_map<uint32_t, std::string> origins;
    for (const auto &v : model.values)
        origins.emplace(v.key, "<unmapped>");
    for (const auto id : extract.g.values())
    {
        auto found = origins.find(id.index);
        if (found == origins.end())
            continue;
        const auto def = extract.g.valueDef(id);
        auto loc = def.valid() ? extract.g.opSrcLoc(def) : std::nullopt;
        if (!loc || loc->file.empty())
            loc = extract.g.valueSrcLoc(id);
        if (loc && !loc->file.empty())
            found->second = std::filesystem::path(loc->file).filename().string();
    }
    std::ofstream out(folder / "communication-origins.tsv");
    for (const auto &v : model.values)
        out << v.key << '\t' << origins.at(v.key) << '\n';
    if (!out)
        throw std::runtime_error("cannot write state-value source locations");
    std::ofstream meta(folder / "communication-piece-count.txt");
    meta << std::count_if(extract.model.pieces.begin(), extract.model.pieces.end(),
                          [](const RepcutWorkPiece &p) { return p.atoms.size() > 1; })
         << '\n';
    if (!meta)
        throw std::runtime_error("cannot write piece-edge count");
}
