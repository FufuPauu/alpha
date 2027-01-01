"""NautilusTrader 1.x replay of a normalized close-event fixture."""
from datetime import date
from decimal import Decimal
import json
from math import isfinite
import sys


def run(packet):
    import nautilus_trader
    if not nautilus_trader.__version__.startswith("1."):
        return dict(status="NAUTILUS_UNSUPPORTED_RUNTIME",operational=False)
    from nautilus_trader.backtest.engine import BacktestEngine
    from nautilus_trader.config import BacktestEngineConfig, LoggingConfig
    from nautilus_trader.model.currencies import EUR
    from nautilus_trader.model.data import QuoteTick
    from nautilus_trader.model.enums import AccountType, OmsType, OrderSide, TimeInForce
    from nautilus_trader.model.identifiers import InstrumentId, Symbol, Venue
    from nautilus_trader.model.instruments import Equity
    from nautilus_trader.model.objects import Money, Price, Quantity
    from nautilus_trader.trading.strategy import Strategy

    epoch = date(1970,1,1)
    rows = packet["rows"]
    days = [date.fromisoformat(r["session"]) for r in rows]
    if (not 2<=len(rows)<=126 or days!=sorted(set(days)) or days[0]<epoch
            or any(date.fromisoformat(r["signal_session"])>=day or r["target_units"] not in (0,1)
                   or not isfinite(r["close_eur"]) or r["close_eur"]<=0 for r,day in zip(rows,days))):
        raise ValueError("Invalid close-event replay")
    venue = Venue("ALPHAS")
    name = Symbol("CLOSE")
    instrument = Equity(InstrumentId(name,venue),name,EUR,6,Price.from_str("0.000001"),Quantity.from_int(1),0,0,
                        maker_fee=Decimal(packet["fee_bps"])/10000,taker_fee=Decimal(packet["fee_bps"])/10000)
    size = Quantity.from_int(1)
    scheduled, ticks = {}, []
    for row,day in zip(rows,days):
        stamp = (day-epoch).days*86_400_000_000_000
        price = instrument.make_price(row["close_eur"])
        scheduled[stamp] = row
        ticks.append(QuoteTick(instrument.id,price,price,size,size,stamp,stamp))

    class Replay(Strategy):
        def __init__(self):
            super().__init__()
            self.units = 0
            self.fills = []

        def on_start(self):
            self.subscribe_quote_ticks(instrument.id)

        def on_quote_tick(self, tick):
            target = scheduled[tick.ts_event]["target_units"]
            if target!=self.units:
                side = OrderSide.BUY if target>self.units else OrderSide.SELL
                self.submit_order(self.order_factory.market(instrument.id,side,size,time_in_force=TimeInForce.IOC))

        def on_order_filled(self, event):
            buy = event.order_side==OrderSide.BUY
            self.units += 1 if buy else -1
            row = scheduled[event.ts_event]
            self.fills.append(dict(session=row["session"],signal_session=row["signal_session"],side="BUY" if buy else "SELL",
                                   price_eur=float(event.last_px),fee_eur=float(event.commission.as_decimal())))

    engine = BacktestEngine(BacktestEngineConfig(logging=LoggingConfig(bypass_logging=True)))
    starting_cash = packet["starting_cash_eur"]
    rule = Replay()
    try:
        engine.add_venue(venue,OmsType.NETTING,AccountType.CASH,[Money(starting_cash,EUR)],base_currency=EUR)
        engine.add_instrument(instrument)
        engine.add_strategy(rule)
        engine.add_data(ticks)
        engine.run()
        account = engine.cache.account_for_venue(venue)
        cash = float(account.balance_total(EUR).as_decimal())
    finally:
        engine.dispose()
    expected = [r["session"] for r,previous in zip(rows,[0]+[r["target_units"] for r in rows[:-1]])
                if r["target_units"]!=previous]
    if [r["session"] for r in rule.fills]!=expected or rule.units!=rows[-1]["target_units"]:
        return dict(status="NAUTILUS_FILL_MISMATCH",version=nautilus_trader.__version__,operational=False)
    final = cash+rule.units*rows[-1]["close_eur"]
    return dict(status="NAUTILUS_REPLAY_COMPLETE",version=nautilus_trader.__version__,operational=False,
                fills=rule.fills,fill_count=len(rule.fills),fees_eur=sum(r["fee_eur"] for r in rule.fills),
                final_value_eur=final,total_return=final/starting_cash-1,observations=len(rows),
                execution_basis="NEXT_RECORDED_CLOSE_WITH_SIMULATED_ZERO_SPREAD_AND_EXPLICIT_FEES")


if __name__=="__main__":
    print(json.dumps(run(json.load(sys.stdin)),allow_nan=False))
