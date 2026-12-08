#include <array>
#include <cstdint>
#include <list>
#include <mutex>

namespace {
struct Write {
    unsigned address;
    bool data;
};

class ValidArray {
public:
    std::uint16_t step(std::uint64_t reads03, std::uint64_t reads47, std::uint32_t writes) {
        const unsigned first = writes & 0xffffu;
        const unsigned second = writes >> 16;
        const bool commit0 = (first & 0x1000u) != 0;
        const bool commit1 = (second & 0x1000u) != 0;
        if (commit0) store(pending_[0]);
        if (commit1) {
            Write w = pending_[1];
            if (commit0 && pending_[0].address == w.address) w.data |= pending_[0].data;
            store(w);
        }

        pending_[0] = {first & 1023u, (first & 0x400u) != 0};
        pending_[1] = {second & 1023u, (second & 0x400u) != 0};
        const bool enable0 = (first & 0x800u) != 0;
        const bool enable1 = (second & 0x800u) != 0;
        unsigned stored = 0;
        unsigned forwarded = 0;
        for (unsigned port = 0; port < read_address_.size(); ++port) {
            const auto slots = port < 4 ? reads03 : reads47;
            const unsigned request = static_cast<unsigned>(slots >> (16 * (port % 4)));
            if (request & 0x400u) read_address_[port] = request & 1023u;
            const unsigned address = read_address_[port];
            const bool bit = (words_[address >> 6] >> (address & 63)) & 1u;
            const bool hit0 = enable0 && pending_[0].address == address;
            const bool hit1 = enable1 && pending_[1].address == address;
            const bool visible = (hit0 || hit1) ? ((hit0 && pending_[0].data) ||
                                                   (hit1 && pending_[1].data)) : bit;
            stored |= unsigned(bit) << port;
            forwarded |= unsigned(visible) << port;
        }
        return static_cast<std::uint16_t>(stored | (forwarded << 8));
    }

private:
    void store(Write w) {
        auto &word = words_[w.address >> 6];
        const auto mask = std::uint64_t{1} << (w.address & 63);
        word = w.data ? word | mask : word & ~mask;
    }

    std::array<std::uint64_t, 16> words_{};
    std::array<unsigned, 8> read_address_{};
    std::array<Write, 2> pending_{};
};

ValidArray &instance(std::uint64_t handle) {
    if (handle) return *reinterpret_cast<ValidArray *>(static_cast<std::uintptr_t>(handle));
    // The simulator owns the handle register. Separate elaborated instances get
    // stable addresses; reset clears write enables while the table stays live.
    static std::mutex mutex;
    static std::list<ValidArray> instances;
    std::lock_guard lock(mutex);
    return instances.emplace_back();
}
}  // namespace

#ifdef XS_SSIT_STANDARD_DPI
using DpiLong = unsigned long long;
#else
using DpiLong = std::uint64_t;
#endif

extern "C" void xs_ssit_valid_step(DpiLong handle, DpiLong reads03, DpiLong reads47,
                                   std::uint32_t writes, DpiLong *next_handle,
                                   std::uint16_t *response) {
    auto &table = instance(handle);
    *response = table.step(reads03, reads47, writes);
    *next_handle = reinterpret_cast<std::uintptr_t>(&table);
}
