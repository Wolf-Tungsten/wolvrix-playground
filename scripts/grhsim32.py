#!/usr/bin/env python3
"""Build and run the P22D GrhSIM XiangShan simulator."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
from fractions import Fraction
import json
import os
from pathlib import Path
import platform
import queue
import re
import shlex
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import atexit
from contextlib import contextmanager
from grhsim_compiler import compiler_is_clang, model_flags

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
NATIVE = ROOT / 'tools/grhsim32'
NATIVE_BUILD = ROOT / 'ptmp/grhsim32/native-tools'
CHECKPOINT_NAME = 'memory.grhb'
MODEL_SELECTORS = ('bpu_model', 'rob_wb_meta_model', 'ssit_valid_model',
                   'dispatch_model', 'diff_rat_model')


def rtl_model(value):
    if value != 'rtl':
        raise argparse.ArgumentTypeError(f'{value!r} is not supported in this migration (D9). Use rtl.')
    return value


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def read(path):
    return json.loads(path.read_text())


def firrtl_binding_args(bindings):
    if bindings is None:
        return []
    if not isinstance(bindings, list):
        raise ValueError('external_bindings must be a list')

    def fields(value, allowed):
        if not isinstance(value, dict) or value.keys() - set(allowed):
            raise ValueError(f'expected FIRRTL binding fields {", ".join(allowed)}')

    def string(value):
        if not isinstance(value, str):
            raise ValueError('FIRRTL binding names and string values must be strings')
        return value

    args = []
    for binding in bindings:
        fields(binding, ('source_unit', 'module', 'implementation', 'ports'))
        implementation = binding.get('implementation')
        fields(implementation, ('language', 'source_unit', 'name', 'parameters'))
        args += [
            '--firrtl-binding', string(binding.get('source_unit', '')), string(binding.get('module')),
            string(implementation.get('language', 'systemverilog')), string(implementation.get('source_unit', '')),
            string(implementation.get('name')),
        ]
        ports = binding.get('ports', {})
        if not isinstance(ports, dict):
            raise ValueError('FIRRTL binding ports must be a mapping')
        for source, target in ports.items():
            args += ['--firrtl-bind-port', string(source), string(target)]
        parameters = implementation.get('parameters', {})
        if not isinstance(parameters, dict):
            raise ValueError('FIRRTL binding parameters must be a mapping')
        for name, value in parameters.items():
            args += ['--firrtl-bind-parameter', string(name)]
            if isinstance(value, str):
                args += ['string', value]
            elif isinstance(value, float):
                args += ['real', repr(value)]
            else:
                fields(value, ('kind', 'width', 'signed', 'bits', 'text'))
                kind = value.get('kind', 'integer')
                if kind == 'raw_string':
                    args += [kind, string(value.get('text'))]
                elif kind == 'integer':
                    width, signed = value.get('width'), value.get('signed', False)
                    if type(width) is not int or type(signed) is not bool:
                        raise ValueError('FIRRTL integer parameter requires integer width and boolean signed')
                    args += [kind, str(width), '1' if signed else '0', string(value.get('bits'))]
                else:
                    raise ValueError(f'unknown FIRRTL binding parameter kind: {kind!r}')
    return args


def compiler():
    return shutil.which(os.environ.get('CXX', '')) or shutil.which('clang++') or shutil.which('g++')


def cpu_list(value):
    result = set()
    for entry in value.split(','):
        limits = list(map(int, entry.split('-')))
        result.update(range(limits[0], limits[-1] + 1))
    return sorted(result)


def enable_generation_cpus():
    """Use online CPUs allowed by the kernel, including SSH-excluded siblings."""
    try:
        online = cpu_list(Path('/sys/devices/system/cpu/online').read_text().strip())
        os.sched_setaffinity(0, online)
    except OSError:
        pass  # A scheduler/cgroup may forbid broadening this process's mask.


def runtime_cpus(allowed):
    """Prefer one NUMA domain, one sibling per physical core, then fill."""
    choices = []
    nodes = sorted(Path('/sys/devices/system/node').glob('node[0-9]*/cpulist'))
    groups = [sorted(set(cpu_list(p.read_text().strip())) & set(allowed)) for p in nodes]
    groups += [list(allowed)]
    for group in groups:
        selected, cores = [], set()
        for cpu in group:
            topology = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology')
            try:
                key = ((topology / 'physical_package_id').read_text(), (topology / 'core_id').read_text())
            except OSError:
                key = cpu
            if key not in cores:
                selected.append(cpu)
                cores.add(key)
        selected += [cpu for cpu in group if cpu not in selected]
        if len(selected) >= 32:
            choices.append(selected[:32])
    if not choices:
        raise ValueError('the 32-thread flow needs at least 32 available logical CPUs')
    return choices[0]


def solver_groups(cpus, runs=8):
    groups = [[] for _ in range(runs)]
    units = {}
    for cpu in cpus:
        path = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology/thread_siblings_list')
        siblings = tuple(sorted(set(cpu_list(path.read_text().strip())) & set(cpus))) if path.exists() else (cpu,)
        units[siblings] = siblings
    for unit in sorted(units.values()):
        groups[min(range(runs), key=lambda i: (len(groups[i]), i))].extend(unit)
    return [group or [cpus[i % len(cpus)]] for i, group in enumerate(groups)]


_STALE_SCRATCH_RE = re.compile(r'^grhsim32-compile-(\d+)-')


def _sweep_stale_compile_scratch(*roots: Path) -> int:
    """Remove orphaned grhsim32-compile-<pid>-* dirs left by SIGKILLed runs."""
    if not Path('/proc').is_dir():
        return 0
    uid = os.getuid()
    my_pid = os.getpid()
    removed = 0
    seen_roots = set()
    for root in roots:
        if root is None:
            continue
        try:
            resolved = root.resolve()
        except OSError:
            continue
        if resolved in seen_roots or not resolved.is_dir():
            continue
        seen_roots.add(resolved)
        try:
            entries = list(os.scandir(resolved))
        except OSError:
            continue
        for entry in entries:
            m = _STALE_SCRATCH_RE.match(entry.name)
            if m is None:
                continue
            pid = int(m.group(1))
            if pid == my_pid or Path(f'/proc/{pid}').exists():
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if st.st_uid != uid:
                continue
            shutil.rmtree(entry.path, ignore_errors=True)
            removed += 1
    return removed


@contextmanager
def _managed_compile_scratch(scratch_parent: Path | None):
    """Create a temporary compile directory and guarantee cleanup on normal exit, exceptions, and SIGTERM/SIGHUP."""
    prefix = f'grhsim32-compile-{os.getpid()}-'
    temp_dir = tempfile.TemporaryDirectory(prefix=prefix, dir=scratch_parent)
    scratch_path = Path(temp_dir.name)

    def cleanup_now():
        shutil.rmtree(scratch_path, ignore_errors=True)

    atexit.register(cleanup_now)
    saved_handlers = {}
    if threading.current_thread() is threading.main_thread():
        def handle_signal(signum, frame):
            cleanup_now()
            prev = saved_handlers.get(signum)
            if callable(prev):
                prev(signum, frame)
            raise SystemExit(128 + signum)

        for sig in (signal.SIGTERM, signal.SIGHUP):
            try:
                saved_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, handle_signal)
            except (OSError, ValueError):
                pass
    try:
        yield scratch_path
    finally:
        for sig, prev in saved_handlers.items():
            try:
                signal.signal(sig, prev)
            except (OSError, ValueError):
                pass
        atexit.unregister(cleanup_now)
        temp_dir.cleanup()
        cleanup_now()


def align_object(path, objcopy):
    data = bytearray(path.read_bytes())
    if data[:6] != b'\x7fELF\x02\x01':
        raise ValueError('64-bit little-endian ELF model objects are required')
    offset = struct.unpack_from('<Q', data, 40)[0]
    size, count, _ = struct.unpack_from('<HHH', data, 58)
    if size < 56:
        raise ValueError('unexpected ELF64 section header entry size')
    changed = False
    for i in range(count):
        base = offset + i * size
        sh_flags = struct.unpack_from('<Q', data, base + 8)[0]
        sh_size = struct.unpack_from('<Q', data, base + 32)[0]
        sh_addralign = struct.unpack_from('<Q', data, base + 48)[0]
        if (sh_flags & 4) and sh_size and sh_addralign < 64:
            struct.pack_into('<Q', data, base + 48, 64)
            changed = True
    if changed:
        path.write_bytes(data)


class Pipeline:
    @property
    def xs(self):
        return Path(getattr(self.args, 'xs_source', None) or ROOT / 'testcase/xiangshan').resolve()

    def __init__(self, args):
        self.args = args
        self.performance = bool(getattr(args, 'performance', False))
        self.bpu_model = getattr(args, 'bpu_model', 'rtl')
        self.rob_wb_meta_model = getattr(args, 'rob_wb_meta_model', 'rtl')
        self.ssit_valid_model = getattr(args, 'ssit_valid_model', 'rtl')
        self.dispatch_model = getattr(args, 'dispatch_model', 'rtl')
        self.diff_rat_model = getattr(args, 'diff_rat_model', 'rtl')
        self.build_only = bool(getattr(args, 'build_only', False))
        self.structure_only = bool(getattr(args, 'structure_only', False))
        self.config = read(args.config)
        settings = self.config.get('partition_communication', {})
        if not isinstance(settings, dict):
            raise ValueError('partition_communication must be an object')
        override = getattr(args, 'communication_aware_partition', None)
        self.communication_aware = settings.get('enabled', False) if override is None else override
        if type(self.communication_aware) is not bool:
            raise ValueError('partition_communication.enabled must be boolean')
        if self.communication_aware:
            defaults = read(ROOT / 'config/grhsim32.json').get('partition_communication', {})
            settings = dict(defaults, **settings)
            scale = settings.get('state_edge_word_scale')
            if type(scale) is not int or not 0 <= scale <= 2**32 - 1:
                raise ValueError('state_edge_word_scale must be an unsigned 32-bit integer')
            if settings.get('seed_policy') not in ('balanced', 'communication'):
                raise ValueError('enabled seed_policy must assess total words and both ends: balanced or communication')
        self.communication_settings = settings
        postcut_cfg = self.config.get('postcut_refinement', {})
        if not isinstance(postcut_cfg, dict):
            raise ValueError('postcut_refinement must be an object')
        postcut_override = getattr(args, 'postcut_refine', None)
        self.postcut_refine = bool(postcut_cfg.get('enabled', False) if postcut_override is None else postcut_override)
        local_override = getattr(args, 'postcut_local_refine', None)
        self.postcut_local_refine = bool(postcut_cfg.get('local_refine', True) if local_override is None else local_override)
        fused_override = getattr(args, 'postcut_fused_barrier', None)
        self.postcut_fused_barrier = bool(postcut_cfg.get('fused_barrier', False) if fused_override is None else fused_override)
        pre_bank_override = getattr(args, 'pre_bank_accumulate', None)
        self.pre_bank_accumulate = bool(self.config.get('pre_bank_accumulate', False)
                                        if pre_bank_override is None else pre_bank_override)
        self.allow_known_compute_upper_bounds = getattr(args, 'allow_known_compute_upper_bounds', False)
        self.pgo_calibrate = bool(getattr(args, 'pgo_calibrate', None) or False)
        self.pgo_global_repartition = bool(getattr(args, 'pgo_global_repartition', None) or False)
        raw_pgo_profile = getattr(args, 'pgo_profile', None)
        self.pgo_profile = Path(raw_pgo_profile).resolve() if raw_pgo_profile else None
        raw_pgo_from_stage = getattr(args, 'pgo_from_stage', None)
        self.pgo_from_stage = Path(raw_pgo_from_stage).resolve() if raw_pgo_from_stage else None
        raw_warmup = getattr(args, 'pgo_warmup_cycles', None)
        self.pgo_warmup_cycles = 16000 if raw_warmup is None else int(raw_warmup)
        raw_sample = getattr(args, 'pgo_sample_cycles', None)
        self.pgo_sample_cycles = 84000 if raw_sample is None else int(raw_sample)
        raw_lambda = getattr(args, 'pgo_lambda', None)
        self.pgo_lambda = 0.05 if raw_lambda is None else float(raw_lambda)
        if self.pgo_global_repartition and not self.pgo_calibrate:
            raise ValueError('--pgo-global-repartition requires --pgo-calibrate')
        if (self.pgo_profile is not None or self.pgo_from_stage is not None) and not self.pgo_calibrate:
            raise ValueError('--pgo-profile and --pgo-from-stage require --pgo-calibrate')
        if self.pgo_profile is not None and self.pgo_from_stage is not None:
            raise ValueError('--pgo-profile and --pgo-from-stage are mutually exclusive')
        if self.pgo_calibrate and not self.postcut_refine:
            raise ValueError('--pgo-calibrate requires --postcut-refine')
        if self.pgo_warmup_cycles < 0 or self.pgo_sample_cycles < 1:
            raise ValueError('--pgo-warmup-cycles must be >= 0 and --pgo-sample-cycles must be >= 1')
        if not (0.0 <= self.pgo_lambda <= 1.0):
            raise ValueError('--pgo-lambda must be between 0.0 and 1.0')
        self._viable_seeds = []
        self._isolated_atoms = []
        self._solve_attempts = []
        self.model_option_overrides = {}
        bool_option_map = (
            ('repcut_fuse_load_epoch', 'WOLVRIX_REPCUT_FUSE_LOAD_EPOCH'),
            ('repcut_skip_empty_update', 'WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE'),
            ('sparse_batch_dispatch', 'WOLVRIX_GRHSIM_SPARSE_BATCH_DISPATCH'),
            ('repcut_input_summary', 'WOLVRIX_REPCUT_INPUT_SUMMARY'),
            ('mux1h_table_read', 'WOLVRIX_GRHSIM_MUX1H_TABLE_READ'),
            ('repcut_defer_negedge', 'WOLVRIX_REPCUT_DEFER_NEGEDGE'),
            ('repcut_tsc_timing', 'WOLVRIX_REPCUT_TSC_TIMING'),
            ('repcut_receiver_pull', 'WOLVRIX_REPCUT_RECEIVER_PULL'),
            ('compact_input_changes', 'WOLVRIX_GRHSIM_COMPACT_INPUT_CHANGES'),
            ('repcut_replicate_clock_gate', 'WOLVRIX_REPCUT_REPLICATE_CLOCK_GATE'),
            ('decouple_cold_event_sinks', 'WOLVRIX_GRHSIM_DECOUPLE_COLD_EVENT_SINKS'),
            ('fold_clock_gate', 'WOLVRIX_FOLD_CLOCK_GATE'),
            ('repcut_single_eval_fused', 'WOLVRIX_REPCUT_SINGLE_EVAL_FUSED'),
            ('sparse_commit_dirty', 'WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY'),
            ('postcut_model_np1b', 'WOLVRIX_POSTCUT_MODEL_NP1B'),
        )
        for attr_name, env_key in bool_option_map:
            flag_val = getattr(args, attr_name, None)
            if flag_val is not None:
                self.model_option_overrides[env_key] = '1' if flag_val else '0'
        emit_jobs = getattr(args, 'repcut_emit_jobs', None)
        if emit_jobs is not None:
            if type(emit_jobs) is not int or emit_jobs < 1:
                raise ValueError('--repcut-emit-jobs must be a positive integer')
            self.model_option_overrides['WOLVRIX_REPCUT_EMIT_JOBS'] = str(emit_jobs)
        cfg_cold_dpi = self.config.get('cold_assert_dpi_imports')
        arg_cold_dpi = getattr(args, 'cold_assert_dpi_imports', None)
        raw_cold_dpi = cfg_cold_dpi if arg_cold_dpi is None else arg_cold_dpi
        if raw_cold_dpi is not None:
            if isinstance(raw_cold_dpi, (list, tuple)):
                norm_cold_dpi = ','.join(s.strip() for s in raw_cold_dpi if str(s).strip())
            elif isinstance(raw_cold_dpi, str):
                norm_cold_dpi = ','.join(s.strip() for s in raw_cold_dpi.split(',') if s.strip())
            else:
                raise ValueError('cold_assert_dpi_imports must be a comma-separated string or list of strings')
            self.model_option_overrides['WOLVRIX_GRHSIM_COLD_ASSERT_DPI_IMPORTS'] = norm_cold_dpi
        for raw_kv in (getattr(args, 'model_option', None) or ()):
            if '=' not in raw_kv:
                raise ValueError(f'--model-option must have KEY=VALUE form: {raw_kv!r}')
            key, val = raw_kv.split('=', 1)
            if not key.startswith(('WOLVRIX_GRHSIM_', 'WOLVRIX_REPCUT_', 'WOLVRIX_FOLD_', 'WOLVRIX_POSTCUT_')):
                raise ValueError(f'--model-option only accepts WOLVRIX_GRHSIM_*, WOLVRIX_REPCUT_*, WOLVRIX_FOLD_*, or WOLVRIX_POSTCUT_* keys: {key!r}')
            self.model_option_overrides[key] = val
        if self.model_option_overrides:
            self.config['options'] = dict(self.config.get('options', {}), **self.model_option_overrides)
        raw_objcache = getattr(args, 'objcache', None) or os.environ.get('WOLVRIX_GRHSIM_OBJCACHE')
        self.objcache = Path(raw_objcache).resolve() if raw_objcache else None
        raw_scratch_dir = getattr(args, 'compile_scratch_dir', None) or os.environ.get('WOLVRIX_GRHSIM_SCRATCH_DIR')
        self.compile_scratch_dir = Path(raw_scratch_dir).resolve() if raw_scratch_dir else None
        tmp_override = getattr(args, 'tmp_scratch', None)
        if self.compile_scratch_dir is not None:
            self.tmp_scratch = False
        elif tmp_override is not None:
            self.tmp_scratch = bool(tmp_override)
        elif 'WOLVRIX_GRHSIM_TMP_SCRATCH' in os.environ:
            self.tmp_scratch = os.environ['WOLVRIX_GRHSIM_TMP_SCRATCH'].strip().lower() not in (
                '0', 'false', 'no', 'off')
        else:
            self.tmp_scratch = bool(self.config.get('tmp_scratch', True))
        self.save_raw_json = bool(getattr(args, 'save_raw_json', False))
        self.save_partitioned_json = bool(getattr(args, 'save_partitioned_json', False))
        pch_override = getattr(args, 'pch', None)
        self.enable_pch = True if pch_override is None else bool(pch_override)
        self.seed_portfolio = getattr(args, 'replay_seed_portfolio', None)
        if override is not None:
            self.config['partition_communication'] = dict(settings, enabled=override)
        self.xs_config = getattr(args, 'xs_config', None) or self.config.get('xs_config', 'DefaultConfig')
        default_out = 'grhsim32-perf' if self.performance else 'grhsim32'
        self.out = (args.output or ROOT / 'ptmp/xs' / default_out).resolve()
        self.jobs = args.jobs or len(os.sched_getaffinity(0))
        self.cpus = sorted(os.sched_getaffinity(0))
        if self.performance:
            self.runtime = cpu_list(args.runtime_cpus) if args.runtime_cpus else runtime_cpus(self.cpus)
            if len(self.runtime) != 32:
                raise ValueError('runtime CPUs must name 32 distinct CPUs')
        else:
            self.runtime = None
        self.aslr_off = False
        self.numa = None
        self.cxx = compiler()
        self.cc = shutil.which(os.environ.get('CC', '')) or shutil.which('clang') or shutil.which('gcc')
        self.host_cxx = shutil.which('g++') or self.cxx
        self.host_cc = shutil.which('gcc') or self.cc
        self.ar = shutil.which('llvm-ar') or shutil.which('ar')
        self.objcopy = shutil.which('llvm-objcopy') or shutil.which('objcopy')
        if not all((self.cxx, self.cc, self.ar, self.objcopy)):
            raise ValueError('a C/C++20 compiler, ar and objcopy must be installed')
        self.frontend_only = getattr(args, 'frontend_only', False)
        self.initial_graph_only = getattr(args, 'initial_graph_only', False)
        self.stage1_only = getattr(args, 'stage1_only', False)
        self.resume = getattr(args, 'resume', False)
        self.stage_deadline = getattr(args, 'stage_deadline', None)
        self.frontend_tool = getattr(args, 'frontend_tool', None)
        manifest = getattr(args, 'firrtl_manifest', None)
        self.firrtl_manifest = manifest.resolve() if manifest else None
        self.firrtl_input = self.firrtl_manifest is not None or (
            (self.resume or getattr(args, 'run_only', False)) and (self.out / 'firrtl-sources.json').is_file())
        self.build = Path(os.environ.get('GRHSIM32_NATIVE_BUILD') or NATIVE_BUILD).resolve()
        self.bin = self.build / 'bin'
        self.frontend = self.frontend_tool.absolute() if self.frontend_tool else self.bin / 'grhsim32_frontend'
        if self.frontend_tool and not (self.frontend.is_file() and os.access(self.frontend, os.X_OK)):
            raise ValueError(f'frontend executable is unavailable: {self.frontend}')
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(('WOLVRIX_GRHSIM_', 'WOLVRIX_REPCUT_', 'WOLVRIX_REPLAY_', 'WOLVRIX_ACTIVITY_',
                                         'WOLVRIX_FOLD_', 'WOLVRIX_POSTCUT_',
                                         'XS_REPCUT_', 'WOLVI_REPCUT_', 'EMU_', 'REPCUT_CODEPAGE_'))
                    and k not in ('LD_PRELOAD', 'LD_LIBRARY_PATH', 'MAKEFLAGS', 'MFLAGS')}
        self.env.update(self.config['options'])
        self.env['LC_ALL'] = 'C'
        self.env['NOOP_HOME'] = str(self.xs)

    def _runtime_env(self, timing_path=None, trace=None):
        env = dict(self.env, XS_EMU_THREADS='32',
                   WOLVI_REPCUT_PIN_THREADS='1' if self.performance else '0')
        if self.performance:
            preload = str(self.build / 'libgrhsim32_collapse_retry.so') + ':' + str(
                self.build / 'libgrhsim32_codepage.so')
            env.update(LD_PRELOAD=preload,
                       REPCUT_CODEPAGE_MODE=self.args.codepages,
                       XS_REPCUT_STEP_TIMING='1',
                       WOLVI_GRHSIM_CODE_HUGEPAGE='0')
        if timing_path is not None:
            env['WOLVI_REPCUT_TIMING_JSONL'] = str(timing_path)
        if trace is not None:
            env['REPCUT_CYCLE_TRACE_FILE'] = str(trace)
        return env

    def _runtime_prefix(self):
        if not self.performance:
            return []
        command = []
        if self.aslr_off:
            command += ['setarch', platform.machine(), '-R']
        if self.numa is not None and shutil.which('numactl'):
            command = ['numactl', f'--preferred={self.numa}', *command]
        command = ['taskset', '-c', ','.join(map(str, self.runtime)), *command]
        return command

    def _runtime_command(self, binary, cycles, timing_path=None, trace=None):
        env = self._runtime_env(timing_path=timing_path, trace=trace)
        command = self._runtime_prefix()
        if self.performance:
            command += ['env', 'LD_PRELOAD=' + env['LD_PRELOAD'],
                        'REPCUT_CODEPAGE_MODE=' + env['REPCUT_CODEPAGE_MODE']]
        command += [
            str(binary), '-i', str(self.args.image.resolve()), '--diff', str(self.args.nemu.resolve()),
            '-b', '0', '-e', '0', '-C', str(cycles)]
        if self.performance:
            # Keep preload/code-page variables after taskset/numactl/setarch;
            # the helpers themselves must run with the ordinary environment.
            env = dict(env)
            env.pop('LD_PRELOAD')
            env.pop('REPCUT_CODEPAGE_MODE')
        return command, env

    def run_command(self, command, log, env=None, cwd=ROOT):
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('w') as stream:
            result = subprocess.run(list(map(str, command)), cwd=cwd, env=env or self.env,
                                    stdout=stream, stderr=subprocess.STDOUT, check=False)
            if result.returncode:
                raise RuntimeError(f'command exited {result.returncode}; log: {log}')

    def stage(self, name):
        print('[grhsim32] ' + name, flush=True)
        save(self.out / 'progress.json', dict(stage=name, time=time.time()))

    def build_stage(self, name):
        if self.stage_deadline is not None and time.time() >= self.stage_deadline:
            self.stage('paused before ' + name)
            raise SystemExit('Stage deadline reached. Rerun with --resume to continue.')
        self.stage(name)

    def keep_incomplete(self, folder):
        if self.resume and folder.exists():
            folder.rename(folder.with_name(f'{folder.name}.incomplete-{time.time_ns()}'))

    def use_prebuilt_tools(self):
        reuse = self.args.prebuilt_tools.resolve()
        self.build = reuse / 'native-tools'
        self.bin = self.build / 'bin'
        self.solver = reuse / 'solver-build/mt-kahypar/application/MtKaHyPar'
        self.solver_config = reuse / 'solver-source/config/default_preset.ini'
        tools = ['initial_graph', 'partition', 'score', 'postcut_refine', 'pgo_calibrate']
        if not self.resume and self.frontend_tool is None:
            tools.append('frontend')
            self.frontend = self.bin / 'grhsim32_frontend'
        for path in (self.solver, *(self.bin / f'grhsim32_{tool}' for tool in tools)):
            if not path.is_file() or not os.access(path, os.X_OK):
                raise ValueError(f'prebuilt executable is unavailable: {path}')
        if not self.solver_config.is_file():
            raise ValueError(f'solver preset is unavailable: {self.solver_config}')
        self.stage(f'use prebuilt native tools and solver from {reuse}')

    def build_frontend(self):
        self.stage('build native frontend from source')
        target = 'grhsim32_frontend_tools' if self.frontend_only or self.initial_graph_only else 'grhsim32_tools'
        self.run_command(['make', '--no-print-directory', 'build_grhsim32_frontend',
                          f'GRHSIM32_NATIVE_BUILD={self.build}', f'GRHSIM32_NATIVE_JOBS={self.jobs}',
                          f'GRHSIM32_NATIVE_TARGET={target}',
                          f'CC={self.cc}', f'CXX={self.cxx}', 'SKIP_WOLF_ENV_CHECK=1'],
                         self.out / 'logs/tools-build.log')

    def build_solver(self):
        self.stage('build multi-constraint solver from pinned source')
        source = ROOT / 'ptmp/grhsim32/deps/mt-kahypar'
        if not (source / '.git').exists():
            source.mkdir(parents=True, exist_ok=True)
            self.run_command(['git', 'init', source], self.out / 'logs/solver-init.log')
            self.run_command(['git', '-C', source, 'remote', 'add', 'origin', self.config['solver']['repository']],
                             self.out / 'logs/solver-remote.log')
        if not (source / 'CMakeLists.txt').exists():
            self.run_command(['git', '-C', source, 'fetch', '--depth=1', self.config['solver']['repository'],
                              self.config['solver']['revision']],
                             self.out / 'logs/solver-fetch.log')
            self.run_command(['git', '-C', source, 'checkout', '--detach', 'FETCH_HEAD'],
                             self.out / 'logs/solver-checkout.log')
        patch_marker = source / '.grhsim32-fallback-applied'
        if not patch_marker.exists():
            self.run_command(['git', '-C', source, 'apply', NATIVE / 'mt-kahypar-fallback.patch'],
                             self.out / 'logs/solver-patch.log')
            patch_marker.touch()
        solver_build = source.parent / 'solver-build-host'
        self.run_command(['make', '--no-print-directory', 'build_grhsim32_solver',
                          f'GRHSIM32_SOLVER_SOURCE={source}', f'GRHSIM32_SOLVER_BUILD={solver_build}',
                          f'GRHSIM32_NATIVE_JOBS={self.jobs}', f'CC={self.host_cc}', f'CXX={self.host_cxx}',
                          'SKIP_WOLF_ENV_CHECK=1'],
                         self.out / 'logs/solver-build.log')
        self.solver = solver_build / 'mt-kahypar/application/MtKaHyPar'
        self.solver_config = source / 'config/default_preset.ini'

    def frontend_command(self):
        command = [self.frontend, self.memory_checkpoint(), self.config['top']]
        if self.save_raw_json:
            command += ['--save-raw-json', self.out / 'raw.json']
        if not self.firrtl_input:
            memory = self.config['memory']
            target_file = self.out / 'memory.txt'
            target_file.write_text(''.join(name + '\n' for name in memory['targets']))
            command += ['--mem-to-reg', target_file, memory['row_limit']]
        return command

    def read_firrtl_manifest(self):
        from xs_firrtl_inputs import normalize_manifest
        return normalize_manifest(self.firrtl_manifest, top=self.config['top'])

    def check_firrtl_manifest(self, source_record):
        if self.firrtl_manifest is not None:
            if not source_record.is_file() or read(source_record) != self.read_firrtl_manifest():
                raise ValueError('FIRRTL manifest differs from the existing checkpoint')

    def firrtl_inputs(self):
        self.stage('prepare mixed FIRRTL inputs')
        self.generated = (self.args.generated or self.xs / 'build/generated-src').resolve()
        manifest = self.read_firrtl_manifest()
        options = manifest['firrtl_options']
        command = self.frontend_command()
        command += ['--firrtl-input-root', manifest['input_root']]
        for source in manifest['sources']:
            unit = source.get('unit', '')
            if not isinstance(unit, str):
                raise ValueError('FIRRTL source unit must be a string')
            command += ['--firrtl-source', source['language'], unit, source['path']]
        scalars = {
            'expected_version': '--firrtl-version',
            'lower_threads': '--firrtl-lower-threads',
            'init_policy': '--firrtl-init-policy',
            'invalid_policy': '--firrtl-invalid-policy',
        }
        lists = {
            'enabled_layers': '--firrtl-enabled-layer',
            'annotation_files': '--firrtl-annotation-file',
            'resource_roots': '--firrtl-resource-root',
        }
        unknown_options = sorted(options.keys() - scalars.keys() - lists.keys() - {'node_annotations'})
        if unknown_options:
            raise ValueError(f'unknown FIRRTL manifest options: {", ".join(unknown_options)}')
        if 'expected_version' in options and not isinstance(options['expected_version'], str):
            raise ValueError('expected_version must be a string')
        for key, flag in scalars.items():
            if key in options:
                command += [flag, options[key]]
        for key, flag in lists.items():
            values = options.get(key, [])
            if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
                raise ValueError(f'{key} must be a list of strings')
            for value in values:
                command += [flag, value]
        if not options.get('node_annotations', True):
            command.append('--firrtl-no-node-annotations')
        command += firrtl_binding_args(manifest.get('external_bindings', []))
        save(self.out / 'firrtl-sources.json', manifest)
        (self.out / 'firrtl-generated-dir.txt').write_text(f'{self.generated}\n')
        self.stage('read and lower FIRRTL')
        self.run_command([*command, '--', *manifest.get('slang_args', [])], self.out / 'logs/frontend.log')

    def inputs(self):
        if self.firrtl_input:
            self.firrtl_inputs()
            return
        self.stage('prepare Verilog inputs')
        self.generated = (self.args.generated or self.xs / 'build/generated-src').resolve()
        rtl = self.args.rtl.resolve() if self.args.rtl else None
        if self.args.filelist:
            files = [Path(line).resolve() for line in self.args.filelist.read_text().splitlines()
                     if line.strip() and not line.lstrip().startswith('//')]
            if rtl is None and files:
                rtl = files[0].parent
        else:
            if rtl is None:
                (self.xs / 'build').mkdir(parents=True, exist_ok=True)
                self.run_command(['make', '-C', self.xs, 'sim-verilog',
                                  f'BUILD_DIR={self.out / "rtl"}', f'CONFIG={self.xs_config}',
                                  'NUM_CORES=1', 'RTL_SUFFIX=sv'],
                                 self.out / 'logs/rtl.log')
                rtl = self.out / 'rtl/rtl'
                if not (self.generated / 'DifftestMacros.svh').exists():
                    self.generated = self.out / 'rtl/generated-src'
            common = self.xs / 'difftest/src/test/vsrc/common'
            files = sorted({p for folder in (rtl, common) for p in folder.rglob('*') if p.suffix in ('.sv', '.v')})
        if not files:
            raise ValueError('no Verilog sources found')
        filelist = self.out / 'input.f'
        filelist.write_text(''.join(str(p) + '\n' for p in files))
        extra = shlex.split(self.args.read_args.read_text()) if self.args.read_args else [
            '-I', str(rtl), '-I', str(self.generated),
            '-I', str(self.xs / 'difftest/src/test/vsrc/common'), '-D', 'DIFFTEST']
        self.stage('read, lower Verilog and convert configured memories')
        self.run_command([*self.frontend_command(), '--', '-f', filelist, *extra],
                         self.out / 'logs/frontend.log')

    def memory_checkpoint(self):
        return self.out / CHECKPOINT_NAME

    def extract_initial_graph(self):
        folder = self.out / 'initial_graph'
        graph_command = [self.bin / 'grhsim32_initial_graph', self.memory_checkpoint(), folder, 'clock']
        if self.allow_known_compute_upper_bounds:
            graph_command.append('--allow-known-compute-upper-bounds')
        if self.pre_bank_accumulate:
            graph_command.append('--pre-bank-accumulate')
        if self.postcut_refine:
            graph_command.extend(['--export-postcut-model', str(folder / 'postcut_model.bin')])
            if self.pgo_calibrate:
                graph_command.extend(['--export-postcut-op-table', str(folder / 'postcut_op_table.bin')])
        if self.communication_aware:
            scale = self.communication_settings['state_edge_word_scale']
            graph_command.extend(['--state-edge-scale', str(scale)])
        eps_fraction = Fraction(str(self.config['epsilon']))
        if eps_fraction != Fraction(5, 100):
            graph_command.extend(['--epsilon', f'{eps_fraction.numerator}/{eps_fraction.denominator}'])
        graph_ready = folder / '.complete'
        if not (self.resume and graph_ready.is_file()):
            self.build_stage('extract fresh six-axis graph from current RTL')
            self.keep_incomplete(folder)
            self.run_command(graph_command, self.out / 'logs/initial-graph.log')
            if self.pgo_calibrate:
                (folder / '.pgo-origins').touch()
            if self.resume:
                graph_ready.touch()
        return folder

    def solve(self):
        from repcut_grhsim_isolated_initial import read_weights, reduce_graph, select_oversized, restore_labels
        folder = self.extract_initial_graph()
        eps_fraction = Fraction(str(self.config['epsilon']))
        graph = folder / 'initial.hgr'
        reduced = folder / 'reduced.hgr'
        isolation_meta = folder / 'isolation.json'
        if reduced.exists() and isolation_meta.exists():
            isolation = read(isolation_meta)
            isolated = isolation['isolated']
        else:
            _, weights = read_weights(graph)
            isolated = select_oversized(weights, 32, eps_fraction)
            isolation = reduce_graph(graph, reduced, isolated)
            del weights
        self.build_stage('solve eight independent initial assignments')
        groups = solver_groups(self.cpus, self.config['solver_runs'])

        if self.seed_portfolio:
            frozen = Path(self.seed_portfolio).resolve()
            with graph.open('rb') as current, (frozen / 'initial_graph/initial.hgr').open('rb') as previous:
                if hashlib.file_digest(current, 'sha256').digest() != hashlib.file_digest(previous, 'sha256').digest():
                    raise ValueError('saved seed portfolio was solved on a different HGR')

        def one(seed):
            if self.seed_portfolio:
                # Keep the original path in the legacy JSON as well as the original label bytes.
                assignment = frozen / 'solves' / f'seed{seed}' / 'assignment.txt'
                with assignment.open() as stream:
                    labels = [int(line) for line in stream]
                counts = Counter(labels)
                if (len(labels) != isolation['nodes'] or set(counts) != set(range(32)) or
                    any(labels[atom] != lane or counts[lane] != 1 for lane, atom in enumerate(isolated))):
                    raise ValueError(f'invalid frozen partition labels for seed {seed}')
                return dict(seed=seed, assignment=str(assignment), status='pass')
            dest = self.out / 'solves' / f'seed{seed}'
            assignment = dest / 'assignment.txt'
            if self.resume and assignment.is_file():
                return dict(seed=seed, assignment=str(assignment), status='pass')
            self.keep_incomplete(dest)
            dest.mkdir(parents=True)
            prefix = (['taskset', '-c', ','.join(map(str, groups[seed]))]
                      if self.performance else [])
            command = prefix + [self.solver,
                       '-h', reduced, '-k', str(32 - len(isolated)), '-e', self.config['epsilon'],
                       '-o', 'km1', '-p', self.solver_config, '-t', len(groups[seed]), '--seed', seed,
                       '--verbose', '1', '--write-partition-file', '1', '--partition-output-folder', dest]
            try:
                self.run_command(command, dest / 'solver.log')
                emitted = next(dest.glob('*.KaHyPar'))
                labels = restore_labels(list(map(int, emitted.read_text().split())), isolation['nodes'], isolated, 32)
                temporary = assignment.with_suffix('.tmp')
                temporary.write_text(''.join(f'{p}\n' for p in labels))
                temporary.replace(assignment)
                return dict(seed=seed, assignment=str(assignment), status='pass')
            except (RuntimeError, StopIteration, ValueError) as error:
                return dict(seed=seed, status='failed', error=str(error))

        with ThreadPoolExecutor(max_workers=len(groups)) as pool:
            results = list(pool.map(one, range(len(groups))))
        viable = [row for row in results if row['status'] == 'pass']
        if not viable:
            save(self.out / 'solves/result.json', results)
            raise RuntimeError('all solver attempts failed; see solves/seed*/solver.log')
        command = [str(self.bin / 'grhsim32_score'), str(graph), str(len(isolated))]
        if self.communication_aware:
            report_dir = self.out / 'communication-scores'
            cap = self.config.get('max_boundary_bundle_bits', 2048)
            if type(cap) is not int or not 0 <= cap <= 2147483647:
                raise ValueError('invalid physical boundary bundle limit')
            command.extend(['--communication', str(folder), str(cap), str(report_dir)])
        score = subprocess.check_output(command + [row['assignment'] for row in viable], text=True)
        if self.communication_aware:
            from grhsim32_communication import select_static_seed
            for line in score.splitlines():
                metrics = json.loads(line)
                index = metrics.pop('index')
                viable[index].update(metrics, source_attribution=str(report_dir / f'sources-{index}.tsv'))
        else:
            for line in score.splitlines():
                index, value, feasible = map(int, line.split())
                viable[index]['km1'] = value
                viable[index]['capacity_feasible'] = bool(feasible)
        feasible = [row for row in viable if row['capacity_feasible']]
        if not feasible:
            save(self.out / 'solves/result.json', results)
            raise RuntimeError('none of the eight solves met the six-dimensional capacity constraint')
        self._viable_seeds = feasible
        self._isolated_atoms = isolated
        self._solve_attempts = results
        if self.postcut_refine:
            self.build_stage('select and refine Stage-1 assignment')
            cap = self.config.get('max_boundary_bundle_bits', 2048)
            if type(cap) is not int or not 0 <= cap <= 2147483647:
                raise ValueError('invalid physical boundary bundle limit')
            postcut_sel = self.out / 'postcut-seed-selection.json'
            postcut_extra = ['--fused-barrier'] if self.postcut_fused_barrier else []
            self.run_command([self.bin / 'grhsim32_postcut_refine', 'select-seed',
                              folder / 'postcut_model.bin', len(isolated), cap, postcut_sel,
                              *postcut_extra, *[row['assignment'] for row in feasible]],
                             self.out / 'logs/postcut-select.log')
            sel_data = read(postcut_sel)
            for idx, entry in enumerate(sel_data['seeds']):
                feasible[idx]['postcut_objective'] = entry['summary']['objective']
                feasible[idx]['bundled_total_words'] = entry['summary']['bundled_total_words']
            selected = feasible[sel_data['selected_materialized_index']]
            chosen_path = Path(selected['assignment'])
            if self.postcut_local_refine:
                refined_dir = self.out / 'postcut-refined'
                refined_assign = refined_dir / 'assignment.txt'
                self.run_command([self.bin / 'grhsim32_postcut_refine', 'refine',
                                  folder / 'postcut_model.bin', len(isolated), cap,
                                  chosen_path, refined_assign, refined_dir / 'report.json',
                                  *postcut_extra],
                                 self.out / 'logs/postcut-refine.log')
                chosen_path = refined_assign
            save(self.out / 'selection.json', dict(selected=selected, attempts=results, isolated=isolated,
                                                   postcut_refined=self.postcut_local_refine,
                                                   postcut_fused_barrier=self.postcut_fused_barrier,
                                                   retained_assignment=str(chosen_path)))
            if self.pgo_calibrate and self.pgo_profile is not None:
                return self.calibrate_pgo(chosen_path, self.pgo_profile)
            return chosen_path
        if self.communication_aware:
            selected = select_static_seed(feasible, self.communication_settings['seed_policy'])
        else:
            selected = min(feasible, key=lambda row: (row['km1'], row['seed']))
        save(self.out / 'selection.json', dict(selected=selected, attempts=results, isolated=isolated))
        return Path(selected['assignment'])

    def collect_pgo_profile(self, stage1_labels: Path) -> Path:
        from grhsim32_pgo_probe import (
            build_pgo_probe_stage,
            convert_raw_counts_to_pgo_profile,
            parse_part_timing_from_jsonl_or_log,
            subtract_part_timings,
        )
        if self.pgo_from_stage is not None:
            source_stage = self.pgo_from_stage
        else:
            folder = self.out / 'initial_graph'
            origins = folder / '.pgo-origins'
            if not origins.is_file():
                self.build_stage('export frozen PGO operation identities')
                pending = folder / 'postcut_op_table.bin.pending'
                command = [self.bin / 'grhsim32_initial_graph', self.memory_checkpoint(), folder, 'clock',
                           '--export-op-table-only', pending]
                if self.pre_bank_accumulate:
                    command.append('--pre-bank-accumulate')
                self.run_command(command, self.out / 'logs/pgo-op-table.log')
                pending.replace(folder / 'postcut_op_table.bin')
                origins.touch()
            source_stage = self.out / 'stage1'
            self.emit(source_stage, stage1_labels)
        probe_stage = self.out / 'pgo_probe'
        self.build_stage('instrument and run short PGO probe')
        self.keep_incomplete(probe_stage)
        built = build_pgo_probe_stage(
            source_stage,
            probe_stage,
            cxx=self.cxx,
            ar=self.ar,
            objcopy=self.objcopy,
            align_object_fn=align_object,
            harness_fn=self.harness,
            env=self.env,
            jobs=self.jobs,
        )
        pgo_dir = self.out / 'pgo'
        pgo_dir.mkdir(parents=True, exist_ok=True)
        raw_dump = pgo_dir / 'pgo_raw_counts.bin'
        profile_path = pgo_dir / 'pgo_profile.bin'
        total_cycles = self.pgo_warmup_cycles + self.pgo_sample_cycles
        cmd, run_env = self._runtime_command(built['emu'], total_cycles, timing_path=pgo_dir / 'probe.timing.jsonl')
        run_env = dict(
            run_env,
            XS_REPCUT_STEP_TIMING='1',
            WOLVRIX_PGO_RAW_OUT=str(raw_dump),
            WOLVRIX_PGO_WARMUP_CYCLES=str(self.pgo_warmup_cycles),
            WOLVRIX_PGO_SAMPLE_CYCLES=str(self.pgo_sample_cycles),
        )
        self.run_command(cmd, pgo_dir / 'probe.log', env=run_env)

        # Also measure exact uninstrumented -O3 steady-state partition timings T(warmup+sample) - T(warmup)
        # using the already-built clean Stage-1 emu (~1.2 s total, zero extra compilation).
        clean_part_timings = None
        clean_emu = source_stage / 'harness/grhsim-compile/emu'
        if clean_emu.is_file():
            c_end_t = pgo_dir / 'clean_end.timing.jsonl'
            c_end_log = pgo_dir / 'clean_end.log'
            cmd_end, env_end = self._runtime_command(clean_emu, total_cycles, timing_path=c_end_t)
            self.run_command(cmd_end, c_end_log, env=dict(env_end, XS_REPCUT_STEP_TIMING='1'))
            t_end = parse_part_timing_from_jsonl_or_log(c_end_t, c_end_log)
            if t_end is not None:
                if self.pgo_warmup_cycles > 0:
                    c_beg_t = pgo_dir / 'clean_warmup.timing.jsonl'
                    c_beg_log = pgo_dir / 'clean_warmup.log'
                    cmd_beg, env_beg = self._runtime_command(clean_emu, self.pgo_warmup_cycles, timing_path=c_beg_t)
                    self.run_command(cmd_beg, c_beg_log, env=dict(env_beg, XS_REPCUT_STEP_TIMING='1'))
                    t_beg = parse_part_timing_from_jsonl_or_log(c_beg_t, c_beg_log)
                    if t_beg is not None:
                        clean_part_timings = subtract_part_timings(t_end, t_beg)
                else:
                    clean_part_timings = t_end

        summary = convert_raw_counts_to_pgo_profile(
            raw_dump, built['manifest'], profile_path, clean_part_timings=clean_part_timings)
        save(pgo_dir / 'probe-summary.json', summary)
        return profile_path

    def calibrate_pgo(self, stage1_labels: Path, profile_path: Path) -> Path:
        folder = self.out / 'initial_graph'
        pgo_dir = self.out / 'pgo'
        pgo_dir.mkdir(parents=True, exist_ok=True)
        cap = self.config.get('max_boundary_bundle_bits', 2048)
        pgo_model = folder / 'postcut_model_pgo.bin'
        calib_report = pgo_dir / 'calibration-report.json'
        stage1_assign_for_calib = (self.pgo_from_stage / 'assignment.txt'
                                   if (self.pgo_from_stage is not None and (self.pgo_from_stage / 'assignment.txt').is_file())
                                   else stage1_labels)
        calibrated = pgo_dir / '.calibrated'
        if not (self.resume and calibrated.is_file()):
            self.build_stage('calibrate post-cut model from PGO profile')
            self.run_command(
                [self.bin / 'grhsim32_pgo_calibrate', 'calibrate',
                 folder / 'postcut_model.bin', folder / 'postcut_op_table.bin', profile_path,
                 stage1_assign_for_calib, len(self._isolated_atoms), cap, pgo_model, calib_report,
                 '--lambda', str(self.pgo_lambda)],
                self.out / 'logs/pgo-calibrate.log',
            )
            if self.resume:
                calibrated.touch()
        postcut_extra = ['--fused-barrier'] if self.postcut_fused_barrier else []
        prev_selection = read(self.out / 'selection.json') if (self.out / 'selection.json').is_file() else {}
        if self.pgo_global_repartition:
            from repcut_grhsim_isolated_initial import restore_labels
            p2_graph_dir = pgo_dir / 'p2_graph'
            p2_model = p2_graph_dir / 'postcut_model_pgo_p2.bin'
            eps_fraction = Fraction(str(self.config['epsilon']))
            reweight_cmd = [
                self.bin / 'grhsim32_pgo_calibrate', 'reweight-hgr',
                pgo_model, p2_graph_dir,
                '--partitions', '32',
                '--epsilon', f'{eps_fraction.numerator}/{eps_fraction.denominator}',
                '--out-model', p2_model,
            ]
            orig_iso_path = folder / 'isolation.json'
            if orig_iso_path.is_file():
                reweight_cmd.extend(['--preserve-isolation', orig_iso_path])
            p2_graph_ready = p2_graph_dir / '.complete'
            if not (self.resume and p2_graph_ready.is_file()):
                self.build_stage('reweight six-axis HGR from PGO model')
                self.keep_incomplete(p2_graph_dir)
                self.run_command(reweight_cmd, self.out / 'logs/pgo-p2-reweight-hgr.log')
                if self.resume:
                    p2_graph_ready.touch()
            p2_isolation = read(p2_graph_dir / 'isolation_pgo.json')
            p2_isolated = p2_isolation['isolated']
            p2_reduced = p2_graph_dir / 'reduced_pgo.hgr'
            groups = solver_groups(self.cpus, self.config['solver_runs'])

            def solve_p2(seed):
                dest = pgo_dir / 'p2_solves' / f'seed{seed}'
                assignment = dest / 'assignment.txt'
                if self.resume and assignment.is_file():
                    return dict(seed=seed, assignment=str(assignment), status='pass')
                self.keep_incomplete(dest)
                dest.mkdir(parents=True, exist_ok=True)
                prefix = (['taskset', '-c', ','.join(map(str, groups[seed]))]
                          if self.performance else [])
                command = prefix + [self.solver,
                           '-h', p2_reduced, '-k', str(32 - len(p2_isolated)), '-e', self.config['epsilon'],
                           '-o', 'km1', '-p', self.solver_config, '-t', len(groups[seed]), '--seed', seed,
                           '--verbose', '1', '--write-partition-file', '1', '--partition-output-folder', dest]
                try:
                    self.run_command(command, dest / 'solver.log')
                    emitted = next(dest.glob('*.KaHyPar'))
                    labels = restore_labels(
                        list(map(int, emitted.read_text().split())),
                        p2_isolation['nodes'], p2_isolated, 32)
                    temporary = assignment.with_suffix('.tmp')
                    temporary.write_text(''.join(f'{p}\n' for p in labels))
                    temporary.replace(assignment)
                    return dict(seed=seed, assignment=str(assignment), status='pass')
                except (RuntimeError, StopIteration, ValueError) as error:
                    return dict(seed=seed, status='failed', error=str(error))

            self.build_stage('solve eight PGO-reweighted assignments')
            with ThreadPoolExecutor(max_workers=len(groups)) as pool:
                p2_results = list(pool.map(solve_p2, range(len(groups))))
            p2_viable = [row for row in p2_results if row['status'] == 'pass']
            if not p2_viable:
                save(pgo_dir / 'p2_solves/result.json', p2_results)
                raise RuntimeError('all Phase P2 solver attempts failed; see pgo/p2_solves/seed*/solver.log')

            self.build_stage('select and refine PGO-reweighted assignment')
            if self.postcut_local_refine:
                def refine_p2(row):
                    s_dir = Path(row['assignment']).parent
                    ref_a = s_dir / 'refined_assignment.txt'
                    ref_r = s_dir / 'refine-report.json'
                    ready = s_dir / '.refined'
                    if not (self.resume and ready.is_file() and ref_a.is_file() and ref_r.is_file()):
                        self.run_command(
                            [self.bin / 'grhsim32_postcut_refine', 'refine',
                             p2_model, len(p2_isolated), cap,
                             row['assignment'], ref_a, ref_r,
                             *postcut_extra],
                            s_dir / 'refine.log',
                        )
                        if self.resume:
                            ready.touch()
                    return dict(row, refined_assignment=str(ref_a), refine_report=str(ref_r))

                with ThreadPoolExecutor(max_workers=min(len(p2_viable), max(1, self.jobs))) as pool:
                    p2_viable = list(pool.map(refine_p2, p2_viable))
                cand_paths = [row['refined_assignment'] for row in p2_viable]
            else:
                cand_paths = [row['assignment'] for row in p2_viable]

            def select_p2(paths, report, log):
                self.run_command(
                    [self.bin / 'grhsim32_postcut_refine', 'select-seed',
                     p2_model, len(p2_isolated), cap, report,
                     *postcut_extra, *paths],
                    self.out / 'logs' / log,
                )
                return read(report)

            p2_sel = pgo_dir / 'p2-seed-selection.json'
            sel_data = select_p2(cand_paths, p2_sel, 'pgo-p2-postcut-select.log')
            kept_refinement = self.postcut_local_refine
            best = sel_data['selected_materialized_index']
            if kept_refinement and not sel_data['seeds'][best]['summary']['hgr_capacity_feasible']:
                # Local moves optimize the postcut objective and can exceed
                # the same six-axis capacities used by the P2 solver.
                p2_sel.replace(pgo_dir / 'p2-refined-seed-selection.json')
                self.stage('select a capacity-feasible PGO solver assignment')
                sel_data = select_p2([row['assignment'] for row in p2_viable],
                                     p2_sel, 'pgo-p2-raw-select.log')
                kept_refinement = False
                best = sel_data['selected_materialized_index']
            if not sel_data['seeds'][best]['summary']['hgr_capacity_feasible']:
                raise RuntimeError('no PGO-reweighted solver assignment met the six-dimensional capacity constraint')
            for idx, entry in enumerate(sel_data['seeds']):
                p2_viable[idx]['pgo_postcut_objective'] = entry['summary']['objective']
                p2_viable[idx]['pgo_bundled_total_words'] = entry['summary']['bundled_total_words']
            selected = p2_viable[best]
            chosen_path = Path(selected['assignment'])
            if kept_refinement:
                refined_dir = self.out / 'pgo-p2-postcut-refined'
                refined_dir.mkdir(parents=True, exist_ok=True)
                refined_assign = refined_dir / 'assignment.txt'
                shutil.copyfile(selected['refined_assignment'], refined_assign)
                shutil.copyfile(selected['refine_report'], refined_dir / 'report.json')
                chosen_path = refined_assign
            save(self.out / 'selection.json', dict(
                prev_selection,
                stage1_selected=prev_selection.get('selected'),
                stage1_retained_assignment=str(stage1_labels),
                selected=selected,
                attempts=self._solve_attempts,
                isolated=p2_isolated,
                stage1_isolated=self._isolated_atoms,
                p2_attempts=p2_results,
                postcut_refined=kept_refinement,
                postcut_fused_barrier=self.postcut_fused_barrier,
                pgo_calibrated=True,
                pgo_global_repartition=True,
                pgo_peak_part=sel_data['seeds'][best]['summary']['max_part_combined'],
                pgo_profile=str(profile_path),
                pgo_calibration_report=str(calib_report),
                pgo_p2_model=str(p2_model),
                retained_assignment=str(chosen_path),
            ))
            return chosen_path
        if self.postcut_local_refine:
            # Refine the Stage-1 assignment directly under the PGO-calibrated dynamic ledger:
            # preserves Stage-1's clean global boundary topology & untouched-partition objcache hits
            # while surgically draining true runtime peaks into true runtime valleys (proven +4.5%~4.9% over Stage-1).
            refined_dir = self.out / 'pgo-postcut-refined'
            refined_assign = refined_dir / 'assignment.txt'
            self.run_command(
                [self.bin / 'grhsim32_postcut_refine', 'refine',
                 pgo_model, len(self._isolated_atoms), cap,
                 stage1_assign_for_calib, refined_assign, refined_dir / 'report.json',
                 *postcut_extra],
                self.out / 'logs/pgo-postcut-refine.log',
            )
            chosen_path = refined_assign
            selected = prev_selection.get('selected') or (self._viable_seeds[0] if self._viable_seeds else {})
        else:
            pgo_sel = pgo_dir / 'postcut-seed-selection.json'
            self.run_command(
                [self.bin / 'grhsim32_postcut_refine', 'select-seed',
                 pgo_model, len(self._isolated_atoms), cap, pgo_sel,
                 *postcut_extra, *[row['assignment'] for row in self._viable_seeds]],
                self.out / 'logs/pgo-postcut-select.log',
            )
            sel_data = read(pgo_sel)
            for idx, entry in enumerate(sel_data['seeds']):
                self._viable_seeds[idx]['pgo_postcut_objective'] = entry['summary']['objective']
                self._viable_seeds[idx]['pgo_bundled_total_words'] = entry['summary']['bundled_total_words']
            selected = self._viable_seeds[sel_data['selected_materialized_index']]
            chosen_path = Path(selected['assignment'])
        save(self.out / 'selection.json', dict(
            prev_selection,
            stage1_selected=prev_selection.get('selected'),
            stage1_retained_assignment=str(stage1_labels),
            selected=selected,
            attempts=self._solve_attempts,
            isolated=self._isolated_atoms,
            postcut_refined=self.postcut_local_refine,
            postcut_fused_barrier=self.postcut_fused_barrier,
            pgo_calibrated=True,
            pgo_profile=str(profile_path),
            pgo_calibration_report=str(calib_report),
            retained_assignment=str(chosen_path),
        ))
        return chosen_path

    def emit(self, stage, labels):
        emitted = stage / '.emitted'
        pgo_origins = stage.name == 'stage1' and self.pgo_calibrate
        origins = stage / '.pgo-origins'
        if not (self.resume and emitted.is_file() and (not pgo_origins or origins.is_file())):
            self.build_stage('replay and generate ' + stage.name)
            self.keep_incomplete(stage)
            stage.mkdir()
            shutil.copyfile(labels, stage / 'assignment.txt')
            replay = [self.bin / 'grhsim32_partition', 'replay', self.memory_checkpoint(), stage, 32,
                      stage / 'assignment.txt']
            if 'max_boundary_bundle_bits' in self.config:
                cap = self.config['max_boundary_bundle_bits']
                if type(cap) is not int or not 0 <= cap <= 2147483647:
                    raise ValueError('max_boundary_bundle_bits must be between 0 and 2147483647')
                replay.append(str(cap))
            replay += ['--emit-package', stage / 'package']
            if pgo_origins:
                replay.append('--pgo-origins')
            if not self.save_partitioned_json:
                replay.append('--no-store-json')
            emit_env = self.env.copy()
            selection_path = self.out / 'selection.json'
            if stage.name == 'initial' and selection_path.is_file():
                selected = read(selection_path)
                if (selected.get('pgo_global_repartition') and selected.get('postcut_fused_barrier')
                        and str(labels) == selected.get('retained_assignment')):
                    peak = selected.get('pgo_peak_part')
                    # Checkpoints written before the peak was recorded in selection.json.
                    scores_path = self.out / 'pgo/p2-seed-selection.json'
                    if peak is None and scores_path.is_file():
                        scores = read(scores_path)
                        winner = scores['seeds'][scores['selected_materialized_index']]
                        peak = winner['summary'].get('max_part_combined')
                    if peak is not None:
                        emit_env['WOLVRIX_REPCUT_PGO_PEAK_PART'] = str(peak)
            self.run_command(replay, stage / 'replay.log', env=emit_env)
            if pgo_origins:
                origins.touch()
            if self.resume:
                emitted.touch()
        if not (self.resume and (stage / '.linked').is_file()):
            if not (self.resume and (stage / '.compiled').is_file()):
                self.compile(stage)
            else:
                self.link_stage(stage)

    def link_stage(self, stage):
        self.build_stage('link ' + stage.name)
        self.harness(stage)
        if self.resume:
            (stage / '.linked').touch()

    def harness(self, stage):
        archive = stage / 'package/libgrhsim_SimTop.a'
        link_flags = '$(SIM_LDFLAGS) -ldl $(PGO_LDFLAGS) -pthread'
        command = ['make', f'-j{self.jobs}', '-C', self.xs / 'difftest', 'emu-grhsim',
                   f'CC={self.cc}', f'CXX={self.cxx}', f'BUILD_DIR={stage / "harness"}',
                   f'GEN_CSRC_DIR={self.generated}', f'GEN_VSRC_DIR={self.generated}',
                   'NUM_CORES=1', 'WITH_CHISELDB=0', 'WITH_CONSTANTIN=0', 'EMU_THREADS=0', 'EMU_RANDOMIZE=0',
                   'GRHSIM=1', f'GRHSIM_MODEL_DIR={stage / "package"}', f'GRHSIM_MODEL_LIB={archive}',
                   'GRHSIM_COMPILER_FLAGS=', 'GRHSIM_MODEL_CXXFLAGS=' + ' '.join(model_flags(self.cxx)),
                   'EMU_OPTIMIZE=-O3', 'WOLVRIX_GRHSIM_WAVEFORM=0',
                   'GRHSIM_LDFLAGS=' + link_flags, '-o', archive]
        self.run_command(command, stage / 'harness.log')
        return stage / 'harness/grhsim-compile/emu'

    def _run_compile_command(self, command, log):
        # Honor unit-test mocks/spies placed on instance `run_command`.
        if 'run_command' in self.__dict__:
            return self.run_command(command, log)
        result = subprocess.run(list(map(str, command)), cwd=ROOT, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        if result.returncode or result.stdout:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_bytes(result.stdout)
        if result.returncode:
            raise RuntimeError(f'command exited {result.returncode}; log: {log}')

    def compile(self, stage):
        self.build_stage('compile ' + stage.name)
        package, objects = stage / 'package', stage / 'objects'
        objects.mkdir(exist_ok=self.resume)
        names = re.search(r'^SRCS :=(.*)$', (package / 'Makefile').read_text(), re.M)[1].split()
        flags = model_flags(self.cxx)
        use_pch = self.enable_pch and compiler_is_clang(self.cxx)
        pch_unit_re = re.compile(r'^(grhsim_.+_model)_(?:state(?:_[^/]+)?|eval|sched_[^/]+|cold_sinks_[^/]+)\.cpp$')
        include_re = re.compile(rb'^\s*#\s*include\s*"([^"]+)"', re.M)
        header_hashes = {}
        header_includes = {}
        existing_cached_objs = set()
        compiler_sig = b''
        io_workers = max(1, min(self.jobs, 64))

        pkg_meta = {}
        hdr_files = []
        symlink_parent_caches = {}
        if names:
            with os.scandir(package) as pkg_it:
                for entry in pkg_it:
                    try:
                        st = entry.stat()
                    except OSError:
                        continue
                    if not (st.st_mode & 0o100000):
                        continue
                    pkg_meta[entry.name] = (st.st_size, st.st_mtime_ns, st.st_ino, entry.is_symlink())
                    if entry.name.endswith(('.h', '.hpp', '.inc')):
                        hdr_files.append(Path(entry.path))

        tu_digest_cache = {}
        digest_cache_path = package / '.grhsim-tu-digests.json'
        if self.objcache is not None and names:
            if digest_cache_path.is_file():
                try:
                    tu_digest_cache.update(read(digest_cache_path))
                except Exception:
                    pass
            # Also load digest cache from symlinked source package (e.g. wrapper-only incremental stages).
            for name in names:
                meta = pkg_meta.get(name)
                if meta and meta[3]:
                    parent_dir = (package / name).resolve().parent
                    if parent_dir not in symlink_parent_caches:
                        p_cache = parent_dir / '.grhsim-tu-digests.json'
                        symlink_parent_caches[parent_dir] = True
                        if p_cache.is_file():
                            try:
                                for k, v in read(p_cache).items():
                                    tu_digest_cache.setdefault(k, v)
                            except Exception:
                                pass
                    break

            self.objcache.mkdir(parents=True, exist_ok=True)
            cxx_st = Path(self.cxx).resolve().stat()
            objcopy_st = Path(self.objcopy).resolve().stat()
            compiler_sig = json.dumps([str(Path(self.cxx).resolve()), cxx_st.st_size, cxx_st.st_mtime_ns,
                                       str(Path(self.objcopy).resolve()), objcopy_st.st_size, objcopy_st.st_mtime_ns,
                                       flags]).encode()

            def hash_header(hp):
                raw_h = hp.read_bytes()
                return (hp.name, hashlib.sha256(raw_h).hexdigest(),
                        [m.group(1).decode() for m in include_re.finditer(raw_h)])

            if hdr_files:
                with ThreadPoolExecutor(max_workers=min(io_workers, len(hdr_files))) as pool:
                    for hname, hdigest, hincs in pool.map(hash_header, hdr_files):
                        header_hashes[hname] = hdigest
                        header_includes[hname] = hincs

            def scan_bucket(bucket_path):
                try:
                    with os.scandir(bucket_path) as it:
                        return [entry.name for entry in it if entry.name.endswith('.o')]
                except OSError:
                    return []

            buckets = []
            try:
                with os.scandir(self.objcache) as root_it:
                    buckets = [entry.path for entry in root_it if entry.is_dir(follow_symlinks=False)]
            except OSError:
                buckets = []
            if buckets:
                with ThreadPoolExecutor(max_workers=min(io_workers, len(buckets))) as pool:
                    for bucket_names in pool.map(scan_bucket, buckets):
                        existing_cached_objs.update(bucket_names)

        compiled = [None] * len(names)
        src_sizes = [0] * len(names)
        cache_entries = [None] * len(names)
        unit_pch_headers = [None] * len(names)
        updated_tu_digests = {}
        tu_digest_dirty = False
        tu_lock = threading.Lock()

        def inspect_unit(idx):
            nonlocal tu_digest_dirty
            name = names[idx]
            meta = pkg_meta.get(name)
            src_path = package / name
            if meta is None:
                st = src_path.stat()
                meta = (st.st_size, st.st_mtime_ns, st.st_ino, src_path.is_symlink())
            src_size = meta[0]

            if self.objcache is not None:
                cached_rec = tu_digest_cache.get(name)
                if (cached_rec is not None and len(cached_rec) == 5 and
                        cached_rec[0] == meta[0] and cached_rec[1] == meta[1] and cached_rec[2] == meta[2]):
                    src_hex = cached_rec[3]
                    direct_incs = cached_rec[4]
                    src_digest = bytes.fromhex(src_hex)
                    with tu_lock:
                        updated_tu_digests[name] = cached_rec
                else:
                    src_bytes = src_path.read_bytes()
                    src_size = len(src_bytes)
                    src_digest = hashlib.sha256(src_bytes).digest()
                    direct_incs = [m.group(1).decode() for m in include_re.finditer(src_bytes)]
                    rec = [meta[0], meta[1], meta[2], src_digest.hex(), direct_incs]
                    with tu_lock:
                        updated_tu_digests[name] = rec
                        tu_digest_dirty = True

                h = hashlib.sha256(compiler_sig)
                h.update(b'\0SRC:' + name.encode() + b'\0')
                h.update(src_digest)
                seen_hdrs = set()
                stack = list(direct_incs)
                while stack:
                    hn = stack.pop()
                    if hn in seen_hdrs or hn not in header_hashes:
                        continue
                    seen_hdrs.add(hn)
                    stack.extend(header_includes.get(hn, ()))
                for hn in sorted(seen_hdrs):
                    h.update(b'\0HDR:' + hn.encode() + b':' + header_hashes[hn].encode())
                digest = h.hexdigest()
                entry_name = digest + '.o'
                cache_entry = self.objcache / digest[:2] / entry_name
                if entry_name in existing_cached_objs:
                    # Zero-copy objcache hit: reference cached .o directly in objects.rsp.
                    return idx, True, src_size, None, cache_entry
            else:
                cache_entry = None

            pch_hdr = None
            if use_pch:
                m = pch_unit_re.match(name)
                if m is not None:
                    candidate_hdr = m.group(1) + '.hpp'
                    if candidate_hdr in pkg_meta or (package / candidate_hdr).is_file():
                        pch_hdr = candidate_hdr
            return idx, False, src_size, pch_hdr, cache_entry

        cache_hits = 0
        miss_indices = []
        misses_by_pch = {}
        if names:
            if self.objcache is None:
                for idx in range(len(names)):
                    _, _, src_size, pch_hdr, _ = inspect_unit(idx)
                    src_sizes[idx] = src_size
                    unit_pch_headers[idx] = pch_hdr
                    miss_indices.append(idx)
                    if pch_hdr is not None:
                        misses_by_pch.setdefault(pch_hdr, []).append(idx)
            else:
                with ThreadPoolExecutor(max_workers=min(io_workers, len(names))) as pool:
                    for idx, is_hit, src_size, pch_hdr, cache_entry in pool.map(inspect_unit, range(len(names))):
                        src_sizes[idx] = src_size
                        cache_entries[idx] = cache_entry
                        unit_pch_headers[idx] = pch_hdr
                        if is_hit:
                            compiled[idx] = cache_entry
                            cache_hits += 1
                        else:
                            miss_indices.append(idx)
                            if pch_hdr is not None:
                                misses_by_pch.setdefault(pch_hdr, []).append(idx)
                if tu_digest_dirty:
                    try:
                        save(digest_cache_path, updated_tu_digests)
                    except OSError:
                        pass

        active_pch_headers = {hdr: idxs for hdr, idxs in misses_by_pch.items() if len(idxs) >= 2}
        ready_miss_indices = [idx for idx in miss_indices if unit_pch_headers[idx] not in active_pch_headers]
        total_tasks = len(active_pch_headers) + len(miss_indices)

        tmp_root = Path(tempfile.gettempdir())
        _sweep_stale_compile_scratch(tmp_root, self.compile_scratch_dir)
        if self.compile_scratch_dir is not None:
            self.compile_scratch_dir.mkdir(parents=True, exist_ok=True)
            scratch_parent = self.compile_scratch_dir
        elif self.tmp_scratch and tmp_root.is_dir() and os.access(tmp_root, os.W_OK | os.X_OK):
            scratch_parent = tmp_root
        else:
            scratch_parent = objects
        mocked_run = 'run_command' in self.__dict__

        with _managed_compile_scratch(scratch_parent) as scratch:
            make_package = ['make', '--no-print-directory', '--silent', '-f', NATIVE / 'package.mk',
                            f'CXX={self.cxx}', f'AR={self.ar}', f'MODEL_PACKAGE={package}',
                            'MODEL_CXXFLAGS=' + shlex.join(flags)]
            if total_tasks > 0:
                pq = queue.PriorityQueue()
                seq_lock = threading.Lock()
                seq_counter = 0

                def next_seq():
                    nonlocal seq_counter
                    with seq_lock:
                        seq_counter += 1
                        return seq_counter

                for hdr, idxs in sorted(active_pch_headers.items(),
                                        key=lambda kv: (-max(src_sizes[i] for i in kv[1]), kv[0])):
                    max_sz = max(src_sizes[i] for i in idxs)
                    pq.put((0, -max_sz, next_seq(), 'pch', hdr))
                for idx in sorted(ready_miss_indices, key=lambda i: (-src_sizes[i], i)):
                    pq.put((1, -src_sizes[idx], next_seq(), 'cpp', (idx, None)))

                # Cap single-process fork/exec worker concurrency to 128 to avoid kernel
                # mmap_lock / CPython GIL contention on 384-thread hosts.
                worker_count = min(self.jobs, 128, total_tasks)
                state_lock = threading.Lock()
                remaining_tasks = total_tasks
                first_error = None
                aborted = False
                created_cache_dirs = set()
                cache_dir_lock = threading.Lock()

                def ensure_cache_parent(parent):
                    key = str(parent)
                    if key in created_cache_dirs:
                        return
                    with cache_dir_lock:
                        if key not in created_cache_dirs:
                            parent.mkdir(parents=True, exist_ok=True)
                            created_cache_dirs.add(key)

                def compile_worker():
                    nonlocal remaining_tasks, first_error, aborted
                    while True:
                        _, _, _, kind, payload = pq.get()
                        if kind == 'stop':
                            return
                        with state_lock:
                            if aborted:
                                return
                        try:
                            if kind == 'pch':
                                hdr = payload
                                # Stage PCH in local /tmp scratch so 7,800+ clang++ invocations hit
                                # local VFS page cache rather than NFS metadata RPCs.
                                pch_path = scratch / (hdr + '.pch')
                                self._run_compile_command(
                                    [*make_package, 'pch', f'MODEL_SOURCE={package / hdr}',
                                     f'MODEL_OUTPUT={pch_path}'],
                                    (objects / hdr).with_suffix('.hpp.pch.log'))
                                for idx in sorted(active_pch_headers[hdr], key=lambda i: (-src_sizes[i], i)):
                                    pq.put((1, -src_sizes[idx], next_seq(), 'cpp', (idx, pch_path)))
                            else:
                                idx, pch_path = payload
                                name = names[idx]
                                stage_obj = objects / Path(name).with_suffix('.o')
                                cache_entry = cache_entries[idx]
                                obj_command = [*make_package, 'object', f'MODEL_SOURCE={package / name}',
                                               f'MODEL_PCH={pch_path or ""}']
                                if mocked_run:
                                    self._run_compile_command(
                                        [*obj_command, f'MODEL_OUTPUT={stage_obj}'],
                                        stage_obj.with_suffix('.log'))
                                    align_object(stage_obj, self.objcopy)
                                    if cache_entry is not None and stage_obj.exists():
                                        ensure_cache_parent(cache_entry.parent)
                                        tmp_entry = cache_entry.with_name(
                                            f'{cache_entry.name}.tmp.{os.getpid()}.{threading.get_ident()}')
                                        shutil.copyfile(stage_obj, tmp_entry)
                                        tmp_entry.replace(cache_entry)
                                        compiled[idx] = cache_entry
                                    else:
                                        compiled[idx] = stage_obj
                                else:
                                    scratch_obj = scratch / Path(name).with_suffix('.o')
                                    scratch_obj.parent.mkdir(parents=True, exist_ok=True)
                                    self._run_compile_command(
                                        [*obj_command, f'MODEL_OUTPUT={scratch_obj}'],
                                        stage_obj.with_suffix('.log'))
                                    align_object(scratch_obj, self.objcopy)
                                    if cache_entry is not None:
                                        ensure_cache_parent(cache_entry.parent)
                                        tmp_entry = cache_entry.with_name(
                                            f'{cache_entry.name}.tmp.{os.getpid()}.{threading.get_ident()}')
                                        shutil.copyfile(scratch_obj, tmp_entry)
                                        tmp_entry.replace(cache_entry)
                                        scratch_obj.unlink(missing_ok=True)
                                        compiled[idx] = cache_entry
                                    else:
                                        compiled[idx] = scratch_obj
                        except BaseException as exc:
                            with state_lock:
                                if first_error is None:
                                    first_error = exc
                                aborted = True
                                for _ in range(worker_count):
                                    pq.put((-1, 0, next_seq(), 'stop', None))
                            return

                        with state_lock:
                            remaining_tasks -= 1
                            if remaining_tasks == 0:
                                for _ in range(worker_count):
                                    pq.put((-1, 0, next_seq(), 'stop', None))

                threads = [threading.Thread(target=compile_worker) for _ in range(worker_count)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()

                # Release ~500 MB of temporary PCH files immediately before archiving.
                for pch_file in scratch.glob('*.pch'):
                    pch_file.unlink(missing_ok=True)

                if first_error is not None:
                    raise first_error

            if self.objcache is not None:
                save(stage / 'objcache-stats.json', dict(total_units=len(names), cache_hits=cache_hits,
                                                         cache_misses=len(names) - cache_hits,
                                                         pch_built=len(active_pch_headers)))
            response = stage / 'objects.rsp'
            response.write_text(''.join('"' + str(obj) + '"\n' for obj in compiled))
            archive_command = [*make_package, 'archive', f'MODEL_RESPONSE={response}']
            if mocked_run:
                self._run_compile_command([*archive_command, f'MODEL_OUTPUT={package / "libgrhsim_SimTop.a"}'],
                                          stage / 'archive.log')
            else:
                scratch_ar = scratch / 'libgrhsim_SimTop.a'
                self._run_compile_command([*archive_command, f'MODEL_OUTPUT={scratch_ar}'],
                                          stage / 'archive.log')
                shutil.copyfile(scratch_ar, package / 'libgrhsim_SimTop.a')
        if self.resume:
            (stage / '.compiled').touch()
        self.link_stage(stage)

    def simulate(self, stage, folder, name, cycles=100000, trace=None):
        folder.mkdir(parents=True, exist_ok=True)
        binary = stage / 'harness/grhsim-compile/emu'
        timing_path = folder / (name + '.timing.jsonl') if self.performance else None
        command, env = self._runtime_command(binary, cycles, timing_path=timing_path, trace=trace)
        begin = time.monotonic()
        self.run_command(command, folder / (name + '.log'), env)
        elapsed = time.monotonic() - begin
        text = (folder / (name + '.log')).read_text()
        if cycles > 100 and 'Difftest enabled' not in text:
            raise RuntimeError(name + ': difftest did not start')
        if re.search(r'ABORT|HIT BAD TRAP|mismatch|Assertion.*failed', text):
            raise RuntimeError(name + ': functional failure')
        if 'EXCEEDING CYCLE/INSTR LIMIT' not in text:
            raise RuntimeError(name + ': requested cycle limit not reached')
        parts = []
        if timing_path is not None and timing_path.exists():
            parts = [json.loads(line) for line in timing_path.read_text().splitlines() if line]
        host = re.search(r'Host time spent: ([\d,]+)ms', text)
        if not host:
            raise RuntimeError(name + ': Host time missing')
        config = re.search(r'^\[runtime-config\] (\{.*\})$', text, re.M)
        if not config or json.loads(config[1])['lanes'] != 32:
            raise RuntimeError(name + ': expected 32 lanes')
        page = re.search(r'\[codepage\] PASS mode=(\w+) bytes=(\d+) anon_huge=(\d+) regions=(\d+)', text)
        return dict(name=name, elapsed_s=elapsed, host_s=int(host[1].replace(',', '')) / 1000,
                    functional='pass', runtime=json.loads(config[1]),
                    codepages=(dict(mode=page[1], bytes=int(page[2]), huge_bytes=int(page[3]), regions=int(page[4]))
                               if page else None), parts=parts,
                    performance_mode=self.performance)

    def measure(self, stage, folder, repeats=8):
        if not self.performance:
            raise RuntimeError('walltime measurement requires --performance')
        self.stage('final functional and walltime runs: ' + stage.name)
        self.simulate(stage, folder, 'smoke', 100)
        runs = [self.simulate(stage, folder, f'run{i + 1:02d}') for i in range(repeats)]
        save(folder / 'summary.json', dict(runs=runs, walltime_median_s=statistics.median(r['elapsed_s'] for r in runs),
                                         host_median_s=statistics.median(r['host_s'] for r in runs)))
        return runs

    def functional_smoke(self, stage, folder, cycles=100):
        self.stage('functional smoke: ' + stage.name)
        run = self.simulate(stage, folder, 'smoke', cycles)
        save(folder / 'summary.json', dict(mode='functional-smoke', runs=[run],
                                           walltime_median_s=run['elapsed_s'],
                                           host_median_s=run['host_s']))
        return [run]

    def trace(self, initial):
        from repcut_cycle_instrument import instrument_package_sources
        self.stage('profile completed initial emu for automatic migration')
        stage = self.out / 'trace'
        package = stage / 'package'
        package.mkdir(parents=True)
        source = initial / 'package'
        for path in source.iterdir():
            if path.name != 'libgrhsim_SimTop.a':
                (package / path.name).symlink_to(path)
        archive = package / 'libgrhsim_SimTop.a'
        shutil.copyfile(source / archive.name, archive)
        objects = []
        for suffix, instrumented_text in instrument_package_sources(source):
            name = 'wolvi_repcut_grhsim_sim_' + suffix
            cpp = stage / (name + '.cpp')
            cpp.write_text(instrumented_text)
            obj = stage / (name + '.o')
            self.run_command([self.cxx, *model_flags(self.cxx), '-pthread',
                              '-I', package, '-I', SCRIPTS, '-c', cpp, '-o', obj], stage / (name + '.log'))
            align_object(obj, self.objcopy)
            objects.append(obj)
        self.run_command([self.ar, 'r', archive, *objects], stage / 'archive.log')
        self.harness(stage)
        paths = []
        for i in range(2):
            path = stage / f'run{i}.trace.bin'
            self.simulate(stage, stage / 'runs', f'run{i}', trace=path)
            paths.append(path)
        self.run_command([sys.executable, SCRIPTS / 'repcut_grhsim_critical_profile.py',
                          '--no-input-checks', '--output', stage / 'profile.json',
                          *sum((['--trace', path] for path in paths), [])],
                         stage / 'profile.log')
        return paths

    def search(self, initial, measured):
        from repcut_grhsim_local_search_rank import select_migration
        import csv
        traces = self.trace(initial)
        context = self.out / 'context'
        self.run_command([self.bin / 'grhsim32_context', self.memory_checkpoint(), context, 'clock'],
                         self.out / 'logs/context.log')
        folder = self.out / 'migration'
        folder.mkdir()
        parts = folder / 'parts.csv'
        rows = []
        for i, run in enumerate(measured):
            for part in run['parts']:
                if part.get('record_type') == 'part_timing':
                    rows.append(dict(pair=i + 1, variant='candidate', **part))
        with parts.open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader(); writer.writerows(rows)
        proposals = folder / 'proposals'
        self.run_command([sys.executable, SCRIPTS / 'repcut_grhsim_piece_candidates.py',
                          '--model', context / 'source_model.txtdata', '--features', context / 'atom_backend_features.csv',
                          '--assignment', initial / 'assignment.txt', '--critical-profile', self.out / 'trace/profile.json',
                          '--source-count', 3, '--top', 8, '--targets', 3, '--no-input-checks',
                          '--output', proposals], folder / 'propose.log')
        if not read(proposals / 'selection.json')['candidates']:
            save(folder / 'result.json', dict(accepted=False, reason='no proposals'))
            return initial
        self.run_command([sys.executable, SCRIPTS / 'repcut_grhsim_piece_splits.py', 'evaluate',
                          '--model', context / 'source_model.txtdata', '--baseline', initial / 'assignment.txt',
                          '--selection', proposals / 'selection.json', '--evaluator', self.bin / 'grhsim32_assignment_eval',
                          '--output', folder / 'evaluation'], folder / 'evaluate.log')
        budget = folder / 'budget.json'
        save(budget, dict(rules=[dict(feature=f, scope=s, max_change_percent=0)
                                for f in ('send_calls', 'send_bytes', 'receive_calls', 'receive_bytes')
                                for s in ('sum', 'peak')]))
        command = [sys.executable, SCRIPTS / 'repcut_grhsim_local_search_rank.py',
                   '--report', folder / 'evaluation/report.json', '--parts', parts,
                   '--profile-variant', 'candidate', '--activity-model', 'source-envelope',
                   '--budget', budget, '--no-input-checks', '--output', folder / 'ranking.json']
        for path in traces:
            command += ['--critical-trace', path]
        self.run_command(command, folder / 'rank.log')
        selected = select_migration(read(folder / 'ranking.json'))
        if selected is None:
            save(folder / 'result.json', dict(accepted=False, reason='no improving proposal within communication budget'))
            return initial
        candidate = self.out / 'candidate'
        try:
            self.emit(candidate, proposals / (selected['name'] + '.assignment'))
            accepted = all(self.compare(initial, candidate, folder / f'ab_ba{round}') for round in (1, 2))
        except (RuntimeError, subprocess.SubprocessError) as error:
            save(folder / 'result.json', dict(accepted=False, selected=selected,
                                             reason='candidate build or final runtime failed', error=str(error)))
            return initial
        save(folder / 'result.json', dict(accepted=accepted, selected=selected))
        return candidate if accepted else initial

    def compare(self, baseline, candidate, folder):
        self.stage('fresh AB/BA comparison: ' + folder.name)
        rows = []
        for pair in range(8):
            order = [('baseline', baseline), ('candidate', candidate)]
            if pair % 2:
                order.reverse()
            result = {}
            for name, stage in order:
                result[name] = self.simulate(stage, folder, f'pair{pair + 1:02d}-{name}')
            rows.append(dict(pair=pair + 1, **result))
        deltas = [100 * (row['candidate']['elapsed_s'] / row['baseline']['elapsed_s'] - 1) for row in rows]
        wins = sum(d < 0 for d in deltas)
        median = statistics.median(deltas)
        save(folder / 'summary.json', dict(pairs=rows, paired_walltime_delta_pct=median, candidate_wins=wins))
        return median < 0 and wins >= 6

    def configure_runtime(self):
        if not self.performance:
            self.aslr_off = False
            self.numa = None
            return
        self.aslr_off = shutil.which('setarch') is not None and subprocess.run(
            ['setarch', platform.machine(), '-R', 'true'], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL).returncode == 0
        self.numa = None
        for path in Path('/sys/devices/system/node').glob('node[0-9]*/cpulist'):
            if set(self.runtime) <= set(cpu_list(path.read_text().strip())):
                self.numa = int(path.parent.name[4:]); break

    def run_existing(self):
        self.check_firrtl_manifest(self.out / 'firrtl-sources.json')
        result = read(self.out / 'result.json')
        built_config = read(self.out / 'configuration.json')
        for selector in MODEL_SELECTORS:
            if built_config.get(selector, 'rtl') != 'rtl':
                raise ValueError(f'rebuild with the RTL model for {selector}')
        if 'performance' not in built_config:
            raise ValueError('output predates explicit GrhSIM runtime modes; run the matching clean Make target')
        if bool(built_config.get('performance', False)) != self.performance:
            raise ValueError('run mode does not match the built output; use the matching Make target')
        if bool(built_config.get('pre_bank_accumulate', False)) != self.pre_bank_accumulate:
            raise ValueError('rebuild with the selected --pre-bank-accumulate mode')
        if bool(built_config.get('postcut_refine', False)) != self.postcut_refine:
            raise ValueError('rebuild with the selected --postcut-refine mode')
        expected_local_refine = self.postcut_local_refine if self.postcut_refine else False
        if bool(built_config.get('postcut_local_refine', False)) != expected_local_refine:
            raise ValueError('rebuild with the selected --postcut-local-refine mode')
        expected_fused_barrier = self.postcut_fused_barrier if self.postcut_refine else False
        if bool(built_config.get('postcut_fused_barrier', False)) != expected_fused_barrier:
            raise ValueError('rebuild with the selected --postcut-fused-barrier mode')
        if bool(built_config.get('pgo_calibrate', False)) != self.pgo_calibrate:
            raise ValueError('rebuild with the selected --pgo-calibrate mode')
        if bool(built_config.get('pgo_global_repartition', False)) != self.pgo_global_repartition:
            raise ValueError('rebuild with the selected --pgo-global-repartition mode')
        built_options = built_config.get('config', {}).get('options', {})
        if built_options != self.config.get('options', {}):
            raise ValueError('rebuild with the selected emitter/runtime model options')
        self.configure_runtime()
        stage = self.out / result['retained']
        folder = self.out / ('rerun-' + time.strftime('%Y%m%d-%H%M%S'))
        if self.performance:
            self.measure(stage, folder, self.config['pairs'])
        else:
            self.functional_smoke(stage, folder)
        summary = read(folder / 'summary.json')
        print(json.dumps(dict(status='pass', report=str(folder / 'summary.json'),
                              walltime_median_s=summary['walltime_median_s'],
                              host_median_s=summary['host_median_s']), indent=2))

    def configuration(self):
        return dict(config=self.config, xs_config=self.xs_config,
                                                  xiangshan_source=str(self.xs), compiler=self.cxx, jobs=self.jobs,
                                                  model_flags=list(model_flags(self.cxx)),
                                                  source_language='firrtl' if self.firrtl_input else 'sv',
                                                  performance=self.performance, bpu_model=self.bpu_model,
                                                  rob_wb_meta_model=self.rob_wb_meta_model, ssit_valid_model=self.ssit_valid_model,
                                                  dispatch_model=self.dispatch_model,
                                                  diff_rat_model=self.diff_rat_model,
                                                  runtime_cpus=self.runtime,
                                                  codepages=self.args.codepages if self.performance else None,
                                                  pre_bank_accumulate=self.pre_bank_accumulate,
                                                  allow_known_compute_upper_bounds=self.allow_known_compute_upper_bounds,
                                                  postcut_refine=self.postcut_refine,
                                                  postcut_local_refine=self.postcut_local_refine if self.postcut_refine else False,
                                                  postcut_fused_barrier=self.postcut_fused_barrier if self.postcut_refine else False,
                                                  pgo_calibrate=self.pgo_calibrate,
                                                  pgo_global_repartition=self.pgo_global_repartition,
                                                  pgo_warmup_cycles=self.pgo_warmup_cycles if self.pgo_calibrate else None,
                                                  pgo_sample_cycles=self.pgo_sample_cycles if self.pgo_calibrate else None,
                                                  pgo_lambda=self.pgo_lambda if self.pgo_calibrate else None,
                                                  tmp_scratch=self.tmp_scratch,
                                                  compile_scratch_dir=(str(self.compile_scratch_dir)
                                                                       if self.compile_scratch_dir else None),
                                                  model_option_overrides=self.model_option_overrides,
                                                  migration='disabled',
                                                  runtime_placement='managed' if self.performance else 'inherited')

    def write_configuration(self):
        save(self.out / 'configuration.json', self.configuration())

    def resume_frontend(self):
        source_record = self.out / ('firrtl-sources.json' if self.firrtl_input else 'input.f')
        if not self.memory_checkpoint().is_file() or not source_record.is_file():
            raise ValueError(f'--resume requires a completed {CHECKPOINT_NAME} and {source_record.name}')
        self.check_firrtl_manifest(source_record)
        previous = read(self.out / 'configuration.json')
        previous.setdefault('source_language', 'sv')
        current = self.configuration()
        operational_options = {'jobs', 'tmp_scratch', 'compile_scratch_dir'}
        if previous.get('model_flags') is None:
            previous['model_flags'] = current['model_flags']
        if ('allow_known_compute_upper_bounds' not in previous
                or not (self.out / 'initial_graph/.complete').is_file()):
            previous['allow_known_compute_upper_bounds'] = self.allow_known_compute_upper_bounds
        changed = sorted(key for key in previous.keys() | current.keys()
                         if key not in operational_options and previous.get(key) != current.get(key))
        if changed:
            raise ValueError(f'configuration differs from the existing checkpoint: {", ".join(changed)}')
        saved_headers = self.out / 'firrtl-generated-dir.txt'
        explicit_headers = self.args.generated
        if self.firrtl_input and saved_headers.is_file() and explicit_headers is None:
            explicit_headers = Path(saved_headers.read_text().rstrip('\n'))
        self.generated = (explicit_headers or self.xs / 'build/generated-src').resolve()
        if not (self.generated / 'DifftestMacros.svh').is_file():
            raise ValueError(f'DiffTest generated headers are unavailable: {self.generated}')
        self.write_configuration()
        self.stage(f'reuse frontend checkpoint {self.memory_checkpoint()}')

    def resume_labels(self):
        selection_path = self.out / 'selection.json'
        if not selection_path.is_file():
            return self.solve()
        selection = read(selection_path)
        self._isolated_atoms = selection.get('stage1_isolated', selection['isolated'])
        self._solve_attempts = selection['attempts']
        self._viable_seeds = [
            row for row in self._solve_attempts
            if row['status'] == 'pass' and row.get('capacity_feasible', True)
        ]
        return Path(selection.get('retained_assignment') or selection['selected']['assignment'])

    def run(self):
        scratch = ROOT / 'ptmp/grhsim32'
        scratch.mkdir(parents=True, exist_ok=True)
        self.lock = (scratch / '.lock').open('a')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('another GrhSIM32 build is running') from error
        if self.resume:
            self.resume_frontend()
            self.use_prebuilt_tools()
        elif self.out.exists():
            if not self.args.clean:
                raise ValueError(f'{self.out} exists; use --clean to generate afresh')
            if (not any(root in self.out.parents for root in (ROOT / 'build', ROOT / 'ptmp')) or
                    not (self.out / 'configuration.json').is_file() or
                    self.out == self.build or self.out in self.build.parents):
                raise ValueError('clean output must be an existing GrhSIM32 output under build/ or ptmp/')
            # Rename first: an NFS log reader can temporarily keep .nfs files
            # open. The new design directory must start empty regardless.
            previous = self.out.with_name(self.out.name + '.previous-' + str(time.time_ns()))
            self.out.rename(previous)
            shutil.rmtree(previous, ignore_errors=True)
        if not self.resume:
            self.out.mkdir(parents=True)
            self.write_configuration()
        if not self.resume:
            if self.args.prebuilt_tools:
                self.use_prebuilt_tools()
            elif self.frontend_tool:
                self.stage(f'use prebuilt frontend {self.frontend}')
            else:
                self.build_frontend()
            self.inputs()
            if not self.memory_checkpoint().is_file():
                raise RuntimeError(f'frontend did not produce {self.memory_checkpoint()}')
        if self.frontend_only:
            self.stage('frontend checkpoint ready')
            return
        if self.initial_graph_only:
            if not self.args.prebuilt_tools:
                self.build_stage('build native initial graph extractor')
                self.run_command(['make', '--no-print-directory', 'build_grhsim32_frontend',
                                  f'GRHSIM32_NATIVE_BUILD={self.build}', f'GRHSIM32_NATIVE_JOBS={self.jobs}',
                                  f'CC={self.cc}', f'CXX={self.cxx}', 'SKIP_WOLF_ENV_CHECK=1',
                                  'GRHSIM32_NATIVE_TARGET=grhsim32_initial_graph'],
                                 self.out / 'logs/initial-graph-build.log')
            self.extract_initial_graph()
            self.stage('initial graph ready')
            return
        self.configure_runtime()
        if not self.args.prebuilt_tools:
            self.build_solver()
        labels = self.resume_labels() if self.resume else self.solve()
        if self.structure_only:
            save(self.out / 'structure-ready.json', dict(
                assignment=str(labels), raw=str(self.out / 'raw.json' if self.save_raw_json else self.memory_checkpoint()),
                hgr=str(self.out / 'initial_graph/initial.hgr'),
                selected_seed=read(self.out / 'selection.json')['selected']['seed']))
            self.stage('structure gate ready')
            return
        if self.stage1_only:
            stage1 = self.out / 'stage1'
            self.emit(stage1, labels)
            self.functional_smoke(stage1, stage1 / 'runs', min(16000, self.config['cycles']))
            self.stage('Stage 1 DiffTest ready')
            return
        selection = read(self.out / 'selection.json') if self.resume else {}
        if self.pgo_calibrate and self.pgo_profile is None and not selection.get('pgo_calibrated'):
            prof_path = self.out / 'pgo/pgo_profile.bin'
            if not (self.resume and (self.out / 'pgo/probe-summary.json').is_file() and prof_path.is_file()):
                prof_path = self.collect_pgo_profile(labels)
            labels = self.calibrate_pgo(labels, prof_path)
        initial = self.out / 'initial'
        self.emit(initial, labels)
        if self.performance:
            if self.build_only:
                self.functional_smoke(initial, initial / 'runs')
                save(self.out / 'migration' / 'result.json',
                     dict(accepted=False, disabled=True, reason='build-only experiment arm'))
                retained = initial
            else:
                self.measure(initial, initial / 'runs', self.config['pairs'])
                retained = initial
                reason = ('partition calibrated via PGO' if self.pgo_calibrate
                          else 'automatic migration is unavailable for Wolvrix IR')
                save(self.out / 'migration/result.json', dict(accepted=False, disabled=True, reason=reason))
        else:
            retained = initial
            self.functional_smoke(initial, initial / 'runs')
            save(self.out / 'migration' / 'result.json',
                 dict(accepted=False, disabled=True, reason='production-default'))
        self.publish(retained)

    def publish(self, retained):
        binary = retained / 'harness/grhsim-compile/emu'
        for name in ('emu.bin', 'package', 'emu'):
            path = self.out / name
            if path.is_symlink():
                path.unlink()
        (self.out / 'emu.bin').symlink_to(binary)
        launch = self._runtime_prefix()
        if self.performance:
            env = self._runtime_env()
            assignments = [f'{key}={env[key]}' for key in
                           ('LD_PRELOAD', 'REPCUT_CODEPAGE_MODE', 'XS_REPCUT_STEP_TIMING',
                            'WOLVI_GRHSIM_CODE_HUGEPAGE', 'WOLVI_REPCUT_PIN_THREADS')]
            launch += ['env', *assignments]
        else:
            launch += ['env', 'WOLVI_REPCUT_PIN_THREADS=0']
        launch += [str(binary), '-i', str(self.args.image.resolve()), '--diff', str(self.args.nemu.resolve()),
                   '-C', str(self.config['cycles']), '-b', '0', '-e', '0']
        launcher = self.out / 'emu'
        launcher.write_text('#!/bin/sh\nexport XS_EMU_THREADS=32\n' +
                            ('export XS_REPCUT_STEP_TIMING=1\n' if self.performance else '') +
                            '\nexec ' + shlex.join(launch) + ' "$@"\n')
        launcher.chmod(0o755)
        (self.out / 'package').symlink_to(retained / 'package', target_is_directory=True)
        migration = read(self.out / 'migration/result.json')
        save(self.out / 'result.json', dict(status='pass', retained=retained.name,
                                          selected_seed=read(self.out / 'selection.json')['selected']['seed'],
                                          emu=str(self.out / 'emu'), runtime_cpus=self.runtime,
                                          aslr_disabled=self.aslr_off, numa_node=self.numa,
                                          performance=self.performance,
                                          timings=read(retained / 'runs/summary.json'),
                                          migration=migration))
        self.stage('complete: ' + str(self.out / 'emu'))
        result = read(self.out / 'result.json')
        print(json.dumps(dict(selected_seed=result['selected_seed'], retained=retained.name,
                              performance=result['performance'],
                              walltime_median_s=result['timings']['walltime_median_s'],
                              migration_accepted=result['migration']['accepted'],
                              report=str(self.out / 'result.json')), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--communication-aware-partition', action=argparse.BooleanOptionalAction, default=None,
                        help='opt into width-aware cuts and send/receive scoring (default config: unit-weight cuts, minimum km1)')
    parser.add_argument('--postcut-refine', action=argparse.BooleanOptionalAction, default=None,
                        help='opt into post-cut materialized seed selection and lightweight local refinement')
    parser.add_argument('--postcut-local-refine', action=argparse.BooleanOptionalAction, default=None,
                        help='enable/disable local cone/valley refinement when --postcut-refine is active')
    parser.add_argument('--postcut-fused-barrier', '--fused-barrier', dest='postcut_fused_barrier',
                        action=argparse.BooleanOptionalAction, default=None,
                        help='score and refine post-cut partition under single-barrier fused negedge+posedge objective')
    parser.add_argument('--pgo-calibrate', action=argparse.BooleanOptionalAction, default=None,
                        help='opt into lightweight deterministic Stage-1 warmup PGO calibration for Stage-2A post-cut refinement')
    parser.add_argument('--pgo-global-repartition', action=argparse.BooleanOptionalAction, default=None,
                        help='opt into Phase P2 PGO-reweighted 6-axis HGR global Mt-KaHyPar repartitioning (requires --pgo-calibrate)')
    parser.add_argument('--pgo-profile', type=Path, default=None,
                        help='reuse an existing GRHSIM_PGOP_V1 binary profile instead of running a Stage-1 probe')
    parser.add_argument('--pgo-from-stage', type=Path, default=None,
                        help='collect PGO profile by overlaying an existing Stage-1 directory instead of building Stage 1 afresh')
    parser.add_argument('--pgo-warmup-cycles', type=int, default=16000,
                        help='post-reset warmup cycles skipped before PGO activity sampling (default: 16000, past L2/L1 SRAM reset)')
    parser.add_argument('--pgo-sample-cycles', type=int, default=84000,
                        help='post-warmup cycles sampled for PGO activity calibration (default: 84000)')
    parser.add_argument('--pgo-lambda', type=float, default=0.05,
                        help='shrinkage weight toward static prior in [0, 1] during PGO calibration (default: 0.05)')
    parser.add_argument('--pre-bank-accumulate', action=argparse.BooleanOptionalAction, default=None,
                        help='run accumulate_bank before initial 6-axis HGR extraction')
    parser.add_argument('--repcut-fuse-load-epoch', action=argparse.BooleanOptionalAction, default=None,
                        help='fuse RepCut input load into eval barrier epoch')
    parser.add_argument('--repcut-skip-empty-update', action=argparse.BooleanOptionalAction, default=None,
                        help='skip global_update barrier when no partition output changed')
    parser.add_argument('--sparse-batch-dispatch', action=argparse.BooleanOptionalAction, default=None,
                        help='emit sparse ctzll batch dispatch inside GrhSIM partitions')
    parser.add_argument('--repcut-input-summary', action=argparse.BooleanOptionalAction, default=None,
                        help='gate partition input scan with phase-level dirty flag and multi-port prev_in compare')
    parser.add_argument('--mux1h-table-read', action=argparse.BooleanOptionalAction, default=None,
                        help='emit sparse table lookup for scalar and wide Mux1H trees')
    parser.add_argument('--repcut-defer-negedge', action=argparse.BooleanOptionalAction, default=None,
                        help='fuse deferred negedge(t-1) with posedge(t) into a single RepCut barrier')
    parser.add_argument('--repcut-tsc-timing', action=argparse.BooleanOptionalAction, default=None,
                        help='use calibrated __rdtsc() for RepCut step timing')
    parser.add_argument('--repcut-receiver-pull', action=argparse.BooleanOptionalAction, default=None,
                        help='replace sender-push second barrier with receiver-pull + 2-bank published outputs + compact input_changes_')
    parser.add_argument('--compact-input-changes', action=argparse.BooleanOptionalAction, default=None,
                        help='pack RepCut unit input_changes_ to 1 byte per port instead of 64-byte strided slots')
    parser.add_argument('--repcut-replicate-clock-gate', action=argparse.BooleanOptionalAction, default=None,
                        help='replicate 1-bit clock-gate latches into consumer partitions and isolate negedge boundary bundles')
    parser.add_argument('--decouple-cold-event-sinks', action=argparse.BooleanOptionalAction, default=None,
                        help='decouple cold single-edge kSystemTask and configured stateless assertion kDpicCall sinks out of compute supernodes')
    parser.add_argument('--cold-assert-dpi-imports', default=None, metavar='SYMBOLS',
                        help='comma-separated stateless assertion DPI import symbol names eligible for cold event-sink decoupling (e.g. xs_assert_v2)')
    parser.add_argument('--fold-clock-gate', action=argparse.BooleanOptionalAction, default=None,
                        help='fold glitch-free 1-bit ClockGate ICG latches into synchronous enables after RepCut')
    parser.add_argument('--repcut-single-eval-fused', action=argparse.BooleanOptionalAction, default=None,
                        help='use single-eval-per-cycle fused posedge execution on latch-free/negedge-free RepCut partitions')
    parser.add_argument('--sparse-commit-dirty', action=argparse.BooleanOptionalAction, default=None,
                        help='gate single-writer scalar register commits on compact 64-bit dirty/enable bitmasks')
    parser.add_argument('--postcut-model-np1b', action=argparse.BooleanOptionalAction, default=None,
                        help='use experimental Route-I (N-P1b) static post-cut cost model')
    parser.add_argument('--repcut-emit-jobs', type=int, default=None,
                        help='worker thread count for parallel RepCut partition C++ emission')
    parser.add_argument('--model-option', action='append', default=None, metavar='KEY=VALUE',
                        help='override a WOLVRIX_GRHSIM_* or WOLVRIX_REPCUT_* option for experiments')
    parser.add_argument('--objcache', type=Path,
                        help='optional content-addressed object cache directory for generated partition TUs')
    parser.add_argument('--save-raw-json', action=argparse.BooleanOptionalAction, default=False,
                        help=f'also write pre-MemToReg raw.json checkpoint alongside {CHECKPOINT_NAME}')
    parser.add_argument('--save-partitioned-json', action=argparse.BooleanOptionalAction, default=False,
                        help='also write materialized partitioned.json checkpoint during replay+emit')
    parser.add_argument('--pch', action=argparse.BooleanOptionalAction, default=None,
                        help='enable/disable parallel precompiled headers for Clang partition builds (default: auto)')
    parser.add_argument('--tmp-scratch', action=argparse.BooleanOptionalAction, default=None,
                        help='stage temporary PCH and object files in local /tmp during compile and delete after compile (default: enabled; --no-tmp-scratch uses stage/objects)')
    parser.add_argument('--compile-scratch-dir', type=Path, default=None,
                        help='explicit parent directory for temporary compile scratch files (overrides --tmp-scratch)')
    parser.add_argument('--replay-seed-portfolio', type=Path,
                        help='rescore eight saved assignments after verifying their exact initial HGR')
    parser.add_argument('--config', type=Path, default=ROOT / 'config/grhsim32.json')
    parser.add_argument('--xs-config', default=None,
                        help='XiangShan CONFIG passed to sim-verilog (default: config value or DefaultConfig)')
    parser.add_argument('--xs-source', type=Path, help='use an isolated XiangShan checkout')
    for selector in MODEL_SELECTORS:
        flag = '--' + selector.replace('_', '-')
        parser.add_argument(flag, type=rtl_model, default=os.environ.get('XS_' + selector.upper(), 'rtl'),
                            help='use the RTL model (D9)')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--rtl', type=Path,
                        help='explicit existing RTL input; otherwise generate RTL in this build output')
    parser.add_argument('--firrtl-manifest', type=Path,
                        help='prepared XiangShan mixed FIRRTL source manifest')
    parser.add_argument('--generated', type=Path, help='generated DiffTest headers (default: XiangShan build/generated-src)')
    parser.add_argument('--filelist', type=Path)
    parser.add_argument('--read-args', type=Path)
    parser.add_argument('--image', type=Path, default=ROOT / 'testcase/xiangshan/ready-to-run/coremark-2-iteration.bin')
    parser.add_argument('--nemu', type=Path, default=ROOT / 'testcase/xiangshan/ready-to-run/riscv64-nemu-interpreter-so')
    parser.add_argument('--jobs', type=int)
    parser.add_argument('--runtime-cpus')
    parser.add_argument('--codepages', choices=('auto', 'thp', 'small', 'file'), default='auto')
    parser.add_argument('--performance', action='store_true',
                        help='enable runtime placement, code pages and walltime measurement')
    parser.add_argument('--build-only', action='store_true',
                        help='build and smoke-test the selected performance arm without automatic timing or migration')
    parser.add_argument('--structure-only', action='store_true',
                        help='stop after the fresh HGR and eight-seed assignment are ready')
    early_stage = parser.add_mutually_exclusive_group()
    early_stage.add_argument('--frontend-only', action='store_true', help=f'stop after writing {CHECKPOINT_NAME}')
    early_stage.add_argument('--initial-graph-only', action='store_true',
                             help='stop after extracting the six-axis initial hypergraph')
    early_stage.add_argument('--stage1-only', action='store_true',
                             help='stop after Stage 1 compilation and DiffTest, before PGO')
    parser.add_argument('--allow-known-compute-upper-bounds', action='store_true',
                        help='allow the shared equality-decode upper bound during initial graph extraction')
    parser.add_argument('--frontend-tool', type=Path,
                        help='use an existing grhsim32_frontend executable with --frontend-only')
    parser.add_argument('--resume', action='store_true',
                        help='continue an existing all-RTL P22D checkpoint and reuse completed stages')
    parser.add_argument('--prebuilt-tools', type=Path,
                        help='directory containing the prebuilt native-tools, solver-build and solver-source trees')
    parser.add_argument('--stage-deadline', type=int,
                        help='Unix time after which a resumed run will pause before starting another build stage')
    parser.add_argument('--clean', action='store_true')
    parser.add_argument('--dry-run', action='store_true', help='show stages and resolved machine settings only')
    parser.add_argument('--run-only', action='store_true', help='measure the emu produced by the last clean build')
    args = parser.parse_args()
    if args.firrtl_manifest and (args.rtl or args.filelist or args.read_args):
        parser.error('--firrtl-manifest is incompatible with --rtl, --filelist and --read-args')
    if args.frontend_tool and not args.frontend_only:
        parser.error('--frontend-tool requires --frontend-only')
    if args.frontend_only and (args.run_only or args.structure_only or args.build_only or args.performance):
        parser.error('--frontend-only is incompatible with --run-only, --structure-only, --build-only and --performance')
    if args.initial_graph_only and (args.run_only or args.structure_only or args.build_only or args.performance):
        parser.error('--initial-graph-only is incompatible with --run-only, --structure-only, --build-only and --performance')
    if args.stage1_only and (args.run_only or args.structure_only or args.build_only
                            or args.pgo_profile or args.pgo_from_stage):
        parser.error('--stage1-only is incompatible with --run-only, --structure-only, --build-only, --pgo-profile and --pgo-from-stage')
    if args.resume:
        if (args.clean or args.frontend_only or args.initial_graph_only or args.run_only or args.structure_only or args.build_only
                or args.performance or args.pgo_profile or args.pgo_from_stage or args.replay_seed_portfolio
                or not args.prebuilt_tools or args.output is None):
            parser.error('--resume requires an existing --output and --prebuilt-tools in all-RTL production mode')
    elif args.stage_deadline is not None:
        parser.error('--stage-deadline requires --resume')
    if not args.run_only and args.performance:
        enable_generation_cpus()
    pipeline = Pipeline(args)
    if args.dry_run:
        stages = (['prebuilt-native-tools-and-solver', 'resume-frontend-checkpoint'] if args.resume
                  else (['prebuilt-native-tools-and-solver'] if args.prebuilt_tools
                        else ['native-tools', 'solver-source']) + ['verilog', 'mem-to-reg'])
        if pipeline.pre_bank_accumulate:
            stages.append('pre-bank-accumulate')
        stages.append('fresh-six-axis-HGR')
        stages.append('rescore-saved-portfolio' if pipeline.seed_portfolio else 'eight-solver-seeds')
        if pipeline.postcut_refine:
            stages.append('postcut-fused-seed-selection' if pipeline.postcut_fused_barrier else 'postcut-materialized-seed-selection')
            if pipeline.postcut_local_refine:
                stages.append('postcut-fused-local-refine' if pipeline.postcut_fused_barrier else 'postcut-local-refine')
            if pipeline.pgo_calibrate and not pipeline.stage1_only:
                if pipeline.pgo_profile is None and not pipeline.structure_only:
                    stages.append('pgo-stage1-probe')
                if pipeline.pgo_profile is not None or not pipeline.structure_only:
                    stages.append('pgo-postcut-calibration')
                    if pipeline.pgo_global_repartition:
                        stages.append('pgo-p2-reweight-hgr')
                        stages.append('pgo-p2-eight-solver-seeds')
                        if pipeline.postcut_local_refine:
                            stages.append('pgo-p2-postcut-local-refine')
                        stages.append('pgo-p2-postcut-seed-selection')
                    else:
                        stages.append('pgo-postcut-seed-selection')
                        if pipeline.postcut_local_refine:
                            stages.append('pgo-postcut-local-refine')
        else:
            stages.append('static-communication-selection' if pipeline.communication_aware else 'min-km1-selection')
        if pipeline.stage1_only:
            stages += ['stage1-replay', 'stage1-emit', 'stage1-compile', 'stage1-difftest']
        elif not pipeline.structure_only:
            stages += ['replay', 'full-preset-emit', 'compile']
            if args.performance and not pipeline.build_only:
                stages.append('final-functional-walltime')
            else:
                stages.append('functional-smoke')
            stages.append('final-emu')
        if args.frontend_only:
            stages = ['prebuilt-frontend' if args.frontend_tool else 'build-frontend', 'verilog', 'frontend-checkpoint']
        if args.initial_graph_only:
            stages = ['build-frontend', 'verilog', 'frontend-checkpoint', 'build-initial-graph', 'fresh-six-axis-HGR']
        if pipeline.firrtl_input:
            stages = ['firrtl' if stage == 'verilog' else stage for stage in stages if stage != 'mem-to-reg']
        print(json.dumps(dict(stages=stages,
                              first_unmigrated_stage=None,
                              output=str(pipeline.out), compiler=pipeline.cxx, jobs=pipeline.jobs,
                              source_language='firrtl' if pipeline.firrtl_input else 'sv',
                              performance=args.performance, bpu_model=pipeline.bpu_model, rob_wb_meta_model=pipeline.rob_wb_meta_model,
                              ssit_valid_model=pipeline.ssit_valid_model, dispatch_model=pipeline.dispatch_model,
                              diff_rat_model=pipeline.diff_rat_model,
                              pre_bank_accumulate=pipeline.pre_bank_accumulate,
                              allow_known_compute_upper_bounds=pipeline.allow_known_compute_upper_bounds,
                              postcut_refine=pipeline.postcut_refine,
                              postcut_local_refine=pipeline.postcut_local_refine if pipeline.postcut_refine else False,
                              postcut_fused_barrier=pipeline.postcut_fused_barrier if pipeline.postcut_refine else False,
                              pgo_calibrate=pipeline.pgo_calibrate,
                              pgo_global_repartition=pipeline.pgo_global_repartition,
                              pgo_warmup_cycles=pipeline.pgo_warmup_cycles if pipeline.pgo_calibrate else None,
                              pgo_sample_cycles=pipeline.pgo_sample_cycles if pipeline.pgo_calibrate else None,
                              pgo_lambda=pipeline.pgo_lambda if pipeline.pgo_calibrate else None,
                              tmp_scratch=pipeline.tmp_scratch,
                              compile_scratch_dir=(str(pipeline.compile_scratch_dir)
                                                   if pipeline.compile_scratch_dir else None),
                              objcache=str(pipeline.objcache) if pipeline.objcache else None,
                              build_only=pipeline.build_only, structure_only=pipeline.structure_only,
                              runtime_cpus=pipeline.runtime,
                              config=pipeline.config), indent=2))
        return
    if args.run_only:
        pipeline.run_existing()
    else:
        pipeline.run()


if __name__ == '__main__':
    main()
