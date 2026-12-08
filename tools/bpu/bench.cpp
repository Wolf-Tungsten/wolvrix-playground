#if defined(XS_BPU_NATIVE_PACKAGE) || defined(XS_BPU_STANDALONE)
#include <array>
#include <cstdint>
namespace xs_bpu {
using Input = std::array<std::uint64_t, (6011 + 63) / 64>;
template<unsigned Width>
std::uint64_t get_bits(const std::uint64_t* words, unsigned bit) {
    const unsigned shift = bit % 64;
    auto value = words[bit / 64] >> shift;
    if (shift + Width > 64) value |= words[bit / 64 + 1] << (64 - shift);
    if constexpr (Width < 64) value &= (std::uint64_t{1} << Width) - 1;
    return value;
}
}
#ifdef XS_BPU_STANDALONE
#include "standalone.hpp"
#include "standalone_checksum.hpp"
#else
#include "grhsim_Bpu.hpp"
#include "native_io.hpp"
#endif
#else
#include "model.hpp"
#endif

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#ifndef XS_BPU_CLOCK_OFFSET
#error XS_BPU_CLOCK_OFFSET must be supplied from the emitted interface
#endif

using namespace xs_bpu;

static void set_bit(Input& input, unsigned offset, bool value) {
    const uint64_t mask = uint64_t(1) << (offset % 64);
    if (value) input[offset / 64] |= mask;
    else input[offset / 64] &= ~mask;
}

static std::vector<Input> read_trace(const std::string& path) {
    std::ifstream trace(path, std::ios::binary);
    if (!trace) throw std::runtime_error("cannot open BPU input trace: " + path);

    std::vector<Input> frames;
    Input frame{};
    while (trace.read(reinterpret_cast<char*>(frame.data()), sizeof(frame))) {
        frames.push_back(frame);
    }
    if (trace.gcount() != 0 || !trace.eof())
        throw std::runtime_error("incomplete BPU input trace: " + path);
    if (frames.empty()) throw std::runtime_error("empty BPU input trace: " + path);
    return frames;
}

int main(int argc, char** argv) {
    try {
        if (argc < 2 || argc > 3)
            throw std::runtime_error("usage: bpu-bench input.trace [cycle_limit]");
        const auto frames = read_trace(argv[1]);
        const std::size_t cycles = argc == 3
            ? std::min(frames.size(), static_cast<std::size_t>(std::stoull(argv[2])))
            : frames.size();
#ifdef XS_BPU_NATIVE_PACKAGE
        auto model = std::make_unique<GrhSIM_Bpu>();
        model->init();
        model->eval();
#elif defined(XS_BPU_STANDALONE)
        auto model = std::make_unique<cmodel::Standalone>();
#else
        auto model = std::make_unique<Model>();
        Output output{};
#endif
        uint64_t checksum = 0;

        const auto begin = std::chrono::steady_clock::now();
        for (std::size_t cycle = 0; cycle < cycles; ++cycle) {
            const Input& input = frames[cycle];
#ifdef XS_BPU_NATIVE_PACKAGE
            drive_inputs(*model, input);
            model->clock = false;
            model->eval();
            model->clock = true;
            model->eval();
            checksum = output_checksum(*model, checksum);
            model->clock = false;
            model->eval();
#elif defined(XS_BPU_STANDALONE)
            cmodel::Inputs pins{input};
            set_bit(pins.words, XS_BPU_CLOCK_OFFSET, false);
            model->eval(pins);
            set_bit(pins.words, XS_BPU_CLOCK_OFFSET, true);
            model->eval(pins);
            checksum = output_checksum(model->outputs(),checksum);
            set_bit(pins.words, XS_BPU_CLOCK_OFFSET, false);
            model->eval(pins);
#else
            Input low = input;
            set_bit(low, XS_BPU_CLOCK_OFFSET, false);
            model->latch(low);
            model->step(true, input, output);
            checksum ^= output[cycle % output.size()] + uint64_t(cycle);
#endif
        }
        const auto end = std::chrono::steady_clock::now();
        const double seconds = std::chrono::duration<double>(end - begin).count();
        const double rate = seconds == 0 ? 0 : static_cast<double>(cycles) / seconds;
        std::cout << argv[1] << " cycles=" << cycles << " seconds=" << std::fixed
                  << std::setprecision(3) << seconds << " cycles_per_second="
                  << std::setprecision(0) << rate << " checksum=" << checksum << '\n';
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
