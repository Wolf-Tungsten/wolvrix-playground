#include "core/store.hpp"
#include "core/transform.hpp"
#include "core/wolvrix.hpp"
#include "ingest/ingest.hpp"
#include "selected_mem_to_reg.hpp"
#include "transform/pass_factory.hpp"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <initializer_list>
#include <iostream>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

namespace {

namespace core = wolvrix::lib::core;
namespace ingest = wolvrix::lib::ingest;
namespace transform = wolvrix::lib::transform;
namespace fs = std::filesystem;
using TimingClock = std::chrono::steady_clock;

void logFrontendTiming(std::string_view stage, TimingClock::time_point start)
{
    const auto ms = std::chrono::round<std::chrono::milliseconds>(TimingClock::now() - start);
    std::cerr << "[timing] frontend " << stage << '=' << ms.count() << "ms\n";
}

void printDiagnostics(const core::Diagnostics &diagnostics)
{
    for (const auto &diagnostic : diagnostics.messages()) {
        if (!diagnostic.passName.empty()) {
            std::cerr << '[' << diagnostic.passName << "] ";
        }
        std::cerr << diagnostic.message;
        if (!diagnostic.context.empty()) {
            std::cerr << " (" << diagnostic.context << ')';
        }
        std::cerr << '\n';
    }
}

void addPass(core::PassManager &manager, std::string_view name, std::span<const std::string_view> args)
{
    std::string error;
    auto pass = transform::makePass(name, args, error);
    if (!pass) {
        throw std::runtime_error(std::string(name) + ": " + error);
    }
    manager.addPass(std::move(pass));
}

void addPass(core::PassManager &manager, std::string_view name,
             std::initializer_list<std::string_view> args = {})
{
    addPass(manager, name, std::span(args.begin(), args.size()));
}

bool migrationPassAvailable(std::string_view name)
{
    static const auto passes = transform::availableTransformPasses();
    if (std::find(passes.begin(), passes.end(), name) != passes.end()) {
        return true;
    }
    std::cerr << "[frontend] skipping " << name << ": pass not yet registered\n";
    return false;
}

void runPasses(core::PassManager &manager, core::Design &design)
{
    core::PassDiagnostics diagnostics;
    const auto result = manager.run(design, diagnostics);
    printDiagnostics(diagnostics);
    if (!result.success) {
        throw std::runtime_error("RTL lowering failed");
    }
    manager.clear();
}

ingest::IngestResult readSystemVerilog(std::string_view top, const std::vector<std::string> &slangArgs)
{
    const auto start = TimingClock::now();
    ingest::IngestRequest request;
    request.tops.emplace_back(top);
    request.slangArgs = slangArgs;
    request.logSink = [](const core::LogEvent &event) {
        std::cerr << '[' << event.tag << "] " << event.message << '\n';
    };
    auto result = ingest::readSources(request);
    for (const auto &diagnostic : result.diagnostics) {
        // Slang reports its own source diagnostics, including the source lines.
        if (diagnostic.kind == ingest::IngestSeverity::Debug || diagnostic.passName == "ingest-sv") {
            continue;
        }
        if (const auto &location = diagnostic.location) {
            std::cerr << location->file.string() << ':' << location->line << ':' << location->column << ": ";
        }
        std::cerr << diagnostic.message << '\n';
    }
    if (!result.success()) {
        throw std::runtime_error("SystemVerilog ingest failed");
    }
    logFrontendTiming("ingest", start);
    return result;
}

void lowerDesign(core::PassManager &manager, core::Design &design)
{
    const auto start = TimingClock::now();
    addPass(manager, "xmr-resolve");
    addPass(manager, "memory-read-retime");
    addPass(manager, "multidriven-guard");
    addPass(manager, "blackbox-guard");
    addPass(manager, "latch-transparent-read");
    addPass(manager, "hier-flatten");
    if (migrationPassAvailable("comb-lane-pack")) {
        const char *env = std::getenv("WOLVRIX_GRHSIM_ACCUMULATE_BANK");
        const bool skipAccumulateSinks = env == nullptr ||
            (std::string_view(env) != "0" && std::string_view(env) != "false" &&
             std::string_view(env) != "no" && std::string_view(env) != "off");
        addPass(manager, "comb-lane-pack",
                {"-enable-declared-roots", "false",
                 "-skip-accumulate-sinks", skipAccumulateSinks ? "true" : "false"});
    }
    addPass(manager, "comb-loop-elim");
    addPass(manager, "simplify", {"-semantics", "2state", "-max-iter", "8"});
    addPass(manager, "memory-init-check");
    runPasses(manager, design);
    logFrontendTiming("passes_total", start);
}

void applySelectedMemToReg(core::PassManager &manager, core::Design &design,
                           const fs::path &listPath, std::string_view rowLimit)
{
    if (!migrationPassAvailable("mem-to-reg")) {
        return;
    }
    const auto start = TimingClock::now();
    const auto selected = grhsim32::readSelectedMemories(listPath);
    // The factory's default selection is all memories.
    if (selected.empty()) {
        return;
    }
    std::vector<std::string_view> args{"-row-limit", rowLimit, "-no-strict-init"};
    for (const auto &symbol : selected) {
        if (!grhsim32::hasArrayRegister(design, symbol)) {
            throw std::runtime_error("selected memory does not exist: " + symbol);
        }
        args.insert(args.end(), {"-memory-symbol", symbol});
    }
    addPass(manager, "mem-to-reg", args);
    runPasses(manager, design);
    for (const auto &symbol : selected) {
        if (grhsim32::hasArrayRegister(design, symbol)) {
            throw std::runtime_error("selected memory was not converted: " + symbol);
        }
    }
    logFrontendTiming("selected_mem_to_reg", start);
}

void checkCheckpointExtension(const fs::path &path)
{
    if (path.extension() != ".json") {
        throw std::runtime_error("unsupported checkpoint extension: " + path.string() + " (expected .json)");
    }
}

void storeDesignCheckpoint(const core::Design &design, const fs::path &path, const char *top)
{
    checkCheckpointExtension(path);
    const auto start = TimingClock::now();
    auto pending = path;
    pending += ".pending";
    core::StoreOptions options;
    options.outputFilename = pending.string();
    options.topOverrides = {top};
    core::StoreDiagnostics diagnostics;
    const core::StoreResult result = core::StoreJson(&diagnostics).store(design, options);
    printDiagnostics(diagnostics);
    if (!result.success) {
        throw std::runtime_error("JSON write failed: " + path.string());
    }
    fs::rename(pending, path);
    logFrontendTiming("store_json", start);
}

} // namespace

int main(int argc, char **argv)
{
    try {
        if (argc < 4) {
            throw std::runtime_error(
                "usage: grhsim32_frontend checkpoint.json top "
                "[--save-raw-json raw.json] [--mem-to-reg list.txt row_limit] -- [slang arguments...]\n"
                "   or: grhsim32_frontend checkpoint.json top [slang arguments...]");
        }
        const fs::path checkpoint(argv[1]);
        checkCheckpointExtension(checkpoint);
        const auto sep = std::find_if(argv + 3, argv + argc, [](const char *arg) {
            return std::string_view(arg) == "--";
        });

        std::optional<fs::path> rawJson;
        std::optional<fs::path> memListPath;
        std::string_view memRowLimit;
        if (sep != argv + argc) {
            for (auto arg = argv + 3; arg != sep; ++arg) {
                const std::string_view flag(*arg);
                if (flag == "--save-raw-json" && sep - arg >= 2) {
                    rawJson = *++arg;
                    checkCheckpointExtension(*rawJson);
                } else if (flag == "--mem-to-reg" && sep - arg >= 3) {
                    memListPath = *++arg;
                    memRowLimit = *++arg;
                    std::int64_t limit = 0;
                    const auto end = memRowLimit.data() + memRowLimit.size();
                    const auto [ptr, error] = std::from_chars(memRowLimit.data(), end, limit);
                    if (error != std::errc{} || ptr != end || limit <= 0) {
                        throw std::runtime_error("--mem-to-reg row_limit must be a positive integer");
                    }
                } else {
                    throw std::runtime_error("invalid frontend option before '--': " + std::string(flag));
                }
            }
        }
        const std::vector<std::string> slangArgs(sep == argv + argc ? argv + 3 : sep + 1, argv + argc);

        const auto start = TimingClock::now();
        auto input = readSystemVerilog(argv[2], slangArgs);
        auto &design = *input.design;
        core::SessionStore session;
        core::PassManager manager;
        manager.options().session = &session;
        manager.options().emitTiming = true;
        manager.options().keepDeclaredSymbols = true;
        manager.options().logLevel = core::LogLevel::Info;
        manager.options().logSink = [](core::LogLevel, std::string_view tag, std::string_view message) {
            std::cerr << '[' << tag << "] " << message << '\n';
        };
        lowerDesign(manager, design);
        if (rawJson) {
            storeDesignCheckpoint(design, *rawJson, argv[2]);
        }
        if (memListPath) {
            applySelectedMemToReg(manager, design, *memListPath, memRowLimit);
        }
        addPass(manager, "grh.verify");
        runPasses(manager, design);
        storeDesignCheckpoint(design, checkpoint, argv[2]);
        logFrontendTiming("total", start);
        std::cout << "GENERATED " << checkpoint.string() << '\n';
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
