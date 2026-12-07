#pragma once

#include <cstdio>
#include <stdexcept>
#include <string_view>

inline void snapshot_counts(Dut &dut, std::string_view boundary) {
    constexpr unsigned first_step = 8049;
    constexpr unsigned last_step = 20049;
    if (boundary == "start" && dut.cycles == first_step) {
        dut.set_runtime_profile_enabled(true);
        return;
    }
    if (boundary != "end" || dut.cycles != last_step) {
        throw std::runtime_error("GSIM dynamic count boundary disagrees with guest trace");
    }
    std::printf("[LOGPERF_GSIM_COUNTS] first_step=%u last_step=%u\n", first_step, last_step);
    dut.dump_runtime_profile();
    dut.set_runtime_profile_enabled(false);
}
