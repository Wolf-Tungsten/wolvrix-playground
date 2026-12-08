import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import quiet_cpu


class CpuAdmissionTests(unittest.TestCase):
    def test_only_untimed_children_move_to_idle_scheduling(self):
        for timed,policy in ((True,os.SCHED_OTHER),(False,os.SCHED_IDLE)):
            observer=quiet_cpu.RunQueueObserver('/proc/self/exe',None,timed=timed)
            with patch.object(os,'sched_setscheduler') as change, patch.object(os,'sched_getscheduler',return_value=policy), \
                 patch.object(quiet_cpu.threading,'Thread'):
                observer.start(12345,0)
            self.assertEqual(observer.policy,policy)
            if timed:
                change.assert_not_called()
            else:
                change.assert_called_once_with(12345,os.SCHED_IDLE,os.sched_param(0))

    def test_busy_samples_restart_the_quiet_window(self):
        readings=iter([{96:90,288:100},{96:100,288:100},{96:100,288:75},
                       {96:100,288:100},{96:100,288:100}])
        with tempfile.TemporaryDirectory() as tmp:
            report=Path(tmp)/'admission.json'
            with patch.object(quiet_cpu.time,'sleep'), patch.object(quiet_cpu,'cpu_counters'), \
                 patch.object(quiet_cpu,'idle_percent',side_effect=lambda a,b:next(readings)):
                quiet_cpu.wait_quiet(report)
            self.assertEqual(len(json.loads(report.read_text())),5)

    def test_keep_completed_quiet_pairs_and_preserve_contended_evidence(self):
        hz=os.sysconf('SC_CLK_TCK')
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            for mode in ('rtl','cpp'):
                folder=work/'coremark'/mode
                folder.mkdir(parents=True)
                for pair in (1,2):
                    label=f'pair{pair:02d}'
                    lost=mode=='cpp' and pair==2
                    sample=folder/(label+'.json')
                    sample.write_text(json.dumps(dict(evidence_dir=str(folder),sibling_idle={'96':0,'288':100})))
                    ticks=hz if not lost else hz//2
                    (folder/(label+'.monitor.json')).write_text(json.dumps([
                        dict(time=i,threads=1,tasks=[dict(user_ticks=i*ticks,system_ticks=0)]) for i in range(12)]))
            summary={'coremark':{}}
            quiet_cpu.review_existing(work,['coremark'],['rtl','cpp'],2,summary)
            self.assertEqual(summary,{})
            for mode in ('rtl','cpp'):
                self.assertTrue((work/'coremark'/mode/'pair01.json').is_file())
                self.assertFalse((work/'coremark'/mode/'pair02.json').exists())
                self.assertEqual(len(list((work/'excluded').glob(f'*/coremark/{mode}/pair02.json'))),1)
                self.assertTrue((work/'coremark'/mode/'pair02.monitor.json').is_file())

    def test_retry_preserves_raw_observations_and_warmed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            folder=work/'coremark'/'cpp'
            runs=folder/'session'/'runs'
            (runs/'runtime').mkdir(parents=True)
            (runs/'pair03.numa').mkdir()
            (runs/'pair03.numa'/'sample').write_text('pages')
            (runs/'pair03.schedstat.json').write_text('evidence')
            (runs/'pair02.monitor.json').write_text('accepted')
            (runs/'runtime'/'emu').write_text('warm')
            (folder/'pair03.json').write_text('retained row')
            quiet_cpu.archive_pair(work,'coremark','pair03',['cpp'],'busy',{'cpp':runs})
            archive,=(work/'excluded').glob('*/coremark/cpp')
            self.assertEqual((archive/'pair03.json').read_text(),'retained row')
            self.assertEqual((archive/'observations/pair03.numa/sample').read_text(),'pages')
            self.assertEqual((archive/'observations/pair03.schedstat.json').read_text(),'evidence')
            self.assertEqual(json.loads((archive/'origin.json').read_text())['directory'],str(runs))
            self.assertFalse(list(runs.glob('pair03.*')))
            self.assertEqual((runs/'runtime/emu').read_text(),'warm')
            self.assertEqual((runs/'pair02.monitor.json').read_text(),'accepted')

if __name__=='__main__':
    unittest.main()
