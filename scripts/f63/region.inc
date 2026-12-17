// D28 sideband counters. Only CPU 2 archives the per-round bit planes.
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace {
constexpr unsigned watched[] = {/* WATCHED */};
struct Source {
    unsigned slot, column;
};
constexpr Source sources[] = {
    /* SOURCES */
};
constexpr unsigned columns = /* COLUMNS */;
constexpr unsigned slots = 98799;
constexpr unsigned block = 4096;
struct Slot {
    unsigned visits[3], initial, reentry, forwarded, appended, last, column;
};
struct Check {
    unsigned count, changed, last;
};
Slot dispatch[slots]{};
Check checks[std::size(sources)]{};
unsigned evals, steps, events, repeats, edges, loaded, byteBits, current;
bool reentry;
std::uint8_t entry[12352]{};
std::uint64_t bits[columns][block / 64]{};
std::FILE* stream;

std::FILE* output(const char* name) {
    auto* file = std::fopen(name, "wb");
    if (!file) std::abort();
    return file;
}
void closeFile(std::FILE* file) {
    if (std::fclose(file)) std::abort();
}
void flushBlock() {
    if (std::fwrite(bits, sizeof(bits), 1, stream) != 1) std::abort();
    std::memset(bits, 0, sizeof(bits));
}
void mark(unsigned col) {
    const auto bit = (steps - 1) % block;
    bits[col][bit / 64] |= 1ULL << (bit % 64);
}
void saveObservation() {
    if (stream) {
        if (steps % block) flushBlock();
        closeFile(stream);
    }
    auto* file = output("d28-rounds.tsv");
    std::fprintf(file, "evals\tsteps\tevents\treentry\tedges\tcolumns\n%u\t%u\t%u\t%u\t%u\t%u\n",
                 evals, steps, events, repeats, edges, columns);
    closeFile(file);
    file = output("d28-slots.tsv");
    std::fprintf(file, "slot\tsingle\tmask\tsparse\tinitial\treentry\tforwarded\tappended\n");
    for (unsigned i = 0; i < slots; ++i) {
        const auto& s = dispatch[i];
        std::fprintf(file, "%u\t%u\t%u\t%u\t%u\t%u\t%u\t%u\n", i, s.visits[0], s.visits[1],
                     s.visits[2], s.initial, s.reentry, s.forwarded, s.appended);
    }
    closeFile(file);
    file = output("d28-checks.tsv");
    std::fprintf(file, "id\tcount\tchanged\n");
    for (unsigned i = 0; i < std::size(sources); ++i) {
        if (sources[i].slot == slots) continue;
        std::fprintf(file, "%u\t%u\t%u\n", i, checks[i].count, checks[i].changed);
    }
    closeFile(file);
}
} // namespace

void d28Eval() {
    if (++evals != 1) return;
    if (auto* file = std::fopen("cpu", "r")) {
        if (std::getc(file) == '2') stream = output("d28-bits.bin");
        closeFile(file);
    }
    unsigned j = 4;
    for (auto slot : watched) {
        dispatch[slot].column = j;
        j += 3;
    }
    if (std::atexit(saveObservation)) std::abort();
}
void d28Begin(unsigned round, bool hasEvent, const std::uint8_t* active, const std::uint8_t* pool) {
    ++steps;
    reentry = round != 0;
    repeats += reentry;
    events += hasEvent;
    const bool edge = hasEvent && pool[262136];
    edges += edge;
    if (stream) {
        if (evals == 1) mark(0);
        if (reentry) mark(1);
        if (hasEvent) mark(2);
        if (edge) mark(3);
    }
    std::memcpy(entry, active, sizeof(entry));
    loaded = current = slots;
}
void d28Byte(unsigned byte, unsigned mask) {
    loaded = byte;
    byteBits = mask;
}
void d28Visit(unsigned slot, unsigned kind) {
    if (slot >= slots || dispatch[slot].last == steps) std::abort();
    current = slot;
    auto& s = dispatch[slot];
    s.last = steps;
    ++s.visits[kind];
    s.initial += evals == 1;
    s.reentry += reentry;
    const auto byte = slot / 8, mask = 1U << (slot % 8);
    const bool appended = loaded == byte && !(byteBits & mask);
    const bool forwarded = !appended && !(entry[byte] & mask);
    s.appended += appended;
    s.forwarded += forwarded;
    if (stream && s.column) {
        mark(s.column);
        if (forwarded) mark(s.column + 1);
        if (appended) mark(s.column + 2);
    }
}
void d28Check(unsigned base, unsigned row, bool change) {
    const unsigned index = base + row;
    if (index >= std::size(sources) || sources[index].slot != current || checks[index].last == steps)
        std::abort();
    auto& c = checks[index];
    c.last = steps;
    ++c.count;
    c.changed += change;
    if (stream && change && sources[index].column) mark(sources[index].column);
}
void d28End() {
    if (stream && !(steps % block)) flushBlock();
}
