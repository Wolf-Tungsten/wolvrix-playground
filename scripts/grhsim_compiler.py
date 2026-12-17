"""Native model flags for the host compiler and ISA."""
from functools import cache
from pathlib import Path
import platform
import subprocess
import tempfile


@cache
def compiler_is_clang(compiler: str) -> bool:
    name = Path(compiler).name.lower()
    if 'clang' in name:
        return True
    if name in ('g++', 'gcc', 'c++', 'cc') and 'clang' not in name:
        try:
            probe = subprocess.run([compiler, '--version'], capture_output=True, text=True, check=False)
            return 'clang' in (probe.stdout + probe.stderr).lower()
        except OSError:
            return False
    try:
        probe = subprocess.run([compiler, '--version'], capture_output=True, text=True, check=False)
        return 'clang' in (probe.stdout + probe.stderr).lower()
    except OSError:
        return False


# Probe 1: LLVM dcf27893d836 fixes an AVX-512 8-bit mask right shift that
# reads bits from inactive lanes.
_MASK_SHIFT_PROBE = r'''
#if defined(__clang__) && defined(__AVX512DQ__) && defined(__AVX512BW__) && defined(__AVX512VL__)
#include <immintrin.h>
__attribute__((noinline)) unsigned shift(const unsigned char* p) {
    __m128i v = _mm_loadl_epi64(reinterpret_cast<const __m128i_u*>(p));
    __mmask16 mask = _mm_cmpeq_epi8_mask(v, _mm_setzero_si128());
    return _kshiftri_mask8(static_cast<__mmask8>(mask), 1);
}
int main() {
    unsigned char bytes[8] = {1,1,1,1,1,1,1,1};
    return shift(bytes) == 0 ? 0 : 77;
}
#else
int main() { return 0; }
#endif
'''


# Probe 2: LLVM 19.1.x SLPVectorizer omits the reorder permutation on
# @llvm.masked.gather pointer vectors for reversed SLP trees, reversing loaded
# lanes on AVX-512 (64-bit 4/8-wide) and fast-gather AVX2 targets (32-bit).
_SLP_MASKED_GATHER_PROBE = r'''
#include <array>
#include <cstdint>

template <typename T, std::size_t N>
struct GatherCase {
    T a[32];
    T b[32];
    T c[32];
    T tmp0[N];
    T tmp1[N];
    T tmp2[N];
    T out[N];
};

static inline std::uint64_t fshl64(std::uint64_t hi, std::uint64_t lo, unsigned sh) {
    return (lo >> (64u - sh)) | (hi << sh);
}

static inline std::uint32_t fshl32(std::uint32_t hi, std::uint32_t lo, unsigned sh) {
    return (lo >> (32u - sh)) | (hi << sh);
}

__attribute__((noinline))
void run64x4(GatherCase<std::uint64_t, 4>& s, bool sel0, bool sel1) {
    s.tmp0[3] = s.a[5]; s.tmp0[2] = s.a[1]; s.tmp0[1] = s.a[0]; s.tmp0[0] = s.a[4];
    s.tmp1[3] = fshl64(s.b[1], s.b[0], 49); s.tmp1[2] = fshl64(s.b[2], s.b[1], 49);
    s.tmp1[1] = fshl64(s.b[3], s.b[2], 49); s.tmp1[0] = fshl64(s.b[4], s.b[3], 49);
    s.tmp2[3] = fshl64(s.c[1], s.c[0], 8);  s.tmp2[2] = fshl64(s.c[2], s.c[1], 8);
    s.tmp2[1] = fshl64(s.c[3], s.c[2], 8);  s.tmp2[0] = fshl64(s.c[4], s.c[3], 8);
    std::array<std::uint64_t, 4> pm;
    do {
        if (sel0) { pm = {s.tmp0[0], s.tmp0[1], s.tmp0[2], s.tmp0[3]}; break; }
        if (sel1) { pm = {s.tmp1[0], s.tmp1[1], s.tmp1[2], s.tmp1[3]}; break; }
        pm = {s.tmp2[0], s.tmp2[1], s.tmp2[2], s.tmp2[3]};
    } while (false);
    s.out[0] = pm[0]; s.out[1] = pm[1]; s.out[2] = pm[2]; s.out[3] = pm[3];
}

__attribute__((noinline))
void run64x8(GatherCase<std::uint64_t, 8>& s, bool sel0, bool sel1) {
    s.tmp0[7] = s.a[13]; s.tmp0[6] = s.a[9]; s.tmp0[5] = s.a[2]; s.tmp0[4] = s.a[15];
    s.tmp0[3] = s.a[5];  s.tmp0[2] = s.a[1]; s.tmp0[1] = s.a[0]; s.tmp0[0] = s.a[4];
    s.tmp1[7] = fshl64(s.b[1], s.b[0], 49); s.tmp1[6] = fshl64(s.b[2], s.b[1], 49);
    s.tmp1[5] = fshl64(s.b[3], s.b[2], 49); s.tmp1[4] = fshl64(s.b[4], s.b[3], 49);
    s.tmp1[3] = fshl64(s.b[5], s.b[4], 49); s.tmp1[2] = fshl64(s.b[6], s.b[5], 49);
    s.tmp1[1] = fshl64(s.b[7], s.b[6], 49); s.tmp1[0] = fshl64(s.b[8], s.b[7], 49);
    s.tmp2[7] = fshl64(s.c[1], s.c[0], 8);  s.tmp2[6] = fshl64(s.c[2], s.c[1], 8);
    s.tmp2[5] = fshl64(s.c[3], s.c[2], 8);  s.tmp2[4] = fshl64(s.c[4], s.c[3], 8);
    s.tmp2[3] = fshl64(s.c[5], s.c[4], 8);  s.tmp2[2] = fshl64(s.c[6], s.c[5], 8);
    s.tmp2[1] = fshl64(s.c[7], s.c[6], 8);  s.tmp2[0] = fshl64(s.c[8], s.c[7], 8);
    std::array<std::uint64_t, 8> pm;
    do {
        if (sel0) { pm = {s.tmp0[0],s.tmp0[1],s.tmp0[2],s.tmp0[3],s.tmp0[4],s.tmp0[5],s.tmp0[6],s.tmp0[7]}; break; }
        if (sel1) { pm = {s.tmp1[0],s.tmp1[1],s.tmp1[2],s.tmp1[3],s.tmp1[4],s.tmp1[5],s.tmp1[6],s.tmp1[7]}; break; }
        pm = {s.tmp2[0],s.tmp2[1],s.tmp2[2],s.tmp2[3],s.tmp2[4],s.tmp2[5],s.tmp2[6],s.tmp2[7]};
    } while (false);
    s.out[0]=pm[0]; s.out[1]=pm[1]; s.out[2]=pm[2]; s.out[3]=pm[3];
    s.out[4]=pm[4]; s.out[5]=pm[5]; s.out[6]=pm[6]; s.out[7]=pm[7];
}

__attribute__((noinline))
void run32x8(GatherCase<std::uint32_t, 8>& s, bool sel0, bool sel1) {
    s.tmp0[7] = s.a[13]; s.tmp0[6] = s.a[9]; s.tmp0[5] = s.a[2]; s.tmp0[4] = s.a[15];
    s.tmp0[3] = s.a[5];  s.tmp0[2] = s.a[1]; s.tmp0[1] = s.a[0]; s.tmp0[0] = s.a[4];
    s.tmp1[7] = fshl32(s.b[1], s.b[0], 17); s.tmp1[6] = fshl32(s.b[2], s.b[1], 17);
    s.tmp1[5] = fshl32(s.b[3], s.b[2], 17); s.tmp1[4] = fshl32(s.b[4], s.b[3], 17);
    s.tmp1[3] = fshl32(s.b[5], s.b[4], 17); s.tmp1[2] = fshl32(s.b[6], s.b[5], 17);
    s.tmp1[1] = fshl32(s.b[7], s.b[6], 17); s.tmp1[0] = fshl32(s.b[8], s.b[7], 17);
    s.tmp2[7] = fshl32(s.c[1], s.c[0], 8);  s.tmp2[6] = fshl32(s.c[2], s.c[1], 8);
    s.tmp2[5] = fshl32(s.c[3], s.c[2], 8);  s.tmp2[4] = fshl32(s.c[4], s.c[3], 8);
    s.tmp2[3] = fshl32(s.c[5], s.c[4], 8);  s.tmp2[2] = fshl32(s.c[6], s.c[5], 8);
    s.tmp2[1] = fshl32(s.c[7], s.c[6], 8);  s.tmp2[0] = fshl32(s.c[8], s.c[7], 8);
    std::array<std::uint32_t, 8> pm;
    do {
        if (sel0) { pm = {s.tmp0[0],s.tmp0[1],s.tmp0[2],s.tmp0[3],s.tmp0[4],s.tmp0[5],s.tmp0[6],s.tmp0[7]}; break; }
        if (sel1) { pm = {s.tmp1[0],s.tmp1[1],s.tmp1[2],s.tmp1[3],s.tmp1[4],s.tmp1[5],s.tmp1[6],s.tmp1[7]}; break; }
        pm = {s.tmp2[0],s.tmp2[1],s.tmp2[2],s.tmp2[3],s.tmp2[4],s.tmp2[5],s.tmp2[6],s.tmp2[7]};
    } while (false);
    s.out[0]=pm[0]; s.out[1]=pm[1]; s.out[2]=pm[2]; s.out[3]=pm[3];
    s.out[4]=pm[4]; s.out[5]=pm[5]; s.out[6]=pm[6]; s.out[7]=pm[7];
}

int main() {
    GatherCase<std::uint64_t, 4> c4{};
    GatherCase<std::uint64_t, 8> c8{};
    GatherCase<std::uint32_t, 8> c32{};
    for (std::uint32_t i = 0; i < 32; ++i) {
        c4.a[i] = 100u + i;
        c8.a[i] = 100u + i;
        c32.a[i] = 100u + i;
    }
    run64x4(c4, true, false);
    run64x8(c8, true, false);
    run32x8(c32, true, false);
    const std::uint64_t exp4[4] = {104, 100, 101, 105};
    const std::uint64_t exp8[8] = {104, 100, 101, 105, 115, 102, 109, 113};
    for (std::size_t i = 0; i < 4; ++i) {
        if (c4.out[i] != exp4[i] || c4.tmp0[i] != exp4[i]) return 77;
    }
    for (std::size_t i = 0; i < 8; ++i) {
        if (c8.out[i] != exp8[i] || c8.tmp0[i] != exp8[i]) return 77;
        if (c32.out[i] != exp8[i] || c32.tmp0[i] != exp8[i]) return 77;
    }
    return 0;
}
'''

_BACKEND_PROBES = (
    ('mask-shift', _MASK_SHIFT_PROBE),
    ('slp-masked-gather', _SLP_MASKED_GATHER_PROBE),
)


# Probe 3: LLVM PR #241420 (combineINSERT_SUBVECTOR folds a narrow load into an
# overlapping wide load without preserving memory ordering, allowing an
# overlapping store to execute before the compare on AVX-512F targets).
_INSERT_SUBVECTOR_ORDER_IR = r'''
target triple = "x86_64-unknown-linux-gnu"

define i1 @changed(ptr dereferenceable(88) %p) nofree {
  %old = load <10 x i64>, ptr %p, align 8
  %before = shufflevector <10 x i64> %old, <10 x i64> poison, <8 x i32> <i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9>
  %input = getelementptr i64, ptr %p, i64 10
  %value = load i64, ptr %input, align 8
  %after = insertelement <8 x i64> zeroinitializer, i64 %value, i64 7
  %dst = getelementptr i64, ptr %p, i64 9
  store i64 %value, ptr %dst, align 8
  %cmp = icmp ne <8 x i64> %before, %after
  %bits = bitcast <8 x i1> %cmp to i8
  %result = icmp ne i8 %bits, 0
  ret i1 %result
}
'''

_INSERT_SUBVECTOR_ORDER_MAIN = r'''
#include <cstdint>
extern "C" bool changed(std::uint64_t* p);
int main() {
    std::uint64_t p[11] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 2};
    return changed(p) ? 0 : 77;
}
'''


# Probe 4: LLVM 23.1.7 X86 SelectionDAG miscompiles a <2 x i64> lane-swap
# shuffle [1, 0] from memory under -mavx512vl into vpbroadcastq [0, 0],
# clobbering the swapped lane while leaving -mno-avx512vl (and AVX-512F) intact.
_AVX512VL_SWAP_BROADCAST_IR = r'''
target triple = "x86_64-unknown-linux-gnu"

define void @repro_avx512vl_swap(ptr nofree noundef nonnull align 64 dereferenceable(226793) %v0) {
  %v18 = getelementptr inbounds nuw i8, ptr %v0, i64 187624
  %v20 = getelementptr inbounds nuw i8, ptr %v0, i64 187576
  %v26 = getelementptr inbounds nuw i8, ptr %v0, i64 187248
  %v27 = getelementptr inbounds nuw i8, ptr %v0, i64 187264
  %v35 = getelementptr inbounds nuw i8, ptr %v0, i64 187552
  %v36 = getelementptr inbounds nuw i8, ptr %v0, i64 187592
  %v43 = getelementptr inbounds nuw i8, ptr %v0, i64 187872
  %v44 = getelementptr inbounds nuw i8, ptr %v0, i64 187272
  %v53 = getelementptr inbounds nuw i8, ptr %v0, i64 187568
  %v57 = getelementptr inbounds nuw i8, ptr %v0, i64 187304
  %v62 = load i64, ptr %v20, align 8
  %v63 = shl i64 %v62, 8
  %v64 = and i64 %v63, 288230376151711488
  %v65 = load i64, ptr %v18, align 8
  %v66 = lshr i64 %v65, 36
  %v67 = getelementptr inbounds nuw i8, ptr %v0, i64 173216
  %v68 = load <5 x i64>, ptr %v35, align 32
  %v69 = shufflevector <5 x i64> %v68, <5 x i64> poison, <4 x i32> <i32 4, i32 2, i32 1, i32 0>
  %v70 = load i64, ptr %v53, align 16
  %v71 = shl i64 %v70, 58
  %v72 = or disjoint i64 %v64, %v71
  %v73 = load <4 x i64>, ptr %v36, align 8
  %v74 = shufflevector <4 x i64> %v73, <4 x i64> poison, <4 x i32> <i32 3, i32 2, i32 1, i32 0>
  %v75 = shufflevector <4 x i64> %v74, <4 x i64> %v69, <8 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7>
  %v76 = lshr <8 x i64> %v75, <i64 0, i64 0, i64 14, i64 28, i64 42, i64 6, i64 20, i64 34>
  %v77 = shl <8 x i64> %v76, <i64 14, i64 1125899906842623, i64 68719476735, i64 4194303, i64 255, i64 17592186044415, i64 1073741823, i64 65535>
  %v78 = and <8 x i64> %v76, <i64 poison, i64 1125899906842623, i64 68719476735, i64 4194303, i64 255, i64 17592186044415, i64 1073741823, i64 65535>
  %v79 = shufflevector <8 x i64> %v77, <8 x i64> %v78, <8 x i32> <i32 0, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>
  %v80 = and i64 %v66, 16383
  %v81 = shufflevector <8 x i64> %v75, <8 x i64> <i64 poison, i64 poison, i64 poison, i64 poison, i64 poison, i64 poison, i64 poison, i64 0>, <8 x i32> <i32 poison, i32 2, i32 3, i32 4, i32 poison, i32 6, i32 7, i32 15>
  %v82 = insertelement <8 x i64> %v81, i64 %v80, i64 0
  %v83 = insertelement <8 x i64> %v82, i64 %v72, i64 4
  %v84 = shl <8 x i64> %v83, <i64 0, i64 50, i64 36, i64 22, i64 0, i64 44, i64 30, i64 0>
  %v85 = or disjoint <8 x i64> %v79, %v84
  store <8 x i64> %v85, ptr %v67, align 32
  %v192 = load <2 x i64>, ptr %v26, align 16
  %v193 = shl <2 x i64> %v192, <i64 58, i64 8>
  %v194 = extractelement <2 x i64> %v193, i64 1
  %v195 = and i64 %v194, 288230376151711488
  %v196 = load i64, ptr %v27, align 64
  %v197 = load i64, ptr %v57, align 8
  %v198 = lshr i64 %v197, 36
  %v199 = getelementptr inbounds nuw i8, ptr %v0, i64 173472
  %v200 = load <2 x i64>, ptr %v43, align 32
  %v201 = extractelement <2 x i64> %v193, i64 0
  %v202 = or disjoint i64 %v195, %v201
  %v203 = load <4 x i64>, ptr %v44, align 8
  %v204 = insertelement <8 x i64> poison, i64 %v196, i64 4
  %v205 = shufflevector <2 x i64> %v192, <2 x i64> poison, <8 x i32> <i32 0, i32 poison, i32 poison, i32 poison, i32 poison, i32 poison, i32 poison, i32 poison>
  %v206 = shufflevector <8 x i64> %v204, <8 x i64> %v205, <8 x i32> <i32 poison, i32 poison, i32 poison, i32 poison, i32 4, i32 8, i32 poison, i32 poison>
  %v207 = shufflevector <4 x i64> %v203, <4 x i64> poison, <8 x i32> <i32 3, i32 2, i32 1, i32 0, i32 poison, i32 poison, i32 poison, i32 poison>
  %v208 = shufflevector <8 x i64> %v207, <8 x i64> %v206, <8 x i32> <i32 0, i32 1, i32 2, i32 3, i32 12, i32 13, i32 poison, i32 poison>
  %v209 = shufflevector <2 x i64> %v200, <2 x i64> poison, <8 x i32> <i32 1, i32 0, i32 poison, i32 poison, i32 1, i32 0, i32 poison, i32 poison>
  %v210 = shufflevector <8 x i64> %v208, <8 x i64> %v209, <8 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 8, i32 9>
  %v211 = lshr <8 x i64> %v210, <i64 0, i64 0, i64 14, i64 28, i64 42, i64 6, i64 20, i64 34>
  %v212 = shl <8 x i64> %v211, <i64 14, i64 1125899906842623, i64 68719476735, i64 4194303, i64 255, i64 17592186044415, i64 1073741823, i64 65535>
  %v213 = and <8 x i64> %v211, <i64 poison, i64 1125899906842623, i64 68719476735, i64 4194303, i64 255, i64 17592186044415, i64 1073741823, i64 65535>
  %v214 = shufflevector <8 x i64> %v212, <8 x i64> %v213, <8 x i32> <i32 0, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>
  %v215 = and i64 %v198, 16383
  %v216 = shufflevector <8 x i64> %v208, <8 x i64> <i64 poison, i64 poison, i64 poison, i64 poison, i64 poison, i64 poison, i64 poison, i64 0>, <8 x i32> <i32 poison, i32 2, i32 3, i32 4, i32 poison, i32 poison, i32 poison, i32 15>
  %v217 = insertelement <8 x i64> %v216, i64 %v215, i64 0
  %v218 = insertelement <8 x i64> %v217, i64 %v202, i64 4
  %v219 = shufflevector <8 x i64> %v209, <8 x i64> %v218, <8 x i32> <i32 8, i32 9, i32 10, i32 11, i32 12, i32 0, i32 1, i32 15>
  %v220 = shl <8 x i64> %v219, <i64 0, i64 50, i64 36, i64 22, i64 0, i64 44, i64 30, i64 0>
  %v221 = or disjoint <8 x i64> %v214, %v220
  store <8 x i64> %v221, ptr %v199, align 32
  ret void
}
'''

_AVX512VL_SWAP_BROADCAST_MAIN = r'''
#include <cstdint>
#include <cstring>
extern "C" void repro_avx512vl_swap(void* p);
int main() {
    alignas(64) static std::uint8_t buf[230000]{};
    const std::uint64_t x0 = 0x0112233445566778ULL;
    const std::uint64_t x1 = 0x099aabbccddeeff0ULL;
    std::memcpy(buf + 187872, &x0, sizeof(x0));
    std::memcpy(buf + 187880, &x1, sizeof(x1));
    repro_avx512vl_swap(buf);
    std::uint64_t out[8]{};
    std::memcpy(out, buf + 173472, sizeof(out));
    const std::uint64_t exp5 = x1 << 44;
    const std::uint64_t exp6 = ((x1 >> 20) & 0x3FFFFFFFULL) | (x0 << 30);
    const std::uint64_t exp7 = (x0 >> 34) & 0xFFFFULL;
    return (out[5] == exp5 && out[6] == exp6 && out[7] == exp7) ? 0 : 77;
}
'''

_IR_BACKEND_PROBES = (
    ('insert-subvector-order', _INSERT_SUBVECTOR_ORDER_IR, _INSERT_SUBVECTOR_ORDER_MAIN),
    ('avx512vl-swap-broadcast', _AVX512VL_SWAP_BROADCAST_IR, _AVX512VL_SWAP_BROADCAST_MAIN),
)


def _passes_backend_probes(compiler: str, flags: tuple[str, ...], folder: Path) -> bool:
    for name, source in _BACKEND_PROBES:
        probe = folder / name
        subprocess.run([compiler, *flags, '-x', 'c++', '-', '-o', probe],
                       input=source, text=True, check=True)
        result = subprocess.run([probe])
        if result.returncode == 77:
            return False
        result.check_returncode()
    if compiler_is_clang(compiler) and platform.machine() in ('x86_64', 'AMD64'):
        ir_flags = [f for f in flags if not f.startswith('-std=')]
        for name, ir_source, main_source in _IR_BACKEND_PROBES:
            ir_obj = folder / f'{name}.o'
            probe = folder / name
            subprocess.run([compiler, *ir_flags, '-Wno-override-module', '-x', 'ir', '-', '-c', '-o', ir_obj],
                           input=ir_source, text=True, check=True)
            subprocess.run([compiler, '-std=c++20', '-O2', '-x', 'c++', '-', '-x', 'none', str(ir_obj), '-o', probe],
                           input=main_source, text=True, check=True)
            result = subprocess.run([probe])
            if result.returncode == 77:
                return False
            result.check_returncode()
    return True


@cache
def model_flags(compiler: str) -> tuple[str, ...]:
    base = ('-std=c++20', '-O3', '-march=native')
    candidates: list[tuple[str, ...]] = [base]
    # On x86_64, prefer narrower ISA fallbacks before disabling SLP:
    #   1) -mno-avx512vl keeps 512-bit AVX-512F + AVX2 while avoiding LLVM 23.1.7
    #      AVX-512VL <2 x i64> swap->vpbroadcastq miscompilations;
    #   2) -mno-avx512f preserves AVX2 SLP vectorization on Zen 4 while avoiding
    #      AVX-512F masked-gather, mask-shift, and PR #241420 miscompilations;
    #   3) -fno-slp-vectorize if AVX2 gather still triggers a probe failure.
    if platform.machine() in ('x86_64', 'AMD64'):
        candidates.append((*base, '-mno-avx512vl'))
        candidates.append((*base, '-mno-avx512f'))
    candidates.append((*base, '-fno-slp-vectorize'))
    with tempfile.TemporaryDirectory(prefix='grhsim-compiler-') as folder:
        tmp = Path(folder)
        for flags in candidates:
            if _passes_backend_probes(compiler, flags, tmp):
                return flags
    raise RuntimeError(f'{compiler}: failed backend soundness probes even with -fno-slp-vectorize')


@cache
def schedule_cmov_flags(compiler: str) -> tuple[str, ...]:
    """Check the selected ISA and LLVM option together before compiling the model."""
    if platform.machine() not in ('x86_64', 'AMD64') or not compiler_is_clang(compiler):
        raise ValueError('--pgo-stage2-keep-cmov requires x86-64 Clang')
    extra = ('-mllvm', '-x86-cmov-converter=false')
    flags = model_flags(compiler) + extra
    with tempfile.TemporaryDirectory(prefix='grhsim-cmov-') as folder:
        if not _passes_backend_probes(compiler, flags, Path(folder)):
            raise RuntimeError(f'{compiler}: --pgo-stage2-keep-cmov failed backend probes')
    return extra
