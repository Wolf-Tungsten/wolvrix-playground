#pragma once

#include "prediction.hpp"
#include <bit>
#include <cstdint>

namespace xs_bpu::cmodel {

// Sc.scala, ScTable.scala. Counter slots 0..7 are selected by a folded CFI
// position. The bias table further distinguishes four TAGE direction/confidence cases.
class StatisticalCorrector {
public:
    enum Table { Path0, Path1, Global0, Global1, Backward0, Backward1, Imli, Bias, TableCount };
    using Row = std::array<std::int8_t, 32>;
    using Indices = std::array<std::uint8_t, TableCount>;
    struct Context {
        Pc pc{};
        unsigned path8{}, path16{}, global{}, backward{}, imli{};
        bool validHistory{};
        Indices indices() const;
    };
    struct Candidate {
        unsigned position{}, tageCounter{};
        bool conditionalHit{}, tageValid{};
    };
    struct Meta {
        unsigned bias{}, tageCounter{};
        bool predicted{}, tageTaken{}, tageValid{}, used{}, confident{};
        std::array<bool, 5> componentTaken{};
    };
    struct Training {
        Context context;
        std::array<int, 8> delta{}, thresholdDelta{};
        std::array<int, 32> biasDelta{};
        bool needsRead{};
        void resolve(unsigned position, bool actual, const Meta& old);
    };
    struct TestPort {
        Row data{};
        unsigned mask{}, address{};
        bool ack{}, read{}, write{}, selected{}, hold{}, clockTest{};
    };
    using TestPorts = std::array<TestPort, TableCount * 2>;
    struct Reads {
        unsigned predictBank{}, trainBank{};
        bool predict{}, train{}, predictHistory{}, trainHistory{};
        bool active(unsigned table, unsigned bank, bool training) const;
    };
    void advance(bool rising, bool reset, PipelineFire fire, bool enable, const Context& lookup,
                 const Training& training, bool trainFire, const std::array<Meta, 10>& decisions,
                 const TestPorts& test, std::uint32_t lowGates);
    const Row& testRead(unsigned port) const { return banks_[port].testData; }
    bool initialized() const { return resetRow_ == 128; }
    const auto& meta() const { return meta_; }
    const auto& indices() const { return metaIndices_; }
    Meta predict(const Candidate& candidate, bool enabled) const;

private:
    struct Write {
        Row data{};
        unsigned set{}, mask{};
    };
    class WriteBuffer {
        // Keep clean shadows for coalescing writes to the same set.
        std::array<Write, 4> shadow_{};
        unsigned valid_{}, dirty_{};
        TreePlru<4> plru_;
    public:
        const Write* pending() const {
            return dirty_ ? &shadow_[std::countr_zero(dirty_)] : nullptr;
        }
        void advance(bool drain, const Write& request);
    };
    struct Bank {
        Row readData{}, testData{};
        WriteBuffer writes;
        bool readLast{};
        void access(std::int8_t* storage, bool gate, bool reset, unsigned resetRow, bool read, unsigned set,
                    unsigned ways, const TestPort& test, const Write& newWrite);
    };
    struct LaneSums {
        std::array<int, 32> bias{};
        std::array<std::array<int, 8>, 4> contributions{};
    };
    static constexpr unsigned rowsPerBank = 128;
    static constexpr unsigned regularBanks = 2 * Bias;
    std::array<std::int8_t, rowsPerBank * (regularBanks * 8 + 2 * 32)> counters_{};
    std::array<Bank, TableCount * 2> banks_{};
    std::array<Row, TableCount> s1Rows_{};
    std::array<Row, TableCount> heldRows_{};
    unsigned bypassRows_{};
    Indices s1Indices_{}, s2Indices_{}, metaIndices_{};
    LaneSums s2Sums_;
    std::array<Meta, 10> meta_{};
    std::array<unsigned, 8> thresholds_{};

    Training t1_{};
    std::array<Write, TableCount> t2Writes_{};
    unsigned t2Bank_{}, resetRow_ = 128;
    bool s1History_{};
    static unsigned way(unsigned position) { return (position ^ (position >> 3)) & 7; }
    void sumCounters();
};

} // namespace xs_bpu::cmodel
