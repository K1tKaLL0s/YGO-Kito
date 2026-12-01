import json
from pathlib import Path
import random
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from axis_cognition.replay_pipeline import aligned_seat_actions
from axis_cognition.replay_source_groups import partition_replay_seats


class ReplaySourceTests(unittest.TestCase):
    def test_related_sources_link_before_splitting_and_masks_survive(self):
        def deck(cards, **extra):
            return dict(main=[[c, 1] for c in cards], extra=[], **extra)
        def replay(key, decks):
            return dict(status='ok', replay_sha256=key, path=key+'.yrp', decks=decks)
        a = list(range(1, 41))
        b = list(range(51, 91))
        c = list(range(101, 141))
        records = [replay('first', [deck(a), deck(b)]),
                   replay('alias', [deck([9001, *a[1:]])]),
                   replay('removed', [deck(b[:-2])]),
                   replay('variant', [deck(c)]),
                   replay('compare', [deck(range(151,191), side=[])]),
                   replay('unknown', [deck(range(201,241))])]
        store = {c: SimpleNamespace(alias=0, archetype_setcodes=()) for c in range(1,240)}
        store[9001] = SimpleNamespace(alias=1, archetype_setcodes=())
        links = [dict(kind='variant', left='yrp:removed:0', right='yrp:variant:0'),
                 dict(kind='comparison', left='yrp:variant:0', right='yrp:compare:0')]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'decks.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE decks (identity TEXT UNIQUE)')
                db.execute('INSERT INTO decks VALUES(?)', (json.dumps([[[v,1] for v in a], []], separators=(',', ':')),))
            before = path.read_bytes()
            rows = partition_replay_seats(records, store, rng=random.Random(1), links=links,
                holdout_names=['first.yrp'], deck_index=path)
            self.assertEqual(path.read_bytes(), before)
        groups = {r['record_id']: r for r in rows}
        known = [r for r in rows if r['match_id'] != 'unknown']
        self.assertEqual(len({r['source_group_id'] for r in known}), 1)
        self.assertEqual({r['split'] for r in known}, {'reserved'})
        self.assertEqual(groups['yrp:unknown:0']['split'], 'train')
        self.assertEqual(groups['yrp:unknown:0']['unknown_cards'], [240])
        self.assertFalse(groups['yrp:alias:0']['observed']['side'])
        self.assertTrue(groups['yrp:compare:0']['observed']['side'])
        self.assertEqual(groups['yrp:alias:0']['index_row'], groups['yrp:first:0']['index_row'])
        self.assertEqual(groups['yrp:alias:0']['index_row'], 1)
        with self.assertRaisesRegex(ValueError, 'two observed seats'):
            partition_replay_seats(records, store, rng=random.Random(1),
                links=[dict(kind='comparison', left='absent', right='yrp:first:0')])

    def test_aligned_native_window_and_ineligible_replay(self):
        from tests.test_coordinator_work import episode
        from ygo_kito.build_contracts import digest

        game = episode(summoned=100)
        version = game['steps'][0]['request'].to_dict()['context']['versions']
        scope = dict(period_id='2022-07', versions=version, resources=game['_private_audit']['resources'])
        result = aligned_seat_actions(game, **scope)
        self.assertEqual(result['status'], 'aligned', result)
        window, = result['windows']
        self.assertIn(window['supervision']['action_id'], {a['action_id'] for a in window['input']['legal_actions']})
        self.assertTrue(window['supervision']['settlement_observed'])
        self.assertNotIn('seed', json.dumps(window['input']))
        self.assertNotIn('selection_key', json.dumps(window))
        self.assertEqual(aligned_seat_actions({'status':'ok', 'response_frame_count':2}, **scope)['windows'], [])
        self.assertEqual(aligned_seat_actions(game, **dict(scope, versions=dict(version, core='other')))['windows'], [])
        game['_private_audit']['responses'][0]['action_id'] = 'different-action'
        game['summary']['native_trace_sha256'] = digest(game['_private_audit'])
        game['summary']['trajectory_sha256'] = digest(game['_private_audit']['responses'])
        self.assertEqual(aligned_seat_actions(game, **scope)['reason'], 'action_differs_from_native_response')
