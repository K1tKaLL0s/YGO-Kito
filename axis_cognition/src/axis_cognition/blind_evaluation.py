"""Blind open-axis discovery and independent, caller-specified unit evaluation."""
import argparse
from collections import Counter
from copy import copy
import json
from pathlib import Path

from .contracts import AxisContractError, QuantityState
from .input_isolation import project_natural_input
from .matching import match_predicted_axes


def _card(code):
    return int(str(code).removeprefix('card:'))


def _branch(row):
    if 'producer_card' in row:
        return ('link', _card(row['producer_card']), _card(row['consumer_card']), row['relation_kind'])
    return ('summon', _card(row['card_id']), row['summon_kind'])


def _prediction(axis):
    package = axis.get('d1_stratification', {})
    route = package.get('minimal_route', {})
    roles = [(_card(r['card_id']), r['role']) for r in route.get('required_members', ())]
    for kind, role in [('alternate_starters', 'alternate_starter'), ('enhancers', 'enhancer')]:
        roles.extend((_card(r['card_id']), role) for r in package.get(kind, ()))
    return dict(members=Counter(set(map(_card, axis['members']))),
        copies=Counter({_card(k): v for k, v in package.get('actual_investment', {}).items()}),
        branches=Counter(set(_branch(r) for r in [*route.get('route_steps', ()), *route.get('summon_routes', ())])),
        functions=Counter([axis['derived_function']]), roles=Counter(set(roles)))


def _review(target):
    reviewed = {'members': Counter(set(map(_card, target['verified_route_members'])))}
    if target.get('actual_copies') is not None:
        counts = target['actual_copies']
        if any(type(n) is not int or n < 0 for n in counts.values()):
            raise AxisContractError('reviewed copy counts must be nonnegative integers')
        reviewed['copies'] = Counter({_card(k): v for k, v in counts.items()})
    if target.get('branches') is not None:
        reviewed['branches'] = Counter(set(map(_branch, target['branches'])))
    if target.get('goal') is not None:
        reviewed['functions'] = Counter([target['goal']])
    if target.get('roles') is not None:
        reviewed['roles'] = Counter({(_card(k), role): 1 for k, role in target['roles'].items()})
    return reviewed


def _rank_hits(axes, targets):
    """Exact-member recall@K and MRR with missed reviewed targets in the denominator."""
    remaining = Counter(frozenset(map(_card, t["verified_route_members"])) for t in targets)
    hits = Counter(reviewed_targets=len(targets))
    for rank, candidate in enumerate(axes, 1):
        members = frozenset(map(_card, candidate["members"]))
        if remaining[members]:
            remaining[members] -= 1
            hits.update(exact_hits=1, reciprocal_rank_sum=1 / rank)
    return hits


def _rank_summary(count):
    targets = count["reviewed_targets"]
    return dict(reviewed_targets=targets, exact_hits=count["exact_hits"],
                exact_member_recall=count["exact_hits"] / targets if targets else None,
                exact_member_mrr=count["reciprocal_rank_sum"] / targets if targets else None)


def _measure(axes, targets, exhaustive):
    # Match by members alone. A mistaken function or role is itself a measured error.
    gold = {t['target_id']: _review(t) for t in targets}
    predicted = {a['candidate_id']: _prediction(a) for a in axes}
    if len(gold) != len(targets) or len(predicted) != len(axes):
        raise AxisContractError('duplicate reviewed or predicted axis identity')
    def units(items):
        return [dict(unit_id=key, members=list(value['members'])) for key, value in items.items()]
    matched = match_predicted_axes(units(predicted), units(gold))
    pairs = {p['gold_id']: p['pred_id'] for p in matched['matched_pairs']}
    result = {k: Counter() for k in ('members', 'copies', 'branches', 'functions', 'roles')}
    for key, annotated in gold.items():
        pred = predicted.get(pairs.get(key), {})
        for grain, expected in annotated.items():
            actual = pred.get(grain, Counter())
            result[grain].update(reviewed_axes=1, tp=(expected & actual).total(),
                                 fp=(actual - expected).total(), fn=(expected - actual).total())
    if exhaustive:
        for key in matched['unmatched_pred_ids']:
            for grain, counts in predicted[key].items():
                result[grain]['fp'] += counts.total()
    return result


def evaluate_blind_cases(runtime, cases, *, seen_source_groups, seen_mechanism_groups, top_k=10):
    """Call the release on natural inputs only. Gold fields are read after inference.

    Use SampleRecord queries. Holdout rows also carry mechanism_group_id.
    Optional gold actual_copies, branches, roles represent independently reviewed
    amounts, link/summon facts and card roles. A missing field masks that grain.
    """
    if type(top_k) is not int or top_k < 1:
        raise AxisContractError('positive top_k is required')
    rule = copy(runtime)
    rule.scorer = None
    totals = {}
    ranking = {}
    natural_hits = Counter()
    backends = {}
    unit_status = Counter()
    samples = set()
    held_sources, held_mechanisms = set(), set()
    seen_source_groups, seen_mechanism_groups = set(seen_source_groups), set(seen_mechanism_groups)
    for row in cases:
        source, mech = row['source_group_id'], row['mechanism_group_id']
        if (not source or not mech or source in seen_source_groups or mech in seen_mechanism_groups
                or row['split'] not in ('test', 'frozen_regression') or row['sample_id'] in samples):
            raise AxisContractError('blind evaluation needs independent, uniquely identified held-out samples')
        samples.add(row['sample_id'])
        held_sources.add(source)
        held_mechanisms.add(mech)
        natural = project_natural_input(row)
        q = natural['query']
        deck = q['deck']
        if deck.get('main') is None or deck.get('extra') is None or deck.get('unknown_cards'):
            raise AxisContractError('blind scoring requires observed Main/Extra and known card identities')
        inventory = Counter(map(_card, [*deck['main'], *deck['extra']]))
        banlist = natural['versions'].get('banlist')
        if q['task_mode'] == 'unit_evaluation':
            unit = q['requested_unit']
            unit_status['samples'] += 1
            verdict = runtime.assess_unit(unit['members'], q['goal'], receiver_deck=dict(inventory),
                                         state_flags=q.get('state'), banlist_section=banlist)
            unit_status['status_' + verdict['status']] += 1
            expected = row['supervision'].get('expected_unit_status')
            if expected is not None:
                unit_status.update(reviewed=1, correct=int(expected == verdict['status']))
            continue
        if q['task_mode'] != 'open_discovery':
            raise AxisContractError('blind evaluation supports open discovery and given-unit evaluation')
        if q['scope'] != 'deck_only':
            raise AxisContractError('blind deck discovery requires deck_only scope')
        quantities = QuantityState.from_dict(q['quantities']) if q.get('quantities') else None
        options = dict(top_k=top_k, scope=q['scope'], banlist_section=banlist, use_cache=False,
                       include_natural_candidates=True, quantities=quantities, state_flags=q.get('state'))
        outputs = {name: model.analyze_deck(dict(inventory), **options)
                   for name, model in [('rules', rule), ('release', runtime)]}
        menu = outputs['release']['natural_candidates']
        if outputs['rules']['natural_candidates'] != menu:
            raise AxisContractError('rule and release runs produced different natural candidate menus')
        truth = row['supervision']
        natural_hits.update(_rank_hits(menu, truth['targets']))
        for name, out in outputs.items():
            backends[name] = out['scorer_backend']
            ranking.setdefault(name, Counter()).update(_rank_hits(out['candidates'], truth['targets']))
            values = _measure(out['emitted_axes'], truth['targets'], truth.get('scope_exhaustive') is True)
            for grain, count in values.items():
                totals.setdefault(name, {}).setdefault(grain, Counter()).update(count)
    for grains in totals.values():
        for count in grains.values():
            tp, fp, fn = (count[k] for k in ('tp', 'fp', 'fn'))
            count.update({k: 0 for k in ('tp', 'fp', 'fn', 'reviewed_axes')})
            count['precision'] = tp / (tp + fp) if tp + fp else None
            count['recall'] = tp / (tp + fn) if tp + fn else None
    return dict(samples=len(samples), source_groups=sorted(held_sources), mechanism_groups=sorted(held_mechanisms),
                top_k=top_k, scorer_backends=backends, natural_proposals=_rank_summary(natural_hits),
                ranking={name: _rank_summary(count) for name, count in ranking.items()},
                open_discovery=totals, given_unit=dict(unit_status))


def main():
    from .runtime import AxisCognitionRuntime

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', type=Path, required=True)
    parser.add_argument('--resources', type=Path, required=True, help='directory holding cards.cdb and effect-blocks-v1.sqlite3')
    parser.add_argument('--input', type=Path, required=True, help='JSON object with cases, seen_source_groups and seen_mechanism_groups')
    parser.add_argument('--top-k', type=int, default=10)
    args = parser.parse_args()
    spec = json.loads(args.input.read_text('utf-8'))
    runtime = AxisCognitionRuntime.from_release_dir(args.release, args.resources, device='cpu')
    result = evaluate_blind_cases(runtime, spec['cases'], seen_source_groups=spec['seen_source_groups'],
                                  seen_mechanism_groups=spec['seen_mechanism_groups'], top_k=args.top_k)
    result['release'] = runtime.manifest.to_dict()
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
