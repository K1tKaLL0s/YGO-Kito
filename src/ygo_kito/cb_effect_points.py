"""Effect-block points and resource scores for verified basic CB routes."""
import math

BLOCKS=('fusion_access','extra_fusion','body','extra_synchro','extra_xyz','targeted_send','grave_fusion',
        'extra_link','ritual_access','ritual_summon','effect_draw','effect_mill')
RESOURCE_SCORE = 'common_fork_own_resources_v1'
TERMINAL_POINTS, HAND_POINTS, MATERIAL_POINTS = 1., .5, .25
RESOURCE_WEIGHTS = (('terminal', TERMINAL_POINTS), ('retained_hand', HAND_POINTS),
                    ('spare_field_material', MATERIAL_POINTS))


def route_effect_points(theme,adjustments=None):
    if not isinstance(theme,str) or not theme.strip():
        raise ValueError('an explicit construction theme is required')
    factors={} if adjustments is None else adjustments
    if set(factors)-set(BLOCKS):raise ValueError('unknown CB effect block')
    if any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=100 for v in factors.values()):
        raise ValueError('CB effect points must be finite and between 0 and 100')
    return {kind:float(factors.get(kind,1.)) for kind in BLOCKS}


def route_comparison_key(goal):
    """Effect block points compare routes with the same start and objective."""
    start = goal['starting_conditions']
    return (start['player'], start['turn'], tuple(sorted(start['requires_opening_hand'])),
            goal['kind'], goal['card_id'], tuple(sorted(goal.get('effect_objective', {}).items())))


def resource_bundle(terminal, hand, material):
    return int(bool(terminal)), min(2, hand), int(bool(material))


def resource_points(bundle):
    terminal, hand, material = bundle
    return TERMINAL_POINTS * terminal + HAND_POINTS * hand + MATERIAL_POINTS * material


def average_resource_score(outcomes):
    count = sum(outcomes.values())
    breakdown = []
    for index, (kind, weight) in enumerate(RESOURCE_WEIGHTS):
        quantity = sum(bundle[index] * frequency for bundle, frequency in outcomes.items()) / count
        breakdown.append(dict(kind=kind, unit_points=weight, mean_quantity=quantity, points=quantity * weight))
    return dict(score=sum(item['points'] for item in breakdown),
                minimum=min(resource_points(bundle) for bundle in outcomes), outcomes=count,
                below_one_terminal=sum(n for bundle, n in outcomes.items()
                                       if resource_points(bundle) < TERMINAL_POINTS) / count,
                score_breakdown=breakdown)


def select_verified_route(routes):
    if not routes:
        return None, 'no_verified_candidate'
    if len(routes) == 1:
        return routes[0], 'only_verified_candidate'
    key = route_comparison_key(routes[0]['task']['goal']['route_goal'])
    if all(row.get('score_method') == RESOURCE_SCORE
           and route_comparison_key(row['task']['goal']['route_goal'])[:3] == key[:3] for row in routes):
        return max(routes, key=lambda row: (row['score'], row['score_minimum'])), 'common_fork_resource_score'
    comparable = [row for row in routes if route_comparison_key(row['task']['goal']['route_goal']) == key]
    return max(comparable, key=lambda row: row['score']), 'verified_effect_points_same_objective'
