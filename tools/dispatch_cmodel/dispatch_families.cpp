#include "dispatch_family_manifest.hpp"

#include <array>
#include <cstdint>

#ifdef XS_DISPATCH_STANDARD_DPI
#include "svdpi.h"
#endif

namespace {
using namespace xs_dispatch;

template<typename Word>
std::uint32_t field(const Word* words, unsigned offset, unsigned width) {
    constexpr unsigned bits = 8 * sizeof(Word);
    unsigned shift = offset % bits;
    std::uint64_t data = words[offset / bits] >> shift;
    if (shift + width > bits) data |= std::uint64_t(words[offset / bits + 1]) << (bits - shift);
    return static_cast<std::uint32_t>(data & ((std::uint64_t{1} << width) - 1));
}

template<unsigned Family, typename Word>
std::uint64_t select_queues(const Word* inputs, std::uint64_t previous) {
    constexpr auto layout = Families[Family];
    const bool all_fire = field(inputs, layout.all_fire, 1);
    const auto valid = field(inputs, all_fire ? layout.rename_valid : layout.from_valid, RenameWidth);
    const auto ready = field(inputs, layout.from_ready, RenameWidth);
    const auto fu_base = all_fire ? layout.rename_fu : layout.from_fu;
    std::array<unsigned, MultiGroups> earlier{};
    std::uint64_t next = 0;
    for (unsigned lane = 0; lane < RenameWidth; ++lane) {
        unsigned lane_shift = lane * layout.count;
        if (!(valid & (1u << lane))) {
            if (!all_fire) next |= previous & (std::uint64_t(layout.mask) << lane_shift);
            continue;
        }
        auto fu = field(inputs, fu_base + 32*lane, 32);
        unsigned matched = 0;
        unsigned rank = 0;
        for (unsigned g = 0; g < MultiGroups; ++g) {
            if (fu & MultiFuMasks[g]) {
                matched |= 1u << g;
                rank |= earlier[g]++;
            }
        }
        // Firing older lanes still count toward the ordinal of a blocked younger lane.
        if (!all_fire && (ready & (1u << lane))) continue;
        unsigned chosen = 0;
        if (matched) {
            for (unsigned g = 0; g < MultiGroups; ++g) {
                const auto group = layout.candidates[g];
                if ((matched & (1u << g)) && group.count) {
                    unsigned offset = group.base + rank * group.count;
                    chosen |= field(inputs, offset, group.count) << group.shift;
                }
            }
        } else {
            for (unsigned g = 0; g < SingleGroups; ++g) {
                if (fu & SingleFuMasks[g]) chosen |= (1u << SingleQueue[g]) >> layout.first;
            }
        }
        next |= std::uint64_t(chosen & layout.mask) << lane_shift;
    }
    return next;
}
}
#include "dispatch_family_exports.inc"
