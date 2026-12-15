#include "core/grh.hpp"
#include "core/store.hpp"
#include "core/transform.hpp"
#include "emit/grhsim_repcut_package.hpp"
#include "selected_mem_to_reg.hpp"
#include "whole_graph_dce.hpp"
#include "transform/clock_gate_fold.hpp"
#include "transform/memory_write_coalesce.hpp"
#include "transform/reg_to_mem.hpp"
#include "transform/repcut.hpp"
#include <charconv>
#include <chrono>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string_view>

using namespace wolvrix::lib;
using namespace wolvrix::lib::transform;

namespace
{
    [[noreturn]] void usageError()
    {
        throw std::runtime_error(
            "usage: partition raw.json out_dir K threads [--fold-clock-gate] | "
            "replay raw.json out_dir K assignment [max_bundle_bits] [--emit-package package_dir] [--no-store-json] [--postcut-reg-to-mem-report groups.jsonl] [--fold-clock-gate] | "
            "replay-stats raw.json out_dir K assignment [max_bundle_bits] | "
            "memory raw.json out.json selected.txt row_limit [--whole-graph-dce] | "
            "dce in.grhb out.grhb");
    }

    bool envFlagEnabled(const char *name)
    {
        const char *val = std::getenv(name);
        return val != nullptr &&
               (std::string_view(val) == "1" || std::string_view(val) == "true" ||
                std::string_view(val) == "yes" || std::string_view(val) == "on");
    }
} // namespace

int main(int argc, char **argv)
{
    try
    {
        if (argc < 4) usageError();
        const std::string_view mode(argv[1]);
        const bool isDce = (mode == "dce");
        const bool isMemory = (mode == "memory");
        const bool isPartition = (mode == "partition");
        const bool isReplay = (mode == "replay");
        const bool statsOnly = (mode == "replay-stats");
        if (!isDce && !isMemory && !isPartition && !isReplay && !statsOnly) usageError();
        if (isDce && argc != 4) usageError();
        if (!isDce && argc < 6) usageError();
        if (isMemory && argc != 6 && !(argc == 7 && std::string_view(argv[6]) == "--whole-graph-dce")) usageError();
        if (isPartition && argc != 6 && argc != 7) usageError();
        if (statsOnly && argc != 6 && argc != 7) usageError();

        const auto totalStart = std::chrono::steady_clock::now();
        const auto logTiming = [](std::string_view stage, std::chrono::steady_clock::time_point start) {
            const auto ms = std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - start).count();
            std::cerr << "[timing] partition " << stage << '=' << static_cast<long long>(ms + 0.5)
                      << "ms\n" << std::flush;
        };
        const auto loadStart = std::chrono::steady_clock::now();
        const int fd = open(argv[2], O_RDONLY);
        struct stat st{};
        if (fd < 0 || fstat(fd, &st) || st.st_size <= 0) throw std::runtime_error("input open failed");
        void *data = mmap(nullptr, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
        if (data == MAP_FAILED)
        {
            close(fd);
            throw std::runtime_error("input mmap failed");
        }
        auto design = grh::Design::fromJsonString({static_cast<const char *>(data), std::size_t(st.st_size)});
        munmap(data, st.st_size);
        close(fd);
        logTiming("load_json", loadStart);
        if (design.topGraphs().size() != 1) throw std::runtime_error("one raw top required");
        const auto top = design.topGraphs()[0];
        std::filesystem::path output(argv[3]);

        if (isDce || isMemory)
        {
            if (isMemory)
            {
                const auto memStart = std::chrono::steady_clock::now();
                grhsim32::applySelectedMemToReg(design, argv[4], std::stoll(argv[5]));
                logTiming("selected_mem_to_reg", memStart);
            }
            if (isDce || (isMemory && argc == 7 && std::string_view(argv[6]) == "--whole-graph-dce"))
            {
                const auto dceStart = std::chrono::steady_clock::now();
                grhsim32::applyWholeGraphDce(design);
                logTiming("whole_graph_dce", dceStart);
            }
            if (!output.parent_path().empty())
            {
                std::filesystem::create_directories(output.parent_path());
            }
            const auto storeStart = std::chrono::steady_clock::now();
            store::StoreOptions storeOptions;
            storeOptions.outputFilename = output.string();
            storeOptions.topOverrides = {top};
            if (!store::StoreJson().store(design, storeOptions).success)
            {
                throw std::runtime_error("JSON store failed");
            }
            logTiming("store_json", storeStart);
            logTiming("total", totalStart);
            std::cout << "PASS " << output << std::endl;
            return 0;
        }

        PassManager manager;
        SessionStore session;
        manager.options().session = &session;
        manager.options().emitTiming = true;
        manager.options().verbosity = PassVerbosity::Info;
        manager.options().logLevel = LogLevel::Info;
        manager.options().logSink = [](LogLevel, std::string_view tag, std::string_view message) {
            if (tag == "timing")
            {
                std::cerr << "[timing] partition " << message << '\n' << std::flush;
            }
        };

        std::filesystem::create_directories(output);
        RepcutOptions options;
        std::filesystem::path emitPackageDir;
        std::filesystem::path postcutRegToMemReport;
        bool storePartitionedJson = true;
        bool emitPgoProbeHooks = envFlagEnabled("WOLVRIX_GRHSIM_EMIT_PGO_HOOKS");
        bool foldClockGate = (!statsOnly && !isMemory) && envFlagEnabled("WOLVRIX_FOLD_CLOCK_GATE");
        bool cutRegisteredMemoryReads = envFlagEnabled("WOLVRIX_REPCUT_CUT_REGISTERED_MEMORY_READS");

        int argIndex = 6;
        if ((isReplay || statsOnly) && argIndex < argc && !std::string_view(argv[argIndex]).starts_with("--"))
        {
            const std::string_view text(argv[argIndex++]);
            const auto end = text.data() + text.size();
            const auto parsed = std::from_chars(text.data(), end, options.maxBoundaryBundleBits);
            if (parsed.ec != std::errc{} || parsed.ptr != end || options.maxBoundaryBundleBits > INT32_MAX)
                throw std::runtime_error("invalid max_bundle_bits");
        }
        while (argIndex < argc)
        {
            const std::string_view flag(argv[argIndex++]);
            if (flag == "--fold-clock-gate" && (isReplay || isPartition))
            {
                foldClockGate = true;
                continue;
            }
            if (flag == "--cut-registered-memory-reads" && (isReplay || isPartition || statsOnly))
            {
                cutRegisteredMemoryReads = true;
                continue;
            }
            if (flag == "--no-cut-registered-memory-reads" && (isReplay || isPartition || statsOnly))
            {
                cutRegisteredMemoryReads = false;
                continue;
            }
            if (!isReplay) usageError();
            if (flag == "--emit-package")
            {
                if (argIndex >= argc) usageError();
                emitPackageDir = argv[argIndex++];
            }
            else if (flag == "--postcut-reg-to-mem-report")
            {
                if (argIndex >= argc) usageError();
                postcutRegToMemReport = argv[argIndex++];
            }
            else if (flag == "--no-store-json")
            {
                storePartitionedJson = false;
            }
            else if (flag == "--emit-pgo-probe-hooks")
            {
                emitPgoProbeHooks = true;
            }
            else
            {
                usageError();
            }
        }
        if (!storePartitionedJson && emitPackageDir.empty() && postcutRegToMemReport.empty())
        {
            throw std::runtime_error("--no-store-json requires --emit-package or --postcut-reg-to-mem-report");
        }

        options.path = top;
        options.partitionCount = std::stoul(argv[4]);
        if (isPartition)
        {
            options.mtKaHyParThreads = std::stoul(argv[5]);
        }
        else
        {
            std::ifstream input(argv[5]);
            RepcutReplayAssignment assignment;
            uint64_t label;
            while (input >> label)
            {
                if (label >= options.partitionCount) throw std::runtime_error("assignment label outside partition range");
                assignment.atomPartitions.push_back(static_cast<uint32_t>(label));
            }
            if (!input.eof() || assignment.atomPartitions.empty()) throw std::runtime_error("invalid replay assignment");
            session.emplace(top + ".repcut.replay_assignment",
                            std::make_unique<SessionSlotValue<RepcutReplayAssignment>>(std::move(assignment)));
            options.partitioner = "assignment-replay";
            options.fastReplayMaterializeOnly = isReplay;
        }
        options.weightMode = RepcutWeightMode::kClosureAware;
        options.costModel = RepcutCostModel::kGrhsimV1;
        options.workDir = (output / "work").string();
        options.keepIntermediateFiles = !statsOnly;
        if (foldClockGate)
        {
            options.replicateClockGateLatches = true;
        }
        options.cutRegisteredMemoryReads = cutRegisteredMemoryReads;
        options.scopeGeneratedOps = emitPgoProbeHooks || std::getenv("WOLVRIX_GRHSIM_PGO_PROFILE_PATH") != nullptr;
        manager.addPass(std::make_unique<RepcutPass>(options));
        if (!statsOnly)
        {
            if (foldClockGate)
            {
                manager.addPass(std::make_unique<ClockGateFoldPass>());
            }
            manager.addPass(std::make_unique<MemoryWriteCoalescePass>());
            RegToMemOptions merge;
            merge.enableIntent = false;
            if (!postcutRegToMemReport.empty())
            {
                merge.groupReportPath = postcutRegToMemReport.string();
                merge.includeGroupSymbols = true;
            }
            merge.profitabilityFilter = RegToMemProfitabilityPolicy::VerilatorV1;
            manager.addPass(std::make_unique<RegToMemPass>(merge));
        }
        output /= "partitioned.json";

        const auto passesStart = std::chrono::steady_clock::now();
        PassDiagnostics diagnostics;
        const auto result = manager.run(design, diagnostics);
        logTiming("passes_total", passesStart);
        for (const auto &message : diagnostics.messages()) std::cerr << message.message << '\n';
        if (!result.success || diagnostics.hasError()) throw std::runtime_error("transform pipeline failed");
        if (statsOnly)
        {
            logTiming("total", totalStart);
            return 0;
        }

        if (storePartitionedJson)
        {
            const auto storeStart = std::chrono::steady_clock::now();
            store::StoreOptions storeOptions;
            storeOptions.outputFilename = output.string();
            storeOptions.topOverrides = {top};
            if (!store::StoreJson().store(design, storeOptions).success) throw std::runtime_error("JSON store failed");
            logTiming("store_json", storeStart);
            std::cout << "PASS " << output << std::endl;
        }
        if (!emitPackageDir.empty())
        {
            const auto emitStart = std::chrono::steady_clock::now();
            std::filesystem::create_directories(emitPackageDir);
            emit::EmitOptions emitOptions;
            emitOptions.outputDir = emitPackageDir.string();
            emitOptions.topOverrides = {top};
            if (emitPgoProbeHooks)
            {
                emitOptions.attributes["emit_pgo_probe_hooks"] = "1";
            }
            emit::EmitDiagnostics emitDiagnostics;
            emit::EmitGrhSimRepCutPackage packageEmitter(&emitDiagnostics);
            const auto emitResult = packageEmitter.emit(design, emitOptions);
            logTiming("emit_package", emitStart);
            for (const auto &message : emitDiagnostics.messages())
            {
                std::cerr << message.message << '\n';
            }
            if (!emitResult.success)
            {
                throw std::runtime_error("GrhSIM package emission failed");
            }
            std::cout << "PASS " << emitPackageDir << std::endl;
        }
        logTiming("total", totalStart);
    }
    catch (const std::exception &error) { std::cerr << error.what() << '\n'; return 1; }
}
