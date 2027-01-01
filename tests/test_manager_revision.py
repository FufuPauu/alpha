"""Economic invariants spanning research, optimisation, settlement and the journal."""
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import numpy as np
import pytest

from test_rebuild_integration import services, sample, Prices
from finding_alphas.db import Jsonb, now
from finding_alphas.portfolio.actions import apply_actions, dividend_receivables
from finding_alphas.portfolio.allocation import Candidate, optimize, score, sleeve_limit
from finding_alphas.portfolio.capital import position_capital
from finding_alphas.portfolio.ledger import PaperLedger
from finding_alphas.portfolio.manager import PortfolioManager
from finding_alphas.portfolio.marks import nav_document, portfolio_nav
from finding_alphas.portfolio.policy import evaluate, REGION_LIMITS
from finding_alphas.portfolio.settlement import exposure_state
from finding_alphas.research.capital_cost import estimate_capital_cost
from finding_alphas.research.valuation import ModelInputs, _dcf, value_equity
from finding_alphas.research.service import RESEARCH_VERSION


def test_regional_caps_use_total_nav_and_can_correct_old_breaches():
    assets = [Candidate(f"US{i}","USA","VALUE",.10,.155,.2) for i in range(8)]
    result = optimize(assets,np.zeros((100,8)))
    assert result is not None
    assert sum(result["weights"].values())<=sleeve_limit(REGION_LIMITS["USA"])+1e-8
    assert result["turnover"]>=.15-1e-8  # Forced aggregate reduction may exceed normal turnover.


def test_fixed_positions_keep_their_scenarios_and_correlations():
    assets = [Candidate("FIXED","EUROPE","VALUE",.06,.06,0,True),
              Candidate("TRADE","USA","VALUE",.02,.03,.15)]
    returns = np.tile([[-.20,-.20],[.01,.01]],(50,1))
    result = optimize(assets,returns)
    assert result["weights"]["FIXED"]==pytest.approx(.06)
    assert result["current_risk"]["es95_daily"]==pytest.approx(.016)
    assert result["target_risk"]["es95_daily"]>=.012-1e-9
    with pytest.raises(ValueError,match="escenarios"):
        optimize(assets,returns,locked_weight=.06)


def test_unaligned_existing_assets_cannot_disappear_from_reported_risk():
    assets = [Candidate("A","USA","VALUE",.03,.03,.2),Candidate("B","EUROPE","VALUE",.03,.03,.2)]
    series = {"A":{i:100 for i in range(100)},"B":{i:100 for i in range(200,300)}}
    plans = {key:{"reasons":[]} for key in series}
    selected,dates = PortfolioManager.aligned(assets,series,plans,{"A":[1],"B":[1]},{},{})
    assert selected==dates==[]


def test_candidate_with_missing_sessions_does_not_remove_risk_coverage_for_the_book():
    assets = [Candidate("HELD","USA","VALUE",.1,.1,0),Candidate("NEW","EUROPE","VALUE",0,.1,.2)]
    series = {"HELD":dict.fromkeys(range(180),100),
              "NEW":dict.fromkeys(range(0,180,2),100)}
    plans = {symbol:{"reasons":[]} for symbol in series}
    selected,intervals = PortfolioManager.aligned(assets,series,plans,{"HELD":[1]},{},{})
    assert selected == assets[:1] and len(intervals) == 179
    assert plans["NEW"]["reasons"] == ["CROSS_MARKET_ALIGNMENT_INSUFFICIENT"]


def test_terminal_and_forecast_growth_always_have_financing():
    rows,terminal,ev = _dcf(1000,.10,.20,.25,0,.10,.025,.20,None,7)
    for row in rows:
        assert row["reinvestment_ratio"]==pytest.approx(row["growth"]*.20*.75/.10)
    # No excess return on incremental capital implies no value creation from terminal growth.
    expected_terminal = rows[-1]["revenue"]*1.025*.15*(1-.025/.10)/(.10-.025)/1.1**7
    assert terminal==pytest.approx(expected_terminal)
    assert ev==pytest.approx(sum(row["present_value"] for row in rows)+terminal)


def bank_valuation():
    years = [dict(period_end="2025-12-31",balance="PASS",values=dict(common_equity=1000,net_income=150,dividends=45))]
    return value_equity(years,5,100,ModelInputs(),financial=True)


def test_financial_models_have_sector_scenarios_and_compatible_policy():
    snapshot = sample(uuid4())
    snapshot["valuation"] = bank_valuation()
    snapshot["metrics"].update(margin_of_safety=1-5/snapshot["valuation"]["price"],roe=.15,price_book=.5,net_income=150)
    snapshot["controls"]["working_capital_observed"] = False
    opinion = evaluate(snapshot,{})
    assert snapshot["valuation"]["uncertainty"]["draws"]==10_000
    assert opinion["eligible"],opinion["reasons"]
    assert "FCFF_WORKING_CAPITAL" not in {c["code"] for c in opinion["checks"]}


def test_score_penalises_economic_width_independently_of_sampling_precision():
    snapshot = sample(uuid4())
    snapshot["risks"]["annualized_volatility"] = .20
    settings = snapshot["valuation"]["uncertainty"]
    settings.update(relative_interval_width=.1,numerical_median_dispersion=.001)
    first = score(snapshot,51.34)
    settings["numerical_median_dispersion"] = .09
    assert score(snapshot,51.34)["score"]==first["score"]
    settings["relative_interval_width"] = .8
    assert score(snapshot,51.34)["score"]<first["score"]


def test_extreme_valuation_is_blocked_in_both_selection_and_sizing():
    snapshot=sample(uuid4())
    snapshot["valuation"]["upside"]=95.
    assert score(snapshot,51.34) is None
    decision=evaluate(snapshot,{})
    assert not decision["eligible"]
    assert "VALUATION_REQUIRES_RECONCILIATION" in {r["code"] for r in decision["reasons"]}


def test_fixed_exposure_and_recent_thesis_do_not_freeze_the_entire_optimizer():
    assets=[Candidate("FIXED","USA","VALUE",.21,.21,.05,fixed=True,sector="shipping"),
            Candidate("HELD","USA","VALUE",.10,.15,.06,minimum=.10,sector="shipping"),
            Candidate("NEW","EUROPE","VALUE",0,.10,.17,sector="utilities")]
    returns=np.random.default_rng(17).normal(.0005,.01,(100,3))
    result=optimize(assets,returns,turnover_budget=.15)
    assert result["relaxed_holding_floors"]==["HELD"]
    assert result["weights"]["FIXED"]==pytest.approx(.21)
    assert result["weights"]["HELD"]<=.04+1e-8
    assert result["weights"]["NEW"]>0


def test_capital_cost_uses_issuer_currency_beta_and_equity_vs_enterprise_basis():
    reference = dict(rate=.03,date="2026-11-20",currency="EUR",source="fixture")
    annual = dict(debt=500,interest_expense=30,tax=25,pretax_income=100)
    rate,details = estimate_capital_cost({"beta":1.2},annual,1500,reference,as_of=date(2026,11,23))
    assert rate==pytest.approx(.09*.75+.06*.75*.25)
    own,_ = estimate_capital_cost({"beta":1.2},annual,1500,reference,financial=True,as_of=date(2026,11,23))
    assert own==pytest.approx(.09)
    with pytest.raises(ValueError,match="caducada"):
        estimate_capital_cost({"beta":1.2},annual,1500,reference,as_of=date(2026,12,23))


def seed_position(service,*,units=10,cost=100000,price="100"):
    stamp = now()
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2400000,0,true,true,NULL,true)")
    service.db.execute("INSERT INTO paper_event VALUES('opening',%s,'BUY','ABC',%s,%s)",
                       (stamp-timedelta(days=10),cost,Jsonb({"quantity":units})))
    service.db.execute("INSERT INTO paper_lot VALUES('opening','ABC','CIK:123',%s,%s,'USA','VALUE',%s,true)",
                       (units,cost,str(uuid4())))
    mark = dict(status="OBSERVED",unit_eur=price,quote=dict(price=price,currency="EUR",observed_at=stamp.isoformat(),session_open=True),
                fx=dict(eur_per_unit="1",date=str(stamp.date())))
    with service.db.transaction() as conn:
        PaperLedger.store_mark(conn,"ABC",stamp,mark)
    return stamp,mark


def event(stamp,kind,**fields):
    return dict(id="fixture:"+kind,kind=kind,effective_at=(stamp-timedelta(days=1)).isoformat(),
                currency="EUR",source="fixture",**fields)


def test_split_preserves_cost_and_nav_with_concurrent_idempotent_retries(services):
    from concurrent.futures import ThreadPoolExecutor
    _,service = services
    stamp,mark = seed_position(service)
    split = event(stamp,"SPLIT",numerator="2",denominator="1")
    def apply(_):
        with service.db.transaction() as conn:
            return apply_actions(conn,"ABC",[split],{},stamp)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(apply,range(6)))
    lot = service.db.one("SELECT * FROM paper_lot")
    assert lot["units"]==20 and lot["cost_cents"]==100000
    assert service.db.one("SELECT count(*) AS n FROM paper_event WHERE kind='SPLIT'")["n"]==1
    assert not portfolio_nav(service.db)["complete"]  # Reject pre-split marks until refreshed.
    mark["unit_eur"]="50"
    with service.db.transaction() as conn:
        PaperLedger.store_mark(conn,"ABC",stamp,mark)
        assert position_capital(conn,"ABC",[lot])["state"]=="AT_RISK"
    assert portfolio_nav(service.db)["nav_cents"]==2500000


def test_dividend_entitlement_survives_sale_and_does_not_spend_unverified_payment(services):
    _,service = services
    stamp,_ = seed_position(service)
    dividend = event(stamp,"DIVIDEND",amount="2",payment_at=None)
    fx = {dividend["id"]:(Decimal(1),dict(date=str(stamp.date()),source="fixture",eur_per_unit="1"))}
    with service.db.transaction() as conn:
        result = apply_actions(conn,"ABC",[dividend],fx,stamp)
        assert result["dividend_receivables_cents"]==2000
    nav = portfolio_nav(service.db)
    assert nav["cash_cents"]==2400000
    assert nav["dividend_receivables_cents"]==2000
    assert nav["net_nav_cents"]==2500000+2000-380
    with service.db.transaction() as conn:
        PaperLedger.settle_sale(conn,"sale","ABC",10,100000,{},stamp=stamp-timedelta(hours=2))
        assert dividend_receivables(conn)==2000
        paid = dividend | {"payment_at":stamp.isoformat()}
        apply_actions(conn,"ABC",[paid],fx,stamp)
        apply_actions(conn,"ABC",[paid],fx,stamp)
        assert dividend_receivables(conn)==0
    after = portfolio_nav(service.db)
    assert after["cash_cents"]==2502000
    assert after["reserved_cents"]==380
    assert after["net_nav_cents"]==nav["net_nav_cents"]


def test_fractional_reverse_split_cannot_publish_a_fictitious_nav(services):
    _,service = services
    stamp,_ = seed_position(service,units=3)
    split = event(stamp,"SPLIT",numerator="1",denominator="2")
    with service.db.transaction() as conn:
        result = apply_actions(conn,"ABC",[split],{},stamp)
    assert result["status"]=="PENDING_RECONCILIATION"
    assert service.db.one("SELECT units FROM paper_lot")["units"]==3
    assert portfolio_nav(service.db)["net_nav_cents"] is None


def test_execution_exposure_uses_market_values_and_fails_on_missing_marks(services):
    _,service = services
    stamp,mark = seed_position(service,cost=10000,price="200")
    with service.db.transaction() as conn:
        account = conn.execute("SELECT * FROM paper_account").fetchone()
        exposure = exposure_state(conn,account,stamp)
        assert exposure["symbols"]["ABC"]==200000
        assert exposure["capital"]==2600000
        conn.execute("DELETE FROM paper_mark")
        assert exposure_state(conn,account,stamp) is None


def test_provider_event_revisions_are_visible_and_cannot_rewrite_the_book(services):
    _,service = services
    stamp,_ = seed_position(service)
    split = event(stamp,"SPLIT",numerator="2",denominator="1")
    with service.db.transaction() as conn:
        apply_actions(conn,"ABC",[split],{},stamp)
        revised = apply_actions(conn,"ABC",[split | {"numerator":"3"}],{},stamp)
    assert revised["status"]=="PENDING_RECONCILIATION"
    assert service.db.one("SELECT units FROM paper_lot")["units"]==20


def test_verified_payment_api_reconciles_fx_and_tax_without_duplicate_cash(services):
    client,service = services
    stamp,_ = seed_position(service)
    dividend = event(stamp,"DIVIDEND",amount="2",payment_at=None)
    with service.db.transaction() as conn:
        apply_actions(conn,"ABC",[dividend],{dividend["id"]:(Decimal(1),{})},stamp)
    receivables = client.get("/api/portfolio/corporate-actions").json()["receivables"]
    body = dict(accrual_id=receivables[0]["id"],payment_at=stamp.isoformat(),
                gross_eur_cents=2100,source="https://example.com/verified-payment")
    assert client.post("/api/portfolio/dividend-payment",json=body).status_code==200
    assert client.post("/api/portfolio/dividend-payment",json=body).status_code==200
    nav = portfolio_nav(service.db)
    assert nav["cash_cents"]==2402100 and nav["dividend_receivables_cents"]==0
    assert nav["reserved_cents"]==399
    assert client.get("/api/portfolio/corporate-actions").json()["receivables"]==[]


def test_forward_evaluation_uses_next_close_only_mature_nonoverlapping_outcomes():
    from finding_alphas.research.evaluation import evaluate_frozen
    from finding_alphas.portfolio.evidence import freeze_selection
    stamp = now()-timedelta(days=160)
    snapshot = sample(uuid4()) | {"version":RESEARCH_VERSION,"as_of":stamp.isoformat()}
    snapshot["risks"]["annualized_volatility"] = .20
    snapshot["selection_evidence"] = freeze_selection(snapshot,{},stamp)
    duplicate = snapshot | {"id":str(uuid4()),"as_of":(stamp+timedelta(days=1)).isoformat()}
    future = snapshot | {"id":str(uuid4()),"as_of":(now()+timedelta(days=2)).isoformat()}
    duplicate["selection_evidence"] = freeze_selection(duplicate,{},stamp+timedelta(days=1))
    prices = {"ABC":{(stamp+timedelta(days=i)).date():100+i for i in range(150)}}
    result = evaluate_frozen([snapshot,duplicate,future],prices,as_of=now(),horizon=63)
    assert result["observations"]==1
    assert result["skipped"]==dict(OVERLAPPING_ISSUER_OUTCOME=1,FUTURE_SNAPSHOT=1)
    assert result["outcomes"][0]["entry"]==str((stamp+timedelta(days=1)).date())
    assert result["status"]=="INSUFFICIENT_FORWARD_EVIDENCE"


def test_residual_and_fcff_exports_keep_model_specific_inputs_and_formula_caches():
    from io import BytesIO
    from zipfile import ZipFile
    import xml.etree.ElementTree as ET
    from test_sector_research import snapshot as report_snapshot
    from test_rebuild_models import years
    from finding_alphas.reporting.exports import excel
    from finding_alphas.reporting.dossier import dossier
    from pypdf import PdfReader
    snapshot = report_snapshot()
    snapshot["valuation"] = bank_valuation()
    # The bank model's uncertainty uses ROE/payout, not the DCF shock keys.
    bank_pdf = PdfReader(BytesIO(dossier(snapshot,{})))
    assert "coste de capital propio" in " ".join(" ".join(p.extract_text() for p in bank_pdf.pages).split())
    assert len(excel(snapshot))>1000
    snapshot["annual"] = [row | {"observations":{},"currency":"EUR"} for row in years()]
    snapshot["valuation"] = value_equity(snapshot["annual"],40,40,ModelInputs(),capital_assumptions={"riskfree_reference":{"rate":.03,"source":"fixture"}})
    blob = excel(snapshot)
    with ZipFile(BytesIO(blob)) as workbook:
        namespace = {"s":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        dcf = next(ET.fromstring(workbook.read(name)) for name in workbook.namelist()
                   if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
                   and 'r="K4"' in workbook.read(name).decode())
        cells = {c.attrib["r"]:c for c in dcf.findall(".//s:c",namespace)}
        assert "MAX(" in cells["G15"].find("s:f",namespace).text
        assert float(cells["B9"].find("s:v",namespace).text)==pytest.approx(snapshot["valuation"]["price"])
        assert "K3" in cells["B4"].find("s:f",namespace).text


def test_production_action_provider_normalises_units_and_leaves_payments_unknown():
    from finding_alphas.adapters.providers import Providers
    stamp = now()
    provider = Providers(None)
    provider.chart = lambda *args,**kwargs: (
        {"events":{"splits":{"1":{"date":stamp.timestamp(),"numerator":2,"denominator":1}},
                    "dividends":{"2":{"date":stamp.timestamp(),"amount":20}}}},
        {"instrumentType":"EQUITY","currency":"GBp"},"fixture",stamp)
    split,dividend = provider.corporate_actions("ABC")
    assert split["kind"]=="SPLIT"
    assert dividend["currency"]=="GBP" and Decimal(dividend["amount"])==Decimal('.2')
    assert dividend["payment_at"] is None


def test_real_research_pipeline_estimates_discount_exports_and_fails_closed_on_stale_reference(services):
    from test_rebuild_models import years
    from finding_alphas.market_data.models import Observation
    from finding_alphas.db import upsert_instruments
    from finding_alphas.jobs.worker import Worker
    client,service = services
    class Market(Prices):
        stale = False
        def yahoo_profile(self,symbol):
            return object(),dict(symbol=symbol,longName="Example Software",quoteType="EQUITY",sector="Technology",
                                 industry="Software",sharesOutstanding=40,beta=1.2,financialCurrency="EUR")
        def history(self,symbol,span,**kwargs):
            stamp = now()
            return [dict(at=stamp-timedelta(days=170-i),close=40+i*.01,adjusted_close=40+i*.01,volume=1000)
                    for i in range(160)],dict(currency="EUR",source="fixture",retrieved_at=stamp.isoformat())
        def sec_facts(self,cik,day):
            facts = []
            for row in years():
                end = date.fromisoformat(row["period_end"])
                values = row["values"] | dict(assets=row["values"]["revenue"]*1.5,
                                             liabilities=row["values"]["revenue"]*.9,interest_expense=6)
                for metric,value in values.items():
                    facts.append(Observation(metric,value,"EUR",end,None,end+timedelta(days=20),
                                             "https://example.com/filing",str(end),"fixture",metric))
            return facts
        def filings(self,*args):
            return []
        def yahoo_facts(self,*args):
            return []
        def riskfree(self,currency,day):
            return dict(rate=.03,date=str(day-timedelta(days=30 if self.stale else 1)),currency=currency,source="fixture")
    market = Market()
    service.research.providers = market
    with service.db.transaction() as conn:
        upsert_instruments(conn,[dict(symbol="ABC",name="Example",country="ES",cik=123,
                                    currency="EUR",source_url="fixture",observed_at=now())])
    response = client.post("/api/research",json={"symbol":"ABC"})
    assert response.status_code==202
    assert Worker(service).run_once()
    identifier = response.json()["id"]
    document = client.get("/api/research/"+identifier).json()
    assert document["valuation"]["status"]=="COMPLETE",document["valuation"]
    assumptions = document["valuation"]["assumptions"]
    assert assumptions["discount_mode"]=="AUTO" and assumptions["discount_rate"]!=.095
    assert assumptions["riskfree_reference"]["currency"]=="EUR"
    assert client.get(f"/api/research/{identifier}/download/xlsx").status_code==200
    market.stale = True
    stale = service.research.analyze(uuid4(),"ABC",ModelInputs(discount_mode="AUTO"))
    assert stale["valuation"]["status"]=="INCOMPLETE"
    manual = service.research.analyze(uuid4(),"ABC",ModelInputs(discount_mode="SCENARIO",discount_rate=.11))
    assert manual["valuation"]["status"]=="COMPLETE"


def test_sector_normalisation_and_minority_claims_connect_to_the_equity_bridge():
    from copy import deepcopy
    from test_rebuild_models import years
    annual = years()
    base = value_equity(annual,40,40,ModelInputs())
    with_claims = deepcopy(annual)
    with_claims[0]["values"]["minorities"] = 80
    revised = value_equity(with_claims,40,40,ModelInputs())
    assert revised["price"]==pytest.approx(base["price"]-2)
    cyclical = value_equity(annual,40,40,ModelInputs(),sector_key="SEMIS")
    assert cyclical["assumptions"]["growth"]<=.12
    assert value_equity(annual,40,40,ModelInputs(),sector_key="REIT")["status"]=="INCOMPLETE"


def test_dividend_share_basis_is_restored_before_a_later_split():
    from finding_alphas.adapters.providers import Providers
    stamp = now()
    provider = Providers(None)
    provider.chart = lambda *args,**kwargs: (
        {"events":{"splits":{"split":{"date":stamp.timestamp(),"numerator":4,"denominator":1}},
                    "dividends":{"div":{"date":(stamp-timedelta(days=10)).timestamp(),"amount":.2}}}},
        {"instrumentType":"EQUITY","currency":"USD"},"fixture",stamp)
    dividend,split = provider.corporate_actions("ABC",full=True)
    assert Decimal(dividend["amount"])==Decimal('.8')  # Amount per share held before the 4:1 split.


def test_settlement_cannot_hide_a_market_value_breach_behind_low_historical_cost(services):
    from finding_alphas.portfolio.settlement import managed_order
    _,service = services
    stamp,mark = seed_position(service,cost=10000,price="500")
    plan = dict(symbol="DEF",action="BUY",current_units=0,target_units=6,
                mark=mark | {"unit_eur":"100"},issuer="DEF",region="USA",style="VALUE",reasons=[])
    with service.db.transaction() as conn:
        account = conn.execute("SELECT * FROM paper_account").fetchone()
        payload,reason = managed_order(conn,account,"new",plan,2600000)
    assert payload is None and reason=="PORTFOLIO_CONCENTRATION_BREACH"
    assert service.db.one("SELECT count(*) AS n FROM paper_event WHERE kind='BUY'")["n"]==1


def test_manager_includes_recently_traded_holdings_and_reports_actual_execution_risk(services):
    from finding_alphas.market_data.models import Quote
    _,service = services
    stamp,mark = seed_position(service)
    service.db.execute("UPDATE paper_event SET at=now()-interval '5 minutes' WHERE id='opening'")
    class Market(Prices):
        def quote(self,symbol):
            at = now()
            return Quote(symbol,Decimal(100),"EUR",at,"fixture","fixture","observed",at,True,at+timedelta(hours=1))
    service.ledger = PaperLedger(service.db,Market())
    service.manager = PortfolioManager(service)
    identifier = uuid4()
    snapshot = sample(identifier) | dict(version=RESEARCH_VERSION,status="COMPLETE",reporting_currency="EUR",
        market_series={"currency":"EUR"},signals={"return_63":.12,"peak_to_last":.2})
    snapshot["quote"]["price"]="100"
    snapshot["valuation"]["uncertainty"]["p10"] = 80
    snapshot["risks"]["annualized_volatility"] = .2
    snapshot["metrics"].update(free_cash_flow=1e8,daily_turnover_eur=1e7)
    snapshot["history_ref"] = service.history.write("ABC",stamp.isoformat(),[
        dict(at=stamp-timedelta(days=160-i),close=100+i*.1,
             adjusted_close=100+i*.1+(-1 if i%2 else 1),volume=1000) for i in range(150)])
    service.db.execute("INSERT INTO analysis VALUES(%s,'ABC',%s,%s,'fixture',now())",(identifier,stamp,Jsonb(snapshot)))
    summary = service.manager.cycle(uuid4())
    assert summary["portfolio_guard"]["risk_complete"]
    assert summary["optimizer"]["fixed_symbols"]==["ABC"]
    assert summary["optimizer"]["current_risk"]["es95_daily"]>0
    assert summary["executed_risk"]["weights"]["ABC"]==pytest.approx(.04)


def test_residual_income_does_not_require_an_unused_gordon_growth_spread():
    annual = [dict(period_end="2025-12-31",balance="PASS",values=dict(common_equity=1000,net_income=100,dividends=30))]
    result = value_equity(annual,5,100,ModelInputs(discount_rate=.025,terminal_growth=.025),financial=True)
    assert result["status"]=="COMPLETE"


def test_old_campaign_dividends_cannot_fund_a_new_position(services):
    from finding_alphas.portfolio.actions import pay_dividend
    _,service = services
    stamp,_ = seed_position(service)
    dividend = event(stamp-timedelta(days=2),"DIVIDEND",amount="2",payment_at=None)
    with service.db.transaction() as conn:
        apply_actions(conn,"ABC",[dividend],{dividend["id"]:(Decimal(1),{})},stamp)
        PaperLedger.settle_sale(conn,"old-sale","ABC",10,100000,{},stamp=stamp-timedelta(days=2))
        conn.execute("INSERT INTO paper_event VALUES('new-opening',%s,'BUY','ABC',100000,%s)",
                     (stamp-timedelta(days=1),Jsonb({"quantity":10})))
        conn.execute("INSERT INTO paper_lot VALUES('new-opening','ABC','CIK:123',10,100000,'USA','VALUE','fixture',true)")
        pay_dividend(conn,"ACTION:"+dividend["id"],stamp,2000,"fixture")
        lots = conn.execute("SELECT * FROM paper_lot").fetchall()
        assert position_capital(conn,"ABC",lots)["unrecovered_cents"]==100000


def test_overlapping_aggregate_limits_get_enough_forced_turnover_to_recover(monkeypatch):
    import finding_alphas.portfolio.allocation as allocation
    monkeypatch.setattr(allocation,"REGION_LIMITS",{"EUROPE":.12,"USA":.06})
    monkeypatch.setattr(allocation,"STYLE_LIMITS",{"VALUE":.12,"LARGE":.04})
    assets = [Candidate("EU"+str(i),"EUROPE","VALUE",.04,.06,.2) for i in range(5)]
    assets += [Candidate("US"+str(i),"USA","LARGE",.04,.06,.2) for i in range(5)]
    result = optimize(assets,np.zeros((100,10)))
    assert result is not None
    assert result["required_turnover"]==pytest.approx(.24)
    assert sum(result["weights"].values())<=.16+1e-8
