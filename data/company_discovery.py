"""Regional candidate discovery, distinct from valuation and final portfolio weights."""
from datetime import datetime,timezone,date
import math
import re
from data.hub_api import HubMarketClient,YAHOO_SUFFIX
from financial_core.company_screening import prescreen,ScreeningFilters

COUNTRIES={
 'EUROPE':('AT','BE','CH','CZ','DE','DK','ES','FI','FR','GB','GR','IE','IT','NL','NO','PL','PT','SE','LU','BG','RO','EE','LT','LV','SK','SI','HR','CY','MT','IS','GG','JE','IM'),
 'USA':('US',),
 'EMERGING':('BR','CL','CN','CO','CZ','EG','GR','HU','ID','IN','KR','KW','MX','MY','PE','PH','PL','QA','SA','TH','TR','TW','AE','ZA')}
# Avoid classifying Poland/Czechia/Greece twice: Europe is geography here, and
# emerging bucket is the declared disjoint research policy, not an MSCI replica.
COUNTRIES['EMERGING']=tuple(c for c in COUNTRIES['EMERGING'] if c not in COUNTRIES['EUROPE'])
TARGET={'EUROPE':.6,'USA':.3,'EMERGING':.1}

def discover(*,pages=2,refresh=False,client=None,filters=None):
    seen=set();issuer_names=set();items=[];sources=[];coverage=[];rejected={}
    # Push capitalization limits to the source BEFORE bounded cursor pagination.
    # Otherwise a search for <100m would inspect only the largest small caps.
    policy=ScreeningFilters.model_validate(filters or {})
    if refresh and client is None:
        from data.discovery_cursor import restart_traversal
        restart_traversal()
    bands=[]
    for band,low,high in [('LARGE',10e9,None),('MID',2e9,10e9),('SMALL',1.,2e9)]:
        low=max(low,policy.min_cap_eur)
        high=min(high,policy.max_cap_eur) if high is not None and policy.max_cap_eur is not None else policy.max_cap_eur if high is None else high
        if high is None or high>low:bands.append((band,(low,high)))
    country_groups={r:tuple(c for c in countries if not policy.countries or c in policy.countries) for r,countries in COUNTRIES.items()}
    requests=[(region,countries,band,cap_range) for region,countries in country_groups.items() if countries for band,cap_range in bands]
    cycle=0
    if client is None:
        from pathlib import Path
        import json
        state=Path('.cache/discovery_rotation.json')
        try:cycle=int(json.loads(state.read_text()).get('cycle',0))
        except (OSError,ValueError,TypeError):pass
        if refresh:cycle=0
        state.parent.mkdir(parents=True,exist_ok=True)
        state.write_text(json.dumps({'cycle':cycle+1}))
        # Supplement broad cap-ranked pages with rotating country cohorts.
        requests += [(region,countries[cycle%3::3],band,cap_range) for region,countries in country_groups.items()
                     if len(countries)>3 for band,cap_range in bands]
    def fetch(request):
        region,countries,band,cap_range=request
        direction='asc' if client is None and cycle%2 else 'desc'
        try:
            if client is not None:return client.screener(countries,pages=pages,direction=direction,refresh=refresh,cap_range=cap_range)
            from data.discovery_cursor import read_cursor,save_cursor
            scope=dict(countries=sorted(countries),cap_range=cap_range,direction=direction,version=1)
            batch=HubMarketClient().screener(countries,pages=pages,direction=direction,refresh=refresh,cap_range=cap_range,start_cursor=read_cursor(scope,reset=refresh))
            save_cursor(scope,batch)
            return batch
        except Exception as exc:
            return dict(rows=[],sources=[dict(status='UNAVAILABLE',reason=type(exc).__name__,region=region,band=band)],complete=False,total_reported=None,next_cursor_available=False)
    if client is None:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3,thread_name_prefix='universe') as pool:batches=list(pool.map(fetch,requests))
    else:batches=list(map(fetch,requests))
    def reject(reason):rejected[reason]=rejected.get(reason,0)+1
    for (region,countries,band,cap_range),batch in zip(requests,batches):
        sources.extend(batch['sources']);coverage.append(dict(region=region,band=band,countries=list(countries),rotation=cycle,resumed=batch.get('resumed',False),direction='asc' if client is None and cycle%2 else 'desc',cap_range_eur=cap_range,**{k:batch[k] for k in ('complete','total_reported','next_cursor_available')},fetched_rows=len(batch['rows'])))
        for row in batch['rows']:
            if row.get('isPrimary') is not True:reject('not_primary');continue
            if row.get('country') not in countries:reject('issuer_country_mismatch');continue
            identifier=str(row.get('instrumentId') or row.get('isin') or '')
            if not identifier:reject('missing_identity');continue
            if identifier in seen:reject('duplicate_company');continue
            base_name=re.sub(r'\b(?:class|clase)\s+[a-z0-9]+\b.*$','',str(row.get('name') or ''),flags=re.I).strip().lower()
            issuer_hint=(row.get('country'),base_name)
            if base_name and issuer_hint in issuer_names:reject('potential_share_class_duplicate');continue
            mic=row.get('mic');symbol=row.get('symbol')
            if not isinstance(symbol,str) or not symbol:reject('missing_symbol');continue
            if mic in {'XNAS','XNYS','XASE','ARCX'}:ticker=symbol.replace('.','-')
            elif mic in YAHOO_SUFFIX:ticker=(symbol.zfill(4) if mic=='XHKG' and symbol.isdigit() else symbol)+'.'+YAHOO_SUFFIX[mic]
            else:reject('unsupported_listing_mapping');continue
            try:
                age=(datetime.now(timezone.utc).date()-date.fromisoformat(str(row.get('asOf'))[:10])).days
                if not 0<=age<=7:raise ValueError('Stale quote')
            except ValueError:reject('missing_or_stale_date');continue
            cap=row.get('marketCapEur');cap=cap if isinstance(cap,(float,int)) and not isinstance(cap,bool) and math.isfinite(cap) and cap>0 else None
            f=row.get('fundamentals') or {}
            seen.add(identifier)
            if base_name:issuer_names.add(issuer_hint)
            items.append(dict(ticker=ticker,name=row.get('name'),instrument_id=row.get('instrumentId'),listing_id=row.get('listingId'),isin=row.get('isin'),region=region,country=row.get('country'),mic=mic,currency=row.get('currency'),sector=row.get('sector'),industry=row.get('industry'),market_cap_eur=cap,capitalization_group='LARGE' if cap and cap>=10e9 else 'SMALL_MID' if cap and cap>=50e6 else 'MICRO' if cap else 'UNKNOWN',
                quality_status='REQUIRES_ANNUAL_ANALYSIS',as_of=row.get('asOf'),source='https://financial-hub.es/api/market/screeners/equities',provider_ratios=f))
    if client is None and (not items or pages==0):
        from data.yahoo_universe import discover_yahoo
        fallback=discover_yahoo(policy,pages)
        fallback['sources']=sources+fallback['sources']
        if items:
            tickers={r['ticker'] for r in items}
            combined=items+[r for r in fallback['items'] if r['ticker'] not in tickers]
            screened=prescreen(combined,filters);fallback['items']=screened.pop('items');fallback['prescreen']=screened
            fallback['coverage']=coverage+fallback['coverage']
            fallback['region_counts']={r:sum(i['region']==r for i in fallback['items']) for r in TARGET}
            fallback['primary_source_failure']='Full traversal combines independent Hub and Yahoo listings; coverage and market/domicile definitions remain explicit'
        else:fallback['primary_source_failure']='Financial Hub returned no usable listings; independent Yahoo listing-market discovery used'
        fallback.update(region_targets=TARGET,style_targets={'VALUE':.6,'LARGE':.2,'SMALL_MID':.2})
        return fallback
    screened=prescreen(items,filters);items=screened.pop('items')
    return dict(items=items,prescreen=screened,sources=sources,coverage=coverage,rejected=rejected,region_targets=TARGET,style_targets={'VALUE':.6,'LARGE':.2,'SMALL_MID':.2},region_counts={r:sum(i['region']==r for i in items) for r in TARGET},
        universe_definition='Domicilio del emisor según Financial Hub, no bolsa ni exposición de ingresos. Grupos excluyentes de investigación; emergentes no reproduce un índice oficial. Exploración de grandes, medianas y pequeñas con cursores; cobertura y truncamiento declarados.',
        qualification='Prefiltro observable, no selección de alta calidad ni recomendación. VALUE requiere valoración y evidencia posterior; no se infiere de PER, dividendo o caída de precio.')

def balanced_sample(items,count=10):
    if not 1<=count<=30:raise ValueError('Deep sample 1..30')
    raw={k:count*v for k,v in TARGET.items()};quota={k:int(v) for k,v in raw.items()}
    for key in sorted(raw,key=lambda k:raw[k]-quota[k],reverse=True)[:count-sum(quota.values())]:quota[key]+=1
    selected=[];shortfall={};small_target=int(count*.2+.5);small_remaining=small_target
    for region,number in quota.items():
        group=[r for r in items if r['region']==region]
        reserve=min(number,1 if small_remaining else 0)
        small=[r for r in group if r.get('capitalization_group')=='SMALL_MID'][:reserve]
        large=[r for r in group if r not in small and r.get('capitalization_group') in {'LARGE','SMALL_MID'}][:number-reserve]
        selected.extend(small+large);small_remaining-=len(small)
        shortfall[region]=max(0,number-len(small+large))
    return dict(items=selected,quotas=quota,shortfall=shortfall,small_mid_target=small_target,small_mid_shortfall=small_remaining,definition='Cuotas de investigación por número de emisores, no pesos de inversión. Se reserva 20% a small/mid cuando hay candidatos; value se comprueba después de valorar. No se sustituyen regiones ausentes ni se fuerza invertir.')
