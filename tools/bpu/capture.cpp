#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

extern "C" void xs_bpu_capture(const uint32_t* packed) {
    static FILE* trace = std::fopen(std::getenv("XS_BPU_TRACE"), "wb");
    if (!trace) std::abort();
    std::array<uint64_t, 94> frame{};
    for (unsigned i = 0; i < (6011+31)/32; ++i)
        frame[i/2] |= uint64_t(packed[i]) << (32*(i%2));
    if (std::fwrite(frame.data(),sizeof(frame),1,trace) != 1) std::abort();
}
