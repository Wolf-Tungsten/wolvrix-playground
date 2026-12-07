// Stream settled low phases from the historical Verilator FST into LPTrace1.
#include "fstapi.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace {
using Word = std::uint64_t;

struct Reader {
    fstReaderContext *ctx;
    ~Reader() { if (ctx) fstReaderClose(ctx); }
};

enum class Op { handle, literal, bits, head, tail, shl, shr, pad, cat, and_, or_, xor_, not_,
                add, sub, eq, neq, lt, leq, gt, geq, orr, andr, xorr, mux };

struct Instruction {
    Op op;
    unsigned width;
    Word value;
};

constexpr Word mask(unsigned width) {
    return width < 64 ? (Word{1} << width) - 1 : ~Word{0};
}

using Expression = std::vector<Instruction>;

unsigned arity(Op op) {
    switch (op) {
    case Op::handle: case Op::literal: return 0;
    case Op::not_: case Op::orr: case Op::andr: case Op::xorr: return 1;
    case Op::bits: case Op::mux: return 3;
    default: return 2;
    }
}

Word evaluate(Op op, const Instruction &a, const Instruction &b, const Instruction &c) {
    const Word x = a.value;
    const Word y = b.value;
    switch (op) {
    case Op::bits: return c.value < 64 ? x >> c.value : 0;
    case Op::head: return a.width - y < 64 ? x >> (a.width - y) : 0;
    case Op::tail: case Op::pad: return x;
    case Op::shl: return y < 64 ? x << y : 0;
    case Op::shr: return y < 64 ? x >> y : 0;
    case Op::cat: return b.width < 64 ? (x << b.width) | y : y;
    case Op::and_: return x & y;
    case Op::or_: return x | y;
    case Op::xor_: return x ^ y;
    case Op::not_: return ~x;
    case Op::add: return x + y;
    case Op::sub: return x - y;
    case Op::eq: return x == y;
    case Op::neq: return x != y;
    case Op::lt: return x < y;
    case Op::leq: return x <= y;
    case Op::gt: return x > y;
    case Op::geq: return x >= y;
    case Op::orr: return x != 0;
    case Op::andr: return x == mask(a.width);
    case Op::xorr: return std::popcount(x) % 2;
    case Op::mux: return x ? y : c.value;
    default: throw std::runtime_error("unexpected expression opcode");
    }
}

struct Source {
    std::array<Word, 6> words{};
    unsigned width = 0;
    bool known = false;
};

struct State {
    fstHandle handle;
    bool sample;
};

struct Check {
    std::string name;
    fstHandle endpoint;
    Expression driver;
    std::uint64_t differences = 0;
};

struct Drive {
    std::uint32_t index;
    Word value;
};

class Packer {
  public:
    explicit Packer(fstReaderContext *ctx) : ctx_(ctx), latest_(fstReaderGetMaxHandle(ctx) + 1) {
        fstReaderClrFacProcessMaskAll(ctx);
        use_handle(1, 1);
    }

    void plans(const std::filesystem::path &root, bool checks_only, bool allow_missing) {
        std::ifstream inputs(root / "input-plan.tsv");
        std::ifstream states(root / "state.tsv");
        std::ifstream checks(root / "input-checks.tsv");
        if (!inputs || !states || !checks) throw std::runtime_error("cannot open trace plans");
        std::string line;
        std::getline(inputs, line);
        while (!checks_only && std::getline(inputs, line)) {
            std::istringstream row(line);
            std::uint32_t index;
            unsigned width;
            if (!(row >> index >> width) || index < inputs_.size() || index >= input_count_ ||
                (!allow_missing && index != inputs_.size()) || !width || width > 384) {
                throw std::runtime_error("invalid or incomplete input row: " + line);
            }
            inputs_.resize(index);
            inputs_.push_back(read_expression(row, width));
        }
        if (allow_missing) inputs_.resize(input_count_);
        input_words_ = static_cast<std::uint32_t>(inputs_.size());
        for (std::uint32_t i = 0; i < inputs_.size(); ++i) {
            if (!inputs_[i].empty()) {
                for (unsigned word = 1; word * 64 < inputs_[i].back().width; ++word) {
                    high_inputs_.emplace_back(i, word);
                    ++input_words_;
                }
            }
        }
        std::getline(states, line);
        while (!checks_only && std::getline(states, line)) {
            std::istringstream row(line);
            std::uint32_t index;
            std::string name;
            unsigned width;
            fstHandle handle;
            bool sample;
            if (!(row >> index >> name >> width >> handle >> sample) || index != states_.size()) {
                throw std::runtime_error("invalid state row: " + line);
            }
            use_handle(handle, width);
            states_.push_back({handle, sample});
            if (sample) samples_.push_back(index);
        }
        std::getline(checks, line);
        while (std::getline(checks, line)) {
            std::istringstream row(line);
            std::uint32_t index;
            unsigned width;
            Check check;
            std::string expression;
            if (!(row >> index >> check.name >> width >> check.endpoint) ||
                !std::getline(row, expression, '\t') || !std::getline(row, expression, '\t')) {
                throw std::runtime_error("invalid crosscheck row: " + line);
            }
            std::istringstream expr(expression);
            use_handle(check.endpoint, width);
            try {
                check.driver = read_expression(expr, width);
            } catch (const std::exception &error) {
                throw std::runtime_error(check.name + ": " + error.what() + " in " + expression);
            }
            checks_.push_back(std::move(check));
        }
        if ((!checks_only && (inputs_.size() != input_count_ || samples_.size() != 200)) || checks_.size() != 500) {
            throw std::runtime_error("unexpected input, register sample or crosscheck counts");
        }
        previous_.resize(input_words_ + states_.size());
        changes_.reserve(previous_.size());
    }

    int pack(const std::filesystem::path &output, std::uint64_t cycles) {
        limit_ = cycles;
        std::filesystem::path partial(output.string() + ".partial");
        if (!inputs_.empty()) {
            output_.open(partial, std::ios::binary | std::ios::trunc);
            if (!output_) throw std::runtime_error("cannot open LPTrace1 output");
            output_.write("LPTrace1", 8);
            write(cycles);
            write(input_words_);
            write(static_cast<std::uint32_t>(states_.size()));
        }
        if (!fstReaderIterBlocks2(ctx_, callback, nullptr, this, nullptr)) {
            throw std::runtime_error("FST value iteration failed");
        }
        if (pending_cycle_) finish_sample();
        if (cycles_ != limit_ || (!inputs_.empty() && !first_reset_)) {
            throw std::runtime_error("missing requested rising edges or initial reset");
        }
        if (output_.is_open()) {
            output_.close();
            if (!output_) throw std::runtime_error("could not finalize LPTrace1 file");
        }
        std::ofstream evidence(output.parent_path() / "crosscheck-results.tsv");
        evidence << "name\tcycles\tmismatches\n";
        std::size_t mismatched = 0;
        Word differences = 0;
        for (const auto &check : checks_) {
            evidence << check.name << '\t' << cycles_ << '\t' << check.differences << '\n';
            mismatched += check.differences != 0;
            differences += check.differences;
        }
        const auto bytes = inputs_.empty() ? 0 : std::filesystem::file_size(partial);
        const auto missing = std::count_if(inputs_.begin(), inputs_.end(), [](const auto &input) { return input.empty(); });
        const auto summary_name = inputs_.empty() ? "check.json" : missing ? "incomplete-pack.json" : "pack.json";
        std::ofstream summary(output.parent_path() / summary_name);
        summary << "{\n  \"cycles\": " << cycles_ << ",\n  \"reset_cycles\": " << resets_
                << ",\n  \"first_rising_time\": " << first_time_ << ",\n  \"last_rising_time\": " << last_time_
                << ",\n  \"dump_high_cycles\": " << dumps_ << ",\n  \"dump_high_window_cycles\": " << window_dumps_
                << ",\n  \"input_change_records\": " << input_changes_ << ",\n  \"state_change_records\": " << state_changes_
                << ",\n  \"trace_bytes\": " << bytes << ",\n  \"crosschecked_leaves\": " << checks_.size()
                << ",\n  \"mismatched_leaves\": " << mismatched << ",\n  \"mismatched_values\": " << differences << "\n}\n";
        summary.flush();
        evidence.flush();
        if (!summary || !evidence) throw std::runtime_error("could not write trace evidence");
        if (mismatched) return 1;
        if (!inputs_.empty()) std::filesystem::rename(partial, output);
        return 0;
    }

  private:
    static constexpr std::size_t input_count_ = 13202;
    fstReaderContext *ctx_;
    std::vector<Source> latest_;
    std::vector<Expression> inputs_;
    std::vector<std::pair<std::uint32_t, unsigned>> high_inputs_;
    std::uint32_t input_words_ = 0;
    std::vector<State> states_;
    std::vector<unsigned> samples_;
    std::vector<Check> checks_;
    std::vector<Instruction> stack_;
    std::vector<Word> previous_;
    std::vector<Drive> changes_;
    std::ofstream output_;
    Word limit_ = 0, cycles_ = 0, resets_ = 0, dumps_ = 0, window_dumps_ = 0;
    Word first_time_ = 0, last_time_ = 0, input_changes_ = 0, state_changes_ = 0;
    Word time_ = 0, last_rising_ = 0;
    bool initialized_ = false, first_reset_ = false, pending_cycle_ = false;
    bool pre_edge_reset_ = false;

    template <typename T> void write(T value) {
        static_assert(std::endian::native == std::endian::little);
        output_.write(reinterpret_cast<const char *>(&value), sizeof(value));
    }

    void use_handle(fstHandle handle, unsigned width) {
        if (!handle || !width || width > 384) throw std::runtime_error("invalid FST handle or width");
        auto &signal = latest_.at(handle);
        if (signal.width && signal.width != width) throw std::runtime_error("FST handle has inconsistent widths");
        signal.width = width;
        fstReaderSetFacProcessMask(ctx_, handle);
    }

    Expression read_expression(std::istream &stream, unsigned width) {
        static const std::unordered_map<std::string, Op> operations = {
            {"h", Op::handle}, {"c", Op::literal}, {"n", Op::literal},
            {"bits", Op::bits}, {"head", Op::head}, {"tail", Op::tail}, {"shl", Op::shl},
            {"shr", Op::shr}, {"pad", Op::pad}, {"cat", Op::cat}, {"and", Op::and_},
            {"or", Op::or_}, {"xor", Op::xor_}, {"not", Op::not_}, {"add", Op::add},
            {"sub", Op::sub}, {"eq", Op::eq}, {"neq", Op::neq}, {"lt", Op::lt},
            {"leq", Op::leq}, {"gt", Op::gt}, {"geq", Op::geq}, {"orr", Op::orr},
            {"andr", Op::andr}, {"xorr", Op::xorr}, {"mux", Op::mux},
        };
        Expression expression;
        std::string token;
        unsigned depth = 0;
        while (stream >> token) {
            const auto first = token.find(':');
            const auto second = token.find(':', first + 1);
            const auto op = operations.at(token.substr(0, first));
            const auto bits = static_cast<unsigned>(std::stoul(token.substr(first + 1, second - first - 1)));
            const auto value = second == std::string::npos ? 0 : std::stoull(token.substr(second + 1));
            if (bits > 384 || (bits > 64 && op != Op::handle) || arity(op) > depth) {
                throw std::runtime_error("invalid trace expression");
            }
            if (op == Op::handle) use_handle(value, bits);
            expression.push_back({op, bits, value});
            depth += 1 - arity(op);
        }
        if (depth != 1 || expression.back().width != width) throw std::runtime_error("invalid expression width");
        return expression;
    }

    Word source(fstHandle handle, unsigned word = 0) const {
        const auto &entry = latest_[handle];
        if (!entry.known) throw std::runtime_error("uninitialized FST handle " + std::to_string(handle));
        return entry.words[word];
    }

    Word calculate(const Expression &expression, unsigned word = 0) {
        if (expression.size() == 1) {
            const auto &inst = expression.front();
            return inst.op == Op::handle ? source(inst.value, word) : inst.value;
        }
        stack_.clear();
        for (auto inst : expression) {
            const auto count = arity(inst.op);
            if (count) {
                const auto base = stack_.size() - count;
                const auto &a = stack_[base];
                const auto &b = count >= 2 ? stack_[base + 1] : a;
                const auto &c = count == 3 ? stack_[base + 2] : a;
                inst.value = evaluate(inst.op, a, b, c) & mask(inst.width);
                stack_.resize(base);
            } else if (inst.op == Op::handle) {
                inst.value = source(inst.value);
            }
            stack_.push_back(inst);
        }
        return stack_.back().value;
    }

    void change(std::uint32_t index, Word value) {
        if (!cycles_ || previous_[index] != value) {
            changes_.push_back({index, value});
            previous_[index] = value;
        }
    }

    void sample(Word rising) {
        if (cycles_ >= limit_) return;
        if (!cycles_) {
            first_reset_ = !inputs_.empty() && calculate(inputs_[1]) != 0;
            first_time_ = rising;
        } else if (rising != last_rising_ + 2) {
            throw std::runtime_error("nonconsecutive reference rising edges");
        }
        last_rising_ = last_time_ = rising;
        for (auto &check : checks_) {
            const auto expected = source(check.endpoint);
            const auto actual = calculate(check.driver);
            bool differs = actual != expected;
            for (unsigned word = 1; word * 64 < check.driver.back().width; ++word) {
                differs |= source(check.endpoint, word) != calculate(check.driver, word);
            }
            if (differs) {
                if (!check.differences) {
                    std::cerr << "LOGPERF_DRIVER_DIFF cycle=" << cycles_ << " input=" << check.name
                              << " driver=" << actual << " endpoint=" << expected << '\n';
                }
                ++check.differences;
            }
        }
        if (inputs_.empty()) {
            ++cycles_;
            return;
        }
        pre_edge_reset_ = calculate(inputs_[1]) != 0;
        const auto dump = calculate(inputs_[5]) != 0;
        dumps_ += dump;
        const auto endpoint_cycle = calculate(inputs_[2]);
        window_dumps_ += !pre_edge_reset_ && endpoint_cycle >= 8000 && endpoint_cycle <= 20000 && dump;
        changes_.clear();
        for (std::uint32_t i = 0; i < inputs_.size(); ++i) {
            if (i != 1 && !inputs_[i].empty()) change(i, calculate(inputs_[i]));
        }
        for (std::uint32_t i = 0; i < high_inputs_.size(); ++i) {
            const auto [input, word] = high_inputs_[i];
            change(inputs_.size() + i, calculate(inputs_[input], word));
        }
        const auto input_changes = changes_.size();
        if (!cycles_ || (!pre_edge_reset_ && endpoint_cycle % 1000 == 0)) {
            for (std::uint32_t i = 0; i < states_.size(); ++i) {
                change(input_words_ + i, source(states_[i].handle));
            }
        } else {
            for (const auto i : samples_) change(input_words_ + i, source(states_[i].handle));
        }
        state_changes_ += changes_.size() - input_changes;
        input_changes_ += input_changes;
        pending_cycle_ = true;
    }

    void finish_sample() {
        if (source(1) != 1) throw std::runtime_error("expected observed high clock at rising edge");
        // The Verilator host can deassert external reset in the same evaluation as a rising
        // edge. Capture the value evaluated at that edge. Other drives use the settled low phase.
        const auto reset = calculate(inputs_[1]);
        resets_ += reset != 0;
        if (!cycles_ || reset != previous_[1]) {
            const auto position = std::lower_bound(changes_.begin(), changes_.end(), 1u,
                                                   [](const Drive &drive, auto index) { return drive.index < index; });
            changes_.insert(position, {1, reset});
            previous_[1] = reset;
            ++input_changes_;
        }
        write(static_cast<std::uint32_t>(changes_.size()));
        for (const auto &delta : changes_) {
            write(delta.index);
            write(delta.value);
        }
        ++cycles_;
        pending_cycle_ = false;
    }

    static void callback(void *user, Word time, fstHandle handle, const unsigned char *raw) {
        auto &self = *static_cast<Packer *>(user);
        if (self.cycles_ >= self.limit_) return;
        if (!self.initialized_ || time != self.time_) {
            if (self.initialized_ && time < self.time_) throw std::runtime_error("FST timestamp rollback");
            if (self.pending_cycle_) self.finish_sample();
            if (self.cycles_ == self.limit_) return;
            // Verilator ends each low phase at odd timestamps, immediately before the next rising edge.
            if (self.initialized_ && self.time_ % 2 == 1) {
                if (time != self.time_ + 1 || self.source(1) != 0) {
                    throw std::runtime_error("expected settled low phase immediately before rising edge");
                }
                self.sample(time);
            }
            self.time_ = time;
            self.initialized_ = true;
        }
        auto &entry = self.latest_[handle];
        entry.words.fill(0);
        for (unsigned i = 0; i < entry.width; ++i) {
            if (raw[i] != '0' && raw[i] != '1') {
                throw std::runtime_error("unknown FST value for handle " + std::to_string(handle));
            }
            const auto bit = entry.width - 1 - i;
            entry.words[bit / 64] |= Word(raw[i] == '1') << (bit % 64);
        }
        entry.known = true;
    }
};
} // namespace

int main(int argc, char **argv) {
    try {
        if (argc < 5 || argc > 6) {
            throw std::runtime_error("usage: logperf_pack FST PLAN_DIR OUTPUT CYCLES [--checks-only|--allow-missing]");
        }
        const bool checks_only = argc == 6 && std::string_view(argv[5]) == "--checks-only";
        const bool allow_missing = argc == 6 && std::string_view(argv[5]) == "--allow-missing";
        if (argc == 6 && !checks_only && !allow_missing) throw std::runtime_error("unknown option");
        Reader reader{fstReaderOpen(argv[1])};
        if (!reader.ctx) throw std::runtime_error("cannot open FST");
        Packer packer(reader.ctx);
        packer.plans(argv[2], checks_only, allow_missing);
        return packer.pack(argv[3], std::stoull(argv[4]));
    } catch (const std::exception &error) {
        std::cerr << "LOGPERF_PACK_ERROR " << error.what() << '\n';
        return 2;
    }
}
