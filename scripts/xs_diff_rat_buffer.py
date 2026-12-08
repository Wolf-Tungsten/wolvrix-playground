"""Bind the DefaultConfig RenameTableWrapper.diffRatBuffer instance to its behavioral C++ model."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

from grhsim_compiler import model_flags

IMPLEMENTATION = 'diff-rat-indexed-v1'
MODEL = Path(__file__).resolve().parents[1] / 'tools/diff_rat_buffer'
PARENT = 'RenameTableWrapper'
TABLE = 'DiffRatStateBuffer'
DATA_BANK = 'diff_rat_state_bank_640x776'
TAG_BANK = 'stateBankTags_640x3'
TABLE_SHA256 = '3245329824ba97b58d837eddb96ffd1bdfc15cddaba870e9231c7530a07d3e3a'
DATA_BANK_SHA256 = '96fc37d014a428f1073d192af8d066e893316225e6c04b1ce0a554b2095f564e'
TAG_BANK_SHA256 = '2a72727851841620c9b93af5f83e6fa58b1d64011ed4cb455148a35af2a9cfbb'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wrapper(table_source):
    header = re.search(r'^module ' + TABLE + r'\(\n.*?^\);\n', table_source, re.M | re.S)
    if header is None:
        raise ValueError('missing DiffRatStateBuffer port declarations')
    return header[0].replace('module ' + TABLE + '(', 'module XsDiffRatStateBuffer(', 1) + (MODEL / 'wrapper.sv').read_text()


def experiment_inputs(files, dest, compiler):
    paths = {}
    for name in (PARENT, TABLE, DATA_BANK, TAG_BANK):
        matches = [p for p in files if p.name == name + '.sv']
        if len(matches) != 1:
            raise ValueError(f'expected one split {name}.sv in the DiffRatStateBuffer inputs')
        paths[name] = matches[0]
    if (digest(paths[TABLE]) != TABLE_SHA256 or
            digest(paths[DATA_BANK]) != DATA_BANK_SHA256 or
            digest(paths[TAG_BANK]) != TAG_BANK_SHA256):
        raise ValueError('unsupported DiffRatStateBuffer or bank implementation')
    parent = paths[PARENT].read_text()
    target = '  ' + TABLE + ' diffRatBuffer ('
    if parent.count(target) != 1:
        raise ValueError('expected one RenameTableWrapper.diffRatBuffer instance')
    # Preserve the original RTL instance when register randomization is requested.
    selection = ('`ifdef RANDOMIZE_REG_INIT\n' + target + '\n`else\n'
                 '  XsDiffRatStateBuffer diffRatBuffer (\n`endif')
    dest.mkdir(parents=True, exist_ok=True)
    sv = dest / (PARENT + '.sv')
    sv.write_text(parent.replace(target, selection, 1) + '\n' + wrapper(paths[TABLE].read_text()))
    obj = dest / 'diff_rat_buffer.o'
    archive = dest / 'libxs_diff_rat_buffer.a'
    cpp = MODEL / 'diff_rat_buffer.cpp'
    subprocess.run([compiler, *model_flags(str(compiler)), '-fPIC', '-c', cpp, '-o', obj], check=True)
    subprocess.run(['ar', 'rcs', archive, obj], check=True)
    manifest = dict(implementation=IMPLEMENTATION,
                    parent_sha256=digest(paths[PARENT]),
                    table_sha256=TABLE_SHA256,
                    data_bank_sha256=DATA_BANK_SHA256,
                    tag_bank_sha256=TAG_BANK_SHA256,
                    bound_sha256=digest(sv),
                    cpp_sha256=digest(cpp),
                    wrapper_sha256=digest(MODEL / 'wrapper.sv'),
                    archive_sha256=digest(archive))
    (dest / 'binding.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return [sv if p == paths[PARENT] else p for p in files]
