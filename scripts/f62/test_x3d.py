"""Validate synchronized batch accounting without a XiangShan build."""

import copy
import os
from pathlib import Path
import tempfile
import unittest

from x3d import (CPUS, ENDPOINT, PAIRS, check_barrier, check_command, check_placement,
                 compare, copy_image, save_workers, sha256, stage_binary, summarize, worker_dir)
from x3d_reference import DEV_PAIRS, GSIM_BINARY, GSIM_PROFILE, INTERLEAVED, SCREEN


def samples(side):
    instructions, cycles, guest, ms = ENDPOINT[side]
    return [dict(cpu=c, inputs="inputs", binary=side, profile="pgo-" + side, options={}, train_slp=0,
                 instrCnt=instructions, cycleCnt=cycles, guest_cycles=guest, coremark_ms=ms,
                 events={"cycles:u": 20 + c}, peak_l3_peer_pct=100, peak_smt_peer_pct=0,
                 off_cpu_s=0.01, wall_s=40, simulation_hz=guest / 40) for c in CPUS]


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.runs = samples("grhsim")
        self.spans = [(0, 40 * 10**9)] * 8

    def test_makespan_includes_slowest_worker(self):
        self.spans[-1] = (10**6, 44 * 10**9)
        self.runs[-1].update(wall_s=43.999, simulation_hz=302645 / 43.999)
        batch = summarize("grhsim", self.runs, self.spans)
        self.assertEqual(batch["wall_s"], 44)
        self.assertEqual(batch["skew_ms"], 1)
        self.assertAlmostEqual(batch["total_khz"], 302645 * 8 / 44 / 1000)
        self.assertAlmostEqual(batch["worker_khz"], 302645 / 40 / 1000)
        self.assertEqual(batch["events"]["cycles:u"], 23.5)
        self.spans[:3] = [(10**9, 41 * 10**9)] * 3
        with self.assertRaises(ValueError):
            summarize("grhsim", self.runs, self.spans)

    def test_mixed_or_noisy_workers(self):
        for key, value in (("cpu", 0), ("inputs", "bad"), ("profile", "bad"), ("binary", "bad"),
                           ("train_slp", 1), ("options", {"use": "-O2"}), ("events", {}),
                           ("peak_smt_peer_pct", 5.1), ("off_cpu_s", -0.41), ("guest_cycles", 1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                runs = self.runs[:-1] + [{**self.runs[-1], key: value}]
                summarize("grhsim", runs, self.spans)
        with self.assertRaises(ValueError):
            summarize("gsim", self.runs, self.spans)

    def test_pair_order_threshold_and_images(self):
        batches = []
        for i, side in enumerate(PAIRS):
            b = summarize(side, samples(side), self.spans)
            b.update(inode=10 + i, before=i * 10, after=i * 10 + 5, code=side, base="fixed",
                     wall_s=[120, 40, 38, 121, 119, 41][i])
            batches.append(b)
        self.assertNotIn("above_3x", compare(batches[:1]))
        self.assertFalse(compare(batches)["above_3x"])
        batches[0]["wall_s"] = 122
        self.assertTrue(compare(batches)["above_3x"])
        for key, value in (("side", "gsim"), ("code", "gsim"), ("base", "random"), ("inode", 10),
                           ("before", 4), ("profile", "other"), ("options", {"train": "-O2"})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                mixed = copy.deepcopy(batches)
                mixed[1][key] = value
                compare(mixed)

    def test_development_pairs(self):
        batches = []
        for i, role in enumerate(DEV_PAIRS):
            batch = summarize("grhsim", samples("grhsim"), self.spans)
            batch.update(role=role, inode=10 + i, before=i * 10, after=i * 10 + 5,
                         base="fixed", code=role, binary=role, profile="pgo-" + role,
                         wall_s=[45, 51, 50, 46, 44, 49][i])
            batches.append(batch)
        result = compare(batches)
        self.assertAlmostEqual(result["delta_wall_pct"], -10)
        self.assertNotIn("above_3x", result)
        for key, value in (("side", "gsim"), ("role", "candidate"), ("profile", "other")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                mixed = copy.deepcopy(batches)
                mixed[1][key] = value
                compare(mixed)

    def test_single_threaded_verilator_batches(self):
        batches = []
        runs = samples("verilator")
        for i, seconds in enumerate([160, 158, 159]):
            b = summarize("verilator", runs, self.spans)
            b.update(inode=10 + i, before=i * 200, after=i * 200 + seconds,
                     code="verilator", base="fixed", wall_s=seconds)
            batches.append(b)
        self.assertEqual(compare(batches)["verilator"]["wall_s"], 159)
        with self.assertRaises(ValueError):
            compare(batches[:-1])
        with self.assertRaises(ValueError):
            summarize("verilator", samples("gsim"), self.spans)

    def reference_batches(self, order):
        batches = []
        for i, role in enumerate(order):
            side = "gsim" if role == "gsim" else "grhsim"
            batch = summarize(side, samples(side), self.spans)
            batch.update(inode=100 + i, before=10 * i, after=10 * i + 5,
                         base="fixed", code=role, wall_s=60 + i)
            if side == "gsim":
                batch.update(binary=GSIM_BINARY, profile=GSIM_PROFILE)
            else:
                batch.update(binary=role, profile="pgo-" + role)
                if role != side:
                    batch["role"] = role
            batches.append(batch)
        return batches

    def test_interleaved_linear_drift(self):
        batches = self.reference_batches(INTERLEAVED)
        for b in batches[1::2]:
            b["wall_s"] *= 0.6 if b["role"] == "candidate" else 2 / 3
        result = compare(batches)
        ref = result["reference"]
        self.assertNotAlmostEqual(result["delta_wall_pct"], -10)
        self.assertAlmostEqual(ref["delta_wall_pct"], -10)
        self.assertEqual([c["reference_s"] for c in ref["comparisons"]], list(range(61, 72, 2)))
        self.assertEqual(len(ref["paired_delta_wall_pct"]), 3)
        for delta in ref["paired_delta_wall_pct"]:
            self.assertAlmostEqual(delta, -10)
        self.assertAlmostEqual(ref["wall_range_pct"], 100 * 12 / 66)
        self.assertAlmostEqual(ref["max_step_pct"], 100 * 2 / 60)
        self.assertNotIn("above_3x", result)
        for key, value in (("profile", "wrong"), ("binary", "wrong")):
            mixed = copy.deepcopy(batches)
            for b in mixed[::2]:
                b[key] = value
            with self.assertRaises(ValueError):
                compare(mixed)
        for b in batches:
            if b.get("role") == "control":
                b["binary"] = "candidate"
        with self.assertRaises(ValueError):
            compare(batches)

    def test_screen_interpolates_unequal_intervals(self):
        batches = self.reference_batches(SCREEN)
        batches[1]["wall_s"] = 40
        batches[2].update(before=40, after=45, wall_s=68)
        result = compare(batches)
        ref = result["reference"]
        self.assertEqual(ref["comparisons"][0]["reference_s"], 62)
        self.assertEqual(ref["comparisons"][0]["wall_speedup"], 62 / 40)
        self.assertNotIn("delta_wall_pct", ref)
        self.assertNotIn("above_3x", result)
        with self.assertRaises(ValueError):
            compare(batches[:-1])
        with self.assertRaises(ValueError):
            compare(self.reference_batches(INTERLEAVED)[:-1])

    def test_barrier_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            tick = 10**9

            def mark(path, when):
                path.touch()
                os.utime(path, ns=(when, when))

            for cpu in CPUS:
                path = worker_dir(folder, "grhsim", cpu)
                path.mkdir(parents=True)
                mark(path / "ready", tick)
            go = folder / "barrier.go"
            spans = [(3 * tick, 40 * tick)] * 8
            mark(go, tick)
            check_barrier(folder, "grhsim", spans)
            mark(go, 2 * tick)
            check_barrier(folder, "grhsim", spans)
            mark(path / "ready", 3 * tick)
            with self.assertRaises(ValueError):
                check_barrier(folder, "grhsim", spans)
            mark(go, 3 * tick)
            with self.assertRaises(ValueError):
                check_barrier(folder, "grhsim", spans)
            go.unlink()
            with self.assertRaises(FileNotFoundError):
                check_barrier(folder, "grhsim", spans)

    def test_worker_table_by_role(self):
        def trial(hz, seconds, cycles, instructions):
            return dict(simulation_hz=hz, wall_s=seconds,
                        events={"cycles:u": cycles, "task-clock": 10, "instructions:u": instructions})

        runs = [trial(7012, 44, 47000000, 8), trial(7000, 45, 48000000, 11), trial(7090, 43, 49000000, 9)]
        workers = {("control", 2): runs, ("candidate", 2): runs[2:], ("gsim", 1): runs[:1]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "workers.tsv"
            save_workers(path, workers)
            self.assertEqual(path.read_text(), "candidate\t2\t1\t7.09\t43\t4.9\t0\n"
                             "control\t2\t3\t7.012\t44\t4.8\t3\n"
                             "gsim\t1\t1\t7.012\t44\t4.7\t0\n")
            save_workers(path, workers)
            path.write_text("edited\n")
            with self.assertRaises(ValueError):
                save_workers(path, workers)
            self.assertEqual(path.read_text(), "edited\n")

    def test_image_follows_recorded_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            stage = source / "use"
            for backend in ("gsim", "grhsim", "verilator"):
                build = stage / f"{backend}-compile"
                build.mkdir(parents=True)
                (build / "emu").write_text(backend)
                (build / "difftest-mma-worker").write_text(backend)
            manifest = stage / "binary.sha256"
            for side, backend in (("gsim", "gsim"), ("grhsim", "gsim"), ("verilator", "verilator"),
                                  ("grhsim", "grhsim")):
                with self.subTest(side=side, backend=backend):
                    original = stage / f"{backend}-compile/emu"
                    manifest.write_text(f"{sha256(original)}  {original}\n")
                    image = root / f"{side}-{backend}"
                    exe = copy_image(image, side, source)
                    self.assertEqual(exe, image / "use" / f"{backend}-compile/emu")
                    self.assertNotEqual(exe.stat().st_ino, original.stat().st_ino)
                    self.assertEqual(exe.with_name("difftest-mma-worker").read_text(), backend)
                    self.assertEqual(stage_binary(image / "use", side), (exe, sha256(original)))
            with self.assertRaises(ValueError):
                stage_binary(stage, "gsim")
            with self.assertRaises(ValueError):
                stage_binary(stage, "verilator")
            original.write_text("changed")
            with self.assertRaises(ValueError):
                copy_image(root / "bad-hash", "grhsim", source)
            manifest.write_text(f"{sha256(original)}  {source}/train/grhsim-compile/emu\n")
            with self.assertRaises(ValueError):
                stage_binary(stage, "grhsim")

    def test_identical_development_profiles_require_separate_records(self):
        batches = []
        for i, role in enumerate(DEV_PAIRS):
            batch = summarize("grhsim", self.runs, self.spans)
            batch.update(role=role, binary=role, code=role, base="fixed",
                         before=2*i, after=2*i+1, inode=10+i)
            batches.append(batch)
        with self.assertRaises(ValueError):
            compare(batches)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = {"order": DEV_PAIRS}
            for i, role in enumerate(DEV_PAIRS[:2], 1):
                source = root / role
                plan[role] = str(source)
                backend = "grhsim" if role == "candidate" else "gsim"
                exe = source / "train" / f"{backend}-compile/emu"
                exe.parent.mkdir(parents=True)
                exe.write_text(role)
                (source / "train/binary.sha256").write_text(f"{sha256(exe)}  {exe}\n")
                pgo = source / "pgo"
                pgo.mkdir()
                for name in ("train.log", "train.profraw", "default.profdata"):
                    (pgo / name).write_text("identical")
                run = worker_dir(root / f"{i:02}-{role}", "grhsim", 0)
                run.mkdir(parents=True)
                (run / "inputs.sha256").write_text(
                    "sha  coremark-2-iteration.bin\nsha  riscv64-nemu-interpreter-so\nsha  XiangShan.ini\n")
                (pgo / "train.time").write_text(
                    f'Command being timed: "taskset -c 2 {exe} -i coremark-2-iteration.bin '
                    f'--diff riscv64-nemu-interpreter-so --dramsim3-ini XiangShan.ini '
                    f'-b 0 -e 0 --dramsim3-outdir {pgo}"\nExit status: 0\n')
            compare(batches, root, plan)
            with self.assertRaises(ValueError):
                compare(batches, root, {**plan, "control": plan["candidate"]})
            command = (pgo / "train.time").read_text()
            (pgo / "train.time").write_text(command.replace("control", "candidate"))
            with self.assertRaises(ValueError):
                compare(batches, root, plan)
            (pgo / "train.time").write_text(command)
            (pgo / "train.profraw").unlink()
            (pgo / "train.profraw").hardlink_to(root / "candidate/pgo/train.profraw")
            with self.assertRaises(ValueError):
                compare(batches, root, plan)

    def test_frozen_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            files = ["xs/coremark-2-iteration.bin", "xs/riscv64-nemu-interpreter-so", "dram/XiangShan.ini"]
            (run / "inputs.sha256").write_text("".join(f"sha  {p}\n" for p in files))
            cmd = (f'Command being timed: "emu -i {files[0]} --diff {files[1]} --dramsim3-ini {files[2]} '
                   f'-b 0 -e 0 --dramsim3-outdir {run}"\nExit status: 0\n')
            (run / "time.txt").write_text(cmd)
            check_command(run, "emu")
            for old in [*files, "emu -i", "-b 0", "Exit status: 0"]:
                with self.subTest(old=old), self.assertRaises(ValueError):
                    (run / "time.txt").write_text(cmd.replace(old, "other"))
                    check_command(run, "emu")

    def test_affinity_and_code_placement(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "emu"
            exe.touch()
            code = f"1000-2000 r-xp 00000100 00:00 {exe.stat().st_ino} {exe}"
            snaps = [[dict(cpu=c, affinity=[c], pid=100 + c, time_ns=t, threads=1, code=code,
                           numa="1000 bind:0 N0=12") for c in CPUS] for t in (1, 2, 3)]
            self.assertEqual(check_placement(snaps, exe, self.spans)["base"], "0xf00")
            for key, value in (("affinity", [1, 2]), ("threads", 2), ("pid", 123),
                               ("time_ns", -1), ("time_ns", 1), ("numa", "1000 bind:0 N1=12")):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    bad = copy.deepcopy(snaps)
                    bad[1][2][key] = value
                    check_placement(bad, exe, self.spans)


if __name__ == "__main__":
    unittest.main()
