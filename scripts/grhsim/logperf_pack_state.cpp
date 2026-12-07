#include "fstapi.h"

#include <bit>
#include <charconv>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

struct Reader {
    fstReaderContext *context;
    ~Reader() { if (context) fstReaderClose(context); }
};

template <typename Number>
void write(std::ostream &out, Number value) {
    out.write(reinterpret_cast<const char *>(&value), sizeof(value));
}

struct Expected {
    std::vector<std::vector<std::uint32_t>> indices;
    std::vector<std::uint64_t> registers;
    std::vector<std::uint64_t> previous;
    std::vector<bool> seen;
    std::ofstream output;
    std::ofstream edges;
    fstHandle clock_handle;
    fstHandle timer_handle;
    fstHandle reset_handle;
    std::uint64_t cycle = 0;
    std::uint64_t timestamp = 0;
    std::uint64_t timer = 0;
    std::uint64_t previous_timer = 0;
    std::uint64_t last_time = 0;
    std::uint64_t first_time = 0;
    std::uint64_t reset_edges = 0;
    std::uint64_t reset_low_edges = 0;
    bool reset = false;
    bool previous_reset = false;
    bool active = false;
    bool clock = false;
    bool previous_clock = false;
    bool clock_seen = false;

    void finish_timestamp() {
        if (active && clock_seen && !previous_clock && clock && timer <= 20000) {
            if (!cycle) {
                if (!previous_reset) throw std::runtime_error("first observable edge lacks reset");
                for (bool have_value : seen) {
                    if (!have_value) throw std::runtime_error("first edge has missing register FST data");
                }
                first_time = timestamp;
            }
            last_time = timestamp;
            reset_edges += reset;
            reset_low_edges += previous_reset;
            edges << cycle << '\t' << timestamp << '\t' << previous_timer << '\t' << timer
                  << '\t' << previous_reset << '\t' << reset << '\n';
            std::uint32_t changes = 0;
            for (std::size_t index = 0; index < registers.size(); ++index) {
                changes += (!cycle || registers[index] != previous[index]);
            }
            write(output, changes);
            for (std::uint32_t index = 0; index < registers.size(); ++index) {
                if (!cycle || registers[index] != previous[index]) {
                    write(output, index);
                    write(output, registers[index]);
                    previous[index] = registers[index];
                }
            }
            if (!output || !edges) throw std::runtime_error("write failed");
            ++cycle;
        }
        previous_clock = clock;
        previous_timer = timer;
        previous_reset = reset;
        clock_seen = active;
    }

    static void change(void *data, std::uint64_t time, fstHandle handle, const unsigned char *raw) {
        auto &state = *static_cast<Expected *>(data);
        if (state.active && state.timestamp != time) {
            if (time < state.timestamp) throw std::runtime_error("nonmonotonic FST timestamps");
            state.finish_timestamp();
        }
        state.active = true;
        state.timestamp = time;
        const auto *bits = reinterpret_cast<const char *>(raw);
        std::uint64_t value;
        const auto *end = bits + std::strlen(bits);
        const auto parsed = std::from_chars(bits, end, value, 2);
        if (parsed.ec != std::errc{} || parsed.ptr != end) {
            throw std::runtime_error("nonbinary state value on FST handle " + std::to_string(handle));
        }
        if (handle == state.clock_handle) state.clock = value;
        if (handle == state.timer_handle) state.timer = value;
        if (handle == state.reset_handle) state.reset = value;
        for (auto index : state.indices.at(handle)) {
            state.registers[index] = value;
            state.seen[index] = true;
        }
    }
};

void pack(char **argv) {
    static_assert(std::endian::native == std::endian::little);
    Reader reader{fstReaderOpen(argv[1])};
    if (!reader.context) throw std::runtime_error("cannot open waveform");
    Expected state{};
    state.clock_handle = std::stoul(argv[5]);
    state.timer_handle = std::stoul(argv[6]);
    state.reset_handle = std::stoul(argv[7]);
    state.indices.resize(fstReaderGetMaxHandle(reader.context) + 1);
    fstReaderClrFacProcessMaskAll(reader.context);
    for (auto handle : {state.clock_handle, state.timer_handle, state.reset_handle}) {
        if (!handle || handle >= state.indices.size()) throw std::runtime_error("invalid FST timing handle");
        fstReaderSetFacProcessMask(reader.context, handle);
    }
    std::ifstream mapping(argv[2]);
    std::string name;
    std::getline(mapping, name);
    std::uint32_t offset, handle, width, sample;
    while (mapping >> name >> offset >> handle >> width >> sample) {
        if (!handle || width != 64) throw std::runtime_error("invalid FST register mapping");
        state.indices.at(handle).push_back(state.registers.size());
        state.registers.push_back(0);
        fstReaderSetFacProcessMask(reader.context, handle);
    }
    if (!mapping.eof() || state.registers.empty()) throw std::runtime_error("invalid register mapping TSV");
    state.previous.resize(state.registers.size());
    state.seen.resize(state.registers.size());
    const auto partial = std::string(argv[3]) + ".partial";
    const auto edges_partial = std::string(argv[4]) + ".partial";
    state.output.open(partial, std::ios::binary | std::ios::trunc);
    state.edges.open(edges_partial);
    if (!state.output || !state.edges) throw std::runtime_error("cannot open state trace output");
    state.output.write("LPTrace1", 8);
    write(state.output, std::uint64_t{0});
    write(state.output, std::uint32_t{0});
    write(state.output, static_cast<std::uint32_t>(state.registers.size()));
    state.edges << "record\tfst_time\ttimer_low\ttimer_high\treset_low\treset_high\n";
    if (!fstReaderIterBlocks2(reader.context, Expected::change, nullptr, &state, nullptr)) {
        throw std::runtime_error("FST iteration failed");
    }
    state.finish_timestamp();
    if (state.cycle < 20001 || state.last_time != 40098) throw std::runtime_error("incomplete FST analysis window");
    state.output.seekp(8);
    write(state.output, state.cycle);
    state.output.close();
    state.edges.close();
    if (!state.output || !state.edges) throw std::runtime_error("cannot finalize state trace");
    std::filesystem::rename(partial, argv[3]);
    std::filesystem::rename(edges_partial, argv[4]);
    std::cout << "LOGPERF_STATE cycles=" << state.cycle << " reset_edges=" << state.reset_edges
              << " reset_low_edges=" << state.reset_low_edges
              << " first_time=" << state.first_time << " last_time=" << state.last_time
              << " registers=" << state.registers.size()
              << " bytes=" << std::filesystem::file_size(argv[3]) << '\n';
}

} // namespace

int main(int argc, char **argv) {
    if (argc != 8) {
        std::cerr << "usage: logperf_pack_state FST REGISTERS STATE_TRACE EDGES CLOCK TIMER RESET\n";
        return 2;
    }
    try {
        pack(argv);
    } catch (const std::exception &error) {
        std::cerr << "LOGPERF_STATE_ERROR " << error.what() << '\n';
        return 1;
    }
}
