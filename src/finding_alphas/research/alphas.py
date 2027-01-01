"""Versioned economic hypotheses built only from an immutable dated dossier."""
from datetime import datetime,timedelta
from hashlib import sha256
import json
from math import isfinite, log1p

import numpy as np


ALPHA_VERSION = "economic-alpha-4"
FEATURE_NAMES = ("valuation_upside", "earnings_yield", "roic", "roiic", "cash_conversion",
                 "cash_margin", "operating_margin", "momentum_20", "momentum_63", "momentum_252",
                 "drawdown", "volatility", "log_liquidity", "valuation_uncertainty",
                 "business_growth","business_operating_margin","business_growth_uncertainty","disclosure_count",
                 "macro_credit_spread","macro_yield_curve","macro_inflation_yoy","macro_unemployment_change",
                 "net_debt_to_ebitda","interest_coverage","finbert_tone","qlib_return_5","tsfm_return_5",
                 "kronos_local_change_5","fingpt_tone","finer_numeric_candidates","timesfm_return_5")
# A finite, preregistered search space. Adding a hypothesis changes its version
# and creates another counted experiment, rather than silently rerolling a test.
HYPOTHESES = {
    "VALUE": {"valuation_upside": 1., "earnings_yield": 1.},
    "QUALITY": {"roic": 1., "roiic": 1., "cash_conversion": 1., "cash_margin": 1.},
    "MOMENTUM": {"momentum_63": 1., "momentum_252": 1., "volatility": -.5},
    "QUALITY_DIP": {"drawdown": .5, "valuation_upside": 1., "roic": 1., "momentum_20": .25},
    "DEFENSIVE_CASH": {"cash_margin": 1., "cash_conversion": 1., "volatility": -1.},
}


def digest(document):
    return sha256(json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False,
                             default=str).encode()).hexdigest()


def alpha_manifest(snapshot, available_at):
    available = datetime.fromisoformat(available_at)
    observed = datetime.fromisoformat(snapshot["as_of"])
    if available.tzinfo is None or observed.tzinfo is None or available < observed:
        raise ValueError("Las características necesitan disponibilidad posterior al análisis.")
    m, s = snapshot.get("metrics") or {}, snapshot.get("signals") or {}
    v, r = snapshot.get("valuation") or {}, snapshot.get("risks") or {}
    pe, liquidity = m.get("price_earnings"), m.get("daily_turnover_eur")
    values = dict(zip(FEATURE_NAMES, (
        v.get("upside"), 1/pe if pe is not None and isfinite(pe) and pe > 0 else None,
        m.get("roic"), m.get("roiic_5y"), m.get("fcf_conversion"), m.get("cfo_margin"),
        m.get("operating_margin"), s.get("return_20"), s.get("return_63"), s.get("return_252"),
        s.get("peak_to_last"), r.get("annualized_volatility"),
        log1p(liquidity) if liquidity is not None and isfinite(liquidity) and liquidity > 0 else None,
        (v.get("uncertainty") or {}).get("relative_interval_width"))))
    from .intelligence import business_state
    state=snapshot.get("business_state") or business_state(snapshot)
    recent_disclosures=sum(0<=(available.date()-datetime.fromisoformat(f["date"]).date()).days<=90
        for f in snapshot.get("filings",[]) if f.get("date"))
    values.update(business_growth=state.get("growth"),business_operating_margin=state.get("operating_margin"),
        business_growth_uncertainty=state.get("growth_sd"),disclosure_count=float(recent_disclosures))
    # Public current downloads may enter only after actual retrieval, never as
    # reconstructed historical vintages. Missing macro stays missing.
    macro=snapshot.get("macro_context") or {}
    try:
        macro_at=datetime.fromisoformat(macro["available_at"])
        valid_macro=macro_at.tzinfo is not None and timedelta(0)<=available-macro_at<=timedelta(days=3)
    except (KeyError,TypeError,ValueError):valid_macro=False
    measures=macro.get("measures",{}) if valid_macro else {}
    values.update(macro_credit_spread=measures.get("US_CREDIT_SPREAD"),
        macro_yield_curve=measures.get("US_YIELD_CURVE"),macro_inflation_yoy=measures.get("US_INFLATION_YOY"),
        macro_unemployment_change=measures.get("US_UNEMPLOYMENT_CHANGE_6M"),
        net_debt_to_ebitda=m.get("net_debt_to_ebitda"),interest_coverage=m.get("interest_coverage"))
    from .financial_models import MODEL_FEATURES,model_context_at
    context=model_context_at(snapshot.get("financial_model_context") or {},available)
    signals=context.get("signals",{})
    values.update({k:signals.get(k) for k in MODEL_FEATURES})
    values = {k:float(x) if x is not None and isfinite(x) else None for k,x in values.items()}
    document = dict(version=ALPHA_VERSION, analysis_id=str(snapshot["id"]), available_at=available_at,
        values=values, sector=snapshot.get("sector") or "UNKNOWN", country=snapshot.get("country"),
        quotation_currency=(snapshot.get("quote") or {}).get("currency"),
        provenance="IMMUTABLE_DOSSIER_AT_RECORDED_AVAILABILITY")
    return document | dict(hash=digest(document), coverage=sum(x is not None for x in values.values())/len(values))


def neutralized_signals(manifests):
    """Robust cross-sectional ranks, sector residuals and equal treatment of ties."""
    if not manifests:
        return {}
    values = np.array([[m["values"].get(k, np.nan) if m["values"].get(k) is not None else np.nan
                        for k in FEATURE_NAMES] for m in manifests])
    z = np.zeros_like(values)
    for j in range(values.shape[1]):
        valid = np.isfinite(values[:,j])
        if valid.sum() < 5:
            continue
        x = values[valid,j]
        center = np.median(x)
        scale = max(float(1.4826*np.median(abs(x-center))), float(np.std(x))*.1, 1e-8)
        z[valid,j] = np.clip((x-center)/scale, -3, 3)
        for sector in {m["sector"] for m in manifests}:
            mask = np.array([m["sector"] == sector for m in manifests]) & valid
            if mask.sum() >= 5:
                z[mask,j] -= np.mean(z[mask,j])
    result = {}
    for i, manifest in enumerate(manifests):
        signals = {}
        for name, hypothesis in HYPOTHESES.items():
            columns = [(FEATURE_NAMES.index(k),weight) for k,weight in hypothesis.items()]
            observed = [(j,w) for j,w in columns if np.isfinite(values[i,j])]
            signals[name] = (float(sum(z[i,j]*w for j,w in observed)/sum(abs(w) for _,w in observed))
                             if len(observed) >= max(2,len(columns)-1) else None)
        result[manifest["analysis_id"]] = dict(hypotheses=signals,
            coverage=manifest["coverage"], neutralization="Robust z-scores; sector centering only with >=5 peers")
    return result
