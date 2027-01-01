"""Immutable selection evidence embedded only in newly created research snapshots."""
from .allocation import POLICY, score
from .policy import POLICY_VERSION, evaluate
from .ledger import issuer_key


def freeze_selection(snapshot, filters, clock):
    from finding_alphas.research.alphas import alpha_manifest
    decision = evaluate(snapshot, filters, clock=lambda: clock)
    quote = snapshot.get("quote") or {}
    opinion = score(snapshot, float(quote["price"])) if quote.get("price") else None
    return dict(version="frozen-selection-1", analysis_id=snapshot["id"],
                available_at=clock.isoformat(), model_version=snapshot["version"],
                policy_version=POLICY_VERSION, signal_version=POLICY,
                issuer_key=issuer_key(snapshot), filters=dict(filters),
                eligible=decision["eligible"], strategy=decision["strategy"],
                adaptation=decision.get("adaptation"),checks=decision["checks"],
                blockers=[row["code"] for row in decision["reasons"]],
                signal=opinion, alpha=alpha_manifest(snapshot,clock.isoformat()),
                interpretation="Selección congelada; no es una orden ni una probabilidad")
