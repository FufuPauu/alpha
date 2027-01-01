"""Bounded background orchestrator for macro, adversarial value and historical audit."""
from datetime import datetime
from finding_alphas.db import Jsonb,now
from finding_alphas.adapters.http import Http
from .alphas import digest
from .macro_brain import KEY as MACRO_KEY, macro_evidence
from .long_value import long_value
from .world_validation import run_world_validation
from finding_alphas.portfolio.policy import evaluate

KEY="deep_research:current"


def run_deep_research(db,providers, *, as_of=None):
    from .financial_hub_pipeline import MODEL_PIPELINE_READY
    if not MODEL_PIPELINE_READY:
        raise RuntimeError("Research paused until Financial Hub MCP inputs are mapped and audited.")
    stamp=as_of or now();macro=macro_evidence(Http(db),as_of=stamp)
    db.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
        DO UPDATE SET value=excluded.value,updated_at=now()
        WHERE (app_config.value->>'available_at')::timestamptz IS NULL
           OR (app_config.value->>'available_at')::timestamptz <= (excluded.value->>'available_at')::timestamptz""",
               (MACRO_KEY,Jsonb(macro)))
    # Existing snapshots remain immutable. These new experiments have their own
    # observation time; fresh dossiers can consume the saved macro vintage.
    rows=db.all("""SELECT snapshot FROM (SELECT DISTINCT ON(symbol) symbol,snapshot,as_of FROM analysis
        WHERE as_of<=%s AND snapshot->>'status'='COMPLETE' ORDER BY symbol,as_of DESC) latest
        ORDER BY as_of DESC LIMIT 16""",(stamp,))
    values={}
    for row in rows:
        snapshot=row["snapshot"]
        observed=max(stamp,datetime.fromisoformat(macro.get("available_at",stamp.isoformat())))
        experiment=dict(snapshot,as_of=observed.isoformat())
        values[snapshot["symbol"]]=long_value(experiment,macro=macro)|dict(source_snapshot_as_of=snapshot["as_of"],
            research_observed_at=experiment["as_of"])
    filters=db.one("SELECT value FROM app_config WHERE key='paper_filters'")
    settings=filters["value"] if filters else {}
    thresholds={r["snapshot"]["symbol"]:evaluate(r["snapshot"],settings,clock=lambda:stamp)["adaptation"] for r in rows}
    historical=run_world_validation(db,providers,as_of=stamp)
    report=dict(version="deep-causal-research-1",as_of=stamp.isoformat(),status="RESEARCH_WITH_EXPLICIT_VALIDATION_GATES",
        macro=macro,long_values=values,adaptive_threshold_examples=thresholds,
        historical_validation=dict(status=historical["status"],audit=historical["audit"],manager_wins=historical["manager_wins"]),
        operational_model_promoted=False)
    with db.transaction() as conn:
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("deep_research:archive:"+digest(report),Jsonb(report)))
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()",(KEY,Jsonb(report)))
    return report
