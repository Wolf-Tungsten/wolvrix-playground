#include "core/grh_binary.hpp"
#include "core/transform.hpp"
#include "transform/accumulate_sink.hpp"
#include "transform/activity_schedule.hpp"
#include "transform/pass_factory.hpp"

#include <exception>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>

int main(int argc, char **argv)
{
    namespace core = wolvrix::lib::core;
    namespace transform = wolvrix::lib::transform;

    if (argc != 3) {
        std::cerr << "usage: grhsim32_schedule checkpoint.grhb top\n";
        return 1;
    }
    try {
        auto design = wolvrix::lib::store::loadDesignBinaryFile(argv[1]);
        const std::string top = argv[2];
        if (!design.findGraph(top)) {
            throw std::runtime_error("graph not found: " + top);
        }

        core::SessionStore session;
        core::PassManager manager;
        manager.options().session = &session;
        manager.options().emitTiming = true;
        manager.options().keepDeclaredSymbols = false;
        manager.options().logLevel = core::LogLevel::Info;
        manager.options().logSink = [](core::LogLevel, std::string_view tag, std::string_view message) {
            std::cerr << '[' << tag << "] " << message << '\n';
        };

        transform::AccumulateSinkOptions sink;
        sink.mode = transform::AccumulateSinkOptions::Mode::Bank;
        sink.path = top;
        manager.addPass(std::make_unique<transform::AccumulateSinkPass>(sink));

        transform::ActivityScheduleOptions schedule;
        schedule.path = top;
        schedule.maxOpInCommitSupernode = 8192;
        schedule.localSharedComputeMaxFanout = 2;
        schedule.localSharedComputeMaxWidth = 64;
        manager.addPass(std::make_unique<transform::ActivitySchedulePass>(schedule));

        std::string error;
        auto verify = transform::makePass("grh.verify", {}, error);
        if (!verify) {
            throw std::runtime_error(error);
        }
        manager.addPass(std::move(verify));

        core::PassDiagnostics diagnostics;
        const auto result = manager.run(design, diagnostics);
        for (const auto &diagnostic : diagnostics.messages()) {
            std::cerr << '[' << diagnostic.passName << "] " << diagnostic.message << '\n';
        }
        if (!result.success) {
            throw std::runtime_error("schedule verification failed");
        }
        const auto &stats = session.at(top + ".activity_schedule.summary_stats");
        const auto *json = dynamic_cast<const core::SessionSlotValue<std::string> *>(stats.get());
        if (!json) {
            throw std::runtime_error("missing schedule statistics");
        }
        std::cout << json->value << '\n';
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
