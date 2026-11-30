#include <cstdint>

void SimJTAG(int tickDelay, std::uint8_t reset, std::uint8_t& trst,
            std::uint8_t& tms, std::uint8_t& tdi, std::uint8_t tdoData,
            std::uint8_t tdoDriven, std::uint8_t enable, std::uint8_t initDone,
            std::uint32_t& exitCode);

extern "C" void f42_sim_jtag(std::int32_t tickDelay, std::uint8_t reset,
                            std::uint8_t* trst, std::uint8_t* tms, std::uint8_t* tdi,
                            std::uint8_t tdoData, std::uint8_t tdoDriven, std::uint8_t enable,
                            std::uint8_t initDone, std::uint32_t* exitCode) {
    SimJTAG(tickDelay, reset, *trst, *tms, *tdi, tdoData, tdoDriven, enable, initDone, *exitCode);
}
