#include "ittage.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {
namespace {
constexpr std::uint64_t entryMask = (std::uint64_t{1} << 38) - 1;
constexpr Pc offsetMask = (Pc{1} << 19) - 1;
constexpr Pc unguarded = (Pc{1} << 49) - 1;
}
std::uint64_t IndirectTage::Entry::pack() const {
    return (std::uint64_t(valid) << 37) | (std::uint64_t(tag) << 28) | (std::uint64_t(count) << 26)
         | (std::uint64_t(target.low) << 7) | (target.region << 3) | (unsigned(target.fromPc) << 2) | (useful << 1);
}
IndirectTage::Entry IndirectTage::Entry::unpack(std::uint64_t bits) {
    return {unsigned(bits >> 28) & 511, unsigned(bits >> 26) & 3, unsigned(bits >> 1) & 1,
            {unsigned(bits >> 7) & 0x7ffff, unsigned(bits >> 3) & 15, bool(bits & 4)}, bool(bits & (1ull << 37))};
}
IndirectTage::Index IndirectTage::index(Pc pc, unsigned t, History h) {
    unsigned width = t < 2 ? 7 : 8;
    return {unsigned(pc & 1), unsigned((pc >> 1) ^ h.index) & ((1u << width) - 1),
            unsigned((pc >> (width + 1)) ^ h.tag ^ (h.shortTag << 1)) & 511};
}
Pc IndirectTage::fullTarget(Offset off) const {
    Pc base = s2Pc_ & ~offsetMask;
    if (!off.fromPc && (regionMask_ & (1u << off.region)))
        base = (s2Pc_ & ~unguarded) | (regions_[off.region] << 19);
    return base | off.low;
}

void IndirectTage::predict(unsigned allocationMask) {
    std::array<Entry,5> entries{};
    unsigned hits = 0, free = 0;
    for (unsigned t = 0; t < tables_.size(); ++t) {
        const auto& table = tables_[t];
        const unsigned lane = t >= 2 ? table.last.set % 2 : 0;
        const TestWord physical = table.hasBank ? table.banks[table.last.bank].response() : 0;
        entries[t] = Entry::unpack(std::uint64_t(physical >> (38 * lane)));
        const auto& e = entries[t];
        if (table.valid && e.valid && table.last.tag == e.tag) hits |= 1u << t;
        else if (!e.useful) free |= 1u << t;
    }
    const auto highest = [](unsigned bits) { return bits ? std::bit_width(bits) - 1 : 0u; };
    const unsigned provider = highest(hits);
    unsigned alternatives = hits & ~(1u << provider);
    const unsigned alt = highest(alternatives);
    const auto& p = entries[provider];
    const auto& a = entries[alt];
    const Pc primary = fullTarget(p.target), secondary = fullTarget(a.target);
    if (hits) free &= ~((2u << provider) - 1);
    const unsigned preferred = free & allocationMask;
    const unsigned alloc = preferred || free ? std::countr_zero(preferred ? preferred : free) : 7;
    meta_ = {primary & unguarded, secondary & unguarded, provider, alt, alloc, p.count, a.count, p.useful,
             hits != 0, alternatives != 0, free != 0, alternatives && primary != secondary};
    predicted_ = !hits ? 0 : p.count == 0 && alternatives ? secondary : primary;
}

std::array<IndirectTage::Update,5> IndirectTage::train() {
    auto out = updates_;
    const bool clear = pressure_ == 255;
    for (auto& u : out) { u.valid = false; u.clear = clear; }
    const auto& m = train_.meta;
    const bool valid = train_.valid && train_.indirectTaken;
    if (!valid) {
        if (clear) {
            pressure_ = 0;
        }
        return out;
    }
    const bool mispredict = train_.mispredict;
    const bool correct = m.provided && m.providerTarget == train_.target;
    const bool needAlloc = mispredict && !(correct && m.count == 0);
    const bool alloc = needAlloc && m.canAllocate && m.allocate < 5;
    const auto realRegion = train_.target >> 19;
    const bool sameRegion = realRegion == (train_.pc >> 19);
    auto find = [&](Pc region) {
        for (unsigned bits = regionMask_; bits; bits &= bits - 1) {
            const unsigned i = std::countr_zero(bits);
            if (regions_[i] == region) return i;
        }
        return 16u;
    };
    unsigned writePtr = find(realRegion);
    if (writePtr == 16)
        writePtr = regionMask_ == 65535 ? replacement_.victim() : unsigned(std::countr_zero(~regionMask_));
    const Offset real{unsigned(train_.target & offsetMask), writePtr, sameRegion || !alloc};
    if (alloc && !sameRegion) {
        regions_[writePtr] = realRegion;
        regionMask_ |= 1u << writePtr;
        replacement_.touch(writePtr);
    }
    auto oldOffset = [&](Pc pc) {
        const unsigned ptr = find(pc >> 19);
        return Offset{unsigned(pc & offsetMask), ptr == 16 ? 0u : ptr, ptr == 16};
    };
    auto update = [&](unsigned t, unsigned oldCount, unsigned useful, bool correct, bool allocate, bool trainUseful, Pc oldPc) {
        if (t >= tables_.size()) return;
        auto idx = index(train_.pc, t, train_.folds[t]);
        unsigned ctr = allocate ? 2u : unsigned(std::clamp(int(oldCount) + (correct ? 1 : -1), 0, 3));
        out[t] = {idx, {idx.tag, ctr, useful, allocate || oldCount == 0 ? real : oldOffset(oldPc), true},
                  trainUseful ? entryMask : entryMask & ~2ull, true, clear};
    };
    if (m.provided) {
        if (m.hasAlt && m.count == 0 && mispredict) update(m.alt, m.altCount, 0, false, false, false, m.altTarget);
        update(m.provider, m.count, m.altDiffers ? unsigned(correct) : m.useful, correct, false, true, m.providerTarget);
    }
    if (alloc) update(m.allocate, 0, 0, false, true, true, 0);
    if (clear) pressure_ = 0;
    else if (needAlloc) pressure_ = std::clamp(int(pressure_) + (m.canAllocate ? -1 : 1), 0, 255);
    return out;
}

void IndirectTage::Bank::advance(unsigned table, unsigned init, bool reset, bool read, unsigned set,
                                 const Write* incoming, const Mbist::Port& test, bool hold, bool gate) {
    if (bistLast) bist = data;
    if (readLast) held = data;
    const auto* queued = writes.first();
    const unsigned fold = table < 2 ? 1 : 2;
    const bool initializing = init < 128;
    const bool readEnable = test.access ? test.read : read && !initializing;
    const bool writeEnable = !hold && (test.access ? test.write : initializing || (queued && !read));
    bistLast = !reset && readEnable;
    readLast = !reset && read && !initializing;
    if (gate) {
        const unsigned row = test.access ? test.readAddress % 128 : writeEnable ? (initializing ? init : queued->set / fold) : set / fold;
        TestWord mask = 0, value = 0;
        if (writeEnable) {
            if (test.access) {
                if (test.selected) mask = test.mask & ((TestWord{1} << (38 * fold)) - 1);
                value = test.data;
            } else if (initializing) {
                mask = (TestWord{1} << (38 * fold)) - 1;
            } else {
                unsigned shift = 38 * (queued->set % fold);
                value = TestWord(queued->data) << shift;
                mask = TestWord(queued->mask) << shift;
            }
        }
        if (mask) {
            memory[row] = (memory[row] & ~mask) | (value & mask);
            data = 0;
        } else {
            data = writeEnable || readEnable ? memory[row] : 0;
        }
    }
    if (reset) writes = {};
    else writes.update(!initializing && !read, incoming);
}

void IndirectTage::advance(bool rising, bool reset, const Input& in, unsigned allocationMask) {
    if (rising) {
        if (in.enabled && in.fire.s2) predict(allocationMask);
        const auto next = train();
        const bool request = in.enabled && in.fire.s1;
        for (unsigned t = 0; t < 5; ++t) {
            auto& table = tables_[t];
            const bool read = request && table.powered;
            const Index addr = index(s1Pc_, t, in.history[t]);
            const Update& update = updates_[t];
            const bool sweep = !read && !update.valid && table.resetUseful;
            Write write{};
            if (sweep || update.valid) {
                write = {sweep ? table.sweep : update.addr.set,
                         update.entry.pack() & (sweep ? ~2ull : ~0ull), sweep ? 2u : update.mask};
            }
            bool ready = initialized();
            for (unsigned b = 0; b < 2; ++b) {
                auto& bank = table.banks[b];
                const unsigned n = 2 * t + b;
                const bool selected = read && addr.bank == b;
                bool pending = bank.writes.first() != nullptr;
                ready &= !(pending && !selected);
                const bool gate = ((in.lowTest >> n) & 1) || (((in.lowNormal >> n) & 1) &&
                    (!initialized() || pending || (table.powered && ((in.lowReadBanks >> b) & 1))));
                const bool push = sweep || (update.valid && b == update.addr.bank);
                bank.advance(t, init_, reset, selected, addr.set, push ? &write : nullptr, in.tests[n],
                             (in.hold >> n) & 1, gate);
            }
            if (read) { table.last = addr; table.hasBank = true; }
            table.valid = request;
            table.powered |= ready;
            if (sweep) table.sweep = (table.sweep + 1) % (t < 2 ? 128 : 256);
            if (update.clear) table.resetUseful = true;
            else if (sweep && table.sweep == 0) table.resetUseful = false;
        }
        updates_ = next;
        if (in.enabled && in.fire.s1) s2Pc_ = s1Pc_;
        if (in.enabled && in.fire.s0) s1Pc_ = in.pc;
        if (in.enabled && in.train.valid) {
            const auto old = train_.meta;
            train_ = in.train;
            auto& m = train_.meta;
            if (!m.provided) { m.provider = old.provider; m.providerTarget = old.providerTarget; }
            if (!m.hasAlt) m.alt = old.alt;
            if (!m.canAllocate) m.allocate = old.allocate;
            if (!(m.provided && m.hasAlt && m.count == 0)) m.altTarget = old.altTarget;
        }
        train_.valid = in.enabled && in.train.valid;
        if (init_ < 128) ++init_;
    }
    if (reset) {
        init_ = pressure_ = regionMask_ = 0;
        replacement_ = {};
        regions_ = {};
        train_.valid = false;
        train_.meta.providerTarget = train_.meta.altTarget = 0;
        for (auto& t : tables_) {
            t.powered = t.resetUseful = false;
            t.sweep = 0;
            for (auto& bank : t.banks) { bank.writes = {}; bank.readLast = bank.bistLast = false; }
        }
        for (auto& u : updates_) { u.valid = u.clear = false; }
    }
}
} // namespace xs_bpu::cmodel
