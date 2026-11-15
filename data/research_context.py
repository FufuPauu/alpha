"""Dated business, sector-proxy and official macro context; never model inputs.

Current revised macro data is descriptive context, not a point-in-time backtest.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import numpy as np
import pandas as pd
import requests

SECTORS={"technology":"XLK","financial services":"XLF","financials":"XLF","consumer cyclical":"XLY",
 "consumer defensive":"XLP","healthcare":"XLV","industrials":"XLI","energy":"XLE","utilities":"XLU",
 "real estate":"XLRE","communication services":"XLC","basic materials":"XLB"}
FRED={"policy_rate":("FEDFUNDS","Tipo efectivo de fondos federales","%"),"unemployment":("UNRATE","Desempleo EEUU","%"),
      "cpi":("CPIAUCSL","IPC EEUU ajustado","índice"),"yield_slope":("T10Y2Y","Pendiente Treasury 10Y−2Y","puntos porcentuales")}


def _cached(key,loader,ttl=21600):
    folder=Path(".cache/research_context");path=folder/(sha256(key.encode()).hexdigest()+".json")
    now=datetime.now(timezone.utc)
    try:
        value=json.loads(path.read_text(encoding="utf-8"))
        lifetime=ttl if value.get("status")!="UNAVAILABLE" else min(ttl,300)
        if 0<=(now-datetime.fromisoformat(value["retrieved_at"])).total_seconds()<lifetime:return value
    except (OSError,ValueError,KeyError):pass
    value=loader();value["retrieved_at"]=now.isoformat();folder.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(mode="w",encoding="utf-8",dir=folder,delete=False,suffix=".tmp") as f:
        json.dump(value,f,allow_nan=False,ensure_ascii=False);temp=Path(f.name)
    temp.replace(path);return value


def _series(key,currency):
    if currency=="EUR":
        spec={"policy_rate":("FM","D.U2.EUR.4F.KR.DFR.LEV","Facilidad de depósito BCE","%"),
              "inflation_yoy":("ICP","M.U2.N.000000.4.ANR","Inflación HICP eurozona interanual","%")}
        dataset,code,name,unit=spec[key]
        url=f"https://data-api.ecb.europa.eu/service/data/{dataset}/{code}?lastNObservations=36&format=csvdata"
        date_col,value_col="TIME_PERIOD","OBS_VALUE"
    else:
        code,name,unit=FRED[key];url=f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={code}&cosd=2023-01-01"
        date_col,value_col="observation_date",code
    def load():
        try:
            response=requests.get(url,timeout=(3,8));response.raise_for_status()
            frame=pd.read_csv(StringIO(response.text))
            if date_col not in frame and "DATE" in frame:frame=frame.rename(columns={"DATE":date_col})
            values=pd.to_numeric(frame[value_col],errors="coerce");dates=pd.to_datetime(frame[date_col],errors="coerce",utc=True)
            valid=frame.assign(value=values,date=dates).dropna(subset=["value","date"]).sort_values("date")
            valid=valid[valid.date<=pd.Timestamp.now(tz="UTC")]
            if valid.empty:raise ValueError("Sin observaciones fechadas")
            points=[dict(date=d.date().isoformat(),value=float(v)) for d,v in zip(valid.date,valid.value)]
            result=dict(status="OK",name=name,unit=unit,source=url,date=points[-1]["date"],value=points[-1]["value"],history=points[-36:])
            if key=="cpi" and len(points)>=2:
                # Match the same calendar month a year earlier, never simply 12 arbitrary rows.
                final=valid.iloc[-1];prior=valid[(valid.date.dt.year==final.date.year-1)&(valid.date.dt.month==final.date.month)]
                if len(prior):result["inflation_yoy_pct"]=(float(final.value)/float(prior.iloc[-1].value)-1)*100
            return result
        except (requests.RequestException,ValueError,KeyError) as exc:return dict(status="UNAVAILABLE",name=name,unit=unit,source=url,reason=type(exc).__name__)
    return _cached(url,load)


def sector_context(data):
    sector=(data.get("company_profile",{}).get("sector") or data.get("fundamentals",{}).get("sector") or "").lower()
    symbol=SECTORS.get(sector)
    if not symbol:return dict(status="UNAVAILABLE",reason="No hay un sector identificado para seleccionar una referencia")
    def load():
        try:
            import yfinance as yf
            from data.fetcher import _YAHOO_LOCK
            with _YAHOO_LOCK:frame=yf.Ticker(symbol).history(period="2y",auto_adjust=True,timeout=10)
            frame=frame.dropna(subset=["Close"])
            if len(frame)<127:raise ValueError("Historial sectorial insuficiente")
            p=frame.Close.to_numpy(float)
            return dict(status="OK",ticker=symbol,sector=sector,source="https://finance.yahoo.com/quote/"+symbol,
                date=str(frame.index[-1])[:10],return_6m=float(p[-1]/p[-127]-1),return_1y=float(p[-1]/p[-253]-1) if len(p)>252 else None,
                annualized_volatility=float(np.std(np.diff(np.log(p[-253:])),ddof=1)*np.sqrt(252)),
                history=[dict(date=str(d)[:10],close=float(v)) for d,v in zip(frame.index,frame.Close)],
                scope="ETF sectorial estadounidense en USD, no universo de competidores ni múltiplo comparable. No se mezcla con la valoración de otra divisa.")
        except Exception as exc:return dict(status="UNAVAILABLE",ticker=symbol,reason=type(exc).__name__)
    return _cached("sector:"+symbol,load)


def build_research_context(data):
    currency=data.get("currency");keys=["policy_rate","inflation_yoy"] if currency=="EUR" else list(FRED)
    with ThreadPoolExecutor(max_workers=4) as pool:
        macro=list(pool.map(lambda key:_series(key,"EUR" if currency=="EUR" else "USD"),keys))
    country=str(data.get('issuer_country_code') or data.get('company_profile',{}).get('country') or '').strip()
    euro={'AT','BE','BG','HR','CY','EE','FI','FR','DE','GR','IE','IT','LV','LT','LU','MT','NL','PT','SK','SI','ES',
          'Austria','Belgium','Bulgaria','Croatia','Cyprus','Estonia','Finland','France','Germany','Greece','Ireland','Italy','Latvia','Lithuania','Luxembourg','Malta','Netherlands','Portugal','Slovakia','Slovenia','Spain'}
    same=(currency=='EUR' and country in euro) or (currency=='USD' and country in {'US','United States','United States of America'})
    available=any(s['status']=='OK' for s in macro)
    return dict(profile=data.get("company_profile",{}),sector=sector_context(data),
                macro=dict(region="Eurozona (referencia)" if currency=="EUR" else "EEUU (referencia)",issuer_country=country or None,
                    jurisdiction_match=same,company_macro_status='COUNTRY_REFERENCE_ONLY' if same else 'LOCAL_RESEARCH_MISSING',
                    indicators=dict(zip(keys,macro)),status=('OK' if same else 'REFERENCE_ONLY') if available else 'UNAVAILABLE',
                    methodology="La moneda no identifica el país ni la exposición de ingresos. Indicadores oficiales revisados de referencia; no son relaciones causales, forecasts ni vintage point-in-time. Sin ventas por región o sensibilidad estimada no se atribuye impacto a la empresa."))
