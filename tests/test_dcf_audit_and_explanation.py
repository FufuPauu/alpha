"""Cross-engine identities and forecast assumptions that materially change value."""
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import numpy as np
import openpyxl
import pytest

from config.valuation import ValuationConfig
from data.forecast_inputs import annual_forecasts
from financial_core.dcf_sampling import DcfSampler
from layers.layer_2_fundamental import run as fundamental
from layers.layer_3_cost_capital import run as capital
from reports.company_workbook import build_company_workbook
from valuation.demo import demo_context
from valuation.engine import value_model
from valuation.explanation import build_valuation_explanation
from valuation.models import DCFAssumptions,DiscountConvention,Scenario,ValuationMethod
from valuation.pipeline import analyze


def context(config=None):
    ctx=demo_context(config or ValuationConfig(simulations=100))
    ctx.assumptions=replace(ctx.assumptions,nol_balance=600.,non_operating_assets=75.)
    ctx.results[3]=capital(ctx)
    ctx.results[2]=fundamental(ctx)
    return ctx


def test_sensitivity_revalues_tax_assets_with_each_wacc():
    m=replace(DCFAssumptions(),nol_balance=2000.,non_operating_assets=123.)
    baseline=value_model(m)
    for i,wacc in enumerate(baseline.sensitivity_wacc):
        for j,growth in enumerate(baseline.sensitivity_g):
            if wacc<=growth:continue
            full=value_model(replace(m,wacc_override=wacc,g_terminal=growth))
            assert baseline.sensitivity_price[i][j]==pytest.approx(full.target_price,rel=1e-12)
    assert value_model(replace(m,wacc_override=baseline.wacc+.01)).nol_pv<baseline.nol_pv


def test_terminal_does_not_perpetuate_a_one_time_working_capital_build():
    m=replace(DCFAssumptions(),n_years=2,revenue0=100.,growth=[.5,.5],ebit_margin=[.2,.2],
        da_pct_sales=.03,capex_pct_sales=.05,nwc_forecast=[.2,.4],nwc0=20.,deferred_revenue0=0.,g_terminal=.02)
    r=value_model(m)
    # The final explicit year has a large inventory/working-capital transition.
    assert r.fcff[-1]<0
    expected=(r.nopat[-1]+r.da[-1]-r.capex[-1])*1.02-r.nwc[-1]*.02
    assert r.terminal_fcff==pytest.approx(expected)
    assert r.terminal_fcff>0 and r.tv>0
    assert r.terminal_components["delta_nwc"]==pytest.approx(r.nwc[-1]*.02)
    assert r.tv==pytest.approx(r.terminal_fcff/(r.wacc-.02))
    assert r.terminal_fcff!=pytest.approx(r.fcff[-1]*1.02)


def test_independent_cascade_rejects_corrupted_first_terminal_flow():
    from validation.math_cascade import equity_checks
    ctx=context()
    ctx.results[2].metrics["scenarios"]["bear"]["terminal_fcff"]+=10.
    rows=equity_checks(ctx)
    assert any(r["check"]=="M-05 terminal/EV bear" and r["status"]=="FAIL" for r in rows)


def test_overflow_is_rejected_before_a_price_is_emitted():
    with np.errstate(over="ignore",invalid="ignore"):
        with pytest.raises(ValueError,match="finite numerical range"):
            value_model(replace(DCFAssumptions(),n_years=15,revenue0=1e300,growth=[100.]*15))


@pytest.mark.parametrize("method",[ValuationMethod.APV,ValuationMethod.EVA])
def test_unimplemented_alternative_price_method_is_not_silently_replaced(method):
    with pytest.raises(ValueError,match="diagnósticos parciales"):
        value_model(replace(DCFAssumptions(),method=method))
    diagnostics=value_model(DCFAssumptions())
    assert np.isfinite(diagnostics.apv) and np.isfinite(diagnostics.ev_eva)


def test_mc_recomputes_nol_utilization_and_discount_per_path():
    cfg=ValuationConfig(simulations=100,growth_sigma=0.,margin_sigma=.04,wacc_sigma=.01,terminal_growth_sigma=0.)
    ctx=context(cfg);sampler=DcfSampler(ctx)
    z=np.array([[0.,-6.,-1.5,0.],[0.,4.,1.,0.]])
    class Fixed:
        def standard_normal(self,shape):
            assert shape==z.shape
            return z.copy()
    sampler.rng=Fixed()
    sampled=sampler.draw(2)
    for i in range(2):
        model=replace(ctx.assumptions,scenario=Scenario.BASE,
            ebit_margin=[v+z[i,1]*cfg.margin_sigma for v in ctx.assumptions.ebit_margin],
            wacc_override=ctx.results[2].metrics["wacc"]+z[i,2]*cfg.wacc_sigma)
        full=value_model(model)
        assert sampled[i]==pytest.approx(full.target_price,rel=1e-12)
    assert value_model(replace(ctx.assumptions,ebit_margin=[v-.24 for v in ctx.assumptions.ebit_margin])).nol_pv==0


def test_historical_dependence_is_reported_and_custom_cross_dependence_is_not_ignored():
    cfg=ValuationConfig(simulations=100,mc_distribution="historical_bootstrap")
    ctx=context(cfg)
    ctx.data["dcf_driver_calibration"]={"residuals":[[.05,.02],[-.05,-.02]]*4,"block_length":2}
    sampler=DcfSampler(ctx)
    assert sampler.assumed_correlation[0,1]==pytest.approx(1.)
    assert np.all(sampler.assumed_correlation[:2,2:]==0)
    requested=np.eye(4);requested[0,2]=requested[2,0]=.2
    ctx.data["dcf_correlation"]=requested.tolist()
    with pytest.raises(ValueError,match="custom full correlation"):
        DcfSampler(ctx)


@pytest.mark.parametrize("convention",list(DiscountConvention))
@pytest.mark.parametrize("distribution",["normal","student_t","historical_bootstrap"])
def test_all_distributions_reconcile_dcf_when_uncertainty_is_explicitly_zero(convention,distribution):
    cfg=ValuationConfig(simulations=100,growth_sigma=0.,margin_sigma=0.,wacc_sigma=0.,terminal_growth_sigma=0.,
                        mc_distribution=distribution,mc_historical_shock_scale=0.)
    ctx=context(cfg);ctx.assumptions.discount=convention
    ctx.data["dcf_driver_calibration"]={"residuals":[[.05,.02],[-.05,-.02]]*4,"block_length":2}
    ctx.results[2]=fundamental(ctx)
    sampled=DcfSampler(ctx).draw(100)
    assert np.allclose(sampled,ctx.results[2].metrics["base_price"],rtol=1e-12,atol=1e-12)


def annual_data():
    rows=[dict(period=f"{year}-12-31",fiscal_label=str(year),currency="USD",values={k:dict(value=v) for k,v in dict(revenue=100.,ebit=-40.,capex=10.,depreciation=5.).items()}) for year in range(2026,2021,-1)]
    def field(code,values):return dict(code=code,unit="money",points=[dict(fiscalLabel=str(year),estMedian=value,isReported=False,estimateDate="2026-11-01",estCount=6) for year,value in values])
    return dict(statements=rows,consensus_estimates=dict(currency="USD",fields=[field("revenue",[(2027,110.),(2028,120.)]),field("ebit",[(2027,5.),(2028,10.)])]))


def test_positive_forward_profitability_is_not_silently_reverted_to_loss_regime():
    m=DCFAssumptions(revenue0=100.,ebit_margin=[-.4]*5,n_years=5,currency="USD")
    data=annual_data();out=annual_forecasts(m,data,5)
    assert out.ebit_margin[:2]==pytest.approx([5/110,10/120])
    assert out.ebit_margin[2:]==pytest.approx([10/120]*3)
    normal=data["forecast_basis"]["terminal_normalization"]
    assert normal["historical_margin_median"]==-.4
    assert "dated analyst" in normal["margin_policy"]
    # The policy can also lower a terminal margin; it does not select for upside.
    data=annual_data()
    for row in data["statements"]:row["values"]["ebit"]["value"]=40.
    out=annual_forecasts(replace(m,ebit_margin=[.4]*5),data,5)
    assert out.ebit_margin[-1]==pytest.approx(10/120)


def test_analyst_forecast_overrides_are_explicit_and_reconcile_operating_math():
    m=DCFAssumptions(revenue0=100.,ebit_margin=[-.4]*5,n_years=5,currency="USD",nwc0=8.,deferred_revenue0=0.)
    values=dict(terminal_operating_margin=.15,terminal_da_pct=.04,terminal_capex_pct=.08,terminal_nwc_pct=.1)
    data=annual_data();out=annual_forecasts(m,data,5,overrides=values)
    assert out.ebit_margin[-1]==.15 and out.da_forecast[-1]==.04 and out.capex_forecast[-1]==.08 and out.nwc_forecast[-1]==.1
    assert data["forecast_basis"]["terminal_normalization"]["analyst_overrides"]==values
    value=value_model(out)
    assert value.fcff[-1]==pytest.approx(value.nopat[-1]+value.revenue[-1]*(.04-.08)-value.delta_nwc[-1])
    assert m.ebit_margin==[-.4]*5
    for invalid in ({"terminal_operating_margin":float("nan")},{"terminal_capex_pct":-.1},{"misspelt_terminal_margin":.1}):
        with pytest.raises(ValueError):annual_forecasts(m,annual_data(),5,overrides=invalid)


def test_valuation_dossier_reconciles_price_and_does_not_force_positive_upside():
    ctx=context();ctx.assumptions.market_price=10000.
    result=analyze(ctx);diagnosis=build_valuation_explanation(result)
    assert diagnosis["base_upside"]<0
    assert diagnosis["model_base_price"]==pytest.approx(result["layers"]["2"]["metrics"]["base_price"])
    assert sum(c["per_share"] for c in diagnosis["bridge_components"])==pytest.approx(diagnosis["model_base_price"])
    for row in diagnosis["fcff_projection"]:
        assert row["fcff"]==pytest.approx(row["nopat"]+row["depreciation"]-row["capex"]-row["delta_nwc"])
    assert all(r["status"]!="SOLVED" or abs(r.get("reconciliation_error",0))<1e-4 for r in diagnosis["implied_assumptions"])
    assert "no prueba" in diagnosis["summary"]
    assert any(r["id"]=="business_scope" for r in diagnosis["model_risks"])


def test_sensitivity_workbook_uses_discounted_nol_cash_flows_not_base_pv():
    result=analyze(context())
    content=build_company_workbook(result)
    book=openpyxl.load_workbook(BytesIO(content),data_only=False)
    formula=book["09_Sensibilidad"]["D7"].value
    assert "B36" in formula and "45*'01_Inputs'!B24" in formula
    cached=openpyxl.load_workbook(BytesIO(content),data_only=True)
    assert cached["09_Sensibilidad"]["D7"].value==pytest.approx(result["layers"]["2"]["metrics"]["sensitivity"]["prices"][0][0])
