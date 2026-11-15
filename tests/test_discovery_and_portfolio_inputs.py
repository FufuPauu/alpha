from datetime import date
from io import BytesIO
import numpy as np
import pandas as pd
import pytest
from openpyxl import load_workbook
from data.symbol_resolution import resolve_symbols
from data.portfolio_fx import convert_to_eur
from financial_core.matrix_analytics import evaluate_matrix
from reports.quant_workbook import build_matrix_workbook


def test_symbols_do_not_pick_us_bank_over_european_pharma(monkeypatch):
    class Search:
        def __init__(self,*a,**k):self.quotes=[dict(symbol='UCB',quoteType='EQUITY',shortname='US bank'),dict(symbol='UCB.BR',quoteType='EQUITY',shortname='Belgian pharma')]
    monkeypatch.setattr('data.symbol_resolution.yf.Search',Search)
    assert resolve_symbols(['UCB'])[0]['status']=='AMBIGUOUS'
    assert resolve_symbols(['UCB.BR'])[0]['ticker']=='UCB.BR'


def test_fx_uses_historical_division_and_never_fills_missing_days(monkeypatch):
    class Response:
        text='TIME_PERIOD,OBS_VALUE\n2025-01-01,2\n2025-01-03,4\n'
        def raise_for_status(self):pass
    monkeypatch.setattr('data.portfolio_fx.requests.get',lambda *a,**k:Response())
    h={'A':[dict(date=f'2025-01-0{i}',close=100) for i in (1,2,3)]}
    converted,currencies,meta=convert_to_eur(h,{'A':'USD'})
    assert [r['close'] for r in converted['A']]==[50,25]
    assert currencies=={'A':'EUR'}
    assert 'no forward-fill' in meta['method']


def test_residual_cash_preserves_supplied_99_percent_and_excel_controls():
    rng=np.random.default_rng(17);dates=pd.bdate_range('2024-01-02',periods=200)
    h={t:[dict(date=str(d.date()),close=float(p)) for d,p in zip(dates,100*np.exp(np.cumsum(rng.normal(0,.01,len(dates)))))] for t in ('A','B')}
    result=evaluate_matrix(h,[.5,.49],currencies={'A':'EUR','B':'EUR'})
    assert result['weights']==[.5,.49]
    assert result['cash_weight']==pytest.approx(.01)
    cov=np.asarray(result['covariance']);w=np.array([.5,.49])
    assert result['portfolio']['annualized_volatility']==pytest.approx(np.sqrt(w@cov@w))
    sheet=load_workbook(BytesIO(build_matrix_workbook(result)),data_only=False)['Cartera']
    assert 'SUM($B$2:$B$3)<=1.00000001' in sheet['B9'].value
    with pytest.raises(ValueError):evaluate_matrix(h,[.6,.5])


def test_unbounded_hub_pagination_reaches_end_without_repeating_first_page():
    from data.hub_api import HubMarketClient
    client=HubMarketClient();calls=[]
    def get(path,params,**kwargs):
        cursor=params.get('cursor');calls.append(cursor)
        return dict(status='OK',data=[{'symbol':str(len(calls))}],payload={'total':3,'nextCursor':str(len(calls)) if len(calls)<3 else None})
    client.get=get
    r=client.screener(['ES'],pages=0)
    assert calls==[None,'1','2'] and r['complete'] and len(r['rows'])==3


def test_independent_universe_defers_missing_ratios_without_fabricating_passes(monkeypatch):
    from data.yahoo_universe import discover_yahoo
    from financial_core.company_screening import ScreeningFilters
    quote=dict(symbol='TEST.MC',quoteType='EQUITY',currency='EUR',marketCap=20e6,shortName='Test')
    monkeypatch.setattr('data.yahoo_universe.yf.screen',lambda *a,**k:dict(total=1,quotes=[quote]))
    result=discover_yahoo(ScreeningFilters(countries=['ES'],min_cap_eur=10e6,min_roe=.10),0)
    row=result['items'][0]
    assert result['coverage'][0]['complete']
    assert row['prescreen_eligible'] and 'MIN_ROE' in row['prefilter_pending']
    assert row['provider_ratios']['roe'] is None
    assert row['country_basis']=='LISTING_MARKET_NOT_VERIFIED_DOMICILE'


def test_pence_quote_does_not_divide_pound_market_cap_by_100_again(monkeypatch):
    from data.yahoo_universe import discover_yahoo
    from financial_core.company_screening import ScreeningFilters
    quote=dict(symbol='TEST.L',quoteType='EQUITY',currency='GBp',marketCap=10e6,sharesOutstanding=10e6,regularMarketPrice=100)
    monkeypatch.setattr('data.yahoo_universe.yf.screen',lambda *a,**k:dict(total=1,quotes=[quote]))
    monkeypatch.setattr('data.yahoo_universe.PublicDataClient.fx_eur',lambda *a,**k:dict(currency_per_eur=.8,date=date.today().isoformat()))
    result=discover_yahoo(ScreeningFilters(countries=['GB'],min_cap_eur=10e6),0)
    assert result['items'][0]['market_cap_eur']==pytest.approx(12.5e6)
    assert result['items'][0]['prescreen_eligible']


def test_full_search_partitions_oversized_queries_and_keeps_missing_coverage_visible(monkeypatch):
    from data.yahoo_universe import discover_yahoo
    from financial_core.company_screening import ScreeningFilters
    calls=[]
    def screen(query,**kwargs):
        calls.append(query)
        if len(calls)==1:return dict(total=10001,quotes=[])
        return dict(total=1,quotes=[dict(symbol='TEST'+str(len(calls)),quoteType='EQUITY',currency='EUR',marketCap=1e8)])
    monkeypatch.setattr('data.yahoo_universe.yf.screen',screen)
    result=discover_yahoo(ScreeningFilters(countries=['US']),0)
    assert len(calls)==11 and len(result['items'])==10
    assert result['coverage'][0]['complete'] is False
    assert result['coverage'][0]['total_reported']==10001
