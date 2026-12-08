#pragma once

#include "packed.hpp"
#include <algorithm>
#include <stdexcept>

namespace xs_bpu::cmodel::ports {

// A wide SRAM port is addressed in 64-bit limbs, least significant first.
template<unsigned Bits>
Pin limb(Pin port, unsigned index) {
    if (port.bit >= Bits || port.width == 0 || port.width > Bits - port.bit)
        throw std::out_of_range("BPU port outside pin frame");
    if (index > (port.width-1)/64)
        throw std::out_of_range("BPU port limb");
    const auto offset = 64*index;
    return {port.bit+offset, std::min(64u,port.width-offset)};
}

template<unsigned Bits>
std::uint64_t read(const Packed<Bits>& frame, Pin port, unsigned index=0) {
    return frame.get(limb<Bits>(port,index));
}

template<unsigned Bits>
void write(Packed<Bits>& frame, Pin port, std::uint64_t value, unsigned index=0) {
    const auto field = limb<Bits>(port,index);
    const unsigned word = field.bit/64, shift = field.bit%64;
    const auto mask = field.width==64 ? UINT64_MAX : (std::uint64_t{1}<<field.width)-1;
    value &= mask;
    frame.words[word] = (frame.words[word] & ~(mask<<shift)) | (value<<shift);
    if (field.width+shift>64) {
        const auto spill = 64-shift;
        frame.words[word+1] = (frame.words[word+1] & ~(mask>>spill)) | (value>>spill);
    }
}
} // namespace xs_bpu::cmodel::ports
