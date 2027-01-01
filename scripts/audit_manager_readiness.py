"""Read-only readiness audit. Counts software capability separately from alpha evidence."""
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

from finding_alphas.config import Settings
from finding_alphas.db import Database
from finding_alphas.portfolio.marks import portfolio_nav
from finding_alphas.research.outcomes import evaluate_archive


ROOT=Path(__file__).resolve().parents[1]


def summarize_config(key,value):
    summary={k:value.get(k) for k in ("version","status","as_of","available_at","fitted_at") if k in value}
    if key=="quant_forecast:current":
        models=value.get("approved_models",{})
        summary.update(approved_models=len(models),families=sorted({m.get("family", "UNKNOWN") for m in models.values()}))
    elif key=="quant_lab:current":
        summary.update(approved_models=value.get("approved_models"),results=[
            {k:r.get(k) for k in ("status","horizon_sessions","observations","rejection_reasons")} for r in value.get("results",[])])
    elif key=="world_validation:current":
        summary.update(manager_wins=value.get("manager_wins"),
            historical_validation=value.get("historical_validation"),blockers=value.get("blockers"),audit=value.get("audit"))
    elif key=="macro_brain:current":
        summary.update(scope=value.get("scope"),missing=value.get("missing"),
            historical_vintage_verified=value.get("historical_vintage_verified"),pending=value.get("pending"))
    elif key=="financial_models:current":
        summary.update(observations=value.get("observations"),results={name:{k:r.get(k) for k in
            ("status","outer_mse","zero_active_baseline_mse","improved_over_baseline","elapsed_seconds")} for name,r in value.get("results",{}).items()})
    return summary


def audit():
    cutoff=datetime.now(timezone.utc)
    db=Database(Settings());db.pool.open(wait=True)
    try:
        with db.transaction() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            counts=conn.execute("""SELECT count(*) AS analyses,count(DISTINCT symbol) AS distinct_symbols,
                min(as_of) AS first_analysis,max(as_of) AS last_analysis FROM analysis WHERE as_of<=%s""",(cutoff,)).fetchone()
            coverage=conn.execute("""WITH latest AS (
                SELECT DISTINCT ON(symbol) symbol,as_of,snapshot FROM analysis
                WHERE as_of<=%s ORDER BY symbol,as_of DESC,created_at DESC
            ) SELECT count(*) AS latest_symbols,
                count(*) FILTER(WHERE snapshot->>'status'='COMPLETE') AS complete_dossiers,
                count(*) FILTER(WHERE snapshot->'selection_evidence'->>'eligible'='true') AS frozen_eligible,
                count(*) FILTER(WHERE as_of>=%s-interval '24 hours') AS updated_within_24h,
                count(*) FILTER(WHERE snapshot ? 'macro_context') AS with_macro_packet,
                count(*) FILTER(WHERE jsonb_array_length(coalesce(snapshot->'primary_evidence'->'documents','[]'))>0) AS with_any_primary_document,
                count(*) FILTER(WHERE snapshot ? 'financial_model_context') AS with_external_model_context,
                count(*) FILTER(WHERE snapshot->'controls'->>'balance'='PASS') AS reconciled_balance,
                count(*) FILTER(WHERE snapshot->'controls'->>'conflicting_fields' NOT IN ('[]','null')) AS accounting_conflicts
                FROM latest""",(cutoff,cutoff)).fetchone()
            events=conn.execute("""SELECT kind,count(*) AS events,min(at) AS first_at,max(at) AS last_at,
                coalesce(sum((payload->>'fees_cents')::bigint),0) AS recorded_fees_cents
                FROM paper_event WHERE at<=%s GROUP BY kind ORDER BY kind""",(cutoff,)).fetchall()
            account=conn.execute("SELECT initial_cents,cash_cents,reserve_cents,enabled,managed,write_authority FROM paper_account WHERE id=1").fetchone()
            runs=conn.execute("SELECT count(*) AS reviews,min(at) AS first_review,max(at) AS latest_review FROM manager_run WHERE at<=%s",(cutoff,)).fetchone()
            latest=conn.execute("SELECT id,at,summary FROM manager_run WHERE at<=%s ORDER BY at DESC LIMIT 1",(cutoff,)).fetchone()
            recent=conn.execute("""SELECT d.action,d.status,count(*) AS decisions
                FROM manager_decision d JOIN manager_run r ON d.run_id=r.id
                WHERE r.at>=%s-interval '24 hours' AND r.at<=%s GROUP BY d.action,d.status ORDER BY d.action,d.status""",(cutoff,cutoff)).fetchall()
            economics=conn.execute("""SELECT count(*) AS decisions,
                count(*) FILTER(WHERE document->'forecast'->'horizons'->'21'->>'approval_state'='APPROVED') AS with_approved_21_forecast,
                count(*) FILTER(WHERE document->'capital_decision'->>'expected_net_eur' IS NOT NULL) AS with_estimated_order_expectation
                FROM manager_decision d JOIN manager_run r ON r.id=d.run_id
                WHERE r.at>=%s-interval '24 hours' AND r.at<=%s""",(cutoff,cutoff)).fetchone()
            keys=["quant_forecast:current","quant_lab:current","macro_brain:current","world_validation:current","financial_models:current"]
            config=conn.execute("SELECT key,value FROM app_config WHERE key=ANY(%s)",(keys,)).fetchall()
        nav=portfolio_nav(db,persist=False)
        forward={}
        for horizon in (21,63,252):
            result=evaluate_archive(db,as_of=cutoff,horizon=horizon)
            forward[str(horizon)]={k:result.get(k) for k in ("status","observations","symbols","entry_months","economic_validation","skipped")}
            if horizon==63:portfolio_comparison=result.get("portfolio")
        latest_summary={k:latest["summary"].get(k) for k in ("status","portfolio_guard","economic_plan","learning","inputs")} if latest else None
        if latest:
            optimizer=latest["summary"].get("optimizer") or {}
            latest_summary["optimizer"]={k:optimizer.get(k) for k in ("method","objective_basis","economic_validation","observations")}
        report=dict(as_of=cutoff.isoformat(),mode="PAPER",database_read_only=True,counts=counts,coverage=coverage,
            account=account,events=events,manager_runs=runs,latest_review_at=latest["at"] if latest else None,
            latest_review=latest_summary,decisions_last_24h=recent,order_expectation_last_24h=economics,
            nav={k:nav.get(k) for k in ("initial_cents","cash_cents","net_nav_cents","net_result_cents","cumulative_return", "realized_cents","complete","stale","missing","captured_at")} if nav else None,
            config={r["key"]:summarize_config(r["key"],r["value"]) for r in config},
            forward_evidence=forward,portfolio_benchmark_comparison=portfolio_comparison,
            limitations=["Counts show presence, not verified economic understanding or complete point-in-time provenance.",
                "Paper P&L is not real-money performance; an incomplete NAV must not be interpreted as verified profit.",
                "Read-only queries use a cutoff; the running manager may append new information during the audit.",
                "A numerical test suite checks implementation behavior, not investment alpha."])
        return report
    finally:db.close()


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8",errors="replace")
    report=audit()
    target=ROOT/"output/audits"/("manager-readiness-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+".json")
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str,allow_nan=False),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2,default=str,allow_nan=False))
    print("Evidence:",target)
