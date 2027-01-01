from datetime import datetime, timedelta
from decimal import Decimal

from finding_alphas.db import Jsonb, now
from finding_alphas.market_data.identity import listing_isin
from .accounting import ledger_balances
from .ledger import cents
from .quotes import bounded_held_reference, planning_quote_reason


def marked_lots(conn):
    return conn.execute("""
        SELECT l.*,m.document AS mark,i.isin,e.at AS opened_at,e.payload->>'execution' AS entry_execution
        FROM paper_lot l LEFT JOIN paper_mark m USING(symbol)
        LEFT JOIN instrument i ON i.symbol=l.symbol LEFT JOIN paper_event e ON e.id=l.id AND e.kind='BUY'
        ORDER BY l.symbol,l.id
    """).fetchall()


def nav_document(account,lots,clock,*,receivables_cents=0):
    total = holdings = unrealized = 0
    oldest = None
    positions, stale, missing = [], [], []
    reference_buffers = {}
    references = {}
    valued_units = {}
    for lot in lots:
        mark = lot.get("mark") or {}
        quote = mark.get("quote") or {}
        if (isin := listing_isin(lot)) and mark.get("unit_eur") and mark.get("status")=="OBSERVED" and not planning_quote_reason(mark,clock):
            observed = datetime.fromisoformat(quote["observed_at"])
            if isin not in references or observed>references[isin][0]:
                references[isin] = observed,lot["symbol"],mark
    for row in lots:
        mark = row.get("mark") or {}
        quote = mark.get("quote") or {}
        native_quote = quote
        reference_symbol = None
        isin = listing_isin(row)
        reference = references.get(isin)
        if (reference and reference[1]!=row["symbol"] and mark.get("status")!="CORPORATE_ACTION_PENDING"
                and (mark.get("status")!="OBSERVED" or planning_quote_reason(mark,clock))):
            _,reference_symbol,mark = reference
            quote = mark["quote"]
        age = None
        amount = None
        stamp = quote.get("observed_at")
        if mark.get("unit_eur") and stamp and mark.get("status")!="CORPORATE_ACTION_PENDING":
            observed = datetime.fromisoformat(stamp)
            age = (clock-observed).total_seconds()
            if -90<=age<=7*86400:
                symbol = row["symbol"]
                unit = Decimal(mark["unit_eur"])
                previous = valued_units.get(symbol,0)
                valued_units[symbol] = previous+row["units"]
                amount = cents(unit*valued_units[symbol])-cents(unit*previous)
                if reference_symbol or planning_quote_reason(mark,clock) or mark.get("status")!="OBSERVED":
                    stale.append(symbol)
                    if reference_symbol or bounded_held_reference(mark,clock):
                        # Reserve a 10% shock on the reference and cap combined
                        # reference exposure at 10% of net NAV.
                        reference_buffers[symbol] = reference_buffers.get(symbol,0)+amount
                oldest = min(oldest,observed) if oldest else observed
        if amount is None:
            missing.append(row["symbol"])
        else:
            holdings += amount
            unrealized += amount-row["cost_cents"]
        positions.append(dict(symbol=row["symbol"],units=row["units"],value_cents=amount,cost_cents=row["cost_cents"],
                              opened_at=row["opened_at"].isoformat() if row.get("opened_at") else None,
                              entry_execution=row.get("entry_execution"),
                              unrealized_cents=amount-row["cost_cents"] if amount is not None else None,
                              quote=quote or None,fx=mark.get("fx"),quote_age_seconds=age,
                              isin=isin,reference_symbol=reference_symbol,native_quote=native_quote or None,
                              status="CROSS_LISTING_REFERENCE" if reference_symbol else
                              "MISSING" if amount is None else "STALE" if row["symbol"] in stale else
                              "SESSION" if quote.get("session_open") else "LAST_CLOSE"))
        total += row["cost_cents"]
    nav = account["cash_cents"]+holdings+receivables_cents if not missing else None
    net_nav = nav-account["reserve_cents"] if nav is not None else None
    reference_buffers = {symbol:(value+9)//10 for symbol,value in reference_buffers.items()}
    reference_buffer = sum(reference_buffers.values())
    allocation_ready = (not missing and not set(stale)-set(reference_buffers)
                        and bool(net_nav and net_nav>0) and reference_buffer*100<=net_nav)
    initial = account["initial_cents"]
    return dict(
        cash_cents=account["cash_cents"],reserved_cents=account["reserve_cents"],observed_holdings_cents=holdings,
        dividend_receivables_cents=receivables_cents,receivables_spendable=False,
        initial_cents=initial,available_cents=max(0,account["cash_cents"]-account["reserve_cents"]),
        reserve_shortfall_cents=max(0,account["reserve_cents"]-account["cash_cents"]),
        cost_cents=total,nav_cents=nav,unrealized_cents=unrealized if not missing else None,
        net_nav_cents=net_nav,
        net_result_cents=nav-account["reserve_cents"]-initial if nav is not None else None,
        cumulative_return=(nav-account["reserve_cents"])/initial-1 if initial and nav is not None else None,
        oldest_quote=oldest.isoformat() if oldest else None,positions=positions,
        stale=sorted(set(stale)),missing=sorted(set(missing)),market_data="PUBLIC_DELAYED",
        allocation_ready=allocation_ready,reference_buffers=reference_buffers,
        risk_nav_cents=net_nav-reference_buffer if allocation_ready else None,
        captured_at=clock.isoformat(),complete=not missing and not stale,
    )


def portfolio_nav(db,*,persist=False):
    from .actions import dividend_receivables
    clock = now()
    with db.transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        account = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
        if not account:
            return None
        lots = marked_lots(conn)
        document = nav_document(account,lots,clock,receivables_cents=dividend_receivables(conn))
        document["realized_cents"],document["reconciliation"] = ledger_balances(conn,account,document)
        peak = conn.execute("""
            SELECT max((document->>'net_nav_cents')::bigint) AS peak FROM paper_nav
            WHERE (document->>'complete')::boolean
        """).fetchone()["peak"]
        current_peak = document["net_nav_cents"] if document["complete"] else 0
        peak = max(peak or 0,account["initial_cents"],current_peak or 0)
        document["peak_net_nav_cents"] = peak
        document["drawdown"] = document["net_nav_cents"]/peak-1 if document["complete"] and peak else None
        document["risk_drawdown"] = min(0,document["risk_nav_cents"]/peak-1) if document["allocation_ready"] and peak else None
    if persist:
        interval = 60 if lots else 300
        bucket = datetime.fromtimestamp(int(clock.timestamp())//interval*interval,clock.tzinfo)
        db.execute("""
            INSERT INTO paper_nav VALUES(%s,%s) ON CONFLICT(at) DO UPDATE SET document=excluded.document
            WHERE (paper_nav.document->>'captured_at')::timestamptz<=(excluded.document->>'captured_at')::timestamptz
        """,(bucket,Jsonb(document)))
    return document
