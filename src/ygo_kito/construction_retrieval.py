"""Bounded, repeatable queries inside an unchanged construction task pool."""
from .build_contracts import DeckParts
from .build_pipeline import EXTRA_TYPES
from .build_semantics import matches as public_matches
from .card_identity import rule_name_id
from .construction_inventory import InventoryDependencies, matches, qualified_effect_node, recall_dependencies
from .effect_blocks import functional_tags
from .effect_mechanisms import MechanismCatalog
from .validation import ContractError, integer


def candidate_ids(task, assets, graph, *, base=None, scopes=(), cursor=0, limit=128, catalog=None, theme_profile=None, recognition_boosts=None, candidate_pool=None):
    """Retrieve after coarse logic; a result never replaces BuildTask.pool.

    Explicit counts, graph functions and actual missing components determine
    query priority. A rotating part of each batch also explores the remainder.
    All generated lists are checked against the original task by the caller.
    """
    integer(cursor, 'card query cursor', 0)
    integer(limit, 'card query batch', 16, 256)
    assets.check_task(task)
    catalog = catalog or MechanismCatalog(assets, task.pool)
    base = base or DeckParts((), (), ())
    required = {r['card_id'] for r in task.requirements}
    selected = set(base.main + base.extra + base.side) | required
    if not selected <= set(task.pool):
        raise ContractError('query inventory exceeds the original task pool')
    if len(selected) > limit:
        raise ContractError('query batch cannot contain the current inventory and fixed cards')
    requests = []
    dependencies = InventoryDependencies(catalog)
    if selected:
        inventory = dependencies.evaluate(base, graph)
        for row in inventory['cards'].values():
            for effect in (*row['effects'], *((row['materials'],) if row['materials'] else ())):
                if effect['status'] == 'missing':
                    requests.extend(r['query'] for r in effect['requirements'] if r['shortfall'])
    predicates = [dict(field=s.field, value=s.value) for s in scopes]
    if task.goal['kind'] == 'deck_constraints':
        predicates += [r['predicate'] for r in task.goal['constraints'] if r['minimum'] > 0]
    qualified = [n for n in graph.nodes if qualified_effect_node(n)]
    wanted = {t.value for n in graph.nodes if not qualified_effect_node(n)
              for t in n.tags if t.dimension == 'effect'}
    if theme_profile is not None:
        from .effect_blocks import LABELS
        wanted.update(t['value'] for t in theme_profile.get('goal_tags',()) if t['dimension']=='effect')
        wanted.update(LABELS[kind] for g in theme_profile.get('goals',())
                      if (kind := g['function']['kind']) in LABELS)
    start = cursor % len(task.pool)
    ordered = task.pool[start:] + task.pool[:start]
    pool_set = set(task.pool)
    pool_scores = {}
    screened_ids = []
    screened_seen = set()
    if isinstance(candidate_pool, dict):
        for row in candidate_pool.get('candidates') or ():
            if isinstance(row, dict) and isinstance(row.get('card_id'), int):
                cid = int(row['card_id'])
                if cid in pool_set:
                    pool_scores[cid] = float(row.get('score') or 0.0)
                    if cid not in screened_seen:
                        screened_seen.add(cid)
                        screened_ids.append(cid)

    has_setcode_pred = any(isinstance(p, dict) and p.get('field') == 'setcode' for p in predicates)

    def _no_foreign_setcode(code):
        if not has_setcode_pred:
            return 1
        row = assets.rows[code]
        if any(public_matches(row, p) for p in predicates):
            return 1
        return 1 if not row.get('setcode') else 0

    def _score_code(code, position):
        scoped = [node for node in qualified if dependencies.holder_matches(code, node)]
        records = catalog.effect_records(code) if scoped or qualified and wanted else ()
        if wanted and qualified:
            tags = {block['tag']['value'] for record in records
                    for block in record.get('block_view', {}).get('blocks', ())}
            tags.update({'卡组送墓', '墓地融合'}.intersection(catalog.card(code).tags))
        else:
            tags = {v['tag']['value'] for v in functional_tags(catalog.effect_blocks(code))} if wanted else set()
        hits = [node.node_id for node in scoped if dependencies.draft_matches(code, node, records=records)]
        for node_id in hits:
            scoped_matches[node_id].add(code)
        req_hit = int(any(matches(assets.rows[code], p) for p in requests))
        pred_hit = int(any(public_matches(assets.rows[code], p) for p in predicates))
        non_foreign = _no_foreign_setcode(code)
        if isinstance(candidate_pool, dict) and screened_ids:
            in_screened = int(code in screened_seen)
            rec_boost = float(recognition_boosts.get(code, 0.0)) if recognition_boosts is not None else 0.0
            p_score = round(pool_scores.get(code, 0.0) + min(1.5, max(0.0, rec_boost)), 4)
            return (in_screened, non_foreign, req_hit, p_score, len(hits), len(wanted & tags), pred_hit, -position)
        boost = None
        if recognition_boosts is not None or candidate_pool is not None:
            rec_boost = float(recognition_boosts.get(code, 0.0)) if recognition_boosts is not None else 0.0
            pool_boost = min(2.0, max(0.0, pool_scores.get(code, 0.0) / 3.0)) if candidate_pool is not None else 0.0
            boost = round(
                min(3.0, rec_boost + pool_boost)
                if (recognition_boosts is not None and candidate_pool is not None)
                else max(rec_boost, pool_boost),
                4,
            )
        if boost is None:
            return (req_hit, len(hits), pred_hit if has_setcode_pred else 0, non_foreign, len(wanted & tags), pred_hit, -position)
        return (req_hit, len(hits), boost, non_foreign, len(wanted & tags), pred_hit, -position)

    def capacity(zone=None):
        identities = {rule_name_id(assets.rows, c) for c in selected if zone is None or
            bool(assets.rows[c]['type'] & EXTRA_TYPES) == (zone == 'extra')}
        return sum(assets.limits.get(c, 3) for c in identities)

    rank, scoped_matches = {}, {node.node_id: set() for node in qualified}
    if isinstance(candidate_pool, dict) and screened_ids:
        # D4 assist handoff: treat CandidateCardPool as the primary bounded candidate universe.
        # Avoid scanning/injecting unscreened cursor-0 junk from the 12k+ task.pool when
        # CandidateCardPool already covers the required zones and functions.
        primary_codes = list(dict.fromkeys((*selected, *screened_ids)))
        for position, code in enumerate(primary_codes):
            rank[code] = _score_code(code, position)
        ranked_primary = sorted(screened_ids, key=lambda c: rank[c], reverse=True)
        reserve = min(12, max(0, limit - len(selected) - len(qualified)))
        ceiling = max(len(selected), limit - reserve)

        # Ensure every qualified graph node is represented (preferring screened pool first)
        missing_nodes = [node for node in qualified if not scoped_matches[node.node_id]]
        if missing_nodes:
            for position, code in enumerate(ordered):
                if code in rank:
                    continue
                scoped = [node for node in missing_nodes if dependencies.holder_matches(code, node)]
                if not scoped:
                    continue
                records = catalog.effect_records(code)
                hits = [node.node_id for node in scoped if dependencies.draft_matches(code, node, records=records)]
                if hits:
                    rank[code] = _score_code(code, len(primary_codes) + position)
        for cards in scoped_matches.values():
            if len(selected) < ceiling and cards and not cards.intersection(selected):
                selected.add(max(cards, key=rank.__getitem__))

        # Prioritize required theme predicates inside screened pool first
        for predicate in predicates:
            for code in ranked_primary:
                if len(selected) >= ceiling:
                    break
                if public_matches(assets.rows[code], predicate):
                    selected.add(code)

        # Fill main/extra/overall capacity from screened pool in D4 score order
        for zone in ('main', 'extra', None):
            needed = task.sizes[zone] if zone else sum(task.sizes.values())
            for code in ranked_primary:
                if capacity(zone) >= needed or len(selected) >= ceiling:
                    break
                if zone is None or bool(assets.rows[code]['type'] & EXTRA_TYPES) == (zone == 'extra'):
                    selected.add(code)
        for code in ranked_primary:
            if len(selected) >= ceiling:
                break
            selected.add(code)

        # Fall back to full task.pool ONLY if screened pool cannot satisfy zone capacity
        # (e.g. small fixture pools in unit tests). Never inject raw cursor-0 exploration junk.
        needs_fallback = any(
            capacity(zone) < (task.sizes[zone] if zone else sum(task.sizes.values()))
            for zone in ('main', 'extra', None)
        )
        ranked_fallback = ()
        if needs_fallback and len(selected) < ceiling:
            for position, code in enumerate(ordered):
                if code not in rank:
                    rank[code] = _score_code(code, len(primary_codes) + position)
            ranked_fallback = sorted(task.pool, key=lambda c: rank[c], reverse=True)
            for zone in ('main', 'extra', None):
                needed = task.sizes[zone] if zone else sum(task.sizes.values())
                for code in ranked_fallback:
                    if capacity(zone) >= needed or len(selected) >= ceiling:
                        break
                    if zone is None or bool(assets.rows[code]['type'] & EXTRA_TYPES) == (zone == 'extra'):
                        selected.add(code)
            for code in ranked_fallback:
                if len(selected) >= ceiling:
                    break
                selected.add(code)

        # Recall genuinely missing prerequisites preferring screened cards first.
        # When CandidateCardPool already satisfies zone capacity, only accept out-of-pool
        # recalls that serve explicit base/required cards or specific setcode/exact_name
        # prerequisites of core cards (preventing broad queries from pulling cursor-0 junk).
        recall_available = tuple(dict.fromkeys((*ranked_primary, *(ranked_fallback or task.pool))))
        recalled_set, recall = recall_dependencies(catalog, selected, recall_available, limit=limit - len(selected))
        if not needs_fallback:
            base_required = set(base.main + base.extra + base.side) | required
            core_selected = {c for c in selected if any(public_matches(assets.rows[c], p) for p in predicates)}
            allowed_out_of_pool = set()
            for ev in (recall.get('events') or ()):
                if not isinstance(ev, dict):
                    continue
                consumer = ev.get('consumer')
                query = ev.get('query') if isinstance(ev.get('query'), dict) else {}
                added_cid = ev.get('card_id')
                added_list = [added_cid] if isinstance(added_cid, int) else list(ev.get('added') or ())
                is_specific = ('setcode' in query) or ('exact_name' in query)
                if consumer in base_required or (consumer in core_selected and is_specific):
                    allowed_out_of_pool.update(c for c in added_list if isinstance(c, int))
            final_selected = set(selected) | (set(recalled_set) & (screened_seen | allowed_out_of_pool))
        else:
            final_selected = set(recalled_set)
        # Fill any unused reserve slots up to `limit` with remaining screened cards
        for code in ranked_primary:
            if len(final_selected) >= limit:
                break
            final_selected.add(code)
        # Preserve D4 screened priority order for downstream MILP/optimizer consumers
        result = tuple(sorted(
            final_selected,
            key=lambda c: (rank.get(c, (0, 0, 0, 0.0, 0, 0, 0, -c)), -c),
            reverse=True,
        ))
        meta = dict(task_sha256=task.sha256, logic_sha256=graph.sha256,
            source='candidate_card_pool_d4_screened', universe_count=len(task.pool),
            candidate_ids=list(result), cursor=cursor, next_cursor=cursor+max(1, min(16, len(task.pool))),
            dependency_recall=recall, query_count=len(requests), task_pool_unchanged=True,
            exhaustive_construction_search=False)
        meta['candidate_pool_sha256'] = candidate_pool.get('construction_pool_sha256')
        meta['candidate_pool_screened_count'] = int(candidate_pool.get('screened_count') or len(pool_scores))
        meta['candidate_pool_supplemented'] = bool(candidate_pool.get('supplement_round', 0))
        return result, meta

    for position, code in enumerate(ordered):
        rank[code] = _score_code(code, position)
    ranked = sorted(task.pool, key=lambda c: rank[c], reverse=True)
    # Keep room for the ordinary dependency recall, and for cards that did not
    # occur in an earlier query. Limits govern this batch, never future queries.
    reserve = min(16, max(0, limit-len(selected)-len(qualified)))
    ceiling = max(len(selected), limit-reserve)
    for cards in scoped_matches.values():
        if len(selected) < ceiling and cards and not cards.intersection(selected):
            selected.add(max(cards, key=rank.__getitem__))
    for predicate in predicates:
        for code in ranked:
            if len(selected) >= min(ceiling, len(required)+len(set(base.main+base.extra+base.side))+24):
                break
            if public_matches(assets.rows[code], predicate):
                selected.add(code)
    for zone in ('main', 'extra', None):
        needed = task.sizes[zone] if zone else sum(task.sizes.values())
        for code in ranked:
            if capacity(zone) >= needed or len(selected) >= ceiling:
                break
            if zone is None or bool(assets.rows[code]['type'] & EXTRA_TYPES) == (zone == 'extra'):
                selected.add(code)
    explore = min(16, max(0, ceiling-len(selected)))
    for code in ordered:
        if code not in selected and explore:
            selected.add(code)
            explore -= 1
    for code in ranked:
        if len(selected) >= ceiling:
            break
        selected.add(code)
    recalled, recall = recall_dependencies(catalog, selected, task.pool, limit=limit-len(selected))
    result = tuple(sorted(recalled))
    meta = dict(task_sha256=task.sha256, logic_sha256=graph.sha256,
        source='task_pool_public_functions_and_missing_components', universe_count=len(task.pool),
        candidate_ids=list(result), cursor=cursor, next_cursor=cursor+max(1, min(16, len(task.pool))),
        dependency_recall=recall, query_count=len(requests), task_pool_unchanged=True,
        exhaustive_construction_search=False)
    if isinstance(candidate_pool, dict):
        meta['candidate_pool_sha256'] = candidate_pool.get('construction_pool_sha256')
        meta['candidate_pool_screened_count'] = int(candidate_pool.get('screened_count') or len(pool_scores))
        meta['candidate_pool_supplemented'] = bool(candidate_pool.get('supplement_round', 0))
    return result, meta
