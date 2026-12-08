#include "statistical_corrector.hpp"
#include <algorithm>
#include <cstdlib>

namespace xs_bpu::cmodel {
namespace {
unsigned fold7(unsigned value) { return (value ^ (value >> 7) ^ (value >> 14)) & 127; }
bool usesHistory(unsigned table) {
    return table >= StatisticalCorrector::Global0 && table <= StatisticalCorrector::Backward1;
}
}

StatisticalCorrector::Indices StatisticalCorrector::Context::indices() const {
    Indices result{std::uint8_t(path8), std::uint8_t(path16), std::uint8_t(fold7(global & 255)),
                   std::uint8_t(fold7(global)), std::uint8_t(backward & 15),
                   std::uint8_t(fold7(backward)), std::uint8_t(fold7(imli)), 0};
    for (auto& idx : result) idx ^= (pc >> 4) & 127;
    return result;
}

void StatisticalCorrector::Training::resolve(unsigned position, bool actual, const Meta& old) {
    if (!old.tageValid || (old.used && old.predicted == actual && old.predicted == old.tageTaken)) return;
    needsRead = true;
    if (old.predicted == actual && old.confident) return;
    const auto slot = way(position);
    const int change = actual ? 1 : -1;
    delta[slot] += change;
    biasDelta[4 * slot + old.bias] += change;
    thresholdDelta[slot] += old.predicted == actual ? -1 : 1;
}

bool StatisticalCorrector::Reads::active(unsigned table, unsigned bank, bool training) const {
    if (training) return train && bank == trainBank && (trainHistory || !usesHistory(table));
    return predict && bank == predictBank && (predictHistory || !usesHistory(table));
}

void StatisticalCorrector::WriteBuffer::advance(bool drain, const Write& request) {
    const unsigned oldDirty = dirty_;
    if (drain && dirty_) dirty_ &= dirty_ - 1;
    if (!request.mask) return;
    for (unsigned slots = valid_; slots; slots &= slots - 1) {
        const unsigned i = std::countr_zero(slots);
        auto& shadow = shadow_[i];
        if (shadow.set != request.set) continue;
        bool changed = (shadow.mask & request.mask) != request.mask;
        shadow.mask |= request.mask;
        for (unsigned mask = request.mask; mask; mask &= mask - 1) {
            const auto w = std::countr_zero(mask);
            changed |= shadow.data[w] != request.data[w];
            shadow.data[w] = request.data[w];
        }
        if (changed || (oldDirty & (1u << i))) dirty_ |= 1u << i;
        return;
    }
    const unsigned i = oldDirty == 15 ? plru_.victim() : std::countr_zero(~oldDirty);
    shadow_[i] = request;
    dirty_ |= 1u << i;
    valid_ |= 1u << i;
    plru_.touch(i);
}

void StatisticalCorrector::Bank::access(std::int8_t* storage, bool gate, bool reset, unsigned resetRow, bool read, unsigned set,
                                        unsigned ways, const TestPort& test, const Write& newWrite) {
    if (readLast) testData = readData;
    const auto* queued = writes.pending();
    const bool init = resetRow < 128;
    const bool write = test.ack ? test.write : (init || (queued && !read));
    const bool readEnable = test.ack ? test.read : (!init && read);
    readLast = !reset && readEnable;
    if (gate) {
        const bool writeEnabled = write && !test.hold;
        const unsigned index = test.ack ? test.address : writeEnabled ? (init ? resetRow : queued->set) : set;
        auto* row = storage + index * ways;
        const auto copyRow = [&] { std::copy_n(row, ways, readData.begin()); };
        if (writeEnabled) {
            const auto mask = test.ack ? (test.selected ? test.mask : 0)
                                       : init ? (UINT32_MAX >> (32 - ways)) : queued->mask;
            if (mask) {
                for (unsigned bits = mask; bits; bits &= bits - 1) {
                    const auto w = std::countr_zero(bits);
                    row[w] = test.ack ? test.data[w] : init ? 0 : queued->data[w];
                }
                readData = {};
            } else {
                // A zero write mask is a read at the underlying single-port memory.
                copyRow();
            }
        } else {
            if (readEnable) {
                copyRow();
            } else {
                readData = {};
            }
        }
    }
    if (reset) writes = {};
    else writes.advance(!init && !read, newWrite);
}

void StatisticalCorrector::sumCounters() {
    for (unsigned w = 0; w < 8; ++w) {
        const auto contribution = [&](Table t) { return 2 * int(s1Rows_[t][w]) + 1; };
        s2Sums_.contributions[0][w] = contribution(Path0) + contribution(Path1);
        s2Sums_.contributions[1][w] = s1History_ ? contribution(Global0) + contribution(Global1) : 2;
        s2Sums_.contributions[2][w] = s1History_ ? contribution(Backward0) + contribution(Backward1) : 2;
        s2Sums_.contributions[3][w] = contribution(Imli);
    }
    for (unsigned i = 0; i < 32; ++i) s2Sums_.bias[i] = 2 * int(s1Rows_[Bias][i]) + 1;
}

StatisticalCorrector::Meta StatisticalCorrector::predict(const Candidate& c, bool enable) const {
    Meta m{};
    const unsigned w = way(c.position);
    m.tageCounter = c.tageCounter;
    m.tageValid = c.tageValid;
    m.tageTaken = c.tageCounter >= 4;
    const bool weak = c.tageCounter == 3 || c.tageCounter == 4;
    m.bias = c.tageValid ? 2 * unsigned(weak) + unsigned(m.tageTaken) : 0;
    const int bias = s2Sums_.bias[4*w + m.bias];
    int sum = bias;
    for (const auto& contributions : s2Sums_.contributions) sum += contributions[w];
    const unsigned shift = weak ? 6 : (c.tageCounter == 0 || c.tageCounter == 7) ? 4 : 5;
    const bool valid = c.conditionalHit && c.tageValid;
    m.predicted = sum >= 0;
    m.confident = !valid || unsigned(std::abs(sum)) > (thresholds_[w] >> shift);
    m.used = enable && valid && m.confident;
    for (unsigned g = 0; g < 4; ++g) m.componentTaken[g] = s2Sums_.contributions[g][w] >= 0;
    m.componentTaken[4] = s2Sums_.bias[4 * w + m.bias] >= 0;
    return m;
}

void StatisticalCorrector::advance(bool rising, bool reset, PipelineFire fire, bool enable,
                                   const Context& lookup, const Training& training, bool trainFire,
                                   const std::array<Meta, 10>& decisions, const TestPorts& test,
                                   std::uint32_t lowGates) {
    if (rising) {
        if (fire.s2 && enable) {
            meta_ = decisions;
            metaIndices_ = s2Indices_;
        }
        if (fire.s1 && enable) {
            sumCounters();
            s2Indices_ = s1Indices_;
        }
        std::array<Write, TableCount> updates{};
        const auto t1Sets = t1_.context.indices();
        const unsigned t1Bank = t1_.context.pc & 1;
        if (t1_.needsRead) {
            for (unsigned w = 0; w < 8; ++w) {
                const int next = int(thresholds_[w]) + t1_.thresholdDelta[w];
                if (next >= 832 && next <= 8064) thresholds_[w] = next;
            }
            for (unsigned t = 0; t < TableCount; ++t) {
                if (!t1_.context.validHistory && usesHistory(t)) continue;
                auto& update = updates[t];
                update.set = t1Sets[t];
                const Row& old = banks_[2 * t + t1Bank].readData;
                const unsigned ways = t == Bias ? 32 : 8;
                update.data = old;
                for (unsigned w = 0; w < ways; ++w) {
                    int delta = t == Bias ? t1_.biasDelta[w] : t1_.delta[w];
                    update.data[w] = std::clamp(old[w] + delta, -32, 31);
                    if (old[w] != update.data[w]) update.mask |= std::uint32_t{1} << w;
                }
            }
        }
        const auto sets = lookup.indices();
        const auto trainSets = training.context.indices();
        Reads reads{unsigned(lookup.pc & 1), unsigned(training.context.pc & 1),
                    fire.s0 && enable, trainFire && enable && training.needsRead,
                    lookup.validHistory, training.context.validHistory};
        for (unsigned t = 0; t < TableCount; ++t) {
            // DataHoldBypass forwards this cycle's SRAM response and saves it
            // on the following edge. An intervening asynchronous reset drops
            // the bypass select immediately, exposing the older saved row.
            const unsigned tableBit = 1u << t;
            if (bypassRows_ & tableBit) heldRows_[t] = s1Rows_[t];
            bypassRows_ &= ~tableBit;
            for (unsigned b = 0; b < 2; ++b) {
                auto& bank = banks_[2 * t + b];
                const auto bit = std::uint32_t{1} << (2 * t + b);
                const bool gate = (lowGates & bit) || ((lowGates & (bit << 16)) &&
                    (resetRow_ < 128 || bank.writes.pending()));
                const bool pred = reads.active(t, b, false), train = reads.active(t, b, true);
                const unsigned bankIndex = 2*t + b;
                // Only the bias banks expose 32 lanes. General SC banks expose eight.
                const unsigned offset = t == Bias ? regularBanks * 8 + b * 32 : bankIndex * 8;
                bank.access(counters_.data() + rowsPerBank * offset, gate, reset, resetRow_,
                            pred || train, pred ? sets[t] : trainSets[t],
                            t == Bias ? 32 : 8, test[2 * t + b], b == t2Bank_ ? t2Writes_[t] : Write{});
                if (pred) {
                    s1Rows_[t] = bank.readData;
                    bypassRows_ |= tableBit;
                }
            }
        }
        if (reads.predict) {
            s1Indices_ = sets;
            s1History_ = lookup.validHistory;
        }
        t2Writes_ = updates;
        t2Bank_ = t1Bank;
        t1_ = training;
        t1_.needsRead = reads.train && !reset;
        if (resetRow_ < 128) ++resetRow_;
    }
    if (reset) {
        s1Rows_ = heldRows_;
        bypassRows_ = 0;
        resetRow_ = 0;
        thresholds_.fill(1130);
        t1_.needsRead = false;
        t2Writes_ = {};
        for (auto& bank : banks_) {
            bank.readLast = false;
            bank.writes = {};
        }
    }
}
} // namespace xs_bpu::cmodel
