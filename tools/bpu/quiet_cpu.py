"""Admission and run-queue evidence for the node030 native single-thread comparison."""
import json
import os
from pathlib import Path
import signal
import threading
import time

from grhsim_single_baseline import cpu_counters, idle_percent, save

CPU = 96
SIBLING = 288
MIN_IDLE = 98
WINDOW = 6.0


class CpuBusy(Exception):
    pass


def wait_quiet(evidence, recovering=False):
    # Periodic jobs on CPU96 can leave several short idle gaps.
    required = 20 if recovering else 2
    quiet = 0
    attempts = []
    while quiet < required:
        before = cpu_counters({CPU,SIBLING})
        time.sleep(3)
        idle = idle_percent(before,cpu_counters({CPU,SIBLING}))
        attempts.append({'time':time.time(),'idle_percent':idle})
        quiet = quiet+1 if min(idle.values())>=MIN_IDLE else 0
        if len(attempts)==1 and not quiet:
            print('CPU96/288 busy, waiting before starting the simulator',flush=True)
        save(evidence,attempts)


class RunQueueObserver:
    def __init__(self, binary, path, timed=True):
        self.binary = Path(binary).resolve()
        self.path = path
        self.timed = timed
        self.stop = threading.Event()
        self.thread = None
        self.samples = []
        self.busy = ''
        self.error = None

    def start(self,pid,start):
        self.pid = pid
        self.start_time = start
        # A warmup or functional trace can retain its simulated state while
        # an unrelated runnable task takes CPU96. Only the child's scheduling
        # policy changes. Every timed invocation starts a fresh normal task.
        try:
            if not self.timed:
                os.sched_setscheduler(pid,os.SCHED_IDLE,os.sched_param(0))
            self.policy = os.sched_getscheduler(pid)
            expected = os.SCHED_OTHER if self.timed else os.SCHED_IDLE
            if self.policy != expected:
                raise RuntimeError(f'emulator scheduling policy {self.policy}, expected {expected}')
        except (OSError,RuntimeError):
            # run_sample has just spawned this child and has not reaped it.
            try:
                os.kill(pid,signal.SIGTERM)
            except ProcessLookupError:
                pass
            raise
        self.thread = threading.Thread(target=self.watch,daemon=True)
        self.thread.start()

    def watch(self):
        proc = Path('/proc')/str(self.pid)
        try:
            fd = os.pidfd_open(self.pid)
        except ProcessLookupError:
            return
        try:
            oldest = 0
            while not self.stop.is_set():
                if (proc/'exe').resolve()==self.binary:
                    running,waiting,_ = map(int,(proc/'schedstat').read_text().split())
                    host = cpu_counters({CPU,SIBLING})
                    item = dict(t=time.monotonic()-self.start_time,run_ns=running,wait_ns=waiting,
                                cpu_total=host[CPU]['total'],cpu_idle=host[CPU]['idle'],**host[SIBLING])
                    self.samples.append(item)
                    while oldest+1<len(self.samples) and item['t']-self.samples[oldest+1]['t']>=WINDOW:
                        oldest+=1
                    first=self.samples[oldest]
                    elapsed=item['t']-first['t']
                    if elapsed>=WINDOW:
                        wait=100*(waiting-first['wait_ns'])/(1e9*elapsed)
                        idle=100*(item['idle']-first['idle'])/max(1,item['total']-first['total'])
                        cpu_idle=100*(item['cpu_idle']-first['cpu_idle'])/max(1,item['cpu_total']-first['cpu_total'])
                        other=100-cpu_idle-100*(running-first['run_ns'])/(1e9*elapsed)
                        if (self.timed and max(wait,other)>100-MIN_IDLE) or idle<MIN_IDLE:
                            self.busy=(f'CPU96 runnable wait {wait:.2f}%, other busy time {other:.2f}%, '
                                       f'CPU288 idle {idle:.2f}% over {elapsed:.2f}s')
                            # This pidfd refers only to the child started by run_sample.
                            signal.pidfd_send_signal(fd,signal.SIGTERM)
                            return
                self.stop.wait(.5)
        except (FileNotFoundError,ProcessLookupError):
            pass
        except PermissionError as err:
            if not self.stop.wait(.75) and proc.exists():
                self.error=err
        except Exception as err:
            self.error=err
        finally:
            os.close(fd)

    def finish(self):
        if self.thread is None:
            return
        self.stop.set()
        self.thread.join()
        save(self.path,dict(pid=self.pid,cpu=CPU,sibling=SIBLING,window_s=WINDOW,policy=self.policy,timed=self.timed,
                            rejected=self.busy,samples=self.samples))

    def validate(self):
        if self.error:
            raise self.error
        if self.busy:
            raise CpuBusy(self.busy)
        if len(self.samples)<2:
            raise RuntimeError(f'missing scheduler evidence in {self.path}')
        a,b=self.samples[0],self.samples[-1]
        elapsed=b['t']-a['t']
        run=(b['run_ns']-a['run_ns'])*1e-9
        wait=(b['wait_ns']-a['wait_ns'])*1e-9
        if self.timed and wait/elapsed > 1-MIN_IDLE/100:
            raise CpuBusy(f'CPU96 runnable wait {100*wait/elapsed:.2f}% in {self.path}')
        return dict(source=str(self.path),observed_s=elapsed,cpu_run_s=run,runnable_wait_s=wait)


def legacy_contention(path):
    """Older rows sampled process CPU ticks. Use sustained loss on a busy CPU."""
    row=json.loads(path.read_text())
    if 'run_queue' in row:
        return None
    data=json.loads((Path(row['evidence_dir'])/(path.stem+'.monitor.json')).read_text())
    def ticks(x):
        return sum(t['user_ticks']+t['system_ticks'] for t in x['tasks'])
    hz=os.sysconf('SC_CLK_TCK')
    minimum=100.0
    oldest=0
    for i,sample in enumerate(data):
        while oldest+1<i and sample['time']-data[oldest+1]['time']>=WINDOW:
            oldest+=1
        delta=sample['time']-data[oldest]['time']
        if delta>=WINDOW:
            minimum=min(minimum,100*(ticks(sample)-ticks(data[oldest]))/(hz*delta))
    if minimum+row['sibling_idle'][str(CPU)]<MIN_IDLE:
        return dict(minimum_process_cpu_percent=minimum,window_s=WINDOW,monitor=row['evidence_dir'])
    return None


def archive_pair(out,workload,label,modes,reason,run_dirs=None):
    archive=out/'excluded'/str(time.time_ns())/workload
    archive.mkdir(parents=True)
    save(archive/'reason.json',dict(label=label,reason=reason))
    for mode in modes:
        path=out/workload/mode/(label+'.json')
        dest=archive/mode
        if path.is_file():
            dest.mkdir()
            path.rename(dest/path.name)
        if run_dirs and mode in run_dirs:
            directory=run_dirs[mode]
            files=sorted(directory.glob(label+'.*'))
            if files:
                raw=dest/'observations'
                raw.mkdir(parents=True)
                save(dest/'origin.json',dict(directory=str(directory),label=label))
                for file in files:
                    file.rename(raw/file.name)
    print('Excluded',workload,label,reason,flush=True)


def review_existing(out,workloads,modes,pairs,summary):
    if not any(out.glob('*/*/pair*.json')):
        return
    changed=False
    for workload in workloads:
        for i in range(1,pairs+1):
            label=f'pair{i:02d}'
            rows={m:out/workload/m/(label+'.json') for m in modes}
            present={m:p for m,p in rows.items() if p.is_file()}
            if not present:
                continue
            issues={mode:e for mode,p in present.items() if (e:=legacy_contention(p))}
            if len(present)!=len(rows):
                issues['interrupted']='partial pair'
            if issues:
                archive_pair(out,workload,label,modes,issues)
                if workload in summary:
                    summary.pop(workload)
                    changed=True
    if changed:
        save(out/'summary.json',summary)
