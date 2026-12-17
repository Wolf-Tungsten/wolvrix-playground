#!/usr/bin/env python3
"""Clean, portable Verilog -> 32-way GrhSIM -> emu.

The production build uses only source files, the checked-in configuration and
normal tool dependencies as inputs. Performance exploration is an explicit mode
on the same pipeline; the default build does not apply measurement-only
placement or migration.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
from fractions import Fraction
import json
import math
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
from contextlib import contextmanager, nullcontext
from grhsim_compiler import compiler_is_clang, model_flags, schedule_cmov_flags

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
NATIVE = ROOT / 'tools/grhsim32'


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + '\n')


def read(path):
    return json.loads(path.read_text())


def compiler():
    return shutil.which(os.environ.get('CXX', '')) or shutil.which('clang++') or shutil.which('g++')


_QUOTED_INCLUDE = re.compile(rb'^\s*#\s*include\s*"([^"]+)"', re.M)


def _quoted_includes(source: bytes) -> list[str]:
    """Collect local include names in source order for the object cache."""
    names = []
    start = 0
    # Generated files contain very few directives. Jump to candidate lines
    # before running the anchored regex over their leading whitespace.
    while (marker := source.find(b'#', start)) >= 0:
        line = source.rfind(b'\n', 0, marker) + 1
        match = _QUOTED_INCLUDE.match(source, line)
        if match:
            names.append(match.group(1).decode())
        # A match can span lines. Only resume at the next line boundary.
        end = source.find(b'\n', match.end() if match else marker)
        if end < 0:
            break
        start = end + 1
    return names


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
    """Prefer one NUMA domain, complete L3 CCX domains, one sibling per physical core, then fill."""
    choices = []
    nodes = sorted(Path('/sys/devices/system/node').glob('node[0-9]*/cpulist'))
    groups = [sorted(set(cpu_list(p.read_text().strip())) & set(allowed)) for p in nodes]
    groups += [list(allowed)]
    for group in groups:
        # Group physical cores by (physical_package_id, first_cpu_in_L3_domain, cpu_id)
        # so contiguous 8-lane blocks align with shared L3 CCXs.
        phys = []
        cores = set()
        for cpu in group:
            topology = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology')
            try:
                pkg = int((topology / 'physical_package_id').read_text().strip())
                core = int((topology / 'core_id').read_text().strip())
                key = (pkg, core)
            except (OSError, ValueError):
                pkg = 0
                key = cpu
            if key not in cores:
                cores.add(key)
                l3_path = Path(f'/sys/devices/system/cpu/cpu{cpu}/cache/index3/id')
                try:
                    l3 = int(l3_path.read_text().strip())
                except (OSError, ValueError):
                    l3 = -1
                phys.append((cpu, pkg, l3))
        l3_first = {}
        for cpu, pkg, l3 in phys:
            if l3 >= 0:
                prev = l3_first.get((pkg, l3))
                if prev is None or cpu < prev:
                    l3_first[(pkg, l3)] = cpu
        phys.sort(key=lambda item: (item[1], l3_first.get((item[1], item[2]), item[0]), item[0]))
        selected = [cpu for cpu, _, _ in phys]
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


def _solver_topology(cpus, sysfs):
    """Identify packages, last-level caches and cores by their first allowed CPU."""
    allowed = set(cpus)

    def first_cpu(path, fallback):
        try:
            return min(allowed.intersection(cpu_list(path.read_text().strip())))
        except (OSError, ValueError):
            return fallback

    for cpu in sorted(allowed):
        base = sysfs / f'cpu{cpu}'
        core = first_cpu(base / 'topology/thread_siblings_list', cpu)
        package = first_cpu(base / 'topology/package_cpus_list', -1)
        cache = first_cpu(base / 'cache/index3/shared_cpu_list', package)
        yield package, cache, core, cpu


def stable_solver_groups(cpus, runs, sysfs=Path('/sys/devices/system/cpu')):
    """Spread independent single-threaded solves across L3 caches before sharing cores."""
    caches_by_package = {}
    cores_by_cache = {}
    threads_per_core = Counter()
    order = []
    for package, cache, core, cpu in _solver_topology(cpus, sysfs):
        caches = caches_by_package.setdefault(package, {})
        cores = cores_by_cache.setdefault(cache, {})
        cache_index = caches.setdefault(cache, len(caches))
        core_index = cores.setdefault(core, len(cores))
        order.append((threads_per_core[core], core_index, cache_index, package, cpu))
        threads_per_core[core] += 1
    ranked = [row[-1] for row in sorted(order)]
    return [[ranked[i % len(ranked)]] for i in range(runs)]


def parallel_solver_groups(cpus, runs, sysfs=Path('/sys/devices/system/cpu')):
    """Split the build pool into socket-local groups of adjacent physical cores."""
    packages = {}
    for package, cache, core, cpu in sorted(_solver_topology(cpus, sysfs)):
        if cpu == core:
            packages.setdefault(package, []).append(cpu)
    if runs >= sum(map(len, packages.values())):
        return stable_solver_groups(cpus, runs, sysfs)
    pools = list(packages.values())
    if runs < len(pools):
        # A candidate must span sockets if there are fewer seeds than sockets.
        pools = [[cpu for pool in pools for cpu in pool]]
    counts = [1] * len(pools)
    for _ in range(runs - len(pools)):
        i = max(range(len(pools)), key=lambda i: len(pools[i]) / counts[i])
        counts[i] += 1
    return [pool[j * len(pool) // n:(j + 1) * len(pool) // n]
            for j in range(max(counts)) for pool, n in zip(pools, counts) if j < n]


def solver_anchors(weights, parts, epsilon):
    """Break block-label symmetry for vertices that cannot share any block."""
    if parts < 2 or len(weights) < parts:
        return {}
    limits = [int(((sum(axis) + parts - 1) // parts) * (1 + epsilon))
              for axis in zip(*weights)]
    # Only consider vertices consuming more than half of some resource.
    # A pair may conflict on a different resource from either one's peak.
    heavy = [i for i, row in enumerate(weights)
             if any(2 * w > cap for w, cap in zip(row, limits))]
    heavy.sort(key=lambda i: max((Fraction(w, cap) for w, cap in zip(weights[i], limits) if cap),
                                 default=0), reverse=True)
    clique = []
    for i in heavy:
        if all(any(a + b > cap for a, b, cap in zip(weights[i], weights[j], limits)) for j in clique):
            clique.append(i)
            if len(clique) == parts:
                break
    if len(clique) < 2:
        return {}
    # Spread across recursive bisections. All blocks have identical capacities.
    return {vertex: rank * parts // len(clique) for rank, vertex in enumerate(clique)}


class StableSolverCache:
    """Cache raw reduced-graph labels, never a selection or timing result."""

    def __init__(self, root, solver, preset, graph, isolation, options, *, parallel_threads=None, fixed=None):
        def digest(path):
            with Path(path).open('rb') as stream:
                return hashlib.file_digest(stream, 'sha256').hexdigest()

        self.inputs = dict(version=1, solver=digest(solver), preset=digest(preset),
                           graph=digest(graph), graph_name=graph.name, options=list(map(str, options)),
                           isolation=hashlib.sha256(json.dumps(isolation, sort_keys=True).encode()).hexdigest())
        if parallel_threads is not None:
            self.inputs['parallel_threads'] = list(parallel_threads)
        if fixed is not None:
            self.inputs['fixed'] = digest(fixed)
        self.key = hashlib.sha256(json.dumps(self.inputs, sort_keys=True).encode()).hexdigest()
        self.directory = root / self.key

    def _checksum(self, seed, payload):
        # Bind entries to their inputs so a copied or truncated seed is a miss.
        return hashlib.sha256(f'{self.key}/{seed}\n'.encode() + payload).digest()

    def lookup(self, seed):
        try:
            entry = (self.directory / str(seed)).read_bytes()
        except OSError:
            return None
        payload = entry[32:]
        if entry[:32] != self._checksum(seed, payload):
            return None
        name, sep, raw = payload.partition(b'\n')
        if not sep or not re.fullmatch(rb'[A-Za-z0-9_.+-]+\.KaHyPar', name):
            return None
        return name.decode('ascii'), raw

    def store(self, seed, name, raw):
        payload = name.encode() + b'\n' + raw
        # A simultaneous build can see either complete file. A read-only cache
        # or a failed publication must not discard a newly computed candidate.
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.directory) as scratch:
                tmp = Path(scratch) / 'partition'
                tmp.write_bytes(self._checksum(seed, payload) + payload)
                tmp.replace(self.directory / str(seed))
        except OSError as error:
            print(f'[grhsim32] solver cache write skipped for seed {seed}: {error}', file=sys.stderr)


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
        if self.ssit_valid_model not in ('rtl', 'cpp'):
            raise ValueError('SSIT valid-array model must be rtl or cpp')
        if self.rob_wb_meta_model not in ('rtl', 'cpp'):
            raise ValueError('ROB metadata model must be rtl or cpp')
        if self.dispatch_model not in ('rtl', 'cpp'):
            raise ValueError('Dispatch model must be rtl or cpp')
        if self.diff_rat_model not in ('rtl', 'cpp'):
            raise ValueError('DiffRatStateBuffer model must be rtl or cpp')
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
            from grhsim32_communication import PRODUCTION_POLICIES
            scale = settings.get('state_edge_word_scale')
            if type(scale) is not int or not 0 <= scale <= 2**32 - 1:
                raise ValueError('state_edge_word_scale must be an unsigned 32-bit integer')
            if settings.get('seed_policy') not in PRODUCTION_POLICIES:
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
        dce_override = getattr(args, 'whole_graph_dce', None)
        self.whole_graph_dce = bool(self.config.get('whole_graph_dce', False)
                                    if dce_override is None else dce_override)
        self._frontend_ran_whole_graph_dce = False
        self.pgo_calibrate = bool(getattr(args, 'pgo_calibrate', None) or False)
        self.pgo_global_repartition = bool(getattr(args, 'pgo_global_repartition', None) or False)
        self.pgo_stage2_sparse_commit = bool(getattr(args, 'pgo_stage2_sparse_commit', False))
        if self.pgo_stage2_sparse_commit and not self.pgo_calibrate:
            raise ValueError('--pgo-stage2-sparse-commit requires --pgo-calibrate')
        self.pgo_stage2_keep_cmov = bool(getattr(args, 'pgo_stage2_keep_cmov', False))
        if self.pgo_stage2_keep_cmov and not self.pgo_calibrate:
            raise ValueError('--pgo-stage2-keep-cmov requires --pgo-calibrate')
        self.pgo_feedback_refine = bool(getattr(args, 'pgo_feedback_refine', False))
        if self.pgo_feedback_refine and not (self.performance and self.pgo_global_repartition and
                                             self.postcut_local_refine and self.postcut_fused_barrier):
            raise ValueError('--pgo-feedback-refine requires performance mode, global PGO and fused local refinement')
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
        raw_p2_seeds = getattr(args, 'pgo_p2_seeds', None)
        self.pgo_p2_seeds = int(self.config['solver_runs']) if raw_p2_seeds is None else int(raw_p2_seeds)
        raw_extra_imgs = getattr(args, 'pgo_extra_image', None) or ()
        primary_img = self.args.image.resolve()
        extra_imgs = []
        seen_imgs = {primary_img}
        for raw_img in raw_extra_imgs:
            resolved_img = Path(raw_img).resolve()
            if resolved_img not in seen_imgs:
                seen_imgs.add(resolved_img)
                extra_imgs.append(resolved_img)
        self.pgo_extra_images = extra_imgs
        raw_env_floor = getattr(args, 'pgo_envelope_floor', None)
        self.pgo_envelope_floor = 0.70 if raw_env_floor is None else float(raw_env_floor)
        raw_pgo_buckets = getattr(args, 'pgo_buckets', None)
        self.pgo_buckets = 32 if raw_pgo_buckets is None else int(raw_pgo_buckets)
        raw_pgo_rel_iso = getattr(args, 'pgo_release_isolation', None)
        self.pgo_release_isolation = False if raw_pgo_rel_iso is None else bool(raw_pgo_rel_iso)
        raw_ccx_groups = getattr(args, 'ccx_groups', None)
        self.ccx_groups = 4 if raw_ccx_groups is None else int(raw_ccx_groups)
        if self.ccx_groups not in (0, 1, 2, 4, 8, 16):
            raise ValueError('--ccx-groups must be 0, 1, 2, 4, 8, or 16')
        if self.pgo_global_repartition and not self.pgo_calibrate:
            raise ValueError('--pgo-global-repartition requires --pgo-calibrate')
        if (self.pgo_profile is not None or self.pgo_from_stage is not None) and not self.pgo_calibrate:
            raise ValueError('--pgo-profile and --pgo-from-stage require --pgo-calibrate')
        if self.pgo_extra_images and not self.pgo_calibrate:
            raise ValueError('--pgo-extra-image requires --pgo-calibrate')
        if self.pgo_profile is not None and self.pgo_from_stage is not None:
            raise ValueError('--pgo-profile and --pgo-from-stage are mutually exclusive')
        if self.pgo_calibrate and not self.postcut_refine:
            raise ValueError('--pgo-calibrate requires --postcut-refine')
        if self.pgo_warmup_cycles < 0 or self.pgo_sample_cycles < 1:
            raise ValueError('--pgo-warmup-cycles must be >= 0 and --pgo-sample-cycles must be >= 1')
        if not (0.0 <= self.pgo_lambda <= 1.0):
            raise ValueError('--pgo-lambda must be between 0.0 and 1.0')
        if not (0.0 < self.pgo_envelope_floor <= 1.0):
            raise ValueError('--pgo-envelope-floor must be in (0.0, 1.0]')
        if not (0 <= self.pgo_buckets <= 32):
            raise ValueError('--pgo-buckets must be between 0 and 32')
        if self.pgo_p2_seeds < 1:
            raise ValueError('--pgo-p2-seeds must be >= 1')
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
            ('repcut_bitmask_boundary', 'WOLVRIX_REPCUT_BITMASK_BOUNDARY'),
            ('tzcnt_compute_dispatch', 'WOLVRIX_GRHSIM_TZCNT_COMPUTE_DISPATCH'),
            ('pgo_cold_split', 'WOLVRIX_GRHSIM_PGO_COLD_SPLIT'),
            ('compact_input_changes', 'WOLVRIX_GRHSIM_COMPACT_INPUT_CHANGES'),
            ('repcut_replicate_clock_gate', 'WOLVRIX_REPCUT_REPLICATE_CLOCK_GATE'),
            ('repcut_cut_registered_memory_reads', 'WOLVRIX_REPCUT_CUT_REGISTERED_MEMORY_READS'),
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
        self._configure_pgo_solver(args)
        if override is not None:
            self.config['partition_communication'] = dict(settings, enabled=override)
        self.xs_config = getattr(args, 'xs_config', None) or self.config.get('xs_config', 'DefaultConfig')
        default_out = 'grhsim32-perf' if self.performance else 'grhsim32'
        if self.bpu_model != 'rtl':
            default_out += '-' + self.bpu_model
            if self.xs_config != 'DefaultConfig':
                raise ValueError('the BPU experiment requires DefaultConfig')
        if self.rob_wb_meta_model == 'cpp':
            default_out += '-rob-wb-cpp'
        if self.ssit_valid_model == 'cpp':
            default_out += '-ssit-valid-cpp'
        if self.dispatch_model == 'cpp':
            default_out += '-dispatch-cpp'
        if self.diff_rat_model == 'cpp':
            default_out += '-diff-rat-cpp'
        self.out = (args.output or ROOT / 'build/xs' / default_out).resolve()
        self.jobs = args.jobs or len(os.sched_getaffinity(0))
        self.cpus = sorted(os.sched_getaffinity(0))
        self.measure_cycles = getattr(args, 'measure_cycles', 100000)
        if self.measure_cycles < 1:
            raise ValueError('--measure-cycles must be positive')
        if self.performance:
            self.runtime = cpu_list(args.runtime_cpus) if args.runtime_cpus else runtime_cpus(self.cpus)
            if len(self.runtime) != 32:
                raise ValueError('runtime CPUs must name 32 distinct CPUs')
        else:
            self.runtime = None
        # An explicit probe mask leaves the build pool and functional smoke
        # inherited, including in a performance build. Keep legacy placement
        # for callers that only specify --runtime-cpus.
        probe_mask = getattr(args, 'pgo_runtime_cpus', None)
        self.pin_build = self.performance and probe_mask is None
        self.pgo_runtime = self.runtime if self.pgo_calibrate else None
        if probe_mask is not None:
            if not self.pgo_calibrate:
                raise ValueError('--pgo-runtime-cpus requires --pgo-calibrate')
            self.pgo_runtime = cpu_list(probe_mask)
            if len(self.pgo_runtime) != 32:
                raise ValueError('PGO runtime CPUs must name 32 distinct CPUs')
        self.aslr_off = False
        self.numa = None
        self.pgo_numa = None
        self.cxx = compiler()
        self.bpu_cxx = os.environ.get('BPU_CLANGXX') or self.cxx
        self.cc = shutil.which(os.environ.get('CC', '')) or shutil.which('clang') or shutil.which('gcc')
        self.host_cxx = shutil.which('g++') or self.cxx
        self.host_cc = shutil.which('gcc') or self.cc
        self.ar = shutil.which('llvm-ar') or shutil.which('ar')
        self.objcopy = shutil.which('llvm-objcopy') or shutil.which('objcopy')
        if not all((self.cxx, self.cc, self.ar, self.objcopy)):
            raise ValueError('a C/C++20 compiler, ar and objcopy must be installed')
        self.build = ROOT / 'build/grhsim32-tools'
        self.bin = self.build / 'bin'
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(('WOLVRIX_GRHSIM_', 'WOLVRIX_REPCUT_', 'WOLVRIX_REPLAY_', 'WOLVRIX_ACTIVITY_',
                                         'WOLVRIX_FOLD_', 'WOLVRIX_POSTCUT_',
                                         'XS_REPCUT_', 'WOLVI_REPCUT_', 'EMU_', 'REPCUT_CODEPAGE_'))
                    and k not in ('LD_PRELOAD', 'LD_LIBRARY_PATH', 'MAKEFLAGS', 'MFLAGS')}
        self.env.update(self.config['options'])
        self.env['LC_ALL'] = 'C'
        self.env['NOOP_HOME'] = str(self.xs)

    def _configure_pgo_solver(self, args):
        self.pgo_stable_solve = bool(getattr(args, 'pgo_stable_solve', False))
        parallel = getattr(args, 'pgo_parallel_solve', None)
        if parallel and self.pgo_stable_solve:
            raise ValueError('choose either --pgo-parallel-solve or --pgo-stable-solve')

        # Resolve after config, CLI and --model-option overrides. Existing
        # profiles and frozen candidates may use a different activity layout.
        options = self.config['options']
        bitmask = 'WOLVRIX_REPCUT_BITMASK_BOUNDARY'
        fused_global = self.pgo_global_repartition and self.postcut_fused_barrier
        fresh = self.pgo_profile is None and self.pgo_from_stage is None and not self.seed_portfolio
        eligible = self.performance and fused_global and self.pgo_buckets >= 2 and fresh
        if (eligible and options.get('WOLVRIX_REPCUT_RECEIVER_PULL') == '1'
                and (parallel is not False or self.pgo_stable_solve)):
            options.setdefault(bitmask, '1')
        if parallel is None:
            parallel = eligible and options.get(bitmask) == '1' and not self.pgo_stable_solve
        self.pgo_parallel_solve = parallel
        self.pgo_activity_solve = self.pgo_stable_solve or self.pgo_parallel_solve
        cache_dir = getattr(args, 'pgo_solver_cache', None)
        self.pgo_solver_cache = Path(cache_dir).resolve() if cache_dir else None
        if self.pgo_solver_cache and not self.pgo_activity_solve:
            raise ValueError('--pgo-solver-cache requires --pgo-stable-solve or --pgo-parallel-solve')
        self.pgo_static_prior = self.pgo_activity_solve or bool(getattr(args, 'pgo_static_prior', False))
        if self.pgo_static_prior and not fused_global:
            raise ValueError('--pgo-static-prior requires fused global PGO')
        if self.pgo_activity_solve and (self.pgo_buckets < 2 or options.get(bitmask) != '1'):
            mode = '--pgo-parallel-solve' if self.pgo_parallel_solve else '--pgo-stable-solve'
            raise ValueError(f'{mode} requires bucketed PGO and bitmask boundaries')

    def _runtime_env(self, timing_path=None, trace=None, *, managed=None):
        if managed is None:
            managed = self.performance
        env = dict(self.env, XS_EMU_THREADS='32',
                   WOLVI_REPCUT_PIN_THREADS='1' if managed else '0')
        if managed:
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

    def _runtime_prefix(self, cpus, numa):
        if cpus is None:
            return []
        command = []
        if self.aslr_off:
            command += ['setarch', platform.machine(), '-R']
        if numa is not None and shutil.which('numactl'):
            command = ['numactl', f'--preferred={numa}', *command]
        command = ['taskset', '-c', ','.join(map(str, cpus)), *command]
        return command

    def _runtime_command(self, binary, cycles, timing_path=None, trace=None, image=None,
                         *, pgo=False, inherited=False):
        cpus, numa = (self.pgo_runtime, self.pgo_numa) if pgo else (self.runtime, self.numa)
        if inherited:
            cpus = None
        env = self._runtime_env(timing_path=timing_path, trace=trace, managed=cpus is not None)
        command = self._runtime_prefix(cpus, numa)
        if cpus is not None:
            command += ['env', 'LD_PRELOAD=' + env['LD_PRELOAD'],
                        'REPCUT_CODEPAGE_MODE=' + env['REPCUT_CODEPAGE_MODE']]
        image_path = (Path(image) if image is not None else self.args.image).resolve()
        command += [
            str(binary), '-i', str(image_path), '--diff', str(self.args.nemu.resolve()),
            '-b', '0', '-e', '0', '-C', str(cycles)]
        if cpus is not None:
            # Keep preload/code-page variables after taskset/numactl/setarch;
            # the helpers themselves must run with the ordinary environment.
            env = dict(env)
            env.pop('LD_PRELOAD')
            env.pop('REPCUT_CODEPAGE_MODE')
        return command, env

    def run_command(self, command, log, env=None, cwd=ROOT):
        log.parent.mkdir(parents=True, exist_ok=True)
        child_env = env or self.env
        # The linked allocator requests THPs for multi-GiB working sets. On
        # fragmented hosts that can stall graph extraction and replay in kernel
        # compaction. Keep code-page policy for probes and emulation separate.
        if (self.pgo_parallel_solve
                and (self.bin / 'grhsim32_initial_graph' in command or
                     self.bin / 'grhsim32_pgo_calibrate' in command or
                     self.bin / 'grhsim32_postcut_refine' in command or
                     (self.bin / 'grhsim32_partition' in command and 'replay' in command))
                and 'MIMALLOC_ALLOW_LARGE_OS_PAGES' not in child_env
                and 'MIMALLOC_LARGE_OS_PAGES' not in child_env):
            child_env = dict(child_env, MIMALLOC_ALLOW_LARGE_OS_PAGES='0')
        with log.open('w') as stream:
            result = subprocess.run(list(map(str, command)), cwd=cwd, env=child_env,
                                    stdout=stream, stderr=subprocess.STDOUT, check=False)
            if result.returncode:
                raise RuntimeError(f'command exited {result.returncode}; log: {log}')

    def stage(self, name):
        print('[grhsim32] ' + name, flush=True)
        save(self.out / 'progress.json', dict(stage=name, time=time.time()))

    def dependencies(self):
        for name in ('wolvrix', 'testcase/xiangshan'):
            if not (ROOT / name / 'CMakeLists.txt').exists() and not (ROOT / name / 'Makefile').exists():
                self.run_command(['git', 'submodule', 'update', '--init', '--recursive', name],
                                 self.out / 'logs' / (name.replace('/', '-') + '-submodule.log'))
        dependencies = (('wolvrix', 'external/slang', 'CMakeLists.txt'),
                        ('wolvrix', 'external/libfst', 'src/fstapi.c'),
                        (self.xs, 'difftest', 'grhsim.mk'),
                        (self.xs, 'ready-to-run', 'coremark-2-iteration.bin'))
        for parent, name, marker in dependencies:
            if not (ROOT / parent / name / marker).exists():
                self.run_command(['git', '-C', ROOT / parent, 'submodule', 'update', '--init', '--recursive', name],
                                 self.out / 'logs' / (name.replace('/', '-') + '-submodule.log'))
        self.stage('build native tools from source')
        self.run_command(['cmake', '-S', NATIVE, '-B', self.build, '-DCMAKE_BUILD_TYPE=Release',
                          f'-DCMAKE_C_COMPILER={self.host_cc}', f'-DCMAKE_CXX_COMPILER={self.host_cxx}'],
                         self.out / 'logs/tools-configure.log')
        self.run_command(['cmake', '--build', self.build, '--target', 'grhsim32_tools', '-j', self.jobs],
                         self.out / 'logs/tools-build.log')
        self.stage('build multi-constraint solver from pinned source')
        source = ROOT / 'build/grhsim32-deps/mt-kahypar'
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
        for name in ('fallback', 'serial-rating', 'parallel'):
            patch_marker = source / f'.grhsim32-{name}-applied'
            if not patch_marker.exists():
                self.run_command(['git', '-C', source, 'apply', NATIVE / f'mt-kahypar-{name}.patch'],
                                 self.out / 'logs' / f'solver-{name}-patch.log')
                patch_marker.touch()
        solver_build = source.parent / 'solver-build-host'
        self.run_command(['cmake', '-S', source, '-B', solver_build, '--preset=default',
                          '-DKAHYPAR_DOWNLOAD_TBB=ON', '-DKAHYPAR_DOWNLOAD_BOOST=OFF',
                          '-DKAHYPAR_DISABLE_HWLOC=ON', '-DLLD_BIN=OFF', f'-DCMAKE_CXX_COMPILER={self.host_cxx}',
                          f'-DCMAKE_C_COMPILER={self.host_cc}'], self.out / 'logs/solver-configure.log')
        self.run_command(['cmake', '--build', solver_build, '--target', 'MtKaHyPar', '-j', self.jobs],
                         self.out / 'logs/solver-build.log')
        self.solver = solver_build / 'mt-kahypar/application/MtKaHyPar'
        self.solver_config = source / 'config/default_preset.ini'

    def inputs(self):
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
        if self.bpu_model != 'rtl':
            from xs_bpu import experiment_inputs
            files = experiment_inputs(files, self.out / 'bpu', self.bpu_model, self.bpu_cxx)
        if self.rob_wb_meta_model == 'cpp':
            from xs_rob_wb_meta import experiment_inputs as rob_inputs
            files = rob_inputs(files, self.out/'rob-wb-meta', self.cxx)
        if self.ssit_valid_model == 'cpp':
            from xs_ssit_valid import experiment_inputs as ssit_inputs
            files = ssit_inputs(files, self.out/'ssit-valid', self.cxx)
        if self.dispatch_model == 'cpp':
            from xs_dispatch_cmodel import experiment_inputs as dispatch_inputs
            files = dispatch_inputs(files, self.out/'dispatch', self.cxx)
        if self.diff_rat_model == 'cpp':
            from xs_diff_rat_buffer import experiment_inputs as diff_rat_inputs
            files = diff_rat_inputs(files, self.out/'diff-rat', self.cxx)
        filelist = self.out / 'input.f'
        filelist.write_text(''.join(str(p) + '\n' for p in files))
        extra = shlex.split(self.args.read_args.read_text()) if self.args.read_args else [
            '-I', str(rtl), '-I', str(self.generated),
            '-I', str(self.xs / 'difftest/src/test/vsrc/common'), '-D', 'DIFFTEST']
        memory = self.out / 'memory.txt'
        memory.write_text(''.join(name + '\n' for name in self.config['memory']['targets']))
        self.stage('read, lower Verilog and convert configured memories')
        frontend_command = [self.bin / 'grhsim32_frontend', self.out / 'memory.grhb', self.config['top']]
        if self.save_raw_json:
            frontend_command += ['--save-raw-json', self.out / 'raw.json']
        if self.whole_graph_dce:
            frontend_command.append('--whole-graph-dce')
        frontend_command += ['--mem-to-reg', memory, self.config['memory']['row_limit'],
                             '--', '-f', filelist, *extra]
        self.run_command(frontend_command, self.out / 'logs/frontend.log')
        if self.whole_graph_dce:
            self._frontend_ran_whole_graph_dce = True

    def memory_checkpoint(self):
        if self.whole_graph_dce:
            dce_grhb = self.out / 'memory.dce.grhb'
            if dce_grhb.exists():
                return dce_grhb
        grhb = self.out / 'memory.grhb'
        legacy = self.out / 'memory.json'
        if grhb.exists():
            return grhb
        if legacy.exists():
            return legacy
        return grhb

    def ensure_whole_graph_dce(self):
        if not self.whole_graph_dce or self._frontend_ran_whole_graph_dce:
            return
        src = self.memory_checkpoint()
        dst = self.out / 'memory.dce.grhb'
        if not src.exists() or src == dst:
            return
        self.stage('run whole-graph DCE before RepCut')
        self.run_command([self.bin / 'grhsim32_partition', 'dce', src, dst],
                         self.out / 'logs/whole-graph-dce.log')

    def _solver_groups(self, runs):
        if self.pgo_parallel_solve:
            return parallel_solver_groups(self.cpus, runs)
        # Keep independent seeds parallel, but avoid races within a cut.
        if self.pgo_stable_solve:
            return stable_solver_groups(self.cpus, runs)
        return solver_groups(self.cpus, runs)

    def _solve_candidates(self, reduced, isolation, groups, folder, *, initial=False, reuse_folder=False):
        from repcut_grhsim_isolated_initial import read_weights, restore_labels

        batch_start = time.monotonic()
        intervals = [None] * len(groups)
        isolated = isolation['isolated']
        parts = 32 - len(isolated)
        options = ['-k', str(parts), '-e', self.config['epsilon'], '-o', 'km1']
        preset = self.solver_config
        anchors, fixed = {}, None
        if self.pgo_parallel_solve and any(len(group) > 1 for group in groups):
            preset = preset.with_name('deterministic_preset.ini')
            options.extend(['--serial-multidim-refinement', '1'])
            if initial:
                _, weights = read_weights(reduced)
                anchors = solver_anchors(weights, parts, Fraction(str(self.config['epsilon'])))
                if anchors:
                    folder.mkdir(parents=True, exist_ok=True)
                    fixed = folder / 'initial.fix'
                    fixed.write_text(''.join(f'{anchors.get(i, -1)}\n' for i in range(len(weights))))
                del weights
        cache = None
        if self.pgo_solver_cache:
            if not self.pgo_parallel_solve and any(len(group) != 1 for group in groups):
                raise ValueError('solver cache requires single-threaded candidates')
            # Keep the ordered thread counts and fixed labels in the parallel
            # cache identity without changing the single-thread cache schema.
            cache = StableSolverCache(self.pgo_solver_cache, self.solver, preset,
                                      reduced, isolation, options if self.pgo_parallel_solve else [*options, '-t', 1],
                                      parallel_threads=map(len, groups) if self.pgo_parallel_solve else None,
                                      fixed=fixed)

        def restore(raw):
            labels = list(map(int, raw.split()))
            if any(i >= len(labels) or labels[i] != part for i, part in anchors.items()):
                raise ValueError('solver violated a fixed vertex assignment')
            return restore_labels(labels, isolation['nodes'], isolated, 32,
                                  contracted_groups=isolation.get('contracted_groups'))

        def one(seed):
            dest = folder / f'seed{seed}'
            dest.mkdir(parents=True, exist_ok=reuse_folder)
            log = dest / 'solver.log'
            labels = None
            cached = cache.lookup(seed) if cache else None
            if cached is not None:
                name, raw = cached
                try:
                    labels = restore(raw)
                except ValueError:
                    pass  # Recompute a malformed or incompatible candidate.
                else:
                    (dest / name).write_bytes(raw)
                    log.write_text(f'Stable solver cache hit, key={cache.key} seed={seed}\n')
            hit = labels is not None
            if not hit:
                prefix = (['taskset', '-c', ','.join(map(str, groups[seed]))]
                          if self.pin_build else [])
                # Recalibration can reuse an output directory. Never publish
                # a file from a previous invocation under a new cache key.
                existing = reuse_folder and any(dest.glob('*.KaHyPar'))
                try:
                    with (tempfile.TemporaryDirectory(dir=dest) if existing else nullcontext(dest)) as out:
                        command = [*prefix, self.solver, '-h', reduced, *options, '-p', preset,
                                   '-t', len(groups[seed]), '--seed', seed, '--verbose', '1',
                                   '--write-partition-file', '1', '--partition-output-folder', Path(out)]
                        if fixed is not None:
                            command.extend(['--fixed', fixed])
                        started = time.monotonic()
                        try:
                            self.run_command(command, log)
                        finally:
                            intervals[seed] = (started - batch_start, time.monotonic() - batch_start)
                        emitted = next(Path(out).glob('*.KaHyPar'))
                        raw = emitted.read_bytes()
                        labels = restore(raw)
                        if existing:
                            emitted.replace(dest / emitted.name)
                except (RuntimeError, StopIteration, ValueError) as error:
                    return dict(seed=seed, status='failed', error=str(error))
                if cache:
                    cache.store(seed, emitted.name, raw)
            assignment = dest / 'assignment.txt'
            assignment.write_text(''.join(f'{p}\n' for p in labels))
            result = dict(seed=seed, assignment=str(assignment), status='pass')
            if cache:
                result['solver_cache_hit'] = hit
            return result

        with ThreadPoolExecutor(max_workers=len(groups)) as pool:
            results = list(pool.map(one, range(len(groups))))
        if self.pgo_parallel_solve:
            # Keep timings separate from the reusable labels and selection inputs.
            runs = [pair for pair in intervals if pair is not None]
            span = max(b for _, b in runs) - min(a for a, _ in runs) if runs else 0.0
            elapsed = time.monotonic() - batch_start
            save(folder / 'solver-timing.json',
                 dict(batch_s=elapsed, solver_span_s=span, intervals_s=intervals,
                      threads=list(map(len, groups)), pinned_cpus=groups if self.pin_build else None))
            print(f'[grhsim32] {folder.name} solver span {span:.2f}s '
                  f'({len(runs)}/{len(groups)} launched), batch {elapsed:.2f}s', flush=True)
        if cache:
            hits = [row['seed'] for row in results if row.get('solver_cache_hit')]
            save(folder / 'solver-cache.json', dict(directory=str(cache.directory), key=cache.key,
                                                    inputs=cache.inputs, hits=hits, runs=len(groups)))
            print(f'[grhsim32] {folder.name} solver cache hits {len(hits)}/{len(groups)}', flush=True)
        return results

    def _score_initial(self, graph, isolated, results):
        viable = [row for row in results if row['status'] == 'pass']
        if not viable:
            return [], []
        command = [str(self.bin / 'grhsim32_score'), str(graph), str(len(isolated))]
        if self.communication_aware:
            report_dir = self.out / 'communication-scores'
            cap = self.config.get('max_boundary_bundle_bits', 2048)
            if type(cap) is not int or not 0 <= cap <= 2147483647:
                raise ValueError('invalid physical boundary bundle limit')
            command.extend(['--communication', str(graph.parent), str(cap), str(report_dir)])
        score = subprocess.check_output(command + [row['assignment'] for row in viable], text=True)
        if self.communication_aware:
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
        return viable, feasible

    def _initial_candidates(self, graph, reduced, isolation, groups, results):
        isolated = isolation['isolated']
        viable, feasible = self._score_initial(graph, isolated, results)
        # If every parallel cut misses a capacity, retry the same seeds
        # without races. A frozen portfolio must never trigger a new solve.
        if (not feasible and self.pgo_parallel_solve and not self.seed_portfolio
                and any(len(group) > 1 for group in groups)):
            save(self.out / 'solves/parallel-attempts.json', results)
            self.stage('retry infeasible initial cuts with one thread per seed')
            groups = stable_solver_groups(self.cpus, len(groups))
            results = self._solve_candidates(reduced, isolation, groups, self.out / 'solves/serial-retry')
            viable, feasible = self._score_initial(graph, isolated, results)
        if not feasible:
            save(self.out / 'solves/result.json', results)
            if not viable:
                raise RuntimeError('all solver attempts failed; see solves/seed*/solver.log')
            raise RuntimeError('none of the eight solves met the six-dimensional capacity constraint')
        # A static prior uses the PGO ledger even before the first probe.
        # The relaxed P2 legality test is only appropriate after refinement.
        return results, feasible if self.pgo_parallel_solve else viable, feasible

    def solve(self):
        from repcut_grhsim_isolated_initial import read_weights, reduce_graph, select_oversized
        self.ensure_whole_graph_dce()
        self.stage('extract fresh six-axis graph from current RTL')
        folder = self.out / 'initial_graph'
        graph_command = [self.bin / 'grhsim32_initial_graph', self.memory_checkpoint(), folder, 'clock']
        if (self.bpu_model != 'rtl' or self.rob_wb_meta_model == 'cpp' or
                self.ssit_valid_model == 'cpp' or self.dispatch_model == 'cpp' or
                self.diff_rat_model == 'cpp'):
            graph_command.append('--allow-known-compute-upper-bounds')
        if self.pre_bank_accumulate:
            graph_command.append('--pre-bank-accumulate')
        if self.postcut_refine:
            graph_command.extend(['--export-postcut-only' if self.pgo_static_prior else '--export-postcut-model',
                                  str(folder / 'postcut_model.bin')])
            if self.pgo_calibrate:
                graph_command.extend(['--export-postcut-op-table', str(folder / 'postcut_op_table.bin')])
        cut_reg_mem_reads = str(
            self.config.get('options', {}).get('WOLVRIX_REPCUT_CUT_REGISTERED_MEMORY_READS', '0')
        ).strip().lower() in ('1', 'true', 'yes', 'on')
        if self.communication_aware or cut_reg_mem_reads:
            scale = self.communication_settings.get('state_edge_word_scale', 16)
            graph_command.extend(['--state-edge-scale', str(scale)])
            if not self.communication_aware:
                graph_command.append('--no-export-communication')
        eps_fraction = Fraction(str(self.config['epsilon']))
        if eps_fraction != Fraction(5, 100):
            graph_command.extend(['--epsilon', f'{eps_fraction.numerator}/{eps_fraction.denominator}'])
        self.run_command(graph_command,
                         self.out / 'logs/initial-graph.log')
        seed_model = folder / 'postcut_model.bin'
        if self.pgo_static_prior:
            # The normalized GRH demand graph already has both phase estimates.
            # Avoid a second, scheduled copy of the graph just for solver weights.
            prior = folder / 'prior'
            command = [self.bin / 'grhsim32_pgo_calibrate', 'reweight-hgr', seed_model, prior,
                       '--static-op-table', folder / 'postcut_op_table.bin', '--partitions', 32,
                       '--epsilon', f'{eps_fraction.numerator}/{eps_fraction.denominator}',
                       '--out-model', prior / 'model.bin']
            if self.env.get('WOLVRIX_REPCUT_BITMASK_BOUNDARY') == '1':
                command.append('--bitmask-boundary')
            self.run_command(command, self.out / 'logs/static-prior.log')
            for src, dst in [('initial_pgo.hgr', 'initial.hgr'), ('reduced_pgo.hgr', 'reduced.hgr'),
                             ('isolation_pgo.json', 'isolation.json')]:
                (prior / src).replace(folder / dst)
            seed_model = prior / 'model.bin'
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
        self.stage('solve eight independent initial assignments')
        groups = self._solver_groups(self.config['solver_runs'])

        if self.seed_portfolio:
            frozen = Path(self.seed_portfolio).resolve()
            with graph.open('rb') as current, (frozen / 'initial_graph/initial.hgr').open('rb') as previous:
                if hashlib.file_digest(current, 'sha256').digest() != hashlib.file_digest(previous, 'sha256').digest():
                    raise ValueError('saved seed portfolio was solved on a different HGR')

            def frozen_seed(seed):
                # Keep the original path in the legacy JSON as well as the original label bytes.
                assignment = frozen / 'solves' / f'seed{seed}' / 'assignment.txt'
                with assignment.open() as stream:
                    labels = [int(line) for line in stream]
                counts = Counter(labels)
                if (len(labels) != isolation['nodes'] or set(counts) != set(range(32)) or
                    any(labels[atom] != lane or counts[lane] != 1 for lane, atom in enumerate(isolated))):
                    raise ValueError(f'invalid frozen partition labels for seed {seed}')
                return dict(seed=seed, assignment=str(assignment), status='pass')

            with ThreadPoolExecutor(max_workers=len(groups)) as pool:
                results = list(pool.map(frozen_seed, range(len(groups))))
        else:
            results = self._solve_candidates(reduced, isolation, groups, self.out / 'solves', initial=True)
        results, viable, feasible = self._initial_candidates(graph, reduced, isolation, groups, results)
        self._viable_seeds = viable
        self._isolated_atoms = isolated
        self._solve_attempts = results
        if self.postcut_refine:
            cap = self.config.get('max_boundary_bundle_bits', 2048)
            if type(cap) is not int or not 0 <= cap <= 2147483647:
                raise ValueError('invalid physical boundary bundle limit')
            postcut_sel = self.out / 'postcut-seed-selection.json'
            postcut_extra = ['--fused-barrier'] if self.postcut_fused_barrier else []
            self.run_command([self.bin / 'grhsim32_postcut_refine', 'select-seed',
                              seed_model, len(isolated), cap, postcut_sel,
                              *postcut_extra, *[row['assignment'] for row in viable]],
                             self.out / 'logs/postcut-select.log')
            sel_data = read(postcut_sel)
            for idx, entry in enumerate(sel_data['seeds']):
                viable[idx]['postcut_objective'] = entry['summary']['objective']
                viable[idx]['bundled_total_words'] = entry['summary']['bundled_total_words']
            selected = viable[sel_data['selected_materialized_index']]
            chosen_path = Path(selected['assignment'])
            if self.postcut_local_refine:
                refined_dir = self.out / 'postcut-refined'
                refined_assign = refined_dir / 'assignment.txt'
                self.run_command([self.bin / 'grhsim32_postcut_refine', 'refine',
                                  seed_model, len(isolated), cap,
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
            from grhsim32_communication import select_static_seed
            selected = select_static_seed(feasible, self.communication_settings['seed_policy'])
        else:
            selected = min(feasible, key=lambda row: (row['km1'], row['seed']))
        save(self.out / 'selection.json', dict(selected=selected, attempts=results, isolated=isolated))
        return Path(selected['assignment'])

    def measure_pgo_work(self, emu, image, folder, suffix):
        """Use the same clean measurement window for both calibration stages."""
        from grhsim32_pgo_probe import parse_part_timing_from_jsonl_or_log, subtract_part_timings

        def capture(tag, cycles):
            timing = folder / f'clean_{tag}{suffix}.timing.jsonl'
            log = folder / f'clean_{tag}{suffix}.log'
            cmd, env = self._runtime_command(emu, cycles, timing_path=timing, image=image, pgo=True)
            self.run_command(cmd, log, env=dict(env, XS_REPCUT_STEP_TIMING='1'))
            return parse_part_timing_from_jsonl_or_log(timing, log)

        end = capture('end', self.pgo_warmup_cycles + self.pgo_sample_cycles)
        if end is None or not self.pgo_warmup_cycles:
            return end
        start = capture('warmup', self.pgo_warmup_cycles)
        return subtract_part_timings(end, start) if start is not None else None

    def refine_pgo_candidate(self, labels):
        """Reprice the selected layout once, preserving its physical partition order."""
        folder = self.out / 'pgo-feedback'
        self.emit(folder, labels)
        emu = folder / 'harness/grhsim-compile/emu'
        self.stage('measure and refine the selected PGO candidate')
        samples = []
        for idx, image in enumerate([self.args.image.resolve(), *self.pgo_extra_images]):
            timing = self.measure_pgo_work(emu, image, folder, f'_w{idx}')
            if timing is None:
                raise RuntimeError(f'missing PGO feedback timing for {image}')
            work = [sum(row) for row in zip(*timing, strict=True)]
            if len(work) != 32 or not all(math.isfinite(t) and t > 0.0 for t in work):
                raise RuntimeError(f'invalid PGO feedback timing for {image}')
            # Equal workload weights regardless of host frequency and workload intensity.
            mean = statistics.mean(work)
            samples.append(dict(image=str(image), total_ms=work, relative=[t / mean for t in work]))
        weights = [statistics.mean(row) for row in zip(*(s['relative'] for s in samples), strict=True)]
        save(folder / 'timings.json', dict(samples=samples, relative=weights))
        work_file = folder / 'part-work.txt'
        work_file.write_text(' '.join(map(str, weights)) + '\n')
        selection = read(self.out / 'selection.json')
        result = folder / 'refined_assignment.txt'
        report = folder / 'report.json'
        self.run_command([self.bin / 'grhsim32_postcut_refine', 'refine',
                          selection['pgo_p2_model'], len(selection['isolated']),
                          self.config.get('max_boundary_bundle_bits', 2048),
                          folder / 'assignment.txt', result, report,
                          '--fused-barrier', '--part-work', work_file], folder / 'refine.log')
        if read(report)['after']['neg_cut_pairs']:
            raise RuntimeError('PGO feedback refinement cut a negative-edge dependency')
        selection.update(pre_feedback_assignment=str(labels), retained_assignment=str(result),
                         pgo_feedback_report=str(report))
        save(self.out / 'selection.json', selection)
        return result

    def collect_pgo_profile(self, stage1_labels: Path) -> Path:
        from grhsim32_pgo_probe import (
            build_pgo_probe_stage,
            merge_raw_counts_to_pgo_profile,
        )
        compile_clean = None
        if self.pgo_from_stage is not None:
            source_stage = self.pgo_from_stage
        else:
            source_stage = self.out / 'stage1'
            self.emit(source_stage, stage1_labels, emit_pgo_probe_hooks=True,
                      defer_compile=self.pgo_parallel_solve)
            if self.pgo_parallel_solve:
                def compile_clean(jobs):
                    self.compile(source_stage, jobs=jobs, probe_stage=True)
        self.stage('instrument and run short PGO probe')
        probe_images = [self.args.image.resolve(), *self.pgo_extra_images]
        if self.pgo_buckets >= 2:
            raw_per_w = max(2, min(32, self.pgo_buckets // max(1, len(probe_images))))
            if raw_per_w >= 8:
                per_w_buckets = max(8, (raw_per_w // 4) * 4)
            elif raw_per_w >= 4:
                per_w_buckets = 4
            else:
                per_w_buckets = 2
        else:
            per_w_buckets = 1
        probe_stage = self.out / 'pgo_probe'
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
            num_buckets=per_w_buckets,
            compile_clean=compile_clean,
        )
        pgo_dir = self.out / 'pgo'
        pgo_dir.mkdir(parents=True, exist_ok=True)
        profile_path = pgo_dir / 'pgo_profile.bin'
        total_cycles = self.pgo_warmup_cycles + self.pgo_sample_cycles
        clean_emu = source_stage / 'harness/grhsim-compile/emu'
        raw_runs = []
        for idx, img_path in enumerate(probe_images):
            if not img_path.is_file():
                raise FileNotFoundError(f'PGO probe image not found: {img_path}')
            slug = re.sub(r'[^A-Za-z0-9_.-]+', '_', img_path.stem).strip('_') or f'img{idx}'
            suffix = '' if idx == 0 else f'_w{idx}_{slug}'
            raw_dump = pgo_dir / f'pgo_raw_counts{suffix}.bin'
            cmd, run_env = self._runtime_command(
                built['emu'], total_cycles, timing_path=pgo_dir / f'probe{suffix}.timing.jsonl',
                image=img_path, pgo=True)
            run_env = dict(
                run_env,
                XS_REPCUT_STEP_TIMING='1',
                WOLVRIX_PGO_RAW_OUT=str(raw_dump),
                WOLVRIX_PGO_WARMUP_CYCLES=str(self.pgo_warmup_cycles),
                WOLVRIX_PGO_SAMPLE_CYCLES=str(self.pgo_sample_cycles),
            )
            self.run_command(cmd, pgo_dir / f'probe{suffix}.log', env=run_env)

            clean_part_timings = (self.measure_pgo_work(clean_emu, img_path, pgo_dir, suffix)
                                  if clean_emu.is_file() else None)
            raw_runs.append({
                'label': img_path.stem,
                'raw_path': raw_dump,
                'clean_part_timings': clean_part_timings,
            })

        summary = merge_raw_counts_to_pgo_profile(
            raw_runs, built['manifest'], profile_path, envelope_floor=self.pgo_envelope_floor)
        save(pgo_dir / 'probe-summary.json', summary)
        return profile_path

    def calibrate_pgo(self, stage1_labels: Path, profile_path: Path) -> Path:
        self.stage('calibrate post-cut model and refine Stage-2A partition from PGO profile')
        folder = self.out / 'initial_graph'
        pgo_dir = self.out / 'pgo'
        pgo_dir.mkdir(parents=True, exist_ok=True)
        cap = self.config.get('max_boundary_bundle_bits', 2048)
        pgo_model = folder / 'postcut_model_pgo.bin'
        calib_report = pgo_dir / 'calibration-report.json'
        stage1_assign_for_calib = (self.pgo_from_stage / 'assignment.txt'
                                   if (self.pgo_from_stage is not None and (self.pgo_from_stage / 'assignment.txt').is_file())
                                   else stage1_labels)
        calib_cmd = [
            self.bin / 'grhsim32_pgo_calibrate', 'calibrate',
            folder / 'postcut_model.bin', folder / 'postcut_op_table.bin', profile_path,
            stage1_assign_for_calib, len(self._isolated_atoms), cap, pgo_model, calib_report,
            '--lambda', str(self.pgo_lambda),
        ]
        if self.pgo_global_repartition:
            calib_cmd.extend(['--gamma-emp', '0.35', '--rho-min', '0.86', '--rho-max', '1.25'])
        if self.env.get('WOLVRIX_REPCUT_BITMASK_BOUNDARY') == '1':
            calib_cmd.append('--bitmask-boundary')
            if self.pgo_static_prior:
                calib_cmd.append('--layout-transfer')
        activity_model = folder / 'postcut_model_activity.bin'
        if self.pgo_activity_solve:
            calib_cmd.extend(['--activity-model', activity_model])
        self.run_command(calib_cmd, self.out / 'logs/pgo-calibrate.log')
        postcut_extra = ['--fused-barrier'] if self.postcut_fused_barrier else []
        prev_selection = read(self.out / 'selection.json') if (self.out / 'selection.json').is_file() else {}
        if self.pgo_global_repartition:
            self.stage('reweight six-axis HGR from PGO model and globally repartition')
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
            if self.pgo_static_prior:
                reweight_cmd.append('--layout-transfer')
            refine_model = p2_model
            if self.pgo_activity_solve:
                reweight_cmd.extend(['--activity-model', activity_model])
                refine_model = p2_graph_dir / 'postcut_model_activity_p2.bin'
            orig_iso_path = folder / 'isolation.json'
            if orig_iso_path.is_file():
                reweight_cmd.extend(['--preserve-isolation', orig_iso_path])
            self.run_command(reweight_cmd, self.out / 'logs/pgo-p2-reweight-hgr.log')
            p2_isolation = read(p2_graph_dir / 'isolation_pgo.json')
            p2_isolated = p2_isolation['isolated']
            refine_isolated = 0 if self.pgo_release_isolation else len(p2_isolated)
            p2_reduced = p2_graph_dir / 'reduced_pgo.hgr'
            groups = self._solver_groups(self.pgo_p2_seeds)

            p2_results = self._solve_candidates(p2_reduced, p2_isolation, groups,
                                                pgo_dir / 'p2_solves', reuse_folder=True)
            p2_viable = [row for row in p2_results if row['status'] == 'pass']
            if not p2_viable:
                save(pgo_dir / 'p2_solves/result.json', p2_results)
                raise RuntimeError('all Phase P2 solver attempts failed; see pgo/p2_solves/seed*/solver.log')
            if (refine_isolated == len(self._isolated_atoms)
                    and Path(stage1_assign_for_calib).is_file()):
                s1_fb_dir = pgo_dir / 'p2_solves' / 'stage1_fallback'
                s1_fb_dir.mkdir(parents=True, exist_ok=True)
                s1_fb_assign = s1_fb_dir / 'assignment.txt'
                shutil.copyfile(stage1_assign_for_calib, s1_fb_assign)
                p2_viable.append(dict(
                    seed='stage1_fallback',
                    assignment=str(s1_fb_assign),
                    status='pass',
                ))

            if self.postcut_local_refine:
                refine_threads = min(len(p2_viable), max(1, self.jobs))
                if len(p2_viable) > 1:
                    tasks_tsv = pgo_dir / 'p2_solves/refine_tasks.tsv'
                    task_lines = []
                    updated = []
                    for row in p2_viable:
                        s_dir = Path(row['assignment']).parent
                        ref_a = s_dir / 'refined_assignment.txt'
                        ref_r = s_dir / 'refine-report.json'
                        ref_l = s_dir / 'refine.log'
                        task_lines.append(f"{row['assignment']}\t{ref_a}\t{ref_r}\t{ref_l}\n")
                        updated.append(dict(row, refined_assignment=str(ref_a), refine_report=str(ref_r)))
                    tasks_tsv.write_text(''.join(task_lines))
                    self.run_command(
                        [self.bin / 'grhsim32_postcut_refine', 'refine-batch',
                         refine_model, refine_isolated, cap, tasks_tsv,
                         '--threads', str(refine_threads),
                         *postcut_extra],
                        self.out / 'logs/pgo-p2-refine-batch.log',
                    )
                    p2_viable = updated
                else:
                    row = p2_viable[0]
                    s_dir = Path(row['assignment']).parent
                    ref_a = s_dir / 'refined_assignment.txt'
                    ref_r = s_dir / 'refine-report.json'
                    self.run_command(
                        [self.bin / 'grhsim32_postcut_refine', 'refine',
                         refine_model, refine_isolated, cap,
                         row['assignment'], ref_a, ref_r,
                         *postcut_extra],
                        s_dir / 'refine.log',
                    )
                    p2_viable = [dict(row, refined_assignment=str(ref_a), refine_report=str(ref_r))]
                cand_paths = [row['refined_assignment'] for row in p2_viable]
            else:
                cand_paths = [row['assignment'] for row in p2_viable]

            p2_sel = pgo_dir / 'p2-seed-selection.json'
            select_extra = list(postcut_extra)
            if self.ccx_groups >= 2:
                select_extra.extend(['--ccx-groups', str(self.ccx_groups), '--ccx-host-lane', '9'])
            self.run_command(
                [self.bin / 'grhsim32_postcut_refine', 'select-seed',
                 p2_model, refine_isolated, cap, p2_sel,
                 *select_extra, *cand_paths],
                self.out / 'logs/pgo-p2-postcut-select.log',
            )
            sel_data = read(p2_sel)
            for idx, entry in enumerate(sel_data['seeds']):
                p2_viable[idx]['pgo_postcut_objective'] = entry['summary']['objective']
                p2_viable[idx]['pgo_postcut_selection_objective'] = entry.get(
                    'selection_objective', entry['summary']['objective']
                )
                if 'ccx_intra_active_after_pct' in entry:
                    p2_viable[idx]['ccx_intra_active_after_pct'] = entry['ccx_intra_active_after_pct']
                    p2_viable[idx]['ccx_cross_active_comm'] = entry['ccx_cross_active_comm']
                p2_viable[idx]['pgo_bundled_total_words'] = entry['summary']['bundled_total_words']
            selected = p2_viable[sel_data['selected_materialized_index']]
            chosen_path = Path(selected['assignment'])
            if self.postcut_local_refine:
                refined_dir = self.out / 'pgo-p2-postcut-refined'
                refined_dir.mkdir(parents=True, exist_ok=True)
                refined_assign = refined_dir / 'assignment.txt'
                shutil.copyfile(selected['refined_assignment'], refined_assign)
                shutil.copyfile(selected['refine_report'], refined_dir / 'report.json')
                chosen_path = refined_assign
            ccx_report_path = None
            if self.ccx_groups >= 2:
                ccx_dir = chosen_path.parent
                pre_ccx = ccx_dir / 'assignment_pre_ccx.txt'
                shutil.copyfile(chosen_path, pre_ccx)
                ccx_report_path = ccx_dir / 'ccx-cluster-report.json'
                self.run_command(
                    [self.bin / 'grhsim32_postcut_refine', 'cluster-ccx',
                     p2_model, refine_isolated, pre_ccx, chosen_path, ccx_report_path,
                     '--groups', str(self.ccx_groups), '--host-lane', '9'],
                    self.out / 'logs/pgo-p2-cluster-ccx.log',
                )
            save(self.out / 'selection.json', dict(
                prev_selection,
                stage1_selected=prev_selection.get('selected'),
                stage1_retained_assignment=str(stage1_labels),
                selected=selected,
                attempts=self._solve_attempts,
                isolated=[] if self.pgo_release_isolation else p2_isolated,
                mtk_isolated=p2_isolated,
                stage1_isolated=self._isolated_atoms,
                p2_attempts=p2_results,
                postcut_refined=self.postcut_local_refine,
                postcut_fused_barrier=self.postcut_fused_barrier,
                pgo_calibrated=True,
                pgo_global_repartition=True,
                pgo_release_isolation=self.pgo_release_isolation,
                ccx_groups=self.ccx_groups,
                ccx_cluster_report=str(ccx_report_path) if ccx_report_path else None,
                pgo_p2_seeds=self.pgo_p2_seeds,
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

    def emit(self, stage, labels, *, emit_pgo_probe_hooks=False, defer_compile=False):
        self.stage('replay and generate ' + stage.name)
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
        if emit_pgo_probe_hooks:
            replay.append('--emit-pgo-probe-hooks')
        if not self.save_partitioned_json:
            replay.append('--no-store-json')
        replay_env = self.env
        if not emit_pgo_probe_hooks and (
            self.env.get('WOLVRIX_GRHSIM_PGO_COLD_SPLIT') == '1'
            or self.env.get('WOLVRIX_GRHSIM_TZCNT_COMPUTE_DISPATCH') == '1'
        ):
            cand_prof = self.pgo_profile if (self.pgo_profile is not None and self.pgo_profile.is_file()) else (self.out / 'pgo/pgo_profile.bin')
            if cand_prof.is_file() and not self.env.get('WOLVRIX_GRHSIM_PGO_PROFILE_PATH'):
                replay_env = dict(self.env, WOLVRIX_GRHSIM_PGO_PROFILE_PATH=str(cand_prof.resolve()))
        # Keep the static prior and probe on the same commit representation.
        # Only change the lowering after calibration, including feedback replays.
        if self.pgo_stage2_sparse_commit and not emit_pgo_probe_hooks:
            replay_env = dict(replay_env, WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY='1')
        if replay_env is not self.env:
            self.run_command(replay, stage / 'replay.log', env=replay_env)
        else:
            self.run_command(replay, stage / 'replay.log')
        if not defer_compile:
            self.compile(stage, probe_stage=emit_pgo_probe_hooks)

    def harness(self, stage, *, jobs=None):
        archive = stage / 'package/libgrhsim_SimTop.a'
        archives = []
        if self.bpu_model == 'cpp':
            archives.append(self.out/'bpu/libxs_bpu.a')
        if self.rob_wb_meta_model == 'cpp':
            archives.append(self.out/'rob-wb-meta/libxs_rob_wb_meta.a')
        if self.ssit_valid_model == 'cpp':
            archives.append(self.out/'ssit-valid/libxs_ssit_valid.a')
        if self.dispatch_model == 'cpp':
            archives.append(self.out/'dispatch/libxs_dispatch.a')
        if self.diff_rat_model == 'cpp':
            archives.append(self.out/'diff-rat/libxs_diff_rat_buffer.a')
        link_flags = '$(SIM_LDFLAGS) -ldl $(PGO_LDFLAGS) -pthread'
        if archives:
            link_flags += ' ' + shlex.join(map(str, archives))
        command = ['make', f'-j{jobs or self.jobs}', '-C', self.xs / 'difftest', 'emu-grhsim',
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

    def compile(self, stage, *, jobs=None, probe_stage=False):
        jobs = jobs or self.jobs
        self.stage('compile ' + stage.name)
        filelist = self.out/'input.f'
        if filelist.exists():
            inputs = filelist.read_text().splitlines()
            dispatch_bound = str(self.out/'dispatch/Dispatch.sv') in inputs
            if dispatch_bound != (self.dispatch_model == 'cpp'):
                raise ValueError('Dispatch mode differs from the emitted model')
        elif self.dispatch_model == 'cpp':
            raise ValueError('Dispatch CModel input manifest is absent')
        package, objects = stage / 'package', stage / 'objects'
        objects.mkdir()
        names = re.search(r'^SRCS :=(.*)$', (package / 'Makefile').read_text(), re.M)[1].split()
        flags = model_flags(self.cxx)
        # The clean training binary and the probe overlay share Stage 1 code.
        # Only the numbered schedule batches of a calibrated replay opt in.
        extra = schedule_cmov_flags(self.cxx) if self.pgo_stage2_keep_cmov and not probe_stage else ()
        schedule_re = re.compile(r'grhsim_.+_model_sched_\d+\.cpp')
        unit_flags = [flags + extra if extra and schedule_re.fullmatch(name) else flags for name in names]
        use_pch = self.enable_pch and compiler_is_clang(self.cxx)
        pch_unit_re = re.compile(r'^(grhsim_.+_model)_(?:state(?:_[^/]+)?|eval|sched_[^/]+|cold_sinks_[^/]+)\.cpp$')
        header_hashes = {}
        header_includes = {}
        existing_cached_objs = set()
        compiler_sig = b''
        io_workers = max(1, min(jobs, 64))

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
                                       flags, 'exact-target-v1']).encode()

            def hash_header(hp):
                raw_h = hp.read_bytes()
                return hp.name, hashlib.sha256(raw_h).hexdigest(), _quoted_includes(raw_h)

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
                    direct_incs = _quoted_includes(src_bytes)
                    rec = [meta[0], meta[1], meta[2], src_digest.hex(), direct_incs]
                    with tu_lock:
                        updated_tu_digests[name] = rec
                        tu_digest_dirty = True

                h = hashlib.sha256(compiler_sig)
                if unit_flags[idx] != flags:
                    h.update(b'\0UNIT_FLAGS:' + json.dumps(unit_flags[idx]).encode())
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
        target_retries = [None] * len(names)

        with _managed_compile_scratch(scratch_parent) as scratch:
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
                worker_count = min(jobs, 128, total_tasks)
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
                                    [self.cxx, *flags, '-pthread', '-Wno-pragma-once-outside-header',
                                     '-I', package, '-x', 'c++-header', package / hdr, '-o', pch_path],
                                    (objects / hdr).with_suffix('.hpp.pch.log'))
                                for idx in sorted(active_pch_headers[hdr], key=lambda i: (-src_sizes[i], i)):
                                    pq.put((1, -src_sizes[idx], next_seq(), 'cpp', (idx, pch_path)))
                            else:
                                idx, pch_path = payload
                                name = names[idx]
                                stage_obj = objects / Path(name).with_suffix('.o')
                                cache_entry = cache_entries[idx]
                                pch_args = ['-include-pch', pch_path] if pch_path is not None else []
                                target_obj = stage_obj if mocked_run else scratch / Path(name).with_suffix('.o')
                                target_obj.parent.mkdir(parents=True, exist_ok=True)
                                log_file = stage_obj.with_suffix('.log')
                                try:
                                    self._run_compile_command(
                                        [self.cxx, *unit_flags[idx], '-pthread', '-I', package, *pch_args,
                                         '-c', package / name, '-o', target_obj],
                                        log_file)
                                except RuntimeError:
                                    err_txt = log_file.read_text(errors='replace') if log_file.is_file() else ''
                                    if 'Cannot emit physreg copy instruction' in err_txt:
                                        retry_flag = '-mno-avx512f'
                                    elif ('Stack dump:' in err_txt and
                                          'Running pass "slp-vectorizer"' in err_txt):
                                        retry_flag = '-fno-slp-vectorize'
                                    else:
                                        raise
                                    # Changed codegen flags invalidate the cache key. Keep this
                                    # object's retry local to the build and skip the original PCH.
                                    self._run_compile_command(
                                        [self.cxx, *unit_flags[idx], retry_flag, '-pthread', '-I', package,
                                         '-c', package / name, '-o', target_obj],
                                        stage_obj.with_suffix('.retry.log'))
                                    target_retries[idx] = retry_flag
                                    cache_entry = None
                                align_object(target_obj, self.objcopy)
                                if cache_entry is not None and (not mocked_run or target_obj.exists()):
                                    ensure_cache_parent(cache_entry.parent)
                                    tmp_entry = cache_entry.with_name(
                                        f'{cache_entry.name}.tmp.{os.getpid()}.{threading.get_ident()}')
                                    shutil.copyfile(target_obj, tmp_entry)
                                    tmp_entry.replace(cache_entry)
                                    if not mocked_run:
                                        target_obj.unlink(missing_ok=True)
                                    compiled[idx] = cache_entry
                                else:
                                    compiled[idx] = target_obj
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
            retries = {'-mno-avx512f': []}
            for name, flag in zip(names, target_retries):
                if flag:
                    retries.setdefault(flag, []).append(name)
            save(stage / 'compile-retries.json', retries)
            response = stage / 'objects.rsp'
            response.write_text(''.join('"' + str(obj) + '"\n' for obj in compiled))
            if mocked_run:
                self._run_compile_command([self.ar, 'rcs', package / 'libgrhsim_SimTop.a', '@' + str(response)],
                                          stage / 'archive.log')
            else:
                scratch_ar = scratch / 'libgrhsim_SimTop.a'
                self._run_compile_command([self.ar, 'rcs', scratch_ar, '@' + str(response)],
                                          stage / 'archive.log')
                shutil.copyfile(scratch_ar, package / 'libgrhsim_SimTop.a')
        self.harness(stage, jobs=jobs)

    def simulate(self, stage, folder, name, cycles=100000, trace=None, *, inherited=False):
        folder.mkdir(parents=True, exist_ok=True)
        binary = stage / 'harness/grhsim-compile/emu'
        managed = self.performance and not inherited
        timing_path = folder / (name + '.timing.jsonl') if managed else None
        command, env = self._runtime_command(binary, cycles, timing_path=timing_path, trace=trace,
                                             inherited=inherited)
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
                    performance_mode=managed)

    def measure(self, stage, folder, repeats=8):
        if not self.performance:
            raise RuntimeError('walltime measurement requires --performance')
        self.stage('final functional and walltime runs: ' + stage.name)
        self.simulate(stage, folder, 'smoke', 100, inherited=not self.pin_build)
        runs = [self.simulate(stage, folder, f'run{i + 1:02d}', self.measure_cycles) for i in range(repeats)]
        save(folder / 'summary.json', dict(runs=runs, measure_cycles=self.measure_cycles,
                                         walltime_median_s=statistics.median(r['elapsed_s'] for r in runs),
                                         host_median_s=statistics.median(r['host_s'] for r in runs)))
        return runs

    def functional_smoke(self, stage, folder):
        self.stage('functional smoke: ' + stage.name)
        run = self.simulate(stage, folder, 'smoke', 100, inherited=not self.pin_build)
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
        if self.runtime is None and self.pgo_runtime is None:
            return
        self.aslr_off = shutil.which('setarch') is not None and subprocess.run(
            ['setarch', platform.machine(), '-R', 'true'], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL).returncode == 0
        for path in Path('/sys/devices/system/node').glob('node[0-9]*/cpulist'):
            cpus = set(cpu_list(path.read_text().strip()))
            if self.runtime and set(self.runtime) <= cpus:
                self.numa = int(path.parent.name[4:])
            if self.pgo_runtime and set(self.pgo_runtime) <= cpus:
                self.pgo_numa = int(path.parent.name[4:])

    def run_existing(self):
        from xs_bpu import CXX_IMPLEMENTATION
        from xs_dispatch_cmodel import IMPLEMENTATION as DISPATCH_IMPLEMENTATION
        from xs_diff_rat_buffer import IMPLEMENTATION as DIFF_RAT_IMPLEMENTATION
        result = read(self.out / 'result.json')
        built_config = read(self.out / 'configuration.json')
        if built_config.get('ssit_valid_model', 'rtl') != self.ssit_valid_model:
            raise ValueError('rebuild with the selected SSIT valid-array model')
        if built_config.get('dispatch_model', 'rtl') != self.dispatch_model:
            raise ValueError('rebuild with the selected Dispatch model')
        expected_dispatch = DISPATCH_IMPLEMENTATION if self.dispatch_model == 'cpp' else None
        if built_config.get('dispatch_implementation') != expected_dispatch:
            raise ValueError('rebuild with the selected Dispatch implementation')
        if built_config.get('diff_rat_model', 'rtl') != self.diff_rat_model:
            raise ValueError('rebuild with the selected DiffRatStateBuffer model')
        expected_diff_rat = DIFF_RAT_IMPLEMENTATION if self.diff_rat_model == 'cpp' else None
        if built_config.get('diff_rat_implementation') != expected_diff_rat:
            raise ValueError('rebuild with the selected DiffRatStateBuffer implementation')
        if built_config.get('rob_wb_meta_model', 'rtl') != self.rob_wb_meta_model:
            raise ValueError('rebuild with the selected ROB metadata model')
        if built_config.get('bpu_model', 'rtl') != self.bpu_model:
            raise ValueError('BPU model does not match the selected build')
        if self.bpu_model == 'cpp' and built_config.get('bpu_implementation') != CXX_IMPLEMENTATION:
            raise ValueError(f'rebuild the cpp target with the selected BPU model {CXX_IMPLEMENTATION}')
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
        if bool(built_config.get('pgo_stage2_sparse_commit', False)) != self.pgo_stage2_sparse_commit:
            raise ValueError('rebuild with the selected --pgo-stage2-sparse-commit mode')
        if bool(built_config.get('pgo_stage2_keep_cmov', False)) != self.pgo_stage2_keep_cmov:
            raise ValueError('rebuild with the selected --pgo-stage2-keep-cmov mode')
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

    def write_configuration(self):
        from xs_bpu import CXX_IMPLEMENTATION
        from xs_dispatch_cmodel import IMPLEMENTATION as DISPATCH_IMPLEMENTATION
        from xs_diff_rat_buffer import IMPLEMENTATION as DIFF_RAT_IMPLEMENTATION
        save(self.out / 'configuration.json', dict(config=self.config, xs_config=self.xs_config,
                                                  xiangshan_source=str(self.xs), compiler=self.cxx, jobs=self.jobs,
                                                  model_flags=model_flags(self.cxx),
                                                  bpu_compiler=self.bpu_cxx if self.bpu_model == 'cpp' else None,
                                                  bpu_implementation=CXX_IMPLEMENTATION if self.bpu_model == 'cpp' else None,
                                                  performance=self.performance, bpu_model=self.bpu_model,
                                                  rob_wb_meta_model=self.rob_wb_meta_model, ssit_valid_model=self.ssit_valid_model,
                                                  dispatch_model=self.dispatch_model,
                                                  dispatch_implementation=(DISPATCH_IMPLEMENTATION
                                                                          if self.dispatch_model == 'cpp' else None),
                                                  diff_rat_model=self.diff_rat_model,
                                                  diff_rat_implementation=(DIFF_RAT_IMPLEMENTATION
                                                                          if self.diff_rat_model == 'cpp' else None),
                                                  runtime_cpus=self.runtime,
                                                  pgo_runtime_cpus=self.pgo_runtime,
                                                  pin_build=self.pin_build, ccx_groups=self.ccx_groups,
                                                  measure_cycles=self.measure_cycles if self.performance else None,
                                                  codepages=self.args.codepages if self.performance else None,
                                                  pre_bank_accumulate=self.pre_bank_accumulate,
                                                  whole_graph_dce=self.whole_graph_dce,
                                                  postcut_refine=self.postcut_refine,
                                                  postcut_local_refine=self.postcut_local_refine if self.postcut_refine else False,
                                                  postcut_fused_barrier=self.postcut_fused_barrier if self.postcut_refine else False,
                                                  pgo_calibrate=self.pgo_calibrate,
                                                  pgo_global_repartition=self.pgo_global_repartition,
                                                  pgo_static_prior=self.pgo_static_prior,
                                                  pgo_stable_solve=self.pgo_stable_solve,
                                                  pgo_parallel_solve=self.pgo_parallel_solve,
                                                  pgo_feedback_refine=self.pgo_feedback_refine,
                                                  pgo_stage2_sparse_commit=self.pgo_stage2_sparse_commit,
                                                  pgo_stage2_keep_cmov=self.pgo_stage2_keep_cmov,
                                                  stage2_schedule_extra_flags=(schedule_cmov_flags(self.cxx)
                                                                               if self.pgo_stage2_keep_cmov else ()),
                                                  pgo_p2_seeds=self.pgo_p2_seeds if self.pgo_global_repartition else None,
                                                  pgo_warmup_cycles=self.pgo_warmup_cycles if self.pgo_calibrate else None,
                                                  pgo_sample_cycles=self.pgo_sample_cycles if self.pgo_calibrate else None,
                                                  pgo_lambda=self.pgo_lambda if self.pgo_calibrate else None,
                                                  pgo_extra_images=([str(p) for p in self.pgo_extra_images]
                                                                    if self.pgo_calibrate else []),
                                                  pgo_envelope_floor=(self.pgo_envelope_floor
                                                                      if self.pgo_calibrate else None),
                                                  pgo_buckets=(self.pgo_buckets
                                                               if self.pgo_calibrate else None),
                                                  tmp_scratch=self.tmp_scratch,
                                                  compile_scratch_dir=(str(self.compile_scratch_dir)
                                                                       if self.compile_scratch_dir else None),
                                                  model_option_overrides=self.model_option_overrides,
                                                  migration=('automatic' if self.performance
                                                             and not self.communication_aware
                                                             and not self.postcut_refine else 'disabled'),
                                                  runtime_placement='managed' if self.performance else 'inherited'))

    def run(self):
        (ROOT / 'build').mkdir(exist_ok=True)
        self.lock = (ROOT / 'build/.grhsim32.lock').open('a')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('another GrhSIM32 build is running') from error
        if self.out.exists():
            if not self.args.clean:
                raise ValueError(f'{self.out} exists; use --clean to generate afresh')
            if ROOT / 'build' not in self.out.parents or self.out == self.build:
                raise ValueError('clean output must be a directory under this repository build/')
            # Rename first: an NFS log reader can temporarily keep .nfs files
            # open. The new design directory must start empty regardless.
            previous = self.out.with_name(self.out.name + '.previous-' + str(time.time_ns()))
            self.out.rename(previous)
            shutil.rmtree(previous, ignore_errors=True)
        self.out.mkdir(parents=True)
        self.write_configuration()
        self.configure_runtime()
        self.dependencies()
        self.inputs()
        labels = self.solve()
        if self.structure_only:
            save(self.out / 'structure-ready.json', dict(
                assignment=str(labels), raw=str(self.out / 'raw.json' if self.save_raw_json else self.memory_checkpoint()),
                hgr=str(self.out / 'initial_graph/initial.hgr'),
                selected_seed=read(self.out / 'selection.json')['selected']['seed']))
            self.stage('structure gate ready')
            return
        if self.pgo_calibrate and self.pgo_profile is None:
            prof_path = self.collect_pgo_profile(labels)
            labels = self.calibrate_pgo(labels, prof_path)
        if self.pgo_feedback_refine:
            labels = self.refine_pgo_candidate(labels)
        initial = self.out / 'initial'
        self.emit(initial, labels)
        if self.performance:
            if self.build_only:
                self.functional_smoke(initial, initial / 'runs')
                save(self.out / 'migration' / 'result.json',
                     dict(accepted=False, disabled=True, reason='build-only experiment arm'))
                retained = initial
            else:
                measured = self.measure(initial, initial / 'runs', self.config['pairs'])
                if self.communication_aware or self.postcut_refine:
                    retained = initial
                    reason = ('partition calibrated via PGO'
                              if self.pgo_calibrate else 'partition selected solely from static IR')
                    save(self.out / 'migration/result.json', dict(accepted=False, disabled=True,
                         reason=reason))
                else:
                    retained = self.search(initial, measured)
                if retained != initial:
                    self.measure(retained, retained / 'runs', self.config['pairs'])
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
        launch = self._runtime_prefix(self.runtime, self.numa)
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
                                          aslr_disabled=self.performance and self.aslr_off, numa_node=self.numa,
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
    parser.add_argument('--pgo-solver-cache', type=Path, metavar='DIR',
                        help='reuse raw solver candidates for identical reduced graphs, options, solver, '
                             'preset and solver mode (default: off)')
    parser.add_argument('--pgo-parallel-solve', action=argparse.BooleanOptionalAction, default=None,
                        help='parallelize Mt-KaHyPar on physical build cores (default for fresh fused, '
                             'bucketed global PGO performance builds with bitmask boundaries, enabled '
                             'automatically for receiver pull). Use --no-pgo-parallel-solve for the original policy')
    parser.add_argument('--pgo-stable-solve', action='store_true',
                        help='enable the static prior and use one thread per seed, bucketed activity for '
                             'candidate generation and refinement, and measured timings for final selection')
    parser.add_argument('--pgo-static-prior', action='store_true',
                        help='use GRH activity priors for Stage-1 and transfer bitmask costs to the global solve')
    parser.add_argument('--pgo-feedback-refine', action='store_true',
                        help='build and time the selected fused P2 layout once before a final local refinement')
    parser.add_argument('--pgo-p2-seeds', type=int, default=None,
                        help='number of Phase P2 Mt-KaHyPar solver seeds when --pgo-global-repartition is active (default: config solver_runs)')
    parser.add_argument('--pgo-extra-image', action='append', type=Path, default=None,
                        help='additional workload image(s) probed on the same Stage-1 probe binary and merged via conservative envelope')
    parser.add_argument('--pgo-envelope-floor', type=float, default=0.70,
                        help='conservative envelope floor in (0, 1] for multi-workload PGO merge: max(mean, floor * max) (default: 0.70)')
    parser.add_argument('--pgo-buckets', type=int, default=32,
                        help='total steady-state activity buckets for barrier-slack PGO calibration (0 or 1 disables bucketing; default: 32)')
    parser.add_argument('--pgo-release-isolation', action=argparse.BooleanOptionalAction, default=False,
                        help='experimental opt-in: keep Mt-KaHyPar isolation during Stage-2 solve, then release isolated lanes during POSTCUT4 refinement (default: disabled)')
    parser.add_argument('--ccx-groups', type=int, default=4,
                        help='number of equal-size L3 CCX groups for communication-aware partition label clustering (default: 4; 0 or 1 disables)')
    parser.add_argument('--pre-bank-accumulate', action=argparse.BooleanOptionalAction, default=None,
                        help='run accumulate_bank before initial 6-axis HGR extraction')
    parser.add_argument('--whole-graph-dce', action=argparse.BooleanOptionalAction, default=None,
                        help='run whole-graph DeadCodeElimPass(keepDeclaredSymbols=false) after MemToReg and before RepCut')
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
    parser.add_argument('--repcut-bitmask-boundary', action=argparse.BooleanOptionalAction, default=None,
                        help='use 64-bit bitmask input/output dirty words, active sender mask, branchless seed byte grouping, and in-place prev_in updates on RepCut pull boundaries')
    parser.add_argument('--tzcnt-compute-dispatch', action=argparse.BooleanOptionalAction, default=None,
                        help='use tzcnt sparse bit/byte compute supernode dispatch and full-byte dead-writeback elision')
    parser.add_argument('--pgo-cold-split', action=argparse.BooleanOptionalAction, default=None,
                        help='place cold compute batches and outlined cold supernode runs into .text.unlikely using Stage-1 PGO profile')
    parser.add_argument('--compact-input-changes', action=argparse.BooleanOptionalAction, default=None,
                        help='pack RepCut unit input_changes_ to 1 byte per port instead of 64-byte strided slots')
    parser.add_argument('--repcut-replicate-clock-gate', action=argparse.BooleanOptionalAction, default=None,
                        help='replicate 1-bit clock-gate latches into consumer partitions and isolate negedge boundary bundles')
    parser.add_argument('--repcut-cut-registered-memory-reads', action=argparse.BooleanOptionalAction, default=None,
                        help='treat constant/registered-address kMemoryReadPort ops as cuttable state-read sources (co-locating address register with memory writer)')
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
    parser.add_argument('--pgo-stage2-sparse-commit', action=argparse.BooleanOptionalAction,
                        help='enable sparse dirty commits after PGO calibration, leaving the graph and probe settings intact')
    parser.add_argument('--pgo-stage2-keep-cmov', action=argparse.BooleanOptionalAction,
                        help='disable the x86-64 LLVM cmov-to-branch pass for calibrated schedule batches')
    parser.add_argument('--postcut-model-np1b', action=argparse.BooleanOptionalAction, default=None,
                        help='use experimental Route-I (N-P1b) static post-cut cost model')
    parser.add_argument('--repcut-emit-jobs', type=int, default=None,
                        help='worker thread count for parallel RepCut partition C++ emission')
    parser.add_argument('--model-option', action='append', default=None, metavar='KEY=VALUE',
                        help='override a WOLVRIX_GRHSIM_* or WOLVRIX_REPCUT_* option for experiments')
    parser.add_argument('--objcache', type=Path,
                        help='optional content-addressed object cache directory for generated partition TUs')
    parser.add_argument('--save-raw-json', action=argparse.BooleanOptionalAction, default=False,
                        help='also write pre-MemToReg raw.json checkpoint alongside memory.json')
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
    parser.add_argument('--rob-wb-meta-model', choices=('rtl','cpp'), default=os.environ.get('XS_ROB_WB_META_MODEL','rtl'))
    parser.add_argument('--ssit-valid-model', choices=('rtl', 'cpp'), default=os.environ.get('XS_SSIT_VALID_MODEL', 'rtl'))
    parser.add_argument('--dispatch-model', choices=('rtl', 'cpp'), default=os.environ.get('XS_DISPATCH_MODEL', 'rtl'))
    parser.add_argument('--diff-rat-model', choices=('rtl', 'cpp'), default=os.environ.get('XS_DIFF_RAT_MODEL', 'rtl'))
    parser.add_argument('--bpu-model', choices=('rtl', 'rtl-no-probes', 'cpp'), default=os.environ.get('XS_BPU_MODEL', 'rtl'))
    parser.add_argument('--output', type=Path)
    parser.add_argument('--rtl', type=Path,
                        help='explicit existing RTL input; otherwise generate RTL in this build output')
    parser.add_argument('--generated', type=Path, help='generated DiffTest headers (default: XiangShan build/generated-src)')
    parser.add_argument('--filelist', type=Path)
    parser.add_argument('--read-args', type=Path)
    parser.add_argument('--image', type=Path, default=ROOT / 'testcase/xiangshan/ready-to-run/coremark-2-iteration.bin')
    parser.add_argument('--nemu', type=Path, default=ROOT / 'testcase/xiangshan/ready-to-run/riscv64-nemu-interpreter-so')
    parser.add_argument('--jobs', type=int)
    parser.add_argument('--runtime-cpus')
    parser.add_argument('--pgo-runtime-cpus',
                        help='pin only PGO probe and clean runs during builds, leaving solvers and smoke '
                             'on inherited CPUs. Performance runs still use --runtime-cpus')
    parser.add_argument('--measure-cycles', type=int, default=100000,
                        help='cycles per final walltime run (default: 100000), independent of the PGO window')
    parser.add_argument('--codepages', choices=('auto', 'thp', 'small', 'file'), default='auto')
    parser.add_argument('--performance', action='store_true',
                        help='enable runtime placement, code pages and walltime measurement')
    parser.add_argument('--build-only', action='store_true',
                        help='build and smoke-test the selected performance arm without automatic timing or migration')
    parser.add_argument('--structure-only', action='store_true',
                        help='stop after the fresh HGR and eight-seed assignment are ready')
    parser.add_argument('--clean', action='store_true')
    parser.add_argument('--dry-run', action='store_true', help='show stages and resolved machine settings only')
    parser.add_argument('--run-only', action='store_true', help='measure the emu produced by the last clean build')
    args = parser.parse_args()
    if not args.run_only and args.performance and args.pgo_runtime_cpus is None:
        enable_generation_cpus()
    pipeline = Pipeline(args)
    if args.dry_run:
        stages = ['native-tools', 'solver-source', 'verilog', 'mem-to-reg']
        if pipeline.pre_bank_accumulate:
            stages.append('pre-bank-accumulate')
        stages.append('static-prior-six-axis-HGR' if pipeline.pgo_static_prior else 'fresh-six-axis-HGR')
        stages.append('rescore-saved-portfolio' if pipeline.seed_portfolio else 'eight-solver-seeds')
        if pipeline.postcut_refine:
            stages.append('postcut-fused-seed-selection' if pipeline.postcut_fused_barrier else 'postcut-materialized-seed-selection')
            if pipeline.postcut_local_refine:
                stages.append('postcut-fused-local-refine' if pipeline.postcut_fused_barrier else 'postcut-local-refine')
            if pipeline.pgo_calibrate:
                if pipeline.pgo_profile is None and not pipeline.structure_only:
                    stages.append('pgo-stage1-probe')
                if pipeline.pgo_profile is not None or not pipeline.structure_only:
                    stages.append('pgo-postcut-calibration')
                    if pipeline.pgo_global_repartition:
                        stages.append('pgo-p2-reweight-hgr')
                        stages.append('pgo-p2-solver-seeds')
                        if pipeline.postcut_local_refine:
                            stages.append('pgo-p2-postcut-local-refine')
                        stages.append('pgo-p2-postcut-seed-selection')
                        if pipeline.pgo_feedback_refine and not pipeline.structure_only:
                            stages.append('pgo-feedback-refine')
                    else:
                        stages.append('pgo-postcut-seed-selection')
                        if pipeline.postcut_local_refine:
                            stages.append('pgo-postcut-local-refine')
        else:
            stages.append('static-communication-selection' if pipeline.communication_aware else 'min-km1-selection')
        if not pipeline.structure_only:
            stages += ['replay', 'full-preset-emit', 'compile']
            if args.performance and not pipeline.build_only:
                stages.append('final-functional-walltime')
                if not pipeline.communication_aware and not pipeline.postcut_refine:
                    stages.append('automatic-migration')
            else:
                stages.append('functional-smoke')
            stages.append('final-emu')
        print(json.dumps(dict(stages=stages,
                              output=str(pipeline.out), compiler=pipeline.cxx, jobs=pipeline.jobs,
                              performance=args.performance, bpu_model=pipeline.bpu_model, rob_wb_meta_model=pipeline.rob_wb_meta_model,
                              ssit_valid_model=pipeline.ssit_valid_model, dispatch_model=pipeline.dispatch_model,
                              diff_rat_model=pipeline.diff_rat_model,
                              pre_bank_accumulate=pipeline.pre_bank_accumulate,
                              postcut_refine=pipeline.postcut_refine,
                              postcut_local_refine=pipeline.postcut_local_refine if pipeline.postcut_refine else False,
                              postcut_fused_barrier=pipeline.postcut_fused_barrier if pipeline.postcut_refine else False,
                              pgo_calibrate=pipeline.pgo_calibrate,
                              pgo_global_repartition=pipeline.pgo_global_repartition,
                              pgo_static_prior=pipeline.pgo_static_prior,
                              pgo_solver_cache=str(pipeline.pgo_solver_cache) if pipeline.pgo_solver_cache else None,
                              pgo_stable_solve=pipeline.pgo_stable_solve,
                              pgo_parallel_solve=pipeline.pgo_parallel_solve,
                              pgo_feedback_refine=pipeline.pgo_feedback_refine,
                              pgo_stage2_sparse_commit=pipeline.pgo_stage2_sparse_commit,
                              pgo_stage2_keep_cmov=pipeline.pgo_stage2_keep_cmov,
                              pgo_p2_seeds=pipeline.pgo_p2_seeds if pipeline.pgo_global_repartition else None,
                              pgo_warmup_cycles=pipeline.pgo_warmup_cycles if pipeline.pgo_calibrate else None,
                              pgo_sample_cycles=pipeline.pgo_sample_cycles if pipeline.pgo_calibrate else None,
                              pgo_lambda=pipeline.pgo_lambda if pipeline.pgo_calibrate else None,
                              pgo_extra_images=([str(p) for p in pipeline.pgo_extra_images]
                                                if pipeline.pgo_calibrate else []),
                              pgo_envelope_floor=(pipeline.pgo_envelope_floor
                                                  if pipeline.pgo_calibrate else None),
                              pgo_buckets=(pipeline.pgo_buckets
                                           if pipeline.pgo_calibrate else None),
                              tmp_scratch=pipeline.tmp_scratch,
                              compile_scratch_dir=(str(pipeline.compile_scratch_dir)
                                                   if pipeline.compile_scratch_dir else None),
                              objcache=str(pipeline.objcache) if pipeline.objcache else None,
                              build_only=pipeline.build_only, structure_only=pipeline.structure_only,
                              runtime_cpus=pipeline.runtime,
                              pgo_runtime_cpus=pipeline.pgo_runtime, pin_build=pipeline.pin_build,
                              whole_graph_dce=pipeline.whole_graph_dce, ccx_groups=pipeline.ccx_groups,
                              codepages=args.codepages if args.performance else None,
                              measure_cycles=pipeline.measure_cycles if args.performance else None,
                              config=pipeline.config), indent=2))
        return
    if args.run_only:
        pipeline.run_existing()
    else:
        pipeline.run()


if __name__ == '__main__':
    main()
