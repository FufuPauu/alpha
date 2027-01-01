"""Append-only signal provenance and computed, scoped forward-evidence coverage."""
from datetime import datetime

from finding_alphas.db import Jsonb
from .alphas import digest


def journal_signals(db,snapshots, *, as_of):
    records=[];invalid=[]
    for snapshot in snapshots:
        frozen=snapshot.get("selection_evidence") or {}
        available=frozen.get("available_at")
        valid=bool(available and frozen.get("analysis_id")==str(snapshot["id"]) and
            frozen.get("version")=="frozen-selection-1")
        if valid:
            at=datetime.fromisoformat(available)
            observed=datetime.fromisoformat(snapshot["as_of"])
            valid=bool(at.tzinfo and observed.tzinfo and observed<=at<=as_of)
        if not valid:
            invalid.append(str(snapshot["id"]));continue
        records.append(dict(analysis_id=str(snapshot["id"]),symbol=snapshot["symbol"],
            issuer_key=frozen.get("issuer_key"),available_at=available,snapshot_sha256=digest(snapshot),
            scope="RECORDED_ELIGIBLE_SIGNALS",journaled_at=as_of.isoformat()))
    with db.transaction() as conn:
        for record in records:
            conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                ("quant_signal_provenance:"+record["analysis_id"],Jsonb(record)))
    return dict(status="JOURNALED" if records else "NO_VALID_FROZEN_SIGNALS",signals=len(records),invalid_ids=invalid,
        scope="RECORDED_ELIGIBLE_SIGNALS",interpretation="Registro de señales realmente archivadas; no certifica el universo bursátil histórico completo")


def forward_evidence_status(cohort, *, history_metadata=None):
    skipped=cohort.get("skipped") or {}
    blocking={k:v for k,v in skipped.items() if k in {"MISSING_OUTCOME_HISTORY","ENTRY_PRICE_UNAVAILABLE",
        "OUTCOME_HISTORY_HAS_LONG_GAPS","UNFROZEN_LEGACY_SIGNAL","INVALID_SIGNAL_AVAILABILITY"} and v}
    rows=cohort.get("outcomes") or []
    unverified=sum(r.get("base_currency")!="EUR" or r.get("benchmark_return") is None for r in rows)
    verified=bool(len(rows)>=60 and not blocking and not unverified)
    return dict(status="COMPLETE_CONDITIONAL_FORWARD_SAMPLE" if verified else "INCOMPLETE_FORWARD_SAMPLE",
        verified=verified,scope="RECORDED_ELIGIBLE_SIGNALS_ONLY",observations=len(rows),
        missing_benchmark_or_currency=unverified,blocking=blocking,
        full_market_universe_verified=False,
        interpretation="Cobertura de las señales registradas, incluidos sus faltantes; no extiende conclusiones a emisores nunca observados")
