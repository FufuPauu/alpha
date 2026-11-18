"""Yahoo snapshots + optional FRED Rf, atomic TTL cache and controlled degradation.

Never returns synthetic observations. Current statements are not point-in-time
backtest data. All monetary figures stay in reported currency units, not millions.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
import json
import math
import os
import re
import time
import threading
from numbers import Real
import requests
FETCH_SCHEMA='v11'
import numpy as np

_YAHOO_LOCK=threading.RLock()
from valuation.models import DCFAssumptions, DiscountConvention, DataSource


@dataclass
class FetchResult:
    ticker: str
    data: dict = field(default_factory=dict)
    status: str = "ERROR"
    confidence: float = 0.
    observed_at: str = ""
    warnings: list[str] = field(default_factory=list)
    source: str = "Yahoo Finance / yfinance"


class MarketObservationError(ValueError):
    """A reproducible source rejection whose reason must survive degradation."""
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


def _check_instrument(ticker, quote_type=None):
    if ticker.upper().endswith("=F") or str(quote_type or "").strip().upper() == "FUTURE":
        raise MarketObservationError("UNSUPPORTED_CONTINUOUS_FUTURE",
            "Futuros continuos sin calendario de contratos/rollover no soportados por el modelo de acciones; "
            "no se eliminan precios negativos para simular un histórico válido")


def _positive_price(value, field):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real):
        raise MarketObservationError("INVALID_OBSERVED_PRICE", f"{field}: precio observado no numérico")
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise MarketObservationError("INVALID_OBSERVED_PRICE",
            f"{field}: precio observado no positivo o no finito; requiere conciliación, no sustitución silenciosa")
    return value


def _check_observed_payload(ticker, payload):
    _check_instrument(ticker, payload.get("quote_type"))
    _positive_price(payload.get("price"), "price")
    for index, value in enumerate(payload.get("closes") or []):
        _positive_price(value, f"closes[{index}]")
    for index, row in enumerate(payload.get("price_history") or []):
        _positive_price(row.get("close"), f"price_history[{index}].close")


class DataFetcher:
    def __init__(self, cache_dir=".cache/valuation", ttl_seconds=86400, retries=2, provider=None):
        if ttl_seconds <= 0 or not 1 <= retries <= 3:
            raise ValueError("Positive TTL and retries 1..3 required")
        self.cache_dir, self.ttl, self.retries = Path(cache_dir), ttl_seconds, retries
        self.provider = provider

    def fetch(self, ticker: str, *, refresh=False) -> FetchResult:
        ticker = ticker.strip().upper()
        if not re.fullmatch(r"[A-Z0-9^][A-Z0-9.^=\-]{0,24}", ticker):
            raise ValueError("Invalid ticker")
        path = self.cache_dir/(sha256((FETCH_SCHEMA+":"+ticker).encode()).hexdigest()+".json")
        cached = None
        errors = []
        rejection = None
        try:
            _check_instrument(ticker)
        except MarketObservationError as exc:
            return FetchResult(ticker, data=dict(quote_type="FUTURE", rejection=dict(code=exc.code, reason=str(exc))),
                warnings=[f"{exc.code}: {exc}"])
        try:
            cached = FetchResult(**json.loads(path.read_text(encoding="utf-8")))
            _check_observed_payload(ticker, cached.data)
            age = (datetime.now(timezone.utc)-datetime.fromisoformat(cached.observed_at)).total_seconds()
            if cached.ticker != ticker or age < 0:
                cached = None
            elif age < self.ttl and not refresh:
                return cached
        except MarketObservationError as exc:
            errors.append(f"Cache rechazada — {exc.code}: {exc}")
            cached = None
        except (OSError, ValueError, TypeError):
            cached = None
        for attempt in range(self.retries):
            try:
                payload = self.provider(ticker) if self.provider else self._yahoo(ticker)
                _check_observed_payload(ticker, payload)
                result = FetchResult(ticker, payload, "OK", .8, datetime.now(timezone.utc).isoformat(),
                                     ["Snapshot actual; los fundamentales pueden ser revisados. No es histórico PIT."])
                if payload.get("source_warnings"):
                    result.status, result.confidence = "PARTIAL", .55
                    result.warnings.extend(payload["source_warnings"])
                result.warnings.extend(errors)
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.cache_dir, delete=False, suffix=".tmp") as temp:
                    json.dump(result.__dict__, temp, allow_nan=False)
                    temp_path = Path(temp.name)
                temp_path.replace(path)
                return result
            except MarketObservationError as exc:
                errors.append(f"Intento {attempt+1}: {exc.code}: {exc}")
                rejection = dict(code=exc.code, reason=str(exc))
                if exc.code == "UNSUPPORTED_CONTINUOUS_FUTURE":
                    cached = None
                break  # Retrying cannot repair a deterministic instrument/price rejection.
            except Exception as exc:
                errors.append(f"Intento {attempt+1}: {type(exc).__name__}")
                if attempt+1 < self.retries:
                    time.sleep(.3)
        if cached:
            cached.status, cached.confidence = "STALE", .2
            cached.warnings += errors+["Proveedor no disponible: se usa cache caducada, no datos nuevos."]
            return cached
        rejected_data = dict(rejection=rejection) if rejection else {}
        if rejection and rejection["code"] == "UNSUPPORTED_CONTINUOUS_FUTURE":
            rejected_data["quote_type"] = "FUTURE"
        return FetchResult(ticker, data=rejected_data, warnings=errors+["Proveedor no disponible. No se ha sustituido por datos inventados."])

    @staticmethod
    def _yahoo(ticker):
        # Avoid the shared upstream client's cache crossing concurrent analyses.
        with _YAHOO_LOCK:
            return DataFetcher._yahoo_unlocked(ticker)

    @staticmethod
    def _yahoo_unlocked(ticker):
        import yfinance as yf
        stock = yf.Ticker(ticker)
        info = stock.info
        quote_type=str(info.get("quoteType") or ("FUTURE" if ticker.upper().endswith("=F") else "UNSPECIFIED")).upper()
        _check_instrument(ticker, quote_type)
        history = stock.history(period="10y", auto_adjust=True, timeout=15)
        source_warnings, history_rejections = [], []
        history_status = "OK" if not history.empty else "UNAVAILABLE"
        try:
            for index, value in enumerate(history["Close"]):
                _positive_price(value, f"Yahoo adjusted Close[{index}]")
        except (MarketObservationError, KeyError) as exc:
            reason=f"{getattr(exc, 'code', 'MISSING_CLOSE')}: {exc}"
            history_rejections.append(dict(source="Yahoo adjusted history",reason=reason,rows=len(history)))
            source_warnings.append(reason+". Se descarta el histórico completo; se conservan la cotización y los fundamentales válidos por separado.")
            history=history.iloc[:0].copy()
            history_status="REJECTED"
        # An explicitly invalid quote is not the same as an absent quote. Do not
        # hide zero/NaN/inf behind another quote field or the last historical bar.
        quote_prices = {key: _positive_price(info[key], f"Yahoo {key}")
                        for key in ("currentPrice", "regularMarketPrice") if info.get(key) is not None}
        price = quote_prices.get("currentPrice", quote_prices.get("regularMarketPrice"))
        if price is None and not history.empty:
            price = _positive_price(history["Close"].iloc[-1], "Yahoo last adjusted Close")
        income, cashflow, balance = stock.income_stmt, stock.cashflow, stock.balance_sheet
        shared=sorted(set(income.columns)&set(cashflow.columns)&set(balance.columns),reverse=True)
        if shared:
            income,cashflow,balance=(frame.loc[:,shared].copy() for frame in (income,cashflow,balance))
        def latest(frame, *labels):
            for label in labels:
                if label in frame.index:
                    row = frame.loc[label]
                    if len(row):
                        value = float(row.iloc[0])
                        if math.isfinite(value):
                            return value
            return None
        def number(key):
            v = info.get(key)
            return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None
        fundamentals = dict(sector=info.get("sector"), revenue=latest(income, "Total Revenue"),
            ebit=latest(income, "Operating Income", "EBIT"), ebitda=latest(income, "EBITDA"),
            depreciation=latest(cashflow, "Depreciation And Amortization", "Depreciation Amortization Depletion"),
            capex=latest(cashflow, "Capital Expenditure"), cash=number("totalCash"), debt=number("totalDebt"),
            shares=number("sharesOutstanding"), market_cap=number("marketCap"), beta=number("beta"),
            payout_ratio=number("payoutRatio"), dividend_per_share=number("dividendRate"),
            book_value_per_share=number("bookValue"), roe=number("returnOnEquity"), forward_eps=number("forwardEps"),
            current_assets=latest(balance, "Current Assets"), current_liabilities=latest(balance, "Current Liabilities"),
            current_debt=latest(balance, "Current Debt And Capital Lease Obligation", "Current Debt"),
            interest_expense=latest(income, "Interest Expense"), total_assets=latest(balance, "Total Assets"),
            fiscal_period=str(income.columns[0]) if len(income.columns) else None,
            cashflow_period=str(cashflow.columns[0]) if len(cashflow.columns) else None,
            balance_period=str(balance.columns[0]) if len(balance.columns) else None,
            revenue_growth=number("revenueGrowth"))
        labels = {"revenue": (income, ("Total Revenue",)), "ebit": (income, ("Operating Income", "EBIT")),
            "net_income": (income, ("Net Income",)), "gross_profit": (income, ("Gross Profit",)),
            "sga": (income, ("Selling General And Administration",)),
            "operating_cashflow": (cashflow, ("Operating Cash Flow",)), "capex": (cashflow, ("Capital Expenditure",)),
            "depreciation": (cashflow, ("Depreciation And Amortization", "Depreciation Amortization Depletion")),
            "sbc": (cashflow, ("Stock Based Compensation",)), "assets": (balance, ("Total Assets",)),
            "liabilities": (balance, ("Total Liabilities Net Minority Interest",)), "equity": (balance, ("Total Equity Gross Minority Interest","Stockholders Equity")),
            "total_equity": (balance, ("Total Equity Gross Minority Interest",)),
            "parent_equity": (balance, ("Stockholders Equity",)), "minorities": (balance, ("Minority Interest",)),
            "cash": (balance, ("Cash And Cash Equivalents",)), "debt": (balance, ("Total Debt",)),
            "current_assets": (balance, ("Current Assets",)), "current_liabilities": (balance, ("Current Liabilities",)),
            "current_debt": (balance, ("Current Debt And Capital Lease Obligation", "Current Debt")),
            "long_term_debt": (balance, ("Long Term Debt",)), "receivables": (balance, ("Receivables", "Accounts Receivable")),
            "inventory": (balance, ("Inventory",)), "ppe": (balance, ("Net PPE",)),
            "retained_earnings": (balance, ("Retained Earnings",)), "interest": (income, ("Interest Expense",)),
            "diluted_shares": (income, ("Diluted Average Shares",)), "basic_shares": (income, ("Basic Average Shares",)),
            "income_tax":(income,("Tax Provision",)),"pretax_income":(income,("Pretax Income",)),
            "research_and_development":(income,("Research And Development",)),
            "trade_payables":(balance,("Accounts Payable",)),
            "short_term_investments":(balance,("Other Short Term Investments",)),
            "long_term_investments":(balance,("Investments And Advances","Long Term Equity Investment",)),
            "common_equity":(balance,("Common Stock Equity","Stockholders Equity")),
            "common_net_income":(income,("Net Income Common Stockholders","Net Income",))}
        statements = []
        for period in list(income.columns)[:5]:
            values = {}
            for name, (frame, alternatives) in labels.items():
                for label in alternatives:
                    if label in frame.index and period in frame.columns:
                        value = float(frame.loc[label, period])
                        if math.isfinite(value):
                            values[name] = dict(value=abs(value) if name in {"capex", "interest"} else value,
                                                source="Yahoo reported statements", period=str(period)[:10],raw_code=label,
                                                currency=info.get("financialCurrency") or info.get("currency"),unit="shares" if name.endswith("shares") else "currency")
                            break
            if "revenue" in values:
                statements.append(dict(period=str(period)[:10], currency=info.get("financialCurrency") or info.get("currency"), values=values, source="Yahoo current vintage"))
        if statements:
            current = statements[0]["values"]
            # Use a single annual balance period for the operating NWC estimate.
            for field, label in (("cash", "cash"), ("debt", "debt")):
                if label in current:
                    fundamentals[field] = current[label]["value"]
            fundamentals["net_income"] = current.get("net_income", {}).get("value")
            fundamentals["sbc"] = current.get("sbc", {}).get("value")
            fundamentals["reported_quarterly_revenue_growth"]=fundamentals.get("revenue_growth")
            old=statements[1]["values"].get("revenue",{}).get("value") if len(statements)>1 else None
            fundamentals["revenue_growth"]=current["revenue"]["value"]/old-1 if old and old>0 else None
        consensus = dict(source="Yahoo Finance analyst aggregates", target_mean=number("targetMeanPrice"),
                         analyst_count=number("numberOfAnalystOpinions") or 0)
        short = dict(source="Yahoo Finance reported short interest", short_fraction_float=number("shortPercentOfFloat"),
                     days_to_cover=number("shortRatio"))
        return dict(price=price,quote_type=quote_type, currency=info.get("currency"), financial_currency=info.get("financialCurrency") or info.get("currency"), company=info.get("longName", ticker),
                    company_profile=dict(description=info.get("longBusinessSummary"),industry=info.get("industry"),sector=info.get("sector"),
                        website=info.get("website"),employees=info.get("fullTimeEmployees"),country=info.get("country"),city=info.get("city"),
                        source="https://finance.yahoo.com/quote/"+ticker+"/profile/",observed_at=datetime.now(timezone.utc).isoformat()),
                    statements=statements, quote_metadata=dict(source="Yahoo Finance", delayed=True,
                        exchange=info.get("exchange"), quote_time=info.get("regularMarketTime")),
                    fundamentals=fundamentals, closes=history["Close"].astype(float).tolist() if not history.empty else [],
                    price_observed_at=str(history.index[-1]) if not history.empty else None,
                    price_history=[dict(date=str(idx)[:10],close=float(row["Close"]),volume=float(row["Volume"]) if math.isfinite(float(row["Volume"])) else None) for idx,row in history.iterrows()],
                    history_metadata=dict(source="Yahoo adjusted history",adjustment="split/dividend adjusted by provider",period="10y",currency=info.get("currency"),status=history_status),
                    source_warnings=source_warnings,history_rejections=history_rejections,
                    bots={"consensus": consensus, "short": short})

    @staticmethod
    def fred_risk_free(currency="USD"):
        if currency != "USD" or not os.getenv("FRED_API_KEY"):
            return None
        response = requests.get("https://api.stlouisfed.org/fred/series/observations",
            params=dict(series_id="DGS10", api_key=os.environ["FRED_API_KEY"], file_type="json", sort_order="desc", limit=10), timeout=15)
        response.raise_for_status()
        for record in response.json()["observations"]:
            if record["value"] != ".":
                return dict(rate=float(record["value"])/100, date=record["date"], source="FRED DGS10; par-yield Rf proxy, not zero curve", currency="USD")
        return None


def assumptions_from_snapshot(snapshot: FetchResult, *, erp: float, risk_free_rate: float,
                              cost_of_debt: float | None = None) -> tuple[DCFAssumptions, list[str]]:
    if snapshot.status not in {"OK", "STALE"}:
        raise ValueError("No usable observed snapshot")
    d, f = snapshot.data, snapshot.data["fundamentals"]
    statement_policy=d.get("financial_statement_quality",{})
    if statement_policy.get("valuation_allowed") is False:
        raise ValueError("No se emite valoración: estados anuales no utilizables por antigüedad/fecha de la política; conservar datos para revisión o aportar un snapshot manual actualizado")
    if d.get("financial_currency") and d["financial_currency"] != d["currency"]:
        raise ValueError("Moneda de estados distinta de cotización: conciliar FX y ratio ADR antes de valorar; no se mezclan unidades")
    financial=f.get("report_type") in {"banking","insurance"} or str(f.get("sector","")).lower() in {"financials","financial services","financial","finance"}
    required = ("revenue","shares","market_cap","beta") if financial else ("revenue", "ebit", "shares", "market_cap", "cash", "debt", "beta", "depreciation", "capex")
    missing = [key for key in required if f.get(key) is None]
    if missing:
        raise ValueError("Faltan fundamentales: "+", ".join(missing)+". Introducir snapshot manual completo.")
    periods = [f.get(k) for k in ("fiscal_period", "cashflow_period", "balance_period")]
    if len(set(p for p in periods if p is not None)) > 1:
        raise ValueError("Estados financieros con cierres no alineados; conciliar periodos antes de proyectar")
    warnings = ["Crecimiento/margen extrapolados son punto de partida; revisar previsiones.",
                "Deuda contable usada como proxy de valor de mercado; confirmar precio de deuda.",
                "Tipo fiscal 25% estimado; no sustituye la tasa marginal específica del emisor."]
    rev = f["revenue"]
    if rev <= 0:
        raise ValueError("Revenue must be positive")
    growth = f.get("revenue_growth")
    if growth is None:
        raise ValueError("Falta crecimiento de ingresos; requiere supuesto del analista")
    cash=f.get("cash_and_liquid_investments") if f.get("cash_and_liquid_investments") is not None else f.get("cash")
    if financial:nwc=0.
    elif all(f.get(k) is not None for k in ("current_assets", "current_liabilities", "current_debt")):
        nwc = f["current_assets"]-cash-f["current_liabilities"]+f["current_debt"]
    else:
        raise ValueError("Faltan componentes de NWC operativo; completar manualmente")
    if cost_of_debt is None:
        cost_of_debt = risk_free_rate+.02
        warnings.append("Kd estimado como Rf+200bps; no es yield observado ni coste marginal validado.")
    m = DCFAssumptions(company=d["company"], ticker=snapshot.ticker, currency=d["currency"], amount_unit="absolute", source=DataSource.EXTRACT, n_years=5,
        discount=DiscountConvention.YEAR_END, revenue0=rev, growth=np_linspace(growth, .025, 5),
        ebit_margin=[0. if financial else f["ebit"]/rev]*5, da_pct_sales=0. if financial else f["depreciation"]/rev, capex_pct_sales=0. if financial else abs(f["capex"])/rev,
        nwc_pct_sales=nwc/rev, nwc0=nwc, deferred_revenue0=0.,
        rf=risk_free_rate, erp=erp, beta_levered=f["beta"], kd=cost_of_debt,
        equity_value_market=f["market_cap"], debt_value_market=0. if financial else f["debt"], cash=cash or 0., gross_debt=0. if financial else f["debt"],
        lease_pv=0., shares_basic=f["shares"], options_rsu=0., sbc_proceeds=0., market_price=d["price"],
        invested_capital0=(f.get("debt") or 0)+f["market_cap"]-(cash or 0), g_terminal=.02,
        non_operating_assets=0. if financial else (f.get("non_operating_assets") or 0.),
        minorities=0. if financial else (f.get("minorities") or 0.),
        tax_rate=f["effective_tax_proxy"] if f.get("effective_tax_proxy") is not None else .25,
        notes="Units: reported currency, absolute amounts. Leases/minorities/pensions/dilution need analyst review.")
    warnings.append("Arrendamientos, pensiones y dilución no conciliados: comprobar alcance de deuda publicada y bridge con el analista. Las partidas ausentes son supuestos pendientes, no importes observados de cero.")
    if f.get("minorities") is None:warnings.append("Minoritarios sin importe publicado utilizable; el ajuste cero del bridge es un supuesto pendiente de revisión.")
    if f.get("non_operating_assets") is not None:warnings.append("Inversiones financieras a largo plazo tratadas como activos no operativos; revisar liquidez, participadas y potencial doble conteo con EBIT.")
    statements = d.get("statements", [])
    if statements:
        latest = statements[0]["values"]
        book_equity = latest.get("total_equity",latest.get("equity", {})).get("value")
        if book_equity is not None:
            m.invested_capital0 = book_equity+(f.get("debt") or 0)-(cash or 0)-m.non_operating_assets
        warnings.append("NWC e invested capital usan balance anual; comprobar efectivo operativo, deuda y excesos de caja.")
    if financial:
        m.extract_log["scope"]="Financial issuer: FCFF, debt/cash bridge and WACC not applicable to valuation; RI/DDM uses Ke and reported common equity. Zero unused drivers are not reported financial amounts."
        warnings.append(m.extract_log["scope"])
    if f.get("effective_tax_proxy") is not None:
        warnings=[w for w in warnings if "25%" not in w]+["Tipo efectivo histórico como proxy fiscal, no tipo marginal observado; editable por el analista."]
    return m, warnings


def np_linspace(start, end, count):
    return [start+(end-start)*i/(count-1) for i in range(count)]
