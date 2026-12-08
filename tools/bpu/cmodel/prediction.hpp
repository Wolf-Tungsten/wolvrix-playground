#pragma once

#include <array>
#include <cstdint>

namespace xs_bpu::cmodel {

// PrunedAddr.addr on the BPU boundary counts halfwords. The guard bit is
// retained until the result is sent to a predictor that takes an unguarded PC.
using Pc = std::uint64_t;
inline constexpr Pc pcMask = (Pc{1} << 50) - 1;
inline constexpr Pc aligned(Pc pc) { return pc & ~Pc{15}; }
inline constexpr Pc cfiPc(Pc pc, unsigned position) { return (aligned(pc) + position) & pcMask; }

enum class BranchType : std::uint8_t { None, Conditional, Direct, Indirect };
enum class RasAction : std::uint8_t { None, Pop, Push, PopAndPush };

struct Prediction {
    Pc target{};
    unsigned position{};
    BranchType type{};
    RasAction ras{};
    bool taken{};
};

inline Prediction fallThrough(Pc pc) {
    Pc start = aligned(pc);
    Pc next = (start + 32) & pcMask;
    if ((next ^ start) & (Pc{1} << 11)) {
        next &= ~Pc{2047};
    }
    return {next, unsigned((next - start - 1) & 31)};
}

struct Branch : Prediction {
    bool valid{};
    bool mispredict{};
};

struct PipelineFire {
    bool s0{}, s1{}, s2{}, s3{};
};

template<unsigned Ways>
class TreePlru {
    static_assert(Ways >= 2 && Ways <= 64 && (Ways & (Ways - 1)) == 0);
    // Heap indices: root 1, leaves [Ways, 2*Ways). Each node names its older child.
    std::uint64_t older_{};
public:
    unsigned victim() const {
        unsigned node = 1;
        while (node < Ways) {
            node = node * 2 + ((older_ >> node) & 1);
        }
        return node - Ways;
    }

    void touch(unsigned way) {
        for (unsigned node = Ways + way; node > 1; node /= 2) {
            const auto bit = std::uint64_t{1} << (node / 2);
            if (node & 1) older_ &= ~bit;
            else older_ |= bit;
        }
    }
};

} // namespace xs_bpu::cmodel
