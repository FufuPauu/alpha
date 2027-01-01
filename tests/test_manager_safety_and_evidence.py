"""Regressions for observed claim, liquidity, discovery and validation failures."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest

from test_rebuild_integration import services, sample
from test_rebuild_models import years
from finding_alphas.db import Jsonb, now
from finding_alphas.adapters.providers import Providers
from finding_alphas.portfolio.allocation import Candidate, score
from finding_alphas.portfolio.evidence import freeze_selection
from finding_alphas.portfolio.policy import evaluate
from finding_alphas.portfolio.settlement import managed_order
from finding_alphas.portfolio.shadow import common_return_scenarios, portfolio_diagnostics
from finding_alphas.research.evaluation import evaluate_frozen, evaluate_portfolio_nav
from finding_alphas.research.outcomes import capture_outcomes, evaluate_archive
from finding_alphas.research.security import security_identity
from finding_alphas.research.shadow import shadow_research
from finding_alphas.research.service import RESEARCH_VERSION, canonical
from finding_alphas.research.valuation import ModelInputs, value_equity


@pytest.mark.parametrize('symbol,name',[
    ('ALL-PH','The Allstate Corporation'),('BAC-PL','Bank of America'),
    ('XYZ','Example Depositary Shares'),('XYZ-WT','Example'),
    ('XYZ','Example American Depositary Shares ADR')])
def test_contractual_claims_cannot_inherit_common_equity(symbol,name):
    identity = security_identity(symbol,dict(quoteType='EQUITY',longName=name))
    assert not identity['common_equity_model_allowed']


def test_common_share_class_suffix_is_not_a_preferred_share():
    assert security_identity('BRK-B',dict(quoteType='EQUITY',longName='Berkshire Hathaway'))['common_equity_model_allowed']


def test_existing_preferred_snapshot_is_blocked_without_rewriting_it():
    s = sample(uuid4()) | dict(symbol='ALL-PH',name='The Allstate Corporation')
    before = canonical(s)
    decision = evaluate(s,{})
    assert not decision['eligible']
    assert 'SECURITY_CLAIM_COMPATIBILITY' in {r['code'] for r in decision['reasons']}
    assert canonical(s)==before


def test_current_review_of_an_old_report_is_a_separate_read_only_overlay(services):
    from hashlib import sha256
    client,service = services
    s = sample(uuid4()) | dict(symbol='ALL-PH',version='research-2.5')
    digest = sha256(canonical(s).encode()).hexdigest()
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,%s,now())",
                       (s['id'],s['symbol'],now(),Jsonb(s),digest))
    response = client.get('/api/research/'+s['id']+'/current-controls')
    assert response.status_code==200
    assert response.json()['original_unchanged'] and response.json()['security_blocked']
    assert client.get('/api/research/'+s['id']).json()==s


@pytest.mark.parametrize('turnover',[None,0,89,521.202,-1,float('nan')])
def test_value_liquidity_floor_cannot_be_removed_by_imported_filters(turnover):
    s = sample(uuid4())
    s['metrics']['daily_turnover_eur'] = turnover
    d = evaluate(s,{'min_daily_turnover_eur':0})
    assert not d['eligible']
    assert 'MIN_DAILY_TURNOVER_EUR' in {r['code'] for r in d['reasons']}


def test_settlement_aggregates_daily_volume_budget_across_orders(services):
    _,service = services
    stamp = now()
    service.db.execute('INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)')
    s = sample(uuid4())
    s['metrics']['daily_turnover_eur'] = 500000
    s['quote']['price'] = "100"
    service.db.execute("INSERT INTO analysis VALUES(%s,'ABC',%s,%s,'fixture',now())",(s['id'],stamp,Jsonb(s)))
    service.db.execute("INSERT INTO paper_event VALUES('already-spent',%s,'BUY','ABC',499000,'{}')",(stamp-timedelta(minutes=1),))
    mark = dict(unit_eur='100',status='OBSERVED',quote=dict(price='100',currency='EUR',observed_at=stamp.isoformat(),
        session_open=True,session_end=(stamp+timedelta(hours=1)).isoformat()),fx=dict(eur_per_unit='1',date=str(stamp.date())))
    plan = dict(symbol='ABC',action='BUY',current_units=0,target_units=6,mark=mark,
                issuer='CIK:123',region='USA',style='VALUE',reasons=[],analysis_id=s['id'])
    with service.db.transaction() as conn:
        payload,reason = managed_order(conn,conn.execute('SELECT * FROM paper_account').fetchone(),
                                      'new-purchase',plan,2500000)
    assert payload is None and reason=='ORDER_VOLUME_PARTICIPATION_LIMIT'
    assert service.db.one("SELECT count(*) n FROM paper_event WHERE id='new-purchase'")['n']==0


def test_older_eligible_candidate_survives_more_than_320_new_ineligible_analyses(services):
    _,service = services
    stamp = now()
    entries = []
    for i in range(325):
        s = sample(uuid4()) | dict(symbol=f'BAD{i}',cik=1000+i,status='COMPLETE')
        s['metrics']['daily_turnover_eur'] = 0
        s['risks']['annualized_volatility'] = .2
        entries.append((s['id'],s['symbol'],stamp,Jsonb(s)))
    good = sample(uuid4()) | dict(symbol='OLDER',status='COMPLETE',as_of=(stamp-timedelta(hours=2)).isoformat())
    good['risks']['annualized_volatility'] = .2
    entries.append((good['id'],'OLDER',stamp-timedelta(hours=2),Jsonb(good)))
    with service.db.transaction() as conn:
        with conn.cursor() as cursor:
            cursor.executemany("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",entries)
    chosen = service.manager.latest_reviews([],stamp)
    assert 'OLDER' in chosen and len(chosen)==320


def frozen(symbol='ABC',stamp=None,version=RESEARCH_VERSION):
    stamp = stamp or now()-timedelta(days=160)
    s = sample(uuid4()) | dict(symbol=symbol,as_of=stamp.isoformat())
    s['risks']['annualized_volatility'] = .2
    s['selection_evidence'] = freeze_selection(s,{},stamp)
    s['version'] = version
    s['selection_evidence']['model_version'] = version
    return s


def test_version_changes_do_not_erase_old_frozen_results_or_reapply_filters():
    s = frozen(version='research-historical')
    stamp = datetime.fromisoformat(s['as_of'])
    prices = {'ABC':{(stamp+timedelta(days=i)).date():100+i for i in range(130)}}
    result = evaluate_frozen([s],prices,as_of=now(),filters={'min_cap_eur':1e99})
    assert result['observations']==1
    assert result['cohorts'][0]['model_version']=='research-historical'
    assert result['outcomes'][0]['score']==s['selection_evidence']['signal']['score']


def test_overlapping_listings_of_one_issuer_do_not_inflate_a_cohort():
    first = frozen('AAA')
    second = frozen('BBB',datetime.fromisoformat(first['as_of'])+timedelta(days=1))
    stamp = datetime.fromisoformat(first['as_of'])
    prices = {symbol:{(stamp+timedelta(days=i)).date():100+i for i in range(130)} for symbol in ['AAA','BBB']}
    result = evaluate_frozen([first,second],prices,as_of=now())
    assert result['observations']==1 and result['skipped']['OVERLAPPING_ISSUER_OUTCOME']==1


def test_legacy_signal_is_preserved_but_never_reconstructed_with_new_rules():
    s = frozen()
    del s['selection_evidence']
    result = evaluate_frozen([s],{},as_of=now())
    assert result['skipped']=={'UNFROZEN_LEGACY_SIGNAL':1}
    assert result['observations']==0


def test_currency_verification_is_required_for_benchmark_comparison():
    s = frozen()
    stamp = datetime.fromisoformat(s['as_of'])
    prices = {(stamp+timedelta(days=i)).date():100+i for i in range(130)}
    local = evaluate_frozen([s],{'ABC':prices},as_of=now(),benchmark=prices)
    eur = evaluate_frozen([s],{'ABC':prices},as_of=now(),benchmark=prices,base_currency='EUR')
    assert local['outcomes'][0]['benchmark_return'] is None
    assert eur['outcomes'][0]['benchmark_return']==pytest.approx(eur['outcomes'][0]['gross_return'])
    assert eur['cohorts'][0]['mean_active_return']<0  # Costs remain in the strategy.


def test_portfolio_reference_uses_prior_exposure_and_excludes_today():
    stamp = now()-timedelta(days=3)
    navs = [dict(at=stamp+timedelta(days=i),document=dict(complete=True,net_nav_cents=10000+100*i,
                  observed_holdings_cents=1000 if i==0 else 9000)) for i in range(4)]
    bm = {(stamp+timedelta(days=i)).date():100+10*i for i in range(4)}
    result = evaluate_portfolio_nav(navs,bm,as_of=now())
    assert result['observations']==3
    assert result['curve'][1]['exposure_matched']==pytest.approx(1.01)
    assert result['benchmark_return']==pytest.approx(.20)
    assert evaluate_portfolio_nav(navs,bm,as_of=now(),external_flows=True)['status']=='EXTERNAL_FLOWS_REQUIRE_RECONCILIATION'


def test_cross_market_gaps_are_not_stretched_into_daily_return_scenarios():
    days = [date(2026,11,16)+timedelta(days=i) for i in range(4)]
    prices = {'A':dict(zip(days,[100,110,121,133.1])), 'B':{days[0]:100,days[2]:121,days[3]:133.1}}
    assets = [Candidate(s,'USA','VALUE',.1,.1,0) for s in prices]
    keys,returns = common_return_scenarios(assets,prices)
    assert keys==[(days[2],days[3])]
    assert returns[0]==pytest.approx([.1,.1])


def test_joint_stress_includes_fixed_positions_and_compounds_fx():
    assets = [Candidate('FIXED','USA','VALUE',.1,.1,0,True)]
    result = portfolio_diagnostics(assets,[.1],{'FIXED':{'quote':{'currency':'USD'}}})
    assert result['scenarios'][2]['nav_loss']==pytest.approx(.0415)
    assert not result['executable']


def test_shadow_roic_fade_is_reproducible_and_cannot_change_the_live_score():
    s = sample(uuid4()) | dict(annual=years(),reporting_currency='EUR')
    s['risks']['annualized_volatility'] = .2
    s['valuation'] = value_equity(years(),40,40,ModelInputs())
    original = deepcopy(s)
    shadow = shadow_research(s)
    assert s==original and shadow_research(s)==shadow
    assert shadow['roic_fade_price']<s['valuation']['price']
    assert shadow['uncertainty_status']=='INSUFFICIENT_HISTORY'  # Five annual changes.
    live_score = score(s,51.34)
    s['shadow_analysis'] = shadow | {'score':1e99,'price':1e99}
    assert score(s,51.34)==live_score and not shadow['executable']


def test_outcome_capture_is_idempotent_independent_of_research_version(services):
    client,service = services
    stamp = now()-timedelta(days=5)
    rows = [dict(at=stamp+timedelta(days=i),close=100+i,adjusted_close=100+i,volume=1000) for i in range(4)]
    provider = SimpleNamespace(history=lambda *a,**k:(rows,dict(currency='USD',source='fixture',retrieved_at=stamp.isoformat())),
        fx_history=lambda *a:({(stamp-timedelta(days=1)+timedelta(days=i)).date():.9 for i in range(8)},'fixture-fx'))
    first = capture_outcomes(service.db,provider,service.history,'ABC')
    again = capture_outcomes(service.db,provider,service.history,'ABC')
    assert first==again and service.db.one('SELECT count(*) n FROM evaluation_capture')['n']==1
    assert service.db.one('SELECT count(*) n FROM analysis')['n']==0
    assert client.get('/api/portfolio/evaluation').status_code==200


def test_evaluation_api_keeps_all_frozen_cohorts_and_old_history_counts(services):
    _,service = services
    old = sample(uuid4()) | dict(version='research-old')
    new = frozen(version='research-previous')
    for s in [old,new]:
        service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                           (s['id'],s['symbol'],datetime.fromisoformat(s['as_of']),Jsonb(s)))
    report = evaluate_archive(service.db)
    assert report['archive_coverage']['snapshots_examined']==2
    assert report['archive_coverage']['legacy_signals_not_reconstructed']==1
    assert report['cohorts'][0]['model_version']=='research-previous'
    assert report['skipped']['MISSING_OUTCOME_HISTORY']==1


def test_yahoo_accounts_cache_expires_without_caching_current_quotes_or_shares(services):
    import pandas as pd
    _,service = services
    provider = Providers(SimpleNamespace(db=service.db))
    stamp = pd.Timestamp('2025-12-31')
    ticker = SimpleNamespace(income_stmt=pd.DataFrame({stamp:{'Total Revenue':100}}),
        balance_sheet=pd.DataFrame(),cashflow=pd.DataFrame())
    first = provider.yahoo_facts('ABC',ticker,{'financialCurrency':'EUR'},now().date())
    ticker.income_stmt.loc['Total Revenue',stamp] = 200
    assert provider.yahoo_facts('ABC',ticker,{'financialCurrency':'EUR'},now().date())==first
    service.db.execute("UPDATE source_response SET retrieved_at=now()-interval '7 hours'")
    updated = provider.yahoo_facts('ABC',ticker,{'financialCurrency':'EUR'},now().date())
    assert updated[0].value==200 and first[0].value==100


def test_existing_research_id_remains_immutable_after_model_upgrade(services):
    _,service = services
    s = sample(uuid4()) | dict(version='research-2.5')
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                       (s['id'],s['symbol'],now(),Jsonb(s)))
    assert canonical(service.research.analyze(s['id'],s['symbol'],ModelInputs()))==canonical(s)


def test_shadow_heavy_tail_branch_uses_company_history_and_finite_draws():
    annual = years()
    previous = deepcopy(annual[-1])
    previous['period_end'] = '2020-09-30'
    previous['values'] = {key:value*.8 for key,value in previous['values'].items()}
    annual.append(previous)
    s = sample(uuid4()) | dict(annual=annual,reporting_currency='EUR')
    s['valuation'] = value_equity(annual,40,40,ModelInputs())
    shadow = shadow_research(s)
    assert shadow['historical_change_observations']==6
    assert 0<shadow['empirical_weight']<1
    assert shadow['uncertainty']['draws']==10000 and shadow['uncertainty']['accepted']>9000
    assert np.isfinite([shadow['uncertainty'][p] for p in ['p10','p50','p90']]).all()


def test_no_recent_row_limit_can_hide_a_mature_frozen_cohort(services):
    _,service = services
    s = frozen(version='research-previous')
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                       (s['id'],s['symbol'],datetime.fromisoformat(s['as_of']),Jsonb(s)))
    service.db.execute("""INSERT INTO analysis SELECT md5('legacy'||g)::uuid,'LEGACY'||g,now(),
        jsonb_build_object('version','research-legacy'),'fixture',now() FROM generate_series(1,5001) g""")
    report = evaluate_archive(service.db)
    assert report['archive_coverage']['snapshots_examined']==5002
    assert report['archive_coverage']['eligible_frozen_signals']==1
    assert report['cohorts'][0]['model_version']=='research-previous'


def test_discovery_security_name_survives_company_profile_updates(services):
    from finding_alphas.db import upsert_instruments
    _,service = services
    stamp = now()
    initial = dict(symbol='ABC',name='Example',security_name='Example Preferred Stock Series A',
                   source_url='fixture-directory',observed_at=stamp)
    with service.db.transaction() as conn:
        upsert_instruments(conn,[initial])
        upsert_instruments(conn,[dict(symbol='ABC',name='Example Inc',source_url='fixture-profile',
                                     observed_at=stamp+timedelta(seconds=1))])
    row = service.db.one("SELECT * FROM instrument WHERE symbol='ABC'")
    assert not security_identity('ABC',{'quoteType':'EQUITY','longName':'Example Inc'},row)['common_equity_model_allowed']


def test_daily_outcome_jobs_include_old_versions_and_the_benchmark(services):
    _,service = services
    s = frozen(version='research-previous',stamp=now()-timedelta(days=20))
    service.db.execute("INSERT INTO analysis VALUES(%s,%s,%s,%s,'fixture',now())",
                       (s['id'],s['symbol'],datetime.fromisoformat(s['as_of']),Jsonb(s)))
    service.scheduler.tick()
    jobs = service.db.all("SELECT payload FROM job WHERE kind='outcome'")
    assert {r['payload']['symbol'] for r in jobs}=={'ABC','ACWI'}


def test_real_pipeline_never_publishes_an_issuer_model_as_a_preferred_price(services):
    from finding_alphas.market_data.models import Quote,Observation
    _,service = services
    stamp = now()
    values = dict(revenue=500,assets=2000,liabilities=1000,equity=1000,common_equity=1000,
                  net_income=150,dividends=45)
    class Market:
        def quote(self,symbol):
            return Quote(symbol,Decimal('5'),'EUR',stamp,'fixture','fixture','regularMarketPrice',stamp)
        def history(self,*args,**kwargs):
            return [],{}
        def yahoo_profile(self,symbol):
            return object(),dict(symbol=symbol,quoteType='EQUITY',longName='The Allstate Corporation',
                sector='Financial Services',industry='Insurance - Property & Casualty',sharesOutstanding=100,financialCurrency='EUR')
        def resolve_cik(self,*args):
            return None
        def yahoo_facts(self,*args):
            return [Observation(k,v,'EUR',date(2025,12,31),None,None,'fixture',None,'yahoo',k) for k,v in values.items()]
        def fx(self,currency,day):
            return Decimal(1),day,'EUR'
    service.research.providers = Market()
    s = service.research.analyze(uuid4(),'ALL-PH',ModelInputs())
    assert s['valuation']['status']=='INCOMPLETE' and s['valuation'].get('price') is None
    assert s['research_scope']['asset_type']=='NON_COMMON'
    assert not s['selection_evidence']['eligible'] and s['information_audit']['blocking']
    assert service.db.one('SELECT count(*) n FROM paper_event')['n']==0
