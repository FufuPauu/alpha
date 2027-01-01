import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import io
import re
import json
from math import isclose
import zlib
from hashlib import sha256
from urllib.parse import quote as urlquote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from finding_alphas.db import now
from finding_alphas.market_data.models import Observation, Quote, decimal, number, symbol_key
from .http import Http, SourceError


YAHOO = "https://query1.finance.yahoo.com"
SEC_FACTS = "https://data.sec.gov/api/xbrl/companyfacts"
SEC_DIRECTORY = "https://www.sec.gov/files/company_tickers_exchange.json"
NASDAQ_DIRECTORY = "https://www.nasdaqtrader.com/dynamic/SymDir"
ECB = "https://data-api.ecb.europa.eu/service/data/EXR"
FILING_TYPES = {"10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A"}

TAGS = {
    "short_term_investments": ("ShortTermInvestments", "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesCurrent"),
    "gross_profit": ("GrossProfit",),
    "research_development": ("ResearchAndDevelopmentExpense",),
    "stock_compensation": ("ShareBasedCompensation",),
    "interest_expense": ("InterestExpense", "InterestAndDebtExpense"),
    "inventory": ("InventoryNet", "Inventories"),
    "receivables": ("AccountsReceivableNetCurrent", "TradeAndOtherCurrentReceivables"),
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet", "Revenue"),
    "ebit": ("OperatingIncomeLoss", "ProfitLossFromOperatingActivities"),
    "net_income": ("NetIncomeLoss", "ProfitLoss", "ProfitLossAttributableToOwnersOfParent"),
    "pretax_income": ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "ProfitLossBeforeTax"),
    "tax": ("IncomeTaxExpenseBenefit", "IncomeTaxExpenseContinuingOperations"),
    "cfo": ("NetCashProvidedByUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivities"),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment", "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"),
    "depreciation": ("DepreciationDepletionAndAmortization", "DepreciationDepletionAndAmortizationPropertyPlantAndEquipment", "AdjustmentsForDepreciationAndAmortisationExpense"),
    "assets": ("Assets",),
    "liabilities": ("Liabilities",),
    "equity": ("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "Equity"),
    "common_equity": ("StockholdersEquity", "EquityAttributableToOwnersOfParent"),
    "cash": ("CashAndCashEquivalentsAtCarryingValue", "CashAndCashEquivalents"),
    "debt": ("ShortTermDebtAndLongTermDebt", "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentPortion"),
    "debt_current": ("LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"),
    "debt_noncurrent": ("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligationsNoncurrent"),
    "borrowings_short": ("ShortTermBorrowings", "CommercialPaper"),
    "current_debt_total": ("ShortTermDebtCurrent",),
    "current_assets": ("AssetsCurrent", "CurrentAssets"),
    "current_liabilities": ("LiabilitiesCurrent", "CurrentLiabilities"),
    "minorities": ("MinorityInterest", "NoncontrollingInterests"),
    "diluted_shares": ("WeightedAverageNumberOfDilutedSharesOutstanding", "AdjustedWeightedAverageShares"),
    "dividends": ("PaymentsOfDividendsCommonStock", "PaymentsOfDividends", "DividendsPaid"),
}
FLOWS = {"revenue", "ebit", "net_income", "pretax_income", "tax", "cfo", "capex", "depreciation", "diluted_shares", "dividends", "gross_profit", "research_development", "stock_compensation", "interest_expense"}
YAHOO_FIELDS = {
    "income_stmt": {
        "gross_profit": ("Gross Profit",), "research_development": ("Research And Development",),
        "interest_expense": ("Interest Expense",),
        "revenue": ("Total Revenue",), "ebit": ("Operating Income",), "net_income": ("Net Income",),
        "pretax_income": ("Pretax Income",), "tax": ("Tax Provision",), "diluted_shares": ("Diluted Average Shares",),
    },
    "balance_sheet": {
        "short_term_investments": ("Other Short Term Investments",),
        "inventory": ("Inventory",), "receivables": ("Accounts Receivable",),
        "assets": ("Total Assets",), "liabilities": ("Total Liabilities Net Minority Interest",),
        "equity": ("Total Equity Gross Minority Interest",), "common_equity": ("Stockholders Equity",),
        "cash": ("Cash And Cash Equivalents",), "debt": ("Total Debt",),
        "current_debt_total": ("Current Debt And Capital Lease Obligation", "Current Debt"),
        "current_assets": ("Current Assets",), "current_liabilities": ("Current Liabilities",),
        "minorities": ("Minority Interest",),
    },
    "cashflow": {
        "stock_compensation": ("Stock Based Compensation",),
        "cfo": ("Operating Cash Flow",), "capex": ("Capital Expenditure",),
        "depreciation": ("Depreciation And Amortization", "Depreciation Amortization Depletion"),
        "dividends": ("Cash Dividends Paid",),
    },
}
YAHOO_MARKET = {
    "NMS": ("XNAS", "US"), "NGM": ("XNAS", "US"), "NCM": ("XNAS", "US"),
    "NYQ": ("XNYS", "US"), "ASE": ("XASE", "US"), "PCX": ("ARCX", "US"),
    "MCE": ("XMAD", "ES"), "PAR": ("XPAR", "FR"), "GER": ("XETR", "DE"), "LSE": ("XLON", "GB"),
    "AMS": ("XAMS", "NL"), "MIL": ("XMIL", "IT"), "EBS": ("XSWX", "CH"), "STO": ("XSTO", "SE"),
    "CPH": ("XCSE", "DK"), "HEL": ("XHEL", "FI"), "OSL": ("XOSL", "NO"),
    "BRU": ("XBRU", "BE"), "LIS": ("XLIS", "PT"), "VIE": ("XWBO", "AT"),
    "TOR": ("XTSE", "CA"), "VAN": ("XTSX", "CA"), "ASX": ("XASX", "AU"),
    "JPX": ("XTKS", "JP"), "HKG": ("XHKG", "HK"), "SHH": ("XSHG", "CN"),
    "SHZ": ("XSHE", "CN"), "KSC": ("XKRX", "KR"), "KOS": ("XKOS", "KR"),
    "TAI": ("XTAI", "TW"), "NSI": ("XNSE", "IN"), "BSE": ("XBOM", "IN"),
    "SAO": ("BVMF", "BR"), "MEX": ("XMEX", "MX"), "JNB": ("XJSE", "ZA"),
    "WSE": ("XWAR", "PL"), "SES": ("XSES", "SG"), "IST": ("XIST", "TR"),
    "NZE": ("XNZE", "NZ"), "STI": ("XSES", "SG"), "BUE": ("XBUE", "AR"),
    "ICE": ("XICE", "IS"), "TLV": ("XTAE", "IL"), "SET": ("XBKK", "TH"),
    "JKT": ("XIDX", "ID"), "KLS": ("XKLS", "MY"), "ATH": ("XATH", "GR"),
}
YAHOO_REGIONS = tuple("ae ar at au be br ca ch cl cn co cz de dk ee eg es fi fr gb gr hk hu id ie il in is it "
                      "jp kr kw lk lt lv mx my nl no nz pe ph pk pl pt qa ro ru sa se sg sr th tr tw us ve vn za".split())
_NON_COMMON = re.compile(r"\b(warrants?|rights|units?|preferred|preference|debentures?|notes?|depositary shares)\b", re.I)
ISIN_SHAPE = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
GLEIF_RECORDS = "https://api.gleif.org/api/v1/lei-records"
GLEIF_QUERY = {"filter[entity.category]":"GENERAL", "filter[entity.status]":"ACTIVE"}
LEI_SHAPE = re.compile(r"[A-Z0-9]{18}[0-9]{2}")
SUBUNITS = {"GBp":"GBP", "GBX":"GBP", "ZAc":"ZAR", "ILA":"ILS"}
FIGI_MARKET = {
    "US":("","US",None),"SM":(".MC","ES","XMAD"),"LN":(".L","GB","XLON"),
    "GR":(".DE","DE","XETR"),"FP":(".PA","FR","XPAR"),"NA":(".AS","NL","XAMS"),
    "IM":(".MI","IT","XMIL"),"SW":(".SW","CH","XSWX"),"BB":(".BR","BE","XBRU"),
    "PL":(".LS","PT","XLIS"),"AV":(".VI","AT","XWBO"),"SS":(".ST","SE","XSTO"),
    "DC":(".CO","DK","XCSE"),"FH":(".HE","FI","XHEL"),"NO":(".OL","NO","XOSL"),
    "JP":(".T","JP","XTKS"),"HK":(".HK","HK","XHKG"),"AU":(".AX","AU","XASX"),
    "CN":(".TO","CA","XTSE"),"BZ":(".SA","BR","BVMF"),"MM":(".MX","MX","XMEX"),
    "KS":(".KS","KR","XKRX"),"TT":(".TW","TW","XTAI"),"IN":(".NS","IN","XNSE"),
    "SJ":(".JO","ZA","XJSE"),"SP":(".SI","SG","XSES"),
}


def date_or_none(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def sec_observations(payload, cutoff, source):
    result = []
    for taxonomy in ("us-gaap", "ifrs-full"):
        facts = payload.get("facts", {}).get(taxonomy, {})
        for metric, tags in TAGS.items():
            for tag in tags:
                for unit, rows in facts.get(tag, {}).get("units", {}).items():
                    if not ((metric == "diluted_shares" and unit == "shares") or
                            (metric != "diluted_shares" and re.fullmatch("[A-Z]{3}", unit))):
                        continue
                    for row in rows:
                        start, end, filed = (date_or_none(row.get(key)) for key in ("start", "end", "filed"))
                        amount = number(row.get("val"))
                        if amount is None or not end or not filed or not end <= filed <= cutoff:
                            continue
                        if row.get("form") not in FILING_TYPES or not row.get("accn"):
                            continue
                        if metric in FLOWS and (not start or not 330 <= (end - start).days <= 385):
                            continue
                        if metric not in FLOWS and start is not None:
                            continue
                        result.append(Observation(metric, abs(amount) if metric in {"capex", "dividends"} else amount,
                                                  unit, end, start, filed, source, row["accn"], taxonomy, tag))
    return result


def row_from_yahoo(item, source, stamp, *, region=None):
    if item.get("quoteType") != "EQUITY" or not item.get("symbol"):
        return None
    try:
        symbol = symbol_key(item["symbol"])
    except ValueError:
        return None
    name = item.get("longName") or item.get("longname") or item.get("shortName") or item.get("shortname") or symbol
    if re.search(r"\b(?:ETF|FUNDO\s+DE\s+[ÍI]NDICE|EXCHANGE TRADED FUND)\b", name, flags=re.I):
        return None
    mic, market = YAHOO_MARKET.get(item.get("exchange"), (item.get("exchange"), region))
    currency = item.get("currency")
    return dict(symbol=symbol, name=name,security_name=item.get("shortName") or item.get("shortname") or name, exchange=mic, country=market,
                country_basis="LISTING_MARKET" if market else None,
                currency=SUBUNITS.get(currency, currency),
                source_url=source, observed_at=stamp, provider_pe=number(item.get("trailingPE")),
                provider_cap=number(item.get("marketCap")))


def quote_from_screen(item: dict, symbol: str, source: str, retrieved: datetime) -> Quote | None:
    """Parse a timestamped regular-market price in major currency units."""
    amount = number(item.get("regularMarketPrice"))
    timestamp = number(item.get("regularMarketTime"))
    unit = item.get("currency")
    currency = SUBUNITS.get(unit, unit)
    if not amount or amount <= 0 or not timestamp or not isinstance(currency,str) or not re.fullmatch(r"[A-Z]{3}",currency):
        return None
    if not retrieved.timestamp()-7*86400 <= timestamp <= retrieved.timestamp()+90:
        return None
    price = decimal(amount,positive=True)
    if unit in SUBUNITS:
        price /= 100
    return Quote(symbol,price,currency,datetime.fromtimestamp(timestamp,timezone.utc),source,
                 "Yahoo · screener regional","screenerRegularMarketPrice",retrieved)


def gleif_entity(item: dict, retrieved: datetime) -> dict | None:
    """Map a GLEIF record to a searchable legal identifier."""
    lei = item.get("id", "")
    record = (item.get("attributes") or {}).get("entity") or {}
    name = (record.get("legalName") or {}).get("name")
    if not isinstance(lei,str) or not LEI_SHAPE.fullmatch(lei) or not name:
        return None
    return dict(symbol="LEI."+lei, name=name, country=(record.get("legalAddress") or {}).get("country"),
                country_basis="ISSUER_DOMICILE", source_url=GLEIF_RECORDS+"/"+lei, observed_at=retrieved,
                issuer=dict(lei=lei,status=record.get("status"),jurisdiction=record.get("jurisdiction"),
                            registration_id=record.get("registeredAs"),source=GLEIF_RECORDS+"/"+lei))


def completed_chart_bar(stamp: int, meta: dict, cutoff: datetime) -> bool:
    """A Yahoo daily bar starts at the open. Admit a same-day bar only after its regular close."""
    try:
        exchange_zone = ZoneInfo(meta.get("exchangeTimezoneName") or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        exchange_zone = timezone(timedelta(seconds=meta.get("gmtoffset") or 0))
    session_date = datetime.fromtimestamp(stamp, exchange_zone).date()
    cutoff_date = cutoff.astimezone(exchange_zone).date()
    if session_date != cutoff_date:
        return session_date < cutoff_date
    regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    start, end = number(regular.get("start")), number(regular.get("end"))
    return bool(start is not None and end is not None and start <= stamp < end <= cutoff.timestamp())


class Providers:
    def __init__(self, http: Http):
        self.http = http

    def search(self, query):
        if ISIN_SHAPE.fullmatch(query.upper()):
            return self.by_isin(query.upper())
        source = YAHOO + "/v1/finance/search"
        packet = self.http.get("yahoo", source, params={"q": query, "quotesCount": 20, "newsCount": 0}, ttl=900)
        return [row for item in packet.json().get("quotes", [])
                if (row := row_from_yahoo(item, source, packet.retrieved_at))]

    def legal_entities(self, query: str) -> list[dict]:
        """Resolve an LEI or search active general legal entities by name."""
        candidate = query.upper().removeprefix("LEI.")
        exact = LEI_SHAPE.fullmatch(candidate)
        source = GLEIF_RECORDS+"/"+candidate if exact else GLEIF_RECORDS
        params = None if exact else GLEIF_QUERY | {"filter[entity.legalName]":query,"page[size]":25}
        packet = self.http.get("gleif",source,params=params,ttl=24*3600,max_bytes=800_000)
        result = packet.json()["data"]
        items = [result] if exact else result
        return [record for item in items if (record := gleif_entity(item,packet.retrieved_at))]

    def legal_coverage(self) -> dict:
        """Read the number of active general legal entities searchable in GLEIF."""
        packet = self.http.get("gleif",GLEIF_RECORDS,params=GLEIF_QUERY | {"page[size]":1},ttl=24*3600)
        count = int(packet.json()["meta"]["pagination"]["total"])
        return {"entities":count,"source":GLEIF_RECORDS,"as_of":packet.retrieved_at.isoformat()}

    def by_isin(self,isin):
        source = "https://api.openfigi.com/v3/mapping"
        packet = self.http.get("openfigi",source,body=[{"idType":"ID_ISIN","idValue":isin,"marketSecDes":"Equity"}],
                               ttl=30*86400,max_bytes=4_000_000)
        result = packet.json()[0]
        if "error" in result:
            raise SourceError("openfigi","identificador no válido o conexión rechazada")
        rows = {}
        for item in result.get("data",[]):
            code = item.get("exchCode")
            raw = item.get("ticker")
            if code not in FIGI_MARKET or not raw or item.get("marketSector")!="Equity" or item.get("securityType") not in {
                "Common Stock","ADR","GDR","REIT","Preference","Preferred Stock",
            }:
                continue
            suffix,country,mic = FIGI_MARKET[code]
            try:
                ticker = symbol_key((raw.zfill(4) if code=="HK" and raw.isdigit() else raw.replace("/", "-"))+suffix)
            except ValueError:
                continue
            rows[ticker] = dict(symbol=ticker,name=item.get("name") or ticker,exchange=mic,country=country,
                                country_basis="LISTING_MARKET",isin=isin,observed_at=packet.retrieved_at,source_url=source)
        return list(rows.values())

    def nasdaq(self, other=False):
        source = NASDAQ_DIRECTORY + ("/otherlisted.txt" if other else "/nasdaqlisted.txt")
        packet = self.http.get("nasdaq", source, ttl=12*3600)
        records = csv.DictReader(io.StringIO(packet.body.decode("utf-8-sig")), delimiter="|")
        result = []
        exchanges = {"A": "XASE", "N": "XNYS", "P": "ARCX", "Z": "BATS", "V": "IEXG"}
        for item in records:
            raw = item.get("ACT Symbol" if other else "Symbol")
            name = item.get("Security Name")
            if not raw or not name or item.get("Test Issue") != "N" or item.get("ETF") != "N" or _NON_COMMON.search(name):
                continue
            try:
                ticker = symbol_key(raw.replace(".", "-"))
            except ValueError:
                continue
            result.append(dict(symbol=ticker, name=name.split(" - ", 1)[0],security_name=name,
                               exchange=exchanges.get(item.get("Exchange"), "US") if other else "XNAS",
                               country="US", country_basis="LISTING_MARKET", currency="USD",
                               source_url=source, observed_at=packet.retrieved_at))
        if not result:
            raise SourceError("nasdaq", "directorio vacío o esquema desconocido")
        return result

    def edgar_directory(self):
        packet = self.http.get("sec_directory", SEC_DIRECTORY, ttl=7*86400)
        data = packet.json()
        exchanges = {"Nasdaq": "XNAS", "NYSE": "XNYS", "NYSE American": "XASE"}
        result = []
        for values in data["data"]:
            row = dict(zip(data["fields"], values))
            if row["exchange"] not in exchanges:
                continue
            try:
                ticker = symbol_key(row["ticker"].replace(".", "-"))
            except ValueError:
                continue
            result.append(dict(symbol=ticker, name=row["name"], exchange=exchanges[row["exchange"]],
                               currency="USD", country="US", country_basis="LISTING_MARKET", cik=row["cik"],
                               source_url=SEC_DIRECTORY, observed_at=packet.retrieved_at))
        return result

    def screen(self, region, offset, ascending):
        raise SourceError("source_policy", "Solo se permite Financial Hub MCP.")

    def chart(self, symbol, *, span="5d", ttl=120,start=None,end=None,interval="1d",alternate=False):
        symbol = symbol_key(symbol)
        origin = "https://query2.finance.yahoo.com" if alternate else YAHOO
        source = origin + "/v8/finance/chart/" + urlquote(symbol, safe="")
        params={"range": span, "interval": interval, "includePrePost": "false", "events": "div,splits"}
        if start is not None and end is not None:
            params.pop("range")
            params.update(period1=int(datetime.combine(start,datetime.min.time(),timezone.utc).timestamp()),
                period2=int(datetime.combine(end+timedelta(days=1),datetime.min.time(),timezone.utc).timestamp()))
        try:
            packet = self.http.get("yahoo", source, params=params, ttl=ttl,revalidate=ttl<=45)
            rows = packet.json().get("chart", {}).get("result") or []
        except SourceError as exc:
            if alternate or not exc.retry_after:
                raise
            return self.chart(symbol,span=span,ttl=ttl,start=start,end=end,interval=interval,alternate=True)
        except (ValueError,AttributeError) as exc:
            if not alternate:
                return self.chart(symbol,span=span,ttl=ttl,start=start,end=end,interval=interval,alternate=True)
            raise SourceError("yahoo","respuesta de cotización ilegible",retry_after=30) from exc
        if not rows:
            raise SourceError("yahoo", "cotización o histórico indisponible")
        row = rows[0]
        meta = row.get("meta", {})
        if meta.get("symbol", "").upper() != symbol:
            raise SourceError("yahoo", "la identidad de la cotización no coincide")
        return row, meta, source, packet.retrieved_at

    def quote(self, symbol):
        return self._quote(symbol)

    def valuation_quote(self, symbol):
        return self._quote(symbol, use_daily_close=True)

    def _quote(self, symbol, *, use_daily_close=False):
        primary = self._chart_quote(symbol,self.chart(symbol,ttl=20),use_daily_close=use_daily_close)
        if primary.session_open and now()-primary.observed_at>timedelta(minutes=20):
            try:
                alternate = self._chart_quote(symbol,self.chart(symbol,span="1d",interval="1m",ttl=35,alternate=True),intraday=True)
            except SourceError:
                return primary
            if (alternate.currency==primary.currency and alternate.session_start==primary.session_start
                    and alternate.session_open and alternate.observed_at>primary.observed_at):
                return alternate
        return primary

    @staticmethod
    def _chart_quote(symbol, response, *, intraday=False, use_daily_close=False):
        row, meta, source, retrieved_at = response
        price = number(meta.get("regularMarketPrice"))
        stamp = number(meta.get("regularMarketTime"))
        currency = meta.get("currency")
        if meta.get("instrumentType") != "EQUITY" or not price or price <= 0 or not stamp or not currency:
            raise SourceError("yahoo", "cotización fechada de renta variable indisponible")
        observed = datetime.fromtimestamp(stamp, timezone.utc)
        if observed > now() + timedelta(seconds=90):
            raise SourceError("yahoo", "marca de tiempo futura")
        price_scale = 1
        if currency in SUBUNITS:
            currency = SUBUNITS[currency]
            price_scale = 100
        if not re.fullmatch("[A-Z]{3}", currency):
            raise SourceError("yahoo", "unidad de cotización desconocida")
        regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        start, end = number(regular.get("start")), number(regular.get("end"))
        session_open = start<=now().timestamp()<end if start and end and end>start else None
        session_end = datetime.fromtimestamp(end,timezone.utc) if end else None
        exchange_timezone = meta.get("exchangeTimezoneName")
        last_close_date = None
        trade_matches_daily_bar = False
        price_basis = "regularMarketPrice"
        if not intraday and session_open is not None and exchange_timezone:
            try:
                zone = ZoneInfo(exchange_timezone)
                daily = ((row.get("indicators") or {}).get("quote") or [{}])[0]
                bars = zip(row.get("timestamp") or [], daily.get("close") or [])
                latest = max(((t, bar_close) for stamp, close in bars
                              if (t := number(stamp)) is not None and (bar_close := number(close)) is not None
                              and bar_close > 0 and t <= retrieved_at.timestamp()
                              and (session_open or completed_chart_bar(t, meta, retrieved_at))), default=None)
                if latest:
                    bar_date = datetime.fromtimestamp(latest[0], zone).date()
                    matches = isclose(latest[1], price, rel_tol=1e-6)
                    if use_daily_close and not session_open and start and start <= latest[0] < end <= retrieved_at.timestamp():
                        # The daily bar is dated at the open. Use the actual session end for the close.
                        price = price if matches else latest[1]
                        observed = session_end
                        price_basis = "completedDailyClose"
                        last_close_date = bar_date.isoformat()
                    elif matches:
                        trade_matches_daily_bar = bar_date == observed.astimezone(zone).date()
                        if not session_open:
                            last_close_date = bar_date.isoformat()
            except (ValueError, ZoneInfoNotFoundError):
                pass
        unit_price = decimal(price, positive=True)/price_scale
        return Quote(symbol,unit_price,currency,observed,source,"Yahoo Finance",price_basis,
                     retrieved_at,session_open,session_end,datetime.fromtimestamp(start,timezone.utc) if start else None,
                     exchange_timezone,last_close_date,trade_matches_daily_bar)

    def history(self, symbol, span, *, as_of=None,start=None,end=None):
        extra=dict(start=start,end=end) if start is not None and end is not None else {}
        row, meta, source, retrieved = self.chart(symbol, span=span, ttl=3600,**extra)
        cutoff = min(retrieved, as_of) if as_of is not None else retrieved
        indicators = row.get("indicators", {})
        raw = (indicators.get("quote") or [{}])[0]
        adjusted = (indicators.get("adjclose") or [{}])[0].get("adjclose", [])
        series = []
        for index, stamp in enumerate(row.get("timestamp") or []):
            if not completed_chart_bar(stamp, meta, cutoff):
                continue
            fields = {key: number(values[index]) for key, values in raw.items()
                      if key in {"open","high","low","close", "volume"} and isinstance(values,(list,tuple)) and index < len(values)}
            total_return_close = number(adjusted[index]) if index < len(adjusted) else None
            if fields.get("close") and fields["close"] > 0:
                series.append(dict(at=datetime.fromtimestamp(stamp, timezone.utc), close=fields["close"],
                                   adjusted_close=total_return_close if total_return_close and total_return_close > 0 else None,
                                   volume=fields.get("volume"),open=fields.get("open"),high=fields.get("high"),low=fields.get("low")))
        return series, {"source": source, "currency": meta.get("currency"), "retrieved_at": retrieved.isoformat(),
                        "point_in_time_verified": False, "completed_sessions_only": True,
                        "granularity":meta.get("dataGranularity"),"requested_start":str(start) if start else None,
                        "requested_end":str(end) if end else None}

    def fx(self, currency, as_of=None):
        if currency == "EUR":
            return Decimal(1), as_of or now().date(), "EUR"
        if not re.fullmatch("[A-Z]{3}", currency):
            raise ValueError("Moneda no válida.")
        cutoff = as_of or now().date()
        source = f"{ECB}/D.{currency}.EUR.SP00.A"
        if cutoff >= now().date() - timedelta(days=10):
            params = {"format": "csvdata", "lastNObservations": 12}
        else:
            params = {"format": "csvdata", "startPeriod": str(cutoff-timedelta(days=14)), "endPeriod": str(cutoff)}
        packet = self.http.get("ecb", source, params=params, ttl=3600, max_bytes=100_000)
        records = [(day, decimal(item["OBS_VALUE"], positive=True))
                   for item in csv.DictReader(io.StringIO(packet.body.decode("utf-8-sig")))
                   if (day := date_or_none(item.get("TIME_PERIOD"))) and day <= cutoff
                   and (rate := number(item.get("OBS_VALUE"))) and rate > 0]
        if not records:
            raise SourceError("ecb", f"tipo EUR/{currency} no disponible")
        day, units = max(records)
        return Decimal(1)/units, day, source

    def riskfree(self,currency,as_of):
        if currency=="EUR":
            source = "https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y"
            packet = self.http.get("ecb",source,params={"format":"csvdata",
                "startPeriod":str(as_of-timedelta(days=14)),"endPeriod":str(as_of)},ttl=3600,max_bytes=100_000)
            rows = [(day,rate) for item in csv.DictReader(io.StringIO(packet.body.decode("utf-8-sig")))
                    if (day:=date_or_none(item.get("TIME_PERIOD"))) and day<=as_of
                    and (rate:=number(item.get("OBS_VALUE"))) is not None]
            if rows:
                day,rate = max(rows)
                # ECB zero coupon spot is continuously compounded, DCF uses effective annual rates.
                from math import expm1
                return dict(rate=expm1(rate/100),date=str(day),currency=currency,source=source,
                            convention="Spot AAA 10 años; conversión de continuo a efectivo anual")
        elif currency=="USD":
            row,meta,source,retrieved = self.chart("^TNX",span="1mo",ttl=3600)
            closes = (row.get("indicators",{}).get("quote") or [{}])[0].get("close",[])
            values = [(datetime.fromtimestamp(stamp,timezone.utc).date(),number(close))
                      for stamp,close in zip(row.get("timestamp",[]),closes)
                      if datetime.fromtimestamp(stamp,timezone.utc).date()<as_of and number(close) is not None]
            if values:
                day,rate = max(values)
                return dict(rate=rate/100,date=str(day),currency=currency,source=source,
                            convention="Rendimiento Treasury 10 años; proxy nominal")
        raise SourceError("capital",f"Tipo sin riesgo fechado no disponible para {currency}; especifica una tasa de escenario.")

    def corporate_actions(self,symbol,*,full=False):
        row,meta,source,retrieved = self.chart(symbol,span="max" if full else "1mo",ttl=45)
        if meta.get("instrumentType")!="EQUITY" or not meta.get("currency"):
            raise SourceError("yahoo","Eventos corporativos sin identidad o moneda verificadas")
        currency = meta["currency"]
        scale = 100 if currency in SUBUNITS else 1
        currency = SUBUNITS.get(currency,currency)
        events = []
        for group,kind in [("splits","SPLIT"),("dividends","DIVIDEND")]:
            for key,item in (row.get("events",{}).get(group) or {}).items():
                timestamp = number(item.get("date"))
                if timestamp is None:
                    raise SourceError("yahoo","Evento corporativo sin fecha")
                effective = datetime.fromtimestamp(timestamp,timezone.utc)
                document = dict(id=f"yahoo:{symbol}:{kind}:{key}",kind=kind,effective_at=effective.isoformat(),
                                source=source,observed_at=retrieved.isoformat(),currency=currency)
                if kind=="SPLIT":
                    numerator,denominator = number(item.get("numerator")),number(item.get("denominator"))
                    if not numerator or not denominator or numerator<=0 or denominator<=0:
                        raise SourceError("yahoo","Split fuera de dominio")
                    document.update(numerator=str(numerator),denominator=str(denominator))
                else:
                    amount = number(item.get("amount"))
                    if amount is None or amount<0:
                        raise SourceError("yahoo","Dividendo fuera de dominio")
                    document.update(amount=str(Decimal(str(amount))/scale),
                                    date_basis="EX_DATE",payment_at=None)
                events.append(document)
        # Yahoo historical dividends share its current split-adjusted share basis.
        # Restore the amount per share entitled on the ex-date before journal replay.
        for event in events:
            if event["kind"]=="DIVIDEND":
                factor = Decimal(1)
                for split in events:
                    if (split["kind"]=="SPLIT" and split["effective_at"]>event["effective_at"]
                            and datetime.fromisoformat(split["effective_at"])<=retrieved):
                        factor *= Decimal(split["numerator"])/Decimal(split["denominator"])
                event["provider_adjusted_amount"] = event["amount"]
                event["amount"] = str(Decimal(event["amount"])*factor)
                event["share_basis"] = "EX_DATE; restored from provider split-adjusted dividend"
        return sorted(events,key=lambda e:(e["effective_at"],e["kind"]!="SPLIT",e["id"]))

    def fx_history(self,currency,start,end):
        if not re.fullmatch("[A-Z]{3}",currency) or currency=="EUR":
            raise ValueError("Serie FX no válida.")
        source = f"{ECB}/D.{currency}.EUR.SP00.A"
        packet = self.http.get("ecb",source,params={"format":"csvdata","startPeriod":str(start),"endPeriod":str(end)},
                               ttl=12*3600,max_bytes=2_000_000)
        rates = {day:1/rate for item in csv.DictReader(io.StringIO(packet.body.decode("utf-8-sig")))
                 if (day:=date_or_none(item.get("TIME_PERIOD"))) and (rate:=number(item.get("OBS_VALUE"))) and rate>0}
        if not rates:
            raise SourceError("ecb",f"sin histórico de {currency}/EUR")
        return rates,source

    def yahoo_profile(self, symbol):
        raise SourceError("source_policy", "Solo se permite Financial Hub MCP.")

    def filings(self,cik,cutoff):
        source = f"https://data.sec.gov/submissions/CIK{cik:010}.json"
        document = self.http.get("sec",source,ttl=24*3600).json()
        if int(document.get("cik",0))!=cik:
            raise SourceError("sec","identidad del expediente no verificada")
        recent = document.get("filings",{}).get("recent",{})
        rows = []
        allowed = FILING_TYPES | {"DEF 14A","6-K","8-K","10-Q"}
        for form,stamp,accession,filename in zip(*(recent.get(key,[]) for key in
                                                  ("form","filingDate","accessionNumber","primaryDocument"))):
            day = date_or_none(stamp)
            if form in allowed and day and day<=cutoff and re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}",accession):
                url = "https://www.sec.gov/Archives/edgar/data/"+str(cik)+"/"+accession.replace("-","")+"/"
                rows.append(dict(form=form,date=stamp,accession=accession,url=url+urlquote(filename,safe="")))
        special = [next((row for row in rows if row["form"] in category),None)
                   for category in (FILING_TYPES,{"DEF 14A"},{"6-K","8-K"})]
        kept = [row for row in special if row]
        return (kept+[row for row in rows if row not in kept])[:40]

    def resolve_cik(self, symbol, ticker):
        if "." in symbol:
            return None
        try:
            filings = ticker.get_sec_filings() or []
        except Exception:
            return None
        ciks = {int(match.group(1)) for item in filings
                if (match := re.fullmatch(r"https://finance\.yahoo\.com/sec-filing/[A-Z0-9.\-]+/[0-9\-]+_(\d+)",
                                          item.get("edgarUrl", "")))}
        if len(ciks) != 1:
            return None
        cik = ciks.pop()
        source = f"https://data.sec.gov/submissions/CIK{cik:010}.json"
        try:
            verified = self.http.get("sec", source, ttl=7*86400).json()
        except SourceError:
            return None
        return cik if symbol in {s.replace(".", "-") for s in verified.get("tickers", [])} else None

    def sec_facts(self, cik, cutoff):
        source = f"{SEC_FACTS}/CIK{cik:010}.json"
        payload = self.http.get("sec", source, ttl=24*3600).json()
        if int(payload.get("cik", 0)) != cik:
            raise SourceError("sec", "la identidad del emisor no coincide")
        return sec_observations(payload, cutoff, source)

    def yahoo_facts(self, symbol, ticker, profile, cutoff):
        currency = profile.get("financialCurrency")
        if not currency or not re.fullmatch("[A-Z]{3}", currency):
            return []
        # Accounts change more slowly than execution quotes. Keep the public source
        # and original fiscal dates; quotes and current share count remain uncached here.
        db = getattr(self.http,"db",None)
        key = sha256(f"yahoo-annual-v1:{symbol}:{currency}:{cutoff.isoformat()}".encode()).hexdigest()
        if db is not None:
            cached = db.one("SELECT body,retrieved_at FROM source_response WHERE cache_key=%s",(key,))
            if cached and 0<=(now()-cached["retrieved_at"]).total_seconds()<6*3600:
                records = json.loads(zlib.decompress(cached["body"]))
                return [Observation(**(row | {name:date_or_none(row.get(name)) for name in
                    ("period_end","period_start","published_on")})) for row in records]
        source = "https://finance.yahoo.com/quote/" + urlquote(symbol, safe="") + "/financials/"
        result = []
        for table, metrics in YAHOO_FIELDS.items():
            try:
                frame = getattr(ticker, table)
            except Exception as exc:
                raise SourceError("yahoo", f"{symbol} · estados anuales indisponibles", retry_after=60) from exc
            for metric, labels in metrics.items():
                for label in labels:
                    if label not in frame.index:
                        continue
                    for stamp, value in frame.loc[label].items():
                        amount = number(value)
                        if amount is None or stamp.date() > cutoff:
                            continue
                        result.append(Observation(metric, abs(amount) if metric in {"capex", "dividends"} else amount,
                                                  "shares" if metric == "diluted_shares" else currency,
                                                  stamp.date(), None, None, source, None, "yahoo", label))
                    break
        if db is not None and result:
            body = zlib.compress(json.dumps([row.document() for row in result],allow_nan=False).encode(),4)
            db.execute("""INSERT INTO source_response VALUES(%s,%s,%s) ON CONFLICT(cache_key)
                DO UPDATE SET body=excluded.body,retrieved_at=excluded.retrieved_at
                WHERE source_response.retrieved_at<excluded.retrieved_at""",(key,body,now()))
        return result
