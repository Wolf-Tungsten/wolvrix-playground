#pragma once
#include "runtime.hpp"
#include <algorithm>
#include <bit>

namespace xs_bpu {
// Four shadows per write port. All lookups in one request see the old entries;
// a later port has priority when two requests pick the same destination.
template<class Layout>
class WriteBuffer {
    static constexpr unsigned Rows = Layout::rows;
    static constexpr unsigned Width = Layout::width;
    using Entry = Bits<Width>;
    struct Row {
        Entry entries[4]{};
        unsigned char valid{}, dirty{}, plru{};
    };
    Row rows[Rows]{};
    using Request = Bits<1+Rows*(3+Width)>;
    using Response = Bits<Rows*(1+Width)>;

    static unsigned head(unsigned dirty) {
        return std::countr_zero(dirty | 8u);
    }
    static unsigned victim(unsigned plru) {
        const unsigned half = plru >> 2;
        return 2*half + ((plru >> half) & 1u);
    }
    static unsigned touch(unsigned plru, unsigned way) {
        const unsigned half = way >> 1;
        return (plru & ~(1u << 2) & ~(1u << half)) |
               ((half ^ 1u) << 2) | ((1u ^ (way & 1u)) << half);
    }

public:
    Response output{};
    void advance(Request request) {
        if (request & 1u) {
            *this = {};
            return;
        }
        unsigned writes = 0, reads = 0, taken = 0;
        for (unsigned p=0; p<Rows; ++p) {
            const unsigned control = 1 + p*(3+Width);
            writes |= unsigned((request >> control) & 1u) << p;
            reads |= unsigned((request >> (control+1)) & 1u) << p;
            taken |= unsigned((request >> (control+2)) & 1u) << p;
        }
        unsigned dirty[Rows];
        bool changed = false;
        for (unsigned r=0; r<Rows; ++r) {
            dirty[r] = rows[r].dirty;
            if ((reads >> r & 1u) && dirty[r]) {
                dirty[r] &= dirty[r]-1;
                changed = true;
            }
        }
        if (!changed && !writes) return;
        struct Update { unsigned row, way; Entry data; bool valid, touch; };
        Update updates[Rows]{};
        for (unsigned p=0; p<Rows; ++p) {
            if (!(writes & (1u << p))) continue;
            Entry data = request >> (1+p*(3+Width)+3);
            const Entry key = data & (Layout::tag | Layout::set);
            bool hit = false, hit_dirty = false, same_set = false;
            unsigned hit_row = 0, hit_way = 0, same_way = 0;
            for (unsigned r=0; r<Rows; ++r) {
                for (unsigned valid=rows[r].valid; valid; valid &= valid-1) {
                    unsigned w = std::countr_zero(valid);
                    Entry old = rows[r].entries[w];
                    if (r==p && ((old^data)&Layout::set)==0) {
                        same_set = true;
                        same_way = w;
                    }
                    if ((old & (Layout::tag | Layout::set)) == key) {
                        hit = true;
                        hit_row = r;
                        hit_way = w;
                    }
                }
            }
            const unsigned row = hit ? hit_row : p;
            const unsigned way = hit ? hit_way : same_set ? same_way :
                           rows[row].dirty == 15 ? victim(rows[row].plru) : head(15 ^ rows[row].dirty);
            Entry old = rows[row].entries[way];
            hit_dirty = hit && ((rows[row].dirty & (1u << way)) != 0);
            if constexpr (Layout::ways != 0) {
                if (hit) {
                    Entry merged = old;
                    for (unsigned w=0; w<Layout::ways; ++w) {
                        if ((data >> (Layout::mask_offset+w)) & 1u) {
                            Entry mask = (Entry(63) << (Layout::data_offset+6*w)) |
                                         (Entry(1) << (Layout::mask_offset+w));
                            merged = (merged & ~mask) | (data & mask);
                        }
                    }
                    data = merged;
                }
            }
            if constexpr (Layout::counter >= 0) {
                if (hit) {
                    unsigned count = unsigned(old >> Layout::counter) & 7;
                    count = taken >> p & 1u ? std::min(7u,count+1) : count-(count!=0);
                    data = (data & ~(Entry(7)<<Layout::counter)) | (Entry(count)<<Layout::counter);
                }
            }
            bool replace = !hit || hit_dirty || Layout::counter >= 0 || ((data^old) & Layout::compare) != 0;
            updates[p] = {row,way,data,replace,!hit};
        }
        for (const auto& u: updates) {
            if (!u.valid && !u.touch) continue;
            Row& row = rows[u.row];
            if (u.valid) {
                row.entries[u.way] = u.data;
                row.valid |= 1u << u.way;
                dirty[u.row] |= 1u << u.way;
            }
            if (u.touch) row.plru = touch(row.plru,u.way);
        }
        output = 0;
        for (unsigned r=0; r<Rows; ++r) {
            Row& row = rows[r];
            row.dirty = dirty[r];
            const Response entry = row.entries[head(dirty[r])];
            output |= ((entry << 1) | Response(dirty[r]!=0)) << (r*(Width+1));
        }
    }
};
} // namespace xs_bpu
