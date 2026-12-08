#include "tage.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {

bool Tage::needRead(const Resolved& br) {
    const bool predicted = br.useProvider ? br.provider.counter >= 4
                         : br.alternate.hit ? br.alternate.counter >= 4 : br.base >= 2;
    return br.conditionalHit && (br.mispredicted || predicted != br.taken);
}

Tage::Result Tage::match(unsigned position, const Responses& rows, const Lookup& lookup, bool prediction) {
    Result result{};
    for (unsigned t = 0; t < tables; ++t) {
        const auto tag = lookup[t].tag ^ position;
        for (unsigned w = 0; w < ways; ++w) {
            const auto& e = rows[t][w];
            if (e.valid && e.tag == tag) {
                result.alternate = result.provider;
                result.provider = {t, w, e.counter, e.useful, true};
                break;
            }
        }
    }
    // The prediction priority mux falls through to table zero on a miss.
    // Its masked data is observable in invalid metadata when table zero is
    // the sole provider. Training's explicitly one-hot mux returns zero.
    if (prediction && result.provider.hit && !result.alternate.hit && result.provider.table == 0) {
        result.alternate = result.provider;
        result.alternate.hit = false;
    }
    result.fastTaken = (result.provider.hit ? result.provider.counter : rows[0][1].counter) >= 4;
    return result;
}

std::array<Tage::Result,10> Tage::matchPositions(const std::array<unsigned,10>& positions,
                                                   const Responses& rows, const Lookup& lookup) {
    std::array<unsigned short,32> hitsByPosition{};
    for (unsigned t = 0; t < tables; ++t) {
        for (unsigned w = 0; w < ways; ++w) {
            const auto& e = rows[t][w];
            const unsigned position = e.tag ^ lookup[t].tag;
            if (e.valid && position < hitsByPosition.size())
                hitsByPosition[position] |= 1u << (ways * t + w);
        }
    }
    const auto longest = [&](unsigned bits) -> Provider {
        const unsigned t = (std::bit_width(bits)-1) / ways;
        const unsigned w = std::countr_zero(bits >> (ways * t));
        const auto& e = rows[t][w];
        return {t,w,e.counter,e.useful,true};
    };
    std::array<Result,10> result{};
    for (unsigned i = 0; i < result.size(); ++i) {
        unsigned bits = hitsByPosition[positions[i]];
        auto& r = result[i];
        if (bits) {
            r.provider = longest(bits);
            bits &= ~(3u << (ways * r.provider.table));
            if (bits) r.alternate = longest(bits);
            else if (r.provider.table == 0) {
                r.alternate = r.provider;
                r.alternate.hit = false;
            }
        }
        r.fastTaken = (r.provider.hit ? r.provider.counter : rows[0][1].counter) >= 4;
    }
    return result;
}

Tage::Change Tage::train(const Training& train, const Responses* rows) const {
    Change out{};
    if (!train.valid) return out;
    out.valid = true;
    out.lookup = train.lookup;
    unsigned allocateProvider = 0;
    bool allocateHasProvider = false;
    struct Updates { Write provider, alt; bool hasProvider{}; };
    std::array<std::array<Updates, ways>, tables> pending{};
    for (const auto& branch : train.branches) {
        if (!branch.conditionalHit) continue;
        auto result = train.readTables ? match(branch.position, *rows, train.lookup, false)
                                       : Result{branch.provider, branch.alternate};
        auto p = result.provider, a = result.alternate;
        const bool providerTaken = p.counter >= 4;
        const bool altTaken = a.hit ? a.counter >= 4 : branch.base >= 2;
        const bool altConf = a.hit ? !weak(a.counter) : (branch.base == 0 || branch.base == 3);
        const unsigned selector = 2 * (p.hit ? p.table : 0) + unsigned(altConf);
        const bool useP = train.readTables ? p.hit && !(useAlt_[selector] >= 16 && weak(p.counter))
                                           : branch.useProvider;
        const bool pred = useP ? providerTaken : altTaken;
        if (p.hit && weak(p.counter) && providerTaken != altTaken)
            out.selectorDelta[selector] += altTaken == branch.taken ? 1 : -1;
        if (branch.mispredicted && pred != branch.taken && !(p.hit && p.table == tables - 1) &&
            !(p.hit && !useP && providerTaken == branch.taken && weak(p.counter))) {
            out.allocate = true;
            out.position |= branch.position;
            out.taken |= branch.taken;
            if (p.hit) {
                allocateHasProvider = true;
                allocateProvider |= 1u << p.table;
            }
        }
        const int dir = branch.taken ? 1 : -1;
        if (p.hit) {
            const unsigned ctr = std::clamp(int(p.counter) + dir, 0, 7);
            const bool useful = providerTaken == branch.taken && providerTaken != altTaken && p.useful < 3;
            if (p.counter != ctr || useful) {
                auto& pendingWay = pending[p.table][p.way];
                auto& w = pendingWay.provider;
                pendingWay.hasProvider = true;
                w.tag |= train.lookup[p.table].tag ^ branch.position;
                w.entry |= p.counter != ctr;
                w.counter |= ctr;
                w.usefulness |= useful;
                w.useful |= p.useful + unsigned(useful);
                w.taken |= branch.taken;
            }
        }
        if (a.hit && !useP) {
            const unsigned ctr = std::clamp(int(a.counter) + dir, 0, 7);
            if (ctr != a.counter) {
                auto& w = pending[a.table][a.way].alt;
                w.tag |= train.lookup[a.table].tag ^ branch.position;
                w.entry = true;
                w.counter |= ctr;
                w.taken |= branch.taken;
            }
        }
    }
    const unsigned longer = allocateHasProvider ? ~(allocateProvider | (allocateProvider - 1)) : 255;
    for (unsigned t = 0; t < tables; ++t) {
        unsigned invalid = 0, weakUnused = 0, unused = 0;
        for (unsigned w = 0; w < ways; ++w) {
            if (out.allocate) {
                const auto& entry = (*rows)[t][w];
                if (!entry.valid) invalid |= 1u << w;
                if (!entry.useful) {
                    unused |= 1u << w;
                    if (weak(entry.counter)) weakUnused |= 1u << w;
                }
            }
            const auto& update = pending[t][w];
            out.writes[t][w] = update.hasProvider ? update.provider : update.alt;
            out.writes[t][w].entry |= update.alt.entry;
        }
        out.availableWays[t] = invalid ? invalid : weakUnused ? weakUnused : unused;
        if (out.availableWays[t] && ((longer >> t) & 1)) out.allocateTables |= 1u << t;
    }
    return out;
}

unsigned Tage::altSelectorMask() const {
    unsigned mask = 0;
    for (unsigned i = 0; i < useAlt_.size(); ++i)
        mask |= unsigned(useAlt_[i] >= 16) << i;
    return mask;
}

void Tage::resetControl() {
    initRow_ = 0;
    aging_ = 0;
    clearing_ = false;
    t1_.valid = t2_.valid = false;
    for (auto& effect : scheduled_) effect.valid = false;
    dueSlot_ = 0;
    delayedWrites_ = {};
    useAlt_.fill(16);
    for (auto& table : tables_) {
        for (auto& bank : table) {
            bank.entryWrites = {};
            bank.usefulWrites = {};
            bank.clearing = false;
            bank.clearSet = 0;
            for (auto& ram : bank.entries) ram.readLast = false;
            for (auto& ram : bank.useful) ram.readLast = false;
        }
    }
}

void Tage::advance(bool rising, bool reset, bool enabled, PipelineFire fire, const Lookup& prediction,
                   const std::array<unsigned, 10>& positions, const Training& training,
                   const TestPorts& test, const Low& low, unsigned allocationMask) {
    if (!rising) {
        if (reset) resetControl();
        return;
    }
    if (enabled && fire.s1) {
        results_ = matchPositions(positions, s1Rows_, s1Lookup_);
    }
    // A table reread supplies its operands at T2. A metadata-only transaction
    // has already filled its slot at T0. Both become visible at the same T3.
    if (t2_.valid) scheduled_[(dueSlot_ + 1) % 3] = train(t2_, &t2Rows_);
    const auto& due = scheduled_[dueSlot_];
    if (t1_.valid) {
        for (unsigned t = 0; t < tables; ++t) {
            t2Rows_[t] = trainReadSelected_[t] ? tables_[t][trainReadBank_[t]].response(trainReadDuringClear_[t]) : Set{};
        }
    }
    const bool beginAging = due.valid && aging_ == 255 && !clearing_;
    Writes nextWrites{};
    if (due.valid) {
        nextWrites = due.writes;
        if (due.allocate && due.allocateTables) {
            const unsigned randomSet = allocationMask & due.allocateTables;
            const unsigned table = std::countr_zero(randomSet ? randomSet : due.allocateTables);
            const unsigned way = std::countr_zero(due.availableWays[table]);
            nextWrites[table][way] = {due.lookup[table].tag ^ due.position, due.taken ? 4u : 3u,
                                      0, true, true, due.taken};
        }
        if (beginAging) aging_ = 0;
        else if (due.allocate && !due.allocateTables && !clearing_) aging_ = std::min(255u, aging_ + 1);
        for (unsigned i = 0; i < useAlt_.size(); ++i)
            useAlt_[i] = std::clamp(int(useAlt_[i]) + due.selectorDelta[i], 0, 31);
    }
    bool busy = false;
    const bool pred = enabled && fire.s0;
    const bool readTraining = training.valid && training.readTables;
    for (unsigned t = 0; t < tables; ++t) {
        bool predDuringClear = tables_[t][prediction[t].bank].clearing;
        if (readTraining) {
            trainReadSelected_[t] = true;
            trainReadBank_[t] = training.lookup[t].bank;
            trainReadDuringClear_[t] = tables_[t][trainReadBank_[t]].clearing;
        }
        for (unsigned b = 0; b < banks; ++b) {
            auto& bank = tables_[t][b];
            busy |= bank.clearing;
            const bool predHere = pred && prediction[t].bank == b;
            const bool read = predHere || (readTraining && training.lookup[t].bank == b);
            const bool writeHere = delayedLookup_[t].bank == b;
            bank.advance(initRow_, reset, beginAging, read, predHere ? prediction[t].set : training.lookup[t].set,
                         delayedLookup_[t].set, writeHere ? delayedWrites_[t] : std::array<Write, ways>{},
                         16 * t + 2 * b, test, low);
        }
        if (pred) s1Rows_[t] = tables_[t][prediction[t].bank].response(predDuringClear);
    }
    if (pred) s1Lookup_ = prediction;
    if (beginAging) clearing_ = true;
    else if (!busy) clearing_ = false;
    delayedWrites_ = nextWrites;
    delayedLookup_ = due.lookup;
    if (training.valid && !training.readTables) {
        auto& effect = scheduled_[dueSlot_];
        effect = train(training, nullptr);
    } else {
        scheduled_[dueSlot_].valid = false;
        scheduled_[dueSlot_].lookup = {};
    }
    dueSlot_ = (dueSlot_ + 1) % 3;
    if (t1_.valid) t2_ = t1_;
    else t2_.valid = false;
    if (readTraining) t1_ = training;
    else t1_.valid = false;
    if (initRow_ < 512) ++initRow_;
    if (reset) resetControl();
}

} // namespace xs_bpu::cmodel
