#include "bpu.hpp"
#include <algorithm>

namespace xs_bpu::cmodel {
namespace {
TestWord readWord(const Inputs& in, Pin p) {
    if (p.width <= 64) return in.get(p);
    return in.get({p.bit,64}) | (TestWord(in.get({p.bit+64,p.width-64})) << 64);
}
void putWord(Outputs& out, Pin p, TestWord value) {
    out.add({p.bit,std::min(p.width,64u)}, std::uint64_t(value));
    if (p.width > 64) out.add({p.bit+64,p.width-64}, std::uint64_t(value >> 64));
}
}

void Bpu::sampleMbist(bool reset, const Inputs& in) {
    namespace t = pins::input::test;
    std::array<Mbist::Command,5> bus{};
    for (unsigned g = 0; g < bus.size(); ++g) {
        auto& c = bus[g];
        c.request = in.get(t::req[g]);
        c.all = in.get(t::all[g]);
        if (!c.request && !c.all) continue;
        c.array = in.get(t::array[g]);
        c.write = in.get(t::writeen[g]);
        c.read = in.get(t::readen[g]);
        c.address = in.get(t::addr[g]);
        c.readAddress = in.get(t::addr_rd[g]);
        c.mask = readWord(in, t::be[g]);
        c.data = readWord(in, t::indata[g]);
    }
    mbist_.advance(reset, bus);
}

void Bpu::routeTestPorts(Access& a, const Inputs& in, const LowPhase& low) const {
    namespace l = pins::low;
    namespace ram = pins::input::sram;
    const auto lowClock = [&](unsigned n) { return bool(low.get({l::cgen.bit+n,1})); };
    for (unsigned n = 0; n < Mbist::portCount; ++n) {
        const auto b = mbist_.port(n);
        const bool hold = in.get(ram::ram_hold[n]);
        const bool forced = lowClock(n) || (b.access && (b.read || b.write));
        const unsigned gate = unsigned(forced) + 2 * unsigned(!b.access);
        if (n < 8) {
            auto& test = a.ahead.tests[n];
            test.forceClock = forced;
            test.normalClock = !b.access;
            auto& bus = test.bus;
            bus = {{}, b.readAddress, unsigned(b.mask) & 3u, b.access, b.read, b.write, b.selected, hold};
            if (b.write) {
                constexpr auto mask = (std::uint64_t{1} << 56) - 1;
                bus.data = {std::uint64_t(b.data) & mask, std::uint64_t(b.data >> 56) & mask};
            }
        } else if (n < 16) {
            const auto i = n-8;
            a.microTage.gate[i] = gate;
            a.microTage.bist[i] = {{{std::uint64_t(b.data) & 0x3ffff}}, b.readAddress,
                                   1, b.access, b.read, b.write, b.selected, hold};
        } else if (n < 56) {
            const unsigned i=n-16;
            auto mask = i%5 == 4 ? 255 : (std::uint64_t{1} << 46)-1;
            a.main.bist[i] = {std::uint64_t(b.data) & mask, b.readAddress, unsigned(b.mask) & 15u,
                              gate, b.access, b.read, b.write, b.selected, hold};
        } else if (n < 184) {
            const unsigned i = n-56;
            a.tageLow.gate[i] = {forced,!b.access};
            a.tageTest[i] = {b.readAddress, unsigned(b.data) & (i%16 < 8 ? 0x1ffffu : 0xffffu), unsigned(b.mask) & 255u,
                             b.access,b.read,b.write,b.selected,hold};
        } else {
            const unsigned i = n-184;
            a.indirect.tests[i] = b;
            a.indirect.lowNormal |= unsigned(!b.access) << i;
            a.indirect.lowTest |= unsigned(forced) << i;
            a.indirect.hold |= unsigned(hold) << i;
        }
    }
}

void Bpu::sramAccess(Access& a, const Inputs& in, const LowPhase& low) const {
    namespace l = pins::low;
    namespace t = pins::input::test;
    namespace ram = pins::input::sram;
    const unsigned pc = low.get(l::pc), previous = low.get(l::oldFold);
    const bool fetch = low.get(l::fire0);
    const auto lowClock = [&](unsigned n) { return bool(low.get({l::cgen.bit+n,1})); };
    // With inactive test buses the SRAMs share their normal clock policy.
    // Avoid decoding 194 individual addresses, masks and broadcast pins.
    bool test = low.any(l::cgen) || in.any({ram::ram_hold[0].bit, pins::inputBits-ram::ram_hold[0].bit});
    for (unsigned g = 0; g < 5; ++g) test |= mbist_.channel(g).request;
    if (test) {
        a.tageLow.testMode = true;
        routeTestPorts(a, in, low);
    } else {
        for (auto& port : a.ahead.tests) port.normalClock = true;
        a.microTage.gate.fill(2);
        for (auto& port : a.main.bist) port.gate = 2;
        a.tageLow.gate.fill({false,true});
        a.indirect.lowNormal = 1023;
    }
    a.ahead.lowReadMask = fetch && ctrl_.ahead ? 1u << (((pc << 1) ^ previous) & 3) : 0;
    a.microTage.lowReadBank.fill((pc ^ previous) & 3);
    for (unsigned i = 0; i < 2; ++i) {
        unsigned addr = ((pc >> 4) & 1) == i ? pc : pc+16;
        a.main.lowRead[i] = fetch && ctrl_.main ? 1u << ((addr >> 5) & 3) : 0;
    }
    a.indirect.lowReadBanks = ctrl_.indirect && low.get(l::fire1) ? 1u << (indirect_.requestPc() & 1) : 0;
    const unsigned pred = low.get(l::predBanks), train = low.get(l::trainBanks);
    for (unsigned i = 0; i < 8; ++i) {
        unsigned mask = fetch && ctrl_.tage ? 1u << ((pred >> (2*i)) & 3) : 0;
        if (low.get(l::tageTrain)) mask |= 1u << ((train >> (2*i)) & 3);
        a.tageLow.readMask[i] = mask;
    }

    const unsigned ack = low.get(l::scAck), scTest = low.get(l::scTest);
    a.scClocks = (~ack & 0xffff) << 16;
    for (unsigned n = 0; n < 16; ++n) {
        const unsigned bit = 1u << n;
        const bool common = n >= 4 && n < 12;
        const bool predReq = fetch && ctrl_.sc && (!common || low.get(l::commonValid)) && (pc & 1) == n%2;
        const bool trainReq = low.get(l::scTrain) && (!common || low.get(l::trainHistory)) && low.get(l::scTrainBank) == n%2;
        if (lowClock(194+n) || ((ack & bit) ? bool(scTest & bit) : predReq || trainReq)) a.scClocks |= bit;
        auto& b = a.scTest[n];
        const unsigned g = n+5;
        b.hold = in.get(ram::ram_hold[194+n]);
        b.ack = in.get(t::ack[g]);
        if (!b.ack) continue;
        b.read = in.get(t::re[g]);
        b.write = in.get(t::we[g]);
        b.selected = in.get(t::selectedOH[g]);
        b.address = in.get(t::addr_rd[g]) & 127;
        b.mask = in.get(t::wmask[g]);
        if (b.write && b.selected) {
            for (unsigned bits=b.mask; bits; bits &= bits-1) {
                const unsigned w = std::countr_zero(bits);
                const unsigned raw = in.get({t::wdata[g].bit+6*w,6});
                b.data[w] = int(raw ^ 32) - 32;
            }
        }
    }
}

void Bpu::publishSram(Outputs& out) const {
    namespace t = pins::output::test;
    for (unsigned g = 0; g < 5; ++g) {
        out.add(t::ack[g],mbist_.channel(g).request);
        const int n = mbist_.readPort(g);
        if (n < 0) continue;
        TestWord data{};
        if (n < 8) {
            const auto& pair = ahead_.testResponse(n);
            data = pair[0] | (TestWord(pair[1]) << 56);
        } else if (n < 16) data = microTage_.testData(n-8);
        else if (n < 56) data = main_.testData(n-16);
        else if (n < 184) data = tage_.testRead(n-56);
        else data = indirect_.testData(n-184);
        putWord(out,t::outdata[g],data);
    }
    for (unsigned n = 0; n < 16; ++n) {
        const auto p = t::rdata[5+n];
        const auto& row = sc_.testRead(n);
        for (unsigned w = 0; w < p.width/6; ++w)
            out.add({p.bit+6*w,6}, unsigned(row[w]));
    }
}
} // namespace xs_bpu::cmodel
