#include "tage.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {

const Tage::Pending* Tage::EntryWrites::first(unsigned way) const {
    const auto& row = shadows_[way];
    return row.dirty ? &row.slots[std::countr_zero(row.dirty)] : nullptr;
}

void Tage::EntryWrites::update(bool drain, unsigned set, const std::array<Write, ways>& request) {
    struct Update { unsigned row{}, slot{}; Pending value; bool valid{}, allocate{}; };
    std::array<Update, ways> changes{};
    for (unsigned w = 0; w < ways; ++w) {
        if (!request[w].entry) continue;
        const auto& incoming = request[w];
        auto& change = changes[w];
        const auto& own = shadows_[w];
        change = {w, own.dirty == 15 ? own.plru.victim() : unsigned(std::countr_zero(~own.dirty)),
                  {set, incoming.tag, incoming.counter}, true, true};
        for (unsigned r = 0; r < ways; ++r) {
            const auto& row = shadows_[r];
            for (unsigned bits = row.valid; bits; bits &= bits - 1) {
                const unsigned i = std::countr_zero(bits);
                const auto& old = row.slots[i];
                if (old.set != set) continue;
                if (old.tag == incoming.tag) {
                    change = {r, i, {set, old.tag, unsigned(std::clamp(int(old.counter) +
                              (incoming.taken ? 1 : -1), 0, 7))}, true, false};
                } else if (r == w && change.allocate) {
                    change.slot = i;
                }
            }
        }
    }
    if (drain) {
        for (auto& row : shadows_) row.dirty &= row.dirty - 1;
    }
    for (const auto& c : changes) {
        if (!c.valid) continue;
        auto& row = shadows_[c.row];
        row.slots[c.slot] = c.value;
        row.valid |= 1u << c.slot;
        row.dirty |= 1u << c.slot;
        if (c.allocate) row.plru.touch(c.slot);
    }
}

void Tage::UsefulWrites::advance(bool push, UsefulWrite input, bool ready) {
    if (ready && count_) {
        head_ = (head_ + 1) % 4;
        --count_;
    } else if (ready) {
        return; // empty flow-through queue: the input went straight to SRAM
    }
    if (push && count_ < 4) {
        fifo_[(head_ + count_) % 4] = input;
        ++count_;
    }
}

template<unsigned Sets, unsigned LaneBits, unsigned Lanes>
void Tage::Memory<Sets, LaneBits, Lanes>::access(bool gate, bool reset, unsigned init, bool read,
                                               unsigned readSet, unsigned writeMask, unsigned writeSet,
                                               unsigned writeData, const Bist& test) {
    constexpr unsigned all = (1u << Lanes) - 1;
    const bool initActive = init < Sets;
    const bool writeEnable = (test.access ? test.write : initActive || writeMask) && !test.hold;
    const bool readEnable = test.access ? test.read : (read && !initActive && !writeMask);
    if (readLast) bistData = data;
    readLast = !reset && readEnable;
    if (!gate) return;
    const unsigned index = (test.access ? test.address : writeEnable ? (initActive ? init : writeSet)
                                                                      : readSet) % Sets;
    const unsigned mask = test.access ? (Lanes == 1 ? 1u : (test.selected ? test.mask : 0u))
                                      : initActive ? all : writeMask;
    if (writeEnable && mask) {
        unsigned value = test.access ? test.data : initActive ? 0 : writeData;
        if constexpr (Lanes == 1) {
            rows[index] = value;
        } else {
            for (unsigned bits = mask; bits; bits &= bits - 1) {
                unsigned w = std::countr_zero(bits);
                const auto laneMask = ((1u << LaneBits) - 1) << (LaneBits * w);
                rows[index] = (rows[index] & ~laneMask) | (value & laneMask);
            }
        }
        data = 0;
    } else {
        data = writeEnable || readEnable ? rows[index] : 0;
    }
}

Tage::Set Tage::Bank::response(bool duringClear) const {
    Set result{};
    for (unsigned way = 0; way < ways; ++way) {
        const unsigned bits = entries[way].data;
        const unsigned u = duringClear ? 0 : ((useful[way].data >> (2 * usefulLane)) & 3);
        result[way] = {(bits >> 3) & 8191, bits & 7, u, bool(bits & 65536)};
    }
    return result;
}

void Tage::Bank::advance(unsigned init, bool reset, bool clear, bool read, unsigned set, unsigned writeSet,
                         const std::array<Write, ways>& request, unsigned port,
                         const TestPorts& bist, const Low& low) {
    const unsigned t = port / 16, b = (port % 16) / 2;
    const bool lowRead = (low.readMask[t] >> b) & 1;
    const bool writing = request[0].entry || request[1].entry || request[0].usefulness || request[1].usefulness;
    if (init >= 512 && !reset && !active && !clear && !clearing && !read && !lowRead && !writing && !low.testMode) return;
    // A read has a one-cycle test readback. Buffered writes can outlive the
    // training request and usefulness clearing advances even without lookups.
    active = read || writing || low.testMode;
    const bool usefulRead = read && !clearing;
    const bool clearUseful = clear || clearing;
    if (usefulRead) usefulLane = set % 8;
    for (unsigned way = 0; way < ways; ++way) {
        const unsigned e = port + way, u = e + 8;
        const Pending* queued = entryWrites.first(way);
        active |= queued != nullptr || !usefulWrites[way].empty();
        const bool entryGate = low.gate[e].test || (low.gate[e].normal && (init < 512 || queued || lowRead));
        const unsigned data = queued ? 65536 | (queued->tag << 3) | queued->counter : 0;
        entries[way].access(entryGate, reset, init, read, set, unsigned(queued && !read),
                            queued ? queued->set : 0, data, bist[e]);

        auto& fifo = usefulWrites[way];
        const UsefulWrite incoming{writeSet, request[way].useful};
        const bool push = request[way].usefulness && !clearUseful;
        const auto write = !fifo.empty() ? fifo.first() : incoming;
        const bool writeUseful = !usefulRead && (!fifo.empty() || push) && !clearUseful;
        const unsigned index = clearUseful ? clearSet : write.set;
        const unsigned lane = index % 8;
        const unsigned value = (clearUseful ? 0u : write.value) << (2 * lane);
        const bool usefulGate = low.gate[u].test || (low.gate[u].normal &&
            (init < 64 || clearUseful || !fifo.empty() || push || (lowRead && !clearing)));
        useful[way].access(usefulGate, reset, init, usefulRead, set / 8,
                           clearUseful || writeUseful ? 1u << lane : 0u, index / 8, value, bist[u]);
        if (reset || clear) fifo = {};
        else fifo.advance(push, incoming, init >= 64 && !usefulRead && !clearUseful);
    }
    if (reset) entryWrites = {};
    else entryWrites.update(init >= 512 && !read, writeSet, request);
    if (reset || clear) {
        clearing = clear && !reset;
        clearSet = 0;
    } else if (clearing && init >= 64) {
        clearSet = (clearSet + 1) % 512;
        clearing = clearSet != 0;
    }
}

unsigned Tage::testRead(unsigned port) const {
    const unsigned t = port / 16, m = port % 16, b = (m % 8) / 2, w = m % 2;
    return m < 8 ? tables_[t][b].entries[w].bistData : tables_[t][b].useful[w].bistData;
}

} // namespace xs_bpu::cmodel
