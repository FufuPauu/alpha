"""Coherent company datasets: Yahoo first, public Financial Hub completion.

Whole reporting cohorts are preferred over mixing different periods. Every
financial input retains its original field, unit, date and source.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime,timezone
import math
import numpy as np
from data.fetcher import DataFetcher,FetchResult,_YAHOO_LOCK,_check_instrument,_positive_price,MarketObservationError
from data.hub_api import HubMarketClient


@dataclass(frozen=True)
class StatementFreshnessPolicy:
    """Research policy, not a claim about mandatory filing deadlines."""
    review_after_days: int = 550
    stop_valuation_after_days: int = 915

    def __post_init__(self):
        if not 0 < self.review_after_days < self.stop_valuation_after_days:
            raise ValueError("Statement review threshold must precede valuation stop threshold")


def statement_quality(period, policy=None, *, today=None):
    policy=policy or StatementFreshnessPolicy()
    today=today or datetime.now(timezone.utc).date()
    age=(today-datetime.fromisoformat(period).date()).days
    status="INVALID" if age<0 else "TOO_OLD_FOR_MODEL" if age>policy.stop_valuation_after_days else "REVIEW" if age>policy.review_after_days else "DATED_ANNUAL"
    return dict(status=status,period=period,age_days=age,review_after_days=policy.review_after_days,
                stop_valuation_after_days=policy.stop_valuation_after_days,valuation_allowed=status not in {"INVALID","TOO_OLD_FOR_MODEL"},
                policy="Configurable research age policy; does not certify filing completeness or a current balance sheet")


def _ordered_reports(rows):
    today=datetime.now(timezone.utc).date()
    valid=[]
    for row in rows:
        try:
            end=datetime.fromisoformat(row["period"]).date()
            if end<=today and isinstance(row.get("values"),dict):valid.append(row)
        except (ValueError,KeyError,TypeError):continue
    return sorted(valid,key=lambda row:row["period"],reverse=True)


def _history_with_units(data, hub, original_yahoo_currency):
    """Normalize quote subunits and price history independently, before valuation."""
    metadata=dict(data.get("history_metadata") or {})
    history=data.get("price_history") or []
    history_currency=metadata.get("currency") or original_yahoo_currency
    if not history:
        listing=hub.get("listing") or {}
        bars=(hub.get("history") or {}).get("bars",[])
        try:
            history=[dict(date=v["time"],close=_positive_price(v.get("close"),f"Financial Hub Close[{i}]"),volume=v.get("volume")) for i,v in enumerate(bars)]
        except (MarketObservationError,KeyError) as exc:
            history=[]
            data.setdefault("history_rejections",[]).append(dict(source="Financial Hub public bars",reason=str(exc),rows=len(bars)))
        history_currency=listing.get("currency")
        metadata=dict(source="Financial Hub public bars",adjustment="Provider adjustment unspecified; structural breaks checked",period="10y",status="OBSERVED" if history else "UNAVAILABLE")
    if history_currency in {"GBp","GBX"}:
        history=[dict(row,close=row["close"]/100) for row in history]
        metadata.update(raw_currency=history_currency,unit_conversion="100 pence = 1 GBP")
        history_currency="GBP"
    if history_currency:metadata["currency"]=history_currency
    data["price_history"]=history
    data["history_metadata"]=metadata
    data["closes"]=[r["close"] for r in history]


def is_financial(data):
    f=data.get("fundamentals",{})
    return f.get("report_type") in {"banking","insurance"} or str(f.get("sector","")).lower() in {"financials","financial services","financial","finance"}


def _value(row,key):
    return row.get("values",{}).get(key,{}).get("value")


def quote_quality(metadata,now=None):
    """A retrieval timestamp never makes an old/future market quote current."""
    now=now or datetime.now(timezone.utc)
    raw=metadata.get("quote_time")
    try:
        timestamp=datetime.fromtimestamp(float(raw),timezone.utc) if isinstance(raw,(int,float)) else datetime.fromisoformat(str(raw).replace("Z","+00:00"))
        if timestamp.tzinfo is None:raise ValueError("No timezone")
        age=(now-timestamp).total_seconds()
        status="INVALID" if age < -300 else "STALE" if age>7*86400 else "OBSERVED"
        return dict(status=status,as_of=timestamp.isoformat(),age_seconds=age,
                    note="Last observed quote; market closure and provider delay apply. This is not a live trading feed.")
    except (ValueError,TypeError,OverflowError,OSError):
        return dict(status="UNVERIFIED_TIME",as_of=None,note="Provider did not supply a valid quote timestamp")


def historical_beta(history,currency):
    """Explicit two-year OLS proxy, only on adjusted prices and aligned sessions."""
    import pandas as pd
    import yfinance as yf
    symbol="^STOXX50E" if currency=="EUR" else "^GSPC" if currency=="USD" else None
    if symbol is None:return None
    with _YAHOO_LOCK:
        frame=yf.Ticker(symbol).history(period="2y",auto_adjust=True,timeout=10)
    if frame.empty:return None
    asset=pd.Series({r["date"]:r["close"] for r in history},dtype=float)
    market=pd.Series({str(idx)[:10]:float(row["Close"]) for idx,row in frame.iterrows()},dtype=float)
    paired=pd.concat([asset.rename("asset"),market.rename("benchmark")],axis=1).dropna().sort_index().pct_change(fill_method=None).dropna().iloc[-504:]
    if len(paired)<126 or not np.isfinite(paired.to_numpy()).all() or (paired.abs()>.5).any().any():return None
    variance=float(paired["benchmark"].var(ddof=1))
    if variance<=1e-12:return None
    value=float(paired["asset"].cov(paired["benchmark"])/variance)
    return dict(value=value,source="Yahoo adjusted benchmark history",benchmark=symbol,observations=len(paired),
                start=paired.index[0],end=paired.index[-1],method="OLS daily simple returns, up to 504 aligned sessions; intercept included. Estimation proxy, not a reported fundamental.")


def same_report(a,b):
    if a.get("currency")!=b.get("currency"):return False
    if a["period"]==b["period"]:return True
    # Some aggregators label a 52/53-week fiscal close at month end. Require
    # matching independent anchors before allowing a documented fiscal alias.
    delta=abs((datetime.fromisoformat(a["period"])-datetime.fromisoformat(b["period"])).days)
    anchors=[(_value(a,k),_value(b,k)) for k in ("revenue","assets","net_income") if _value(a,k) is not None and _value(b,k) is not None]
    return delta<=7 and len(anchors)>=2 and all(math.isclose(x,y,rel_tol=1e-8,abs_tol=.01) for x,y in anchors)


def load_company_data(ticker,*,refresh=False,progress=None,freshness_policy=None):
    # A second provider must not turn a rejected continuous futures contract
    # into a company/ETF simply because it can supply a positive last price.
    _check_instrument(ticker)
    def tell(message):
        if progress:progress(message)
    tell("Consultando Yahoo y resolviendo la ficha de Financial Hub")
    with ThreadPoolExecutor(max_workers=2) as pool:
        yf=pool.submit(DataFetcher(ttl_seconds=300).fetch,ticker,refresh=refresh)
        hf=pool.submit(HubMarketClient().bundle,ticker,refresh=refresh)
        yahoo=yf.result()
        try:hub=hf.result()
        except (ValueError,KeyError,TypeError) as exc:hub=dict(status="UNAVAILABLE",reason=str(exc),statements=[],sources=[])
    _check_instrument(ticker,yahoo.data.get("quote_type"))
    data=deepcopy(yahoo.data) if yahoo.status!="ERROR" else {}
    original_yahoo_currency=data.get("currency")
    listing=hub.get("listing",{})
    quote=listing.get("quote") or {}
    sources=[dict(id="YAHOO",status=yahoo.status,source="https://finance.yahoo.com/quote/"+ticker,retrieved_at=yahoo.observed_at)]
    sources.extend(dict(id="FINANCIAL_HUB_"+str(index),**row) for index,row in enumerate(hub.get("sources",[])))
    notes=list(yahoo.warnings)
    yh_quality=quote_quality(data.get("quote_metadata",{}))
    hub_metadata=dict(source="Financial Hub public quote",exchange=listing.get("mic"),
                      quote_time=quote.get("asOf"),market_phase=quote.get("marketPhase"))
    hub_quality=quote_quality(hub_metadata)
    if (not data.get("price") or yahoo.status=="STALE" or yh_quality["status"] in {"STALE","INVALID","UNVERIFIED_TIME"}) and quote.get("lastPrice") and hub_quality["status"]=="OBSERVED":
        data.update(price=quote["lastPrice"],currency=listing.get("currency"),company=listing.get("name"),
                    financial_currency=listing.get("currency"),quote_metadata=hub_metadata)
        notes.append("Yahoo no disponible: se utiliza la cotización pública de Financial Hub.")
    if not data.get("price"):
        raise ValueError("No se ha obtenido una cotización verificable de Yahoo ni Financial Hub")
    if not math.isfinite(data["price"]) or data["price"]<=0:raise ValueError("Invalid observed market price")
    # London quote pence are a unit conversion, not an FX assumption.
    if data.get("currency") in {"GBp","GBX"}:
        data["quote_metadata"].update(raw_price=data["price"],raw_currency=data["currency"],unit_conversion="100 pence = 1 GBP")
        data["price"]/=100
        data["currency"]="GBP"
    data["quote_quality"]=quote_quality(data.get("quote_metadata",{}))
    if data["quote_quality"]["status"]=="INVALID":raise ValueError("Quote timestamp is in the future; rejected")
    _history_with_units(data,hub,original_yahoo_currency)
    for rejected in data.get("history_rejections",[]):
        note="Histórico rechazado de "+rejected["source"]+": "+rejected["reason"]
        if note not in notes:notes.append(note)
    if listing:
        data["identity"]=listing
        data["financial_hub_bundle"]=hub
    ys=_ordered_reports(deepcopy(data.get("statements",[])));hs=_ordered_reports(deepcopy(hub.get("statements",[])))
    data["yahoo_statements"]=ys
    data["financial_hub_statements"]=hs
    required=("revenue","ebit","depreciation","capex","assets","equity","cash","debt","current_assets","current_liabilities")
    # Financial Hub provides longer coherent cohorts and exact fiscal closes.
    # Prefer one whole dataset when it is more complete; never splice by row index.
    completeness=lambda rows:sum(_value(rows[0],key) is not None for key in required) if rows else 0
    matching_latest=bool(hs and ys and same_report(hs[0],ys[0]))
    if hs and ys and not matching_latest and hs[0]["period"]!=ys[0]["period"]:
        use_hub=hs[0]["period"]>ys[0]["period"]
        notes.append("Se prioriza el cierre fiscal más reciente frente a la longitud de la historia del otro proveedor.")
    else:
        use_hub=bool(hs) and (not ys or len(hs)>len(ys) or completeness(hs)>completeness(ys))
    selected=deepcopy(hs if use_hub else ys)
    other=ys if use_hub else hs
    if not selected:
        data.update(statements=[],source_comparisons=[],sources=sources,
                    financial_statement_quality=dict(status="UNAVAILABLE",valuation_allowed=False),
                    statement_policy="No usable annual statements; market observations only")
        notes.append("Sin estados anuales utilizables: solo cotización/histórico; no se emite valoración empresarial.")
        data["input_warnings"]=notes
        return FetchResult(ticker,data,"PARTIAL",.4,datetime.now(timezone.utc).isoformat(),notes,"Yahoo / Financial Hub market observations; no annual valuation data")
    tell("Normalizando cierres fiscales, unidades y procedencia de las cuentas")
    reconciliation=[];completion_count=0
    for annual in selected:
        alternate=next((row for row in other if same_report(annual,row)),None)
        if alternate:
            for key,value in alternate["values"].items():
                if key not in annual["values"]:
                    annual["values"][key]=dict(value,cohort_period=annual["period"],completion_reason="Matched reporting cohort; source date retained")
                    completion_count+=1
            for key in ("revenue","ebit","assets","net_income","operating_cashflow","capex","debt"):
                a,b=_value(annual,key),_value(alternate,key)
                if a is not None and b is not None:
                    gap=abs(a-b)/max(abs(a),1)
                    reconciliation.append(dict(metric=key,period=annual["period"],alternate_period=alternate["period"],
                        financial_hub=a if use_hub else b,yahoo=b if use_hub else a,relative_gap=gap,
                        status="PASS" if gap<=.01 else "REVIEW",reason="Exact close" if annual["period"]==alternate["period"] else "Fiscal-close alias verified by >=2 matching anchors; original dates retained"))
    data["statements"]=selected
    data["source_comparisons"]=reconciliation
    data["statement_policy"]=("Financial Hub coherent historical cohort" if use_hub else "Yahoo coherent cohort")+(" with matched alternate-source completion" if completion_count else "")
    data["statement_completion_fields"]=completion_count
    latest=selected[0];values=latest["values"]
    f=dict(data.get("fundamentals",{}));bank=latest.get("report_type") in {"banking","insurance"} or str(f.get("sector","")).lower() in {"financials","financial services","finance"}
    # Vendor ratios can be TTM/forward/current. They must not silently fill a
    # missing ratio in a different selected FY or activate RI/DDM on that basis.
    data["vendor_ratio_snapshot"]={k:f.get(k) for k in ("roe","payout_ratio","book_value_per_share","dividend_per_share")}
    for key in ("roe","payout_ratio","book_value_per_share","dividend_per_share","dividend_growth","effective_tax_proxy"):
        f[key]=None
    f["report_type"]=latest.get("report_type") or ("banking" if bank else "industrial")
    if bank:f["sector"]="Financial Services"
    elif not f.get("sector"):f["sector"]=listing.get("classification",{}).get("sector")
    for name,key in {"revenue":"revenue","ebit":"ebit","ebitda":"ebitda","depreciation":"depreciation","capex":"capex","cash":"cash","debt":"debt",
                     "current_assets":"current_assets","current_liabilities":"current_liabilities","current_debt":"current_debt","total_assets":"assets","interest_expense":"interest","net_income":"net_income","minorities":"minorities"}.items():
        value=values.get(key,{}).get("value")
        f[name]=value
    # Financial investments are not operating working capital. Keep the bridge
    # component distinct from associates and from cash to avoid double-counting.
    liquid=_value(latest,"short_term_investments")
    f["cash_and_liquid_investments"]=f.get("cash",0)+(liquid or 0) if f.get("cash") is not None else None
    f["non_operating_assets"]=_value(latest,"long_term_investments")
    if f.get("current_debt") is None and None not in (f.get("debt"),_value(latest,"long_term_debt")):
        value=f["debt"]-_value(latest,"long_term_debt")
        if value>=0:f["current_debt"]=value
    if not f.get("shares"):
        try:
            view=HubMarketClient().stock("https://financial-hub.es/stock/"+listing["isin"]+"?listingId="+str(listing["listingId"])) if listing and listing.get("isin") else {}
            f["shares"]=view.get("identity",{}).get("sharesOutstanding")
        except (ValueError,KeyError,TypeError):pass
    if not f.get("shares") and _value(latest,"basic_shares"):
        f["shares"]=_value(latest,"basic_shares")
        notes.append("Acciones medias anuales como proxy de acciones actuales: revisar dilución/fecha.")
    if f.get("shares"):
        f["market_cap"]=data["price"]*f["shares"]
        common_equity=_value(latest,"common_equity")
        if common_equity is None:common_equity=_value(latest,"equity")
        if common_equity is not None:f["book_value_per_share"]=common_equity/f["shares"]
    if len(selected)>1:
        old=_value(selected[1],"revenue")
        days=(datetime.fromisoformat(latest["period"])-datetime.fromisoformat(selected[1]["period"])).days
        f["revenue_growth"]=_value(latest,"revenue")/old-1 if old and old>0 and 330<=days<=380 else None
    else:f["revenue_growth"]=None
    ni=_value(latest,"common_net_income")
    if ni is None and not bank:ni=_value(latest,"net_income")
    eq=_value(latest,"common_equity")
    if eq is None:eq=_value(latest,"equity")
    old_eq=_value(selected[1],"common_equity") if len(selected)>1 else None
    if old_eq is None and len(selected)>1:old_eq=_value(selected[1],"equity")
    if len(selected)>1:
        gap=(datetime.fromisoformat(latest["period"])-datetime.fromisoformat(selected[1]["period"])).days
        if selected[1].get("currency")!=latest.get("currency") or not 330<=gap<=380:old_eq=None
    if ni is not None and eq and eq>0:
        f["roe"]=ni/((eq+old_eq)/2 if old_eq and old_eq>0 else eq)
    dps=_value(latest,"dividend_per_share")
    if dps is not None:
        f["dividend_per_share"]=dps
        annual_shares=_value(latest,"basic_shares")
        eps=ni/annual_shares if ni is not None and annual_shares and annual_shares>0 else None
        if eps and eps>0:
            f["payout_ratio"]=dps/eps
            if f["payout_ratio"]>1:notes.append("El dividendo supera el beneficio anual; no se oculta el payout >100%. Revisar sostenibilidad antes del DDM.")
    dps_growth=[]
    for a,b in zip(selected,selected[1:]):
        days=(datetime.fromisoformat(a["period"])-datetime.fromisoformat(b["period"])).days
        current,old=_value(a,"dividend_per_share"),_value(b,"dividend_per_share")
        if a.get("currency")==b.get("currency") and 330<=days<=380 and current is not None and current>0 and old is not None and old>0:
            dps_growth.append(current/old-1)
        else:break
    if dps_growth:
        f["dividend_growth"]=float(np.median(dps_growth[:3]))
        data["dividend_growth_basis"]=dict(method="Median of up to three consecutive reported annual DPS growth rates; analyst-reviewable extrapolation",observations=min(3,len(dps_growth)),period=latest["period"])
    data["fundamental_ratio_basis"]=dict(period=latest["period"],currency=latest["currency"],
        payout="Reported annual DPS / (common annual net income / annual basic weighted shares); absent if inputs missing",
        book_value="Selected annual common equity / current shares; dated annual balance, not a current book estimate",
        roe="Selected annual common net income / average common equity where adjacent FY exists; closing equity fallback otherwise")
    taxes=[]
    for row in selected[:3]:
        tax,pretax=_value(row,"income_tax"),_value(row,"pretax_income")
        if tax is not None and pretax and pretax>0 and 0<=tax/pretax<=1:taxes.append(tax/pretax)
    if taxes:f["effective_tax_proxy"]=float(np.median(taxes))
    for key in ("fiscal_period","cashflow_period","balance_period"):f[key]=latest["period"]
    data["fundamentals"]=f
    data["financial_currency"]=latest["currency"]
    if listing.get('country'):data['issuer_country_code']=listing['country']
    if f.get("beta") is None and data.get("history_metadata",{}).get("source")=="Yahoo adjusted history":
        try:
            estimated=historical_beta(data["price_history"],data["currency"])
            if estimated:
                f["beta"]=estimated["value"]
                data["beta_estimation"]=estimated
                notes.append("Beta ausente en fundamentales: proxy OLS sobre retornos ajustados y fechas alineadas; revisar benchmark y ventana.")
        except Exception as exc:notes.append("Beta histórica no disponible: "+type(exc).__name__)
    data["consensus_estimates"]=hub.get("estimates") or {}
    data["field_lineage"]=[dict(field=k,**v) for k,v in values.items()]
    data["sources"]=sources
    data["input_warnings"]=notes
    now=datetime.now(timezone.utc).isoformat()
    quality=min(.8,yahoo.confidence) if yahoo.status=="PARTIAL" else .8
    if data.get("history_rejections"):quality=min(quality,.55)
    status="OK"
    if data["quote_quality"]["status"]=="STALE":
        status="STALE";quality=.2;notes.append("Cotización con más de 7 días: se muestra como histórica, no como precio actual.")
    elif data["quote_quality"]["status"]=="UNVERIFIED_TIME":
        quality=.4;notes.append("La fecha de la cotización no está verificada; menor confianza de datos.")
    if any("Acciones medias anuales" in n for n in notes):quality=min(quality,.6)
    report_quality=statement_quality(latest["period"],freshness_policy)
    data["financial_statement_quality"]=report_quality
    data["valuation_timing"]=dict(report_end=latest["period"],quote_as_of=data["quote_quality"].get("as_of"),
        days_since_report=report_quality["age_days"],model_convention="Full annual forecast intervals; no calendar stub or interim cash-flow reconciliation inferred")
    notes.append("La base contable cierra el "+latest["period"]+"; el modelo proyecta periodos anuales completos. No se ha conciliado un stub de calendario ni flujos intermedios hasta la fecha de cotización.")
    if report_quality["status"]=="REVIEW":
        quality=min(quality,.4)
        notes.append("Base anual antigua ("+str(report_quality["age_days"])+" días): revisar informes más recientes; umbral de investigación configurable, no plazo regulatorio.")
    elif not report_quality["valuation_allowed"]:
        quality=min(quality,.2)
        notes.append("La antigüedad de las cuentas excede el límite de valoración de la política; se conservan los datos para consulta/exportación.")
    data["quality_basis"]=dict(quote=data["quote_quality"]["status"],report_period=latest["period"],statement_policy=data["statement_policy"])
    return FetchResult(ticker,data,status,quality,now,notes,"Yahoo / Financial Hub reconciled public data")
