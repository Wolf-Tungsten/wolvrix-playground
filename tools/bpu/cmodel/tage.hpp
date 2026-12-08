#pragma once

#include "prediction.hpp"
#include <bit>

namespace xs_bpu::cmodel {

class Tage {
public:
    static constexpr unsigned tables = 8, banks = 4, ways = 2;
    struct Index { unsigned bank{}, set{}, tag{}; };
    using Lookup = std::array<Index, tables>;
    static Index index(Pc pc, unsigned setFold, unsigned tagFold, unsigned shorterTagFold) {
        const unsigned row = (unsigned(pc) ^ setFold) & 2047;
        return {row & 3, row >> 2, unsigned((pc >> 11) ^ tagFold ^ (shorterTagFold << 1)) & 8191};
    }
    struct Provider {
        unsigned table{}, way{}, counter{}, useful{};
        bool hit{};
    };
    struct Result {
        Provider provider, alternate;
        bool fastTaken{};
    };
    struct Resolved {
        unsigned position{}, base{};
        Provider provider, alternate;
        bool conditionalHit{}, taken{}, mispredicted{}, useProvider{};
    };
    struct Training {
        Lookup lookup;
        std::array<Resolved, 8> branches{};
        bool valid{}, readTables{};
    };
    struct Bist {
        unsigned address{}, data{}, mask{};
        bool access{}, read{}, write{}, selected{}, hold{};
    };
    struct Gate { bool test{}, normal{}; };
    using TestPorts = std::array<Bist, tables * 16>;
    struct Low {
        std::array<Gate, tables * 16> gate;
        std::array<unsigned, tables> readMask{};
        bool testMode{};
    };

    void advance(bool rising, bool reset, bool enabled, PipelineFire fire, const Lookup& prediction,
                 const std::array<unsigned, 10>& positions, const Training& training,
                 const TestPorts& test, const Low& low, unsigned allocationMask);
    const Result& result(unsigned slot) const { return results_[slot]; }
    unsigned altSelectorMask() const;
    unsigned testRead(unsigned port) const;
    bool initialized() const { return initRow_ >= 512; }
    static bool needRead(const Resolved& branch);
    static bool weak(unsigned ctr) { return ctr == 3 || ctr == 4; }

private:
    struct Entry {
        unsigned tag{}, counter{}, useful{};
        bool valid{};
    };
    using Set = std::array<Entry, ways>;
    using Responses = std::array<Set, tables>;
    struct Write {
        unsigned tag{}, counter{}, useful{};
        bool entry{}, usefulness{}, taken{};
    };
    using Writes = std::array<std::array<Write, ways>, tables>;
    struct Change {
        Lookup lookup;
        Writes writes;
        std::array<int, 16> selectorDelta{};
        unsigned allocateTables{}, position{};
        std::array<unsigned, tables> availableWays{};
        bool allocate{}, taken{}, valid{};
    };
    struct Pending {
        unsigned set{}, tag{}, counter{};
    };
    class EntryWrites {
        struct Shadows {
            std::array<Pending, 4> slots{};
            unsigned valid{}, dirty{};
            TreePlru<4> plru;
        };
        std::array<Shadows, ways> shadows_{};
    public:
        const Pending* first(unsigned way) const;
        void update(bool drain, unsigned set, const std::array<Write, ways>& request);
    };
    struct UsefulWrite { unsigned set{}, value{}; };
    class UsefulWrites {
        std::array<UsefulWrite, 4> fifo_{};
        unsigned head_{}, count_{};
    public:
        bool empty() const { return count_ == 0; }
        UsefulWrite first() const { return fifo_[head_]; }
        void advance(bool push, UsefulWrite input, bool ready);
    };
    template<unsigned Sets, unsigned LaneBits, unsigned Lanes>
    struct Memory {
        std::array<std::uint32_t, Sets> rows{};
        unsigned data{}, bistData{};
        bool readLast{};
        void access(bool gate, bool reset, unsigned init, bool read, unsigned readSet,
                    unsigned writeMask, unsigned writeSet, unsigned writeData, const Bist& test);
    };
    struct Bank {
        std::array<Memory<512,17,1>, ways> entries{};
        std::array<Memory<64,2,8>, ways> useful{};
        EntryWrites entryWrites;
        std::array<UsefulWrites, ways> usefulWrites{};
        unsigned clearSet{}, usefulLane{};
        bool clearing{}, active{};
        Set response(bool duringClear) const;
        void advance(unsigned init, bool reset, bool clear, bool read, unsigned set, unsigned writeSet,
                     const std::array<Write, ways>& request, unsigned port,
                     const TestPorts& bist, const Low& low);
    };

    std::array<std::array<Bank, banks>, tables> tables_{};
    unsigned initRow_ = 512, aging_{};
    bool clearing_{};
    std::array<unsigned, 16> useAlt_{};
    Lookup s1Lookup_{};
    Responses s1Rows_{}, t2Rows_{};
    std::array<unsigned, tables> trainReadBank_{};
    std::array<bool, tables> trainReadSelected_{}, trainReadDuringClear_{};
    std::array<Result, 10> results_{};
    Training t1_{}, t2_{};
    std::array<Change,3> scheduled_{};
    unsigned dueSlot_{};
    Writes delayedWrites_{};
    Lookup delayedLookup_{};

    static Result match(unsigned position, const Responses& rows, const Lookup& lookup, bool prediction);
    static std::array<Result,10> matchPositions(const std::array<unsigned,10>& positions,
                                                const Responses& rows, const Lookup& lookup);
    Change train(const Training& request, const Responses* rows) const;
    void resetControl();
};

} // namespace xs_bpu::cmodel
