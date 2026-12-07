#pragma once

#include <cstddef>
#include <cstdint>
#include <span>

namespace rob_replay {

struct Output {
    const char *name;
    bool excluded;
    bool supported;
};

struct Model {
    const char *name;
    std::size_t input_words;
    std::span<const Output> outputs;
    void *(*create)();
    void (*destroy)(void *);
    void (*eval)(void *, const std::uint64_t *, std::uint64_t *);
};

extern const Model model;

constexpr std::uint64_t mask_word(std::uint64_t value, unsigned width) {
    return width >= 64 ? value : value & ((std::uint64_t(1) << width) - 1);
}

template <unsigned Width>
unsigned _BitInt(Width) load_wide(const std::uint64_t *words, unsigned bits) {
    unsigned _BitInt(Width) value = 0;
    for (unsigned i = 0; i < (bits + 63) / 64; ++i) {
        value |= static_cast<unsigned _BitInt(Width)>(words[i]) << (64 * i);
    }
    if (bits < Width) {
        value &= (static_cast<unsigned _BitInt(Width)>(1) << bits) - 1;
    }
    return value;
}

}
