"""Generate names and bit offsets from the signature-checked public BPU declaration."""
from collections import defaultdict
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Field:
    name: str
    width: int
    offset: int


def layout(fields):
    result, offset = [], 0
    for name, width in fields:
        result.append(Field(name, width, offset))
        offset += width
    return result, offset


def offsets(fields, prefixes=()):
    groups = defaultdict(lambda: defaultdict(dict))
    for pin in fields:
        name = re.sub(r'^(boreChildrenBd_bore|sigFromSrams_bore)_(?!\d+_)', r'\1_0_', pin.name)
        for prefix, group in prefixes:
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
        else:
            group = ''
        parts = name.removeprefix('io_').split('_')
        idx = tuple(int(x) for x in parts if x.isdecimal())
        key = '_'.join(x for x in parts if not x.isdecimal())
        groups[group][key][idx] = pin
    for group, names in groups.items():
        if group:
            yield f'namespace {group} {{'
        for key, members in names.items():
            dims = [1 + max(ix[d] for ix in members) for d in range(len(next(iter(members))))]
            def initializer(ix):
                if len(ix) == len(dims):
                    pin = members.get(ix)
                    return f'{{{pin.offset}, {pin.width}}}' if pin else '{0, 0}'
                return '{' + ', '.join(initializer((*ix, i)) for i in range(dims[len(ix)])) + '}'
            yield f'inline constexpr Pin {key}' + ''.join(f'[{d}]' for d in dims) + ' = ' + initializer(()) + ';'
        if group:
            yield '}'


INPUT_PREFIXES = [('io_fromFtq_train_bits_', 'train'), ('io_fromFtq_redirect_bits_', 'redirect'),
                  ('io_fromFtq_commit_bits_', 'commit'), ('io_ctrl_', 'ctrl'),
                  ('boreChildrenBd_bore_', 'test'), ('sigFromSrams_bore_', 'sram')]
OUTPUT_PREFIXES = [('io_toFtq_meta_bits_resolveMeta_', 'resolve'), ('io_toFtq_meta_bits_redirectMeta_', 'redirect'),
                   ('io_toFtq_meta_bits_commitMeta_', 'commit'), ('io_toFtq_perfMeta_', 'perf'),
                   ('boreChildrenBd_bore_', 'test')]

# State needed by the one public combinational output (train.ready), plus
# the low-phase read enables for gated SRAM clocks.
PUBLISHED = [('s1_valid', 1), ('sramResetDone', 1), ('enableTage', 1), ('enableSc', 1),
             ('normalPc', 7), ('historyBank_0', 16), ('historyBank_1', 16),
             ('oldFold', 2), ('commonValid_0', 1), ('commonValid_1', 1), ('ring', 532)]
LOW = [('fire0', 1), ('fire1', 1), ('pc', 7), ('oldFold', 2), ('predBanks', 16),
       ('trainBanks', 16), ('tageTrain', 1), ('scTrain', 1), ('scTrainBank', 1),
       ('commonValid', 1), ('trainHistory', 1), ('cgen', 210),
       ('scAck', 16), ('scTest', 16)]
