"""Emit side-effect adapters for the generated write-buffer wrappers."""
from pathlib import Path


def emit(schemas, dest):
    lines = [
        '#include "model.hpp"',
        '#ifdef XS_BPU_STANDARD_DPI',
        '#include "svdpi.h"',
        '#include <unordered_map>',
        '#include <mutex>',
        '#endif',
        'namespace xs_bpu {'
    ]
    for spec in schemas.values():
        name = spec['name']
        request_width = 1 + spec['rows'] * (3 + spec['width'])
        response_width = spec['rows'] * (1 + spec['width'])
        lines.extend([
            '#ifdef XS_BPU_STANDARD_DPI',
            f'extern "C" void xs_buffer_{name}(const svBitVecVal* request, svBitVecVal* response) {{',
            f'    using Request = Bits<{request_width}>;',
            f'    using Buffer = WriteBuffer<{name}Layout>;',
            '    static std::unordered_map<svScope, Buffer> instances;',
            '    static std::mutex mutex;',
            '    std::lock_guard guard(mutex);',
            '    Buffer& buffer = instances[svGetScope()];',
            f'    buffer.advance(get_bits<{request_width}>(request, 0));',
            f'    for (unsigned i=0; i<{(response_width + 31)//32}; ++i)',
            '        response[i] = uint32_t(buffer.output >> (32*i));',
            '}',
            '#else',
            f'extern "C" void xs_buffer_{name}(const std::array<uint64_t, {(request_width+63)//64}>&,',
            f'                                  std::array<uint64_t, {(response_width+63)//64}>*) {{}}',
            '#endif'
        ])
    lines.append('}')
    (dest/'buffer_dpi.cpp').write_text('\n'.join(lines)+'\n')
