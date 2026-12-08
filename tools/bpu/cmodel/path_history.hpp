#pragma once

#include "prediction.hpp"

namespace xs_bpu::cmodel {

// Phr.scala. Pointer.value ranges over 532 halfword-history bits. The upper
// flag is checkpoint metadata. A taken branch inserts two bits and XORs the
// remaining thirteen hash bits into the low end of the speculative history.
class PathHistory {
public:
    struct Geometry { unsigned length, width; };
    static constexpr std::array<Geometry, 33> geometry{{
        {4,4}, {5,4}, {5,5}, {8,7}, {8,8}, {9,7}, {9,8}, {9,9}, {13,8}, {13,9},
        {16,7}, {16,8}, {16,9}, {17,11}, {17,12}, {17,13}, {29,11}, {29,12}, {29,13},
        {32,8}, {32,9}, {56,11}, {56,12}, {56,13}, {109,11}, {109,12}, {109,13},
        {211,11}, {211,12}, {211,13}, {397,11}, {397,12}, {397,13}
    }};
    using Folds = std::array<std::uint16_t, geometry.size()>;
    struct Checkpoint { unsigned ptr{}, low{}; };
    struct Update {
        Checkpoint before;
        Pc cfi{}, target{};
        bool taken{};
    };
    enum Source { Hold, S1, S2, S3, Redirect };
    struct Request {
        Source source{};
        Update branch;
    };
    struct Lookup {
        Folds next{}, previous{};
        Checkpoint checkpoint{};
        unsigned newBits{};
    };
    Checkpoint checkpoint() const;
    const Folds& stage(unsigned n) const { return stageFolds_[n]; }
    Folds recover(Checkpoint checkpoint) const;
    Folds shifted(unsigned stage) const;
    Lookup lookup(Request request) const;
    void advance(bool reset, bool stall, PipelineFire fire, const Request& request, const Lookup& result);
    const auto& ring() const { return ring_; }

private:
    static constexpr unsigned size = 532;
    // Two contiguous copies permit an unaligned read across the wrap point.
    std::array<std::uint64_t, 18> ring_{};
    Folds stageFolds_[4]{};
    using Oldest = std::array<std::uint8_t, geometry.size()>;
    Oldest s3Oldest_{};
    Checkpoint s2Checkpoint_{};
    unsigned ptr_{}, s1Ptr_{}, pendingBits_{}, pendingWidth_{};

    struct Window {
        unsigned start, lowBits, lowWidth;
    };
    Window current() const;
    Window window(Checkpoint cp) const { return {(cp.ptr + 1) & 1023u, cp.low, 13}; }
    unsigned bits(Window window, unsigned index, unsigned width) const;
    Oldest oldest(Window window) const;
    Folds fold(Window window) const;
    static void shift(Folds& folded, const Oldest& oldest, unsigned pathHash);
    void write(unsigned ptr, unsigned width, unsigned bits);
};

} // namespace xs_bpu::cmodel
