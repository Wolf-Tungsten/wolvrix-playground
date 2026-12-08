#ifdef SSIT_VERILATOR
#include "VSsitValidPair.h"
using Model = VSsitValidPair;
#else
#include "grhsim_SsitValidPair.hpp"
using Model = GrhSIM_SsitValidPair;
#endif
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>

struct Write {
    unsigned address;
    bool enabled, data;
};
struct Request {
    unsigned ren{};
    std::array<unsigned, 8> address{};
    std::array<Write, 2> writes{};
};

struct Oracle {
    std::array<bool, 1024> cells{};
    std::array<unsigned, 8> addresses{};
    std::array<Write, 2> pending{};
    bool clock{}, reset{};
    unsigned checks{}, same_address{}, bypass_withdrawals{};

    unsigned output() const {
        unsigned result = 0;
        for (unsigned i = 0; i < addresses.size(); ++i) {
            const auto addr = addresses[i];
            const bool a = pending[0].enabled && pending[0].address == addr;
            const bool b = pending[1].enabled && pending[1].address == addr;
            const bool value = (a || b) ? (a && pending[0].data) || (b && pending[1].data) : cells[addr];
            result |= unsigned(value) << i;
        }
        return result;
    }

    void drive(Model &dut, bool clk, bool rst, const Request &in) {
        const unsigned old = output();
        const bool rising = clk && !clock;
        if (rising) {
            const auto a = pending[0], b = pending[1];
            if (a.enabled) cells[a.address] = a.data;
            if (b.enabled) cells[b.address] = b.data || (a.enabled && a.address == b.address && a.data);
            same_address += a.enabled && b.enabled && a.address == b.address;
            for (unsigned i = 0; i < addresses.size(); ++i)
                if ((in.ren >> i) & 1) addresses[i] = in.address[i];
            pending = in.writes;
        }
        if (rst && (!reset || rising)) {
            for (auto &w : pending) w.enabled = false;
            bypass_withdrawals += !rising && output() != old;
        }
        reset = rst;
        clock = clk;
        std::array<std::uint64_t, 2> reads{};
        for (unsigned i = 0; i < addresses.size(); ++i)
            reads[i / 4] |= std::uint64_t(in.address[i]) << (16 * (i % 4));
        dut.clock = clk;
        dut.reset = rst;
        dut.ren = in.ren;
        dut.read03 = reads[0];
        dut.read47 = reads[1];
        const auto encode = [](Write w) { return w.address | (unsigned(w.data) << 10) | (unsigned(w.enabled) << 11); };
        dut.writes = encode(in.writes[0]) | (encode(in.writes[1]) << 16);
        dut.eval();
        ++checks;
        if (dut.rtl_data != output() || dut.cpp_data != output()) {
            std::fprintf(stderr, "check=%u clk=%u reset=%u expected=%02x rtl=%02x cpp=%02x\n",
                         checks, clk, rst, output(), unsigned(dut.rtl_data), unsigned(dut.cpp_data));
            std::exit(1);
        }
    }
};

int main() {
#ifdef SSIT_VERILATOR
    Model first("first"), second("second");
#else
    Model first, second;
    first.init();
    second.init();
#endif
    std::array<Model *, 2> models{&first, &second};
    std::array<Oracle, 2> reference{};
    std::mt19937_64 random(0x55172026);
    for (unsigned cycle = 0; cycle < 60000; ++cycle) {
        for (unsigned d = 0; d < models.size(); ++d) {
            auto &r = reference[d];
            auto &m = *models[d];
            Request in;
            const unsigned row = cycle < 4096 ? cycle % 1024 : random() % 1024;
            in.ren = cycle < 4096 ? 255 : random() & 255;
            for (unsigned p = 0; p < 8; ++p)
                in.address[p] = p < 2 || cycle % 3 == 0 ? row : random() % 1024;
            in.writes[0] = {row, cycle < 4096 || bool(random() & 1),
                            cycle < 4096 ? bool(((cycle / 1024) ^ row ^ d) & 1) : bool(random() & 1)};
            in.writes[1] = {unsigned(cycle % 2 ? random() % 1024 : row), cycle >= 4096 && bool(random() & 1),
                            bool(random() & 1)};
            r.drive(m, false, false, in);
            const bool edge_reset = cycle >= 4096 && cycle % 29 == 0;
            r.drive(m, true, edge_reset, in);
            // Raw requests can change while the clock stays high.
            in.ren ^= 255;
            for (auto &addr : in.address) addr ^= 1023;
            for (auto &w : in.writes) { w.address ^= 1023; w.enabled = !w.enabled; w.data = !w.data; }
            const bool high_reset = cycle >= 4096 && cycle % 11 == 0;
            r.drive(m, true, high_reset, in);
            r.drive(m, true, false, in);
            const bool low_reset = cycle >= 4096 && cycle % 13 == 0;
            r.drive(m, false, low_reset, in);
        }
    }
    for (const auto &r : reference)
        if (!r.same_address || !r.bypass_withdrawals) return 1;
    std::printf("PASS 2 instances x 60000 rising edges, %u pin comparisons, %u committed double writes to one address, %u observable asynchronous bypass withdrawals\n",
                reference[0].checks + reference[1].checks,
                reference[0].same_address + reference[1].same_address,
                reference[0].bypass_withdrawals + reference[1].bypass_withdrawals);
}
