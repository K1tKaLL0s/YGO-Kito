"""Typed source-bound fusion witnesses; no archetype/card-name dispatch.

This version handles chain-resolved fusion effects with owner material moves.
Procedure-only/contact fusion remains unsupported until it has its own witness.
"""
from .build_contracts import digest
from .validation import ContractError, fields, integer


FUSION_ZONES = {'deck': 1, 'deck_bottom': 1, 'hand': 2, 'field': 4, 'spell_trap': 8,
                'grave': 16, 'graveyard': 16, 'banished': 32, 'extra': 64}
ZONE_IDS = frozenset(FUSION_ZONES.values())
FUSION_MATERIAL_REASON = 0x40008


def material_destinations(operation):
    """Translate the printed instruction to its possible native destinations."""
    zone = FUSION_ZONES.get(operation.get('to_zone'))
    if zone == FUSION_ZONES['deck'] and operation.get('kind') == 'return_fusion_materials':
        # The core redirects a deck return of an Extra Deck monster to Extra.
        return [zone, FUSION_ZONES['extra']]
    return [zone] if zone is not None else []


def is_fusion_material_transfer(reason, origin, destination):
    return (reason & FUSION_MATERIAL_REASON == FUSION_MATERIAL_REASON
            and origin in ZONE_IDS and destination in ZONE_IDS and origin != destination)


def validate_fusion_witness(value, pool, assets=None):
    from .construction_binding import CardTagAssessment

    fields(value, {'effect_assessments', 'minimum_materials', 'allowed_destination_zones', 'required_source_zones'})
    integer(value['minimum_materials'], 'fusion material event minimum', 1, 16)
    for key in ('allowed_destination_zones', 'required_source_zones'):
        zones=value[key]
        if not isinstance(zones,list) or not 1<=len(zones)<=len(ZONE_IDS) or len(zones)!=len(set(zones)) or any(z not in ZONE_IDS for z in zones):
            raise ContractError('explicit distinct fusion material zones required')
    rows=value['effect_assessments']
    if not isinstance(rows,list) or not 1<=len(rows)<=4:raise ContractError('bounded source-bound fusion effect assessments required')
    seen=set()
    for row in rows:
        review=CardTagAssessment.from_dict(row)
        if review.card_id not in pool or review.card_id in seen or review.status!='satisfied' or review.tag.dimension!='effect_type' or review.tag.value!='fusion_summon':
            raise ContractError('fusion effect must have an explicit matching typed source review')
        seen.add(review.card_id)
        if assets is not None:
            card=assets.rows[review.card_id]
            if review.cards_sha256!=assets.receipt['resources']['cards'] or review.effect_text_sha256!=digest(card['desc']) or review.quote not in card['desc']:
                raise ContractError('fusion effect assessment source/text changed')
    return tuple(sorted(seen))
