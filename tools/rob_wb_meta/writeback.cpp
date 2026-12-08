// ROB metadata has no reset. Only the supplied requests modify the prior state.
#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>

#ifdef XS_ROB_STANDARD_DPI
#include "svdpi.h"
#endif

namespace {
constexpr unsigned Slots = 320;
constexpr unsigned Ports = 37;
constexpr unsigned AllocPorts = 8;
constexpr unsigned DataBits = Slots * 64;
constexpr unsigned LqBits = Slots * 7;
constexpr unsigned StateBits = DataBits + LqBits + Slots * 6;

template<typename Word>
unsigned extract(const Word* words, unsigned offset, unsigned width) {
    constexpr unsigned bits = std::numeric_limits<Word>::digits;
    const unsigned shift = offset % bits;
    Word value = words[offset / bits] >> shift;
    if (shift + width > bits) value |= words[offset / bits + 1] << (bits - shift);
    return static_cast<unsigned>(value & ((Word{1} << width) - 1));
}

template<typename Word>
void deposit(Word* words, unsigned offset, unsigned width, unsigned value) {
    constexpr unsigned bits = std::numeric_limits<Word>::digits;
    const unsigned shift = offset % bits;
    const Word mask = (Word{1} << width) - 1;
    auto& lo = words[offset / bits];
    lo = (lo & ~(mask << shift)) | (Word{value} << shift);
    if (shift + width > bits) {
        auto& hi = words[offset / bits + 1];
        hi = (hi & ~(mask >> (bits - shift))) | (Word{value} >> (bits - shift));
    }
}

template<typename Word>
std::uint64_t update(const Word* requests, const Word* payload, const Word* previous, Word* next) {
    constexpr unsigned bits = std::numeric_limits<Word>::digits;
    std::copy_n(previous, StateBits / bits, next);
    std::array<std::uint64_t, Slots / 64> seen{};
    std::uint64_t winners = 0;
    for (unsigned port = Ports; port-- > 0;) {
        const unsigned request = extract(requests, port * 16, 10);
        const unsigned slot = request & 511;
        if (!(request & 512) || slot >= Slots) continue;
        auto& occupied = seen[slot / 64];
        const auto bit = std::uint64_t{1} << (slot % 64);
        if (occupied & bit) continue;
        occupied |= bit;
        winners |= std::uint64_t{1} << port;
        unsigned lq = 0;
        if (port >= AllocPorts) {
            const unsigned lane = port - AllocPorts;
            constexpr unsigned index_base = (Ports - AllocPorts) * 64;
            const unsigned indexes = extract(payload, index_base + lane * 16, 13);
            lq = indexes & 127;
            deposit(next, DataBits + LqBits + slot * 6, 6, indexes >> 7);
            std::copy_n(payload + lane * (64 / bits), 64 / bits, next + slot * (64 / bits));
        }
        deposit(next, DataBits + slot * 7, 7, lq);
    }
    return winners;
}
}

#ifdef XS_ROB_STANDARD_DPI
extern "C" void xs_rob_wb_meta(const svBitVecVal* ports, const svBitVecVal* payload,
                               const svBitVecVal* previous, svBitVecVal* updated,
                               unsigned long long* winners) {
    *winners = update(ports, payload, previous, updated);
}
#else
extern "C" void xs_rob_wb_meta(const std::array<std::uint64_t, 10>& ports,
                               const std::array<std::uint64_t, 37>& payload,
                               const std::array<std::uint64_t, 385>& previous,
                               std::array<std::uint64_t, 385>* updated, std::uint64_t* winners) {
    *winners = update(ports.data(), payload.data(), previous.data(), updated->data());
}
#endif
