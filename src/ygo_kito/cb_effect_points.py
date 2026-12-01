"""Effect-block points, risk-adjusted resource scores, and opening probabilities for basic CB."""
from collections import Counter
import math

BLOCKS=('fusion_access','extra_fusion','body','extra_synchro','extra_xyz','targeted_send','grave_fusion',
        'extra_link','ritual_access','ritual_summon','effect_draw','effect_mill')
RESOURCE_SCORE = 'common_fork_own_resources_v2'
TERMINAL_CURVE = (0.0, 1.0, 1.6, 1.95, 2.2)
KNOWN_HAND_CURVE = (0.0, 0.35, 0.65, 0.85)
BLIND_HAND_POINTS = 0.25
MATERIAL_CURVE = (0.0, 0.20, 0.35, 0.45)
BRICK_PENALTY = 0.25
TERMINAL_POINTS = TERMINAL_CURVE[1]
RESOURCE_WEIGHTS = (
    ('terminals', TERMINAL_CURVE),
    ('known_hand', KNOWN_HAND_CURVE),
    ('blind_hand', BLIND_HAND_POINTS),
    ('spare_field_material', MATERIAL_CURVE),
)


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


def _normalize_bundle(bundle):
    if len(bundle) == 3:
        terminals, blind_hand, materials = bundle
        return resource_bundle(terminals, 0, blind_hand, materials)
    if len(bundle) == 4:
        return resource_bundle(*bundle)
    raise ValueError('resource bundle must have 3 or 4 components')


def resource_bundle(terminals, known_hand=0, blind_hand=0, materials=0):
    """Canonical 4-tuple (terminals, known_hand, blind_hand, materials)."""
    return (
        min(len(TERMINAL_CURVE) - 1, max(0, int(terminals))),
        min(len(KNOWN_HAND_CURVE) - 1, max(0, int(known_hand))),
        min(2, max(0, int(blind_hand))),
        min(len(MATERIAL_CURVE) - 1, max(0, int(materials))),
    )


def resource_points(bundle):
    """Compute diminishing-returns resource score for a 4-tuple (or legacy 3-tuple) bundle."""
    terminals, known_hand, blind_hand, materials = _normalize_bundle(bundle)
    return (
        TERMINAL_CURVE[terminals]
        + KNOWN_HAND_CURVE[known_hand]
        + BLIND_HAND_POINTS * blind_hand
        + MATERIAL_CURVE[materials]
    )


def _component_points(kind, count):
    if kind == 'terminals':
        return TERMINAL_CURVE[count]
    if kind == 'known_hand':
        return KNOWN_HAND_CURVE[count]
    if kind == 'blind_hand':
        return BLIND_HAND_POINTS * count
    return MATERIAL_CURVE[count]


def average_resource_score(outcomes):
    """Return risk-adjusted expected resource score and component breakdown."""
    normalized = Counter()
    for bundle, frequency in outcomes.items():
        if frequency:
            normalized[_normalize_bundle(bundle)] += frequency
    count = sum(normalized.values())
    if count <= 0:
        raise ValueError('outcomes must contain at least one observation')
    breakdown = []
    for index, (kind, _) in enumerate(RESOURCE_WEIGHTS):
        mean_quantity = sum(bundle[index] * frequency for bundle, frequency in normalized.items()) / count
        mean_points = sum(_component_points(kind, bundle[index]) * frequency for bundle, frequency in normalized.items()) / count
        breakdown.append(dict(kind=kind, mean_quantity=mean_quantity, points=mean_points))
    expected_score = sum(item['points'] for item in breakdown)
    below_one_terminal = sum(n for bundle, n in normalized.items() if bundle[0] < 1) / count
    risk_penalty = BRICK_PENALTY * below_one_terminal
    breakdown.append(dict(kind='brick_risk_penalty', mean_quantity=below_one_terminal, points=-risk_penalty))
    return dict(
        score=expected_score - risk_penalty,
        expected_score=expected_score,
        risk_penalty=risk_penalty,
        minimum=min(resource_points(bundle) for bundle in normalized),
        outcomes=count,
        below_one_terminal=below_one_terminal,
        score_breakdown=breakdown,
    )


def opening_hand_probability(deck_main, requires_opening_hand, hand_size=5):
    """Exact multivariate hypergeometric probability of drawing required opening cards."""
    if hand_size < 0:
        raise ValueError('hand_size must be non-negative')
    req_counts = Counter(requires_opening_hand)
    if not req_counts:
        return 1.0
    total_cards = len(deck_main)
    if total_cards < hand_size or sum(req_counts.values()) > hand_size:
        return 0.0
    deck_counts = Counter(deck_main)
    items = []
    required_pool = 0
    for card_id, need in req_counts.items():
        avail = deck_counts.get(card_id, 0)
        if avail < need:
            return 0.0
        items.append((avail, need))
        required_pool += avail
    other_count = total_cards - required_pool

    def sum_ways(idx, remaining_draws):
        if idx == len(items):
            return math.comb(other_count, remaining_draws) if 0 <= remaining_draws <= other_count else 0
        avail, need = items[idx]
        total = 0
        for take in range(need, min(avail, remaining_draws) + 1):
            total += math.comb(avail, take) * sum_ways(idx + 1, remaining_draws - take)
        return total

    return sum_ways(0, hand_size) / math.comb(total_cards, hand_size)


def select_verified_route(routes):
    if not routes:
        return None, 'no_verified_candidate'
    if len(routes) == 1:
        return routes[0], 'only_verified_candidate'
    key = route_comparison_key(routes[0]['task']['goal']['route_goal'])
    if all(row.get('score_method') == RESOURCE_SCORE
           and route_comparison_key(row['task']['goal']['route_goal'])[:3] == key[:3] for row in routes):
        return max(routes, key=lambda row: (
            row['score'], -row.get('below_one_terminal', 0.0), row['score_minimum']
        )), 'common_fork_resource_score'
    if all(row.get('score_method') == RESOURCE_SCORE and 'opening_probability' in row for row in routes):
        return max(routes, key=lambda row: (
            row['opening_probability'] * max(0.0, row['score']), row['score'], row['score_minimum']
        )), 'cross_opening_expected_resource_score'
    comparable = [row for row in routes if route_comparison_key(row['task']['goal']['route_goal']) == key]
    return max(comparable, key=lambda row: row['score']), 'verified_effect_points_same_objective'
