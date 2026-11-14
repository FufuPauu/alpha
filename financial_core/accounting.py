"""Financial screening using matched historical periods and explicit availability."""
import math
from datetime import datetime


def ratio(a, b):
    if a is None or b is None or not math.isfinite(a) or not math.isfinite(b) or b <= 0:
        return None
    return a/b


def financial_diagnostics(statements: list[dict], market_equity: float, industrial=False) -> dict:
    if not statements:
        return {"status": "UNAVAILABLE", "missing": ["historical statements"]}
    def values(record):
        return {k: v["value"] for k, v in record.get("values", {}).items()}
    cur = values(statements[0])
    comparable=False
    if len(statements)>1:
        try:
            gap=(datetime.fromisoformat(statements[0]["period"])-datetime.fromisoformat(statements[1]["period"])).days
            comparable=330<=gap<=380 and statements[0].get("currency")==statements[1].get("currency") and bool(statements[0].get("currency"))
        except (ValueError,KeyError,TypeError):pass
    # Two-year or cross-currency differences do not represent annual changes
    # in the published screening models, and must not trigger distress overrides.
    prev = values(statements[1]) if comparable else {}
    scores, missing, flags = {}, [], []
    if len(statements)>1 and not comparable:
        flags.append("Comparación anual omitida: el periodo anterior no es un FY consecutivo de la misma divisa. No se calculan Beneish/Piotroski con un salto de años o monedas.")
    rev, assets = cur.get("revenue"), cur.get("assets")
    ni, cfo = cur.get("net_income"), cur.get("operating_cashflow")
    scores["cfo_net_income"] = ratio(cfo, ni)
    scores["accruals_ni_minus_cfo_to_assets"] = (ni-cfo)/assets if None not in (ni, cfo, assets) and assets > 0 else None
    scores["fcf_to_equity_proxy"] = cfo-cur["capex"] if cfo is not None and cur.get("capex") is not None else None
    scores["interest_coverage"] = ratio(cur.get("ebit"), cur.get("interest"))
    ebitda = cur["ebit"]+cur["depreciation"] if cur.get("ebit") is not None and cur.get("depreciation") is not None else None
    scores["net_debt_to_ebitda"] = ratio(cur["debt"]-cur["cash"], ebitda) if None not in (cur.get("debt"), cur.get("cash")) else None
    z_keys = ("current_assets", "current_liabilities", "retained_earnings", "ebit", "assets", "liabilities", "revenue")
    if industrial and all(cur.get(k) is not None for k in z_keys) and assets > 0 and cur["liabilities"] > 0:
        scores["altman_z"] = (1.2*(cur["current_assets"]-cur["current_liabilities"])/assets+1.4*cur["retained_earnings"]/assets
                               +3.3*cur["ebit"]/assets+.6*market_equity/cur["liabilities"]+cur["revenue"]/assets)
    else:
        missing.append("Altman: requiere manufacturera cotizada y balance completo; no se aplica a todo sector")
    names = ("net_income", "assets", "operating_cashflow", "long_term_debt", "current_assets", "current_liabilities", "gross_profit", "revenue", "basic_shares")
    if all(cur.get(k) is not None for k in names) and all(prev.get(k) is not None for k in names if k != "operating_cashflow"):
        roa, old_roa = ratio(ni, assets), ratio(prev["net_income"], prev["assets"])
        metrics = [roa is not None and roa > 0, cfo > 0, roa is not None and old_roa is not None and roa > old_roa,
            cfo > ni, ratio(cur["long_term_debt"], assets) < ratio(prev["long_term_debt"], prev["assets"]),
            ratio(cur["current_assets"], cur["current_liabilities"]) > ratio(prev["current_assets"], prev["current_liabilities"]),
            cur["basic_shares"] <= prev["basic_shares"], ratio(cur["gross_profit"], rev) > ratio(prev["gross_profit"], prev["revenue"]),
            ratio(rev, assets) > ratio(prev["revenue"], prev["assets"])] if min(assets, prev["assets"], rev, prev["revenue"], cur["current_liabilities"], prev["current_liabilities"]) > 0 else None
        if metrics is not None:
            scores["piotroski_f_proxy"] = sum(metrics)
            scores["piotroski_components"] = metrics
            flags.append("Piotroski proxy: activos de cierre y acciones medias anuales, no emisión neta verificada")
    else:
        missing.append("Piotroski: faltan dos periodos completos; no se imputan ceros")
    bkeys = ("revenue", "assets", "receivables", "gross_profit", "current_assets", "ppe", "depreciation", "sga", "long_term_debt", "current_liabilities")
    if all(cur.get(k) is not None for k in bkeys) and all(prev.get(k) is not None for k in bkeys) and ni is not None and cfo is not None and min(cur["assets"],prev["assets"],cur["revenue"],prev["revenue"])>0:
        div = lambda a, b: ratio(a, b)
        nested = lambda a, b: div(a, b) if None not in (a, b) else None
        idx = dict(DSRI=nested(div(cur["receivables"], rev), div(prev["receivables"], prev["revenue"])),
            GMI=nested(div(prev["gross_profit"], prev["revenue"]), div(cur["gross_profit"], rev)),
            AQI=nested(1-(cur["current_assets"]+cur["ppe"])/assets, 1-(prev["current_assets"]+prev["ppe"])/prev["assets"]),
            SGI=div(rev, prev["revenue"]), DEPI=nested(div(prev["depreciation"], prev["ppe"]+prev["depreciation"]),div(cur["depreciation"],cur["ppe"]+cur["depreciation"])),
            SGAI=nested(div(cur["sga"],rev), div(prev["sga"],prev["revenue"])), TATA=(ni-cfo)/assets,
            LVGI=nested(div(cur["long_term_debt"]+cur["current_liabilities"],assets),div(prev["long_term_debt"]+prev["current_liabilities"],prev["assets"])))
        if all(v is not None for v in idx.values()):
            scores["beneish_indices"] = idx
            scores["beneish_m"] = -4.84+.92*idx["DSRI"]+.528*idx["GMI"]+.404*idx["AQI"]+.892*idx["SGI"]+.115*idx["DEPI"]-.172*idx["SGAI"]+4.679*idx["TATA"]-.327*idx["LVGI"]
    else:
        missing.append("Beneish: faltan magnitudes/periodos; sin score en vez de falsa seguridad")
    return dict(status="OK", period=statements[0]["period"], previous_period=statements[1]["period"] if comparable else None,annual_comparison_available=comparable,
                metrics=scores, missing=missing, notes=flags+["CFO−Capex es proxy de FCF al accionista, no FCFF; bajo ratio de caja no prueba fraude."])
