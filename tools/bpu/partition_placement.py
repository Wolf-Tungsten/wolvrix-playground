"""Stage and observe a RepCut comparison on a single NUMA node."""
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

from grhsim_numa import inspect_locality, locality_errors, runtime_plan
from grhsim_single_baseline import cpu_counters, cpus, idle_percent, save


class PartitionPlacement:
    def __init__(self, selected, binary, reference, image, folder, env):
        self.cpus = set(selected)
        sysfs = Path('/sys/devices/system/cpu')
        nodes = {int(n.name[4:]) for cpu in selected for n in (sysfs/f'cpu{cpu}').glob('node[0-9]*')}
        cores = set()
        self.siblings = set()
        for cpu in selected:
            topo = sysfs/f'cpu{cpu}/topology'
            cores.add(((topo/'physical_package_id').read_text(),(topo/'core_id').read_text()))
            self.siblings |= cpus((topo/'thread_siblings_list').read_text())
        if len(nodes) != 1 or len(cores) != len(selected):
            raise ValueError('the audited RepCut CPUs must be distinct physical cores on one NUMA node')
        self.node = nodes.pop()
        folder.mkdir(parents=True,exist_ok=True)
        attempt = Path(tempfile.mkdtemp(prefix='placement-',dir=folder))
        self.runtime = attempt/'runtime'
        plan = runtime_plan(binary,reference,image,self.runtime,min(selected),self.node,env)
        save(attempt/'plan.json',plan)
        prefix = self.prefix(str(min(selected)))
        subprocess.run([*prefix,sys.executable,Path(__file__).resolve().parents[2]/'scripts/grhsim_numa.py',
                        attempt/'plan.json'],env=env,check=True)
        self.manifest = json.loads((self.runtime/'manifest.json').read_text())
        self.binary = self.runtime/'bin/emu'

    def prefix(self, cpu_list):
        return ['taskset','-c',cpu_list,'numactl',f'--membind={self.node}','setarch',platform.machine(),'-R']

    def run(self, log, label, arguments, env):
        evidence = self.runtime.parent/label
        evidence.mkdir()
        every_cpu = ','.join(str(cpu) for cpu in sorted(self.cpus))
        cmd = [*self.prefix(every_cpu),self.binary,*arguments]
        save(evidence/'command.json',list(map(str,cmd)))
        environment = dict(env,LD_LIBRARY_PATH=str(self.runtime/'lib'))
        before = cpu_counters(self.siblings)
        time.sleep(3)
        start_counters = cpu_counters(self.siblings)
        save(evidence/'preflight.json',idle_percent(before,start_counters))
        samples, seen = [], set()
        full_placement = False
        start = time.monotonic()
        with log.open('w') as stream, subprocess.Popen(cmd,env=environment,cwd=self.binary.parent,
                                                       stdout=stream,stderr=subprocess.STDOUT) as child:
            proc = Path('/proc')/str(child.pid)
            while child.poll() is None:
                try:
                    if (proc/'exe').resolve() == self.binary:
                        tids = {}
                        for task in (proc/'task').iterdir():
                            cpu = int((task/'stat').read_text().split(') ',1)[1].split()[36])
                            affinity = sorted(os.sched_getaffinity(int(task.name)))
                            if not affinity or not set(affinity)<=self.cpus or cpu not in self.cpus:
                                raise RuntimeError(f'thread {task.name} outside assigned RepCut cores')
                            tids[task.name] = [cpu,affinity]
                        cpuset = {cpu for cpu,mask in tids.values() if mask==[cpu]}
                        full_placement |= cpuset==self.cpus
                        personality = int((proc/'personality').read_text(),16)
                        if not personality&0x40000:
                            raise RuntimeError(f'ASLR enabled in {evidence}')
                        maps = (proc/'maps').read_text()
                        numa = (proc/'numa_maps').read_text()
                        snap = inspect_locality(maps,numa,self.manifest)
                        errors = locality_errors(snap,self.node)
                        if errors:
                            raise RuntimeError(f'NUMA placement in {evidence}: {errors}')
                        seen.update(snap['seen_files'])
                        prefix = evidence/f'{len(samples):03d}'
                        prefix.with_suffix('.maps').write_text(maps)
                        prefix.with_suffix('.numa_maps').write_text(numa)
                        samples.append(dict(time_s=time.monotonic()-start,threads=tids,
                                            personality=hex(personality),**snap))
                except (FileNotFoundError,ProcessLookupError):
                    pass
                except PermissionError:
                    try:
                        child.wait(timeout=.1)
                    except subprocess.TimeoutExpired:
                        raise
                try:
                    child.wait(timeout=.5 if samples else .02)
                except subprocess.TimeoutExpired:
                    pass
            if child.returncode:
                raise subprocess.CalledProcessError(child.returncode,cmd)
        wall = time.monotonic()-start
        save(evidence/'observations.json',samples)
        required = {f['destination'] for f in self.manifest['files'] if f['role'] in ('binary','reference','library')}
        if not full_placement or not required<=seen or not any(
                r['groups'].get('anonymous',{}).get('pages',{}).get(str(self.node),0) for r in samples):
            raise RuntimeError(f'incomplete placement evidence in {evidence}')
        occupancy = idle_percent(start_counters,cpu_counters(self.siblings))
        return dict(evidence_dir=str(evidence),runtime_manifest=str(self.runtime/'manifest.json'),
                    max_threads_observed=max(len(r['threads']) for r in samples),
                    locality_samples=len(samples),locality_pass=True,numa_node=self.node,
                    aslr=False,external_wall_s=wall,sibling_idle={c:occupancy[c] for c in self.siblings-self.cpus})
