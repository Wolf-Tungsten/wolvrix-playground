#include "rob_replay.hpp"

#include <array>
#include <bit>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <filesystem>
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

using namespace rob_replay;
using Clock = std::chrono::steady_clock;
std::uint64_t assertion_count = 0;
// The first waveform timestamp is clock-high and has no preceding rising edge.
// Apply its reset stimulus to initialize the model, then compare from record 1.
constexpr std::size_t stimulus_only_records = 1;

struct Options {
    enum Mode { invalid, verify, measure } mode = invalid;
    std::string trace;
    std::string mask;
    std::string capture_unobserved;
    std::string compare_unobserved;
    std::size_t steady_start = 8000;
    std::size_t limit = 0;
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
            continue;
        }
        if (++i == argc) {
            throw std::runtime_error("missing value for " + std::string(name));
        }
        const std::string_view value(argv[i]);
        if (name == "--trace") {
            options.trace = value;
        } else if (name == "--trace-mask") {
            options.mask = value;
        } else if (name == "--steady-start") {
            options.steady_start = parse_number(value);
        } else if (name == "--limit") {
            options.limit = parse_number(value);
        } else if (name == "--capture-unobserved") {
            options.capture_unobserved = value;
        } else if (name == "--compare-unobserved") {
            options.compare_unobserved = value;
        } else {
            throw std::runtime_error("unknown argument: " + std::string(name));
        }
    }
    if (options.mode == Options::invalid || options.trace.empty() || options.mask.empty()) {
        throw std::runtime_error("usage: replay --verify|--measure --trace PATH --trace-mask PATH "
                                 "[--steady-start N] [--limit N] "
                                 "[--capture-unobserved PATH|--compare-unobserved PATH]");
    }
    if ((!options.capture_unobserved.empty() && !options.compare_unobserved.empty()) ||
        (options.mode != Options::verify &&
         (!options.capture_unobserved.empty() || !options.compare_unobserved.empty()))) {
        throw std::runtime_error("select one unobserved-output option in verify mode only");
    }
    return options;
}

struct Trace {
    std::size_t cycles;
    std::size_t stride;
    std::unique_ptr<std::uint64_t[]> records;
    std::vector<std::uint64_t> compare_mask;
    std::size_t observed_words;

    const std::uint64_t *record(std::size_t cycle) const {
        return records.get() + cycle * stride;
    }
};

Trace load_trace(const Options &options) {
    static_assert(std::endian::native == std::endian::little);
    std::ifstream file(options.trace, std::ios::binary | std::ios::ate);
    if (!file) {
        throw std::runtime_error("cannot open trace: " + options.trace);
    }
    const auto size = file.tellg();
    file.seekg(0);
    std::array<char, 8> magic{};
    std::uint64_t cycles = 0;
    std::uint32_t inputs = 0;
    std::uint32_t outputs = 0;
    file.read(magic.data(), magic.size());
    file.read(reinterpret_cast<char *>(&cycles), sizeof(cycles));
    file.read(reinterpret_cast<char *>(&inputs), sizeof(inputs));
    file.read(reinterpret_cast<char *>(&outputs), sizeof(outputs));
    if (!file || std::string_view(magic.data(), magic.size()) != "RobTrc01" || !cycles) {
        throw std::runtime_error("invalid RobTrc01 header");
    }
    if (inputs != model.input_words || outputs != model.outputs.size()) {
        throw std::runtime_error("trace and model layouts differ");
    }
    const std::size_t stride = 1 + static_cast<std::size_t>(inputs) + outputs;
    const std::size_t bytes_per_cycle = stride * sizeof(std::uint64_t);
    const auto bytes = size - std::streamoff(24);
    if (bytes < 0 || static_cast<std::uint64_t>(bytes) / bytes_per_cycle != cycles ||
        static_cast<std::uint64_t>(bytes) % bytes_per_cycle) {
        throw std::runtime_error("trace length disagrees with header");
    }
    if (options.limit > cycles) {
        throw std::runtime_error("cycle limit exceeds trace length");
    }
    if (options.limit) {
        cycles = options.limit;
    }
    Trace trace{cycles, stride, std::make_unique_for_overwrite<std::uint64_t[]>(cycles * stride),
                std::vector<std::uint64_t>(outputs), 0};
    if (!file.read(reinterpret_cast<char *>(trace.records.get()), cycles * bytes_per_cycle)) {
        throw std::runtime_error("trace read failed");
    }
    if (!(trace.record(0)[0] & 1u)) {
        throw std::runtime_error("first trace cycle has reset deasserted");
    }
    std::ifstream mask(options.mask, std::ios::binary | std::ios::ate);
    const std::size_t mask_bytes = outputs * sizeof(std::uint64_t);
    if (!mask || mask.tellg() != static_cast<std::streamoff>(mask_bytes)) {
        throw std::runtime_error("trace mask size disagrees with layout");
    }
    mask.seekg(0);
    if (!mask.read(reinterpret_cast<char *>(trace.compare_mask.data()), mask_bytes)) {
        throw std::runtime_error("trace mask read failed");
    }
    for (std::size_t i = 0; i < outputs; ++i) {
        if (trace.compare_mask[i] > 1) {
            throw std::runtime_error("trace mask entries must be 0 or 1");
        }
        const auto &port = model.outputs[i];
        if (trace.compare_mask[i] && !port.excluded && !port.supported) {
            throw std::runtime_error("no model output mapping for observed leaf " +
                                     std::string(port.name));
        }
        trace.compare_mask[i] = trace.compare_mask[i] && !port.excluded ? UINT64_MAX : 0;
        trace.observed_words += trace.compare_mask[i] != 0;
    }
    if (!trace.observed_words) {
        throw std::runtime_error("trace has no comparable output words");
    }
    return trace;
}

struct Difference {
    std::size_t offset;
    std::uint64_t expected = 0;
    std::uint64_t bits = 0;
};

class UnobservedOutputs {
  public:
    UnobservedOutputs(const Options &options, const Trace &trace) {
        if (options.capture_unobserved.empty() && options.compare_unobserved.empty()) {
            return;
        }
        for (std::size_t word = 0; word < model.outputs.size(); ++word) {
            if (!trace.compare_mask[word] && !model.outputs[word].excluded) {
                if (!model.outputs[word].supported) {
                    throw std::runtime_error("no model output mapping for unobserved leaf " +
                                             std::string(model.outputs[word].name));
                }
                offsets_.push_back(word);
            }
        }
        values_.resize(offsets_.size());
        constexpr std::array magic{'R', 'o', 'b', 'U', 'n', 'v', '0', '2'};
        const std::size_t compared_cycles = trace.cycles - stimulus_only_records;
        const std::array<std::uint64_t, 2> header{compared_cycles, offsets_.size()};
        if (!options.capture_unobserved.empty()) {
            path_ = options.capture_unobserved;
            scratch_ = path_;
            scratch_ += ".partial";
            if (std::filesystem::exists(path_) || std::filesystem::exists(scratch_)) {
                throw std::runtime_error("unobserved-output capture already exists: " + path_.string());
            }
            output_.exceptions(std::ios::failbit | std::ios::badbit);
            output_.open(scratch_, std::ios::binary);
            output_.write(magic.data(), magic.size());
            write_words(header);
            write_words(offsets_);
        } else {
            input_.exceptions(std::ios::failbit | std::ios::badbit);
            input_.open(options.compare_unobserved, std::ios::binary | std::ios::ate);
            const auto words = header.size() + offsets_.size() * (compared_cycles + 1);
            const auto expected_bytes = magic.size() + words * sizeof(std::uint64_t);
            if (input_.tellg() != static_cast<std::streamoff>(expected_bytes)) {
                throw std::runtime_error("unobserved-output capture length differs");
            }
            input_.seekg(0);
            std::array<char, magic.size()> actual_magic{};
            input_.read(actual_magic.data(), actual_magic.size());
            std::array<std::uint64_t, header.size()> actual_header{};
            read_words(actual_header);
            read_words(values_);
            if (actual_magic != magic || actual_header != header || values_ != offsets_) {
                throw std::runtime_error("unobserved-output capture layout differs");
            }
        }
    }

    std::size_t words() const { return offsets_.size(); }

    Difference check(std::span<const std::uint64_t> actual) {
        Difference result{actual.size()};
        if (output_.is_open()) {
            for (std::size_t i = 0; i < offsets_.size(); ++i) {
                values_[i] = actual[offsets_[i]];
            }
            write_words(values_);
        } else if (input_.is_open()) {
            read_words(values_);
            for (std::size_t i = 0; i < offsets_.size(); ++i) {
                const auto offset = offsets_[i];
                const auto bits = actual[offset] ^ values_[i];
                if (bits) {
                    return {offset, values_[i], bits};
                }
            }
        }
        return result;
    }

    void finish() {
        if (output_.is_open()) {
            output_.close();
            std::filesystem::rename(scratch_, path_);
        }
    }

  private:
    std::filesystem::path path_;
    std::filesystem::path scratch_;
    std::ifstream input_;
    std::ofstream output_;
    std::vector<std::uint64_t> offsets_;
    std::vector<std::uint64_t> values_;

    void read_words(std::span<std::uint64_t> words) {
        input_.read(reinterpret_cast<char *>(words.data()), words.size_bytes());
    }

    void write_words(std::span<const std::uint64_t> words) {
        output_.write(reinterpret_cast<const char *>(words.data()), words.size_bytes());
    }
};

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
    std::cout << "ROB_MEASURE segment=" << segment << " cycles=" << cycles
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
    std::size_t reference_mismatch_cycles = 0;
    std::size_t peer_mismatch_cycles = 0;
};

void run_segment(const Trace &trace, void *dut, std::span<std::uint64_t> actual,
                 std::size_t begin, std::size_t end, Result &result,
                 UnobservedOutputs *peer = nullptr) {
    for (std::size_t cycle = begin; cycle < end; ++cycle) {
        const auto *record = trace.record(cycle);
        model.eval(dut, record, actual.data());
        const auto *expected = record + 1 + model.input_words;
        std::uint64_t difference = 0;
        for (std::size_t word = 0; word < actual.size(); ++word) {
            difference |= (actual[word] ^ expected[word]) & trace.compare_mask[word];
        }
        const auto other = peer ? peer->check(actual) : Difference{actual.size()};
        if (peer && (difference || other.bits) && !result.differing_cycles) {
            auto first = other;
            std::string_view source = "peer";
            for (std::size_t word = 0; difference && word < other.offset; ++word) {
                const auto bits = (actual[word] ^ expected[word]) & trace.compare_mask[word];
                if (bits) {
                    first = {word, expected[word], bits};
                    source = "trace";
                    break;
                }
            }
            std::cerr << "ROB_DIFF model=" << model.name << " source=" << source << " cycle=" << cycle
                      << " reset=" << (record[0] & 1u)
                      << " port=" << model.outputs[first.offset].name << " word=" << first.offset
                      << std::hex << " actual=0x" << actual[first.offset]
                      << " expected=0x" << first.expected << " xor=0x" << first.bits
                      << std::dec << '\n';
        }
        result.reference_mismatch_cycles += difference != 0;
        result.peer_mismatch_cycles += other.bits != 0;
        result.differing_cycles += (difference | other.bits) != 0;
    }
}

int run(const Options &options) {
    const auto load_begin = Clock::now();
    const auto trace = load_trace(options);
    const auto loaded = Clock::now();
    std::unique_ptr<void, decltype(model.destroy)> dut(model.create(), model.destroy);
    std::vector<std::uint64_t> outputs(model.outputs.size());
    const auto constructed = Clock::now();
    Result result;
    std::cout << "ROB_PREPARE model=" << model.name << " cycles=" << trace.cycles
              << " observed_output_words=" << trace.observed_words
              << " output_words=" << outputs.size()
              << " load_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(loaded - load_begin).count()
              << " construct_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(constructed - loaded).count()
              << '\n';
    if (options.mode == Options::verify) {
        UnobservedOutputs peer(options, trace);
        const auto start = Clock::now();
        model.eval(dut.get(), trace.record(0), outputs.data());
        run_segment(trace, dut.get(), outputs, stimulus_only_records, trace.cycles, result, &peer);
        const auto elapsed = Clock::now() - start;
        peer.finish();
        const auto compared_cycles = trace.cycles - stimulus_only_records;
        std::cout << "ROB_VERIFY model=" << model.name
                  << " status=" << (result.differing_cycles == 0 ? "pass" : "fail")
                  << " cycles=" << trace.cycles
                  << " skipped_cycles=" << stimulus_only_records
                  << " compared_cycles=" << compared_cycles
                  << " matched_cycles=" << compared_cycles - result.differing_cycles
                  << " mismatch_cycles=" << result.differing_cycles
                  << " reference_mismatch_cycles=" << result.reference_mismatch_cycles
                  << " peer_mismatch_cycles=" << result.peer_mismatch_cycles
                  << " unobserved_words=" << peer.words()
                  << " assertion_count=" << assertion_count
                  << " wall_ns=" << std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count()
                  << '\n';
        return result.differing_cycles == 0 ? 0 : 1;
    }
    if (options.steady_start >= trace.cycles) {
        throw std::runtime_error("steady start must be earlier than the end of trace");
    }
    EventGroup counters;
    auto count_segment = [&](std::size_t begin, std::size_t end) {
        counters.enable();
        const auto start = Clock::now();
        if (begin == 0) {
            model.eval(dut.get(), trace.record(0), outputs.data());
            begin = stimulus_only_records;
        }
        run_segment(trace, dut.get(), outputs, begin, end, result);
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
    const auto steady_time = count_segment(options.steady_start, trace.cycles);
    const auto end_counts = counters.snapshot();
    emit_counts("full", trace.cycles, prefix_time + steady_time, {}, end_counts);
    emit_counts("steady", trace.cycles - options.steady_start, steady_time, prefix_counts, end_counts);
    std::cout << "ROB_MEASURE_STATUS model=" << model.name
              << " skipped_cycles=" << stimulus_only_records
              << " mismatch_cycles=" << result.differing_cycles
              << " assertion_count=" << assertion_count << '\n';
    return result.differing_cycles == 0 ? 0 : 1;
}

} // namespace

extern "C" void xs_assert([[maybe_unused]] long long line) { ++assertion_count; }
extern "C" void xs_assert_v2([[maybe_unused]] const char *filename,
                             [[maybe_unused]] std::int64_t line) { ++assertion_count; }

int main(int argc, char **argv) {
    try {
        return run(parse_options(argc, argv));
    } catch (const std::exception &error) {
        std::cerr << "ROB_ERROR model=" << rob_replay::model.name << ' ' << error.what() << '\n';
        return 2;
    }
}
