#include "core/emit.hpp"
#include "core/grh_binary.hpp"
#include "core/store.hpp"
#include "core/transform.hpp"
#include "emit/grhsim_repcut_package.hpp"
#include "transform/clock_gate_fold.hpp"
#include "transform/memory_write_coalesce.hpp"
#include "transform/reg_to_mem.hpp"
#include "transform/repcut.hpp"
#include "transform/verify.hpp"

#include <charconv>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string_view>

namespace {

namespace fs = std::filesystem;
namespace core = wolvrix::lib::core;
namespace emit = wolvrix::lib::emit;
namespace transform = wolvrix::lib::transform;
using Clock = std::chrono::steady_clock;

[[noreturn]] void usage()
{
    throw std::runtime_error(
        "usage: grhsim32_partition replay|replay-stats checkpoint.grhb out_dir K assignment "
        "[max_bundle_bits] [--emit-package dir] [--no-store-json] [--fold-clock-gate] [--pgo-origins]");
}

template <typename Integer>
Integer parseInteger(std::string_view arg, const char *error)
{
    Integer value{};
    const auto end = arg.data() + arg.size();
    const auto parsed = std::from_chars(arg.data(), end, value);
    if (parsed.ec != std::errc{} || parsed.ptr != end)
        throw std::runtime_error(error);
    return value;
}

void logElapsed(std::string_view stage, Clock::time_point start)
{
    const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - start).count();
    std::cerr << "[timing] partition " << stage << '=' << ms << "ms\n";
}

void requireSuccess(bool success, const core::Diagnostics &diagnostics, const char *error)
{
    for (const auto &message : diagnostics.messages())
        std::cerr << message.message << '\n';
    if (!success || diagnostics.hasError())
        throw std::runtime_error(error);
}

bool envEnabled(const char *key)
{
    const char *raw = std::getenv(key);
    const std::string_view value = raw == nullptr ? "" : raw;
    return value == "1" || value == "true" || value == "yes" || value == "on";
}

transform::RepcutReplayAssignment readAssignments(const fs::path &path, std::size_t partitions)
{
    std::ifstream input(path);
    if (!input)
        throw std::runtime_error("unable to open partition assignment: " + path.string());
    transform::RepcutReplayAssignment assignment;
    for (std::string label; input >> label;)
    {
        const auto partition = parseInteger<uint32_t>(label, "invalid partition label");
        if (partition >= partitions)
            throw std::runtime_error("assignment label outside partition range");
        assignment.atomPartitions.push_back(partition);
    }
    if (!input.eof() || input.bad() || assignment.atomPartitions.empty())
        throw std::runtime_error("invalid replay assignment");
    return assignment;
}

} // namespace

int main(int argc, char **argv)
{
    try
    {
        if (argc < 6)
            usage();
        const std::string_view mode = argv[1];
        const bool statsOnly = mode == "replay-stats";
        if (mode != "replay" && !statsOnly)
            usage();
        const fs::path output(argv[3]);
        transform::RepcutOptions options;
        options.partitionCount = parseInteger<uint32_t>(argv[4], "invalid partition count");
        if (options.partitionCount < 2)
            throw std::runtime_error("replay requires at least two partitions");
        fs::path packageDir;
        bool storeJson = !statsOnly;
        bool foldClock = !statsOnly && envEnabled("WOLVRIX_FOLD_CLOCK_GATE");
        int index = 6;
        if (index < argc && !std::string_view(argv[index]).starts_with("--"))
        {
            options.maxBoundaryBundleBits = parseInteger<uint32_t>(argv[index++], "invalid max_bundle_bits");
            if (options.maxBoundaryBundleBits > std::numeric_limits<int32_t>::max())
                throw std::runtime_error("invalid max_bundle_bits");
        }
        while (index < argc)
        {
            const std::string_view flag = argv[index++];
            if (statsOnly)
                usage();
            if (flag == "--emit-package" && index < argc)
                packageDir = argv[index++];
            else if (flag == "--no-store-json")
                storeJson = false;
            else if (flag == "--fold-clock-gate")
                foldClock = true;
            else if (flag == "--pgo-origins")
                options.capturePgoOrigins = true;
            else
                usage();
        }
        if (!statsOnly && !storeJson && packageDir.empty())
            throw std::runtime_error("--no-store-json requires --emit-package");

        auto assignment = readAssignments(argv[5], options.partitionCount);
        const auto start = Clock::now();
        auto design = wolvrix::lib::store::loadDesignBinaryFile(argv[2]);
        logElapsed("load_grhb", start);
        if (design.topGraphs().size() != 1)
            throw std::runtime_error("one checkpoint top is required for replay");
        const std::string top = design.topGraphs().front();
        const bool annotated = design.findGraph(top)->semanticTree() != nullptr;
        options.path = top;
        options.partitioner = "assignment-replay";
        options.fastReplayMaterializeOnly = !statsOnly;
        options.weightMode = transform::RepcutWeightMode::kClosureAware;
        options.costModel = transform::RepcutCostModel::kGrhsimV1;
        options.workDir = (output / "work").string();
        options.keepIntermediateFiles = !statsOnly;
        options.replicateClockGateLatches = foldClock && !annotated;

        core::SessionStore session;
        session.emplace(top + ".repcut.replay_assignment",
                        std::make_unique<core::SessionSlotValue<transform::RepcutReplayAssignment>>(
                            std::move(assignment)));
        core::PassManager passes;
        passes.options().session = &session;
        passes.options().emitTiming = true;
        passes.options().verbosity = core::PassVerbosity::Info;
        passes.options().logLevel = core::LogLevel::Info;
        passes.options().logSink = [](core::LogLevel, std::string_view tag, std::string_view message) {
            std::cerr << '[' << tag << "] " << message << '\n';
        };
        passes.addPass(std::make_unique<transform::RepcutPass>(options));
        // These optional passes can replace semantic endpoints. Keep the
        // annotated partition IR for the FIRRTL route.
        if (!statsOnly && !annotated)
        {
            if (foldClock)
                passes.addPass(std::make_unique<transform::ClockGateFoldPass>());
            passes.addPass(std::make_unique<transform::MemoryWriteCoalescePass>());
        }
        core::PassDiagnostics passDiagnostics;
        requireSuccess(passes.run(design, passDiagnostics).success, passDiagnostics, "partition pipeline failed");
        core::PassManager finish(passes.options());
        if (!statsOnly && !annotated)
        {
            // Aggressively reshaping private declarations can amplify reader
            // activation. Keep them by default until replay recovers that cost.
            if (envEnabled("WOLVRIX_REPCUT_REG_TO_MEM_MERGE_DECLARED"))
                finish.options().keepDeclaredSymbols = false;
            finish.addPass(std::make_unique<transform::RegToMemPass>());
        }
        finish.addPass(std::make_unique<transform::GrhVerifyPass>());
        core::PassDiagnostics finishDiagnostics;
        requireSuccess(finish.run(design, finishDiagnostics).success, finishDiagnostics,
                       "partition post-processing failed");
        if (storeJson)
        {
            fs::create_directories(output);
            core::StoreOptions storeOptions;
            storeOptions.outputFilename = (output / "partitioned.json").string();
            storeOptions.topOverrides = {top};
            core::StoreDiagnostics diagnostics;
            requireSuccess(core::StoreJson(&diagnostics).store(design, storeOptions).success,
                           diagnostics, "partitioned JSON store failed");
        }
        if (!packageDir.empty())
        {
            core::EmitOptions emitOptions;
            emitOptions.outputDir = packageDir.string();
            emitOptions.topOverrides = {top};
            emitOptions.session = &session;
            emitOptions.sessionPathPrefix = top;
            core::EmitDiagnostics diagnostics;
            const auto emitStart = Clock::now();
            requireSuccess(emit::EmitGrhSimRepCutPackage(&diagnostics).emit(design, emitOptions).success,
                           diagnostics, "GrhSIM package emission failed");
            logElapsed("emit_package", emitStart);
        }
        logElapsed("total", start);
    }
    catch (const std::exception &error)
    {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
