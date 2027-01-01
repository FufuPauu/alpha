"""Behavioural regressions for conditional risk, forward learning and dip purchases."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import numpy as np
import pytest

from finding_alphas.portfolio.adaptive_risk import conditional_scenarios
from finding_alphas.portfolio.allocation import Candidate, POLICY, optimize, score, tail_risk
from finding_alphas.portfolio.learning import (MODEL_KEY, apply_calibration, cohort_key,
                                             train_calibration, validation_diagnostics)
from finding_alphas.portfolio.opportunities import purchase_opportunity
from finding_alphas.portfolio.policy import POLICY_VERSION
from finding_alphas.research.service import RESEARCH_VERSION
from test_rebuild_integration import services, sample
from finding_alphas.db import Jsonb, now


def signal(**updates):
    return dict(score=.06, upside=.45, momentum=-.08, annual_vol=.25,
                model_dispersion=.30, p10_upside=-.15, **updates)


def test_validation_weights_months_equally_and_uses_actual_calendar_lags():
    months = ["2025-01","2025-02","2025-03","2025-04","2025-05","2025-06"]
    spaced = ["2025-01","2025-04","2025-07","2025-10","2026-01","2026-04"]
    errors = [.03]*20+[.03,.03,.01,.01,.01]
    def report(dates):
        rows = [{"entry":month+"-01"} for month in [dates[0]]*20+dates[1:]]
        return validation_diagnostics(rows,errors,np.zeros(len(errors)),63)
    recent = report(months)
    separate = report(spaced)
    assert recent["validation_baseline_mse"] == separate["validation_baseline_mse"] == pytest.approx(.02)
    assert recent["validation_hac_lags"] == 2
    assert recent["month_gain_standard_error"] > separate["month_gain_standard_error"]


def test_score_breakdown_and_effective_learned_change_reconcile_at_limits():
    snapshot = sample(uuid4())
    snapshot["risks"]["annualized_volatility"] = .25
    opinion = score(snapshot,float(snapshot["quote"]["price"]))
    detail = opinion["score_breakdown"]
    assert sum(detail["contributions"].values())+detail["limit_adjustment"] == pytest.approx(opinion["score"])
    cutoff = datetime(2025,6,1,tzinfo=timezone.utc)
    bundle = train_calibration(dict(cohorts=[cohort(1)],horizon_sessions=63),as_of=cutoff)
    at_cap = apply_calibration(signal()|{"score":.30},dict(version=RESEARCH_VERSION),{},bundle,clock=cutoff)
    assert at_cap["learning"]["proposed_adjustment"] > 0
    assert at_cap["score"] == .30 and at_cap["learning"]["adjustment"] == 0


def test_learning_api_reports_current_fit_and_counts_each_followup_once(services):
    client,service = services
    db = service.db
    stamp = now()
    filters = service.ledger.filters()
    key = cohort_key(RESEARCH_VERSION,POLICY_VERSION,POLICY,filters)
    bundle = train_calibration(dict(cohorts=[],horizon_sessions=63),as_of=stamp)
    bundle["rejected_cohorts"][key] = dict(status="INSUFFICIENT_MATURE_EVIDENCE",observations=8,issuers=4,entry_months=2)
    db.execute("INSERT INTO app_config(key,value) VALUES(%s,%s)",(MODEL_KEY,Jsonb(bundle)))
    db.execute("INSERT INTO paper_event VALUES('example',%s,'BUY','ABC',1000,'{}')",(stamp,))
    db.execute("""INSERT INTO trade_journal(event_id,at,symbol,side,document,document_sha256)
        VALUES('example',%s,'ABC','BUY','{}','fixture')""",(stamp,))
    db.execute("""INSERT INTO trade_outcome(event_id,horizon,version,document,observed_at)
        VALUES ('example',21,'old','{}',%s),('example',21,'new','{}',%s)""",(stamp,stamp))
    response = client.get("/api/portfolio/learning")
    assert response.status_code == 200
    document = response.json()
    assert document["tracks"][0]["metrics"]["observations"] == 8
    assert document["tracks"][1]["status"] == "AWAITING_EVALUATION"
    assert document["outcome_coverage"] == [dict(side="BUY",recorded=1,at_21=1,at_63=0,at_252=0)]


def test_conditional_tail_changes_an_allocation_when_recent_volatility_spikes():
    x = np.r_[np.tile([-.004, .004], 100), np.tile([-.04, .04], 20)][:, None]
    conditional, diagnostics = conditional_scenarios(x)
    assert diagnostics["volatility_scale"][0] > 1.5
    base_es = tail_risk(x, [1])["es95_daily"]
    stress_es = tail_risk(conditional, [1])["es95_daily"]
    score = base_es+stress_es+.005
    assert score > 2*base_es+.005  # Historical-only utility would buy.
    result = optimize([Candidate("SPIKE", "USA", "VALUE", 0, .1, score)], x)
    assert result["weights"]["SPIKE"] == pytest.approx(0)
    assert result["adaptive_risk"]["covariance_min_eigenvalue"] >= 0


def test_shrinkage_is_psd_with_duplicate_and_constant_assets():
    r = np.random.default_rng(7).normal(0, .01, 200)
    _, diagnostic = conditional_scenarios(np.c_[r, r, np.zeros(200)])
    covariance = np.asarray(diagnostic["covariance_daily"])
    assert np.linalg.eigvalsh(covariance).min() >= -1e-14
    assert 0 <= diagnostic["covariance_shrinkage"] <= 1
    assert np.isfinite(covariance).all()


def test_sparse_risk_constraints_do_not_grow_quadratically_with_history():
    x = np.random.default_rng(5).normal(0, .01, (1000, 3))
    result = optimize([Candidate(str(i), "USA", "VALUE", 0, .1, .1) for i in range(3)], x)
    assert result["adaptive_risk"]["constraint_nonzeros"] < 20*len(x)


def test_dip_add_accepts_a_low_positive_score_with_new_economic_evidence():
    stamp = now()
    s = sample(uuid4()) | {"signals": {"return_20": -.08}}
    s["metrics"]["free_cash_flow"] = 1e8
    s["as_of"] = stamp.isoformat()
    decision = purchase_opportunity(s, signal(), held=True, eligible=True,
        last_trade=dict(kind="BUY", at=stamp-timedelta(days=5)), last_purchase_unit_eur=100, unit_eur=90)
    assert decision["mode"] == "DIP_ADD" and decision["allowed"]
    assert decision["max_additional_weight"] == .025
    # The same price cannot trigger another dip tranche after buying at that level.
    assert not purchase_opportunity(s, signal(), held=True, eligible=True,
        last_purchase_unit_eur=90, unit_eur=90)["allowed"]


@pytest.mark.parametrize("problem", ["cash", "crash", "p10", "stale", "funded", "ineligible"])
def test_a_lower_price_alone_cannot_authorise_averaging(problem):
    stamp = now()
    s = sample(uuid4()) | {"as_of": stamp.isoformat(), "signals": {"return_20": -.08}}
    s["metrics"]["free_cash_flow"] = -1 if problem == "cash" else 1e8
    opinion = signal()
    if problem == "crash":
        s["signals"]["return_20"] = -.25
    if problem == "p10":
        opinion["p10_upside"] = -.50
    trade = dict(kind="BUY", at=stamp+timedelta(seconds=1) if problem == "stale" else stamp-timedelta(days=5))
    assert not purchase_opportunity(s, opinion, held=True, eligible=problem != "ineligible",
        funded=problem == "funded", last_trade=trade, last_purchase_unit_eur=100, unit_eur=90)["allowed"]


def test_reentry_after_a_sale_requires_a_new_analysis():
    s = sample(uuid4())
    stamp = datetime.fromisoformat(s["as_of"])
    trade = dict(kind="SELL", at=stamp+timedelta(seconds=1))
    assert not purchase_opportunity(s, signal(), held=False, eligible=True, last_trade=trade)["allowed"]
    s["as_of"] = (stamp+timedelta(hours=2)).isoformat()
    assert purchase_opportunity(s, signal(), held=False, eligible=True, last_trade=trade)["mode"] == "REENTRY"
    assert purchase_opportunity(s, signal(), held=False, eligible=True, last_trade=trade)["allowed"]


def cohort(outcome_sign=1):
    rows = []
    for month in range(1, 13):
        for issuer in range(12):
            entry = datetime(2024, month, 1, tzinfo=timezone.utc)+timedelta(days=issuer)
            opinion = signal()
            rows.append(dict(analysis_id=f"{month}:{issuer}", issuer_key=f"ISSUER:{month % 3}:{issuer}",
                entry=str(entry.date()), exit=str((entry+timedelta(days=80)).date()),
                base_currency="EUR", net_return=.01+outcome_sign*.15, benchmark_return=.01,
                frozen_signal=opinion))
    key = cohort_key(RESEARCH_VERSION, POLICY_VERSION, POLICY, {}).split("|")
    return dict(model_version=key[0], policy_version=key[1], signal_version=key[2], filters_hash=key[3], outcomes=rows)


@pytest.mark.parametrize("direction", [-1, 1])
def test_learning_penalises_errors_and_rewards_success_with_purged_validation(direction):
    cutoff = datetime(2025, 6, 1, tzinfo=timezone.utc)
    evidence = dict(cohorts=[cohort(direction)], horizon_sessions=63)
    before = deepcopy(evidence)
    bundle = train_calibration(evidence, as_of=cutoff)
    assert bundle["status"] == "CALIBRATED"
    model = next(iter(bundle["models"].values()))
    assert model["training_last_exit"] < model["validation_start"]
    adjusted = apply_calibration(signal(), dict(version=RESEARCH_VERSION), {}, bundle, clock=cutoff)
    change = adjusted["score"]-signal()["score"]
    assert 0 < direction*change <= .025+1e-12
    assert evidence == before
    assert apply_calibration(signal(), dict(version=RESEARCH_VERSION), {"stricter": True}, bundle,
                             clock=cutoff)["score"] == signal()["score"]
    assert apply_calibration(signal(), dict(version=RESEARCH_VERSION), {}, bundle,
                             clock=cutoff+timedelta(days=8))["score"] == signal()["score"]


def test_learning_refuses_immature_samples_and_a_model_that_fails_forward_validation():
    cutoff = datetime(2025, 6, 1, tzinfo=timezone.utc)
    c = cohort()
    for row in c["outcomes"]:
        if row["entry"] >= "2024-10":
            row["net_return"] = -.20
    assert not train_calibration(dict(cohorts=[c]), as_of=cutoff)["models"]
    c = cohort()
    for row in c["outcomes"]:
        row["exit"] = "2027-01-01"
    assert not train_calibration(dict(cohorts=[c]), as_of=cutoff)["models"]


def test_learning_job_persists_an_honest_no_evidence_state(services):
    from finding_alphas.jobs.worker import Worker
    from finding_alphas.portfolio.learning import MODEL_KEY
    _, service = services
    result = Worker(service).handle(dict(kind="learn", payload={}))
    saved = service.db.one("SELECT value FROM app_config WHERE key=%s", (MODEL_KEY,))["value"]
    assert saved["status"] == result["status"] == "NO_VALIDATED_CALIBRATION"
    assert not saved["models"]


def test_approved_calibrations_are_archived_immutably_for_decision_replay(services, monkeypatch):
    from finding_alphas.portfolio.learning import refresh_calibration
    import finding_alphas.research.outcomes as outcomes
    _, service = services
    monkeypatch.setattr(outcomes, "evaluate_archive", lambda *args, **kwargs: dict(cohorts=[cohort()], horizon_sessions=63))
    first = refresh_calibration(service.db)
    model = next(iter(first["models"].values()))
    key = "manager_learning:model:"+model["id"]
    before = service.db.one("SELECT value FROM app_config WHERE key=%s", (key,))["value"]
    refresh_calibration(service.db)
    assert service.db.one("SELECT value FROM app_config WHERE key=%s", (key,))["value"] == before
    assert before["manifest"]["analysis_ids"] and before["parameter_covariance"]


def test_manager_reads_learning_without_changing_old_reports(services):
    from finding_alphas.portfolio.manager import PortfolioManager
    _, service = services
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    report = sample(uuid4())
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                       (report["id"], report["symbol"], now(), Jsonb(report)))
    result = PortfolioManager(service).cycle(str(uuid4()))
    assert result["learning"]["status"] == "AWAITING_FIRST_FIT"
    assert service.db.one("SELECT snapshot FROM analysis WHERE id=%s", (report["id"],))["snapshot"] == report


def test_manager_executes_one_bounded_dip_tranche_and_records_its_evidence(forecast_scenario,services):
    from decimal import Decimal
    from test_manager_revision import seed_position
    from test_rebuild_integration import Prices
    from finding_alphas.market_data.models import Quote
    from finding_alphas.portfolio.manager import PortfolioManager
    from finding_alphas.portfolio.ledger import PaperLedger
    _, service = services
    stamp, _ = seed_position(service, units=20, cost=200000, price="80")
    service.db.execute("UPDATE paper_account SET cash_cents=2300000")

    class Market(Prices):
        def quote(self, symbol):
            at = now()
            return Quote(symbol, Decimal(80), "EUR", at, "fixture", "fixture", "observed", at,
                         True, at+timedelta(hours=4))

    service.ledger = PaperLedger(service.db, Market())
    manager = PortfolioManager(service)
    report = sample(uuid4()) | dict(status="COMPLETE", reporting_currency="EUR",
        market_series={"currency":"EUR"}, signals={"return_63":-.12, "return_20":-.08, "peak_to_last":.25})
    report["quote"]["price"] = "80"
    report["metrics"]["free_cash_flow"] = 1e8
    report["risks"]["annualized_volatility"] = .45
    report["valuation"].update(upside=.35)
    report["valuation"]["uncertainty"].update(p10=65, relative_interval_width=.65)
    report["history_ref"] = service.history.write("ABC", stamp.isoformat(), [
        dict(at=stamp-timedelta(days=200-i), close=100+i*.1, adjusted_close=100+i*.1+(i%3)*.75, volume=1e6)
        for i in range(180)])
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
        (report["id"],report["symbol"],stamp,Jsonb(report)))
    run = str(uuid4())
    result = manager.cycle(run)
    document = service.db.one("SELECT document FROM manager_decision WHERE run_id=%s", (run,))["document"]
    assert 0 < document["metrics"]["score"] < .10
    assert document["purchase_opportunity"]["mode"] == "DIP_ADD"
    assert document["execution"] is not None, document
    assert document["execution"]["amount_cents"] <= .025*result["capital_cents"]
    assert document["execution"]["purchase_opportunity"]["mode"] == "DIP_ADD"
    assert result["executed_risk"]["worst_es95"] >= result["executed_risk"]["es95_daily"]
    count = service.db.one("SELECT count(*) AS n FROM paper_event WHERE kind='BUY'")["n"]
    manager.cycle(str(uuid4()))
    assert service.db.one("SELECT count(*) AS n FROM paper_event WHERE kind='BUY'")["n"] == count
