"""Economic and transactional regressions for joint sizing, issuer search and rotation."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest

from test_rebuild_integration import services,sample
from test_manager_revision import seed_position
from finding_alphas.db import Jsonb,now
from finding_alphas.portfolio.allocation import Candidate
from finding_alphas.portfolio.batch import solve_purchases,BATCH_VERSION
from finding_alphas.portfolio.mandate import deployment_state
from finding_alphas.portfolio.marks import portfolio_nav
from finding_alphas.portfolio.rotation import assess_rotation
from finding_alphas.portfolio.settlement import commit_cycle
from finding_alphas.research.selection import sector_context,issuer_groups,same_issuer,discovery_batch


def intent(symbol,unit,weight,region='USA',cik=1):
    stamp = now()
    return dict(symbol=symbol,analysis_id=str(uuid4()),current_units=0,current_weight=0,target_units=0,
        target_weight=0,desired_weight=weight,purchase_allowed=True,allocation_limit=.1,
        liquidity_budget_cents=10_000_000,region=region,style='VALUE',issuer='CIK:'+str(cik),
        reasons=[],action='WAIT',metrics=dict(score=.2,upside=.5),
        mark=dict(unit_eur=str(unit),status='OBSERVED',quote=dict(price=str(unit),currency='EUR',
            observed_at=stamp.isoformat(),session_open=True,session_end=(stamp+timedelta(hours=1)).isoformat()),
            fx=dict(eur_per_unit='1',date=str(stamp.date()))))


def funded_intent(symbol,*args,**kwargs):
    plan = intent(symbol,*args,**kwargs)
    plan["forecast"] = dict(horizons={"21":dict(approval_state="APPROVED",sessions=21,model_id="simulated",
        available_at=plan["mark"]["quote"]["observed_at"],mean_total_return=.05,parameter_standard_error=.001)})
    plan["capital_risk"] = dict(sessions=21,covariance_row={key:.001 if key==symbol else 0
        for key in {symbol,"A","B","ABC","NEW","OPEN","FIXED"}},risk_aversion=2,forecast_discount=.9,basis="fixture")
    return plan


def empty_exposure():
    return dict(capital=2500000,total=0,regions={},styles={},symbols={})


def test_joint_sizing_buys_two_companies_when_greedy_rounding_would_miss_one():
    plans=[intent('A',100,.032),intent('B',750,.032,'EUROPE',2)]
    # Sizing starts only after the economic gate has a forecast and covariance.
    for plan in plans:
        plan["forecast"] = dict(horizons={"21":dict(approval_state="APPROVED",sessions=21,
            available_at=now().isoformat(),mean_total_return=.05,parameter_standard_error=.001)})
        plan["capital_risk"] = dict(sessions=21,covariance_row={"A":.001,"B":.001},
            risk_aversion=2,forecast_discount=.9,basis="fixture")
    batch=solve_purchases(plans,empty_exposure(),2500000,140000)
    assert set(batch['orders'])=={'A','B'}
    assert batch['orders']['A']['units']==6 and batch['orders']['B']['units']==1
    assert batch['spend_cents']==135272
    assert batch['spend_cents']<=140000


def test_minimum_ticket_cannot_hide_its_fees():
    assert not solve_purchases([intent('A',10,.04)],empty_exposure(),2500000,55000)['orders']


@pytest.mark.parametrize("daily_swing,executable",[(.01,True),(.50,False)])
def test_near_ticket_entry_executes_only_if_post_trade_risk_allows_it(forecast_scenario,services,daily_swing,executable):
    _,service = services
    name = "ABC"
    plan = funded_intent(name,100,.021,cik=123) | {"allocation_limit":.021}
    stamp = now()
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    snapshot = sample(plan["analysis_id"])
    snapshot["quote"]["price"] = plan["mark"]["quote"]["price"]
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                       (plan["analysis_id"],name,stamp,Jsonb(snapshot)))
    assert solve_purchases([plan],empty_exposure(),2500000,150000)["purchase_blockers"]=={name:"TICKET_EXCEEDS_TARGET"}
    candidate = Candidate(name,"USA","VALUE",0,.10,.2)
    returns = np.tile([daily_swing,-daily_swing],60).reshape(-1,1)
    run = uuid4()
    result = commit_cycle(service.db,run,dict(status="COMPLETE",allocation_engine=BATCH_VERSION,capital_cents=2500000,
        at=stamp.isoformat(),risk_controls={"target_exposure_scale":.8}),[plan],risk_context=([candidate],returns))
    decision = service.db.one("SELECT status,document FROM manager_decision WHERE run_id=%s",(run,))
    if executable:
        assert decision["status"]=="EXECUTED" and result["joint_allocation"]["rounded_entry"]==name
        assert name not in result["joint_allocation"]["purchase_blockers"]
        assert 0<decision["document"]["ticket_rounding"]["extra_weight"]<=.004
        assert service.db.one("SELECT units FROM paper_lot WHERE symbol=%s",(name,))["units"]==6
    else:
        assert decision["status"]=="OBSERVED" and decision["document"]["purchase_blocker"]=="TICKET_EXCEEDS_TARGET"
        assert not service.db.all("SELECT * FROM paper_lot")


def test_settlement_frees_budget_when_a_quote_closes_after_planning(forecast_scenario,services):
    _,service = services
    stamp = now()
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    closed = funded_intent("ABC",100,.04,cik=123)
    opened = funded_intent("OPEN",100,.03,cik=456)
    closed["mark"]["quote"]["session_end"] = (stamp-timedelta(seconds=1)).isoformat()
    for plan,cik in ((closed,123),(opened,456)):
        snapshot = sample(plan["analysis_id"]) | dict(symbol=plan["symbol"],cik=cik)
        snapshot["quote"]["price"] = plan["mark"]["quote"]["price"]
        service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                           (plan["analysis_id"],plan["symbol"],stamp,Jsonb(snapshot)))
    run = uuid4()
    commit_cycle(service.db,run,dict(status="COMPLETE",allocation_engine=BATCH_VERSION,capital_cents=2500000,
        at=stamp.isoformat(),deployment={"status":"BUILDING","cycle_buy_budget_cents":61000}),[closed,opened])
    rows = {row["symbol"]:row for row in service.db.all("SELECT * FROM manager_decision WHERE run_id=%s",(run,))}
    assert rows["OPEN"]["status"]=="EXECUTED"
    assert rows["ABC"]["status"]=="OBSERVED" and rows["ABC"]["document"]["purchase_blocker"]=="SESSION_NOT_OPEN"


def test_valuation_hurdle_is_enforced_at_fill_after_fees(forecast_scenario,services):
    _,service = services
    plan = funded_intent("ABC",105,.04,cik=123)
    sample_data = sample(plan["analysis_id"])
    sample_data["quote"]["price"] = "100"
    service.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    service.db.execute("INSERT INTO app_config(key,value) VALUES('paper_filters',%s)",
                       (Jsonb(dict(adaptive_thresholds=False)),))
    service.db.execute("INSERT INTO analysis VALUES(%s,'ABC',now(),%s,'fixture',now())",
                       (plan["analysis_id"],Jsonb(sample_data)))
    run = uuid4()
    commit_cycle(service.db,run,dict(status="COMPLETE",allocation_engine=BATCH_VERSION,capital_cents=2500000),[plan])
    decision = service.db.one("SELECT status,document FROM manager_decision WHERE run_id=%s",(run,))
    assert decision["status"]=="DEFERRED"
    assert decision["document"]["settlement_reason"]=="ENTRY_PRICE_ABOVE_CEILING"
    proof = decision["document"]["entry_price"]
    assert Decimal(proof["maximum_price"]) == 105 and Decimal(proof["effective_price"]) > 105
    assert not service.db.all("SELECT * FROM paper_lot")


def test_joint_sizing_keeps_a_smaller_lot_when_the_original_fails_marginal_ev():
    stamp=now()
    plan=intent("A",100,.08)
    plan["forecast"]=dict(horizons={"21":dict(approval_state="APPROVED",sessions=21,model_id="fixture",
        available_at=stamp.isoformat(),mean_total_return=.025,parameter_standard_error=0)})
    plan["capital_risk"]=dict(sessions=21,covariance_row={"A":.2},risk_aversion=4,forecast_discount=1,basis="fixture")
    batch=solve_purchases([plan],empty_exposure(),2500000,240000,clock=stamp)
    assert 6<=batch["orders"]["A"]["units"]<20
    assert batch["economic_size_reductions"]==["A"]
    assert batch["capital_decisions"]["A"]["certainty_equivalent_eur"]>0


def test_all_existing_positions_enter_post_cost_concentration_checks():
    exposure=empty_exposure() | dict(total=387500,regions={'USA':387500},styles={'VALUE':387500},symbols={'FIXED':387500})
    batch=solve_purchases([intent('NEW',100,.05,'EUROPE')],exposure,2112500,150000)
    assert not batch['orders']  # Any cost would push FIXED over 15.5% of net NAV.


def test_batch_is_invariant_to_input_order_and_never_spends_phantom_cash():
    plans=[intent('A',100,.032),intent('B',750,.032,'EUROPE',2)]
    first=solve_purchases(plans,empty_exposure(),100000,140000)
    second=solve_purchases(list(reversed(plans)),empty_exposure(),100000,140000)
    assert first['orders']==second['orders']
    assert first.get('spend_cents',0)<=100000-125000 or not first['orders']


def test_daily_batch_allowance_does_not_reset_campaign_or_repeat_after_deployment(services):
    _,service=services
    stamp=now()
    nav=dict(net_nav_cents=2500000,available_cents=2500000,observed_holdings_cents=0)
    first=deployment_state(service.db,nav,stamp)
    # A small current-pace shortfall can fund whole tickets using at most one day ahead.
    deployed=first['due_by_now_cents']-25000
    service.db.execute("INSERT INTO paper_event VALUES('spent',%s,'BUY','A',%s,'{}')",(stamp,deployed))
    second=deployment_state(service.db,nav,stamp+timedelta(seconds=1))
    assert second['pace_deficit_cents']<55000 and second['cycle_buy_budget_cents']>=55000
    service.db.execute("UPDATE paper_event SET amount_cents=%s WHERE id='spent'",(second['batch_due_cents'],))
    third=deployment_state(service.db,nav,stamp+timedelta(seconds=2))
    assert third['cycle_buy_budget_cents']==0
    assert third['deadline']==first['deadline'] and third['target_cash_cents']==first['target_cash_cents']


def business(symbol,cik=None,sector='SOFTWARE',quality=.2):
    s=sample(uuid4()) | dict(symbol=symbol,cik=cik,name='Example Corporation',
        company=dict(website='https://www.example.com',country='Spain'),
        research_scope=dict(asset_type='EQUITY',sector_key=sector))
    s['metrics'].update(roic=quality,fcf_margin=quality,cfo_margin=quality)
    return s


def test_aliases_deduplicate_issuers_without_merging_conflicting_legal_ids():
    first=business('A',123);second=business('B');conflicting=business('C',456)
    groups=issuer_groups([first,second])
    assert groups['A']==groups['B'] and same_issuer(first,second)
    groups=issuer_groups([first,second,conflicting])
    assert groups['A']!=groups['C'] and groups['B'] not in {groups['A'],groups['C']}
    assert not same_issuer(first,conflicting)
    first['isin']='ES0000000001';second['isin']=first['isin'];second['company']={}
    assert issuer_groups([first,second])['A']==issuer_groups([first,second])['B']
    assert same_issuer(first,first | dict(cik='0000123'))


def test_issuer_identity_survives_domain_changes_across_markets():
    first=business('MILAN') | dict(name='Example S.p.A.',country='IT',
        company=dict(website='https://example.com',country='Italy'))
    second=business('LONDON') | dict(name='Example SpA',country='GB',
        company=dict(website='https://exampleold.com',country='Italy'))
    third=second | dict(symbol='US',company=second['company'] | dict(country='United States'))
    groups=issuer_groups([first,second,third])
    assert groups['MILAN']==groups['LONDON']!=groups['US']
    assert same_issuer(first,second) and not same_issuer(first,third)


def test_sector_percentiles_count_issuers_and_ignore_unrelated_sectors_and_bad_accounts():
    own=business('OWN',999,quality=.5)
    peers=[]
    for i in range(8):
        s=business('P'+str(i),100+i,quality=.1+i*.01)
        s['name']='Business '+str(i)
        s['company']['website']='https://company'+str(i)+'.com'
        peers.extend([s,s | dict(symbol='OTHER'+str(i))])
    wrong=business('BANK',444,sector='BANKS',quality=100)
    bad=business('BAD',555,quality=100);bad['controls']['balance']='CONFLICT'
    context=sector_context(own,peers+[wrong,bad],now().isoformat())
    assert context['peer_issuers']==8 and context['status']=='AVAILABLE'
    assert 0<context['score_adjustment']<=.02
    assert all(r['observations']==8 for r in context['metrics'].values())
    assert sector_context(own,peers[:4],now().isoformat())['score_adjustment']==0


def test_discovery_balances_sectors_and_prefers_the_liquid_issuer_listing():
    items=[]
    for i in range(5):
        s=business('S'+str(i),100+i)
        s['metrics']['daily_turnover_eur']=1_000_000
        items.append(dict(symbol=s['symbol'],name=s['name'],cik=s['cik'],snapshot=s,
            country='ES',sector='Technology',held=False,research_tier=0,stage=i))
    other=business('BANK',200,sector='BANKS')
    items.append(dict(symbol='BANK',name=other['name'],snapshot=other,country='ES',sector='Financials',
                      held=False,research_tier=0,stage=99))
    alias=deepcopy(items[0]);alias['symbol']='THIN';alias['snapshot']['symbol']='THIN'
    alias['snapshot']['metrics']['daily_turnover_eur']=0
    selected=discovery_batch([alias]+items,3)
    assert 'BANK' in {r['symbol'] for r in selected} and 'THIN' not in {r['symbol'] for r in selected}
    assert len({r['issuer_group'] for r in selected})==3


def test_sector_comparison_cannot_use_future_unknown_age_or_incompatible_claims():
    own=business('OWN',999)
    cutoff=now()
    future=business('FUTURE',1);future['as_of']=(cutoff+timedelta(seconds=1)).isoformat()
    unknown=business('UNKNOWN',2);unknown['controls']['fiscal_age_days']=None
    preferred=business('PREFERRED',3)
    preferred['security_identity']=dict(symbol='PREFERRED',common_equity_model_allowed=False)
    blocked=business('BLOCKED',4);blocked['information_audit']={'blocking':['UNVERIFIED']}
    result=sector_context(own,[future,unknown,preferred,blocked],cutoff.isoformat())
    assert result['peer_issuers']==0 and result['score_adjustment']==0
    legacy=business('LEGACY',5);legacy['information_audit']=None
    legacy['as_of']=(cutoff-timedelta(seconds=1)).isoformat()
    assert sector_context(own,[legacy],cutoff.isoformat())['peer_issuers']==1


def test_two_company_batch_settles_with_exact_fees_weights_and_same_day(forecast_scenario,services):
    _,service=services
    service.db.execute('INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)')
    plans=[funded_intent('A',100,.032),funded_intent('B',750,.032,'EUROPE',2)]
    for plan in plans:
        snapshot=sample(plan['analysis_id']) | dict(symbol=plan['symbol'],cik=int(plan['issuer'][4:]),
            status='COMPLETE',country='US' if plan['region']=='USA' else 'ES')
        snapshot['quote']['price']=plan['mark']['quote']['price']
        service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
            (snapshot['id'],snapshot['symbol'],snapshot['as_of'],Jsonb(snapshot)))
    summary=dict(capital_cents=2500000,allocation_engine=BATCH_VERSION,
                 deployment=dict(status='BUILDING',cycle_buy_budget_cents=140000))
    result=commit_cycle(service.db,uuid4(),summary,plans)
    assert result['counts']['EXECUTED']==2
    rows=service.db.all("SELECT at,amount_cents FROM paper_event WHERE kind='BUY'")
    assert len({row['at'].date() for row in rows})==1
    assert sum(row['amount_cents'] for row in rows)==135272
    nav=portfolio_nav(service.db)
    assert nav['cash_cents']==2500000-135272
    assert sorted(p['value_cents'] for p in nav['positions'])==[60000,75000]
    assert all(p['value_cents']/nav['net_nav_cents']<.1 for p in nav['positions'])


def test_fill_rechecks_actual_integer_lot_and_prior_fills_against_portfolio_risk(forecast_scenario,services):
    from finding_alphas.portfolio.allocation import Candidate

    _,service = services
    db = service.db
    db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    plans = [funded_intent("A",100,.032),funded_intent("B",750,.032,"EUROPE",2)]
    for plan in plans:
        snapshot = sample(plan["analysis_id"]) | dict(symbol=plan["symbol"],cik=int(plan["issuer"][4:]),
            status="COMPLETE",country="US" if plan["region"]=="USA" else "ES")
        snapshot["quote"]["price"] = plan["mark"]["quote"]["price"]
        db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                   (snapshot["id"],snapshot["symbol"],snapshot["as_of"],Jsonb(snapshot)))
    assets = [Candidate(p["symbol"],p["region"],p["style"],0,.1,.2) for p in plans]
    returns = np.tile([[.12,.18],[-.12,-.18]],(50,1))
    result = commit_cycle(db,uuid4(),dict(capital_cents=2500000,allocation_engine=BATCH_VERSION,
        deployment=dict(status="BUILDING",cycle_buy_budget_cents=140000)),plans,risk_context=(assets,returns))
    # Settlement prioritises marginal utility in EUR, not the input order.
    bought,blocked = sorted(plans,key=lambda p:-p['capital_decision']['certainty_equivalent_eur'])
    assert bought["execution"]["decision_context"]["order_risk"]["allowed"]
    assert blocked["execution"] is None and blocked["settlement_reason"] == "ORDER_VOLATILITY_LIMIT"
    proof = blocked["order_risk"]
    assert 0 < proof["before_annual_volatility"] < proof["volatility_limit"] < proof["after_annual_volatility"]
    assert result["current_book_risk"]["es95_daily"] == 0
    assert result["executed_risk"]["es95_change"] > 0


def rotation_case(service,*,basis=60000,stress=1.6):
    stamp,mark=seed_position(service,units=20,cost=basis,price='100')
    capital=portfolio_nav(service.db)['net_nav_cents']
    seller=sample(uuid4()) | dict(symbol='ABC',status='COMPLETE',reporting_currency='EUR')
    seller['quote']['price']='100';seller['valuation']['upside']=.05
    buyer=sample(uuid4()) | dict(symbol='NEW',cik=456,status='COMPLETE',reporting_currency='EUR')
    buyer['quote']['price']='100';buyer['valuation'].update(upside=.8,assumptions={'comparison_price':100})
    buyer['valuation']['uncertainty']['p10']=100*stress
    for s in [seller,buyer]:
        service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",(s['id'],s['symbol'],stamp,Jsonb(s)))
    sell=funded_intent('ABC',100,0)
    sell.update(current_units=20,current_weight=200000/capital,target_units=10,action='TRIM',purchase_allowed=False,
                analysis_id=seller['id'],capital_cents=capital,reasons=['RISK_OR_TARGET_WEIGHT_REDUCTION'])
    buy=funded_intent('NEW',100,.045,cik=456);buy['analysis_id']=buyer['id']
    return sell,buy,capital


def test_tax_and_costs_can_reject_an_apparently_better_rotation(services):
    _,service=services
    sell,buy,_=rotation_case(service,basis=60000,stress=1.2)
    with service.db.transaction() as conn:
        rejected=assess_rotation(conn,sell,[buy],now(),{})
    assert rejected['status']=='REJECTED'
    # Same market/model inputs but a higher documented FIFO basis reduce the tax reserve.
    service.db.execute("UPDATE paper_lot SET cost_cents=190000 WHERE symbol='ABC'")
    with service.db.transaction() as conn:
        approved=assess_rotation(conn,sell,[buy],now(),{})
    assert approved['status']=='APPROVED' and approved['sale']['incremental_tax_reserve_cents']>0


def test_rotation_rechecks_seller_freshness_before_using_its_model(services):
    _,service=services
    sell,buy,_=rotation_case(service)
    with service.db.transaction() as conn:
        proof=assess_rotation(conn,sell,[buy],now()+timedelta(days=2),{})
    assert proof['status']=='REJECTED'
    # Keep the execution window current while making only the source model stale.
    service.db.execute("UPDATE analysis SET snapshot=jsonb_set(snapshot,'{as_of}',to_jsonb(%s::text)) WHERE symbol='ABC'",
                       ((now()-timedelta(days=2)).isoformat(),))
    with service.db.transaction() as conn:
        proof=assess_rotation(conn,sell,[buy],now(),{})
    assert proof['reason']=='ROTATION_MODEL_EVIDENCE_MISSING'


def test_fundamental_exit_is_deferred_if_a_newer_analysis_arrives_before_settlement(services):
    _,service = services
    db = service.db
    sell,_,capital = rotation_case(service)
    sell.update(action="EXIT",target_units=0,reasons=["NEGATIVE_CASH_AND_DRAWDOWN"])
    newer = sample(uuid4()) | dict(symbol="ABC",status="COMPLETE")
    db.execute("INSERT INTO analysis VALUES(%s,'ABC',%s,%s,'fixture',now())",
               (newer["id"],newer["as_of"],Jsonb(newer)))
    report = commit_cycle(db,uuid4(),dict(capital_cents=capital,allocation_engine=BATCH_VERSION),[sell])
    assert report["counts"] == {"DEFERRED":1}
    assert sell["settlement_reason"] == "THESIS_REFRESH_REQUIRED"
    assert db.one("SELECT count(*) n FROM paper_event WHERE kind='SELL'")["n"] == 0


def test_settlement_prevents_unknown_cik_listing_of_an_already_held_business(forecast_scenario,services):
    _,service=services
    _,buy,capital=rotation_case(service)
    service.db.execute("""UPDATE analysis SET snapshot=snapshot || jsonb_build_object(
        'name','Same Business Corporation','company',jsonb_build_object('website','https://same.example','country','US'))""")
    service.db.execute("UPDATE analysis SET snapshot=jsonb_set(snapshot,'{cik}','null') WHERE symbol='NEW'")
    buy['issuer']='SYMBOL:NEW'
    result=commit_cycle(service.db,uuid4(),dict(capital_cents=capital,allocation_engine=BATCH_VERSION),[buy])
    decision=service.db.one("SELECT status,document FROM manager_decision WHERE symbol='NEW'")
    assert decision['status']=='DEFERRED'
    assert decision['document']['settlement_reason']=='ISSUER_ALREADY_HELD'
    assert not service.db.one("SELECT 1 FROM paper_lot WHERE symbol='NEW'")


def test_approved_rotation_executes_both_legs_idempotently(forecast_scenario,services):
    _,service=services
    sell,buy,capital=rotation_case(service)
    service.db.execute("UPDATE paper_event SET at=now()-interval '31 days' WHERE id='opening'")
    summary=dict(capital_cents=capital,allocation_engine=BATCH_VERSION,optimizer={'turnover_limit':.12})
    run=uuid4()
    result=commit_cycle(service.db,run,summary,[sell,buy])
    assert result['counts']['EXECUTED']==2
    assert service.db.one("SELECT count(*) n FROM paper_event WHERE kind='SELL'")['n']==1
    assert service.db.one("SELECT units FROM paper_lot WHERE symbol='NEW'")['units']>=sell['rotation']['buyer_units_required']
    before=service.ledger.state()
    assert commit_cycle(service.db,run,summary,[sell,buy])==result
    assert service.ledger.state()==before


def test_failed_replacement_rolls_back_the_discretionary_sale(services,monkeypatch):
    import finding_alphas.portfolio.settlement as settlement
    _,service=services
    sell,buy,capital=rotation_case(service)
    service.db.execute("UPDATE paper_event SET at=now()-interval '31 days' WHERE id='opening'")
    original=settlement.managed_order
    def fail_buy(conn,account,key,plan,capital_mark,buy_budget=None):
        return (None,'ANALYSIS_CHANGED_OR_UNAVAILABLE') if plan['symbol']=='NEW' else original(conn,account,key,plan,capital_mark,buy_budget)
    monkeypatch.setattr(settlement,'managed_order',fail_buy)
    before=service.ledger.state()
    result=commit_cycle(service.db,uuid4(),dict(capital_cents=capital,allocation_engine=BATCH_VERSION,
        optimizer={'turnover_limit':.12}),[sell,buy])
    assert result['joint_allocation']['rotation_rolled_back']
    assert service.db.one("SELECT count(*) n FROM paper_event WHERE kind='SELL'")['n']==0
    after=service.ledger.state()
    assert before['lots']==after['lots'] and before['account']==after['account']
