from copy import deepcopy
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import numpy as np
import pytest

from finding_alphas.db import Jsonb,now
from finding_alphas.research.quant_statistics import ornstein_uhlenbeck,rmt_covariance,svd_residuals,spectral_features,scan_cointegration
from finding_alphas.research.quant_regimes import fit_hmm,filter_hmm,hmm_research
from finding_alphas.research.quant_execution import fractional_kelly,almgren_chriss,hawkes_exponential
from finding_alphas.research.intelligence import business_state,information_value,catalyst_study
from finding_alphas.research.data_evidence import forward_evidence_status,journal_signals
from test_rebuild_integration import services,sample,Prices
from test_manager_revision import seed_position
from test_rebuild_models import years


def test_ou_estimates_half_life_from_a_stationary_ar1_and_rejects_explosive_paths():
    rng=np.random.default_rng(17);x=[0.]
    for shock in rng.normal(0,.2,3000):x.append(.92*x[-1]+shock)
    result=ornstein_uhlenbeck(x)
    assert result["status"]=="FITTED"
    assert result["half_life_intervals"]==pytest.approx(np.log(2)/-np.log(.92),rel=.25)
    assert ornstein_uhlenbeck(np.power(1.01,np.arange(120)))["status"]=="NO_STABLE_MEAN_REVERSION"


def test_rmt_preserves_marginal_variance_and_produces_a_psd_matrix_with_duplicates():
    rng=np.random.default_rng(4);x=rng.normal(0,.01,(300,10));x[:,1]=x[:,0];x[:,3]=0
    result=rmt_covariance(x);cov=np.asarray(result["covariance"])
    assert np.linalg.eigvalsh(cov).min()>=-1e-12
    assert np.diag(cov)==pytest.approx(np.var(x,axis=0,ddof=1))
    assert result["noise_modes"]+result["signal_modes"]==9


def test_svd_residuals_are_orthogonal_to_the_removed_factor():
    x=np.random.default_rng(9).normal(0,.01,(150,6))
    result=svd_residuals(x,components=2)
    assert np.asarray(result["residuals"])@np.asarray(result["loadings"]).T==pytest.approx(np.zeros((150,2)),abs=1e-12)


def test_fft_and_haar_identify_a_recorded_cycle_without_claiming_a_forecast():
    x=np.sin(2*np.pi*np.arange(256)/32)
    result=spectral_features(x)
    assert result["dominant_period_intervals"]==pytest.approx(32)
    assert sum(result["haar_energy_fractions"])==pytest.approx(1)


def test_cointegration_uses_a_frozen_hedge_and_labels_short_leg_requirements():
    pytest.importorskip("statsmodels")
    rng=np.random.default_rng(10)
    common=np.cumsum(rng.normal(0,.015,600))+4
    stationary=[0.]
    for shock in rng.normal(0,.006,599):stationary.append(.8*stationary[-1]+shock)
    prices={"A":{i:float(np.exp(v)) for i,v in enumerate(common+stationary)},
            "B":{i:float(np.exp(v)) for i,v in enumerate(common)}}
    result=scan_cointegration(prices)
    assert result["pairs_tested"]==1
    pair=result["pairs"][0]
    assert pair["train_end"]<pair["holdout_start"]
    assert pair["hedge_ratio"]==pytest.approx(1,abs=.05)
    assert pair["execution_blocker"].startswith("PAIRED_SHORT")
    assert pair["qvalue"]<.05 and pair["state"]=="RESEARCH_ONLY"


def test_hmm_filter_does_not_rewrite_a_prefix_when_new_observations_arrive():
    rng=np.random.default_rng(8)
    train=np.r_[rng.normal(0,.003,130),rng.normal(0,.025,130)]
    model=fit_hmm(train,iterations=20)
    test=rng.normal(0,.02,60)
    short=filter_hmm(test[:20],model);long=filter_hmm(test,model)
    assert short["probabilities"]==long["probabilities"][:20]
    assert sum(long["last"])==pytest.approx(1)
    assert hmm_research(np.r_[train,test])["live_method"]=="FORWARD_FILTER_ONLY"


def test_fractional_kelly_cannot_leverage_the_delivered_allocation_or_buy_negative_scenarios():
    x=np.tile([-.01,.012],100)[:,None]
    result=fractional_kelly(x)
    assert 0<=result["weights"][0]<=.155+1e-8 and result["final_exposure"]<=.95
    bad=fractional_kelly(-np.ones((100,2))*.01)
    assert sum(bad["weights"])==pytest.approx(0,abs=1e-8)


def test_execution_schedule_preserves_units_capacity_and_minimum_tickets():
    result=almgren_chriss(20,unit_eur=100,intervals=12)
    assert sum(result["slices"])==20 and all(q*100>=550 for q in result["slices"])
    assert not result["executable"] and result["remaining_inventory"][-1]==0
    assert almgren_chriss(6,unit_eur=100)["status"]=="SINGLE_TICKET"
    assert almgren_chriss(100,intervals=3,max_slice=20)["status"]=="INSUFFICIENT_SCHEDULE_CAPACITY"


def test_hawkes_refuses_daily_closes_and_enforces_subcritical_event_intensity():
    t=np.cumsum(np.random.default_rng(21).exponential(.8,180))
    assert hawkes_exponential(t)["status"]=="GENUINE_TIMESTAMPED_EVENTS_REQUIRED"
    result=hawkes_exponential(t,provenance={"kind":"TRADE_TICKS"})
    assert result["status"]=="RESEARCH_ONLY" and 0<=result["branching_ratio"]<1
    assert result["current_intensity"]>0 and np.isfinite(result["aic"])


def test_business_filter_reads_actual_nested_annual_dossiers_and_ignores_future_years():
    s=sample(uuid4())|dict(annual=years(),reporting_currency="EUR")
    result=business_state(s)
    assert result["status"]=="FILTERED" and result["growth"]>0 and result["operating_margin"]==pytest.approx(.22,abs=.01)
    assert business_state(s,peers=[dict(business_state=None)])==result
    s["annual"].append(dict(period_end="2030-01-01",values=dict(revenue=1e50,ebit=1e49)))
    assert business_state(s)==result


def test_information_value_prioritizes_uncertainty_near_a_decision_boundary():
    s=sample(uuid4());s["valuation"]["uncertainty"]["relative_interval_width"]=.4
    s["valuation"]["upside"]=.3;near=information_value(s)
    s["valuation"]["upside"]=.7;far=information_value(s)
    assert near["score"]>far["score"] and near["value_proxy_cents"]>=far["value_proxy_cents"]


def test_catalyst_survival_preserves_censored_observations_and_real_availability():
    start=date(2020,1,1);prices={start+timedelta(days=i):100+i for i in range(90)}
    benchmark={d:100. for d in prices}
    events=[dict(symbol="A",observed_at="2020-01-01T00:00:00+00:00",source="source",form="8-K")]
    result=catalyst_study(events,{"A":prices},benchmark,as_of=datetime(2020,4,1,tzinfo=timezone.utc),active_threshold=.1)
    assert result["outcomes"][0]["event_observed"] and result["outcomes"][0]["duration_intervals"]>0
    censored=catalyst_study(events,{"A":prices},benchmark,as_of=datetime(2020,4,1,tzinfo=timezone.utc),active_threshold=10)
    assert not censored["outcomes"][0]["event_observed"] and censored["survival_curve"][-1]["survival"]==1


def test_conditional_forward_coverage_cannot_hide_missing_outcomes():
    cohort=dict(outcomes=[dict(base_currency="EUR",benchmark_return=.1) for _ in range(60)],skipped={})
    assert forward_evidence_status(cohort)["verified"]
    cohort["skipped"]["MISSING_OUTCOME_HISTORY"]=1
    assert not forward_evidence_status(cohort)["verified"]


def test_french_parser_uses_percent_returns_and_ignores_non_daily_rows():
    from finding_alphas.research.factor_sources import french_factors
    from types import SimpleNamespace
    stream=BytesIO()
    with ZipFile(stream,"w") as archive:
        archive.writestr("factors.csv","notes\n20200102,1.0,2.0,3.0,4.0,5.0,0.01\n2020,1,2,3,4,5,6\n")
    class Source:
        def get(self,*args,**kwargs):return SimpleNamespace(body=stream.getvalue(),retrieved_at=now())
    result=french_factors(Source(),as_of=datetime(2020,2,1,tzinfo=timezone.utc))
    assert result["rows"][date(2020,1,2)]["MKT_RF"]==.01
    assert result["rows"][date(2020,1,2)]["RF"]==.0001


def test_alfred_missing_secret_is_a_status_and_does_not_call_the_provider(monkeypatch):
    from finding_alphas.research.factor_sources import macro_vintage
    monkeypatch.delenv("ALPHAS_FRED_API_KEY",raising=False);monkeypatch.delenv("FRED_API_KEY",raising=False)
    assert macro_vintage(None,"DGS10",vintage=date(2020,1,1))["status"]=="FRED_API_KEY_NOT_CONFIGURED"


def test_neural_experiments_use_purged_dates_and_keep_monotonic_quantiles():
    pytest.importorskip("torch")
    from finding_alphas.research.quant_neural import TEMPORAL_FAMILIES,train_temporal_quantiles,train_dqn
    rng=np.random.default_rng(5)
    prices=np.exp(np.cumsum(rng.normal(.0001,.01,(340,2)),axis=0))*100
    dates=[str(date(2010,1,1)+timedelta(days=i)) for i in range(len(prices))]
    result=train_temporal_quantiles(prices,dates,lookback=8,epochs=1,max_train=128)
    assert result["status"]=="RESEARCH_ONLY"
    assert [model["family"] for model in result["models"]]==list(TEMPORAL_FAMILIES)
    assert set(result["artifacts"])==set(TEMPORAL_FAMILIES)
    for artifact in result["artifacts"].values():
        assert np.all(np.diff(artifact["asset_training_quantiles"],axis=1)>=0)
    assert result["training_last_label"]<result["validation_first_feature"]<=result["validation_last_label"]<result["test_first_feature"]
    assert result["baseline_kind"]=="TRAINING_EMPIRICAL_QUANTILES_PER_ASSET"
    assert all(0<=m["test_interval_coverage"]<=1 and np.isfinite(m["test_pinball"]) for m in result["models"])
    assert all(0 < m["nonoverlapping_test_dates"] < m["test_samples"] for m in result["models"])
    dqn=train_dqn(prices[1:,0]/prices[:-1,0]-1,epochs=1,steps_limit=500)
    assert dqn["status"]=="RESEARCH_ONLY" and max(dqn["action_weights"])==.155


def test_temporal_models_reject_a_duplicate_or_reversed_session():
    from finding_alphas.research.quant_neural import train_temporal_quantiles

    dates=[str(date(2010,1,1)+timedelta(days=i)) for i in range(340)]
    prices=np.ones((340,1))
    assert train_temporal_quantiles(prices,dates[::-1])["status"]=="INVALID_TEMPORAL_DATES"
    assert train_temporal_quantiles(prices,[*dates[:-1],dates[-2]])["status"]=="INVALID_TEMPORAL_DATES"


def test_unrequested_and_unavailable_networks_do_not_publish_artifacts(services,monkeypatch):
    from finding_alphas.research import quant_mode, factor_sources
    from finding_alphas.adapters.http import SourceError

    client,service=services
    stamp=now()
    days=[stamp.date()-timedelta(days=360-i) for i in range(360)]
    histories={"ABC": {day: 100. + .05*i + np.sin(i/5) for i,day in enumerate(days)}}
    monkeypatch.setattr(quant_mode,"load_archive",lambda *a,**kw:([],histories,{},[]))
    monkeypatch.setattr(quant_mode,"_torch",lambda:None)
    def unavailable(*args,**kwargs):
        raise SourceError("fixture","sin fuente")
    monkeypatch.setattr(factor_sources,"french_factors",unavailable)
    monkeypatch.setattr(factor_sources,"macro_vintage",unavailable)
    missing=quant_mode.run_quant_mode(service.db,as_of=stamp)
    disabled=quant_mode.run_quant_mode(service.db,as_of=stamp+timedelta(seconds=1),neural=False)
    for report,status in [(missing,"PYTORCH_REQUIRED"),(disabled,"NEURAL_RESEARCH_NOT_REQUESTED")]:
        assert all(report["methods"][name]=={"status":status} for name in quant_mode.NEURAL_METHODS)
    assert not service.db.one("""SELECT 1 FROM app_config WHERE key LIKE 'quant_method_trial:%%'
        AND value ->> 'method'=ANY(%s)""",(list(quant_mode.NEURAL_METHODS),))
    assert quant_mode.run_quant_mode(service.db,as_of=stamp)==missing
    current=service.db.one("SELECT value FROM app_config WHERE key=%s",(quant_mode.QUANT_MODE_KEY,))
    assert current["value"]["dataset_id"]==missing["dataset_id"]
    assert client.get("/api/portfolio/quant-mode").json()["report"]["dataset_id"]==missing["dataset_id"]
    assert client.get("/api/portfolio/quant-mode?neural=false").json()["report"]["dataset_id"]==disabled["dataset_id"]


@pytest.mark.parametrize("missing_history",[False,True])
def test_one_pending_thesis_is_isolated_only_when_its_full_risk_is_observed(forecast_scenario,services,missing_history):
    from finding_alphas.portfolio.ledger import PaperLedger
    from finding_alphas.portfolio.manager import PortfolioManager
    from finding_alphas.market_data.models import Quote
    _,service=services
    stamp,_=seed_position(service,price="100")
    class Market(Prices):
        def quote(self,symbol):
            at=now();return Quote(symbol,Decimal(100),"EUR",at,"fixture","fixture","observed",at,True,at+timedelta(hours=8))
    service.ledger=PaperLedger(service.db,Market())
    history=service.history.write("fixture",stamp.isoformat(),[
        dict(at=stamp-timedelta(days=200-i),close=100+i*.1,adjusted_close=100+i*.1,volume=1e6) for i in range(180)])
    for symbol in ("ABC","NEW"):
        s=sample(uuid4())|dict(symbol=symbol,cik=123 if symbol=="ABC" else 456,country="US" if symbol=="ABC" else "ES",
            status="INCOMPLETE" if symbol=="ABC" else "COMPLETE",reporting_currency="EUR",
            market_series={"currency":"EUR"},signals=dict(return_63=.1,return_20=.03),history_ref=history)
        s["quote"]["price"]="100";s["risks"]["annualized_volatility"]=.2
        s["valuation"]["uncertainty"].update(p10=80,relative_interval_width=.3)
        if symbol=="ABC" and missing_history:s.pop("history_ref")
        service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",(s["id"],symbol,stamp,Jsonb(s)))
    summary=PortfolioManager(service).cycle(str(uuid4()))
    buys=service.db.all("SELECT symbol FROM paper_event WHERE kind='BUY' AND id!='opening'")
    if missing_history:
        assert not buys and summary["portfolio_guard"]["unknown_held_risk"]
    else:
        assert [r["symbol"] for r in buys]==["NEW"]
        assert summary["portfolio_guard"]["isolated_evidence"][0]["symbol"]=="ABC"
        assert not summary["portfolio_guard"]["unknown_held_risk"]
    assert service.db.one("SELECT units FROM paper_lot WHERE id='opening'")["units"]==10


def test_quant_mode_records_all_methods_without_touching_paper_or_requiring_ticks(services,monkeypatch):
    import finding_alphas.research.factor_sources as sources
    from finding_alphas.research.quant_mode import run_quant_mode,METHODS
    from finding_alphas.adapters.http import SourceError
    client,service=services
    def unavailable(*args,**kwargs):raise SourceError("french","fixture unavailable")
    monkeypatch.setattr(sources,"french_factors",unavailable)
    before=service.db.all("SELECT * FROM paper_event")
    report=run_quant_mode(service.db,neural=False)
    assert set(report["methods"])==set(METHODS) and report["status"]=="RESEARCH_ONLY"
    assert report["methods"]["HAWKES"]["status"]=="GENUINE_TIMESTAMPED_EVENTS_REQUIRED"
    assert service.db.all("SELECT * FROM paper_event")==before
    assert client.get("/api/portfolio/quant-mode").json()["report"]["dataset_id"]==report["dataset_id"]
    assert client.post("/api/portfolio/quant-mode",json={"neural":False}).status_code==200


def test_deployment_pace_cannot_force_an_eligible_but_tail_unattractive_purchase(services):
    from finding_alphas.portfolio.ledger import PaperLedger
    from finding_alphas.portfolio.manager import PortfolioManager
    from finding_alphas.market_data.models import Quote
    _,service=services;stamp=now()
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    class Market(Prices):
        def quote(self,symbol):
            at=now();return Quote(symbol,Decimal(100),"EUR",at,"fixture","fixture","observed",at,True,at+timedelta(hours=8))
    service.ledger=PaperLedger(service.db,Market())
    path=np.r_[1.,np.cumprod(1+np.tile([-.08,.08],90))]
    path*=100/path[-1]
    history=service.history.write("A",stamp.isoformat(),[
        dict(at=stamp-timedelta(days=200-i),close=float(v),adjusted_close=float(v),volume=1e6) for i,v in enumerate(path)])
    s=sample(uuid4())|dict(status="COMPLETE",reporting_currency="EUR",market_series={"currency":"EUR"},
        signals=dict(return_63=.1),history_ref=history)
    s["quote"]["price"]="100";s["risks"]["annualized_volatility"]=1.
    s["valuation"]["uncertainty"].update(p10=80,relative_interval_width=.3)
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",(s["id"],s["symbol"],stamp,Jsonb(s)))
    result=PortfolioManager(service).cycle(str(uuid4()))
    assert result["eligible_candidates"]==1 and result["deployment"]["cycle_buy_budget_cents"]>0
    assert not result["deployment"]["allocation_floor_enforced"]
    assert result["optimizer"]["weights"]["ABC"]==pytest.approx(0)
    assert not service.db.all("SELECT * FROM paper_event")
def test_continuous_temporal_models_refit_only_on_a_new_archived_close(services,monkeypatch):
    from datetime import date,datetime,timedelta,timezone
    from finding_alphas.db import Jsonb
    from finding_alphas.research import neural_refresh

    _,service=services
    cutoff=datetime(2026,11,27,9,tzinfo=timezone.utc)
    days=np.busday_offset(np.datetime64("2024-01-02"),np.arange(420))
    prices={str(day):100+i*.01 for i,day in enumerate(days)}
    prices["not-a-date"]=999
    prices["2020-01-01"]="unverified"
    prices[str(cutoff.date())]=999  # Today's unfinished bar must stay out.
    service.db.execute("INSERT INTO evaluation_capture VALUES(%s,%s,%s,%s)",
                       ("capture-1","ACWI",cutoff,Jsonb(dict(base_currency="EUR",prices=prices))))
    service.db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s)",
                       (neural_refresh.KEY,Jsonb(dict(version="continuous-temporal-neural-1",last_training_session=str(days[-1])))))
    trained=[]
    def fit(values,dates,**kwargs):
        trained.append(dates[-1])
        assert all(row[0]!=999 for row in values)
        return dict(status="RESEARCH_ONLY",models=[],artifacts={"GRU":{"weights":[.1]}})
    monkeypatch.setattr(neural_refresh,"train_temporal_quantiles",fit)
    first=neural_refresh.refresh_temporal_research(service.db,as_of=cutoff)
    waiting=neural_refresh.refresh_temporal_research(service.db,as_of=cutoff+timedelta(minutes=15))
    assert waiting["status"]=="WAITING_FOR_NEW_COMPLETED_SESSION"
    assert waiting["artifact_id"]==first["artifact_id"]
    next_cutoff=cutoff+timedelta(days=1)
    prices[str(cutoff.date())]=104.2
    service.db.execute("INSERT INTO evaluation_capture VALUES(%s,%s,%s,%s)",
                       ("capture-2","ACWI",next_cutoff,Jsonb(dict(base_currency="EUR",prices=prices))))
    second=neural_refresh.refresh_temporal_research(service.db,as_of=next_cutoff)
    assert trained==[date.fromisoformat(str(days[-1])),cutoff.date()]
    assert not second["execution_eligible"] and second["artifact_id"]!=first["artifact_id"]
    assert service.db.one("SELECT count(*) AS n FROM paper_event")["n"]==0

