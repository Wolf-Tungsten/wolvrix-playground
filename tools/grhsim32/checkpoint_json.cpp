#include "core/grh_binary.hpp"
#include "core/load.hpp"
#include "core/store.hpp"
#include "core/transform.hpp"
#include "transform/pass_factory.hpp"

#include <chrono>
#include <exception>
#include <filesystem>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>

int main(int argc, char **argv)
{
    namespace core = wolvrix::lib::core;
    namespace fs = std::filesystem;
    using Clock = std::chrono::steady_clock;

    if (argc != 3) {
        std::cerr << "usage: grhsim32_checkpoint_json input.{grhb,json} output.json\n";
        return 1;
    }
    try {
        const fs::path input(argv[1]);
        if (input.extension() != ".grhb" && input.extension() != ".json") {
            throw std::runtime_error("expected a .grhb or .json input checkpoint");
        }
        const auto loadStart = Clock::now();
        auto design = input.extension() == ".grhb" ? wolvrix::lib::store::loadDesignBinaryFile(input)
                                                    : core::LoadJson().loadFile(input);
        std::cerr << "load_ms=" << std::chrono::duration_cast<std::chrono::milliseconds>(
                                      Clock::now() - loadStart).count() << '\n';

        core::PassManager manager;
        core::PassDiagnostics passDiagnostics;
        std::string error;
        auto verify = wolvrix::lib::transform::makePass("grh.verify", {}, error);
        if (!verify) {
            throw std::runtime_error(error);
        }
        manager.addPass(std::move(verify));
        if (!manager.run(design, passDiagnostics).success) {
            for (const auto &diagnostic : passDiagnostics.messages()) {
                std::cerr << diagnostic.message << " (" << diagnostic.context << ")\n";
            }
            throw std::runtime_error("grh.verify failed for " + input.string());
        }
        std::cerr << "grh.verify passed\n";

        const auto storeStart = Clock::now();
        core::StoreOptions options;
        options.outputFilename = argv[2];
        core::StoreDiagnostics storeDiagnostics;
        if (!core::StoreJson(&storeDiagnostics).store(design, options).success) {
            for (const auto &diagnostic : storeDiagnostics.messages()) {
                std::cerr << diagnostic.message << " (" << diagnostic.context << ")\n";
            }
            throw std::runtime_error("JSON write failed");
        }
        std::cerr << "store_json_ms=" << std::chrono::duration_cast<std::chrono::milliseconds>(
                                            Clock::now() - storeStart).count() << '\n';
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
