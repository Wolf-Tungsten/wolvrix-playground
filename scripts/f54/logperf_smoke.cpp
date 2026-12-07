#include <memory>

#if defined(LOGPERF_GSIM)
#include "LogPerfEndpoint.h"
#else
#include "grhsim_LogPerfEndpoint.hpp"
#endif

int main() {
#if defined(LOGPERF_GSIM)
    auto model = std::make_unique<SLogPerfEndpoint>();
    model->step();
#else
    auto model = std::make_unique<GrhSIM_LogPerfEndpoint>();
    model->init();
    model->eval();
#endif
}
