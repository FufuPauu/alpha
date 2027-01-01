"""Economic, chronological and numerical checks for capital and graph learning."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import json

import numpy as np
import pytest

from finding_alphas.portfolio.capital_decision import assess_order,attach_capital_risk
from finding_alphas.portfolio.allocation import Candidate
from finding_alphas.research.neural_forecast import _loss,fit_residuals,predict_residuals,HIDDEN
from finding_alphas.research.qualitative import transmission_context,qualitative_context
from finding_alphas.research.alphas import alpha_manifest
from finding_alphas.adapters.mcmcneuro import training_graph


STAMP=datetime(2026,11,26,tzinfo=timezone.utc)


def plan(mean=.03,se=0,variance=.02):
    return dict(symbol="A",mark=dict(unit_eur="100"),metrics=dict(annual_vol=.2),daily_turnover_eur=1e7,
        forecast=dict(horizons={"21":dict(approval_state="APPROVED",sessions=21,available_at=STAMP.isoformat(),
            model_id="model",mean_total_return=mean,parameter_standard_error=se)}),
        capital_risk=dict(sessions=21,covariance_row={"A":variance,"B":variance},
                          risk_aversion=4.,forecast_discount=1.,basis="test covariance"))


def exposure():
    return dict(capital=1_000_000,symbols={})


def test_capital_is_measured_in_euros_and_costs_are_counted_once():
    p=plan(variance=0)
    proof=assess_order(p,10,exposure(),clock=STAMP)
    assert proof["allowed"]
    assert proof["expected_net_eur"]==pytest.approx(30-proof["round_trip_cost_eur"])
    assert proof["certainty_equivalent_eur"]==pytest.approx(proof["expected_net_eur"])
    assert proof["round_trip_cost_eur"]>4  # Exact simulated friction + an impact reference.


def test_positive_return_can_justify_small_entry_and_reject_large_addition():
    p=plan(mean=.03,variance=.2)
    small=assess_order(p,1,exposure(),clock=STAMP)
    large=assess_order(p,10,exposure(),clock=STAMP)
    assert small["allowed"] and not large["allowed"]
    assert large["expected_net_eur"]>0
    assert large["certainty_equivalent_eur"]<0


def test_existing_and_simultaneous_correlated_positions_reduce_marginal_value():
    p=plan(mean=.03,variance=.1)
    empty=assess_order(p,2,exposure(),clock=STAMP)
    held=assess_order(p,2,exposure()|dict(symbols={"B":300_000}),clock=STAMP)
    pending=assess_order(p,2,exposure(),other_orders={"B":dict(market_cents=300_000)},clock=STAMP)
    assert empty["allowed"] and not held["allowed"] and not pending["allowed"]
    assert held["certainty_equivalent_eur"]==pytest.approx(pending["certainty_equivalent_eur"])


def test_uncertainty_can_reject_positive_mean_and_unknown_score_never_becomes_ev():
    p=plan(mean=.03,se=.04,variance=0)
    assert not assess_order(p,10,exposure(),clock=STAMP)["allowed"]
    p.pop("forecast");p["metrics"]["score"]=.9
    proof=assess_order(p,10,exposure(),clock=STAMP)
    assert proof["status"]=="NO_APPROVED_EXPECTATION" and proof["expected_net_eur"] is None


@pytest.mark.parametrize("change",["future","expired","risk_missing","currency_basis","nan","negative_se"])
def test_invalid_evidence_cannot_authorize_economic_order(change):
    p=plan();forecast=p["forecast"]["horizons"]["21"]
    if change=="future":forecast["available_at"]=(STAMP+timedelta(seconds=1)).isoformat()
    if change=="expired":forecast["available_at"]=(STAMP-timedelta(days=8)).isoformat()
    if change=="risk_missing":p.pop("capital_risk")
    if change=="currency_basis":forecast["return_basis"]="NET_RETURN"
    if change=="nan":forecast["mean_total_return"]=float("nan")
    if change=="negative_se":forecast["parameter_standard_error"]=-.01
    assert not assess_order(p,10,exposure(),clock=STAMP)["allowed"]


def test_unknown_position_blocks_only_orders_claiming_economic_expectation():
    assert not assess_order(plan(),2,exposure()|dict(symbols={"UNKNOWN":10_000}),clock=STAMP)["allowed"]


def test_shared_covariance_is_symmetric_and_generated_for_fixed_holdings():
    assets=[Candidate("A","USA","VALUE",.05,.1,.2),Candidate("B","USA","VALUE",.05,.1,.2,fixed=True)]
    plans={a.symbol:{} for a in assets}
    attach_capital_risk(plans,assets,np.random.default_rng(2).normal(0,.01,(120,2)))
    assert plans["A"]["capital_risk"]["covariance_row"]["B"]==pytest.approx(plans["B"]["capital_risk"]["covariance_row"]["A"])


def test_backpropagation_matches_finite_differences():
    rng=np.random.default_rng(91);x=rng.normal(size=(30,3));y=rng.normal(0,.04,30);w=np.ones(30)
    theta=rng.normal(0,.05,3*HIDDEN+2*HIDDEN+1)
    _,gradient=_loss(theta,x,y,w)
    for i in (0,3,20,24,len(theta)-1):
        plus=theta.copy();minus=theta.copy();plus[i]+=1e-6;minus[i]-=1e-6
        numerical=(_loss(plus,x,y,w)[0]-_loss(minus,x,y,w)[0])/2e-6
        assert gradient[i]==pytest.approx(numerical,abs=1e-8)


def test_actual_mcmc_worker_recovers_coactivation_and_reports_provenance():
    rng=np.random.default_rng(7);a=np.tile([-1.,1.],18)
    x=np.c_[a,a,rng.normal(size=len(a)),np.zeros(len(a))]
    graph=training_graph(x,[f"2023-{i:02}" for i in range(len(a))])
    assert graph["status"]=="TRAINING_GRAPH_AVAILABLE",graph
    assert graph["diagnostics"]["upstream_executable_run"] is False
    assert graph["diagnostics"]["max_marginal_error_vs_exact"]<=.12
    assert graph["projection"][3]==[0,0,0,1]  # Constant inputs have no spurious connections.
    assert graph["edge_posterior"][0][1]>.95


def test_mcmc_graph_omits_features_that_become_constant_after_binarisation():
    a=np.tile([-1.,1.],18)
    rare_dip=np.r_[-1.,np.zeros(35)]
    graph=training_graph(np.c_[a,a,rare_dip,rare_dip],[f"{2020+i//12}-{1+i%12:02}" for i in range(36)])
    assert graph["status"]=="TRAINING_GRAPH_AVAILABLE"
    assert graph["signal_columns"]==[0,1]
    assert graph["projection"][2:]==[[0,0,1,0],[0,0,0,1]]


def test_neural_weights_train_and_json_roundtrip_preserves_prediction():
    rng=np.random.default_rng(11);x=rng.normal(size=(240,3));y=.12*np.tanh(x[:,0])
    groups=[f"{2020+i//120}-{1+(i//10)%12:02}" for i in range(240)]
    model=fit_residuals(x,y,np.ones(len(x)),groups)
    prediction,uncertainty=predict_residuals(model,x)
    assert np.mean((prediction-y)**2)<.65*np.mean(y*y)
    assert np.isfinite(uncertainty).all() and (uncertainty>=0).all()
    restored=json.loads(json.dumps(model,allow_nan=False))
    assert np.array_equal(prediction,predict_residuals(restored,x)[0])
    assert all(n["iterations"]>0 for n in model["networks"])


def test_residual_graph_sends_a_weighted_average_to_each_receiving_feature():
    from finding_alphas.research.neural_forecast import VERSION

    graph={"projection":[[.6,.4],[.2,.8]]}
    network=dict(input_weights=[[0.],[0.],[1.],[0.]],hidden_bias=[0.],output_weights=[1.],output_bias=0.)
    model=dict(version=VERSION,graph=graph,networks=[network,network])
    x=np.ones((1,2))
    assert predict_residuals(model,x)[0][0]==pytest.approx(np.tanh(1.))
    legacy=model|dict(version="mcmc-graph-residual-mlp-1")
    assert predict_residuals(legacy,x)[0][0]==pytest.approx(np.tanh(.8))


def test_macro_is_dated_and_transmission_remains_an_explicit_hypothesis():
    snapshot=dict(metrics=dict(net_debt_to_ebitda=4.,operating_margin=.05),macro_context=dict(
        available_at=STAMP.isoformat(),measures=dict(US_CREDIT_SPREAD=6.,US_INFLATION_YOY=.05)))
    context=transmission_context(snapshot,as_of=STAMP)
    assert len(context["chains"])==2 and all(c["pressure_observed"] for c in context["chains"])
    assert not any(c["exposure_verified"] for c in context["chains"])
    assert not transmission_context(snapshot,as_of=STAMP-timedelta(seconds=1))["chains"]
    assert not transmission_context(snapshot,as_of=STAMP+timedelta(days=4))["chains"]


def test_future_documents_are_excluded_from_qualitative_case():
    snapshot=dict(primary_evidence=dict(documents=[dict(id="future",retrieved_at=(STAMP+timedelta(seconds=1)).isoformat()),
        dict(id="now",retrieved_at=STAMP.isoformat(),topic_mentions=["REFINANCING"])]))
    context=qualitative_context(snapshot,as_of=STAMP)
    assert [d["id"] for d in context["primary_documents"]]==["now"]


def test_future_macro_never_enters_neural_features():
    snapshot=dict(id="case",as_of=STAMP.isoformat(),metrics={},macro_context=dict(
        available_at=(STAMP+timedelta(seconds=1)).isoformat(),measures=dict(US_CREDIT_SPREAD=99.)))
    values=alpha_manifest(snapshot,STAMP.isoformat())["values"]
    assert values["macro_credit_spread"] is None


def test_external_model_context_cannot_enter_features_before_it_was_computed():
    snapshot=dict(id="case",as_of=STAMP.isoformat(),metrics={},financial_model_context=dict(
        available_at=(STAMP+timedelta(seconds=1)).isoformat(),signals=dict(finbert_tone=.9,qlib_return_5=.3,tsfm_return_5=.2)))
    values=alpha_manifest(snapshot,STAMP.isoformat())["values"]
    assert all(values[k] is None for k in ("finbert_tone","qlib_return_5","tsfm_return_5"))
    later=STAMP+timedelta(seconds=2)
    assert alpha_manifest(snapshot,later.isoformat())["values"]["finbert_tone"]==.9


def test_integer_batch_rejects_an_order_whose_costs_exceed_approved_expectation():
    from finding_alphas.portfolio.batch import solve_purchases
    from test_quant_batch import intent,empty_exposure
    p=intent("A",100,.032)
    p.update(forecast=plan(mean=.002,variance=0)["forecast"],capital_risk=plan(variance=0)["capital_risk"])
    result=solve_purchases([p],empty_exposure(),2_500_000,140_000,clock=STAMP)
    assert result["orders"]=={} and result["economic_rejections"]==["A"]
    assert result["capital_decisions"]["A"]["expected_net_eur"]<0
