"""Repeated shadow fits on newly completed EUR market sessions."""
from datetime import datetime, timedelta


from finding_alphas.db import Jsonb, now
from .alphas import digest
from .evaluation import dated_price_history
from .outcomes import DEFAULT_BENCHMARK
from .quant_neural import TEMPORAL_FAMILIES, train_temporal_quantiles


KEY = "neural_refresh:current"
VERSION = "continuous-temporal-neural-3"
CADENCE_SECONDS = 900
MIN_DATES = 320
MAX_DATES = 512
MAX_ASSETS = 8


def refresh_temporal_research(db, *, as_of=None):
    cutoff = as_of or now()
    current = db.one("SELECT value FROM app_config WHERE key=%s",(KEY,))
    previous = current["value"] if current else {}
    if previous.get("checked_at") and datetime.fromisoformat(previous["checked_at"]) > cutoff:
        return previous
    rows = db.all("""
        WITH latest AS (
            SELECT DISTINCT ON(symbol) symbol,at,document->'prices' AS prices
            FROM evaluation_capture WHERE at<=%s AND document->>'base_currency'='EUR'
            ORDER BY symbol,at DESC,id DESC
        )
        SELECT symbol,prices FROM latest
        WHERE jsonb_typeof(prices)='object'
        ORDER BY (symbol=%s) DESC,at DESC,symbol LIMIT 32
    """,(cutoff,DEFAULT_BENCHMARK))
    panel, dates = {}, set()
    for row in rows:
        prices = dated_price_history(row["prices"], through=cutoff.date()-timedelta(days=1))
        common = dates & prices.keys() if panel else set(prices)
        if len(common)<MIN_DATES or (panel and max(dates) not in common):
            continue
        panel[row["symbol"]] = prices
        dates = common
        if len(panel)==MAX_ASSETS:
            break
    dates = sorted(dates)[-MAX_DATES:]
    checked = cutoff.isoformat()
    report = dict(version=VERSION,checked_at=checked,cadence_seconds=CADENCE_SECONDS,
                  status="INSUFFICIENT_COMPLETED_HISTORY",observations=len(dates),symbols=list(panel),
                  execution_eligible=False)
    last_session = str(dates[-1]) if dates else None
    if previous.get("version")==VERSION and previous.get("last_training_session") and (not last_session or last_session<=previous["last_training_session"]):
        report = previous | dict(checked_at=checked,status="WAITING_FOR_NEW_COMPLETED_SESSION")
    elif dates:
        values = [[panel[symbol][day] for symbol in panel] for day in dates]
        identity = digest(dict(version=VERSION,dates=dates,symbols=list(panel),prices=values))
        trial_key = "quant_method_trial:neural-refresh:"+identity
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                   (trial_key,Jsonb(dict(dataset_id=identity,state="REGISTERED",registered_at=checked,
                                        methods=list(TEMPORAL_FAMILIES),evaluation_only=True))))
        fitted = train_temporal_quantiles(values,dates,epochs=4,max_train=2048)
        artifact = fitted.pop("artifacts",{})
        manifest = fitted.pop("train_sample_manifest",[])
        report.update(dataset_id=identity,status=fitted["status"],validation=fitted)
        if artifact:
            report.update(last_training_session=last_session,trained_at=now().isoformat(),artifact_id=identity)
        elif previous.get("version") == VERSION:
            last_artifact = previous.get("artifact_id") or previous.get("last_successful_artifact_id")
            if last_artifact:
                report["last_successful_artifact_id"] = last_artifact
        with db.transaction() as conn:
            if artifact:
                conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                             ("neural_refresh:archive:"+identity,Jsonb(dict(report=report,models=artifact,
                                  samples=manifest,dates=[str(day) for day in dates]))))
            conn.execute("""UPDATE app_config SET value=value||%s::jsonb,updated_at=now()
                WHERE key=%s AND value->>'state'='REGISTERED'""",
                         (Jsonb(dict(state="EVALUATED",status=fitted["status"])),trial_key))
    db.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
        DO UPDATE SET value=excluded.value,updated_at=now()
        WHERE (app_config.value->>'checked_at')::timestamptz IS NULL
           OR (app_config.value->>'checked_at')::timestamptz <= (excluded.value->>'checked_at')::timestamptz""",
               (KEY,Jsonb(report)))
    return report
