"""Anonymous read requests used by Financial Hub's public asset pages.

Fixed-origin GET allowlist; no cookies, credentials or private account routes.
The website's public transport is not a contracted third-party API.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from tempfile import NamedTemporaryFile

import requests
from data.financial_hub import FinancialHubClient, number, BASE

ALIASES={"MC":"XMAD","PA":"XPAR","DE":"XETR","L":"XLON","AS":"XAMS","MI":"XMIL","SW":"XSWX","TO":"XTSE",
 "BR":"XBRU","HE":"XHEL","ST":"XSTO","CO":"XCSE","OL":"XOSL","LS":"XLIS","WA":"XWAR","VI":"XWBO",
 "HK":"XHKG","TW":"XTAI","KS":"XKRX","SS":"XSHG","SZ":"XSHE","SA":"BVMF","JO":"XJSE","MX":"XMEX","NS":"XNSE"}
YAHOO_SUFFIX={v:k for k,v in ALIASES.items()}
MAPPING={
 "revenue":("total_revenue","statement_total_revenues_template_specific"), "ebit":("statement_operating_income","ebit"),
 "net_income":("net_income",), "common_net_income":("statement_net_income_to_common_excl_extra_items","net_income"),
 "gross_profit":("gross_profit",),"sga":("statement_selling_general_and_admin_expenses_summary_subtotal",),
 "research_and_development":("research_and_dev",),"trade_payables":("accounts_payable",),
 "pretax_income":("statement_ebt_incl_unusual_items",),"income_tax":("statement_income_tax_expense",),
 "operating_cashflow":("cash_f_operating_activities",),"capex":("capital_expenditures",),
 "depreciation":("cash_flow_deprecation_n_amortization",),"sbc":("cashflow_statement_stock_based_total",),
 "assets":("total_assets",),"liabilities":("total_liabilities",),"equity":("total_equity",),
 "common_equity":("balance_sheet_equity_common","total_equity"),"cash":("cash_n_equivalents",),
 "short_term_investments":("short_term_invest",),"long_term_investments":("balance_sheet_long_term_inv",),
 "debt":("total_debt",),"current_assets":("total_current_assets",),"current_liabilities":("total_current_liabilities",),
 "long_term_debt":("long_term_debt",),"receivables":("accounts_receivables_net",),"inventory":("balance_sheet_inventory",),
 "ppe":("ppe_total_net",),"retained_earnings":("retained_earnings",),
 "interest":("statement_interest_expense_total",),"basic_shares":("basic_shares_outstanding",),
 "diluted_shares":("statement_diluted_weighted_average_shares_outstanding",),
 "dividend_per_share":("statement_dividend_per_share",),"dividends_paid":("cashflow_statement_total_div_paid_cf",),
 "minorities":("balance_sheet_minority_interest",),"ebitda":("ebitda",),
}


class HubMarketClient(FinancialHubClient):
    def __init__(self,cache_dir=".cache/hub_public_api",session=None):
        super().__init__(cache_dir,session)

    def get(self,path,params=None,*,ttl=3600,refresh=False):
        if not re.fullmatch(r"/(?:search|screeners/equities|assets/\d+/fundamentals/(?:statements|estimates|earnings|segments)|market/listings/\d+/bars|market/quotes)",path):
            raise ValueError("Public market route is not allowed")
        params=params or {}
        if any(k.lower() in {"token","key","password","api_key"} for k in params):
            raise ValueError("Credentials are not accepted by the public connector")
        source=BASE+"/api/market"+path
        key=sha256(json.dumps([path,params],sort_keys=True).encode()).hexdigest()
        cache=self.cache_dir/(key+".json")
        now=datetime.now(timezone.utc)
        try:
            record=json.loads(cache.read_text(encoding="utf-8"))
            age=(now-datetime.fromisoformat(record["retrieved_at"])).total_seconds()
            if not refresh and 0<=age<ttl:
                return dict(record,cache_hit=True)
        except (OSError,ValueError,TypeError,KeyError):pass
        for attempt in range(2):
            try:
                response=self.session.get(source,params=params,timeout=(4,18),allow_redirects=False,
                    headers={"Accept":"application/json","User-Agent":"FindingAlphas public market research"})
                if response.status_code in {401,403,429}:
                    return dict(status="UNAVAILABLE",source=source,reason="HTTP "+str(response.status_code),data=None)
                if response.status_code!=200:
                    if attempt==0 and response.status_code>=500:
                        time.sleep(.25);continue
                    return dict(status="UNAVAILABLE",source=source,reason="HTTP "+str(response.status_code),data=None)
                payload=response.json()
                if not isinstance(payload,dict) or payload.get("error") or len(response.content)>12_000_000:
                    raise ValueError("Unexpected public response")
                if path.startswith("/assets/") and ("data" not in payload or not isinstance(payload["data"],dict)):
                    raise ValueError("Missing public financial data")
                json.dumps(payload,allow_nan=False)
                record=dict(status="OK",source=source,params=params,retrieved_at=now.isoformat(),payload=payload,
                            data=payload.get("data",payload),cache_hit=False)
                self.cache_dir.mkdir(parents=True,exist_ok=True)
                with NamedTemporaryFile(mode="w",encoding="utf-8",dir=self.cache_dir,delete=False,suffix=".tmp") as tmp:
                    json.dump(record,tmp,allow_nan=False);temp=Path(tmp.name)
                temp.replace(cache)
                return record
            except (requests.RequestException,ValueError,OSError):
                if attempt==0:time.sleep(.25)
        return dict(status="UNAVAILABLE",source=source,reason="No valid public response",data=None)

    def search(self,query,*,refresh=False):
        if not 1<=len(query.strip())<=80:raise ValueError("Query length 1..80")
        response=self.get("/search",dict(q=query.strip(),limit=10,types="stock"),ttl=300,refresh=refresh)
        rows=[]
        for row in response.get("data") or []:
            if not isinstance(row,dict):continue
            value=dict(row.get("matchedChild") or row.get("primary") or {})
            if not value.get("instrumentId") or not value.get("listingId"):continue
            mic=value.get("mic") or value.get("exchange")
            value["yahoo_symbol"]=value.get("symbol","")+("."+YAHOO_SUFFIX[mic] if mic in YAHOO_SUFFIX else "")
            value["classification"]=row.get("facts",{})
            rows.append(value)
        return rows

    def screener(self,countries,*,pages=2,direction="desc",refresh=False,cap_range=None,start_cursor=None):
        """Cursor pagination of public primary listings; no credentials or synthetic universe."""
        if not 0<=pages<=10 or direction not in {"asc","desc"}:raise ValueError("Screener pages 0..10 and asc/desc required; 0 scans to provider exhaustion")
        if not countries or any(not re.fullmatch(r"[A-Z]{2}",c) for c in countries):raise ValueError("ISO countries required")
        params=dict(countries=','.join(sorted(set(countries))),primaryOnly="true",sort="marketCap",direction=direction,pageSize=100)
        if cap_range is not None:
            low,high=cap_range
            if low<=0 or high is not None and high<=low:raise ValueError('Invalid capitalization range')
            params['minMarketCap']=low
            if high is not None:params['maxMarketCap']=high
        if start_cursor is not None and (not isinstance(start_cursor,str) or not 0<len(start_cursor)<=8192):raise ValueError('Invalid screener continuation cursor')
        rows=[];sources=[];cursor=start_cursor;seen={start_cursor} if start_cursor else set();complete=False;total=None
        for _ in range(pages if pages else 500):
            response=self.get('/screeners/equities',dict(params,**({'cursor':cursor} if cursor else {})),ttl=3600,refresh=refresh)
            sources.append({k:response.get(k) for k in ('source','params','status','retrieved_at','reason')})
            if response['status']!='OK':break
            payload=response.get('payload',{});data=response.get('data');total=payload.get('total')
            if not isinstance(data,list):raise ValueError('Unexpected screener schema')
            rows.extend(r for r in data if isinstance(r,dict))
            cursor=payload.get('nextCursor')
            if not cursor:complete=True;break
            if cursor in seen:raise ValueError('Repeated screener cursor; stopped instead of duplicating pages')
            seen.add(cursor)
        return dict(rows=rows,sources=sources,complete=complete,total_reported=total,next_cursor_available=bool(cursor),next_cursor=cursor,
                    resumed=bool(start_cursor),request_succeeded=bool(sources) and all(s.get('status')=='OK' for s in sources))

    def resolve(self,ticker,*,refresh=False):
        if not re.fullmatch(r"[A-Za-z0-9^][A-Za-z0-9.\-]{0,24}",ticker):raise ValueError("Invalid symbol")
        ticker=ticker.upper();suffix=ticker.rsplit(".",1)[-1]
        mic=ALIASES.get(suffix)
        query=ticker.rsplit(".",1)[0] if mic else ticker.replace("-",".")
        if mic=="XHKG" and query.isdigit():query=str(int(query))
        rows=self.search(query,refresh=refresh)
        candidates=[r for r in rows if r.get("symbol","").upper() in {query,ticker} and (not mic or r.get("mic")==mic)]
        if not mic:
            us=[r for r in candidates if r.get("mic") in {"XNAS","XNYS","XASE","ARCX"}]
            if us:candidates=us
        if len(candidates)!=1:
            raise ValueError("No unique listing; choose the company and exchange in search")
        return candidates[0]

    def bundle(self,ticker,*,refresh=False,listing=None):
        listing=listing or self.resolve(ticker,refresh=refresh)
        iid,lid=int(listing["instrumentId"]),int(listing["listingId"])
        tasks={kind:(f"/assets/{iid}/fundamentals/statements",dict(statement=kind,period="FY",provisional="false")) for kind in ("IS","BS","CF")}
        tasks["estimates"]=(f"/assets/{iid}/fundamentals/estimates",dict(period="FY"))
        tasks["history"]=(f"/market/listings/{lid}/bars",dict(range="10y"))
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures={key:pool.submit(self.get,path,params,refresh=refresh,ttl=300 if key=="history" else 3600) for key,(path,params) in tasks.items()}
            responses={key:value.result() for key,value in futures.items()}
        normalized=normalize_statements(responses)
        return dict(status="OK" if normalized else "PARTIAL",listing=listing,statements=normalized,
                    statements_raw={k:v.get("data") for k,v in responses.items() if k in {"IS","BS","CF"}},
                    estimates=responses["estimates"].get("data"),history=responses["history"].get("data"),
                    sources=[dict(kind=kind,**{k:v.get(k) for k in ("source","params","status","retrieved_at","reason")}) for kind,v in responses.items()])


def normalize_statements(responses):
    output={}
    for kind in ("IS","BS","CF"):
        record=responses.get(kind,{})
        doc=record.get("data") or {}
        if not isinstance(doc,dict) or doc.get("period")!="FY":continue
        periods,rows=doc.get("periods",[]),doc.get("rows",[])
        if not isinstance(periods,list) or not isinstance(rows,list):continue
        by_code={row.get("code"):row for row in rows if isinstance(row,dict)}
        for idx,period in enumerate(periods):
            if not isinstance(period,dict):continue
            if period.get("provisional") or period.get("fxConverted"):continue
            end=period.get("periodEnd");currency=period.get("valueCurrency")
            if not isinstance(end,str) or not isinstance(currency,str) or not re.fullmatch(r"[A-Z]{3}",currency):continue
            try:
                end_date=datetime.strptime(end,"%Y-%m-%d").date()
                if end_date>datetime.now(timezone.utc).date():continue
            except ValueError:continue
            annual=output.setdefault((end,currency),dict(period=end,currency=currency,fiscal_label=period.get("fiscalLabel"),
                source="Financial Hub public financial statements",report_type=doc.get("reportType"),values={}))
            def cell(code):
                row=by_code.get(code,{})
                values=row.get("values",[])
                if not isinstance(values,list):return None
                return number(values[idx]) if idx<len(values) else None
            for name,codes in MAPPING.items():
                for code in codes:
                    value=cell(code)
                    if value is None:continue
                    unit=by_code[code].get("unit")
                    if unit!=("number" if name in {"basic_shares","diluted_shares"} else "money"):continue
                    origins=by_code[code].get("sources") or []
                    if not isinstance(origins,list):origins=[]
                    annual["values"][name]=dict(value=abs(value) if name in {"capex","interest","dividends_paid"} else value,
                        source=record.get("source"),period=end,currency=currency,unit="shares" if unit=="number" else "currency_per_share" if name=="dividend_per_share" else "currency",
                        raw_code=code,statement=kind,retrieved_at=record.get("retrieved_at"),provider_origin=origins[idx] if idx<len(origins) else None)
                    break
            # Components are explicitly aggregated; missing is not changed to zero.
            current_debt=[cell(code) for code in ("short_term_debt","balance_sheet_current_port_debt")]
            if all(v is not None for v in current_debt):
                annual["values"]["current_debt"]=dict(value=sum(current_debt),source=record.get("source"),period=end,currency=currency,unit="currency",method="Short-term debt + current portion of long-term debt")
            if doc.get("reportType") in {"banking","insurance"} and "revenue" not in annual["values"]:
                net_interest,other=cell("interest_income_net"),cell("statement_non_interest_income_total_bank_template")
                if net_interest is not None and other is not None:
                    annual["values"]["revenue"]=dict(value=net_interest+other,source=record.get("source"),period=end,currency=currency,unit="currency",method="Bank: net interest income + non-interest income before provisions")
    return [v for _,v in sorted(output.items(),reverse=True) if v["values"].get("revenue")]
