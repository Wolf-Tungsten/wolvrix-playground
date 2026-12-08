#include "VCheck.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <random>

int main() {
    VCheck dut;
    std::mt19937 random(0x524f42);
    constexpr unsigned Rows = 160, Ports = 37;
    constexpr unsigned Exhaustive = Rows * 2 * Ports;
    constexpr unsigned Pairs = Ports * Ports;
    constexpr unsigned Count = Exhaustive + Pairs + 50000;
    for (unsigned clock = 0; clock < Count; ++clock) {
        unsigned same = random() % (2 * Rows);
        dut.gate = clock < Exhaustive + Pairs || (random() & 3);
        for (unsigned p = 0; p < Ports; ++p) {
            unsigned slot = random() % 512;
            bool valid = random() & 1;
            unsigned alloc = random() & 3;
            if (clock < Exhaustive) {
                slot = clock / Ports;
                valid = p == clock % Ports;
                alloc = 1;
            } else if (clock < Exhaustive + Pairs) {
                const auto pair = clock - Exhaustive;
                slot = same;
                valid = p == pair / Ports || p == pair % Ports;
                alloc = 1;
            } else {
                switch (clock % 8) {
                case 0: valid = false; break;
                case 1: slot = same; valid = true; alloc = 1; break;
                case 2: slot = (same & ~1u) | (p & 1); break;
                case 3: slot = (same + p % 4) % (Rows * 2); break;
                default: break;
                }
            }
            const unsigned record = slot | (unsigned(valid) << 9) | (alloc << 10);
            if (p % 2 == 0) dut.req[p / 2] = record;
            else dut.req[p / 2] |= record << 16;
        }
        for (auto& word : dut.data.m_storage) word = clock % 7 ? random() : 0;
        for (auto& word : dut.lq.m_storage) word = random();
        for (auto& word : dut.sq.m_storage) word = random();
        dut.clock = 0;
        dut.eval();
        for (auto word : dut.bad.m_storage)
            if (word) { std::fprintf(stderr,"old state mismatch cycle=%u\n",clock); return 1; }
        dut.clock = 1;
        dut.eval();
        for (unsigned i = 0; i < 10; ++i) {
            if (dut.bad[i] || dut.bad_enable[i]) {
                std::fprintf(stderr,"cycle=%u rows=%u..%u data=%08x enables=%08x\n",
                             clock,i*32,i*32+31,dut.bad[i],dut.bad_enable[i]);
                return 1;
            }
        }
    }
    std::printf("PASS %u rising edges, 960 enables and 24640 stored bits per edge\n",Count);
}
