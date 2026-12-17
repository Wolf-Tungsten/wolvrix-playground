#pragma once

#include <cstdint>
#include <fstream>
#include <functional>
#include <stdexcept>
#include <vector>
#include <zlib.h>

// Included in ram.cpp. DRAMsim3 has no state export. Its input stream consists
// of CPU ticks, accepted requests, and successful dequeues, in that order within
// the recorded sequence. Unsuccessful polls do not mutate the controller.
namespace {
struct DramEvent {
    uint64_t tick;
    uint64_t address;
    uint32_t id;
    uint32_t kind;
};

struct DramHistory {
    const char *config = nullptr;
    uint32_t config_id = 0;
    bool enabled = false;
    uint64_t ticks = 0;
    std::vector<DramEvent> events;

    uint32_t config_crc() const {
        if (!config || !dram) throw std::runtime_error("Snapshot requires initialized DRAMsim3");
        std::ifstream file(config, std::ios::binary);
        uint32_t checksum = 0;
        unsigned char bytes[4096];
        while (file) {
            file.read(reinterpret_cast<char *>(bytes), sizeof(bytes));
            checksum = crc32(checksum, bytes, file.gcount());
        }
        if (!file.eof() || file.bad()) throw std::runtime_error("Cannot read DRAMsim3 snapshot config");
        return checksum;
    }
} grh_dram;
} // namespace

void grh_dram_snapshot_init(bool capture) {
    grh_dram.config_id = grh_dram.config_crc();
    grh_dram.enabled = capture;
}

void grh_dram_save(const std::function<void(void *, size_t)> &write) {
    if (!grh_dram.enabled) throw std::logic_error("DRAMsim3 snapshot was not enabled");
    uint32_t config = grh_dram.config_id;
    uint64_t count = grh_dram.events.size();
    write(&config, sizeof(config));
    write(&grh_dram.ticks, sizeof(grh_dram.ticks));
    write(&count, sizeof(count));
    if (count) write(grh_dram.events.data(), count * sizeof(DramEvent));
}

// Fresh-process restore. A second --enable-snapshot naturally records replayed
// events for the next snapshot. No simulated CPU or Difftest calls are replayed.
void grh_dram_load(const std::function<void(void *, size_t)> &read) {
    uint32_t config;
    uint64_t ticks, count;
    read(&config, sizeof(config));
    read(&ticks, sizeof(ticks));
    read(&count, sizeof(count));
    if (config != grh_dram.config_id || dram->get_clock_ticks() || grh_dram.ticks)
        throw std::runtime_error("Incompatible DRAMsim3 snapshot or nonempty controller");
    uint64_t now = 0;
    auto advance = [&](uint64_t to) {
        if (to < now || to > ticks) throw std::runtime_error("Invalid DRAMsim3 snapshot tick");
        while (now < to) {
            dramsim3_step();
            ++now;
        }
    };
    for (uint64_t i = 0; i < count; ++i) {
        DramEvent event;
        read(&event, sizeof(event));
        advance(event.tick);
        const bool is_write = event.kind & 1;
        if (event.kind > 3 ||
            (event.kind < 2 ? !memory_request(event.address, event.id, is_write)
                            : memory_response(is_write) != (event.id | (1ULL << 32))))
            throw std::runtime_error("DRAMsim3 snapshot replay diverged");
    }
    advance(ticks);
    std::cout << "Restored DRAMsim3 at tick " << ticks << " from " << count << " events\n";
}
