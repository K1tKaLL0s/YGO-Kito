"""Real libocgcore.so E1/E2/E3 deterministic engine verifier (Section 3.3 & 4.2)."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Optional

from .contracts import EventRecord, TriStateEvidence

WSL_PYTHON = "/home/chaos/.local/share/ygo-kito/python312/bin/python"
WSL_NATIVE_ROOT = Path("/home/chaos/.local/share/ygo-kito/native")


def _move_classes_from_reason(reason: Optional[int]) -> tuple[str, ...]:
    if reason is None:
        return ()
    classes = []
    if reason & 0x40:
        classes.append("EFFECT_RESOLVE")
    if reason & 0x80:
        classes.append("COST")
    if reason & 0x8:
        classes.append("MATERIAL")
    if reason & 0x1:
        classes.append("DESTROY")
    if reason & 0x10000:
        classes.append("RULE")
    return tuple(classes) if classes else ("OTHER",)


def attribute_events_mode_a(raw_events: list[dict[str, Any]], action_id: str = "a0") -> list[EventRecord]:
    """Mode A weak attribution by message sequence order, action window, and chain_idx."""
    chaining_sources: dict[int, tuple[Optional[int], Optional[int]]] = {}
    solving_link: Optional[int] = None
    out: list[EventRecord] = []
    zone_map = {1: "DECK", 2: "HAND", 4: "MZONE", 8: "SZONE", 16: "GRAVE", 32: "REMOVED", 64: "EXTRA"}

    for seq_id, ev in enumerate(raw_events):
        kind = ev.get("kind")
        if kind == 70:  # MSG_CHAINING
            link = ev.get("link")
            if link is not None:
                chaining_sources[link] = (ev.get("public_card"), ev.get("player"))
        elif kind == 72:  # MSG_CHAIN_SOLVING
            solving_link = ev.get("link")
        elif kind == 73:  # MSG_CHAIN_SOLVED
            solving_link = None
        elif kind == 74:  # MSG_CHAIN_END
            chaining_sources.clear()
            solving_link = None
        elif kind == 50:  # MSG_MOVE
            src_card, src_player = chaining_sources.get(solving_link, (None, None)) if solving_link else (None, None)
            confidence = "chain_window" if solving_link is not None and src_card is not None else "unattributed"
            out.append(EventRecord(
                seq_id=seq_id,
                action_id=action_id,
                parent_event_id=None,
                turn=1,
                phase="MAIN1",
                chain_idx=solving_link,
                event_type="MOVE",
                card_code=ev.get("public_card"),
                card_instance_id=None,
                from_loc={"controller": ev.get("player"), "zone": zone_map.get(ev.get("from_zone"), str(ev.get("from_zone"))), "seq": None, "pos": None},
                to_loc={"controller": ev.get("player"), "zone": zone_map.get(ev.get("to_zone"), str(ev.get("to_zone"))), "seq": None, "pos": None},
                reason_mask=ev.get("reason"),
                move_classes=_move_classes_from_reason(ev.get("reason")),
                source={
                    "card_code": src_card,
                    "card_instance_id": None,
                    "source_player": src_player,
                    "effect_desc_id": None,
                    "effect_index": None,
                    "effect_instance_id": None,
                    "confidence": confidence,
                },
            ))
        elif kind in (75, 76):  # MSG_CHAIN_NEGATED / MSG_CHAIN_DISABLED
            out.append(EventRecord(
                seq_id=seq_id,
                action_id=action_id,
                parent_event_id=None,
                turn=1,
                phase="MAIN1",
                chain_idx=ev.get("link"),
                event_type="CHAIN_NEGATED" if kind == 75 else "CHAIN_DISABLED",
                card_code=ev.get("public_card"),
                card_instance_id=None,
                payload={"link": ev.get("link")},
            ))
    return out


class NativeEngineVerifier:
    """E1 (single-step) & E2 (short-chain 2-4 responses) verifier over real libocgcore.so."""

    def __init__(self, native_root: Optional[Path] = None, *, allow_wsl_bridge: bool = True):
        self.native_root = Path(native_root) if native_root else WSL_NATIVE_ROOT
        self.allow_wsl_bridge = allow_wsl_bridge

    def _local_native_ready(self) -> bool:
        return (self.native_root / "engine-build/libocgcore.so").exists() and sys.platform.startswith("linux")

    def verify_e1_or_e2(
        self,
        *,
        main_deck: list[int],
        extra_deck: list[int],
        opening_hand: list[int],
        goal_card_id: int,
        goal_kind: str = "effect_resolution",
        max_responses: int = 4,
        seed: int = 7,
        timeout_ms: int = 2000,
    ) -> dict[str, Any]:
        """Run bounded E1/E2 probe using legal core actions only."""
        t0 = time.perf_counter()
        if self._local_native_ready():
            return self._run_in_process(
                main_deck=main_deck,
                extra_deck=extra_deck,
                opening_hand=opening_hand,
                goal_card_id=goal_card_id,
                goal_kind=goal_kind,
                max_responses=max_responses,
                seed=seed,
                timeout_ms=timeout_ms,
                started=t0,
            )
        if self.allow_wsl_bridge and sys.platform == "win32":
            return self._run_via_wsl(
                main_deck=main_deck,
                extra_deck=extra_deck,
                opening_hand=opening_hand,
                goal_card_id=goal_card_id,
                goal_kind=goal_kind,
                max_responses=max_responses,
                seed=seed,
                timeout_ms=timeout_ms,
                started=t0,
            )
        verdict = TriStateEvidence(
            status="unknown",
            unknown_reason="native_engine_unavailable",
            verification_scope=f"E2_max_{max_responses}_responses",
        )
        return {
            "verdict": verdict.to_dict(),
            "events": [],
            "responses_used": 0,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }

    def _run_in_process(
        self,
        *,
        main_deck: list[int],
        extra_deck: list[int],
        opening_hand: list[int],
        goal_card_id: int,
        goal_kind: str,
        max_responses: int,
        seed: int,
        timeout_ms: int,
        started: float,
    ) -> dict[str, Any]:
        from pathlib import Path as _Path
        _repo_src = str(_Path(__file__).resolve().parents[3] / "src")
        if _repo_src not in sys.path:
            sys.path.insert(0, _repo_src)
        from ygo_kito.contracts import ActionSelection
        from ygo_kito.native import NativeNormalEngine

        # Ensure opening hand is a subset of main_deck
        if Counter(opening_hand) - Counter(main_deck):
            verdict = TriStateEvidence(
                status="infeasible",
                certificate_ref="e1_e2:opening_hand_exceeds_main_deck_inventory",
                verification_scope=f"E2_max_{max_responses}_responses",
            )
            return {
                "verdict": verdict.to_dict(),
                "events": [],
                "responses_used": 0,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            }

        eng = NativeNormalEngine(
            self.native_root,
            seed=seed,
            scenario="conditional-cb",
            deck_profile={
                "schema_version": 2,
                "adapter_revision": 5,
                "name": "axis-e1-e2-verifier",
                "decks": [main_deck, main_deck],
                "extras": [extra_deck, extra_deck],
                "sides": [[], []],
            },
            cb_opening_hand=tuple(opening_hand[:5]),
        )
        responses_used = 0
        achieved = False
        duel_started = time.perf_counter()
        try:
            for _ in range(max_responses * 4):
                if (time.perf_counter() - duel_started) * 1000 > timeout_ms:
                    break
                req = eng.next_decision()
                if req is None or eng.turn > 1:
                    break
                # Pick caller-selected legal action prioritizing goal card
                cards = {c.ref: c.card_id for c in req.observation.cards}
                cards.update({c.ref: c.card_id for c in req.search_choices})
                cards.update({c.ref: c.card_id for c in req.selection_choices})
                if req.observation.observer != 0:
                    chosen = next((a for a in req.actions if a.kind == "pass"), req.actions[0])
                else:
                    def _prio(a):
                        ids = [cards.get(r) for r in a.card_refs]
                        if goal_card_id in ids and a.kind in ("activate", "special_summon", "select"):
                            return 100
                        if a.kind == "activate":
                            return 50
                        if a.kind in ("summon", "special_summon", "select"):
                            return 40
                        if a.details and a.details.operation == "finish":
                            return 30
                        return 10 if a.kind != "pass" else 0
                    chosen = max(req.actions, key=_prio)
                if req.observation.observer == 0 and chosen.kind != "pass":
                    responses_used += 1
                    if responses_used > max_responses:
                        break
                eng.submit(ActionSelection(req.context.run_id, req.duel_id, req.decision_id, chosen.action_id))

                # Check completion witnesses from public engine events
                if goal_kind == "effect_resolution":
                    solved_goal = any(e.get("kind") == 70 and e.get("public_card") == goal_card_id for e in eng.events) and any(
                        e.get("kind") == 73 for e in eng.events
                    )
                    if solved_goal:
                        achieved = True
                        break
                elif goal_kind in ("link_summon", "fusion_summon", "synchro_summon", "xyz_summon", "ritual_summon"):
                    summoned = any(
                        e.get("kind") == 62 and e.get("public_summoning_card") == goal_card_id and e.get("player") == 0
                        for e in eng.events
                    ) and any(e.get("kind") == 63 for e in eng.events)
                    if summoned:
                        achieved = True
                        break

            events = attribute_events_mode_a(eng.events)
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            if achieved:
                verdict = TriStateEvidence(
                    status="feasible",
                    evidence_refs=(f"ocgcore_witness:{goal_kind}:card:{goal_card_id}:seed={seed}",),
                    verification_scope=f"E2_max_{max_responses}_responses",
                )
            else:
                verdict = TriStateEvidence(
                    status="unknown",
                    unknown_reason="bounded_e1_e2_budget_not_witnessed_not_impossibility",
                    verification_scope=f"E2_max_{max_responses}_responses",
                )
            return {
                "verdict": verdict.to_dict(),
                "events": [e.to_dict() for e in events],
                "responses_used": responses_used,
                "elapsed_ms": elapsed_ms,
            }
        finally:
            eng.close()

    def _run_via_wsl(
        self,
        *,
        main_deck: list[int],
        extra_deck: list[int],
        opening_hand: list[int],
        goal_card_id: int,
        goal_kind: str,
        max_responses: int,
        seed: int,
        timeout_ms: int,
        started: float,
    ) -> dict[str, Any]:
        payload = json.dumps({
            "main_deck": main_deck,
            "extra_deck": extra_deck,
            "opening_hand": opening_hand,
            "goal_card_id": goal_card_id,
            "goal_kind": goal_kind,
            "max_responses": max_responses,
            "seed": seed,
            "timeout_ms": timeout_ms,
        })
        repo_root = Path(__file__).resolve().parents[3]
        # Convert Windows path N:\... -> /mnt/n/...
        wsl_repo = "/mnt/" + repo_root.drive[0].lower() + repo_root.as_posix()[2:]
        cmd = (
            f"PYTHONPATH={wsl_repo}/axis_cognition/src:{wsl_repo}/src "
            f"{WSL_PYTHON} -c 'import json, sys; "
            f"from axis_cognition.engine_verifier import NativeEngineVerifier; "
            f"p = json.loads(sys.stdin.read()); "
            f"print(json.dumps(NativeEngineVerifier().verify_e1_or_e2(**p)))'"
        )
        try:
            proc = subprocess.run(
                ["wsl", "-d", "Chaos-Ubuntu-26.04", "--", "bash", "-lc", cmd],
                input=payload,
                text=True,
                capture_output=True,
                timeout=max(30, timeout_ms // 1000 + 25),
            )
        except subprocess.TimeoutExpired:
            verdict = TriStateEvidence(
                status="unknown",
                unknown_reason="wsl_bridge_timeout",
                verification_scope=f"E2_max_{max_responses}_responses",
            )
            return {
                "verdict": verdict.to_dict(),
                "events": [],
                "responses_used": 0,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        if proc.returncode != 0:
            verdict = TriStateEvidence(
                status="unknown",
                unknown_reason=f"wsl_bridge_error:{proc.stderr.strip()[-600:]}",
                verification_scope=f"E2_max_{max_responses}_responses",
            )
            return {
                "verdict": verdict.to_dict(),
                "events": [],
                "responses_used": 0,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        return json.loads(proc.stdout.strip().splitlines()[-1])
