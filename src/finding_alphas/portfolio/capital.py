"""Measure unrecovered capital for the current open position in the paper ledger."""

from datetime import datetime
from decimal import Decimal

from .ledger import TAX_TIMEZONE, cents, fifo_allocation, sale_lots, tax_scenario, taxable_profits


MIN_FEE = 50
SLIPPAGE = Decimal(".001")


def trade_amount(unit: Decimal, units: int, *, is_buy: bool) -> tuple[Decimal, int, int]:
    """Apply the simulated adverse price adjustment and round gross and fees once."""
    fill = unit*(1+SLIPPAGE if is_buy else 1-SLIPPAGE)
    gross = cents(fill*units)
    return fill,gross,max(MIN_FEE,(gross+999)//1000)


def affordable_buy_units(unit: Decimal, limit: int, budget_cents: int) -> int:
    """Find the largest whole-share order whose settlement fits the budget."""
    low,high = 0,limit
    while low<high:
        middle = (low+high+1)//2
        _,gross,fee = trade_amount(unit,middle,is_buy=True)
        if gross+fee<=budget_cents:
            low = middle
        else:
            high = middle-1
    return low


def position_capital(conn, symbol: str, lots: list[dict]) -> dict:
    """Walk backward to the last flat position and apply net realized results since then."""
    open_units = sum(lot["units"] for lot in lots)
    remaining = open_units
    net_realized = 0
    paid_dividends = []
    for row in conn.execute("""
        SELECT at,kind,amount_cents,payload FROM paper_event WHERE symbol=%s
        AND kind IN ('BUY','SELL','SPLIT','DIVIDEND') ORDER BY at DESC,id DESC
    """,(symbol,)):
        event = row["payload"]
        if row["kind"] == "SPLIT":
            remaining = Decimal(remaining)*Decimal(event["denominator"])/Decimal(event["numerator"])
            continue
        if row["kind"] == "DIVIDEND":
            if event.get("entitlement_at"):
                paid_dividends.append((datetime.fromisoformat(event["entitlement_at"]),
                                       row["amount_cents"]-int(event.get("incremental_reserve_cents",0))))
            continue
        quantity = event.get("quantity")
        if not isinstance(quantity,int) or quantity <= 0:
            break
        if row["kind"] == "BUY":
            remaining -= quantity
            if remaining == 0:
                net_realized += sum(amount for entitled,amount in paid_dividends if entitled>=row["at"])
                cost = sum(lot["cost_cents"] for lot in lots)
                balance = cost-net_realized
                return {"state":"RECOVERED" if balance<=0 else "AT_RISK","units":open_units,
                        "open_cost_cents":cost,"campaign_net_realized_cents":net_realized,
                        "unrecovered_cents":max(0,balance)}
            if remaining < 0:
                break
        else:
            remaining += quantity
            gain = event.get("realized_pnl_cents")
            reserve = event.get("incremental_reserve_cents")
            if not isinstance(gain,int):
                break
            # Exclude undocumented historical gains from recovery credit. Count losses in full.
            net_realized += min(0,gain) if reserve is None else gain-int(reserve)
    return {"state":"JOURNAL_INCOMPLETE","units":open_units,"unrecovered_cents":None}


def recovery_order(conn, symbol: str, unit: Decimal, clock: datetime, *, lots: list[dict] | None = None) -> tuple[dict,dict | None]:
    """Find the smallest whole-share sale that recovers capital while retaining a share."""
    if lots is None:
        lots = sale_lots(conn,symbol)
    capital = position_capital(conn,symbol,lots)
    return capital,recovery_preview(lots,unit,capital,taxable_profits(conn),clock)


def recovery_preview(lots,unit,capital,profits,clock):
    """Pure capital-recovery calculation shared by live settlement and replay."""
    if capital["state"] != "AT_RISK" or capital["units"] < 2:
        return None
    previous = tax_scenario(profits)
    year = clock.astimezone(TAX_TIMEZONE).year

    def preview(units: int) -> dict:
        _,gross,fees = trade_amount(unit,units,is_buy=False)
        proceeds = gross-fees
        basis = sum(cost for _,_,cost in fifo_allocation(lots,units))
        after = profits | {year:profits.get(year,0)+max(0,proceeds-basis)}
        reserve = tax_scenario(after)-previous
        return dict(units_sold=units,units_remaining=capital["units"]-units,net_proceeds_cents=proceeds,
                    incremental_reserve_cents=reserve,available_proceeds_cents=proceeds-reserve)

    left,right = 1,capital["units"]-1
    required = capital["unrecovered_cents"]
    if preview(right)["available_proceeds_cents"] < required:
        return None
    while left < right:
        middle = (left+right)//2
        if preview(middle)["available_proceeds_cents"] >= required:
            right = middle
        else:
            left = middle+1
    return preview(left) | {"required_cents":required}
