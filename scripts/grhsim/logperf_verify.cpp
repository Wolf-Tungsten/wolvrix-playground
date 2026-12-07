#include <algorithm>
#include <array>
#include <bit>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include <sys/stat.h>
#include <unistd.h>

#if defined(LOGPERF_GSIM)
#include "LogPerfEndpoint.h"
using Dut = SLogPerfEndpoint;
#else
#define private public
#include "grhsim_LogPerfEndpoint_internal.hpp"
#undef private
using Dut = GrhSIM_LogPerfEndpoint;
#endif

namespace {

using Word = std::uint64_t;
using Setter = void (*)(Dut &, const Word *);
using Clock = std::chrono::steady_clock;

struct InputWord {
    std::uint32_t port;
    std::uint32_t offset;
    std::uint32_t storage;
    unsigned width;
};

#include "logperf_adapter.inc"

constexpr std::uint32_t clock_word = 0;
constexpr std::uint32_t reset_word = 1;
constexpr std::uint32_t timer_word = 2;
constexpr Word last_cycle = 20000;
constexpr Word print_start = 8000;
std::uint64_t assertion_count = 0;

struct Delta {
    std::uint32_t index;
    Word value;
};

class Trace {
  public:
    explicit Trace(const char *path, bool permit_missing = false)
        : file_(path, std::ios::binary), permit_missing_(permit_missing) {
        static_assert(std::endian::native == std::endian::little);
        std::array<char, 8> magic{};
        file_.read(magic.data(), magic.size());
        if (!file_ || std::string_view(magic.data(), magic.size()) != "LPTrace1") {
            throw std::runtime_error(std::string("cannot read LPTrace1 trace ") + path);
        }
        cycles = read<Word>();
        inputs = read<std::uint32_t>();
        states = read<std::uint32_t>();
        if (!cycles || (!inputs && !states)) throw std::runtime_error("empty LPTrace1 layout");
        buffer_.resize((inputs + states) * delta_size);
        changes_.reserve(inputs + states);
    }

    Word cycles;
    std::uint32_t inputs;
    std::uint32_t states;

    std::span<const Delta> next() {
        const auto count = read<std::uint32_t>();
        if (count > inputs + states || (!permit_missing_ && !index_ && count != inputs + states)) {
            throw std::runtime_error("invalid LPTrace1 change count");
        }
        ++index_;
        if (!file_.read(buffer_.data(), count * delta_size)) throw std::runtime_error("truncated LPTrace1 record");
        changes_.clear();
        for (std::uint32_t i = 0; i < count; ++i) {
            Delta delta{};
            const auto *bytes = buffer_.data() + i * delta_size;
            std::memcpy(&delta.index, bytes, sizeof(delta.index));
            std::memcpy(&delta.value, bytes + sizeof(delta.index), sizeof(delta.value));
            if (delta.index >= inputs + states || (i && delta.index <= changes_.back().index)) {
                throw std::runtime_error("LPTrace1 indices out of order");
            }
            changes_.push_back(delta);
        }
        return changes_;
    }

    void finish() {
        if (index_ != cycles || file_.peek() != std::char_traits<char>::eof() || file_.bad()) {
            throw std::runtime_error("LPTrace1 trailing data or cycle count mismatch");
        }
    }

  private:
    static constexpr auto delta_size = sizeof(std::uint32_t) + sizeof(Word);
    std::ifstream file_;
    std::vector<char> buffer_;
    std::vector<Delta> changes_;
    Word index_ = 0;
    bool permit_missing_;

    template <typename Number>
    Number read() {
        Number number;
        if (!file_.read(reinterpret_cast<char *>(&number), sizeof(number))) {
            throw std::runtime_error("truncated LPTrace1 trace");
        }
        return number;
    }
};

struct State {
    std::string name;
    std::size_t offset;
    bool sample;
};

std::vector<State> load_state(const char *path) {
    std::ifstream file(path);
    std::string line;
    std::getline(file, line);
    if (line != "name\toffset\thandle\twidth\tsample") throw std::runtime_error("invalid register TSV header");
    std::vector<State> states;
    State entry;
    std::uint32_t handle, width;
    while (file >> entry.name >> entry.offset >> handle >> width >> entry.sample) {
        if (!handle || width != 64 || entry.offset >= 33037) throw std::runtime_error("invalid register TSV row");
        states.push_back(entry);
    }
    if (!file.eof() || std::ranges::count_if(states, &State::sample) != 200) {
        throw std::runtime_error("invalid register TSV or sample count");
    }
    return states;
}

struct Edge {
    Word record;
    Word timestamp;
    Word timer_low;
    Word timer_high;
    bool reset_low;
    bool reset_high;
};

void drive(Dut &dut, std::span<const Delta> changes, std::span<Word> values) {
    for (auto delta : changes) {
        const auto layout = input_layout[delta.index];
        if (layout.width < 64 && delta.value >> layout.width) {
            throw std::runtime_error("input value exceeds layout width at word " + std::to_string(delta.index));
        }
        values[layout.storage] = delta.value;
    }
    std::uint32_t previous = std::size(setters);
    for (auto delta : changes) {
        const auto layout = input_layout[delta.index];
        if (layout.port == previous) continue;
        previous = layout.port;
        setters[layout.port](dut, values.data() + layout.offset);
    }
}

void step(Dut &dut, [[maybe_unused]] bool reset) {
#if defined(LOGPERF_GSIM)
    dut.step();
    // A reset step can compute an ordinary candidate after clearing live and next state.
    // Discard it at the reset edge so it cannot be committed when reset is released.
    if (reset) dut.resetAll();
#else
    dut.clock = false;
    dut.eval();
    dut.clock = true;
    dut.eval();
#endif
}

template<class Model>
Word register_value(const Model &dut, std::size_t index, const State &state) {
#if defined(LOGPERF_GSIM)
    // GSIM commits these values at the start of its next step.
    return dut.*state_fields[index];
#else
    if constexpr (requires { dut.impl_->grh_state_0; }) {
        return dut.impl_->grh_state_0[state.offset];
    } else {
        return dut.impl_->f54_state_0[state.offset];
    }
#endif
}

Word model_output_bytes() {
    if (std::fflush(stdout) || std::fflush(stderr)) throw std::runtime_error("model output flush failed");
    Word bytes = 0;
    for (int fd : {STDOUT_FILENO, STDERR_FILENO}) {
        struct stat info {};
        if (fstat(fd, &info) || !S_ISREG(info.st_mode)) {
            throw std::runtime_error("model stdout and stderr must be redirected to distinct regular files");
        }
        bytes += info.st_size;
    }
    return bytes;
}

int verify(int argc, char **argv) {
    if (argc != 7 && argc != 8) {
        throw std::runtime_error("usage: verify INPUT STATE_TRACES REGISTERS EDGES REPORT CHECKPOINTS [--diagnostic]");
    }
    const bool timed = argc == 7;
    if (!timed && std::string_view(argv[7]) != "--diagnostic") throw std::runtime_error("unknown replay option");
    Trace inputs(argv[1], !timed);
    Trace baseline(argv[2]);
    const auto states = load_state(argv[3]);
    std::ifstream edges(argv[4]);
    std::string line;
    std::getline(edges, line);
    if (line != "record\tfst_time\ttimer_low\ttimer_high\treset_low\treset_high") {
        throw std::runtime_error("invalid edge TSV header");
    }
    std::ofstream report(argv[5]);
    std::ofstream checkpoints(argv[6]);
    if (!report || !checkpoints) throw std::runtime_error("cannot open replay reports");
    if (inputs.inputs != input_words || baseline.inputs || baseline.states != states.size() ||
        inputs.cycles < baseline.cycles || (timed && inputs.cycles != baseline.cycles) ||
        baseline.cycles < last_cycle + 1) {
        throw std::runtime_error("input, state, or edge trace layout mismatch");
    }
#if defined(LOGPERF_GSIM)
    if (std::size(state_fields) != states.size()) throw std::runtime_error("GSIM state layout mismatch");
#endif
    auto dut = std::make_unique<Dut>();
#if !defined(LOGPERF_GSIM)
    dut->init();
#endif
    std::vector<Word> values(inputs.inputs);
    std::vector<Word> expected(states.size());
    std::vector<Word> full_mismatches(states.size());
    Word checkpoints_checked = 0;
    Word reset_edges = 0;
    Word mismatch_cycles = 0;
    Word mismatch_values = 0;
    Word sampled_mismatches = 0;
    Word prints_start = 0;
    Word prints_end = 0;
    Word edge_count = 0;
    Word diagnostic_reset_overrides = 0;
    Edge edge{};
    checkpoints << "record\tfst_time\ttimer_low\ttimer_high\tregisters\tmismatches\n";
    const auto start = timed ? Clock::now() : Clock::time_point{};
    for (Word cycle = 0; cycle < baseline.cycles; ++cycle) {
        if (!(edges >> edge.record >> edge.timestamp >> edge.timer_low >> edge.timer_high >> edge.reset_low >> edge.reset_high) ||
            edge.record != cycle || edge.timestamp != 2 * (cycle + 1)) {
            throw std::runtime_error("edge timestamp mismatch");
        }
        const auto changes = inputs.next();
        const auto input_end = std::ranges::lower_bound(changes, inputs.inputs, {}, &Delta::index);
        drive(*dut, {changes.begin(), input_end}, values);
        const bool override_reset = !timed && edge.reset_low != edge.reset_high && values[reset_word] == edge.reset_low;
        if (override_reset) {
            const Word effective = edge.reset_high;
            setters[reset_word](*dut, &effective);
            ++diagnostic_reset_overrides;
        }
        if (values[clock_word] || (!override_reset && values[reset_word] != edge.reset_high) ||
            values[timer_word] != edge.timer_low ||
            (!cycle && !edge.reset_high)) {
            throw std::runtime_error("trace clock/reset/timer mismatch at record " + std::to_string(cycle));
        }
        for (auto delta : baseline.next()) expected[delta.index] = delta.value;
        if (!edge.reset_high && edge.timer_high == print_start) prints_start = model_output_bytes();
        step(*dut, edge.reset_high);
        if (!edge.reset_high && edge.timer_high == last_cycle) prints_end = model_output_bytes();
        reset_edges += edge.reset_high;
        edge_count += !edge.reset_high;
        const bool checkpoint = cycle % 1000 == 0 || (!edge.reset_high && edge.timer_high % 1000 == 0);
        Word different = 0;
        for (std::size_t index = 0; index < states.size(); ++index) {
            const auto actual = register_value(*dut, index, states[index]);
            if (actual == expected[index]) continue;
            if (mismatch_values + different < 20) {
                report << "LOGPERF_DIFF record=" << cycle << " guest_cycle=" << edge.timer_high
                       << " fst_time=" << edge.timestamp << " state=" << states[index].name
                       << std::hex << " actual=0x" << actual << " expected=0x" << expected[index] << std::dec << '\n';
            }
            ++different;
            ++full_mismatches[index];
            sampled_mismatches += states[index].sample;
        }
        mismatch_cycles += different != 0;
        mismatch_values += different;
        if (checkpoint) {
            ++checkpoints_checked;
            checkpoints << cycle << '\t' << edge.timestamp << '\t' << edge.timer_low << '\t'
                        << edge.timer_high << '\t' << states.size() << '\t' << different << '\n';
        }
    }
    if (inputs.cycles == baseline.cycles) inputs.finish();
    baseline.finish();
    if ((edges >> line) || !edges.eof() || edge.timer_high != last_cycle || edge.reset_high || !reset_edges ||
        edge_count + reset_edges != baseline.cycles || prints_end < prints_start) {
        throw std::runtime_error("replay did not span the required guest-cycle window");
    }
    const Word print_bytes = prints_end - prints_start;
    const auto differing_registers = std::ranges::count_if(full_mismatches, [](Word count) { return count != 0; });
    report << "LOGPERF_VERIFY status=" << (mismatch_values || print_bytes || assertion_count ? "fail" : "pass")
           << " mode=" << (timed ? "strict" : "diagnostic")
           << " records=" << baseline.cycles << " reset_edges=" << reset_edges << " guest_last=" << last_cycle
           << " registers=" << states.size() << " total_comparisons=" << states.size() * baseline.cycles
           << " checkpoints=" << checkpoints_checked << " sample_regs=200 sample_comparisons=" << 200 * baseline.cycles
           << " mismatch_cycles=" << mismatch_cycles << " mismatch_values=" << mismatch_values
           << " mismatch_regs=" << differing_registers << " sample_mismatches=" << sampled_mismatches
           << " print_bytes_8000_to_20000=" << print_bytes << " assertions=" << assertion_count;
    if (timed) report << " wall_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
    else report << " diagnostic_reset_overrides=" << diagnostic_reset_overrides;
    report << '\n';
    return mismatch_values || print_bytes || assertion_count ? 1 : 0;
}

} // namespace

extern "C" void xs_assert([[maybe_unused]] long long line) { ++assertion_count; }
extern "C" void xs_assert_v2([[maybe_unused]] const char *filename,
                            [[maybe_unused]] std::int64_t line) { ++assertion_count; }

int main(int argc, char **argv) {
    try {
        return verify(argc, argv);
    } catch (const std::exception &error) {
        std::cerr << "LOGPERF_VERIFY_ERROR " << error.what() << '\n';
        return 2;
    }
}
