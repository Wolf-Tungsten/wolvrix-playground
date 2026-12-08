#pragma once

#include <array>
#include <cstdint>

namespace xs_bpu::cmodel {

using TestWord = unsigned __int128;

// MbistPipeline.scala places the first five test buses inside the ITTAGE
// hierarchy. The allocated SRAM IDs are contiguous in this DefaultConfig.
class Mbist {
public:
    struct Command {
        TestWord data{}, mask{};
        unsigned array{}, address{}, readAddress{};
        bool all{}, request{}, write{}, read{};
    };
    struct Port {
        TestWord data{}, mask{};
        unsigned address{}, readAddress{}, array{};
        bool access{}, selected{}, write{}, read{};
    };
    static constexpr unsigned firstId = 36;
    static constexpr unsigned portCount = 194;
    static constexpr unsigned firstPort(unsigned g) { return g == 0 ? 0 : 184 + 2 * g; }
    static constexpr unsigned endPort(unsigned g) { return g == 0 ? 186 : 186 + 2 * g; }
    static unsigned group(unsigned port) { return port < 186 ? 0 : (port - 184) / 2; }
    const Command& channel(unsigned g) const { return channels_[g]; }
    int readPort(unsigned g) const {
        const unsigned n = channels_[g].array - firstId;
        return n >= firstPort(g) && n < endPort(g) ? int(n) : -1;
    }
    Port port(unsigned n) const {
        const auto& c = channels_[group(n)];
        const bool selected = n + firstId == c.array;
        const bool spread = c.all || selected;
        return {c.data, c.mask, spread ? c.address : 0u, spread ? c.readAddress : 0u, c.array,
                c.request, spread || !c.request, spread && c.write, spread && c.read};
    }
    void advance(bool reset, const std::array<Command,5>& bus) {
        if (reset) { channels_ = {}; return; }
        for (unsigned g = 0; g < 5; ++g) {
            auto& c = channels_[g];
            const auto& incoming = bus[g];
            const unsigned n = incoming.array - firstId;
            c.request = incoming.request;
            if (!incoming.all && !(incoming.request && n >= firstPort(g) && n < endPort(g))) continue;
            c.array = incoming.array;
            c.all = incoming.all;
            c.write = incoming.write;
            c.read = incoming.read;
            if (incoming.write || incoming.read) {
                c.data = incoming.data;
                c.mask = incoming.mask;
                c.address = incoming.address;
                c.readAddress = incoming.readAddress;
            }
        }
    }
private:
    std::array<Command,5> channels_{};
};

} // namespace xs_bpu::cmodel
