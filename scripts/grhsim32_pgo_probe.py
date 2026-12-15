#!/usr/bin/env python3
"""Deterministic, zero-RTL-symbol Stage-1 package activity probe for GrhSIM32 PGO."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess

PGO_LAYOUT_MAGIC = b"GRHSIM_PGOL_1\0\0\0"
PGO_PROFILE_MAGIC = b"GRHSIM_PGOP_V1\0\0"
PGO_PROFILE_MAGIC_V2 = b"GRHSIM_PGOP_V2\0\0"
PGO_PROFILE_MAGIC_V3 = b"GRHSIM_PGOP_V3\0\0"
PGO_RAW_MAGIC = b"GRHSIM_PGORAW_1\0"
PGO_RAW_MAGIC_V2 = b"GRHSIM_PGORAW_2\0"
PGO_RAW_MAGIC_V3 = b"GRHSIM_PGORAW_3\0"
MAX_PGO_BUCKETS = 32
BUCKET_RATE_Q14_SCALE = 16384
MAPPED_OP_STRUCT = struct.Struct("<QIIBBHI")   # 24 bytes: matches postcut_pgo::MappedOpSample
MAPPED_VAL_STRUCT = struct.Struct("<QII")      # 16 bytes: matches postcut_pgo::MappedValSliceSample
MAPPED_DPI_STRUCT = struct.Struct("<QIBBHd")   # 24 bytes: matches postcut_pgo::MappedDpiSample


def fnv1a64(text: str) -> int:
    h = 0xCBF29CE484222325
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


_PART_TIMING_LOG_RE = re.compile(
    r"\[WOLVI\]\[part-timing\]\s+part=part_(\d+)\s+steps=(\d+)\s+total=([0-9.]+)\s+ms\s+"
    r"avg=[0-9.]+\s+us\s+input_apply=([0-9.]+)\s+us\s+eval=([0-9.]+)\s+us\s+update_push=([0-9.]+)\s+us"
)


def parse_pgo_layout_bin(layout_path: Path) -> dict:
    """Parse one native wolvrix GRHSIM_PGOL_1 binary PGO layout file."""
    data = layout_path.read_bytes()
    if len(data) < 48 or data[:16] != PGO_LAYOUT_MAGIC:
        raise ValueError(f"invalid GRHSIM_PGOL_1 magic in {layout_path}")
    off = 16
    (
        part_index,
        num_compute_bits,
        num_commit_guards,
        num_dpi_sites,
        num_hooked_files,
        num_bit_entries,
        num_guard_entries,
        num_dpi_entries,
    ) = struct.unpack_from("<8I", data, off)
    off += 32

    hooked_files: list[str] = []
    for _ in range(num_hooked_files):
        (flen,) = struct.unpack_from("<I", data, off)
        off += 4
        hooked_files.append(data[off:off + flen].decode("utf-8"))
        off += flen

    bit_to_ops: dict[int, list[int]] = {}
    bit_to_op_stmts: dict[int, list[int]] = {}
    bit_to_val_slices: dict[int, list[int]] = {}
    for _ in range(num_bit_entries):
        bit_idx, n_ops, n_vals = struct.unpack_from("<III", data, off)
        off += 12
        if n_ops > 0:
            ops: list[int] = []
            stmts: list[int] = []
            for _ in range(n_ops):
                op_hash, stmt_q4 = struct.unpack_from("<QI", data, off)
                off += 12
                ops.append(op_hash)
                stmts.append(stmt_q4)
            bit_to_ops[bit_idx] = ops
            bit_to_op_stmts[bit_idx] = stmts
        if n_vals > 0:
            vals = list(struct.unpack_from(f"<{n_vals}Q", data, off))
            off += 8 * n_vals
            bit_to_val_slices[bit_idx] = vals

    guard_to_ops: list[list[int]] = []
    for _ in range(num_guard_entries):
        (n_ops,) = struct.unpack_from("<I", data, off)
        off += 4
        if n_ops > 0:
            guard_to_ops.append(list(struct.unpack_from(f"<{n_ops}Q", data, off)))
            off += 8 * n_ops
        else:
            guard_to_ops.append([])

    dpi_sites: list[int] = []
    if num_dpi_entries > 0:
        dpi_sites = list(struct.unpack_from(f"<{num_dpi_entries}Q", data, off))
        off += 8 * num_dpi_entries

    if off != len(data):
        raise ValueError(f"trailing bytes in {layout_path}: {off} != {len(data)}")

    return {
        "part": int(part_index),
        "num_compute_bits": int(num_compute_bits),
        "num_commit_guards": int(num_commit_guards),
        "num_dpi_sites": int(num_dpi_sites),
        "bit_to_ops": bit_to_ops,
        "bit_to_op_stmts": bit_to_op_stmts,
        "bit_to_val_slices": bit_to_val_slices,
        "guard_to_ops": guard_to_ops,
        "guard_to_op_stmts": [],
        "dpi_sites": dpi_sites,
        "hooked_files": hooked_files,
    }


def load_native_pgo_layout(package_dir: Path) -> dict:
    """Load native wolvrix-emitted PGO layout manifest and per-partition GRHSIM_PGOL_1 binaries."""
    manifest_path = package_dir / "pgo_layout_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"missing native PGO layout manifest: {manifest_path} "
            "(re-emit Stage-1 with --emit-pgo-probe-hooks / WOLVRIX_GRHSIM_EMIT_PGO_HOOKS=1)"
        )
    raw = json.loads(manifest_path.read_text())
    if raw.get("schema_version") != 1 or raw.get("format") != "GRHSIM_PGOL_1":
        raise ValueError(f"unsupported PGO layout manifest in {manifest_path}: {raw.get('format')}")
    num_parts = int(raw["num_parts"])
    parts_meta_entries = raw.get("parts", [])
    if num_parts < 1 or len(parts_meta_entries) != num_parts:
        raise ValueError(f"invalid part count in {manifest_path}: num_parts={num_parts}, entries={len(parts_meta_entries)}")
    common_cpp = str(raw["common_cpp"])
    if not (package_dir / common_cpp).is_file():
        raise FileNotFoundError(f"missing common wrapper source referenced by manifest: {package_dir / common_cpp}")

    part_metas: list[dict] = []
    for entry in parts_meta_entries:
        layout_path = package_dir / entry["layout_file"]
        if not layout_path.is_file():
            raise FileNotFoundError(f"missing native PGO layout file: {layout_path}")
        pm = parse_pgo_layout_bin(layout_path)
        expected_part = int(entry["part"])
        if pm["part"] != expected_part:
            raise ValueError(f"part index mismatch in {layout_path}: {pm['part']} != {expected_part}")
        for fname in pm["hooked_files"]:
            if not (package_dir / fname).is_file():
                raise FileNotFoundError(f"missing hooked source file {fname} in {package_dir}")
        part_metas.append(pm)
    part_metas.sort(key=lambda m: m["part"])
    if [pm["part"] for pm in part_metas] != list(range(num_parts)):
        raise ValueError(f"non-contiguous part indices in {manifest_path}")

    return {
        "top_module": str(raw.get("top_module", "SimTop")),
        "num_parts": num_parts,
        "common_cpp": common_cpp,
        "parts": part_metas,
    }


def _compute_rademacher_projections(part_metas: list[dict]) -> dict[int, tuple[list[int], list[int], list[int], list[int]]]:
    """Compute Stage-1-partition-invariant Rademacher SimHash weights per supernode bit and commit guard."""
    op_copies: dict[int, int] = {}
    for pm in part_metas:
        for op_hashes in pm["bit_to_ops"].values():
            for h in op_hashes:
                op_copies[h] = op_copies.get(h, 0) + 1
        for op_hashes in pm["guard_to_ops"]:
            for h in op_hashes:
                op_copies[h] = op_copies.get(h, 0) + 1

    proj_by_part: dict[int, tuple[list[int], list[int], list[int], list[int]]] = {}
    for pm in part_metas:
        nb = pm["num_compute_bits"]
        ng = pm["num_commit_guards"]
        bp0 = [0] * nb
        bp1 = [0] * nb
        gp0 = [0] * ng
        gp1 = [0] * ng
        bit_to_op_stmts = pm.get("bit_to_op_stmts", {})
        for bit_key, op_hashes in pm["bit_to_ops"].items():
            b_idx = int(bit_key)
            if not (0 <= b_idx < nb):
                continue
            stmts_arr = bit_to_op_stmts.get(bit_key) or bit_to_op_stmts.get(str(bit_key)) or ()
            w0_sum = 0
            w1_sum = 0
            for pos, h in enumerate(op_hashes):
                sq = int(stmts_arr[pos]) if pos < len(stmts_arr) and int(stmts_arr[pos]) > 0 else 48
                w = max(1, int(round(float(sq) / float(max(1, op_copies.get(h, 1))))))
                w0_sum += w if ((h >> 61) & 1) else -w
                w1_sum += w if ((h >> 62) & 1) else -w
            bp0[b_idx] = w0_sum
            bp1[b_idx] = w1_sum
        for g_idx, op_hashes in enumerate(pm["guard_to_ops"]):
            if not (0 <= g_idx < ng) or not op_hashes:
                continue
            w0_sum = 0
            w1_sum = 0
            for h in op_hashes:
                w = max(1, int(round(24.0 / float(max(1, op_copies.get(h, 1))))))
                w0_sum += w if ((h >> 61) & 1) else -w
                w1_sum += w if ((h >> 62) & 1) else -w
            gp0[g_idx] = w0_sum
            gp1[g_idx] = w1_sum
        proj_by_part[pm["part"]] = (bp0, bp1, gp0, gp1)
    return proj_by_part


def _format_int_initializer(vals: list[int]) -> str:
    return ",".join(str(v) for v in vals)


def _generate_probe_state_sources(
    part_metas: list[dict],
    num_parts: int = 32,
    num_buckets: int = 1,
) -> tuple[str, str]:
    if not (1 <= num_buckets <= MAX_PGO_BUCKETS):
        raise ValueError(f"num_buckets must be in [1, {MAX_PGO_BUCKETS}], got {num_buckets}")
    use_buckets = num_buckets >= 2

    hdr = [
        "#pragma once",
        "#include <atomic>",
        "#include <chrono>",
        "#include <cstddef>",
        "#include <cstdint>",
        "",
        "#ifndef unlikely",
        "#define unlikely(x) __builtin_expect(!!(x), 0)",
        "#endif",
        "#ifndef likely",
        "#define likely(x) __builtin_expect(!!(x), 1)",
        "#endif",
        "",
        "namespace grhsim_pgo_probe {",
        "extern std::atomic<bool> g_sampling_active;",
        "bool on_step_entry(bool in_reset, bool is_posedge) noexcept;",
        "void dump_raw_counts(const double* eval_ms, const double* in_ms, const double* upd_ms) noexcept;",
        "void record_dpi(unsigned part, std::uint32_t dpi_idx, std::uint64_t ticks) noexcept;",
        "",
        "inline std::uint64_t read_tsc_now() noexcept {",
        "#if defined(__x86_64__) || defined(_M_X64)",
        "  return __builtin_ia32_rdtsc();",
        "#else",
        "  return static_cast<std::uint64_t>(",
        "      std::chrono::duration_cast<std::chrono::nanoseconds>(",
        "          std::chrono::steady_clock::now().time_since_epoch()).count());",
        "#endif",
        "}",
        "",
        "struct ScopedDpiTimer {",
        "  unsigned part_;",
        "  std::uint32_t idx_;",
        "  std::uint64_t t0_;",
        "  bool active_;",
        "  ScopedDpiTimer(unsigned part, std::uint32_t idx) noexcept",
        "      : part_(part), idx_(idx), t0_(0), active_(unlikely(g_sampling_active.load(std::memory_order_relaxed))) {",
        "    if (active_) { t0_ = read_tsc_now(); }",
        "  }",
        "  ~ScopedDpiTimer() noexcept {",
        "    if (active_) {",
        "      const std::uint64_t t1 = read_tsc_now();",
        "      record_dpi(part_, idx_, (t1 >= t0_) ? (t1 - t0_) : 0u);",
        "    }",
        "  }",
        "};",
        "",
    ]

    if not use_buckets:
        hdr += [
            f"extern std::uint32_t* const g_compute_table[{num_parts}];",
            f"extern std::uint32_t* const g_commit_table[{num_parts}];",
            "",
            "inline void record_byte(unsigned part, std::size_t word_idx, std::uint8_t byte_bits) noexcept {",
            "  std::uint32_t* const table = g_compute_table[part];",
            "  const std::size_t base_bit = word_idx << 3;",
            "  unsigned bits = static_cast<unsigned>(byte_bits);",
            "  while (bits != 0u) {",
            "    const unsigned b = static_cast<unsigned>(__builtin_ctz(bits));",
            "    ++table[base_bit + b];",
            "    bits &= (bits - 1u);",
            "  }",
            "}",
            "",
            "inline void record_commit(unsigned part, std::uint32_t guard_idx) noexcept {",
            "  ++g_commit_table[part][guard_idx];",
            "}",
            "} // namespace grhsim_pgo_probe",
            "",
        ]
    else:
        hdr += [
            "struct alignas(64) PartCycleBuf {",
            "  std::uint64_t seq;",
            "  std::uint32_t n_bits;",
            "  std::uint32_t cap_bits;",
            "  std::uint32_t n_guards;",
            "  std::uint32_t cap_guards;",
            "  std::uint32_t n_dpi;",
            "  std::uint32_t cap_dpi;",
            "  std::int64_t proj0;",
            "  std::int64_t proj1;",
            "  std::uint32_t* bits;",
            "  std::uint32_t* guards;",
            "  std::uint32_t* dpi_idx;",
            "  std::uint64_t* dpi_ticks;",
            "  const std::int32_t* bit_proj0;",
            "  const std::int32_t* bit_proj1;",
            "  const std::int32_t* guard_proj0;",
            "  const std::int32_t* guard_proj1;",
            "};",
            "extern std::uint64_t g_flush_seq;",
            f"extern PartCycleBuf g_part_buf[{num_parts}];",
            "void flush_part_buf(unsigned part) noexcept;",
            "",
            "inline void record_byte(unsigned part, std::size_t word_idx, std::uint8_t byte_bits) noexcept {",
            "  PartCycleBuf& buf = g_part_buf[part];",
            "  if (unlikely(buf.seq != g_flush_seq)) { flush_part_buf(part); }",
            "  const std::uint32_t base_bit = static_cast<std::uint32_t>(word_idx << 3);",
            "  unsigned bits = static_cast<unsigned>(byte_bits);",
            "  while (bits != 0u) {",
            "    const unsigned b = static_cast<unsigned>(__builtin_ctz(bits));",
            "    const std::uint32_t bit_idx = base_bit + b;",
            "    if (likely(buf.n_bits < buf.cap_bits)) {",
            "      buf.bits[buf.n_bits++] = bit_idx;",
            "    }",
            "    buf.proj0 += buf.bit_proj0[bit_idx];",
            "    buf.proj1 += buf.bit_proj1[bit_idx];",
            "    bits &= (bits - 1u);",
            "  }",
            "}",
            "",
            "inline void record_commit(unsigned part, std::uint32_t guard_idx) noexcept {",
            "  PartCycleBuf& buf = g_part_buf[part];",
            "  if (unlikely(buf.seq != g_flush_seq)) { flush_part_buf(part); }",
            "  if (likely(buf.n_guards < buf.cap_guards)) {",
            "    buf.guards[buf.n_guards++] = guard_idx;",
            "  }",
            "  buf.proj0 += buf.guard_proj0[guard_idx];",
            "  buf.proj1 += buf.guard_proj1[guard_idx];",
            "}",
            "} // namespace grhsim_pgo_probe",
            "",
        ]

    cpp = [
        '#include "grhsim_pgo_probe_state.hpp"',
        "#include <algorithm>",
        "#include <cstdio>",
        "#include <cstdlib>",
        "#include <cstring>",
        "",
        "namespace grhsim_pgo_probe {",
        "std::atomic<bool> g_sampling_active{false};",
        "",
    ]

    if not use_buckets:
        for pm in part_metas:
            p = pm["part"]
            nd = pm.get("num_dpi_sites", 1)
            cpp.append(f"alignas(64) static std::uint32_t g_compute_fires_{p}[{pm['num_compute_bits']}]{{}};")
            cpp.append(f"alignas(64) static std::uint32_t g_commit_fires_{p}[{pm['num_commit_guards']}]{{}};")
            cpp.append(f"alignas(64) static std::uint32_t g_dpi_calls_{p}[{nd}]{{}};")
            cpp.append(f"alignas(64) static std::uint64_t g_dpi_ticks_{p}[{nd}]{{}};")
        cpp.append(f"std::uint32_t* const g_compute_table[{num_parts}] = {{" +
                   ", ".join(f"g_compute_fires_{pm['part']}" for pm in part_metas) + "};")
        cpp.append(f"std::uint32_t* const g_commit_table[{num_parts}] = {{" +
                   ", ".join(f"g_commit_fires_{pm['part']}" for pm in part_metas) + "};")
        cpp.append(f"static std::uint32_t* const g_dpi_calls_table[{num_parts}] = {{" +
                   ", ".join(f"g_dpi_calls_{pm['part']}" for pm in part_metas) + "};")
        cpp.append(f"static std::uint64_t* const g_dpi_ticks_table[{num_parts}] = {{" +
                   ", ".join(f"g_dpi_ticks_{pm['part']}" for pm in part_metas) + "};")
        cpp += [
            "",
            "void record_dpi(unsigned part, std::uint32_t dpi_idx, std::uint64_t ticks) noexcept {",
            "  ++g_dpi_calls_table[part][dpi_idx];",
            "  g_dpi_ticks_table[part][dpi_idx] += ticks;",
            "}",
        ]
    else:
        proj_by_part = _compute_rademacher_projections(part_metas)
        cpp.append(f"static constexpr unsigned kNumBuckets = {num_buckets}u;")
        if num_buckets >= 8 and (num_buckets % 4) == 0:
            r_regimes = 4
        elif num_buckets >= 4 and (num_buckets % 2) == 0:
            r_regimes = 2
        else:
            r_regimes = 1
        e_epochs = num_buckets // r_regimes
        cpp.append(f"static constexpr unsigned kNumRegimes = {r_regimes}u;")
        cpp.append(f"static constexpr unsigned kNumEpochs = {e_epochs}u;")
        cpp.append(f"static std::uint64_t g_bucket_cycles[{num_buckets}]{{}};")
        cpp.append("std::uint64_t g_flush_seq = 0;")
        cpp.append("static unsigned g_flush_bucket = 0;")
        for pm in part_metas:
            p = pm["part"]
            nb = pm["num_compute_bits"]
            ng = pm["num_commit_guards"]
            nd = pm.get("num_dpi_sites", 1)
            cap_b = 8 * nb + 64
            cap_g = 4 * ng + 32
            cap_d = 4 * nd + 32
            bp0, bp1, gp0, gp1 = proj_by_part[p]
            cpp.append(f"alignas(64) static std::uint32_t g_compute_fires_{p}[{num_buckets} * {nb}]{{}};")
            cpp.append(f"alignas(64) static std::uint32_t g_commit_fires_{p}[{num_buckets} * {ng}]{{}};")
            cpp.append(f"alignas(64) static std::uint32_t g_dpi_calls_{p}[{num_buckets} * {nd}]{{}};")
            cpp.append(f"alignas(64) static std::uint64_t g_dpi_ticks_{p}[{num_buckets} * {nd}]{{}};")
            cpp.append(f"alignas(64) static std::uint32_t g_buf_bits_{p}[{cap_b}]{{}};")
            cpp.append(f"alignas(64) static std::uint32_t g_buf_guards_{p}[{cap_g}]{{}};")
            cpp.append(f"alignas(64) static std::uint32_t g_buf_dpi_idx_{p}[{cap_d}]{{}};")
            cpp.append(f"alignas(64) static std::uint64_t g_buf_dpi_ticks_{p}[{cap_d}]{{}};")
            cpp.append(f"static const std::int32_t k_bit_proj0_{p}[{nb}] = {{{_format_int_initializer(bp0)}}};")
            cpp.append(f"static const std::int32_t k_bit_proj1_{p}[{nb}] = {{{_format_int_initializer(bp1)}}};")
            cpp.append(f"static const std::int32_t k_guard_proj0_{p}[{ng}] = {{{_format_int_initializer(gp0)}}};")
            cpp.append(f"static const std::int32_t k_guard_proj1_{p}[{ng}] = {{{_format_int_initializer(gp1)}}};")

        cpp.append(f"PartCycleBuf g_part_buf[{num_parts}] = {{")
        for pm in part_metas:
            p = pm["part"]
            nb = pm["num_compute_bits"]
            ng = pm["num_commit_guards"]
            nd = pm.get("num_dpi_sites", 1)
            cap_b = 8 * nb + 64
            cap_g = 4 * ng + 32
            cap_d = 4 * nd + 32
            cpp.append(
                f"  {{0u, 0u, {cap_b}u, 0u, {cap_g}u, 0u, {cap_d}u, 0, 0, "
                f"g_buf_bits_{p}, g_buf_guards_{p}, g_buf_dpi_idx_{p}, g_buf_dpi_ticks_{p}, "
                f"k_bit_proj0_{p}, k_bit_proj1_{p}, k_guard_proj0_{p}, k_guard_proj1_{p}}},"
            )
        cpp.append("};")
        cpp.append(f"static constexpr std::uint32_t k_part_nb[{num_parts}] = {{" +
                   ", ".join(f"{pm['num_compute_bits']}u" for pm in part_metas) + "};")
        cpp.append(f"static constexpr std::uint32_t k_part_ng[{num_parts}] = {{" +
                   ", ".join(f"{pm['num_commit_guards']}u" for pm in part_metas) + "};")
        cpp.append(f"static constexpr std::uint32_t k_part_nd[{num_parts}] = {{" +
                   ", ".join(f"{pm.get('num_dpi_sites', 1)}u" for pm in part_metas) + "};")
        cpp.append(f"static std::uint32_t* const g_compute_table[{num_parts}] = {{" +
                   ", ".join(f"g_compute_fires_{pm['part']}" for pm in part_metas) + "};")
        cpp.append(f"static std::uint32_t* const g_commit_table[{num_parts}] = {{" +
                   ", ".join(f"g_commit_fires_{pm['part']}" for pm in part_metas) + "};")
        cpp.append(f"static std::uint32_t* const g_dpi_calls_table[{num_parts}] = {{" +
                   ", ".join(f"g_dpi_calls_{pm['part']}" for pm in part_metas) + "};")
        cpp.append(f"static std::uint64_t* const g_dpi_ticks_table[{num_parts}] = {{" +
                   ", ".join(f"g_dpi_ticks_{pm['part']}" for pm in part_metas) + "};")
        cpp += [
            "",
            "void flush_part_buf(unsigned part) noexcept {",
            "  PartCycleBuf& buf = g_part_buf[part];",
            "  const std::size_t b = static_cast<std::size_t>(g_flush_bucket);",
            "  std::uint32_t* const dst_comp = g_compute_table[part] + b * k_part_nb[part];",
            "  for (std::uint32_t i = 0; i < buf.n_bits; ++i) {",
            "    ++dst_comp[buf.bits[i]];",
            "  }",
            "  std::uint32_t* const dst_comm = g_commit_table[part] + b * k_part_ng[part];",
            "  for (std::uint32_t i = 0; i < buf.n_guards; ++i) {",
            "    ++dst_comm[buf.guards[i]];",
            "  }",
            "  std::uint32_t* const dst_dc = g_dpi_calls_table[part] + b * k_part_nd[part];",
            "  std::uint64_t* const dst_dt = g_dpi_ticks_table[part] + b * k_part_nd[part];",
            "  for (std::uint32_t i = 0; i < buf.n_dpi; ++i) {",
            "    const std::uint32_t idx = buf.dpi_idx[i];",
            "    ++dst_dc[idx];",
            "    dst_dt[idx] += buf.dpi_ticks[i];",
            "  }",
            "  buf.n_bits = 0;",
            "  buf.n_guards = 0;",
            "  buf.n_dpi = 0;",
            "  buf.proj0 = 0;",
            "  buf.proj1 = 0;",
            "  buf.seq = g_flush_seq;",
            "}",
            "",
            "void record_dpi(unsigned part, std::uint32_t dpi_idx, std::uint64_t ticks) noexcept {",
            "  PartCycleBuf& buf = g_part_buf[part];",
            "  if (unlikely(buf.seq != g_flush_seq)) { flush_part_buf(part); }",
            "  if (likely(buf.n_dpi < buf.cap_dpi)) {",
            "    const std::uint32_t pos = buf.n_dpi++;",
            "    buf.dpi_idx[pos] = dpi_idx;",
            "    buf.dpi_ticks[pos] = ticks;",
            "  }",
            "}",
        ]

    cpp += [
        "",
        "namespace {",
        "bool g_initialized = false;",
        "bool g_enabled = false;",
        "bool g_dumped = false;",
        "std::uint64_t g_warmup_cycles = 16000;",
        "std::uint64_t g_max_sample_cycles = 4000;",
        "std::uint64_t g_post_reset_cycles = 0;",
        "std::uint64_t g_sampled_cycles = 0;",
        "std::uint64_t g_win_t0_ns = 0;",
        "std::uint64_t g_win_t1_ns = 0;",
        "std::uint64_t g_win_tsc0 = 0;",
        "std::uint64_t g_win_tsc1 = 0;",
        "bool g_win_started = false;",
        "bool g_win_ended = false;",
        "const char* g_out_path = nullptr;",
    ]
    if use_buckets:
        cpp += [
            "bool g_has_pending_sample_cycle = false;",
            "std::uint64_t g_cur_sample_idx = 0;",
            "unsigned g_cur_epoch = ~0u;",
            "std::uint64_t g_epoch_cnt = 0;",
            "__int128 g_epoch_sum0 = 0;",
            "__int128 g_epoch_sum1 = 0;",
            "",
            "void reset_bucket_state() noexcept {",
            "  g_has_pending_sample_cycle = false;",
            "  g_cur_sample_idx = 0;",
            "  g_cur_epoch = ~0u;",
            "  g_epoch_cnt = 0;",
            "  g_epoch_sum0 = 0;",
            "  g_epoch_sum1 = 0;",
            "  g_flush_seq = 0;",
            "  g_flush_bucket = 0;",
            "  std::memset(g_bucket_cycles, 0, sizeof(g_bucket_cycles));",
            f"  for (unsigned p = 0; p < {num_parts}u; ++p) {{",
            "    std::memset(g_compute_table[p], 0, sizeof(std::uint32_t) * kNumBuckets * k_part_nb[p]);",
            "    std::memset(g_commit_table[p], 0, sizeof(std::uint32_t) * kNumBuckets * k_part_ng[p]);",
            "    std::memset(g_dpi_calls_table[p], 0, sizeof(std::uint32_t) * kNumBuckets * k_part_nd[p]);",
            "    std::memset(g_dpi_ticks_table[p], 0, sizeof(std::uint64_t) * kNumBuckets * k_part_nd[p]);",
            "    g_part_buf[p].seq = 0;",
            "    g_part_buf[p].n_bits = 0;",
            "    g_part_buf[p].n_guards = 0;",
            "    g_part_buf[p].n_dpi = 0;",
            "    g_part_buf[p].proj0 = 0;",
            "    g_part_buf[p].proj1 = 0;",
            "  }",
            "}",
            "",
            "void finalize_pending_sample_cycle() noexcept {",
            "  if (!g_has_pending_sample_cycle) return;",
            "  std::int64_t P0 = 0;",
            "  std::int64_t P1 = 0;",
            f"  for (unsigned p = 0; p < {num_parts}u; ++p) {{",
            "    if (unlikely(g_part_buf[p].seq != g_flush_seq)) {",
            "      flush_part_buf(p);",
            "    }",
            "    P0 += g_part_buf[p].proj0;",
            "    P1 += g_part_buf[p].proj1;",
            "  }",
            "  unsigned e = 0u;",
            "  if (g_max_sample_cycles > 0u) {",
            "    e = static_cast<unsigned>(std::min<std::uint64_t>(",
            "        kNumEpochs - 1u, (g_cur_sample_idx * kNumEpochs) / g_max_sample_cycles));",
            "  } else {",
            "    e = static_cast<unsigned>((g_cur_sample_idx / 4096u) % kNumEpochs);",
            "  }",
            "  if (e != g_cur_epoch) {",
            "    g_cur_epoch = e;",
            "    g_epoch_cnt = 0;",
            "    g_epoch_sum0 = 0;",
            "    g_epoch_sum1 = 0;",
            "  }",
            "  unsigned r = 0u;",
            "  if constexpr (kNumRegimes >= 2u) {",
            "    const unsigned b0 = (g_epoch_cnt == 0u)",
            "        ? (P0 >= 0 ? 1u : 0u)",
            "        : ((static_cast<__int128>(P0) * static_cast<__int128>(g_epoch_cnt) >= g_epoch_sum0) ? 1u : 0u);",
            "    if constexpr (kNumRegimes == 4u) {",
            "      const unsigned b1 = (g_epoch_cnt == 0u)",
            "          ? (P1 >= 0 ? 1u : 0u)",
            "          : ((static_cast<__int128>(P1) * static_cast<__int128>(g_epoch_cnt) >= g_epoch_sum1) ? 1u : 0u);",
            "      r = (b1 << 1) | b0;",
            "    } else {",
            "      r = b0;",
            "    }",
            "    ++g_epoch_cnt;",
            "    g_epoch_sum0 += static_cast<__int128>(P0);",
            "    g_epoch_sum1 += static_cast<__int128>(P1);",
            "  }",
            "  const unsigned b = e * kNumRegimes + r;",
            "  ++g_bucket_cycles[b];",
            "  g_flush_bucket = b;",
            "  ++g_flush_seq;",
            "  g_has_pending_sample_cycle = false;",
            "}",
        ]

    cpp += [
        "",
        "std::uint64_t steady_now_ns() noexcept {",
        "  return static_cast<std::uint64_t>(",
        "      std::chrono::duration_cast<std::chrono::nanoseconds>(",
        "          std::chrono::steady_clock::now().time_since_epoch()).count());",
        "}",
        "",
        "void ensure_init() noexcept {",
        "  if (g_initialized) return;",
        "  g_initialized = true;",
        "  g_out_path = std::getenv(\"WOLVRIX_PGO_RAW_OUT\");",
        "  g_enabled = (g_out_path != nullptr && g_out_path[0] != '\\0');",
        "  if (const char* w = std::getenv(\"WOLVRIX_PGO_WARMUP_CYCLES\"); w && *w)",
        "    g_warmup_cycles = std::strtoull(w, nullptr, 10);",
        "  if (const char* s = std::getenv(\"WOLVRIX_PGO_SAMPLE_CYCLES\"); s && *s)",
        "    g_max_sample_cycles = std::strtoull(s, nullptr, 10);",
        "}",
        "} // namespace",
        "",
        "bool on_step_entry(bool in_reset, bool is_posedge) noexcept {",
        "  ensure_init();",
        "  if (!g_enabled) { g_sampling_active.store(false, std::memory_order_relaxed); return false; }",
        "  if (in_reset) {",
        "    g_post_reset_cycles = 0;",
        "    g_sampled_cycles = 0;",
        "    g_sampling_active.store(false, std::memory_order_relaxed);",
        "    g_win_started = false;",
        "    g_win_ended = false;",
    ]
    if use_buckets:
        cpp.append("    reset_bucket_state();")
    cpp += [
        "    return false;",
        "  }",
        "  if (!is_posedge) return false;",
    ]
    if use_buckets:
        cpp.append("  finalize_pending_sample_cycle();")
    cpp += [
        "  ++g_post_reset_cycles;",
        "  const bool start_window = (g_post_reset_cycles == g_warmup_cycles + 1u);",
        "  if (start_window) {",
        "    g_win_t0_ns = steady_now_ns();",
        "    g_win_tsc0 = read_tsc_now();",
        "    g_win_started = true;",
        "    g_win_ended = false;",
        "  }",
        "  if (g_post_reset_cycles > g_warmup_cycles &&",
        "      (g_max_sample_cycles == 0u || g_sampled_cycles < g_max_sample_cycles)) {",
        "    g_sampling_active.store(true, std::memory_order_relaxed);",
    ]
    if use_buckets:
        cpp += [
            "    g_cur_sample_idx = g_sampled_cycles;",
            "    g_has_pending_sample_cycle = true;",
        ]
    cpp += [
        "    ++g_sampled_cycles;",
        "  } else {",
        "    if (g_sampling_active.load(std::memory_order_relaxed) && g_win_started && !g_win_ended) {",
        "      g_win_t1_ns = steady_now_ns();",
        "      g_win_tsc1 = read_tsc_now();",
        "      g_win_ended = true;",
        "    }",
        "    g_sampling_active.store(false, std::memory_order_relaxed);",
        "  }",
        "  return start_window;",
        "}",
        "",
        "void dump_raw_counts(const double* eval_ms, const double* in_ms, const double* upd_ms) noexcept {",
        "  ensure_init();",
        "  if (!g_enabled || g_dumped || g_out_path == nullptr) return;",
        "  g_dumped = true;",
    ]
    if use_buckets:
        cpp += [
            "  finalize_pending_sample_cycle();",
            f"  for (unsigned p = 0; p < {num_parts}u; ++p) {{",
            "    if (g_part_buf[p].seq != g_flush_seq) {",
            "      flush_part_buf(p);",
            "    }",
            "  }",
        ]
    cpp += [
        "  if (g_win_started && !g_win_ended) {",
        "    g_win_t1_ns = steady_now_ns();",
        "    g_win_tsc1 = read_tsc_now();",
        "    g_win_ended = true;",
        "  }",
        "  double tsc_per_ms = 1.0e6;",
        "#if defined(__x86_64__) || defined(_M_X64)",
        "  if (g_win_ended && g_win_t1_ns > g_win_t0_ns + 1000u && g_win_tsc1 > g_win_tsc0) {",
        "    tsc_per_ms = static_cast<double>(g_win_tsc1 - g_win_tsc0) /",
        "                 (static_cast<double>(g_win_t1_ns - g_win_t0_ns) / 1.0e6);",
        "  }",
        "#endif",
        "  std::FILE* fp = std::fopen(g_out_path, \"wb\");",
        "  if (!fp) {",
        "    std::fprintf(stderr, \"[PGO_PROBE] failed to open %s\\n\", g_out_path);",
        "    std::abort();",
        "  }",
    ]
    if not use_buckets:
        cpp.append("  const char magic[16] = {'G','R','H','S','I','M','_','P','G','O','R','A','W','_','2','\\0'};")
    else:
        cpp.append("  const char magic[16] = {'G','R','H','S','I','M','_','P','G','O','R','A','W','_','3','\\0'};")
    cpp += [
        "  std::fwrite(magic, 1, 16, fp);",
        "  std::fwrite(&g_warmup_cycles, sizeof(std::uint64_t), 1, fp);",
        "  std::fwrite(&g_sampled_cycles, sizeof(std::uint64_t), 1, fp);",
        f"  std::fwrite(eval_ms, sizeof(double), {num_parts}, fp);",
        f"  std::fwrite(in_ms, sizeof(double), {num_parts}, fp);",
        f"  std::fwrite(upd_ms, sizeof(double), {num_parts}, fp);",
        "  std::fwrite(&tsc_per_ms, sizeof(double), 1, fp);",
    ]
    if use_buckets:
        cpp += [
            "  const std::uint32_t nbuck = kNumBuckets;",
            "  std::fwrite(&nbuck, sizeof(nbuck), 1, fp);",
            "  std::fwrite(g_bucket_cycles, sizeof(std::uint64_t), kNumBuckets, fp);",
        ]
    for pm in part_metas:
        p = pm["part"]
        nb = pm["num_compute_bits"]
        ng = pm["num_commit_guards"]
        nd = pm.get("num_dpi_sites", 1)
        mult = f"{num_buckets}u * " if use_buckets else ""
        cpp.append(f"  {{ const std::uint32_t nb = {nb}u, ng = {ng}u, nd = {nd}u;")
        cpp.append("    std::fwrite(&nb, sizeof(nb), 1, fp);")
        cpp.append(f"    std::fwrite(g_compute_fires_{p}, sizeof(std::uint32_t), {mult}nb, fp);")
        cpp.append("    std::fwrite(&ng, sizeof(ng), 1, fp);")
        cpp.append(f"    std::fwrite(g_commit_fires_{p}, sizeof(std::uint32_t), {mult}ng, fp);")
        cpp.append("    std::fwrite(&nd, sizeof(nd), 1, fp);")
        cpp.append(f"    std::fwrite(g_dpi_calls_{p}, sizeof(std::uint32_t), {mult}nd, fp);")
        cpp.append(f"    std::fwrite(g_dpi_ticks_{p}, sizeof(std::uint64_t), {mult}nd, fp); }}")

    cpp += [
        "  std::fclose(fp);",
        "  std::fprintf(stderr, \"[PGO_PROBE] wrote raw profile %s warmup=%llu sampled=%llu buckets=%u\\n\",",
        "               g_out_path,",
        "               static_cast<unsigned long long>(g_warmup_cycles),",
        "               static_cast<unsigned long long>(g_sampled_cycles),",
        f"               {num_buckets}u);",
        "}",
        "} // namespace grhsim_pgo_probe\n",
    ]
    return "\n".join(hdr), "\n".join(cpp)


def _compile_probe_objects(
    source_stage: Path,
    probe_stage: Path,
    *,
    cxx: str,
    objcopy: str,
    align_object_fn,
    env: dict[str, str],
    jobs: int = 32,
    num_parts: int | None = None,
    num_buckets: int = 1,
) -> tuple[dict, list[Path]]:
    """Compile independent probe sources before the clean archive is available."""
    if probe_stage.exists():
        shutil.rmtree(probe_stage)
    pkg_src = source_stage / "package"
    layout = load_native_pgo_layout(pkg_src)
    actual_num_parts = layout["num_parts"]
    if num_parts is not None and num_parts != actual_num_parts:
        raise ValueError(f"PGO layout num_parts mismatch: expected {num_parts}, got {actual_num_parts}")
    num_parts = actual_num_parts
    part_metas = layout["parts"]
    top_module = layout["top_module"]

    pkg_dst = probe_stage / "package"
    state_dir = probe_stage / "probe_state"
    obj_work = probe_stage / "objects"
    pkg_dst.mkdir(parents=True)
    state_dir.mkdir(parents=True)
    obj_work.mkdir(parents=True)

    archive_name = f"libgrhsim_{top_module}.a"
    # The links are independent. Resolve the directory once rather than
    # walking every parent of every translation unit on network storage.
    source = pkg_src.resolve()

    def link_entry(entry):
        path = source / entry.name
        (pkg_dst / entry.name).symlink_to(path.resolve() if entry.is_symlink() else path)

    with os.scandir(source) as entries, ThreadPoolExecutor(max_workers=max(1, min(jobs, 32))) as pool:
        list(pool.map(link_entry, (entry for entry in entries if entry.name != archive_name and not entry.name.startswith(".grhsim-"))))
    if (source_stage / "assignment.txt").is_file():
        shutil.copyfile(source_stage / "assignment.txt", probe_stage / "assignment.txt")

    hdr_text, state_cpp_text = _generate_probe_state_sources(part_metas, num_parts, num_buckets=num_buckets)
    (state_dir / "grhsim_pgo_probe_state.hpp").write_text(hdr_text)
    state_cpp_path = state_dir / "grhsim_pgo_probe_state.cpp"
    state_cpp_path.write_text(state_cpp_text)

    to_compile: list[tuple[str, Path]] = [
        ("grhsim_pgo_probe_state.o", state_cpp_path),
        (Path(layout["common_cpp"]).with_suffix(".o").name, pkg_src / layout["common_cpp"]),
    ]
    seen_sources = {layout["common_cpp"]}
    for pm in part_metas:
        for fname in pm["hooked_files"]:
            if fname in seen_sources:
                continue
            seen_sources.add(fname)
            to_compile.append((Path(fname).with_suffix(".o").name, pkg_src / fname))

    # Compile only the hooked TUs directly from stage1/package with -O1 -DWOLVRIX_PGO_PROBE:
    # zero C++ source copying or regex rewriting; architectural event counts are optimization-independent,
    # external CModel static libs stay at -O3, and clean partition eval_ms comes from the -O3 Stage-1 emu.
    probe_flags = [
        "-std=c++20",
        "-O1",
        "-march=native",
        "-pthread",
        "-DWOLVRIX_PGO_PROBE",
        "-I",
        str(state_dir),
        "-I",
        str(pkg_dst),
    ]

    def _compile_one(item: tuple[str, Path]) -> Path:
        obj_name, cpp_path = item
        obj_path = obj_work / obj_name
        res = subprocess.run(
            [cxx, *probe_flags, "-c", str(cpp_path), "-o", str(obj_path)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        if res.returncode != 0:
            (obj_path.with_suffix(".log")).write_bytes(res.stdout)
            raise RuntimeError(f"PGO probe compile failed on {cpp_path.name}: {res.stdout.decode(errors='replace')[:800]}")
        align_object_fn(obj_path, objcopy)
        return obj_path

    with ThreadPoolExecutor(max_workers=min(jobs, 64, len(to_compile))) as pool:
        compiled_objs = list(pool.map(_compile_one, to_compile))

    return layout, compiled_objs


def build_pgo_probe_stage(
    source_stage: Path,
    probe_stage: Path,
    *,
    cxx: str,
    ar: str,
    objcopy: str,
    align_object_fn,
    harness_fn,
    env: dict[str, str],
    jobs: int = 32,
    num_parts: int | None = None,
    num_buckets: int = 1,
    compile_clean=None,
) -> dict:
    """Create a fast overlay probe stage using native wolvrix #ifdef WOLVRIX_PGO_PROBE hooks and GRHSIM_PGOL_1."""
    def objects(workers):
        return _compile_probe_objects(
            source_stage, probe_stage, cxx=cxx, objcopy=objcopy,
            align_object_fn=align_object_fn, env=env, jobs=workers,
            num_parts=num_parts, num_buckets=num_buckets)

    if compile_clean is not None and jobs >= 2:
        # Only the archive step consumes the clean build. Divide the existing
        # job budget, join both compiles, and leave probe execution serial.
        workers = max(1, min(64, jobs // 4))
        with ThreadPoolExecutor(max_workers=1) as pool:
            overlay = pool.submit(objects, workers)
            compile_clean(jobs - workers)
            layout, compiled_objs = overlay.result()
    else:
        if compile_clean is not None:
            compile_clean(jobs)
        layout, compiled_objs = objects(jobs)

    num_parts = layout["num_parts"]
    part_metas = layout["parts"]
    archive_name = f"libgrhsim_{layout['top_module']}.a"
    pkg_src, pkg_dst = source_stage / "package", probe_stage / "package"
    # Replace shadowed original archive members (even when content-addressed objcache hash filenames are used)
    # by deleting any member in src_archive that defines a strong global symbol (T/D/B) defined in compiled_objs.
    dst_archive = (pkg_dst / archive_name).resolve()
    src_archive = (pkg_src / archive_name).resolve()
    nm_bin = shutil.which("llvm-nm") or shutil.which("nm") or "nm"
    ov_nm = subprocess.run(
        [nm_bin, "--defined-only", "-g", *[str(o.resolve()) for o in compiled_objs]],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=True,
    )
    ov_strong_syms = set()
    for ln in ov_nm.stdout.splitlines():
        parts = ln.split()
        if len(parts) >= 3 and parts[1] in ("T", "D", "B"):
            ov_strong_syms.add(parts[2])

    ar_nm = subprocess.run(
        [nm_bin, "--defined-only", "-g", str(src_archive)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=True,
    )
    dead_members = set()
    cur_mem = None
    for ln in ar_nm.stdout.splitlines():
        if ln.endswith(":"):
            cur_mem = ln[:-1].rsplit("/", 1)[-1]
        else:
            parts = ln.split()
            if len(parts) >= 3 and parts[1] in ("T", "D", "B") and parts[2] in ov_strong_syms and cur_mem:
                dead_members.add(cur_mem)

    mri_lines = [f"CREATE {dst_archive}", f"ADDLIB {src_archive}"]
    mri_lines.extend(f"DELETE {m}" for m in sorted(dead_members))
    mri_lines.extend(f"ADDMOD {o.resolve()}" for o in compiled_objs)
    mri_lines.extend(["SAVE", "END\n"])
    res_ar = subprocess.run(
        [ar, "-M"],
        input="\n".join(mri_lines).encode("utf-8"),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if res_ar.returncode != 0:
        raise RuntimeError(f"ar -M prepend archive failed: {res_ar.stdout.decode(errors='replace')}")
    res_ranlib = subprocess.run(
        [ar, "s", str(dst_archive)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if res_ranlib.returncode != 0:
        raise RuntimeError(f"ar s symbol index failed: {res_ranlib.stdout.decode(errors='replace')}")

    emu_bin = harness_fn(probe_stage)
    manifest = {
        "num_parts": num_parts,
        "num_buckets": num_buckets,
        "instrumented_tu_count": len(compiled_objs),
        "parts": [
            {
                "part": pm["part"],
                "num_compute_bits": pm["num_compute_bits"],
                "num_commit_guards": pm["num_commit_guards"],
                "num_dpi_sites": pm.get("num_dpi_sites", 1),
                "bit_to_ops": pm["bit_to_ops"],
                "bit_to_op_stmts": pm.get("bit_to_op_stmts", {}),
                "bit_to_val_slices": pm["bit_to_val_slices"],
                "guard_to_ops": pm["guard_to_ops"],
                "guard_to_op_stmts": pm.get("guard_to_op_stmts", []),
                "dpi_sites": pm.get("dpi_sites", []),
            }
            for pm in part_metas
        ],
    }
    (probe_stage / "pgo_manifest.json").write_text(json.dumps(manifest))
    return {"emu": emu_bin, "manifest": manifest}


def parse_part_timing_from_jsonl_or_log(
    timing_path: Path | None,
    log_path: Path | None,
    num_parts: int = 32,
) -> tuple[list[float], list[float], list[float]] | None:
    """Extract per-partition (eval_ms, input_apply_ms, update_push_ms) from a clean Stage-1 run."""
    eval_ms = [0.0] * num_parts
    in_ms = [0.0] * num_parts
    upd_ms = [0.0] * num_parts
    seen = set()
    if timing_path is not None and timing_path.is_file():
        for ln in timing_path.read_text().splitlines():
            if not ln.strip():
                continue
            obj = json.loads(ln)
            if obj.get("record_type") == "part_timing":
                p_idx = int(str(obj["part_name"]).split("_")[-1])
                if 0 <= p_idx < num_parts:
                    steps = int(obj["steps"])
                    in_ms[p_idx] = float(obj["input_apply_avg_us"]) * steps / 1000.0
                    eval_ms[p_idx] = float(obj["eval_avg_us"]) * steps / 1000.0
                    upd_ms[p_idx] = float(obj["update_push_avg_us"]) * steps / 1000.0
                    seen.add(p_idx)
    if len(seen) < num_parts and log_path is not None and log_path.is_file():
        for m in _PART_TIMING_LOG_RE.finditer(log_path.read_text()):
            p_idx = int(m.group(1))
            if 0 <= p_idx < num_parts:
                steps = int(m.group(2))
                in_ms[p_idx] = float(m.group(4)) * steps / 1000.0
                eval_ms[p_idx] = float(m.group(5)) * steps / 1000.0
                upd_ms[p_idx] = float(m.group(6)) * steps / 1000.0
                seen.add(p_idx)
    if len(seen) != num_parts:
        return None
    return eval_ms, in_ms, upd_ms


def subtract_part_timings(
    t_end: tuple[list[float], list[float], list[float]],
    t_start: tuple[list[float], list[float], list[float]],
) -> tuple[list[float], list[float], list[float]]:
    """Compute steady-state window delta T(warmup+sample) - T(warmup) per partition."""
    return tuple(
        [max(0.0, e - s) for e, s in zip(end_arr, start_arr)]
        for end_arr, start_arr in zip(t_end, t_start)
    )


def _parse_raw_counts_dump(
    raw_path: Path,
    manifest: dict,
    *,
    clean_part_timings: tuple[list[float], list[float], list[float]] | None = None,
    label: str | None = None,
) -> dict:
    """Parse one raw probe counter dump and join it with the symbol-hash manifest."""
    data = raw_path.read_bytes()
    off = 0
    raw_magic = data[:16]
    if raw_magic == PGO_RAW_MAGIC:
        raw_ver = 1
    elif raw_magic == PGO_RAW_MAGIC_V2:
        raw_ver = 2
    elif raw_magic == PGO_RAW_MAGIC_V3:
        raw_ver = 3
    else:
        raise ValueError(f"invalid raw PGO dump magic in {raw_path}")
    raw_v2 = raw_ver >= 2
    off += 16
    warmup_cycles, sampled_cycles = struct.unpack_from("<QQ", data, off)
    off += 16
    if sampled_cycles == 0:
        raise ValueError("PGO probe recorded 0 sampled cycles (increase total cycles above reset + warmup)")

    num_parts = int(manifest["num_parts"])
    if num_parts < 1:
        raise ValueError(f"invalid num_parts in manifest: {num_parts}")
    probe_eval_ms = list(struct.unpack_from(f"<{num_parts}d", data, off)); off += 8 * num_parts
    probe_in_ms = list(struct.unpack_from(f"<{num_parts}d", data, off)); off += 8 * num_parts
    probe_upd_ms = list(struct.unpack_from(f"<{num_parts}d", data, off)); off += 8 * num_parts
    tsc_per_ms = 1.0e6
    if raw_v2:
        (tsc_per_ms,) = struct.unpack_from("<d", data, off); off += 8
        if tsc_per_ms <= 0.0:
            tsc_per_ms = 1.0e6

    num_buckets = 1
    bucket_cycles = [sampled_cycles]
    if raw_ver == 3:
        (num_buckets,) = struct.unpack_from("<I", data, off); off += 4
        if not (1 <= num_buckets <= MAX_PGO_BUCKETS):
            raise ValueError(f"invalid bucket count {num_buckets} in {raw_path}")
        bucket_cycles = list(struct.unpack_from(f"<{num_buckets}Q", data, off)); off += 8 * num_buckets
        if sum(bucket_cycles) != sampled_cycles:
            raise ValueError(
                f"bucket cycle conservation mismatch in {raw_path}: {sum(bucket_cycles)} != {sampled_cycles}"
            )

    eval_ms = list(probe_eval_ms)
    in_ms = list(probe_in_ms)
    upd_ms = list(probe_upd_ms)
    has_clean_part_timing = False
    if clean_part_timings is not None:
        c_eval, c_in, c_upd = clean_part_timings
        if len(c_eval) == num_parts and sum(c_eval) > 0.0:
            eval_ms = list(c_eval)
            in_ms = list(c_in)
            upd_ms = list(c_upd)
            has_clean_part_timing = True

    # Retain each counter once. The mapping from ops to counter locations
    # is common to every workload, including scalar V1/V2 profiles.
    part_fires = {}
    val_slice_obs: dict[int, int] = {}
    # Map: opSymHash -> [sumCalls, copyCount, sumMs]
    dpi_obs: dict[int, list] = {}
    part_buckets: dict[int, dict] = {}

    for pm in manifest["parts"]:
        nb, = struct.unpack_from("<I", data, off); off += 4
        if nb != pm["num_compute_bits"]:
            raise ValueError(f"compute bit count mismatch for part {pm['part']}: {nb} != {pm['num_compute_bits']}")
        if raw_ver == 3:
            comp_by_b = [struct.unpack_from(f"<{nb}I", data, off + b * 4 * nb) for b in range(num_buckets)]
            off += num_buckets * 4 * nb
            comp_fires = [sum(comp_by_b[b][i] for b in range(num_buckets)) for i in range(nb)]
        else:
            comp_fires = struct.unpack_from(f"<{nb}I", data, off); off += 4 * nb
            comp_by_b = []

        ng, = struct.unpack_from("<I", data, off); off += 4
        if ng != pm["num_commit_guards"]:
            raise ValueError(f"commit guard count mismatch for part {pm['part']}: {ng} != {pm['num_commit_guards']}")
        if raw_ver == 3:
            comm_by_b = [struct.unpack_from(f"<{ng}I", data, off + b * 4 * ng) for b in range(num_buckets)]
            off += num_buckets * 4 * ng
            comm_fires = [sum(comm_by_b[b][i] for b in range(num_buckets)) for i in range(ng)]
        else:
            comm_fires = struct.unpack_from(f"<{ng}I", data, off); off += 4 * ng
            comm_by_b = []

        dpi_calls = ()
        dpi_ticks = ()
        dpi_calls_by_b = []
        dpi_ticks_by_b = []
        if raw_v2:
            nd, = struct.unpack_from("<I", data, off); off += 4
            expected_nd = pm.get("num_dpi_sites", 1)
            if nd != expected_nd:
                raise ValueError(f"DPI site count mismatch for part {pm['part']}: {nd} != {expected_nd}")
            if raw_ver == 3:
                dpi_calls_by_b = [struct.unpack_from(f"<{nd}I", data, off + b * 4 * nd) for b in range(num_buckets)]
                off += num_buckets * 4 * nd
                dpi_ticks_by_b = [struct.unpack_from(f"<{nd}Q", data, off + b * 8 * nd) for b in range(num_buckets)]
                off += num_buckets * 8 * nd
                dpi_calls = [sum(dpi_calls_by_b[b][i] for b in range(num_buckets)) for i in range(nd)]
                dpi_ticks = [sum(dpi_ticks_by_b[b][i] for b in range(num_buckets)) for i in range(nd)]
            else:
                dpi_calls = struct.unpack_from(f"<{nd}I", data, off); off += 4 * nd
                dpi_ticks = struct.unpack_from(f"<{nd}Q", data, off); off += 8 * nd

        if raw_ver == 3:
            part_buckets[pm["part"]] = {
                "comp": comp_by_b,
                "comm": comm_by_b,
                "dpi_calls": dpi_calls_by_b,
                "dpi_ticks": dpi_ticks_by_b,
            }

        part_fires[pm["part"]] = (
            [min(f, 4 * sampled_cycles) for f in comp_fires],
            [min(f, sampled_cycles) for f in comm_fires],
        )
        for bit_idx, val_hashes in pm["bit_to_val_slices"].items():
            f = min(comp_fires[int(bit_idx)], sampled_cycles)
            for vh in val_hashes:
                prev = val_slice_obs.get(vh)
                if prev is None or f < prev:
                    val_slice_obs[vh] = f

        if raw_v2:
            for dpi_idx, h in enumerate(pm.get("dpi_sites", [])):
                c = int(dpi_calls[dpi_idx])
                ms = float(dpi_ticks[dpi_idx]) / tsc_per_ms
                rec = dpi_obs.get(h)
                if rec is None:
                    dpi_obs[h] = [c, 1, ms]
                else:
                    rec[0] += c
                    rec[1] = min(255, rec[1] + 1)
                    rec[2] += ms

    if off != len(data):
        raise ValueError(f"trailing bytes in raw PGO dump: {off} != {len(data)}")

    return {
        "label": label or raw_path.stem,
        "warmup_cycles": warmup_cycles,
        "sampled_cycles": sampled_cycles,
        "raw_ver": raw_ver,
        "raw_v2": raw_v2,
        "num_buckets": num_buckets,
        "bucket_cycles": bucket_cycles,
        "part_buckets": part_buckets,
        "tsc_per_ms": tsc_per_ms,
        "has_clean_part_timing": has_clean_part_timing,
        "eval_ms": eval_ms,
        "in_ms": in_ms,
        "upd_ms": upd_ms,
        "probe_eval_ms": probe_eval_ms,
        "probe_in_ms": probe_in_ms,
        "probe_upd_ms": probe_upd_ms,
        "part_fires": part_fires,
        "val_slice_obs": val_slice_obs,
        "dpi_obs": dpi_obs,
    }


def _envelope_blend(vals: list[float], envelope_floor: float) -> float:
    if len(vals) == 1:
        return vals[0]
    mean_v = sum(vals) / len(vals)
    max_v = max(vals)
    return max(mean_v, envelope_floor * max_v)


def _mean_blend(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def _build_merged_v3_buckets(parsed: list[dict], max_buckets: int = MAX_PGO_BUCKETS) -> list[dict]:
    """Concatenate non-empty steady-state buckets across workloads, pair-merging within workloads if > max_buckets."""
    per_w: list[list[dict]] = []
    for w_idx, r in enumerate(parsed):
        wb = [
            {"w_idx": w_idx, "orig_bs": [b_idx], "cycles": int(cyc)}
            for b_idx, cyc in enumerate(r["bucket_cycles"])
            if int(cyc) > 0
        ]
        per_w.append(wb)
    if any(not wb for wb in per_w):
        return []
    total_b = sum(len(wb) for wb in per_w)
    if len(per_w) > max_buckets:
        raise ValueError(f"number of PGO workloads ({len(per_w)}) exceeds MAX_PGO_BUCKETS ({max_buckets})")
    while total_b > max_buckets:
        # Pick the workload with the most buckets (tie-break by smallest adjacent bucket pair cycle sum).
        cand_w = max(
            (w for w, wb in enumerate(per_w) if len(wb) >= 2),
            key=lambda w: (len(per_w[w]), -min(per_w[w][i]["cycles"] + per_w[w][i + 1]["cycles"]
                                               for i in range(len(per_w[w]) - 1))),
        )
        wb = per_w[cand_w]
        best_i = min(range(len(wb) - 1), key=lambda i: wb[i]["cycles"] + wb[i + 1]["cycles"])
        merged_item = {
            "w_idx": cand_w,
            "orig_bs": wb[best_i]["orig_bs"] + wb[best_i + 1]["orig_bs"],
            "cycles": wb[best_i]["cycles"] + wb[best_i + 1]["cycles"],
        }
        wb[best_i:best_i + 2] = [merged_item]
        total_b -= 1
    out: list[dict] = []
    n_workloads = len(per_w)
    for w_idx, wb in enumerate(per_w):
        w_cyc = float(sum(item["cycles"] for item in wb))
        for item in wb:
            item["weight"] = (1.0 / float(n_workloads)) * (float(item["cycles"]) / w_cyc)
            out.append(item)
    w_sum = sum(item["weight"] for item in out)
    if w_sum > 0.0:
        for item in out:
            item["weight"] /= w_sum
    return out


class _OpLocations:
    __slots__ = ("locations", "stmt_total", "stmt_count", "sn_total")

    def __init__(self):
        self.locations = []
        self.stmt_total = self.stmt_count = self.sn_total = 0


def _operation_locations(manifest):
    """Collect ordered copies once, keeping independent per-op layout costs."""
    compute, commit = {}, {}
    for pm in manifest["parts"]:
        part = pm["part"]
        bit_costs = pm.get("bit_to_op_stmts", {})
        guard_costs = pm.get("guard_to_op_stmts", [])
        for table, entries in ((compute, pm["bit_to_ops"].items()), (commit, enumerate(pm["guard_to_ops"]))):
            for index, hashes in entries:
                if not hashes:
                    continue
                loc = (part, int(index))
                if table is compute:
                    costs = bit_costs.get(index) or bit_costs.get(str(index)) or ()
                else:
                    costs = guard_costs[index] if index < len(guard_costs) else ()
                for pos, h in enumerate(hashes):
                    op = table.get(h)
                    if op is None:
                        op = table[h] = _OpLocations()
                    op.locations.append(loc)
                    op.sn_total += len(hashes)
                    cost = int(costs[pos]) if pos < len(costs) else 0
                    if cost > 0:
                        op.stmt_total += cost
                        op.stmt_count += 1
    return compute, commit


def _merge_operation_counts(manifest, parsed, scales, blend):
    # Ops in the same emitted supernode often have exactly the same set of
    # counters. Blend once per distinct set, keeping sorted hash order for
    # deterministic profile IDs and the original multiplicity of each copy.
    compute, commit = _operation_locations(manifest)
    keys = sorted(compute.keys() | commit.keys())
    op_buf = bytearray(len(keys) * MAPPED_OP_STRUCT.size)
    op_ids = []
    profiles = []
    counts = []
    by_signature = {}
    for idx, h in enumerate(keys):
        mode = int(h in commit)
        op = commit[h] if mode else compute[h]
        sig = (mode, tuple(op.locations))
        pid = by_signature.get(sig)
        if pid is None:
            pid = by_signature[sig] = len(profiles)
            profiles.append(sig)
            lows, highs, totals = [], [], []
            for run, scale in zip(parsed, scales):
                fires = run["part_fires"]
                vals = [fires[p][mode][i] for p, i in op.locations]
                lows.append(min(vals) * scale)
                highs.append(max(vals) * scale)
                total = vals[0] if len(vals) == 1 else min(0xFFFFFFFF, sum(vals))
                totals.append(total * scale)
            low = min(0xFFFFFFFF, max(0, round(blend(lows))))
            high = min(0xFFFFFFFF, max(low, round(blend(highs))))
            total = min(0xFFFFFFFF, max(low, round(blend(totals))))
            counts.append((low, high, total))
        op_ids.append(pid)
        low, high, total = counts[pid]
        copies = len(op.locations)
        stmt = min(65535, round(op.stmt_total / op.stmt_count)) if op.stmt_count else 0
        flag = 1 if mode else min(127, max(1, round(op.sn_total / copies))) << 1
        MAPPED_OP_STRUCT.pack_into(
            op_buf, idx * MAPPED_OP_STRUCT.size, h, low, high, flag, min(255, copies), stmt, total)
    return op_buf, op_ids, profiles, len(compute), len(commit)


def merge_raw_counts_to_pgo_profile(
    raw_runs: list[dict],
    manifest: dict,
    out_profile_path: Path,
    *,
    envelope_floor: float = 0.70,
) -> dict:
    """Merge 1+ raw probe dumps into GRHSIM_PGOP_V1/V2 (scalar envelope) or GRHSIM_PGOP_V3 (lossless buckets)."""
    if not raw_runs:
        raise ValueError("at least one raw PGO run is required")
    if not (0.0 < envelope_floor <= 1.0):
        raise ValueError(f"envelope_floor must be in (0.0, 1.0], got {envelope_floor}")

    parsed = [
        _parse_raw_counts_dump(
            Path(run["raw_path"]),
            manifest,
            clean_part_timings=run.get("clean_part_timings"),
            label=run.get("label"),
        )
        for run in raw_runs
    ]

    merged_buckets: list[dict] = []
    if all(r.get("raw_ver", 1) == 3 and r.get("num_buckets", 1) >= 2 for r in parsed):
        cand_buckets = _build_merged_v3_buckets(parsed, MAX_PGO_BUCKETS)
        if len(cand_buckets) >= 2:
            merged_buckets = cand_buckets
    write_v3 = len(merged_buckets) >= 2

    ref_cycles = parsed[0]["sampled_cycles"]
    warmup_cycles = parsed[0]["warmup_cycles"]
    num_parts = manifest["num_parts"]
    scales = [float(ref_cycles) / float(r["sampled_cycles"]) for r in parsed]

    # Use clean uninstrumented -O3 timings only if every workload provides them
    # so we never mix -O3 and -O1 scales inside the same blend.
    has_clean_part_timing = all(r["has_clean_part_timing"] for r in parsed)
    eval_key = "eval_ms" if has_clean_part_timing else "probe_eval_ms"
    in_key = "in_ms" if has_clean_part_timing else "probe_in_ms"
    upd_key = "upd_ms" if has_clean_part_timing else "probe_upd_ms"

    # In V3 bucketed mode, scalar fields use the unbiased equal-workload mean for Stage-1 linear ridge
    # regression, while the lossless bucket vectors directly preserve every workload & burst phase.
    scalar_blend = (lambda vals: _mean_blend(vals)) if write_v3 else (lambda vals: _envelope_blend(vals, envelope_floor))

    eval_ms = [
        scalar_blend([r[eval_key][p] * s for r, s in zip(parsed, scales)])
        for p in range(num_parts)
    ]
    in_ms = [
        scalar_blend([r[in_key][p] * s for r, s in zip(parsed, scales)])
        for p in range(num_parts)
    ]
    upd_ms = [
        scalar_blend([r[upd_key][p] * s for r, s in zip(parsed, scales)])
        for p in range(num_parts)
    ]
    probe_eval_ms = [
        scalar_blend([r["probe_eval_ms"][p] * s for r, s in zip(parsed, scales)])
        for p in range(num_parts)
    ]

    op_buf, op_prof_ids, unique_sigs, n_compute, n_commit = _merge_operation_counts(
        manifest, parsed, scales, scalar_blend)
    all_val_keys = set()
    all_dpi_keys = set()
    for r in parsed:
        all_val_keys.update(r["val_slice_obs"])
        all_dpi_keys.update(r["dpi_obs"])

    val_keys = sorted(all_val_keys)
    val_buf = bytearray(len(val_keys) * MAPPED_VAL_STRUCT.size)
    for idx, vh in enumerate(val_keys):
        vf_vals = [float(r["val_slice_obs"].get(vh, 0)) * s for r, s in zip(parsed, scales)]
        vf = min(0xFFFFFFFF, max(0, int(round(scalar_blend(vf_vals)))))
        MAPPED_VAL_STRUCT.pack_into(val_buf, idx * MAPPED_VAL_STRUCT.size, vh, vf, 0)

    dpi_keys = sorted(all_dpi_keys)
    dpi_buf = bytearray(len(dpi_keys) * MAPPED_DPI_STRUCT.size)
    merged_dpi_summary: list[tuple[float, float, str]] = []
    active_dpi_sites = 0
    total_dpi_ms = 0.0
    for idx, h in enumerate(dpi_keys):
        c_vals: list[float] = []
        ms_vals: list[float] = []
        cnt = 1
        for r, s in zip(parsed, scales):
            rec = r["dpi_obs"].get(h)
            if rec is None:
                c_vals.append(0.0)
                ms_vals.append(0.0)
            else:
                r_cnt = max(1, rec[1])
                cnt = max(cnt, r_cnt)
                c_vals.append((rec[0] / r_cnt) * s)
                ms_vals.append((rec[2] / r_cnt) * s)
        mean_c_f = scalar_blend(c_vals)
        mean_ms = scalar_blend(ms_vals)
        mean_c = min(0xFFFFFFFF, max(0, int(round(mean_c_f))))
        MAPPED_DPI_STRUCT.pack_into(dpi_buf, idx * MAPPED_DPI_STRUCT.size, h, mean_c, cnt, 0, 0, mean_ms)
        total_dpi_ms += mean_ms
        if mean_c > 0:
            active_dpi_sites += 1
            merged_dpi_summary.append((mean_ms, mean_c_f, hex(h)))

    num_rate_profiles = 0
    rate_table_buf = b""
    op_prof_idx_buf = b""
    val_prof_idx_buf = b""
    dpi_bucket_ms_buf = b""
    if write_v3:
        nb_merged = len(merged_buckets)
        val_locs: dict[int, list[tuple[int, int]]] = {}
        dpi_locs: dict[int, list[tuple[int, int]]] = {}
        part_comp_merged: dict[int, list[list[int]]] = {}
        part_comm_merged: dict[int, list[list[int]]] = {}
        for pm in manifest["parts"]:
            p = pm["part"]
            nb = pm["num_compute_bits"]
            ng = pm["num_commit_guards"]
            for bit_key, val_hashes in pm["bit_to_val_slices"].items():
                b_int = int(bit_key)
                loc = (p, b_int)
                for vh in val_hashes:
                    val_locs.setdefault(vh, []).append(loc)
            for d_idx, h in enumerate(pm.get("dpi_sites", [])):
                dpi_locs.setdefault(h, []).append((p, d_idx))

            c_mat: list[list[int]] = []
            g_mat: list[list[int]] = []
            for mb in merged_buckets:
                pb = parsed[mb["w_idx"]]["part_buckets"][p]
                obs_bs = mb["orig_bs"]
                if len(obs_bs) == 1:
                    c_mat.append(pb["comp"][obs_bs[0]])
                    g_mat.append(pb["comm"][obs_bs[0]])
                else:
                    c_mat.append([sum(pb["comp"][ob][i] for ob in obs_bs) for i in range(nb)])
                    g_mat.append([sum(pb["comm"][ob][i] for ob in obs_bs) for i in range(ng)])
            part_comp_merged[p] = c_mat
            part_comm_merged[p] = g_mat

        # Value signatures always use mode 2, disjoint from op modes 0/1.
        sig_to_id: dict[tuple, int] = {}
        val_prof_ids = [0] * len(val_keys)
        for idx, vh in enumerate(val_keys):
            sig = (2, tuple(val_locs[vh]))
            pid = sig_to_id.get(sig)
            if pid is None:
                pid = len(unique_sigs)
                sig_to_id[sig] = pid
                unique_sigs.append(sig)
            val_prof_ids[idx] = pid

        num_rate_profiles = len(unique_sigs)
        b_cycs = [mb["cycles"] for mb in merged_buckets]
        q14_scale = float(BUCKET_RATE_Q14_SCALE)
        b_inv_q14 = [q14_scale / float(c) for c in b_cycs]
        rate_flat = [0] * (num_rate_profiles * nb_merged)
        for pid, (mode, locs) in enumerate(unique_sigs):
            base = pid * nb_merged
            n_locs = len(locs)
            if mode == 0:  # compute supernode(s): rate in [0.0, 4.0] -> Q14 in [0, 65535]
                if n_locs == 1:
                    p0, i0 = locs[0]
                    p_mat = part_comp_merged[p0]
                    for b_idx in range(nb_merged):
                        cap_f = 4 * b_cycs[b_idx]
                        f = p_mat[b_idx][i0]
                        if f > cap_f:
                            f = cap_f
                        q = int(round(f * b_inv_q14[b_idx]))
                        rate_flat[base + b_idx] = 65535 if q > 65535 else (0 if q < 0 else q)
                else:
                    inv_n = 1.0 / float(n_locs)
                    for b_idx in range(nb_merged):
                        cap_f = 4 * b_cycs[b_idx]
                        s_f = 0
                        for pk, ik in locs:
                            fk = part_comp_merged[pk][b_idx][ik]
                            s_f += cap_f if fk > cap_f else fk
                        q = int(round(s_f * inv_n * b_inv_q14[b_idx]))
                        rate_flat[base + b_idx] = 65535 if q > 65535 else (0 if q < 0 else q)
            elif mode == 1:  # commit guard(s): rate in [0.0, 1.0] -> Q14 in [0, 16384]
                inv_n = 1.0 / float(n_locs)
                for b_idx in range(nb_merged):
                    cap_f = b_cycs[b_idx]
                    s_f = 0
                    for pk, ik in locs:
                        fk = part_comm_merged[pk][b_idx][ik]
                        s_f += cap_f if fk > cap_f else fk
                    q = int(round(s_f * inv_n * b_inv_q14[b_idx]))
                    rate_flat[base + b_idx] = BUCKET_RATE_Q14_SCALE if q > BUCKET_RATE_Q14_SCALE else (0 if q < 0 else q)
            else:  # repcut_in_slice value wakeup: min across copies, rate in [0.0, 1.0]
                for b_idx in range(nb_merged):
                    cap_f = b_cycs[b_idx]
                    min_f = cap_f
                    for pk, ik in locs:
                        fk = part_comp_merged[pk][b_idx][ik]
                        if fk < min_f:
                            min_f = fk
                    q = int(round(min_f * b_inv_q14[b_idx]))
                    rate_flat[base + b_idx] = BUCKET_RATE_Q14_SCALE if q > BUCKET_RATE_Q14_SCALE else (0 if q < 0 else q)

        rate_table_buf = struct.pack(f"<{len(rate_flat)}H", *rate_flat) if rate_flat else b""
        op_prof_idx_buf = struct.pack(f"<{len(op_prof_ids)}I", *op_prof_ids) if op_prof_ids else b""
        val_prof_idx_buf = struct.pack(f"<{len(val_prof_ids)}I", *val_prof_ids) if val_prof_ids else b""

        dpi_ms_flat = [0.0] * (len(dpi_keys) * nb_merged)
        for d_idx, h in enumerate(dpi_keys):
            locs = dpi_locs.get(h, ())
            n_locs = float(max(1, len(locs)))
            base = d_idx * nb_merged
            for b_idx, mb in enumerate(merged_buckets):
                w = mb["w_idx"]
                tsc_ms = parsed[w]["tsc_per_ms"]
                obs_bs = mb["orig_bs"]
                ticks_sum = 0
                for pk, dk in locs:
                    dt_by_b = parsed[w]["part_buckets"][pk]["dpi_ticks"]
                    for ob in obs_bs:
                        ticks_sum += dt_by_b[ob][dk]
                ms_mean_b = (float(ticks_sum) / tsc_ms) / n_locs
                dpi_ms_flat[base + b_idx] = ms_mean_b * (float(ref_cycles) / float(mb["cycles"]))
        dpi_bucket_ms_buf = struct.pack(f"<{len(dpi_ms_flat)}d", *dpi_ms_flat) if dpi_ms_flat else b""

    if num_parts > 32:
        raise ValueError(f"GRHSIM_PGOP profile header supports at most 32 parts, got {num_parts}")
    eval_ms_32 = list(eval_ms) + [0.0] * (32 - num_parts)
    in_ms_32 = list(in_ms) + [0.0] * (32 - num_parts)
    upd_ms_32 = list(upd_ms) + [0.0] * (32 - num_parts)
    write_v2 = write_v3 or has_clean_part_timing or bool(dpi_keys)
    out_profile_path.parent.mkdir(parents=True, exist_ok=True)
    with out_profile_path.open("wb") as out:
        out.write(PGO_PROFILE_MAGIC_V3 if write_v3 else (PGO_PROFILE_MAGIC_V2 if write_v2 else PGO_PROFILE_MAGIC))
        out.write(struct.pack("<QQ", warmup_cycles, ref_cycles))
        out.write(struct.pack("<32d", *eval_ms_32))
        out.write(struct.pack("<32d", *in_ms_32))
        out.write(struct.pack("<32d", *upd_ms_32))
        out.write(struct.pack("<Q", len(op_prof_ids)))
        out.write(op_buf)
        out.write(struct.pack("<Q", len(val_keys)))
        out.write(val_buf)
        if write_v2:
            out.write(struct.pack("<B", 1 if has_clean_part_timing else 0))
            out.write(struct.pack("<Q", len(dpi_keys)))
            out.write(dpi_buf)
        if write_v3:
            nb_merged = len(merged_buckets)
            out.write(struct.pack("<III", len(parsed), nb_merged, num_rate_profiles))
            out.write(struct.pack("<Q", nb_merged))
            out.write(struct.pack(f"<{nb_merged}B", *[mb["w_idx"] for mb in merged_buckets]))
            out.write(struct.pack("<Q", nb_merged))
            out.write(struct.pack(f"<{nb_merged}Q", *[mb["cycles"] for mb in merged_buckets]))
            out.write(struct.pack("<Q", nb_merged))
            out.write(struct.pack(f"<{nb_merged}d", *[mb["weight"] for mb in merged_buckets]))
            out.write(struct.pack("<Q", num_rate_profiles * nb_merged))
            out.write(rate_table_buf)
            out.write(struct.pack("<Q", len(op_prof_ids)))
            out.write(op_prof_idx_buf)
            out.write(struct.pack("<Q", len(val_keys)))
            out.write(val_prof_idx_buf)
            out.write(struct.pack("<Q", len(dpi_keys) * nb_merged))
            out.write(dpi_bucket_ms_buf)

    top_dpi = sorted(merged_dpi_summary, reverse=True)[:12]
    workload_summaries = [
        {
            "label": r["label"],
            "warmup_cycles": r["warmup_cycles"],
            "sampled_cycles": r["sampled_cycles"],
            "num_raw_buckets": r.get("num_buckets", 1),
            "non_empty_raw_buckets": sum(1 for c in r.get("bucket_cycles", [r["sampled_cycles"]]) if c > 0),
            "has_clean_part_timing": r["has_clean_part_timing"],
            "part_eval_ms_sum": round(sum(r[eval_key]), 4),
            "total_dpi_ms": round(sum(v[2] / max(1, v[1]) for v in r["dpi_obs"].values()), 4),
        }
        for r in parsed
    ]
    summary = {
        "profile_version": 3 if write_v3 else (2 if write_v2 else 1),
        "num_workloads": len(parsed),
        "num_buckets": len(merged_buckets) if write_v3 else 0,
        "num_rate_profiles": num_rate_profiles,
        "buckets": [
            {
                "bucket": b_idx,
                "workload_id": mb["w_idx"],
                "workload_label": parsed[mb["w_idx"]]["label"],
                "cycles": mb["cycles"],
                "weight": round(mb["weight"], 6),
                "orig_buckets": mb["orig_bs"],
            }
            for b_idx, mb in enumerate(merged_buckets)
        ] if write_v3 else [],
        "envelope_floor": envelope_floor,
        "workloads": workload_summaries,
        "warmup_cycles": warmup_cycles,
        "sampled_cycles": ref_cycles,
        "has_clean_part_timing": has_clean_part_timing,
        "tsc_per_ms": round(sum(r["tsc_per_ms"] for r in parsed) / len(parsed), 2),
        "mapped_compute_ops": n_compute,
        "mapped_commit_write_ops": n_commit,
        "mapped_total_ops": len(op_prof_ids),
        "mapped_cut_val_slices": len(val_keys),
        "mapped_dpi_sites": len(dpi_keys),
        "active_dpi_sites": active_dpi_sites,
        "total_dpi_ms": round(total_dpi_ms, 4),
        "top_dpi_sites": [
            {"op_hash": h, "calls": round(c, 1), "total_ms": round(ms, 4)}
            for ms, c, h in top_dpi
        ],
        "part_eval_ms": list(eval_ms),
        "probe_part_eval_ms": list(probe_eval_ms),
        "part_input_apply_ms": list(in_ms),
        "part_update_push_ms": list(upd_ms),
    }
    return summary


def convert_raw_counts_to_pgo_profile(
    raw_path: Path,
    manifest: dict,
    out_profile_path: Path,
    *,
    clean_part_timings: tuple[list[float], list[float], list[float]] | None = None,
) -> dict:
    """Join raw probe counter dump with IR symbol-hash manifest into GRHSIM_PGOP_V1/V2 binary profile."""
    return merge_raw_counts_to_pgo_profile(
        [{"raw_path": raw_path, "clean_part_timings": clean_part_timings}],
        manifest,
        out_profile_path,
        envelope_floor=1.0,
    )
