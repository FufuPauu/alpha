"""Vintage-aware macro evidence and explicit causal transmission hypotheses."""
from datetime import date,datetime,time,timedelta,timezone
from math import isfinite
import csv
from io import StringIO
from finding_alphas.db import now
from .alphas import digest
from .factor_sources import macro_vintage


SERIES={"CPIAUCSL":"US_INFLATION","UNRATE":"US_UNEMPLOYMENT","DGS10":"US_NOMINAL_DURATION",
    "T10Y2Y":"US_YIELD_CURVE","BAMLH0A0HYM2":"US_CREDIT_SPREAD",
    "ECBDFR":"EURO_AREA_POLICY_RATE","JPNRGDPEXP":"JAPAN_REAL_GDP"}
KEY = "macro_brain:current"
INDICATORS = {
    "GLOBAL": {
        "DCOILBRENTEU": ("Brent", "USD/barril", 14),
        "DTWEXBGS": ("Dólar frente a una cesta amplia", "índice", 14),
        "GEPUCURRENT": ("Incertidumbre de política económica mundial", "índice", 150),
    },
    "US": {
        "CPIAUCSL": ("Inflación de EE. UU.", "% interanual", 90),
        "UNRATE": ("Desempleo de EE. UU.", "%", 90),
        "DGS10": ("Rendimiento del Tesoro de EE. UU. a diez años", "%", 14),
        "BAMLH0A0HYM2": ("Diferencial de crédito de alto rendimiento de EE. UU.", "p.p.", 14),
    },
    "EURO_AREA": {
        "CP0000EZCCM086NEST": ("Inflación de la zona euro", "% interanual", 90),
        "ECBDFR": ("Tipo de depósito del BCE", "%", 14),
    },
    "ES": {"CP0000ESM086NEST": ("Inflación de España", "% interanual", 90)},
    "DE": {"CP0000DEM086NEST": ("Inflación de Alemania", "% interanual", 90)},
    "FR": {"CP0000FRM086NEST": ("Inflación de Francia", "% interanual", 90)},
    "GB": {"UKEPUINDXM": ("Incertidumbre de política económica del Reino Unido", "índice", 90)},
    "JP": {"JPNRGDPEXP": ("PIB real de Japón", "% interanual", 180)},
    "CN": {"CHNMAINLANDEPU": ("Incertidumbre de política económica de China continental", "índice", 90)},
}
EURO_MARKETS = frozenset("AT BE BG CY DE EE ES FI FR GR HR IE IT LT LU LV MT NL PT SI SK".split())
PRICE_INDICES = {"CPIAUCSL","CP0000ESM086NEST","CP0000DEM086NEST","CP0000FRM086NEST","CP0000EZCCM086NEST"}
CHANNELS={
    "INFLATION_PERSISTENCE":["pricing power","input costs","working capital","discount rate"],
    "CREDIT_REFINANCING":["interest coverage","maturity concentration","equity dilution","default recovery"],
    "DEMAND_RECESSION":["volume","operating leverage","receivables","inventory impairment"],
    "DURATION_REPRICING":["terminal value dependence","cost of capital","long-term reinvestment"],
    "FRAGMENTATION":["tariffs","supplier concentration","currency mismatch","market access"],
}


def macro_evidence(http, *, as_of):
    # Date-only release data is used no earlier than the following UTC day.
    vintage=as_of.date()-timedelta(days=1)
    available=datetime.combine(vintage+timedelta(days=1),time.min,tzinfo=timezone.utc)
    inputs={};measures={};missing=[];histories={}
    source_series = dict.fromkeys([*SERIES, *(series for group in INDICATORS.values() for series in group)])
    for series in source_series:
        try:packet=macro_vintage(http,series,vintage=vintage)
        except Exception as exc:
            packet=dict(status="SOURCE_UNAVAILABLE",reason=type(exc).__name__)
        if packet.get("status")=="FRED_API_KEY_NOT_CONFIGURED" and as_of.date()==now().date():
            try:
                url="https://fred.stlouisfed.org/graph/fredgraph.csv"
                raw=http.get("fred_public",url,params=dict(id=series),ttl=21600,max_bytes=2_000_000)
                data={}
                for row in csv.DictReader(StringIO(raw.body.decode("utf-8-sig"))):
                    try:
                        d=date.fromisoformat(row.get("observation_date") or row["DATE"]);v=float(row[series])
                    except (ValueError,KeyError):continue
                    if d<=vintage and isfinite(v):data[d]=v
                packet=dict(status="CURRENT_OBSERVED_DOWNLOAD",rows=data,source=url+"?id="+series,
                    retrieved_at=raw.retrieved_at.isoformat(),historical_vintage_verified=False)
                available=max(available,raw.retrieved_at)
            except Exception as exc:packet=dict(status="SOURCE_UNAVAILABLE",reason=type(exc).__name__)
        rows=sorted((d,v) for d,v in packet.pop("rows",{}).items() if d<=vintage and isfinite(v))
        inputs[series]=packet|dict(last_observation=str(rows[-1][0]) if rows else None,
            last_value=rows[-1][1] if rows else None,observation_sha256=digest({str(d):v for d,v in rows}))
        histories[series]=rows
        if series not in SERIES:
            continue
        if not rows:missing.append(series);continue
        measures[SERIES[series]]=rows[-1][1]
        if series=="CPIAUCSL":
            old=next((v for d,v in reversed(rows) if (rows[-1][0]-d).days>=350),None)
            if old and old>0:measures["US_INFLATION_YOY"]=rows[-1][1]/old-1
        if series=="UNRATE":
            old=next((v for d,v in reversed(rows) if (rows[-1][0]-d).days>=150),None)
            if old is not None:measures["US_UNEMPLOYMENT_CHANGE_6M"]=rows[-1][1]-old
        if series=="JPNRGDPEXP":
            old=next((v for d,v in reversed(rows) if (rows[-1][0]-d).days>=350),None)
            if old and old>0:measures["JAPAN_REAL_GDP_YOY"]=rows[-1][1]/old-1
    pressure=[]
    for key,baseline,scale in [("US_INFLATION_YOY",.02,.06),("US_CREDIT_SPREAD",3,7),
        ("US_UNEMPLOYMENT_CHANGE_6M",0,2),("US_NOMINAL_DURATION",2,6)]:
        if key in measures:pressure.append(max(0,min(1,(measures[key]-baseline)/scale)))
    indicators = {area:[_indicator(series,spec,histories[series],inputs[series],vintage)
                        for series,spec in definitions.items()] for area,definitions in INDICATORS.items()}
    return dict(version="dated-macro-transmission-2",status="PARTIAL" if missing else "AVAILABLE",
        available_at=available.isoformat(),vintage=str(vintage),point_in_time_verified=not missing,
        risk_pressure=sum(pressure)/len(pressure) if pressure else None,measures=measures,inputs=inputs,missing=missing,
        historical_vintage_verified=not missing and all(inputs[series].get("status")=="AVAILABLE" for series in SERIES),
        indicators=indicators,scope="GLOBAL_REFERENCE_AND_SELECTED_MARKETS",transmission_hypotheses=CHANNELS,
        pending=["Wider country-specific vintage macro","geopolitical document review","issuer revenue/cost geography"],
        interpretation="Observaciones fechadas con cobertura parcial. Los canales de transmisión son hipótesis contrastables.")


def _indicator(series, spec, rows, source, vintage):
    label, unit, max_age = spec
    value = None
    observed = rows[-1][0] if rows else None
    status = source["status"]
    if observed is not None:
        if (vintage-observed).days>max_age:
            status = "STALE"
        elif unit=="% interanual":
            prior = next((v for d,v in reversed(rows) if (d.year,d.month)==(observed.year-1,observed.month)),None)
            if prior is not None and prior>0:
                value = 100*(rows[-1][1]/prior-1)
            status = "AVAILABLE" if value is not None else "MISSING_YEAR_AGO"
        else:
            status, value = "AVAILABLE", rows[-1][1]
    return dict(series=series,label=label,unit=unit,value=value,status=status,
                observed_on=observed.isoformat() if observed else None,
                source=f"https://fred.stlouisfed.org/series/{series}",
                historical_vintage_verified=source["status"]=="AVAILABLE")


def company_macro(snapshot, *, as_of):
    macro = snapshot.get("macro_context") or {}
    try:
        received = datetime.fromisoformat(macro["available_at"])
        if received.tzinfo is None or not timedelta(0)<=as_of-received<=timedelta(days=3):
            return None
    except (KeyError,TypeError,ValueError):
        return None
    indicators = macro.get("indicators")
    if not indicators:
        return None
    market = snapshot.get("country") if snapshot.get("country_basis")=="LISTING_MARKET" else None
    local = list(indicators.get(market,[]))
    if market in EURO_MARKETS:
        local.extend(indicators.get("EURO_AREA",[]))
    return dict(available_at=macro["available_at"],market_country=market,exchange=snapshot.get("exchange"),
                issuer_country=(snapshot.get("company") or {}).get("country"),
                global_indicators=indicators.get("GLOBAL",[]),market_indicators=local)
