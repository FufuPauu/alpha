'''As-of macroeconomic context and rate references from immutable Financial Hub captures.'''
from datetime import date, datetime, timedelta
import json
from math import expm1, isfinite
from pathlib import Path

from ..adapters.financial_hub_mcp import FinancialHubMCPError
from .financial_hub_pipeline import capture_tool_call, persist_capture, verify_capture

CURVES = {"USD":("US_TREASURY_PAR","par","semiannual"),
          "EUR":("EUR_AAA","zero","continuous"), "GBP":("UK_NOMINAL","zero","continuous")}
SERIES = {"USD":{29:"Tipo efectivo Fed",8:"IPC interanual",24:"Desempleo"},
          "EUR":{4:"Facilidad de depósito BCE",7:"IAPC interanual",2:"M3 interanual"}}


def requests_for(currency, day):
    if currency in CURVES:
        code,kind,_ = CURVES[currency]
        yield dict(kind="curve",curve=code,params=dict(type=kind,dates=[str(day),str(day-timedelta(days=30))]))
    for key in SERIES.get(currency,{}):
        yield dict(kind="macro_observations",seriesId=key,params=dict(limit=18,asOf=str(day)))


def collect_macro(client, directory, currency, day):
    refs = []
    for args in requests_for(currency,day):
        try:
            packet = capture_tool_call(client,"get_rates_macro",args)
            decode_one(packet,currency,day)
        except (FinancialHubMCPError,KeyError,ValueError,TypeError,ArithmeticError,IndexError,AttributeError):
            continue
        refs.append(persist_capture(directory,packet))
    return refs


def number(x):
    if type(x) not in (float,int) or not isfinite(x):
        raise ValueError("Observación no numérica")
    return x


def decode_one(packet,currency,day):
    args = packet["arguments"]
    response = packet["raw_result"]["structuredContent"]
    if (packet["tool"]!="get_rates_macro" or args not in requests_for(currency,day)
            or response["dataset"]!="get_rates_macro."+args["kind"]):
        raise ValueError("Serie macro no solicitada")
    data = response["data"]["data"]
    if args["kind"]=="curve":
        code,kind,frequency = CURVES[currency]
        if (data["code"],data["type"],data["compounding"],data["currency"])!=(code,kind,frequency,currency):
            raise ValueError("Curva incompatible")
        def points(target):
            row, = [r for r in data["snapshots"] if r["requestedDate"]==target]
            stamp = date.fromisoformat(row["date"])
            if not 0 <= (date.fromisoformat(target)-stamp).days <= 7:
                raise ValueError("Curva caducada")
            rates = {}
            for point in row["points"]:
                tenor = point["tenorMonths"]
                if tenor in (24,120):
                    rate = number(point["yieldPct"])/100
                    if tenor in rates or not -.02 < rate < .30:
                        raise ValueError("Punto de curva inválido")
                    rates[tenor] = rate
            return str(stamp),rates[120],rates.get(24)
        current,previous = args["params"]["dates"]
        stamp,long,short = points(current)
        try:
            prior,old,_ = points(previous)
        except (ValueError,KeyError,TypeError):
            prior = old = None
        return "curve",dict(code=code,date=stamp,ten_year=long,two_year=short,compounding=frequency,
            annual_rate=expm1(long) if frequency=="continuous" else (1+long/2)**2-1,
            slope_bp=(long-short)*10000 if short is not None else None,prior_date=prior,
            move_bp=(long-old)*10000 if old is not None else None)
    key = args["seriesId"]
    meta = data["series"]
    if (str(meta["seriesId"])!=str(key) or meta["region"]!=("US" if currency=="USD" else "EA")
            or meta["units"]!=("index" if key==8 else "percent") or meta["unitMultiplier"]!=0
            or data["mode"]!="asOf" or data["cut"]["asOf"]!=str(day)):
        raise ValueError("Metadatos macro incompatibles")
    rows = {}
    for row in data["observations"]:
        if row.get("inForce") is not True or row["value"] is None:
            continue
        d = date.fromisoformat(row["date"])
        if not d <= date.fromisoformat(row["vintageDate"]) <= day:
            continue
        if d in rows:
            raise ValueError("Observación duplicada")
        rows[d] = row
    dates = sorted(rows,reverse=True)
    latest = dates[0]
    if (day-latest).days > {29:10,4:120}.get(key,95):
        raise ValueError("Indicador caducado")
    def value(d):
        x = number(rows[d]["value"])
        if key==8:
            base = number(rows[d.replace(year=d.year-1)]["value"])
            if min(x,base)<=0:
                raise ValueError("Índice de precios inválido")
            return x/base-1
        return x/100
    current = value(latest)
    try:
        prior = value(dates[1])
    except (IndexError,KeyError):
        prior = None
    row = rows[latest]
    return str(key),dict(label=SERIES[currency][key],series_id=key,date=str(latest),value=current,
        vintage=row["vintageDate"],basis=row["vintageBasis"],provisional=row.get("obsStatus") in ("P","E"),
        prior_date=str(dates[1]) if prior is not None else None,
        move_bp=(current-prior)*10000 if prior is not None else None)


def context(lineage,currency):
    stamp = datetime.fromisoformat(lineage["captured_at"])
    day = date.fromisoformat(lineage["cut"])
    if not 0 <= (stamp.date()-day).days <= 1:
        raise ValueError("Fecha macro incoherente")
    rows = {}
    for ref in lineage["captures"]:
        if not verify_capture(ref) or not timedelta(0)<=stamp-datetime.fromisoformat(ref["captured_at"])<timedelta(minutes=10):
            raise ValueError("Captura macro inválida")
        key,row = decode_one(json.loads(Path(ref["path"]).read_bytes()),currency,day)
        if key in rows:
            raise ValueError("Captura repetida")
        rows[key] = row
    curve = rows.pop("curve",None)
    missing = [] if curve else ["Curva local a 10 años vigente"]
    missing.extend(label for key,label in SERIES.get(currency,{}).items() if str(key) not in rows)
    if currency not in SERIES:
        missing.append("Indicadores de actividad y precios sin cobertura")
    return dict(currency=currency,cut=str(day),curve=curve,indicators=list(rows.values()),missing=missing,
                status="UNAVAILABLE" if not rows and not curve else "PARTIAL" if missing else "COMPLETE")
