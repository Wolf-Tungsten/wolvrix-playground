#pragma once

#include "grhsim_SimTop.hpp"

class SSimTop {
public:
    SSimTop() {
        model.init();
    }

    void step() {
        if (!settled) {
            model.eval();
            settled = true;
        }
        model.clock = true;
        model.eval();
        model.clock = false;
        model.eval();
    }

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
};
