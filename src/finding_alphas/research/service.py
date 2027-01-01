from bisect import bisect_left
from dataclasses import replace
from datetime import date,datetime,timedelta
from hashlib import sha256
import json

from finding_alphas.adapters.providers import SUBUNITS
from finding_alphas.db import Jsonb, now, upsert_instruments
from finding_alphas.market_data.models import symbol_key
from finding_alphas.portfolio.liquidity import daily_liquidity
from .risk import daily_returns, market_signals, metrics
from .valuation import ModelInputs, analytics, value_equity
from .context import information_audit, research_scope
from .security import security_identity


RESEARCH_VERSION = "research-3.6-hub"


def canonical(document):
    def normalize(value):
        if isinstance(value,dict):
            return {key:normalize(item) for key,item in value.items()}
        if isinstance(value,list):
            return [normalize(item) for item in value]
        if isinstance(value,float) and value.is_integer():
            return int(value)
        return value
    return json.dumps(normalize(document), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


class Research:
    def __init__(self, db, providers, history, *, financial_hub_dir=None, client=None):
        self.client = client
        self.db = db
        self.providers = providers
        self.history = history
        self.financial_hub_dir = financial_hub_dir

    def analyze(self, identifier, symbol, params: ModelInputs, *, revision_of=None):
        from .hub_inputs import collect, decode
        from .hub_committee import committee
        from .math_approval import review_snapshot
        if self.db.settings.offline_replay:
            from .offline import analyze_observations
            return analyze_observations(self, identifier, symbol_key(symbol), params)
        existing = self.db.one("SELECT snapshot FROM analysis WHERE id=%s", (identifier,))
        if existing:
            if not existing["snapshot"].get("hub_parameters") or existing["snapshot"]["symbol"]!=symbol_key(symbol) or not review_snapshot(existing["snapshot"])["delivery_allowed"]:
                raise ValueError("Análisis no verificable")
            return existing["snapshot"]
        symbol = symbol_key(symbol)
        original = None
        if revision_of:
            row = self.db.one("SELECT snapshot,snapshot_hash FROM analysis WHERE id=%s",(revision_of,))
            original = row["snapshot"] if row else None
            if (not original or original["version"]!="research-3.5-hub" or original["symbol"]!=symbol
                    or original["hub_parameters"]!=vars(params)
                    or sha256(canonical(original).encode()).hexdigest()!=row["snapshot_hash"]
                    or not review_snapshot(original)["delivery_allowed"]):
                raise ValueError("El original no es apto para revisión.")
            observed = datetime.fromisoformat(original["research_started_at"])
            refs = original["financial_hub_mcp"]["captures"]
            captured = datetime.fromisoformat(original["financial_hub_mcp"]["captured_at"])
        else:
            observed = now()
            refs = collect(self.client, self.financial_hub_dir, symbol)
            captured = now()
        from .hub_fx import collect_fx, reference_fx
        from .hub_neural import calibrated, error_patterns
        from .hub_engines import prepare, run
        review = {}
        profile, listing, quote, years, series, filtered = decode(refs, symbol, captured, modern=True, allow_partial=True, sector_models=True, forward_inputs=True, review=review)
        fx_refs = original["fx_lineage"]["captures"] if original else collect_fx(self.client, self.financial_hub_dir, quote.currency)
        fx_stamp = datetime.fromisoformat(original["fx_lineage"]["captured_at"]) if original else now()
        quote_fx = reference_fx(fx_refs, quote.currency, filtered["dates"][-1], fx_stamp)
        validation = calibrated(filtered)
        validation["error_patterns"] = error_patterns(validation)
        from .hub_macro import collect_macro, context
        from .hub_thesis import price_model, thesis
        if original:
            lineage = original["macro_lineage"]
        else:
            cut = now().date()
            macro_refs = collect_macro(self.client,self.financial_hub_dir,quote.currency,cut)
            lineage = dict(cut=str(cut),captures=macro_refs,captured_at=now().isoformat())
        macro = context(lineage,quote.currency)

        def price_only(reason):
            if original:
                raise ValueError(reason)
            from .hub_committee import price_models
            outputs, synthesis = price_models(filtered)
            external = run(prepare(symbol,profile,series,filtered,captured))
            return dict(status="PRICE_ONLY", symbol=symbol, name=profile["longName"], reason=reason,
                        currency=quote.currency, as_of=captured.isoformat(), execution=False,
                        macro=macro,macro_lineage=lineage,neural_validation=validation, external_engines=external, synthesis=synthesis,
                        models={k:v["result"]["estimate"] for k,v in outputs.items()},
                        captures=refs, source="financial-hub-mcp")

        if review.get("block"):
            return price_only(review["block"] + (" " + profile["accounting_error"] if not years else ""))
        if not years:
            return price_only(profile["accounting_error"])
        warnings = ["Histórico ajustado por splits, sin dividendos. La red neuronal se evalúa en sombra."]
        if profile.get("missing_provider_ratios"):
            warnings.append("Ratios auxiliares ausentes en Financial Hub · "+", ".join(profile["missing_provider_ratios"])+
                            ". Se mantienen los controles sobre los estados contables.")
        if profile.get("book_equity_proxy"):
            warnings.append("Patrimonio total y beneficio agregado como aproximaciones. Sin desglose de preferentes. Solo investigación.")
        if profile.get("trimmed_statements"):
            warnings.append("Filas recortadas por Financial Hub en " + ", ".join(profile["trimmed_statements"])
                            + ". Se comprobaron los campos obligatorios. Pueden faltar partidas opcionales.")
        if not quote_fx:
            warnings.append("Sin cambio MCP coincidente con el último cierre. No se asigna capital en EUR.")
        if profile.get("partial_cash_flow"):
            warnings.append("Financial Hub recortó filas de flujo de caja. Se verificaron todas las partidas utilizadas.")
        if not quote.session_open:
            warnings.append("Precio de referencia fuera de sesión. Ejecución bloqueada.")
        if not all(y["published_on"] for y in years):
            warnings.append("Fechas de publicación incompletas. Solo valoración actual.")
        cik = issuer = None
        filings = []
        isin, isin_source = listing.get("isin"), quote.source
        market_currency = currency = quote.currency
        market_price = float(quote.price)
        shares = years[0]["values"]["shares_outstanding"]
        share_basis = "CIERRE FISCAL"
        price_source = dict(currency=currency, source=quote.source, retrieved_at=captured.isoformat())
        series_key = original["history_ref"] if original else self.history.write(symbol,captured,series)
        eur_cap = shares*market_price*float(quote_fx["eur_per_unit"]) if quote_fx else None
        sector = profile.get("sector") or listing.get("sector")
        identity = security_identity(symbol, profile, listing)
        scope = research_scope(profile, sector, issuer_only=bool(issuer), symbol=symbol, listing=listing)
        financial = scope["sector_key"] in {"BANKS", "INSURANCE"}
        if financial!=bool(profile.get("book_equity_proxy")):
            return price_only("Clasificación financiera sin método de valoración conciliado.")
        capital = shares*market_price if shares and market_price>0  else None
        statistics = analytics(years, capital)
        statistics["market_cap_eur"] = eur_cap
        historical_currency = price_source.get("currency")
        historical_rate = None
        if quote_fx and SUBUNITS.get(historical_currency,historical_currency)==quote.currency:
            historical_rate = float(quote_fx["eur_per_unit"])/(100 if historical_currency in SUBUNITS else 1)
        recent_bars = sorted(series,key=lambda row:row["at"])[-20:]
        average_volume, turnover = daily_liquidity([row.get("close") for row in recent_bars],
            [row.get("volume") for row in recent_bars],eur_per_price_unit=historical_rate)
        statistics.update(average_daily_volume_20d=average_volume,daily_turnover_eur=turnover)
        valuation = price_model(params,macro,years,market_price,financial,scope["sector_key"])
        if macro["missing"]:
            warnings.append("Macro incompleta. "+", ".join(macro["missing"]))
        if valuation["status"]!="COMPLETE":
            return price_only(valuation.get("reason","Valoración incompleta"))
        budget = valuation["assumptions"].get("capital_budget",{})
        if budget.get("basis")=="TRADE_PROXY":
            warnings.append("Circulante aproximado con clientes, existencias y proveedores. Faltan partidas para la definición completa.")
        if budget.get("basis")=="INSUFFICIENT":
            warnings.append("Sin dos años de circulante comparable. La reinversión depende del ROIC y puede ser muy sensible al crecimiento.")
        if valuation["assumptions"].get("terminal_margin",1)<=0:
            warnings.append("Margen terminal no positivo. La perpetuidad extrapola pérdidas. Revisar la viabilidad del modelo.")
        if params.discount_mode=="AUTO" and valuation["assumptions"]["discount_mode"]!="AUTO":
            warnings.append("No se pudo estimar el coste de capital. Se usa el descuento de escenario.")
        if valuation["price"] <= 0:
            warnings.append("Valor residual no positivo. La cifra mide el déficit del modelo por acción. "
                            "No representa un precio negociable ni una pérdida superior al capital invertido.")
        if scope["asset_type"] not in {"EQUITY", "PRIVATE"} or (not issuer and not identity["common_equity_model_allowed"]):
            valuation = dict(status="INCOMPLETE", method="ASSET_SPECIFIC_REQUIRED",
                             reason=scope["asset_method"] if identity["common_equity_model_allowed"] else
                             "Derecho cotizado incompatible o sin verificar: "+", ".join(identity["blockers"]), assumptions={})
        if valuation["status"]!="COMPLETE":
            return price_only(valuation["reason"])
        if quote is None:
            valuation["reason"] = "Cotización comparable por verificar. El dossier conserva los datos observados."
        if valuation.get("price") is not None and valuation["price"] > 0 and market_price > 0:
            statistics["margin_of_safety"] = 1-market_price/valuation["price"]
        if statistics.get("roic") is not None:
            statistics["roic_spread"] = statistics["roic"]-valuation["assumptions"]["discount_rate"]
        current = years[0] if years else {}
        indicator_keys = (["price_earnings","price_book","roe","revenue_growth","net_margin","debt_to_equity"] if financial else
                          ["price_earnings","price_book","roe","revenue_growth","cfo_margin","operating_margin",
                           "fcf_margin","roic","roiic_5y","fcf_conversion"])
        indicators = [statistics.get(key) for key in indicator_keys]
        controls = {
            "balance": current.get("balance", "MISSING"),
            "conflicting_fields": sorted({metric for row in current.get("disagreements", []) if row["accession"] is None
                                            for metric in row["metrics"]}),
            "coverage": sum(value is not None for value in indicators)/len(indicators),
            "coverage_indicators":indicator_keys,
            "fiscal_age_days": ((observed.date() - date.fromisoformat(current["period_end"])).days
                                if current else None),
            "share_basis": share_basis if shares else None,
            "publication_dated": bool(current.get("published_on")),
            "working_capital_observed": valuation.get("assumptions", {}).get("working_capital_basis") == "OBSERVED",
            "sector_identified": bool(sector),
            "execution_quote_available": bool(quote.session_open),
        }
        returns = daily_returns(series)
        benchmark = None
        clean_series = [dict(row, adjusted_close=100.0) for row in series]
        for i,r in enumerate(filtered["model_values"],1):
            clean_series[i]["adjusted_close"]=clean_series[i-1]["adjusted_close"]*(1+r)
        price_scale = 100 if price_source.get("currency") in {"GBp","GBX","ZAc","ILA"} else 1
        snapshot = dict(id=str(identifier), symbol=symbol, name=profile.get("longName") or listing.get("name") or symbol,
                        as_of=observed.isoformat(), version=RESEARCH_VERSION, quote=quote.document() if quote else None, fx=quote_fx,
                        research_scope=scope,
                        security_identity=identity,
                        sector=sector, financial=financial, reporting_currency=currency,
                        cik=cik, exchange=profile["mic"], country=listing.get("country"),
                        country_basis=listing.get("country_basis"), isin=isin,isin_source=isin_source,
                        status=valuation["status"], valuation=valuation, metrics=statistics,
                        liquidity_basis="MEAN_DAILY_CLOSE_TIMES_VOLUME_AT_QUOTE_FX",
                        controls=controls, annual=years, risks=metrics(returns.values()), signals=market_signals(clean_series),
                        benchmark=benchmark,company=profile | dict(source=quote.source),filings=filings,
                        issuer=issuer,
                        history_ref=series_key, market_series=price_source, warnings=warnings,
                        sparkline=[dict(date=row["at"].date().isoformat(),close=row["close"]/price_scale,volume=row["volume"])
                                   for row in series[-125:]])
        snapshot.update(data_source_policy="FINANCIAL_HUB_MCP_ONLY",
                        financial_hub_mcp=dict(captures=refs, captured_at=captured.isoformat()),
                        research_started_at=observed.isoformat(),filter_trace=filtered)
        snapshot["neural_validation"] = validation
        snapshot["macro_lineage"] = lineage
        snapshot["macro"] = macro
        snapshot["thesis"] = thesis(valuation,params,macro,years,market_price,financial,scope["sector_key"])
        snapshot["fx_lineage"] = dict(captures=fx_refs, captured_at=fx_stamp.isoformat())
        snapshot["hub_parameters"] = vars(params)
        snapshot["external_engines"] = original["external_engines"] if original else run(prepare(symbol,profile,series,filtered,captured))
        if original:
            snapshot["revision_of"] = original["id"]
            snapshot["recalculated_at"] = now().isoformat()
            warnings.append("Recalculado con las capturas y los seis resultados de motores del informe original. Se conserva la fecha de los datos.")
        for name,result in snapshot["external_engines"]["results"].items():
            if name not in snapshot["external_engines"]["completed"]:
                warnings.append(f"{name}: {result['status']}. Sin voto operativo.")
        snapshot["information_audit"] = information_audit(snapshot)
        prior = self.db.one("""SELECT snapshot,snapshot_hash FROM analysis WHERE symbol=%s
            AND snapshot->>'version'=%s AND as_of<%s ORDER BY as_of DESC LIMIT 1""",(symbol,RESEARCH_VERSION,observed))
        checkpoint = None
        if original:
            checkpoint = original["neural_checkpoint"]
        elif prior and isin:
            old = prior["snapshot"]
            if (old.get("isin")==isin and old.get("reporting_currency")==currency
                    and sha256(canonical(old).encode()).hexdigest()==prior["snapshot_hash"]
                    and review_snapshot(old)["delivery_allowed"]):
                state = old["pre_delivery_audit"]["independent_models"]["neural"]["result"]
                if state["trained_through"] in filtered["dates"][62:]:
                    checkpoint = {k:state[k] for k in ("trained_through","weights","examples","loss_sum","baseline_sum")}
                    checkpoint.update(parent_analysis=old["id"],parent_hash=prior["snapshot_hash"])
        snapshot["neural_checkpoint"] = checkpoint
        snapshot["pre_delivery_audit"] = committee(filtered,valuation,years,checkpoint)
        available = datetime.fromisoformat(original["as_of"]) if original else now()
        snapshot["as_of"] = available.isoformat()
        gate = review_snapshot(snapshot)
        if not gate["delivery_allowed"]:
            raise ValueError("Revisión matemática: "+str([x["code"] for x in gate["checks"] if x["status"]!="PASS"]))
        from .intelligence import business_state
        from .long_value import long_value
        from .memorandum import investment_memo
        from finding_alphas.portfolio.evidence import freeze_selection
        from .shadow import shadow_research
        from .quant import valuation_diagnostics
        filters = (self.db.one("SELECT value FROM app_config WHERE key='paper_filters'") or {}).get("value",{})
        snapshot["business_state"]=business_state(snapshot,peers=[])
        snapshot["long_horizon_value"]=long_value(snapshot)
        snapshot["investment_memo"]=investment_memo(snapshot,filters)
        snapshot["selection_evidence"] = freeze_selection(snapshot, filters, available)
        snapshot["shadow_analysis"] = shadow_research(snapshot)
        snapshot["quant_diagnostics"] = valuation_diagnostics(snapshot)
        signature = sha256(canonical(snapshot).encode()).hexdigest()
        with self.db.transaction() as conn:
            conn.execute("""
                INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash) VALUES(%s,%s,%s,%s,%s)
                ON CONFLICT (id) DO NOTHING
            """, (identifier,symbol,available,Jsonb(snapshot,dumps=canonical),signature))
            if original:
                return conn.execute("SELECT snapshot FROM analysis WHERE id=%s", (identifier,)).fetchone()["snapshot"]
            stamp = {"symbol":symbol,"name":snapshot["name"],"exchange":profile["mic"],
                     "country":listing.get("country"),"country_basis":listing.get("country_basis"),
                     "cik":cik,"isin":isin,"sector":sector,"currency":market_currency or listing.get("currency"),
                     "source_url":listing.get("source_url") or (quote.source if quote else snapshot["company"]["source"]),
                     "observed_at":observed}
            upsert_instruments(conn, [stamp])
            conn.execute("UPDATE instrument SET last_researched_at=%s WHERE symbol=%s", (observed,symbol))
            return conn.execute("SELECT snapshot FROM analysis WHERE id=%s", (identifier,)).fetchone()["snapshot"]

    def price_panel(self, symbols, span):
        prices, sources = {}, {}
        cutoff = now()
        for symbol in symbols:
            series, source = self.providers.history(symbol, span, as_of=cutoff)
            currency = source.get("currency")
            if not currency:
                raise ValueError(f"Moneda de {symbol} sin verificar.")
            sources[symbol] = source
            prices[symbol] = {row["at"].date():row["adjusted_close"] for row in series
                              if row["at"] < cutoff and row["adjusted_close"] and row["adjusted_close"]>0}
        if any(not rows for rows in prices.values()):
            raise ValueError("Faltan cierres ajustados para uno de los instrumentos.")
        currencies = {item["currency"] for item in sources.values()}
        if len(currencies)==1:
            return prices,sources
        subunits = {"GBp":"GBP","GBX":"GBP","ZAc":"ZAR","ILA":"ILS"}
        first = min(min(rows) for rows in prices.values())
        last = max(max(rows) for rows in prices.values())
        fx = {currency:self.providers.fx_history(currency,first-timedelta(days=10),last)
              for currency in {subunits.get(c,c) for c in currencies}-{"EUR"}}
        for symbol, rows in prices.items():
            nominal = sources[symbol]["currency"]
            currency = subunits.get(nominal,nominal)
            unit = 100 if nominal in subunits else 1
            if currency=="EUR":
                continue
            rates, source = fx[currency]
            dates = sorted(rates)
            converted = {}
            for day,value in rows.items():
                index = bisect_left(dates,day)-1
                if index>=0 and (day-dates[index]).days<=7:
                    converted[day] = value/unit*rates[dates[index]]
            prices[symbol] = converted
            sources[symbol] |= {"fx_source":source,"currency_base":"EUR",
                                "fx_convention":"Último tipo publicado en fecha anterior al cierre"}
        return prices, sources

    def reused(self, symbol, minutes=240):
        return self.db.one("SELECT id FROM analysis WHERE symbol=%s AND as_of >= %s AND snapshot->>'version'=%s ORDER BY as_of DESC LIMIT 1",
                           (symbol, now()-timedelta(minutes=minutes), RESEARCH_VERSION))
