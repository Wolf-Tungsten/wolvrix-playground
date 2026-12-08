#pragma once
#include "prediction.hpp"
#include <bit>

namespace xs_bpu::cmodel {

// Only the last two resolved histories can reach S0. A reservation for an
// unresolved block reads as an empty history unless S3 forwards its result.
class CommonHistory {
public:
    struct Entry {
        unsigned ghr{}, backward{};
        bool valid{};
        unsigned pack() const { return (unsigned(valid) << 24) | (backward << 16) | ghr; }
    };
    struct Stage {
        Pc pc{};
        Prediction prediction{};
        bool override{};
    };
    struct Redirect {
        Entry meta;
        Pc pc{}, target{};
        std::array<unsigned, 10> positions{};
        unsigned hitMask{}, imli{};
        bool valid{}, taken{}, conditional{};
    };
    struct Input {
        PipelineFire fire;
        Stage s2, s3;
        Redirect redirect;
        std::array<unsigned, 10> positions{};
        std::array<Pc, 10> targets{};
        unsigned condHits{}, firstTaken{};
        bool s1ImliTaken{};
    };
    struct View {
        Entry history;
        unsigned imli{};
    };
    View lookup(const Input& input) const;
    void advance(bool rising, bool reset, const Input& input);
    Entry stage(unsigned n) const { return stages_[n]; }
    unsigned imli(unsigned n) const { return loops_[n]; }
    unsigned hitMask() const { return hitMask_; }
private:
    std::array<Entry, 2> recent_{};
    Entry atDepth(int depth) const { return depth > 0 ? recent_[depth - 1] : Entry{}; }
    std::array<Entry, 4> stages_{};
    std::array<unsigned, 4> loops_{};
    // Depth zero is the block S3 will resolve next. A negative prediction
    // depth denotes a reserved block after it. Recovery depth is in [0, 2].
    int reservations_{}, predictionDepth_{}, recoveryDepth_{};
    unsigned hitMask_{}, count_{};
    std::array<unsigned, 10> older_{};
    std::array<bool, 10> backward_{};
    Entry history_{}, redirected_{};
    bool redirectLast_{};
    static Entry updated(Entry old, unsigned older, bool conditionalTaken, bool backward, bool valid);
    Entry resolve(const Input& in) const;
};

} // namespace xs_bpu::cmodel
