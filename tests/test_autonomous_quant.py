from copy import deepcopy
from datetime import date,datetime,time,timedelta,timezone
from uuid import uuid4

import numpy as np
import pytest

from finding_alphas.db import Jsonb,now
from finding_alphas.research.alphas import ALPHA_VERSION,FEATURE_NAMES,alpha_manifest,digest,neutralized_signals
from finding_alphas.research.regimes import regime_filter
from finding_alphas.research.validation import benjamini_hochberg,purged_split,selection_statistics
from finding_alphas.research.forecasts import fit_horizon,predict_horizons,FORECAST_VERSION
from finding_alphas.portfolio.allocation import Candidate
from finding_alphas.portfolio.factors import factor_risk
from finding_alphas.portfolio.planning import plan_sequence,execution_drag
from finding_alphas.portfolio.replay import replay_manager
from finding_alphas.portfolio.attribution import decision_feedback
from test_rebuild_integration import services,sample


def test_alpha_features_are_immutable_and_available_only_after_the_dossier():
    s=sample(uuid4());before=deepcopy(s)
    at=datetime.fromisoformat(s["as_of"])
    m=alpha_manifest(s,s["as_of"])
    assert m["hash"]==alpha_manifest(s,s["as_of"])["hash"] and s==before
    assert m["values"]["earnings_yield"]==.25
    with pytest.raises(ValueError):
        alpha_manifest(s,(at-timedelta(seconds=1)).isoformat())


def test_sector_neutralization_treats_identical_companies_identically():
    manifests=[]
    for i in range(12):
        s=sample(uuid4())|dict(sector="Software")
        s["metrics"].update(roic=.2,roiic_5y=.2,cfo_margin=.2)
        manifests.append(alpha_manifest(s,s["as_of"]))
    scores=neutralized_signals(manifests)
    assert len({r["hypotheses"]["VALUE"] for r in scores.values()})==1
    assert all(r["hypotheses"]["QUALITY"]==pytest.approx(0) for r in scores.values())


def test_regime_filter_prefix_cannot_change_when_future_returns_are_appended():
    x=np.random.default_rng(4).normal(0,.005,180)
    short=regime_filter(x[:100],trace=True)
    full=regime_filter(x,trace=True)
    assert short["trace"]==full["trace"][:100]
    assert 0<=full["change_probability"]<=1
    shocked=regime_filter(np.r_[x,np.tile([-.08,.08],10)])
    assert shocked["volatility_ratio"]>full["volatility_ratio"]


def test_factor_decomposition_reconciles_variance_and_discloses_shared_sector():
    rng=np.random.default_rng(2)
    market=rng.normal(0,.01,150)
    x=np.column_stack([market+rng.normal(0,.001,150) for _ in range(4)])
    result=factor_risk(x,list("ABCD"),[.1]*4,{s:dict(sector="Software",country="US") for s in "ABCD"})
    assert sum(f["variance_contribution"] for f in result["factors"])+result["residual_variance"]==pytest.approx(result["portfolio_variance"])
    assert result["concentration"]["sector"]["Software"]==pytest.approx(.4)


def forecast(total,active=None,se=.001):
    return dict(horizons={"21":dict(approval_state="APPROVED",mean_total_return=total,mean_active_return=total if active is None else active,
        parameter_standard_error=se)})


def test_economic_planner_chooses_cash_when_returns_do_not_pay_for_risk_and_costs():
    assets=[Candidate("A","USA","VALUE",0,.1,.2)]
    x=np.random.default_rng(3).normal(0,.01,(120,1))
    result=plan_sequence(assets,x,{"A":forecast(-.03)})
    assert result["status"]=="PLANNED"
    assert result["weights"]["A"]==pytest.approx(0,abs=1e-6)
    assert len(result["sequence"])==3 and len(result["alternatives"])==2


@pytest.mark.parametrize("fixed_forecast",[{},{"FIXED":forecast(.01)}])
def test_economic_planner_respects_fixed_holdings_turnover_and_joint_caps(fixed_forecast):
    assets=[Candidate("FIXED","USA","VALUE",.12,.12,0,fixed=True),
            Candidate("NEW","EUROPE","SMALL_MID",0,.1,.2)]
    x=np.random.default_rng(3).normal(0,.01,(120,2))
    result=plan_sequence(assets,x,fixed_forecast | {"NEW":forecast(.12)},turnover_budget=.03)
    assert result["status"]=="PLANNED"
    assert result["weights"]["FIXED"]==pytest.approx(.12)
    assert 0<result["weights"]["NEW"]<=.030001
    for stage in result["sequence"]:
        assert stage["FIXED"]==pytest.approx(.12) and stage["NEW"]<=.100001


def test_planner_cannot_treat_an_unapproved_forecast_as_a_prediction():
    assets=[Candidate("A","USA","VALUE",0,.1,.2)]
    x=np.zeros((100,1))
    assert plan_sequence(assets,x,{})["status"]=="NO_APPROVED_FORECAST"
    assert plan_sequence(assets,x,{"A":forecast(.1)},blocked=True)["status"]=="PORTFOLIO_GUARD"
    assert execution_drag(100,550,500000,.2)["fraction"]>execution_drag(100,550,5e8,.2)["fraction"]


def test_planner_can_wait_when_the_longer_horizon_is_better_than_the_immediate_one():
    f=forecast(-.03)
    f["horizons"]["63"]=dict(approval_state="APPROVED",mean_total_return=.20,parameter_standard_error=.001)
    result=plan_sequence([Candidate("A","USA","VALUE",0,.1,.2)],np.zeros((100,1)),{"A":f},turnover_budget=.20)
    assert result["status"]=="PLANNED" and result["weights"]["A"]==pytest.approx(0,abs=1e-6)
    assert result["sequence"][1]["A"]>0


def training_rows(months=48):
    rows=[]
    for step in range(months):
        year,month=2018+step//12,step%12+1
        for issuer in range(14):
            entry=date(year,month,1)+timedelta(days=issuer)
            values={k:.1+(issuer%3)*.01 for k in FEATURE_NAMES}
            values["volatility"]=.2
            values["log_liquidity"]=16.
            m=dict(version=ALPHA_VERSION,analysis_id=f"{step}:{issuer}",available_at=str(entry)+"T00:00:00+00:00",
                values=values,sector="Software",coverage=1.)
            m["hash"]=digest(m)
            gross=.12+(issuer%3)*.005+.002*np.sin(step)
            rows.append(dict(analysis_id=m["analysis_id"],issuer_key=f"{step}:{issuer}",alpha=m,
                entry=str(entry),exit=str(entry+timedelta(days=28)),gross_return=gross,
                net_return=gross-.004,benchmark_return=.01,base_currency="EUR"))
    return rows


def test_forecast_uses_independent_outer_period_and_cannot_predict_before_fit():
    rows=training_rows()
    cutoff=datetime(2023,1,1,tzinfo=timezone.utc)
    result=fit_horizon(rows,horizon=21,as_of=cutoff,total_trials=4,universe_verified=True)
    assert result["status"]=="APPROVED",result
    model=result["model"]
    assert model["selection_training_last_exit"]<model["validation_first_entry"]<model["test_first_entry"]
    bundle=dict(version=FORECAST_VERSION,approved_models={"cohort|21":model})
    manifest=rows[-1]["alpha"]
    assert predict_horizons(manifest,bundle,clock=cutoff,cohort="cohort")["horizons"]["21"]["mean_total_return"]>0
    assert not predict_horizons(manifest,bundle,clock=cutoff-timedelta(days=1),cohort="cohort")["horizons"]
    assert not predict_horizons(manifest,bundle,clock=cutoff+timedelta(days=8),cohort="cohort")["horizons"]
    assert not predict_horizons(manifest,bundle,clock=cutoff,cohort="different")["horizons"]
    previous=predict_horizons(manifest,bundle,clock=cutoff,cohort="cohort")["horizons"]["21"]
    bundle["monitoring"]={f"cohort|{model['family']}|21":dict(status="MONITORED",uncertainty_multiplier=2,
        optimism_correction=-.02)}
    monitored=predict_horizons(manifest,bundle,clock=cutoff,cohort="cohort")["horizons"]["21"]
    assert monitored["mean_active_return"]==pytest.approx(previous["mean_active_return"]-.02)
    assert monitored["p95_active"]-monitored["p05_active"]==pytest.approx(2*(previous["p95_active"]-previous["p05_active"]))


def test_healthy_prediction_statistics_cannot_certify_a_survivorship_biased_universe():
    result=fit_horizon(training_rows(),horizon=21,as_of=datetime(2023,1,1,tzinfo=timezone.utc),
                       total_trials=4,universe_verified=False)
    assert result["model"]["status"]=="SHADOW"
    assert "UNIVERSE_NOT_POINT_IN_TIME_VERIFIED" in result["rejection_reasons"]


def test_an_outer_test_failure_cannot_be_hidden_by_good_training_results():
    rows=training_rows()
    for r in rows:
        if r["entry"]>="2021-01":
            r["gross_return"]=-.2;r["net_return"]=-.204
    result=fit_horizon(rows,horizon=21,as_of=datetime(2023,1,1,tzinfo=timezone.utc),total_trials=4,universe_verified=True)
    assert result["model"]["status"]=="SHADOW" and result["outer_model_mse"]>result["outer_baseline_mse"]


def test_multiplicity_controls_are_monotone_in_number_of_trials():
    x=np.random.default_rng(19).normal(.02,.04,36)
    assert selection_statistics(x,trials=1000)["deflated_sharpe_probability"]<selection_statistics(x,trials=1)["deflated_sharpe_probability"]
    assert benjamini_hochberg([.001,.01,.2])==pytest.approx([.003,.015,.2])


def test_overlapping_monthly_forecasts_do_not_create_independent_test_evidence():
    rows=training_rows(months=70)
    for row in rows:
        row["exit"]=str(date.fromisoformat(row["entry"])+timedelta(days=330))
    result=fit_horizon(rows,horizon=252,as_of=datetime(2026,1,1,tzinfo=timezone.utc),
                       total_trials=1,universe_verified=True)
    assert result["status"]=="SHADOW_VALIDATED"
    assert result["outer_nonoverlapping_blocks"] < 3
    assert result["selection_statistics"]["deflated_sharpe_probability"] is None


def test_shadow_refits_cannot_use_labels_from_the_future():
    from finding_alphas.research.forecasts import rolling_shadow_forecaster
    from finding_alphas.portfolio.learning import cohort_key
    from finding_alphas.portfolio.policy import POLICY_VERSION
    from finding_alphas.portfolio.allocation import POLICY
    from finding_alphas.research.service import RESEARCH_VERSION
    rows=training_rows()
    clock=datetime(2020,3,1,tzinfo=timezone.utc)
    s=sample(uuid4())|dict(as_of=clock.isoformat())
    s["selection_evidence"]=dict(available_at=clock.isoformat(),policy_version=POLICY_VERSION,signal_version=POLICY,filters={})
    key=cohort_key(RESEARCH_VERSION,POLICY_VERSION,POLICY,{})
    first=rolling_shadow_forecaster({(key,21):rows},family="LINEAR")(s,clock)
    altered=deepcopy(rows)
    for r in altered:
        if r["exit"]>=str(clock.date()):
            r["gross_return"]=-.99
    second=rolling_shadow_forecaster({(key,21):altered},family="LINEAR")(s,clock)
    assert first==second and first["horizons"]["21"]["latest_training_label"]<str(clock.date())


def replay_forecast(snapshot, clock):
    """Known positive fixture to exercise settlement after the EV gate."""
    return dict(horizons={"21":dict(approval_state="SHADOW",sessions=21,available_at=snapshot["as_of"],
                                    mean_total_return=.05,parameter_standard_error=.001,model_id="fixture")})


def replay_fixture():
    start=date(2020,1,1)
    days=[start+timedelta(days=i) for i in range(200)]
    prices={str(d):100. for d in days}
    prices.update({str(d):100+i%2 for i,d in enumerate(days[:100])})
    at=datetime.combine(days[100],time.max,tzinfo=timezone.utc)
    s=sample(uuid4())|dict(status="COMPLETE",as_of=at.isoformat(),reporting_currency="EUR",
                         signals=dict(return_63=.1,return_20=.02))
    s["quote"]["price"]="100";s["risks"]["annualized_volatility"]=.2
    s["metrics"]["free_cash_flow"]=1e8
    s["valuation"]["uncertainty"].update(p10=80,relative_interval_width=.3)
    s["selection_evidence"]=dict(eligible=True,available_at=at.isoformat(),strategy="VALUE")
    market=dict(ABC=dict(execution_prices=prices.copy(),research_prices=prices.copy(),execution_basis="AS_TRADED",
                        corporate_actions_complete=True,actions=[]))
    return days,s,market


def test_replay_never_trades_before_signal_and_books_fifo_costs_and_cash():
    days,s,market=replay_fixture()
    before=deepcopy((s,market))
    result=replay_manager([s],market,forecast_provider=replay_forecast,rebalance_every=1,universe_verified=True)
    buys=[e for e in result["events"] if e["kind"]=="BUY"]
    assert buys and all(e["at"][:10]>s["as_of"][:10] for e in buys)
    assert all(row["net_nav_cents"]==2_500_000 for row in result["curve"][:101])
    assert result["final_net_nav_cents"]<2_500_000  # Flat prices, real simulated costs.
    assert all(row["cash_cents"]>=row["reserve_cents"] for row in result["curve"])
    assert (s,market)==before


def test_replay_does_not_confuse_a_dollar_quote_with_its_euro_execution_value():
    days,s,market=replay_fixture()
    s["quote"].update(price="200",currency="USD")
    s["reporting_currency"]="USD";s["fx"]["eur_per_unit"]=".5"
    s["valuation"]["uncertainty"]["p10"]=160
    missing=replay_manager([s],market,forecast_provider=replay_forecast,rebalance_every=1)
    assert not missing["events"] and missing["blocked"]["QUOTATION_FX_MISSING"]>0
    market["ABC"]["execution_fx"]={str(d):.5 for d in days}
    converted=replay_manager([s],market,forecast_provider=replay_forecast,rebalance_every=1)
    assert any(e["kind"]=="BUY" for e in converted["events"])


def test_replay_split_and_paid_dividend_preserve_share_basis_and_receivable_accounting():
    days,s,market=replay_fixture()
    packet=market["ABC"]
    packet["execution_prices"].update({str(d):50. for d in days[110:]})
    packet["actions"]=[dict(id="split",kind="SPLIT",effective_at=str(days[110])+"T00:00:00+00:00",numerator=2,denominator=1),
        dict(id="dividend",kind="DIVIDEND",effective_at=str(days[112])+"T00:00:00+00:00",amount_eur=1,
             payment_at=str(days[115])+"T00:00:00+00:00")]
    result=replay_manager([s],market,forecast_provider=replay_forecast,rebalance_every=1,universe_verified=True)
    curve={r["date"]:r for r in result["curve"]}
    assert curve[str(days[109])]["net_nav_cents"]==curve[str(days[110])]["net_nav_cents"]
    assert curve[str(days[112])]["receivables_cents"]>0
    assert curve[str(days[115])]["receivables_cents"]==0
    assert curve[str(days[114])]["net_nav_cents"]==curve[str(days[115])]["net_nav_cents"]


def test_replay_prefix_is_unchanged_by_future_price_shocks():
    days,s,market=replay_fixture()
    first=replay_manager([s],market,forecast_provider=replay_forecast,rebalance_every=1)
    market["ABC"]["execution_prices"].update({str(d):10. for d in days[180:]})
    second=replay_manager([s],market,forecast_provider=replay_forecast,rebalance_every=1)
    assert first["curve"][:180]==second["curve"][:180]
    assert not second["execution_inputs_verified"]


def test_delisted_investment_cannot_disappear_from_replay_losses():
    days,s,market=replay_fixture()
    market["ABC"]["actions"]=[dict(id="delist",kind="DELISTING",effective_at=str(days[130])+"T00:00:00+00:00",cash_per_share_eur=0)]
    result=replay_manager([s],market,forecast_provider=replay_forecast,rebalance_every=1)
    settlement=next(e for e in result["events"] if e["kind"]=="DELISTING_SETTLEMENT")
    assert settlement["realized_pnl_cents"]<0 and settlement["amount_cents"]==0
    assert not any(e["kind"]=="BUY" and e["at"][:10]>str(days[130]) for e in result["events"])


def test_replay_reverses_a_voluntary_sale_if_the_linked_buy_fails(monkeypatch):
    import finding_alphas.portfolio.planning as replay_module
    days,s,market=replay_fixture()
    at=datetime.combine(days[150],time.max,tzinfo=timezone.utc)
    seller=deepcopy(s);seller.update(id=str(uuid4()),as_of=at.isoformat())
    seller["valuation"]["upside"]=.2
    seller["selection_evidence"]["available_at"]=at.isoformat()
    buyer=deepcopy(s);buyer.update(id=str(uuid4()),symbol="XYZ",cik=456,as_of=at.isoformat())
    buyer["valuation"]["upside"]=1.8;buyer["valuation"]["uncertainty"]["p10"]=200
    buyer["selection_evidence"]["available_at"]=at.isoformat()
    market["XYZ"]=deepcopy(market["ABC"])
    market["XYZ"]["execution_prices"].update({str(d):105. for d in days[151:]})
    original=replay_module.plan_sequence
    def allocate(assets,returns,forecasts,**kwargs):
        result=original(assets,returns,forecasts,**kwargs)
        if result and len(assets)==2:
            result["weights"]={a.symbol:(max(0,a.weight-.028) if a.symbol=="ABC" else .028) for a in assets}
        return result
    monkeypatch.setattr(replay_module,"plan_sequence",allocate)
    result=replay_manager([s,seller,buyer],market,forecast_provider=replay_forecast,rebalance_every=1,end=days[151])
    assert result["blocked"].get("ROTATION_ATOMIC_ROLLBACK",0)>0
    assert not any(e["kind"]=="SELL" for e in result["events"])


def test_a_deferred_buy_cannot_receive_profit_for_unexecuted_target_exposure():
    at=datetime(2020,1,1,tzinfo=timezone.utc)
    prices={(at+timedelta(days=i)).date():100+i for i in range(50)}
    decision=dict(at=at,symbol="ABC",status="DEFERRED",document=dict(current_weight=0,target_weight=.1))
    result=decision_feedback([decision],{"ABC":prices},prices,as_of=at+timedelta(days=60))
    assert result["outcomes"][0]["incremental_gross_nav_effect"]==0
    assert result["outcomes"][0]["selection_component"]==0


def test_research_endpoint_and_job_keep_the_paper_book_untouched(services):
    from finding_alphas.jobs.worker import Worker
    client,service=services
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    before=service.db.one("SELECT * FROM paper_account")
    response=client.post("/api/portfolio/quant-research",json={})
    assert response.status_code==200
    job=service.queue.claim(kinds=["quant_research"])
    result=Worker(service).handle(job)
    assert result["approved_models"]==0
    assert service.db.one("SELECT * FROM paper_account")==before
    assert not service.db.all("SELECT * FROM paper_event")
    state=client.get("/api/portfolio/quant-research").json()
    assert state["report"]["status"]=="RESEARCH_WITHOUT_APPROVED_MODELS"
    assert client.get("/api/portfolio/quant-research/download").status_code==200


def test_an_order_cannot_use_a_forecast_that_expired_or_was_retired(services):
    from finding_alphas.portfolio.settlement import managed_order
    _,service=services
    stamp=now()
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    s=sample(uuid4())
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",(s["id"],s["symbol"],stamp,Jsonb(s)))
    plan=dict(symbol="ABC",action="BUY",current_units=0,target_units=12,analysis_id=s["id"],issuer="CIK:123",
        region="USA",style="VALUE",reasons=[],forecast=dict(horizons={"21":dict(model_id="retired")}),
        mark=dict(unit_eur="51.34",quote=dict(price="51.34",currency="EUR",observed_at=stamp.isoformat(),session_open=True),
                  fx=dict(eur_per_unit="1",date=str(stamp.date()))))
    with service.db.transaction() as conn:
        account=conn.execute("SELECT * FROM paper_account").fetchone()
        payload,reason=managed_order(conn,account,"stale-forecast",plan,2500000)
    assert payload is None and reason=="FORECAST_CHANGED_AT_FILL"
    assert service.db.one("SELECT count(*) AS n FROM paper_event")["n"]==0
