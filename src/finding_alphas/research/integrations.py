"""Connect external diagnostics to the archived EUR research panel, never to orders."""
from finding_alphas.db import Jsonb,now
from finding_alphas.adapters.quant_integrations import run_engine,tradingview_candles,integration_capabilities
from .alphas import digest
from .autonomy import load_archive, publish_current_research
from .external_replay import close_replay
from .quant_panel import common_panel


INTEGRATIONS_KEY="quant_integrations:current"
REPLAY_PREFIX="quant_replay_input:"


def run_integrations(db, *, finrl=False,tradingview_symbol=None,book_symbol=None,as_of=None):
    stamp=as_of or now()
    _,histories,_,_=load_archive(db,as_of=stamp,include_decisions=False)
    reference=histories.get("ACWI",{})
    common = {s:{day:value for day,value in h.items() if day in reference} for s,h in histories.items() if s!="ACWI"}
    symbols,dates,values,panel_engine=common_panel(common,through=stamp.date(),max_assets=16,minimum_days=180)
    packet=dict(dates=[str(d) for d in dates],benchmark=[reference[d] for d in dates],
        prices={s:values[:,i].tolist() for i,s in enumerate(symbols)})
    capabilities=integration_capabilities()
    identity=digest(dict(version=3,panel=packet,finrl=finrl))
    key="quant_integrations:analytics:"+identity
    old=db.one("SELECT value FROM app_config WHERE key=%s",(key,))
    if old:analytics=old["value"]
    elif len(dates)>=180:
        # Register benchmark before training, even if it fails or times out.
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("quant_method_trial:"+identity,Jsonb(dict(state="REGISTERED",registered_at=stamp.isoformat(),
                method="GS_DIAGNOSTICS_AND_FINRL" if finrl else "GS_DIAGNOSTICS",dataset=identity))))
        analytics=dict(gs_quant=run_engine("gs_quant",packet),
            finrl=run_engine("finrl",packet) if finrl else dict(status="MANUAL_TRAINING_NOT_REQUESTED",operational=False))
        artifact=analytics["finrl"].pop("artifact",None)
        if artifact:
            artifact_id=digest(artifact)
            db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                ("quant_integrations_model:"+artifact_id,Jsonb(dict(model=artifact,dataset=identity))))
            analytics["finrl"]["artifact_id"]=artifact_id
        # A missing runtime or timeout can be resolved without changing the panel.
        if analytics["gs_quant"]["status"]=="OFFLINE_ANALYTICS_COMPUTED" and (
                not finrl or analytics["finrl"]["status"]=="FINRL_SHADOW_BENCHMARK"):
            db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",(key,Jsonb(analytics)))
        db.execute("UPDATE app_config SET value=value||%s::jsonb,updated_at=now() WHERE key=%s",
            (Jsonb(dict(state="EVALUATED",results={k:v["status"] for k,v in analytics.items()})),"quant_method_trial:"+identity))
    else:analytics=dict(gs_quant=dict(status="INSUFFICIENT_PANEL"),finrl=dict(status="INSUFFICIENT_PANEL"))
    replay = close_replay(histories,through=stamp.date())
    execution = dict(nautilus=dict(status="INSUFFICIENT_PANEL",operational=False), replay_id=None)
    if replay:
        replay_id = digest(replay)
        execution.update(replay_id=replay_id,symbol=replay["symbol"])
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                   (REPLAY_PREFIX+replay_id,Jsonb(replay)))
        result_key = "quant_replay_nautilus:1:"+replay_id
        previous = db.one("SELECT value FROM app_config WHERE key=%s",(result_key,))
        result = previous["value"] if previous else run_engine("nautilus",replay,timeout=35)
        if not previous and result["status"]=="NAUTILUS_REPLAY_COMPLETE":
            db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
                       (result_key,Jsonb(result)))
        execution["nautilus"] = result
    tv=tradingview_candles(tradingview_symbol) if tradingview_symbol else dict(status="SYMBOL_NOT_REQUESTED")
    if tv.get("status")=="RESEARCH_DATA":
        from datetime import datetime,timezone
        import numpy as np
        from .quant_statistics import spectral_features
        completed=[r for r in tv["candles"] if datetime.fromtimestamp(float(r["time"]),timezone.utc).date()<stamp.date()]
        tv["causal_daily_features"]=spectral_features(np.log([float(r["close"]) for r in completed]))
        tv["feature_scope"]="COMPLETED_DAILY_BARS_ONLY_NO_CROSS_PROVIDER_MERGE"
    book=dict(status="SYMBOL_NOT_REQUESTED")
    if book_symbol:
        from finding_alphas.market_data.depth import capture_coinbase
        book=capture_coinbase(book_symbol)
        db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()",
            ("orderbook:"+book_symbol,Jsonb(book)))
    report=dict(version="optional-quant-integrations-2",as_of=stamp.isoformat(),dataset_id=identity,
        status="RESEARCH_ONLY",operational=False,observations=len(dates),symbols=symbols,
        panel_engine=panel_engine,capabilities=capabilities,execution=execution,**analytics,tradingview=tv,orderbook=book,
        limitations=["Las analíticas externas contrastan el panel de investigación; no autorizan compras.",
            "FinRL requiere validación y replay fiscal del libro antes de cualquier propuesta operativa."])
    with db.transaction() as conn:
        conn.execute("INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING",
            ("quant_integrations:archive:"+digest(report),Jsonb(report)))
        publish_current_research(conn,INTEGRATIONS_KEY,report)
    return report
