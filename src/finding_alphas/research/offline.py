'''Replay injected observations in a separate simulation database.'''
from dataclasses import replace
from hashlib import sha256

from ..adapters.http import SourceError
from ..db import Jsonb, now
from ..market_data.models import Quote
from ..market_data.reconciliation import coherent_years
from ..portfolio.evidence import freeze_selection
from .capital_cost import estimate_capital_cost
from .context import information_audit, research_scope
from .risk import daily_returns, market_signals, metrics
from .security import security_identity
from .valuation import analytics, value_equity
from .service import canonical


def analyze_observations(engine, identifier, symbol, params):
    db, provider = engine.db, engine.providers
    if not db.settings.offline_replay:
        raise ValueError("Se requiere una base de simulación")
    old = db.one("SELECT snapshot FROM analysis WHERE id=%s", (identifier,))
    if old:
        if old["snapshot"]["symbol"] != symbol:
            raise ValueError("Identificador incompatible")
        return old["snapshot"]
    stamp = now()
    listing = db.one("SELECT * FROM instrument WHERE symbol=%s", (symbol,)) or {}
    issuer = dict(lei=symbol[4:],source=listing.get("source_url")) if symbol.startswith("LEI.") else None
    cik = listing.get("cik")
    quote, profile, facts, series, reference = None, {}, [], [], {}
    warnings = ["Simulación aislada con observaciones locales"]
    if not issuer:
        try:
            quote = provider.quote(symbol)
            series, reference = provider.history(symbol,"2y",as_of=stamp)
            ticker, profile = provider.yahoo_profile(symbol)
            if cik:
                facts.extend(provider.sec_facts(cik,stamp.date()))
            facts.extend(provider.yahoo_facts(ticker,stamp.date()))
        except SourceError as exc:
            warnings.append(str(exc))
            row = db.one("SELECT * FROM catalog_quote WHERE symbol=%s",(symbol,))
            if row:
                quote = Quote(symbol,row["price"],row["currency"],row["observed_at"],row["source"],
                              "catalog","catalog",row["retrieved_at"])
    price = float(quote.price) if quote else None
    currency = profile.get("financialCurrency") or (quote.currency if quote else listing.get("currency"))
    shares = profile.get("sharesOutstanding")
    sector = profile.get("sector")
    identity = security_identity(symbol,profile,listing)
    scope = research_scope(profile,sector,issuer_only=bool(issuer),symbol=symbol,listing=listing)
    financial = scope["sector_key"] in {"BANKS","INSURANCE"}
    annual = coherent_years(facts,currency)
    cap = price*shares if price and shares else None
    valuation = dict(status="INCOMPLETE",method="UNAVAILABLE",reason="Cobertura insuficiente",assumptions={})
    if annual and cap and identity["common_equity_model_allowed"] and currency==quote.currency:
        try:
            details = None
            if params.discount_mode=="AUTO":
                rate,details = estimate_capital_cost(profile,annual[0]["values"],cap,
                    provider.riskfree(currency,stamp.date()),financial=financial,as_of=stamp.date(),
                    equity_risk_premium=params.equity_risk_premium,country_premium=params.country_risk_premium)
                params = replace(params,discount_rate=rate)
            valuation = value_equity(annual,price,shares,params,financial=financial,
                                     capital_assumptions=details,sector_key=scope["sector_key"])
        except ValueError as exc:
            valuation["reason"] = str(exc)
    controls = dict(execution_quote_available=False,balance=annual[0]["balance"] if annual else "MISSING",
                    coverage=0,conflicting_fields=[],publication_dated=False,share_basis=None)
    doc = dict(id=str(identifier),symbol=symbol,name=profile.get("longName") or listing.get("name") or symbol,
               version="offline-replay",as_of=stamp.isoformat(),quote=quote.document() if quote else None,
               issuer=issuer,sector=sector,research_scope=scope,security_identity=identity,financial=financial,
               reporting_currency=currency,cik=cik,exchange=listing.get("exchange"),country=listing.get("country"),
               country_basis=listing.get("country_basis"),isin=listing.get("isin"),status=valuation["status"],
               valuation=valuation,metrics=analytics(annual,cap),controls=controls,annual=annual,
               risks=metrics(daily_returns(series).values()),signals=market_signals(series),benchmark=None,
               company=profile | dict(source=listing.get("source_url")),filings=[],fx=None,
               history_ref=engine.history.write(symbol,stamp,series) if series else None,
               market_series=reference,warnings=warnings,sparkline=[])
    doc["information_audit"] = information_audit(doc)
    doc["selection_evidence"] = freeze_selection(doc,{},stamp)
    db.execute("INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,%s,%s,%s,%s)",
               (identifier,symbol,stamp,Jsonb(doc,dumps=canonical),sha256(canonical(doc).encode()).hexdigest()))
    return doc
