#include "grhsim_top.hpp"

int main() {
    GrhSIM_top model;
    model.init();
    for (unsigned input = 0; input < 256; ++input) {
        model.a = input;
        model.eval();
        if (model.y != ((((input + 3) ^ 85) + 7) & 255)) {
            return 1;
        }
    }
    return model.perf_counters().evalCount == 0 ? 0 : 1;
}
