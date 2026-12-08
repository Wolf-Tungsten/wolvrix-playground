#include "core/grh.hpp"
#include "core/transform.hpp"
#include "emit/grhsim_repcut_package.hpp"
#include "transform/clock_gate_fold.hpp"

#include <cstdlib>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cstddef>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

using namespace wolvrix::lib;

namespace
{
    grh::Design loadDesignMmap(const std::filesystem::path &path)
    {
        const int fd = open(path.c_str(), O_RDONLY);
        struct stat st{};
        if (fd < 0 || fstat(fd, &st) != 0 || st.st_size <= 0)
        {
            if (fd >= 0) close(fd);
            throw std::runtime_error("cannot open input JSON: " + path.string());
        }
        void *data = mmap(nullptr, static_cast<std::size_t>(st.st_size), PROT_READ, MAP_PRIVATE, fd, 0);
        if (data == MAP_FAILED)
        {
            close(fd);
            throw std::runtime_error("input mmap failed: " + path.string());
        }
        try
        {
            auto design = grh::Design::fromJsonString(
                std::string_view(static_cast<const char *>(data), static_cast<std::size_t>(st.st_size)));
            munmap(data, static_cast<std::size_t>(st.st_size));
            close(fd);
            return design;
        }
        catch (...)
        {
            munmap(data, static_cast<std::size_t>(st.st_size));
            close(fd);
            throw;
        }
    }

    void check(bool ok, const std::string &message)
    {
        if (!ok) throw std::runtime_error(message);
    }
} // namespace

int main(int argc, char **argv)
{
    if (argc != 3 && argc != 6)
    {
        std::cerr << "usage: repcut-grhsim-replay partitioned.json package_dir\n"
                  << "   or: repcut-grhsim-replay partitioned.json assignment work_dir unused.json package_dir\n";
        return 2;
    }
    try
    {
        const std::filesystem::path inputPath = argv[1];
        const std::filesystem::path packageDir = (argc == 3) ? argv[2] : argv[5];
        std::filesystem::create_directories(packageDir);

        std::cerr << "[replay] loading " << inputPath << "\n" << std::flush;
        auto design = loadDesignMmap(inputPath);
        check(!design.topGraphs().empty(), "input JSON has no top graph");
        const std::string top = design.topGraphs().front();
        std::cerr << "[replay] top=" << top << "\n" << std::flush;

        if (const char *foldEnv = std::getenv("WOLVRIX_FOLD_CLOCK_GATE");
            foldEnv != nullptr &&
            (std::string_view(foldEnv) == "1" || std::string_view(foldEnv) == "true" ||
             std::string_view(foldEnv) == "yes" || std::string_view(foldEnv) == "on"))
        {
            transform::PassManager foldManager;
            foldManager.addPass(std::make_unique<transform::ClockGateFoldPass>());
            transform::PassDiagnostics foldDiags;
            const auto foldRes = foldManager.run(design, foldDiags);
            for (const auto &msg : foldDiags.messages())
                std::cerr << msg.message << '\n';
            check(foldRes.success && !foldDiags.hasError(), "ClockGateFoldPass failed in replay");
        }

        emit::EmitOptions emitOptions;
        emitOptions.outputDir = packageDir.string();
        emitOptions.topOverrides = {top};
        emit::EmitDiagnostics emitDiagnostics;
        // Standalone package emitter from a saved partitioned.json checkpoint.
        // Materialization transforms live solely in grhsim32_partition replay.
        emit::EmitGrhSimRepCutPackage packageEmitter(&emitDiagnostics);
        const auto emitResult = packageEmitter.emit(design, emitOptions);
        for (const auto &message : emitDiagnostics.messages())
            std::cerr << message.message << '\n';
        check(emitResult.success, "GrhSIM package emission failed");
        std::cerr << "[replay] PASS package=" << packageDir << '\n';
    }
    catch (const std::exception &error)
    {
        std::cerr << "[replay] FAIL " << error.what() << '\n';
        return 1;
    }
    return 0;
}
