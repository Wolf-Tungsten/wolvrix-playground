#pragma once
#include <bit>
#include <bitset>
#include "banked_sram.hpp"

namespace xs_bpu::cmodel {

// MicroTage.scala: two tagged tables augment the four AheadBtb candidates.
// A small write-back queue forwards the latest training counter to prediction.
class MicroTage {
public:
    // Membership in each set means the 2-bit useful counter is at least
    // 1, 2 or 3. Aging moves whole sets of members between levels.
    class Usefulness {
    public:
        bool nonzero(unsigned index) const { return atLeast_[0][index]; }
        unsigned value(unsigned index) const {
            return unsigned(atLeast_[0][index]) + atLeast_[1][index] + atLeast_[2][index];
        }
        void set(unsigned index, unsigned value) {
            for (unsigned level = 0; level < atLeast_.size(); ++level)
                atLeast_[level].set(index, value > level);
        }
        void age(bool shortHistory) {
            atLeast_[0] = atLeast_[1];
            if (shortHistory) atLeast_[1] = atLeast_[2];
            else atLeast_[1].reset();
            atLeast_[2].reset();
        }
    private:
        std::array<std::bitset<512>, 3> atLeast_{};
    };
    struct Entry {
        unsigned tag{}, pos{}, ctr{};
        bool valid{};
        static Entry unpack(unsigned data) {
            return {(data >> 9) & 255, (data >> 4) & 31, (data >> 1) & 7, bool(data & (1u << 17))};
        }
        unsigned pack() const { return (unsigned(valid) << 17) | (tag << 9) | (pos << 4) | (ctr << 1); }
    };
    using Folds = std::array<unsigned, 4>; // (5,4), (5,5), (9,7), (9,8)
    struct Branch {
        unsigned pos{}, table{}, ctr{};
        bool valid{}, baseTaken{}, hit{}, predTaken{};
    };
    struct Training {
        Pc pc{};
        unsigned pos{};
        bool taken{}, conditional{}, valid{};
        std::array<unsigned, 2> index{};
        std::array<Branch, 4> branch{};
        Folds folds{};
    };
    struct Prediction {
        std::array<Entry, 2> entries{};
        std::array<unsigned, 2> index{};
        std::array<unsigned, 4> positionMatch{}, pos{}, table{};
        std::array<bool, 4> taken{}, hit{};
        Folds folds{};
    };
    using Ram = BankedSram<128,1,18,false>;
    struct Input {
        Pc pc{}, nextPc{}, overridePc{};
        Folds normalTags{}, overrideTags{};
        std::array<unsigned, 2> indexFold{}, lowReadBank{};
        std::array<unsigned, 4> aheadPos{};
        Training train;
        std::array<Ram::Test, 8> bist{};
        std::array<unsigned, 8> gate{};
        bool enable{}, fire0{}, fire2{}, override2{}, override3{}, redirect{};
    };

    void advance(bool rising, bool reset, const Input& in);
    const Prediction& prediction() const { return pred_; }
    bool allowMeta() const { return allowMeta_; }
    bool initialized() const { return init_ == 128; }
    unsigned testData(unsigned n) const { return tables_[n / 4].ram[n % 4].testResponse()[0]; }

private:
    struct Shadow { Entry entry; unsigned index{}; bool valid{}, dirty{}; };
    struct TrainingRead {
        Entry entry;
        int slot = -1;
        bool useful{};
    };
    struct Table {
        std::array<Ram, 4> ram{};
        std::array<Shadow, 8> writes{};
        std::array<std::uint8_t, 512> newestSlot{};
        Usefulness useful;
        unsigned enq{}, deq{}, readBank{}, readIndex{};
        int readShadow = -1;
        bool force{}, readSelected{}, readClobbered{};
        int find(unsigned index) const;
        TrainingRead readTrain(unsigned index) const;
        Entry prediction() const;
    };
    struct Update { Entry entry; bool alloc{}, write{}, trainUseful{}, useful{}; };
    std::array<Table, 2> tables_{};
    Prediction pred_, replay_;
    Training t0_, t1_;
    std::array<TrainingRead, 2> trainRead_{}, bypassRead_{};
    unsigned init_ = 128, pressure_{};
    bool allowMeta_{};
    static unsigned tag(Pc pc, unsigned table, const Folds& folds);
    std::array<Update, 2> train(bool& failed) const;
};
} // namespace xs_bpu::cmodel
