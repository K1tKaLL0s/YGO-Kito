"""Lossless allocation and optional, source-bound recognition consumers.

Only input-free, fully known supplies without prerequisite claims are delegated
here. All other relations retain the existing conservative evaluation path.
"""

from collections import Counter, defaultdict
from pathlib import Path
import time

from .card_identity import rule_name_id
from .multifactor.conditions import Condition, ConditionGroup, Resource
from .validation import ContractError


class CatalogRecognitionFacts:
    """Use the existing card observer through build_analysis_graph, never train."""
    def __init__(self, assets, *, structure_links=(), function_seeds=(), unit_contracts=()):
        self.assets = assets
        self.structure_links, self.function_seeds, self.unit_contracts = structure_links, function_seeds, unit_contracts

    def __call__(self, deck, context, unit):
        from .multifactor.analysis import AnalysisFacts
        codes = {c for z in ('main', 'extra', 'side') for c, _ in
                 (() if deck is None or getattr(deck, z) is None else getattr(deck, z))}
        codes.update(c for c, _ in (() if unit is None else unit.members))
        stock = tuple(Resource('card', 'card:' + str(c), n, resource_id=f'inventory:{z}:{c}',
            pool_id=f'inventory:{z}:{c}', capacity=n, deck_section=z, source='actual_candidate_inventory')
            for z in ('main', 'extra', 'side') for c, n in
            (() if deck is None or getattr(deck, z) is None else getattr(deck, z)))
        return AnalysisFacts(card_rows={c: dict(self.assets.rows[c]) for c in codes if c in self.assets.rows},
            structure_links=self.structure_links, function_seeds=self.function_seeds, unit_contracts=self.unit_contracts,
            source_ref='construction_catalog_observations', resources=stock)


class ConstructionRecognitionProvider:
    """Host-owned analyzer plus an optional existing layer-evidence policy.

    layer_policy(task, deck, layers, facts) returns the existing source-bound
    functional supplement protocol. Recognition defines no prices or losses.
    """
    def __init__(self, analyzer=None, *, context_provider=None, layer_policy=None, layer_policy_version=""):
        from .multifactor.analysis import RoleAnalyzer
        if analyzer is not None and not isinstance(analyzer, RoleAnalyzer):
            raise ValueError('explicit RoleAnalyzer required')
        if any(v is not None and not callable(v) for v in (context_provider, layer_policy)):
            raise ValueError('host recognition context/layer policy must be callable')
        if layer_policy is not None and (not isinstance(layer_policy_version, str) or not layer_policy_version.strip()):
            raise ValueError('host recognition layer policy requires an explicit version')
        self.analyzer, self.context_provider, self.layer_policy = analyzer, context_provider, layer_policy
        self.layer_policy_version = layer_policy_version

    def analyze_candidate(self, task, deck, assets, *, mode):
        from collections import Counter
        from dataclasses import replace
        from .multifactor import AnalysisContext, AnalysisRequestContext, DeckSpec, RoleAnalyzer
        context = self.context_provider(task, deck) if self.context_provider else AnalysisRequestContext(
            context_ref=task.sha256, declared_goal=_goal(task), mode=mode,
            rules=AnalysisContext(format='OCG', period=str(task.environment)))
        if not isinstance(context, AnalysisRequestContext) or context.context_ref != task.sha256 or context.declared_goal != _goal(task):
            raise ValueError('recognition context must preserve the exact original task and goal')
        context = replace(context, mode=mode)
        analyzer = self.analyzer or RoleAnalyzer(CatalogRecognitionFacts(assets))
        return analyzer.analyze_deck(DeckSpec(**{z: tuple(sorted(Counter(getattr(deck, z)).items()))
                                               for z in ('main', 'extra', 'side')}), context)


class AxisCognitionRecognitionProvider:
    """Adapter bridging the trained M1 Plan C `axis_cognition` runtime into `ygo-construction`.

    Respects strict task boundaries: reads only `task`, `base`, `assets.rows`, and
    on-demand `assets.limits` (never reads user reference decks).
    """

    def __init__(self, runtime, *, release_id=None):
        self.runtime = runtime
        self.release_id = release_id or runtime.manifest.manifest_id
        self._analysis_cache = {}
        self._boost_cache = {}
        self._group_cache = {}
        self._screen_cache = {}
        self.stats = {
            "analyze_calls": 0,
            "analyze_seconds": 0.0,
            "cache_hits": 0,
            "retrieval_calls": 0,
            "retrieval_seconds": 0.0,
            "group_calls": 0,
            "group_seconds": 0.0,
            "screen_calls": 0,
            "screen_seconds": 0.0,
            "supplement_calls": 0,
            "supplement_seconds": 0.0,
        }

    @classmethod
    def from_release_dir(
        cls,
        release_dir,
        *,
        cards_cdb,
        effect_blocks_db,
        lflist_path=None,
        device="cpu",
        banlist_section="2022.7",
    ):
        import json
        from .axis_cognition import (
            AxisCognitionRuntime,
            CalibratedNeuralScorer,
            CardFactStore,
            PredicateInvertedIndex,
            VersionManifest,
        )

        rel_dir = Path(release_dir)
        meta = json.loads((rel_dir / "release_metadata.json").read_text("utf-8"))
        store = CardFactStore(
            Path(cards_cdb),
            Path(effect_blocks_db),
            Path(lflist_path) if lflist_path else None,
            banlist_section=banlist_section,
        )
        pred = PredicateInvertedIndex(store)
        scorer = CalibratedNeuralScorer.from_checkpoint(
            rel_dir / meta["checkpoint_file"],
            rel_dir / meta["calibration_file"],
            store,
            pred,
            device=device,
            expected_ckpt_sha256=meta.get("checkpoint_sha256"),
            expected_cal_sha256=meta.get("calibration_sha256"),
        )
        manifest = VersionManifest(
            manifest_id=meta["release_id"],
            code_version=meta.get("schema_version", "1.3.2"),
            base_model_sha256=meta.get("checkpoint_sha256"),
            env_head_sha256=None,
            card_db_sha256=store.cards_sha256,
            scripts_sha256="b83db1c",
            rule_version="MR2020",
            index_sha256=None,
            split_sha256=None,
        )
        rt = AxisCognitionRuntime(
            store=store,
            pred=pred,
            manifest=manifest,
            scorer=scorer,
            release_metadata=meta,
        )
        return cls(rt, release_id=meta["release_id"])

    @staticmethod
    def _banlist_limits(assets):
        raw = getattr(assets, "limits", None)
        return {int(k): int(v) for k, v in raw.items()} if isinstance(raw, dict) else None

    def _analyze_cached(self, deck_counts, ban_limits):
        from .build_contracts import digest

        key = (
            digest(sorted((int(k), int(v)) for k, v in deck_counts.items())),
            digest(sorted(ban_limits.items())) if ban_limits else "ignored",
        )
        cached = self._analysis_cache.get(key)
        if cached is not None:
            self.stats["cache_hits"] += 1
            return cached
        t0 = time.perf_counter()
        res = self.runtime.analyze_deck(deck_counts, banlist_limits=ban_limits, top_k=10, use_cache=False)
        self.stats["analyze_calls"] += 1
        self.stats["analyze_seconds"] = round(self.stats["analyze_seconds"] + (time.perf_counter() - t0), 4)
        self._analysis_cache[key] = res
        return res

    def analyze_candidate(self, task, deck, assets, *, mode):
        from .build_contracts import digest
        from .multifactor import CapabilityStatus, DeckAnalysis

        summary = {}
        deck_counts = Counter()
        for section in ("main", "extra", "side"):
            cards_list = list(getattr(deck, section) or ())
            sec_counts = Counter(int(c) for c in cards_list)
            total = sum(sec_counts.values())
            summary[section] = dict(
                status="known",
                count=total,
                reason_code="ACTUAL_SECTION_COUNT",
                density_status="not_applicable" if total == 0 else "known",
                cards=[
                    dict(card_id=cid, copies=cnt, density=cnt / total)
                    for cid, cnt in sorted(sec_counts.items())
                ],
            )
            if section in ("main", "extra"):
                deck_counts.update(sec_counts)

        ban_limits = self._banlist_limits(assets)
        out = self._analyze_cached(dict(deck_counts), ban_limits)
        cap = CapabilityStatus(
            "available",
            producer="axis_cognition_plan_c_v1.3.2",
            version=self.release_id,
            evidence_refs=("m1_signoff_20261125",),
            validated=True,
            calibrated=True,
        )

        units = []
        best_prob = {}
        memberships = []
        for ax in out.get("emitted_axes", ()):
            prob = float(ax.get("probability", 0.0))
            mem_refs = tuple(ax.get("members") or ())
            units.append({
                "unit_id": ax.get("candidate_id"),
                "members": list(mem_refs),
                "member_names": list(ax.get("member_names") or ()),
                "function": ax.get("derived_function", "unknown"),
                "probability": round(prob, 4),
                "contribution_score": None,
            })
            for ref in mem_refs:
                if ref.startswith("card:") and ref[5:].isdigit():
                    cid = int(ref[5:])
                    best_prob[cid] = max(best_prob.get(cid, 0.0), prob)
                    memberships.append({"card_id": cid, "unit_id": ax.get("candidate_id"), "probability": round(prob, 4)})

        raw_preds = tuple(
            {"task": "mechanism", "subject": (f"card:{cid}",), "coordinate": "axis_member", "value": round(p, 4)}
            for cid, p in sorted(best_prob.items())
        )
        app_preds = tuple(
            {"task": "mechanism", "subject": (f"card:{cid}",), "coordinate": "axis_member", "value": True}
            for cid in sorted(best_prob)
        )
        return DeckAnalysis(
            context_ref=task.sha256,
            mode=mode,
            declared_goal=_goal(task),
            capabilities={"mechanism": cap.to_dict()},
            deck_summary=summary,
            units=tuple(units),
            axis_memberships=tuple(memberships),
            derived_summary={
                "banlist_mode": out.get("banlist_mode"),
                "emitted_axes_count": len(units),
                "standalone_generics": list(out.get("standalone_generics") or ()),
                "candidate_overflow": False,
            },
            raw_prediction=raw_preds,
            calibrated_scores=raw_preds,
            applied_prediction=app_preds,
            explanation_refs=("axis_cognition:m1_signoff_20261125",),
        )

    def _anchor_cards(self, task, base, assets, scopes):
        from .build_semantics import matches as public_matches

        anchors = set()
        if base is not None:
            anchors.update(int(c) for c in (base.main + base.extra))
        for req in task.requirements:
            anchors.add(int(req["card_id"]))
        predicates = [dict(field=s.field, value=s.value) for s in (scopes or ())]
        if task.goal.get("kind") == "deck_constraints":
            predicates.extend(
                r["predicate"] for r in task.goal.get("constraints", ())
                if r.get("minimum", 0) > 0 and isinstance(r.get("predicate"), dict)
            )
        if predicates:
            for code in task.pool:
                row = assets.rows.get(code)
                if row and any(public_matches(row, p) for p in predicates):
                    anchors.add(int(code))
        return sorted(anchors)

    def retrieval_boosts(self, task, base, assets, scopes=()):
        """Compute bounded `[−0.2, 2.0]` retrieval priority boosts over `task.pool` using Plan C's inverted index."""
        from .build_contracts import digest

        ban_limits = self._banlist_limits(assets)
        key = (
            task.sha256,
            digest(base.to_dict()) if base is not None else "none",
            digest(sorted(ban_limits.items())) if ban_limits else "ignored",
        )
        if key in self._boost_cache:
            return self._boost_cache[key]

        t0 = time.perf_counter()
        store = self.runtime.store
        pred = self.runtime.pred
        anchors = self._anchor_cards(task, base, assets, scopes)

        anchor_fields = set()
        anchor_scs = set()
        anchor_refs = set()
        anchor_names = set()
        anchor_roles = set()
        anchor_races = set()
        anchor_attrs = set()
        anchor_ritual = False
        for cid in anchors:
            fact = store.get(cid)
            if fact is None:
                continue
            anchor_fields.update(fact.archetype_fields)
            anchor_scs.update(fact.archetype_setcodes)
            anchor_refs.update(fact.quoted_refs)
            if fact.name:
                anchor_names.add(fact.name)
            anchor_roles.update(fact.semantic_roles)
            if fact.race:
                anchor_races.add(fact.race)
            if fact.attribute:
                anchor_attrs.add(fact.attribute)
            if fact.mentions_ritual:
                anchor_ritual = True

        # Precompute card sets linked directly via inverted index
        field_hits = set().union(*(pred.by_field.get(f, set()) for f in anchor_fields)) if anchor_fields else set()
        sc_hits = set().union(*(pred.by_setcode.get(sc, set()) for sc in anchor_scs)) if anchor_scs else set()
        named_by_anchor = set().union(*(pred.by_name.get(q, set()) for q in anchor_refs)) if anchor_refs else set()
        names_anchor = set().union(*(pred.by_quoted_ref.get(n, set()) for n in anchor_names)) if anchor_names else set()
        names_anchor_field = set().union(*(pred.by_quoted_ref.get(f, set()) for f in anchor_fields)) if anchor_fields else set()
        explicit_hits = named_by_anchor | names_anchor | names_anchor_field
        archetype_hits = field_hits | sc_hits

        grave_fusion_engine = bool(anchor_roles & {"fusion", "send_grave", "cost_send_grave", "recover"})
        boosts = {}
        for code in task.pool:
            lim = store.limit_for(int(code), custom_limits=ban_limits)
            if lim <= 0:
                continue
            fact = store.get(int(code))
            if fact is None:
                continue
            score = 0.0
            roles = set(fact.semantic_roles)
            is_arch = code in archetype_hits
            is_ref = code in explicit_hits
            if is_ref:
                score += 1.25
            if is_arch:
                score += 1.15
            if (is_ref or is_arch) and (roles & {"search", "special_summon", "send_grave", "recover", "fusion", "synchro", "xyz", "link"}):
                score += 0.25
            if (is_ref or is_arch) and fact.is_extra:
                score += 0.20
            if anchor_ritual and fact.mentions_ritual:
                score += 0.70

            if not (is_ref or is_arch):
                if fact.generic_role == "generic_extra":
                    score += 0.78
                elif fact.generic_role == "handtrap":
                    score += 0.72
                elif fact.generic_role == "board_breaker":
                    score += 0.62
                elif fact.generic_role == "consistency_spell":
                    score += 0.58
                elif fact.generic_role == "trap_disruption":
                    score += 0.52
                elif fact.generic_role == "normal_filler":
                    score -= 0.25
                elif grave_fusion_engine and ({"send_grave", "cost_send_grave", "recover", "fusion"} & roles):
                    # Synergistic graveyard/fusion extenders (e.g., Shaddoll/Dark/Mill support)
                    if fact.is_monster and ((fact.attribute in anchor_attrs) or (fact.race in anchor_races) or fact.is_extra):
                        score += 0.55
                    else:
                        score += 0.30
                elif fact.is_monster and (fact.attribute in anchor_attrs or fact.race in anchor_races) and ("special_summon" in roles or "search" in roles):
                    score += 0.22

            if score > 0.0:
                score += 0.05 * min(3, lim)
            boosts[int(code)] = round(max(-0.25, min(2.0, score)), 4)

        self.stats["retrieval_calls"] += 1
        self.stats["retrieval_seconds"] = round(self.stats["retrieval_seconds"] + (time.perf_counter() - t0), 4)
        self._boost_cache[key] = boosts
        return boosts

    def propose_mechanism_groups(self, task, base, assets, candidate_ids):
        """Return up to 4 validated `axis_ideas` mechanism packages discovered by Plan C inside `task.pool`."""
        from .build_contracts import digest
        from .build_pipeline import EXTRA_TYPES

        if base is None:
            return ()
        pool_set = set(task.pool)
        ban_limits = self._banlist_limits(assets)
        key = (
            task.sha256,
            digest(base.to_dict()),
            digest(sorted(ban_limits.items())) if ban_limits else "ignored",
        )
        if key in self._group_cache:
            return self._group_cache[key]

        t0 = time.perf_counter()
        boosts = self.retrieval_boosts(task, base, assets)
        base_main = Counter(int(c) for c in base.main)
        base_extra = Counter(int(c) for c in base.extra)
        deck_counts = Counter(base_main + base_extra)

        top_pool = sorted(
            (int(c) for c in candidate_ids if int(c) in pool_set and int(c) not in deck_counts and self.runtime.store.limit_for(int(c), custom_limits=ban_limits) > 0),
            key=lambda c: (-boosts.get(c, 0.0), c),
        )[:48]
        for c in top_pool:
            deck_counts[c] = 1

        out = self.runtime.analyze_deck(dict(deck_counts), banlist_limits=ban_limits, top_k=8, use_cache=False)
        groups = []
        seen_ids = set()
        for ax in out.get("emitted_axes", ()):
            if float(ax.get("probability", 0.0)) < 0.65:
                continue
            cids = [
                int(ref[5:]) for ref in (ax.get("members") or ())
                if ref.startswith("card:") and ref[5:].isdigit() and int(ref[5:]) in pool_set
            ]
            if len(cids) < 2:
                continue
            new_cids = [c for c in cids if deck_counts.get(c, 0) > 0 and (base_main[c] + base_extra[c]) == 0]
            if not new_cids:
                continue
            keep_existing = [c for c in cids if (base_main[c] + base_extra[c]) > 0]
            ordered = (new_cids[:4] + keep_existing[:2])[:6]
            if len(ordered) < 2:
                continue
            pkg = {"main": Counter(), "extra": Counter(), "side": Counter()}
            total_cards = 0
            for c in ordered:
                if total_cards >= 6:
                    break
                row = assets.rows.get(c)
                if not row:
                    continue
                lim = min(3, int(assets.limits.get(rule_name_id(assets.rows, c), 3)))
                if lim <= 0:
                    continue
                zone = "extra" if (row["type"] & EXTRA_TYPES) else "main"
                if task.sizes[zone] == 0:
                    continue
                cur = base_main[c] + base_extra[c]
                cnt = min(lim, max(1, cur))
                if total_cards + cnt > 6:
                    cnt = max(0, 6 - total_cards)
                if cnt > 0:
                    pkg[zone][c] = cnt
                    total_cards += cnt
            if total_cards < 2 or not (pkg["main"] or pkg["extra"]):
                continue
            sig = tuple(sorted((z, c, n) for z in ("main", "extra") for c, n in pkg[z].items()))
            if sig in seen_ids:
                continue
            seen_ids.add(sig)
            groups.append({
                "group_id": f"axis_cog_{len(groups)}_{ax['candidate_id'][-8:]}",
                "zones": {z: dict(pkg[z]) for z in ("main", "extra", "side")},
                "source": "axis_cognition_plan_c_v1.3.2",
            })
            if len(groups) >= 4:
                break

        res = tuple(groups)
        self.stats["group_calls"] += 1
        self.stats["group_seconds"] = round(self.stats["group_seconds"] + (time.perf_counter() - t0), 4)
        self._group_cache[key] = res
        return res

    def screen_candidates(
        self,
        task,
        logic,
        base,
        assets,
        *,
        scopes=(),
        theme_profile=None,
        limit=128,
        catalog=None,
    ):
        """D4 workflow: project a card-ID-free ConstructionPool onto legal task.pool via AxisCognitionRuntime."""
        from .build_contracts import digest

        construction_pool = build_construction_pool(
            task,
            logic,
            scopes=scopes,
            theme_profile=theme_profile,
        )
        base_sig = (
            (
                tuple(sorted(Counter(int(c) for c in base.main).items())),
                tuple(sorted(Counter(int(c) for c in base.extra).items())),
            )
            if base is not None
            else ()
        )
        cache_key = (
            task.sha256,
            getattr(logic, "sha256", None),
            base_sig,
            digest(construction_pool),
            int(limit),
        )
        if cache_key in self._screen_cache:
            return dict(self._screen_cache[cache_key])

        t0 = time.perf_counter()
        current_deck = (
            dict(Counter(int(c) for c in (list(base.main) + list(base.extra))))
            if base is not None
            else None
        )
        ban_limits = self._banlist_limits(assets)
        out = self.runtime.screen_candidates_for_pool(
            construction_pool,
            task.pool,
            banlist_section=str(task.environment),
            banlist_limits=ban_limits,
            theme_predicates=tuple(construction_pool.get("theme_predicates") or ()),
            current_deck=current_deck,
            limit=int(limit),
            catalog=catalog,
            assets=assets,
        )
        res = dict(out)
        res["construction_pool"] = construction_pool
        self.stats["screen_calls"] += 1
        self.stats["screen_seconds"] = round(self.stats["screen_seconds"] + (time.perf_counter() - t0), 4)
        self._screen_cache[cache_key] = res
        return dict(res)

    def supplement_candidates(
        self,
        task,
        logic,
        base,
        assets,
        existing_candidate_pool,
        gaps,
        *,
        scopes=(),
        theme_profile=None,
        limit=48,
        catalog=None,
    ):
        """D4 gap supplement: re-screen full legal task.pool for unfilled functions or review slots."""
        t0 = time.perf_counter()
        construction_pool = (
            existing_candidate_pool.get("construction_pool")
            if isinstance(existing_candidate_pool, dict)
            else None
        ) or build_construction_pool(
            task,
            logic,
            scopes=scopes,
            theme_profile=theme_profile,
        )
        current_deck = (
            dict(Counter(int(c) for c in (list(base.main) + list(base.extra))))
            if base is not None
            else None
        )
        ban_limits = self._banlist_limits(assets)
        out = self.runtime.supplement_candidates_for_gaps(
            construction_pool,
            task.pool,
            existing_candidate_pool,
            gaps,
            banlist_section=str(task.environment),
            banlist_limits=ban_limits,
            current_deck=current_deck,
            limit=int(limit),
            catalog=catalog,
            assets=assets,
        )
        res = dict(out)
        if isinstance(res.get("merged_candidate_pool"), dict):
            merged = dict(res["merged_candidate_pool"])
            merged["construction_pool"] = construction_pool
            merged["supplement_round"] = res.get("supplement_round", 1)
            res["merged_candidate_pool"] = merged
        self.stats["supplement_calls"] += 1
        self.stats["supplement_seconds"] = round(self.stats["supplement_seconds"] + (time.perf_counter() - t0), 4)
        return res


def build_construction_pool(task, logic, scopes=(), theme_profile=None):
    """Build a strictly card-ID-free ConstructionPool descriptor for D4 screening."""
    from .effect_blocks import LABELS

    theme_predicates = []
    seen_preds = set()

    def _add_pred(pred):
        if not isinstance(pred, dict):
            return
        field = pred.get("field")
        value = pred.get("value")
        if not field or value is None:
            return
        key = (str(field), repr(value))
        if key not in seen_preds:
            seen_preds.add(key)
            theme_predicates.append({"field": str(field), "value": value})

    for scope in (scopes or ()):
        if hasattr(scope, "field") and hasattr(scope, "value"):
            _add_pred({"field": scope.field, "value": scope.value})
        elif isinstance(scope, dict):
            _add_pred(scope)

    goal = getattr(task, "goal", None) or {}
    if isinstance(goal, dict) and goal.get("kind") == "deck_constraints":
        for constraint in (goal.get("constraints") or ()):
            if isinstance(constraint, dict) and int(constraint.get("minimum") or 0) > 0:
                _add_pred(constraint.get("predicate"))

    desired_functions = []
    seen_fns = set()

    def _add_fn(fn):
        if isinstance(fn, str):
            val = fn.strip()
            if val and val not in seen_fns:
                seen_fns.add(val)
                desired_functions.append(val)

    nodes = []
    for node in (getattr(logic, "nodes", ()) or ()):
        raw = node.to_dict() if hasattr(node, "to_dict") else (dict(node) if isinstance(node, dict) else {})
        clean_tags = []
        for tag in (raw.get("tags") or ()):
            if not isinstance(tag, dict):
                continue
            dim = tag.get("dimension")
            val = tag.get("value")
            if dim and val is not None:
                clean_tags.append({"dimension": str(dim), "value": val})
                if str(dim) in ("effect", "effect_type", "role"):
                    _add_fn(str(val))
        node_entry = {
            "node_id": str(raw.get("node_id") or getattr(node, "node_id", "")),
            "tags": clean_tags,
        }
        reqs = raw.get("requirements")
        if isinstance(reqs, dict) and reqs:
            node_entry["requirements"] = {k: v for k, v in reqs.items() if "card" not in str(k).lower()}
        nodes.append(node_entry)

    connectors = []
    for conn in (getattr(logic, "connectors", ()) or ()):
        if hasattr(conn, "connector_id"):
            connectors.append({
                "connector_id": str(conn.connector_id),
                "source": str(conn.source),
                "target": str(conn.target),
                "kind": str(conn.kind),
            })
        elif isinstance(conn, dict):
            connectors.append({
                "connector_id": str(conn.get("connector_id") or ""),
                "source": str(conn.get("source") or ""),
                "target": str(conn.get("target") or ""),
                "kind": str(conn.get("kind") or ""),
            })

    if isinstance(theme_profile, dict):
        for pred in (theme_profile.get("predicates") or ()):
            _add_pred(pred)
        for tag in (theme_profile.get("goal_tags") or ()):
            if isinstance(tag, dict) and tag.get("dimension") in ("effect", "effect_type", "role"):
                _add_fn(tag.get("value"))
        for goal_item in (theme_profile.get("goals") or ()):
            if not isinstance(goal_item, dict):
                continue
            fn_spec = goal_item.get("function") or {}
            kind = fn_spec.get("kind") if isinstance(fn_spec, dict) else None
            if kind in LABELS:
                _add_fn(LABELS[kind])

    return {
        "schema_version": "construction-pool-v1",
        "environment": str(getattr(task, "environment", "") or ""),
        "theme_predicates": theme_predicates,
        "desired_functions": desired_functions,
        "nodes": nodes,
        "connectors": connectors,
    }


def _goal(task):
    import json
    return json.dumps(task.goal, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def recognition_mode(mode):
    from .validation import ContractError
    if mode not in ('off', 'observe', 'assist'):
        raise ContractError('recognition mode must be off/observe/assist')
    return mode


def collect_recognition(provider, mode, task, decks, assets):
    """Called only with complete candidates. Off never touches the provider."""
    from .build_contracts import digest
    from .multifactor import DeckAnalysis
    from copy import deepcopy
    recognition_mode(mode)
    if mode == 'off' or provider is None:
        return {}
    records = {}
    for deck in decks:
        key = digest(deck.to_dict())
        if key in records:
            continue
        record = dict(mode=mode, deck_sha256=key, task_sha256=task.sha256, status='unknown')
        records[key] = record
        try:
            callback = getattr(provider, 'analyze_candidate', provider)
            result = callback(deepcopy(task), deck, assets, mode=mode)
            if not isinstance(result, DeckAnalysis):
                raise ValueError('provider must return a DeckAnalysis')
            report = result.to_dict()
            if report['context_ref'] != task.sha256 or report['declared_goal'] != _goal(task) or report['mode'] != mode:
                raise ValueError('recognition result task/goal/mode differs')
            for zone in ('main', 'extra', 'side'):
                from collections import Counter
                row = report['deck_summary'][zone]
                if row['count'] != len(getattr(deck, zone)) or {c['card_id']: c['copies'] for c in row['cards']} != dict(Counter(getattr(deck, zone))):
                    raise ValueError('recognition result inventory differs from complete candidate')
            record.update(status='recorded', report=report)
            if mode == 'assist':
                record['facts'] = assist_fact_view(report)
        except Exception as error:
            record.update(reason_code='RECOGNITION_PROVIDER_UNAVAILABLE', detail=type(error).__name__)
    return records


def assist_fact_view(report):
    """Only explicitly available capabilities can cross into host decisions."""
    from .build_contracts import digest
    caps = report['capabilities']
    enabled = {name: row for name, row in caps.items() if row.get('assist_available') is True
               and row.get('validated') is True and row.get('producer') and row.get('version') and row.get('evidence_refs')}
    enabled = {name: row for name, row in enabled.items() if
        (name == 'function_facts' and report['functions'] and report['units']) or
        (name == 'requirements' and report['requirement_assessment']) or
        any(p['task'] == name for p in report['applied_prediction'])}
    def unique(rows):
        return list({digest(row): row for row in rows}.values())
    result = dict(capabilities=enabled, functions=[], candidates=[], requirements=[], predictions=[],
        coverage=dict(candidates_complete=not report['derived_summary'].get('candidate_overflow', True),
                      unresolved=report.get('unresolved', ())))
    if 'function_facts' in enabled:
        result.update(functions=unique(report['functions']), candidates=unique(report['units']))
    if 'requirements' in enabled:
        result['requirements'] = unique(report['requirement_assessment'])
        result['starting_resources'] = report['derived_summary'].get('starting_resources')
    result['predictions'] = unique([r for r in report['applied_prediction'] if r['task'] in enabled])
    return result


def recognized_mechanism_cards(record, task, deck):
    """Use only calibrated, applied card predictions from this incumbent."""
    from .build_contracts import digest

    if (not record or record.get('mode') != 'assist' or record.get('task_sha256') != task.sha256
            or record.get('deck_sha256') != digest(deck.to_dict())):
        return frozenset()
    facts = record.get('facts') or {}
    if 'mechanism' not in facts.get('capabilities', {}):
        return frozenset()
    cards = set()
    for row in facts.get('predictions', ()):
        if row['task'] != 'mechanism' or row['value'] is not True or len(row['subject']) != 1:
            continue
        kind, _, code = row['subject'][0].partition(':')
        if kind == 'card' and code.isascii() and code.isdigit():
            cards.add(int(code))
    return frozenset(cards)


def recognition_quality_evidence(existing, provider, records, mode, *, validator=None):
    """Keep the exact old evidence provider in off/observe modes."""
    mapper = getattr(provider, 'layer_policy', None) if mode == 'assist' else None
    if mapper is None or not records or not getattr(provider, 'layer_policy_version', ''):
        return existing
    def evidence(task, deck, layer):
        from copy import deepcopy
        from .build_contracts import digest
        prior = existing(task, deck, layer) if existing else {}
        record = records.get(digest(deck.to_dict()), {})
        facts = record.get('facts', {})
        if not facts.get('capabilities'):
            return prior
        try:
            supplied = mapper(deepcopy(task), deck, deepcopy(layer), deepcopy(facts))
            if not supplied:
                return prior
            if not isinstance(supplied, dict):
                raise ValueError('host layer policy must return existing evidence protocol')
            # The existing normalizer remains the authority for semantic binding
            # and resolving variables. Never merge prices or override prior facts.
            if any(supplied.get(k) for k in ('losses', 'slot_uses', 'generic_fits', 'duplicate_purposes', 'side_deck')):
                raise ValueError('recognition policy must use semantic functional evidence')
            result = deepcopy(prior or {})
            for key, value in supplied.items():
                if key in result and result[key] != value:
                    if key == 'variables':
                        merged = dict(result[key])
                        if any(k in merged and merged[k] != v for k, v in value.items()):
                            raise ValueError('recognition evidence conflicts with host evidence')
                        merged.update(value)
                        result[key] = merged
                        continue
                    raise ValueError('recognition evidence cannot replace existing host fields')
                result[key] = value
        except (ContractError, ValueError, RuntimeError) as error:
            record['layer_policy'] = dict(status='unknown', reason_code='HOST_POLICY_UNAVAILABLE', detail=type(error).__name__)
            return prior
        if validator is not None:
            try:
                validator(result, task, deck, layer)
            except ContractError as error:
                record['layer_policy'] = dict(status='unknown', reason_code='HOST_EVIDENCE_REJECTED', detail=str(error))
                return prior
        record['layer_policy'] = dict(status='host_evidence_supplied', capabilities=list(facts['capabilities']))
        return result
    return evidence


def recognition_binding(provider, records, mode):
    """Pending quality cannot reuse facts from another capability/policy set."""
    from .build_contracts import digest
    if mode != 'assist' or getattr(provider, 'layer_policy', None) is None or not getattr(provider, 'layer_policy_version', ''):
        return None
    facts = {key: row['facts'] for key, row in records.items() if row.get('facts', {}).get('capabilities')}
    return None if not facts else digest(dict(policy_version=provider.layer_policy_version, facts=facts))


def recognition_evidence_validator(adapter, policy, context):
    """Reuse the real normalizer's checks; invalid optional facts stay local."""
    def validate(supplement, task, deck, layer):
        from .construction_layer_flow import normalize_function_uses, _merge_function_evidence
        facts = normalize_function_uses(task, deck, adapter.catalog, policy=policy, budget=adapter.budget,
                                       context=context, layer_evaluation=layer)
        if facts.get('calculation_pending'):
            raise ContractError('static calculation must finish before validating recognition evidence')
        _merge_function_evidence(facts, supplement)
    return validate


def cb_search_hints(record):
    """Search hints only: no generated actions, legality or route success."""
    facts = record.get('facts', {})
    if record.get('mode') != 'assist' or not facts.get('capabilities'):
        return None
    requirements = facts.get('requirements', [])
    return dict(version='axis-cb-hints-v3', subject_deck_sha256=record['deck_sha256'], task_sha256=record['task_sha256'],
        candidates=facts.get('candidates', []), functions=facts.get('functions', []),
        starting_resources=facts.get('starting_resources'),
        branches=[b for r in requirements for b in r.get('branches', [])],
        timing=[b.get('state_assessment') for r in requirements for b in r.get('branches', [])],
        missing=[r.get('external_requirements') for r in requirements],
        capabilities=facts['capabilities'], legality='unknown', route_success='unknown', rule_authority=False)


def record_recognition_result(result, task, assets, provider, mode):
    """Observe after selection/gate/learning decisions, including cycle budgets."""
    from .build_contracts import DeckParts, digest
    recognition_mode(mode)
    if mode == 'off' or provider is None:
        return result
    records = {}
    if mode == 'assist':
        records.update(result.get('candidate_trace', {}).get('recognition', {}).get('records', {}))
        for phase in result.get('phases', []):
            records.update(phase.get('stage_3', {}).get('recognition', {}).get('records', {}))
    decks = []
    def add(row):
        if row is not None:
            decks.append(DeckParts.from_dict(row))
    add(result.get('best_deck'))
    for row in result.get('candidate_decks', []):
        add(row)
    trace = result.get('candidate_trace', {})
    for row in trace.get('candidates', []):
        add(row.get('recognition_inventory'))
    for row in result.get('portfolio', []):
        add(row['deck'])
    for phase in result.get('phases', []):
        stage = phase.get('stage_3', {})
        for row in stage.get('candidate_decks', []):
            add(row)
        for row in stage.get('candidate_trace', {}).get('candidates', []):
            add(row.get('recognition_inventory'))
        for row in stage.get('portfolio', []):
            add(row['deck'])
    add((result.get('construction_candidate') or {}).get('deck'))
    records.update(collect_recognition(provider, mode, task,
        [deck for deck in decks if digest(deck.to_dict()) not in records], assets))
    result['recognition'] = dict(mode=mode, records=records, decision_input=mode == 'assist')
    return result


def allocate_relation_group(group, index, states, counts, capacities, prefix, blocked=None, *, existential=False):
    from .construction_relations import InputGroup, _blank, _combine, _needs, _shared_allocation

    needs = tuple(_needs(group))
    if (any(n.lp_divisor is not None or n.need_id in index.incomplete_needs for n in needs) or
            any(counts[("main", c)] or counts[("extra", c)] for c in index.unresolved_cards)):
        return None
    wanted = {n.need_id: n for n in needs}
    matched_needs = defaultdict(list)
    for need in needs:
        for fid in index.matches.get(need.need_id, ()):
            matched_needs[fid].append(need)
    supplies = []
    capacity_by_need = defaultdict(dict)
    for fid in sorted(matched_needs):
        fact, state = index.facts[fid], states[fid]
        if state["status"] == "missing" or blocked and blocked in state["suppliers"]:
            continue
        if (state["status"] != "supported" or fact.inputs is not None or fact.claims or
                fact.conditions or fact.unknown or fact.choice != "joint" or
                any(state[k] for k in ("conditions", "unknown", "conflicts", "usage", "possible_usage"))):
            return None
        pool = fact.output_pool or "output:" + fact.effect_ref + ":" + fact.output.kind
        declared_pool = index.pools.get(pool)
        if declared_pool is not None and (declared_pool.inventory or declared_pool.reusable_if):
            return None  # No flattening of overlapping inventory or recovery claims.
        amount = fact.quantity
        if amount is None:
            return None
        if fact.inventory_scaled:
            amount *= counts[(fact.zone, fact.card_id)]
        if fact.card_id is not None and not counts[(fact.zone, fact.card_id)]:
            amount = 0
        capacity = capacities.get(pool, amount)
        if capacity is None or capacity > 4096:
            return None
        amount = min(amount, capacity)
        if amount > 99:
            return None
        aliases = tuple(n.need_id for n in matched_needs[fid] if n.resource.accepts(fact.output))
        if not aliases:
            continue
        if len(aliases) > 128:
            return None
        supplies.append(Resource("construction_supply", aliases[0], amount, selectors=aliases,
                                 resource_id=fid, pool_id=pool, capacity=capacity, source=fact.source))
        for need_id in aliases:
            pools = capacity_by_need[need_id]
            pools[pool] = max(pools.get(pool, 0), amount)

    def convert(node):
        if not isinstance(node, InputGroup):
            return Condition("construction_supply", node.need_id, node.quantity,
                             consume_mode="reusable" if node.mode == "presence" else "consume")
        children = tuple(convert(v) for v in node.items)
        while len(children) > 16:
            children = tuple(ConditionGroup(node.operator, children[i:i + 16]) for i in range(0, len(children), 16))
        return children[0] if len(children) == 1 else ConditionGroup(node.operator, children)

    if any(n.quantity > 4096 for n in needs):
        return None
    result = _shared_allocation(index, convert(group), tuple(supplies), existential=existential)
    rows = []
    for branch in result["branches"]:
        if branch["satisfied"] is not True:
            continue
        row = _blank("supported")
        for allocation in branch["matched_resources"]:
            pid = allocation["slot"][0]
            mode = "presence" if wanted[allocation["selector"]].mode == "presence" else "consume"
            token = mode + ":" + prefix + ":" + allocation["selector"]
            entries = row["usage"].setdefault(pid, {})
            entries[token] = entries.get(token, 0) + 1
            row["suppliers"].append(allocation["resource_id"])
            row["bottlenecks"].append(pid)
        row["possible_usage"] = {p: dict(v) for p, v in row["usage"].items()}
        row["suppliers"] = sorted(set(row["suppliers"]))
        row["bottlenecks"] = sorted(set(row["bottlenecks"]))
        rows.append(row)
    combined = _combine(rows, "any", prefix, index, capacities, states) if rows else _blank(
        "unknown" if result["satisfied"] is None else "missing", prefix)
    if result["overflow"] and not (existential and result['satisfied'] is True):
        combined["status"] = "unknown"
        combined["unknown"].append("shared_allocation_budget:" + prefix)
    combined["allocation_witnesses"] = result["branches"]
    combined["allocation_producer"] = "multifactor.conditions"
    for need in needs:
        upper = sum(capacity_by_need[need.need_id].values())
        combined["quantities"][need.need_id] = dict(required=need.quantity, capacity_upper=upper,
                                                  shortfall_lower=max(0, need.quantity - upper))
    if result["satisfied"] is False:
        combined["allocation_conflicts"] = result["conflicts"]
    return combined
