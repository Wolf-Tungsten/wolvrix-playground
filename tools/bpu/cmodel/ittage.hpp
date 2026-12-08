#pragma once

#include <bit>
#include "banked_sram.hpp"
#include "mbist.hpp"

namespace xs_bpu::cmodel {

class IndirectTage {
public:
    struct Index { unsigned bank{}, set{}, tag{}; };
    using Lookup = std::array<Index,5>;
    struct History { unsigned index{}, tag{}, shortTag{}; };
    using Folds = std::array<History,5>;
    struct Meta {
        Pc providerTarget{}, altTarget{};
        unsigned provider{}, alt{}, allocate{}, count{}, altCount{}, useful{};
        bool provided{}, hasAlt{}, canAllocate{}, altDiffers{};
    };
    struct Training {
        Pc pc{}, target{};
        Folds folds;
        Meta meta;
        bool valid{}, indirectTaken{}, mispredict{};
    };
    struct Input {
        PipelineFire fire;
        bool enabled{};
        Pc pc{};
        Folds history;
        Training train;
        std::array<Mbist::Port,10> tests{};
        unsigned hold{}, lowTest{}, lowNormal{}, lowReadBanks{};
    };
    void advance(bool rising, bool reset, const Input& in, unsigned allocationMask);
    bool initialized() const { return init_ == 128; }
    const Meta& meta() const { return meta_; }
    Pc target() const { return predicted_; }
    TestWord testData(unsigned n) const { return tables_[n / 2].banks[n % 2].bist; }
    Pc requestPc() const { return s1Pc_; }

private:
    struct Offset { unsigned low{}, region{}; bool fromPc{}; };
    struct Entry {
        unsigned tag{}, count{}, useful{};
        Offset target;
        bool valid{};
        std::uint64_t pack() const;
        static Entry unpack(std::uint64_t data);
    };
    struct Write {
        unsigned set{};
        std::uint64_t data{}, mask{};
        unsigned key() const { return 0; }
        bool operator==(const Write&) const = default;
    };
    struct Bank {
        std::array<TestWord,128> memory{};
        TestWord data{}, held{}, bist{};
        ShadowWrites<Write> writes;
        bool readLast{}, bistLast{};
        TestWord response() const { return readLast ? data : held; }
        void advance(unsigned table, unsigned init, bool reset, bool read, unsigned set, const Write* incoming,
                     const Mbist::Port& test, bool hold, bool gate);
    };
    struct Table {
        std::array<Bank,2> banks{};
        Index last{};
        bool hasBank{}, valid{}, resetUseful{}, powered{};
        unsigned sweep{};
    };
    struct Update {
        Index addr;
        Entry entry;
        std::uint64_t mask{};
        bool valid{}, clear{};
    };
    std::array<Table,5> tables_{};
    std::array<Update,5> updates_{};
    Training train_;
    std::array<Pc,16> regions_{};
    unsigned regionMask_{}, pressure_{}, init_ = 128;
    TreePlru<16> replacement_;
    Pc s1Pc_{}, s2Pc_{}, predicted_{};
    Meta meta_;
    static Index index(Pc pc, unsigned t, History h);
    Pc fullTarget(Offset off) const;
    void predict(unsigned allocationMask);
    std::array<Update,5> train();
};

} // namespace xs_bpu::cmodel
