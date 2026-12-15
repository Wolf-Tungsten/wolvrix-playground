#include "core/grh_binary.hpp"
#include "core/store.hpp"
#include "core/transform.hpp"
#include "core/wolvrix.hpp"
#include "ingest/ingest.hpp"
#include "ingest/node_attributes.hpp"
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

void runPasses(core::PassManager &manager, core::Design &design)
{
    core::PassDiagnostics diagnostics;
    const auto result = manager.run(design, diagnostics);
    printDiagnostics(diagnostics);
    if (!result.success) {
        throw std::runtime_error("design lowering failed");
    }
    manager.clear();
}

ingest::IngestResult readDesign(ingest::IngestRequest request, bool firrtl)
{
    const auto start = TimingClock::now();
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
        throw std::runtime_error(firrtl ? "FIRRTL ingest failed" : "SystemVerilog ingest failed");
    }
    logFrontendTiming("ingest", start);
    return result;
}

void lowerFirrtlDesign(core::PassManager &manager, core::Design &design)
{
    const auto start = TimingClock::now();
    ingest::node::configureRetention(manager.options());
    manager.options().keepDeclaredSymbols = false;
    addPass(manager, "xmr-resolve");
    addPass(manager, "hier-flatten");
    addPass(manager, "remove-singleton-state-axis");
    addPass(manager, "comb-loop-elim", {"-fail-on-true-loop"});
    addPass(manager, "split-static-array", {"-split-mixed-state-arrays"});
    addPass(manager, "dead-code-elim");
    addPass(manager, "expr-opt", {"-semantics=2state"});
    addPass(manager, "used-bits", {"-semantics=2state"});
    addPass(manager, "split-nodes", {"-semantics=2state"});
    addPass(manager, "dead-code-elim");
    addPass(manager, "constant-analysis", {"-semantics=2state"});
    addPass(manager, "dead-code-elim", {"-drop-disabled-firrtl-assertions"});
    addPass(manager, "alias-analysis");
    addPass(manager, "pattern-detect", {"-semantics=2state"});
    addPass(manager, "register-write-normalize", {"-semantics=2state", "-fold-scalar-writes"});
    addPass(manager, "common-expr");
    addPass(manager, "dead-code-elim");
    runPasses(manager, design);
    logFrontendTiming("passes_total", start);
}

ingest::SourceLanguage sourceLanguage(std::string_view name)
{
    if (name == "firrtl") return ingest::SourceLanguage::Firrtl;
    if (name == "sv" || name == "systemverilog") return ingest::SourceLanguage::SystemVerilog;
    throw std::runtime_error("source language must be firrtl or systemverilog");
}

template <typename T>
T parseNumber(std::string_view text, std::string_view option)
{
    T value{};
    const auto end = text.data() + text.size();
    const auto [ptr, error] = std::from_chars(text.data(), end, value);
    if (error != std::errc{} || ptr != end) {
        throw std::runtime_error("invalid numeric value for " + std::string(option));
    }
    return value;
}

void readFirrtlOption(ingest::IngestRequest &request, char **&arg, char **end)
{
    const std::string_view flag(*arg);
    const auto next = [&]() -> std::string {
        if (++arg == end) {
            throw std::runtime_error("missing argument to " + std::string(flag));
        }
        return *arg;
    };
    if (flag == "--firrtl") {
        request.sources.push_back({ingest::SourceLanguage::Firrtl, next(), {}});
    } else if (flag == "--firrtl-source") {
        const auto language = sourceLanguage(next());
        auto unit = next();
        request.sources.push_back({language, next(), std::move(unit)});
    } else if (flag == "--firrtl-input-root") {
        request.inputRoot = next();
    } else if (flag == "--firrtl-version") {
        request.firrtl.expectedVersion = next();
    } else if (flag == "--firrtl-lower-threads") {
        request.firrtl.lowerThreads = parseNumber<std::size_t>(next(), flag);
        if (request.firrtl.lowerThreads == 0) {
            throw std::runtime_error("--firrtl-lower-threads must be a positive integer");
        }
    } else if (flag == "--firrtl-no-node-annotations") {
        request.firrtl.nodeAnnotations = false;
    } else if (flag == "--firrtl-init-policy" || flag == "--firrtl-invalid-policy") {
        const auto policy = next();
        if (policy != "unknown" && policy != "zero") {
            throw std::runtime_error("FIRRTL policies must be unknown or zero");
        }
        if (flag == "--firrtl-init-policy") {
            request.firrtl.initPolicy = policy == "zero" ? ingest::FirrtlInitPolicy::Zero
                                                        : ingest::FirrtlInitPolicy::Unknown;
        } else {
            request.firrtl.invalidPolicy = policy == "zero" ? ingest::FirrtlInvalidPolicy::Zero
                                                           : ingest::FirrtlInvalidPolicy::Unknown;
        }
    } else if (flag == "--firrtl-annotation-file") {
        request.firrtl.annotationFiles.emplace_back(next());
    } else if (flag == "--firrtl-resource-root") {
        request.firrtl.resourceRoots.emplace_back(next());
    } else if (flag == "--firrtl-enabled-layer") {
        request.firrtl.enabledLayers.emplace_back(next());
    } else if (flag == "--firrtl-binding") {
        ingest::ExternalBinding binding;
        binding.sourceUnit = next();
        binding.moduleName = next();
        binding.implementation.language = sourceLanguage(next());
        binding.implementation.sourceUnit = next();
        binding.implementation.implementationName = next();
        request.externalBindings.push_back(std::move(binding));
    } else if ((flag == "--firrtl-bind-port" || flag == "--firrtl-bind-parameter") &&
               !request.externalBindings.empty()) {
        auto &binding = request.externalBindings.back();
        if (flag == "--firrtl-bind-port") {
            binding.ports.push_back({next(), next()});
            return;
        }
        ingest::ModuleParameter parameter;
        parameter.name = next();
        const auto kind = next();
        if (kind == "string") {
            parameter.value = next();
        } else if (kind == "raw_string") {
            parameter.value = ingest::RawStringParameter{next()};
        } else if (kind == "real") {
            parameter.value = parseNumber<double>(next(), flag);
        } else if (kind == "integer") {
            const auto width = parseNumber<uint32_t>(next(), flag);
            const auto sign = next();
            auto bits = next();
            if (width == 0 || (sign != "0" && sign != "1")) {
                throw std::runtime_error("invalid FIRRTL integer binding parameter");
            }
            parameter.value = ingest::IntegerParameter{width, sign == "1", std::move(bits)};
        } else {
            throw std::runtime_error("unknown FIRRTL binding parameter kind: " + kind);
        }
        binding.implementation.parameters.push_back(std::move(parameter));
    } else {
        throw std::runtime_error("invalid FIRRTL frontend option: " + std::string(flag));
    }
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
    constexpr std::string_view semantics = "2state";
    const char *env = std::getenv("WOLVRIX_GRHSIM_ACCUMULATE_BANK");
    const bool skipAccumulateSinks = env == nullptr ||
        (std::string_view(env) != "0" && std::string_view(env) != "false" &&
         std::string_view(env) != "no" && std::string_view(env) != "off");
    addPass(manager, "comb-lane-pack",
            {"-enable-declared-roots", "false", "-semantics", semantics,
             "-skip-accumulate-sinks", skipAccumulateSinks ? "true" : "false"});
    addPass(manager, "comb-loop-elim");
    addPass(manager, "simplify", {"-semantics", semantics, "-max-iter", "8"});
    addPass(manager, "memory-init-check");
    runPasses(manager, design);
    logFrontendTiming("passes_total", start);
}

void applySelectedMemToReg(core::PassManager &manager, core::Design &design,
                           const fs::path &listPath, std::string_view rowLimit)
{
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

void checkCheckpointExtension(const fs::path &path, bool jsonOnly = false)
{
    if (path.extension() != ".json" && (jsonOnly || path.extension() != ".grhb")) {
        throw std::runtime_error("unsupported checkpoint extension: " + path.string() +
                                 (jsonOnly ? " (expected .json)" : " (expected .grhb or .json)"));
    }
}

void storeDesignCheckpoint(const core::Design &design, const fs::path &path, const char *top)
{
    const auto start = TimingClock::now();
    auto pending = path;
    pending += ".pending";
    if (path.extension() == ".grhb") {
        const auto *graph = design.findGraph(top);
        if (!graph) {
            throw std::runtime_error("checkpoint top graph not found: " + std::string(top));
        }
        wolvrix::lib::store::storeDesignBinaryFile(design, pending, std::span(&graph, 1));
        fs::rename(pending, path);
        logFrontendTiming("store_grhb", start);
        return;
    }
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
                "usage: grhsim32_frontend checkpoint.grhb top "
                "[--save-raw-json raw.json] [--mem-to-reg list.txt row_limit] -- [slang arguments...]\n"
                "   or: grhsim32_frontend checkpoint.grhb top --firrtl circuit.fir "
                "[--firrtl-source language unit path] [FIRRTL options] -- [slang arguments...]\n"
                "   or: grhsim32_frontend checkpoint.grhb top [slang arguments...]\n"
                "       use a .json checkpoint name for JSON output");
        }
        const fs::path checkpoint(argv[1]);
        checkCheckpointExtension(checkpoint);
        const auto sep = std::find_if(argv + 3, argv + argc, [](const char *arg) {
            return std::string_view(arg) == "--";
        });

        std::optional<fs::path> rawJson;
        std::optional<fs::path> memListPath;
        std::string_view memRowLimit;
        ingest::IngestRequest request;
        request.tops.emplace_back(argv[2]);
        const auto isFirrtlOption = [](std::string_view flag) {
            return flag == "--firrtl" || flag.starts_with("--firrtl-");
        };
        const bool explicitOptions = sep != argv + argc ||
            std::any_of(argv + 3, sep, [&](const char *arg) { return isFirrtlOption(arg); });
        if (explicitOptions) {
            for (auto arg = argv + 3; arg != sep; ++arg) {
                const std::string_view flag(*arg);
                if (flag == "--save-raw-json" && sep - arg >= 2) {
                    rawJson = *++arg;
                    checkCheckpointExtension(*rawJson, true);
                } else if (flag == "--mem-to-reg" && sep - arg >= 3) {
                    memListPath = *++arg;
                    memRowLimit = *++arg;
                    std::int64_t limit = 0;
                    const auto end = memRowLimit.data() + memRowLimit.size();
                    const auto [ptr, error] = std::from_chars(memRowLimit.data(), end, limit);
                    if (error != std::errc{} || ptr != end || limit <= 0) {
                        throw std::runtime_error("--mem-to-reg row_limit must be a positive integer");
                    }
                } else if (isFirrtlOption(flag)) {
                    readFirrtlOption(request, arg, sep);
                } else {
                    throw std::runtime_error("invalid frontend option before '--': " + std::string(flag));
                }
            }
        }
        const bool firrtl = std::any_of(request.sources.begin(), request.sources.end(), [](const auto &source) {
            return source.language == ingest::SourceLanguage::Firrtl;
        });
        if (!firrtl && std::any_of(argv + 3, sep, [&](const char *arg) { return isFirrtlOption(arg); })) {
            throw std::runtime_error("FIRRTL options require a FIRRTL source");
        }
        request.slangArgs.assign(sep != argv + argc ? sep + 1 : (explicitOptions ? sep : argv + 3), argv + argc);

        const auto start = TimingClock::now();
        auto input = readDesign(std::move(request), firrtl);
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
        if (firrtl) {
            lowerFirrtlDesign(manager, design);
        } else {
            lowerDesign(manager, design);
        }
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
