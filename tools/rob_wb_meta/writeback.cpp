// Ports 0..7 are LSQ allocations, followed by execution writeback ports 0..28.
// Each 16-bit record carries {valid, row[7:0], half} in bits [9:0].
#include <array>
#include <bit>
#include <cstdint>

namespace {
constexpr unsigned Ports = 37;
constexpr unsigned Slots = 320;

template<typename PortAt>
std::uint64_t winners(PortAt port_at) {
    std::array<std::uint64_t, Slots / 64> seen{};
    std::uint64_t enabled = 0;
    for (unsigned port = Ports; port-- > 0;) {
        const unsigned request = port_at(port);
        if (!(request & 512)) continue;
        const unsigned slot = request & 511;
        if (slot >= Slots) continue;
        const std::uint64_t slot_bit = std::uint64_t{1} << (slot % 64);
        auto& word = seen[slot / 64];
        if (!(word & slot_bit)) {
            enabled |= std::uint64_t{1} << port;
            word |= slot_bit;
        }
    }
    return enabled;
}
}

#ifdef XS_ROB_STANDARD_DPI
#include "svdpi.h"
extern "C" void xs_rob_wb_meta(const svBitVecVal* ports, unsigned long long* out) {
    *out = winners([&](unsigned i) { return (ports[i / 2] >> (16 * (i % 2))) & 0xffff; });
}
#else
extern "C" void xs_rob_wb_meta(const std::array<std::uint64_t, 10>& ports, std::uint64_t* out) {
    *out = winners([&](unsigned i) { return (ports[i / 4] >> (16 * (i % 4))) & 0xffff; });
}
#endif
