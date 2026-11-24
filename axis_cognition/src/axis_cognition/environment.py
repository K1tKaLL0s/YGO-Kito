"""L0 zero-training incremental environment diff & L1 residual value adapter scaffold (Section 5.3)."""
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    import torch

from .contracts import canonical_digest
from .facts_and_index import CardFactStore, MechanismEvidenceLibrary


@dataclass(frozen=True)
class EnvironmentSnapshot:
    period_tag: str
    as_of: str
    card_ids: frozenset[int]
    banlist_limits: dict[int, int]
    desc_hashes: dict[int, str]

    @classmethod
    def from_fact_store(cls, store: CardFactStore, *, period_tag: str, as_of: str) -> "EnvironmentSnapshot":
        cids = frozenset(c for c, f in store.facts.items() if (f.ot & 1) and not (f.card_type & 0x4000))
        limits = {c: store.facts[c].limit for c in cids}
        descs = {c: canonical_digest(store.facts[c].desc)[:16] for c in cids}
        return cls(
            period_tag=period_tag,
            as_of=as_of,
            card_ids=cids,
            banlist_limits=limits,
            desc_hashes=descs,
        )

    def snapshot_sha256(self) -> str:
        return canonical_digest({
            "period_tag": self.period_tag,
            "as_of": self.as_of,
            "card_count": len(self.card_ids),
            "limits": sorted(self.banlist_limits.items()),
        })


class L0EnvironmentUpdater:
    """Default zero-training incremental updater across snapshots (Section 5.3)."""

    def diff_and_invalidate(
        self,
        old_snap: EnvironmentSnapshot,
        new_snap: EnvironmentSnapshot,
        mechanism_lib: Optional[MechanismEvidenceLibrary] = None,
    ) -> dict[str, Any]:
        added_cards = sorted(new_snap.card_ids - old_snap.card_ids)
        removed_cards = sorted(old_snap.card_ids - new_snap.card_ids)
        banlist_changed = {}
        errata_changed = []
        for cid in sorted(old_snap.card_ids & new_snap.card_ids):
            old_lim = old_snap.banlist_limits.get(cid, 3)
            new_lim = new_snap.banlist_limits.get(cid, 3)
            if old_lim != new_lim:
                banlist_changed[cid] = {"old_limit": old_lim, "new_limit": new_lim}
            if old_snap.desc_hashes.get(cid) != new_snap.desc_hashes.get(cid):
                errata_changed.append(cid)

        affected_cards = set(added_cards) | set(removed_cards) | set(banlist_changed) | set(errata_changed)
        inv_stats = (
            mechanism_lib.invalidate_cards(affected_cards)
            if mechanism_lib is not None
            else {"invalidated_witnesses": 0, "invalidated_negative_caches": 0}
        )
        return {
            "update_level": "L0_zero_training",
            "old_period": old_snap.period_tag,
            "new_period": new_snap.period_tag,
            "added_cards_count": len(added_cards),
            "removed_cards_count": len(removed_cards),
            "banlist_changed_count": len(banlist_changed),
            "errata_changed_count": len(errata_changed),
            "added_cards_sample": added_cards[:20],
            "banlist_changed": {str(k): v for k, v in list(banlist_changed.items())[:20]},
            "errata_changed": errata_changed[:20],
            "cache_invalidation": inv_stats,
            "environment_value_status": "unverified_until_s3_acceptance",
        }


class L1EnvironmentValueAdapter:
    """Frozen-base linear/MLP residual head V(A,D,E) = f(A,D,E) + g_E(A,D,E) (Section 5.3)."""

    def __init__(self, hidden_dim: int, env_feature_dim: int = 8, period_tag: str = "26.10", base_model_hash: str = ""):
        import torch
        from torch import nn

        self.period_tag = period_tag
        self.base_model_hash = base_model_hash
        self.verified = False
        self.base_head = nn.Linear(hidden_dim, 1)
        self.residual_head = nn.Sequential(
            nn.Linear(hidden_dim + env_feature_dim, 32),
            nn.SiLU(),
            nn.Linear(32, 1),
        )

    def __call__(self, unit_repr: "torch.Tensor", env_features: "torch.Tensor") -> dict[str, Any]:
        return self.forward(unit_repr, env_features)

    def forward(self, unit_repr: "torch.Tensor", env_features: "torch.Tensor") -> dict[str, Any]:
        import torch
        f_val = self.base_head(unit_repr).squeeze(-1)
        g_val = self.residual_head(torch.cat((unit_repr, env_features), dim=-1)).squeeze(-1)
        return {
            "base_component": f_val,
            "env_residual": g_val,
            "total_value": f_val + g_val,
            "status": "verified_l1" if self.verified else "unverified",
            "period_tag": self.period_tag,
            "base_model_hash": self.base_model_hash,
        }
