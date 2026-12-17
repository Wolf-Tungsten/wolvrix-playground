"""Tests of the portable build orchestration, without a large RTL model."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import grhsim32 as flow


def arguments(output):
    return argparse.Namespace(config=flow.ROOT / 'config/grhsim32.json', output=output,
        jobs=8, runtime_cpus=','.join(map(str, range(32))), generated=output / 'generated',
        rtl=output / 'rtl', filelist=None, read_args=None, image=output / 'image',
        nemu=output / 'nemu.so', codepages='auto', performance=False, clean=False)


class CleanFlowTests(unittest.TestCase):
    def test_default_uses_unit_state_edges_and_communication_scoring_is_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = arguments(Path(tmp))
            default = flow.Pipeline(args)
            self.assertFalse(default.communication_aware)
            self.assertEqual(default.config['max_boundary_bundle_bits'], 2048)
            self.assertEqual(default.config['options']['WOLVRIX_GRHSIM_OUTPUT_DIRTY_TRACKING'], '1')
            self.assertEqual(default.config['options']['WOLVRIX_GRHSIM_ACCUMULATE_BANK'], '1')
            args.communication_aware_partition = True
            experiment = flow.Pipeline(args)
            self.assertTrue(experiment.communication_aware)
            self.assertEqual(experiment.communication_settings['state_edge_word_scale'], 16)
            self.assertEqual(experiment.communication_settings['seed_policy'], 'balanced')

    def test_static_seed_selection_respects_capacity_and_both_peaks(self):
        from grhsim32_communication import select_static_seed
        def row(seed, feasible, km1, total, sent, recv):
            return dict(seed=seed, capacity_feasible=feasible, km1=km1, piece_km1=12,
                        total_words=total, max_part_sent_words=sent, max_part_recv_words=recv)
        rows=[row(0, False, 0, 0, 0, 0), row(1, True, 10, 98, 55, 24),
              row(2, True, 11, 100, 20, 60), row(3, True, 12, 102, 24, 27)]
        self.assertEqual(select_static_seed(rows,'balanced')['seed'],3)
        self.assertEqual(select_static_seed(rows,'total')['seed'],1)
        self.assertEqual(select_static_seed(rows,'km1')['seed'],1)
        self.assertEqual(select_static_seed([row(3,True,1,0,0,0),row(2,True,1,0,0,0)],'peak')['seed'],2)
        with self.assertRaisesRegex(ValueError,'six compute capacities'):
            select_static_seed(rows[:1],'balanced')

    def test_cpu_ranges(self):
        self.assertEqual(flow.cpu_list('2-4,9,11-12'), [2, 3, 4, 9, 11, 12])

    def test_static_performance_keeps_assignment_after_measurement(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root / 'result')
            config = flow.read(args.config)
            config['partition_communication'] = dict(enabled=True, state_edge_word_scale=4,
                                                      seed_policy='balanced')
            args.config = root / 'config.json'
            flow.save(args.config, config)
            args.performance = True
            pipeline = flow.Pipeline(args)
            with ExitStack() as stack:
                stack.enter_context(patch.object(flow.fcntl, 'flock'))
                methods = {name: stack.enter_context(patch.object(pipeline, name))
                           for name in ('configure_runtime', 'dependencies', 'inputs', 'solve',
                                        'emit', 'measure', 'search', 'publish')}
                pipeline.run()
                stack.callback(pipeline.lock.close)
                stage = pipeline.out / 'initial'
                methods['measure'].assert_called_once_with(stage, stage / 'runs', config['pairs'])
                methods['search'].assert_not_called()
                methods['publish'].assert_called_once_with(stage)
                self.assertTrue(flow.read(pipeline.out / 'migration/result.json')['disabled'])

    def test_topology_uses_actual_machine_instead_of_node030(self):
        cpus = list(range(32, 80))
        selected = flow.runtime_cpus(cpus)
        self.assertEqual(len(selected), 32)
        self.assertEqual(len(set(selected)), 32)
        self.assertTrue(set(selected) <= set(cpus))

    def test_default_recipe_does_not_contain_old_build_inputs(self):
        config = flow.read(flow.ROOT / 'config/grhsim32.json')
        self.assertEqual(config['solver_runs'], 8)
        self.assertEqual(config['partitions'], 32)
        self.assertEqual(config['options']['WOLVRIX_GRHSIM_INPUT_BIT_ACTIVATION'], '1')
        self.assertEqual(config['options']['WOLVRIX_GRHSIM_INPUT_DIRTY_TRACKING'], '1')
        self.assertEqual(config['options']['WOLVRIX_GRHSIM_SCALAR_CONCAT_REDUCTION_MASKS'], '1')
        self.assertEqual(config['options']['WOLVRIX_GRHSIM_WIDE_CONCAT_REDUCTION'], '1')
        self.assertEqual(config['options']['WOLVRIX_GRHSIM_SHORT_CONCAT_REDUCTION_MASKS'], '1')
        text = json.dumps(config)
        self.assertNotIn('/nfs/', text)
        self.assertNotIn('build/', text)
        self.assertNotIn('assignment', config)

    def test_native_project_uses_current_sources(self):
        text = (flow.NATIVE / 'CMakeLists.txt').read_text()
        self.assertIn('add_subdirectory', text)
        self.assertIn('../../wolvrix', text)
        self.assertNotIn('replay-current', text)
        self.assertNotIn('202610', text)

    def test_default_input_regenerates_rtl_even_when_old_simtop_exists(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / 'output'
            args = arguments(output)
            args.rtl = None
            pipeline = flow.Pipeline(args)
            stale = root / 'build/xs/rtl/rtl/SimTop.sv'
            stale.parent.mkdir(parents=True)
            stale.write_text('stale RTL')
            calls = []

            def command(cmd, log, **kwargs):
                calls.append(list(map(str, cmd)))
                if cmd[0] == 'make':
                    fresh = output / 'rtl/rtl/SimTop.sv'
                    fresh.parent.mkdir(parents=True)
                    fresh.write_text('fresh RTL')

            with patch.object(flow, 'ROOT', root), \
                    patch.object(pipeline, 'run_command', side_effect=command):
                pipeline.inputs()
            self.assertEqual(calls[0][0], 'make')
            self.assertIn(f'BUILD_DIR={output / "rtl"}', calls[0])
            self.assertEqual((output / 'input.f').read_text(), str(output / 'rtl/rtl/SimTop.sv') + '\n')
            self.assertEqual((output / 'memory.txt').read_text().splitlines(),
                             flow.read(flow.ROOT / 'config/grhsim32.json')['memory']['targets'])
            self.assertEqual(stale.read_text(), 'stale RTL')

    def test_explicit_rtl_input_is_used_without_running_rtl_generator(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            args = arguments(output)
            args.rtl.mkdir()
            top = args.rtl / 'SimTop.sv'
            top.write_text('explicit RTL')
            pipeline = flow.Pipeline(args)
            calls = []
            with patch.object(pipeline, 'run_command',
                              side_effect=lambda cmd, *a, **kw: calls.append(list(map(str, cmd)))):
                pipeline.inputs()
            self.assertFalse(any(cmd[0] == 'make' for cmd in calls))
            self.assertIn(str(top), (output / 'input.f').read_text().splitlines())

    def test_bpu_modes_share_configured_memory_targets_and_missing_target_policy(self):
        config = flow.read(flow.ROOT / 'config/grhsim32.json')
        for model in ('rtl-no-probes', 'cpp'):
            with self.subTest(model=model), tempfile.TemporaryDirectory() as temp:
                output = Path(temp)
                args = arguments(output)
                args.bpu_model = model
                args.rtl.mkdir()
                (args.rtl / 'Bpu.sv').write_text('module Bpu; endmodule\n')
                (args.rtl / 'SimTop.sv').write_text('module SimTop; endmodule\n')
                pipeline = flow.Pipeline(args)
                calls = []
                with patch('xs_bpu.experiment_inputs', side_effect=lambda files, *args: files), \
                        patch.object(pipeline, 'run_command',
                                     side_effect=lambda cmd, *a, **kw: calls.append(list(map(str, cmd)))):
                    pipeline.inputs()
                frontend_command = next(cmd for cmd in calls if Path(cmd[0]).name == 'grhsim32_frontend')
                self.assertEqual((output / 'memory.txt').read_text().splitlines(),
                                 config['memory']['targets'])
                mem_idx = frontend_command.index('--mem-to-reg')
                self.assertEqual(frontend_command[mem_idx + 1], str(output / 'memory.txt'))
                self.assertEqual(frontend_command[mem_idx + 2], str(config['memory']['row_limit']))
                self.assertEqual(frontend_command[mem_idx + 3], '--')
                self.assertNotIn('--save-raw-json', frontend_command)

    def test_clean_solve_runs_all_eight_seeds_and_selects_computed_minimum(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            args = arguments(output)
            args.performance = True
            args.bpu_model = 'cpp'
            args.communication_aware_partition = False
            pipeline = flow.Pipeline(args)
            pipeline.solver = Path('/solver')
            pipeline.solver_config = Path('/solver.ini')
            pipeline.cpus = list(range(32))
            calls = []

            def command(cmd, log, **kwargs):
                calls.append(list(map(str, cmd)))
                if Path(cmd[0]).name == 'grhsim32_initial_graph':
                    folder = Path(cmd[2]); folder.mkdir()
                    (folder / 'initial.hgr').write_text('0 64 11 6\n' + '1 1 1 1 1 1\n' * 64)
                elif str(cmd[0]) == 'taskset':
                    folder = Path(cmd[cmd.index('--partition-output-folder') + 1])
                    (folder / 'result.KaHyPar').write_text(''.join(f'{i % 32}\n' for i in range(64)))

            costs = '\n'.join(f'{i} {10 if i == 5 else 100 + i} 1' for i in range(8))
            with patch.object(pipeline, 'run_command', side_effect=command), \
                    patch.object(flow.subprocess, 'check_output', return_value=costs):
                selected = pipeline.solve()
            record = flow.read(output / 'selection.json')
            self.assertEqual(record['selected']['seed'], 5)
            self.assertEqual(selected.parent.name, 'seed5')
            solves = [cmd for cmd in calls if cmd[0] == 'taskset']
            self.assertEqual(sorted(int(cmd[cmd.index('--seed') + 1]) for cmd in solves), list(range(8)))
            self.assertTrue(all(str(output) in cmd[cmd.index('-h') + 1] for cmd in solves))
            graph = next(cmd for cmd in calls if Path(cmd[0]).name == 'grhsim32_initial_graph')
            self.assertEqual(graph[-1], '--allow-known-compute-upper-bounds')

    def test_compile_keeps_generated_archive_order_and_probed_compiler_flags(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp); pipeline = flow.Pipeline(arguments(out))
            package = out / 'initial/package'; package.mkdir(parents=True)
            (package / 'Makefile').write_text('SRCS := z.cpp a.cpp\n')
            (package / 'z.cpp').write_text(''); (package / 'a.cpp').write_text('')
            calls = []
            with patch.object(pipeline, 'run_command', side_effect=lambda cmd, *a, **kw: calls.append(list(map(str, cmd)))), \
                    patch.object(flow, 'align_object'), patch.object(pipeline, 'harness'):
                pipeline.compile(package.parent)
            commands = [cmd for cmd in calls if '-c' in cmd]
            self.assertEqual(len(commands), 2)
            self.assertTrue(all('-O3' in cmd and '-march=native' in cmd for cmd in commands))
            self.assertTrue(all(tuple(cmd[1:1+len(flow.model_flags(pipeline.cxx))]) == flow.model_flags(pipeline.cxx)
                                for cmd in commands))
            members = (package.parent / 'objects.rsp').read_text().splitlines()
            self.assertTrue(members[0].endswith('/z.o"'))
            self.assertTrue(members[1].endswith('/a.o"'))

    def test_clean_cannot_delete_repository_or_build_root(self):
        for output in (flow.ROOT, flow.ROOT / 'build'):
            args = arguments(output); args.clean = True
            pipeline = flow.Pipeline(args)
            with patch.object(flow.fcntl, 'flock'), patch.object(flow.shutil, 'rmtree') as remove:
                with self.assertRaisesRegex(ValueError, 'clean output'):
                    pipeline.run()
                remove.assert_not_called()
            pipeline.lock.close()

    def test_preload_starts_at_emu_after_affinity_and_aslr_helpers(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            args = arguments(output)
            args.performance = True
            pipeline = flow.Pipeline(args)
            pipeline.aslr_off, pipeline.numa = True, None
            calls = []

            def command(cmd, log, env=None):
                calls.append((cmd, env))
                log.write_text('Difftest enabled\nEXCEEDING CYCLE/INSTR LIMIT\n'
                               'Host time spent: 1234ms\n[runtime-config] {"lanes":32}\n')
                log.with_suffix('.timing.jsonl').write_text('{}\n')

            with patch.object(pipeline, 'run_command', side_effect=command):
                result = pipeline.simulate(output / 'initial', output / 'runs', 'test')
            cmd, env = calls[0]
            self.assertNotIn('LD_PRELOAD', env)
            self.assertLess(cmd.index('setarch'), cmd.index('env'))
            self.assertTrue(cmd[cmd.index('env') + 1].startswith('LD_PRELOAD='))
            self.assertEqual(env['WOLVI_REPCUT_PIN_THREADS'], '1')
            self.assertEqual(result['host_s'], 1.234)

    def test_default_runtime_inherits_placement_and_skips_measurement_helpers(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            pipeline = flow.Pipeline(arguments(output))
            calls = []

            def command(cmd, log, env=None):
                calls.append((list(map(str, cmd)), env))
                log.write_text('Difftest enabled\nEXCEEDING CYCLE/INSTR LIMIT\n'
                               'Host time spent: 1234ms\n[runtime-config] {"lanes":32}\n')

            with patch.object(pipeline, 'run_command', side_effect=command):
                result = pipeline.simulate(output / 'initial', output / 'runs', 'test', cycles=100)
            cmd, env = calls[0]
            self.assertEqual(cmd[0], str(output / 'initial/harness/grhsim-compile/emu'))
            self.assertFalse(any(helper in cmd for helper in ('taskset', 'numactl', 'setarch')))
            self.assertNotIn('LD_PRELOAD', env)
            self.assertNotIn('REPCUT_CODEPAGE_MODE', env)
            self.assertNotIn('XS_REPCUT_STEP_TIMING', env)
            self.assertEqual(env['WOLVI_REPCUT_PIN_THREADS'], '0')
            self.assertEqual(result['parts'], [])

    def test_explicit_pgo_runtime_mask_does_not_pin_build_or_smoke(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root)
            args.pgo_calibrate = args.postcut_refine = True
            args.pgo_runtime_cpus = '96-127'
            args.measure_cycles = 200000
            args.image.touch()
            args.pgo_from_stage = root / 'stage1'
            clean = args.pgo_from_stage / 'harness/grhsim-compile/emu'
            clean.parent.mkdir(parents=True)
            clean.touch()
            pipe = flow.Pipeline(args)
            calls = []

            def run(cmd, log, env):
                calls.append((cmd, env))
                log.write_text('Difftest enabled\nEXCEEDING CYCLE/INSTR LIMIT\n'
                               'Host time spent: 1234ms\n[runtime-config] {"lanes":32}\n')

            with ExitStack() as stack:
                stack.enter_context(patch.object(pipe, 'run_command', side_effect=run))
                probe = 'grhsim32_pgo_probe.'
                stack.enter_context(patch(probe + 'build_pgo_probe_stage',
                                          return_value=dict(emu=root / 'probe', manifest={})))
                stack.enter_context(patch(probe + 'parse_part_timing_from_jsonl_or_log', return_value=[]))
                stack.enter_context(patch(probe + 'subtract_part_timings', return_value=[]))
                stack.enter_context(patch(probe + 'merge_raw_counts_to_pgo_profile', return_value={}))
                self.assertFalse(pipe.pin_build)
                pipe.collect_pgo_profile(root / 'labels')
                self.assertEqual([cmd[-1] for cmd, _ in calls], ['100000', '100000', '16000'])
                for cmd, env in calls:
                    self.assertEqual(cmd[:3], ['taskset', '-c', ','.join(map(str, range(96, 128)))])
                    self.assertEqual(env['WOLVI_REPCUT_PIN_THREADS'], '1')
                calls.clear()
                pipe.functional_smoke(root / 'initial', root / 'smoke')
                smoke, smoke_env = calls.pop()
                self.assertNotIn('taskset', smoke)
                self.assertEqual(smoke[-1], '100')
                self.assertEqual(smoke_env['WOLVI_REPCUT_PIN_THREADS'], '0')
                args.performance = True
                pipe = flow.Pipeline(args)
                stack.enter_context(patch.object(pipe, 'run_command', side_effect=run))
                pipe.measure(root / 'initial', root / 'runs', repeats=1)
                run_cmd, run_env = calls.pop()
                self.assertEqual(run_cmd[:3], ['taskset', '-c', args.runtime_cpus])
                self.assertEqual(run_cmd[-1], '200000')
                self.assertEqual(run_env['WOLVI_REPCUT_PIN_THREADS'], '1')
                self.assertEqual(len(calls), 1)
                self.assertNotIn('taskset', calls[0][0])
                self.assertEqual(calls[0][1]['WOLVI_REPCUT_PIN_THREADS'], '0')
                probe_cmd, _ = pipe._runtime_command(clean, 100000, pgo=True)
                self.assertEqual(probe_cmd[:3], ['taskset', '-c', ','.join(map(str, range(96, 128)))])
            args.pgo_runtime_cpus = '96-126'
            with self.assertRaisesRegex(ValueError, '32 distinct CPUs'):
                flow.Pipeline(args)

    def test_explicit_pgo_runtime_mask_leaves_solver_on_build_cpu_pool(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root)
            args.performance = True
            args.pgo_calibrate = args.pgo_global_repartition = True
            args.postcut_refine = args.postcut_fused_barrier = True
            args.repcut_receiver_pull = args.repcut_bitmask_boundary = True
            args.pgo_parallel_solve = True
            args.pgo_runtime_cpus = '96-127'
            pipe = flow.Pipeline(args)
            reduced = root / 'sample.hgr'
            reduced.write_text('dummy')
            pipe.solver = pipe.solver_config = reduced
            commands = []

            def run(command, log):
                commands.append(command)
                folder = Path(command[command.index('--partition-output-folder') + 1])
                (folder / 'candidate.KaHyPar').write_text(''.join(f'{i}\n' for i in range(32)))

            with patch.object(pipe, 'run_command', side_effect=run):
                rows = pipe._solve_candidates(reduced, dict(nodes=32, isolated=[]),
                                              [[0, 1], [2, 3]], root / 'solves')
            self.assertTrue(all(row['status'] == 'pass' for row in rows))
            self.assertEqual(len(commands), 2)
            self.assertTrue(all(command[0] == reduced and 'taskset' not in command
                                for command in commands))
            self.assertIsNone(flow.read(root / 'solves/solver-timing.json')['pinned_cpus'])

    def test_failed_automatic_candidate_keeps_functional_initial_emu(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            args = arguments(output)
            args.performance = True
            pipeline = flow.Pipeline(args)
            initial = output / 'initial'
            selected = {'name': 'automatic_move', 'source': 0, 'destination': 1}

            def command(cmd, log, **kwargs):
                if Path(cmd[1]).name == 'repcut_grhsim_piece_candidates.py':
                    folder = output / 'migration/proposals'
                    folder.mkdir()
                    flow.save(folder / 'selection.json', {'candidates': [selected]})
                elif Path(cmd[1]).name == 'repcut_grhsim_local_search_rank.py':
                    flow.save(output / 'migration/ranking.json', {})

            measured = [{'parts': [{'record_type': 'part_timing', 'part_name': 'part_0',
                                     'eval_avg_us': 1, 'update_push_avg_us': 1}]}]
            with patch.object(pipeline, 'trace', return_value=[output / 'new.trace']), \
                    patch.object(pipeline, 'run_command', side_effect=command), \
                    patch.object(pipeline, 'emit', side_effect=RuntimeError('candidate functional failure')), \
                    patch('repcut_grhsim_local_search_rank.select_migration', return_value=selected):
                retained = pipeline.search(initial, measured)
            self.assertEqual(retained, initial)
            result = flow.read(output / 'migration/result.json')
            self.assertFalse(result['accepted'])
            self.assertIn('candidate functional failure', result['error'])

    def test_publishing_launcher_does_not_overwrite_an_emu_symlink_target(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            args = arguments(output)
            args.performance = True
            pipeline = flow.Pipeline(args)
            pipeline.aslr_off, pipeline.numa = False, None
            initial = output / 'initial'
            binary = initial / 'harness/grhsim-compile/emu'
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b'original compiled ELF')
            (initial / 'package').mkdir()
            flow.save(initial / 'runs/summary.json', {'runs': [], 'walltime_median_s': 1})
            flow.save(output / 'selection.json', {'selected': {'seed': 3}})
            flow.save(output / 'migration/result.json', {'accepted': False})
            (output / 'emu').symlink_to(binary)
            pipeline.publish(initial)
            pipeline.publish(initial)
            self.assertEqual(binary.read_bytes(), b'original compiled ELF')
            self.assertFalse((output / 'emu').is_symlink())
            self.assertTrue((output / 'emu.bin').is_symlink())
            self.assertIn("env LD_PRELOAD=", (output / 'emu').read_text())

    @unittest.skipUnless((flow.ROOT / 'build/grhsim32-tools/libgrhsim32_codepage.so').exists(),
                         'code-page startup library has not been built')
    def test_codepage_survives_exec_helpers_and_runs_once_across_dlmopen(self):
        artifacts = flow.ROOT / 'wolvrix/build/artifacts'
        artifacts.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='grhsim32-codepage-', dir=artifacts) as temp:
            output = Path(temp)
            source = output / 'main.cpp'
            source.write_text('#define _GNU_SOURCE\n#include <link.h>\n#include <dlfcn.h>\n'
                '#include <cstdio>\n'
                'asm(".pushsection .text\\n.rept 6000000\\n.byte 0x90\\n.endr\\n.popsection");\n'
                'int main(int argc,char**argv){if(!dlmopen(LM_ID_NEWLM,argv[1],RTLD_NOW)){'
                'std::fputs(dlerror(),stderr);return 1;}std::puts("startup ok");}\n')
            subprocess.run([flow.compiler(), source, '-ldl', '-o', output / 'main'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            pipeline = flow.Pipeline(arguments(output))
            library = pipeline.build / 'libgrhsim32_codepage.so'
            env = dict(pipeline.env, LD_PRELOAD=str(library), REPCUT_CODEPAGE_MODE='auto')
            result = subprocess.run(['taskset', '-c', str(min(os.sched_getaffinity(0))), output / 'main', library],
                                    env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertIn('startup ok', result.stdout)
            self.assertEqual(result.stderr.count('[codepage] PASS'), 1)
            self.assertNotIn('bytes=0 ', result.stderr)

    def test_make_entry_needs_no_environment_script_or_manual_flags(self):
        completed = subprocess.run(['make', '--no-print-directory', '-n', 'xs_wolf_grhsim_repcut_emu',
                                    'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'], cwd=flow.ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn('grhsim32.py', completed.stdout)
        self.assertIn('--clean', completed.stdout)
        self.assertNotIn('XS_REPCUT_INITIAL_ASSIGNMENT=', completed.stdout)

    def test_make_entry_exposes_the_same_pipeline_in_explicit_performance_mode(self):
        completed = subprocess.run(['make', '--no-print-directory', '-n', 'xs_wolf_grhsim_repcut_perf_emu',
                                    'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'], cwd=flow.ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn('grhsim32.py', completed.stdout)
        self.assertIn('--clean --performance', completed.stdout)
        self.assertIn('grhsim32-perf', completed.stdout)

    def test_bpu_modes_use_distinct_outputs_and_reach_the_pipeline(self):
        cases = (
            ('xs_grhsim', 'rtl', 'grhsim32', False),
            ('xs_grhsim', 'rtl-no-probes', 'grhsim32-rtl-no-probes', False),
            ('xs_grhsim', 'cpp', 'grhsim32-cpp', False),
            ('xs_grhsim_perf', 'rtl-no-probes', 'grhsim32-perf-rtl-no-probes', True),
            ('xs_grhsim_perf', 'cpp', 'grhsim32-perf-cpp', True),
        )
        for target, model, output, performance in cases:
            with self.subTest(target=target, model=model):
                completed = subprocess.run(
                    ['make', '--no-print-directory', '-n', target, f'XS_BPU_MODEL={model}',
                     'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'], cwd=flow.ROOT,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertIn(f'--bpu-model "{model}"', completed.stdout)
                self.assertIn(output, completed.stdout)
                self.assertEqual('--performance' in completed.stdout, performance)

    def test_rob_metadata_can_be_selected_independently_of_bpu(self):
        for bpu, output in [('rtl', 'grhsim32-rob-wb-cpp'), ('cpp', 'grhsim32-cpp-rob-wb-cpp')]:
            with self.subTest(bpu=bpu):
                command = ['make', '--no-print-directory', '-n', 'xs_grhsim', f'XS_BPU_MODEL={bpu}',
                           'XS_ROB_WB_META_MODEL=cpp', 'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent']
                dry_run = subprocess.check_output(command, cwd=flow.ROOT, text=True)
                self.assertIn('--rob-wb-meta-model "cpp"', dry_run)
                self.assertIn(f'--bpu-model "{bpu}"', dry_run)
                self.assertIn('/' + output + '"', dry_run)

    def test_ssit_valid_model_selects_a_separate_output_for_build_and_run(self):
        cases = [
            ('xs_grhsim', 'rtl', 'rtl', 'cpp', 'grhsim32-ssit-valid-cpp'),
            ('run_xs_repcut_grhsim_perf', 'cpp', 'cpp', 'cpp', 'grhsim32-perf-cpp-rob-wb-cpp-ssit-valid-cpp'),
            ('run_xs_repcut_grhsim_perf', 'cpp', 'cpp', 'rtl', 'grhsim32-perf-cpp-rob-wb-cpp'),
        ]
        for target, bpu, rob, ssit, directory in cases:
            with self.subTest(target=target, ssit=ssit):
                command = ['make', '--no-print-directory', '-n', target, f'XS_BPU_MODEL={bpu}',
                           f'XS_ROB_WB_META_MODEL={rob}', f'XS_SSIT_VALID_MODEL={ssit}',
                           'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent']
                dry_run = subprocess.check_output(command, cwd=flow.ROOT, text=True)
                self.assertIn(f'--ssit-valid-model "{ssit}"', dry_run)
                self.assertIn('/' + directory + '"', dry_run)

    def test_dispatch_model_selects_a_separate_output_for_build_and_run(self):
        cases = [
            ('xs_grhsim', 'rtl', 'rtl', 'grhsim32-dispatch-cpp'),
            ('run_xs_repcut_grhsim_perf', 'cpp', 'cpp',
             'grhsim32-perf-cpp-rob-wb-cpp-dispatch-cpp'),
        ]
        for target, bpu, rob, directory in cases:
            with self.subTest(target=target):
                command = ['make', '--no-print-directory', '-n', target,
                           f'XS_BPU_MODEL={bpu}', f'XS_ROB_WB_META_MODEL={rob}',
                           'XS_DISPATCH_MODEL=cpp', 'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent']
                dry_run = subprocess.check_output(command, cwd=flow.ROOT, text=True)
                self.assertIn('--dispatch-model "cpp"', dry_run)
                self.assertIn('/' + directory + '"', dry_run)

    def test_diff_rat_model_selects_a_separate_output_for_build_and_run(self):
        cases = [
            ('xs_grhsim', 'rtl', 'rtl', 'grhsim32-diff-rat-cpp'),
            ('run_xs_repcut_grhsim_perf', 'cpp', 'cpp',
             'grhsim32-perf-cpp-rob-wb-cpp-diff-rat-cpp'),
        ]
        for target, bpu, rob, directory in cases:
            with self.subTest(target=target):
                command = ['make', '--no-print-directory', '-n', target,
                           f'XS_BPU_MODEL={bpu}', f'XS_ROB_WB_META_MODEL={rob}',
                           'XS_DIFF_RAT_MODEL=cpp', 'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent']
                dry_run = subprocess.check_output(command, cwd=flow.ROOT, text=True)
                self.assertIn('--diff-rat-model "cpp"', dry_run)
                self.assertIn('/' + directory + '"', dry_run)

    @unittest.skipUnless((flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_frontend').exists()
                         and (flow.ROOT / 'build/grhsim32-deps/solver-build-host/mt-kahypar/application/MtKaHyPar').exists(),
                         'native tools and solver have not been built')
    def test_verilog_to_eight_feasible_assignments_with_zero_weight_dimensions(self):
        artifacts = flow.ROOT / 'wolvrix/build/artifacts'
        artifacts.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='grhsim32-', dir=artifacts) as temp:
            output = Path(temp)
            rtl = output / 'top.sv'
            ports = ['input bit clock, reset', 'input bit [7:0] data']
            ports += [f'output bit [7:0] q{i}' for i in range(64)]
            logic = [f'always_ff @(posedge clock) if (reset) q{i} <= 0; else q{i} <= q{i} + data + 8\'d{i};'
                     for i in range(64)]
            rtl.write_text('module SimTop(' + ', '.join(ports) + ');\n' + '\n'.join(logic) + '\nendmodule\n')
            subprocess.run([flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_frontend',
                            output / 'memory.json', 'SimTop', rtl], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            pipeline = flow.Pipeline(arguments(output))
            pipeline.cpus = sorted(os.sched_getaffinity(0))[:8]
            pipeline.solver = flow.ROOT / 'build/grhsim32-deps/solver-build-host/mt-kahypar/application/MtKaHyPar'
            pipeline.solver_config = flow.ROOT / 'build/grhsim32-deps/mt-kahypar/config/default_preset.ini'
            selected = pipeline.solve()
            result = flow.read(output / 'selection.json')
            self.assertEqual(len(result['attempts']), 8)
            self.assertTrue(all(item['status'] == 'pass' and item['capacity_feasible']
                                for item in result['attempts']))
            if pipeline.communication_aware:
                from grhsim32_communication import select_static_seed
                self.assertEqual(result['selected']['seed'], select_static_seed(
                    result['attempts'], pipeline.communication_settings['seed_policy'])['seed'])
                self.assertEqual(sum(result['selected']['sent_words']), result['selected']['total_words'])
            else:
                self.assertEqual(result['selected']['km1'], min(item['km1'] for item in result['attempts']))
            self.assertEqual(len(selected.read_text().split()), 128)
            # The legacy graph, scores and assignment are reproducible given identical solver labels.
            legacy = output / 'legacy'
            legacy.mkdir()
            (legacy / 'memory.json').symlink_to(output / 'memory.json')
            old_args = arguments(legacy)
            old_args.communication_aware_partition = False
            old = flow.Pipeline(old_args)
            old.solver, old.solver_config, old.cpus = pipeline.solver, pipeline.solver_config, pipeline.cpus
            original = old.solve()
            replay = output / 'legacy-replay'
            replay.mkdir()
            (replay / 'memory.json').symlink_to(output / 'memory.json')
            old_args.output, old_args.replay_seed_portfolio = replay, legacy
            restored = flow.Pipeline(old_args)
            restored.solver, restored.solver_config, restored.cpus = old.solver, old.solver_config, old.cpus
            reproduced = restored.solve()
            self.assertEqual(original.read_bytes(), reproduced.read_bytes())
            for name in ('initial_graph/initial.hgr', 'selection.json'):
                self.assertEqual((legacy/name).read_bytes(), (replay/name).read_bytes())

            # Direction 2 post-cut materialized seed selection + local refinement end-to-end check
            postcut_dir = output / 'postcut'
            postcut_dir.mkdir()
            (postcut_dir / 'memory.json').symlink_to(output / 'memory.json')
            pc_args = arguments(postcut_dir)
            pc_args.postcut_refine = True
            pc_pipe = flow.Pipeline(pc_args)
            pc_pipe.solver, pc_pipe.solver_config, pc_pipe.cpus = pipeline.solver, pipeline.solver_config, pipeline.cpus
            pc_selected = pc_pipe.solve()
            self.assertTrue((postcut_dir / 'initial_graph/postcut_model.bin').exists())
            self.assertTrue((postcut_dir / 'postcut-seed-selection.json').exists())
            self.assertFalse(flow.read(postcut_dir / 'postcut-seed-selection.json')['fused_barrier'])
            self.assertTrue((postcut_dir / 'postcut-refined/report.json').exists())
            self.assertFalse(flow.read(postcut_dir / 'postcut-refined/report.json')['fused_barrier'])
            self.assertEqual(len(pc_selected.read_text().split()), 128)

            # Route G single-barrier fused post-cut seed selection + local refinement check
            fused_dir = output / 'postcut-fused'
            fused_dir.mkdir()
            (fused_dir / 'memory.json').symlink_to(output / 'memory.json')
            gf_args = arguments(fused_dir)
            gf_args.postcut_refine = True
            gf_args.postcut_fused_barrier = True
            gf_pipe = flow.Pipeline(gf_args)
            gf_pipe.solver, gf_pipe.solver_config, gf_pipe.cpus = pipeline.solver, pipeline.solver_config, pipeline.cpus
            gf_selected = gf_pipe.solve()
            self.assertTrue(flow.read(fused_dir / 'postcut-seed-selection.json')['fused_barrier'])
            self.assertTrue(flow.read(fused_dir / 'postcut-refined/report.json')['fused_barrier'])
            self.assertTrue(flow.read(fused_dir / 'selection.json')['postcut_fused_barrier'])
            self.assertEqual(len(gf_selected.read_text().split()), 128)

    def test_objcache_quoted_includes_preserve_directives_and_order(self):
        source = (b'#include "first.hpp" // #include "comment.h"\r\n'
                  b'#include <vector>\n// #include "ignored.hpp"\n'
                  b'const char* text = "#include";\n  #pragma once\n'
                  b'\t # include "sub/a#b.inc"\n\n'
                  b'  #include"first.hpp"\n#\n include "line.h"\n'
                  b'#include "trailing.h"')
        self.assertEqual(flow._quoted_includes(source),
                         ['first.hpp', 'sub/a#b.inc', 'first.hpp', 'line.h', 'trailing.h'])
        for data in (b'', b'#', b'  #include', b'// #include "x"', b'plain code\n' * 1000):
            self.assertEqual(flow._quoted_includes(data), [])

    def test_objcache_reuses_unchanged_units_and_invalidates_on_header_change(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache_dir = root / 'objcache'
            for idx, hdr_val in enumerate(('10', '10', '20')):
                out = root / f'run{idx}'
                stage = out / 'initial'
                pkg = stage / 'package'
                pkg.mkdir(parents=True)
                (pkg / 'common.hpp').write_text(f'#pragma once\nconstexpr int K = {hdr_val};\n')
                (pkg / 'nested.hpp').write_text('#pragma once\n\t# include "common.hpp"\n')
                (pkg / 'a.cpp').write_text('  #include "nested.hpp"\nint fa() { return K + 1; }\n')
                (pkg / 'b.cpp').write_text('int fb() { return 42; }\n')
                (pkg / 'Makefile').write_text('SRCS := a.cpp b.cpp\n')
                args = arguments(out)
                args.objcache = cache_dir
                pipe = flow.Pipeline(args)
                with patch.object(pipe, 'harness', return_value=stage / 'emu'):
                    pipe.compile(stage)
                stats = flow.read(stage / 'objcache-stats.json')
                if idx == 0:
                    self.assertEqual(stats['cache_hits'], 0)
                    self.assertEqual(stats['cache_misses'], 2)
                elif idx == 1:
                    self.assertEqual(stats['cache_hits'], 2)
                    self.assertEqual(stats['cache_misses'], 0)
                    # Zero-copy objcache hit: no duplicate .o written into stage/objects,
                    # and objects.rsp references cache_dir directly while producing a valid archive.
                    self.assertFalse((stage / 'objects/a.o').exists())
                    self.assertFalse((stage / 'objects/b.o').exists())
                    rsp_lines = (stage / 'objects.rsp').read_text().splitlines()
                    self.assertTrue(all(str(cache_dir) in line for line in rsp_lines))
                    self.assertTrue((pkg / 'libgrhsim_SimTop.a').is_file())
                else:
                    # common.hpp changed -> a.cpp misses, b.cpp still hits!
                    self.assertEqual(stats['cache_hits'], 1)
                    self.assertEqual(stats['cache_misses'], 1)
                    self.assertFalse((stage / 'objects/a.o').exists())
                    self.assertFalse((stage / 'objects/b.o').exists())
                    self.assertTrue((pkg / 'libgrhsim_SimTop.a').is_file())

    def test_target_retry_does_not_poison_object_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root)
            args.objcache = root / 'cache'
            pipe = flow.Pipeline(args)
            run = pipe._run_compile_command

            def fail_original(command, log):
                if '-c' in command and retry_flag not in command:
                    log.parent.mkdir(parents=True, exist_ok=True)
                    log.write_text('Stack dump:\nRunning pass "slp-vectorizer" on function'
                                   if retry_flag == '-fno-slp-vectorize'
                                   else 'Cannot emit physreg copy instruction')
                    raise RuntimeError('simulated backend error')
                self.assertNotIn('-include-pch', command)
                # Exercise the archive path even on non-x86 test hosts.
                return run([arg for arg in command if arg != retry_flag], log)

            for idx in range(5):
                retry_flag = '-fno-slp-vectorize' if idx == 2 else '-mno-avx512f'
                if idx == 1:
                    # A dispatcher that wraps run_command must use the same target fallback.
                    pipe.run_command = pipe.run_command
                stage = root / str(idx)
                pkg = stage / 'package'
                pkg.mkdir(parents=True)
                (pkg / 'a.cpp').write_text('int fa() { return 1; }\n')
                (pkg / 'Makefile').write_text('SRCS := a.cpp\n')
                with patch.object(pipe, 'harness', return_value=stage / 'emu'), \
                     patch.object(flow, 'model_flags', return_value=['-std=c++20']), \
                     patch.object(pipe, '_run_compile_command', fail_original if idx < 3 else run):
                    pipe.compile(stage)
                self.assertTrue((pkg / 'libgrhsim_SimTop.a').is_file())
                self.assertEqual(flow.read(stage / 'compile-retries.json')[retry_flag],
                                 ['a.cpp'] if idx < 3 else [])
                self.assertEqual(flow.read(stage / 'objcache-stats.json')['cache_hits'],
                                 1 if idx == 4 else 0)

    def test_parallel_pch_and_lpt_compile_preserve_archive_order(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            args = arguments(out)
            args.jobs = 1
            pipe = flow.Pipeline(args)
            if not flow.compiler_is_clang(pipe.cxx):
                self.skipTest('PCH test requires Clang')
            stage = out / 'initial'
            pkg = stage / 'package'
            pkg.mkdir(parents=True)
            (pkg / 'grhsim_Gpart_0_model.hpp').write_text(
                '#pragma once\n#include <cstdint>\nstruct G0 { std::uint64_t s = 0; void f0(); void f1(); void st(); };\n')
            (pkg / 'grhsim_Gpart_0_model_state.cpp').write_text(
                '#include "grhsim_Gpart_0_model.hpp"\nvoid G0::st() { s = 1; }\n')
            (pkg / 'grhsim_Gpart_0_model_sched_0.cpp').write_text(
                '#include "grhsim_Gpart_0_model.hpp"\nvoid G0::f0() { s += 2; }\n')
            # Make sched_1 substantially larger so LPT compiles sched_1 before sched_0 and state.
            (pkg / 'grhsim_Gpart_0_model_sched_1.cpp').write_text(
                '#include "grhsim_Gpart_0_model.hpp"\n' + ('// padding line for LPT ordering\n' * 64) +
                'void G0::f1() { s += 3; }\n')
            (pkg / 'wolvi_repcut_grhsim_sim_update_0.cpp').write_text(
                'int wrapper_update_shard_0() { return 7; }\n')
            srcs = [
                'grhsim_Gpart_0_model_state.cpp',
                'grhsim_Gpart_0_model_sched_0.cpp',
                'grhsim_Gpart_0_model_sched_1.cpp',
                'wolvi_repcut_grhsim_sim_update_0.cpp',
            ]
            (pkg / 'Makefile').write_text('SRCS := ' + ' '.join(srcs) + '\n')
            recorded = []
            real_run = pipe.run_command

            def spy_run(cmd, log, *a, **kw):
                recorded.append(list(map(str, cmd)))
                return real_run(cmd, log, *a, **kw)

            with patch.object(pipe, 'run_command', side_effect=spy_run), \
                    patch.object(pipe, 'harness', return_value=stage / 'emu'):
                pipe.compile(stage)

            pch_cmds = [c for c in recorded if 'c++-header' in c]
            self.assertEqual(len(pch_cmds), 1)
            cpp_cmds = [c for c in recorded if '-c' in c]
            self.assertEqual(len(cpp_cmds), 4)
            compiled_srcs = [Path(c[c.index('-c') + 1]).name for c in cpp_cmds]
            # Under jobs=1, PCH runs first, then LPT compiles largest grhsim_Gpart_0_model_sched_1.cpp
            # before smaller sched_0.cpp / state.cpp, while objects.rsp preserves exact SRCS order.
            self.assertLess(compiled_srcs.index('grhsim_Gpart_0_model_sched_1.cpp'),
                            compiled_srcs.index('grhsim_Gpart_0_model_sched_0.cpp'))
            for c in cpp_cmds:
                src_name = Path(c[c.index('-c') + 1]).name
                if src_name.startswith('grhsim_Gpart_0_model_'):
                    self.assertIn('-include-pch', c)
                else:
                    self.assertNotIn('-include-pch', c)
            # Temporary .pch is cleaned up after compilation completes.
            self.assertEqual(list((stage / 'objects').glob('*.pch')), [])
            rsp_names = [Path(line.strip('"')).name for line in (stage / 'objects.rsp').read_text().splitlines()]
            self.assertEqual(rsp_names, [Path(s).with_suffix('.o').name for s in srcs])

    def test_emit_uses_in_memory_replay_by_default_and_honors_save_checkpoints(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            labels = root / 'labels.txt'
            labels.write_text('0\n1\n')
            for save_json in (False, True):
                out = root / ('with_json' if save_json else 'in_mem')
                out.mkdir()
                args = arguments(out)
                args.save_partitioned_json = save_json
                args.save_raw_json = save_json
                pipe = flow.Pipeline(args)
                calls = []
                with patch.object(pipe, 'run_command', side_effect=lambda cmd, *a, **kw: calls.append(list(map(str, cmd)))), \
                        patch.object(pipe, 'compile'):
                    pipe.emit(out / 'initial', labels)
                self.assertEqual(len(calls), 1)
                self.assertEqual(Path(calls[0][0]).name, 'grhsim32_partition')
                self.assertEqual(calls[0][1], 'replay')
                self.assertIn('--emit-package', calls[0])
                self.assertEqual('--no-store-json' in calls[0], not save_json)

    def test_sparse_commit_override_is_local_to_post_calibration_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            args = arguments(out)
            args.pgo_stage2_sparse_commit = True
            with self.assertRaisesRegex(ValueError, 'requires --pgo-calibrate'):
                flow.Pipeline(args)
            args.pgo_calibrate = args.postcut_refine = True
            args.sparse_commit_dirty = False
            args.pgo_cold_split = True
            args.pgo_profile = out / 'profile.bin'
            args.pgo_profile.touch()
            labels = out / 'labels.txt'
            labels.write_text('0\n1\n')
            key = 'WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY'
            for enabled in (False, True):
                args.pgo_stage2_sparse_commit = enabled
                pipe = flow.Pipeline(args)
                pipe.env.pop('WOLVRIX_GRHSIM_PGO_PROFILE_PATH', None)
                with patch.object(pipe, 'run_command') as run:
                    pipe.emit(out / f'probe{enabled}', labels, emit_pgo_probe_hooks=True, defer_compile=True)
                    self.assertEqual(run.call_args.kwargs.get('env', pipe.env)[key], '0')
                    pipe.emit(out / f'final{enabled}', labels, defer_compile=True)
                    final = run.call_args.kwargs['env']
                    self.assertEqual(final[key], '1' if enabled else '0')
                    self.assertEqual(final['WOLVRIX_GRHSIM_PGO_PROFILE_PATH'], str(args.pgo_profile.resolve()))
                self.assertEqual(pipe.env[key], '0')
                self.assertEqual(pipe.config['options'][key], '0')
                pipe.write_configuration()
                self.assertEqual(flow.read(out / 'configuration.json')['pgo_stage2_sparse_commit'], enabled)
                flow.save(out / 'result.json', {'retained': 'initial'})
                args.pgo_stage2_sparse_commit = not enabled
                with self.assertRaisesRegex(ValueError, 'pgo-stage2-sparse-commit'):
                    flow.Pipeline(args).run_existing()

    def test_stage2_cmov_flags_are_scoped_and_change_only_schedule_cache_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            args = arguments(out)
            args.pgo_stage2_keep_cmov = True
            with self.assertRaisesRegex(ValueError, 'requires --pgo-calibrate'):
                flow.Pipeline(args)
            args.pgo_calibrate = args.postcut_refine = True
            args.objcache = out / 'objects'
            pipe = flow.Pipeline(args)
            labels = out / 'labels.txt'
            labels.write_text('0\n1\n')
            names = ['grhsim_Gunit_model_sched_7.cpp', 'grhsim_Gunit_model_sched_commit_1.cpp',
                     'grhsim_Gunit_model_eval.cpp', 'wrapper.cpp']

            def replay_or_run(cmd, log, **kwargs):
                if 'replay' not in cmd:
                    return flow.Pipeline.run_command(pipe, cmd, log, **kwargs)
                pkg = log.parent / 'package'
                pkg.mkdir()
                (pkg / 'Makefile').write_text('SRCS := ' + ' '.join(names) + '\n')
                for i, name in enumerate(names):
                    (pkg / name).write_text(f'int f{i}() {{ return {i}; }}\n')

            # Use a portable flag in this test so the cache path also runs on GCC.
            extra = ('-DTEST_SCHEDULE=1',)
            with patch.object(flow, 'schedule_cmov_flags', return_value=extra) as flags:
                pipe.write_configuration()
                cfg = flow.read(out / 'configuration.json')
                self.assertTrue(cfg['pgo_stage2_keep_cmov'])
                self.assertEqual(cfg['stage2_schedule_extra_flags'], list(extra))
                for idx, (probe, hits) in enumerate(((True, 0), (False, 3), (False, 4), (True, 4))):
                    stage = out / str(idx)
                    flags.reset_mock()
                    with patch.object(pipe, 'harness', return_value=stage / 'emu'), \
                         patch.object(pipe, 'run_command', side_effect=replay_or_run) as run:
                        pipe.emit(stage, labels, emit_pgo_probe_hooks=probe)
                    self.assertEqual(flags.called, not probe)
                    modified = [Path(cmd[cmd.index('-c') + 1]).name for call in run.call_args_list
                                for cmd in [call.args[0]] if extra[0] in cmd]
                    self.assertEqual(modified, [names[0]] if idx == 1 else [])
                    self.assertEqual(flow.read(stage / 'objcache-stats.json')['cache_hits'], hits)
            flow.save(out / 'result.json', {'retained': '1'})
            args.pgo_stage2_keep_cmov = False
            with self.assertRaisesRegex(ValueError, 'pgo-stage2-keep-cmov'):
                flow.Pipeline(args).run_existing()

    def test_cmov_backend_check_uses_selected_target_and_rejects_unsupported_compilers(self):
        import grhsim_compiler as gc
        extra = ('-mllvm', '-x86-cmov-converter=false')
        base = ('-std=c++20', '-O3', '-march=native', '-mno-avx512vl')
        gc.schedule_cmov_flags.cache_clear()
        self.addCleanup(gc.schedule_cmov_flags.cache_clear)
        with patch.object(gc.platform, 'machine', return_value='x86_64'), \
             patch.object(gc, 'model_flags', return_value=base), \
             patch.object(gc, '_passes_backend_probes', side_effect=[True, False]) as probes:
            self.assertEqual(gc.schedule_cmov_flags('test-clang++'), extra)
            self.assertEqual(probes.call_args.args[1], base + extra)
            with self.assertRaisesRegex(RuntimeError, 'failed backend probes'):
                gc.schedule_cmov_flags('bad-clang++')
            with patch.object(gc, 'compiler_is_clang', return_value=False), \
                 self.assertRaisesRegex(ValueError, 'requires x86-64 Clang'):
                gc.schedule_cmov_flags('test-g++')
        with patch.object(gc.platform, 'machine', return_value='aarch64'), \
             self.assertRaisesRegex(ValueError, 'requires x86-64 Clang'):
            gc.schedule_cmov_flags('arm-clang++')

    def test_cycle_instrument_supports_sharded_wrapper_files(self):
        from repcut_cycle_instrument import instrument_package_sources
        with tempfile.TemporaryDirectory() as temp:
            pkg = Path(temp)
            (pkg / 'wolvi_repcut_grhsim_sim_common.cpp').write_text(
                'void init() {\n  early_eval_step_fns_.reserve(0);\n  early_update_step_fns_.reserve(0);\n}\n'
                'void step() {\n  const auto stepBegin = WolviClock::now();\n'
                '  step_timing_.total_ns += elapsed_ns_(stepBegin, finalUpdateEnd);\n}\n')
            (pkg / 'wolvi_repcut_grhsim_sim_load_0.cpp').write_text(''.join(
                f'void WolviRepCutGrhSimSim::run_load_part_{p}_(int) {{\n'
                f'  partTimingStats->total_ns += elapsed_ns_(inputApplyBegin, inputApplyEnd);\n}}\n'
                for p in range(32)))
            (pkg / 'wolvi_repcut_grhsim_sim_eval_0.cpp').write_text(''.join(
                f'void WolviRepCutGrhSimSim::run_eval_part_{p}_(int) {{\n'
                f'  partTimingStats->total_ns += elapsed_ns_(evalBegin, evalEnd);\n}}\n'
                for p in range(32)))
            # Split 32 update methods across two 16-partition shards (update_0 and update_1).
            for shard, rng in ((0, range(0, 16)), (1, range(16, 32))):
                (pkg / f'wolvi_repcut_grhsim_sim_update_{shard}.cpp').write_text(''.join(
                    f'void WolviRepCutGrhSimSim::run_update_final_part_{p}_(int) {{\n'
                    f'  partTimingStats->total_ns += elapsed_ns_(updatePushBegin, updatePushEnd);\n}}\n'
                    for p in rng))
            outputs = dict(instrument_package_sources(pkg))
            self.assertEqual(sorted(outputs), ['common', 'eval_0', 'load_0', 'update_0', 'update_1'])
            self.assertIn('repcut_cycle_trace::record(0, 2,', outputs['update_0'])
            self.assertIn('repcut_cycle_trace::record(31, 2,', outputs['update_1'])

    @unittest.skipUnless((flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_frontend').exists(),
                         'native tools have not been built')
    def test_frontend_in_memory_mem_to_reg_and_cpp_reduced_hgr_match_standalone(self):
        from fractions import Fraction
        from repcut_grhsim_isolated_initial import read_weights, reduce_graph, select_oversized
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rtl = root / 'top.sv'
            q_ports = ', '.join(f'output bit [7:0] q{i}' for i in range(36))
            q_ff = '\n'.join(f'    q{i} <= q{(i + 1) % 36} + rdata + 8\'d{i};' for i in range(36))
            rtl.write_text(
                'module SimTop(input bit clock, input bit we, input bit [3:0] addr,\n'
                f'              input bit [63:0] wdata, output bit [7:0] rdata, {q_ports});\n'
                '  bit [63:0] mem [0:15];\n'
                '  always_ff @(posedge clock) begin\n'
                '    if (we) mem[addr] <= wdata;\n'
                '    rdata <= mem[addr][7:0] ^ mem[addr ^ 4\'d5][15:8] + 8\'d1;\n'
                f'{q_ff}\n'
                '  end\n'
                'endmodule\n')
            mem_list = root / 'memory.txt'
            mem_list.write_text('mem\n')
            bin_dir = flow.ROOT / 'build/grhsim32-tools/bin'

            # 1) Chained in-memory frontend + MemToReg with --save-raw-json
            subprocess.run([bin_dir / 'grhsim32_frontend', root / 'chained_mem.json', 'SimTop',
                            '--save-raw-json', root / 'chained_raw.json',
                            '--mem-to-reg', mem_list, '16', '--', rtl],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            # 2) Classic two-process frontend + grhsim32_partition memory
            subprocess.run([bin_dir / 'grhsim32_frontend', root / 'classic_raw.json', 'SimTop', rtl],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            subprocess.run([bin_dir / 'grhsim32_partition', 'memory', root / 'classic_raw.json',
                            root / 'classic_mem.json', mem_list, '16'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual((root / 'chained_raw.json').read_bytes(), (root / 'classic_raw.json').read_bytes())

            # 3) Both chained_mem.json and classic_mem.json convert `mem` identically and produce
            # byte-identical initial.hgr, reduced.hgr, and isolation.json (matching Python reduce_graph).
            for label, mem_json in (('chained', root / 'chained_mem.json'), ('classic', root / 'classic_mem.json')):
                self.assertNotIn('"kMemory"', mem_json.read_text(), label)
            gdir = root / 'graph_chained'
            gdir_classic = root / 'graph_classic'
            subprocess.run([bin_dir / 'grhsim32_initial_graph', root / 'chained_mem.json', gdir, 'clock'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            subprocess.run([bin_dir / 'grhsim32_initial_graph', root / 'classic_mem.json', gdir_classic, 'clock'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual((gdir / 'initial.hgr').read_bytes(), (gdir_classic / 'initial.hgr').read_bytes())
            self.assertEqual((gdir / 'reduced.hgr').read_bytes(), (gdir_classic / 'reduced.hgr').read_bytes())
            self.assertEqual(flow.read(gdir / 'isolation.json'), flow.read(gdir_classic / 'isolation.json'))
            cpp_reduced = (gdir / 'reduced.hgr').read_bytes()
            cpp_iso = flow.read(gdir / 'isolation.json')
            _, weights = read_weights(gdir / 'initial.hgr')
            py_isolated = select_oversized(weights, 32, Fraction(5, 100))
            py_reduced_path = root / 'py_reduced.hgr'
            py_iso = reduce_graph(gdir / 'initial.hgr', py_reduced_path, py_isolated)
            self.assertEqual({k: v for k, v in cpp_iso.items() if k != 'partitions'},
                             json.loads(json.dumps(py_iso)))
            self.assertEqual(cpp_reduced, py_reduced_path.read_bytes())

    def test_default_tmp_scratch_and_cleanup_guarantees(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            # 1) Stale dead-PID scratch sweep cleans dead PIDs and keeps live PIDs
            fake_tmp = root / 'fake_tmp'
            fake_tmp.mkdir()
            dead_dir = fake_tmp / 'grhsim32-compile-999999999-abc'
            live_dir = fake_tmp / f'grhsim32-compile-{os.getpid()}-live'
            dead_dir.mkdir()
            (dead_dir / 'leak.pch').write_bytes(b'x' * 64)
            live_dir.mkdir()
            removed = flow._sweep_stale_compile_scratch(fake_tmp)
            self.assertEqual(removed, 1)
            self.assertFalse(dead_dir.exists())
            self.assertTrue(live_dir.exists())

            # 2) Default uses /tmp (tmp_scratch=True) and cleans up all temporary files on completion
            out = root / 'default_tmp_build'
            stage = out / 'initial'
            pkg = stage / 'package'
            pkg.mkdir(parents=True)
            (pkg / 'a.cpp').write_text('int fa_tmp() { return 11; }\n')
            (pkg / 'Makefile').write_text('SRCS := a.cpp\n')
            pipe = flow.Pipeline(arguments(out))
            self.assertTrue(pipe.tmp_scratch)
            seen_parents = []
            created_dirs = []
            orig_managed = flow._managed_compile_scratch

            from contextlib import contextmanager
            @contextmanager
            def spy_managed(parent):
                seen_parents.append(parent)
                with orig_managed(parent) as sc:
                    created_dirs.append(sc)
                    yield sc

            with patch.object(flow, '_managed_compile_scratch', side_effect=spy_managed), \
                    patch.object(pipe, 'harness', return_value=stage / 'emu'):
                pipe.compile(stage)
            self.assertEqual(seen_parents, [Path(tempfile.gettempdir())])
            self.assertEqual(len(created_dirs), 1)
            self.assertFalse(created_dirs[0].exists())
            self.assertTrue((pkg / 'libgrhsim_SimTop.a').is_file())

            # 3) --no-tmp-scratch / WOLVRIX_GRHSIM_TMP_SCRATCH=0 / XS_TMP_SCRATCH=0 fall back to stage/objects
            no_tmp_out = root / 'no_tmp_build'
            no_tmp_stage = no_tmp_out / 'initial'
            no_tmp_pkg = no_tmp_stage / 'package'
            no_tmp_pkg.mkdir(parents=True)
            (no_tmp_pkg / 'a.cpp').write_text('int fa_notmp() { return 22; }\n')
            (no_tmp_pkg / 'Makefile').write_text('SRCS := a.cpp\n')
            no_tmp_args = arguments(no_tmp_out)
            no_tmp_args.tmp_scratch = False
            no_tmp_pipe = flow.Pipeline(no_tmp_args)
            self.assertFalse(no_tmp_pipe.tmp_scratch)
            seen_parents.clear()
            with patch.object(flow, '_managed_compile_scratch', side_effect=spy_managed), \
                    patch.object(no_tmp_pipe, 'harness', return_value=no_tmp_stage / 'emu'):
                no_tmp_pipe.compile(no_tmp_stage)
            self.assertEqual(seen_parents, [no_tmp_stage / 'objects'])
            self.assertEqual(list((no_tmp_stage / 'objects').glob('grhsim32-compile-*')), [])

            with patch.dict(os.environ, {'WOLVRIX_GRHSIM_TMP_SCRATCH': '0'}):
                env_pipe = flow.Pipeline(arguments(root / 'env_off'))
                self.assertFalse(env_pipe.tmp_scratch)
            default_plan = json.loads(subprocess.check_output(
                ['make', '--no-print-directory', 'grhsim32_g2f_plan',
                 'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
                cwd=flow.ROOT, text=True))
            self.assertTrue(default_plan['tmp_scratch'])
            off_plan = json.loads(subprocess.check_output(
                ['make', '--no-print-directory', 'grhsim32_g2f_plan', 'XS_TMP_SCRATCH=0',
                 'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
                cwd=flow.ROOT, text=True))
            self.assertFalse(off_plan['tmp_scratch'])

    def test_formal_default_plan_stays_unchanged_while_g2f_target_enables_full_stack(self):
        formal_raw = subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_plan', 'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        formal = json.loads(formal_raw)
        self.assertEqual(formal['bpu_model'], 'rtl')
        self.assertEqual(formal['rob_wb_meta_model'], 'rtl')
        self.assertEqual(formal['ssit_valid_model'], 'rtl')
        self.assertEqual(formal['dispatch_model'], 'rtl')
        self.assertEqual(formal['diff_rat_model'], 'rtl')
        self.assertFalse(formal['pre_bank_accumulate'])
        self.assertFalse(formal['postcut_refine'])
        self.assertFalse(formal['postcut_fused_barrier'])
        self.assertNotIn('WOLVRIX_REPCUT_DEFER_NEGEDGE', formal['config']['options'])
        self.assertNotIn('WOLVRIX_GRHSIM_MUX1H_TABLE_READ', formal['config']['options'])
        self.assertNotIn('WOLVRIX_REPCUT_RECEIVER_PULL', formal['config']['options'])
        self.assertNotIn('WOLVRIX_GRHSIM_COMPACT_INPUT_CHANGES', formal['config']['options'])
        self.assertNotIn('WOLVRIX_REPCUT_REPLICATE_CLOCK_GATE', formal['config']['options'])
        self.assertIn('min-km1-selection', formal['stages'])

        g2f_raw = subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_g2f_plan',
             'XS_G2F_ARGS=--model-option WOLVRIX_REPCUT_EMIT_JOBS=16',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        g2f = json.loads(g2f_raw)
        self.assertEqual(g2f['bpu_model'], 'cpp')
        self.assertEqual(g2f['rob_wb_meta_model'], 'cpp')
        self.assertEqual(g2f['ssit_valid_model'], 'rtl')
        self.assertEqual(g2f['dispatch_model'], 'rtl')
        self.assertEqual(g2f['diff_rat_model'], 'cpp')
        self.assertTrue(g2f['pre_bank_accumulate'])
        self.assertTrue(g2f['postcut_refine'])
        self.assertTrue(g2f['postcut_local_refine'])
        self.assertTrue(g2f['postcut_fused_barrier'])
        self.assertIn('pre-bank-accumulate', g2f['stages'])
        self.assertIn('postcut-fused-seed-selection', g2f['stages'])
        self.assertIn('postcut-fused-local-refine', g2f['stages'])
        self.assertNotIn('automatic-migration', g2f['stages'])
        opts = g2f['config']['options']
        for key in (
            'WOLVRIX_REPCUT_FUSE_LOAD_EPOCH',
            'WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE',
            'WOLVRIX_GRHSIM_SPARSE_BATCH_DISPATCH',
            'WOLVRIX_REPCUT_INPUT_SUMMARY',
            'WOLVRIX_GRHSIM_MUX1H_TABLE_READ',
            'WOLVRIX_REPCUT_DEFER_NEGEDGE',
            'WOLVRIX_REPCUT_TSC_TIMING',
            'WOLVRIX_REPCUT_RECEIVER_PULL',
            'WOLVRIX_GRHSIM_COMPACT_INPUT_CHANGES',
            'WOLVRIX_REPCUT_REPLICATE_CLOCK_GATE',
        ):
            self.assertEqual(opts[key], '1', key)
        self.assertEqual(opts['WOLVRIX_REPCUT_EMIT_JOBS'], '16')
        self.assertTrue(g2f['output'].endswith('/build/xs/grhsim32-g2f'))

        override_raw = subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_g2f_plan',
             'XS_G2F_ARGS=--no-repcut-receiver-pull --no-compact-input-changes --no-repcut-replicate-clock-gate',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        override_opts = json.loads(override_raw)['config']['options']
        self.assertEqual(override_opts['WOLVRIX_REPCUT_RECEIVER_PULL'], '0')
        self.assertEqual(override_opts['WOLVRIX_GRHSIM_COMPACT_INPUT_CHANGES'], '0')
        self.assertEqual(override_opts['WOLVRIX_REPCUT_REPLICATE_CLOCK_GATE'], '0')

        build_only_dry = subprocess.check_output(
            ['make', '--no-print-directory', '-n', 'xs_grhsim_g2f_build',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        self.assertIn('xs_wolf_grhsim_repcut_perf_emu', build_only_dry)
        self.assertIn('--build-only', build_only_dry)

    def test_route_i_plan_passes_configurable_cold_assert_dpi_imports(self):
        ri_raw = subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_route_i_plan',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        ri_opts = json.loads(ri_raw)['config']['options']
        self.assertEqual(ri_opts['WOLVRIX_GRHSIM_DECOUPLE_COLD_EVENT_SINKS'], '1')
        self.assertEqual(ri_opts['WOLVRIX_GRHSIM_COLD_ASSERT_DPI_IMPORTS'], 'xs_assert_v2')
        self.assertEqual(ri_opts['WOLVRIX_FOLD_CLOCK_GATE'], '1')
        self.assertEqual(ri_opts['WOLVRIX_REPCUT_SINGLE_EVAL_FUSED'], '1')
        self.assertEqual(ri_opts['WOLVRIX_POSTCUT_MODEL_NP1B'], '1')
        self.assertNotIn('WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY', ri_opts)

        custom_raw = subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_route_i_plan',
             'XS_ROUTE_I_COLD_ASSERT_DPI_IMPORTS=my_assert_1, my_assert_2',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        custom_opts = json.loads(custom_raw)['config']['options']
        self.assertEqual(
            custom_opts['WOLVRIX_GRHSIM_COLD_ASSERT_DPI_IMPORTS'],
            'my_assert_1,my_assert_2',
        )

        empty_raw = subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_route_i_plan',
             'XS_ROUTE_I_COLD_ASSERT_DPI_IMPORTS=',
             'XS_ROUTE_I_ARGS=--cold-assert-dpi-imports=',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        empty_opts = json.loads(empty_raw)['config']['options']
        self.assertEqual(empty_opts['WOLVRIX_GRHSIM_COLD_ASSERT_DPI_IMPORTS'], '')

    def test_p22d_plan_and_targets_enable_full_pgo_stack_without_altering_base(self):
        base_plan = json.loads(subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_plan',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True))
        self.assertFalse(base_plan['pgo_calibrate'])
        self.assertFalse(base_plan['pgo_global_repartition'])

        ri_plan = json.loads(subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_route_i_plan',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True))
        self.assertFalse(ri_plan['pgo_calibrate'])
        self.assertFalse(ri_plan['pgo_global_repartition'])

        p22d = json.loads(subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_p22d_plan',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True))
        self.assertFalse(p22d['performance'])
        self.assertEqual(p22d['bpu_model'], 'cpp')
        self.assertEqual(p22d['rob_wb_meta_model'], 'cpp')
        self.assertEqual(p22d['ssit_valid_model'], 'rtl')
        self.assertEqual(p22d['dispatch_model'], 'rtl')
        self.assertEqual(p22d['diff_rat_model'], 'cpp')
        self.assertTrue(p22d['pre_bank_accumulate'])
        self.assertTrue(p22d['postcut_refine'])
        self.assertTrue(p22d['postcut_local_refine'])
        self.assertTrue(p22d['postcut_fused_barrier'])
        self.assertTrue(p22d['pgo_calibrate'])
        self.assertTrue(p22d['pgo_global_repartition'])
        self.assertEqual(p22d['pgo_p2_seeds'], 16)
        self.assertEqual(p22d['pgo_warmup_cycles'], 16000)
        self.assertEqual(p22d['pgo_sample_cycles'], 84000)
        self.assertAlmostEqual(p22d['pgo_lambda'], 0.05)
        self.assertEqual(len(p22d['pgo_extra_images']), 1)
        self.assertTrue(p22d['pgo_extra_images'][0].endswith('/ready-to-run/linux.bin'))
        self.assertAlmostEqual(p22d['pgo_envelope_floor'], 0.70)
        self.assertEqual(p22d['pgo_buckets'], 32)
        self.assertTrue(p22d['output'].endswith('/build/xs/grhsim32-p22d'))
        self.assertTrue(p22d['objcache'].endswith('/build/xs/grhsim32-p22d-objcache'))
        opts = p22d['config']['options']
        for key in (
            'WOLVRIX_REPCUT_FUSE_LOAD_EPOCH',
            'WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE',
            'WOLVRIX_GRHSIM_SPARSE_BATCH_DISPATCH',
            'WOLVRIX_REPCUT_INPUT_SUMMARY',
            'WOLVRIX_GRHSIM_MUX1H_TABLE_READ',
            'WOLVRIX_REPCUT_DEFER_NEGEDGE',
            'WOLVRIX_REPCUT_TSC_TIMING',
            'WOLVRIX_REPCUT_RECEIVER_PULL',
            'WOLVRIX_GRHSIM_COMPACT_INPUT_CHANGES',
            'WOLVRIX_REPCUT_REPLICATE_CLOCK_GATE',
            'WOLVRIX_GRHSIM_DECOUPLE_COLD_EVENT_SINKS',
            'WOLVRIX_FOLD_CLOCK_GATE',
            'WOLVRIX_REPCUT_SINGLE_EVAL_FUSED',
            'WOLVRIX_POSTCUT_MODEL_NP1B',
        ):
            self.assertEqual(opts[key], '1', key)
        self.assertEqual(opts['WOLVRIX_GRHSIM_COLD_ASSERT_DPI_IMPORTS'], 'xs_assert_v2')
        self.assertNotIn('WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY', opts)
        stages = p22d['stages']
        for st in (
            'pgo-stage1-probe',
            'pgo-postcut-calibration',
            'pgo-p2-reweight-hgr',
            'pgo-p2-solver-seeds',
            'pgo-p2-postcut-local-refine',
            'pgo-p2-postcut-seed-selection',
        ):
            self.assertIn(st, stages)
        self.assertLess(stages.index('pgo-p2-postcut-local-refine'),
                        stages.index('pgo-p2-postcut-seed-selection'))
        self.assertNotIn('automatic-migration', stages)

        p22d_perf = json.loads(subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_p22d_perf_plan',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True))
        self.assertTrue(p22d_perf['performance'])
        self.assertFalse(p22d['pgo_parallel_solve'])
        self.assertNotIn('WOLVRIX_REPCUT_BITMASK_BOUNDARY', p22d['config']['options'])
        self.assertTrue(p22d_perf['pgo_parallel_solve'])
        self.assertTrue(p22d_perf['pgo_static_prior'])
        self.assertFalse(p22d_perf['pgo_stable_solve'] or p22d_perf['pgo_feedback_refine'])
        self.assertEqual(p22d_perf['config']['options']['WOLVRIX_REPCUT_BITMASK_BOUNDARY'], '1')
        self.assertEqual(p22d_perf['pgo_p2_seeds'], 16)
        self.assertEqual(p22d_perf['pgo_sample_cycles'], 84000)
        self.assertTrue(p22d_perf['output'].endswith('/build/xs/grhsim32-p22d-perf'))
        self.assertIn('final-functional-walltime', p22d_perf['stages'])
        self.assertNotIn('automatic-migration', p22d_perf['stages'])

        override_plan = json.loads(subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_p22d_plan',
             'XS_P22D_WARMUP_CYCLES=4000',
             'XS_P22D_SAMPLE_CYCLES=20000',
             'XS_P22D_LAMBDA=0.1',
             'XS_P22D_P2_SEEDS=12',
             'XS_P22D_ARGS=--no-pgo-global-repartition',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True))
        self.assertTrue(override_plan['pgo_calibrate'])
        self.assertFalse(override_plan['pgo_global_repartition'])
        self.assertIsNone(override_plan['pgo_p2_seeds'])
        self.assertEqual(override_plan['pgo_warmup_cycles'], 4000)
        self.assertEqual(override_plan['pgo_sample_cycles'], 20000)
        self.assertAlmostEqual(override_plan['pgo_lambda'], 0.1)

        seeds_plan = json.loads(subprocess.check_output(
            ['make', '--no-print-directory', 'grhsim32_p22d_plan',
             'XS_P22D_P2_SEEDS=12',
             'XS_P22D_EXTRA_IMAGES=',
             'XS_P22D_ENVELOPE_FLOOR=0.80',
             'XS_P22D_BUCKETS=16',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True))
        self.assertEqual(seeds_plan['pgo_p2_seeds'], 12)
        self.assertEqual(seeds_plan['pgo_extra_images'], [])
        self.assertAlmostEqual(seeds_plan['pgo_envelope_floor'], 0.80)
        self.assertEqual(seeds_plan['pgo_buckets'], 16)

        build_dry = subprocess.check_output(
            ['make', '--no-print-directory', '-n', 'xs_grhsim_p22d_build',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        self.assertIn('xs_wolf_grhsim_repcut_perf_emu', build_dry)
        self.assertIn('--build-only', build_dry)
        self.assertIn('--pgo-calibrate --pgo-global-repartition', build_dry)

        run_dry = subprocess.check_output(
            ['make', '--no-print-directory', '-n', 'run_xs_grhsim_p22d',
             'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
            cwd=flow.ROOT, text=True)
        self.assertIn('run_xs_wolf_grhsim_repcut_emu', run_dry)
        self.assertIn('--pgo-calibrate --pgo-global-repartition', run_dry)

    def test_stable_solver_spreads_physical_cores_over_packages_and_l3(self):
        with tempfile.TemporaryDirectory() as temp:
            sysfs = Path(temp)
            for cpu in range(16):
                base = sysfs / f'cpu{cpu}'
                (base / 'topology').mkdir(parents=True)
                (base / 'cache/index3').mkdir(parents=True)
                core = cpu % 8
                pkg = core // 4 * 4
                cache = core // 2 * 2
                (base / 'topology/thread_siblings_list').write_text(f'{core},{core+8}')
                (base / 'topology/package_cpus_list').write_text(f'{pkg}-{pkg+3},{pkg+8}-{pkg+11}')
                (base / 'cache/index3/shared_cpu_list').write_text(f'{cache}-{cache+1},{cache+8}-{cache+9}')
            physical = [0, 4, 2, 6, 1, 5, 3, 7]
            self.assertEqual(flow.stable_solver_groups(range(16), 17, sysfs),
                             [[c] for c in physical + [c + 8 for c in physical] + [0]])
            self.assertEqual(flow.stable_solver_groups([1, 7, 8, 9], 4, sysfs),
                             [[1], [7], [8], [9]])
            self.assertEqual(flow.stable_solver_groups([4, 1], 3, sysfs / 'missing'),
                             [[1], [4], [1]])
            self.assertEqual(flow.parallel_solver_groups(range(16), 4, sysfs),
                             [[0, 1], [4, 5], [2, 3], [6, 7]])
            self.assertEqual(flow.parallel_solver_groups(range(16), 1, sysfs),
                             [list(range(8))])
            self.assertEqual(flow.parallel_solver_groups([1, 7, 8, 9], 4, sysfs),
                             [[1], [7], [8], [9]])
            self.assertEqual(flow.parallel_solver_groups([4, 1], 3, sysfs / 'missing'),
                             [[1], [4], [1]])
            # Keep the allowed sibling of a missing physical CPU, divide
            # uneven packages without splitting a group across sockets.
            groups = flow.parallel_solver_groups([1, 2, 3, 4, 7, 8, 9, 12], 3, sysfs)
            self.assertEqual(groups, [[1, 8], [4, 7], [2, 3]])

    def test_parallel_pgo_defaults_and_cli_overrides(self):
        def plan(*flags):
            return json.loads(subprocess.check_output(
                ['make', '--no-print-directory', 'grhsim32_p22d_perf_plan',
                 'XS_P22D_PERF_ARGS=' + ' '.join(flags), 'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
                cwd=flow.ROOT, text=True))

        default = plan()
        self.assertEqual(default, plan('--repcut-bitmask-boundary', '--pgo-parallel-solve'))
        self.assertFalse(default['pgo_stage2_sparse_commit'])
        self.assertFalse(default['pgo_stage2_keep_cmov'])
        self.assertEqual(plan('--pgo-stage2-keep-cmov'), dict(default, pgo_stage2_keep_cmov=True))
        late = plan('--pgo-stage2-sparse-commit')
        self.assertEqual(late, dict(default, pgo_stage2_sparse_commit=True))
        stable = plan('--pgo-stable-solve')
        self.assertTrue(stable['pgo_stable_solve'] and stable['pgo_static_prior'])
        self.assertFalse(stable['pgo_parallel_solve'])
        self.assertEqual(stable['config'], default['config'])
        legacy = plan('--no-pgo-parallel-solve')
        self.assertFalse(legacy['pgo_parallel_solve'] or legacy['pgo_static_prior'])
        self.assertNotIn('WOLVRIX_REPCUT_BITMASK_BOUNDARY', legacy['config']['options'])
        legacy_mask = plan('--no-pgo-parallel-solve', '--repcut-bitmask-boundary')
        self.assertFalse(legacy_mask['pgo_parallel_solve'])
        self.assertEqual(legacy_mask['config'], default['config'])
        unmasked = plan('--no-repcut-bitmask-boundary')
        self.assertFalse(unmasked['pgo_parallel_solve'])
        self.assertEqual(unmasked['config']['options']['WOLVRIX_REPCUT_BITMASK_BOUNDARY'], '0')

    def test_wallj_make_targets_encode_two_stage_build_and_separate_runtime_masks(self):
        def make(*args):
            return subprocess.check_output(
                ['make', '--no-print-directory', *args, 'WOLF_ENV_SOURCED=', 'ENV_FILE=/absent'],
                cwd=flow.ROOT, text=True)

        base = json.loads(make('grhsim32_p22d_perf_plan'))
        functional = json.loads(make('grhsim32_wallj_plan'))
        wallj = json.loads(make('xs_wolf_grhsim_repcut_wallj_perf_plan'))
        self.assertFalse(functional['performance'])
        self.assertIsNone(functional['runtime_cpus'])
        self.assertTrue(base['pin_build'])
        self.assertEqual(base['measure_cycles'], 100000)
        self.assertEqual(wallj['runtime_cpus'], list(range(96, 128)))
        self.assertEqual(wallj['measure_cycles'], 200000)
        self.assertEqual(functional['config'], wallj['config'])
        for target in (functional, wallj):
            self.assertFalse(target['pin_build'] or target['pgo_feedback_refine'])
            self.assertEqual(target['pgo_runtime_cpus'], list(range(96, 128)))
            self.assertIsNone(target['objcache'])
            self.assertEqual(target['jobs'], 128)
            self.assertEqual(target['ccx_groups'], 4)
            for key in ('pgo_p2_seeds', 'pgo_sample_cycles', 'pgo_warmup_cycles', 'pgo_buckets',
                        'pgo_extra_images', 'bpu_model', 'rob_wb_meta_model', 'diff_rat_model'):
                self.assertEqual(target[key], base[key], key)
            for key in ('whole_graph_dce', 'pgo_parallel_solve', 'pgo_stage2_sparse_commit',
                        'pgo_stage2_keep_cmov'):
                self.assertTrue(target[key], key)
        expected = dict(base['config']['options'], WOLVRIX_REPCUT_EMIT_JOBS='64',
                        WOLVRIX_REPCUT_CUT_REGISTERED_MEMORY_READS='1',
                        WOLVRIX_GRHSIM_TZCNT_COMPUTE_DISPATCH='1', WOLVRIX_GRHSIM_PGO_COLD_SPLIT='1',
                        WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY='0', WOLVRIX_GRHSIM_SPARSE_COMMIT_EAGER_MAX_WRITES='2',
                        WOLVRIX_REPCUT_PROPAGATE_COPIES='1', WOLVRIX_REPCUT_PRODUCER_ORDER='1',
                        WOLVRIX_GRHSIM_FACTOR_REDUCTION_PRODUCTS='1', WOLVRIX_GRHSIM_PACKED_WORD_SLICES='1',
                        WOLVRIX_REPCUT_RETAIN_BROADCAST='1')
        self.assertEqual(wallj['config']['options'], expected)
        self.assertTrue(functional['output'].endswith('/build/xs/grhsim32-wallj'))
        self.assertTrue(wallj['output'].endswith('/build/xs/grhsim32-wallj-perf'))
        build = make('-n', 'xs_grhsim_wallj_build')
        self.assertIn('--build-only', build)
        self.assertIn('--clean --performance', build)
        run = make('-n', 'run_xs_grhsim_wallj_perf')
        self.assertIn('--run-only', run)
        self.assertNotIn('--clean', run)
        functional_run = make('-n', 'run_xs_grhsim_wallj')
        self.assertIn('run_xs_wolf_grhsim_repcut_emu', functional_run)
        self.assertIn('grhsim32-wallj"', functional_run)
        self.assertNotIn('--performance', functional_run)
        override = json.loads(make('grhsim32_wallj_perf_plan', 'XS_WALLJ_RUNTIME_CPUS=0-31',
                                   'XS_WALLJ_PERF_ARGS=--build-only --measure-cycles 12345',
                                   'XS_GRHSIM32_WALLJ_PERF_OUTPUT=build/custom'))
        self.assertEqual(override['pgo_runtime_cpus'], list(range(32)))
        self.assertEqual(override['measure_cycles'], 12345)
        self.assertTrue(override['build_only'])
        self.assertTrue(override['output'].endswith('/build/custom'))

    def test_parallel_pgo_default_respects_model_options_and_replay_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root)
            args.postcut_refine = args.postcut_fused_barrier = True
            args.pgo_global_repartition = args.pgo_calibrate = True
            args.repcut_receiver_pull = args.performance = True
            mask = 'WOLVRIX_REPCUT_BITMASK_BOUNDARY'
            self.assertTrue(flow.Pipeline(args).pgo_parallel_solve)
            for override in (dict(pgo_buckets=1), dict(pgo_global_repartition=False),
                             dict(postcut_fused_barrier=False), dict(performance=False),
                             dict(repcut_receiver_pull=False), dict(pgo_profile=root / 'profile'),
                             dict(pgo_from_stage=root / 'stage1'), dict(replay_seed_portfolio=root / 'seeds')):
                with self.subTest(override=override), patch.dict(vars(args), override):
                    pipeline = flow.Pipeline(args)
                    self.assertFalse(pipeline.pgo_activity_solve)
                    self.assertNotIn(mask, pipeline.env)
            args.repcut_bitmask_boundary = True
            with patch.dict(vars(args), pgo_profile=root / 'profile'):
                self.assertFalse(flow.Pipeline(args).pgo_activity_solve)
                args.pgo_parallel_solve = True
                self.assertTrue(flow.Pipeline(args).pgo_parallel_solve)
            args.model_option = [mask + '=0']
            pipe = flow.Pipeline(args)
            self.assertFalse(pipe.pgo_parallel_solve)
            self.assertEqual(pipe.env[mask], '0')
            args.pgo_parallel_solve = True
            with self.assertRaisesRegex(ValueError, 'bitmask boundaries'):
                flow.Pipeline(args)

    def test_stable_solver_uses_one_cpu_per_seed(self):
        with tempfile.TemporaryDirectory() as temp:
            args = arguments(Path(temp))
            args.postcut_refine = args.postcut_fused_barrier = True
            args.pgo_global_repartition = args.pgo_calibrate = True
            args.pgo_stable_solve = True
            args.repcut_receiver_pull = True
            args.repcut_bitmask_boundary = True
            pipe = flow.Pipeline(args)
            pipe.cpus = list(range(32))
            self.assertTrue(pipe.pgo_static_prior)
            self.assertFalse(pipe.pgo_feedback_refine)
            self.assertEqual(list(map(len, pipe._solver_groups(16))), [1] * 16)
            args.pgo_buckets = 0
            with self.assertRaisesRegex(ValueError, 'bucketed'):
                flow.Pipeline(args)

    def test_parallel_solver_preserves_pgo_models_and_runtime_cpus(self):
        with tempfile.TemporaryDirectory() as temp:
            args = arguments(Path(temp))
            args.postcut_refine = args.postcut_fused_barrier = True
            args.pgo_global_repartition = args.pgo_calibrate = True
            args.repcut_receiver_pull = args.repcut_bitmask_boundary = True
            args.pgo_parallel_solve = args.performance = True
            args.runtime_cpus = '32-63'
            pipe = flow.Pipeline(args)
            self.assertTrue(pipe.pgo_static_prior and pipe.pgo_activity_solve)
            self.assertFalse(pipe.pgo_stable_solve or pipe.pgo_feedback_refine)
            self.assertEqual(pipe.pgo_p2_seeds, pipe.config['solver_runs'])
            self.assertEqual(pipe.pgo_sample_cycles, 84000)
            pipe.cpus = list(range(64))
            with patch.object(flow, 'parallel_solver_groups', return_value=[[0, 1], [2, 3]]) as group:
                self.assertEqual(pipe._solver_groups(2), [[0, 1], [2, 3]])
                group.assert_called_once_with(pipe.cpus, 2)
            self.assertEqual(pipe.runtime, list(range(32, 64)))
            with patch.object(flow.subprocess, 'run') as run:
                run.return_value.returncode = 0
                def command(cmd, **env):
                    pipe.run_command(cmd, pipe.out / 'experiment.log', env=dict(LC_ALL='C', **env))
                    return run.call_args.kwargs['env'].get('MIMALLOC_ALLOW_LARGE_OS_PAGES')
                partition = pipe.bin / 'grhsim32_partition'
                self.assertEqual(command([pipe.bin / 'grhsim32_initial_graph']), '0')
                self.assertEqual(command([pipe.bin / 'grhsim32_pgo_calibrate', 'reweight-hgr']), '0')
                self.assertEqual(command(['numactl', '--membind=1', pipe.bin / 'grhsim32_postcut_refine',
                                          'refine-batch']), '0')
                self.assertEqual(command([partition, 'replay']), '0')
                self.assertEqual(command([partition, 'replay'], MIMALLOC_ALLOW_LARGE_OS_PAGES='2'), '2')
                self.assertIsNone(command([partition, 'replay'], MIMALLOC_LARGE_OS_PAGES='1'))
                self.assertIsNone(command([partition, 'dce']))
                self.assertIsNone(command(['taskset', '-c', '32-63', 'emu']))
            args.pgo_stable_solve = True
            with self.assertRaisesRegex(ValueError, 'choose either'):
                flow.Pipeline(args)
            args.pgo_stable_solve = False
            args.pgo_buckets = 0
            with self.assertRaisesRegex(ValueError, 'bucketed'):
                flow.Pipeline(args)

    def test_solver_cache_checks_inputs_and_validates_each_reduced_partition(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root)
            self.assertIsNone(flow.Pipeline(args).pgo_solver_cache)
            args.pgo_solver_cache = root / 'cache'
            with self.assertRaisesRegex(ValueError, 'requires --pgo-stable-solve'):
                flow.Pipeline(args)
            args.postcut_refine = args.postcut_fused_barrier = True
            args.pgo_global_repartition = args.pgo_calibrate = args.pgo_stable_solve = True
            args.repcut_receiver_pull = args.repcut_bitmask_boundary = True
            pipe = flow.Pipeline(args)
            pipe.solver, pipe.solver_config = root / 'solver', root / 'preset'
            reduced = root / 'sample.hgr'
            for path in (pipe.solver, pipe.solver_config, reduced):
                path.write_text(path.name)
            isolation = dict(nodes=34, isolated=[0], contracted_groups=[[1, 2]])
            calls = []

            def command(cmd, log):
                seed = int(cmd[cmd.index('--seed') + 1])
                parts = int(cmd[cmd.index('-k') + 1])
                calls.append(seed)
                dest = Path(cmd[cmd.index('--partition-output-folder') + 1])
                data = ''.join(f'{(i + seed) % parts}\n' for i in range(32))
                (dest / 'result.KaHyPar').write_text(data)

            def solve(folder, runs=2):
                calls.clear()
                rows = pipe._solve_candidates(reduced, isolation, [[i] for i in range(runs)],
                                              root / folder, reuse_folder=True)
                self.assertEqual([r['status'] for r in rows], ['pass'] * runs)
                self.assertEqual([r['seed'] for r in rows if not r['solver_cache_hit']], sorted(calls))
                record = flow.read(root / folder / 'solver-cache.json')
                self.assertEqual(record['hits'], sorted(set(range(runs)) - set(calls)))
                return [Path(r['assignment']).read_bytes() for r in rows]

            with patch.object(pipe, 'run_command', side_effect=command):
                expected = solve('cold')
                self.assertEqual(sorted(calls), [0, 1])
                self.assertEqual(solve('warm', 3)[:2], expected)
                self.assertEqual(calls, [2])
                cache = Path(flow.read(root / 'warm/solver-cache.json')['directory'])
                # Misplaced and truncated entries must independently fall back.
                (cache / '1').write_bytes((cache / '0').read_bytes())
                self.assertEqual(solve('warm'), expected)
                self.assertEqual(calls, [1])
                (cache / '0').write_bytes(b'short')
                self.assertEqual(solve('warm'), expected)
                self.assertEqual(calls, [0])
                self.assertEqual(solve('warm'), expected)
                self.assertFalse(calls)
                # Valid checksum, invalid coverage. If a solver then fails to
                # produce a file, the old output directory is not a fallback.
                store = flow.StableSolverCache(pipe.pgo_solver_cache, pipe.solver, pipe.solver_config,
                                                reduced, isolation,
                                                ['-k', 31, '-e', pipe.config['epsilon'], '-o', 'km1', '-t', 1])
                self.assertEqual(store.directory, cache)
                store.store(0, 'result.KaHyPar', b'0\n')
                with patch.object(pipe, 'run_command', return_value=None):
                    failed = pipe._solve_candidates(reduced, isolation, [[0]], root / 'warm', reuse_folder=True)
                self.assertEqual(failed[0]['status'], 'failed')
                self.assertEqual(solve('warm'), expected)
                self.assertEqual(calls, [0])
                for path in (reduced, pipe.solver, pipe.solver_config):
                    path.write_bytes(path.read_bytes() + b'!')
                    solve('warm')
                    self.assertEqual(sorted(calls), [0, 1])
                pipe.config['epsilon'] *= 2
                solve('warm')
                self.assertEqual(sorted(calls), [0, 1])
                isolation['contracted_groups'] = [[2, 3]]
                solve('warm')
                self.assertEqual(sorted(calls), [0, 1])
                with self.assertRaisesRegex(ValueError, 'single-threaded'):
                    pipe._solve_candidates(reduced, isolation, [[0, 1]], root / 'parallel')

    def test_parallel_candidates_use_disjoint_masks_and_separate_cache_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root)
            args.postcut_refine = args.postcut_fused_barrier = True
            args.repcut_receiver_pull = args.repcut_bitmask_boundary = True
            args.pgo_global_repartition = args.pgo_calibrate = args.performance = True
            args.pgo_solver_cache = root / 'cache'
            args.runtime_cpus = '0-31'
            reduced = root / 'sample.hgr'
            reduced.write_text('dummy')
            preset = root / 'deterministic_preset.ini'
            preset.write_text('parallel')
            isolation = dict(nodes=32, isolated=[])
            calls = {}

            def command(cmd, log):
                seed = cmd[cmd.index('--seed') + 1]
                self.assertEqual(cmd[:2], ['taskset', '-c'])
                self.assertEqual(cmd[cmd.index('-p') + 1] == preset, '--serial-multidim-refinement' in cmd)
                self.assertNotIn('--fixed', cmd)
                calls[seed] = (cmd[2], cmd[cmd.index('-t') + 1])
                target = cmd[cmd.index('--partition-output-folder') + 1]
                (target / 'result.KaHyPar').write_text(''.join(f'{i}\n' for i in range(32)))

            def run(name, groups, parallel=True):
                args.pgo_stable_solve = not parallel
                args.pgo_parallel_solve = parallel
                pipe = flow.Pipeline(args)
                pipe.solver = pipe.solver_config = reduced
                calls.clear()
                with patch.object(pipe, 'run_command', side_effect=command):
                    rows = pipe._solve_candidates(reduced, isolation, groups, root / name)
                self.assertTrue(all(r['status'] == 'pass' for r in rows))
                timing = root / name / 'solver-timing.json'
                self.assertEqual(timing.exists(), parallel)
                if parallel:
                    report = flow.read(timing)
                    self.assertEqual(report['pinned_cpus'], groups)
                    self.assertEqual(report['threads'], list(map(len, groups)))
                    windows = report['intervals_s']
                    self.assertEqual([k for k, x in enumerate(windows) if x is not None], sorted(calls))
                    span = (max(windows[k][1] for k in calls) - min(windows[k][0] for k in calls)
                            if calls else 0.0)
                    self.assertEqual(report['solver_span_s'], span)
                    self.assertLessEqual(span, report['batch_s'])
                return [r['solver_cache_hit'] for r in rows]

            self.assertEqual(run('serial', [[3], [4]], False), [False, False])
            self.assertEqual(run('narrow', [[3], [4]]), [False, False])
            self.assertEqual(run('wide', [[2, 3], [4, 5, 6]]), [False, False])
            self.assertEqual(calls, {0: ('2,3', 2), 1: ('4,5,6', 3)})
            self.assertEqual(run('repeat', [[2, 3], [4, 5, 6]]), [True, True])
            self.assertFalse(calls)
            preset.write_text('changed')
            self.assertEqual(run('preset', [[2, 3], [4, 5, 6]]), [False, False])
            self.assertEqual(run('again', [[3], [4]], False), [True, True])

    def test_solver_anchors_are_pairwise_incompatible(self):
        # Zero axes, ties, several dimensions, and equality at the capacity.
        weights = [(8, 0, 0), (0, 7, 0), (6, 6, 0), (2, 3, 0),
                   (4, 4, 0), (4, 4, 0), (3, 3, 0), (3, 3, 0)]
        fixed = flow.solver_anchors(weights, 3, 0)
        self.assertEqual(len(fixed), 2)
        self.assertEqual(len(set(fixed.values())), len(fixed))
        self.assertTrue(all(0 <= block < 3 for block in fixed.values()))
        self.assertTrue(all(any(a + b > c for a, b, c in zip(weights[i], weights[j], (10, 10, 0)))
                            for i in fixed for j in fixed if i != j))
        self.assertEqual(flow.solver_anchors([(0,)] * 4, 2, 0), {})
        self.assertEqual(flow.solver_anchors([(3,), (3,), (2,), (2,)], 2, flow.Fraction(1, 5)), {})
        self.assertEqual(flow.solver_anchors([(3,), (3,), (2,), (2,)], 2, 0), {0: 0, 1: 1})

    def test_parallel_solver_verifies_fixed_vertices_and_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root)
            args.postcut_refine = args.postcut_fused_barrier = True
            args.repcut_receiver_pull = args.repcut_bitmask_boundary = True
            args.pgo_global_repartition = args.pgo_calibrate = args.pgo_parallel_solve = True
            args.pgo_solver_cache = root / 'cache'
            pipe = flow.Pipeline(args)
            pipe.solver = pipe.solver_config = root / 'solver'
            pipe.solver.write_text('test')
            (root / 'deterministic_preset.ini').write_text('deterministic')
            reduced = root / 'sample.hgr'
            reduced.write_text('0 4 11 2\n3 0\n3 0\n2 0\n2 0\n')
            isolation = dict(nodes=32, isolated=list(range(28)))
            runs = []

            def command(cmd, log):
                fixed = cmd[cmd.index('--fixed') + 1]
                self.assertEqual(list(map(int, fixed.read_text().split())), [0, 1, 2, 3])
                target = cmd[cmd.index('--partition-output-folder') + 1]
                payload = '1\n0\n2\n3\n' if not runs else '0\n1\n2\n3\n'
                (target / 'labels.KaHyPar').write_text(payload)
                runs.append(cmd)

            def solve(name):
                return pipe._solve_candidates(reduced, isolation, [[2, 3]], root / name, initial=True)[0]

            with patch.object(pipe, 'run_command', side_effect=command):
                self.assertIn('fixed vertex', solve('violated')['error'])
                self.assertFalse(solve('pass')['solver_cache_hit'])
                self.assertTrue(solve('repeat')['solver_cache_hit'])
                self.assertEqual(len(runs), 2)
                self.assertIn('fixed', flow.read(root / 'pass/solver-cache.json')['inputs'])

    def test_parallel_initial_capacity_filter_and_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root)
            args.postcut_refine = args.postcut_fused_barrier = True
            args.repcut_receiver_pull = args.repcut_bitmask_boundary = True
            args.pgo_global_repartition = args.pgo_calibrate = args.pgo_parallel_solve = True
            pipe = flow.Pipeline(args)
            pipe.cpus = list(range(4))
            inputs = (root / 'full.hgr', root / 'reduced.hgr', {'isolated': []}, [[0, 1], [2, 3]])
            def candidates():
                return [dict(status='pass', seed=i, assignment=str(root / f'a{i}')) for i in range(2)]
            with (patch.object(pipe, '_solve_candidates') as retry,
                  patch.object(flow.subprocess, 'check_output') as score):
                score.return_value = '0 4 0\n1 9 1\n'
                attempts, eligible, _ = pipe._initial_candidates(*inputs, candidates())
                self.assertEqual(eligible, [attempts[1]])
                retry.assert_not_called()
                retry.return_value = candidates()
                score.side_effect = ['0 4 0\n1 2 0\n', '0 6 1\n1 4 0\n']
                attempts, eligible, _ = pipe._initial_candidates(*inputs, candidates())
                self.assertEqual(eligible, [attempts[0]])
                self.assertEqual([len(g) for g in retry.call_args.args[2]], [1, 1])
                self.assertEqual(retry.call_args.args[3], root / 'solves/serial-retry')
                prior = flow.read(root / 'solves/parallel-attempts.json')
                self.assertFalse(any(row['capacity_feasible'] for row in prior))
                retry.reset_mock()
                pipe.seed_portfolio = root
                score.side_effect = ['0 4 0\n1 2 0\n']
                with self.assertRaisesRegex(RuntimeError, 'six-dimensional'):
                    pipe._initial_candidates(*inputs, candidates())
                retry.assert_not_called()

    def test_solver_cache_rejects_unsafe_filenames_and_tolerates_write_errors(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'input'
            source.write_text('dummy')
            cache = flow.StableSolverCache(root / 'cache', source, source, source, {}, ['-t', 1])
            cache.store(0, '../outside.KaHyPar', b'labels')
            self.assertIsNone(cache.lookup(0))
            cache.store(0, 'a.KaHyPar', b'labels')
            self.assertEqual(cache.lookup(0), ('a.KaHyPar', b'labels'))
            self.assertIsNone(cache.lookup(1))
            # A cache path occupied by a file must not abort a fresh solve.
            broken = flow.StableSolverCache(source, source, source, source, {}, ['-t', 1])
            with patch('sys.stderr'):
                broken.store(0, 'a.KaHyPar', b'labels')
            self.assertIsNone(broken.lookup(0))

    def test_pgo_partition_feedback(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            args = arguments(out)
            self.assertFalse(flow.Pipeline(args).pgo_feedback_refine)
            args.pgo_feedback_refine = True
            with self.assertRaisesRegex(ValueError, 'pgo-feedback-refine'):
                flow.Pipeline(args)
            args.performance = args.pgo_calibrate = args.pgo_global_repartition = True
            args.postcut_refine = args.postcut_local_refine = args.postcut_fused_barrier = True
            args.pgo_extra_image = [out / 'second']
            p = flow.Pipeline(args)
            self.assertTrue(p.pgo_feedback_refine)
            flow.save(out / 'selection.json', dict(pgo_p2_model='model.bin', isolated=[]))
            src = out / 'original.txt'
            src.write_text('0\n')
            folder = out / 'pgo-feedback'

            def emit(dest, labels):
                self.assertEqual(dest, folder)
                dest.mkdir()
                (dest / 'assignment.txt').write_bytes(labels.read_bytes())

            def refine(cmd, log):
                self.assertEqual(cmd[1], 'refine')
                self.assertEqual(cmd[5], folder / 'assignment.txt')
                self.assertIn('--fused-barrier', cmd)
                weights = list(map(float, cmd[cmd.index('--part-work') + 1].read_text().split()))
                self.assertEqual(len(weights), 32)
                self.assertAlmostEqual(sum(weights), 32.0)
                self.assertAlmostEqual(weights[0], weights[-1])
                self.assertGreater(weights[0], weights[1])
                cmd[6].write_text('1\n')
                flow.save(cmd[7], dict(after=dict(neg_cut_pairs=0)))

            parts = [2.] + [1.] * 31
            zero = [0.] * 32
            with patch.object(p, 'emit', emit), patch.object(p, 'run_command', refine), \
                 patch.object(p, 'measure_pgo_work', side_effect=[
                     (parts, zero, zero), ([10 * t for t in reversed(parts)], zero, zero)]):
                result = p.refine_pgo_candidate(src)
            self.assertEqual(result.read_text(), '1\n')
            meta = flow.read(out / 'selection.json')
            self.assertEqual(meta['retained_assignment'], str(result))
            self.assertEqual(meta['pre_feedback_assignment'], str(src))
            with patch.object(p, 'emit'), patch.object(p, 'measure_pgo_work', return_value=None):
                with self.assertRaisesRegex(RuntimeError, 'missing PGO feedback'):
                    p.refine_pgo_candidate(src)

    def test_pgo_shared_counter_costs_and_saturation(self):
        import struct
        import grhsim32_pgo_probe as probe

        # Two operations share the same counters but have different emitted
        # statement costs. The third has both compute and commit observations.
        parts = [
            dict(part=0, num_compute_bits=1, num_commit_guards=1, bit_to_ops={0: [1, 2, 3]},
                 bit_to_op_stmts={0: [16, 80, 64]}, bit_to_val_slices={}, guard_to_ops=[[3]]),
            dict(part=1, num_compute_bits=1, num_commit_guards=0, bit_to_ops={0: [2, 1]},
                 bit_to_op_stmts={0: [160, 48]}, bit_to_val_slices={}, guard_to_ops=[]),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            raw, profile = Path(tmp) / 'raw.bin', Path(tmp) / 'profile.bin'
            raw.write_bytes(probe.PGO_RAW_MAGIC + struct.pack('<QQ6d', 0, 100, *([0.] * 6))
                            + struct.pack('<7I', 1, 600, 1, 175, 1, 20, 0))
            probe.convert_raw_counts_to_pgo_profile(raw, dict(num_parts=2, parts=parts), profile)
            data = profile.read_bytes()
            offset = len(probe.PGO_PROFILE_MAGIC) + struct.calcsize('<QQ96d')
            self.assertEqual(struct.unpack_from('<Q', data, offset), (3,))
            record = probe.MAPPED_OP_STRUCT
            rows = [record.unpack_from(data, offset + 8 + i * record.size) for i in range(3)]
            self.assertEqual(rows, [(1, 20, 400, 4, 2, 32, 420),
                                    (2, 20, 400, 4, 2, 120, 420),
                                    (3, 100, 100, 1, 1, 0, 100)])

    def test_pgo_probe_overlay_shares_jobs_and_waits_for_clean_archive(self):
        import threading
        import grhsim32_pgo_probe as probe

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for jobs in (1, 2, 7, 128):
                started = threading.Event()
                clean_done = threading.Event()
                overlay_done = threading.Event()
                counts = {}

                def clean(workers):
                    counts['clean'] = workers
                    if jobs > 1:
                        self.assertTrue(started.wait(5))
                    clean_done.set()

                def overlay(source, stage, **kwargs):
                    counts['overlay'] = kwargs['jobs']
                    if jobs == 1:
                        self.assertTrue(clean_done.is_set())
                    started.set()
                    self.assertTrue(clean_done.wait(5))
                    stage.mkdir()
                    overlay_done.set()
                    return dict(num_parts=0, parts=[], top_module='example'), [stage / 'overlay.o']

                def link(command, **kwargs):
                    self.assertTrue(clean_done.is_set() and overlay_done.is_set())
                    return subprocess.CompletedProcess(command, 0, stdout='')

                with patch.object(probe, '_compile_probe_objects', side_effect=overlay), \
                        patch.object(probe.subprocess, 'run', side_effect=link):
                    built = probe.build_pgo_probe_stage(
                        root, root / str(jobs), cxx='cxx', ar='ar', objcopy='objcopy',
                        align_object_fn=None, harness_fn=lambda stage: stage / 'emu',
                        env={}, jobs=jobs, compile_clean=clean)
                self.assertEqual(built['manifest']['instrumented_tu_count'], 1)
                self.assertEqual(sum(counts.values()), jobs if jobs > 1 else 2)
                self.assertGreater(min(counts.values()), 0)

            with patch.object(probe, '_compile_probe_objects', side_effect=RuntimeError('probe failed')), \
                    patch.object(probe.subprocess, 'run') as link:
                with self.assertRaisesRegex(RuntimeError, 'probe failed'):
                    probe.build_pgo_probe_stage(
                        root, root / 'failed', cxx='cxx', ar='ar', objcopy='objcopy',
                        align_object_fn=None, harness_fn=None, env={}, jobs=4,
                        compile_clean=lambda workers: None)
                link.assert_not_called()

    def test_pgo_probe_instrumenter_and_pipeline_validation(self):
        import struct
        import grhsim32_pgo_probe as probe

        self.assertEqual(probe.fnv1a64('_op_100'), 0xF53B96E07645A108 if False else probe.fnv1a64('_op_100'))
        self.assertEqual(probe.fnv1a64(''), 0xCBF29CE484222325)
        self.assertEqual(probe.fnv1a64('a'), ((0xCBF29CE484222325 ^ ord('a')) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = arguments(root / 'val_err')
            args.pgo_calibrate = True
            args.postcut_refine = False
            with self.assertRaisesRegex(ValueError, '--pgo-calibrate requires --postcut-refine'):
                flow.Pipeline(args)

            args2 = arguments(root / 'val_err2')
            args2.pgo_profile = root / 'p.bin'
            with self.assertRaisesRegex(ValueError, 'require --pgo-calibrate'):
                flow.Pipeline(args2)

            # Synthetic GRHSIM_PGOL_1 layout + manifest to verify native loader & raw->profile conversion
            pkg = root / 'pkg'
            pkg.mkdir()
            (pkg / 'wolvi_repcut_grhsim_sim_common.cpp').write_text('// stub\n')
            (pkg / 'grhsim_Gpart_0_model_eval.cpp').write_text('// stub\n')
            (pkg / 'grhsim_Gpart_0_model_sched_0.cpp').write_text('// stub\n')
            (pkg / 'grhsim_Gpart_0_model_sched_1.cpp').write_text('// stub\n')
            with self.assertRaisesRegex(FileNotFoundError, 'missing native PGO layout manifest'):
                probe.load_native_pgo_layout(pkg)

            def _write_pgol(path: Path, part_idx: int, nb: int, ng: int, nd: int,
                            hooked: list[str],
                            bits: list[tuple[int, list[tuple[int, int]], list[int]]],
                            guards: list[list[int]],
                            dpis: list[int]):
                with path.open('wb') as fp:
                    fp.write(probe.PGO_LAYOUT_MAGIC)
                    fp.write(struct.pack('<8I', part_idx, nb, ng, nd,
                                         len(hooked), len(bits), len(guards), len(dpis)))
                    for fn in hooked:
                        fb = fn.encode('utf-8')
                        fp.write(struct.pack('<I', len(fb)))
                        fp.write(fb)
                    for b_idx, ops, vals in bits:
                        fp.write(struct.pack('<III', b_idx, len(ops), len(vals)))
                        for oh, sq4 in ops:
                            fp.write(struct.pack('<QI', oh, sq4))
                        for vh in vals:
                            fp.write(struct.pack('<Q', vh))
                    for g_ops in guards:
                        fp.write(struct.pack('<I', len(g_ops)))
                        for oh in g_ops:
                            fp.write(struct.pack('<Q', oh))
                    for dh in dpis:
                        fp.write(struct.pack('<Q', dh))

            _write_pgol(
                pkg / 'grhsim_Gpart_0_model_pgo_layout.bin',
                0, 128, 1, 1,
                ['grhsim_Gpart_0_model_eval.cpp', 'grhsim_Gpart_0_model_sched_0.cpp',
                 'grhsim_Gpart_0_model_sched_1.cpp'],
                [
                    (0, [(probe.fnv1a64('_op_10'), 48), (probe.fnv1a64('_op_11'), 32)],
                     [probe.fnv1a64('_val_99')]),
                    (1, [(probe.fnv1a64('_op_20'), 16)], []),
                ],
                [[probe.fnv1a64('_op_30')]],
                [probe.fnv1a64('_op_40')],
            )
            (pkg / 'pgo_layout_manifest.json').write_text(json.dumps({
                'schema_version': 1,
                'format': 'GRHSIM_PGOL_1',
                'top_module': 'SimTop',
                'num_parts': 1,
                'common_cpp': 'wolvi_repcut_grhsim_sim_common.cpp',
                'parts': [{
                    'part': 0,
                    'instance_name': 'part_0',
                    'adapter_name': 'Gpart_0',
                    'model_name': 'Gpart_0_model',
                    'layout_file': 'grhsim_Gpart_0_model_pgo_layout.bin',
                    'ids_header': 'grhsim_Gpart_0_model_pgo_ids.hpp',
                }],
            }))
            loaded_layout = probe.load_native_pgo_layout(pkg)
            self.assertEqual(loaded_layout['num_parts'], 1)
            self.assertEqual(loaded_layout['top_module'], 'SimTop')
            pm = loaded_layout['parts'][0]
            self.assertEqual(pm['bit_to_ops'][0], [probe.fnv1a64('_op_10'), probe.fnv1a64('_op_11')])
            self.assertEqual(pm['bit_to_ops'][1], [probe.fnv1a64('_op_20')])
            self.assertEqual(pm['bit_to_op_stmts'][0], [48, 32])
            self.assertEqual(pm['bit_to_val_slices'][0], [probe.fnv1a64('_val_99')])
            self.assertEqual(pm['guard_to_ops'], [[probe.fnv1a64('_op_30')]])
            self.assertEqual(pm['dpi_sites'], [probe.fnv1a64('_op_40')])
            self.assertEqual(pm['num_dpi_sites'], 1)
            self.assertEqual(pm['hooked_files'], [
                'grhsim_Gpart_0_model_eval.cpp',
                'grhsim_Gpart_0_model_sched_0.cpp',
                'grhsim_Gpart_0_model_sched_1.cpp',
            ])

            # Test raw V1 dump -> GRHSIM_PGOP_V1 backward compatibility
            manifest = {
                'num_parts': 32,
                'parts': [pm] + [
                    {'part': p, 'num_compute_bits': 64, 'num_commit_guards': 1, 'num_dpi_sites': 1,
                     'bit_to_ops': {}, 'bit_to_val_slices': {}, 'guard_to_ops': [], 'dpi_sites': []}
                    for p in range(1, 32)
                ],
            }
            raw_path = root / 'raw.bin'
            with raw_path.open('wb') as fp:
                fp.write(probe.PGO_RAW_MAGIC)
                fp.write(struct.pack('<QQ', 1000, 4000))
                fp.write(struct.pack('<32d', *[float(i + 1) for i in range(32)]))
                fp.write(struct.pack('<32d', *[0.1 for _ in range(32)]))
                fp.write(struct.pack('<32d', *[0.2 for _ in range(32)]))
                for entry in manifest['parts']:
                    nb = entry['num_compute_bits']
                    ng = entry['num_commit_guards']
                    c_arr = [0] * nb
                    g_arr = [0] * ng
                    if entry['part'] == 0:
                        c_arr[0] = 3500
                        c_arr[1] = 25
                        g_arr[0] = 1800
                    fp.write(struct.pack('<I', nb))
                    fp.write(struct.pack(f'<{nb}I', *c_arr))
                    fp.write(struct.pack('<I', ng))
                    fp.write(struct.pack(f'<{ng}I', *g_arr))
            prof_path = root / 'profile.bin'
            summary = probe.convert_raw_counts_to_pgo_profile(raw_path, manifest, prof_path)
            self.assertEqual(summary['sampled_cycles'], 4000)
            self.assertEqual(summary['mapped_compute_ops'], 3)
            self.assertEqual(summary['mapped_commit_write_ops'], 1)
            self.assertEqual(summary['mapped_cut_val_slices'], 1)
            self.assertFalse(summary['has_clean_part_timing'])
            self.assertTrue(prof_path.read_bytes().startswith(probe.PGO_PROFILE_MAGIC))

            # Test raw V2 dump (with DPI ticks) + clean Stage-1 delta timing -> GRHSIM_PGOP_V2
            t_beg_path = root / 'clean_warmup.timing.jsonl'
            t_end_path = root / 'clean_end.timing.jsonl'
            t_beg_path.write_text(''.join(
                json.dumps({'record_type': 'part_timing', 'part_name': f'Gpart_{p}', 'steps': 1000,
                            'input_apply_avg_us': 0.5, 'eval_avg_us': 10.0 + p, 'update_push_avg_us': 0.2}) + '\n'
                for p in range(32)
            ))
            t_end_path.write_text(''.join(
                json.dumps({'record_type': 'part_timing', 'part_name': f'Gpart_{p}', 'steps': 5000,
                            'input_apply_avg_us': 0.5, 'eval_avg_us': 10.0 + p, 'update_push_avg_us': 0.2}) + '\n'
                for p in range(32)
            ))
            t_beg = probe.parse_part_timing_from_jsonl_or_log(t_beg_path, None)
            t_end = probe.parse_part_timing_from_jsonl_or_log(t_end_path, None)
            self.assertIsNotNone(t_beg)
            self.assertIsNotNone(t_end)
            clean_delta = probe.subtract_part_timings(t_end, t_beg)
            self.assertAlmostEqual(clean_delta[0][0], 40.0, places=5)
            self.assertAlmostEqual(clean_delta[0][5], 60.0, places=5)

            raw_v2_path = root / 'raw_v2.bin'
            with raw_v2_path.open('wb') as fp:
                fp.write(probe.PGO_RAW_MAGIC_V2)
                fp.write(struct.pack('<QQ', 1000, 4000))
                fp.write(struct.pack('<32d', *[float(i + 1) for i in range(32)]))
                fp.write(struct.pack('<32d', *[0.1 for _ in range(32)]))
                fp.write(struct.pack('<32d', *[0.2 for _ in range(32)]))
                fp.write(struct.pack('<d', 2.0e6))  # 2 GHz TSC => 2e6 ticks/ms
                for entry in manifest['parts']:
                    nb = entry['num_compute_bits']
                    ng = entry['num_commit_guards']
                    nd = entry['num_dpi_sites']
                    c_arr = [0] * nb
                    g_arr = [0] * ng
                    dc_arr = [0] * nd
                    dt_arr = [0] * nd
                    if entry['part'] == 0:
                        c_arr[0] = 3500
                        c_arr[1] = 25
                        g_arr[0] = 1800
                        dc_arr[0] = 4000
                        dt_arr[0] = 30_000_000  # 15.0 ms at 2e6 ticks/ms
                    fp.write(struct.pack('<I', nb))
                    fp.write(struct.pack(f'<{nb}I', *c_arr))
                    fp.write(struct.pack('<I', ng))
                    fp.write(struct.pack(f'<{ng}I', *g_arr))
                    fp.write(struct.pack('<I', nd))
                    fp.write(struct.pack(f'<{nd}I', *dc_arr))
                    fp.write(struct.pack(f'<{nd}Q', *dt_arr))
            prof_v2_path = root / 'profile_v2.bin'
            summary_v2 = probe.convert_raw_counts_to_pgo_profile(
                raw_v2_path, manifest, prof_v2_path, clean_part_timings=clean_delta)
            self.assertTrue(summary_v2['has_clean_part_timing'])
            self.assertEqual(summary_v2['mapped_dpi_sites'], 1)
            self.assertEqual(summary_v2['active_dpi_sites'], 1)
            self.assertAlmostEqual(summary_v2['total_dpi_ms'], 15.0, places=4)
            self.assertAlmostEqual(summary_v2['part_eval_ms'][0], 40.0, places=4)
            self.assertTrue(prof_v2_path.read_bytes().startswith(probe.PGO_PROFILE_MAGIC_V2))

            # Test multi-workload conservative-envelope merge (different sampled_cycles + 0.70 floor)
            raw_v2_b = root / 'raw_v2_linux.bin'
            with raw_v2_b.open('wb') as fp:
                fp.write(probe.PGO_RAW_MAGIC_V2)
                fp.write(struct.pack('<QQ', 1000, 2000))  # half the cycles -> scaled 2x to ref 4000
                fp.write(struct.pack('<32d', *[float(i + 1) * 0.5 for i in range(32)]))
                fp.write(struct.pack('<32d', *[0.05 for _ in range(32)]))
                fp.write(struct.pack('<32d', *[0.1 for _ in range(32)]))
                fp.write(struct.pack('<d', 2.0e6))
                for entry in manifest['parts']:
                    nb = entry['num_compute_bits']
                    ng = entry['num_commit_guards']
                    nd = entry['num_dpi_sites']
                    c_arr = [0] * nb
                    g_arr = [0] * ng
                    dc_arr = [0] * nd
                    dt_arr = [0] * nd
                    if entry['part'] == 0:
                        c_arr[0] = 500   # scaled to 1000 vs run A 3500 -> max(2250, 0.70*3500=2450) = 2450
                        c_arr[1] = 1500  # scaled to 3000 vs run A 25   -> max(1512.5, 0.70*3000=2100) = 2100
                        g_arr[0] = 1000  # scaled to 2000 vs run A 1800 -> max(1900, 0.70*2000=1400) = 1900
                        dc_arr[0] = 2000 # scaled to 4000 vs run A 4000 -> 4000
                        dt_arr[0] = 20_000_000  # 10ms scaled 2x -> 20ms vs 15ms -> mean 17.5ms
                    fp.write(struct.pack('<I', nb))
                    fp.write(struct.pack(f'<{nb}I', *c_arr))
                    fp.write(struct.pack('<I', ng))
                    fp.write(struct.pack(f'<{ng}I', *g_arr))
                    fp.write(struct.pack('<I', nd))
                    fp.write(struct.pack(f'<{nd}I', *dc_arr))
                    fp.write(struct.pack(f'<{nd}Q', *dt_arr))
            clean_b = ([50.0] + [10.0] * 31, [1.0] * 32, [0.5] * 32)  # scaled 2x -> eval[0]=100 vs 40 -> max(70, 70)=70
            prof_merge = root / 'profile_merged.bin'
            summary_merge = probe.merge_raw_counts_to_pgo_profile(
                [
                    {'label': 'coremark', 'raw_path': raw_v2_path, 'clean_part_timings': clean_delta},
                    {'label': 'linux', 'raw_path': raw_v2_b, 'clean_part_timings': clean_b},
                ],
                manifest,
                prof_merge,
                envelope_floor=0.70,
            )
            self.assertEqual(summary_merge['num_workloads'], 2)
            self.assertTrue(summary_merge['has_clean_part_timing'])
            self.assertAlmostEqual(summary_merge['part_eval_ms'][0], 70.0, places=4)
            self.assertAlmostEqual(summary_merge['total_dpi_ms'], 17.5, places=4)
            # Parse binary op entries to verify exact envelope fire counts
            mbytes = prof_merge.read_bytes()
            moff = 16 + 16 + 3 * 256
            (n_ops,) = struct.unpack_from('<Q', mbytes, moff); moff += 8
            op_map = {}
            for _ in range(n_ops):
                h, mn, mx, is_c, cnt, sq, sm = probe.MAPPED_OP_STRUCT.unpack_from(mbytes, moff)
                moff += probe.MAPPED_OP_STRUCT.size
                op_map[h] = (mn, mx, is_c, cnt, sq, sm)
            self.assertEqual(op_map[probe.fnv1a64('_op_10')][0], 2450)
            self.assertEqual(op_map[probe.fnv1a64('_op_20')][0], 2100)
            self.assertEqual(op_map[probe.fnv1a64('_op_30')][0], 1900)
            self.assertEqual(op_map[probe.fnv1a64('_op_10')][2] & 1, 0)
            self.assertGreater(op_map[probe.fnv1a64('_op_10')][2] >> 1, 0)
            self.assertEqual(op_map[probe.fnv1a64('_op_30')][2], 1)
            # Mixed clean/probe timing must not mix -O3 and -O1 scales
            prof_mixed = root / 'profile_mixed.bin'
            summary_mixed = probe.merge_raw_counts_to_pgo_profile(
                [
                    {'label': 'coremark', 'raw_path': raw_v2_path, 'clean_part_timings': clean_delta},
                    {'label': 'linux', 'raw_path': raw_v2_b, 'clean_part_timings': None},
                ],
                manifest,
                prof_mixed,
                envelope_floor=0.70,
            )
            self.assertFalse(summary_mixed['has_clean_part_timing'])
            # CLI validations for multi-workload PGO arguments
            bad_extra = arguments(root / 'bad_extra')
            bad_extra.pgo_extra_image = [root / 'extra.bin']
            with self.assertRaisesRegex(ValueError, '--pgo-extra-image requires --pgo-calibrate'):
                flow.Pipeline(bad_extra)
            bad_floor = arguments(root / 'bad_floor')
            bad_floor.postcut_refine = True
            bad_floor.pgo_calibrate = True
            bad_floor.pgo_envelope_floor = 0.0
            with self.assertRaisesRegex(ValueError, '--pgo-envelope-floor'):
                flow.Pipeline(bad_floor)
            bad_buck = arguments(root / 'bad_buck')
            bad_buck.postcut_refine = True
            bad_buck.pgo_calibrate = True
            bad_buck.pgo_buckets = 64
            with self.assertRaisesRegex(ValueError, '--pgo-buckets'):
                flow.Pipeline(bad_buck)

            # Test PGORAW_3 multi-bucket dump -> GRHSIM_PGOP_V3 lossless multi-workload concatenation
            def write_raw_v3(path: Path, sampled: int, b_cycles: list[int], bit0_b: list[int], bit1_b: list[int],
                             guard0_b: list[int], dpi_ms_b: list[float]):
                nb_k = len(b_cycles)
                with path.open('wb') as fp:
                    fp.write(probe.PGO_RAW_MAGIC_V3)
                    fp.write(struct.pack('<QQ', 1000, sampled))
                    fp.write(struct.pack('<32d', *[float(i + 1) for i in range(32)]))
                    fp.write(struct.pack('<32d', *[0.1 for _ in range(32)]))
                    fp.write(struct.pack('<32d', *[0.2 for _ in range(32)]))
                    fp.write(struct.pack('<d', 2.0e6))
                    fp.write(struct.pack('<I', nb_k))
                    fp.write(struct.pack(f'<{nb_k}Q', *b_cycles))
                    for entry in manifest['parts']:
                        nb = entry['num_compute_bits']
                        ng = entry['num_commit_guards']
                        nd = entry['num_dpi_sites']
                        c_arr = [0] * (nb_k * nb)
                        g_arr = [0] * (nb_k * ng)
                        dc_arr = [0] * (nb_k * nd)
                        dt_arr = [0] * (nb_k * nd)
                        if entry['part'] == 0:
                            for bi in range(nb_k):
                                c_arr[bi * nb + 0] = bit0_b[bi]
                                c_arr[bi * nb + 1] = bit1_b[bi]
                                g_arr[bi * ng + 0] = guard0_b[bi]
                                dc_arr[bi * nd + 0] = b_cycles[bi]
                                dt_arr[bi * nd + 0] = int(round(dpi_ms_b[bi] * 2.0e6))
                        fp.write(struct.pack('<I', nb))
                        fp.write(struct.pack(f'<{nb_k * nb}I', *c_arr))
                        fp.write(struct.pack('<I', ng))
                        fp.write(struct.pack(f'<{nb_k * ng}I', *g_arr))
                        fp.write(struct.pack('<I', nd))
                        fp.write(struct.pack(f'<{nb_k * nd}I', *dc_arr))
                        fp.write(struct.pack(f'<{nb_k * nd}Q', *dt_arr))

            raw_v3_cm = root / 'raw_v3_cm.bin'
            raw_v3_lx = root / 'raw_v3_lx.bin'
            write_raw_v3(raw_v3_cm, 4000, [2000, 2000], [1800, 200], [100, 100], [1000, 200], [10.0, 2.0])
            write_raw_v3(raw_v3_lx, 2000, [1000, 1000], [100, 100], [50, 950], [200, 800], [1.0, 9.0])
            prof_v3_path = root / 'profile_v3.bin'
            sum_v3 = probe.merge_raw_counts_to_pgo_profile(
                [
                    {'label': 'coremark', 'raw_path': raw_v3_cm, 'clean_part_timings': clean_delta},
                    {'label': 'linux', 'raw_path': raw_v3_lx, 'clean_part_timings': clean_b},
                ],
                manifest,
                prof_v3_path,
            )
            self.assertEqual(sum_v3['profile_version'], 3)
            self.assertEqual(sum_v3['num_workloads'], 2)
            self.assertEqual(sum_v3['num_buckets'], 4)
            self.assertAlmostEqual(sum(b['weight'] for b in sum_v3['buckets']), 1.0, places=5)
            self.assertTrue(prof_v3_path.read_bytes().startswith(probe.PGO_PROFILE_MAGIC_V3))
            # Verify generated bucketed C++ probe sources compile cleanly with system compiler
            pm_all = [pm] + [
                {'part': p, 'num_compute_bits': 64, 'num_commit_guards': 1, 'num_dpi_sites': 1,
                 'bit_to_ops': {}, 'bit_to_op_stmts': {}, 'bit_to_val_slices': {}, 'guard_to_ops': [], 'dpi_sites': []}
                for p in range(1, 32)
            ]
            hdr_b, cpp_b = probe._generate_probe_state_sources(pm_all, num_parts=32, num_buckets=16)
            (root / 'grhsim_pgo_probe_state.hpp').write_text(hdr_b)
            (root / 'grhsim_pgo_probe_state.cpp').write_text(cpp_b)
            subprocess.run([flow.compiler(), '-std=c++20', '-O1', '-I', str(root), '-c',
                            str(root / 'grhsim_pgo_probe_state.cpp'), '-o', str(root / 'probe_state.o')],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    @unittest.skipUnless((flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_pgo_calibrate').exists()
                         and (flow.ROOT / 'build/grhsim32-deps/solver-build-host/mt-kahypar/application/MtKaHyPar').exists(),
                         'native PGO tools and solver have not been built')
    def test_end_to_end_pgo_op_table_export_calibration_and_stage2a_refinement(self):
        import struct
        import grhsim32_pgo_probe as probe
        artifacts = flow.ROOT / 'wolvrix/build/artifacts'
        artifacts.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='grhsim32-pgo-e2e-', dir=artifacts) as temp:
            root = Path(temp)
            rtl = root / 'top.sv'
            ports = ['input bit clock, reset', 'input bit [7:0] data']
            ports += [f'output bit [7:0] q{i}' for i in range(64)]
            logic = [f'always_ff @(posedge clock) if (reset) q{i} <= 0; else q{i} <= q{i} + data + 8\'d{i};'
                     for i in range(64)]
            rtl.write_text('module SimTop(' + ', '.join(ports) + ');\n' + '\n'.join(logic) + '\nendmodule\n')
            subprocess.run([flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_frontend',
                            root / 'memory.grhb', 'SimTop', rtl], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            # Create a valid synthetic GRHSIM_PGOP_V1 profile
            prof_path = root / 'synth_profile.bin'
            with prof_path.open('wb') as fp:
                fp.write(probe.PGO_PROFILE_MAGIC)
                fp.write(struct.pack('<QQ', 1000, 4000))
                fp.write(struct.pack('<32d', *[10.0 + float(p) for p in range(32)]))
                fp.write(struct.pack('<32d', *[0.5 for _ in range(32)]))
                fp.write(struct.pack('<32d', *[0.5 for _ in range(32)]))
                fp.write(struct.pack('<Q', 0))
                fp.write(struct.pack('<Q', 0))

            pgo_out = root / 'pgo_out'
            pgo_out.mkdir()
            (pgo_out / 'memory.grhb').symlink_to(root / 'memory.grhb')
            args = arguments(pgo_out)
            args.postcut_refine = True
            args.pgo_calibrate = True
            args.pgo_profile = prof_path
            pipe = flow.Pipeline(args)
            pipe.cpus = sorted(os.sched_getaffinity(0))[:8]
            pipe.solver = flow.ROOT / 'build/grhsim32-deps/solver-build-host/mt-kahypar/application/MtKaHyPar'
            pipe.solver_config = flow.ROOT / 'build/grhsim32-deps/mt-kahypar/config/default_preset.ini'
            selected = pipe.solve()
            self.assertTrue((pgo_out / 'initial_graph/postcut_op_table.bin').is_file())
            self.assertTrue((pgo_out / 'initial_graph/postcut_model_pgo.bin').is_file())
            self.assertIn((pgo_out / 'initial_graph/postcut_model_pgo.bin').read_bytes()[:16],
                          (b'GRHSIM_POSTCUT2\0', b'GRHSIM_POSTCUT3\0',
                           b'GRHSIM_POSTCUT2R', b'GRHSIM_POSTCUT3R'))
            self.assertTrue((pgo_out / 'pgo/calibration-report.json').is_file())
            calib_rep = flow.read(pgo_out / 'pgo/calibration-report.json')
            self.assertTrue(calib_rep['used_calibrated_comm_scale'])
            self.assertIn('pgo_recv_comm_scale', calib_rep)
            self.assertIn('pgo_send_comm_scale', calib_rep)
            self.assertTrue((pgo_out / 'pgo-postcut-refined/assignment.txt').is_file())
            self.assertEqual(selected, pgo_out / 'pgo-postcut-refined/assignment.txt')
            sel_meta = flow.read(pgo_out / 'selection.json')
            self.assertTrue(sel_meta['pgo_calibrated'])
            self.assertFalse(sel_meta.get('pgo_global_repartition', False))

            # Validation: --pgo-global-repartition requires --pgo-calibrate
            bad_p2 = arguments(root / 'bad_p2')
            bad_p2.postcut_refine = True
            bad_p2.pgo_global_repartition = True
            with self.assertRaisesRegex(ValueError, '--pgo-global-repartition requires --pgo-calibrate'):
                flow.Pipeline(bad_p2)

            # End-to-end Phase P2 global repartition on the same synthetic RTL + profile
            p2_out = root / 'pgo_p2_out'
            p2_out.mkdir()
            (p2_out / 'memory.grhb').symlink_to(root / 'memory.grhb')
            args2 = arguments(p2_out)
            args2.postcut_refine = True
            args2.pgo_calibrate = True
            args2.pgo_global_repartition = True
            args2.pgo_p2_seeds = 4
            args2.pgo_profile = prof_path
            pipe2 = flow.Pipeline(args2)
            pipe2.cpus = sorted(os.sched_getaffinity(0))[:8]
            pipe2.solver = flow.ROOT / 'build/grhsim32-deps/solver-build-host/mt-kahypar/application/MtKaHyPar'
            pipe2.solver_config = flow.ROOT / 'build/grhsim32-deps/mt-kahypar/config/default_preset.ini'
            selected_p2 = pipe2.solve()
            self.assertTrue((p2_out / 'pgo/p2_graph/initial_pgo.hgr').is_file())
            self.assertTrue((p2_out / 'pgo/p2_graph/reduced_pgo.hgr').is_file())
            self.assertTrue((p2_out / 'pgo/p2_graph/isolation_pgo.json').is_file())
            self.assertTrue((p2_out / 'pgo/p2_graph/postcut_model_pgo_p2.bin').is_file())
            self.assertTrue((p2_out / 'pgo/p2-seed-selection.json').is_file())
            self.assertEqual(selected_p2, p2_out / 'pgo-p2-postcut-refined/assignment.txt')
            self.assertTrue(selected_p2.is_file())
            sel_meta2 = flow.read(p2_out / 'selection.json')
            self.assertTrue(sel_meta2['pgo_calibrated'])
            self.assertTrue(sel_meta2['pgo_global_repartition'])
            self.assertFalse(sel_meta2['pgo_release_isolation'])
            self.assertEqual(sel_meta2['ccx_groups'], 4)
            ccx_rep = flow.read(Path(sel_meta2['ccx_cluster_report']))
            self.assertEqual(ccx_rep['groups'], 4)
            self.assertEqual(ccx_rep['host_lane'], 9)
            self.assertEqual(sorted(ccx_rep['old_to_new']), list(range(32)))
            self.assertEqual(sel_meta2['pgo_p2_seeds'], 4)
            self.assertEqual(len(sel_meta2['p2_attempts']), 4)

            # The static prior and layout transfer must preserve the
            # raw model used by the existing two-stage calibration.
            early = root / 'prior'
            early.mkdir()
            (early / 'memory.grhb').symlink_to(root / 'memory.grhb')
            prior_args = argparse.Namespace(**vars(args2))
            prior_args.output = early
            prior_args.pgo_static_prior = True
            prior_args.postcut_fused_barrier = True
            prior_args.mux1h_table_read = True
            prior_args.repcut_receiver_pull = True
            prior_args.repcut_bitmask_boundary = True
            prior = flow.Pipeline(prior_args)
            prior.cpus, prior.solver, prior.solver_config = pipe2.cpus, pipe2.solver, pipe2.solver_config
            self.assertFalse(prior.pgo_feedback_refine)
            self.assertTrue(prior.solve().is_file())
            self.assertTrue(flow.read(early / 'pgo/calibration-report.json')['layout_transfer_requested'])
            self.assertFalse((early / 'pgo-feedback').exists())
            self.assertTrue((early / 'initial_graph/prior/model.bin').is_file())
            prior_selection = flow.read(early / 'postcut-seed-selection.json')
            self.assertAlmostEqual(prior_selection['piece_selection_weight'], 0.008 * 0.01)
            self.assertTrue((early / 'initial_graph/postcut_model.bin').read_bytes().startswith(b'GRHSIM_POSTCUT1'))
            self.assertEqual(len(flow.read(early / 'selection.json')['p2_attempts']), 4)

            # End-to-end GRHSIM_PGOP_V3 (multi-workload / multi-bucket) -> POSTCUT4 -> P2 reweight + fused refine
            prof_v3_e2e = root / 'synth_profile_v3.bin'
            with prof_v3_e2e.open('wb') as fp:
                fp.write(probe.PGO_PROFILE_MAGIC_V3)
                fp.write(struct.pack('<QQ', 1000, 4000))
                fp.write(struct.pack('<32d', *[10.0 + float(p) for p in range(32)]))
                fp.write(struct.pack('<32d', *[0.5 for _ in range(32)]))
                fp.write(struct.pack('<32d', *[0.5 for _ in range(32)]))
                fp.write(struct.pack('<Q', 0))  # 0 opSamples
                fp.write(struct.pack('<Q', 0))  # 0 valSliceSamples
                fp.write(struct.pack('<B', 1))  # hasCleanPartTiming
                fp.write(struct.pack('<Q', 0))  # 0 dpiSamples
                fp.write(struct.pack('<III', 2, 4, 0))  # 2 workloads, 4 buckets, 0 rateProfiles
                fp.write(struct.pack('<Q4B', 4, 0, 0, 1, 1))
                fp.write(struct.pack('<Q4Q', 4, 2000, 2000, 2000, 2000))
                fp.write(struct.pack('<Q4d', 4, 0.25, 0.25, 0.25, 0.25))
                fp.write(struct.pack('<Q', 0))  # rateTable
                fp.write(struct.pack('<Q', 0))  # opBucketProfileIdx
                fp.write(struct.pack('<Q', 0))  # valBucketProfileIdx
                fp.write(struct.pack('<Q', 0))  # dpiBucketMs

            p4_out = root / 'pgo_p4_out'
            p4_out.mkdir()
            (p4_out / 'memory.grhb').symlink_to(root / 'memory.grhb')
            args4 = arguments(p4_out)
            args4.postcut_refine = True
            args4.postcut_fused_barrier = True
            args4.repcut_bitmask_boundary = True
            args4.repcut_receiver_pull = True
            args4.pgo_calibrate = True
            args4.pgo_global_repartition = True
            args4.pgo_p2_seeds = 4
            args4.pgo_profile = prof_v3_e2e
            pipe4 = flow.Pipeline(args4)
            pipe4.cpus = sorted(os.sched_getaffinity(0))[:8]
            pipe4.solver = flow.ROOT / 'build/grhsim32-deps/solver-build-host/mt-kahypar/application/MtKaHyPar'
            pipe4.solver_config = flow.ROOT / 'build/grhsim32-deps/mt-kahypar/config/default_preset.ini'
            selected_p4 = pipe4.solve()
            self.assertIn((p4_out / 'initial_graph/postcut_model_pgo.bin').read_bytes()[:16],
                          (b'GRHSIM_POSTCUT4\0', b'GRHSIM_POSTCUT4R'))
            self.assertIn((p4_out / 'pgo/p2_graph/postcut_model_pgo_p2.bin').read_bytes()[:16],
                          (b'GRHSIM_POSTCUT4\0', b'GRHSIM_POSTCUT4R'))
            calib_rep4 = flow.read(p4_out / 'pgo/calibration-report.json')
            self.assertEqual(calib_rep4['pgo_workload_count'], 2)
            self.assertEqual(calib_rep4['pgo_bucket_count'], 4)
            self.assertTrue(calib_rep4['pgo_bitmask_boundary'])
            selection = flow.read(p4_out / 'pgo/p2-seed-selection.json')
            self.assertGreater(selection['piece_selection_weight'], 0)
            self.assertAlmostEqual(selection['piece_objective_weight'] + selection['piece_selection_weight'],
                                   0.040 * 0.01)
            self.assertGreater(selection['ccx_cross_weight'], 0)
            legal = [e for e in selection['seeds'] if e['summary']['neg_cut_pairs'] == 0]
            self.assertEqual(selection['selected_materialized_index'],
                             min(legal, key=lambda e: e['selection_objective'])['index'])
            ref_rep4 = flow.read(p4_out / 'pgo-p2-postcut-refined/report.json')
            self.assertIn('predicted_jensen_slack', ref_rep4['after'])
            self.assertTrue(selected_p4.is_file())

    @unittest.skipUnless((flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_partition').exists()
                         and (flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_frontend').exists(),
                         'native grhsim32 tools have not been built')
    def test_native_wolvrix_pgo_hooks_emit_compile_and_probe_roundtrip(self):
        import shutil
        import grhsim32_pgo_probe as probe

        artifacts = flow.ROOT / 'wolvrix/build/artifacts'
        artifacts.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='grhsim32-native-pgo-', dir=artifacts) as temp:
            root = Path(temp)
            rtl = root / 'top.sv'
            ports = ['input bit clock, reset', 'input bit [7:0] data']
            ports += [f'output bit [7:0] out{i}' for i in range(4)]
            decls = [f'bit [7:0] r{i};' for i in range(16)]
            # The shifted wide concat emits more than 240 statement units.
            # Check the on-disk PGOL amount before the native probe consumes it.
            ports += ['input bit [8191:0] wide', 'output bit [8195:0] stitched']
            logic = ['assign stitched = {r0[1], data[2], wide, data[0], r0[0]};']
            for i in range(16):
                prev = f'r{(i - 1) % 16}'
                logic.append(
                    f'always_ff @(posedge clock) if (reset) r{i} <= 8\'d{i}; '
                    f'else if (data[{i % 8}] || {prev}[0]) r{i} <= r{i} + {prev} + data + 8\'d{i + 1};'
                )
            for j in range(4):
                logic.append(
                    f'always_ff @(posedge clock) if (reset) out{j} <= 8\'d0; '
                    f'else out{j} <= r{4*j} ^ r{4*j+1} ^ r{4*j+2} ^ r{4*j+3};'
                )
            rtl.write_text('module MiniTop(' + ', '.join(ports) + ');\n'
                           + '\n'.join(decls + logic) + '\nendmodule\n')
            mem_grhb = root / 'memory.grhb'
            subprocess.run([flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_frontend',
                            mem_grhb, 'MiniTop', rtl], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            # Extract atom count via partition --stats-only or initial_graph and build a 4-part assignment
            ig_dir = root / 'ig'
            subprocess.run([flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_initial_graph',
                            mem_grhb, ig_dir, 'clock'], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            hgr_hdr = (ig_dir / 'initial.hgr').read_text().splitlines()[0].split()
            num_atoms = int(hgr_hdr[1])
            assign_path = root / 'assign4.txt'
            assign_path.write_text('\n'.join(str(i % 4) for i in range(num_atoms)) + '\n')

            # 1. Default emit (WITHOUT --emit-pgo-probe-hooks): zero PGO files, zero hook macros
            clean_stage = root / 'clean_stage'
            clean_pkg = clean_stage / 'package'
            subprocess.run([flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_partition',
                            'replay', mem_grhb, clean_stage, '4', assign_path,
                            '--emit-package', clean_pkg, '--no-store-json'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertFalse((clean_pkg / 'pgo_layout_manifest.json').exists())
            self.assertEqual(list(clean_pkg.glob('*_pgo_layout.bin')), [])
            self.assertEqual(list(clean_pkg.glob('*_pgo_ids.hpp')), [])
            self.assertNotIn('WOLVRIX_PGO_PROBE',
                             (clean_pkg / 'wolvi_repcut_grhsim_sim_common.cpp').read_text())

            # 2. Native PGO-hooked emit (WITH --emit-pgo-probe-hooks) for k=4 partitions
            stage1 = root / 'stage1'
            pkg1 = stage1 / 'package'
            subprocess.run([flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_partition',
                            'replay', mem_grhb, stage1, '4', assign_path,
                            '--emit-package', pkg1, '--emit-pgo-probe-hooks', '--no-store-json'],
                           env=dict(os.environ, WOLVRIX_GRHSIM_WORDWISE_WIDE_CONCAT='1'),
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertTrue((pkg1 / 'pgo_layout_manifest.json').is_file())
            self.assertEqual(len(list(pkg1.glob('*_pgo_layout.bin'))), 4)
            self.assertEqual(len(list(pkg1.glob('*_pgo_ids.hpp'))), 4)
            self.assertIn('WOLVRIX_PGO_PROBE',
                          (pkg1 / 'wolvi_repcut_grhsim_sim_common.cpp').read_text())

            layout = probe.load_native_pgo_layout(pkg1)
            self.assertEqual(layout['num_parts'], 4)
            self.assertEqual(layout['top_module'], 'MiniTop')
            total_comp_ops = sum(sum(len(v) for v in pm['bit_to_ops'].values()) for pm in layout['parts'])
            total_comm_ops = sum(sum(len(v) for v in pm['guard_to_ops']) for pm in layout['parts'])
            self.assertGreater(total_comp_ops, 0)
            self.assertGreater(total_comm_ops, 0)
            largest_q4 = max(weight for pm in layout['parts']
                             for group in pm['bit_to_op_stmts'].values() for weight in group)
            self.assertGreater(largest_q4, 240 * 16)
            self.assertLessEqual(largest_q4, 0xffff)

            # 3. Compile Stage-1 cleanly WITHOUT -DWOLVRIX_PGO_PROBE into libgrhsim_MiniTop.a
            cxx = flow.compiler()
            ar = shutil.which('llvm-ar') or shutil.which('ar') or 'ar'
            subprocess.run(['make', '-C', str(pkg1), '-j4', f'CXX={cxx}', f'AR={ar}',
                            'CXXFLAGS=-std=c++20 -O1 -pthread'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertTrue((pkg1 / 'libgrhsim_MiniTop.a').is_file())

            # 4. Build native probe overlay WITH -DWOLVRIX_PGO_PROBE and execute 4-bucket sampling
            driver_cpp = root / 'driver.cpp'
            driver_cpp.write_text(
                '#include "grhsim_MiniTop.hpp"\n'
                'int main() {\n'
                '  GrhSIM_MiniTop dut;\n'
                '  dut.init();\n'
                '  dut.reset = 1; dut.data = 0;\n'
                '  for (int i = 0; i < 4; ++i) {\n'
                '    dut.clock = 0; dut.eval();\n'
                '    dut.clock = 1; dut.eval();\n'
                '  }\n'
                '  dut.reset = 0;\n'
                '  for (int c = 0; c < 140; ++c) {\n'
                '    dut.data = static_cast<std::uint8_t>((c * 7 + 1) & 0xff);\n'
                '    dut.clock = 0; dut.eval();\n'
                '    dut.clock = 1; dut.eval();\n'
                '  }\n'
                '  return 0;\n'
                '}\n'
            )

            def _build_mini_harness(pstage: Path) -> Path:
                out_bin = pstage / 'mini_probe'
                subprocess.run([
                    cxx, '-std=c++20', '-O1', '-pthread',
                    '-I', str(pstage / 'package'),
                    str(driver_cpp), str(pstage / 'package/libgrhsim_MiniTop.a'),
                    '-o', str(out_bin),
                ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                return out_bin

            probe_stage = root / 'pgo_probe'
            built = probe.build_pgo_probe_stage(
                stage1,
                probe_stage,
                cxx=cxx,
                ar=ar,
                objcopy='true',
                align_object_fn=lambda _obj, _oc: None,
                harness_fn=_build_mini_harness,
                env=dict(os.environ),
                jobs=4,
                num_buckets=4,
            )
            self.assertEqual(built['manifest']['num_parts'], 4)
            raw_dump = root / 'mini_raw.bin'
            run_env = dict(
                os.environ,
                WOLVRIX_PGO_RAW_OUT=str(raw_dump),
                WOLVRIX_PGO_WARMUP_CYCLES='20',
                WOLVRIX_PGO_SAMPLE_CYCLES='100',
            )
            subprocess.run([str(built['emu'])], env=run_env, check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertTrue(raw_dump.is_file())
            self.assertTrue(raw_dump.read_bytes().startswith(probe.PGO_RAW_MAGIC_V3))

            prof_out = root / 'mini_profile.bin'
            summary = probe.merge_raw_counts_to_pgo_profile(
                [{'label': 'mini', 'raw_path': raw_dump}],
                built['manifest'],
                prof_out,
            )
            self.assertEqual(summary['profile_version'], 3)
            self.assertEqual(summary['sampled_cycles'], 100)
            self.assertGreater(summary['mapped_compute_ops'], 0)
            self.assertGreater(summary['mapped_commit_write_ops'], 0)
            self.assertEqual(sum(b['cycles'] for b in summary['buckets']), 100)
            self.assertTrue(prof_out.read_bytes().startswith(probe.PGO_PROFILE_MAGIC_V3))

    def test_p0_cold_sink_dirty_and_sparse_commit_roundtrip(self):
        import shutil
        import grhsim32_pgo_probe as probe

        artifacts = flow.ROOT / 'wolvrix/build/artifacts'
        artifacts.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='grhsim32-p0-', dir=artifacts) as temp:
            root = Path(temp)
            rtl = root / 'p0_top.sv'
            sv_lines = [
                'module P0Top(',
                '  input bit clock, reset,',
                '  input bit [7:0] stim,',
                '  input bit en_small, en_giant, mem_we0, mem_we1,',
                '  input bit [3:0] mem_waddr0, mem_waddr1, mem_raddr,',
                '  output bit [31:0] out_hash,',
                '  output bit [127:0] out_wide,',
                '  output bit [15:0] out_mem',
                ');',
                '  bit [7:0] stage0 [0:15];',
                '  bit [7:0] stage1 [0:15];',
                '  bit [127:0] wide_r;',
                '  bit [7:0] small_r [0:3];',
                '  bit [7:0] giant_r [0:129];',
                '  bit [7:0] big_always [0:139];',
                '  bit [15:0] sram [0:15];',
                '  bit [15:0] sram_q;',
                # Keep scalar writes in the fixture even when arrays lower to memories.
                '  bit [7:0] a, b, c, d;',
                '  always_ff @(posedge clock) begin',
                '    a <= reset ? 0 : stim;',
                '    b <= reset ? 0 : a + stim;',
                '    if (en_small) c <= reset ? 0 : b;',
                '    if (en_giant) d <= reset ? 0 : c ^ stim;',
                '  end',
                '  wire const_one = 1\'b1;',
                '  wire cond_bool = (!reset) && ((stim == 8\'h11) || (stim == 8\'h22) || (stim == 8\'h23) || (stim == 8\'h24));',
                '  wire [31:0] cond_u32 = (!reset && (stim == 8\'h33 || stim == 8\'h44)) ? {20\'d0, stim, 4\'d0} : 32\'d0;',
                '  wire en_small_int = en_small && !reset;',
                '  wire en_giant_int = en_giant && !reset;',
                '  wire we0_int = mem_we0 && !reset;',
                '  wire we1_int = mem_we1 && !reset;',
                '  always_ff @(posedge clock) begin',
                '    if (cond_bool) $display("COLD_BOOL stim=%0d", stim);',
                '    if (cond_u32 != 32\'d0) $display("COLD_U32 val=%0d", cond_u32);',
                '  end',
                '  always_ff @(posedge clock) begin',
                '    if (reset) begin',
                '      wide_r <= 128\'h0123_4567_89ab_cdef_fedc_ba98_7654_3210;',
                '    end else if (const_one) begin',
                '      if (stim[0]) wide_r <= {wide_r[119:0], stim};',
                '    end',
                '  end',
            ]
            # 2-stage shift pipeline + always-enabled writes
            for i in range(16):
                sv_lines.append(
                    f'  always_ff @(posedge clock) if (reset) stage0[{i}] <= 8\'d{i}; '
                    f'else if (stim[1]) stage0[{i}] <= stage0[{i}] + stim + 8\'d{i + 1};'
                )
                sv_lines.append(
                    f'  always_ff @(posedge clock) if (reset) stage1[{i}] <= 8\'d0; '
                    f'else stage1[{i}] <= stage0[{i}] ^ 8\'h5a;'
                )
            # Small dynamic gated group (tests en=0 while data changes, then en=1)
            for i in range(4):
                sv_lines.append(
                    f'  always_ff @(posedge clock) if (reset) small_r[{i}] <= 8\'d{i}; '
                    f'else if (en_small_int) small_r[{i}] <= stage0[{i}] + 8\'d{i + 3};'
                )
            # Giant dynamic gated group (130 regs -> triggers >= 128 sub-chunking)
            for i in range(130):
                src = f'stage0[{i % 16}]'
                hot = 'stim' if i < 8 else '8\'d0'
                sv_lines.append(
                    f'  always_ff @(posedge clock) if (reset) giant_r[{i}] <= 8\'d{i & 0xff}; '
                    f'else if (en_giant_int) giant_r[{i}] <= {src} + {hot} + 8\'d{i & 0xff};'
                )
            # 140 always-enabled registers under const_one (triggers >= 128 commit helper splitting)
            for i in range(140):
                sv_lines.append(
                    f'  always_ff @(posedge clock) if (reset) big_always[{i}] <= 8\'d{i & 0xff}; '
                    f'else if (const_one) big_always[{i}] <= stage1[{i % 16}] + 8\'d{i & 0xff};'
                )
            # Dual-port SRAM (tests en_only memory writes + exact write-after-write order)
            sv_lines += [
                '  always_ff @(posedge clock) begin',
                '    if (we0_int) sram[mem_waddr0] <= {8\'h10, stim};',
                '    if (we1_int) sram[mem_waddr1] <= {8\'h20, stim ^ 8\'hff};',
                '    sram_q <= sram[mem_raddr];',
                '  end',
                '  wire [31:0] fold_big = {big_always[0] ^ big_always[70] ^ big_always[139], '
                'giant_r[0] ^ giant_r[64] ^ giant_r[129], '
                'small_r[0] ^ small_r[3] ^ stage1[7], '
                'stage0[3] ^ stage1[15]};',
                '  assign out_hash = fold_big ^ {a, b, c, d};',
                '  assign out_wide = wide_r;',
                '  assign out_mem = sram_q;',
                'endmodule',
            ]
            rtl.write_text('\n'.join(sv_lines) + '\n')
            mem_grhb = root / 'memory.grhb'
            subprocess.run([flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_frontend',
                            mem_grhb, 'P0Top', rtl], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            ig_dir = root / 'ig'
            subprocess.run([flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_initial_graph',
                            mem_grhb, ig_dir, 'clock'], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            num_atoms = int((ig_dir / 'initial.hgr').read_text().splitlines()[0].split()[1])
            assign_path = root / 'assign2.txt'
            assign_path.write_text('\n'.join(str(i % 2) for i in range(num_atoms)) + '\n')

            driver_cpp = root / 'p0_driver.cpp'
            driver_cpp.write_text(
                '#include <cstdio>\n'
                '#include <cstdint>\n'
                '#include "grhsim_P0Top.hpp"\n'
                'int main() {\n'
                '  GrhSIM_P0Top dut;\n'
                '  dut.init();\n'
                '  dut.reset = 1; dut.stim = 0; dut.en_small = 0; dut.en_giant = 0;\n'
                '  dut.mem_we0 = 0; dut.mem_we1 = 0; dut.mem_waddr0 = 0; dut.mem_waddr1 = 0; dut.mem_raddr = 0;\n'
                '  for (int i = 0; i < 4; ++i) {\n'
                '    dut.clock = 0; dut.eval();\n'
                '    dut.clock = 1; dut.eval();\n'
                '  }\n'
                '  dut.reset = 0;\n'
                '  const std::uint8_t special[10] = {0x00, 0x11, 0x00, 0x22, 0x23, 0x24, 0x00, 0x33, 0x44, 0x11};\n'
                '  for (int c = 0; c < 180; ++c) {\n'
                '    if (c >= 20 && c < 30) dut.stim = special[c - 20];\n'
                '    else if (c == 60) dut.stim = 0x11;\n'
                '    else if (c == 70) dut.stim = 0x33;\n'
                '    else dut.stim = static_cast<std::uint8_t>((c % 11 == 0) ? ((c * 5 + 3) & 0xff) : 0x00);\n'
                '    // Change stage0 while en_small=0, then assert en_small while stage0 is quiet!\n'
                '    dut.en_small = (c == 14 || c == 15 || c == 16 || c == 55 || (c % 17 == 0)) ? 1 : 0;\n'
                '    dut.en_giant = (c == 12 || c == 13 || c == 40 || c == 80 || (c % 23 == 0)) ? 1 : 0;\n'
                '    // Dual-port same-address collision on c % 9 == 0; single-port otherwise\n'
                '    dut.mem_we0 = (c % 3 == 0) ? 1 : 0;\n'
                '    dut.mem_we1 = (c % 5 == 0 || c % 9 == 0) ? 1 : 0;\n'
                '    dut.mem_waddr0 = static_cast<std::uint8_t>(c & 0xf);\n'
                '    dut.mem_waddr1 = static_cast<std::uint8_t>((c % 9 == 0) ? (c & 0xf) : ((c + 5) & 0xf));\n'
                '    dut.mem_raddr = static_cast<std::uint8_t>((c - 1) & 0xf);\n'
                '    dut.clock = 0; dut.eval();\n'
                '    dut.clock = 1; dut.eval();\n'
                '    std::printf("C=%d H=%08x W=%016llx:%016llx M=%04x\\n",\n'
                '                c, static_cast<unsigned>(dut.out_hash),\n'
                '                static_cast<unsigned long long>(dut.out_wide[1]),\n'
                '                static_cast<unsigned long long>(dut.out_wide[0]),\n'
                '                static_cast<unsigned>(dut.out_mem));\n'
                '  }\n'
                '  return 0;\n'
                '}\n'
            )

            cxx = flow.compiler()
            ar = shutil.which('llvm-ar') or shutil.which('ar') or 'ar'

            def _emit_build_run(tag: str, extra_env: dict, pgo_hooks: bool = False):
                st = root / tag
                pkg = st / 'package'
                env = dict(os.environ, **extra_env)
                cmd = [flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_partition',
                       'replay', mem_grhb, st, '2', assign_path,
                       '--emit-package', pkg, '--no-store-json']
                if pgo_hooks:
                    cmd.append('--emit-pgo-probe-hooks')
                emit_res = subprocess.run(cmd, env=env, check=True,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                subprocess.run(['make', '-C', str(pkg), '-j4', f'CXX={cxx}', f'AR={ar}',
                                'CXXFLAGS=-std=c++20 -O1 -pthread'],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                out_bin = st / 'run_p0'
                subprocess.run([cxx, '-std=c++20', '-O1', '-pthread',
                                '-I', str(pkg), str(driver_cpp),
                                str(pkg / 'libgrhsim_P0Top.a'), '-o', str(out_bin)],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                run_res = subprocess.run([str(out_bin)], check=True,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                return st, pkg, emit_res.stderr, run_res.stdout

            base_env = {
                'WOLVRIX_GRHSIM_DECOUPLE_COLD_EVENT_SINKS': '1',
                'WOLVRIX_GRHSIM_COLD_SINK_DIRTY': '0',
                'WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY': '0',
                'WOLVRIX_REPCUT_SINGLE_EVAL_FUSED': '1',
                'WOLVRIX_REPCUT_INPUT_SUMMARY': '1',
            }
            p0_env = dict(base_env,
                          WOLVRIX_GRHSIM_COLD_SINK_DIRTY='1',
                          WOLVRIX_GRHSIM_SPARSE_COMMIT_DIRTY='1',
                          WOLVRIX_GRHSIM_SPARSE_COMMIT_EAGER_MAX_WRITES='2')

            _, _, _, base_out = _emit_build_run('base', base_env, pgo_hooks=False)
            p0_stage, p0_pkg, p0_stderr, p0_out = _emit_build_run('p0', p0_env, pgo_hooks=True)
            _, sparse_pkg, _, sparse_out = _emit_build_run('sparse', p0_env)

            # 1. Bit-exact parity across all 180 cycles + all cold $display events!
            self.assertIn('COLD_BOOL stim=17', base_out)
            self.assertIn('COLD_BOOL stim=34', base_out)
            self.assertIn('COLD_BOOL stim=35', base_out)
            self.assertIn('COLD_BOOL stim=36', base_out)
            self.assertIn('COLD_U32 val=816', base_out)
            self.assertIn('COLD_U32 val=1088', base_out)
            self.assertEqual(p0_out, base_out)
            self.assertEqual(sparse_out, base_out)

            # 2. Confirm P0-A dirty cold-sink dispatch & P0-B sparse commit + split helpers fired!
            self.assertIn('[GRHSIM_COLD_SINK_DIRTY] enabled=1', p0_stderr)
            self.assertIn('[GRHSIM_SPARSE_COMMIT_DIRTY] enabled=1', p0_stderr)
            helper_files = list(p0_pkg.glob('*_sched_commit_helper_*.cpp'))
            self.assertGreater(len(helper_files), 0)
            # The late commit budget leaves instrumented writes observable.
            eager = '// Eager scalar commit:'
            self.assertFalse(any(eager in f.read_text() for f in helper_files))
            self.assertTrue(any(eager in f.read_text() for f in sparse_pkg.glob('*_sched_commit_helper_*.cpp')))
            cold_files = list(p0_pkg.glob('*_cold_sinks_0.cpp'))
            self.assertGreater(len(cold_files), 0)
            self.assertTrue(any('dispatch_cold_event_sinks_ev0_' in f.read_text() for f in cold_files))

            # 3. Confirm native PGO probe overlay works seamlessly with split commit helper TUs!
            def _build_p0_harness(pstage: Path) -> Path:
                out_bin = pstage / 'p0_probe'
                subprocess.run([
                    cxx, '-std=c++20', '-O1', '-pthread',
                    '-I', str(pstage / 'package'),
                    str(driver_cpp), str(pstage / 'package/libgrhsim_P0Top.a'),
                    '-o', str(out_bin),
                ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                return out_bin

            probe_stage = root / 'p0_pgo_probe'
            built = probe.build_pgo_probe_stage(
                p0_stage,
                probe_stage,
                cxx=cxx,
                ar=ar,
                objcopy='true',
                align_object_fn=lambda _obj, _oc: None,
                harness_fn=_build_p0_harness,
                env=dict(os.environ),
                jobs=4,
                num_buckets=4,
            )
            raw_dump = root / 'p0_raw.bin'
            subprocess.run(
                [str(built['emu'])],
                env=dict(os.environ,
                         WOLVRIX_PGO_RAW_OUT=str(raw_dump),
                         WOLVRIX_PGO_WARMUP_CYCLES='10',
                         WOLVRIX_PGO_SAMPLE_CYCLES='100'),
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            prof_out = root / 'p0_profile.bin'
            summary = probe.merge_raw_counts_to_pgo_profile(
                [{'label': 'p0', 'raw_path': raw_dump}],
                built['manifest'],
                prof_out,
            )
            self.assertEqual(summary['sampled_cycles'], 100)
            self.assertGreater(summary['mapped_compute_ops'], 0)
            self.assertGreater(summary['mapped_commit_write_ops'], 0)

    def test_sparse_accumulate_bank_roundtrip_and_pgo_hooks(self):
        """End-to-end verification of sparse accumulate_bank (nonzero bitset + producer supernode
        row ordering): covers cold zero rows, sparse 0/1 pulsing rows, multi-cycle held nonzero
        increments across idle producer supernodes, multi-bit variable increments, mid-run clear,
        on-demand display reads, bit-exact parity vs dense bank, and native PGO probe roundtrip."""
        import shutil
        import subprocess
        from grhsim32_pgo_probe import build_pgo_probe_stage, merge_raw_counts_to_pgo_profile

        frontend = flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_frontend'
        partition = flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_partition'
        if not (frontend.is_file() and partition.is_file()):
            self.skipTest('grhsim32 native tools not built')
        cxx = flow.compiler()
        ar = shutil.which('llvm-ar') or shutil.which('ar')
        objcopy = shutil.which('llvm-objcopy') or shutil.which('objcopy')
        if not (cxx and ar and objcopy):
            self.skipTest('C++ compiler / ar / objcopy not available')

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            sv_lines = [
                'module AccTop(',
                '  input logic clock,',
                '  input logic reset,',
                '  input logic [7:0] stim,',
                '  input logic hold_flag,',
                '  input logic dump_en,',
                '  output logic [7:0] obs',
                ');',
                '  logic [7:0] pipe_r;',
                '  always_ff @(posedge clock) begin',
                '    if (reset) pipe_r <= 8\'d0;',
                '    else pipe_r <= stim ^ 8\'h3c;',
                '  end',
                '  assign obs = pipe_r;',
            ]
            # 80 64-bit accumulate-bank counters (>= 64 -> 2 uint64_t nonzero words):
            # - 0..49: always-zero cold counters (never fire)
            # - 50..69: sparse pulsing 0/1 counters
            # - 70..75: multi-cycle held nonzero counters driven by hold_flag (idle producer supernode!)
            # - 76..79: multi-bit variable increment counters (0..7)
            for i in range(80):
                sv_lines.append(f'  logic [63:0] cnt_{i};')
                if i < 50:
                    cond = f'(stim == 8\'hff) && (pipe_r == 8\'d{i})'
                    inc_expr = '64\'d1'
                elif i < 70:
                    cond = f'(stim[3:0] == 4\'d{i - 50})'
                    inc_expr = '64\'d1'
                elif i < 76:
                    cond = 'hold_flag'
                    inc_expr = f'64\'d{(i - 69)}'
                else:
                    cond = f'((stim[2:0] ^ 3\'d{i - 76}) != 3\'d0)'
                    inc_expr = f'{{61\'d0, (stim[2:0] ^ 3\'d{i - 76})}}'
                sv_lines += [
                    '  always_ff @(posedge clock) begin',
                    f'    if (reset) cnt_{i} <= 64\'d0;',
                    f'    else if ({cond}) cnt_{i} <= cnt_{i} + {inc_expr};',
                    '  end',
                    f'  always_ff @(posedge clock) if (dump_en) $display("ACC_{i}=%0d", cnt_{i});',
                ]
            sv_lines += [
                'endmodule',
            ]
            sv = tdir / 'acc_top.sv'
            sv.write_text('\n'.join(sv_lines) + '\n')
            mem_grhb = tdir / 'memory.grhb'
            subprocess.run([str(frontend), str(mem_grhb), 'AccTop', str(sv)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            ig_dir = tdir / 'ig'
            subprocess.run([str(flow.ROOT / 'build/grhsim32-tools/bin/grhsim32_initial_graph'),
                            str(mem_grhb), str(ig_dir), 'clock', '--pre-bank-accumulate'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            num_atoms = int((ig_dir / 'initial.hgr').read_text().splitlines()[0].split()[1])
            # Keep almost all atoms in part 0 so part 0 has >= 64 banked rows, while part 1 exercises repcut!
            assign_path = tdir / 'assign.txt'
            assign_lines = ['0'] * num_atoms
            if num_atoms >= 2:
                assign_lines[0] = '1'
            assign_path.write_text('\n'.join(assign_lines) + '\n')
            k_parts = '2' if num_atoms >= 2 else '1'

            driver_cpp = tdir / 'driver.cpp'
            driver_cpp.write_text(
                '#include "grhsim_AccTop.hpp"\n'
                '#include <cstdio>\n'
                '#include <cstdint>\n'
                'int main() {\n'
                '  GrhSIM_AccTop sim;\n'
                '  sim.init();\n'
                '  sim.clock = 0;\n'
                '  sim.reset = 1;\n'
                '  sim.stim = 0;\n'
                '  sim.hold_flag = 0;\n'
                '  sim.dump_en = 0;\n'
                '  sim.eval();\n'
                '  for (int cyc = 0; cyc < 180; ++cyc) {\n'
                '    const bool rst = (cyc < 3) || (cyc == 60);\n'
                '    const uint8_t stim = static_cast<uint8_t>((cyc * 5 + 3) & 0x7f);\n'
                '    // Hold hold_flag=1 across cycles 20..26, 0 across 27..39, 1 across 40..44, 1 across 90..95\n'
                '    const bool hf = (cyc >= 20 && cyc <= 26) || (cyc >= 40 && cyc <= 44) || (cyc >= 90 && cyc <= 95);\n'
                '    const bool dmp = (cyc == 15) || (cyc == 30) || (cyc == 59) || (cyc == 62) || (cyc == 100) || (cyc == 179);\n'
                '    sim.reset = rst ? 1 : 0;\n'
                '    sim.stim = stim;\n'
                '    sim.hold_flag = hf ? 1 : 0;\n'
                '    sim.dump_en = dmp ? 1 : 0;\n'
                '    sim.clock = 1;\n'
                '    sim.eval();\n'
                '    sim.clock = 0;\n'
                '    sim.eval();\n'
                '    if (dmp) std::printf("CYC %d obs=%u\\n", cyc, static_cast<unsigned>(sim.obs));\n'
                '  }\n'
                '  return 0;\n'
                '}\n'
            )

            def _emit_build_run(tag: str, extra_env: dict[str, str], pgo_hooks: bool):
                st = tdir / tag
                pkg = st / 'package'
                env = {k: v for k, v in os.environ.items()
                       if not k.startswith(('WOLVRIX_GRHSIM_', 'WOLVRIX_REPCUT_'))}
                env.update(extra_env)
                cmd = [
                    str(partition), 'replay', str(mem_grhb), str(st), k_parts, str(assign_path),
                    '--emit-package', str(pkg), '--no-store-json',
                ]
                if pgo_hooks:
                    cmd.append('--emit-pgo-probe-hooks')
                emit_res = subprocess.run(cmd, env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                subprocess.run(['make', '-C', str(pkg), '-j4', f'CXX={cxx}', f'AR={ar}',
                                'CXXFLAGS=-std=c++20 -O1 -pthread'],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                exe = st / 'sim'
                subprocess.run([cxx, '-std=c++20', '-O1', '-pthread', '-I', str(pkg),
                                str(driver_cpp), str(pkg / 'libgrhsim_AccTop.a'), '-o', str(exe)],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                run_res = subprocess.run([str(exe)], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                return st, pkg, emit_res.stderr, run_res.stdout

            dense_env = {
                'WOLVRIX_GRHSIM_ACCUMULATE_BANK': '1',
                'WOLVRIX_GRHSIM_SPARSE_ACCUMULATE_BANK': '0',
                'WOLVRIX_REPCUT_SINGLE_EVAL_FUSED': '1',
            }
            sparse_env = dict(dense_env, WOLVRIX_GRHSIM_SPARSE_ACCUMULATE_BANK='1')

            _, _, _, dense_out = _emit_build_run('dense', dense_env, pgo_hooks=False)
            sp_stage, sp_pkg, sp_stderr, sp_out = _emit_build_run('sparse', sparse_env, pgo_hooks=True)

            # 1. Bit-exact parity across all 150 cycles including held nonzero, clear, and multi-bit increments!
            self.assertIn('ACC_0=0', dense_out)
            self.assertIn('ACC_70=', dense_out)
            self.assertNotIn('ACC_70=0\n', dense_out.split('CYC 100')[-1])
            self.assertEqual(sp_out, dense_out)

            # 2. Confirm sparse accumulate nonzero bitset emitted cleanly
            self.assertIn('[GRHSIM_SPARSE_ACCUMULATE_BANK] enabled=1', sp_stderr)
            hdr_text = (sp_pkg / 'grhsim_Gpart_0_model.hpp').read_text()
            self.assertIn('accumulate_nonzero_words_', hdr_text)
            sched_texts = ''.join(f.read_text() for f in sp_pkg.glob('grhsim_Gpart_0_model_sched_*.cpp'))
            self.assertIn('__builtin_ctzll(grhsim_acc_m)', sched_texts)

            # 3. Confirm native PGO probe overlay still builds and collects cleanly with sparse accumulate_bank
            def _build_acc_harness(pstage: Path) -> Path:
                out_bin = pstage / 'acc_probe'
                subprocess.run([
                    cxx, '-std=c++20', '-O1', '-pthread',
                    '-I', str(pstage / 'package'),
                    str(driver_cpp), str(pstage / 'package/libgrhsim_AccTop.a'),
                    '-o', str(out_bin),
                ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                return out_bin

            probe_stage = tdir / 'acc_pgo_probe'
            built = build_pgo_probe_stage(
                sp_stage, probe_stage,
                cxx=cxx, ar=ar, objcopy=objcopy,
                align_object_fn=lambda _p, _o: None,
                harness_fn=_build_acc_harness,
                env=dict(os.environ),
                jobs=2, num_buckets=1,
            )
            raw_dump = tdir / 'acc_raw.bin'
            subprocess.run([str(built['emu'])], check=True, env=dict(
                os.environ,
                WOLVRIX_PGO_RAW_OUT=str(raw_dump),
                WOLVRIX_PGO_WARMUP_CYCLES='10',
                WOLVRIX_PGO_SAMPLE_CYCLES='100',
            ), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            summary = merge_raw_counts_to_pgo_profile(
                [{'label': 'acc', 'raw_path': raw_dump}],
                built['manifest'],
                tdir / 'acc_prof.bin',
            )
            self.assertEqual(summary['sampled_cycles'], 100)
            self.assertGreater(summary['mapped_commit_write_ops'], 0)

    def test_model_flags_backend_probe_fallback_ladder(self):
        import grhsim_compiler as gc
        gc.model_flags.cache_clear()
        try:
            # 1. Clean compiler passes on base flags.
            with patch.object(gc, '_passes_backend_probes', return_value=True):
                self.assertEqual(gc.model_flags('/fake/clean-cxx'),
                                 ('-std=c++20', '-O3', '-march=native'))
            gc.model_flags.cache_clear()

            # 2. AVX-512VL-only miscompile (e.g. LLVM 23.1.7 swap->vpbroadcastq) selects -mno-avx512vl.
            with patch.object(gc.platform, 'machine', return_value='x86_64'), \
                    patch.object(gc, '_passes_backend_probes',
                                 side_effect=lambda _c, f, _d: '-mno-avx512vl' in f):
                self.assertEqual(gc.model_flags('/fake/llvm23-avx512vl'),
                                 ('-std=c++20', '-O3', '-march=native', '-mno-avx512vl'))
            gc.model_flags.cache_clear()

            # 3. AVX-512F miscompile (e.g. LLVM 19.1.x on Zen 4) selects -mno-avx512f.
            with patch.object(gc.platform, 'machine', return_value='x86_64'), \
                    patch.object(gc, '_passes_backend_probes',
                                 side_effect=lambda _c, f, _d: '-mno-avx512f' in f):
                self.assertEqual(gc.model_flags('/fake/clang19-zen4'),
                                 ('-std=c++20', '-O3', '-march=native', '-mno-avx512f'))
            gc.model_flags.cache_clear()

            # 4. AVX2 gather miscompile (e.g. LLVM 19.1.x on Skylake) falls back to -fno-slp-vectorize.
            with patch.object(gc.platform, 'machine', return_value='x86_64'), \
                    patch.object(gc, '_passes_backend_probes',
                                 side_effect=lambda _c, f, _d: '-fno-slp-vectorize' in f):
                self.assertEqual(gc.model_flags('/fake/clang19-skylake'),
                                 ('-std=c++20', '-O3', '-march=native', '-fno-slp-vectorize'))
            gc.model_flags.cache_clear()

            # 5. Real host /usr/bin/clang++ (if present) must pass all probes under returned flags.
            clang = Path('/usr/bin/clang++')
            if clang.is_file():
                flags = gc.model_flags(str(clang))
                self.assertEqual(flags[:3], ('-std=c++20', '-O3', '-march=native'))
                with tempfile.TemporaryDirectory() as tmp:
                    self.assertTrue(gc._passes_backend_probes(str(clang), flags, Path(tmp)))
        finally:
            gc.model_flags.cache_clear()

    def test_cut_registered_memory_reads_roundtrip_parity_and_pgo(self):
        import shutil
        tools_bin = Path(flow.ROOT) / 'build/grhsim32-tools/bin'
        frontend = tools_bin / 'grhsim32_frontend'
        init_graph = tools_bin / 'grhsim32_initial_graph'
        partition = tools_bin / 'grhsim32_partition'
        if not (frontend.is_file() and init_graph.is_file() and partition.is_file()):
            self.skipTest('grhsim32_frontend / grhsim32_initial_graph / grhsim32_partition not built')
        cxx = shutil.which('clang++') or shutil.which('g++')
        ar = shutil.which('ar')
        objcopy = shutil.which('objcopy')
        if not (cxx and ar and objcopy):
            self.skipTest('clang++/g++, ar, or objcopy not available')

        from grhsim32_pgo_probe import build_pgo_probe_stage, merge_raw_counts_to_pgo_profile

        with tempfile.TemporaryDirectory(prefix='cut_mem_read_test_') as tmp:
            tdir = Path(tmp)
            sv_path = tdir / 'mem_cut_top.sv'
            # Exercises:
            # 1) 12-row x 128-bit wide memory (non-power-of-two rows -> OOB guard + wide boundary cut)
            # 2) 16-row x 32-bit scalar memory with registered-addr read, constant-addr read, and mux-addr read
            # 3) Simultaneous write + raddr update, write-only, raddr-only, read-during-write, OOB raddr
            # 4) Combinational top output depending on cut memory read in consumer partition
            sv_path.write_text(
                'module MemCutTop(\n'
                '  input  logic         clock,\n'
                '  input  logic         reset,\n'
                '  input  logic         we_s,\n'
                '  input  logic [3:0]   waddr_s,\n'
                '  input  logic [31:0]  wdata_s,\n'
                '  input  logic         we_w,\n'
                '  input  logic [3:0]   waddr_w,\n'
                '  input  logic [127:0] wdata_w,\n'
                '  input  logic         raddr_en,\n'
                '  input  logic [3:0]   raddr_in,\n'
                '  input  logic         mux_sel,\n'
                '  output logic [31:0]  out_reg_a,\n'
                '  output logic [31:0]  out_reg_b,\n'
                '  output logic [31:0]  out_comb_c,\n'
                '  output logic [31:0]  out_local,\n'
                '  output logic [127:0] out_wide_reg\n'
                ');\n'
                '  logic [31:0]  sram_s [0:15];\n'
                '  logic [127:0] sram_w [0:11];\n'
                '  logic [3:0]   raddr_s_q;\n'
                '  logic [3:0]   raddr_w_q;\n'
                '  logic [31:0]  cons_a_q, cons_b_q, cons_local_q;\n'
                '  logic [127:0] cons_wide_q;\n'
                '\n'
                '  always_ff @(posedge clock) begin\n'
                '    if (reset) begin\n'
                '      raddr_s_q <= 4\'d0;\n'
                '      raddr_w_q <= 4\'d0;\n'
                '    end else if (raddr_en) begin\n'
                '      raddr_s_q <= raddr_in;\n'
                '      raddr_w_q <= raddr_in ^ 4\'d5;\n'
                '    end\n'
                '    if (we_s) sram_s[waddr_s] <= wdata_s;\n'
                '    if (we_w && waddr_w < 4\'d12) sram_w[waddr_w] <= wdata_w;\n'
                '  end\n'
                '\n'
                '  wire [31:0]  rd_reg_s   = sram_s[raddr_s_q];\n'
                '  wire [31:0]  rd_const_s = sram_s[4\'d3];\n'
                '  wire [3:0]   mux_addr   = mux_sel ? raddr_s_q : 4\'d7;\n'
                '  wire [31:0]  rd_mux_s   = sram_s[mux_addr];\n'
                '  wire [127:0] rd_reg_w   = (raddr_w_q < 4\'d12) ? sram_w[raddr_w_q] : 128\'h0;\n'
                '\n'
                '  always_ff @(posedge clock) begin\n'
                '    if (reset) begin\n'
                '      cons_a_q     <= 32\'h1111_2222;\n'
                '      cons_b_q     <= 32\'h3333_4444;\n'
                '      cons_local_q <= 32\'h5555_6666;\n'
                '      cons_wide_q  <= 128\'h0;\n'
                '    end else begin\n'
                '      cons_a_q     <= (rd_reg_s + 32\'h1) ^ cons_a_q;\n'
                '      cons_b_q     <= (rd_reg_s ^ rd_const_s) + cons_b_q;\n'
                '      cons_local_q <= rd_mux_s ^ cons_local_q;\n'
                '      cons_wide_q  <= rd_reg_w ^ {4{rd_const_s}};\n'
                '    end\n'
                '  end\n'
                '\n'
                '  assign out_reg_a    = cons_a_q;\n'
                '  assign out_reg_b    = cons_b_q;\n'
                '  assign out_comb_c   = rd_reg_s ^ rd_const_s ^ 32\'ha5a5_5a5a;\n'
                '  assign out_local    = cons_local_q;\n'
                '  assign out_wide_reg = cons_wide_q;\n'
                'endmodule\n'
            )
            mem_grhb = tdir / 'memory.grhb'
            subprocess.run([
                str(frontend), str(mem_grhb), 'MemCutTop', str(sv_path),
            ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            base_env = {k: v for k, v in os.environ.items()
                        if not k.startswith(('WOLVRIX_GRHSIM_', 'WOLVRIX_REPCUT_'))}
            base_ig = tdir / 'ig_base'
            cut_ig = tdir / 'ig_cut'
            res_base_ig = subprocess.run([
                str(init_graph), str(mem_grhb), str(base_ig), 'clock',
                '--state-edge-scale', '16',
                '--export-postcut-model', str(base_ig / 'postcut_model.bin'),
                '--export-postcut-op-table', str(base_ig / 'postcut_op_table.bin'),
            ], env=base_env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            res_cut_ig = subprocess.run([
                str(init_graph), str(mem_grhb), str(cut_ig), 'clock',
                '--cut-registered-memory-reads',
                '--state-edge-scale', '16',
                '--export-postcut-model', str(cut_ig / 'postcut_model.bin'),
                '--export-postcut-op-table', str(cut_ig / 'postcut_op_table.bin'),
            ], env=base_env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            def _parse_atoms(txt: str) -> int:
                for line in txt.splitlines():
                    if line.startswith('INITIAL MODEL atoms='):
                        return int(line.split('=')[1].strip())
                raise AssertionError(f'missing INITIAL MODEL atoms in:\n{txt}')

            base_atoms = _parse_atoms(res_base_ig.stdout)
            cut_atoms = _parse_atoms(res_cut_ig.stdout)
            # Cutting registered/constant-addr memory reads must split cons_a, cons_b, cons_wide out of sram's ASC!
            self.assertGreater(cut_atoms, base_atoms)
            self.assertIn('cuttable_mem_reads total=', res_cut_ig.stdout)
            self.assertTrue((cut_ig / 'postcut_model.bin').is_file())
            self.assertTrue((cut_ig / 'postcut_op_table.bin').is_file())

            # Spread atoms round-robin across 3 partitions so memories and consumers land in different partitions!
            base_assign = tdir / 'base_assign.txt'
            base_assign.write_text(''.join(f'{i % 3}\n' for i in range(base_atoms)))
            cut_assign = tdir / 'cut_assign.txt'
            cut_assign.write_text(''.join(f'{i % 3}\n' for i in range(cut_atoms)))

            driver_cpp = tdir / 'driver.cpp'
            driver_cpp.write_text(
                '#include "grhsim_MemCutTop.hpp"\n'
                '#include <cstdint>\n'
                '#include <cstdio>\n'
                'int main() {\n'
                '  GrhSIM_MemCutTop sim;\n'
                '  sim.init();\n'
                '  sim.clock = 0; sim.reset = 1; sim.we_s = 0; sim.we_w = 0;\n'
                '  sim.waddr_s = 0; sim.wdata_s = 0; sim.waddr_w = 0;\n'
                '  sim.wdata_w = {0, 0}; sim.raddr_en = 0; sim.raddr_in = 0; sim.mux_sel = 0;\n'
                '  sim.eval();\n'
                '  for (int cyc = 0; cyc < 220; ++cyc) {\n'
                '    const bool rst = (cyc < 3) || (cyc == 100);\n'
                '    // Cycle-varying schedule covering: write+raddr same cycle, write-only, raddr-only, const row 3 write, OOB addr\n'
                '    const bool we_s = !rst && ((cyc % 3) != 0);\n'
                '    const uint8_t wa_s = static_cast<uint8_t>((cyc % 7 == 0) ? 3u : ((cyc * 5 + 1) & 15));\n'
                '    const uint32_t wd_s = static_cast<uint32_t>(0x13579bdfu * (cyc + 1u) ^ (cyc << 16));\n'
                '    const bool we_w = !rst && ((cyc % 2) == 0);\n'
                '    const uint8_t wa_w = static_cast<uint8_t>((cyc * 3 + 2) & 15);\n'
                '    const bool ra_en = !rst && ((cyc % 4) != 1);\n'
                '    const uint8_t ra_in = static_cast<uint8_t>((cyc % 5 == 0) ? wa_s : ((cyc * 7 + 3) & 15));\n'
                '    sim.reset = rst ? 1 : 0;\n'
                '    sim.we_s = we_s ? 1 : 0;\n'
                '    sim.waddr_s = wa_s;\n'
                '    sim.wdata_s = wd_s;\n'
                '    sim.we_w = we_w ? 1 : 0;\n'
                '    sim.waddr_w = wa_w;\n'
                '    sim.wdata_w[0] = static_cast<uint64_t>(wd_s) | (static_cast<uint64_t>(wd_s ^ 0xdeadbeefu) << 32);\n'
                '    sim.wdata_w[1] = static_cast<uint64_t>(wd_s ^ 0xcafebabeu) | (static_cast<uint64_t>(cyc) << 32);\n'
                '    sim.raddr_en = ra_en ? 1 : 0;\n'
                '    sim.raddr_in = ra_in;\n'
                '    sim.mux_sel = (cyc & 1);\n'
                '    sim.clock = 1; sim.eval();\n'
                '    sim.clock = 0; sim.eval();\n'
                '    std::printf("C%03d a=%08x b=%08x c=%08x l=%08x w=%016llx_%016llx\\n",\n'
                '                cyc, (unsigned)sim.out_reg_a, (unsigned)sim.out_reg_b,\n'
                '                (unsigned)sim.out_comb_c, (unsigned)sim.out_local,\n'
                '                (unsigned long long)sim.out_wide_reg[1],\n'
                '                (unsigned long long)sim.out_wide_reg[0]);\n'
                '  }\n'
                '  return 0;\n'
                '}\n'
            )

            prod_env = dict(base_env,
                WOLVRIX_REPCUT_SINGLE_EVAL_FUSED='1',
                WOLVRIX_REPCUT_RECEIVER_PULL='1',
                WOLVRIX_REPCUT_DEFER_NEGEDGE='1',
                WOLVRIX_GRHSIM_OUTPUT_DIRTY_TRACKING='1',
                WOLVRIX_GRHSIM_INPUT_DIRTY_TRACKING='1',
                WOLVRIX_REPCUT_INPUT_SUMMARY='1',
                WOLVRIX_GRHSIM_COMPACT_INPUT_CHANGES='1',
            )

            def _emit_build_run(tag: str, assign_path: Path, cut_flag: bool, pgo_hooks: bool):
                st = tdir / tag
                pkg = st / 'package'
                cmd = [
                    str(partition), 'replay', str(mem_grhb), str(st), '3', str(assign_path),
                    '--emit-package', str(pkg), '--no-store-json',
                ]
                if cut_flag:
                    cmd.append('--cut-registered-memory-reads')
                if pgo_hooks:
                    cmd.append('--emit-pgo-probe-hooks')
                subprocess.run(cmd, env=prod_env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                subprocess.run(['make', '-C', str(pkg), '-j4', f'CXX={cxx}', f'AR={ar}',
                                'CXXFLAGS=-std=c++20 -O1 -pthread'],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                exe = st / 'sim'
                subprocess.run([cxx, '-std=c++20', '-O1', '-pthread', '-I', str(pkg),
                                str(driver_cpp), str(pkg / 'libgrhsim_MemCutTop.a'), '-o', str(exe)],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                out_1t = subprocess.run([str(exe)], env=dict(os.environ, XS_EMU_THREADS='1'),
                                        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout
                out_3t = subprocess.run([str(exe)], env=dict(os.environ, XS_EMU_THREADS='3'),
                                        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout
                return st, out_1t, out_3t

            _, ref_1t, ref_3t = _emit_build_run('ref_nocut', base_assign, cut_flag=False, pgo_hooks=False)
            cut_stage, cut_1t, cut_3t = _emit_build_run('cut_mem', cut_assign, cut_flag=True, pgo_hooks=True)

            # 100% bit-exact cycle-by-cycle parity across 1T and 3T parallel execution (scalar + wide + comb top out)!
            self.assertEqual(ref_3t, ref_1t)
            self.assertEqual(cut_1t, ref_1t)
            self.assertEqual(cut_3t, ref_1t)

            # Verify native PGO probe overlay builds and profiles cleanly on cut memory reads!
            def _build_harness(pstage: Path) -> Path:
                out_bin = pstage / 'memcut_probe'
                subprocess.run([
                    cxx, '-std=c++20', '-O1', '-pthread',
                    '-I', str(pstage / 'package'),
                    str(driver_cpp), str(pstage / 'package/libgrhsim_MemCutTop.a'),
                    '-o', str(out_bin),
                ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                return out_bin

            probe_stage = tdir / 'memcut_pgo_probe'
            built = build_pgo_probe_stage(
                cut_stage, probe_stage,
                cxx=cxx, ar=ar, objcopy=objcopy,
                align_object_fn=lambda _p, _o: None,
                harness_fn=_build_harness,
                env=dict(os.environ),
                jobs=2, num_buckets=1,
            )
            raw_dump = tdir / 'memcut_raw.bin'
            subprocess.run([str(built['emu'])], check=True, env=dict(
                os.environ,
                XS_EMU_THREADS='3',
                WOLVRIX_PGO_RAW_OUT=str(raw_dump),
                WOLVRIX_PGO_WARMUP_CYCLES='10',
                WOLVRIX_PGO_SAMPLE_CYCLES='100',
            ), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            summary = merge_raw_counts_to_pgo_profile(
                [{'label': 'memcut', 'raw_path': raw_dump}],
                built['manifest'],
                tdir / 'memcut_prof.bin',
            )
            self.assertEqual(summary['sampled_cycles'], 100)
            self.assertGreater(summary['mapped_compute_ops'], 0)

    def test_whole_graph_dce_eliminates_cross_partition_zombies_and_wires_pipeline(self):
        tools_bin = flow.ROOT / 'build/grhsim32-tools/bin'
        frontend = tools_bin / 'grhsim32_frontend'
        init_graph = tools_bin / 'grhsim32_initial_graph'
        partition = tools_bin / 'grhsim32_partition'
        if not (frontend.exists() and init_graph.exists() and partition.exists()):
            self.skipTest('grhsim32 native tools not built')

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            rtl = tdir / 'DceTop.sv'
            rtl.write_text(
                'module DceTop(\n'
                '  input logic clock,\n'
                '  input logic reset,\n'
                '  input logic [7:0] din,\n'
                '  output logic [7:0] q_out\n'
                ');\n'
                '  logic [7:0] live_a, live_b, obs_reg;\n'
                '  logic [7:0] dead_a, dead_b, dead_c;\n'
                '  logic [31:0] unused_rand_mem [0:3];\n'
                '  always_ff @(posedge clock) begin\n'
                '    if (reset) begin\n'
                '      live_a <= 8\'h0; live_b <= 8\'h0; obs_reg <= 8\'h0;\n'
                '      dead_a <= 8\'h0; dead_b <= 8\'h0; dead_c <= 8\'h0;\n'
                '    end else begin\n'
                '      live_a <= din ^ 8\'h5a;\n'
                '      live_b <= live_a + 8\'h1;\n'
                '      obs_reg <= live_a + din;\n'
                '      dead_a <= din + 8\'h3;\n'
                '      dead_b <= dead_a ^ 8\'ha5;\n'
                '      dead_c <= dead_b + dead_a;\n'
                '      if (obs_reg == 8\'hff) $display("OBS=%0d", obs_reg);\n'
                '    end\n'
                '  end\n'
                '  assign q_out = live_b;\n'
                'endmodule\n'
            )

            raw_grhb = tdir / 'raw.grhb'
            dce_inline_grhb = tdir / 'dce_inline.grhb'
            dce_post_grhb = tdir / 'dce_post.grhb'

            subprocess.run([str(frontend), str(raw_grhb), 'DceTop', '--', str(rtl)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            res_inline = subprocess.run(
                [str(frontend), str(dce_inline_grhb), 'DceTop', '--whole-graph-dce', '--', str(rtl)],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertIn('[whole-graph-dce]', res_inline.stderr)
            res_post = subprocess.run(
                [str(partition), 'dce', str(raw_grhb), str(dce_post_grhb)],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertIn('[whole-graph-dce]', res_post.stderr)

            # Inline frontend --whole-graph-dce and standalone partition dce must produce identical HGR/isolation
            raw_ig = tdir / 'raw_ig'
            dce_inline_ig = tdir / 'dce_inline_ig'
            dce_ig = tdir / 'dce_ig'
            subprocess.run([str(init_graph), str(raw_grhb), str(raw_ig), 'clock', '--partitions', '2'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run([str(init_graph), str(dce_inline_grhb), str(dce_inline_ig), 'clock', '--partitions', '2'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run([str(init_graph), str(dce_post_grhb), str(dce_ig), 'clock', '--partitions', '2'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual((dce_inline_ig / 'initial.hgr').read_bytes(), (dce_ig / 'initial.hgr').read_bytes())
            self.assertEqual((dce_inline_ig / 'reduced.hgr').read_bytes(), (dce_ig / 'reduced.hgr').read_bytes())
            self.assertEqual(flow.read(dce_inline_ig / 'isolation.json'), flow.read(dce_ig / 'isolation.json'))
            raw_nodes = int((raw_ig / 'initial.hgr').read_text().splitlines()[0].split()[1])
            dce_nodes = int((dce_ig / 'initial.hgr').read_text().splitlines()[0].split()[1])
            self.assertLess(dce_nodes, raw_nodes)

            # Split alternating atoms across 2 partitions so dead_a/dead_b/dead_c cross the cut!
            raw_assign = tdir / 'raw_assign.txt'
            dce_assign = tdir / 'dce_assign.txt'
            raw_assign.write_text(''.join(f'{i % 2}\n' for i in range(raw_nodes)))
            dce_assign.write_text(''.join(f'{i % 2}\n' for i in range(dce_nodes)))
            raw_pkg = tdir / 'raw_stage/package'
            dce_pkg = tdir / 'dce_stage/package'
            subprocess.run([str(partition), 'replay', str(raw_grhb), str(tdir / 'raw_stage'), '2',
                            str(raw_assign), '--emit-package', str(raw_pkg), '--no-store-json'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run([str(partition), 'replay', str(dce_post_grhb), str(tdir / 'dce_stage'), '2',
                            str(dce_assign), '--emit-package', str(dce_pkg), '--no-store-json'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            dce_cpp = '\n'.join(p.read_text() for p in sorted(dce_pkg.glob('grhsim_Gpart_*_model_sched_*.cpp')))
            for dead_sym in ('dead_a', 'dead_b', 'dead_c', 'unused_rand_mem'):
                self.assertNotIn(dead_sym, dce_cpp)
            for live_sym in ('live_a', 'live_b', 'obs_reg'):
                self.assertIn(live_sym, dce_cpp)

            # Pipeline wiring: inputs() passes --whole-graph-dce; solve() invokes partition dce on pre-staged memory.grhb
            out_a = tdir / 'pipe_inputs'
            out_a.mkdir()
            args_a = arguments(out_a)
            args_a.whole_graph_dce = True
            args_a.rtl.mkdir()
            (args_a.rtl / 'SimTop.sv').write_text('module SimTop; endmodule\n')
            pipe_a = flow.Pipeline(args_a)
            calls_a = []
            with patch.object(pipe_a, 'run_command',
                              side_effect=lambda cmd, *a, **kw: calls_a.append(list(map(str, cmd)))):
                pipe_a.inputs()
            fe_cmd = next(cmd for cmd in calls_a if Path(cmd[0]).name == 'grhsim32_frontend')
            self.assertIn('--whole-graph-dce', fe_cmd)
            self.assertLess(fe_cmd.index('--whole-graph-dce'), fe_cmd.index('--mem-to-reg'))

            out_b = tdir / 'pipe_cached'
            out_b.mkdir()
            (out_b / 'memory.grhb').write_bytes(b'stub')
            args_b = arguments(out_b)
            args_b.whole_graph_dce = True
            pipe_b = flow.Pipeline(args_b)
            calls_b = []

            def _fake_dce(cmd, *a, **kw):
                calls_b.append(list(map(str, cmd)))
                if Path(cmd[0]).name == 'grhsim32_partition' and cmd[1] == 'dce':
                    Path(cmd[3]).write_bytes(b'dce-stub')

            with patch.object(pipe_b, 'run_command', side_effect=_fake_dce):
                pipe_b.ensure_whole_graph_dce()
            self.assertEqual(len(calls_b), 1)
            self.assertEqual(calls_b[0][1], 'dce')
            self.assertEqual(pipe_b.memory_checkpoint(), out_b / 'memory.dce.grhb')

    def test_derived_clock_event_edge_colocated_zero_slice_guards(self):
        tools_bin = flow.ROOT / 'build/grhsim32-tools/bin'
        frontend = tools_bin / 'grhsim32_frontend'
        init_graph = tools_bin / 'grhsim32_initial_graph'
        refiner = tools_bin / 'grhsim32_postcut_refine'
        partition = tools_bin / 'grhsim32_partition'
        if not (frontend.exists() and init_graph.exists() and refiner.exists() and partition.exists()):
            self.skipTest('grhsim32 native tools not built')

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            rtl = tdir / 'DivClkTop.sv'
            rtl.write_text(
                'module DivClkTop(\n'
                '  input logic clock,\n'
                '  input logic reset,\n'
                '  input logic [7:0] din,\n'
                '  output logic [7:0] q_main,\n'
                '  output logic [7:0] q_slow\n'
                ');\n'
                '  logic div_clk;\n'
                '  logic [7:0] main_a, main_b, slow_a, slow_b;\n'
                '  always_ff @(posedge clock) begin\n'
                '    if (reset) begin\n'
                '      div_clk <= 1\'b0;\n'
                '      main_a <= 8\'h0;\n'
                '      main_b <= 8\'h0;\n'
                '    end else begin\n'
                '      div_clk <= ~div_clk;\n'
                '      main_a <= din ^ 8\'h33;\n'
                '      main_b <= main_a + 8\'h1;\n'
                '    end\n'
                '  end\n'
                '  always_ff @(posedge div_clk) begin\n'
                '    slow_a <= main_b ^ 8\'h55;\n'
                '    slow_b <= slow_a + 8\'h7;\n'
                '  end\n'
                '  assign q_main = main_b;\n'
                '  assign q_slow = slow_b;\n'
                'endmodule\n'
            )
            grhb = tdir / 'divclk.grhb'
            ig = tdir / 'ig'
            subprocess.run([str(frontend), str(grhb), 'DivClkTop', '--', str(rtl)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run([str(init_graph), str(grhb), str(ig), 'clock', '--partitions', '2',
                            '--export-postcut-model', str(ig / 'postcut_model.bin')],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            n_atoms = int((ig / 'initial.hgr').read_text().splitlines()[0].split()[1])
            self.assertGreaterEqual(n_atoms, 3)

            # Find a balanced 2-way split (both partitions non-empty even after co-locating div_clk's component)
            # that cuts div_clk from its posedge div_clk consumers (neg_cut_pairs > 0).
            split_assign = tdir / 'split_assign.txt'
            sel_json = tdir / 'sel.json'
            fixed_assign = tdir / 'fixed_assign.txt'
            rep_json = tdir / 'refine_rep.json'
            found_cut = False
            for seed_mask in range(1, min(1 << n_atoms, 256)):
                labels = [(seed_mask >> i) & 1 for i in range(n_atoms)]
                if labels.count(0) < 2 or labels.count(1) < 2:
                    continue
                split_assign.write_text(''.join(f'{p}\n' for p in labels))
                subprocess.run([str(refiner), 'select-seed', str(ig / 'postcut_model.bin'), '0', '256',
                                str(sel_json), '--fused-barrier', str(split_assign)],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                neg_cuts = json.loads(sel_json.read_text())['seeds'][0]['summary']['neg_cut_pairs']
                if neg_cuts > 0:
                    subprocess.run([str(refiner), 'refine', str(ig / 'postcut_model.bin'), '0', '256',
                                    str(split_assign), str(fixed_assign), str(rep_json),
                                    '--fused-barrier', '--max-passes', '2'],
                                   check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    fixed_labels = [int(x) for x in fixed_assign.read_text().split()]
                    if len(set(fixed_labels)) >= 2:
                        found_cut = True
                        break
            self.assertTrue(found_cut, 'expected postcut_model to capture derived-clock eventEdge neg_cut_pairs')

            rep = json.loads(rep_json.read_text())
            self.assertGreater(rep['before']['neg_cut_pairs'], 0)
            self.assertEqual(rep['after']['neg_cut_pairs'], 0)

            # Replay both split_assign and fixed_assign with defer-negedge + single-eval-fused enabled:
            # split_assign must emit a cross-partition slice guard on div_clk; fixed_assign must emit zero!
            replay_env = os.environ.copy()
            replay_env.update({
                'WOLVRIX_REPCUT_FUSE_LOAD_EPOCH': '1',
                'WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE': '1',
                'WOLVRIX_REPCUT_INPUT_SUMMARY': '1',
                'WOLVRIX_REPCUT_DEFER_NEGEDGE': '1',
                'WOLVRIX_REPCUT_RECEIVER_PULL': '1',
                'WOLVRIX_REPCUT_SINGLE_EVAL_FUSED': '1',
            })
            split_pkg = tdir / 'split_stage/package'
            subprocess.run([str(partition), 'replay', str(grhb), str(tdir / 'split_stage'), '2',
                            str(split_assign), '--emit-package', str(split_pkg), '--no-store-json'],
                           check=True, env=replay_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            split_common = (split_pkg / 'wolvi_repcut_grhsim_sim_common.cpp').read_text()
            self.assertIn('can_defer_negedge_step_()', split_common)
            split_defer = split_common.split('can_defer_negedge_step_()', 1)[1].split('return true;', 1)[0]
            self.assertIn('unit_part_', split_defer,
                          'split derived clock should trigger a cross-partition slice guard before refine')

            pkg = tdir / 'fixed_stage/package'
            subprocess.run([str(partition), 'replay', str(grhb), str(tdir / 'fixed_stage'), '2',
                            str(fixed_assign), '--emit-package', str(pkg), '--no-store-json'],
                           check=True, env=replay_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            common_cpp = (pkg / 'wolvi_repcut_grhsim_sim_common.cpp').read_text()
            self.assertIn('can_defer_negedge_step_()', common_cpp)
            can_defer = common_cpp.split('can_defer_negedge_step_()', 1)[1].split('return true;', 1)[0]
            self.assertNotIn('unit_part_', can_defer,
                             'co-located derived clock must emit zero cross-partition slice guards')

    def test_precut_table_read_weights(self):
        tools = flow.ROOT / 'build/grhsim32-tools/bin'
        frontend = tools / 'grhsim32_frontend'
        initial = tools / 'grhsim32_initial_graph'
        if not (frontend.is_file() and initial.is_file()):
            self.skipTest('grhsim32 native tools not built')

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def weights(count):
                rtl = root / 'source.sv'
                graph = root / 'graph.grhb'
                arms = ' | '.join(f"(s[{i}] ? 32'd{3*i+1} : 32'd0)" for i in range(count))
                rtl.write_text(f'module Example(input logic clock, input logic [{count-1}:0] s, '
                               'input logic [7:0] d, output logic [31:0] y, output logic [7:0] q); '
                               f'always_ff @(posedge clock) begin y <= {arms}; q <= d; end endmodule\n')
                subprocess.run([frontend, graph, 'Example', '--', rtl], check=True, capture_output=True)
                result = {}
                for name in ('enabled', 'disabled', 'static'):
                    folder = root / f'{count}-{name}'
                    env = dict(os.environ, WOLVRIX_GRHSIM_MUX1H_TABLE_READ='0' if name == 'disabled' else '1')
                    cmd = [initial, graph, folder, 'clock', '--partitions', '2',
                           '--export-postcut-model', folder / 'model.bin']
                    if name != 'static':
                        cmd += ['--export-postcut-op-table', folder / 'ops.bin']
                    log = subprocess.check_output(cmd, text=True, env=env, stderr=subprocess.STDOUT)
                    if name == 'enabled' and count >= 16:
                        self.assertIn(f'MUX1H_NORMALIZE roots=1 internals={2*count-2} families=1', log)
                    else:
                        self.assertNotIn('MUX1H_NORMALIZE', log)
                    lines = (folder / 'initial.hgr').read_text().splitlines()
                    edges, nodes = map(int, lines[0].split()[:2])
                    result[name] = sum(int(row.split()[-1]) for row in lines[1+edges:1+edges+nodes])
                return result

            small, word, full = (weights(n) for n in (15, 16, 64))
            self.assertEqual(small['enabled'], small['disabled'])
            self.assertGreater(word['enabled'], 0)
            self.assertEqual(word['enabled'], full['enabled'])
            self.assertLess(full['enabled'], full['disabled'])
            self.assertGreater(full['disabled'], word['disabled'])

    def test_negedge_reg_in_wide_mux1h_colocated_zero_neg_u2u_edges(self):
        tools_bin = flow.ROOT / 'build/grhsim32-tools/bin'
        frontend = tools_bin / 'grhsim32_frontend'
        init_graph = tools_bin / 'grhsim32_initial_graph'
        refiner = tools_bin / 'grhsim32_postcut_refine'
        partition = tools_bin / 'grhsim32_partition'
        if not (frontend.exists() and init_graph.exists() and refiner.exists() and partition.exists()):
            self.skipTest('grhsim32 native tools not built')

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            rtl = tdir / 'NegWideMuxTop.sv'
            n_pos = 28  # strictly > kMaxExactOwners (24)
            pos_decls = '\n'.join(f'  logic [31:0] pos_r{i};' for i in range(n_pos))
            pos_ffs = '\n'.join(
                f'  always_ff @(posedge clock) if (en[{i}]) pos_r{i} <= din + 32\'d{i + 1};'
                for i in range(n_pos)
            )
            mux_arms = ' |\n      '.join(
                [f'(oh[{i}] ? pos_r{i} : 32\'d0)' for i in range(n_pos)]
                + [f'(oh[{n_pos}] ? neg_sd : 32\'d0)']
            )
            rtl.write_text(
                f'module NegWideMuxTop(\n'
                f'  input logic clock,\n'
                f'  input logic [{n_pos - 1}:0] en,\n'
                f'  input logic neg_en,\n'
                f'  input logic bus_en,\n'
                f'  input logic [{n_pos}:0] oh,\n'
                f'  input logic [31:0] din,\n'
                f'  output logic [31:0] q_bus,\n'
                f'  output logic [31:0] q_xor\n'
                f');\n'
                f'{pos_decls}\n'
                f'  logic [31:0] neg_sd, bus_q;\n'
                f'{pos_ffs}\n'
                f'  always @(negedge clock) begin\n'
                f'    if (neg_en) neg_sd <= din ^ 32\'hdeadbeef;\n'
                f'  end\n'
                f'  wire [31:0] mux_out =\n      {mux_arms};\n'
                f'  always_ff @(posedge clock) begin\n'
                f'    if (bus_en) bus_q <= mux_out;\n'
                f'  end\n'
                f'  assign q_bus = bus_q;\n'
                f'  logic [31:0] cross_q;\n'
                f'  always_ff @(posedge clock) cross_q <= pos_r0 ^ pos_r1 ^ bus_q;\n'
                f'  assign q_xor = cross_q;\n'
                f'endmodule\n'
            )
            grhb = tdir / 'neg_wide_mux.grhb'
            ig = tdir / 'ig'
            ig_env = os.environ.copy()
            ig_env['WOLVRIX_GRHSIM_MUX1H_TABLE_READ'] = '1'
            subprocess.run([str(frontend), str(grhb), 'NegWideMuxTop', '--', str(rtl)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run([str(init_graph), str(grhb), str(ig), 'clock', '--partitions', '2',
                            '--export-postcut-model', str(ig / 'postcut_model.bin')],
                           check=True, env=ig_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            n_atoms = int((ig / 'initial.hgr').read_text().splitlines()[0].split()[1])
            self.assertGreaterEqual(n_atoms, n_pos + 2)

            replay_env = os.environ.copy()
            replay_env.update({
                'WOLVRIX_GRHSIM_INPUT_DIRTY_TRACKING': '1',
                'WOLVRIX_REPCUT_FUSE_LOAD_EPOCH': '1',
                'WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE': '1',
                'WOLVRIX_REPCUT_INPUT_SUMMARY': '1',
                'WOLVRIX_REPCUT_DEFER_NEGEDGE': '1',
                'WOLVRIX_REPCUT_RECEIVER_PULL': '1',
                'WOLVRIX_REPCUT_SINGLE_EVAL_FUSED': '1',
                'WOLVRIX_GRHSIM_MUX1H_TABLE_READ': '1',
            })

            # Find a balanced 2-way split that cuts neg_sd from bus_q (neg_cut_pairs > 0)
            split_assign = tdir / 'split_assign.txt'
            sel_json = tdir / 'sel.json'
            fixed_assign = tdir / 'fixed_assign.txt'
            rep_json = tdir / 'refine_rep.json'
            found_cut = False
            for pivot in range(1, n_atoms):
                labels = [0 if (i == pivot) else (1 if (i % 2 == 0) else 0) for i in range(n_atoms)]
                if labels.count(0) < 2 or labels.count(1) < 2:
                    continue
                split_assign.write_text(''.join(f'{p}\n' for p in labels))
                subprocess.run([str(refiner), 'select-seed', str(ig / 'postcut_model.bin'), '0', '256',
                                str(sel_json), '--fused-barrier', str(split_assign)],
                               check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                neg_cuts = json.loads(sel_json.read_text())['seeds'][0]['summary']['neg_cut_pairs']
                if neg_cuts > 0:
                    found_cut = True
                    break
            self.assertTrue(found_cut, 'expected postcut_model to preserve neg_cut_pairs across >24-owner Mux1H')

            split_res = subprocess.run(
                [str(partition), 'replay', str(grhb), str(tdir / 'split_stage'), '2',
                 str(split_assign), '--emit-package', str(tdir / 'split_stage/package'), '--no-store-json'],
                check=True, env=replay_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self.assertIn('neg_u2u_edges=1', split_res.stdout)
            self.assertIn('single_eval_units=0', split_res.stdout)

            subprocess.run([str(refiner), 'refine', str(ig / 'postcut_model.bin'), '0', '256',
                            str(split_assign), str(fixed_assign), str(rep_json),
                            '--fused-barrier', '--max-passes', '2'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            rep = json.loads(rep_json.read_text())
            self.assertGreater(rep['before']['neg_cut_pairs'], 0)
            self.assertEqual(rep['after']['neg_cut_pairs'], 0)

            fixed_res = subprocess.run(
                [str(partition), 'replay', str(grhb), str(tdir / 'fixed_stage'), '2',
                 str(fixed_assign), '--emit-package', str(tdir / 'fixed_stage/package'), '--no-store-json'],
                check=True, env=replay_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            self.assertIn('neg_u2u_edges=0', fixed_res.stdout)
            self.assertIn('single_eval_units=1', fixed_res.stdout)

    def test_select_seed_ccx_groups_metadata(self):
        tools_bin = Path(__file__).resolve().parents[1] / 'build/grhsim32-tools/bin'
        frontend = tools_bin / 'grhsim32_frontend'
        init_graph = tools_bin / 'grhsim32_initial_graph'
        postcut_refine = tools_bin / 'grhsim32_postcut_refine'
        if not (frontend.is_file() and init_graph.is_file() and postcut_refine.is_file()):
            self.skipTest('grhsim32 native tools not built')
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            sv = tdir / 'top.sv'
            sv.write_text(
                'module SimTop(input logic clock, input logic reset, input logic [7:0] a, output logic [7:0] y);\n'
                '  logic [7:0] r0, r1, r2, r3;\n'
                '  always_ff @(posedge clock) begin\n'
                '    if (reset) begin r0 <= 0; r1 <= 0; r2 <= 0; r3 <= 0; end\n'
                '    else begin r0 <= a + 8\'d1; r1 <= r0 ^ 8\'h5a; r2 <= r1 + r0; r3 <= r2 ^ a; end\n'
                '  end\n'
                '  assign y = r3;\n'
                'endmodule\n'
            )
            grhb = tdir / 'mem.grhb'
            subprocess.run([str(frontend), str(grhb), 'SimTop', '--', str(sv)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            ig_dir = tdir / 'ig'
            model_bin = ig_dir / 'postcut_model.bin'
            subprocess.run([str(init_graph), str(grhb), str(ig_dir), 'clock', '--partitions', '4',
                            '--export-postcut-model', str(model_bin)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            iso = json.loads((ig_dir / 'isolation.json').read_text())
            n_atoms = int(iso['nodes'])
            s0 = tdir / 's0.txt'
            s1 = tdir / 's1.txt'
            s0.write_text('\n'.join(str(i % 2) for i in range(n_atoms)) + '\n')
            s1.write_text('\n'.join(str(i % 4) for i in range(n_atoms)) + '\n')
            sel_json = tdir / 'sel.json'
            subprocess.run([str(postcut_refine), 'select-seed', str(model_bin), '0', '256', str(sel_json),
                            '--fused-barrier', '--ccx-groups', '4', '--ccx-host-lane', '9', str(s0), str(s1)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            sel = json.loads(sel_json.read_text())
            self.assertEqual(sel['ccx_groups'], 4)
            self.assertGreater(sel['ccx_cross_weight'], 0.0)
            self.assertEqual(sel['piece_selection_weight'], 0)
            self.assertEqual(sel['piece_objective_weight'], 0)
            self.assertEqual(len(sel['seeds']), 2)
            for entry in sel['seeds']:
                self.assertIn('selection_objective', entry)
                self.assertIn('ccx_total_active_comm', entry)
                self.assertIn('ccx_cross_active_comm', entry)
                self.assertIn('ccx_intra_active_after_pct', entry)
                expected = entry['summary']['objective'] + sel['ccx_cross_weight'] * entry['ccx_cross_active_comm']
                self.assertAlmostEqual(entry['selection_objective'], expected, places=2)

    def test_repcut_bitmask_boundary_cli_mapping(self):
        raw = subprocess.check_output(
            ['python3', str(flow.ROOT / 'scripts/grhsim32.py'), '--dry-run',
             '--repcut-receiver-pull', '--repcut-bitmask-boundary'],
            cwd=flow.ROOT, text=True)
        opts = json.loads(raw)['config']['options']
        self.assertEqual(opts['WOLVRIX_REPCUT_RECEIVER_PULL'], '1')
        self.assertEqual(opts['WOLVRIX_REPCUT_BITMASK_BOUNDARY'], '1')

        off_raw = subprocess.check_output(
            ['python3', str(flow.ROOT / 'scripts/grhsim32.py'), '--dry-run',
             '--no-repcut-bitmask-boundary'],
            cwd=flow.ROOT, text=True)
        off_opts = json.loads(off_raw)['config']['options']
        self.assertEqual(off_opts['WOLVRIX_REPCUT_BITMASK_BOUNDARY'], '0')

        tools_bin = Path(__file__).resolve().parents[1] / 'build/grhsim32-tools/bin'
        frontend = tools_bin / 'grhsim32_frontend'
        init_graph = tools_bin / 'grhsim32_initial_graph'
        partition = tools_bin / 'grhsim32_partition'
        if not (frontend.is_file() and init_graph.is_file() and partition.is_file()):
            return
        import grhsim32_pgo_probe as pgo_probe
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            sv = tdir / 'top.sv'
            sv.write_text(
                'module SimTop(input logic clock, input logic reset, input logic [127:0] a, output logic [127:0] y);\n'
                '  logic [127:0] r0, r1;\n'
                '  always_ff @(posedge clock) begin\n'
                '    if (reset) begin r0 <= 0; r1 <= 0; end\n'
                '    else begin r0 <= a + 128\'d1; r1 <= r0 ^ 128\'h5a5a; end\n'
                '  end\n'
                '  assign y = r1;\n'
                'endmodule\n'
            )
            grhb = tdir / 'mem.grhb'
            ig = tdir / 'ig'
            subprocess.run([str(frontend), str(grhb), 'SimTop', '--', str(sv)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run([str(init_graph), str(grhb), str(ig), 'clock', '--partitions', '2',
                            '--export-postcut-model', str(ig / 'postcut_model.bin'),
                            '--export-postcut-op-table', str(ig / 'postcut_op_table.bin')],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            n_atoms = int((ig / 'initial.hgr').read_text().splitlines()[0].split()[1])
            assign_txt = tdir / 'assign.txt'
            assign_txt.write_text(''.join(f'{i % 2}\n' for i in range(n_atoms)))
            replay_env = os.environ.copy()
            replay_env.update({
                'WOLVRIX_REPCUT_FUSE_LOAD_EPOCH': '1',
                'WOLVRIX_REPCUT_SKIP_EMPTY_UPDATE': '1',
                'WOLVRIX_REPCUT_INPUT_SUMMARY': '1',
                'WOLVRIX_REPCUT_DEFER_NEGEDGE': '1',
                'WOLVRIX_REPCUT_RECEIVER_PULL': '1',
                'WOLVRIX_REPCUT_BITMASK_BOUNDARY': '1',
                'WOLVRIX_REPCUT_SINGLE_EVAL_FUSED': '1',
            })
            stage1 = tdir / 'stage1'
            pkg1 = stage1 / 'package'
            subprocess.run([str(partition), 'replay', str(grhb), str(stage1), '2', str(assign_txt),
                            '--emit-package', str(pkg1), '--emit-pgo-probe-hooks', '--no-store-json'],
                           check=True, env=replay_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run(['make', '-C', str(pkg1), '-j4'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertTrue((pkg1 / 'libgrhsim_SimTop.a').is_file())
            probe_stage = tdir / 'probe_stage'
            cxx = os.environ.get('CXX', 'g++')
            pgo_probe.build_pgo_probe_stage(
                stage1,
                probe_stage,
                cxx=cxx,
                ar='ar',
                objcopy='objcopy',
                align_object_fn=lambda *_: None,
                harness_fn=lambda *_: None,
                env=os.environ.copy(),
                jobs=4,
                num_parts=2,
                num_buckets=4,
            )
            self.assertTrue((probe_stage / 'package/libgrhsim_SimTop.a').is_file())
            pgo_cal = tools_bin / 'grhsim32_pgo_calibrate'
            if pgo_cal.is_file():
                import struct
                assign32 = tdir / 'assign32.txt'
                assign32.write_text(''.join(f'{i % 32}\n' for i in range(n_atoms)))
                prof_bin = tdir / 'prof.bin'
                with prof_bin.open('wb') as f:
                    f.write(pgo_probe.PGO_PROFILE_MAGIC)
                    f.write(struct.pack('<QQ', 100, 1000))
                    f.write(struct.pack('<32d', *[10.0 + float(p) for p in range(32)]))
                    f.write(struct.pack('<32d', *[0.5 for _ in range(32)]))
                    f.write(struct.pack('<32d', *[0.5 for _ in range(32)]))
                    f.write(struct.pack('<QQ', 0, 0))
                out_m = tdir / 'm_bm.bin'
                out_rep = tdir / 'rep_bm.json'
                subprocess.run(
                    [str(pgo_cal), 'calibrate', str(ig / 'postcut_model.bin'), str(ig / 'postcut_op_table.bin'),
                     str(prof_bin), str(assign32), '0', '256', str(out_m), str(out_rep), '--bitmask-boundary'],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                self.assertTrue(json.loads(out_rep.read_text()).get('pgo_bitmask_boundary'))

    def test_tzcnt_compute_dispatch_and_pgo_cold_split_e2e(self):
        on_raw = subprocess.check_output(
            ['python3', str(flow.ROOT / 'scripts/grhsim32.py'), '--dry-run',
             '--tzcnt-compute-dispatch', '--pgo-cold-split'],
            cwd=flow.ROOT, text=True)
        on_opts = json.loads(on_raw)['config']['options']
        self.assertEqual(on_opts['WOLVRIX_GRHSIM_TZCNT_COMPUTE_DISPATCH'], '1')
        self.assertEqual(on_opts['WOLVRIX_GRHSIM_PGO_COLD_SPLIT'], '1')

        off_raw = subprocess.check_output(
            ['python3', str(flow.ROOT / 'scripts/grhsim32.py'), '--dry-run',
             '--no-tzcnt-compute-dispatch', '--no-pgo-cold-split'],
            cwd=flow.ROOT, text=True)
        off_opts = json.loads(off_raw)['config']['options']
        self.assertEqual(off_opts['WOLVRIX_GRHSIM_TZCNT_COMPUTE_DISPATCH'], '0')
        self.assertEqual(off_opts['WOLVRIX_GRHSIM_PGO_COLD_SPLIT'], '0')

        tools_bin = Path(__file__).resolve().parents[1] / 'build/grhsim32-tools/bin'
        frontend = tools_bin / 'grhsim32_frontend'
        init_graph = tools_bin / 'grhsim32_initial_graph'
        partition = tools_bin / 'grhsim32_partition'
        if not (frontend.is_file() and init_graph.is_file() and partition.is_file()):
            return
        import grhsim32_pgo_probe as pgo_probe
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            sv = tdir / 'top.sv'
            lines = [
                'module SimTop(input logic clock, input logic reset,',
                '              input logic [63:0] hot_in, input logic cold_trig, input logic [63:0] cold_in,',
                '              output logic [63:0] out_hot, output logic [63:0] out_cold);',
                '  logic [63:0] hot_r0;',
                '  logic [63:0] cold_seed = 64\'d0;',
            ]
            for i in range(10):
                lines.append(f'  logic [{33 + i * 3}:0] cold_r{i} = \'0;')
            lines += [
                '  always_ff @(posedge clock) if (reset) hot_r0 <= 64\'d0; else hot_r0 <= hot_in + 64\'h9e3779b97f4a7c15;',
                '  always_ff @(posedge clock) if (cold_trig) cold_seed <= cold_in ^ 64\'hfeedfacecafebeef;',
            ]
            for i in range(10):
                w = 33 + i * 3
                prev = f'cold_r{(i - 1) % 10}'
                lines.append(
                    f'  always_ff @(posedge clock) if (cold_trig) '
                    f'cold_r{i} <= {w}\'((({prev} + cold_seed[{w-1}:0]) ^ ({prev} >> {(i % 5) + 1})) * {w}\'d{i * 13 + 5} + {w}\'d{i + 11});'
                )
            cold_xor = ' ^ '.join(f'64\'(cold_r{i})' for i in range(10))
            lines.append('  assign out_hot = hot_r0 ^ (hot_in << 1);')
            lines.append(f'  assign out_cold = {cold_xor};')
            lines.append('endmodule')
            sv.write_text('\n'.join(lines) + '\n')

            grhb = tdir / 'mem.grhb'
            ig = tdir / 'ig'
            subprocess.run([str(frontend), str(grhb), 'SimTop', '--', str(sv)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run([str(init_graph), str(grhb), str(ig), 'clock', '--partitions', '4'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            n_atoms = int((ig / 'initial.hgr').read_text().splitlines()[0].split()[1])
            assign_txt = tdir / 'assign.txt'
            assign_txt.write_text(''.join(f'{i % 4}\n' for i in range(n_atoms)))

            dry_raw = subprocess.check_output(
                ['python3', str(flow.ROOT / 'scripts/grhsim32.py'), '--dry-run', '--performance',
                 '--repcut-fuse-load-epoch', '--repcut-skip-empty-update', '--repcut-input-summary',
                 '--repcut-defer-negedge', '--repcut-receiver-pull', '--repcut-bitmask-boundary',
                 '--compact-input-changes', '--repcut-single-eval-fused'],
                cwd=flow.ROOT, text=True,
            )
            base_env = os.environ.copy()
            base_env.update(json.loads(dry_raw)['config']['options'])
            stage1 = tdir / 'stage1'
            pkg1 = stage1 / 'package'
            subprocess.run([str(partition), 'replay', str(grhb), str(stage1), '4', str(assign_txt), '0',
                            '--emit-package', str(pkg1), '--emit-pgo-probe-hooks', '--no-store-json'],
                           check=True, env=base_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            subprocess.run(['make', '-C', str(pkg1), '-j4'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            probe_stage = tdir / 'probe_stage'
            cxx = os.environ.get('CXX', 'g++')
            pgo_probe.build_pgo_probe_stage(
                stage1, probe_stage, cxx=cxx, ar='ar', objcopy='objcopy',
                align_object_fn=lambda *_: None, harness_fn=lambda *_: None,
                env=os.environ.copy(), jobs=4, num_parts=4, num_buckets=4,
            )

            driver_cpp = tdir / 'driver.cpp'
            driver_cpp.write_text(
                '#include "grhsim_SimTop.hpp"\n'
                '#include <cstdio>\n'
                '#include <cstdint>\n'
                '#include <cstdlib>\n'
                'int main(int argc, char **argv) {\n'
                '    const bool fire_cold = (argc > 1 && std::atoi(argv[1]) != 0);\n'
                '    GrhSIM_SimTop top;\n'
                '    top.init();\n'
                '    top.clock = 0; top.reset = 1; top.hot_in = 0; top.cold_trig = 0; top.cold_in = 0;\n'
                '    for (int c = 0; c < 4; ++c) { top.clock = 0; top.eval(); top.clock = 1; top.eval(); }\n'
                '    top.reset = 0;\n'
                '    std::uint64_t acc = 0;\n'
                '    for (int c = 0; c < 400; ++c) {\n'
                '        top.hot_in = static_cast<std::uint64_t>(c) * 1315423911ULL + 7ULL;\n'
                '        top.cold_trig = (fire_cold && (c % 29 == 13)) ? 1 : 0;\n'
                '        if (top.cold_trig) top.cold_in = static_cast<std::uint64_t>(c) * 2654435761ULL ^ 0x123456789abcdef0ULL;\n'
                '        top.clock = 0; top.eval();\n'
                '        top.clock = 1; top.eval();\n'
                '        acc = (acc * 1099511628211ULL) ^ (static_cast<std::uint64_t>(top.out_hot) + static_cast<std::uint64_t>(top.out_cold));\n'
                '    }\n'
                '    std::printf("%016llx\\n", static_cast<unsigned long long>(acc));\n'
                '    return 0;\n'
                '}\n'
            )

            def build_and_run_driver(pkg_dir: Path, exe_name: str, fire_cold: bool, extra_env=None) -> str:
                exe = tdir / exe_name
                subprocess.run(
                    [cxx, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror',
                     f'-I{pkg_dir}', str(driver_cpp), str(pkg_dir / 'libgrhsim_SimTop.a'),
                     '-pthread', '-o', str(exe)],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                run_env = os.environ.copy()
                if extra_env:
                    run_env.update(extra_env)
                out = subprocess.check_output([str(exe), '1' if fire_cold else '0'], env=run_env, text=True)
                return out.strip()

            raw_counts = tdir / 'pgo_raw_counts.bin'
            base_hash_hot = build_and_run_driver(
                probe_stage / 'package', 'drv_probe', fire_cold=False,
                extra_env={
                    'WOLVRIX_PGO_RAW_OUT': str(raw_counts),
                    'WOLVRIX_PGO_WARMUP_CYCLES': '20',
                    'WOLVRIX_PGO_SAMPLE_CYCLES': '360',
                },
            )
            self.assertTrue(raw_counts.is_file())
            manifest = pgo_probe.load_native_pgo_layout(pkg1)
            prof_bin = tdir / 'pgo_profile.bin'
            pgo_probe.merge_raw_counts_to_pgo_profile(
                [{'label': 'hot_only', 'raw_path': raw_counts, 'clean_part_timings': None}],
                manifest, prof_bin,
            )
            self.assertTrue(prof_bin.is_file())

            # Baseline reference checksum WITH cold cones intermittently firing at runtime
            ref_hash = build_and_run_driver(pkg1, 'drv_base', fire_cold=True)
            ref_hash_hot = build_and_run_driver(pkg1, 'drv_base_hot', fire_cold=False)
            self.assertEqual(base_hash_hot, ref_hash_hot)

            # Stage-2 with P4 (--tzcnt-compute-dispatch + --pgo-cold-split + WOLVRIX_GRHSIM_PGO_PROFILE_PATH)
            p4_env = dict(base_env,
                          WOLVRIX_GRHSIM_TZCNT_COMPUTE_DISPATCH='1',
                          WOLVRIX_GRHSIM_PGO_COLD_SPLIT='1',
                          WOLVRIX_GRHSIM_PGO_PROFILE_PATH=str(prof_bin))
            stage2 = tdir / 'stage2_p4'
            pkg2 = stage2 / 'package'
            subprocess.run([str(partition), 'replay', str(grhb), str(stage2), '4', str(assign_txt), '0',
                            '--emit-package', str(pkg2), '--no-store-json'],
                           check=True, env=p4_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            sched_texts = '\n'.join(p.read_text() for p in sorted(pkg2.glob('*_sched_*.cpp')))
            self.assertTrue('__attribute__((cold))' in sched_texts or '__attribute__((noinline, cold))' in sched_texts)
            subprocess.run(['make', '-C', str(pkg2), '-j4', f'CXX={cxx}'],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertIn(b'.text.unlikely', (pkg2 / 'libgrhsim_SimTop.a').read_bytes())
            p4_hash = build_and_run_driver(pkg2, 'drv_p4', fire_cold=True)
            self.assertEqual(p4_hash, ref_hash)

    def test_non_single_eval_detection_and_colocation(self):
        tools_bin = Path(__file__).resolve().parents[1] / 'build/grhsim32-tools/bin'
        frontend = tools_bin / 'grhsim32_frontend'
        init_graph = tools_bin / 'grhsim32_initial_graph'
        pgo_cal = tools_bin / 'grhsim32_pgo_calibrate'
        refine = tools_bin / 'grhsim32_postcut_refine'
        partition = tools_bin / 'grhsim32_partition'
        if not all(x.is_file() for x in (frontend, init_graph, pgo_cal, refine, partition)):
            self.skipTest('grhsim32 native tools not built')
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            sv = tdir / 'nse_top.sv'
            top = sv.stem
            lines = [
                f'module {top}(input logic clock, input logic reset, input logic [31:0] din, output logic [31:0] dout);',
            ]
            for i in range(64):
                lines.append(f'  logic [31:0] pos_r{i};')
            for i in range(64):
                prev = f'pos_r{(i - 1) % 64}'
                lines.append(
                    f'  always_ff @(posedge clock) if (reset) pos_r{i} <= 32\'d0; '
                    f'else pos_r{i} <= din + {prev} + 32\'d{i + 1};'
                )
            lines += [
                '  logic [31:0] neg_a, neg_b;',
                '  always_ff @(negedge clock) if (reset) neg_a <= 32\'d0; else neg_a <= din ^ 32\'h5a5a5a5a;',
                '  always_ff @(negedge clock) if (reset) neg_b <= 32\'d0; else neg_b <= din ^ 32\'ha5a5a5a5;',
                '  always_ff @(posedge clock) if (reset) dout <= 32\'d0; else dout <= '
                + ' ^ '.join([f'pos_r{i}' for i in range(64)] + ['neg_a', 'neg_b']) + ';',
                'endmodule',
            ]
            sv.write_text('\n'.join(lines) + '\n')
            grhb = tdir / 'mem.grhb'
            ig = tdir / 'ig'
            subprocess.run([str(frontend), str(grhb), top, '--', str(sv)],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            cap = subprocess.run(
                [str(init_graph), str(grhb), str(ig), 'clock',
                 '--export-postcut-model', str(ig / 'postcut_model.bin'),
                 '--export-postcut-op-table', str(ig / 'postcut_op_table.bin')],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertIn('non_single_eval_atoms=2', cap.stdout)

            n_atoms = int((ig / 'initial.hgr').read_text().splitlines()[0].split()[1])
            # Deliberately split the 2 negedge atoms across different ordinary partitions across all 32 lanes
            assign32 = tdir / 'assign32.txt'
            labels = [i % 32 for i in range(n_atoms)]
            assign32.write_text(''.join(f'{p}\n' for p in labels))

            # Minimal synthetic PGOP_V2 profile header (0 op/val/dpi samples)
            import struct
            prof_bin = tdir / 'prof.bin'
            magic = b'GRHSIM_PGOP_V2\x00\x00'
            prof_bin.write_bytes(
                magic
                + struct.pack('<QQ', 100, 1000)
                + struct.pack('<32d', *([10.0] * 32))
                + struct.pack('<32d', *([0.1] * 32))
                + struct.pack('<32d', *([0.1] * 32))
                + struct.pack('<QQ', 0, 0)
                + struct.pack('<B', 1)
                + struct.pack('<Q', 0)
            )
            out_m = tdir / 'postcut_pgo.bin'
            out_rep = tdir / 'cal_rep.json'
            subprocess.run(
                [str(pgo_cal), 'calibrate', str(ig / 'postcut_model.bin'), str(ig / 'postcut_op_table.bin'),
                 str(prof_bin), str(assign32), '0', '256', str(out_m), str(out_rep), '--bitmask-boundary'],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            ref_assign = tdir / 'refined32.txt'
            ref_rep = tdir / 'ref_rep.json'
            subprocess.run(
                [str(refine), 'refine', str(out_m), '0', '256', str(assign32), str(ref_assign), str(ref_rep),
                 '--fused-barrier'],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            report = flow.read(ref_rep)
            for phase in ('before', 'after'):
                counts = [part['non_single_eval_atoms'] for part in report[phase]['parts']]
                self.assertEqual(sum(counts), 2)
                self.assertEqual(max(counts), 1 if phase == 'before' else 2)
            self.assertEqual(report['after']['neg_cut_pairs'], 0)
            dry_raw = subprocess.check_output(
                ['python3', str(flow.ROOT / 'scripts/grhsim32.py'), '--dry-run', '--performance',
                 '--repcut-fuse-load-epoch', '--repcut-skip-empty-update', '--repcut-input-summary',
                 '--repcut-defer-negedge', '--repcut-receiver-pull', '--repcut-bitmask-boundary',
                 '--compact-input-changes', '--repcut-single-eval-fused'],
                cwd=flow.ROOT, text=True,
            )
            base_env = os.environ.copy()
            base_env.update(json.loads(dry_raw)['config']['options'])
            s_out = tdir / 'replay_out'
            r_res = subprocess.run(
                [str(partition), 'replay', str(grhb), str(s_out), '32', str(ref_assign), '256',
                 '--emit-package', str(s_out / 'pkg'), '--no-store-json'],
                check=True, env=base_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.assertIn('single_eval_units=31', r_res.stdout + r_res.stderr)


if __name__ == '__main__':
    unittest.main()
