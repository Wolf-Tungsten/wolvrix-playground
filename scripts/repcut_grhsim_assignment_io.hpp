#pragma once
#include "transform/repcut_assignment_model.hpp"
#include <filesystem>
#include <fstream>
#include <stdexcept>

namespace grhsim32
{
inline wolvrix::lib::transform::RepcutAssignmentModel readAssignmentModel(const std::filesystem::path &path)
{
    using wolvrix::lib::transform::RepcutAssignmentModel;
    std::ifstream input(path);
    std::string version;
    std::getline(input, version);
    if (version != "repcut-assignment-model-v2")
        throw std::runtime_error("cache version mismatch");
    RepcutAssignmentModel model;
    std::getline(input, model.adapter);
    std::size_t features{}, pieces{}, values{}, owners{};
    if (!(input >> model.atomCount >> features >> pieces >> values >> owners))
        throw std::runtime_error("truncated assignment model header");
    if (!model.atomCount || !features || (!pieces && model.adapter != "grhsim32-state-cuts-v1"))
        throw std::runtime_error("empty assignment model");
    model.featureNames.resize(features);
    for (auto &name : model.featureNames)
        input >> name;
    model.pieces.resize(pieces);
    for (auto &piece : model.pieces)
    {
        std::size_t n{};
        input >> n;
        piece.atoms.resize(n);
        piece.features.resize(features);
        for (auto &atom : piece.atoms)
            input >> atom;
        for (auto &feature : piece.features)
            input >> feature;
    }
    model.values.resize(values);
    for (auto &value : model.values)
    {
        std::size_t n{};
        input >> value.key >> value.writerAtom >> value.width >> value.inferredOwner >> n;
        value.readerAtoms.resize(n);
        for (auto &atom : value.readerAtoms)
            input >> atom;
    }
    model.inferredOwners.resize(owners);
    for (auto &owner : model.inferredOwners)
    {
        std::size_t n{};
        input >> n;
        owner.userAtoms.resize(n);
        for (auto &users : owner.userAtoms)
        {
            input >> n;
            users.resize(n);
            for (auto &atom : users)
                input >> atom;
        }
    }
    if (!input)
        throw std::runtime_error("truncated model");
    std::string trailing;
    if (input >> trailing)
        throw std::runtime_error("extra model data");
    return model;
}
} // namespace grhsim32
