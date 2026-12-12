#include "core/grh.hpp"
#include "core/ingest.hpp"
#include "core/store.hpp"
#include "core/transform.hpp"
#include "transform/xmr_resolve.hpp"
#include "transform/memory_read_retime.hpp"
#include "transform/multidriven_guard.hpp"
#include "transform/blackbox_guard.hpp"
#include "transform/latch_transparent_read.hpp"
#include "transform/hier_flatten.hpp"
#include "transform/comb_lane_pack.hpp"
#include "transform/comb_loop_elim.hpp"
#include "transform/simplify.hpp"
#include "transform/memory_init_check.hpp"
#include "selected_mem_to_reg.hpp"
#include "whole_graph_dce.hpp"
#include "slang/driver/Driver.h"
#include "slang/ast/Compilation.h"
#include "slang/analysis/AnalysisManager.h"
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

using namespace wolvrix::lib;
using namespace wolvrix::lib::transform;

namespace
{

using TimingClock = std::chrono::steady_clock;

double elapsedMs(TimingClock::time_point start, TimingClock::time_point end)
{
    return std::chrono::duration<double, std::milli>(end - start).count();
}

void logFrontendTiming(std::string_view stage, double ms)
{
    std::cerr << "[timing] frontend " << stage << '=' << static_cast<long long>(ms + 0.5) << "ms\n" << std::flush;
}

grh::Design lowerSystemVerilogToGrh(const char *programName,
                                    const char *topModule,
                                    std::span<const char *const> slangArgs)
{
    const auto parseStart = TimingClock::now();
    slang::driver::Driver driver;
    driver.addStandardArgs();
    driver.options.singleUnit = true;
    driver.options.compilationFlags.at(slang::ast::CompilationFlags::AllowTopLevelIfacePorts) = true;
    std::vector<const char *> args{programName, "--top", topModule};
    args.insert(args.end(), slangArgs.begin(), slangArgs.end());
    if (!driver.parseCommandLine(static_cast<int>(args.size()), args.data()) ||
        !driver.processOptions() || !driver.parseAllSources())
    {
        throw std::runtime_error("SystemVerilog parsing failed");
    }
    const auto parseEnd = TimingClock::now();
    logFrontendTiming("slang_parse", elapsedMs(parseStart, parseEnd));

    auto compilation = driver.createCompilation();
    const auto elabEnd = TimingClock::now();
    logFrontendTiming("slang_elaborate", elapsedMs(parseEnd, elabEnd));

    driver.runAnalysis(*compilation);
    const auto analysisEnd = TimingClock::now();
    logFrontendTiming("slang_analysis", elapsedMs(elabEnd, analysisEnd));

    driver.reportCompilation(*compilation, true);
    if (!driver.reportDiagnostics(true))
    {
        throw std::runtime_error("SystemVerilog compilation failed");
    }
    const auto diagEnd = TimingClock::now();
    logFrontendTiming("slang_diagnostics", elapsedMs(analysisEnd, diagEnd));
    std::cerr << "[frontend] elaborated SystemVerilog\n" << std::flush;

    const auto ingestStart = TimingClock::now();
    ingest::ConvertOptions options;
    options.threadCount = std::max(1u, std::thread::hardware_concurrency());
    options.enableLogging = true;
    options.logLevel = LogLevel::Info;
    ingest::ConvertDriver converter(options);
    auto printDiagnostics = [&]() {
        for (const auto &d : converter.diagnostics().messages()) {
            if (d.location && d.location->valid()) {
                auto loc = driver.sourceManager.getFullyExpandedLoc(*d.location);
                std::cerr << driver.sourceManager.getFileName(loc) << ':'
                          << driver.sourceManager.getLineNumber(loc) << ':'
                          << driver.sourceManager.getColumnNumber(loc) << ": ";
            }
            std::cerr << d.message << '\n';
        }
    };
    auto design = [&]() {
        try { return converter.convert(compilation->getRoot()); }
        catch (...) {
            converter.diagnostics().flushThreadLocal();
            printDiagnostics();
            throw;
        }
    }();
    converter.diagnostics().flushThreadLocal();
    if (converter.diagnostics().hasError())
    {
        throw std::runtime_error("RTL conversion failed");
    }
    const auto ingestEnd = TimingClock::now();
    logFrontendTiming("ingest_convert", elapsedMs(ingestStart, ingestEnd));
    std::cerr << "[frontend] converted RTL; lowering graph\n" << std::flush;

    const auto passesStart = TimingClock::now();
    PassManager passes;
    SessionStore session;
    passes.options().session = &session;
    passes.options().emitTiming = true;
    passes.options().logLevel = LogLevel::Info;
    passes.options().logSink = [](LogLevel, std::string_view tag, std::string_view message) {
        std::cerr << '[' << tag << "] " << message << '\n' << std::flush;
    };
    passes.addPass(std::make_unique<XmrResolvePass>());
    passes.addPass(std::make_unique<MemoryReadRetimePass>());
    passes.addPass(std::make_unique<MultiDrivenGuardPass>());
    passes.addPass(std::make_unique<BlackboxGuardPass>());
    passes.addPass(std::make_unique<LatchTransparentReadPass>());
    passes.addPass(std::make_unique<HierFlattenPass>());
    CombLanePackOptions packing;
    packing.enableDeclaredRoots = false;
    const char *accumulateBankEnv = std::getenv("WOLVRIX_GRHSIM_ACCUMULATE_BANK");
    packing.skipAccumulateSinks = accumulateBankEnv == nullptr ||
        (std::string_view(accumulateBankEnv) != "0" &&
         std::string_view(accumulateBankEnv) != "false" &&
         std::string_view(accumulateBankEnv) != "no" &&
         std::string_view(accumulateBankEnv) != "off");
    std::cerr << "[frontend] skip_accumulate_sinks=" << (packing.skipAccumulateSinks ? 1 : 0) << '\n' << std::flush;
    passes.addPass(std::make_unique<CombLanePackPass>(packing));
    passes.addPass(std::make_unique<CombLoopElimPass>());
    SimplifyOptions simplify;
    simplify.semantics = ConstantFoldOptions::Semantics::TwoState;
    passes.addPass(std::make_unique<SimplifyPass>(simplify));
    passes.addPass(std::make_unique<MemoryInitCheckPass>());
    PassDiagnostics diagnostics;
    if (!passes.run(design, diagnostics).success)
    {
        throw std::runtime_error("RTL lowering failed");
    }
    logFrontendTiming("passes_total", elapsedMs(passesStart, TimingClock::now()));
    return design;
}

void storeDesignJson(const grh::Design &design, const std::filesystem::path &path, const char *topModule)
{
    store::StoreOptions opts;
    opts.outputFilename = path.string();
    opts.topOverrides = {topModule};
    if (!store::StoreJson().store(design, opts).success)
    {
        throw std::runtime_error("JSON write failed: " + path.string());
    }
}

} // namespace

int main(int argc, char **argv)
{
    try
    {
        if (argc < 4)
        {
            throw std::runtime_error(
                "usage: frontend output.json top [--save-raw-json raw.json] [--whole-graph-dce] [--mem-to-reg list.txt row_limit] -- [slang arguments...]\n"
                "   or: frontend output.json top [slang arguments...]");
        }
        int sepIdx = -1;
        for (int i = 3; i < argc; ++i)
        {
            if (std::string_view(argv[i]) == "--")
            {
                sepIdx = i;
                break;
            }
        }

        std::optional<std::filesystem::path> saveRawJson;
        std::optional<std::filesystem::path> memListPath;
        std::int64_t memRowLimit = 0;
        bool wholeGraphDce = false;
        std::vector<const char *> slangArgs;

        if (sepIdx >= 0)
        {
            for (int i = 3; i < sepIdx; ++i)
            {
                const std::string_view flag(argv[i]);
                if (flag == "--save-raw-json" && i + 1 < sepIdx)
                {
                    saveRawJson = std::filesystem::path(argv[++i]);
                }
                else if (flag == "--whole-graph-dce")
                {
                    wholeGraphDce = true;
                }
                else if (flag == "--mem-to-reg" && i + 2 < sepIdx)
                {
                    memListPath = std::filesystem::path(argv[++i]);
                    memRowLimit = std::stoll(argv[++i]);
                }
                else
                {
                    throw std::runtime_error("unknown frontend driver option before '--': " + std::string(flag));
                }
            }
            for (int i = sepIdx + 1; i < argc; ++i)
            {
                slangArgs.push_back(argv[i]);
            }
        }
        else
        {
            for (int i = 3; i < argc; ++i)
            {
                slangArgs.push_back(argv[i]);
            }
        }

        const auto totalStart = TimingClock::now();
        auto design = lowerSystemVerilogToGrh(argv[0], argv[2], slangArgs);

        if (saveRawJson)
        {
            const auto t0 = TimingClock::now();
            std::cerr << "[frontend] storing raw lowered graph to " << *saveRawJson << '\n' << std::flush;
            storeDesignJson(design, *saveRawJson, argv[2]);
            logFrontendTiming("store_raw_json", elapsedMs(t0, TimingClock::now()));
        }
        if (memListPath)
        {
            const auto t0 = TimingClock::now();
            std::cerr << "[frontend] running in-memory selected mem-to-reg (row_limit=" << memRowLimit << ")\n" << std::flush;
            grhsim32::applySelectedMemToReg(design, *memListPath, memRowLimit);
            logFrontendTiming("selected_mem_to_reg", elapsedMs(t0, TimingClock::now()));
        }
        if (wholeGraphDce)
        {
            const auto t0 = TimingClock::now();
            std::cerr << "[frontend] running in-memory whole-graph DCE (keepDeclaredSymbols=false)\n" << std::flush;
            grhsim32::applyWholeGraphDce(design);
            logFrontendTiming("whole_graph_dce", elapsedMs(t0, TimingClock::now()));
        }

        const auto storeStart = TimingClock::now();
        std::cerr << "[frontend] storing graph to " << argv[1] << '\n' << std::flush;
        storeDesignJson(design, argv[1], argv[2]);
        logFrontendTiming("store_json", elapsedMs(storeStart, TimingClock::now()));
        logFrontendTiming("total", elapsedMs(totalStart, TimingClock::now()));
        std::cout << "GENERATED " << argv[1] << '\n';
    }
    catch (const std::exception &error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
