// D27 sideband observer. One simulator per process. No model writes.
#include <cstdio>
#include <cstdlib>

namespace {
constexpr unsigned slots = 98799;
constexpr unsigned cells = 266861;
constexpr unsigned controls[] = {/* CONTROLS */};
struct Gate {
    unsigned slot, count, invert, extra, cell[4];
};
constexpr Gate gates[] = {
    /* GATES */
};
constexpr unsigned publishers[] = {/* PUBLISHERS */};
// A straight-line region has a row for each parameter row. Its references
// point to the different gates of the local assignments in that row.
constexpr unsigned offsets[] = {/* OFFSETS */};
constexpr unsigned refs[] = {/* REFS */};

struct History {
    unsigned count[6]{};
    void save(std::FILE* f) const {
        for (auto c : count) std::fprintf(f, "\t%u", c);
    }
};
struct Visit {
    unsigned last, visits, lastCheck, checks, lastYes, yes;
};
struct Write {
    History history;
    unsigned owner, last;
    bool enabled;
};
struct Measure {
    History visits, edges;
    unsigned current, bits, marked, overlap, added, toggles, signals, absent;
    bool dirty;
};
Visit visits[slots]{};
Write writes[/* WRITES */]{};
Measure stats[std::size(gates)]{};
History work[std::size(refs)]{};
unsigned blocks[std::size(offsets) - 1]{};
unsigned head[slots]{}, nextGate[std::size(gates)]{}, seen[std::size(gates)]{};
unsigned evals, steps, events, repeats, edges, slot, row, used;
const std::uint8_t* pool;
std::uint8_t previous[cells]{};
bool mainEdge;
constexpr const char* columns = "\tll\tlh\thl\thh\tfirst_low\tfirst_high";

unsigned bits(const Gate& g, const std::uint8_t* data) {
    unsigned b = g.invert;
    for (unsigned i = 0; i < g.count; ++i) b ^= unsigned(data[g.cell[i]]) << i;
    return b;
}
unsigned phase(bool old, bool value, bool first) {
    return (first ? 4U : 2U * old) + value;
}
std::FILE* openReport(const char* name) {
    auto* f = std::fopen(name, "wb");
    if (!f) std::abort();
    return f;
}
void finish(std::FILE* f) {
    if (std::ferror(f) || std::fclose(f)) std::abort();
}
void saveReports() {
    auto* f = openReport("d27-rounds.tsv");
    std::fprintf(f, "evals\tsteps\tevents\treentry\tedges\n%u\t%u\t%u\t%u\t%u\n",
                 evals, steps, events, repeats, edges);
    finish(f);
    f = openReport("d27-slots.tsv");
    std::fprintf(f, "slot\tvisits\twith_check\twith_yes\n");
    for (unsigned i = 0; i < slots; ++i) {
        const auto& v = visits[i];
        std::fprintf(f, "%u\t%u\t%u\t%u\n", i, v.visits, v.checks, v.yes);
    }
    finish(f);
    f = openReport("d27-writes.tsv");
    std::fprintf(f, "id\tslot%s\n", columns);
    for (unsigned i = 0; i < std::size(writes); ++i) {
        const auto& w = writes[i];
        if (!w.last) continue;
        std::fprintf(f, "%u\t%u", i, w.owner);
        w.history.save(f);
        std::fprintf(f, "\n");
    }
    finish(f);
    f = openReport("d27-gates.tsv");
    std::fprintf(f, "id%s\tedge_ll\tedge_lh\tedge_hl\tedge_hh\tedge_first_low\tedge_first_high"
                 "\tmarked\toverlap\tadded\tdirty\ttoggles\tsignals\tabsent\n", columns);
    for (unsigned i = 0; i < std::size(stats); ++i) {
        const auto& s = stats[i];
        std::fprintf(f, "%u", i);
        s.visits.save(f);
        s.edges.save(f);
        std::fprintf(f, "\t%u\t%u\t%u\t%u\t%u\t%u\t%u\n", s.marked, s.overlap, s.added,
                     unsigned(s.dirty), s.toggles, s.signals, s.absent);
    }
    finish(f);
    f = openReport("d27-work.tsv");
    std::fprintf(f, "id\tvisits%s\n", columns);
    for (unsigned i = 0; i < std::size(blocks); ++i) {
        for (unsigned j = offsets[i]; j < offsets[i + 1]; ++j) {
            std::fprintf(f, "%u\t%u", j, blocks[i]);
            work[j].save(f);
            std::fprintf(f, "\n");
        }
    }
    finish(f);
    f = openReport("d27-blocks.tsv");
    std::fprintf(f, "id\tvisits\n");
    for (unsigned i = 0; i < std::size(blocks); ++i)
        std::fprintf(f, "%u\t%u\n", i, blocks[i]);
    finish(f);
}
} // namespace

void d27Eval() {
    if (++evals != 1) return;
    for (unsigned i = 0; i < std::size(gates); ++i) {
        unsigned& first = head[gates[i].slot];
        nextGate[i] = first;
        first = i + 1;
    }
    if (std::atexit(saveReports)) std::abort();
}
void d27Begin(unsigned round, bool hasEvent, const std::uint8_t* data) {
    ++steps;
    events += hasEvent;
    repeats += round != 0;
    pool = data;
    mainEdge = hasEvent && pool[262136];
    slot = slots;
    used = 0;
}
void d27Visit(unsigned index, unsigned param) {
    if (index >= slots || visits[index].last == steps) std::abort();
    slot = index;
    row = param;
    auto& v = visits[slot];
    v.last = steps;
    ++v.visits;
    for (auto link = head[slot]; link; link = nextGate[link - 1]) {
        if (!mainEdge) std::abort();
        const auto i = link - 1;
        const auto& g = gates[i];
        auto& s = stats[i];
        seen[used++] = i;
        s.bits = bits(g, pool);
        s.current = phase(bits(g, previous), s.bits, !edges);
        ++s.visits.count[s.current];
    }
}
void d27Work(unsigned base) {
    const auto id = base + row;
    if (id >= std::size(blocks)) std::abort();
    ++blocks[id];
    for (unsigned j = offsets[id]; j < offsets[id + 1]; ++j) {
        if (gates[refs[j]].slot != slot) std::abort();
        ++work[j].count[stats[refs[j]].current];
    }
}
void d27Select(unsigned base, bool enabled) {
    const auto id = base + row;
    if (id >= std::size(writes) || slot >= slots) std::abort();
    auto& w = writes[id];
    if ((w.last && w.owner != slot) || w.last == steps) std::abort();
    ++w.history.count[phase(w.enabled, enabled, !w.last)];
    w.enabled = enabled;
    w.owner = slot;
    w.last = steps;
    auto& v = visits[slot];
    if (v.lastCheck != steps) {
        v.lastCheck = steps;
        ++v.checks;
    }
    if (enabled && v.lastYes != steps) {
        v.lastYes = steps;
        ++v.yes;
    }
}
void d27End() {
    if (!mainEdge) return;
    for (unsigned k = 0; k < used; ++k) {
        const auto i = seen[k];
        if (stats[i].bits != bits(gates[i], pool)) std::abort();
    }
    // Sample even when the producer was NOT dispatched. A skipped visit
    // makes its output dirty until the first subsequent enabled edge.
    for (unsigned i : publishers) {
        const auto& g = gates[i];
        auto& s = stats[i];
        const auto old = bits(g, previous), now = bits(g, pool);
        const auto p = phase(old, now, !edges);
        ++s.edges.count[p];
        const bool visit = visits[g.slot].last == steps;
        if (edges) {
            if (const unsigned changed = (old ^ now) & g.extra) {
                s.toggles += __builtin_popcount(changed);
                ++s.signals;
                s.absent += !visit;
            }
            if (visit && !now && !s.dirty) {
                s.dirty = true;
                ++s.marked;
            }
            if (now && s.dirty) {
                if (old) std::abort();
                s.overlap += visit;
                s.added += !visit;
                s.dirty = false;
            }
        }
    }
    for (auto c : controls) previous[c] = pool[c];
    ++edges;
}
