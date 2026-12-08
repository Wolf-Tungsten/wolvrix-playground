"""Native model flags for the host compiler and ISA."""
from functools import cache
from pathlib import Path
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


@cache
def model_flags(compiler: str) -> tuple[str, ...]:
    flags = ('-std=c++20', '-O3', '-march=native')
    # LLVM dcf27893d836 fixes an 8-bit mask right shift that reads bits from
    # inactive lanes. Check the backend in use, including vendor backports.
    source = r'''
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
    with tempfile.TemporaryDirectory(prefix='grhsim-compiler-') as folder:
        probe = Path(folder)/'mask-shift'
        subprocess.run([compiler, *flags, '-x', 'c++', '-', '-o', probe],
                       input=source, text=True, check=True)
        result = subprocess.run([probe])
        if result.returncode == 77:
            return (*flags, '-fno-slp-vectorize')
        result.check_returncode()
    return flags
