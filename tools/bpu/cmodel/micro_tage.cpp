#include "micro_tage.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {
namespace {
template<unsigned N> unsigned selectPcBits(Pc pc, const unsigned (&bits)[N]) {
    unsigned out = 0;
    for (auto bit : bits) out = (out << 1) | ((pc >> bit) & 1);
    return out;
}
}

unsigned MicroTage::tag(Pc pc, unsigned table, const Folds& f) {
    // Only the low eight output bits survive. Table 0 concatenates three
    // PC bits with a five-bit history hash; table 1 uses all eight hash bits.
    constexpr unsigned shortXor[] = {12,10,8,6,4,2};
    constexpr unsigned shortConcat[] = {3,2,1};
    constexpr unsigned mediumXor[] = {14,12,10,8,6,4,2,0};
    if (table == 0)
        return (selectPcBits(pc, shortConcat) << 5) | ((selectPcBits(pc, shortXor) ^ f[1] ^ (f[0] << 1)) & 31);
    return (selectPcBits(pc, mediumXor) ^ f[3] ^ (f[2] << 1)) & 255;
}

int MicroTage::Table::find(unsigned index) const {
    // A circular append overwrites the oldest slot. Once the newest copy of
    // an index is overwritten, no older copy of that index can still exist.
    const auto slot = newestSlot[index];
    return writes[slot].valid && writes[slot].index == index ? int(slot) : -1;
}

MicroTage::TrainingRead MicroTage::Table::readTrain(unsigned index) const {
    int slot = find(index);
    return {slot >= 0 ? writes[slot].entry : writes[0].entry, slot, useful.nonzero(index)};
}

MicroTage::Entry MicroTage::Table::prediction() const {
    if (readShadow >= 0 && writes[readShadow].entry.valid) return writes[readShadow].entry;
    Entry e = readSelected ? Entry::unpack(ram[readBank].response()[0]) : Entry{};
    e.valid &= !readClobbered;
    return e;
}

std::array<MicroTage::Update, 2> MicroTage::train(bool& failed) const {
    std::array<Update, 2> updates{};
    if (!t1_.valid) return updates;
    const Branch* firstWrong = nullptr;
    for (const auto& b : t1_.branch) {
        if (!b.valid || b.pos > t1_.pos) continue;
        const bool actual = b.pos == t1_.pos && t1_.taken;
        const bool predicted = b.hit ? b.predTaken : b.baseTaken;
        if ((b.pos < t1_.pos || t1_.conditional) && predicted != actual &&
            (!firstWrong || b.pos <= firstWrong->pos)) firstWrong = &b;
        if (!b.hit || updates[b.table].write) continue;
        const auto& old = trainRead_[b.table];
        if (old.slot >= 0 && old.entry.pos != b.pos) continue;
        const auto& bypass = bypassRead_[b.table];
        unsigned tagBits = tag(t1_.pc, b.table, t1_.folds);
        const unsigned count = bypass.slot >= 0 && bypass.entry.tag == tagBits ? bypass.entry.ctr : b.ctr;
        auto& u = updates[b.table];
        u.entry = {tagBits, b.pos, unsigned(std::clamp(int(count) + (actual ? 1 : -1), 0, 7)), true};
        u.write = true;
        u.trainUseful = b.predTaken != actual || b.baseTaken != b.predTaken;
        u.useful = b.predTaken == actual && b.baseTaken != b.predTaken;
    }
    if (firstWrong) {
        unsigned firstTable = firstWrong->hit ? firstWrong->table + 1 : 0;
        for (unsigned t = firstTable; t < 2; ++t) {
            if (trainRead_[t].useful) continue;
            auto& u = updates[t];
            bool taken = !(firstWrong->hit ? firstWrong->predTaken : firstWrong->baseTaken);
            u = {{tag(t1_.pc, t, t1_.folds), firstWrong->pos, taken ? 4u : 3u, true}, true, true, true, true};
            return updates;
        }
        failed = true;
    }
    return updates;
}

void MicroTage::advance(bool rising, bool reset, const Input& in) {
    if (rising) {
        const bool fire = in.enable && in.fire0;
        const bool override = in.override2 || in.override3;
        Prediction next = in.override3 ? replay_ : pred_;
        const Folds& folds = override ? in.overrideTags : in.normalTags;
        for (unsigned t = 0; t < 2; ++t) {
            if (!override) {
                next.entries[t] = tables_[t].prediction();
                next.index[t] = tables_[t].readIndex;
            }
        }
        for (unsigned w = 0; w < 4; ++w) {
            unsigned matching = 0;
            for (unsigned t = 0; t < 2; ++t) {
                const auto& e = next.entries[t];
                const bool position = override ? ((next.positionMatch[w] >> t) & 1)
                                               : e.valid && e.pos == in.aheadPos[w];
                if (!override) {
                    next.positionMatch[w] &= ~(1u << t);
                    next.positionMatch[w] |= unsigned(position) << t;
                }
                if (position && e.tag == tag(override ? in.overridePc : in.nextPc, t, folds)) matching |= 1u << t;
            }
            next.hit[w] = matching != 0;
            next.table[w] = matching >> 1;
            next.taken[w] = next.entries[next.table[w]].ctr >= 4;
        }
        if (in.enable && in.fire2) replay_ = pred_;
        if (fire) {
            pred_ = next;
            pred_.folds = folds;
            pred_.pos = in.aheadPos;
        } else if (override) pred_.hit = next.hit;
        if (in.redirect) pred_.hit = {};
        allowMeta_ = !in.redirect;

        bool failed = false;
        auto updates = train(failed);
        for (unsigned t = 0; t < 2; ++t) {
            auto& tab = tables_[t];
            auto& u = updates[t];
            const unsigned index = (in.pc ^ in.indexFold[t]) & 511;
            const unsigned predBank = index % 4;
            const unsigned trainIndex = t1_.index[t];
            const unsigned nextIndex = t0_.index[t];
            auto old = tab.readTrain(nextIndex);
            auto bypass = old;
            const unsigned head = tab.deq % 8;
            const unsigned tail = tab.enq % 8;
            const auto& store = tab.writes[head];
            const bool tryWrite = store.valid && store.dirty;
            const unsigned writeBank = store.index % 4;
            const bool drain = tryWrite && (predBank != writeBank || tab.force);
            tab.readShadow = tab.find(index);
            tab.readClobbered = drain && writeBank == predBank;
            tab.readBank = predBank;
            tab.readSelected = !reset;
            if (fire) tab.readIndex = index;
            for (unsigned b = 0; b < 4; ++b) {
                unsigned n = 4 * t + b;
                Ram::Access port{};
                port.read = predBank == b;
                port.readSet = index >> 2;
                port.write = drain && writeBank == b;
                port.writeSet = store.index >> 2;
                port.writeMask = unsigned(port.write);
                port.data[0] = store.entry.pack();
                const bool gate = (in.gate[n] & 1) || ((in.gate[n] & 2) &&
                    (init_ < 128 || in.lowReadBank[t] == b || (tryWrite && writeBank == b)));
                tab.ram[b].advance(gate, reset, init_, port, in.bist[n]);
            }
            const unsigned distance = (tab.enq - tab.deq) & (((tab.enq ^ tab.deq) & 8) ? 15u : 7u);
            tab.force = distance > 6;
            if (drain || (!store.dirty && tab.enq != tab.deq)) tab.deq = (tab.deq + 1) % 16;
            if (drain) tab.writes[head].dirty = false;
            if (u.write) {
                tab.writes[tail] = {u.entry, trainIndex, true, true};
                tab.newestSlot[trainIndex] = tail;
                if (bypassRead_[t].slot >= 0) tab.writes[bypassRead_[t].slot].dirty = false;
                tab.enq = (tab.enq + 1) % 16;
                if (trainIndex == nextIndex) bypass = {u.entry, int(tail), old.useful};
            }
            if (pressure_ == 128) {
                tab.useful.age(t == 0);
            } else if (u.alloc) tab.useful.set(trainIndex, t == 0 ? 1 : 2);
            else if (u.trainUseful) {
                const int oldValue = tab.useful.value(trainIndex);
                tab.useful.set(trainIndex, std::clamp(oldValue + (u.useful ? 1 : -1), 0, 3));
            }
            trainRead_[t] = old;
            bypassRead_[t] = bypass;
        }
        pressure_ = pressure_ == 128 ? 0 : pressure_ + unsigned(failed);
        t1_ = t0_;
        t1_.valid &= in.enable;
        t0_ = in.train;
        if (init_ < 128) ++init_;
    }
    if (reset) {
        init_ = pressure_ = 0;
        t0_ = t1_ = {};
        const auto pos = pred_.pos;
        const auto folds = pred_.folds;
        pred_ = replay_ = {};
        pred_.pos = pos;
        pred_.folds = folds;
        for (auto& t : tables_) {
            t.writes = {};
            t.useful = {};
            t.enq = t.deq = 0;
            t.force = t.readSelected = false;
            t.readShadow = -1;
            for (auto& ram : t.ram) ram.reset();
        }
    }
}

} // namespace xs_bpu::cmodel
