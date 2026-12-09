#!/usr/bin/env python3
"""Deterministic, zero-RTL-symbol Stage-1 package activity probe for GrhSIM32 PGO."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess

PGO_PROFILE_MAGIC = b"GRHSIM_PGOP_V1\0\0"
PGO_PROFILE_MAGIC_V2 = b"GRHSIM_PGOP_V2\0\0"
PGO_RAW_MAGIC = b"GRHSIM_PGORAW_1\0"
PGO_RAW_MAGIC_V2 = b"GRHSIM_PGORAW_2\0"
MAPPED_OP_STRUCT = struct.Struct("<QIIBBHI")   # 24 bytes: matches postcut_pgo::MappedOpSample
MAPPED_VAL_STRUCT = struct.Struct("<QII")      # 16 bytes: matches postcut_pgo::MappedValSliceSample
MAPPED_DPI_STRUCT = struct.Struct("<QIBBHd")   # 24 bytes: matches postcut_pgo::MappedDpiSample


def fnv1a64(text: str) -> int:
    h = 0xCBF29CE484222325
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


_WORD_HDR_RE = re.compile(
    r"activeWordFlags = static_cast<std::uint8_t>\(supernode_active_curr_\[(\d+)u\] & dispatchMask\);"
)
_SN_HDR_RE = re.compile(
    r"// Supernode (\d+): run when its activity flag is set\.\s*"
    r"if \((?:(?:unlikely|likely|GRHSIM_LIKELY|GRHSIM_UNLIKELY)\()?activeWordFlags & UINT8_C\((\d+)\)\)?\) \{"
)
_OP_COMMENT_RE = re.compile(r"// op ([^\s]+) \[([^\]]+)\]")
_SLICE_VAL_RE = re.compile(
    r"// op (repcut_in_slice_[^\s]+) \[kSliceStatic\]\s*// value ([^\s]+) ->"
)
_WRITE_OP_RE = re.compile(
    r"// op ([^\s]+) \[(k(?:Register|Memory|Latch)WritePort)\]"
)
_DPIC_OP_RE = re.compile(r"// op ([^\s]+) \[kDpicCall\]")
_PART_TIMING_LOG_RE = re.compile(
    r"\[WOLVI\]\[part-timing\]\s+part=part_(\d+)\s+steps=(\d+)\s+total=([0-9.]+)\s+ms\s+"
    r"avg=[0-9.]+\s+us\s+input_apply=([0-9.]+)\s+us\s+eval=([0-9.]+)\s+us\s+update_push=([0-9.]+)\s+us"
)


def _instrument_dpi_lines(lines: list[str], part: int, dpi_sites: list[int]) -> tuple[list[str], bool]:
    """Insert RAII ScopedDpiTimer inside every canonical `// op <sym> [kDpicCall]` `if (...) {` block."""
    out: list[str] = []
    changed = False
    pending_hash: int | None = None
    pending_budget = 0
    for ln in lines:
        out.append(ln)
        dm = _DPIC_OP_RE.search(ln)
        if dm is not None:
            op_sym = dm.group(1)
            if not op_sym.startswith("repcut_"):
                pending_hash = fnv1a64(op_sym)
                pending_budget = 4
            continue
        if pending_hash is not None:
            s_ln = ln.strip()
            if (s_ln.startswith("if (") or s_ln == "{") and s_ln.endswith("{"):
                dpi_idx = len(dpi_sites)
                dpi_sites.append(pending_hash)
                out.append(
                    f"                grhsim_pgo_probe::ScopedDpiTimer _pgo_dpi_timer_{dpi_idx}("
                    f"grhsim_pgo_probe::g_dpi_calls_{part}[{dpi_idx}u], "
                    f"grhsim_pgo_probe::g_dpi_ticks_{part}[{dpi_idx}u]);"
                )
                changed = True
                pending_hash = None
                pending_budget = 0
            else:
                pending_budget -= 1
                if pending_budget <= 0:
                    pending_hash = None
    return out, changed

_BATCH_CALL_IF_RE = re.compile(
    r"([ \t]+)if \(([^\n]+)\) \{\n([ \t]+)(this->eval_compute_batch_\d+\(\);)\n\1\}"
)
_BYTE_MASK_CHECK_RE = re.compile(
    r"\(supernode_active_curr_\[(\d+)u\] & UINT8_C\((\d+)\)\) != UINT8_C\(0\)"
)
_BYTE_FULL_CHECK_RE = re.compile(
    r"supernode_active_curr_\[(\d+)u\] != UINT8_C\(0\)"
)


_SN_LAST_OP_EPILOGUE_RE = re.compile(
    r"\n\s*\}\s*\n\s*(?:activeWordFlags|supernode_active_curr_\[\d+u\])\s*\|="
)
_CHANGED_IF_BLOCK_RE = re.compile(r"if\s*\(\s*grhsim_changed_\w+\s*\)\s*\{[^}]*\}", re.S)


def _extract_sn_op_stmts_q4(sn_body: str) -> list[tuple[int, int]]:
    """Measure per-emitted-op C++ statement weight (fixed-point Q4) inside a compute supernode.

    Never truncates sn_body before locating all `// op` comments so 100% of emitted ops stay mapped;
    strips trailing supernode epilogue only after the last op's closing brace and discounts cold
    `if (grhsim_changed_...) { ... }` notification blocks.
    """
    matches = list(_OP_COMMENT_RE.finditer(sn_body))
    if not matches:
        return []
    out: list[tuple[int, int]] = []
    n_matches = len(matches)
    for idx, m in enumerate(matches):
        op_sym, op_kind = m.group(1), m.group(2)
        if op_sym.startswith("repcut_") or op_kind == "kDpicCall":
            continue
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < n_matches else len(sn_body)
        seg = sn_body[start:end]
        ep_m = _SN_LAST_OP_EPILOGUE_RE.search(seg)
        if ep_m is not None:
            seg = seg[:ep_m.start() + 3]
        cold_semis = sum(cm.group(0).count(";") for cm in _CHANGED_IF_BLOCK_RE.finditer(seg))
        tot_semis = seg.count(";")
        hot_semis = max(1, tot_semis - cold_semis)
        w = max(1.0, min(100.0, float(hot_semis) + 0.2 * float(cold_semis)))
        q4 = max(1, min(65535, int(round(w * 16.0))))
        out.append((fnv1a64(op_sym), q4))
    return out


def _parse_part_worker(args: tuple[str, int]):
    return _parse_and_instrument_partition(Path(args[0]), args[1])


def _parse_and_instrument_partition(package_dir: Path, part: int):
    """Parse compute supernode bits and instrument commit guards + eval.cpp for one partition."""
    bit_to_ops: dict[int, list[int]] = {}
    bit_to_op_stmts: dict[int, list[int]] = {}
    bit_to_val_slices: dict[int, list[int]] = {}
    guard_to_ops: list[list[int]] = []
    guard_to_op_stmts: list[list[int]] = []
    dpi_sites: list[int] = []
    instrumented_files: list[tuple[str, str]] = []
    max_word = 0

    sched_files = sorted(
        package_dir.glob(f"grhsim_Gpart_{part}_model_sched_*.cpp"),
        key=lambda p: int(p.stem.rsplit("_", 1)[1]),
    )
    for sf in sched_files:
        txt = sf.read_text()
        if "eval_compute_batch_" in txt:
            blocks = re.split(r"(?=constexpr std::uint8_t dispatchMask = UINT8_C\(\d+\);)", txt)
            for blk in blocks[1:]:
                wm = _WORD_HDR_RE.search(blk)
                if wm is None:
                    raise ValueError(f"missing activeWordFlags word index in {sf}")
                word_idx = int(wm.group(1))
                if word_idx > max_word:
                    max_word = word_idx
                sn_matches = list(_SN_HDR_RE.finditer(blk))
                if not sn_matches:
                    raise ValueError(f"missing Supernode blocks in {sf}")
                for idx, sm in enumerate(sn_matches):
                    mask_val = int(sm.group(2))
                    if mask_val <= 0 or (mask_val & (mask_val - 1)) != 0 or mask_val > 128:
                        raise ValueError(f"non-single-bit supernode mask {mask_val} in {sf}")
                    bit_offset = mask_val.bit_length() - 1
                    bit_idx = (word_idx << 3) + bit_offset
                    body_start = sm.end()
                    body_end = sn_matches[idx + 1].start() if idx + 1 < len(sn_matches) else len(blk)
                    sn_body = blk[body_start:body_end]

                    for _, val_sym in _SLICE_VAL_RE.findall(sn_body):
                        bit_to_val_slices.setdefault(bit_idx, []).append(fnv1a64(val_sym))

                    ops_list = bit_to_ops.setdefault(bit_idx, [])
                    stmts_list = bit_to_op_stmts.setdefault(bit_idx, [])
                    for op_h, stmt_q4 in _extract_sn_op_stmts_q4(sn_body):
                        ops_list.append(op_h)
                        stmts_list.append(stmt_q4)

        has_commit = "eval_commit_batch_" in txt
        has_dpi = "[kDpicCall]" in txt
        if has_commit or has_dpi:
            lines = txt.splitlines()
            if has_commit:
                out_lines: list[str] = []
                in_guard = False
                brace_depth = 0
                guard_depth = -1
                cur_guard_ops: list[int] | None = None

                for ln in lines:
                    just_opened = False
                    s_ln = ln.lstrip()
                    if (
                        not in_guard
                        and s_ln.startswith("if (")
                        and ln.endswith(") {")
                        and "activeWordFlags" not in ln
                        and "hot_event_" not in ln
                        and "event_edge_storage_" not in ln
                    ):
                        in_guard = True
                        guard_depth = brace_depth
                        cur_guard_ops = []
                        guard_idx = len(guard_to_ops)
                        guard_to_ops.append(cur_guard_ops)
                        just_opened = True

                    brace_depth += ln.count("{") - ln.count("}")
                    out_lines.append(ln)
                    if just_opened:
                        out_lines.append(
                            f"                if (unlikely(grhsim_pgo_probe::g_sampling_active)) "
                            f"++grhsim_pgo_probe::g_commit_fires_{part}[{guard_idx}u];"
                        )

                    wm = _WRITE_OP_RE.search(ln)
                    if wm is not None:
                        op_sym = wm.group(1)
                        if not op_sym.startswith("repcut_") and cur_guard_ops is not None:
                            cur_guard_ops.append(fnv1a64(op_sym))

                    if in_guard and brace_depth <= guard_depth:
                        in_guard = False
                        cur_guard_ops = None
            else:
                out_lines = lines

            dpi_changed = False
            if has_dpi:
                out_lines, dpi_changed = _instrument_dpi_lines(out_lines, part, dpi_sites)

            if has_commit or dpi_changed:
                out_lines.insert(0, '#include "grhsim_pgo_probe_state.hpp"')
                instrumented_files.append((sf.name, "\n".join(out_lines) + "\n"))

    # Instrument grhsim_Gpart_{part}_model_eval.cpp
    eval_path = package_dir / f"grhsim_Gpart_{part}_model_eval.cpp"
    eval_txt = eval_path.read_text()

    for w_str in re.findall(r"supernode_active_curr_\[(\d+)u\]", eval_txt):
        w_val = int(w_str)
        if w_val > max_word:
            max_word = w_val

    # Pad compute bit array by +16 bytes (128 bits) and align to 64 bits for safe 8-byte active_group indexing
    num_compute_bits = ((max_word + 16) * 8 + 63) & ~63

    fn_chunks = re.split(r"(?=^void GrhSIM_Gpart_\d+_model::eval_with_)", eval_txt, flags=re.M)
    if len(fn_chunks) not in (2, 3):
        raise ValueError(f"unexpected eval_with_* method count ({len(fn_chunks) - 1}) in {eval_path}")

    new_fn_chunks = ['#include "grhsim_pgo_probe_state.hpp"\n' + fn_chunks[0]]
    for fn_body in fn_chunks[1:]:
        all_batches = re.findall(r"this->eval_compute_batch_\d+\(\);", fn_body)
        matched_batches = list(_BATCH_CALL_IF_RE.finditer(fn_body))
        if len(matched_batches) != len(all_batches):
            raise ValueError(
                f"compute batch guard coverage mismatch in part {part}: {len(matched_batches)} != {len(all_batches)}"
            )

        def _repl_batch_if(match: re.Match) -> str:
            outer_indent = match.group(1)
            cond = match.group(2)
            inner_indent = match.group(3)
            call_stmt = match.group(4)
            checks: list[tuple[int, int]] = []
            for wm, mm in _BYTE_MASK_CHECK_RE.findall(cond):
                checks.append((int(wm), int(mm)))
            cond_rest = _BYTE_MASK_CHECK_RE.sub("", cond)
            for wm in _BYTE_FULL_CHECK_RE.findall(cond_rest):
                checks.append((int(wm), 255))
            if not checks:
                raise ValueError(f"unrecognized batch guard condition in part {part}: {cond}")
            stmts = " ".join(
                f"grhsim_pgo_probe::record_byte(grhsim_pgo_probe::g_compute_fires_{part}, {w}u, "
                f"static_cast<std::uint8_t>(supernode_active_curr_[{w}u] & UINT8_C({m})));"
                for w, m in checks
            )
            return (
                f"{outer_indent}if ({cond}) {{\n"
                f"{inner_indent}if (unlikely(grhsim_pgo_probe::g_sampling_active)) {{ {stmts} }}\n"
                f"{inner_indent}{call_stmt}\n"
                f"{outer_indent}}}"
            )

        patched = _BATCH_CALL_IF_RE.sub(_repl_batch_if, fn_body)
        new_fn_chunks.append(patched)

    instrumented_files.append((eval_path.name, "".join(new_fn_chunks)))
    return {
        "part": part,
        "num_compute_bits": num_compute_bits,
        "num_commit_guards": max(1, len(guard_to_ops)),
        "num_dpi_sites": max(1, len(dpi_sites)),
        "bit_to_ops": bit_to_ops,
        "bit_to_op_stmts": bit_to_op_stmts,
        "bit_to_val_slices": bit_to_val_slices,
        "guard_to_ops": guard_to_ops,
        "guard_to_op_stmts": guard_to_op_stmts,
        "dpi_sites": dpi_sites,
        "files": instrumented_files,
    }


def _instrument_common_cpp(common_text: str, num_parts: int = 32) -> str:
    text = '#include "grhsim_pgo_probe_state.hpp"\n' + common_text

    # 1. Hook run_single_step_() right before stepBegin
    m_single = re.search(
        r"(void WolviRepCutGrhSimSim::run_single_step_\(\) \{.*?)(\n  const auto stepBegin = )",
        text,
        flags=re.S,
    )
    if m_single is None:
        raise ValueError("cannot locate stepBegin in WolviRepCutGrhSimSim::run_single_step_()")
    single_hook = (
        "\n  if (grhsim_pgo_probe::on_step_entry(top_in_reset_ != 0, top_in_clock_ != 0)) {\n"
        "    step_timing_ = {};\n"
        "    for (auto& s : part_timing_stats_) s = {};\n"
        "    for (auto& ws : part_timing_worker_stats_) ws = {};\n"
        "    cached_tsc_to_ns_ = 0.0;\n"
        "  }"
    )
    text = text[:m_single.end(1)] + single_hook + text[m_single.start(2):]

    # 2. Hook run_fused_negedge_posedge_step_() if present
    m_fused = re.search(
        r"(void WolviRepCutGrhSimSim::run_fused_negedge_posedge_step_\(\) \{.*?)(\n  const auto stepBegin = )",
        text,
        flags=re.S,
    )
    if m_fused is not None:
        fused_hook = (
            "\n  if (grhsim_pgo_probe::on_step_entry(top_in_reset_ != 0, true)) {\n"
            "    step_timing_ = {};\n"
            "    for (auto& s : part_timing_stats_) s = {};\n"
            "    for (auto& ws : part_timing_worker_stats_) ws = {};\n"
            "    cached_tsc_to_ns_ = 0.0;\n"
            "  }"
        )
        text = text[:m_fused.end(1)] + fused_hook + text[m_fused.start(2):]

    # 3. Hook ~WolviRepCutGrhSimSim() right before report_step_timing_()
    dtor_needle = "  report_step_timing_();"
    if text.count(dtor_needle) != 1:
        raise ValueError("cannot uniquely locate report_step_timing_() in destructor")
    dtor_hook = (
        "  {\n"
        f"    double evalMs[{num_parts}]{{}}, inMs[{num_parts}]{{}}, updMs[{num_parts}]{{}};\n"
        f"    for (std::size_t p = 0; p < {num_parts}; ++p) {{\n"
        "      const auto st = collect_part_timing_stats_(p);\n"
        "      evalMs[p] = static_cast<double>(st.eval_ns) / 1.0e6;\n"
        "      inMs[p] = static_cast<double>(st.input_apply_ns) / 1.0e6;\n"
        "      updMs[p] = static_cast<double>(st.update_push_ns) / 1.0e6;\n"
        "    }\n"
        "    grhsim_pgo_probe::dump_raw_counts(evalMs, inMs, updMs);\n"
        "  }\n"
    )
    text = text.replace(dtor_needle, dtor_hook + dtor_needle, 1)
    return text


def _generate_probe_state_sources(part_metas: list[dict], num_parts: int = 32) -> tuple[str, str]:
    hdr = [
        "#pragma once",
        "#include <chrono>",
        "#include <cstddef>",
        "#include <cstdint>",
        "",
        "#ifndef unlikely",
        "#define unlikely(x) __builtin_expect(!!(x), 0)",
        "#endif",
        "",
        "namespace grhsim_pgo_probe {",
        "extern bool g_sampling_active;",
        "bool on_step_entry(bool in_reset, bool is_posedge) noexcept;",
        "void dump_raw_counts(const double* eval_ms, const double* in_ms, const double* upd_ms) noexcept;",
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
        "  std::uint32_t* calls_;",
        "  std::uint64_t* ticks_;",
        "  std::uint64_t t0_;",
        "  bool active_;",
        "  ScopedDpiTimer(std::uint32_t& calls, std::uint64_t& ticks) noexcept",
        "      : calls_(&calls), ticks_(&ticks), t0_(0), active_(unlikely(g_sampling_active)) {",
        "    if (active_) { t0_ = read_tsc_now(); }",
        "  }",
        "  ~ScopedDpiTimer() noexcept {",
        "    if (active_) {",
        "      const std::uint64_t t1 = read_tsc_now();",
        "      ++(*calls_);",
        "      if (t1 >= t0_) { *ticks_ += (t1 - t0_); }",
        "    }",
        "  }",
        "};",
        "",
        "inline void record_byte(std::uint32_t* table, std::size_t word_idx, std::uint8_t byte_bits) noexcept {",
        "  const std::size_t base_bit = word_idx << 3;",
        "  unsigned bits = static_cast<unsigned>(byte_bits);",
        "  while (bits != 0u) {",
        "    const unsigned b = static_cast<unsigned>(__builtin_ctz(bits));",
        "    ++table[base_bit + b];",
        "    bits &= (bits - 1u);",
        "  }",
        "}",
        "",
    ]
    for pm in part_metas:
        p = pm["part"]
        nd = pm.get("num_dpi_sites", 1)
        hdr.append(f"alignas(64) extern std::uint32_t g_compute_fires_{p}[{pm['num_compute_bits']}];")
        hdr.append(f"alignas(64) extern std::uint32_t g_commit_fires_{p}[{pm['num_commit_guards']}];")
        hdr.append(f"alignas(64) extern std::uint32_t g_dpi_calls_{p}[{nd}];")
        hdr.append(f"alignas(64) extern std::uint64_t g_dpi_ticks_{p}[{nd}];")
    hdr.append("} // namespace grhsim_pgo_probe\n")

    cpp = [
        '#include "grhsim_pgo_probe_state.hpp"',
        "#include <cstdio>",
        "#include <cstdlib>",
        "#include <cstring>",
        "",
        "namespace grhsim_pgo_probe {",
        "bool g_sampling_active = false;",
        "",
    ]
    for pm in part_metas:
        p = pm["part"]
        nd = pm.get("num_dpi_sites", 1)
        cpp.append(f"alignas(64) std::uint32_t g_compute_fires_{p}[{pm['num_compute_bits']}]{{}};")
        cpp.append(f"alignas(64) std::uint32_t g_commit_fires_{p}[{pm['num_commit_guards']}]{{}};")
        cpp.append(f"alignas(64) std::uint32_t g_dpi_calls_{p}[{nd}]{{}};")
        cpp.append(f"alignas(64) std::uint64_t g_dpi_ticks_{p}[{nd}]{{}};")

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
        "  if (!g_enabled) { g_sampling_active = false; return false; }",
        "  if (in_reset) {",
        "    g_post_reset_cycles = 0;",
        "    g_sampled_cycles = 0;",
        "    g_sampling_active = false;",
        "    g_win_started = false;",
        "    g_win_ended = false;",
        "    return false;",
        "  }",
        "  if (!is_posedge) return false;",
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
        "    g_sampling_active = true;",
        "    ++g_sampled_cycles;",
        "  } else {",
        "    if (g_sampling_active && g_win_started && !g_win_ended) {",
        "      g_win_t1_ns = steady_now_ns();",
        "      g_win_tsc1 = read_tsc_now();",
        "      g_win_ended = true;",
        "    }",
        "    g_sampling_active = false;",
        "  }",
        "  return start_window;",
        "}",
        "",
        "void dump_raw_counts(const double* eval_ms, const double* in_ms, const double* upd_ms) noexcept {",
        "  ensure_init();",
        "  if (!g_enabled || g_dumped || g_out_path == nullptr) return;",
        "  g_dumped = true;",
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
        "  const char magic[16] = {'G','R','H','S','I','M','_','P','G','O','R','A','W','_','2','\\0'};",
        "  std::fwrite(magic, 1, 16, fp);",
        "  std::fwrite(&g_warmup_cycles, sizeof(std::uint64_t), 1, fp);",
        "  std::fwrite(&g_sampled_cycles, sizeof(std::uint64_t), 1, fp);",
        f"  std::fwrite(eval_ms, sizeof(double), {num_parts}, fp);",
        f"  std::fwrite(in_ms, sizeof(double), {num_parts}, fp);",
        f"  std::fwrite(upd_ms, sizeof(double), {num_parts}, fp);",
        "  std::fwrite(&tsc_per_ms, sizeof(double), 1, fp);",
    ]
    for pm in part_metas:
        p = pm["part"]
        nb = pm["num_compute_bits"]
        ng = pm["num_commit_guards"]
        nd = pm.get("num_dpi_sites", 1)
        cpp.append(f"  {{ const std::uint32_t nb = {nb}u, ng = {ng}u, nd = {nd}u;")
        cpp.append("    std::fwrite(&nb, sizeof(nb), 1, fp);")
        cpp.append(f"    std::fwrite(g_compute_fires_{p}, sizeof(std::uint32_t), nb, fp);")
        cpp.append("    std::fwrite(&ng, sizeof(ng), 1, fp);")
        cpp.append(f"    std::fwrite(g_commit_fires_{p}, sizeof(std::uint32_t), ng, fp);")
        cpp.append("    std::fwrite(&nd, sizeof(nd), 1, fp);")
        cpp.append(f"    std::fwrite(g_dpi_calls_{p}, sizeof(std::uint32_t), nd, fp);")
        cpp.append(f"    std::fwrite(g_dpi_ticks_{p}, sizeof(std::uint64_t), nd, fp); }}")

    cpp += [
        "  std::fclose(fp);",
        "  std::fprintf(stderr, \"[PGO_PROBE] wrote raw profile %s warmup=%llu sampled=%llu\\n\",",
        "               g_out_path,",
        "               static_cast<unsigned long long>(g_warmup_cycles),",
        "               static_cast<unsigned long long>(g_sampled_cycles));",
        "}",
        "} // namespace grhsim_pgo_probe\n",
    ]
    return "\n".join(hdr), "\n".join(cpp)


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
    num_parts: int = 32,
) -> dict:
    """Create a fast overlay probe stage by recompiling only eval.cpp + commit sched + common.cpp."""
    if probe_stage.exists():
        shutil.rmtree(probe_stage)
    pkg_src = source_stage / "package"
    pkg_dst = probe_stage / "package"
    src_work = probe_stage / "instrumented_src"
    obj_work = probe_stage / "objects"
    pkg_dst.mkdir(parents=True)
    src_work.mkdir(parents=True)
    obj_work.mkdir(parents=True)

    archive_name = "libgrhsim_SimTop.a"
    for entry in pkg_src.iterdir():
        if entry.name != archive_name:
            (pkg_dst / entry.name).symlink_to(entry.resolve())
    if (source_stage / "assignment.txt").is_file():
        shutil.copyfile(source_stage / "assignment.txt", probe_stage / "assignment.txt")

    workers = max(1, min(jobs, num_parts))
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            part_metas = list(pool.map(_parse_part_worker, [(str(pkg_src), p) for p in range(num_parts)]))
    else:
        part_metas = [_parse_and_instrument_partition(pkg_src, p) for p in range(num_parts)]
    part_metas.sort(key=lambda m: m["part"])

    hdr_text, state_cpp_text = _generate_probe_state_sources(part_metas, num_parts)
    (src_work / "grhsim_pgo_probe_state.hpp").write_text(hdr_text)
    to_compile: list[tuple[str, Path]] = []

    state_cpp_path = src_work / "grhsim_pgo_probe_state.cpp"
    state_cpp_path.write_text(state_cpp_text)
    to_compile.append(("grhsim_pgo_probe_state.o", state_cpp_path))

    common_patched = _instrument_common_cpp(
        (pkg_src / "wolvi_repcut_grhsim_sim_common.cpp").read_text(), num_parts=num_parts)
    common_cpp_path = src_work / "wolvi_repcut_grhsim_sim_common.cpp"
    common_cpp_path.write_text(common_patched)
    to_compile.append(("wolvi_repcut_grhsim_sim_common.o", common_cpp_path))

    for pm in part_metas:
        for fname, content in pm["files"]:
            cpath = src_work / fname
            cpath.write_text(content)
            to_compile.append((Path(fname).with_suffix(".o").name, cpath))

    # Compile the ~148 throwaway instrumented files at -O1 for fast turnaround:
    # architectural event counts are 100% optimization-independent, external CModel static libs
    # stay at -O3, and clean partition eval_ms comes from the already-built -O3 Stage-1 emu.
    probe_flags = ["-std=c++20", "-O1", "-march=native", "-pthread", "-I", str(src_work), "-I", str(pkg_dst)]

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
        "instrumented_tu_count": len(to_compile),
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
        raw_v2 = False
    elif raw_magic == PGO_RAW_MAGIC_V2:
        raw_v2 = True
    else:
        raise ValueError(f"invalid raw PGO dump magic in {raw_path}")
    off += 16
    warmup_cycles, sampled_cycles = struct.unpack_from("<QQ", data, off)
    off += 16
    if sampled_cycles == 0:
        raise ValueError("PGO probe recorded 0 sampled cycles (increase total cycles above reset + warmup)")

    num_parts = manifest["num_parts"]
    assert num_parts == 32
    probe_eval_ms = list(struct.unpack_from("<32d", data, off)); off += 256
    probe_in_ms = list(struct.unpack_from("<32d", data, off)); off += 256
    probe_upd_ms = list(struct.unpack_from("<32d", data, off)); off += 256
    tsc_per_ms = 1.0e6
    if raw_v2:
        (tsc_per_ms,) = struct.unpack_from("<d", data, off); off += 8
        if tsc_per_ms <= 0.0:
            tsc_per_ms = 1.0e6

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

    # Map: opSymHash -> [minFires, maxFires, copyCount, sumFires, sumStmtQ4, stmtCount]
    compute_obs: dict[int, list[int]] = {}
    commit_obs: dict[int, list[int]] = {}
    val_slice_obs: dict[int, int] = {}
    # Map: opSymHash -> [sumCalls, copyCount, sumMs]
    dpi_obs: dict[int, list] = {}

    for pm in manifest["parts"]:
        nb, = struct.unpack_from("<I", data, off); off += 4
        if nb != pm["num_compute_bits"]:
            raise ValueError(f"compute bit count mismatch for part {pm['part']}: {nb} != {pm['num_compute_bits']}")
        comp_fires = struct.unpack_from(f"<{nb}I", data, off); off += 4 * nb

        ng, = struct.unpack_from("<I", data, off); off += 4
        if ng != pm["num_commit_guards"]:
            raise ValueError(f"commit guard count mismatch for part {pm['part']}: {ng} != {pm['num_commit_guards']}")
        comm_fires = struct.unpack_from(f"<{ng}I", data, off); off += 4 * ng

        dpi_calls = ()
        dpi_ticks = ()
        if raw_v2:
            nd, = struct.unpack_from("<I", data, off); off += 4
            expected_nd = pm.get("num_dpi_sites", 1)
            if nd != expected_nd:
                raise ValueError(f"DPI site count mismatch for part {pm['part']}: {nd} != {expected_nd}")
            dpi_calls = struct.unpack_from(f"<{nd}I", data, off); off += 4 * nd
            dpi_ticks = struct.unpack_from(f"<{nd}Q", data, off); off += 8 * nd

        bit_to_op_stmts = pm.get("bit_to_op_stmts", {})
        for bit_idx, op_hashes in pm["bit_to_ops"].items():
            f = min(comp_fires[int(bit_idx)], 4 * sampled_cycles)
            stmts_arr = bit_to_op_stmts.get(bit_idx) or bit_to_op_stmts.get(str(bit_idx)) or ()
            for pos, h in enumerate(op_hashes):
                sq = int(stmts_arr[pos]) if pos < len(stmts_arr) else 0
                rec = compute_obs.get(h)
                if rec is None:
                    compute_obs[h] = [f, f, 1, f, sq, 1 if sq > 0 else 0]
                else:
                    if f < rec[0]:
                        rec[0] = f
                    if f > rec[1]:
                        rec[1] = f
                    rec[2] = min(255, rec[2] + 1)
                    rec[3] = min(0xFFFFFFFF, rec[3] + f)
                    if sq > 0:
                        rec[4] += sq
                        rec[5] += 1

        for bit_idx, val_hashes in pm["bit_to_val_slices"].items():
            f = min(comp_fires[int(bit_idx)], sampled_cycles)
            for vh in val_hashes:
                prev = val_slice_obs.get(vh)
                if prev is None or f < prev:
                    val_slice_obs[vh] = f

        guard_to_op_stmts = pm.get("guard_to_op_stmts", [])
        for guard_idx, op_hashes in enumerate(pm["guard_to_ops"]):
            if not op_hashes:
                continue
            f = min(comm_fires[guard_idx], sampled_cycles)
            stmts_arr = guard_to_op_stmts[guard_idx] if guard_idx < len(guard_to_op_stmts) else ()
            for pos, h in enumerate(op_hashes):
                sq = int(stmts_arr[pos]) if pos < len(stmts_arr) else 0
                rec = commit_obs.get(h)
                if rec is None:
                    commit_obs[h] = [f, f, 1, f, sq, 1 if sq > 0 else 0]
                else:
                    if f < rec[0]:
                        rec[0] = f
                    if f > rec[1]:
                        rec[1] = f
                    rec[2] = min(255, rec[2] + 1)
                    rec[3] = min(0xFFFFFFFF, rec[3] + f)
                    if sq > 0:
                        rec[4] += sq
                        rec[5] += 1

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
        "raw_v2": raw_v2,
        "tsc_per_ms": tsc_per_ms,
        "has_clean_part_timing": has_clean_part_timing,
        "eval_ms": eval_ms,
        "in_ms": in_ms,
        "upd_ms": upd_ms,
        "probe_eval_ms": probe_eval_ms,
        "probe_in_ms": probe_in_ms,
        "probe_upd_ms": probe_upd_ms,
        "compute_obs": compute_obs,
        "commit_obs": commit_obs,
        "val_slice_obs": val_slice_obs,
        "dpi_obs": dpi_obs,
    }


def _envelope_blend(vals: list[float], envelope_floor: float) -> float:
    if len(vals) == 1:
        return vals[0]
    mean_v = sum(vals) / len(vals)
    max_v = max(vals)
    return max(mean_v, envelope_floor * max_v)


def merge_raw_counts_to_pgo_profile(
    raw_runs: list[dict],
    manifest: dict,
    out_profile_path: Path,
    *,
    envelope_floor: float = 0.70,
) -> dict:
    """Merge 1+ raw probe dumps via conservative envelope max(mean, floor * max) into GRHSIM_PGOP_V1/V2."""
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

    ref_cycles = parsed[0]["sampled_cycles"]
    warmup_cycles = parsed[0]["warmup_cycles"]
    num_parts = manifest["num_parts"]
    scales = [float(ref_cycles) / float(r["sampled_cycles"]) for r in parsed]

    # Use clean uninstrumented -O3 timings only if every workload provides them
    # so we never mix -O3 and -O1 scales inside the same envelope blend.
    has_clean_part_timing = all(r["has_clean_part_timing"] for r in parsed)
    eval_key = "eval_ms" if has_clean_part_timing else "probe_eval_ms"
    in_key = "in_ms" if has_clean_part_timing else "probe_in_ms"
    upd_key = "upd_ms" if has_clean_part_timing else "probe_upd_ms"

    eval_ms = [
        _envelope_blend([r[eval_key][p] * s for r, s in zip(parsed, scales)], envelope_floor)
        for p in range(num_parts)
    ]
    in_ms = [
        _envelope_blend([r[in_key][p] * s for r, s in zip(parsed, scales)], envelope_floor)
        for p in range(num_parts)
    ]
    upd_ms = [
        _envelope_blend([r[upd_key][p] * s for r, s in zip(parsed, scales)], envelope_floor)
        for p in range(num_parts)
    ]
    probe_eval_ms = [
        _envelope_blend([r["probe_eval_ms"][p] * s for r, s in zip(parsed, scales)], envelope_floor)
        for p in range(num_parts)
    ]

    all_compute_keys = set()
    all_commit_keys = set()
    all_val_keys = set()
    all_dpi_keys = set()
    for r in parsed:
        all_compute_keys.update(r["compute_obs"].keys())
        all_commit_keys.update(r["commit_obs"].keys())
        all_val_keys.update(r["val_slice_obs"].keys())
        all_dpi_keys.update(r["dpi_obs"].keys())

    all_keys = sorted(all_compute_keys | all_commit_keys)
    op_buf = bytearray(len(all_keys) * MAPPED_OP_STRUCT.size)
    for idx, h in enumerate(all_keys):
        is_commit = 1 if h in all_commit_keys else 0
        obs_key = "commit_obs" if is_commit else "compute_obs"
        mn_vals: list[float] = []
        mx_vals: list[float] = []
        sm_vals: list[float] = []
        cnt = 1
        sum_sq = 0
        sq_cnt = 0
        for r, s in zip(parsed, scales):
            rec = r[obs_key].get(h)
            if rec is None:
                mn_vals.append(0.0)
                mx_vals.append(0.0)
                sm_vals.append(0.0)
            else:
                mn_vals.append(rec[0] * s)
                mx_vals.append(rec[1] * s)
                sm_vals.append(rec[3] * s)
                cnt = max(cnt, rec[2])
                if sq_cnt == 0 and rec[5] > 0:
                    sum_sq = rec[4]
                    sq_cnt = rec[5]
        mn = min(0xFFFFFFFF, max(0, int(round(_envelope_blend(mn_vals, envelope_floor)))))
        mx = min(0xFFFFFFFF, max(mn, int(round(_envelope_blend(mx_vals, envelope_floor)))))
        sm = min(0xFFFFFFFF, max(mn, int(round(_envelope_blend(sm_vals, envelope_floor)))))
        mean_sq = min(65535, int(round(sum_sq / sq_cnt))) if sq_cnt > 0 else 0
        MAPPED_OP_STRUCT.pack_into(op_buf, idx * MAPPED_OP_STRUCT.size, h, mn, mx, is_commit, cnt, mean_sq, sm)

    val_keys = sorted(all_val_keys)
    val_buf = bytearray(len(val_keys) * MAPPED_VAL_STRUCT.size)
    for idx, vh in enumerate(val_keys):
        vf_vals = [float(r["val_slice_obs"].get(vh, 0)) * s for r, s in zip(parsed, scales)]
        vf = min(0xFFFFFFFF, max(0, int(round(_envelope_blend(vf_vals, envelope_floor)))))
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
        mean_c_f = _envelope_blend(c_vals, envelope_floor)
        mean_ms = _envelope_blend(ms_vals, envelope_floor)
        mean_c = min(0xFFFFFFFF, max(0, int(round(mean_c_f))))
        MAPPED_DPI_STRUCT.pack_into(dpi_buf, idx * MAPPED_DPI_STRUCT.size, h, mean_c, cnt, 0, 0, mean_ms)
        total_dpi_ms += mean_ms
        if mean_c > 0:
            active_dpi_sites += 1
            merged_dpi_summary.append((mean_ms, mean_c_f, hex(h)))

    write_v2 = has_clean_part_timing or bool(dpi_keys)
    out_profile_path.parent.mkdir(parents=True, exist_ok=True)
    with out_profile_path.open("wb") as out:
        out.write(PGO_PROFILE_MAGIC_V2 if write_v2 else PGO_PROFILE_MAGIC)
        out.write(struct.pack("<QQ", warmup_cycles, ref_cycles))
        out.write(struct.pack("<32d", *eval_ms))
        out.write(struct.pack("<32d", *in_ms))
        out.write(struct.pack("<32d", *upd_ms))
        out.write(struct.pack("<Q", len(all_keys)))
        out.write(op_buf)
        out.write(struct.pack("<Q", len(val_keys)))
        out.write(val_buf)
        if write_v2:
            out.write(struct.pack("<B", 1 if has_clean_part_timing else 0))
            out.write(struct.pack("<Q", len(dpi_keys)))
            out.write(dpi_buf)

    top_dpi = sorted(merged_dpi_summary, reverse=True)[:12]
    workload_summaries = [
        {
            "label": r["label"],
            "warmup_cycles": r["warmup_cycles"],
            "sampled_cycles": r["sampled_cycles"],
            "has_clean_part_timing": r["has_clean_part_timing"],
            "part_eval_ms_sum": round(sum(r[eval_key]), 4),
            "total_dpi_ms": round(sum(v[2] / max(1, v[1]) for v in r["dpi_obs"].values()), 4),
        }
        for r in parsed
    ]
    summary = {
        "num_workloads": len(parsed),
        "envelope_floor": envelope_floor,
        "workloads": workload_summaries,
        "warmup_cycles": warmup_cycles,
        "sampled_cycles": ref_cycles,
        "has_clean_part_timing": has_clean_part_timing,
        "tsc_per_ms": round(sum(r["tsc_per_ms"] for r in parsed) / len(parsed), 2),
        "mapped_compute_ops": len(all_compute_keys),
        "mapped_commit_write_ops": len(all_commit_keys),
        "mapped_total_ops": len(all_keys),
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
