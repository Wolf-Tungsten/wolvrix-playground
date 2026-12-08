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
        ir_obj = folder / 'insert-subvector-order.o'
        probe = folder / 'insert-subvector-order'
        ir_flags = [f for f in flags if not f.startswith('-std=')]
        subprocess.run([compiler, *ir_flags, '-Wno-override-module', '-x', 'ir', '-', '-c', '-o', ir_obj],
                       input=_INSERT_SUBVECTOR_ORDER_IR, text=True, check=True)
        subprocess.run([compiler, '-std=c++20', '-O2', '-x', 'c++', '-', '-x', 'none', str(ir_obj), '-o', probe],
                       input=_INSERT_SUBVECTOR_ORDER_MAIN, text=True, check=True)
        result = subprocess.run([probe])
        if result.returncode == 77:
            return False
        result.check_returncode()
    return True


@cache
def model_flags(compiler: str) -> tuple[str, ...]:
    base = ('-std=c++20', '-O3', '-march=native')
    candidates: list[tuple[str, ...]] = [base]
    # Prefer -mno-avx512f over -fno-slp-vectorize on x86_64 when it passes all
    # backend probes (preserves AVX2 SLP vectorization on Zen 4 while avoiding
    # AVX-512 masked-gather and mask-shift miscompilations). Fall back to
    # -fno-slp-vectorize if AVX2 gather still triggers a probe failure.
    if platform.machine() in ('x86_64', 'AMD64'):
        candidates.append((*base, '-mno-avx512f'))
    candidates.append((*base, '-fno-slp-vectorize'))
    with tempfile.TemporaryDirectory(prefix='grhsim-compiler-') as folder:
        tmp = Path(folder)
        for flags in candidates:
            if _passes_backend_probes(compiler, flags, tmp):
                return flags
    raise RuntimeError(f'{compiler}: failed backend soundness probes even with -fno-slp-vectorize')
