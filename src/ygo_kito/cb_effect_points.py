"""Points for effect blocks in an already verified CB, never deck admission."""
import math

BLOCKS=('fusion_access','extra_fusion','body','extra_synchro','extra_xyz','targeted_send','grave_fusion',
        'extra_link','ritual_access','ritual_summon','effect_draw','effect_mill')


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


def select_verified_route(routes, resource_preferred=None):
    if not routes:
        return None, 'no_verified_candidate'
    if len(routes) == 1:
        return routes[0], 'only_verified_candidate'
    if resource_preferred is not None:
        return resource_preferred, 'confirmed_common_fork_resource_preference'
    key = route_comparison_key(routes[0]['task']['goal']['route_goal'])
    comparable = [row for row in routes if route_comparison_key(row['task']['goal']['route_goal']) == key]
    return max(comparable, key=lambda row: row['score']), 'verified_effect_points_same_objective'
