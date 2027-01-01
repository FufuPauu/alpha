"""Independent append-only outcome collection; no ledger or analysis mutations."""
from bisect import bisect_left
from datetime import date, timedelta, timezone
from hashlib import sha256

from finding_alphas.db import Jsonb, now
from finding_alphas.adapters.providers import SUBUNITS
from .service import canonical
from .evaluation import evaluate_frozen, evaluate_portfolio_nav


DEFAULT_BENCHMARK = "ACWI"


def capture_outcomes(db,providers,history,symbol):
    cutoff = now()
    rows,source = providers.history(symbol,"2y",as_of=cutoff)
    nominal = source.get("currency")
    currency = SUBUNITS.get(nominal,nominal)
    if not rows or not currency:
        raise ValueError("Histórico de resultados sin moneda o cierres verificables.")
    ref = history.write(symbol,source["retrieved_at"],rows)
    scale = 100 if nominal in SUBUNITS else 1
    prices = {r["at"].date():r["adjusted_close"]/scale for r in rows
              if r.get("adjusted_close") and r["adjusted_close"]>0 and r["at"]<=cutoff}
    closes = {r["at"].date():r["close"]/scale for r in rows
              if r.get("close") and r["close"]>0 and r["at"]<=cutoff}
    fx_source = "EUR"
    converted = prices
    execution_prices = closes
    execution_fx = {day:1. for day in closes} if currency=="EUR" else {}
    if currency!="EUR" and prices:
        rates,fx_source = providers.fx_history(currency,min(prices)-timedelta(days=15),max(prices))
        dates = sorted(rates)
        converted = {}
        execution_prices = {}
        for day,price in prices.items():
            index = bisect_left(dates,day)-1
            if index>=0 and (day-dates[index]).days<=7:
                converted[day] = price*float(rates[dates[index]])
                if day in closes:
                    execution_prices[day] = closes[day]*float(rates[dates[index]])
                    execution_fx[day] = float(rates[dates[index]])
    if not converted:
        raise ValueError("Sin cierres convertibles con FX anterior fechado.")
    document = dict(version="evaluation-capture-2",symbol=symbol,history_ref=ref,
        quotation_currency=currency,base_currency="EUR",source=source,fx_source=fx_source,
        fx_convention="Última referencia publicada en fecha anterior al cierre; antigüedad máxima siete días",
        prices={str(day):price for day,price in sorted(converted.items())},
        execution_prices={str(day):price for day,price in sorted(execution_prices.items())},
        execution_fx={str(day):fx for day,fx in sorted(execution_fx.items())},
        execution_basis="PROVIDER_CLOSE_CORPORATE_BASIS_UNVERIFIED",corporate_actions_complete=False,
        execution_limit="El cierre del proveedor se conserva separado del ajustado; no se certifica como precio histórico as-traded.")
    identifier = sha256(canonical(document).encode()).hexdigest()
    db.execute("INSERT INTO evaluation_capture VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
               (identifier,symbol,now(),Jsonb(document)))
    return dict(symbol=symbol,capture_id=identifier,observations=len(converted),base_currency="EUR")


def evaluate_archive(db,*,as_of=None,benchmark_symbol=DEFAULT_BENCHMARK,horizon=63):
    cutoff = as_of or now()
    with db.transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        # Only the immutable manifest is needed, not every full financial dossier.
        snapshots = conn.execute("""SELECT jsonb_build_object('id',id::text,'symbol',symbol,
            'as_of',snapshot->>'as_of','version',snapshot->>'version',
            'selection_evidence',snapshot->'selection_evidence') AS snapshot
            FROM analysis WHERE as_of<=%s AND snapshot ? 'selection_evidence'
            AND snapshot->'selection_evidence'->>'eligible'='true' ORDER BY as_of,symbol""",(cutoff,)).fetchall()
        totals = conn.execute("""SELECT snapshot->>'version' AS version,count(*) AS total,
            count(*) FILTER(WHERE NOT snapshot ? 'selection_evidence') AS legacy,
            count(*) FILTER(WHERE snapshot->'selection_evidence'->>'eligible'='false') AS ineligible
            FROM analysis WHERE as_of<=%s GROUP BY 1""",(cutoff,)).fetchall()
        captures = conn.execute("""SELECT DISTINCT ON(symbol) symbol,id,at,document FROM evaluation_capture
            WHERE at<=%s ORDER BY symbol,at DESC,id DESC""",(cutoff,)).fetchall()
        navs = conn.execute("""SELECT DISTINCT ON((at AT TIME ZONE 'UTC')::date) at,document
            FROM paper_nav WHERE at<date_trunc('day',%s::timestamptz AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
            AND (document->>'complete')::boolean ORDER BY (at AT TIME ZONE 'UTC')::date,at DESC""",(cutoff,)).fetchall()
        for row in navs:
            row["at"] = row["at"].astimezone(timezone.utc)
        flows = conn.execute("""SELECT EXISTS(SELECT 1 FROM paper_event
            WHERE at<=%s AND kind IN ('DEPOSIT','WITHDRAWAL','TRANSFER','CAPITAL_ADJUSTMENT')) AS present""",(cutoff,)).fetchone()["present"]
    prices,metadata = {},{}
    for row in captures:
        prices[row["symbol"]] = {date.fromisoformat(day):value for day,value in row["document"]["prices"].items()}
        metadata[row["symbol"]] = dict(capture_id=row["id"],captured_at=row["at"].isoformat(),
            base_currency=row["document"]["base_currency"],source=row["document"]["source"],fx_source=row["document"]["fx_source"])
    benchmark = prices.get(benchmark_symbol,{})
    result = evaluate_frozen([r["snapshot"] for r in snapshots],prices,as_of=cutoff,horizon=horizon,
                            benchmark=benchmark,base_currency="EUR",history_metadata=metadata)
    result["archive_coverage"] = dict(versions=totals,snapshots_examined=sum(r["total"] for r in totals),
        legacy_signals_not_reconstructed=sum(r["legacy"] for r in totals),
        frozen_ineligible_signals=sum(r["ineligible"] for r in totals),
        eligible_frozen_signals=len(snapshots),outcome_captures=len(captures))
    result["benchmark"] = dict(symbol=benchmark_symbol,base_currency="EUR",source=metadata.get(benchmark_symbol),
                               status="AVAILABLE" if benchmark else "MISSING_CAPTURE")
    result["portfolio"] = evaluate_portfolio_nav(navs,benchmark,as_of=cutoff,external_flows=flows)
    return result
