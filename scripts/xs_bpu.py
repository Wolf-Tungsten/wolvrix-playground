"""Select the RTL or handwritten BPU at the fixed DefaultConfig public interface."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import subprocess
import sys
from pathlib import Path


@dataclass(frozen=True)
class Port:
    direction: str
    name: str
    width: int


def interface(source: str) -> list[Port]:
    header = re.search(r'^module Bpu\(\n(.*?)^\);', source, re.M | re.S)
    if header is None:
        raise ValueError('expected a split CIRCT Bpu.sv')
    ports = []
    for line in header[1].strip('\n').splitlines():
        field = re.fullmatch(r'\s*(input|output)\s+(?:\[(\d+):0\]\s+)?(\w+),?', line)
        if field is None:
            raise ValueError(f'unsupported Bpu port declaration: {line}')
        ports.append(Port(field[1], field[3], int(field[2] or 0) + 1))
    layout = '\n'.join(f'{p.direction} {p.name} {p.width}' for p in ports)
    if hashlib.sha256(layout.encode()).hexdigest() != PORT_SIGNATURE:
        raise ValueError('Bpu ports differ from the single-core DefaultConfig interface')
    return ports


PORT_SIGNATURE = 'd36ee1f3a016776a0ede2322a87cba3e4109ec2e857f331c4804326fabf5c342'
CXX_IMPLEMENTATION = 'chisel-cmodel-v2'

# Only LogPerfEndpoint inputs may be disconnected. A new functional XMR must
# fail elaboration or be diagnosed here rather than silently becoming zero.
PROBE = re.compile(
    r'(\.(?:perfCnt_bore|enable_bore|x1_bore)(?:_\d+)?\s*\()'
    r'SimTop\.cpu\.l_soc\.core_with_l2\.core\.frontend\.inner_bpu\.[\w.$]+(\))'
)


def disable_probes(source: str) -> str:
    instance = re.search(r'^  LogPerfEndpoint logEndpoint \(.*?^  \);', source, re.S | re.M)
    if instance is None:
        raise ValueError('missing LogPerfEndpoint in SimTop')
    patched, count = PROBE.subn(r"\g<1>'0\2", instance[0])
    result = source[:instance.start()] + patched + source[instance.end():]
    if count != 2040 or '.inner_bpu.' in result:
        raise ValueError(f'unexpected BPU probe layout in SimTop ({count} recognized)')
    return result


def experiment_inputs(files: list[Path], dest: Path, mode: str, compiler: str | None = None) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    bpu, = (f for f in files if f.name == 'Bpu.sv')
    top, = (f for f in files if f.name == 'SimTop.sv')
    if mode != 'cpp':
        interface(bpu.read_text())
    patched = dest / 'SimTop.sv'
    patched.write_text(disable_probes(top.read_text()))
    replaced = {top:patched}
    if mode == 'cpp':
        binding = Path(__file__).resolve().parents[1] / 'tools/bpu/cmodel/bind.py'
        command = [sys.executable, binding, '--rtl', bpu.parent, '--output', dest]
        if compiler:
            command.extend(['--compiler', compiler])
        subprocess.run(command, check=True)
        replaced[bpu] = dest / 'Bpu.sv'
    return [replaced.get(f,f) for f in files]
