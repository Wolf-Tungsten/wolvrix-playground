#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <vector>

#ifdef XS_DIFF_RAT_STANDARD_DPI
#include "svdpi.h"
#endif

extern "C" void xs_assert_v2(const char* filename, long long line);

namespace {

constexpr std::uint32_t kIntEntries = 32;
constexpr std::uint32_t kFpEntries = 32;
constexpr std::uint32_t kVecEntries = 32;
constexpr std::uint32_t kVlEntries = 1;
constexpr std::uint32_t kTotalBytes = kIntEntries + kFpEntries + kVecEntries + kVlEntries; // 97
constexpr std::uint32_t kRobEntries = 160;
constexpr std::uint32_t kStorageEntries = kRobEntries * 2 * 2; // 640
constexpr std::uint32_t kValidWords = kStorageEntries / 64;    // 10
constexpr std::uint32_t kRenameWidth = 8;
constexpr std::uint32_t kCommitWidth = 8;
constexpr std::uint32_t kStateWords64 = (kTotalBytes * 8 + 63) / 64; // 13
constexpr std::uint32_t kStateWords32 = (kTotalBytes * 8 + 31) / 32; // 25

using RatBytes = std::array<std::uint8_t, kTotalBytes>;

constexpr RatBytes make_init_rat() noexcept {
    RatBytes r{};
    for (std::uint32_t i = 0; i < kIntEntries; ++i) {
        r[i] = 0;
    }
    for (std::uint32_t i = 0; i < kFpEntries; ++i) {
        r[kIntEntries + i] = static_cast<std::uint8_t>(i);
    }
    for (std::uint32_t i = 0; i < kVecEntries; ++i) {
        r[kIntEntries + kFpEntries + i] = static_cast<std::uint8_t>(i);
    }
    r[kIntEntries + kFpEntries + kVecEntries] = 0;
    return r;
}

constexpr RatBytes kInitRat = make_init_rat();

struct RenameUpdateReq {
    bool valid;
    bool rf_wen;
    bool fp_wen;
    bool vec_wen;
    bool vl_wen;
    std::uint8_t ldest;
    std::uint8_t pdest;
    std::uint8_t pdest_vl;
};

struct RobPtrReq {
    bool valid;
    bool flag;
    bool is_former;
    std::uint8_t value;
};

constexpr RenameUpdateReq decode_update(std::uint32_t raw) noexcept {
    return RenameUpdateReq{
        .valid = (raw & 1u) != 0,
        .rf_wen = ((raw >> 1) & 1u) != 0,
        .fp_wen = ((raw >> 2) & 1u) != 0,
        .vec_wen = ((raw >> 3) & 1u) != 0,
        .vl_wen = ((raw >> 4) & 1u) != 0,
        .ldest = static_cast<std::uint8_t>((raw >> 5) & 0x3Fu),
        .pdest = static_cast<std::uint8_t>((raw >> 11) & 0xFFu),
        .pdest_vl = static_cast<std::uint8_t>((raw >> 19) & 0x1Fu),
    };
}

constexpr RobPtrReq decode_ptr(std::uint16_t raw) noexcept {
    return RobPtrReq{
        .valid = (raw & 1u) != 0,
        .flag = ((raw >> 1) & 1u) != 0,
        .is_former = ((raw >> 2) & 1u) != 0,
        .value = static_cast<std::uint8_t>((raw >> 3) & 0xFFu),
    };
}

constexpr std::uint16_t slot_of(const RobPtrReq& ptr) noexcept {
    const std::uint32_t entry = (std::uint32_t(ptr.value) + (ptr.flag ? kRobEntries : 0u)) & 0x1FFu;
    return static_cast<std::uint16_t>((entry << 1) | std::uint32_t(!ptr.is_former));
}

class DiffRatModel {
public:
    DiffRatModel() noexcept {
        valid_words_.fill(0);
        current_rat_.fill(0);
    }

    void reset_to_init() noexcept {
        valid_words_.fill(0);
        current_rat_ = kInitRat;
    }

    bool is_slot_valid(std::uint16_t slot) const noexcept {
        const std::uint32_t idx = (slot < kStorageEntries) ? slot : 0u;
        return ((valid_words_[idx >> 6] >> (idx & 63u)) & UINT64_C(1)) != 0;
    }

    void set_slot_valid(std::uint16_t slot) noexcept {
        if (slot < kStorageEntries) {
            valid_words_[slot >> 6] |= (UINT64_C(1) << (slot & 63u));
        }
    }

    void clear_entry_valid(std::uint16_t former_slot) noexcept {
        const std::uint32_t base = former_slot & ~1u;
        if (base < kStorageEntries) {
            valid_words_[base >> 6] &= ~(UINT64_C(3) << (base & 62u));
        }
    }

    void step(std::uint64_t ctrl_and_read,
              const RatBytes& base_rat,
              std::uint64_t updates01,
              std::uint64_t updates23,
              std::uint64_t updates45,
              std::uint64_t updates67,
              std::uint64_t snaps03,
              std::uint64_t snaps47,
              std::uint64_t commits03,
              std::uint64_t commits47,
              RatBytes& out_rat) {
        const bool sync_reset = (ctrl_and_read & 1u) != 0;
        const std::uint32_t out_mode = static_cast<std::uint32_t>((ctrl_and_read >> 1) & 3u);

        // Honor any prior asynchronous posedge reset latched since the last non-reset clock edge.
        if (out_mode == 1u) {
            reset_to_init();
        }
        if (sync_reset) {
            reset_to_init();
            out_rat = current_rat_;
            return;
        }

        const std::array<std::uint64_t, 2> snap_words{snaps03, snaps47};
        const std::array<std::uint64_t, 2> commit_words{commits03, commits47};
        const std::array<std::uint64_t, 4> update_words{updates01, updates23, updates45, updates67};

        std::array<RobPtrReq, kRenameWidth> snaps{};
        std::array<std::uint16_t, kRenameWidth> write_slots{};
        std::uint32_t any_snap_mask = 0;
        for (std::uint32_t lane = 0; lane < kRenameWidth; ++lane) {
            const auto raw = static_cast<std::uint16_t>(
                (snap_words[lane >> 2] >> ((lane & 3u) * 16u)) & 0xFFFFu);
            snaps[lane] = decode_ptr(raw);
            write_slots[lane] = slot_of(snaps[lane]);
            if (snaps[lane].valid) {
                any_snap_mask |= (1u << lane);
            }
        }

        std::array<RobPtrReq, kCommitWidth> commits{};
        std::array<std::uint16_t, kCommitWidth> commit_slots{};
        std::uint32_t any_commit_mask = 0;
        for (std::uint32_t c = 0; c < kCommitWidth; ++c) {
            const auto raw = static_cast<std::uint16_t>(
                (commit_words[c >> 2] >> ((c & 3u) * 16u)) & 0xFFFFu);
            commits[c] = decode_ptr(raw);
            commit_slots[c] = slot_of(commits[c]);
            if (commits[c].valid) {
                any_commit_mask |= (1u << c);
            }
        }

        const RobPtrReq read_req = decode_ptr(static_cast<std::uint16_t>((ctrl_and_read >> 3) & 0xFFFFu));
        const std::uint16_t read_slot = slot_of(read_req);
        const bool read_slot_ok = is_slot_valid(read_slot);
        const bool read_request_valid = read_req.valid && read_slot_ok;

        // Check all 6 architectural assertions against pre-update state, matching DiffRatStateBuffer.sv.
        if (any_snap_mask != 0) {
            for (std::uint32_t older = 0; older < kRenameWidth; ++older) {
                if (!snaps[older].valid) continue;
                for (std::uint32_t younger = older + 1; younger < kRenameWidth; ++younger) {
                    if (snaps[younger].valid && write_slots[older] == write_slots[younger]) {
                        std::fprintf(stderr, "Assertion failed: two rename lanes write the same diff RAT slot\n");
                        xs_assert_v2("DiffRatStateBuffer.cpp", 3993);
                    }
                }
            }
        }
        if (read_req.valid) {
            if (!read_slot_ok) {
                std::fprintf(stderr, "Assertion failed: diff RAT commit reads an invalid state\n");
                xs_assert_v2("DiffRatStateBuffer.cpp", 3999);
            }
            if (any_snap_mask != 0) {
                for (std::uint32_t lane = 0; lane < kRenameWidth; ++lane) {
                    if (snaps[lane].valid && write_slots[lane] == read_slot) {
                        std::fprintf(stderr, "Assertion failed: diff RAT state is read and written in the same cycle\n");
                        xs_assert_v2("DiffRatStateBuffer.cpp", 4014);
                        break;
                    }
                }
            }
        }
        if (any_commit_mask != 0) {
            for (std::uint32_t c = 0; c < kCommitWidth; ++c) {
                if (!commits[c].valid) continue;
                if (!is_slot_valid(commit_slots[c])) {
                    std::fprintf(stderr, "Assertion failed: diff RAT commit clears an invalid state\n");
                    xs_assert_v2("DiffRatStateBuffer.cpp", 4021);
                }
                if (any_snap_mask != 0) {
                    const std::uint16_t commit_entry = commit_slots[c] >> 1;
                    for (std::uint32_t lane = 0; lane < kRenameWidth; ++lane) {
                        if (snaps[lane].valid && (write_slots[lane] >> 1) == commit_entry) {
                            std::fprintf(stderr, "Assertion failed: diff RAT state is committed and written in the same cycle\n");
                            xs_assert_v2("DiffRatStateBuffer.cpp", 4043);
                            break;
                        }
                    }
                }
            }
            for (std::uint32_t older = 0; older < kCommitWidth; ++older) {
                if (!commits[older].valid) continue;
                for (std::uint32_t younger = older + 1; younger < kCommitWidth; ++younger) {
                    if (commits[younger].valid &&
                        commits[older].flag == commits[younger].flag &&
                        commits[older].value == commits[younger].value) {
                        std::fprintf(stderr, "Assertion failed: two commit lanes clear the same diff RAT entry\n");
                        xs_assert_v2("DiffRatStateBuffer.cpp", 4254);
                    }
                }
            }
        }

        // Capture synchronous read BEFORE this cycle's snapshot writes.
        if (read_request_valid && read_slot < kStorageEntries) {
            current_rat_ = slots_[read_slot];
        }

        // Apply 8-lane rename cascade and snapshot writes only if at least one snapshotEnd is valid.
        if (any_snap_mask != 0) {
            RatBytes lane_rat = base_rat;
            for (std::uint32_t lane = 0; lane < kRenameWidth; ++lane) {
                const auto raw = static_cast<std::uint32_t>(
                    (update_words[lane >> 1] >> ((lane & 1u) * 32u)) & 0xFFFFFFFFu);
                const RenameUpdateReq req = decode_update(raw);
                if (req.valid) {
                    if (req.rf_wen && req.ldest < kIntEntries) {
                        lane_rat[req.ldest] = req.pdest;
                    }
                    if (req.fp_wen && req.ldest < kFpEntries) {
                        lane_rat[kIntEntries + req.ldest] = req.pdest;
                    }
                    if (req.vec_wen && req.ldest < kVecEntries) {
                        lane_rat[kIntEntries + kFpEntries + req.ldest] = req.pdest;
                    }
                    if (req.vl_wen) {
                        lane_rat[kIntEntries + kFpEntries + kVecEntries] = req.pdest_vl;
                    }
                }
                if (snaps[lane].valid) {
                    const std::uint16_t ws = write_slots[lane];
                    if (ws < kStorageEntries) {
                        slots_[ws] = lane_rat;
                    }
                    set_slot_valid(ws);
                }
            }
        }

        // Commit clears come after snapshot writes in Chisel last-connect order.
        if (any_commit_mask != 0) {
            for (std::uint32_t c = 0; c < kCommitWidth; ++c) {
                if (commits[c].valid) {
                    clear_entry_valid(commit_slots[c] & ~1u);
                }
            }
        }

        out_rat = current_rat_;
    }

private:
    std::array<std::uint64_t, kValidWords> valid_words_{};
    RatBytes current_rat_{};
    std::array<RatBytes, kStorageEntries> slots_{};
};

DiffRatModel* resolve_instance(std::uint64_t handle) {
    if (handle != 0) {
        return reinterpret_cast<DiffRatModel*>(static_cast<std::uintptr_t>(handle));
    }
    static std::mutex mutex;
    static std::vector<std::unique_ptr<DiffRatModel>> pool;
    std::lock_guard<std::mutex> lock(mutex);
    pool.push_back(std::make_unique<DiffRatModel>());
    return pool.back().get();
}

} // namespace

#ifdef XS_DIFF_RAT_STANDARD_DPI
extern "C" void xs_diff_rat_step(unsigned long long model,
                                 unsigned long long ctrl_and_read,
                                 const svBitVecVal* base_rat,
                                 unsigned long long updates01,
                                 unsigned long long updates23,
                                 unsigned long long updates45,
                                 unsigned long long updates67,
                                 unsigned long long snaps03,
                                 unsigned long long snaps47,
                                 unsigned long long commits03,
                                 unsigned long long commits47,
                                 unsigned long long* next_model,
                                 svBitVecVal* next_rat) {
    DiffRatModel* inst = resolve_instance(model);
    RatBytes in_bytes{};
    std::memcpy(in_bytes.data(), base_rat, kTotalBytes);
    RatBytes out_bytes{};
    inst->step(ctrl_and_read, in_bytes, updates01, updates23, updates45, updates67,
               snaps03, snaps47, commits03, commits47, out_bytes);
    next_rat[kStateWords32 - 1] = 0;
    std::memcpy(next_rat, out_bytes.data(), kTotalBytes);
    *next_model = static_cast<unsigned long long>(reinterpret_cast<std::uintptr_t>(inst));
}
#else
extern "C" void xs_diff_rat_step(std::uint64_t model,
                                 std::uint64_t ctrl_and_read,
                                 const std::array<std::uint64_t, kStateWords64>& base_rat,
                                 std::uint64_t updates01,
                                 std::uint64_t updates23,
                                 std::uint64_t updates45,
                                 std::uint64_t updates67,
                                 std::uint64_t snaps03,
                                 std::uint64_t snaps47,
                                 std::uint64_t commits03,
                                 std::uint64_t commits47,
                                 std::uint64_t* next_model,
                                 std::array<std::uint64_t, kStateWords64>* next_rat) {
    DiffRatModel* inst = resolve_instance(model);
    RatBytes in_bytes{};
    std::memcpy(in_bytes.data(), base_rat.data(), kTotalBytes);
    RatBytes out_bytes{};
    inst->step(ctrl_and_read, in_bytes, updates01, updates23, updates45, updates67,
               snaps03, snaps47, commits03, commits47, out_bytes);
    (*next_rat)[kStateWords64 - 1] = 0;
    std::memcpy(next_rat->data(), out_bytes.data(), kTotalBytes);
    *next_model = static_cast<std::uint64_t>(reinterpret_cast<std::uintptr_t>(inst));
}
#endif
