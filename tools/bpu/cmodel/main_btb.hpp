#pragma once
#include <bit>
#include "banked_sram.hpp"

namespace xs_bpu::cmodel {

class MainBtb {
public:
    struct Entry {
        unsigned tag{}, type{}, ras{}, position{}, carry{}, target{};
        bool valid() const { return type != 0; }
        std::uint64_t pack() const;
        static Entry unpack(std::uint64_t word);
        static Entry make(Pc pc, const xs_bpu::cmodel::Prediction& branch);
        Pc fullTarget(Pc pc) const;
    };
    struct Result {
        xs_bpu::cmodel::Prediction branch;
        unsigned count{};
        bool hit{}, rawHit{};
    };
    // Counter training consumes sets of positions. Only the mispredicted
    // branch carries a target and attributes into the two align banks.
    struct Outcomes {
        Branch miss;
        std::uint32_t conditional{}, conditionalTaken{}, anyTaken{};
        void record(const Branch& branch);
    };
    struct Training {
        bool valid{};
        std::array<Pc, 2> pc{};
        Outcomes outcomes;
        std::array<Result, 10> meta{};
    };
    struct Test {
        std::uint64_t data{};
        unsigned address{}, mask{}, gate{};
        bool access{}, read{}, write{}, selected{}, hold{};
    };
    struct Input {
        PipelineFire fire;
        Pc pc{};
        Training train;
        std::array<bool, 2> victimTaken{};
        std::array<unsigned, 2> lowRead{};
        std::array<Test, 40> bist{};
        bool enable{};
    };
    void advance(bool rising, bool reset, const Input& in);
    std::array<Result, 10> results() const;
    std::array<unsigned, 10> positions() const;
    bool initialized() const { return init_ == 256; }
    std::uint64_t testData(unsigned port) const;

private:
    struct EntryWrite { unsigned set{}; Entry entry; bool direct{}, valid{}; };
    struct Counts { unsigned set{}, mask{}; std::array<unsigned,4> value{}; };
    struct Snapshot { unsigned set{}, bank{}; Entry evicted, incoming; };
    enum class Eviction { Idle, Read, Send, Store };
    using EntryRam = BankedSram<256,1,46,true>;
    using CounterRam = BankedSram<256,4,2,true>;
    struct Bank {
        struct ShadowRow {
            std::array<EntryWrite,4> entries{};
            unsigned valid{}, dirty{};
            TreePlru<4> plru;
        };
        std::array<ShadowRow,4> pending{};
        std::array<EntryWrite,4> incoming{};
        std::array<EntryRam,4> ram{};
        CounterRam counters;
        std::array<Counts,4> fifo{};
        unsigned head{}, count{}, lastWay{};
        std::array<Eviction,4> phase{};
        std::array<Snapshot,4> snapshot{};
        int grant() const;
        void buffer(const std::array<bool,4>& drain);
        void advance(unsigned align, unsigned bank, const Input& in, unsigned init, bool reset, bool read,
                     unsigned readSet, int grant, const std::array<EntryWrite,4>& write, const Counts& counts);
        void reset();
    };
    struct Victim { unsigned set{}, bank{}, count{}; Entry entry; };
    struct Align {
        std::array<Bank,4> banks{};
        std::array<Victim,16> victims{};
        TreePlru<16> plru;
        // Four-way true LRU: least recent way in the low two bits.
        std::array<unsigned char,256> lru{};
        unsigned lastBank{}, trainVictim{}, s1Bank{}, s2Bank{}, s2Victim = 16, s3Victim = 16;
        unsigned s2DuplicateWay = 4;
        unsigned s2VictimFlush{};
        std::array<Result,5> result{};
        Pc s1Pc{}, s2Pc{};
        bool s1Valid{}, s1Cross{}, s1High{}, s2BankValid{};
        static unsigned lruVictim(unsigned char state);
        static unsigned char lruTouch(unsigned char state, unsigned way);
        std::array<Result,5> lookup(unsigned& victimHitMask, unsigned& chosen) const;
        void advance(unsigned which, const Input& in, const Training& old, unsigned init, bool reset);
        void reset();
    };
    std::array<Align,2> align_{};
    Training train_;
    unsigned init_ = 256;
};

} // namespace xs_bpu::cmodel
