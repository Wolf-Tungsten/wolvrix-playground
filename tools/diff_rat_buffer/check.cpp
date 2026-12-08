#include "VCheck.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <random>
#include <string_view>

namespace {

std::uint64_t g_rtl_asserts = 0;
std::uint64_t g_cpp_asserts = 0;
std::uint64_t g_cur_cyc = 0;
const char* g_cur_phase = "init";
bool g_expect_assert = false;

} // namespace

extern "C" void xs_assert_v2(const char* filename, long long line) {
    const std::string_view fn(filename ? filename : "");
    if (fn.find("DiffRatStateBuffer.cpp") != std::string_view::npos) {
        ++g_cpp_asserts;
    } else {
        ++g_rtl_asserts;
    }
    if (!g_expect_assert) {
        std::fprintf(stderr, "UNEXPECTED xs_assert_v2 at %s:%lld (cyc=%llu phase=%s)\n",
                     filename, line, static_cast<unsigned long long>(g_cur_cyc), g_cur_phase);
        std::exit(2);
    }
}

namespace {

struct EntryState {
    bool allocated = false;
    bool former_valid = false;
    bool latter_valid = false;
    bool gen_flag = false;
};

std::uint16_t encode_ptr(bool valid, bool flag, bool is_former, std::uint8_t value) {
    return static_cast<std::uint16_t>(
        (valid ? 1u : 0u) |
        ((flag ? 1u : 0u) << 1) |
        ((is_former ? 1u : 0u) << 2) |
        (std::uint16_t(value) << 3));
}

void check_outputs(VCheck& dut, const char* phase, std::uint64_t cycle) {
    g_cur_cyc = cycle;
    g_cur_phase = phase;
    dut.eval();
    if (dut.mismatch || g_rtl_asserts != g_cpp_asserts) {
        std::fprintf(stderr, "MISMATCH at cycle=%llu phase=%s mismatch=%u rtl_asserts=%llu cpp_asserts=%llu\n",
                     static_cast<unsigned long long>(cycle), phase,
                     unsigned(dut.mismatch),
                     static_cast<unsigned long long>(g_rtl_asserts),
                     static_cast<unsigned long long>(g_cpp_asserts));
        for (int w = 0; w < 25; ++w) {
            if (dut.rtl_out.m_storage[w] != dut.cpp_out.m_storage[w]) {
                std::fprintf(stderr, "  word[%d]: rtl=0x%08x cpp=0x%08x\n",
                             w, dut.rtl_out.m_storage[w], dut.cpp_out.m_storage[w]);
            }
        }
        std::exit(1);
    }
}

void clear_inputs(VCheck& dut, std::mt19937_64& rng) {
    for (auto& w : dut.base_rat.m_storage) w = static_cast<std::uint32_t>(rng());
    dut.base_rat.m_storage[24] &= 0xFFu;
    for (auto& w : dut.rename_updates.m_storage) w = 0;
    for (auto& w : dut.snapshot_ends.m_storage) w = 0;
    dut.commit_read = encode_ptr(false, rng() & 1, rng() & 1, static_cast<std::uint8_t>(rng() & 0xFFu));
    for (int k = 0; k < 8; ++k) {
        const auto raw = encode_ptr(false, rng() & 1, rng() & 1, static_cast<std::uint8_t>(rng() & 0xFFu));
        const int word = k / 2;
        const int shift = (k % 2) * 16;
        dut.commit_vec.m_storage[word] = (dut.commit_vec.m_storage[word] & ~(0xFFFFu << shift)) | (std::uint32_t(raw) << shift);
    }
    for (int k = 0; k < 8; ++k) {
        const auto raw = encode_ptr(false, rng() & 1, rng() & 1, static_cast<std::uint8_t>(rng() & 0xFFu));
        const int word = k / 2;
        const int shift = (k % 2) * 16;
        dut.snapshot_ends.m_storage[word] = (dut.snapshot_ends.m_storage[word] & ~(0xFFFFu << shift)) | (std::uint32_t(raw) << shift);
    }
}

} // namespace

int main(int argc, char** argv) {
    const std::uint64_t total_cycles = (argc > 1) ? std::strtoull(argv[1], nullptr, 10) : 200000ULL;
    VCheck dut;
    std::mt19937_64 rng(0xD1FF5A7E20261202ULL);

    // Phase 0: Power-on pre-reset check (both clock=0 and one posedge clock before first reset!)
    dut.clock = 0;
    dut.reset = 0;
    clear_inputs(dut, rng);
    check_outputs(dut, "poweron_low", 0);
    dut.clock = 1;
    check_outputs(dut, "poweron_posedge_no_reset", 0);
    dut.clock = 0;
    check_outputs(dut, "poweron_negedge_no_reset", 0);

    // Phase 1: Initial synchronous reset
    dut.reset = 1;
    check_outputs(dut, "init_async_reset_rise", 1);
    for (int r = 0; r < 3; ++r) {
        dut.clock = 1;
        check_outputs(dut, "init_sync_reset_high", 1 + r);
        dut.clock = 0;
        check_outputs(dut, "init_sync_reset_low", 1 + r);
    }
    dut.reset = 0;
    check_outputs(dut, "init_reset_deassert", 4);

    // ROB circular queue model (160 entries, flag toggles on wrap) to generate dense legal traffic.
    std::array<EntryState, 160> rob{};
    std::uint32_t enq_idx = 0;
    bool enq_flag = false;
    std::uint32_t deq_idx = 0;
    bool deq_flag = false;
    std::uint32_t inflight = 0;

    auto reset_rob = [&]() {
        for (auto& e : rob) e = EntryState{};
        enq_idx = 0;
        enq_flag = false;
        deq_idx = 0;
        deq_flag = false;
        inflight = 0;
    };
    reset_rob();

    std::uint64_t total_snaps = 0;
    std::uint64_t total_reads = 0;
    std::uint64_t total_commits = 0;
    std::uint64_t async_resets = 0;
    std::uint64_t sync_resets = 0;

    for (std::uint64_t cyc = 0; cyc < total_cycles; ++cyc) {
        clear_inputs(dut, rng);

        // Inject periodic async reset pulses (between clocks!) and sync resets!
        if (cyc > 0 && (cyc % 25000 == 12500)) {
            // Asynchronous reset pulse while clock == 0!
            dut.reset = 1;
            check_outputs(dut, "mid_async_reset_assert", cyc);
            dut.reset = 0;
            check_outputs(dut, "mid_async_reset_deassert", cyc);
            reset_rob();
            ++async_resets;
        } else if (cyc > 0 && (cyc % 25000 == 0)) {
            // Synchronous reset across posedge clock!
            dut.reset = 1;
            check_outputs(dut, "mid_sync_reset_setup", cyc);
            dut.clock = 1;
            check_outputs(dut, "mid_sync_reset_posedge", cyc);
            dut.clock = 0;
            dut.reset = 0;
            check_outputs(dut, "mid_sync_reset_negedge", cyc);
            reset_rob();
            ++sync_resets;
            continue;
        }

        // Randomize all 8 rename update lanes (including multi-Wen, ldest >= 32, vlWen, invalid lanes with garbage bits).
        for (int k = 0; k < 8; ++k) {
            const bool valid = (rng() % 4) != 0;
            const bool rf_wen = (rng() % 2) != 0;
            const bool fp_wen = (rng() % 3) == 0;
            const bool vec_wen = (rng() % 3) == 0;
            const bool vl_wen = (rng() % 5) == 0;
            // Bias ldest toward 0..31 (75%) and 32..63 (25%) to test out-of-range ldest filtering!
            const std::uint8_t ldest = ((rng() & 3u) == 0)
                ? static_cast<std::uint8_t>(32u + (rng() & 31u))
                : static_cast<std::uint8_t>(rng() & 31u);
            const std::uint8_t pdest = static_cast<std::uint8_t>(rng() & 0xFFu);
            const std::uint8_t pdest_vl = static_cast<std::uint8_t>(rng() & 0x1Fu);
            const std::uint32_t packed =
                (valid ? 1u : 0u) |
                ((rf_wen ? 1u : 0u) << 1) |
                ((fp_wen ? 1u : 0u) << 2) |
                ((vec_wen ? 1u : 0u) << 3) |
                ((vl_wen ? 1u : 0u) << 4) |
                (std::uint32_t(ldest) << 5) |
                (std::uint32_t(pdest) << 11) |
                (std::uint32_t(pdest_vl) << 19);
            dut.rename_updates.m_storage[k] = packed;
        }

        // Commit 0..8 oldest ROB entries FIRST in our tracker so newly allocated entries this cycle won't collide with them.
        const std::uint32_t max_retire = std::min<std::uint32_t>(inflight, static_cast<std::uint32_t>(rng() % 9));
        std::uint16_t chosen_read_ptr = encode_ptr(false, rng() & 1, rng() & 1, static_cast<std::uint8_t>(rng() & 0xFFu));
        bool has_read = false;

        // Randomly shuffle which commit lanes carry the retired entries (testing sparse valid commit lanes too!).
        std::array<int, 8> commit_lane_perm{0, 1, 2, 3, 4, 5, 6, 7};
        std::shuffle(commit_lane_perm.begin(), commit_lane_perm.end(), rng);

        for (std::uint32_t c = 0; c < max_retire; ++c) {
            const std::uint32_t idx = deq_idx;
            const bool flag = deq_flag;
            const auto& entry = rob[idx];
            // Pick a valid segment (former, latter, or randomly one if both valid) for commitSlot.
            bool pick_former = entry.former_valid;
            if (entry.former_valid && entry.latter_valid) {
                pick_former = (rng() & 1u) != 0;
            } else if (!entry.former_valid) {
                pick_former = false;
            }
            const auto ptr = encode_ptr(true, flag, pick_former, static_cast<std::uint8_t>(idx));
            const int lane = commit_lane_perm[c];
            const int word = lane / 2;
            const int shift = (lane % 2) * 16;
            dut.commit_vec.m_storage[word] =
                (dut.commit_vec.m_storage[word] & ~(0xFFFFu << shift)) | (std::uint32_t(ptr) << shift);
            ++total_commits;

            // Often set commitRobIdx to the youngest retiring entry (or any valid slot among retiring/inflight entries!).
            if (c + 1 == max_retire && (rng() % 5) != 0) {
                bool read_former = pick_former;
                if (entry.former_valid && entry.latter_valid && (rng() & 1u)) {
                    read_former = !pick_former;
                }
                chosen_read_ptr = encode_ptr(true, flag, read_former, static_cast<std::uint8_t>(idx));
                has_read = true;
            }

            rob[idx] = EntryState{};
            if (++deq_idx == 160) {
                deq_idx = 0;
                deq_flag = !deq_flag;
            }
            --inflight;
        }

        // Also test reading an in-flight (not yet retiring) valid slot on some cycles!
        if (!has_read && inflight > 0 && (rng() % 3) == 0) {
            const std::uint32_t offset = static_cast<std::uint32_t>(rng() % inflight);
            std::uint32_t idx = deq_idx + offset;
            bool flag = deq_flag;
            if (idx >= 160) {
                idx -= 160;
                flag = !flag;
            }
            const auto& entry = rob[idx];
            bool read_former = entry.former_valid;
            if (entry.former_valid && entry.latter_valid && (rng() & 1u)) {
                read_former = false;
            } else if (!entry.former_valid) {
                read_former = false;
            }
            chosen_read_ptr = encode_ptr(true, flag, read_former, static_cast<std::uint8_t>(idx));
            has_read = true;
        }
        dut.commit_read = chosen_read_ptr;
        if (has_read) ++total_reads;

        // Allocate 0..8 new snapshot slots on non-retiring free ROB entries (including 2-segment former+latter in same cycle!).
        const std::uint32_t free_entries = 160u - inflight - max_retire;
        const std::uint32_t want_alloc = std::min<std::uint32_t>(free_entries, static_cast<std::uint32_t>(rng() % 6));
        std::array<int, 8> snap_lane_perm{0, 1, 2, 3, 4, 5, 6, 7};
        std::shuffle(snap_lane_perm.begin(), snap_lane_perm.end(), rng);
        std::uint32_t used_snap_lanes = 0;

        for (std::uint32_t a = 0; a < want_alloc && used_snap_lanes < 8; ++a) {
            const std::uint32_t idx = enq_idx;
            const bool flag = enq_flag;
            const unsigned mode = static_cast<unsigned>(rng() % 4);
            // mode 0,1: former only; mode 2: latter only; mode 3: both former and latter (if 2 lanes left)!
            const bool write_both = (mode == 3 && used_snap_lanes + 2 <= 8);
            const bool write_former = (mode != 2);
            const bool write_latter = (mode == 2) || write_both;

            if (write_former) {
                const int lane = snap_lane_perm[used_snap_lanes++];
                const auto ptr = encode_ptr(true, flag, true, static_cast<std::uint8_t>(idx));
                dut.snapshot_ends.m_storage[lane / 2] =
                    (dut.snapshot_ends.m_storage[lane / 2] & ~(0xFFFFu << ((lane % 2) * 16))) |
                    (std::uint32_t(ptr) << ((lane % 2) * 16));
                ++total_snaps;
            }
            if (write_latter) {
                const int lane = snap_lane_perm[used_snap_lanes++];
                const auto ptr = encode_ptr(true, flag, false, static_cast<std::uint8_t>(idx));
                dut.snapshot_ends.m_storage[lane / 2] =
                    (dut.snapshot_ends.m_storage[lane / 2] & ~(0xFFFFu << ((lane % 2) * 16))) |
                    (std::uint32_t(ptr) << ((lane % 2) * 16));
                ++total_snaps;
            }

            rob[idx] = EntryState{
                .allocated = true,
                .former_valid = write_former,
                .latter_valid = write_latter,
                .gen_flag = flag,
            };
            if (++enq_idx == 160) {
                enq_idx = 0;
                enq_flag = !enq_flag;
            }
            ++inflight;
        }

        // Check combinational stability BEFORE posedge, AT posedge, and AT negedge!
        check_outputs(dut, "pre_posedge", cyc);
        dut.clock = 1;
        check_outputs(dut, "posedge", cyc);
        // Perturb combinational inputs while clock == 1 to prove zero combinational feedthrough!
        dut.base_rat.m_storage[0] ^= 0xDEADBEEFu;
        dut.rename_updates.m_storage[0] ^= 0x1FFFFu;
        check_outputs(dut, "high_perturb", cyc);
        dut.clock = 0;
        check_outputs(dut, "negedge", cyc);
    }

    // Phase 2: Directed negative checks for all 6 hardware assertions (verify both RTL and C++ fire!).
    g_expect_assert = true;
    auto run_bad_pulse = [&](const char* label, auto setup_fn) {
        dut.reset = 1;
        dut.clock = 1;
        dut.eval();
        dut.clock = 0;
        dut.reset = 0;
        clear_inputs(dut, rng);
        dut.eval();

        setup_fn();
        const auto prev_rtl = g_rtl_asserts;
        const auto prev_cpp = g_cpp_asserts;
        dut.clock = 1;
        dut.eval();
        dut.clock = 0;
        dut.eval();
        if (g_rtl_asserts <= prev_rtl || g_cpp_asserts <= prev_cpp || g_rtl_asserts != g_cpp_asserts) {
            std::fprintf(stderr, "ASSERTION PARITY FAILED on %s: rtl=%llu->%llu cpp=%llu->%llu\n",
                         label,
                         static_cast<unsigned long long>(prev_rtl),
                         static_cast<unsigned long long>(g_rtl_asserts),
                         static_cast<unsigned long long>(prev_cpp),
                         static_cast<unsigned long long>(g_cpp_asserts));
            std::exit(3);
        }
    };

    // 1) Duplicate snapshot write slots
    run_bad_pulse("dup_write_slot", [&]() {
        const auto p = encode_ptr(true, false, true, 7);
        dut.snapshot_ends.m_storage[0] = std::uint32_t(p) | (std::uint32_t(p) << 16);
    });
    // 2) Read invalid slot
    run_bad_pulse("read_invalid", [&]() {
        dut.commit_read = encode_ptr(true, false, true, 12);
    });
    // 3) Read and write same slot
    run_bad_pulse("read_write_conflict", [&]() {
        const auto p = encode_ptr(true, false, true, 19);
        dut.snapshot_ends.m_storage[0] = (dut.snapshot_ends.m_storage[0] & 0xFFFF0000u) | p;
        dut.commit_read = p;
    });
    // 4) Commit clears invalid slot
    run_bad_pulse("commit_invalid", [&]() {
        const auto p = encode_ptr(true, false, false, 33);
        dut.commit_vec.m_storage[0] = (dut.commit_vec.m_storage[0] & 0xFFFF0000u) | p;
    });
    // 5) Commit and write same entry (even opposite former/latter!)
    run_bad_pulse("commit_write_conflict", [&]() {
        // First write former of entry 42
        const auto p_former = encode_ptr(true, false, true, 42);
        dut.snapshot_ends.m_storage[0] = (dut.snapshot_ends.m_storage[0] & 0xFFFF0000u) | p_former;
        dut.clock = 1; dut.eval(); dut.clock = 0; clear_inputs(dut, rng); dut.eval();
        // Now commit former of entry 42 while writing latter of entry 42!
        const auto p_latter = encode_ptr(true, false, false, 42);
        dut.snapshot_ends.m_storage[0] = (dut.snapshot_ends.m_storage[0] & 0xFFFF0000u) | p_latter;
        dut.commit_vec.m_storage[0] = (dut.commit_vec.m_storage[0] & 0xFFFF0000u) | p_former;
    });
    // 6) Two commit lanes clear same entry
    run_bad_pulse("dup_commit_entry", [&]() {
        const auto p0 = encode_ptr(true, true, true, 55);
        const auto p1 = encode_ptr(true, true, false, 55);
        dut.snapshot_ends.m_storage[0] = std::uint32_t(p0) | (std::uint32_t(p1) << 16);
        dut.clock = 1; dut.eval(); dut.clock = 0; clear_inputs(dut, rng); dut.eval();
        dut.commit_vec.m_storage[0] = std::uint32_t(p0) | (std::uint32_t(p1) << 16);
    });

    std::printf("PASS DiffRatStateBuffer lockstep: cycles=%llu snaps=%llu reads=%llu commits=%llu async_resets=%llu sync_resets=%llu neg_asserts=%llu\n",
                static_cast<unsigned long long>(total_cycles),
                static_cast<unsigned long long>(total_snaps),
                static_cast<unsigned long long>(total_reads),
                static_cast<unsigned long long>(total_commits),
                static_cast<unsigned long long>(async_resets),
                static_cast<unsigned long long>(sync_resets),
                static_cast<unsigned long long>(g_cpp_asserts));
    return 0;
}
