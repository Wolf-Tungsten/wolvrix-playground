#include "main_btb.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {
namespace {
unsigned setIndex(Pc pc) { return (pc >> 7) & 255; }
unsigned bankIndex(Pc pc) { return (pc >> 5) & 3; }
unsigned tag(Pc pc) { return (pc >> 15) & 65535; }
unsigned replacementSet(Pc pc) { return (pc >> 5) & 255; }
unsigned countAfter(unsigned value, bool taken) { return std::clamp(int(value) + (taken ? 1 : -1), 0, 3); }
}

void MainBtb::Outcomes::record(const Branch& branch) {
    if (!branch.valid) return;
    const auto bit = std::uint32_t{1} << branch.position;
    if (branch.taken) anyTaken |= bit;
    if (branch.type == BranchType::Conditional) {
        conditional |= bit;
        if (branch.taken) conditionalTaken |= bit;
    }
    if (branch.mispredict) {
        // FTQ's Mux1H combines payloads bitwise if multiple lanes claim a miss.
        miss.valid = true;
        miss.taken |= branch.taken;
        miss.target |= branch.target;
        miss.position |= branch.position;
        miss.type = BranchType(unsigned(miss.type) | unsigned(branch.type));
        miss.ras = RasAction(unsigned(miss.ras) | unsigned(branch.ras));
    }
}

std::uint64_t MainBtb::Entry::pack() const {
    return (std::uint64_t(tag) << 30) | (type << 28) | (ras << 26) | (position << 22) | (carry << 20) | target;
}
MainBtb::Entry MainBtb::Entry::unpack(std::uint64_t data) {
    return {unsigned(data >> 30) & 65535, unsigned(data >> 28) & 3, unsigned(data >> 26) & 3,
            unsigned(data >> 22) & 15, unsigned(data >> 20) & 3, unsigned(data) & 0xfffff};
}
MainBtb::Entry MainBtb::Entry::make(Pc pc, const Prediction& branch) {
    const Pc hi = pc >> 20, dest = branch.target >> 20;
    return {xs_bpu::cmodel::tag(pc), unsigned(branch.type), unsigned(branch.ras), branch.position & 15,
            dest > hi ? 1u : dest < hi ? 2u : 0u, unsigned(branch.target) & 0xfffff};
}
Pc MainBtb::Entry::fullTarget(Pc pc) const {
    const auto upper = (pc >> 20) + unsigned(carry == 1) - unsigned(carry == 2);
    return ((upper << 20) | target) & pcMask;
}

unsigned MainBtb::Align::lruVictim(unsigned char encoded) { return (encoded ^ 0x1b) & 3; }
unsigned char MainBtb::Align::lruTouch(unsigned char encoded, unsigned way) {
    unsigned order = encoded ^ 0x1b, next = 0, shift = 0;
    for (unsigned i = 0; i < 4; ++i, order >>= 2) {
        if ((order & 3) != way) {
            next |= (order & 3) << shift;
            shift += 2;
        }
    }
    return (next | (way << 6)) ^ 0x1b;
}

std::array<MainBtb::Result,5> MainBtb::Align::lookup(unsigned& victimHits, unsigned& chosen) const {
    const Bank& bank = banks[s1Bank];
    const auto pcTag = tag(s1Pc);
    const auto set = setIndex(s1Pc), bankId = bankIndex(s1Pc);
    const unsigned offset = s1Pc & 15;
    std::array<Result,5> data{};
    for (unsigned w = 0; w < 4; ++w) {
        auto line = s1Valid ? Entry::unpack(bank.ram[w].response()[0]) : Entry{};
        unsigned counter = s1Valid ? bank.counters.response()[w] : 0;
        bool raw = line.valid() && line.tag == pcTag;
        data[w] = {{line.fullTarget(s1Pc), 16 * s1High + line.position, BranchType(line.type), RasAction(line.ras),
                    counter >= 2}, counter, raw && line.position >= offset && !s1Cross, raw};
    }
    unsigned best = 32;
    victimHits = 0;
    chosen = 16;
    for (unsigned w = 0; w < 16; ++w) {
        const auto& v = victims[w];
        if (!v.entry.valid() || v.set != set || v.bank != bankId || v.entry.tag != pcTag ||
            v.entry.position < offset || s1Cross) continue;
        victimHits |= 1u << w;
        const unsigned order = 16 * unsigned(v.count < 2) + v.entry.position;
        if (order < best) { chosen = w; best = order; }
    }
    const auto v = chosen < 16 ? victims[chosen] : Victim{};
    data[4] = {{v.entry.fullTarget(s1Pc), 16 * s1High + v.entry.position, BranchType(v.entry.type), RasAction(v.entry.ras),
                v.count >= 2}, v.count, chosen < 16, chosen < 16};
    return data;
}

void MainBtb::Align::advance(unsigned which, const Input& in, const Training& train, unsigned init, bool rst) {
    const bool read = in.fire.s0 && in.enable;
    const bool high = ((in.pc >> 4) & 1) != which;
    const Pc readPc = high ? (aligned(in.pc) + 16) & pcMask : in.pc;
    unsigned victimHits, selected;
    const auto lookupResult = lookup(victimHits, selected);

    // Read the late stages before modifying the CAM or any of the SRAM data.
    const unsigned duplicateWay = in.fire.s2 ? s2DuplicateWay : 4;
    const unsigned flushVictims = in.fire.s2 ? s2VictimFlush : 0;
    const int touchedByPredict = in.fire.s3 && in.victimTaken[which] && s3Victim < 16 ? int(s3Victim) : -1;
    if (in.fire.s2) s3Victim = s2Victim;
    const unsigned flushBank = s2Bank, flushSet = setIndex(s2Pc);
    const bool flush = s2BankValid && duplicateWay < 4;
    if (in.fire.s1 && in.enable) {
        s2Victim = selected;
        unsigned occupied = 0;
        s2DuplicateWay = 4;
        for (unsigned w = 0; w < 4; ++w) {
            if (!lookupResult[w].hit) continue;
            // All four normal ways in this align bank share the high position bit.
            const unsigned pos = 1u << (lookupResult[w].branch.position & 15);
            if ((occupied & pos) && s2DuplicateWay == 4) s2DuplicateWay = w;
            occupied |= pos;
        }
        s2VictimFlush = 0;
        for (unsigned hits = victimHits; hits; hits &= hits-1) {
            const unsigned slot = std::countr_zero(hits);
            if (occupied & (1u << victims[slot].entry.position)) s2VictimFlush |= 1u << slot;
        }
        result = lookupResult;
        s2Pc = s1Pc;
        s2Bank = s1Bank;
        s2BankValid = s1Valid;
    }

    const bool trainHigh = ((train.pc[0] >> 4) & 1) != which;
    const auto pc = train.pc[trainHigh];
    const auto set = setIndex(pc), bank = bankIndex(pc);
    const auto& outcomes = train.outcomes;
    const auto& miss = outcomes.miss;
    const auto incoming = Entry::make(pc, miss);
    const bool updateBlock = train.valid && miss.valid && (miss.position >> 4) == trainHigh
                            && (miss.type != BranchType::Conditional || miss.taken);
    const bool indirect = miss.type == BranchType::Indirect && !(unsigned(miss.ras) & 1);
    unsigned hit = 4;
    for (unsigned w = 0; w < 4; ++w) {
        const auto& meta = train.meta[which * 5 + w];
        if (meta.rawHit && meta.branch.position == miss.position) { hit = w; break; }
    }
    unsigned victimMatch = 0, victimExact = 0;
    for (unsigned w = 0; w < 16; ++w) {
        const auto& v = victims[w];
        if (!v.entry.valid() || v.bank != bank || v.set != set || v.entry.tag != tag(pc)) continue;
        victimMatch |= 1u << w;
        if (16 * trainHigh + v.entry.position == miss.position) victimExact |= 1u << w;
    }
    const auto& vm = train.meta[which * 5 + 4];
    const bool inPlace = victimExact && vm.rawHit && vm.branch.position == miss.position;
    const auto& mainMeta = train.meta[which * 5 + (hit % 4)].branch;
    const bool entryWrite = updateBlock && !inPlace && (hit == 4 || indirect || mainMeta.type != miss.type || mainMeta.ras != miss.ras);
    const unsigned destWay = hit < 4 ? hit : trainVictim;
    Counts counts{set};
    unsigned takenWays = 0;
    for (unsigned w = 0; w < 4; ++w) {
        const auto& m = train.meta[which * 5 + w];
        const auto bit = std::uint32_t{1} << m.branch.position;
        const bool conditional = outcomes.conditional & bit;
        const bool taken = outcomes.conditionalTaken & bit;
        if (m.rawHit && (outcomes.anyTaken & bit)) takenWays |= 1u << w;
        const bool replaced = entryWrite && destWay == w;
        if (train.valid && (conditional || replaced)) counts.mask |= 1u << w;
        counts.value[w] = replaced ? 2 : countAfter(m.count, taken);
    }
    const unsigned repl = replacementSet(pc);
    if (train.valid && (entryWrite || takenWays))
        lru[repl] = lruTouch(lru[repl], entryWrite ? destWay : unsigned(std::countr_zero(takenWays)));
    if (in.enable && in.train.valid) {
        const bool upper = ((in.train.pc[0] >> 4) & 1) != which;
        trainVictim = lruVictim(lru[replacementSet(in.train.pc[upper])]);
    }

    // The two round-robin arbiters select one completed eviction per align bank.
    int winner = -1, way = -1;
    Snapshot snapshot{};
    for (unsigned k = 1; k <= 4; ++k) {
        unsigned b = (lastBank + k) % 4;
        int candidate = banks[b].grant();
        if (candidate >= 0) { winner = int(b); way = candidate; snapshot = banks[b].snapshot[way]; break; }
    }
    if (winner >= 0) lastBank = winner;
    unsigned invalid = 0, evictedHits = 0, incomingHits = 0;
    for (unsigned w = 0; w < 16; ++w) {
        const auto& v = victims[w];
        if (!v.entry.valid()) { invalid |= 1u << w; continue; }
        if (winner < 0 || v.set != snapshot.set || v.bank != snapshot.bank) continue;
        auto same = [&](const Entry& other) { return other.valid() && other.tag == v.entry.tag && other.position == v.entry.position; };
        if (same(snapshot.evicted)) evictedHits |= 1u << w;
        if (same(snapshot.incoming)) incomingHits |= 1u << w;
    }
    const unsigned replacement = evictedHits ? evictedHits : incomingHits ? incomingHits :
                                 1u << (invalid ? unsigned(std::countr_zero(invalid)) : plru.victim());
    const bool insert = winner >= 0 && snapshot.evicted.valid() &&
        !(snapshot.incoming.valid() && snapshot.evicted.tag == snapshot.incoming.tag &&
          snapshot.evicted.position == snapshot.incoming.position);
    unsigned trainedVictims = 0, rewrittenVictims = 0;
    unsigned oldType = 0, oldRas = 0;
    for (unsigned mask = victimExact; mask; mask &= mask - 1) {
        const auto& e = victims[std::countr_zero(mask)].entry;
        oldType |= e.type;
        oldRas |= e.ras;
    }
    const bool rewrite = updateBlock && inPlace && (indirect || oldType != incoming.type || oldRas != incoming.ras);
    for (unsigned w = 0; w < 16; ++w) {
        auto& v = victims[w];
        if (train.valid && ((victimMatch >> w) & 1)) {
            const auto bit = std::uint32_t{1} << (16 * trainHigh + v.entry.position);
            const bool update = v.entry.type == 1 && (outcomes.conditional & bit);
            const bool actual = outcomes.conditionalTaken & bit;
            if (rewrite && ((victimExact >> w) & 1)) {
                v.entry = incoming;
                v.count = 2;
                rewrittenVictims |= 1u << w;
            } else if (update) v.count = countAfter(v.count, actual);
            if (update || (rewrittenVictims & (1u << w))) trainedVictims |= 1u << w;
        }
        if ((flushVictims | incomingHits) & (1u << w)) v.entry.type = v.entry.ras = 0;
        if (insert && ((replacement >> w) & 1))
            v = {snapshot.set, snapshot.bank, snapshot.evicted.type == 1 ? 1u : 2u, snapshot.evicted};
    }
    if (touchedByPredict >= 0) plru.touch(touchedByPredict);
    if (insert) plru.touch(std::countr_zero(replacement));
    else if (trainedVictims) plru.touch(std::countr_zero(rewrittenVictims ? rewrittenVictims : trainedVictims));
    for (unsigned b = 0; b < 4; ++b) {
        std::array<EntryWrite,4> writes{};
        if (flush && b == flushBank && !(entryWrite && b == bank && set == flushSet && incoming.tag == 0))
            writes[duplicateWay] = {flushSet, {}, true, true};
        if (entryWrite && b == bank) writes[destWay] = {set, incoming, hit < 4, true};
        banks[b].advance(which, b, in, init, rst, read && b == bankIndex(readPc), setIndex(readPc),
                         int(b) == winner ? way : -1, writes, b == bank ? counts : Counts{});
    }
    if (read) {
        s1Pc = readPc;
        s1High = high;
        s1Valid = true;
        s1Cross = ((readPc ^ in.pc) & (1u << 11)) != 0;
        s1Bank = bankIndex(readPc);
    }
}

void MainBtb::Align::reset() {
    victims = {};
    plru = {};
    lru = {};
    lastBank = 0;
    for (auto& bank : banks) bank.reset();
}
void MainBtb::advance(bool rising, bool reset, const Input& in) {
    if (rising) {
        for (unsigned a = 0; a < 2; ++a) align_[a].advance(a, in, train_, init_, reset);
        if (in.enable && in.train.valid) train_ = in.train;
        train_.valid = in.enable && in.train.valid;
        if (init_ < 256) ++init_;
    }
    if (reset) {
        init_ = 0;
        train_.valid = false;
        for (auto& bank : align_) bank.reset();
    }
}
std::array<MainBtb::Result,10> MainBtb::results() const {
    std::array<Result,10> out{};
    for (unsigned a = 0; a < 2; ++a) std::copy(align_[a].result.begin(), align_[a].result.end(), out.begin() + 5 * a);
    return out;
}
std::array<unsigned,10> MainBtb::positions() const {
    std::array<unsigned,10> out{};
    for (unsigned a = 0; a < 2; ++a) {
        unsigned hits, chosen;
        auto predicted = align_[a].lookup(hits, chosen);
        for (unsigned w = 0; w < 5; ++w) out[5 * a + w] = predicted[w].branch.position;
    }
    return out;
}
std::uint64_t MainBtb::testData(unsigned n) const {
    const auto& bank = align_[n / 20].banks[(n % 20) / 5];
    const unsigned kind = n % 5;
    if (kind < 4) return bank.ram[kind].testResponse()[0];
    const auto& c = bank.counters.testResponse();
    return c[0] | (c[1] << 2) | (c[2] << 4) | (c[3] << 6);
}
} // namespace xs_bpu::cmodel
