#include <cstdint>

extern "C" void sd_read(std::uint32_t* data);
extern "C" void sd_setaddr(std::uint32_t address);

extern "C" void f42_sd_card_step(std::uint8_t readEnabled, std::uint8_t setAddress,
                                 std::uint32_t address, std::uint32_t previous,
                                 std::uint32_t* data) {
    *data = previous;
    if (readEnabled) {
        sd_read(data);
    }
    if (setAddress) {
        sd_setaddr(address);
    }
}
