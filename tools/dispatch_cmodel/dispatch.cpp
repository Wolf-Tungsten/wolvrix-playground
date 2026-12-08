#include "dispatch_manifest.hpp"

#include <algorithm>
#include <array>
#include <cstdint>

#ifdef XS_DISPATCH_STANDARD_DPI
#include "svdpi.h"
#endif

namespace {
using namespace xs_dispatch;

template <typename Word>
bool read_bit(const Word* words, unsigned offset) {
    constexpr unsigned word_bits = sizeof(Word) * 8;
    return ((words[offset / word_bits] >> (offset % word_bits)) & Word{1}) != 0;
}

template <typename Word>
std::uint32_t read_u32(const Word* words, unsigned offset) {
    std::uint32_t value = 0;
    for (unsigned bit = 0; bit < 32; ++bit) {
        value |= std::uint32_t(read_bit(words, offset + bit)) << bit;
    }
    return value;
}

template <typename Word>
void write_bit(Word* words, unsigned offset, bool value) {
    constexpr unsigned word_bits = sizeof(Word) * 8;
    const Word mask = Word{1} << (offset % word_bits);
    Word& word = words[offset / word_bits];
    word = value ? word | mask : word & ~mask;
}

template <typename InputWord>
std::uint32_t choose_queue(const InputWord* input, unsigned lane, bool from_rename,
                           std::uint32_t fu_types, bool valid) {
    if (!valid) return 0;

    bool has_multi_match = false;
    unsigned selected_rank = 0;
    std::uint32_t selected = 0;
    for (unsigned group = 0; group < MultiGroups; ++group) {
        if ((fu_types & MultiFuMasks[group]) == 0) continue;
        has_multi_match = true;

        unsigned rank = 0;
        for (unsigned earlier = 0; earlier < lane; ++earlier) {
            const unsigned valid_offset = from_rename ? FromRenameValidOffset : RenameValidOffset;
            const unsigned fu_offset = from_rename ? FromRenameFuOffset : RenameFuOffset;
            if (!read_bit(input, valid_offset + earlier)) continue;
            const std::uint32_t earlier_fu = read_u32(input, fu_offset + earlier * 32);
            rank += (earlier_fu & MultiFuMasks[group]) != 0;
        }
        selected_rank |= rank;
    }

    if (has_multi_match) {
        for (unsigned group = 0; group < MultiGroups; ++group) {
            if ((fu_types & MultiFuMasks[group]) == 0) continue;
            const unsigned row = selected_rank;
            if (row >= RenameWidth) continue;
            for (unsigned queue = 0; queue < IssueQueues; ++queue) {
                const int offset = CandidateOffsets[group][row][queue];
                if (offset >= 0 && read_bit(input, static_cast<unsigned>(offset))) {
                    selected |= std::uint32_t{1} << queue;
                }
            }
        }
        return selected;
    }

    for (unsigned group = 0; group < SingleGroups; ++group) {
        if (fu_types & SingleFuMasks[group]) {
            selected |= std::uint32_t{1} << SingleQueue[group];
        }
    }
    return selected;
}

template <typename InputWord, typename StateWord>
void step(const InputWord* input, const StateWord* previous, StateWord* next) {
    constexpr unsigned state_words = (StateBits + sizeof(StateWord) * 8 - 1) /
                                     (sizeof(StateWord) * 8);
    std::fill_n(next, state_words, StateWord{0});

    const bool rename_all_fire = read_bit(input, RenameAllFireOffset);
    for (unsigned lane = 0; lane < RenameWidth; ++lane) {
        const bool rename_valid = read_bit(input, RenameValidOffset + lane);
        const bool from_valid = read_bit(input, FromRenameValidOffset + lane);
        const bool from_ready = read_bit(input, FromRenameReadyOffset + lane);
        const std::uint32_t rename_fu = read_u32(input, RenameFuOffset + lane * 32);
        const std::uint32_t from_fu = read_u32(input, FromRenameFuOffset + lane * 32);

        std::uint32_t selected = 0;
        bool update = false;
        if (rename_all_fire) {
            update = true;
            selected = choose_queue(input, lane, false, rename_fu, rename_valid);
        } else if (from_valid && !from_ready) {
            update = true;
            selected = choose_queue(input, lane, true, from_fu, true);
        } else if (from_valid && from_ready) {
            update = true;
        }

        for (unsigned queue = 0; queue < IssueQueues; ++queue) {
            const unsigned state_bit = lane * IssueQueues + queue;
            const bool value = update ? ((selected >> queue) & 1u) != 0
                                      : read_bit(previous, state_bit);
            write_bit(next, state_bit, value);
        }
    }
}
}  // namespace

#ifdef XS_DISPATCH_STANDARD_DPI
extern "C" void xs_dispatch_step(const svBitVecVal* input, const svBitVecVal* previous,
                                svBitVecVal* next) {
    step(input, previous, next);
}
#else
extern "C" void xs_dispatch_step(
    const std::array<std::uint64_t, (xs_dispatch::InputBits + 63) / 64>& input,
    const std::array<std::uint64_t, (xs_dispatch::StateBits + 63) / 64>& previous,
    std::array<std::uint64_t, (xs_dispatch::StateBits + 63) / 64>* next) {
    step(input.data(), previous.data(), next->data());
}
#endif
