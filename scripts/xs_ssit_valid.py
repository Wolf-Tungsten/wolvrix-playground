"""Bind only the frozen SSIT valid_array instance to its behavioral model."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

from grhsim_compiler import model_flags

MODEL = Path(__file__).resolve().parents[1] / 'tools/ssit_valid'
TABLE = 'SyncDataModuleTemplate__1024entry'
BANK = 'DataModule__64entry'
TABLE_SHA256 = '4ce2cdc7ade2d8fbc8adabc658d682d9d23ccecb107aa702a437a1fc126f1e10'
BANK_SHA256 = '4bbeee8a61f724ab4a20ca6253d8ff57aa1ba92a928bb4525913de4fcfa49fa6'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wrapper(table_source):
    header = re.search(r'^module ' + TABLE + r'\(\n.*?^\);\n', table_source, re.M | re.S)
    if header is None:
        raise ValueError('missing SSIT valid-array port declarations')
    return header[0].replace('module ' + TABLE + '(', 'module XsSsitValidArray(', 1) + (MODEL / 'wrapper.sv').read_text()


def experiment_inputs(files, dest, compiler):
    paths = {}
    for name in ('SSIT', TABLE, BANK):
        matches = [p for p in files if p.name == name + '.sv']
        if len(matches) != 1:
            raise ValueError(f'expected one split {name}.sv in the SSIT inputs')
        paths[name] = matches[0]
    if digest(paths[TABLE]) != TABLE_SHA256 or digest(paths[BANK]) != BANK_SHA256:
        raise ValueError('unsupported SSIT valid-array or bank implementation')
    parent = paths['SSIT'].read_text()
    target = '  ' + TABLE + ' valid_array ('
    if parent.count(target) != 1:
        raise ValueError('expected one SSIT.valid_array instance')
    # CIRCT can give the duplicated bank address registers distinct initial
    # values. Preserve the original instance when that simulation mode is used.
    selection = ('`ifdef RANDOMIZE_REG_INIT\n' + target + '\n`else\n'
                 '  XsSsitValidArray valid_array (\n`endif')
    dest.mkdir(parents=True, exist_ok=True)
    sv = dest / 'SSIT.sv'
    sv.write_text(parent.replace(target, selection, 1) + '\n' + wrapper(paths[TABLE].read_text()))
    obj = dest / 'valid_array.o'
    archive = dest / 'libxs_ssit_valid.a'
    cpp = MODEL / 'valid_array.cpp'
    subprocess.run([compiler, *model_flags(str(compiler)), '-fPIC', '-c', cpp, '-o', obj], check=True)
    subprocess.run(['ar', 'rcs', archive, obj], check=True)
    manifest = dict(implementation='ssit-valid-indexed-v1', parent_sha256=digest(paths['SSIT']),
                    table_sha256=TABLE_SHA256, bank_sha256=BANK_SHA256, bound_sha256=digest(sv),
                    cpp_sha256=digest(cpp), wrapper_sha256=digest(MODEL / 'wrapper.sv'),
                    archive_sha256=digest(archive))
    (dest / 'binding.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return [sv if p == paths['SSIT'] else p for p in files]
