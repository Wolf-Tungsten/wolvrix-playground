#include "main_btb.hpp"

namespace xs_bpu::cmodel {

int MainBtb::Bank::grant() const {
    for (unsigned k = 1; k <= 4; ++k) {
        unsigned w = (lastWay + k) % 4;
        if (phase[w] == Eviction::Send) return int(w);
    }
    return -1;
}

void MainBtb::Bank::buffer(const std::array<bool,4>& drain) {
    struct Destination { unsigned row{}, slot{}; bool update{}, allocate{}; };
    std::array<Destination,4> destinations{};
    for (unsigned w = 0; w < 4; ++w) {
        const auto& write = incoming[w];
        if (!write.valid) continue;
        const auto& local = pending[w];
        auto& dst = destinations[w];
        dst = {w, local.dirty == 15 ? local.plru.victim() : unsigned(std::countr_zero(~local.dirty)), true, true};
        for (unsigned r = 0; r < 4; ++r) {
            const auto& row = pending[r];
            for (unsigned slots = row.valid; slots; slots &= slots - 1) {
                const unsigned i = std::countr_zero(slots);
                const auto& old = row.entries[i];
                if (old.set != write.set) continue;
                if (old.entry.tag != write.entry.tag || old.entry.position != write.entry.position) {
                    if (r == w && dst.allocate) dst.slot = i;
                    continue;
                }
                const bool changed = old.entry.target != write.entry.target || old.entry.type != write.entry.type ||
                                     old.entry.ras != write.entry.ras || old.entry.carry != write.entry.carry;
                dst = {r, i, changed || bool(row.dirty & (1u << i)), false};
            }
        }
    }
    for (unsigned w = 0; w < 4; ++w) if (drain[w]) pending[w].dirty &= pending[w].dirty - 1;
    for (unsigned w = 0; w < 4; ++w) {
        const auto dst = destinations[w];
        if (!dst.update) continue;
        auto& row = pending[dst.row];
        row.entries[dst.slot] = incoming[w];
        row.dirty |= 1u << dst.slot;
        row.valid |= 1u << dst.slot;
        if (dst.allocate) row.plru.touch(dst.slot);
    }
}

void MainBtb::Bank::advance(unsigned align, unsigned bank, const Input& in, unsigned init, bool reset,
                            bool read, unsigned readSet, int winner,
                            const std::array<EntryWrite,4>& write, const Counts& counts) {
    const unsigned base = 20 * align + 5 * bank;
    const bool lowRead = (in.lowRead[align] >> bank) & 1;
    const bool ready = init >= 256 && !read;
    std::array<bool,4> drain{};
    for (unsigned w = 0; w < 4; ++w) {
        const auto& row = pending[w];
        const EntryWrite queued = row.dirty ? row.entries[std::countr_zero(row.dirty)] : EntryWrite{};
        auto& saved = snapshot[w];
        const auto state = phase[w];
        const bool start = state == Eviction::Idle && queued.valid && !queued.direct;
        EntryRam::Access port{};
        port.read = read || start;
        port.readSet = read ? readSet : queued.set;
        const bool store = state == Eviction::Store || winner == int(w);
        port.write = !port.read && (store || (state == Eviction::Idle && queued.valid && queued.direct));
        port.writeSet = state == Eviction::Idle ? queued.set : saved.set;
        port.writeMask = unsigned(port.write);
        port.data[0] = (state == Eviction::Idle ? queued.entry : saved.incoming).pack();
        drain[w] = state == Eviction::Idle && queued.valid && (queued.direct ? ready : !read);
        if (start && !read) {
            phase[w] = Eviction::Read;
            saved = {queued.set, bank, {}, queued.entry};
        } else if (state == Eviction::Read) {
            saved.evicted = Entry::unpack(ram[w].response()[0]);
            phase[w] = Eviction::Send;
        } else if (store) {
            phase[w] = ready ? Eviction::Idle : Eviction::Store;
        }
        const auto& b = in.bist[base + w];
        EntryRam::Test test{{b.data}, b.address, b.mask, b.access, b.read, b.write, b.selected, b.hold};
        const bool gate = (b.gate & 1) || ((b.gate & 2) &&
            (init < 256 || lowRead || start || store || (state == Eviction::Idle && queued.valid && queued.direct)));
        ram[w].advance(gate, reset, init, port, test);
    }
    if (winner >= 0) lastWay = winner;
    buffer(drain);
    incoming = write;
    const auto& b = in.bist[base + 4];
    const auto& queued = count ? fifo[head] : counts;
    CounterRam::Access access{};
    access.read = read;
    access.readSet = readSet;
    access.write = !read && queued.mask;
    access.writeSet = queued.set;
    access.writeMask = queued.mask;
    CounterRam::Test test{{}, b.address, b.mask, b.access, b.read, b.write, b.selected, b.hold};
    for (unsigned w = 0; w < 4; ++w) {
        access.data[w] = queued.value[w];
        test.data[w] = (b.data >> (2 * w)) & 3;
    }
    const bool gate = (b.gate & 1) || ((b.gate & 2) && (init < 256 || lowRead || queued.mask));
    counters.advance(gate, reset, init, access, test);
    const bool flow = ready && !count;
    if (ready && count) { --count; head = (head + 1) % 4; }
    if (counts.mask && !flow && count < 4) { fifo[(head + count) % 4] = counts; ++count; }
}

void MainBtb::Bank::reset() {
    lastWay = head = count = 0;
    pending = {};
    incoming = {};
    phase = {};
    snapshot = {};
    for (auto& r : ram) r.reset();
    counters.reset();
}

} // namespace xs_bpu::cmodel
