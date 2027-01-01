"""Observed portfolio valuations, cash and aligned market references."""
from datetime import timedelta, timezone

import numpy as np

from finding_alphas.research.outcomes import DEFAULT_BENCHMARK
from finding_alphas.research.risk import SESSIONS_PER_YEAR
from .accounting import TRADE_CASH_SQL
from .actions import dividend_receivables
from .marks import marked_lots, nav_document


EXTERNAL_FLOWS = ("DEPOSIT", "WITHDRAWAL", "TRANSFER", "CAPITAL_ADJUSTMENT")
MIN_VOLATILITY_INTERVALS = 5
MIN_RATIO_INTERVALS = 21


def balances(cash, holdings, *, available, complete):
    return dict(cash_cents=cash, holdings_cents=holdings, available_cash_cents=available,
                total_value_cents=cash+holdings if cash is not None and holdings is not None else None,
                complete=complete)


def market_comparison(points, prices, *, external):
    common = [p for p in points if p["total_value_cents"] and prices.get(p["date"], 0)>0]
    comparison = dict(symbol=DEFAULT_BENCHMARK, currency="EUR", observations=len(common),
                      points=[], status="EXTERNAL_FLOWS" if external else "INSUFFICIENT_OVERLAP",
                      portfolio_return=None, benchmark_return=None, excess_return=None)
    if external or len(common)<2:
        return comparison
    first, last = common[0], common[-1]
    start, end = first["date"], last["date"]
    base = first["total_value_cents"]
    points = [dict(date=p["date"], portfolio_index=100*p["total_value_cents"]/base,
                   benchmark_index=100*prices[p["date"]]/prices[start]) for p in common]
    portfolio_return = last["total_value_cents"]/base-1
    benchmark_return = prices[end]/prices[start]-1
    return comparison | dict(status="OBSERVED", start=start, end=end, points=points,
                             portfolio_return=portfolio_return, benchmark_return=benchmark_return,
                             excess_return=portfolio_return-benchmark_return)


def portfolio_performance(db, *, clock, days):
    clock = clock.astimezone(timezone.utc)
    end_of_sample = clock.replace(hour=0,minute=0,second=0,microsecond=0)
    with db.transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        account = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
        current = None
        if account:
            nav = nav_document(account,marked_lots(conn),clock,receivables_cents=dividend_receivables(conn))
            current = balances(nav["cash_cents"],nav["observed_holdings_cents"] if not nav["missing"] else None,
                               available=nav["available_cents"],complete=nav["complete"]) | {
                k:nav[k] for k in ("captured_at","oldest_quote","missing","stale","reserved_cents",
                                   "net_nav_cents","dividend_receivables_cents")}
        rows = conn.execute("""
            SELECT DISTINCT ON (day) day, captured_at, initial_cents, nav_cents,
                   available_cents, cash_cents, holdings_cents
            FROM (
                SELECT (captured_at AT TIME ZONE 'UTC')::date AS day, captured_at, at,
                  (document->>'initial_cents')::bigint AS initial_cents,
                  (document->>'net_nav_cents')::bigint AS nav_cents,
                  (document->>'cash_cents')::bigint AS cash_cents,
                  coalesce((document->>'available_cents')::bigint,
                      CASE WHEN document ? 'cash_cents' AND document ? 'reserved_cents'
                        THEN greatest(0,(document->>'cash_cents')::bigint-(document->>'reserved_cents')::bigint) END) AS available_cents,
                  (document->>'observed_holdings_cents')::bigint AS holdings_cents
                FROM paper_nav CROSS JOIN LATERAL
                  (SELECT coalesce((document->>'captured_at')::timestamptz,at) AS captured_at) capture
                WHERE at >= %s AND at < %s AND document->>'complete'='true'
            ) snapshots WHERE nav_cents > 0 AND captured_at < %s
            ORDER BY day,captured_at DESC,at DESC
        """, (end_of_sample-timedelta(days=days),end_of_sample,end_of_sample)).fetchall()
        if not rows:
            return dict(status="NO_COMPLETE_VALUATIONS",days=days,points=[],current=current,
                        benchmark=market_comparison([],{},external=False))
        first,last = rows[0],rows[-1]
        anchor, end = first["captured_at"],last["captured_at"]
        reference = conn.execute("""
            SELECT document->'prices' AS prices FROM evaluation_capture
            WHERE symbol=%s AND at<=%s AND document->>'base_currency'='EUR'
            ORDER BY at DESC,id DESC LIMIT 1
        """, (DEFAULT_BENCHMARK,clock)).fetchone()
        activity = conn.execute(f"""
            SELECT count(*) FILTER(WHERE kind='BUY') AS buys, count(*) FILTER(WHERE kind='SELL') AS sells,
                   coalesce(sum(CASE WHEN kind='BUY' THEN ({TRADE_CASH_SQL})
                                     WHEN kind='SELL' THEN -({TRADE_CASH_SQL}) END),0) AS net_deployed_cents,
                   coalesce(sum((payload->>'fees_cents')::bigint) FILTER(WHERE kind IN ('BUY','SELL')),0) AS fees_cents,
                   count(*) FILTER(WHERE kind=ANY(%s)) AS external_flows
            FROM paper_event WHERE at>%s AND at<=%s
        """, (list(EXTERNAL_FLOWS),anchor,end)).fetchone()

    external = bool(activity["external_flows"] or len({row["initial_cents"] for row in rows})>1)
    capital = first["nav_cents"]
    points = [balances(row["cash_cents"],row["holdings_cents"],available=row["available_cents"],complete=True)
              | dict(date=str(row["day"]),nav_cents=row["nav_cents"],
                     cash_reference_cents=None if external else capital) for row in rows]
    values = np.asarray([row["nav_cents"] for row in rows],dtype=float)
    daily = {point["date"]:point["nav_cents"] for point in points}
    prices = (reference or {}).get("prices") or {}
    sessions = sorted(day for day,value in prices.items() if points[0]["date"]<=day<=points[-1]["date"] and value>0)
    calendar = DEFAULT_BENCHMARK if sessions else "WEEKDAYS"
    if not sessions:
        sessions = [str(first["day"]+timedelta(days=i)) for i in range((last["day"]-first["day"]).days+1)
                    if (first["day"]+timedelta(days=i)).weekday()<5]
    daily_returns = np.asarray([daily[b]/daily[a]-1 for a,b in zip(sessions,sessions[1:]) if a in daily and b in daily])
    n = len(daily_returns)
    volatility = float(np.std(daily_returns,ddof=1)*np.sqrt(SESSIONS_PER_YEAR)) if not external and n>=MIN_VOLATILITY_INTERVALS else None
    basis = dict(cash_rate=0.,calendar=calendar,intervals=n,expected_intervals=max(0,len(sessions)-1),
                 observations=len(points),short_sample=n<MIN_RATIO_INTERVALS)
    stock_exposures = [row["holdings_cents"]/row["nav_cents"] for row in rows if row["holdings_cents"] is not None]
    metrics = dict(latest_nav_cents=last["nav_cents"],available_cash_cents=last["available_cents"],
                   average_equity_weight=float(np.mean(stock_exposures)) if stock_exposures else None,
                   equity_weight=last["holdings_cents"]/last["nav_cents"] if last["holdings_cents"] is not None else None,
                   volatility=volatility,sharpe_zero=float(daily_returns.mean()*SESSIONS_PER_YEAR/volatility)
                   if n>=MIN_RATIO_INTERVALS and volatility else None,
                   max_drawdown=float(np.min(values/np.maximum.accumulate(values)-1)) if not external and len(values)>1 else None,
                   profitable_intervals=float(np.mean(daily_returns>0)) if not external and n else None,
                   net_return=last["nav_cents"]/capital-1 if not external and len(values)>1 else None,
                   excess_cash_cents=last["nav_cents"]-capital if not external and len(values)>1 else None)
    return dict(status="EXTERNAL_FLOWS" if external else "OBSERVED",days=days,through=end,
                current=current,points=points,basis=basis,metrics=metrics,
                benchmark=market_comparison(points,prices,external=external),
                activity={k:int(v) for k,v in activity.items()})
