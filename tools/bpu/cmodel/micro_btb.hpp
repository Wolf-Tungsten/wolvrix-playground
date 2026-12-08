#pragma once

#include "prediction.hpp"
#include <algorithm>
#include <bit>

namespace xs_bpu::cmodel {

// MicroBtb.scala. S0 remembers a way; S1 reads that way after the write edge.
// The fast training request has one cycle of latency before modifying the CAM.
class MicroBtb {
public:
    struct Training {
        Pc pc{};
        Prediction branch{};
        bool valid{};
    };

    Prediction prediction() const {
        const auto branch = readWay_ < ways ? table_[readWay_].branch : Prediction{};
        return {(readPc_ & ~targetMask) | branch.target, branch.position, branch.type,
                branch.ras, readWay_ < ways && !readWasEvicted_};
    }

    void advance(bool rising, bool reset, bool enable, const PipelineFire& fire, Pc startPc,
                 const Training& fast, const Training& resolved) {
        unsigned read = ways;
        unsigned write = ways;
        bool allocate = false;
        if (rising) {
            if (enable && fire.s0) read = find(startPc);
            if (pending_.valid) {
                write = find(pending_.pc);
                if (write == ways) {
                    write = victim();
                    allocate = pending_.branch.taken;
                }
            }
            if (enable && fire.s1 && prediction().taken) replacement_.touch(readWay_);
            if (enable && fire.s0) {
                readPc_ = startPc;
                readWay_ = read;
                readWasEvicted_ = allocate && write == read;
            }
            if (pending_.valid) {
                if (table_[write].useful && table_[write].tag == tag(pending_.pc)) {
                    auto& entry = table_[write];
                    const auto& old = entry.branch;
                    const auto& branch = pending_.branch;
                    const bool match = branch.taken && old.target == (branch.target & targetMask)
                        && old.position == branch.position && old.type == branch.type && old.ras == branch.ras;
                    entry.useful = match ? std::min(3u, entry.useful + 1) : entry.useful - 1;
                    if (!entry.useful) {
                        buckets_[bucket(entry.tag)] &= ~(std::uint32_t{1} << write);
                        validWays_ &= ~(std::uint32_t{1} << write);
                    }
                } else if (allocate) {
                    auto branch = pending_.branch;
                    branch.target &= targetMask;
                    const auto bit = std::uint32_t{1} << write;
                    if (validWays_ & bit) {
                        buckets_[bucket(table_[write].tag)] &= ~bit;
                    }
                    const auto key = tag(pending_.pc);
                    table_[write] = {key, branch, 3};
                    buckets_[bucket(key)] |= bit;
                    validWays_ |= bit;
                }
                replacement_.touch(write);
            }
            pending_ = resolved.valid ? resolved : fast;
            pending_.valid &= enable;
        }
        if (reset) {
            table_ = {};
            buckets_ = {};
            validWays_ = 0;
            replacement_ = {};
            pending_.valid = false;
        }
    }

private:
    static constexpr unsigned ways = 32;
    static constexpr Pc targetMask = (Pc{1} << 22) - 1;
    struct Entry {
        Pc tag{};
        Prediction branch{};
        unsigned useful{};
    };
    std::array<Entry, ways> table_{};
    std::array<std::uint32_t, 64> buckets_{};
    std::uint32_t validWays_{};
    TreePlru<ways> replacement_;
    Training pending_;
    Pc readPc_{};
    unsigned readWay_ = ways;
    bool readWasEvicted_{};

    static Pc tag(Pc pc) { return pc & targetMask; }
    static unsigned bucket(Pc tag) { return unsigned(tag ^ (tag >> 6) ^ (tag >> 12)) & 63; }

    unsigned find(Pc pc) const {
        const Pc key = tag(pc);
        for (auto candidates = buckets_[bucket(key)]; candidates; candidates &= candidates - 1) {
            const unsigned way = std::countr_zero(candidates);
            if (table_[way].tag == key) {
                return way;
            }
        }
        return ways;
    }
    unsigned victim() const {
        return validWays_ == UINT32_MAX ? replacement_.victim() : unsigned(std::countr_zero(~validWays_));
    }

};

} // namespace xs_bpu::cmodel
