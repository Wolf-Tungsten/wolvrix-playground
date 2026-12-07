#pragma once

#include <cstddef>
#include <cstdint>
#include <span>

namespace logperf {

struct Drive {
    std::uint32_t index;
    std::uint64_t value;
};

struct Model {
    const char *name;
    std::size_t inputs;
    std::span<const char *const> state_names;
    void *(*create)();
    void (*destroy)(void *);
    void (*drive)(void *, std::span<const Drive>);
    void (*step)(void *);
    void (*read)(void *, std::uint64_t *);
};

extern const Model model;

}
