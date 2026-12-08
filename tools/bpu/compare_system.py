#!/usr/bin/env python3
"""Verify whole-system DiffTest traces and measure matched GrhSIM BPU builds."""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
from grhsim_difftrace import build_comparator, compare_traces, validate_trace_coverage
from grhsim_single_baseline import Baseline, clean_environment, cpus, identity, parse_run, save
from grhsim_single_compare import summarize
from partition_placement import PartitionPlacement
from quiet_cpu import CpuBusy, RunQueueObserver, archive_pair, review_existing, wait_quiet

IMAGES = {'coremark': 'coremark-2-iteration.bin', 'microbench': 'microbench.bin', 'linux': 'linux.bin'}


def native_statistics(samples):
    candidate = samples['cpp']
    result = {}
    for mode, baseline in samples.items():
        if mode == 'cpp':
            continue
        if len(baseline) != len(candidate) or not candidate:
            raise ValueError(f'expected equal nonempty {mode}/cpp timing series')
        pairs = [dict(A=a, B=b) for a, b in zip(baseline, candidate)]
        wall_pairs = [
            {side: {'host_ms': row['external_wall_s'] * 1000} for side, row in pair.items()}
            for pair in pairs
        ]
        result[mode] = dict(host_ms=summarize(pairs), external_wall_s=summarize(wall_pairs))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl', type=Path, required=True, help='RTL BPU with its private probes disabled')
    parser.add_argument('--cpp', type=Path, required=True)
    parser.add_argument('--previous-cpp', type=Path, help='also pair the candidate with an earlier native CModel build')
    parser.add_argument('--original', type=Path, help='also measure the unmodified RTL BPU')
    parser.add_argument('--generated', type=Path, required=True, help='generated DiffTest headers')
    parser.add_argument('--images', type=Path, default=ROOT/'testcase/xiangshan/ready-to-run')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cpus', required=True, help='96 on node030 for native GrhSIM, or the 32 RepCut lanes')
    parser.add_argument('--local-pages',action='store_true',
                        help='also stage private NUMA-local files and audit ASLR and thread placement for RepCut')
    parser.add_argument('--wait-idle',action='store_true',
                        help='wait for CPU96/288, yield to competing jobs and retry affected native timing pairs')
    parser.add_argument('--pairs', type=int, default=8)
    parser.add_argument('--cycles', type=int, default=100000)
    parser.add_argument('--workload', choices=IMAGES, help='run one workload on this CPU set')
    args = parser.parse_args()
    selected = cpus(args.cpus)
    if len(selected) not in (1, 32) or args.pairs < 1 or args.cycles < 1:
        parser.error('expected one or 32 CPUs and positive cycles and pairs')
    native = len(selected) == 1
    if args.wait_idle and not native:
        parser.error('--wait-idle applies to the node030 single-thread measurement')
    if native and (selected != {96} or platform.node().split('.')[0] != 'node030'):
        parser.error('native single-thread measurements run on node030 CPU96')
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    workloads = (args.workload,) if args.workload else tuple(IMAGES)
    binaries = {'rtl-no-probes': args.rtl.resolve(), 'cpp': args.cpp.resolve()}
    if args.previous_cpp:
        binaries['cpp-before'] = args.previous_cpp.resolve()
    if args.original:
        binaries['rtl'] = args.original.resolve()
    if not native:
        for binary in binaries.values():
            if 'GrhSIM_Gpart_' not in subprocess.check_output(['nm', '-C', binary], text=True):
                raise ValueError(f'{binary} lacks partition models')
    ref = args.images/'riscv64-nemu-interpreter-so'
    schema = args.generated/'difftest-state.h'
    manifest = dict(binaries={k:identity(v) for k,v in binaries.items()}, schema=identity(schema),
                    images={k:identity(args.images/IMAGES[k]) for k in workloads}, nemu=identity(ref),
                    host=platform.node(), cpus=sorted(selected), cycles=args.cycles, pairs=args.pairs)
    if args.local_pages and not native:
        manifest['partition_protocol'] = dict(driver=identity(Path(__file__).with_name('partition_placement.py')),
                                              aslr=False,numa_policy='bind',physical_cores=len(selected))
        monitors = os.sched_getaffinity(0)-selected
        if monitors:
            os.sched_setaffinity(0,{min(monitors)})
    if native:
        manifest['native_protocol'] = dict(driver=identity(ROOT/'scripts/grhsim_single_baseline.py'),
            numa=identity(ROOT/'scripts/grhsim_numa.py'), monitor_cpu=0, numa_node=1,
            aslr=False, verify_seeds=[0,1], smoke_cycles=10000, warmup_cycles=args.cycles)
        os.sched_setaffinity(0,{0})
    config = out/'configuration.json'
    if config.exists() and json.loads(config.read_text()) != manifest:
        raise ValueError(f'existing samples in {out} use different binaries or settings')
    save(config, manifest)
    comparator = build_comparator(schema, out/'trace-comparator')
    signatures = {}
    summary_path = out/'summary.json'
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}
    prepared = {}
    if args.wait_idle:
        save(out/'wait-idle.json',dict(driver=identity(Path(__file__).with_name('quiet_cpu.py')),cpus=[96,288],
                                      preflight_min_idle=98,run_window_s=6,allow_other_percent=2,
                                      recovery_quiet_s=60,timed_retry='reuse warmed private runtime',
                                      diagnostic_policy='SCHED_IDLE',timed_policy='SCHED_OTHER'))
        review_existing(out,workloads,binaries,args.pairs,summary)

    def native_session(workload,mode):
        folder=out/workload/mode
        folder.mkdir(parents=True,exist_ok=True)
        attempt=Path(tempfile.mkdtemp(prefix='session-',dir=folder))
        if args.wait_idle:
            wait_quiet(attempt/'stage-admission.json')
        runner=Baseline(argparse.Namespace(output=attempt,binary=binaries[mode],
                        image=(args.images/IMAGES[workload]).resolve(),nemu=ref.resolve(),
                        cpu=96,cycles=args.cycles,repeats=args.pairs,sim_primitives='none',
                        compiler='clang++',tools_dir=None))
        session=runner.prepare_measurement()
        if session['nodes']!=[1] or session['siblings']!={96,288}:
            raise ValueError('CPU96 topology differs from the frozen node030 protocol')
        return runner,session

    def sample_native(session_info,label,cycles,seed,trace_args):
        runner,session = session_info
        if not args.wait_idle:
            return runner.run_sample(session,label,cycles,seed,trace_args)
        folder = session['directory']
        wait_quiet(folder/(label+'.admission.json'))
        observer=RunQueueObserver(session['binary'],folder/(label+'.schedstat.json'),timed=label.startswith('pair'))
        try:
            row=runner.run_sample(session,label,cycles,seed,trace_args,process_observer=observer)
        except RuntimeError as error:
            observer.finish()
            if observer.busy or 'SMT sibling busy' in str(error) or 'remains busy' in str(error):
                raise CpuBusy(observer.busy or str(error)) from error
            raise
        row['run_queue']=observer.validate()
        return row

    def run(workload, mode, label, check=False, seed=0):
        folder = out/workload/mode
        folder.mkdir(parents=True, exist_ok=True)
        result = folder/(label+'.json')
        if result.exists() and (not native or label != 'warmup'):
            return json.loads(result.read_text())
        if native:
            trace_name = f'trace_s{seed}'
            trace_args = ['--dump-difftrace', './'+trace_name] if check else []
            while True:
                try:
                    row=sample_native(prepared[mode],label,10000 if label=='smoke' else args.cycles,seed,trace_args)
                    break
                except CpuBusy as error:
                    if label.startswith('pair'):
                        raise
                    print(workload,mode,label,'yielding CPU96:',error,flush=True)
                    wait_quiet(out/'recovery-admission.json',recovering=True)
                    prepared[mode]=native_session(workload,mode)
            _,session=prepared[mode]
            row['evidence_dir'] = str(session['directory'])
            if check:
                row['trace_dir'] = str(session['binary'].parent/trace_name)
            row['cycles_per_s'] = row['guest_cycles']*1000/row['host_ms']
            save(result,row)
            return row
        log = folder/(label+'.log')
        env = clean_environment()
        env['EMU_PROGRESS_EVERY_CYCLES'] = '0'
        env.update(XS_EMU_THREADS='32', WOLVI_REPCUT_PIN_THREADS='1', XS_REPCUT_STEP_TIMING='1')
        placed = prepared.get(mode) if args.local_pages else None
        image = placed.runtime/'image/workload.bin' if placed else args.images/IMAGES[workload]
        reference = placed.runtime/'ref/nemu.so' if placed else ref
        arguments = ['-s','0','-b','0','-e','0','-i',image,'--diff',reference,'-C',str(args.cycles)]
        if check:
            arguments.extend(['--dump-difftrace', folder/'trace'])
        max_threads = 0
        placement = {}
        if placed:
            placement = placed.run(log,label,arguments,env)
        else:
            command = ['taskset','-c',args.cpus,binaries[mode],*arguments]
            with log.open('w') as output, subprocess.Popen(command,env=env,stdout=output,stderr=subprocess.STDOUT) as proc:
                while True:
                    try:
                        status = proc.wait(timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        try:
                            tasks = list((Path('/proc')/str(proc.pid)/'task').iterdir())
                            max_threads = max(max_threads,len(tasks))
                        except (FileNotFoundError,ProcessLookupError):
                            pass
                if status:
                    raise subprocess.CalledProcessError(status, command)
        raw = log.read_text(errors='replace')
        row = parse_run(raw, args.cycles)
        row['cycles_per_s'] = row['guest_cycles']*1000/row['host_ms']
        row['max_threads_observed'] = max_threads
        row.update(placement)
        timings = re.findall(r'\[WOLVI\]\[part-timing\] part=part_(\d+) steps=(\d+) total=([\d.]+) ms avg=([\d.]+) us', raw)
        if len(timings) != 32:
            raise ValueError(f'expected 32 partition times in {log}')
        slow = max(timings,key=lambda t:float(t[2]))
        row['slowest_partition'] = dict(part=int(slow[0]), steps=int(slow[1]),
                                        total_ms=float(slow[2]), mean_us=float(slow[3]))
        save(result,row)
        return row

    for workload in workloads:
        if workload in summary:
            continue
        if args.local_pages and not native:
            prepared = {mode:PartitionPlacement(selected,binary,ref,args.images/IMAGES[workload],
                                                 out/workload/mode,clean_environment()) for mode,binary in binaries.items()}
        if native:
            prepared = {mode:native_session(workload,mode) for mode in binaries}
            for mode in binaries:
                run(workload, mode, 'smoke')
        keys = ('pc', 'instr_count', 'cycle_count', 'guest_cycles')
        for seed in ((0,1) if native else (0,)):
            label = f'verify-s{seed}' if native else 'verify'
            rows = {mode:run(workload, mode, label, True, seed) for mode in binaries}
            baseline = rows['rtl-no-probes']
            signature = [baseline[k] for k in keys]
            if seed == 0:
                signatures[workload] = signature
            for mode,row in rows.items():
                if mode == 'rtl-no-probes':
                    continue
                if [row[k] for k in keys] != signature:
                    raise ValueError(f'{workload} {mode} terminal state differs')
                dest = f'{mode}-trace-s{seed}.json' if native else mode+'-trace.json'
                comparison = compare_traces(comparator, baseline.get('trace_dir',out/workload/'rtl-no-probes/trace'),
                                            row.get('trace_dir',out/workload/mode/'trace'), out/workload/dest)
                validate_trace_coverage(comparison, row)
        print(workload, 'DiffTest traces agree', flush=True)
        if native:
            for mode in binaries:
                run(workload, mode, 'warmup')
        samples = {k:[] for k in binaries}
        for i in range(args.pairs):
            order = [m for m in ('rtl','rtl-no-probes','cpp-before','cpp') if m in binaries]
            if i % 2:
                order.reverse()
            label=f'pair{i+1:02}'
            while True:
                try:
                    pair={mode:run(workload,mode,label) for mode in order}
                    break
                except CpuBusy as error:
                    # Retain each mode's prefaulted private files after a
                    # scheduling interruption. The next full group gets
                    # fresh observations and checks its live NUMA placement.
                    directories={mode:session['directory'] for mode,(_,session) in prepared.items()}
                    archive_pair(out,workload,label,binaries,str(error),directories)
                    retry=prepared[order[0]][1]['directory']
                    wait_quiet(retry/(label+'.recovery.json'),recovering=True)
            for mode,row in pair.items():
                if [row[k] for k in keys] != signatures[workload]:
                    raise ValueError(f'{workload} {mode} pair {i+1} diverged')
                samples[mode].append(row)
            print(workload, i+1, {k:v[-1]['host_ms'] for k,v in samples.items()}, flush=True)
        paired = {k:[a['host_ms']/b['host_ms'] for a,b in zip(rows,samples['cpp'])]
                  for k,rows in samples.items() if k != 'cpp'}
        summary[workload] = dict(signature=dict(zip(keys,signatures[workload])),
            median_cycles_per_s={k:statistics.median(r['cycles_per_s'] for r in rows)
                                 for k,rows in samples.items()},
            ratios={k:dict(median=statistics.median(v),minimum=min(v),maximum=max(v)) for k,v in paired.items()},
            samples=samples)
        if native:
            summary[workload]['paired_statistics'] = native_statistics(samples)
        save(summary_path, summary)


if __name__ == '__main__':
    main()
