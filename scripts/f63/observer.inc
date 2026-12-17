// Included in one TU of the diagnostic model. Each worker has a single simulator.
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace {
struct Link {
    unsigned cell, producer, reader, column;
};
constexpr Link links[] = {
    /* D26_LINKS */
};
struct SlotCount {
    unsigned visits[3], initial, reentry, forwarded, appended, last;
};
struct CellCount {
    unsigned changed, readRounds, reads, lastRead;
    std::uint8_t old;
};
constexpr unsigned columns = /* D26_COLUMNS */;
constexpr unsigned block = 4096;
constexpr unsigned slots = 98799;
constexpr unsigned cells = 266861;
SlotCount stats[slots]{};
CellCount values[cells]{};
unsigned owner[cells]{}, bitColumn[slots]{}, readerColumn[cells]{};
unsigned beginLink[slots + 1]{}, touched[std::size(links)]{};
unsigned evals, steps, repeats, events, current, loaded, initialBits, ntouched;
bool reentry;
std::uint8_t entry[12352]{};
const std::uint8_t* storage;
// Dense independent time series, with bit 0 the earliest round in each word.
// The detailed stream is only archived by CPU 2. All workers count all links.
std::uint64_t bits[columns][block / 64]{};
std::FILE* stream;

std::FILE* output(const char* name) {
    auto* f = std::fopen(name, "wb");
    if (!f) std::abort();
    return f;
}
void closeFile(std::FILE* f) {
    if (std::fclose(f)) std::abort();
}
void flushBlock() {
    if (stream && std::fwrite(bits, sizeof(bits), 1, stream) != 1) std::abort();
    std::memset(bits, 0, sizeof(bits));
}
void mark(unsigned column) {
    const unsigned bit = (steps - 1) % block;
    bits[column][bit / 64] |= 1ULL << (bit % 64);
}
void saveObservation() {
    if (steps % block) flushBlock();
    if (stream) closeFile(stream);
    auto* file = output("d26-rounds.tsv");
    std::fprintf(file, "evals\tsteps\tevents\treentry\tcolumns\n%u\t%u\t%u\t%u\t%u\n",
                 evals, steps, events, repeats, columns);
    closeFile(file);
    file = output("d26-slots.tsv");
    std::fprintf(file, "slot\tsingle\tmask\tsparse\tinitial\treentry\tforwarded\tappended\n");
    for (unsigned i = 0; i < slots; ++i) {
        const auto& s = stats[i];
        std::fprintf(file, "%u\t%u\t%u\t%u\t%u\t%u\t%u\t%u\n", i, s.visits[0], s.visits[1],
                     s.visits[2], s.initial, s.reentry, s.forwarded, s.appended);
    }
    closeFile(file);
    file = output("d26-cells.tsv");
    std::fprintf(file, "cell\tchanged\tread_rounds\treads\n");
    for (const auto& l : links) {
        const auto& c = values[l.cell];
        std::fprintf(file, "%u\t%u\t%u\t%u\n", l.cell, c.changed, c.readRounds, c.reads);
    }
    closeFile(file);
}
void setup() {
    if (auto* f = std::fopen("cpu", "r")) {
        if (std::getc(f) == '2') stream = output("d26-bits.bin");
        closeFile(f);
    }
    unsigned pos = 0;
    for (unsigned i = 0; i < slots; ++i) {
        beginLink[i] = pos;
        while (pos < std::size(links) && links[pos].producer == i) {
            const auto& l = links[pos++];
            owner[l.cell] = l.reader + 1;
            readerColumn[l.cell] = l.column;
        }
    }
    beginLink[slots] = pos;
    if (pos != std::size(links)) std::abort();
    /* D26_SLOTS */
    if (std::atexit(saveObservation)) std::abort();
}
} // namespace

void d26Eval() {
    if (++evals == 1) setup();
}
void d26Begin(unsigned round, bool hasEvent, const std::uint8_t* active, const std::uint8_t* pool) {
    ++steps;
    reentry = round != 0;
    repeats += reentry;
    events += hasEvent;
    if (evals == 1) mark(0);
    if (reentry) mark(1);
    if (hasEvent) mark(2);
    std::memcpy(entry, active, sizeof(entry));
    storage = pool;
    loaded = slots;
    ntouched = 0;
}
void d26Byte(unsigned byte, unsigned active) {
    loaded = byte;
    initialBits = active;
}
void d26Visit(unsigned slot, unsigned kind) {
    if (slot >= slots || stats[slot].last == steps) std::abort();
    current = slot;
    auto& s = stats[slot];
    s.last = steps;
    ++s.visits[kind];
    s.initial += evals == 1;
    s.reentry += reentry;
    const auto byte = slot / 8, mask = 1U << (slot % 8);
    const bool appended = loaded == byte && !(initialBits & mask);
    const bool forwarded = !appended && !(entry[byte] & mask);
    s.appended += appended;
    s.forwarded += forwarded;
    if (const auto col = bitColumn[slot]) {
        mark(col);
        if (forwarded) mark(col + 1);
        if (appended) mark(col + 2);
    }
    for (auto j = beginLink[slot]; j < beginLink[slot + 1]; ++j) {
        touched[ntouched++] = j;
        values[links[j].cell].old = storage[links[j].cell];
    }
}
std::uint8_t& d26Read(std::uint8_t& value) {
    const auto cell = &value - storage;
    if (owner[cell] == current + 1) {
        auto& c = values[cell];
        ++c.reads;
        if (c.lastRead != steps) {
            c.lastRead = steps;
            ++c.readRounds;
            if (const auto col = readerColumn[cell]) mark(col + 1);
        }
    }
    return value;
}
void d26End() {
    for (unsigned i = 0; i < ntouched; ++i) {
        const auto& l = links[touched[i]];
        auto& c = values[l.cell];
        if (c.old != storage[l.cell]) {
            ++c.changed;
            if (l.column) mark(l.column);
        }
    }
    if (!(steps % block)) flushBlock();
}
