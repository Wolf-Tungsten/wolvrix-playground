#include <array>
#include <bit>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

#include <linux/perf_event.h>
#include <sys/ioctl.h>
#include <sys/personality.h>
#include <sys/syscall.h>
#include <sched.h>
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

#if defined(LOGPERF_MEASURE_COUNTS)
#include "logperf_count_snapshot.hpp"
#endif

namespace {

using Word = std::uint64_t;
using Setter = void (*)(Dut &, const Word *);
using Clock = std::chrono::steady_clock;
constexpr Word window_start = 8000;
constexpr Word window_end = 20000;
Word assertions = 0;

struct InputWord {
    std::uint32_t port;
    std::uint32_t offset;
    std::uint32_t storage;
    unsigned width;
};

#include "logperf_adapter.inc"

struct Delta {
    std::uint32_t index;
    Word value;
};

struct Record {
    std::size_t begin;
    std::size_t end;
    bool reset;
};

struct Trace {
    std::vector<Delta> changes;
    std::vector<Record> records;
    std::size_t window_begin = 0;
    std::size_t reset_edges = 0;
};

template <typename Number>
Number read_number(std::ifstream &file) {
    Number number;
    if (!file.read(reinterpret_cast<char *>(&number), sizeof(number))) {
        throw std::runtime_error("truncated LPTrace1 header or record");
    }
    return number;
}

Trace load_trace(const char *trace_path, const char *edges_path) {
    static_assert(std::endian::native == std::endian::little);
    std::ifstream file(trace_path, std::ios::binary);
    std::ifstream edges(edges_path);
    std::string line;
    std::getline(edges, line);
    std::array<char, 8> magic{};
    file.read(magic.data(), magic.size());
    if (std::string_view(magic.data(), magic.size()) != "LPTrace1" ||
        line != "record\tfst_time\ttimer_low\ttimer_high\treset_low\treset_high") {
        throw std::runtime_error("invalid LPTrace1 or edge trace header");
    }
    const Word records = read_number<Word>(file);
    const auto inputs = read_number<std::uint32_t>(file);
    const auto states = read_number<std::uint32_t>(file);
    if (inputs != std::size(input_layout) || records < window_end) {
        throw std::runtime_error("input trace and model layouts differ");
    }
    constexpr auto delta_size = sizeof(std::uint32_t) + sizeof(Word);
    std::vector<char> buffer((inputs + states) * delta_size);
    std::vector<Word> values(input_words);
    Trace trace;
    trace.records.reserve(records);
    const auto data_begin = file.tellg();
    file.seekg(0, std::ios::end);
    const auto data_size = file.tellg() - data_begin;
    file.seekg(data_begin);
    if (data_size < 0) throw std::runtime_error("invalid input trace size");
    trace.changes.reserve(data_size / delta_size);
    Word last_guest = 0;
    for (Word i = 0; i < records; ++i) {
        Word record, timestamp, timer_low, timer_high;
        bool reset_low, reset_high;
        if (!(edges >> record >> timestamp >> timer_low >> timer_high >> reset_low >> reset_high) ||
            record != i || timestamp != 2 * (i + 1)) {
            throw std::runtime_error("invalid edge record");
        }
        const auto count = read_number<std::uint32_t>(file);
        if (count > inputs + states || (!i && count != inputs + states) ||
            !file.read(buffer.data(), count * delta_size)) {
            throw std::runtime_error("invalid LPTrace1 change payload");
        }
        const auto begin = trace.changes.size();
        for (std::uint32_t j = 0; j < count; ++j) {
            Delta delta{};
            const auto *bytes = buffer.data() + j * delta_size;
            std::memcpy(&delta.index, bytes, sizeof(delta.index));
            std::memcpy(&delta.value, bytes + sizeof(delta.index), sizeof(delta.value));
            if (delta.index >= inputs) break;  // Reference state is packed after input words.
            if (j && delta.index <= trace.changes.back().index) {
                throw std::runtime_error("LPTrace1 indices out of order");
            }
            const auto layout = input_layout[delta.index];
            if (layout.width < 64 && delta.value >> layout.width) {
                throw std::runtime_error("input value exceeds layout width");
            }
            values[layout.storage] = delta.value;
            trace.changes.push_back(delta);
        }
        if (values[0] || values[1] != reset_high || values[2] != timer_low || (!i && !reset_high)) {
            throw std::runtime_error("LPTrace1 clock/reset/timer disagrees with edge record");
        }
        if (reset_high) {
            if (last_guest || timer_high) throw std::runtime_error("unexpected reset edge");
            ++trace.reset_edges;
        } else {
            if (timer_low != last_guest || timer_high != ++last_guest) {
                throw std::runtime_error("non-contiguous guest timer");
            }
            if (timer_low == window_start) trace.window_begin = i;
        }
        trace.records.push_back({begin, trace.changes.size(), reset_high});
    }
    if ((edges >> line) || !edges.eof() || file.peek() != std::char_traits<char>::eof() || file.bad() ||
        !trace.window_begin || last_guest != window_end || records - trace.window_begin != window_end - window_start) {
        throw std::runtime_error("trace does not span the complete guest window");
    }
    return trace;
}

template <bool Apply>
[[gnu::noinline]] void drive(Dut &dut, std::span<const Delta> changes, std::span<Word> values) {
    for (const auto delta : changes) {
        values[input_layout[delta.index].storage] = delta.value;
    }
    std::uint32_t previous = std::size(setters);
    for (const auto delta : changes) {
        const auto layout = input_layout[delta.index];
        if (layout.port == previous) continue;
        previous = layout.port;
        if constexpr (Apply) {
            setters[layout.port](dut, values.data() + layout.offset);
        } else {
            // Retain input indexing and address calculation in the empty control.
            asm volatile("" : : "r"(setters[layout.port]), "r"(values.data() + layout.offset) : "memory");
        }
    }
}

void step(Dut &dut, [[maybe_unused]] bool reset) {
#if defined(LOGPERF_GSIM)
    dut.step();
    if (reset) dut.resetAll();
#else
    dut.clock = false;
    dut.eval();
    dut.clock = true;
    dut.eval();
#endif
}

enum class Mode { model, inputs, empty };

template <Mode mode>
void run_segment(Dut &dut, const Trace &trace, std::span<Word> values, std::span<const Record> records) {
    for (const auto &record : records) {
        const auto changes = std::span(trace.changes).subspan(record.begin, record.end - record.begin);
        drive<mode != Mode::empty>(dut, changes, values);
        if constexpr (mode == Mode::model) step(dut, record.reset);
    }
}

struct Event {
    const char *name;
    std::uint32_t type;
    Word config;
};

constexpr Word cache_miss(Word cache) {
    return cache | (PERF_COUNT_HW_CACHE_OP_READ << 8) | (PERF_COUNT_HW_CACHE_RESULT_MISS << 16);
}

constexpr Word raw_event(Word event, Word umask = 0, Word cmask = 0) {
    return (event & 0xff) | (event & 0xf00) << 24 | umask << 8 | cmask << 24;
}

constexpr Event cycles{"cpu_cycles", PERF_TYPE_HARDWARE, PERF_COUNT_HW_CPU_CYCLES};
constexpr std::array core_events{
    cycles,
    Event{"instructions", PERF_TYPE_HARDWARE, PERF_COUNT_HW_INSTRUCTIONS},
    Event{"branches", PERF_TYPE_HARDWARE, PERF_COUNT_HW_BRANCH_INSTRUCTIONS},
    Event{"branch_misses", PERF_TYPE_HARDWARE, PERF_COUNT_HW_BRANCH_MISSES},
};
constexpr std::array l1_events{
    cycles,
    Event{"l1i_misses", PERF_TYPE_HW_CACHE, cache_miss(PERF_COUNT_HW_CACHE_L1I)},
    Event{"itlb_misses", PERF_TYPE_HW_CACHE, cache_miss(PERF_COUNT_HW_CACHE_ITLB)},
    Event{"l1d_load_misses", PERF_TYPE_HW_CACHE, cache_miss(PERF_COUNT_HW_CACHE_L1D)},
};
constexpr std::array frontend_events{
    cycles,
    Event{"fe_empty_dispatch_slots", PERF_TYPE_RAW, raw_event(0x1a0, 0x01)},
    Event{"fe_no_dispatch_cycles", PERF_TYPE_RAW, raw_event(0x1a0, 0x01, 8)},
    Event{"op_queue_empty_cycles", PERF_TYPE_RAW, raw_event(0xa9)},
};
constexpr std::array outer_events{
    cycles,
    Event{"llc_load_misses", PERF_TYPE_HW_CACHE, cache_miss(PERF_COUNT_HW_CACHE_LL)},
    Event{"l2_demand_icache_data_misses", PERF_TYPE_RAW, raw_event(0x64, 0x09)},
    Event{"l1i_tag_misses", PERF_TYPE_RAW, raw_event(0x18e, 0x18)},
};
constexpr std::array total_events{
    cycles,
    Event{"instructions", PERF_TYPE_HARDWARE, PERF_COUNT_HW_INSTRUCTIONS},
};
constexpr std::array itlb_events{
    cycles,
    Event{"itlb_l1_miss_l2_hit", PERF_TYPE_RAW, raw_event(0x84)},
    Event{"itlb_l1_miss_l2_miss", PERF_TYPE_RAW, raw_event(0x85, 0x0f)},
};

std::span<const Event> events_for(std::string_view group) {
    if (group == "core") return core_events;
    if (group == "l1") return l1_events;
    if (group == "frontend") return frontend_events;
    if (group == "outer") return outer_events;
    if (group == "total") return total_events;
    if (group == "itlb") return itlb_events;
    if (group.empty()) return {};
    throw std::runtime_error("unknown PMU group");
}

class CounterGroup {
  public:
    explicit CounterGroup(std::span<const Event> events) {
        for (const auto &event : events) {
            perf_event_attr attr{};
            attr.size = sizeof(attr);
            attr.type = event.type;
            attr.config = event.config;
            attr.disabled = fds_.empty();
            attr.exclude_kernel = 1;
            attr.exclude_hv = 1;
            attr.read_format = PERF_FORMAT_GROUP | PERF_FORMAT_TOTAL_TIME_ENABLED | PERF_FORMAT_TOTAL_TIME_RUNNING;
            const auto fd = static_cast<int>(syscall(SYS_perf_event_open, &attr, 0, -1,
                                                    fds_.empty() ? -1 : fds_.front(), PERF_FLAG_FD_CLOEXEC));
            if (fd < 0) {
                const int error = errno;
                if (error == ENOENT || error == EOPNOTSUPP || error == EINVAL) {
                    std::cerr << "LOGPERF_UNAVAILABLE " << event.name << " errno=" << error << '\n';
                    continue;
                }
                close_all();
                throw std::system_error(error, std::generic_category(), event.name);
            }
            fds_.push_back(fd);
            names_.push_back(event.name);
        }
        if (!events.empty() && (names_.empty() || names_.front() != std::string_view("cpu_cycles"))) {
            close_all();
            throw std::runtime_error("PMU CPU cycles event unavailable");
        }
    }

    ~CounterGroup() { close_all(); }
    CounterGroup(const CounterGroup &) = delete;
    CounterGroup &operator=(const CounterGroup &) = delete;

    void command(unsigned long request) const {
        if (!fds_.empty() && ioctl(fds_.front(), request, PERF_IOC_FLAG_GROUP) != 0) {
            throw std::system_error(errno, std::generic_category(), "perf event group ioctl");
        }
    }

    void print() const {
        if (fds_.empty()) return;
        std::vector<Word> result(3 + fds_.size());
        const auto bytes = result.size() * sizeof(Word);
        if (read(fds_.front(), result.data(), bytes) != static_cast<ssize_t>(bytes) ||
            result[0] != fds_.size() || !result[1] || !result[2]) {
            throw std::runtime_error("PMU group did not run in the requested window");
        }
        std::cout << "LOGPERF_PMU perf_enabled_ns=" << result[1] << " perf_running_ns=" << result[2];
        for (std::size_t i = 0; i < names_.size(); ++i) {
            std::cout << ' ' << names_[i] << '=' << result[3 + i];
        }
        std::cout << '\n';
    }

  private:
    std::vector<int> fds_;
    std::vector<const char *> names_;

    void close_all() const {
        for (int fd : fds_) close(fd);
    }
};

class Control {
  public:
    Control(const char *control, const char *ack) {
        if (!control) return;
        control_.open(control);
        ack_.open(ack);
        if (!control_ || !ack_) throw std::runtime_error("cannot open PMU control FIFOs");
    }

    void command(const char *name) {
        if (!control_.is_open()) return;
        std::string result;
        control_ << name << '\n' << std::flush;
        if (!control_ || !std::getline(ack_, result)) {
            throw std::runtime_error("perf control acknowledgement failed");
        }
        // perf may write the trailing NUL after the newline delimiter.
        const std::string_view reply(result);
        const auto first = reply.find_first_not_of('\0');
        const auto last = reply.find_last_not_of('\0');
        if (first == std::string_view::npos || reply.substr(first, last - first + 1) != "ack") {
            throw std::runtime_error("perf control acknowledgement failed");
        }
    }

  private:
    std::ofstream control_;
    std::ifstream ack_;
};

struct Options {
    const char *trace;
    const char *edges;
    const char *control = nullptr;
    const char *ack = nullptr;
    std::string_view group;
    Mode mode = Mode::model;
};

Options parse_options(int argc, char **argv) {
    if (argc < 4) throw std::runtime_error("usage: logperf_measure TRACE EDGES --plain|--group GROUP|--control CTL ACK [--mode model|inputs|empty]");
    Options options{argv[1], argv[2]};
    int index = 3;
    const std::string_view command = argv[index++];
    if (command == "--group" && index < argc) {
        options.group = argv[index++];
    } else if (command == "--control" && index + 1 < argc) {
        options.control = argv[index++];
        options.ack = argv[index++];
        options.group = "total";
    } else if (command != "--plain") {
        throw std::runtime_error("invalid measurement command");
    }
    if (index + 2 == argc && std::string_view(argv[index]) == "--mode") {
        const std::string_view mode = argv[index + 1];
        if (mode == "inputs") options.mode = Mode::inputs;
        else if (mode == "empty") options.mode = Mode::empty;
        else if (mode != "model") throw std::runtime_error("invalid replay mode");
        index += 2;
    }
    if (index != argc) throw std::runtime_error("unexpected measurement argument");
    return options;
}

template <Mode mode>
int measure(const Options &options) {
    cpu_set_t affinity;
    CPU_ZERO(&affinity);
    const int process_personality = personality(0xffffffffUL);
    if (sched_getaffinity(0, sizeof(affinity), &affinity) || CPU_COUNT(&affinity) != 1 ||
        !CPU_ISSET(2, &affinity) || process_personality < 0 || !(process_personality & ADDR_NO_RANDOMIZE)) {
        throw std::runtime_error("measurement requires CPU 2 affinity and ASLR disabled");
    }
    const auto trace = load_trace(options.trace, options.edges);
    auto dut = std::make_unique<Dut>();
#if !defined(LOGPERF_GSIM)
    dut->init();
#endif
    std::vector<Word> values(input_words);
    const auto records = std::span(trace.records);
    CounterGroup pmu(events_for(options.group));
    Control control(options.control, options.ack);
    run_segment<mode>(*dut, trace, values, records.first(trace.window_begin));
#if defined(LOGPERF_MEASURE_COUNTS)
    snapshot_counts(*dut, "start");
#endif
    control.command("enable");
    const auto before = Clock::now();
    pmu.command(PERF_EVENT_IOC_ENABLE);
    run_segment<mode>(*dut, trace, values, records.subspan(trace.window_begin));
    pmu.command(PERF_EVENT_IOC_DISABLE);
    const auto elapsed = Clock::now() - before;
    control.command("disable");
#if defined(LOGPERF_MEASURE_COUNTS)
    snapshot_counts(*dut, "end");
#endif
    pmu.print();
    std::cout << "LOGPERF_MEASURE guest_start=" << window_start << " guest_end=" << window_end
              << " guest_cycles=" << window_end - window_start << " records=" << trace.records.size()
              << " reset_edges=" << trace.reset_edges << " cpu=2 aslr=off assertions=" << assertions
              << " wall_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count() << '\n';
    return assertions ? 1 : 0;
}

} // namespace

extern "C" void xs_assert([[maybe_unused]] long long line) { ++assertions; }
extern "C" void xs_assert_v2([[maybe_unused]] const char *file, [[maybe_unused]] std::int64_t line) { ++assertions; }

int main(int argc, char **argv) {
    try {
        const auto options = parse_options(argc, argv);
        switch (options.mode) {
        case Mode::model: return measure<Mode::model>(options);
        case Mode::inputs: return measure<Mode::inputs>(options);
        case Mode::empty: return measure<Mode::empty>(options);
        }
    } catch (const std::exception &error) {
        std::cerr << "LOGPERF_MEASURE_ERROR " << error.what() << '\n';
        return 2;
    }
    return 2;
}
