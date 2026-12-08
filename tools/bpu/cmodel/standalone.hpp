#pragma once
#include "bpu.hpp"

namespace xs_bpu::cmodel {

// Simulator-independent pin interface. Bit 0 is the first declared pin;
// within each port bit 0 is the Verilog LSB. Call eval after changing inputs,
// including clock or reset, and read all 473 public outputs with outputs().
class Standalone {
public:
    using PortValues = Packed<3043>;
    Standalone();
    void eval(const Inputs& inputs);
    const PortValues& outputs() const { return outputs_; }

private:
    Bpu bpu_;
    Outputs published_{};
    LowPhase low_{};
    PortValues outputs_{};
    bool clock_{}, reset_{};
    void copyOutputs();
};
} // namespace xs_bpu::cmodel
