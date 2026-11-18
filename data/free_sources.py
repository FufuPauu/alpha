"""Public official data: SEC XBRL, Treasury par yields and ECB FX.

No paid plan or secret is needed. Failures are explicit and never produce data.
SEC periods are filtered by filing availability; par yields are Rf proxies, not
zero curves. HTTP access is cached and throttled below SEC's published limit.
"""
from datetime import date, datetime, timezone
from hashlib import sha256
from io import StringIO
from pathlib import Path
import json
import math
import os
import threading
import time
import xml.etree.ElementTree as ET
from tempfile import NamedTemporaryFile
import pandas as pd
import requests

TAGS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"),
    "ebit": ("OperatingIncomeLoss",), "net_income": ("NetIncomeLoss",),
    "operating_cashflow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment",),
    "depreciation": ("DepreciationDepletionAndAmortization", "DepreciationDepletionAndAmortizationPropertyPlantAndEquipment", "DepreciationAmortizationAndAccretionNet"),
    "sbc": ("ShareBasedCompensation",), "assets": ("Assets",), "liabilities": ("Liabilities",),
    "equity": ("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest","StockholdersEquity"),
    "total_equity": ("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",),
    "parent_equity": ("StockholdersEquity",),"minorities": ("MinorityInterest",),
    "cash": ("CashAndCashEquivalentsAtCarryingValue",),
    "current_assets": ("AssetsCurrent",), "current_liabilities": ("LiabilitiesCurrent",),
    "receivables": ("AccountsReceivableNetCurrent",), "inventory": ("InventoryNet",),
    "ppe": ("PropertyPlantAndEquipmentNet",), "retained_earnings": ("RetainedEarningsAccumulatedDeficit",),
    "gross_profit": ("GrossProfit",), "sga": ("SellingGeneralAndAdministrativeExpense",),
    "long_term_debt": ("LongTermDebtNoncurrent", "LongTermDebt"),
    "interest": ("InterestExpenseNonOperating", "InterestAndDebtExpense"),
    "income_tax": ("IncomeTaxExpenseBenefit",),
    "pretax_income": ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",),
    "long_term_debt_current": ("LongTermDebtCurrent",),
    "long_term_debt_noncurrent": ("LongTermDebtNoncurrent",),
    "short_term_borrowings": ("ShortTermBorrowings",),
}
INSTANT = {"assets", "liabilities", "equity", "total_equity", "parent_equity", "minorities", "cash", "current_assets", "current_liabilities", "receivables", "inventory", "ppe", "retained_earnings", "long_term_debt", "long_term_debt_current", "long_term_debt_noncurrent", "short_term_borrowings"}
_LOCK = threading.Lock()
_LAST = 0.

class PublicSourceCooldown(ValueError):
    def __init__(self,retry_at):
        self.retry_at=retry_at
        super().__init__('SEC access paused after HTTP 403/429 until '+datetime.fromtimestamp(retry_at,timezone.utc).isoformat())


class PublicDataClient:
    def __init__(self, cache_dir=".cache/public", timeout=12):
        self.cache_dir, self.timeout = Path(cache_dir), timeout

    def get_json(self, url: str, ttl=86400) -> dict:
        global _LAST
        path = self.cache_dir/(sha256(url.encode()).hexdigest()+".json")
        if path.exists() and time.time()-path.stat().st_mtime < ttl:
            try:
                cached=json.loads(path.read_text(encoding="utf-8"))
                if isinstance(cached,dict):return cached
            except (OSError,ValueError):pass
        from urllib.parse import urlsplit
        sec=urlsplit(url).hostname in {'www.sec.gov','data.sec.gov'}
        cooldown=self.cache_dir/'sec_cooldown.json'
        if sec:
            try:
                retry_at=json.loads(cooldown.read_text(encoding='utf8'))['retry_at']
                if isinstance(retry_at,(int,float)) and time.time()<retry_at:raise PublicSourceCooldown(retry_at)
            except PublicSourceCooldown:raise
            except (OSError,ValueError,KeyError,TypeError):pass
        with _LOCK:
            time.sleep(max(0., .3-(time.monotonic()-_LAST)))
            response = requests.get(url, headers={"User-Agent": os.getenv("SEC_USER_AGENT", "FindingAlphas/0.2 personal financial research"), "Accept-Encoding": "gzip, deflate"}, timeout=self.timeout)
            _LAST = time.monotonic()
        if sec and response.status_code in {403,429}:
            try:delay=float(response.headers.get('Retry-After',900))
            except (TypeError,ValueError):delay=900
            delay=min(86400,max(900,delay)) if math.isfinite(delay) else 900
            self.cache_dir.mkdir(parents=True,exist_ok=True)
            with NamedTemporaryFile(mode='w',encoding='utf8',dir=self.cache_dir,delete=False,suffix='.tmp') as temp:
                json.dump(dict(retry_at=time.time()+delay,status=response.status_code),temp);temporary=Path(temp.name)
            temporary.replace(cooldown)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload,dict):raise ValueError("Unexpected public JSON response")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w",encoding="utf-8",dir=self.cache_dir,delete=False,suffix=".tmp") as temp:
            json.dump(payload,temp,allow_nan=False);temporary=Path(temp.name)
        temporary.replace(path)
        return payload

    def company(self, ticker: str, cik: str | None = None, as_of: str | None = None) -> dict:
        """Latest facts as available on as_of; each value keeps accession/tag/filed."""
        if cik is None:
            mapping = self.get_json("https://www.sec.gov/files/company_tickers.json")
            match = next((r for r in mapping.values() if r["ticker"].upper() == ticker.upper()), None)
            if match is None:
                raise ValueError("Ticker no encontrado en SEC; no todos los emisores cotizan en EE.UU.")
            cik = str(match["cik_str"])
        if not str(cik).isdigit() or len(str(cik)) > 10:
            raise ValueError("CIK inválido")
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"
        raw = self.get_json(url)
        statements = normalize_companyfacts(raw, as_of or datetime.now(timezone.utc).date().isoformat())
        for row in statements:
            row['source']=url
            for cell in row['values'].values():cell['source']=url
        if not statements:raise ValueError("SEC no tiene estados anuales normalizables con estas etiquetas/fecha")
        return dict(status="OK", source=url, cik=str(cik), entity=raw.get("entityName"), statements=statements,
                    retrieved_at=datetime.now(timezone.utc).isoformat())

    def treasury_rate(self, currency: str) -> dict:
        """10Y par-yield proxy, never advertised as a bootstrapped zero curve."""
        if currency != "USD":
            raise ValueError("Rf automático gratuito disponible para USD; otra moneda exige curva/fuente explícita")
        year = datetime.now(timezone.utc).year
        url = f"https://home.treasury.gov/resource-center-data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value={year}"
        r = requests.get(url, timeout=self.timeout)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        rows = []
        for entry in root.iter():
            if entry.tag.endswith("properties"):
                record = {x.tag.split("}")[-1]: x.text for x in entry}
                if record.get("BC_10YEAR"):
                    rows.append(record)
        if not rows:
            raise ValueError("Treasury sin observaciones válidas")
        row = max(rows, key=lambda x: x["NEW_DATE"])
        return dict(rate=float(row["BC_10YEAR"])/100, date=row["NEW_DATE"][:10], currency="USD", source=url,
                    methodology="10Y Treasury par-yield proxy para CAPM; no curva cero")

    def risk_free(self, currency: str) -> dict:
        if currency not in {"USD","EUR"}:
            raise ValueError("Rf automático USD/EUR: para otra moneda proporciona Rf explícito")
        path=self.cache_dir/("rf_"+currency+"_v3.json")
        if path.exists() and time.time()-path.stat().st_mtime < 21600:
            try:
                cached=json.loads(path.read_text(encoding="utf-8"))
                _validate_rf(cached)
                return cached
            except (OSError,ValueError,KeyError,TypeError):pass
        if currency=="EUR":
            url="https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y?lastNObservations=1&format=csvdata"
            response=requests.get(url,timeout=self.timeout)
            response.raise_for_status()
            table=pd.read_csv(StringIO(response.text))
            if table.empty:raise ValueError("ECB sin Rf EUR; introduce supuesto manual")
            row=table.iloc[-1]
            continuous=float(row["OBS_VALUE"])/100
            value=dict(rate=math.expm1(continuous),continuous_rate=continuous,date=str(row["TIME_PERIOD"]),currency="EUR",source=url,
                       methodology="ECB euro-area AAA 10Y spot rate, continuous percent /100 converted with exp(r)-1 to an effective annual CAPM proxy")
        else:
            try:
                value=self.treasury_rate(currency)
                _validate_rf(value)
            except (requests.RequestException, ET.ParseError, ValueError):
                try:
                    value=self.fred_treasury_rate()
                except (requests.RequestException, ValueError, KeyError):
                    import yfinance as yf
                    history=yf.Ticker("^TNX").history(period="5d",timeout=10)
                    if history.empty:
                        raise ValueError("Sin Rf observado utilizable; proporciona el supuesto manual")
                    value=dict(rate=float(history["Close"].iloc[-1])/100,date=str(history.index[-1])[:10],currency="USD",
                        source="https://finance.yahoo.com/quote/%5ETNX/",methodology="Yahoo ^TNX, yield 10Y en porcentaje /100. Proxy CAPM, no curva cero",
                        fallback_reason="Treasury XML and FRED DGS10 unavailable or invalid")
        _validate_rf(value)
        self.cache_dir.mkdir(parents=True,exist_ok=True)
        with NamedTemporaryFile(mode="w",encoding="utf-8",dir=self.cache_dir,delete=False,suffix=".tmp") as temp:
            json.dump(value,temp,allow_nan=False);temporary=Path(temp.name)
        temporary.replace(path)
        return value

    def fred_treasury_rate(self):
        """Keyless official FRED CSV; dated 10Y constant-maturity yield proxy."""
        from datetime import timedelta
        since=(datetime.now(timezone.utc).date()-timedelta(days=30)).isoformat()
        url='https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10&cosd='+since
        response=requests.get(url,timeout=self.timeout);response.raise_for_status()
        if len(response.content)>1_000_000:raise ValueError('FRED response too large')
        frame=pd.read_csv(StringIO(response.text),dtype=str)
        if 'DGS10' not in frame or 'observation_date' not in frame:raise ValueError('FRED schema changed')
        frame['yield']=pd.to_numeric(frame['DGS10'],errors='coerce')
        frame=frame.dropna(subset=['yield']).sort_values('observation_date')
        if frame.empty:raise ValueError('FRED has no yield observations')
        row=frame.iloc[-1]
        value=dict(rate=float(row['yield'])/100,date=str(row['observation_date']),currency='USD',
            source='https://fred.stlouisfed.org/series/DGS10',download_url=url,
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            methodology='Federal Reserve H.15 via FRED DGS10, percent /100; 10Y constant-maturity investment-basis yield proxy, not a zero curve',
            fallback_reason='Treasury XML unavailable or invalid')
        _validate_rf(value)
        return value

    def fx_eur(self, currency: str) -> dict:
        if not currency.isalpha() or len(currency) != 3:
            raise ValueError("Código de moneda inválido")
        url = f"https://data-api.ecb.europa.eu/service/data/EXR/D.{currency.upper()}.EUR.SP00.A?lastNObservations=1&format=csvdata"
        r = requests.get(url, timeout=self.timeout)
        r.raise_for_status()
        frame = pd.read_csv(StringIO(r.text))
        if frame.empty:
            raise ValueError("ECB sin FX disponible")
        row = frame.iloc[-1]
        return dict(currency_per_eur=float(row["OBS_VALUE"]), date=str(row["TIME_PERIOD"]), source=url)


def _validate_rf(value):
    days=(datetime.now(timezone.utc).date()-date.fromisoformat(value["date"])).days
    if not math.isfinite(value["rate"]) or not -.1<value["rate"]<1 or not 0<=days<=14:
        raise ValueError("Rf unavailable, future-dated or more than 14 days old; provide an explicit analyst assumption")


def normalize_companyfacts(raw: dict, as_of: str) -> list[dict]:
    date.fromisoformat(as_of)
    namespace = raw.get("facts", {}).get("us-gaap", {})
    selected = {}
    for name, aliases in TAGS.items():
        for tag in aliases:
            units = namespace.get(tag, {}).get("units", {})
            for currency, records in units.items():
                if len(currency) != 3 or not currency.isupper():
                    continue
                for record in records:
                    if not isinstance(record.get('val'),(int,float)) or isinstance(record.get('val'),bool) or not math.isfinite(record['val']):continue
                    try:
                        filed_day=date.fromisoformat(record['filed']);end_day=date.fromisoformat(record['end'])
                        if filed_day<end_day:continue
                    except (ValueError,TypeError,KeyError):continue
                    if record.get("form") not in {"10-K", "10-K/A", "20-F", "20-F/A"} or record.get("filed", "9999") > as_of or record.get("end", "9999") > as_of:
                        continue
                    if name not in INSTANT:
                        if not record.get("start"):
                            continue
                        try:days = (date.fromisoformat(record["end"])-date.fromisoformat(record["start"])).days
                        except (ValueError,TypeError,KeyError):continue
                        if not 330 <= days <= 380:
                            continue
                    key = (record["end"], currency)
                    current = selected.setdefault(key, {}).get(name)
                    # Later available filing wins; preferred alias breaks ties.
                    rank = (record["filed"], -aliases.index(tag))
                    if current is None or rank > current["_rank"]:
                        selected[key][name] = dict(value=record["val"], filed=record["filed"], tag=tag,source='SEC XBRL',period=record['end'],currency=currency,unit='currency',
                            accession=record.get("accn"), start=record.get("start"), _rank=rank)
    result = []
    for (end, currency), values in sorted(selected.items(), reverse=True):
        if "revenue" not in values:
            continue
        debt_keys=('long_term_debt_current','long_term_debt_noncurrent','short_term_borrowings')
        if all(k in values and values[k]['value']>=0 for k in debt_keys):
            components=[values[k] for k in debt_keys]
            if components[0].get('accession') and len({(c.get('accession'),c['filed']) for c in components})==1:
                values['debt']=dict(components[0],value=sum(c['value'] for c in components),
                    tag='DERIVED: LongTermDebtCurrent + LongTermDebtNoncurrent + ShortTermBorrowings',
                    derivation='Same-filing observed components; includes no assumed zero for missing debt')
        result.append(dict(period=end, currency=currency, source="SEC XBRL", values={k: {n: v for n, v in r.items() if n != "_rank"} for k, r in values.items()}))
    return result[:16]
