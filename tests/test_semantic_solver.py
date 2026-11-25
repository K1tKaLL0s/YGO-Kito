"""Actual pinned SciPy solver, using explicitly synthetic public card facts."""
from copy import deepcopy
import unittest

from ygo_kito.build_contracts import BuildTask, DeckParts
from ygo_kito.build_semantics import solve_candidates,validate_counts
from ygo_kito.construction_logic import LogicTag
from tests.test_construction_binding import catalog, one_node


class SemanticSolverTests(unittest.TestCase):
    def test_from_scratch_solver_returns_independently_legal_lists(self):
        task,assets=catalog()
        result=solve_candidates(task,assets,seconds=2.,candidate_count=2)
        self.assertEqual(result['status'],'verified_list_candidates')
        self.assertGreater(result['solver_calls'],0)
        for deck in result['candidates']:
            assets.validate(task,deck)
            self.assertEqual(len(deck.main),40)
            self.assertEqual(validate_counts(task,deck,assets)[0]['actual'],40)

    def test_draft_completion_supplies_a_printed_search_target(self):
        task, assets = catalog()
        assets.rows[1]['desc'] = '①：自己主要阶段才能发动。从卡组把1只植物族怪兽加入手卡。'
        assets.rows[18]['race'] = 1024
        seed = DeckParts((1,))
        graph = one_node(LogicTag('effect', '检索'))

        unguided = solve_candidates(task, assets, candidate_count=1, skeleton=seed)
        self.assertNotIn(18, unguided['candidates'][0].main)
        result = solve_candidates(task, assets, candidate_count=5, skeleton=seed, draft_graph=graph)
        self.assertTrue(result['candidates'])
        self.assertLessEqual(result['solver_calls'], 5)
        self.assertTrue(all(18 in deck.main for deck in result['candidates']))
        for deck in result['candidates']:
            assets.validate(task, deck)

    def test_draft_prefers_supported_theme_cards_without_a_count_floor(self):
        task, assets = catalog()
        raw = task.to_dict()
        raw['goal']['constraints'].append({'id': 'requested-theme', 'zones': ['main'],
            'predicate': {'field': 'setcode', 'value': 385}, 'minimum': 1, 'maximum': 40})
        task = BuildTask.from_dict(raw)
        for row in assets.rows.values():
            row['desc'] = '①：这张卡召唤成功的场合才能发动。自己抽1张卡。'
        assets.rows[18]['setcode'] = 385
        graph = one_node(LogicTag('effect', '抽卡'))

        result = solve_candidates(task, assets, candidate_count=1, draft_graph=graph)
        deck = result['candidates'][0]
        assets.validate(task, deck)
        self.assertGreater(deck.main.count(18), 1)

    def test_explicit_infeasibility_and_no_search_budget_are_different(self):
        task,assets=catalog()
        raw=task.to_dict();raw['goal']=deepcopy(raw['goal'])
        raw['goal']['constraints'].append({'id':'absent-race','zones':['main'],
            'predicate':{'field':'race_any','value':2},'minimum':1,'maximum':40})
        impossible=BuildTask.from_dict(raw)
        result=solve_candidates(impossible,assets,seconds=2.,candidate_count=1)
        self.assertEqual(result['status'],'infeasible_declared_list_constraints')
        self.assertEqual(result['candidates'],[])
        unknown=solve_candidates(impossible,assets,seconds=0.)
        self.assertEqual(unknown['status'],'not_found_within_budget')
        self.assertEqual(unknown['solver_calls'],0)

    def test_milp_grouped_inputs_match_legacy_matrix_and_alias_limits(self):
        import numpy as np
        from scipy.sparse import coo_matrix
        from ygo_kito.build_pipeline import EXTRA_TYPES
        from ygo_kito.build_semantics import _build_milp_inputs, matches
        from ygo_kito.card_identity import rule_name_id

        task, assets = catalog()
        # Tie cards 2 and 3 under the same rule_name_id alias and enforce cross-zone limit=2
        assets.rows[3] = dict(assets.rows[3], alias=2)
        assets.limits[2] = 2
        raw = task.to_dict()
        raw['sizes'] = {**task.sizes, 'side': 1}
        raw['goal']['constraints'].append({
            'id': 'shared-set',
            'zones': ['main', 'side'],
            'predicate': {'field': 'setcode', 'value': 385},
            'minimum': 1,
            'maximum': 10,
        })
        raw['goal']['preferences'] = [
            {'id': 'prefer-draw', 'zones': ['main', 'extra'], 'predicate': {'field': 'card_ids', 'value': [2, 18]}, 'weight': 2.5}
        ]
        assets.rows[18]['setcode'] = 385
        grouped_task = BuildTask.from_dict(raw)
        seed = DeckParts(main=(1, 2), extra=(), side=(3,))

        # Legacy ungrouped construction for equivalence verification
        variables = [
            (z, c)
            for z in ('main', 'extra', 'side')
            for c in grouped_task.pool
            if z == 'side' or bool(assets.rows[c]['type'] & EXTRA_TYPES) == (z == 'extra')
        ]
        size = len(variables)
        name_counts = {}
        for i, (_, code) in enumerate(variables):
            name_counts.setdefault(rule_name_id(assets.rows, code), {})[i] = 1
        coeffs, lo, hi = [], [], []
        for z in ('main', 'extra', 'side'):
            coeffs.append({i: 1 for i, (vz, _) in enumerate(variables) if vz == z})
            lo.append(grouped_task.sizes[z])
            hi.append(grouped_task.sizes[z])
        for _, terms in sorted(name_counts.items()):
            coeffs.append(terms)
            lo.append(0)
            hi.append(assets.limits.get(_, 3))
        for item in grouped_task.goal['constraints']:
            coeffs.append({i: 1 for i, (vz, vc) in enumerate(variables)
                           if vz in item['zones'] and matches(assets.rows[vc], item['predicate'])})
            lo.append(item['minimum'])
            hi.append(item['maximum'])
        rows_i, cols_i, vals_i = [], [], []
        for r, ent in enumerate(coeffs):
            rows_i.extend([r] * len(ent))
            cols_i.extend(ent)
            vals_i.extend(ent.values())
        legacy_mat = coo_matrix((vals_i, (rows_i, cols_i)), shape=(len(coeffs), size)).tocsc()

        compiled = _build_milp_inputs(grouped_task, assets, grouped_task.pool, skeleton=seed)
        self.assertFalse(compiled['infeasible'])
        self.assertEqual(compiled['variables'], variables)
        self.assertTrue(np.array_equal(compiled['matrix'].indptr, legacy_mat.indptr))
        self.assertTrue(np.array_equal(compiled['matrix'].indices, legacy_mat.indices))
        self.assertTrue(np.allclose(compiled['matrix'].data, legacy_mat.data))
        self.assertEqual(compiled['lower'], lo)
        self.assertEqual(compiled['upper'], hi)
        self.assertIn(2, compiled['name_cols'])
        self.assertGreater(compiled['prepare_seconds'], 0.0)

        solved = solve_candidates(grouped_task, assets, skeleton=seed, candidate_count=2)
        self.assertEqual(solved['status'], 'verified_list_candidates')
        for deck in solved['candidates']:
            assets.validate(grouped_task, deck)
            alias2_total = deck.main.count(2) + deck.main.count(3) + deck.side.count(2) + deck.side.count(3)
            self.assertLessEqual(alias2_total, 2)
