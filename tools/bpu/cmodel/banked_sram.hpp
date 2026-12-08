#pragma once
#include "prediction.hpp"
#include <bit>

namespace xs_bpu::cmodel {

// Single-port SRAMTemplate with fixed-width lanes and common storage for MBIST
// and predictor traffic. Addresses are row indices. A held read is available
// even if the bank subsequently services a write to a different row.
template<unsigned Rows, unsigned Lanes, unsigned LaneBits, bool HoldRead>
class BankedSram {
public:
    using Data = std::array<std::uint64_t, Lanes>;
    struct Test {
        Data data{};
        unsigned address{}, mask{};
        bool access{}, read{}, write{}, selected{}, hold{};
    };
    struct Access {
        Data data{};
        unsigned readSet{}, writeSet{}, writeMask{};
        bool read{}, write{};
    };

    const Data& response() const {
        if constexpr (HoldRead) return lastRead_ ? portData_ : heldData_;
        return portData_;
    }
    const Data& testResponse() const { return testData_; }

    void reset() { testRead_ = lastRead_ = false; }

    void advance(bool gate, bool rst, unsigned initRow, const Access& port, const Test& test) {
        if (testRead_) testData_ = portData_;
        if constexpr (HoldRead) if (lastRead_) heldData_ = portData_;
        const bool init = initRow < Rows;
        const bool normalRead = port.read && !init && !port.write;
        const bool read = test.access ? test.read : normalRead;
        const bool write = !test.hold && (test.access ? test.write : init || port.write);
        testRead_ = !rst && read;
        lastRead_ = !rst && normalRead;
        if (!gate) return;
        const unsigned set = (test.access ? test.address : write ? (init ? initRow : port.writeSet) : port.readSet) % Rows;
        constexpr unsigned full = (1u << Lanes) - 1;
        const unsigned mask = test.access ? (Lanes == 1 ? 1u : test.selected ? test.mask : 0u)
                                          : init ? full : port.writeMask;
        if (write && mask) {
            for (unsigned i = 0; i < Lanes; ++i) {
                if (mask & (1u << i)) rows_[set][i] = test.access ? test.data[i] : init ? 0 : port.data[i];
            }
            portData_ = {};
        } else {
            portData_ = (read || write) ? rows_[set] : Data{};
        }
    }
private:
    std::array<Data, Rows> rows_{};
    Data portData_{}, testData_{}, heldData_{};
    bool testRead_{}, lastRead_{};
};

// One-port, four-entry WriteBuffer with clean shadows. T supplies set, key()
// and equality. PLRU is updated on insertion. A full miss may overwrite a
// queued entry, as it does in the single-port predictor RAMs.
template<typename T>
class ShadowWrites {
    std::array<T, 4> shadow_{};
    TreePlru<4> replacement_;
    unsigned dirty_{}, valid_{};
public:
    const T* first() const { return dirty_ ? &shadow_[std::countr_zero(dirty_)] : nullptr; }
    void update(bool drain, const T* incoming) {
        const unsigned oldDirty = dirty_;
        if (drain) dirty_ &= dirty_ - 1;
        if (!incoming) return;
        unsigned destination = oldDirty == 15 ? replacement_.victim() : std::countr_zero(~oldDirty);
        for (unsigned bits = valid_; bits; bits &= bits - 1) {
            unsigned i = std::countr_zero(bits);
            if (shadow_[i].set != incoming->set) continue;
            destination = i;
            if (shadow_[i].key() != incoming->key()) continue;
            if ((oldDirty & (1u << i)) || !(shadow_[i] == *incoming)) {
                shadow_[i] = *incoming;
                dirty_ |= 1u << i;
            }
            return;
        }
        shadow_[destination] = *incoming;
        valid_ |= 1u << destination;
        dirty_ |= 1u << destination;
        replacement_.touch(destination);
    }
};
} // namespace xs_bpu::cmodel
