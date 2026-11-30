"""Exercise the actual emulator reset sequence against an edge-sensitive model."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class GrhSimResetTests(unittest.TestCase):
    def test_reset_settles_before_clock_without_changing_pulse_count(self):
        source = (ROOT / "testcase/xiangshan/difftest/src/test/csrc/emu/emu.cpp").read_text()
        start = source.index("inline void Emulator::reset_ncycles(size_t cycles)")
        end = source.index("inline void Emulator::single_cycle()", start)
        (ROOT / "ptmp").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="grhsim-reset-", dir=ROOT / "ptmp") as directory:
            work = Path(directory)
            (work / "driver.cpp").write_text(r'''
#include <cassert>
#include <cstddef>
#include <stdexcept>
constexpr bool cycle_model = false;
struct Model {
    bool clock = false, reset = false, previous = false, settled = false;
    unsigned evaluations = 0, edges = 0;
    void set_reset(unsigned value) { reset = value; }
    void set_clock(unsigned value) { clock = value; }
    void waveform_tick() {}
    void step() {
        if (clock && !previous) {
            if (!settled) throw std::runtime_error("edge preceded asynchronous reset settling");
            ++edges;
        }
        if (reset) settled = true;
        previous = clock;
        ++evaluations;
    }
};
struct Emulator {
    struct Args {
        const char* trace_name = nullptr;
        bool trace_is_read = false, enable_waveform = false, enable_waveform_full = false;
        unsigned log_begin = 0;
    } args;
    Model model;
    Model* dut_ptr = &model;
    void reset_ncycles(std::size_t);
};
''' + source[start:end] + r'''
int main() {
    Model unprepared;
    unprepared.set_reset(1);
    unprepared.set_clock(1);
    bool rejected = false;
    try { unprepared.step(); } catch (const std::runtime_error&) { rejected = true; }
    assert(rejected);
    for (const unsigned cycles : {1, 50}) {
        Emulator emulator;
        emulator.reset_ncycles(cycles);
        assert(emulator.model.evaluations == 2 * cycles + 1);
        assert(emulator.model.edges == cycles);
        assert(!emulator.model.reset && !emulator.model.clock);
    }
    Emulator zero;
    zero.reset_ncycles(0);
    assert(zero.model.evaluations == 0);
    Emulator replay;
    replay.args.trace_name = "saved";
    replay.args.trace_is_read = true;
    replay.reset_ncycles(50);
    assert(replay.model.evaluations == 0);
}
''')
            (work / "Makefile").write_text(
                "CXX ?= c++\n.PHONY: check\ncheck: driver\n\t./driver\n"
                "driver: driver.cpp\n\t$(CXX) -std=c++17 -DGRHSIM $< -o $@\n")
            environment = {**os.environ, "TMPDIR": str(work)}
            result = subprocess.run(["make", "--no-print-directory", "-C", str(work), "check"],
                cwd=ROOT, env=environment, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode, 0, result.stdout)

    def test_step_model_shares_gsim_reset_and_uart_order(self):
        csrc = ROOT / "testcase/xiangshan/difftest/src/test/csrc"
        source = (csrc / "emu/emu.cpp").read_text()
        mode_start = source.index("#ifdef GRHSIM\nconstexpr bool cycle_model")
        mode_end = source.index("\n\n", mode_start)
        start = source.index("inline void Emulator::reset_ncycles(size_t cycles)")
        end = source.index("int Emulator::tick()", start)
        work_root = ROOT / "ptmp"
        work_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="grhsim-step-", dir=work_root) as directory:
            work = Path(directory)
            (work / "common.h").write_text(
                "#pragma once\n#include <cstdint>\n#include <cstdio>\n#include <functional>\n#include <stdexcept>\n")
            (work / "grhsim_model_select.hpp").write_text(r'''
#pragma once
struct GrhSIMModel {
    unsigned reset = 0;
    unsigned difftest_uart_out_valid = 0, difftest_uart_out_ch = 0;
    unsigned difftest_uart_in_valid = 0, difftest_uart_in_ch = 0;
    unsigned difftest_exit = 0, difftest_step = 0;
    unsigned difftest_perfCtrl_clean = 0, difftest_perfCtrl_dump = 0;
    unsigned difftest_logCtrl_begin = 0, difftest_logCtrl_end = 0;
    void init() {}
    void set_runtime_profile_enabled(bool) {}
    void dump_runtime_profile() {}
    void step();
};
''')
            (work / "driver.cpp").write_text(r'''
#include "simulator.h"
#include <cassert>
#include <vector>

std::vector<unsigned> reset_samples;
void GrhSIMModel::step() {
    reset_samples.push_back(reset);
    difftest_uart_out_valid = !reset;
    difftest_uart_out_ch = '0' + reset_samples.size();
}
uint8_t uart_getc() {
    throw std::logic_error("unexpected UART input request");
}
''' + source[mode_start:mode_end] + r'''

struct Emulator {
    struct Args {
        const char* trace_name = nullptr;
        bool trace_is_read = false, enable_waveform = false, enable_waveform_full = false;
        unsigned log_begin = 0, log_end = 0;
    } args;
    bool force_dump_wave = false;
    unsigned cycles = 0;
    GrhSIMDiffTestSim model;
    Simulator* dut_ptr = &model;
    void reset_ncycles(std::size_t);
    void single_cycle();
};
''' + source[start:end] + r'''

int main() {
    static_assert(cycle_model);
    Emulator emulator;
    emulator.model.set_clock(0);
    emulator.model.set_clock(1);
    emulator.model.set_reset(1);
    emulator.model.set_reset(0);
    emulator.reset_ncycles(0);
    assert(reset_samples.empty());
    emulator.reset_ncycles(2);
    emulator.single_cycle();
    emulator.single_cycle();
    const std::vector<unsigned> expected{1, 0, 1, 0, 0, 0};
    assert(reset_samples == expected);
    assert(emulator.model.runtime_stats().modelStepCount == expected.size());
    assert(emulator.cycles == 2);
    emulator.args.trace_name = "saved";
    emulator.args.trace_is_read = true;
    emulator.reset_ncycles(2);
    emulator.single_cycle();
    assert(reset_samples == expected);
    assert(emulator.cycles == 3);
}
''')
            (work / "Makefile").write_text(
                "CXX ?= c++\n.PHONY: check\ncheck: driver\n"
                '\ttest "$$(EMU_PHASE_TIMING=0 ./driver)" = 56\n'
                '\ttest "$$(EMU_PHASE_TIMING=1 ./driver)" = 56\n'
                f"driver: driver.cpp {csrc / 'grhsim/grhsim.cpp'}\n"
                f"\t$(CXX) -std=c++20 -DGRHSIM -DCONFIG_NO_DIFFTEST -I. -I{csrc / 'emu'} -I{csrc / 'grhsim'} $^ -o $@\n")
            environment = {**os.environ, "TMPDIR": str(work)}
            result = subprocess.run(["make", "--no-print-directory", "-C", str(work), "check"],
                cwd=ROOT, env=environment, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode, 0, result.stdout)

    def test_simjtag_dpi_wrapper_uses_gsim_coremark_model(self):
        work_root = ROOT / "ptmp"
        work_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="grhsim-simjtag-", dir=work_root) as directory:
            work = Path(directory)
            (work / "driver.cpp").write_text(r'''
#include <cassert>
#include <cstdint>
void SimJTAG(int, uint8_t, uint8_t&, uint8_t&, uint8_t&, uint8_t, uint8_t, uint8_t, uint8_t,
            uint32_t&);
extern "C" void f42_sim_jtag(int32_t, uint8_t, uint8_t*, uint8_t*, uint8_t*, uint8_t,
                            uint8_t, uint8_t, uint8_t, uint32_t*);
int main() {
    // CoreMark elaborates a TICK_DELAY of 3; exercise all five varying input bits.
    for (unsigned pattern = 0; pattern < 32; ++pattern) {
        const uint8_t reset = pattern & 1, enable = (pattern >> 1) & 1;
        const uint8_t init_done = (pattern >> 2) & 1, tdo_data = (pattern >> 3) & 1;
        const uint8_t tdo_driven = (pattern >> 4) & 1;
        uint8_t gsim_trst = 0, gsim_tms = 1, gsim_tdi = 1;
        uint8_t trst = 0, tms = 1, tdi = 1;
        uint32_t gsim_exit = 1, exit_code = 1;
        SimJTAG(3, reset, gsim_trst, gsim_tms, gsim_tdi,
                tdo_data, tdo_driven, enable, init_done, gsim_exit);
        f42_sim_jtag(3, reset, &trst, &tms, &tdi, tdo_data, tdo_driven, enable, init_done,
                     &exit_code);
        assert(trst == 1 && tms == 0 && tdi == 0 && exit_code == 0);
        assert(trst == gsim_trst && tms == gsim_tms && tdi == gsim_tdi && exit_code == gsim_exit);
    }
}
''')
            model = ROOT / "testcase/xs-components/src/f42/sim_jtag_model.cpp"
            stub = ROOT / "testcase/xiangshan/difftest/src/test/csrc/gsim/unimpl-blackbox.cpp"
            (work / "Makefile").write_text(
                "CXX ?= c++\n.PHONY: check\ncheck: driver\n\t./driver\n"
                f"driver: driver.cpp {model} {stub}\n\t$(CXX) -std=c++20 $^ -o $@\n")
            environment = {**os.environ, "TMPDIR": str(work)}
            result = subprocess.run(["make", "--no-print-directory", "-C", str(work), "check"],
                cwd=ROOT, env=environment, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
