#include "logperf_replay.hpp"

#include <array>
#include <bit>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <fstream>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

#include <linux/perf_event.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace {

using namespace logperf;
using Clock = std::chrono::steady_clock;
std::uint64_t assertion_count = 0;

struct Options {
    enum Mode { invalid, verify, measure } mode = invalid;
    std::string trace;
    std::size_t steady_start = 8000;
    std::size_t steady_end = 0;
    std::size_t compare_start = 0;
    bool pre_edge = false;
};

std::size_t parse_number(std::string_view text) {
    std::size_t value = 0;
    const auto result = std::from_chars(text.begin(), text.end(), value);
    if (result.ec != std::errc() || result.ptr != text.end()) {
        throw std::runtime_error("invalid number: " + std::string(text));
    }
    return value;
}

Options parse_options(int argc, char **argv) {
    Options options;
    for (int i = 1; i < argc; ++i) {
        const std::string_view name(argv[i]);
        if (name == "--verify" || name == "--measure") {
            if (options.mode != Options::invalid) {
                throw std::runtime_error("choose one mode");
            }
            options.mode = name == "--verify" ? Options::verify : Options::measure;
        } else if (name == "--pre-edge") {
            options.pre_edge = true;
        } else {
            if (++i == argc) {
                throw std::runtime_error("missing value for " + std::string(name));
            }
            const std::string_view value(argv[i]);
            if (name == "--trace") {
                options.trace = value;
            } else if (name == "--steady-start") {
                options.steady_start = parse_number(value);
            } else if (name == "--steady-end") {
                options.steady_end = parse_number(value);
            } else if (name == "--compare-start") {
                options.compare_start = parse_number(value);
            } else {
                throw std::runtime_error("unknown argument: " + std::string(name));
            }
        }
    }
    if (options.mode == Options::invalid || options.trace.empty()) {
        throw std::runtime_error("usage: replay --verify|--measure --trace PATH "
                                 "[--steady-start N] [--steady-end N] [--compare-start N] [--pre-edge]");
    }
    return options;
}

struct Trace {
    std::vector<std::size_t> offsets{0};
    std::vector<Drive> changes;
    std::size_t inputs = 0;
    std::size_t outputs = 0;

    std::size_t cycles() const { return offsets.size() - 1; }

    std::span<const Drive> cycle(std::size_t index) const {
        return std::span(changes).subspan(offsets[index], offsets[index + 1] - offsets[index]);
    }
};

template <typename T>
T read_number(std::istream &stream) {
    T value;
    if (!stream.read(reinterpret_cast<char *>(&value), sizeof(value))) {
        throw std::runtime_error("truncated trace");
    }
    return value;
}

Trace load_trace(const Options &options) {
    static_assert(std::endian::native == std::endian::little);
    std::ifstream file(options.trace, std::ios::binary);
    if (!file) {
        throw std::runtime_error("cannot open trace: " + options.trace);
    }
    std::array<char, 8> magic{};
    file.read(magic.data(), magic.size());
    if (!file || std::string_view(magic.data(), magic.size()) != "LPTrace1") {
        throw std::runtime_error("invalid LPTrace1 header");
    }
    const auto cycles = read_number<std::uint64_t>(file);
    Trace trace;
    trace.inputs = read_number<std::uint32_t>(file);
    trace.outputs = read_number<std::uint32_t>(file);
    if (!cycles || trace.inputs != model.inputs || trace.outputs != model.state_names.size()) {
        throw std::runtime_error("trace and model layouts differ");
    }
    const auto words = trace.inputs + trace.outputs;
    for (std::size_t cycle = 0; cycle < cycles; ++cycle) {
        const auto changes = read_number<std::uint32_t>(file);
        if (changes > words) {
            throw std::runtime_error("invalid cycle change count");
        }
        std::uint32_t previous = 0;
        for (std::size_t index = 0; index < changes; ++index) {
            const auto word = read_number<std::uint32_t>(file);
            const auto value = read_number<std::uint64_t>(file);
            if (word >= words || (index && word <= previous)) {
                throw std::runtime_error("trace indices must be in strictly increasing order");
            }
            if (options.mode == Options::verify || word < trace.inputs) {
                trace.changes.push_back({word, value});
            }
            previous = word;
        }
        trace.offsets.push_back(trace.changes.size());
    }
    if (file.peek() != std::char_traits<char>::eof() || file.bad()) {
        throw std::runtime_error("trace contains trailing data");
    }
    return trace;
}

constexpr std::uint64_t cache_miss(std::uint64_t cache) {
    return cache | (std::uint64_t(PERF_COUNT_HW_CACHE_OP_READ) << 8) |
           (std::uint64_t(PERF_COUNT_HW_CACHE_RESULT_MISS) << 16);
}

constexpr std::array events{
    std::pair{PERF_TYPE_HARDWARE, std::uint64_t(PERF_COUNT_HW_CPU_CYCLES)},
    std::pair{PERF_TYPE_HARDWARE, std::uint64_t(PERF_COUNT_HW_INSTRUCTIONS)},
    std::pair{PERF_TYPE_HW_CACHE, cache_miss(PERF_COUNT_HW_CACHE_L1I)},
    std::pair{PERF_TYPE_HW_CACHE, cache_miss(PERF_COUNT_HW_CACHE_ITLB)},
    std::pair{PERF_TYPE_HARDWARE, std::uint64_t(PERF_COUNT_HW_BRANCH_MISSES)},
};
constexpr std::array<const char *, events.size()> event_names{
    "cpu_cycles", "instructions", "l1i_misses", "itlb_misses", "branch_misses",
};

struct Counters {
    std::uint64_t count = 0;
    std::uint64_t enabled = 0;
    std::uint64_t running = 0;
    std::array<std::uint64_t, events.size()> values{};
};

class EventGroup {
  public:
    EventGroup() {
        fds_.fill(-1);
        for (std::size_t i = 0; i < events.size(); ++i) {
            perf_event_attr attr{};
            attr.size = sizeof(attr);
            attr.type = events[i].first;
            attr.config = events[i].second;
            attr.disabled = i == 0;
            attr.exclude_kernel = 1;
            attr.exclude_hv = 1;
            attr.read_format = PERF_FORMAT_GROUP | PERF_FORMAT_TOTAL_TIME_ENABLED |
                               PERF_FORMAT_TOTAL_TIME_RUNNING;
            fds_[i] = static_cast<int>(syscall(SYS_perf_event_open, &attr, 0, -1, fds_[0],
                                               PERF_FLAG_FD_CLOEXEC));
            if (fds_[i] < 0) {
                const auto error = errno;
                close_all();
                throw std::system_error(error, std::generic_category(), event_names[i]);
            }
        }
    }

    ~EventGroup() { close_all(); }
    EventGroup(const EventGroup &) = delete;
    EventGroup &operator=(const EventGroup &) = delete;

    void enable() { command(PERF_EVENT_IOC_ENABLE); }
    void disable() { command(PERF_EVENT_IOC_DISABLE); }

    Counters snapshot() const {
        Counters result;
        const auto size = read(fds_[0], &result, sizeof(result));
        if (size != sizeof(result) || result.count != events.size() || !result.running) {
            throw std::runtime_error("perf event group did not return the requested counters");
        }
        return result;
    }

  private:
    std::array<int, events.size()> fds_;

    void command(unsigned long request) {
        if (ioctl(fds_[0], request, PERF_IOC_FLAG_GROUP) != 0) {
            throw std::system_error(errno, std::generic_category(), "perf event group");
        }
    }

    void close_all() const {
        for (int fd : fds_) {
            if (fd >= 0) {
                close(fd);
            }
        }
    }
};

void emit_counts(std::string_view segment, std::size_t cycles, Clock::duration wall,
                 const Counters &start, const Counters &end) {
    const auto enabled = end.enabled - start.enabled;
    const auto running = end.running - start.running;
    if (!running) {
        throw std::runtime_error("perf group did not run in the requested segment");
    }
    std::cout << "LOGPERF_MEASURE segment=" << segment << " cycles=" << cycles
              << " wall_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(wall).count();
    for (std::size_t i = 0; i < events.size(); ++i) {
        const auto delta = end.values[i] - start.values[i];
        const auto scaled = static_cast<std::uint64_t>(
            static_cast<long double>(delta) * enabled / running + 0.5L);
        std::cout << ' ' << event_names[i] << '=' << scaled;
    }
    std::cout << " perf_enabled_ns=" << enabled << " perf_running_ns=" << running << '\n';
}

struct Result {
    std::size_t differing_cycles = 0;
    std::size_t differing_words = 0;
};

Result verify(const Trace &trace, const Options &options, void *dut) {
    std::vector<std::uint64_t> expected(trace.outputs);
    std::vector<std::uint64_t> actual(trace.outputs);
    Result result;
    for (std::size_t cycle = 0; cycle < trace.cycles(); ++cycle) {
        const auto changes = trace.cycle(cycle);
        std::size_t input_changes = 0;
        while (input_changes < changes.size() && changes[input_changes].index < trace.inputs) {
            ++input_changes;
        }
        model.drive(dut, changes.first(input_changes));
        for (auto change : changes.subspan(input_changes)) {
            expected[change.index - trace.inputs] = change.value;
        }
        if (!options.pre_edge) {
            model.step(dut);
        }
        if (cycle >= options.compare_start) {
            model.read(dut, actual.data());
            bool mismatch = false;
            for (std::size_t word = 0; word < actual.size(); ++word) {
                if (actual[word] != expected[word]) {
                    if (result.differing_words < 20) {
                        std::cerr << "LOGPERF_DIFF model=" << model.name << " cycle=" << cycle
                                  << " state=" << model.state_names[word] << std::hex
                                  << " actual=0x" << actual[word] << " expected=0x" << expected[word]
                                  << std::dec << '
';
                    }
                    ++result.differing_words;
                    mismatch = true;
                }
            }
            result.differing_cycles += mismatch;
        }
        if (options.pre_edge) {
            model.step(dut);
        }
    }
    return result;
}

int run(const Options &options) {
    const auto load_begin = Clock::now();
    const auto trace = load_trace(options);
    const auto loaded = Clock::now();
    std::unique_ptr<void, decltype(model.destroy)> dut(model.create(), model.destroy);
    const auto constructed = Clock::now();
    const auto steady_end = options.steady_end ? options.steady_end : trace.cycles();
    std::cout << "LOGPERF_PREPARE model=" << model.name << " cycles=" << trace.cycles()
              << " inputs=" << trace.inputs << " state_words=" << trace.outputs
              << " load_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(loaded - load_begin).count()
              << " construct_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(constructed - loaded).count()
              << '
';
    if (options.mode == Options::verify) {
        if (options.compare_start >= trace.cycles() || !trace.outputs) {
            throw std::runtime_error("verification requires a nonempty comparison window and state layout");
        }
        const auto start = Clock::now();
        const auto result = verify(trace, options, dut.get());
        const auto elapsed = Clock::now() - start;
        const bool valid = result.differing_cycles == 0 && assertion_count == 0;
        const auto compared_cycles = trace.cycles() - options.compare_start;
        std::cout << "LOGPERF_VERIFY model=" << model.name << " status=" << (valid ? "pass" : "fail")
                  << " cycles=" << trace.cycles() << " skipped_cycles=" << options.compare_start
                  << " compared_cycles=" << compared_cycles
                  << " matched_cycles=" << compared_cycles - result.differing_cycles
                  << " mismatch_cycles=" << result.differing_cycles << " mismatch_words=" << result.differing_words
                  << " assertion_count=" << assertion_count
                  << " wall_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count() << '
';
        return valid ? 0 : 1;
    }
    if (options.steady_start >= steady_end || steady_end > trace.cycles()) {
        throw std::runtime_error("empty or out-of-bounds measurement window");
    }
    EventGroup counters;
    auto count_segment = [&](std::size_t begin, std::size_t end) {
        counters.enable();
        const auto start = Clock::now();
        for (std::size_t cycle = begin; cycle < end; ++cycle) {
            model.drive(dut.get(), trace.cycle(cycle));
            model.step(dut.get());
        }
        const auto elapsed = Clock::now() - start;
        counters.disable();
        return elapsed;
    };
    Clock::duration prefix_time{};
    Counters prefix_counts{};
    if (options.steady_start) {
        prefix_time = count_segment(0, options.steady_start);
        prefix_counts = counters.snapshot();
    }
    const auto steady_time = count_segment(options.steady_start, steady_end);
    const auto end_counts = counters.snapshot();
    emit_counts("full", steady_end, prefix_time + steady_time, {}, end_counts);
    emit_counts("steady", steady_end - options.steady_start, steady_time, prefix_counts, end_counts);
    std::cout << "LOGPERF_MEASURE_STATUS model=" << model.name << " assertion_count=" << assertion_count << '
';
    return assertion_count == 0 ? 0 : 1;
}

} // namespace

extern "C" void xs_assert([[maybe_unused]] long long line) { ++assertion_count; }
extern "C" void xs_assert_v2([[maybe_unused]] const char *filename,
                             [[maybe_unused]] std::int64_t line) { ++assertion_count; }

int main(int argc, char **argv) {
    try {
        return run(parse_options(argc, argv));
    } catch (const std::exception &error) {
        std::cerr << "LOGPERF_ERROR model=" << logperf::model.name << ' ' << error.what() << '
';
        return 2;
    }
}
