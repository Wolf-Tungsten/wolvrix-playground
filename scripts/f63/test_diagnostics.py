"""Small checks for the attribution and coverage accounting conventions."""

from collections import Counter, defaultdict
from pathlib import Path
import tempfile
import unittest

from build_cost import peak
from coverage import density, frequency, guard, scan
from demand import ALWAYS, NEVER, Demand, Node, all_uses, alternative, choose, data_index
from demand_report import check_history, disabled, enabled, publisher
from flow import Graph, Op, Slot, candidates, chain_lengths
from flow_report import histogram, planes
from flow_sites import resolve, site_class
from instrument import observe, slot_number
from native_check import timing
from region_instrument import cell_index
from region_report import bands, propagate, windows
from regions import Boundary, Graph as RegionGraph, Node as RegionNode, partition, private
from samples import category, family, PREFIX


class Regions(unittest.TestCase):
    def test_private_fanout_and_mixed_exit(self):
        g = RegionGraph()
        g.nodes = [RegionNode((17,), False, False) for _ in range(4)]
        for v, dst in ((101, (1,)), (102, (1, 2)), (103, (1, 3))):
            g.bound[v] = Boundary(0, dst, str(v), False)
            g.nodes[0].outputs.append(v)
            for t in dst:
                g.nodes[t].wakes.add(v)
                g.nodes[t].pred.add(0)
                g.nodes[0].succ.add(t)
        self.assertEqual(private(g, {0, 1}), [101])
        self.assertEqual(private(g, {0, 1, 2}), [101, 102])
        g.nodes[2].event = (18,)
        self.assertEqual(partition(g, {0, 1, 2}, 4, "early"), [[0, 1]])
        self.assertEqual(g.reason(0), "pure")
        g.nodes[1].wakes.remove(101)
        self.assertEqual(g.reason(0), "cut")
        g.bound[101].phase = True
        self.assertEqual(g.reason(0), "phase")
        g.nodes[0].reads = True
        self.assertEqual(g.reason(0), "state_read")

    def test_ordered_window_cannot_cross_an_input_or_reader(self):
        candidates = Counter({(0, 3): 1})
        pred, succ = defaultdict(set, {3: {0, 2}}), defaultdict(set, {0: {1, 3}})
        self.assertEqual(windows(candidates, pred, succ, 4), [])
        pred[3], succ[0] = {0, 1}, {2, 3}
        self.assertEqual(windows(candidates, pred, succ, 4), [[0, 3]])
        candidates[(0, 2, 3)] = 2
        self.assertEqual(windows(candidates, pred, succ, 2), [[0, 3]])
        self.assertEqual(windows(candidates, pred, succ, 3), [[0, 2, 3]])

    def test_visit_forwarding_keeps_sleeping_producer(self):
        series = {1: 0b100, 2: 0b010, 3: 0b001}
        edges = {1: {2}, 2: {3}, 3: set()}
        self.assertEqual(propagate([1, 2, 3], series, edges), {1: 4, 2: 6, 3: 7})
        self.assertEqual(series[3], 1)
        with self.assertRaises(ValueError):
            propagate([1, 2], series, edges)

    def test_density_excludes_idle_and_reentry(self):
        for width in range(2, 33):
            # One round per cardinality, and an extra idle slot beyond the mask.
            masks = [sum(1 << n for n in range(i + 1, width + 1)) for i in range(width)]
            touched = (1 << (width + 1)) - 1
            result = bands(masks, touched)
            self.assertEqual(sum(result.values()), touched)
            for n in range(width + 1):
                label = ("full" if n == width else "dense" if 4 * n >= 3 * width else
                         "half" if 2 * n >= width else "sparse" if n else "zero")
                self.assertTrue(result[label] & (1 << n))
            self.assertEqual(bands(masks, touched >> 1)["full"], 0)

    def test_row_cell_resolution(self):
        self.assertEqual(cell_index("static_cast<std::size_t>(p.f1 + 18ULL) - 2U", {1: 7}), 23)
        self.assertEqual(cell_index("129", {}), 129)
        with self.assertRaises(ValueError):
            cell_index("offset + 3", {})


class Observability(unittest.TestCase):
    def setUp(self):
        g = self.graph = Demand()
        g.fire = 1000
        g.nodes = [Node(i, True, True) for i in range(4)]
        g.cells = {10: 100, 11: 101, 12: 102}
        g.owners = {10: 0, 11: 0, 12: 2, 20: 1}
        self.n = g.nodes[3]
        self.n.wakes.update(g.cells)

    def test_all_users_must_be_blocked(self):
        a = (frozenset({10}),)
        b = (frozenset({11}),)
        self.assertEqual(all_uses(a, NEVER), NEVER)
        self.assertEqual(all_uses(a, ALWAYS), a)
        self.assertEqual(all_uses(a, b), (frozenset({10, 11}),))
        self.assertEqual(choose(alternative(a, b), {11}), b[0])
        self.assertEqual(all_uses(a, (frozenset({-10}),)), NEVER)
        self.assertEqual(all_uses(a, (frozenset(range(4)),)), NEVER)

    def test_mask_and_address_are_not_write_data(self):
        self.assertEqual(data_index(65537, 3), 2)
        self.assertEqual(data_index(65542, 3), -1)
        self.n.ops = [(65540, 128, (), (1000, 10, 25, 26, 27), False)]
        proof = self.graph.proof(self.n, False)
        self.assertEqual(proof[26], (frozenset({10}),))
        self.assertTrue(all(proof[v] == NEVER for v in (10, 25, 27)))
        self.n.ops.append((65543, 256, (), (1000, 26), False))
        self.assertEqual(self.graph.proof(self.n, True)[26], NEVER)

    def test_published_input_and_alternate_arm(self):
        self.n.ops = [(34, 32, (31,), (10, 20, 21), True)]
        self.n.outputs = [31]
        p = self.graph.proof(self.n, True)
        self.assertEqual(p[20], (frozenset({10}),))
        self.assertEqual(p[21], (frozenset({-10}),))
        self.assertEqual(p[10], NEVER)
        self.assertEqual(self.graph.proof(self.n, False)[20], NEVER)
        self.graph.excluded.add(10)
        self.assertEqual(self.graph.proof(self.n, True)[20], NEVER)

    def test_all_remote_readers_and_strictly_prior_control(self):
        g = self.graph
        g.nodes[1].outputs = [20]
        g.nodes[1].ops = [(17, 36, (20,), (80, 81), True)]
        g.readers[20] = (3,)
        self.n.ops = [(65537, 128, (), (1000, 10, 20), False)]
        self.assertEqual(len(list(g.analyze(False))), 1)
        g.readers[20] = (2, 3)
        self.assertEqual(list(g.analyze(False)), [])
        g.readers[20] = (3,)
        self.n.ops = [(65537, 128, (), (1000, 12, 20), False)]
        self.assertEqual(list(g.analyze(False)), [])
        self.n.ops = [(65537, 128, (), (1000, 10, 20), False)]
        g.external.add(20)
        self.assertEqual(list(g.analyze(False)), [])

    def test_refresh_on_an_unscheduled_edge(self):
        # Clock levels 0 0 0 1 1 0. No original visit on the rising edge.
        gate = Counter(edge_first_low=1, edge_ll=2, edge_lh=1, edge_hh=1, edge_hl=1,
                       marked=2, added=1, dirty=1, toggles=2, signals=2, absent=1)
        h = Counter(ll=2, hh=1, hl=1)
        self.assertEqual(disabled(h), 3)
        self.assertEqual(enabled(h), 1)
        self.assertEqual(publisher(gate, h, 6)["lh"], 1)
        with self.assertRaises(ValueError):
            publisher(gate, h, 7)
        with self.assertRaises(ValueError):
            check_history(Counter(first_low=1, lh=2))


class Diagnostics(unittest.TestCase):
    def test_build_memory_peak(self):
        with tempfile.TemporaryDirectory() as folder:
            stage = Path(folder)
            limits = (f"path\tscope1\nmemory.max\t{140 * 2**30}\nmemory.swap.max\t0\n"
                      "memory.events\tmax 0\nmemory.events\toom 0\n"
                      "memory.events\toom_kill 0\nmemory.events\toom_group_kill 0\n")
            (stage / "cgroup.before.tsv").write_text(limits + "memory.peak\t1024\n")
            after = stage / "cgroup.after.tsv"
            data = limits + "memory.peak\t8192\n"
            after.write_text(data)
            scopes = set()
            self.assertEqual(peak(stage, scopes), 8192)
            with self.assertRaises(ValueError):
                peak(stage, scopes)
            for old, new in (("max 0", "max 1"), ("oom_kill 0", "oom_kill 1"),
                             ("scope1", "scope2"), ("8192", "512")):
                after.write_text(data.replace(old, new))
                with self.assertRaises(ValueError):
                    peak(stage, set())

    def test_native_timing(self):
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / "build.time"
            for elapsed, seconds in (("6:59.23", 419.23), ("1:02:03", 3723)):
                data = (f"\tElapsed (wall clock) time (h:mm:ss or m:ss): {elapsed}\n"
                        "\tMaximum resident set size (kbytes): 100\n")
                log.write_text(data + "\tExit status: 0\n")
                self.assertEqual(timing(log), {"wall_s": seconds, "peak_rss_kib": 100})
                log.write_text(data + "\tExit status: 2\n")
                with self.assertRaises(ValueError):
                    timing(log)

    def test_observation_placement(self):
        self.assertEqual(slot_number(16, 128), 135)
        with self.assertRaises(ValueError):
            slot_number(1, 3)
        text = "grh_storage_0[2] = grh_storage_0[3] == grh_storage_0[4];"
        self.assertEqual(observe(text, {2, 3}, False),
                         "grh_storage_0[2] = d26Read(grh_storage_0[3]) == grh_storage_0[4];")

    def test_private_layout(self):
        g = Graph()
        for n in (0, 1, 2):
            g.nodes[n] = Slot(n * 8, (), -1, 0, False, False, False)
        g.one.update(range(20))
        for v in (1, 2, 3, 4):
            a = (v - 1) // 2
            g.cells[v] = v
            g.bound[v] = a, (a + 1,), 0
            g.nodes[a + 1].wakes.add(v)
            g.defs[v] = Op(a, 17, (10, 11), v, 1)
            g.users[v] = [(Op(a + 1, 17, (v, 12), v + 2, 1), 0)]
        self.assertEqual(g.reason(1), "eligible")
        self.assertEqual(list(candidates(g, set(g.cells), False)), [[(1, 3), (2, 4)]])
        g.users[1].insert(0, (Op(1, 17, (1, 12), 18, 1), 0))
        self.assertEqual(chain_lengths(g, set(g.cells))[1], 2)
        g.nodes[1].pending = True
        self.assertEqual(g.reason(1), "wakeup")
        g.nodes[1].unsafe = True
        self.assertEqual(g.reason(1), "state")
        g.bound[1] = (0, (1, 2), 0)
        self.assertEqual(g.reason(1), "fanout")
        g.nodes[1].event = (9,)
        self.assertEqual(g.reason(1), "phase")

    def test_shared_source_resolution(self):
        params = {4: {0: {3, 5}}}
        self.assertEqual(resolve("static_cast<std::size_t>(p.f0 + 6ULL)", 4, params), {9, 11})
        self.assertEqual(resolve("static_cast<std::size_t>(p.f0) - 1U", 4, params), {2, 4})
        self.assertEqual(site_class({3, 5}, {3: "packed"}), "mixed")
        self.assertEqual(site_class({3, 5}, {3: "packed", 5: "packed"}), "packed")

    def test_round_histogram(self):
        self.assertEqual(histogram([0b101, 0b100], 0b1111), {"n00": 2, "n01": 1, "n02": 1})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "planes"
            path.write_bytes(b"".join(v.to_bytes(512, "little") for v in (2, 8, 1, 0)))
            self.assertEqual(list(planes(path, 4097, 2)), [2 | 1 << 4096, 8])
            with self.assertRaises(ValueError):
                list(planes(path, 4096, 2))

    def test_mask_family(self):
        for arg, name in (("unsigned int", "mask32"), ("unsigned long", "mask64")):
            self.assertEqual(family(PREFIX + f"compute_shared_mask_17({arg}, P*)"), name)
        self.assertEqual(family(PREFIX + "compute_shared_sparse_1(unsigned int, P*)"), "other_shared")
        self.assertEqual(family("SSimTop::subStep42()"), "subStep")

    def test_exclusive_line(self):
        self.assertEqual(category("const auto activeByte = active_[3];", "batch"), "byte_test")
        self.assertEqual(category("compute_shared_mask_1(pendingByte, p);", "batch"), "call")
        self.assertEqual(category("active_[3] |= -change_bit;", "mask32"), "activity")
        self.assertEqual(category("", "mask64"), "unmapped")

    def test_guard_does_not_count_multi_bit_as_slot(self):
        self.assertEqual(guard("if ((pendingByte & 128U) != 0) {", ""), "slot")
        self.assertIsNone(guard("if ((pendingByte & 15U) != 0) {", ""))
        self.assertEqual(guard("if (change_bit) {", "grh_state_1[2] = next;"), "state_change")
        self.assertEqual(guard("if (change_bit) {", "grh_storage_0[3] = next;"), "value_change")

    def test_density_thresholds(self):
        self.assertEqual(density(0, 0), "unused")
        self.assertEqual(density(3, 5), "[1,2)")
        self.assertEqual(density(3, 6), "[2,4)")
        self.assertEqual(density(1, 16), "[16,64]")

    def test_guard_thresholds(self):
        self.assertEqual(frequency(1, 9), "low")
        self.assertEqual(frequency(1, 8), "middle")
        self.assertEqual(frequency(9, 1), "high")

    def test_count_loop_exit_per_invocation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "grhsim_SimTop_tu0.cpp"
            path.write_text("void GrhSIM_SimTop::Impl::compute_shared_mask_27(unsigned grh_m)\n"
                            "{\n    do {\n        const auto& p = grh_rows[bit];\n"
                            "    } while (grh_m);\n}\n")
            masks = {}
            scan(path, {2: 4, 4: 11}, {5: [(0, 7), (1, 4)]}, {27: 4}, masks, defaultdict(Counter), {})
            self.assertEqual(masks, {27: ("u32", 4, 11)})
            with self.assertRaises(ValueError):
                scan(path, {2: 4, 4: 11}, {5: [(0, 7), (1, 5)]}, {27: 4}, {}, defaultdict(Counter), {})


if __name__ == "__main__":
    unittest.main()
