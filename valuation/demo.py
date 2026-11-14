"""Explicitly illustrative fixture; never a fallback for failed market downloads."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import numpy as np
from config.valuation import ValuationConfig
from financial_core.conventions import DiscountCurve
from financial_core.pricing import bsm
from layers.contracts import AnalysisContext
from valuation.models import DCFAssumptions, DiscountConvention


def demo_context(config=None):
    cfg = config or ValuationConfig()
    m = DCFAssumptions(company="Empresa ilustrativa · sin datos de mercado", ticker="DEMO", market_price=40.,
                      erp=cfg.equity_risk_premium, discount=DiscountConvention.YEAR_END,
                      n_years=5, g_terminal=.02, deferred_revenue0=0., nwc0=80.,
                      lease_pv=0., options_rsu=0., sbc_proceeds=0., shares_basic=100.,
                      equity_value_market=4000., debt_value_market=1000., gross_debt=1000.)
    curve = DiscountCurve.flat(.04, m.currency)
    peers = [dict(symbol=f"PEER{i}", sector="Industrials", currency="USD", market_cap=4000+i*100,
                  ev_ebitda=10+i*.4, forward_pe=15+i*.5, price_book=2+i*.1, ev_revenue=2.5+i*.1,
                  ev_fcf=17+i*.5) for i in range(6)]
    quotes = []
    for t in (.5, 1., 2.):
        for k in (30., 35., 40., 45., 50.):
            for kind in ("call", "put"):
                price = bsm(m.market_price, k, t, .25+.1*abs(np.log(k/40)), curve, kind=kind)["price"]
                quotes.append(dict(strike=k, time_years=t, kind=kind, bid=max(price-.01, .001), ask=price+.01,
                                   exercise_style="european", source="illustrative analytical quote"))
    rng = np.random.default_rng(cfg.seed)
    closes = (40*np.exp(np.cumsum(rng.normal(0, .015, 504)))).tolist()
    evidence = "Ejemplo ilustrativo generado localmente, no observación real"
    data = dict(fundamentals=dict(sector="Industrials", ebitda=260., forward_eps=2.5, fcff=180.,
                    book_value_per_share=20., payout_ratio=.4, dividend_per_share=1., dividend_growth=.04),
        peers=peers, discount_curve=curve, options=quotes, historical_vol=[.2, .22, .25, .3, .35], closes=closes,
        qualitative=dict(scores=dict(moat=.7, management=.6, esg=.55, competitive_dynamics=.65, regulatory_safety=.7),
                         sources=[evidence], summary="Ejemplo para revisar el flujo de análisis.", origin="illustrative", confidence=.5),
        macro=dict(gdp_growth=.025, pmi=52., yield_spread=.005, inflation=.025, output_gap=0., neutral_real_rate=.01),
        bonds=[dict(identifier="DEMO-BOND", contract=dict(face=100., coupon_rate=.05, maturity_years=5., currency="USD"), dirty_price=101.)],
        merton_inputs=dict(equity=4000., debt_face=1000., equity_vol=.25, time=1.), credit_spread_trend=.001,
        accounting=dict(altman=dict(applicable_public_manufacturer=True, total_assets=6000., total_liabilities=2000.,
                        working_capital=500., retained_earnings=1000., ebit=200., market_equity=4000., sales=1000.),
                        beneish_indices=dict(DSRI=1., GMI=1., AQI=1., SGI=1.05, DEPI=1., SGAI=1., TATA=.01, LVGI=1.)),
        bots=dict(consensus=dict(source=evidence, target_mean=45., analyst_count=8),
                  news=dict(source=evidence, sentiment_records=[dict(score=.2, age_days=5, model_source="illustrative scored evidence")]),
                  insiders=dict(source=evidence, transactions=[dict(side="buy", value_usd=150000, age_days=10, open_market=True, insider_id="demo")]),
                  short=dict(source=evidence, short_fraction_float=.04),
                  options_flow=dict(source=evidence, records=[dict(kind="call", strike=45., volume=600, open_interest=100)]),
                  macro_narrative=dict(source=evidence, signal=.2, narrative="Contexto ilustrativo de expansión moderada.", model_source="illustrative narrative")))
    return AnalysisContext(m, cfg, data=data, source=evidence, mode="illustrative", data_quality=.6)
