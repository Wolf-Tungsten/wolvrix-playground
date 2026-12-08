#pragma once
#include <array>
#include <cstdint>

namespace xs_bpu::cmodel {
struct Pin { unsigned bit, width; };

template<unsigned Bits>
struct Packed {
    std::array<std::uint64_t, (Bits + 63) / 64> words{};
    bool any(Pin range) const {
        while (range.width > 64) {
            if (get({range.bit,64})) return true;
            range.bit += 64;
            range.width -= 64;
        }
        return get(range) != 0;
    }
    std::uint64_t get(Pin pin) const {
        const unsigned word = pin.bit / 64, shift = pin.bit % 64;
        std::uint64_t value = words[word] >> shift;
        if (shift + pin.width > 64) value |= words[word + 1] << (64 - shift);
        return pin.width == 64 ? value : (value & ((std::uint64_t{1} << pin.width) - 1));
    }
    void add(Pin pin, std::uint64_t value) {
        const unsigned word = pin.bit / 64, shift = pin.bit % 64;
        if (pin.width < 64) value &= (std::uint64_t{1} << pin.width) - 1;
        words[word] |= value << shift;
        if (shift + pin.width > 64) words[word + 1] |= value >> (64 - shift);
    }
};
} // namespace xs_bpu::cmodel
