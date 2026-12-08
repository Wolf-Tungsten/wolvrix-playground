#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace xs_bpu {
// Fixed-width values give Clang the signed comparisons and truncations of the
// predictor tables, including non-power-of-two counters. No HDL event runtime.
template<int Width> using Bits = unsigned _BitInt(Width);
template<int Width> using SignedBits = signed _BitInt(Width);

template<int Width, typename T>
inline Bits<Width> get_bits(const T* words, unsigned first) {
    constexpr unsigned word_bits = sizeof(T) * 8;
    const unsigned word = first / word_bits;
    const unsigned shift = first % word_bits;
    Bits<Width> v = words[word] >> shift;
    for (unsigned pos = word_bits - shift, i = word + 1; pos < Width; pos += word_bits, ++i)
        v |= Bits<Width>(words[i]) << pos;
    return v;
}

template<int Width, typename T>
inline void put_bits(T* words, unsigned first, Bits<Width> value) {
    constexpr unsigned word_bits = sizeof(T) * 8;
    const unsigned shift = first % word_bits;
    words[first / word_bits] |= T(value) << shift;
    for (unsigned pos = word_bits - shift, i = first / word_bits + 1; pos < Width; pos += word_bits, ++i)
        words[i] |= T(value >> pos);
}

// Two adjacent copies support the RTL's unaligned history windows, including
// noncanonical 10-bit pointers presented on a redirect.
struct History {
    Bits<1064> bits = 0;
    void update(bool reset, unsigned base, bool taken, unsigned path, unsigned low) {
        if (reset) {
            bits = 0;
            return;
        }
        const unsigned count = taken ? 15 : 13;
        const unsigned value = taken ? path : low;
        // CircularQueuePtr adds then conditionally subtracts 532 once.
        for (unsigned i = 0; i < count; ++i) {
            unsigned at = base + i + 1;
            if (at >= 532) at -= 532;
            if (at >= 532) continue;
            Bits<1064> mask = (Bits<1064>(1) | (Bits<1064>(1) << 532)) << at;
            if ((value >> i) & 1) bits |= mask;
            else bits &= ~mask;
        }
    }
};
} // namespace xs_bpu
