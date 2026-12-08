#!/usr/bin/env python3
"""Time two frozen native GrhSIM BPU-only programs on node030 CPU96."""
import argparse
import fcntl
from pathlib import Path
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
from grhsim_numa import inspect_locality, locality_errors, runtime_plan
from grhsim_single_baseline import clean_environment, cpu_counters, cpus, idle_percent, identity, save

PIN = ['taskset','-c','96','numactl','--membind=1','setarch',platform.machine(),'-R']
SIBLINGS = {96,288}

def publish(path, data):
    """Publish a complete JSON record before marking a sample or workload complete."""
    pending = path.with_suffix('.json.tmp')
    save(pending, data)
    pending.replace(path)


def stage(folder, binary, image, attempt):
    # A saved prefault describes past residency. Create fresh inodes after an interruption.
    runtime = folder/(f'runtime-{attempt}' if attempt else 'runtime')
    env = clean_environment()
    plan_path = folder/(f'plan-{attempt}.json' if attempt else 'plan.json')
    save(plan_path, runtime_plan(binary, None, image, runtime, 96, 1, env))
    subprocess.run([*PIN, sys.executable, ROOT/'scripts/grhsim_numa.py', plan_path],
                   env=env, check=True)
    plan = json.loads((runtime/'manifest.json').read_text())
    env['LD_LIBRARY_PATH'] = str(runtime/'lib')
    return runtime,plan,env


def preserve_partial_pair(work, label, attempt, modes=('rtl', 'cpp')):
    paths = [work/mode/label for mode in modes]
    if any(path.exists() for path in paths) and not all((path/'result.json').is_file() for path in paths):
        for path in paths:
            if path.exists():
                path.rename(path.with_name(f'{label}-before-{attempt}'))


def sample(folder,session,name,cycles,attempt,wait_idle=False):
    runtime,plan,env = session
    path = folder/name
    if attempt and (path/'result.json').is_file():
        result = json.loads((path/'result.json').read_text())
        if result['cycles'] != cycles:
            raise ValueError(f'cycle count changed for {path}')
        return result
    if attempt and path.exists():
        path.rename(path.with_name(f'{name}-before-{attempt}'))
    path.mkdir()
    tries = 0
    while True:
        before = cpu_counters(SIBLINGS)
        time.sleep(3)
        idle = idle_percent(before,cpu_counters(SIBLINGS))
        if min(idle.values())>=98:
            break
        tries += 1
        if not wait_idle and tries >= 60:
            raise RuntimeError(f'CPUs 96/288 busy before {path}')
    save(path/'preflight.json',idle)
    binary=runtime/'bin/emu'
    command=[*PIN,binary,runtime/'image/workload.bin',str(cycles)]
    save(path/'command.json',list(map(str,command)))
    before = cpu_counters(SIBLINGS)
    records=[]
    seen=set()
    start=time.monotonic()
    with (path/'run.log').open('w') as log, subprocess.Popen(command,env=env,stdout=log,stderr=log) as child:
        proc=Path('/proc')/str(child.pid)
        exited=threading.Event()
        wall=0.0
        sched = {}
        def wait_for_exit():
            nonlocal wall
            # Keep the exited process visible until its final scheduler counters are read.
            os.waitid(os.P_PID,child.pid,os.WEXITED|os.WNOWAIT)
            wall=time.monotonic()-start
            try:
                run_ns,wait_ns,_=map(int,(proc/'schedstat').read_text().split())
                sched.update(run_s=run_ns*1e-9,wait_s=wait_ns*1e-9)
                sched['window_end']=cpu_counters(SIBLINGS)
            finally:
                child.wait()
                exited.set()
        watcher=threading.Thread(target=wait_for_exit)
        watcher.start()
        while not exited.is_set():
            try:
                if (proc/'exe').resolve()==binary:
                    tasks=list((proc/'task').iterdir())
                    observed=[int((task/'stat').read_text().split(') ',1)[1].split()[36]) for task in tasks]
                    personality=int((proc/'personality').read_text(),16)
                    affinity = sorted(os.sched_getaffinity(child.pid))
                    if observed!=[96] or affinity!=[96] or not personality&0x40000:
                        raise RuntimeError(f'placement failed in {path}')
                    maps=(proc/'maps').read_text()
                    numa=(proc/'numa_maps').read_text()
                    record=inspect_locality(maps,numa,plan)
                    record.update(processors=observed,affinity=affinity,personality=hex(personality),
                                  elapsed_s=time.monotonic()-start)
                    prefix=path/f'{len(records):03}'
                    prefix.with_suffix('.maps').write_text(maps)
                    prefix.with_suffix('.numa_maps').write_text(numa)
                    records.append(record)
                    seen.update(record['seen_files'])
                    errors=locality_errors(record,1)
                    if errors:
                        raise RuntimeError(f'{path} NUMA locality: {errors}')
            except (FileNotFoundError,ProcessLookupError):
                pass
            except PermissionError:
                # Linux can revoke /proc/PID/personality during exit, after
                # exe and task/stat were readable. Keep completed observations.
                if not exited.wait(.1):
                    raise
            exited.wait(.5 if records else .02)
        watcher.join()
        if child.returncode:
            raise RuntimeError(f'{path} exit {child.returncode}')
    after=sched.pop('window_end')
    sibling=idle_percent(before,after)[288]
    busy_ticks = (after[96]['total']-before[96]['total'])-(after[96]['idle']-before[96]['idle'])
    hz=os.sysconf('SC_CLK_TCK')
    other_s=max(0.0,busy_ticks/hz-sched['run_s'])
    sched.update(wall_s=wall,cpu96_other_s=other_s,sibling_idle=sibling,tick_s=1/hz)
    save(path/'scheduler.json',sched)
    save(path/'locality.json',records)
    required={e['destination'] for e in plan['files'] if e['role'] in ('binary','library')}
    if not records or sibling<98 or not required.issubset(seen) or not any(
        r['groups'].get('anonymous',{}).get('pages',{}).get('1',0)>0 for r in records):
        raise RuntimeError(f'{path} missing mappings/threads or SMT contention')
    if wait_idle and name.startswith('pair') and (sched['wait_s']>0.02*wall or other_s>0.02*wall+1/hz):
        raise RuntimeError(f'{path} CPU96 contention: {sched}')
    match=re.search(r'cycles=(\d+) seconds=([\d.]+) cycles_per_second=(\d+) checksum=(\d+)',(path/'run.log').read_text())
    if not match or int(match[1])!=cycles:
        raise RuntimeError(f'{path} malformed BPU timing')
    row=dict(cycles=cycles,seconds=float(match[2]),rate=int(match[3]),checksum=match[4],
             wall_s=wall,sibling_idle=sibling,locality_samples=len(records),
             runtime_manifest=str(runtime/'manifest.json'),scheduler=sched)
    publish(path/'result.json', row)
    return row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rtl', required=True, type=Path, help='native RTL BPU-only benchmark')
    parser.add_argument('--cpp', required=True, type=Path, help='native DPI-C BPU-only benchmark')
    parser.add_argument('--previous-cpp', type=Path, help='also pair the candidate with an earlier DPI-C benchmark')
    parser.add_argument('--traces', required=True, type=Path, help='directory of captured workload .bin files')
    parser.add_argument('--output', required=True, type=Path, help='measurement directory')
    parser.add_argument('--resume', action='store_true', help='retain completed pairs and use fresh local files for remaining pairs')
    parser.add_argument('--wait-idle', action='store_true', help='wait for quiet cores and check CPU96 contention during timing')
    args=parser.parse_args()
    if platform.node().split('.')[0]!='node030':
        parser.error('requires node030 CPU96')
    sys_cpu=Path('/sys/devices/system/cpu/cpu96')
    if cpus((sys_cpu/'topology/thread_siblings_list').read_text())!=SIBLINGS or not (sys_cpu/'node1').exists():
        raise ValueError('CPU96 topology differs from the node030 measurement protocol')
    os.sched_setaffinity(0,{0})
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=args.resume)
    with (out/'.measure.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        measure(args, out)


def measure(args, out):
    workloads=('coremark','microbench','linux')
    binaries={'rtl':args.rtl.resolve()}
    if args.previous_cpp:
        binaries['cpp-before']=args.previous_cpp.resolve()
    binaries['cpp']=args.cpp.resolve()
    traces={w:args.traces.resolve()/(w+'.bin') for w in workloads}
    for mode, binary in binaries.items():
        symbols = subprocess.check_output(['nm', '-C', binary], text=True)
        has_dpi = bool(re.search(r'\bT xs_bpu_step$', symbols, re.M))
        if 'GrhSIM_Bpu::eval()' not in symbols or has_dpi != (mode != 'rtl'):
            raise ValueError(f'{binary} does not match the requested {mode} native BPU benchmark')
    config = dict(
        host=platform.node(),cpu=96,numa_node=1,monitor_cpu=0,smt_sibling=288,
        binaries={k:identity(v) for k,v in binaries.items()},traces={k:identity(v) for k,v in traces.items()},
        smoke_cycles=10000,cycles=100050,pairs=8)
    if args.wait_idle:
        config['quiet_cpu']=dict(cpu=96,sibling=288,minimum_idle=98,max_wait_percent=2)
    attempt = f'resume-{time.time_ns()}' if args.resume else None
    if attempt:
        previous = json.loads((out/'configuration.json').read_text())
        del previous['driver']
        if previous != config:
            raise ValueError('measurement configuration changed since the prior run')
        save(out/f'{attempt}.json',dict(driver=identity(__file__)))
    else:
        save(out/'configuration.json',dict(config, driver=identity(__file__)))
    summary_path = out/'summary.json'
    summary = json.loads(summary_path.read_text()) if attempt and summary_path.exists() else {}
    for workload in workloads:
        if workload in summary:
            continue
        work=out/workload
        sessions={mode:stage(work/mode,binary,traces[workload],attempt) for mode,binary in binaries.items()}
        warmup = f'warmup-{attempt}' if attempt else 'warmup'
        for name,cycles in [('smoke',10000),(warmup,100050)]:
            rows=[sample(work/m,sessions[m],name,cycles,attempt,args.wait_idle) for m in binaries]
            if len({row['checksum'] for row in rows}) != 1:
                raise ValueError(f'{workload} {name} output checksum differs')
        pairs=[]
        for i in range(8):
            order=list(binaries) if i%2==0 else list(reversed(binaries))
            label = f'pair{i+1:02}'
            if attempt:
                preserve_partial_pair(work, label, attempt, binaries)
            pair={m:sample(work/m,sessions[m],label,100050,attempt,args.wait_idle) for m in order}
            if len({row['checksum'] for row in pair.values()}) != 1:
                raise ValueError(f'{workload} pair {i+1} differs')
            pairs.append(pair)
            print(workload,i+1,pair['rtl']['seconds'],pair['cpp']['seconds'],flush=True)
        for _,plan,_ in sessions.values():
            for e in plan['files']:
                if identity(e['destination'])!=e['copy']:
                    raise ValueError(f"runtime file changed while measuring: {e['destination']}")
        ratios=[r['rtl']['seconds']/r['cpp']['seconds'] for r in pairs]
        summary[workload]=dict(pairs=pairs,median_speedup=statistics.median(ratios),
            minimum=min(ratios),maximum=max(ratios),
            rates={m:statistics.median(r[m]['rate'] for r in pairs) for m in binaries})
        if 'cpp-before' in binaries:
            incremental=[r['cpp-before']['seconds']/r['cpp']['seconds'] for r in pairs]
            summary[workload]['vs_previous_cpp']=dict(
                median=statistics.median(incremental),minimum=min(incremental),maximum=max(incremental))
        publish(summary_path, summary)


if __name__=='__main__':
    main()
