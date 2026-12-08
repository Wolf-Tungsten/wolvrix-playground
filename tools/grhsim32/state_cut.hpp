#pragma once

#include "transform/repcut_assignment_model.hpp"
#include <algorithm>
#include <cstdint>
#include <vector>

namespace grhsim32
{
using namespace wolvrix::lib::transform;

// hMetis weights are integers. Accumulate bits before rounding so that a
// narrow flag pays one unit, rather than charging a machine word per flag.
inline uint32_t stateCutWeight(uint64_t bits, uint32_t scale)
{
    constexpr uint32_t limit = 65535;
    if (scale && bits >= (uint64_t(limit - 1) * 64 + scale - 1) / scale)
        return limit;
    return 1 + static_cast<uint32_t>(bits * scale / 64);
}

// A writer-free register's home is determined by votes after assignment.
// Use all possible voting atoms in its static net. Exact scoring subsequently
// resolves the home with Phase E's distinct-user vote and lowest-part tie.
inline std::vector<uint32_t> stateCutPins(const RepcutDirectedValue &value,
                                          const RepcutAssignmentModel &model, uint32_t scale)
{
    if (value.writerAtom == kRepcutNoAtom && (!scale || value.readerAtoms.empty()))
        return {};
    auto pins = value.readerAtoms;
    if (value.writerAtom != kRepcutNoAtom)
        pins.push_back(value.writerAtom);
    else
    {
        for (const auto &user : model.inferredOwners.at(value.inferredOwner).userAtoms)
            pins.insert(pins.end(), user.begin(), user.end());
    }
    std::sort(pins.begin(), pins.end());
    pins.erase(std::unique(pins.begin(), pins.end()), pins.end());
    return pins;
}
} // namespace grhsim32
