#pragma once

#include "grhsim_SimTop.hpp"
#include <functional>
#include <stdexcept>

class SSimTop {
public:
    SSimTop() {
        model.init();
    }

    void step(bool dump, bool full) {
        if (!settled) {
            model.eval();
            settled = true;
        }
        model.clock = true;
        model.eval();
#if WOLVRIX_GRHSIM_WAVEFORM
        if (full) model.dump_waveform(time++);
#endif
        model.clock = false;
        model.eval();
#if WOLVRIX_GRHSIM_WAVEFORM
        if (dump) model.dump_waveform(time++);
#endif
    }

#if WOLVRIX_GRHSIM_WAVEFORM
    void waveform_init(uint64_t start, const char *path) {
        time = start;
        model.configure_waveform(true, path);
        if (!model.waveform_enabled())
            throw std::runtime_error("GRHSIM waveform initialization failed");
    }
#endif

#if WOLVRIX_GRHSIM_SNAPSHOT
    void save_snapshot(const std::function<void(void *, size_t)> &write) const {
        uint8_t initialized = settled;
        write(&initialized, sizeof(initialized));
        model.save_snapshot(write);
    }

    void load_snapshot(const std::function<void(void *, size_t)> &read) {
        uint8_t initialized;
        read(&initialized, sizeof(initialized));
        if (initialized > 1) throw std::runtime_error("Invalid GRHSIM clock state");
        model.load_snapshot(read);
        settled = initialized;
    }
#endif

    void set_reset(unsigned value) { model.reset = value; }
    void set_difftest__DOT__perfCtrl__DOT__clean(unsigned value) { model.difftest__DOT__perfCtrl__DOT__clean = value; }
    void set_difftest__DOT__perfCtrl__DOT__dump(unsigned value) { model.difftest__DOT__perfCtrl__DOT__dump = value; }
    void set_difftest__DOT__logCtrl__DOT__begin(uint64_t value) { model.difftest__DOT__logCtrl__DOT__begin = value; }
    void set_difftest__DOT__logCtrl__DOT__end(uint64_t value) { model.difftest__DOT__logCtrl__DOT__end = value; }
    void set_difftest__DOT__uart__DOT__in__DOT__ch(uint8_t value) { model.difftest__DOT__uart__DOT__in__DOT__ch = value; }
    auto get_difftest__DOT__exit() const { return model.difftest__DOT__exit; }
    auto get_difftest__DOT__step() const { return model.difftest__DOT__step; }
    auto get_difftest__DOT__uart__DOT__out__DOT__valid() const { return model.difftest__DOT__uart__DOT__out__DOT__valid; }
    auto get_difftest__DOT__uart__DOT__out__DOT__ch() const { return model.difftest__DOT__uart__DOT__out__DOT__ch; }
    auto get_difftest__DOT__uart__DOT__in__DOT__valid() const { return model.difftest__DOT__uart__DOT__in__DOT__valid; }

private:
    GrhSIM_SimTop model;
    bool settled = false;
#if WOLVRIX_GRHSIM_WAVEFORM
    uint64_t time = 0;
#endif
};
