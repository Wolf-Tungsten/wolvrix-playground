#include "grhsim_WideTop.hpp"
#include "fstapi.h"

#include <cstdio>
#include <cstring>
#include <memory>
#include <sstream>
#include <string>
#include <type_traits>

constexpr unsigned width = TEST_WIDTH;
using Bits = unsigned _BitInt((width + 63) / 64 * 64);
static_assert(std::is_same_v<decltype(GrhSIM_WideTop::din), Bits>);
static_assert(std::is_same_v<decltype(GrhSIM_WideTop::dout), Bits>);

bool check_trace(const char* path) {
    std::unique_ptr<fstReaderContext, decltype(&fstReaderClose)> file(fstReaderOpen(path), fstReaderClose);
    if (!file) return false;
    while (const auto* item = fstReaderIterateHier(file.get())) {
        if (item->htyp != FST_HT_VAR || std::strcmp(item->u.var.name, "dout") != 0) continue;
        if (item->u.var.length != width) return false;
        std::string buffer(width + 1, '\0');
        auto sample = [&](unsigned time, char high, const char* low) {
            const auto* value = fstReaderGetValueFromHandleAtTime(file.get(), time, item->u.var.handle, buffer.data());
            std::string expected(width, '0');
            expected.front() = high;
            expected.replace(width - 8, 8, low);
            return value && expected == value;
        };
        return sample(10, '1', "10100101") && sample(20, '0', "11111111");
    }
    return false;
}

int main(int argc, char** argv) {
    if (argc != 2) return 1;
    GrhSIM_WideTop dut;
    dut.init();
    const Bits top = Bits(1) << (width - 1);
    dut.din = top | Bits(0xa5);
    dut.load = true;
    dut.eval();
    dut.clock = true;
    dut.eval();
    if (dut.dout != dut.din || !dut.high || dut.low != 0xa5) return 1;

    std::stringstream snapshot;
    snapshot.exceptions(std::ios::badbit | std::ios::failbit);
    dut.save_snapshot([&](void* data, std::size_t size) { snapshot.write(static_cast<char*>(data), size); });
    GrhSIM_WideTop restored;
    restored.init();
    restored.load_snapshot([&](void* data, std::size_t size) { snapshot.read(static_cast<char*>(data), size); });
    if (restored.din != dut.din || restored.dout != dut.dout) return 1;

    // The next rising edge must XOR the saved register, including its top bit.
    restored.configure_waveform(true, argv[1]);
    restored.clock = false;
    restored.load = false;
    restored.din = top | Bits(0x5a);
    restored.eval();
    restored.dump_waveform(10);
    restored.clock = true;
    restored.eval();
    restored.dump_waveform(20);
    restored.configure_waveform(false);
    if (restored.dout != Bits(0xff) || restored.high || restored.low != 0xff) return 1;
    if (!check_trace(argv[1])) {
        std::fprintf(stderr, "Incorrect %u-bit dout in FST\n", width);
        return 1;
    }
}
