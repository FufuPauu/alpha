"""Independent paginated listing discovery when the Hub transport is unavailable."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,date
import math
import yfinance as yf
from data.free_sources import PublicDataClient


def discover_yahoo(policy,pages):
    from data.company_discovery import COUNTRIES
    from financial_core.company_screening import prescreen
    supported=set(yf.EquityQuery('eq',['region','us']).valid_values['region'])
    groups=[(region,c) for region,cs in COUNTRIES.items() for c in cs if not policy.countries or c in policy.countries]
    def fetch(group):
        region,country=group;rows=[];total=None;failure=None;complete=False
        if country.lower() not in supported:return rows,dict(region=region,countries=[country],complete=False,reason='YAHOO_REGION_UNSUPPORTED',fetched_rows=0)
        seen=set();base=yf.EquityQuery('eq',['region',country.lower()]);queries=[base];segments=[]
        while queries:
            query=queries.pop(0);segment_complete=False;partition=False
            for page in range(pages if pages else 200):
                try:
                    payload=yf.screen(query,offset=page*250,size=250,sortField='intradaymarketcap',sortAsc=False)
                    matched=payload.get('total');quotes=payload.get('quotes',[])
                    if query is base:total=matched
                    if not pages and query is base and page==0 and matched and matched>10000:
                        # Disjoint provider-cap intervals avoid the offset=10000 ceiling.
                        # They partition source values; EUR filtering still uses dated FX below.
                        boundaries=[0,1e3,1e4,1e5,1e6,1e7,1e8,1e9,1e10,1e11,1e20]
                        queries.extend(yf.EquityQuery('and',[base,yf.EquityQuery('gte' if low==0 else 'gt',['intradaymarketcap',low]),yf.EquityQuery('lte',['intradaymarketcap',high])]) for low,high in zip(boundaries,boundaries[1:]))
                        partition=True;break
                    identities={r.get('symbol') for r in quotes}
                    if not identities or identities<=seen:
                        segment_complete=not quotes and (matched is None or page*250>=matched);break
                    rows.extend(dict(r,_region=region,_country=country) for r in quotes if r.get('symbol') not in seen)
                    seen|=identities
                    if matched is not None and (page+1)*250>=matched:segment_complete=True;break
                except Exception as exc:failure=type(exc).__name__;break
            if not partition:segments.append(segment_complete)
        complete=bool(segments) and all(segments) and (total is None or len(rows)>=total)
        if not complete and not failure:failure='Provider pagination limit, repeated page, or listings without partitionable market cap'
        return rows,dict(region=region,countries=[country],complete=complete,total_reported=total,fetched_rows=len(rows),
            next_cursor_available=not complete,reason=failure,source='Yahoo Finance EquityQuery',country_basis='Listing market, not verified issuer domicile')
    with ThreadPoolExecutor(max_workers=3) as pool:batches=list(pool.map(fetch,groups))
    quotes=[r for rows,_ in batches for r in rows];rates={'EUR':1.};fx_sources={};items=[];seen=set()
    for currency in {r.get('currency') for r in quotes}-{'EUR',None}:
        code='GBP' if currency=='GBp' else currency
        try:
            fx=PublicDataClient().fx_eur(code)
            age=(datetime.now(timezone.utc).date()-date.fromisoformat(fx['date'])).days
            if not 0<=age<=14 or not math.isfinite(fx['currency_per_eur']) or fx['currency_per_eur']<=0:continue
            rates[code]=fx['currency_per_eur']
            rates[currency]=fx['currency_per_eur']*(100 if currency=='GBp' else 1);fx_sources[currency]=fx
        except Exception:continue
    for q in quotes:
        ticker=q.get('symbol');currency=q.get('currency');cap=q.get('marketCap');stamp=q.get('regularMarketTime')
        if not ticker or ticker in seen or q.get('quoteType')!='EQUITY':continue
        seen.add(ticker)
        cap_eur=cap/rates[currency] if isinstance(cap,(int,float)) and math.isfinite(cap) and currency in rates else None
        if currency=='GBp' and cap_eur is not None:
            shares,price=q.get('sharesOutstanding'),q.get('regularMarketPrice')
            if isinstance(shares,(int,float)) and shares>0 and isinstance(price,(int,float)) and price>0:
                ratio=cap/(shares*price)
                if abs(ratio/.01-1)<.10:cap_eur=cap/rates['GBP']
                elif abs(ratio-1)>=.10:cap_eur=None
            else:cap_eur=None  # unknown market-cap unit is not silently inferred from pence quotes
        items.append(dict(ticker=ticker,name=q.get('longName') or q.get('shortName') or ticker,region=q['_region'],country=q['_country'],
            country_basis='LISTING_MARKET_NOT_VERIFIED_DOMICILE',exchange=q.get('exchange'),secondary_listing=q.get('exchange') in {'PNK','OQB','OQX'} or ticker.endswith(('.F','.BE','.DU','.HA','.HM','.MU','.SG','.IL','.XC','.XD')),currency=currency,sector=q.get('sector'),industry=q.get('industry'),
            market_cap_eur=cap_eur,capitalization_group='LARGE' if cap_eur and cap_eur>=10e9 else 'SMALL_MID' if cap_eur and cap_eur>=50e6 else 'MICRO',
            provider_ratios=dict(pe=q.get('trailingPE'),pb=q.get('priceToBook'),roe=q.get('returnOnEquity'),revenueGrowth=q.get('revenueGrowth'),netMargin=q.get('profitMargins')),
            defer_missing_prefilter=True,source='Yahoo Finance EquityQuery',as_of=datetime.fromtimestamp(stamp,timezone.utc).isoformat() if stamp else None))
    screened=prescreen(items,policy.model_dump());items=screened.pop('items')
    coverage=[c for _,c in batches]
    return dict(items=items,prescreen=screened,coverage=coverage,sources=[dict(source='Yahoo Finance EquityQuery',status='OK' if items else 'UNAVAILABLE')],
        fx_sources=fx_sources,rejected={},region_counts={r:sum(i['region']==r for i in items) for r in COUNTRIES},
        universe_definition='Independent Yahoo listing-market universe, not verified issuer domicile. All requested pages fetched per supported country; completeness and source limits reported per country.',
        qualification='Missing prefilter facts are pending annual research, never passed. Listing duplicates/ADRs are possible; no claim of exhaustive worldwide exchange coverage.')
