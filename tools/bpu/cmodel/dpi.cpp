#include "bpu.hpp"
#include <memory>
#include <mutex>
#include <vector>

namespace xs_bpu::cmodel {
static Bpu* instance(std::uint64_t handle) {
    if (handle) return reinterpret_cast<Bpu*>(handle);
    static std::mutex mutex;
    static std::vector<std::unique_ptr<Bpu>> instances;
    std::lock_guard lock(mutex);
    return instances.emplace_back(std::make_unique<Bpu>()).get();
}
}

using namespace xs_bpu::cmodel;
#ifdef XS_BPU_STANDARD_DPI
#include "svdpi.h"
template<unsigned Bits>
static Packed<Bits> unpack(const svBitVecVal* vec) {
    Packed<Bits> result{};
    for (unsigned i = 0; i < (Bits+31)/32; ++i)
        result.words[i/2] |= std::uint64_t(vec[i]) << (32*(i%2));
    return result;
}
extern "C" void xs_bpu_step(unsigned long long handle, unsigned flags, const svBitVecVal* inputs,
                            const svBitVecVal* gates, unsigned long long* next, svBitVecVal* result) {
    auto* model = instance(handle);
    Outputs out{};
    model->step(flags&1, flags&2, flags&4, unpack<pins::inputBits>(inputs), unpack<pins::lowBits>(gates), out);
    for (unsigned i = 0; i < (pins::outputBits+31)/32; ++i)
        result[i] = std::uint32_t(out.words[i/2] >> (32*(i%2)));
    *next = reinterpret_cast<std::uintptr_t>(model);
}
#else
extern "C" void xs_bpu_step(std::uint64_t handle, std::uint32_t flags, const decltype(Inputs::words)& inputWords,
                            const decltype(LowPhase::words)& lowWords, std::uint64_t* next,
                            decltype(Outputs::words)* result) {
    auto* model = instance(handle);
    Outputs out{};
    model->step(flags&1, flags&2, flags&4, Inputs{inputWords}, LowPhase{lowWords}, out);
    *result = out.words;
    *next = reinterpret_cast<std::uintptr_t>(model);
}
#endif
