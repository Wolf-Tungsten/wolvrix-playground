// Read the actual FST with libfst, independently of the generated model and Difftest.
#include "fstapi.h"

#include <bitset>
#include <cstdint>
#include <iostream>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {
using Time = std::uint64_t;
using Changes = std::vector<std::pair<Time, std::string>>;
using Signals = std::map<std::string, Changes>;

void require(bool ok, const std::string& reason)
{
    if (!ok) throw std::runtime_error(reason);
}

void readTrace(const char* path, Time first, Time last, Signals& signals)
{
    std::unique_ptr<fstReaderContext, decltype(&fstReaderClose)> file(fstReaderOpen(path), fstReaderClose);
    auto* reader = file.get();
    require(reader, std::string("Cannot open FST ") + path);
    std::cout << path << " variables=" << fstReaderGetVarCount(reader)
              << " start=" << fstReaderGetStartTime(reader) << " end=" << fstReaderGetEndTime(reader) << '\n';
    require(fstReaderGetStartTime(reader) == first && fstReaderGetEndTime(reader) == last,
            "Incorrect FST capture window");
    require(fstReaderGetTimescale(reader) == -9, "Unexpected FST timescale");

    using Handles = std::map<fstHandle, Changes*>;
    Handles handles;
    std::vector<std::string> scopes{""};
    fstReaderClrFacProcessMaskAll(reader);
    while (const auto* entry = fstReaderIterateHier(reader)) {
        if (entry->htyp == FST_HT_SCOPE) {
            scopes.push_back(scopes.back() + entry->u.scope.name + ".");
        } else if (entry->htyp == FST_HT_UPSCOPE) {
            require(scopes.size() > 1, "Unmatched FST upscope");
            scopes.pop_back();
        } else if (entry->htyp == FST_HT_VAR) {
            const auto& var = entry->u.var;
            std::string name = scopes.back() + var.name;
            // firtool flattens these two bundle ports in the SV model.
            if (name == "SimTop.difftest_logCtrl_begin") name = "SimTop.difftest__DOT__logCtrl__DOT__begin";
            if (name == "SimTop.difftest_logCtrl_end") name = "SimTop.difftest__DOT__logCtrl__DOT__end";
            const auto signal = signals.find(name);
            if (signal == signals.end()) continue;
            handles.emplace(var.handle, &signal->second);
            fstReaderSetFacProcessMask(reader, var.handle);
        }
    }
    require(scopes.size() == 1, "Unclosed FST scope");
    const auto append = [](void* data, Time time, fstHandle handle, const unsigned char* value) {
        auto& watched = *static_cast<Handles*>(data);
        watched.at(handle)->emplace_back(time, reinterpret_cast<const char*>(value));
    };
    require(fstReaderIterBlocks(reader, append, &handles, nullptr) && !fstReaderGetFseekFailed(reader),
            "FST value-change read failed");
    for (const auto& [name, values] : signals) {
        require(!values.empty() && values.front().first == first, "Missing initial value for " + name);
    }
}

void expect(const Signals& signals, const std::string& name, const Changes& expected)
{
    const auto& actual = signals.at(name);
    if (actual == expected) return;
    for (const auto& [time, value] : actual) std::cerr << name << " t=" << time << " value=" << value << '\n';
    throw std::runtime_error("Unexpected FST changes for " + name);
}

void checkFixture(const char* path)
{
    Signals signals{{"SnapshotTop.clock", {}}, {"SnapshotTop.reset", {}}, {"SnapshotTop.din", {}},
                    {"SnapshotTop.count", {}}, {"SnapshotTop.wide", {}},
                    {"SnapshotTop.state.accumulator", {}}, {"SnapshotTop.state.total", {}},
                    {"SnapshotTop.state.bank[3]", {}}};
    readTrace(path, 10, 30, signals);
    expect(signals, "SnapshotTop.clock", {{10, "1"}, {20, "0"}, {30, "1"}});
    expect(signals, "SnapshotTop.reset", {{10, "1"}, {20, "0"}});
    expect(signals, "SnapshotTop.din", {{10, "00000000"}, {20, "00000011"}});
    for (auto name : {"SnapshotTop.count", "SnapshotTop.state.accumulator", "SnapshotTop.state.bank[3]"})
        expect(signals, name, {{10, "00000000"}, {30, "00000011"}});
    const auto wide = [](Time low) {
        return std::bitset<32>(0x01234567).to_string() + std::bitset<64>(low).to_string();
    };
    for (auto name : {"SnapshotTop.wide", "SnapshotTop.state.total"})
        expect(signals, name, {{10, wide(0x89abcdef01234567ULL)}, {30, wide(0x89abcdef0123456aULL)}});
}

void checkSimTop(const char* path, Time begin, Time end, bool full)
{
    require(begin <= end && end <= (UINT64_MAX - 1) / 2, "Invalid FST check range");
    const auto first = full ? 2 * begin : begin;
    const auto last = full ? 2 * end + 1 : end;
    const auto beginPort = "SimTop.difftest__DOT__logCtrl__DOT__begin";
    const auto endPort = "SimTop.difftest__DOT__logCtrl__DOT__end";
    Signals signals{{"SimTop.clock", {}}, {"SimTop.reset", {}}, {"SimTop.state.difftest_timer", {}},
                    {beginPort, {}}, {endPort, {}}};
    readTrace(path, first, last, signals);
    expect(signals, "SimTop.reset", {{first, "0"}});
    // A restored model must honor the current run's window, not the one in the snapshot.
    expect(signals, beginPort, {{first, std::bitset<64>(begin).to_string()}});
    expect(signals, endPort, {{first, std::bitset<64>(end).to_string()}});
    Changes clock, timer;
    const auto initial = std::stoull(signals.at("SimTop.state.difftest_timer").front().second, nullptr, 2);
    std::cout << "difftest_timer=" << initial << " cycles=" << (end - begin + 1) << '\n';
    for (Time cycle = begin; cycle <= end; ++cycle) {
        if (full) {
            clock.emplace_back(2 * cycle, "1");
            clock.emplace_back(2 * cycle + 1, "0");
        } else if (cycle == begin) {
            clock.emplace_back(cycle, "0");
        }
        timer.emplace_back(full ? 2 * cycle : cycle, std::bitset<64>(initial + cycle - begin).to_string());
    }
    expect(signals, "SimTop.clock", clock);
    expect(signals, "SimTop.state.difftest_timer", timer);
}
} // namespace

int main(int argc, char** argv)
try {
    if (argc == 3 && std::string_view(argv[1]) == "SnapshotTop") {
        checkFixture(argv[2]);
    } else if ((argc == 5 || (argc == 6 && std::string_view(argv[5]) == "--full")) &&
               std::string_view(argv[1]) == "SimTop") {
        checkSimTop(argv[2], std::stoull(argv[3]), std::stoull(argv[4]), argc == 6);
    } else {
        throw std::invalid_argument("Usage: fst_check SnapshotTop PATH | SimTop PATH BEGIN END [--full]");
    }
    std::cout << "FST check passed\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << "FST check failed: " << error.what() << '\n';
    return 1;
}
