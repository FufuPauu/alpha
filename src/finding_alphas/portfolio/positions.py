from collections import defaultdict
from uuid import UUID

from finding_alphas.db import now
from .accounting import TRADE_CASH_SQL
from .marks import marked_lots, nav_document


def closed_positions(db):
    return db.all("""
        WITH sales AS (
            SELECT e.symbol,max(e.at) AS closed_at,count(*) AS sales,
                CASE WHEN count(*) FILTER (WHERE e.payload->>'realized_pnl_cents' IS NULL)=0
                     THEN sum((e.payload->>'realized_pnl_cents')::bigint) END AS realized_cents
            FROM paper_event e WHERE e.kind='SELL'
                AND NOT EXISTS (SELECT 1 FROM paper_lot l WHERE l.symbol=e.symbol)
            GROUP BY e.symbol
        )
        SELECT s.*,coalesce(i.name,s.symbol) AS name FROM sales s LEFT JOIN instrument i USING(symbol)
        ORDER BY closed_at DESC,symbol
    """)


def summarize_positions(nav, instruments, *, aggregate=True):
    """Show a verified share once while retaining the lots by execution market."""
    net_nav = nav["net_nav_cents"]
    by_symbol = defaultdict(list)
    for lot in nav["positions"]:
        by_symbol[lot["symbol"]].append(lot)
    positions = []
    for symbol,lots in by_symbol.items():
        first = lots[0]
        cost = sum(lot["cost_cents"] for lot in lots)
        value = (None if any(lot["value_cents"] is None for lot in lots)
                 else sum(lot["value_cents"] for lot in lots))
        pnl = value-cost if value is not None else None
        instrument = instruments.get(symbol) or {}
        positions.append(dict(
            symbol=symbol,name=instrument.get("name") or symbol,country=instrument.get("country"),
            exchange=instrument.get("exchange"),isin=first.get("isin"),reference_symbol=first.get("reference_symbol"),
            native_quote=first.get("native_quote"),
            opened_at=min((lot["opened_at"] for lot in lots if lot.get("opened_at")),default=None),
            directed_units=sum(lot["units"] for lot in lots if lot.get("entry_execution")=="USER_SCHEDULED_PAPER_BUY"),
            units=sum(lot["units"] for lot in lots),lot_count=len(lots),cost_cents=cost,value_cents=value,
            unrealized_cents=pnl,return_on_cost=pnl/cost if pnl is not None and cost else None,
            nav_weight=value/net_nav if value is not None and net_nav is not None and net_nav>0 else None,
            quote=first["quote"],fx=first["fx"],status=first["status"],
        ))
    if aggregate:
        groups = defaultdict(list)
        for position in positions:
            key = ("ISIN",position["isin"]) if position["isin"] else ("SYMBOL",position["symbol"])
            groups[key].append(position)
        positions = []
        for group in groups.values():
            if len(group)==1:
                positions.append(group[0])
                continue
            primary = max(group,key=lambda row:(row["status"] in {"SESSION","LAST_CLOSE"},
                          (row["quote"] or {}).get("observed_at") or "",row["symbol"]))
            cost = sum(row["cost_cents"] for row in group)
            value = None if any(row["value_cents"] is None for row in group) else sum(row["value_cents"] for row in group)
            pnl = value-cost if value is not None else None
            positions.append(primary | dict(listings=group,units=sum(row["units"] for row in group),
                opened_at=min((row["opened_at"] for row in group if row["opened_at"]),default=None),
                directed_units=sum(row["directed_units"] for row in group),
                lot_count=sum(row["lot_count"] for row in group),cost_cents=cost,value_cents=value,unrealized_cents=pnl,
                return_on_cost=pnl/cost if pnl is not None and cost else None,
                nav_weight=value/net_nav if value is not None and net_nav is not None and net_nav>0 else None,
                status="MISSING" if value is None else "CROSS_LISTING_REFERENCE" if any(row["reference_symbol"] for row in group)
                       else "STALE" if any(row["status"]=="STALE" for row in group) else primary["status"]))
    return sorted(positions,key=lambda row:(
        -(row["cost_cents"] if row["value_cents"] is None else row["value_cents"]),row["symbol"]))


def position_document(db, symbol, *, export=False, include_closed=False):
    from .actions import dividend_receivables
    with db.transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        account = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
        lots = marked_lots(conn)
        position_lots = [lot for lot in lots if lot["symbol"]==symbol]
        if not account or (not position_lots and not include_closed):
            return None
        instrument = conn.execute("SELECT * FROM instrument WHERE symbol=%s",(symbol,)).fetchone()
        clock = now()
        if position_lots:
            nav = nav_document(account,lots,clock,receivables_cents=dividend_receivables(conn))
            position = next(row for row in summarize_positions(nav,{symbol:instrument},aggregate=False) if row["symbol"]==symbol)
        else:
            last_sale = conn.execute("""
                SELECT max(at) AS at FROM paper_event WHERE symbol=%s AND kind='SELL'
            """,(symbol,)).fetchone()["at"]
            if not last_sale:
                return None
            position = dict(symbol=symbol,name=(instrument or {}).get("name") or symbol,units=0,lot_count=0,
                            cost_cents=0,value_cents=0,unrealized_cents=None,return_on_cost=None,nav_weight=0,
                            quote=None,fx=None,status="CLOSED",closed_at=last_sale)
        movements = conn.execute(f"""
            SELECT *,{TRADE_CASH_SQL} AS cash_amount_cents
            FROM paper_event WHERE symbol=%s ORDER BY at DESC,id DESC LIMIT %s
        """,(symbol,None if export else 30)).fetchall()
        realized = conn.execute("""
            SELECT CASE WHEN count(*) FILTER (WHERE payload->>'realized_pnl_cents' IS NULL)=0
                        THEN coalesce(sum((payload->>'realized_pnl_cents')::bigint),0) END AS amount
            FROM paper_event WHERE symbol=%s AND kind='SELL'
        """,(symbol,)).fetchone()["amount"]
        decisions = conn.execute("""
            SELECT d.*,r.at FROM manager_decision d JOIN manager_run r ON r.id=d.run_id
            WHERE d.symbol=%s ORDER BY r.at DESC,r.id DESC LIMIT %s
        """,(symbol,None if export else 1)).fetchall()
        result = dict(mode="PAPER",currency="EUR",captured_at=clock.isoformat(),position=position,
                      instrument=instrument,lots=position_lots,movements=movements,
                      realized_cents=int(realized) if realized is not None else None,
                      latest_decision=decisions[0] if decisions else None)
        if export:
            paper_decisions = conn.execute("""
                SELECT * FROM paper_decision WHERE symbol=%s ORDER BY at DESC,key
            """,(symbol,)).fetchall()
            refs = {lot["analysis_ref"] for lot in position_lots}
            refs.update(event["payload"].get("analysis_id") for event in movements)
            refs.update(row["analysis_id"] for row in decisions+paper_decisions)
            identifiers = []
            for ref in refs:
                try:
                    identifiers.append(UUID(str(ref)))
                except ValueError:
                    continue  # Imported lots can reference an archived analysis by a legacy key.
            analyses = conn.execute("""
                SELECT id,as_of,snapshot_hash,snapshot FROM analysis WHERE id=ANY(%s::uuid[]) ORDER BY as_of DESC,id
            """,(identifiers,)).fetchall()
            result.update(manager_decisions=decisions,paper_decisions=paper_decisions,analyses=analyses)
        return result
