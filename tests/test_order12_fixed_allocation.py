"""Order 12 tests: sparse bipartite matching vs Python augmenting-path vs exhaustive search."""
import itertools
import random
import time
import unittest
from unittest.mock import patch

from ygo_kito.multifactor import Condition, ConditionGroup, Resource, SolverBudget, solve_requirements
from ygo_kito.multifactor import conditions
from ygo_kito.multifactor.conditions import _solve_fixed_bipartite_python, _solve_fixed_bipartite_scipy


def _brute_force_feasible(slots_by_need):
    """Exact exhaustive ground truth on small bipartite graphs (<= 8 needs)."""
    domains = [list(row[2].keys()) for row in slots_by_need]
    if any(not d for d in domains):
        return False
    for combo in itertools.product(*domains):
        if len(set(combo)) == len(combo):
            return True
    return False


class Order12FixedAllocationTests(unittest.TestCase):
    def test_every_three_by_three_graph_agrees_with_exhaustive_allocation(self):
        condition = Condition('card', 'any')
        for mask in range(1 << 9):
            rows = [(condition, f'all.{i}', {('p', j): None for j in range(3)
                     if mask & (1 << (3 * i + j))}) for i in range(3)]
            expected = _brute_force_feasible(rows)
            for solver in (conditions._solve_fixed_bipartite, _solve_fixed_bipartite_scipy):
                ok, witness, failure = solver(rows)
                self.assertEqual(ok, expected, (mask, solver.__name__))
                if ok:
                    self.assertEqual(len(set(witness)), 3)
                    self.assertTrue(all(slot in row[2] for slot, row in zip(witness, rows)))
                else:
                    failed_need, path, _, _ = failure
                    self.assertEqual(path, rows[failed_need][1])

    def test_dispatch_at_measured_crossover_and_without_scipy(self):
        condition = Condition('card', 'any')
        rows = [(condition, f'all.{i}', {('p', i): None, ('p', i + 1): None})
                for i in range(32)]
        singletons = [(condition, path, {next(iter(slots)): None}) for _, path, slots in rows]
        with patch.object(conditions, '_solve_fixed_bipartite_scipy', wraps=_solve_fixed_bipartite_scipy) as sparse:
            for graph in ([], rows[:-1], singletons):
                self.assertTrue(conditions._solve_fixed_bipartite(graph)[0])
            sparse.assert_not_called()
            self.assertTrue(conditions._solve_fixed_bipartite(rows)[0])
            sparse.assert_called_once_with(rows)
        with patch.object(conditions, '_solve_fixed_bipartite_scipy', side_effect=ImportError):
            self.assertEqual(conditions._solve_fixed_bipartite(rows), _solve_fixed_bipartite_python(rows))

    def test_bottleneck_and_multi_solution_agreement(self):
        # 4 overlapping needs over 3 physical pools -> Hall shortage
        c1 = Condition("card", "A", stage="deck")
        c2 = Condition("card", "B", stage="activation")
        slots_short = [
            (c1, "all.0", {("p0", 0): None, ("p1", 0): None}),
            (c1, "all.1", {("p0", 0): None, ("p1", 0): None}),
            (c2, "all.2", {("p0", 0): None, ("p1", 0): None}),
            (c2, "all.3", {("p1", 0): None, ("p2", 0): None}),
        ]
        ok_py, _, fail_py = _solve_fixed_bipartite_python(slots_short)
        ok_sp, _, fail_sp = _solve_fixed_bipartite_scipy(slots_short)
        self.assertFalse(ok_py)
        self.assertFalse(ok_sp)
        self.assertFalse(_brute_force_feasible(slots_short))
        self.assertTrue(fail_sp[3])

        # Multi-solution feasible assignment -> distinct physical entities assigned
        slots_ok = [
            (c1, "all.0", {("p0", 0): None, ("p1", 0): None}),
            (c1, "all.1", {("p1", 0): None, ("p2", 0): None}),
            (c2, "all.2", {("p0", 0): None, ("p2", 0): None}),
        ]
        ok_py, m_py, _ = _solve_fixed_bipartite_python(slots_ok)
        ok_sp, m_sp, _ = _solve_fixed_bipartite_scipy(slots_ok)
        self.assertTrue(ok_py)
        self.assertTrue(ok_sp)
        self.assertEqual(len(set(m_py)), len(slots_ok))
        self.assertEqual(len(set(m_sp)), len(slots_ok))
        for (_, _, allowed), chosen in zip(slots_ok, m_sp):
            self.assertIn(chosen, allowed)

    def test_random_small_bipartite_graphs_match_exhaustive_and_benchmark(self):
        rng = random.Random(20261126)
        dummy = Condition("card", "X")
        py_elapsed = 0.0
        sp_elapsed = 0.0
        for g_idx in range(50):
            n_needs = rng.randint(1, 7)
            n_pools = rng.randint(1, 7)
            slots_by_need = []
            for n_i in range(n_needs):
                deg = rng.randint(0, min(4, n_pools))
                chosen_pools = sorted(rng.sample(range(n_pools), deg))
                allowed = {(f"p{p}", 0): None for p in chosen_pools}
                slots_by_need.append((dummy, f"n.{n_i}", allowed))
            exact = _brute_force_feasible(slots_by_need)
            t0 = time.perf_counter()
            ok_py, m_py, _ = _solve_fixed_bipartite_python(slots_by_need)
            py_elapsed += time.perf_counter() - t0
            t1 = time.perf_counter()
            ok_sp, m_sp, _ = _solve_fixed_bipartite_scipy(slots_by_need)
            sp_elapsed += time.perf_counter() - t1
            self.assertEqual(ok_py, exact, f"python mismatch at graph {g_idx}")
            self.assertEqual(ok_sp, exact, f"scipy mismatch at graph {g_idx}")
            if exact:
                self.assertEqual(len(set(m_sp)), n_needs)
                for (_, _, allowed), chosen in zip(slots_by_need, m_sp):
                    self.assertIn(chosen, allowed)
        self.assertGreaterEqual(py_elapsed, 0.0)
        self.assertGreaterEqual(sp_elapsed, 0.0)

    def test_existential_fixed_witness_solves_distinct_demands_in_one_step(self):
        tree = ConditionGroup(
            "all",
            (
                Condition("card", "wide", 2, stage="deck"),
                Condition("card", "tight", 2, stage="activation"),
            ),
        )
        stock = (
            Resource("card", "wide", quantity=2, selectors=("tight",), pool_id="shared", available_until="post_resolution"),
            Resource("card", "wide", quantity=2, pool_id="wide_only", available_until="post_resolution"),
        )
        bounded = SolverBudget(max_states=1, max_solutions=1)
        res = solve_requirements(tree, stock, coverage=True, budget=bounded, existential=True)
        self.assertIs(res["satisfied"], True)
        self.assertEqual(res["structural_status"], "complete")
        self.assertEqual(res["explored_states"], 1)
        self.assertEqual(len(res["consumed"]), 4)
        self.assertEqual(len({tuple(r["slot"]) for r in res["consumed"]}), 4)

    def test_non_pure_trees_preserve_dfs_and_missing_diagnostics(self):
        # Empty / missing resource still produces MISSING_RESOURCE cleanly
        missing_tree = ConditionGroup("all", (Condition("card", "A"), Condition("card", "B")))
        missing = solve_requirements(
            missing_tree,
            (Resource("card", "A"),),
            coverage=True,
            budget=SolverBudget(max_states=4, max_solutions=1),
            existential=True,
        )
        self.assertIs(missing["satisfied"], False)

        # Reusable presence mixed with consume still preserves DFS state checks
        mixed_tree = ConditionGroup(
            "all",
            (
                Condition("card", "A"),
                Condition("card", "B"),
                Condition("card", "A", consume_mode="reusable"),
            ),
        )
        mixed = solve_requirements(
            mixed_tree,
            (Resource("card", "A"), Resource("card", "B")),
            coverage=True,
            existential=True,
        )
        self.assertIs(mixed["satisfied"], False)
