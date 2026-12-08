// DPI adapter for archived transition-graph runs. The handwritten BPU uses cmodel/dpi.cpp.
#include "model.hpp"
#include <memory>
#include <mutex>
#include <vector>

using namespace xs_bpu;

static Model* instance(uint64_t handle) {
    if (handle) return reinterpret_cast<Model*>(static_cast<uintptr_t>(handle));
    static std::vector<std::unique_ptr<Model>> instances;
    static std::mutex mutex;
    std::lock_guard guard(mutex);
    return instances.emplace_back(std::make_unique<Model>()).get();
}

#ifdef XS_BPU_STANDARD_DPI
#include "svdpi.h"
static Input unpack(const svBitVecVal* packed) {
    Input input{};
    for (unsigned i = 0; i < InputWords32; ++i)
        input[i / 2] |= uint64_t(packed[i]) << (32 * (i % 2));
    return input;
}
extern "C" void xs_bpu_step(unsigned long long previous, unsigned rising,
                            const svBitVecVal* packed, const svBitVecVal* gates,
                            unsigned long long* next, svBitVecVal* result) {
    Input input = unpack(packed);
    Output output;
    Model* model = instance(previous);
    if (rising) model->latch(gate_input(gates));
    model->step(rising, input, output);
    for (unsigned i = 0; i < OutputWords32; ++i)
        result[i] = uint32_t(output[i / 2] >> (32 * (i % 2)));
    *next = reinterpret_cast<uintptr_t>(model);
}
#else
extern "C" void xs_bpu_step(uint64_t previous, uint32_t rising, const Input& input,
                            const GateInput& gates, uint64_t* next, Output* output) {
    Model* model = instance(previous);
    if (rising) model->latch(gate_input(gates.data()));
    model->step(rising, input, *output);
    *next = reinterpret_cast<uintptr_t>(model);
}
#endif
