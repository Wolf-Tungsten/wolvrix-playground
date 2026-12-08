#pragma once
#include <bit>
#include "banked_sram.hpp"

namespace xs_bpu::cmodel {

// AheadBtb.scala. A lookup indexed by block N supplies four tagged candidates
// for block N+1. Overrides re-match the saved candidates using the new PC.
class AheadBtb {
public:
    struct Line {
        unsigned tag{}, pos{}, type{}, ras{}, target{};
        bool valid{};
        bool operator==(const Line&) const = default;
        static Line unpack(std::uint64_t data);
        std::uint64_t pack() const;
    };
    struct State {
        Pc pc{};
        std::array<Line, 4> lines{};
        std::array<unsigned, 4> counters{};
        unsigned set{}, bank{}, bankMask{}, hits{};
        void rematch(Pc newPc);
    };
    struct Train {
        Pc pc{};
        Prediction final;
        State predicted;
        bool valid{};
    };
    using Ram = BankedSram<64,2,56,true>;
    struct Test {
        Ram::Test bus{};
        bool forceClock{}, normalClock{};
    };
    struct Input {
        PipelineFire fire;
        Pc pc{}, next{}, overridePc{};
        unsigned history{}, lowReadMask{};
        bool enabled{}, redirect{}, override2{}, override3{};
        Train train;
        std::array<Test, 8> tests{};
    };
    void advance(bool rising, bool reset, const Input& in);
    const State& prediction() const { return s2_; }
    bool valid() const { return s2Valid_; }
    const State& replay() const { return replay_; }
    std::array<unsigned, 4> readPositions() const;
    const auto& testResponse(unsigned port) const { return ram_[port].testResponse(); }
    bool initialized() const { return init_ == 64; }
private:
    struct Write {
        unsigned set{}, way{};
        Line line;
        bool resetCounter{};
        unsigned key() const { return line.tag; }
        bool operator==(const Write&) const = default;
    };
    struct TrainingWrite {
        std::array<unsigned, 4> victim{};
        Line line;
        unsigned set{}, bankMask{}, hits{};
        bool valid{}, allocate{}, correct{}, taken{};
    };
    std::array<Ram, 8> ram_{};
    std::array<ShadowWrites<Write>, 4> writes_{};
    std::array<std::array<std::array<unsigned, 4>, 64>, 4> counters_{};
    std::array<std::array<TreePlru<4>, 64>, 4> replacement_{};
    unsigned init_ = 64, s1Set_{}, s1Bank_{}, s1Mask_{}, cleanBanks_{};
    bool s1Valid_{}, s2Valid_{}, replayValid_{};
    State s2_, replay_;
    Train t1_;
    TrainingWrite t2_;
    Write clean_;
    State readState() const;
};
} // namespace xs_bpu::cmodel
