"""Observed dated ECB conversion for historical EUR portfolio analytics."""
from io import StringIO
import math
import pandas as pd
import requests


def convert_to_eur(histories,currencies):
    converted={};sources={}
    for ticker,rows in histories.items():
        currency=currencies.get(ticker)
        scale=.01 if currency=='GBp' else 1.
        code='GBP' if currency=='GBp' else currency
        if code=='EUR':converted[ticker]=rows;continue
        if not code or len(code)!=3 or not code.isalpha():raise ValueError(ticker+': moneda sin identificar')
        if not rows:raise ValueError(ticker+': sin historico')
        if code not in sources:
            start=min(str(r['date'])[:10] for h in histories.values() for r in h)
            url=f'https://data-api.ecb.europa.eu/service/data/EXR/D.{code}.EUR.SP00.A'
            response=requests.get(url,params=dict(startPeriod=start,format='csvdata'),timeout=(4,18));response.raise_for_status()
            frame=pd.read_csv(StringIO(response.text),dtype=str)
            if not {'TIME_PERIOD','OBS_VALUE'}<=set(frame.columns):raise ValueError('ECB FX schema changed')
            values={}
            for _,r in frame.iterrows():
                try:
                    day=pd.Timestamp(r['TIME_PERIOD']).date().isoformat();v=float(r['OBS_VALUE'])
                    if not math.isfinite(v) or v<=0:continue
                    if day in values and values[day]!=v:raise ValueError('Conflicting ECB FX observations')
                    values[day]=v
                except (TypeError,ValueError) as exc:
                    if str(exc)=='Conflicting ECB FX observations':raise
            if not values:raise ValueError('ECB FX unavailable: '+code)
            sources[code]=dict(source=url,currency_per_eur=values)
        rates=sources[code]['currency_per_eur']
        converted[ticker]=[dict(r,close=float(r['close'])*scale/rates[str(r['date'])[:10]]) for r in rows if str(r['date'])[:10] in rates]
    return converted,{t:'EUR' for t in histories},dict(base_currency='EUR',method='Local close / same-date observed ECB units per EUR; no forward-fill',
        sources={c:dict(source=v['source'],observations=len(v['currency_per_eur'])) for c,v in sources.items()},
        limitation='ECB reference and equity closes are not simultaneous; not intraday executable FX')
