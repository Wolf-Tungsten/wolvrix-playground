#pragma once

#include "micro_ras.hpp"

namespace xs_bpu::cmodel {

// Ras.scala and RasStack.scala. Pointer values include the wrap bit in bit 5.
struct RasCheckpoint {
    unsigned ssp{}, count{}, write{}, read{}, next{};
};

struct RasRedirect {
    Pc pc{};  // PC of the last halfword of the redirecting instruction
    RasAction action{};
    RasCheckpoint checkpoint;
    bool valid{};
};

struct RasCommit {
    unsigned ssp{}, write{};
    RasAction action{};
    bool valid{};
};

class ReturnStack {
public:
    RasCheckpoint checkpoint() const {
        return {cursor_.ssp, cursor_.count, cursor_.write, cursor_.read,
                store_.forwards() ? store_.entry.next : queue_[cursor_.read % 32].next};
    }
    Pc top() const { return publishedTop_; }
    void advance(bool rising, bool reset, bool enabled, bool s3Valid, RasOperation predicted,
                 RasRedirect redirect, RasCommit commit);

private:
    struct Entry {
        Pc pc{};
        unsigned count{};
    };
    struct SpecEntry : Entry {
        unsigned next{};
    };
    struct PendingStore {
        enum class Visibility { Empty, StoreOnly, Forwardable };
        SpecEntry entry;
        unsigned at{};
        Visibility visibility{};
        bool valid() const { return visibility != Visibility::Empty; }
        bool forwards() const { return visibility == Visibility::Forwardable; }
    };

    std::array<Entry, 16> committed_{};
    std::array<SpecEntry, 32> queue_{};
    RasCheckpoint cursor_{};
    unsigned bottom_{}, commitSp_{};
    bool nearOverflow_{};
    Pc publishedTop_{};
    PendingStore store_;
    RasRedirect redirect_;
    RasCommit commit_;

    static bool before(unsigned a, unsigned b) {
        return bool((a ^ b) & 32) != ((a % 32) < (b % 32));
    }
    static unsigned distance(unsigned a, unsigned b) {
        return (a - b) & (((a ^ b) & 32) ? 63u : 31u);
    }
    bool inQueue(unsigned read, unsigned write) const {
        return !before(read, bottom_) && before(read, write);
    }
    Entry lookup(unsigned sp, unsigned read, unsigned write) const {
        return inQueue(read, write) ? static_cast<Entry>(queue_[read % 32]) : committed_[sp];
    }
};

} // namespace xs_bpu::cmodel
